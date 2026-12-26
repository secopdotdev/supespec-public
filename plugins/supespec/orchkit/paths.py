"""Shared helpers: clock, /proc readers, pid liveness, project and worktree roots, state directory."""

import os
import subprocess
import time
from pathlib import Path

from orchkit import roots

CLK_TCK = os.sysconf("SC_CLK_TCK")
PID_REUSE_SLACK_S = 5


def now() -> float:
    """The clock. ORCHKIT_NOW overrides it only while ORCHKIT_TEST_CLOCK=1 (tests set both); a production
    call ignores it, so a stray variable cannot make a live lease look ended."""
    raw = os.environ.get("ORCHKIT_NOW") if os.environ.get("ORCHKIT_TEST_CLOCK") == "1" else None
    if raw:
        return float(raw)
    return time.time()


def proc_dir() -> Path:
    return Path(os.environ.get("ORCHKIT_PROC_DIR") or "/proc")


def start_ticks(pid: int) -> int:
    """Field 22 of <proc>/<pid>/stat: the start time in clock ticks since boot."""
    text = (proc_dir() / str(pid) / "stat").read_text(errors="replace")
    # The process name sits in parentheses and may hold spaces and ")": split on the last ")".
    rest = text.rsplit(")", 1)[1].split()
    return int(rest[22 - 3])


def pid_alive(pid: int, ticks: int | None = None) -> bool:
    # os.path.exists, not Path.exists: a process reaped during the look answers ESRCH, which Path.exists raises before 3.14
    if not os.path.exists(proc_dir() / str(pid) / "stat"):
        return False
    if ticks is None:
        return True
    try:
        return start_ticks(pid) == ticks
    except (OSError, ValueError, IndexError):
        return False


def boot_time() -> int:
    for line in (proc_dir() / "stat").read_text().splitlines():
        if line.startswith("btime "):
            return int(line.split()[1])
    raise ValueError("btime missing from the proc stat file")


def pidfile_alive(path) -> bool:
    """True when the pid in the file is a live process that started no later than the file was written.

    A process that started more than 5 s after the file's mtime is a reused pid.
    """
    path = Path(path)
    try:
        pid = int(path.read_text().strip().split()[0])
        mtime = path.stat().st_mtime
    except (OSError, ValueError, IndexError):
        return False
    if not pid_alive(pid):
        return False
    try:
        ticks = start_ticks(pid)
    except (OSError, ValueError, IndexError):
        return False  # the process exited between the two reads
    started = boot_time() + ticks / CLK_TCK
    return started <= mtime + PID_REUSE_SLACK_S


def worktree_root() -> Path:
    """The git top level of the cwd: the worktree itself when the cwd is in one."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, timeout=10, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return Path.cwd()
    top = out.stdout.strip()
    if out.returncode != 0 or not top:
        return Path.cwd()
    return Path(top)


def repo_root() -> Path:
    """The project: the main checkout, so a worktree and its parent repo are one project."""
    return roots.project_root(Path.cwd())


def home() -> Path:
    return Path(os.environ.get("HOME") or os.path.expanduser("~"))


def uid() -> int:
    return os.getuid()


def tmp() -> Path:
    return Path(os.environ.get("TMPDIR") or "/tmp")


def state_path(cfg) -> Path:
    """The configured state directory as a path; nothing is created."""
    d = Path(cfg["project"]["state_dir"])
    if not d.is_absolute():
        d = repo_root() / d  # a worktree shares its parent repo's state
    return d


def state_dir(cfg) -> Path:
    """The state directory, created. Only a verb that keeps state calls this; the others use `state_path`."""
    d = state_path(cfg)
    d.mkdir(parents=True, exist_ok=True)
    return d
