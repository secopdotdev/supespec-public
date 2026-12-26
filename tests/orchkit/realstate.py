"""The real machine state directory, captured before any test changes HOME or XDG_STATE_HOME.

The guard in conftest compares a snapshot of it before and after every test, so a test that lets
orchkit write there (a launcher run with a hand-built env, say) fails by name.
"""

import json
import os
import re
import zlib
from pathlib import Path

# The temp file `orchkit.statefile.save` writes gate.json through; the installed watcher's tick makes and renames it.
_GATE_TEMP = re.compile(r"\.gate\.json\.[a-z0-9_]{8}\.tmp")


def real_state_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or str(Path(os.environ.get("HOME") or Path.home()) / ".local" / "state")
    return Path(base) / "orchkit"


def real_dirs(environ=os.environ) -> list[Path]:
    """Every place under the real HOME that orchkit (or a test's fake meter) could write."""
    home = Path(environ.get("HOME") or Path.home())
    state = home / ".local" / "state"
    base = environ.get("XDG_STATE_HOME")
    out = [Path(base) / "orchkit" if base else state / "orchkit", state / "supespec", home / ".config" / "supespec"]
    if not (state / "claude-meter").exists():  # present: its real writer changes it at any time
        out.append(state / "claude-meter")
    return out


REAL_STATE = real_state_dir()  # fixed at import, from the environment pytest started with
REAL_DIRS = real_dirs()


def snapshot(root: Path) -> dict[str, tuple[int, int]]:
    """Every path under root (and root itself) with its mtime and size; empty when root is absent."""
    out: dict[str, tuple[int, int]] = {}
    if not root.exists():
        return out
    for p in [root, *root.rglob("*")]:
        if p.parent.name == "supespec" and _GATE_TEMP.fullmatch(p.name):
            continue
        try:
            st = p.lstat()
        except OSError:
            continue
        out[str(p)] = _live(p) or (st.st_mtime_ns, st.st_size)
    return out


def _live(p: Path) -> tuple[int, int] | None:
    """The installed watcher's tick replaces gate.json whenever another session's meter moves. So that file counts
    by its content without the `meter` key, and its directory by presence only (its entries are listed anyway)."""
    if p.name == "supespec" and p.is_dir():
        return (0, 0)
    if p.name != "gate.json" or p.parent.name != "supespec":
        return None
    try:
        data = json.loads(p.read_bytes())
        data.pop("meter", None)
    except (OSError, ValueError, AttributeError):
        return None
    return (zlib.crc32(json.dumps(data, sort_keys=True).encode()), 0)


def changes(before: dict, after: dict) -> list[str]:
    """Added, removed and modified paths, as readable lines."""
    lines = [f"added {p}" for p in sorted(after.keys() - before.keys())]
    lines += [f"removed {p}" for p in sorted(before.keys() - after.keys())]
    lines += [f"modified {p}" for p in sorted(p for p in before.keys() & after.keys() if before[p] != after[p])]
    return lines


def live_watches(run_pid: int, proc: Path = Path("/proc")) -> set[str]:
    """Names of `orchkit super watch <name>` processes that `run_pid` did not start: they write on their own."""
    parents, names = {}, {}
    for d in proc.glob("[0-9]*"):
        try:
            argv = (d / "cmdline").read_bytes().decode("utf-8", "replace").split("\0")
            parents[int(d.name)] = int((d / "stat").read_text().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            continue  # ended while being read
        for i in range(len(argv) - 2):
            if argv[i] == "super" and argv[i + 1] == "watch":
                names[int(d.name)] = argv[i + 2]

    def ours(pid: int) -> bool:
        while pid > 1:
            if pid == run_pid:
                return True
            pid = parents.get(pid, 0)
        return False

    return {name for pid, name in names.items() if not ours(pid)}


def without_watched(lines: list[str], root: Path, watches: set[str]) -> list[str]:
    """`changes` lines minus those inside a project a live watcher keeps (it holds that watch's `watch-<name>.json`)."""
    if not watches:
        return lines
    kept_by = [d for name in watches for d in (f.parent for f in root.glob(f"*/watch-{name}.json"))]
    out = []
    for line in lines:
        path = Path(line.split(" ", 1)[1])
        if line != f"modified {root}" and not any(path == d or d in path.parents for d in kept_by):
            out.append(line)
    return out
