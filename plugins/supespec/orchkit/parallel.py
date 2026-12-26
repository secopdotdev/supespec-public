"""Parallel-orchestrator primitives: suite slots, the merge lock and file-disjoint waves.

A slot or lock is a small file under `<state_dir>`, written while holding an fcntl lock on a guard
file, so two processes cannot both take it. The claim names its owner and says how long it stays live.

An agent runs each Bash call as its own short-lived process, so no pid can stand for the agent. The
default claim is therefore an owner token with a lease:

  acquire   takes the claim for `--ttl` seconds (default 1800, at most 86400). With no `--owner` a unique
            token is made and printed on a line `owner=...`. A token is one claimant's: it must be unique
            per claimant (the printed token or an agent id, never an agent type or a shared name), and an
            owner that already holds the claim gets `BUSY` naming itself, never a second hold.
  renew     `--owner TOKEN [--ttl S]` extends the lease; an owner whose lease ran out can still renew
            until someone else takes the claim.
  release   `--owner TOKEN` gives the claim up.

Every later call must carry the token (there is no environment fallback: a session-wide variable would be shared); a different owner is refused (`BUSY`) while the lease is live. A slot
whose lease has run out is taken over by the next acquirer, and the takeover names the old owner
(`EXPIRED`). A merge lock whose lease has run out is never taken over: it is reported `STALE` and stays
until its owner renews or releases it, or `merge-lock release --force`.

`slot acquire NAME --gb N` also reserves N GB of RAM (see `_admit`): the claim file holds a `gb=` line, and a
claim is refused (`BUSY`) when all reservations plus the unreserved use would not fit the memory budget.
`slot run NAME --gb N -- CMD...` acquires, runs CMD, and always releases.

`--pid PID` (instead of an owner) binds the claim to a long-lived process with no lease: it is live
while that process lives. A dead pid frees a slot (`RECLAIMED`); a dead merge-lock pid is `STALE`.
"""

import argparse
import contextlib
import fcntl
import fnmatch
import os
import math
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from orchkit import BROKEN, OK, REPORT, USAGE, layout, paths, stall

POLL_S = 0.05
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]*\Z")
SLOT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")
DEFAULT_TTL_S = 1800.0
MAX_TTL_S = 86400.0


class _Usage(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise _Usage(message)


def _usage(msg: str) -> int:
    print(f"orchkit: {msg}", file=sys.stderr)
    return USAGE


@contextlib.contextmanager
def _guard(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)  # closing drops the flock


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Claim:
    """Who holds a slot or the merge lock: an owner token with a lease, or a pid with no lease."""

    def __init__(self, owner: str, pid: int | None = None, ticks: int = 0, expires: float = 0.0, gb: float = 0.0):
        self.owner, self.pid, self.ticks, self.expires, self.gb = owner, pid, ticks, expires, gb
        self.made = False  # the owner token was made up by this call, so it is printed

    @property
    def leased(self) -> bool:
        return self.pid is None

    def live(self) -> bool:
        if self.leased:
            return paths.now() < self.expires
        return paths.pid_alive(self.pid, self.ticks or None)

    def who(self) -> str:
        return f"owner {self.owner}" if self.leased else f"pid {self.pid}"

    def until(self) -> str:
        return f" until {_iso(self.expires)}" if self.leased else ""

    def dead_note(self) -> str:
        if self.leased:
            return f"lease of owner {self.owner} ended {_iso(self.expires)}"
        return f"holder pid {self.pid} is dead"

    def text(self) -> str:
        lines = [f"owner={self.owner}", f"expires={self.expires}", f"at={paths.now()}"]
        if self.gb > 0:
            lines.append(f"gb={self.gb:g}")
        if self.pid is not None:
            try:
                ticks = paths.start_ticks(self.pid)
            except (OSError, ValueError, IndexError):
                ticks = 0
            lines += [f"pid={self.pid}", f"ticks={ticks}"]
        return "\n".join(lines) + "\n"


def _read_claim(path: Path) -> Claim | None:
    try:
        f = dict(line.split("=", 1) for line in path.read_text().splitlines() if "=" in line)
        gb = float(f.get("gb", "0"))  # a claim from before 0.12.0 has no gb line: it reserves nothing
        gb = gb if math.isfinite(gb) and gb > 0 else 0.0
        if "pid" in f:
            pid = int(f["pid"])
            return Claim(f.get("owner") or f"pid:{pid}", pid, int(f.get("ticks", "0")), 0.0, gb)
        return Claim(f["owner"], None, 0, float(f["expires"]), gb)
    except (OSError, ValueError, KeyError):
        return None


def _write(path: Path, claim: Claim) -> None:
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(claim.text())
    os.replace(tmp, path)


def _parser(prog: str) -> _Parser:
    p = _Parser(prog=f"orchkit {prog}", add_help=False)
    p.add_argument("--owner", default=None, help="the claim's owner token, unique per claimant (acquire makes and prints one when omitted)")
    p.add_argument("--pid", type=int, default=None, help="bind the claim to this long-lived process instead of an owner lease")
    p.add_argument("--ttl", type=float, default=None, help=f"lease seconds (default {DEFAULT_TTL_S:g}, at most {MAX_TTL_S:g})")
    p.add_argument("--wait-s", type=float, default=0.0, help="poll this long for a busy claim before exiting 1")
    return p


def _claimant(a, action: str) -> Claim:
    """The claim this call makes or matches; acquire alone may make up an owner token."""
    if a.pid is not None:
        if a.owner is not None:
            raise _Usage("give --owner or --pid, not both")
        if a.ttl is not None or action == "renew":
            raise _Usage("a --pid claim has no lease: --ttl and renew do not apply")
        return Claim(f"pid:{a.pid}", a.pid)
    ttl = DEFAULT_TTL_S if a.ttl is None else a.ttl
    if not 0 < ttl <= MAX_TTL_S:
        raise _Usage(f"--ttl must be above 0 and at most {MAX_TTL_S:g} seconds")
    owner, made = a.owner or None, False
    if owner is None:
        if action != "acquire":
            raise _Usage(f"{action} needs --owner TOKEN (or --pid): the token acquire printed")
        owner = "o-" + secrets.token_hex(4)
        made = True
    if not NAME.match(owner):
        raise _Usage("the owner token must be a plain word")
    claim = Claim(owner, None, 0, paths.now() + ttl)
    claim.made = made
    return claim

GB_KB = 1024 * 1024
KILL_AFTER_S = 60.0
MEM_GUARD = ".mem.guard"
DEFAULT_HEADROOM_GB = 6.0
DEFAULT_FLOOR_GB = 4.0


def _meminfo() -> dict:
    path = Path(os.environ.get("ORCHKIT_MEMINFO") or "/proc/meminfo")
    values = {}
    for line in path.read_text().splitlines():
        parts = line.replace(":", " ").split()
        if len(parts) >= 2 and parts[1].isdigit():
            values[parts[0]] = int(parts[1])
    for need in ("MemTotal", "MemAvailable"):
        if need not in values:
            raise ValueError(f"{need} missing from {path}")
    return values


def _tree_rss_gb(pid: int) -> float:
    """Resident GB of a process and its descendants, from <proc>/<pid>/status (VmRSS, PPid)."""
    proc = paths.proc_dir()
    kids: dict[int, list[int]] = {}
    rss: dict[int, int] = {}
    try:
        entries = [e for e in os.listdir(proc) if e.isdigit()]
    except OSError:
        return 0.0
    for e in entries:
        try:
            text = (proc / e / "status").read_text(errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            if line.startswith("PPid:"):
                kids.setdefault(int(line.split()[1]), []).append(int(e))
            elif line.startswith("VmRSS:"):
                rss[int(e)] = int(line.split()[1])
    total, todo, seen = 0, [pid], set()
    while todo:
        cur = todo.pop()
        if cur in seen:
            continue
        seen.add(cur)
        total += rss.get(cur, 0)
        todo += kids.get(cur, [])
    return total / GB_KB


def _slot_cfg(ctx, key: str, default: float) -> float:
    try:
        return float(ctx["cfg"]["slot"][key])
    except (KeyError, TypeError, ValueError):
        return default


def _live_claims(slots: Path) -> list[Claim]:
    """Every live claim of every slot name: all names share one machine's memory."""
    out = []
    for f in sorted(slots.glob("*.*")):
        if not f.name.rsplit(".", 1)[-1].isdigit():
            continue  # a guard or a temp file
        c = _read_claim(f)
        if c is not None and c.live():  # a dead pid's reservation is not counted
            out.append(c)
    return out


def _mem_or_empty() -> dict:
    try:
        mem = _meminfo()
    except (OSError, ValueError):
        return {}
    return mem if "MemTotal" in mem and "MemAvailable" in mem else {}


def _never_fits(gb: float, ctx) -> str | None:
    """A message when `gb` exceeds MemTotal - mem_headroom_gb (it can never be admitted, however long it waits),
    else None; also None when the machine's memory is unknown."""
    mem = _mem_or_empty()
    if not mem:
        return None
    total = mem["MemTotal"] / GB_KB
    headroom = _slot_cfg(ctx, "mem_headroom_gb", DEFAULT_HEADROOM_GB)
    if gb - (total - headroom) > 1e-9:
        return (f"orchkit: --gb {gb:g} can never fit: it exceeds MemTotal {total:.1f} GB - "
                f"mem_headroom_gb {headroom:g} = {total - headroom:.1f} GB; ask for less or lower mem_headroom_gb")
    return None


def _refuse_never_fit(gb: float, ctx) -> int | None:
    """REPORT at once for a request that can never fit; note (and go on) when memory is unknown."""
    why = _never_fits(gb, ctx)
    if why:
        print(why, file=sys.stderr)
        return REPORT
    if not _mem_or_empty():
        print("NOTE: memory unknown (no readable /proc/meminfo): the never-fit check and the RAM budget are skipped", file=sys.stderr)
    return None


def _status(name: str | None, ctx) -> int:
    slots = Path(ctx["state_dir"]) / "slots"
    shown = []
    if slots.is_dir():
        for f in sorted(slots.glob("*.*")):
            n, _, idx = f.name.rpartition(".")
            if not idx.isdigit() or (name and n != name):
                continue
            c = _read_claim(f)
            if c is not None and c.live():
                shown.append((n, idx, c))
    if not shown:
        print("no live slot claims" + (f" for {name}" if name else ""))
    for n, idx, c in shown:
        gb = f"{c.gb:g} GB reserved" if c.gb > 0 else "no RAM reserved"
        left = f"lease left {max(0, int(c.expires - paths.now()))}s" if c.leased else "pid live"
        print(f"slot {n} {int(idx) + 1}: {c.who()}, {gb}, {left}")
    mem = _mem_or_empty()
    if not mem:
        print("memory unknown (no readable /proc/meminfo)")
        return OK
    total, avail = mem["MemTotal"] / GB_KB, mem["MemAvailable"] / GB_KB
    headroom = _slot_cfg(ctx, "mem_headroom_gb", DEFAULT_HEADROOM_GB)
    claims = _live_claims(slots) if slots.is_dir() else []
    reserved = sum(c.gb for c in claims)
    own = sum(min(_tree_rss_gb(c.pid), c.gb) for c in claims if c.pid is not None and c.gb > 0)
    unreserved = max(0.0, (total - avail) - own)
    free = min(total - headroom - reserved - unreserved, avail - _slot_cfg(ctx, "mem_floor_gb", DEFAULT_FLOOR_GB))
    print(f"MemTotal {total:.1f} GB, headroom {headroom:g} GB, reserved {reserved:.1f} GB, "
          f"unreserved use {unreserved:.1f} GB, free to admit {max(0.0, free):.1f} GB")
    return OK


def _admit(slots: Path, gb: float, ctx) -> str:
    """"" when `gb` more GB fit the machine, else why not. Reservations, not current use, fill the budget:
    reserved + gb + unreserved <= MemTotal - mem_headroom_gb, where unreserved is the use no reserving claim owns,
    and MemAvailable - gb must stay at or above mem_floor_gb."""
    mem = _mem_or_empty()
    if not mem:
        return ""  # memory unknown: nothing to budget against
    total, avail = mem["MemTotal"] / GB_KB, mem["MemAvailable"] / GB_KB
    headroom = _slot_cfg(ctx, "mem_headroom_gb", DEFAULT_HEADROOM_GB)
    floor = _slot_cfg(ctx, "mem_floor_gb", DEFAULT_FLOOR_GB)
    claims = _live_claims(slots)
    reserved = sum(c.gb for c in claims)
    own = sum(min(_tree_rss_gb(c.pid), c.gb) for c in claims if c.pid is not None and c.gb > 0)
    unreserved = max(0.0, (total - avail) - own)
    budget = total - headroom
    short = reserved + gb + unreserved - budget
    if short > 1e-9:
        return f"short by {short:.1f} GB (reserved {reserved:.1f} + unreserved use {unreserved:.1f} + need {gb:g} > budget {budget:.1f} = MemTotal {total:.1f} - mem_headroom_gb {headroom:g})"
    if avail - gb < floor - 1e-9:
        return f"short by {floor - (avail - gb):.1f} GB (MemAvailable {avail:.1f} - need {gb:g} would fall below mem_floor_gb {floor:g})"
    return ""


def _try_slot(guard: Path, slots: Path, name: str, max_n: int, claim: Claim, ctx=None) -> tuple[str | None, str]:
    """Take a slot; (the message to print, "") on success, else (None, who holds them all).
    A RAM reservation reads every name's claims, so it also holds one machine-wide guard around the check and
    the write; the lock order is always that guard first, then the name's guard (no deadlock)."""
    if claim.gb > 0:
        with _guard(slots / MEM_GUARD):
            return _try_slot_locked(guard, slots, name, max_n, claim, ctx)
    return _try_slot_locked(guard, slots, name, max_n, claim, ctx)


def _try_slot_locked(guard: Path, slots: Path, name: str, max_n: int, claim: Claim, ctx=None) -> tuple[str | None, str]:
    with _guard(guard):
        held: list[tuple[int, Path, Claim | None]] = []
        for i in range(max_n):
            f = slots / f"{name}.{i}"
            held.append((i, f, _read_claim(f) if f.exists() else None))
        for _, _, cur in held:  # an owner token is one claimant's: a live claim of the same owner is never joined
            if cur is not None and cur.owner == claim.owner and cur.live():
                return None, f"{claim.who()} already holds it; extend the lease with `orchkit slot renew {name} --owner {claim.owner}`, or acquire with another owner"
        free = next((i for i, f, cur in held if not f.exists() or cur is None or not cur.live()), None)
        if free is not None and claim.gb > 0:
            why = _admit(slots, claim.gb, ctx or {})
            if why:
                return None, f"need {claim.gb:g} GB, {why}"
        for i, f, cur in held:
            if not f.exists():
                _write(f, claim)
                return f"OK slot {name} {i + 1}/{max_n} held by {claim.who()}{claim.until()}", ""
            if cur is None or not cur.live():
                _write(f, claim)
                if cur is None:
                    why = "the previous claim was unreadable"
                elif cur.leased:
                    return f"EXPIRED slot {name} {i + 1}/{max_n}: {cur.dead_note()}; now held by {claim.who()}{claim.until()}", ""
                else:
                    why = f"previous holder pid {cur.pid} is dead"
                return f"RECLAIMED slot {name} {i + 1}/{max_n}: {why}; now held by {claim.who()}{claim.until()}", ""
    return None, f"all {max_n} held by live claims (" + ", ".join(f"{c.who()}{c.until()}" for _, _, c in held if c) + ")"


def _slot_run(argv, ctx) -> int:
    """`slot run NAME --gb N [--max M] [--timeout S] [--wait-s W] [--owner T] -- CMD...`"""
    if "--" not in argv or not argv[argv.index("--") + 1:]:
        raise _Usage("slot run needs a command after `--`")
    cut = argv.index("--")
    cmd = argv[cut + 1:]
    p = _Parser(prog="orchkit slot run", add_help=False)
    p.add_argument("name")
    p.add_argument("--gb", type=float, default=None)
    p.add_argument("--max", type=int, default=1, dest="max_n")
    p.add_argument("--timeout", type=float, default=None)
    p.add_argument("--wait-s", type=float, default=0.0)
    p.add_argument("--owner", default=None)
    a = p.parse_args(argv[1:cut])
    if not SLOT_NAME.match(a.name) or a.max_n < 1:
        raise _Usage("slot name must be a plain word and --max at least 1")
    if a.gb is None or not math.isfinite(a.gb) or a.gb <= 0:
        raise _Usage("slot run needs --gb N above 0")
    if a.timeout is not None and not (math.isfinite(a.timeout) and a.timeout > 0):
        raise _Usage("--timeout must be above 0 seconds")
    if a.owner is not None and not NAME.match(a.owner):
        raise _Usage("the owner token must be a plain word")
    refused = _refuse_never_fit(a.gb, ctx)
    if refused is not None:
        return refused
    me = os.getpid()
    claim = Claim(a.owner or f"pid:{me}", me, 0, 0.0, a.gb)
    slots = Path(ctx["state_dir"]) / "slots"
    guard = slots / f"{a.name}.guard"
    state: dict = {"sig": None, "child": None}

    def on_signal(signum, _frame):
        state["sig"] = signum
        child = state["child"]
        if child is not None and child.poll() is None:
            try:
                os.killpg(child.pid, signum)
            except OSError:
                pass

    old = {}
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            old[sig] = signal.signal(sig, on_signal)
        except ValueError:  # not the main thread: no forwarding, the finally still releases
            pass
    held = False
    try:
        deadline = time.monotonic() + a.wait_s
        while True:
            msg, busy = _try_slot(guard, slots, a.name, a.max_n, claim, ctx)
            if msg:
                print(msg, flush=True)
                held = True
                break
            if state["sig"] is not None:
                return 128 + state["sig"]
            if time.monotonic() >= deadline:
                print(f"BUSY slot {a.name}: {busy}")
                return REPORT
            time.sleep(POLL_S)
        if state["sig"] is not None:
            return 128 + state["sig"]
        # --timeout is no total limit: it needs the output, to see whether the run still makes progress
        piped = {} if a.timeout is None else {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE}
        try:
            child = subprocess.Popen(cmd, start_new_session=True, **piped)
        except OSError as exc:
            print(f"orchkit: cannot start {cmd[0]}: {exc}", file=sys.stderr)
            return 127
        state["child"] = child
        if state["sig"] is not None:  # a signal that came before the child was recorded
            on_signal(state["sig"], None)
        watch, pumps = None, []
        if a.timeout is not None:
            watch = stall.Watch(child.pid, a.timeout)
            pumps = [_pass_on(child.stdout, sys.stdout, watch), _pass_on(child.stderr, sys.stderr, watch)]
        timed_out = False
        sig_at = None
        try:
            while True:
                try:
                    child.wait(timeout=0.1)
                    break
                except subprocess.TimeoutExpired:
                    pass
                now = time.monotonic()
                if state["sig"] is not None and sig_at is None:
                    sig_at = now
                if sig_at is not None and now - sig_at > KILL_AFTER_S:  # a child that ignores the forwarded signal
                    try:
                        os.killpg(child.pid, signal.SIGKILL)
                    except OSError:
                        pass
                if watch is not None and watch.stalled():
                    timed_out = True
                    _stop_group(child)
                    break
        finally:
            if child.poll() is None:
                _stop_group(child)
            for pump in pumps:  # a leftover may hold a pipe open: wait briefly, the command's result stands
                pump.join(timeout=stall.EXIT_DRAIN_S)
        if state["sig"] is not None:
            return 128 + state["sig"]
        if timed_out:
            print(f"orchkit: {cmd[0]} made no progress for {a.timeout:g}s (no new output, no CPU use) and was stopped",
                  file=sys.stderr)
            return 124
        rc = child.returncode
        return rc if rc >= 0 else 128 - rc
    finally:
        for sig, handler in old.items():
            signal.signal(sig, handler)
        if held:
            with _guard(guard):
                for i in range(a.max_n):
                    f = slots / f"{a.name}.{i}"
                    cur = _read_claim(f) if f.exists() else None
                    if cur and cur.pid == me and cur.owner == claim.owner:
                        f.unlink()


def _pass_on(pipe, stream, watch) -> threading.Thread:
    """Copy the child's pipe to our stream as it arrives, telling the watch that the run made progress."""

    def copy():
        try:
            try:
                fd = stream.fileno()
            except (AttributeError, OSError, ValueError):  # not a real file
                fd = None
            stream.flush()
            for data in iter(lambda: os.read(pipe.fileno(), 65536), b""):
                watch.output()
                if fd is None:
                    stream.write(data.decode(errors="replace"))
                    stream.flush()
                    continue
                while data:  # straight to the descriptor: nothing stays buffered to fail again when we exit
                    try:
                        data = data[os.write(fd, data):]
                    except BlockingIOError:
                        time.sleep(0.05)
        except (OSError, ValueError):  # our reader is gone: the command must hear of it, as it does without --timeout
            pipe.close()

    thread = threading.Thread(target=copy, daemon=True)
    thread.start()
    return thread


def _stop_group(child) -> None:
    """TERM the child's process group, KILL it when it outlasts KILL_AFTER_S."""
    try:
        os.killpg(child.pid, signal.SIGTERM)
    except OSError:
        pass
    try:
        child.wait(timeout=KILL_AFTER_S)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except OSError:
            pass
        child.wait()
    try:  # a group member that ignored TERM must not outlive the claim
        os.killpg(child.pid, signal.SIGKILL)
    except OSError:
        pass


def _slot(argv, ctx) -> int:
    if argv and argv[0] == "run":
        return _slot_run(argv, ctx)
    if argv and argv[0] == "status":
        if len(argv) > 2 or (len(argv) == 2 and not SLOT_NAME.match(argv[1])):
            raise _Usage("usage: orchkit slot status [NAME]")
        return _status(argv[1] if len(argv) == 2 else None, ctx)
    p = _parser("slot")
    p.add_argument("action", choices=["acquire", "renew", "release"])
    p.add_argument("name")
    p.add_argument("--max", type=int, default=1, dest="max_n")
    p.add_argument("--gb", type=float, default=0.0, help="acquire: reserve this many GB of RAM; refused (BUSY) when it does not fit")
    a = p.parse_args(argv)
    if a.gb and (a.action != "acquire" or not math.isfinite(a.gb) or a.gb < 0):
        raise _Usage("--gb is a positive number and only goes with acquire")
    if not SLOT_NAME.match(a.name) or a.max_n < 1:
        raise _Usage("slot name must be a plain word and --max at least 1")
    claim = _claimant(a, a.action)
    claim.gb = a.gb
    if a.action == "acquire" and a.gb > 0:
        refused = _refuse_never_fit(a.gb, ctx)
        if refused is not None:
            return refused
    slots = Path(ctx["state_dir"]) / "slots"
    guard = slots / f"{a.name}.guard"
    if a.action in ("release", "renew"):
        with _guard(guard):
            for i in range(a.max_n if "--max" in argv else 64):
                f = slots / f"{a.name}.{i}"
                cur = _read_claim(f) if f.exists() else None
                if cur and cur.owner == claim.owner:
                    if a.action == "renew":
                        claim.gb = cur.gb  # a renewed lease keeps its reservation
                        _write(f, claim)
                        print(f"RENEWED slot {a.name} {i + 1}: lease of {claim.who()}{claim.until()}")
                    else:
                        f.unlink()
                        print(f"OK released slot {a.name} {i + 1}")
                    return OK
        print(f"orchkit: {claim.who()} holds no slot {a.name}", file=sys.stderr)
        return REPORT
    deadline = time.monotonic() + a.wait_s
    while True:
        msg, busy = _try_slot(guard, slots, a.name, a.max_n, claim, ctx)
        if msg:
            print(msg)
            if claim.made:
                print(f"owner={claim.owner}")
            return OK
        if time.monotonic() >= deadline:
            print(f"BUSY slot {a.name}: {busy}")
            return REPORT
        time.sleep(POLL_S)


def _merge_lock(argv, ctx) -> int:
    p = _parser("merge-lock")
    p.add_argument("action", choices=["acquire", "renew", "release"])
    p.add_argument("--force", action="store_true", help="release: remove the lock whoever holds it (the way out of a STALE lock)")
    a = p.parse_args(argv)
    forced = a.action == "release" and a.force and a.owner is None and a.pid is None
    claim = Claim("force") if forced else _claimant(a, a.action)
    state = Path(ctx["state_dir"])
    lock = state / "merge.lock"
    guard = state / "merge.lock.guard"
    if a.action in ("release", "renew"):
        with _guard(guard):
            cur = _read_claim(lock) if lock.exists() else None
            if not lock.exists():
                if a.action == "renew":
                    print("orchkit: merge lock is not held", file=sys.stderr)
                    return REPORT
                print("merge lock is not held")
                return OK
            if a.action == "renew" and cur and cur.owner == claim.owner:
                _write(lock, claim)
                print(f"RENEWED merge lock: lease of {claim.who()}{claim.until()}")
                return OK
            if a.action == "release" and (a.force or (cur and cur.owner == claim.owner)):
                lock.unlink()
                print("OK merge lock released")
                return OK
        hint = "; --force removes it" if a.action == "release" else ""
        print(f"orchkit: merge lock is held by {cur.who() if cur else 'an unreadable claim'}, not {claim.who()}{hint}", file=sys.stderr)
        return REPORT
    deadline = time.monotonic() + a.wait_s
    while True:
        with _guard(guard):
            cur = _read_claim(lock) if lock.exists() else None
            if not lock.exists():
                _write(lock, claim)
                print(f"OK merge lock held by {claim.who()}{claim.until()}")
                if claim.made:
                    print(f"owner={claim.owner}")
                return OK
            if cur is None or not cur.live():
                why = cur.dead_note() if cur else "the claim is unreadable"
                print(f"STALE merge lock: {why}; not taken over. Check the tree, then `orchkit merge-lock release --force`")
                return REPORT
        if time.monotonic() >= deadline:
            own = f"; {claim.who()} already holds it: extend with `orchkit merge-lock renew --owner {claim.owner}`" if cur.owner == claim.owner else ""
            print(f"BUSY merge lock held by live {cur.who()}{cur.until()}{own}")
            return REPORT
        time.sleep(POLL_S)


# ---------------------------------------------------------------- waves

# `### Task 3` of a writing-plans file, or `### R5.3` of a progress plan: the group is the task number either way
TASK = re.compile(r"^#{2,4}\s+(?:Task\s+|(?:R\d+[a-z]?|S)\.(?=\d))(\w+)\b")
WAVE = re.compile(r"^#{1,4}\s+Wave\s+(\d+)\b", re.I)
FILE_LINE = re.compile(r"^\s{0,3}[-*]\s+(?:Create|Modify|Test|Delete|Edit|Update)\s*:\s*(.*)")
BARE_NOTE = re.compile(r":\d+(?:-\d+)?(?:,\d+(?:-\d+)?)*$")
DEPENDS = re.compile(r"^\s*(?:[-*]\s+)?(?:\*\*)?Depends(?:\s+on)?(?::\*\*|\*\*:|:)\s*(.*)$", re.I)
PINS = re.compile(r"^\s*(?:[-*]\s+)?(?:\*\*)?Pins(?::\*\*|\*\*:|:)\s*(.*)$", re.I)
CONSUMES = re.compile(r"^\s*(?:[-*]\s+)?(?:\*\*)?Consumes(?::\*\*|\*\*:|:)\s*(.*)$", re.I)
TASK_REF = re.compile(r"\bTasks?\s+(\w+)", re.I)
DEPENDS_ITEM = re.compile(r"(?:tasks?\s+)?(\w+)", re.I)


def files_of(text: str) -> list[str]:
    """The files a Files line names: every backticked token outside a parenthetical note.

    A token is a file unless it is explicitly a note: it sits inside `( ... )` commentary, or it is a bare
    `:<line>` marker. A trailing `:<line>` or `:<line>-<line>` is stripped from a real path. Nothing is judged by
    extension or characters, so `Makefile`, `.gitignore` and `app/(auth)/page.tsx` are files.
    """
    out, depth, i = [], 0, 0
    while i < len(text):
        ch = text[i]
        if ch == "`":
            j = text.find("`", i + 1)
            if j < 0:
                break
            tok = text[i + 1 : j]
            if depth == 0 and tok and not any(c.isspace() for c in tok):
                path = BARE_NOTE.sub("", tok)
                if path and not tok.startswith(":"):
                    out.append(path)
            i = j + 1
            continue
        depth = depth + 1 if ch == "(" else max(depth - 1, 0) if ch == ")" else depth
        i += 1
    return out


def pins_of(value: str) -> list[str] | None:
    """Paths in a `Pins:` value (None for `none`, [] for a blank value): the backticked tokens, then the plain comma items.

    Language-neutral: an entry is a path, optionally followed by `::name`, `:<line>` or a test name after a space;
    only the path part is returned. An entry whose first word has no `/` or `.` is a command or a name, not a path,
    and is skipped (`npm test`, `go test ./...`, `Makefile`).
    """
    value = re.sub(r"\([^)]*\)", " ", value).strip()
    if re.fullmatch(r"(?:none|n/a|-|—)\.?", value, re.I):
        return None
    items = re.findall(r"`([^`]+)`", value) + re.split(r"\s*,\s*", re.sub(r"`[^`]*`", " ", value))
    out = []
    for item in items:
        parts = item.split()
        path = BARE_NOTE.sub("", parts[0].split("::")[0]) if parts else ""
        if path and ("/" in path or "." in path):
            out.append(path)
    return out


def depends_of(value: str) -> set[str]:
    """Task ids in a `Depends:` value: only whole comma- or `and`-separated items, never words of a prose note."""
    value = re.sub(r"\([^)]*\)", " ", value).strip().rstrip(".")
    if re.fullmatch(r"(?:none|n/a|-|—)?", value, re.I):
        return set()
    ids = set()
    for item in re.split(r"\s*(?:,|;|\band\b)\s*", value, flags=re.I):
        m = DEPENDS_ITEM.fullmatch(item.strip())
        if m:
            ids.add(m.group(1))
    return ids


def parse_plan(text: str) -> list[dict]:
    """Tasks in order: {id, wave (declared or None), files}."""
    tasks: list[dict] = []
    declared = None
    in_files = False
    for line in text.splitlines():
        w = WAVE.match(line)
        if w:
            declared = int(w.group(1))
            in_files = False
            continue
        t = TASK.match(line)
        if t:
            tasks.append({"id": t.group(1), "wave": declared, "files": set(), "depends": set(), "has_depends": False, "has_pins": False, "pins": [], "modify": []})
            in_files = False
            continue
        if tasks:
            d, c = DEPENDS.match(line), CONSUMES.match(line)
            if d:  # `Depends: Task 1, Task 2` or `Depends: 1, 2`
                tasks[-1]["has_depends"] = True
                tasks[-1]["depends"] |= depends_of(d.group(1))
            elif (pn := PINS.match(line)):
                found = pins_of(pn.group(1))
                tasks[-1]["has_pins"] = True
                tasks[-1]["pins"] += found or []
                tasks[-1]["pins_blank"] = found == []
            elif c:  # a Consumes line naming `Task <n>` depends on that task
                tasks[-1]["depends"] |= {m.group(1) for m in TASK_REF.finditer(c.group(1))}
        if line.strip().startswith("**Files:**"):
            in_files = True
            continue
        if not tasks or not in_files:
            continue
        m = FILE_LINE.match(line)
        if m:
            tasks[-1]["files"].update(files_of(m.group(1)))
            if m.group(0).lstrip(" -*").startswith("Modify"):
                tasks[-1]["modify"] += files_of(m.group(1))
        elif line.startswith("#") or line.strip().startswith(("- [", "**")):
            in_files = False
    return tasks


# What no plain relative path holds: a space or a second path in one value, markup, a quote, a drive or a line number.
_NOT_A_PATH = re.compile(r"""[\s\\`"'<>{}:;|]|\]\(""")


def norm_path(value: str) -> str | None:
    """A declared path (a `Touches` entry, a Files token) as every overlap check reads it: outer backticks, `./`, doubled
    and trailing slashes dropped. None when it is not a plain path inside the tree: the caller counts it as overlapping."""
    text = value.strip().strip("`").strip()
    if _NOT_A_PATH.search(text) or text.startswith(("/", "~")):
        return None
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if not parts or any(not part.strip(".") for part in parts):  # the whole tree, `..` or `...`
        return None
    return "/".join(parts)


def _meet(a: str, b: str) -> bool:
    """Equal, one inside the other, or a glob either way; a plain path may be a folder, with or without its slash."""
    if a == b or fnmatch.fnmatchcase(a, b) or fnmatch.fnmatchcase(b, a):
        return True

    def prefix(path: str, other: str) -> str:  # the part before the first `*`, `?` or `[`, else the path as a folder
        found = [path.find(c) for c in "*?" if c in path]
        # A `[...]` the other path spells the same way is a name (`app/[id]/`), not a set of characters.
        found += [i for i, c in enumerate(path) if c == "[" and not other.startswith(path[:path.find("]", i) + 1])]
        return path[:min(found)] if found else path + "/"

    pa, pb = prefix(a, b), prefix(b, a)
    return pa.startswith(pb) or pb.startswith(pa)


def file_overlaps(file: str, declared: str) -> bool | None:
    """Whether a file git named meets a declared path; None when the declared one cannot be read."""
    entry = norm_path(declared)
    return None if entry is None else _meet(file, entry)


def paths_overlap(a: str, b: str) -> bool:
    """Whether two declared paths may name one file. A directory or a `*`/`?` glob against anything whose literal prefix
    is compatible counts (`*` crosses `/`, so `src/pkg/` and `src/*.py` overlap), and so does a value that cannot be
    read: a missed overlap is the costly error."""
    x, y = norm_path(a), norm_path(b)
    return x is None or y is None or _meet(x, y)


def _pairs(xs, ys) -> list[str]:
    """Printable overlaps: the shared path when equal, else `f and g`."""
    out = []
    for f in sorted(xs):
        for g in sorted(ys):
            if paths_overlap(f, g):
                out.append(f if f == g else f"{f} and {g}")
    return out


def _is_hot(task: dict, hot: list[str]) -> str | None:
    for f in sorted(task["files"]):
        for h in hot:
            if paths_overlap(f, h):
                return h
    return None


EXEMPT = (".superpowers/", ".scratch/")


def _git(args: list[str]) -> str:
    r = subprocess.run(["git", "-c", "core.quotepath=off", *args], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if r.returncode != 0:
        lines = [l for l in r.stderr.strip().splitlines() if l.strip()]
        why = next((l for l in lines if l.startswith(("fatal:", "error:"))), lines[0] if lines else "failed")
        raise RuntimeError(f"git {' '.join(args)}: {why}")
    return r.stdout


def _post(a, tasks) -> int:
    if not a.map:
        raise _Usage("--post needs at least one --map Tn=sha[,sha]")
    if a.post.startswith("-"):
        raise _Usage(f"--post wants BASE..HEAD, got {a.post!r}")
    if ".." not in a.post:
        raise _Usage(f"--post wants BASE..HEAD (a range, not one commit), got {a.post!r}")
    by_id = {t["id"]: t for t in tasks}
    mapping: dict[str, list[str]] = {}
    for item in a.map:
        key, sep, shas = item.partition("=")
        key = re.sub(r"^(?:task\s*|t)", "", key.strip(), flags=re.I)
        if not sep or not key or not [x for x in shas.split(",") if x]:
            raise _Usage(f"--map wants Tn=sha[,sha], got {item!r}")
        if any(x.startswith("-") for x in shas.split(",")):
            raise _Usage(f"--map sha may not start with '-': {item!r}")
        if key not in by_id:
            raise _Usage(f"--map names Task {key}, which is not in the plan")
        mapping.setdefault(key, []).extend(x for x in shas.split(",") if x)
    try:
        inrange = set(_git(["rev-list", "--end-of-options", a.post]).split())
        touched: dict[str, set[str]] = {}
        bad = False
        seen: set[str] = set()
        for tid, shas in mapping.items():
            for sha in shas:
                full = _git(["rev-parse", "--verify", "--end-of-options", f"{sha}^{{commit}}"]).strip()
                if full not in inrange:
                    print(f"POST Task {tid}: commit {sha} is not in range {a.post}")
                    bad = True
                    continue
                seen.add(full)
                if len(_git(["rev-list", "--parents", "-n", "1", full]).split()) > 2:  # a merge: diff-tree without -m prints nothing, which would pass vacuously
                    print(f"POST Task {tid}: {full[:7]} is a merge; map the task's own commits")
                    bad = True
                    continue
                files = [f for f in _git(["diff-tree", "--no-commit-id", "--name-only", "-r", "--root", "-z", full]).split("\0") if f]
                for f in files:
                    if f.startswith(EXEMPT):
                        continue
                    touched.setdefault(tid, set()).add(f)
                    if not any(f == d or file_overlaps(f, d) for d in by_id[tid]["files"]):
                        print(f"POST Task {tid}: {full[:7]} touches {f}, outside its declared paths")
                        bad = True
    except RuntimeError as exc:
        print(f"orchkit: BROKEN waves: {exc}", file=sys.stderr)
        return BROKEN
    if len(inrange - seen):
        print(f"NOTE: {len(inrange - seen)} commit(s) in {a.post} not in --map")
    ids = list(touched)
    for i, x in enumerate(ids):
        for y in ids[i + 1:]:
            for f in sorted(touched[x] & touched[y]):  # both are files git named
                print(f"POST: Task {x} and Task {y} diffs overlap on {f}")
                bad = True
    if not bad:
        print(f"POST OK: {len(mapping)} task(s) within their declared paths")
    return REPORT if bad else OK


def _waves(argv, ctx) -> int:
    p = _Parser(prog="orchkit waves", add_help=False)
    p.add_argument("plan")
    p.add_argument("--post", default=None)
    p.add_argument("--map", action="append", default=[])
    a = p.parse_args(argv)
    if a.map and not a.post:
        raise _Usage("--map needs --post BASE..HEAD")
    hot = list(((ctx.get("cfg") or {}).get("waves") or {}).get("hot") or [])
    try:
        text = Path(a.plan).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"orchkit: BROKEN waves: {exc}", file=sys.stderr)
        return BROKEN
    tasks = parse_plan(text)
    if not tasks:
        print(f"orchkit: BROKEN waves: no `### Task` headings in {a.plan}", file=sys.stderr)
        return BROKEN
    if a.post:
        return _post(a, tasks)
    for t in tasks:  # a warning only (stderr, exit code and wave lines untouched): planning rules want a Depends line on every task
        if not t["has_depends"]:
            print(f"WARN depends: Task {t['id']} has no Depends line (write `Depends: none` if its Interfaces consume nothing)", file=sys.stderr)
    made = {f for t in tasks for f in t["files"]}
    roots = [Path.cwd()]
    for parent in Path(a.plan).resolve().parents:  # up to the plan's git top level, so a path beside the repo (`/etc/passwd`) is not found
        roots.append(parent)
        if (parent / ".git").exists():
            break
    for t in tasks:  # a warning only: no Pins line, a blank one, or a path that exists nowhere and that no task creates
        if not t["has_pins"]:
            print(f"WARN Task {t['id']}: no Pins line", file=sys.stderr)
        elif t.get("pins_blank"):
            print(f"WARN Task {t['id']}: Pins is empty (write `Pins: none` if no test pins a seam)", file=sys.stderr)
        for path in t["pins"]:
            if path not in made and not any((r / path).exists() for r in roots):
                print(f"WARN Task {t['id']}: Pins names a missing test path {path}", file=sys.stderr)
    order = {t["id"]: i for i, t in enumerate(tasks)}
    forward = [(t["id"], d) for t in tasks for d in sorted(t["depends"]) if order.get(d, -1) > order[t["id"]]]
    for tid, dep in forward:
        print(f"DEPENDS: Task {tid} needs Task {dep}, which comes later in the plan")
    if any(t["wave"] is not None for t in tasks):
        waves: dict[int, list[dict]] = {}
        for t in tasks:
            waves.setdefault(t["wave"] if t["wave"] is not None else 1, []).append(t)
        clash = bool(forward)
        for n in sorted(waves):
            for i, x in enumerate(waves[n]):
                for y in waves[n][i + 1:]:
                    for f in _pairs(x["files"], y["files"]):
                        print(f"OVERLAP wave {n}: Task {x['id']} and Task {y['id']} both touch {f}")
                        clash = True
            if len(waves[n]) > 1:
                for x in waves[n]:
                    h = _is_hot(x, hot)
                    if h:
                        print(f"HOT wave {n}: Task {x['id']} touches hot file {h}")
                        clash = True
        number = {t["id"]: (t["wave"] if t["wave"] is not None else 1) for t in tasks}
        for t in tasks:
            for dep in sorted(t["depends"] & number.keys() - {t["id"]}):
                if number[dep] >= number[t["id"]]:
                    print(f"DEPENDS wave {number[t['id']]}: Task {t['id']} needs Task {dep} (wave {number[dep]})")
                    clash = True
        for n in sorted(waves):
            print(f"wave {n}: " + ", ".join(f"Task {t['id']}" for t in waves[n]))
        return REPORT if clash else OK
    # Computed: a task runs one wave after the last earlier task it shares a file with or depends on.
    placed: list[tuple[dict, int]] = []
    for t in tasks:
        n = 1 + max((w for o, w in placed if _pairs(o["files"], t["files"]) or o["id"] in t["depends"]), default=0)
        t_hot = bool(_is_hot(t, hot))
        while any((t_hot or _is_hot(o, hot)) for o, w in placed if w == n):  # a hot task shares its wave with no one
            n += 1
        placed.append((t, n))
    for n in sorted({w for _, w in placed}):
        print(f"wave {n}: " + ", ".join(f"Task {t['id']}" for t, w in placed if w == n))
    return REPORT if forward else OK


PIN_MIN_STEM = 4
PIN_SHOW = 5
PIN_MAX_BYTES = 1_000_000
TEST_SEGMENTS = {"test", "tests", "spec", "specs", "__tests__"}
TEST_NAMES = ("test_*", "*_test.*", "*.test.*", "*.spec.*")


def _is_test_file(path: str) -> bool:
    parts = path.split("/")
    return any(seg in TEST_SEGMENTS for seg in parts[:-1]) or any(fnmatch.fnmatchcase(parts[-1], g) for g in TEST_NAMES)


def _pin_rank(path: str) -> int:
    """0 for a test basename or a `test`/`tests`/`__tests__` directory, 1 for a path that is a test only by a `spec`/`specs` directory."""
    parts = path.split("/")
    return 0 if any(fnmatch.fnmatchcase(parts[-1], g) for g in TEST_NAMES) or any(seg in {"test", "tests", "__tests__"} for seg in parts[:-1]) else 1


def _rule_values(root: Path) -> dict[str, str]:
    """`Pin search:` and `Gate tests:` values from the project rules (read once), each the first non-empty one, backticks as written."""
    found: dict[str, str] = {}
    try:
        lines = (root / layout.load().files["project_rules"]).read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return found
    for line in lines:
        m = re.match(r"^\s*(?:[-*]\s+)?(?:\*\*)?(Pin search|Gate tests)(?::\*\*|\*\*:|:)\s*(.*?)\s*$", line, re.I)
        if m and m.group(2):
            found.setdefault(m.group(1).lower(), m.group(2))
    return found


def _pin_template(rules: dict[str, str]) -> str:
    """The `Pin search:` regex (with `{stem}`), else the plain word search."""
    return rules["pin search"].strip("`") if "pin search" in rules else r"\b{stem}\b"


def _gate_tests(rules: dict[str, str]) -> list[str]:
    """The `Gate tests:` values, split on commas and whitespace, backticks stripped."""
    return [t for t in re.split(r"[,\s]+", rules.get("gate tests", "").replace("`", "")) if t]


def _pins(argv, ctx) -> int:
    p = _Parser(prog="orchkit pins", add_help=False)
    p.add_argument("plan")
    p.add_argument("--root", default=None)
    a = p.parse_args(argv)
    root = Path(a.root) if a.root else Path.cwd()
    try:
        text = Path(a.plan).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"orchkit: BROKEN pins: {exc}", file=sys.stderr)
        return BROKEN
    try:
        listed = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, text=True, errors="ignore", timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"orchkit: BROKEN pins: {exc}", file=sys.stderr)
        return BROKEN
    if listed.returncode != 0:
        print(f"orchkit: BROKEN pins: {root} is not a git work tree", file=sys.stderr)
        return BROKEN
    tests = sorted(f for f in listed.stdout.split("\0") if f and _is_test_file(f))
    contents: dict[str, str] = {}
    for f in tests:
        try:
            fp = root / f
            if fp.stat().st_size <= PIN_MAX_BYTES:
                contents[f] = fp.read_bytes().decode("utf-8", errors="ignore")
        except OSError:
            pass
    rules = _rule_values(root)
    template = _pin_template(rules)
    for t in parse_plan(text):
        skip = t["files"] | set(t["pins"])
        best = None  # (stem, hits): the stem with the most unlisted tests, the first one on a tie
        for stem in dict.fromkeys(Path(m).stem for m in t["modify"]):
            if len(stem) < PIN_MIN_STEM:
                continue
            try:
                rx = re.compile(template.replace("{stem}", re.escape(stem)))
            except re.error:
                continue
            hits = sorted((f for f in contents if f not in skip and rx.search(contents[f])), key=lambda f: (_pin_rank(f), f))
            if hits and (best is None or len(hits) > len(best[1])):
                best = (stem, hits)
        if best:
            stem, hits = best
            more = len(hits) - PIN_SHOW
            print(f"WARN Task {t['id']}: tests mention {stem} but are not in Pins or Files: " + ", ".join(hits[:PIN_SHOW]) + (f" (+{more} more)" if more > 0 else ""))
    gates = _gate_tests(rules)
    if gates:
        print("GATE TESTS: " + " ".join(gates))
    return OK


def main(argv, ctx) -> int:
    """The CLI sets ctx["command"] (slot, merge-lock, waves or pins); without it argv starts at the command word."""
    cmd = ctx.get("command")
    if cmd is None and argv:
        cmd, argv = argv[0], argv[1:]
    handlers = {"slot": _slot, "merge-lock": _merge_lock, "waves": _waves, "pins": _pins}
    if cmd not in handlers:
        return _usage("needs slot, merge-lock, waves or pins")
    try:
        return handlers[cmd](argv, ctx)
    except _Usage as exc:
        return _usage(str(exc))
    except SystemExit:
        return USAGE
