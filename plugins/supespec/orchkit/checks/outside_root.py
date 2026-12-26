"""New files this user left under the temp directory, outside the project root.

Report-only: it lists directory entries and reads `lstat`, nothing else; it never deletes or moves a file. It
looks under `$TMPDIR` (else `/tmp`), two levels deep, symlinks not followed, for files owned by the current
uid whose mtime is at or after the sweep's first run (`ctx["meta"]["outside_root_since"]`, set on the first
run, so what was already there is never reported). `/tmp/claude-<uid>/` and every glob in
`paths.allow_outside` are skipped, and so is everything when `$TMPDIR` itself lies inside the project root (that
is where the root's own scratch belongs); a project root that lies under `$TMPDIR` is not walked either. Both
tests compare real paths. The 20 oldest files are listed, so the list does not change while more arrive; past
20 one `+more` line says `more than 20 files`, with no count. It stops when the remaining budget would leave
less than the idle probe needs, and adds `+partial`.
"""

import fnmatch
import os

from orchkit import paths
from orchkit.checks import idle

NAME = "outside_root"
LABEL = "outside root"

RESERVE_S = idle.TIMEOUT_S + 3
DEPTH = 2
MAX_LISTED = 20
VALUE = "file outside the project root; keep scratch under .scratch/ or add it to paths.allow_outside"
MORE = f"more than {MAX_LISTED} files"


def _allowed(path: str, globs: list[str]) -> bool:
    return any(fnmatch.fnmatchcase(path, os.path.expanduser(g)) for g in globs)


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def _listing(hits: list[tuple[float, str]]) -> dict:
    found = {p: VALUE for _, p in sorted(hits)[:MAX_LISTED]}
    if len(hits) > MAX_LISTED:
        found["+more"] = MORE
    return found


def run(ctx) -> dict:
    meta = ctx["meta"]
    since = meta.get("outside_root_since")
    if not isinstance(since, (int, float)):
        since = meta["outside_root_since"] = paths.now()
    base = str(paths.tmp())
    root = os.path.realpath(str(ctx["repo_root"]))
    if _inside(os.path.realpath(base), root):
        return {}
    me = paths.uid()
    globs = list(ctx["cfg"]["paths"]["allow_outside"])
    session_dir = os.path.join(base, f"claude-{me}")
    hits: list[tuple[float, str]] = []
    todo = [(base, 0)]
    while todo:
        if ctx["remaining"]() <= RESERVE_S:
            found = _listing(hits)
            found["+partial"] = "outside_root: partial scan"
            return found
        here, depth = todo.pop()
        try:
            with os.scandir(here) as it:
                entries = list(it)
        except OSError:
            continue
        for e in entries:
            if e.path == session_dir or _allowed(e.path, globs):
                continue
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if e.is_dir(follow_symlinks=False):
                if depth + 1 < DEPTH and not _inside(os.path.realpath(e.path), root):
                    todo.append((e.path, depth + 1))
            elif st.st_uid == me and st.st_mtime >= since:
                hits.append((st.st_mtime, e.path))
    return _listing(hits)
