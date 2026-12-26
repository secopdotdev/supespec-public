"""The machine-wide findings ledger: one append-only JSON-lines file per user.

Every project's sweep records the entities it finds here, so a process is warned about once
across all projects. Records are `seen`, `sent`, `ack` and `resolved`; each is one line
written with O_APPEND under a non-blocking lock. An entity key holds the process start
time, so a new process that reuses a dead pid starts with no warnings and no tier.
The file lives under the user's local state directory, never under `~/.claude`.
"""

import json
import os
import re
import select
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from orchkit import BROKEN, OK, REPORT, USAGE, paths, roots, statefile

BUSY_CAP_S = 5.0
HOOK_STDIN_WAIT_S = 1.0
HOOK_STDIN_MAX = 65536
SESSION_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
RETRY_S = 0.05
KINDS = ("seen", "sent", "ack", "resolved")


class Busy(Exception):
    """The ledger lock stayed held past the retry cap."""


@dataclass
class EntityState:
    key: str
    cls: str
    project: str
    first_seen: float
    sent: dict[int, dict] = field(default_factory=dict)
    ack: str | None = None
    resolved: bool = False
    check: str = ""
    hook_sessions: set[str] = field(default_factory=set)  # sessions a hook line (step 0) went to; "" = unknown
    age_s: float = 0.0  # the entity's age when first seen, from its start time


def ledger_path() -> Path:
    override = os.environ.get("ORCHKIT_LEDGER_DIR")
    xdg = os.environ.get("XDG_STATE_HOME")  # the same base roots.state_dir uses
    base = Path(override) if override else (Path(xdg) if xdg else paths.home() / ".local" / "state") / "orchkit"
    return base / "findings.jsonl"


def entity_key(ident, proc_start, cls) -> str:
    return f"{ident}:{proc_start}:{cls}"


def tier(age_s: float, tiers_min) -> int:
    """How many of the thresholds (minutes) the age has reached."""
    return sum(1 for t in tiers_min if age_s >= t * 60)


def _parse(line: bytes) -> dict | None:
    try:
        rec = json.loads(line.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(rec, dict) or rec.get("kind") not in KINDS or not isinstance(rec.get("key"), str):
        return None
    return rec


def _identity(rec: dict):
    """What makes a record a duplicate: kind and key, plus the step of a `sent` or the outcome of an `ack`."""
    if rec["kind"] == "sent":
        who = f"@{rec.get('session')}" if str(rec.get("step")) == "0" and rec.get("session") else ""
        return ("sent", rec["key"], str(rec.get("step")) + who)
    if rec["kind"] == "ack":
        return ("ack", rec["key"], str(rec.get("outcome")))
    return (rec["kind"], rec["key"], None)


def _exists(path: Path, record: dict) -> bool:
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return False
    want = _identity(record)
    for line in raw.splitlines():
        rec = _parse(line)
        if rec and _identity(rec) == want:
            return True
    return False


def _write(path: Path, record: dict, once: bool) -> bool:
    if once and _exists(path, record):
        return False
    data = (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        size = os.fstat(fd).st_size
        if size and os.pread(fd, 1, size - 1) != b"\n":
            data = b"\n" + data  # a torn tail line must not swallow this record
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view):]
        os.fsync(fd)
    finally:
        os.close(fd)
    return True


def append(record: dict, once: bool = False, wait_s: float | None = None) -> bool:
    """Append one record under the lock; with `once`, skip it when the same identity exists.

    The identity is kind and key, plus the step of a `sent` and the outcome of an `ack`.
    Returns True when a line was written. Raises `Busy` when the lock is held for 5 s
    (or `wait_s`, when that is smaller).
    """
    if record.get("kind") not in KINDS or not isinstance(record.get("key"), str):
        raise ValueError("a ledger record needs a known kind and a string key")
    path = ledger_path()
    cap = BUSY_CAP_S if wait_s is None else min(BUSY_CAP_S, max(wait_s, 0.0))
    deadline = time.monotonic() + cap
    while True:
        try:
            with statefile.locked(path, nonblocking=True):
                return _write(path, record, once)
        except statefile.Busy:
            if time.monotonic() >= deadline:
                raise Busy(f"{path}: lock held for {cap:.1f}s") from None
            time.sleep(RETRY_S)


def _num(value) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def load() -> dict[str, EntityState]:
    """Fold the file into one state per key; a corrupt line is skipped and counted in `load.skipped`."""
    load.skipped = 0
    states: dict[str, EntityState] = {}
    try:
        raw = ledger_path().read_bytes()
    except FileNotFoundError:
        return states
    for line in raw.splitlines():
        if not line.strip():
            continue
        rec = _parse(line)
        if rec is None:
            load.skipped += 1
            continue
        key, kind = rec["key"], rec["kind"]
        if kind == "seen":
            if key not in states:
                try:
                    first_seen = float(rec.get("first_seen", rec.get("at", 0)) or 0)
                except (TypeError, ValueError):
                    load.skipped += 1
                    continue
                states[key] = EntityState(
                    key=key, cls=str(rec.get("cls", "")), project=str(rec.get("project", "")),
                    first_seen=first_seen, check=str(rec.get("check", "")),
                    age_s=_num(rec.get("age_s")))
            continue
        state = states.get(key)
        if state is None:
            continue
        if kind == "sent":
            try:
                step = int(rec["step"])
                state.sent[step] = rec
                if step == 0:
                    state.hook_sessions.add(str(rec.get("session") or ""))
            except (KeyError, TypeError, ValueError):
                load.skipped += 1
        elif kind == "ack":
            if state.ack != "denied":  # a denial is final: a later reply never undoes it
                state.ack = str(rec.get("outcome", ""))
        elif kind == "resolved":
            state.resolved = True
    return states


load.skipped = 0


USAGE_TEXT = "usage: orchkit finding show <id>"


def show(finding_id: str) -> int:
    """Print what the ledger knows of a finding id; exit 1 `unknown finding <id>` when it holds none."""
    from orchkit.checks import fmt_age

    state = load().get(finding_id)
    if state is None:
        print(f"orchkit: unknown finding {finding_id}", file=sys.stderr)
        return REPORT
    age = state.age_s + max(paths.now() - state.first_seen, 0.0)
    steps = ",".join(map(str, sorted(state.sent))) or "-"
    print(f"finding {state.key} {'resolved' if state.resolved else 'open'} class {state.cls} "
          f"check {state.check or '-'} age {fmt_age(age)} sent {steps} ack {state.ack or '-'} "
          f"project {state.project}")
    return OK


def _session_id(stdin) -> str:
    """The hook's `session_id` from its stdin JSON, or "" (never blocks: a tty or a silent pipe gives "")."""
    try:
        if stdin is None or stdin.isatty():
            return ""
        ready, _, _ = select.select([stdin], [], [], HOOK_STDIN_WAIT_S)
        if not ready:
            return ""
        data = json.loads(stdin.read(HOOK_STDIN_MAX) or "null")
    except (OSError, ValueError):
        return ""
    sid = data.get("session_id") if isinstance(data, dict) else None
    return sid if isinstance(sid, str) and SESSION_ID.fullmatch(sid) else ""


def next_line(session: str = "", project: str | None = None) -> str | None:
    """One hook line for the oldest finding of this project that is open and not yet shown to this session.

    The line is `ORCHKIT: [finding <id>] ...`. It is marked sent (step 0) for this session only, so another
    session still gets it. Another project's findings are never shown. Returns None when nothing is due."""
    from orchkit import ladder  # a lazy import: ladder reads this module's states through orchkit.checks

    if project is None:
        project = str(roots.project_root(Path.cwd()))
    for state in load().values():
        if state.resolved or state.ack == "denied" or session in state.hook_sessions or state.project != project:
            continue
        fact = f"check {state.check}" if state.check else "see the ledger"
        line = (f"{ladder.tag(state.key)} class {state.cls} {state.project[-80:]} {fact}. "
                f"Verify: orchkit finding show {state.key}")
        if len(line) > 300:
            continue
        record = {"kind": "sent", "key": state.key, "step": 0, "to": "hook", "via": "hook", "at": paths.now()}
        if session:
            record["session"] = session
        if append(record, once=True):
            return line
    return None


def main(argv, ctx) -> int:
    """`orchkit finding show <id>`: the receiver of an `ORCHKIT: [finding <id>]` message runs this before acting.

    `orchkit finding next` is the hook's reader: it prints at most one line, and nothing when healthy."""
    if argv == ["next"]:
        try:
            line = next_line(_session_id(sys.stdin))
        except (OSError, Busy, ValueError):
            return OK  # a hook must never block a prompt
        if line:
            print(line)
        return OK
    if len(argv) != 2 or argv[0] != "show" or argv[1].startswith("-"):
        print(f"orchkit: finding: needs `show <id>`\n{USAGE_TEXT}", file=sys.stderr)
        return USAGE
    try:
        return show(argv[1])
    except OSError as exc:
        print(f"orchkit: BROKEN finding: {exc}", file=sys.stderr)
        return BROKEN
