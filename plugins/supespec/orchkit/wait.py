"""`orchkit wait <report-path> [--timeout S]`: block until a report exists and validates.

Exit 0 when the file exists and passes supespec's `validate-report`, 1 when it exists but
does not, 124 on timeout. It prints nothing while waiting and nothing on success: the exit
code is the answer. The default timeout is `wait_cap_seconds` from `resolve-route limits`.
"""

import os
import re
import subprocess
import sys
import time

from orchkit import OK, REPORT, USAGE, finished, roots

FALLBACK_TIMEOUT_S = 170
POLL_S = 0.2
TIMEOUT_EXIT = 124
USAGE_TEXT = "usage: orchkit wait <report-path> [--timeout SECONDS]"
CAP = re.compile(r"wait_cap_seconds=(\d+)")


def default_timeout() -> int:
    """`wait_cap_seconds` from `resolve-route limits`; 170 when that cannot be read."""
    route = roots.package_root().parent / "routing" / "resolve-route"
    try:
        proc = subprocess.run(["bash", str(route), "limits"], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return FALLBACK_TIMEOUT_S
    found = CAP.search(proc.stdout) if proc.returncode == 0 else None
    return max(int(found.group(1)), 1) if found else FALLBACK_TIMEOUT_S


def _usage(msg: str) -> int:
    print(f"orchkit: wait: {msg}\n{USAGE_TEXT}", file=sys.stderr)
    return USAGE


def main(argv, ctx) -> int:
    args = list(argv)
    timeout = None
    path = None
    while args:
        a = args.pop(0)
        if a == "--timeout" or a.startswith("--timeout="):
            raw = a.split("=", 1)[1] if "=" in a else (args.pop(0) if args else "")
            if not raw.isascii() or not raw.isdigit() or int(raw) < 1:
                return _usage(f"--timeout needs whole seconds of at least 1, got {raw!r}")
            timeout = int(raw)
        elif a.startswith("-") or path is not None:
            return _usage(f"unexpected argument {a!r}")
        else:
            path = a
    if path is None:
        return _usage("needs a report path")
    if timeout is None:
        timeout = default_timeout()
    deadline = time.monotonic() + timeout
    while True:
        if os.path.exists(path):
            why = finished._validated(path)
            if why is None:
                return OK
            # a file caught mid-write fails once; a second look after a pause tells it from a bad report
            time.sleep(POLL_S)
            why = finished._validated(path)
            if why is None:
                return OK
            print(f"orchkit: wait: {why}", file=sys.stderr)
            return REPORT
        if time.monotonic() >= deadline:
            return TIMEOUT_EXIT
        time.sleep(min(POLL_S, max(deadline - time.monotonic(), 0)))


PID_USAGE_TEXT = "usage: orchkit wait-pid PID [--timeout SECONDS]"


def _pid_usage(msg: str) -> int:
    print(f"orchkit: wait-pid: {msg}\n{PID_USAGE_TEXT}", file=sys.stderr)
    return USAGE


def _pid_gone(pid: int) -> bool:
    """True when no live process has this pid; a zombie (exited, not yet reaped) counts as gone."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        pass  # it exists, owned by someone else
    except OSError:
        return True
    try:
        with open(f"/proc/{pid}/stat", "rb") as fh:
            stat = fh.read().decode("utf-8", "replace")
    except OSError:
        return False  # no /proc here (or it vanished between the two looks): kill(0) said it is alive
    # `pid (comm) S ...`: comm may hold spaces and parentheses, so the state is the field after the last `)`
    state = stat.rpartition(")")[2].split(None, 1)
    return bool(state) and state[0] in ("Z", "X")


def main_pid(argv, ctx) -> int:
    """`orchkit wait-pid PID [--timeout S]`: block until the process is gone.

    Exit 0 when it is gone, 124 at the timeout, 64 on bad usage. The timeout (default: `wait_cap_seconds`)
    never exceeds the global `--budget-s`, so one call never outlasts the Bash timeout. Writes no state.
    """
    args = list(argv)
    timeout = None
    pid = None
    while args:
        a = args.pop(0)
        if a == "--timeout" or a.startswith("--timeout="):
            raw = a.split("=", 1)[1] if "=" in a else (args.pop(0) if args else "")
            if not raw.isascii() or not raw.isdigit() or int(raw) < 1:
                return _pid_usage(f"--timeout needs whole seconds of at least 1, got {raw!r}")
            timeout = int(raw)
        elif a.startswith("-") or pid is not None:
            return _pid_usage(f"unexpected argument {a!r}")
        else:
            if not a.isascii() or not a.isdigit() or int(a) < 1:
                return _pid_usage(f"PID must be a whole number of at least 1, got {a!r}")
            pid = int(a)
    if pid is None:
        return _pid_usage("needs a PID")
    if _pid_gone(pid):
        return OK
    if timeout is None:
        timeout = default_timeout()
    budget = ctx.get("budget_s")
    if budget is not None:
        timeout = min(timeout, int(budget))
    deadline = time.monotonic() + timeout
    while True:
        if _pid_gone(pid):
            return OK
        if time.monotonic() >= deadline:
            return TIMEOUT_EXIT
        time.sleep(min(POLL_S, max(deadline - time.monotonic(), 0)))
