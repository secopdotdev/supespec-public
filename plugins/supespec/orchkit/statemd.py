"""Plan state file (STATE.md): create it, validate it, refresh its `Live:` block.

Layout, at most 20 lines, in this order:
  # STATE <plan>
  Updated: <ISO-8601>
  Status: building|waiting|handoff|blocked|merged
  Done: <count>/<total>; last <task> <sha>
  Next: <one line>
  Blockers: <none | one line>      (up to two more lines, each starting "- ")
  Live:                            (up to 5 lines: pid <n> <purpose> <pidfile> <expected end>)
  Ledger: <path>
  Handoff: <path or none>
  Questions: <path or none>

  init <workspace> --plan P --ledger PATH   write <workspace>/STATE.md (never overwrites)
  check FILE                                one line per problem; exit 1 if any
  live FILE                                 rewrite only the Live block, every other byte kept
  set FILE [--status S] [--done N/M] [--last "<task> <sha>"] [--next TEXT] [--blockers TEXT]
                                            rewrite only the named fields and Updated, every other byte kept

Exit codes: 0 fine, 1 problems found, 2 broken (unreadable input), 64 usage.
"""

import contextlib
import datetime
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

from orchkit import BROKEN, OK, REPORT, USAGE, paths, statefile
from orchkit.checks import pidfiles

MAX_LINES = 20
MAX_LIVE = 5
MAX_BLOCKERS = 3
STALE_UPDATED_S = 15 * 60
STATUSES = ("building", "waiting", "handoff", "blocked", "merged")
# The STATE layer (orchestrator progress) is separate from report status codes (DONE, ...): see docs/states.md.
HANDOFF_ACTION = "relaunch a fresh session; do not dispatch a review"
KEYS = ("Updated", "Status", "Done", "Next", "Blockers", "Live", "Ledger", "Handoff", "Questions")
KEY_LINE = re.compile(r"(" + "|".join(KEYS) + r"):(?: (.*))?$")
LIVE_LINE = re.compile(r"pid (\d+) (\S+) (\S+) (\S.*)$")
DONE_LINE = re.compile(r"\d+/\d+; last \S.*$")
USAGE_TEXT = (
    "usage: orchkit state init WORKSPACE --plan PLAN --ledger PATH\n"
    "       orchkit state check FILE\n"
    "       orchkit state live FILE\n"
    '       orchkit state set FILE [--status S] [--done N/M] [--last "<task> <sha>"] [--next TEXT] [--blockers TEXT]'
)
SHA = re.compile(r"[0-9a-fA-F]{7,40}$")
COUNT = re.compile(r"(\d+)/(\d+)$")
SET_OPTIONS = ("--status", "--done", "--last", "--next", "--blockers")


class Unreadable(Exception):
    """The input cannot be used at all: one-line cause, exit 2."""


def _fail(message: str) -> int:
    print(f"orchkit: BROKEN state: {message}", file=sys.stderr)
    return BROKEN


def _usage(message: str) -> int:
    print(f"orchkit: state: {message}\n{USAGE_TEXT}", file=sys.stderr)
    return USAGE


def _base(ctx) -> Path:
    """Where a relative path in the file is taken from: the tree the plan lives in (the worktree)."""
    return Path(ctx.get("worktree_root") or ctx["repo_root"])


def _resolve(text: str, ctx) -> Path:
    path = Path(text)
    return path if path.is_absolute() else _base(ctx) / path


def _read_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise Unreadable(f"cannot read {path}: {exc.strerror or exc}") from exc


def _read_text(path: Path) -> str:
    raw = _read_bytes(path)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise Unreadable(f"{path}: not valid UTF-8 ({exc.reason} at byte {exc.start})") from exc


def _iso(epoch: float) -> str:
    return datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc).isoformat(timespec="seconds")


def _parse_stamp(text: str) -> float | None:
    try:
        stamp = datetime.datetime.fromisoformat(text.strip())
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=datetime.timezone.utc)
    return stamp.timestamp()


def _runs(ctx) -> list[dict]:
    """The supervisor registry's run records; an unreadable registry raises Unreadable."""
    try:
        data = statefile.load(Path(ctx["state_dir"]) / "runs.json")
    except statefile.StateCorrupt as exc:
        raise Unreadable(str(exc).replace("\n", " ")) from exc
    runs = data.get("runs", [])
    if isinstance(runs, dict):
        runs = list(runs.values())
    return [r for r in runs if isinstance(r, dict)]


def _int(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


# --- init ---------------------------------------------------------------

def _parse_init(argv: list[str]) -> tuple[str, str, str]:
    workspace = plan = ledger = None
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg in ("--plan", "--ledger"):
            if i + 1 >= len(argv):
                raise ValueError(f"{arg} needs a value")
            if arg == "--plan":
                plan = argv[i + 1]
            else:
                ledger = argv[i + 1]
            i += 2
        elif arg.startswith("-"):
            raise ValueError(f"unknown option {arg}")
        elif workspace is None:
            workspace = arg
            i += 1
        else:
            raise ValueError(f"unexpected argument {arg!r}")
    if workspace is None:
        raise ValueError("init needs a workspace directory")
    if not plan or not ledger:
        raise ValueError("init needs --plan and --ledger")
    if "\n" in plan or "\r" in plan or "\n" in ledger or "\r" in ledger:
        raise ValueError("--plan and --ledger must be one line")
    return workspace, plan, ledger


def _init(argv: list[str], ctx) -> int:
    try:
        workspace, plan, ledger = _parse_init(argv)
    except ValueError as exc:
        return _usage(str(exc))
    directory = Path(workspace)
    if not directory.is_dir():
        return _fail(f"{directory} is not a directory")
    target = directory / "STATE.md"
    text = "\n".join([
        f"# STATE {plan}",
        f"Updated: {_iso(paths.now())}",
        "Status: building",
        "Done: 0/0; last none none",
        "Next: none",
        "Blockers: none",
        "Live:",
        f"Ledger: {os.path.abspath(ledger)}",
        "Handoff: none",
        "Questions: none",
    ]) + "\n"
    try:
        with open(target, "x", encoding="utf-8") as handle:
            handle.write(text)
    except FileExistsError:
        print(f"{target} exists; not overwritten")
        return REPORT
    except OSError as exc:
        return _fail(f"cannot write {target}: {exc.strerror or exc}")
    return OK


# --- check --------------------------------------------------------------

def _structure(lines: list[str]) -> tuple[dict[str, str], list[str], list[str], list[str]]:
    """Split the file: key -> value, the key order seen, the Live lines, the Blockers lines."""
    values: dict[str, str] = {}
    order: list[str] = []
    live: list[str] = []
    blockers: list[str] = []
    problems: list[str] = []
    current = None
    for number, line in enumerate(lines[1:], start=2):
        match = KEY_LINE.match(line)
        if match:
            current = match.group(1)
            order.append(current)
            if current == "Live" and line != "Live:":
                problems.append(f"line {number}: the Live line must be exactly 'Live:'")
            values.setdefault(current, match.group(2) or "")
            continue
        if current == "Live" and line.startswith("pid "):
            live.append(line)
        elif current == "Blockers" and line.startswith("- "):
            blockers.append(line)
        else:
            problems.append(f"line {number}: stray line {line[:40]!r}")
    return values, order, live, blockers + problems


def _check_live(line: str, ctx, records) -> str | None:
    match = LIVE_LINE.match(line)
    if not match:
        return f"Live line is not 'pid <n> <purpose> <pidfile> <expected end>': {line[:60]!r}"
    pid, pidfile = int(match.group(1)), match.group(3)
    if not paths.pid_alive(pid):
        return f"Live pid {pid} is dead"
    for rec in records():
        if _int(rec.get("pid")) == pid and _int(rec.get("start_ticks")) is not None:
            if not paths.pid_alive(pid, rec["start_ticks"]):
                return f"Live pid {pid} start time differs from the registry"
    if pidfile != "-":
        path = _resolve(pidfile, ctx)
        if not path.exists():
            return f"Live pid {pid} pid file {pidfile} does not exist"
        if _pid_in(path) != pid:
            return f"Live pid {pid} is not the pid in {pidfile}"
        if not paths.pidfile_alive(path):
            return f"Live pid {pid} start time differs from {pidfile} (reused pid)"
    return None


def _pid_in(path: Path) -> int | None:
    if not path.is_file():  # a FIFO or device would block the read
        return None
    try:
        return int(path.read_text().strip().split()[0])
    except (OSError, ValueError, IndexError):
        return None


def _check(argv: list[str], ctx) -> int:
    if len(argv) != 1 or argv[0].startswith("-"):
        return _usage("check needs exactly one FILE")
    try:
        text = _read_text(Path(argv[0]))
    except Unreadable as exc:
        return _fail(str(exc))
    lines = text.splitlines()
    problems: list[str] = []
    if len(lines) > MAX_LINES:
        problems.append(f"{len(lines)} lines, at most {MAX_LINES}")
    if not lines or not lines[0].startswith("# STATE ") or not lines[0][len("# STATE "):].strip():
        problems.append("first line is not a '# STATE <plan>' title")
    values, order, live, extra = _structure(lines)
    blockers = [x for x in extra if x.startswith("- ")]
    problems.extend(x for x in extra if not x.startswith("- "))
    for key in KEYS:
        if key not in order:
            problems.append(f"missing key {key}")
    repeated = sorted({k for k in order if order.count(k) > 1})
    problems.extend(f"key {k} appears more than once" for k in repeated)
    if not repeated and set(order) == set(KEYS) and order != list(KEYS):
        problems.append(f"keys out of order: got {', '.join(order)}")
    status = values.get("Status")
    if status is not None and status not in STATUSES:
        problems.append(f"Status {status!r} is not one of {', '.join(STATUSES)}")
    done = values.get("Done")
    if done is not None and not DONE_LINE.match(done):
        problems.append(f"Done {done!r} is not '<count>/<total>; last <task> <sha>'")
    shown = values.get("Blockers")
    if shown is not None:
        count = (0 if shown == "none" else 1) + len(blockers)
        if count > MAX_BLOCKERS:
            problems.append(f"Blockers lists {count}, at most {MAX_BLOCKERS}")
        if shown == "" and not blockers:
            problems.append("Blockers is empty; write 'none'")
    if len(live) > MAX_LIVE:
        problems.append(f"Live holds {len(live)} lines, at most {MAX_LIVE}")
    cached: list[list[dict]] = []

    def records():
        if not cached:
            cached.append(_runs(ctx))
        return cached[0]

    try:
        for line in live:
            found = _check_live(line, ctx, records)
            if found:
                problems.append(found)
    except Unreadable as exc:
        return _fail(str(exc))
    problems.extend(_check_paths(values, ctx))
    for problem in problems:
        print(problem)
    return REPORT if problems else OK


def _check_paths(values: dict[str, str], ctx) -> list[str]:
    problems = []
    for key in ("Ledger", "Handoff", "Questions"):
        text = values.get(key)
        if text is None:
            continue
        if text in ("", "none") and key != "Ledger":
            if text == "":
                problems.append(f"{key} is empty; write a path or 'none'")
            continue
        if not text or not _resolve(text, ctx).exists():
            problems.append(f"{key} path does not exist: {text or '(empty)'}")
    ledger = values.get("Ledger")
    updated = values.get("Updated")
    if updated is not None:
        stamp = _parse_stamp(updated)
        if stamp is None:
            problems.append(f"Updated {updated!r} is not an ISO-8601 time")
        elif ledger:
            try:
                mtime = _resolve(ledger, ctx).stat().st_mtime
            except OSError:
                return problems
            if mtime - stamp > STALE_UPDATED_S:
                lag = int((mtime - stamp) // 60)
                problems.append(f"Updated is {lag} min older than the ledger; refresh the state file")
    return problems


# --- live ---------------------------------------------------------------

def _wanted_live(ctx, previous_ends: dict[int, str]) -> tuple[list[str], int]:
    """Live lines for the running and stopping supervisor runs, then the live pid files; capped at MAX_LIVE."""
    found: list[tuple[int, str, str]] = []
    seen: set[int] = set()
    for rec in _runs(ctx):
        pid, ticks = _int(rec.get("pid")), _int(rec.get("start_ticks"))
        if rec.get("status") not in ("running", "stopping") or pid is None or ticks is None or pid in seen:
            continue
        if not paths.pid_alive(pid, ticks):
            continue
        seen.add(pid)
        purpose = f"{rec.get('name', '?')}-{rec.get('n', 0)}"
        found.append((pid, re.sub(r"\s+", "_", purpose), "-"))
    for name in pidfiles(ctx):
        pid = _pid_in(Path(name))
        if pid is None or pid in seen or not paths.pidfile_alive(name):
            continue
        seen.add(pid)
        listed = "-" if re.search(r"\s", name) else name  # the line format has no room for spaces
        found.append((pid, re.sub(r"\s+", "_", Path(name).stem), listed))
    lines = [f"pid {pid} {purpose} {pidfile} {previous_ends.get(pid, '-')}"
             for pid, purpose, pidfile in found]
    return lines[:MAX_LIVE], max(0, len(lines) - MAX_LIVE)


def _previous_ends(block: list[bytes]) -> dict[int, str]:
    ends = {}
    for raw in block:
        match = LIVE_LINE.match(raw.decode("utf-8", errors="replace").rstrip("\r\n"))
        if match:
            ends[int(match.group(1))] = match.group(4)
    return ends


def _eol(raw: bytes) -> bytes:
    if raw.endswith(b"\r\n"):
        return b"\r\n"
    return b"\n"


def _replace_file(path: Path, data: bytes) -> None:
    target = Path(os.path.realpath(path))
    fd, tmp = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        shutil.copymode(target, tmp)
        os.replace(tmp, target)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


def _live(argv: list[str], ctx) -> int:
    if len(argv) != 1 or argv[0].startswith("-"):
        return _usage("live needs exactly one FILE")
    path = Path(argv[0])
    try:
        raw = _read_bytes(path)
        rows = raw.splitlines(keepends=True)
        starts = [i for i, row in enumerate(rows) if row.rstrip(b"\r\n") == b"Live:"]
        ends = [i for i, row in enumerate(rows) if row.startswith(b"Ledger:")]
        if len(starts) != 1 or len(ends) != 1 or ends[0] <= starts[0]:
            raise Unreadable(f"{path}: needs one 'Live:' line followed by one 'Ledger:' line")
        first, last = starts[0], ends[0]
        stop = first + 1
        while stop < last and rows[stop].startswith(b"pid "):
            stop += 1  # the block is the pid lines right after Live:; anything else stays
        wanted, omitted = _wanted_live(ctx, _previous_ends(rows[first + 1:stop]))
        eol = _eol(rows[first])
        block = [(line.encode("utf-8") + eol) for line in wanted]
        out = b"".join(rows[:first + 1] + block + rows[stop:])
        if out != raw:
            _replace_file(path, out)
    except Unreadable as exc:
        return _fail(str(exc))
    except OSError as exc:
        return _fail(f"cannot write {path}: {exc.strerror or exc}")
    if omitted:
        print(f"orchkit: state: {omitted} more live process(es) not listed (limit {MAX_LIVE})", file=sys.stderr)
    return OK


# --- set ----------------------------------------------------------------

def _parse_set(argv: list[str]) -> tuple[str, dict[str, str]]:
    file = None
    given: dict[str, str] = {}
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg in SET_OPTIONS:
            if i + 1 >= len(argv):
                raise ValueError(f"{arg} needs a value")
            if arg in given:
                raise ValueError(f"{arg} given twice")
            given[arg] = argv[i + 1]
            i += 2
        elif arg.startswith("-"):
            raise ValueError(f"unknown option {arg}")
        elif file is None:
            file = arg
            i += 1
        else:
            raise ValueError(f"unexpected argument {arg!r}")
    if file is None:
        raise ValueError("set needs a FILE")
    for option, value in given.items():
        if "\n" in value or "\r" in value:
            raise ValueError(f"{option} must be one line")
        if not value.strip():
            raise ValueError(f"{option} must not be empty")
    status = given.get("--status")
    if status is not None and status not in STATUSES:
        raise ValueError(f"--status {status!r} is not one of {', '.join(STATUSES)}")
    if "--done" in given:
        match = COUNT.match(given["--done"])
        if not match:
            raise ValueError("--done must look like N/M")
        if int(match.group(1)) > int(match.group(2)):
            raise ValueError(f"--done {given['--done']}: the count exceeds the total")
    if "--last" in given:
        words = given["--last"].split()
        if len(words) < 2:
            raise ValueError('--last must be "<task> <sha>": a task name, then a sha')
        if not SHA.match(words[-1]):
            raise ValueError(f"--last: {words[-1]!r} is not a hex sha of 7 to 40 characters")
    return file, given


def _set(argv: list[str], ctx) -> int:
    try:
        file, given = _parse_set(argv)
    except ValueError as exc:
        return _usage(str(exc))
    path = _resolve(file, ctx)
    try:
        raw = _read_bytes(path)
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise Unreadable(f"{path}: not valid UTF-8 ({exc.reason} at byte {exc.start})") from exc
        rows = text.splitlines(keepends=True)
        out: list[str] = []
        seen: set[str] = set()
        current = None
        for row in rows:
            body = row.rstrip("\r\n")
            eol = row[len(body):]
            match = KEY_LINE.match(body)
            if match:
                current = match.group(1)
                seen.add(current)
                if current == "Updated":
                    row = f"Updated: {_iso(paths.now())}{eol}"
                elif current == "Status" and "--status" in given:
                    row = f"Status: {given['--status']}{eol}"
                elif current == "Next" and "--next" in given:
                    row = f"Next: {given['--next']}{eol}"
                elif current == "Blockers" and "--blockers" in given:
                    row = f"Blockers: {given['--blockers']}{eol}"
                elif current == "Done" and ("--done" in given or "--last" in given):
                    old = DONE_LINE.match(match.group(2) or "")
                    if not old:
                        raise Unreadable(f"{path}: the Done line is not '<count>/<total>; last <task> <sha>'")
                    count, _, last = (match.group(2) or "").partition("; last ")
                    row = f"Done: {given.get('--done', count)}; last {given.get('--last', last)}{eol}"
            elif current == "Blockers" and "--blockers" in given and body.startswith("- "):
                continue  # a continuation of the replaced Blockers line
            elif not (current == "Blockers" and body.startswith("- ")):
                current = None
            out.append(row)
        wanted = {"Updated"} | {{"--status": "Status", "--done": "Done", "--last": "Done", "--next": "Next",
                                  "--blockers": "Blockers"}[o] for o in given}
        for key in sorted(wanted - seen):
            raise Unreadable(f"{path}: no {key} line")
        if not out or not out[0].startswith("# STATE "):
            raise Unreadable(f"{path}: first line is not a '# STATE <plan>' title")
        _replace_file(path, "".join(out).encode("utf-8"))
    except Unreadable as exc:
        return _fail(str(exc))
    except OSError as exc:
        return _fail(f"cannot write {path}: {exc.strerror or exc}")
    return OK


def main(argv, ctx) -> int:
    argv = list(argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(USAGE_TEXT, file=sys.stderr if not argv else sys.stdout)
        return USAGE if not argv else OK
    verb, rest = argv[0], argv[1:]
    if verb == "init":
        return _init(rest, ctx)
    if verb == "check":
        return _check(rest, ctx)
    if verb == "live":
        return _live(rest, ctx)
    if verb == "set":
        return _set(rest, ctx)
    return _usage(f"unknown verb {verb!r}")
