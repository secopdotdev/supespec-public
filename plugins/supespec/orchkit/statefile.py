"""One safe JSON state store: atomic save, advisory lock, and a per-check diff.

The blocking form of `locked` has no timeout: a wedged holder blocks it forever.
Callers that run inside a time budget must use `nonblocking=True` and retry until
their own deadline.
"""

import contextlib
import fcntl
import json
import os
import re
import tempfile
import time
from pathlib import Path


STALE_TEMP_AGE_S = 60  # a temp this old is a crashed save's leftover, not one in flight


class Busy(Exception):
    """The lock is held by another process and the caller asked not to wait."""


class StateCorrupt(Exception):
    """The state file exists but is not a JSON object."""


def load(path) -> dict:
    """Read the state file. Missing means {}; unreadable or malformed raises StateCorrupt."""
    path = Path(path)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise StateCorrupt(f"{path}: cannot read: {exc}") from exc
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise StateCorrupt(f"{path}: not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise StateCorrupt(f"{path}: top level is {type(data).__name__}, expected an object")
    return data


def _remove_stale_temps(path: Path) -> None:
    """Delete this file's own leftover temps (same name pattern) that are old enough to be dead."""
    pattern = re.compile(r"\." + re.escape(path.name) + r"\.[a-z0-9_]{8}\.tmp")
    cutoff = time.time() - STALE_TEMP_AGE_S
    for entry in path.parent.iterdir():
        if pattern.fullmatch(entry.name):
            with contextlib.suppress(OSError):
                if entry.lstat().st_mtime < cutoff:
                    entry.unlink()


def _sync_dir(directory: Path) -> None:
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save(path, data) -> None:
    """Write data through a temp file in the same directory, then swap it in with os.replace.

    A symlinked path is written at its target and the link is kept.
    """
    path = Path(os.path.realpath(path))
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    text = json.dumps(data, indent=1, sort_keys=True)
    _remove_stale_temps(path)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise
    _sync_dir(path.parent)


@contextlib.contextmanager
def locked(path, nonblocking: bool = False):
    """Hold an exclusive flock on a sidecar of the state file (the file itself is swapped by save)."""
    path = Path(os.path.realpath(path))
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        flags = fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0)
        try:
            fcntl.flock(fd, flags)
        except BlockingIOError as exc:
            raise Busy(f"{path}: locked by another process") from exc
        yield
    finally:
        os.close(fd)  # closing the descriptor drops the flock


def _check_state(state, label: str) -> dict:
    if not isinstance(state, dict):
        raise TypeError(f"{label} state must be a dict, got {type(state).__name__}")
    for check, values in state.items():
        if not isinstance(check, str):
            raise TypeError(f"{label} check name must be a string, got {check!r}")
        if not isinstance(values, dict):
            raise TypeError(f"{label} check {check!r} must map keys to values, got {type(values).__name__}")
        for key in values:
            if not isinstance(key, str):
                raise TypeError(f"{label} check {check!r} key must be a string, got {key!r}")
    return state


def diff(prev: dict, cur: dict, broken=()) -> dict:
    """Per check, the sorted added, removed and changed keys between two {check: {key: value}} states.

    A check named in `broken` never reports removals: a check that failed to run
    has no data, which must not read as "everything vanished". `broken` is a
    collection of check names; a bare string is refused (it would split into letters).
    Non-dict states or check values and non-string names or keys raise TypeError.
    """
    if isinstance(broken, (str, bytes)):
        raise TypeError("broken must be a collection of check names, not a bare string")
    broken = set(broken)
    if not all(isinstance(name, str) for name in broken):
        raise TypeError("broken must hold string check names")
    prev = _check_state(prev, "previous")
    cur = _check_state(cur, "current")
    out = {}
    for check in sorted(set(prev) | set(cur) | broken):
        before = prev.get(check, {})
        after = cur.get(check, {})
        added = sorted(k for k in after if k not in before)
        removed = [] if check in broken else sorted(k for k in before if k not in after)
        changed = sorted(k for k in after if k in before and after[k] != before[k])
        out[check] = {"added": added, "removed": removed, "changed": changed}
    return out
