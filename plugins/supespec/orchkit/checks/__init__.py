"""Built-in sweep checks.

Each check module has `run(ctx) -> {key: value}`. The ctx dict holds `cfg`, `repo_root`,
`state_dir`, `meta` (a dict the sweep keeps between runs) and `remaining()` (seconds left
in the budget). A check that cannot run raises; the sweep reports it as BROKEN.
A value is compared as a plain string between sweeps; a `Finding` may carry a different
text to show (an age, say) that must not count as a change.
"""

import glob
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from orchkit import paths

LINE_MAX = 160
SHELLS = {"sh", "bash", "dash", "zsh", "ksh"}


@dataclass(frozen=True)
class Entity:
    """What a finding is about, for the ledger: class (F1..F8), pid or agent id, start ticks, age.

    `attribution` is a `census.Attribution` or None; it is not typed here because `census`
    imports this package and a typed import would cycle.
    """

    cls: str
    ident: int | str
    proc_start: int
    age_s: float
    attribution: object | None
    command: str


class Finding(str):
    """A stable value plus the text to print for it and, optionally, the entity it is about."""

    shown: str
    entity: Entity | None

    def __new__(cls, value, shown=None, entity=None):
        obj = super().__new__(cls, value)
        obj.shown = value if shown is None else shown
        obj.entity = entity
        return obj


def fmt_age(seconds: float) -> str:
    s = max(int(seconds), 0)
    if s >= 3600:
        return f"{s // 3600}h{s % 3600 // 60:02d}m"
    if s >= 60:
        return f"{s // 60}m"
    return f"{s}s"


def processes() -> list[dict]:
    """Processes of the current uid, read straight from the proc tree: pid, ppid, age_s, argv, rss_kb."""
    root = paths.proc_dir()
    now = paths.now()
    boot = paths.boot_time()
    me = paths.uid()
    out = []
    for entry in root.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if entry.stat().st_uid != me:
                continue
            text = (entry / "stat").read_text(errors="replace")
            rest = text.rsplit(")", 1)[1].split()
            ppid = int(rest[1])
            started = boot + int(rest[22 - 3]) / paths.CLK_TCK
            raw = (entry / "cmdline").read_bytes()
        except (OSError, ValueError, IndexError):
            continue  # exited while being read
        argv = [a.decode(errors="replace") for a in raw.split(b"\0") if a]
        if not argv:
            argv = [text.split("(", 1)[1].rsplit(")", 1)[0]]
        out.append({"pid": int(entry.name), "ppid": ppid, "age_s": now - started, "argv": argv,
                    "rss_kb": _rss_kb(entry)})
    return out


def _rss_kb(entry: Path) -> int:
    try:
        for line in (entry / "status").read_text(errors="replace").splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return 0


def pidfiles(ctx) -> list[str]:
    """Pid files named by the `long_jobs` globs, relative globs taken from the repo root."""
    found = []
    for pattern in ctx["cfg"]["sweep"]["long_jobs"]:
        found.extend(glob.glob(os.path.join(ctx["repo_root"], pattern)))
    return sorted(set(found))


def pid_of(path: str) -> int | None:
    try:
        return int(Path(path).read_text().strip().split()[0])
    except (OSError, ValueError, IndexError):
        return None


def run_cmd(argv: list[str], ctx, label: str, cwd=None, limit: float = 15.0) -> str:
    """Run argv within the remaining budget; return stdout or raise RuntimeError with the reason."""
    left = ctx["remaining"]()
    if left <= 0:
        raise RuntimeError(f"{label} skipped: budget used up")
    timeout = min(limit, left)
    try:
        proc = subprocess.run(argv, capture_output=True, timeout=timeout, cwd=cwd)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{label} timed out after {timeout:.0f}s") from None
    except OSError as exc:
        raise RuntimeError(f"{label} could not run: {exc}") from exc
    if proc.returncode != 0:
        raise RuntimeError(f"{label} exit {proc.returncode}")
    return proc.stdout.decode(errors="replace")
