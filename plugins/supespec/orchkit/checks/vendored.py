"""Stray copies of the orchkit package: delete them and call `orchkit`.

Report-only: it runs `git ls-files` and `git worktree list` and reads directory listings, nothing else; no
setting makes it act. A copy is found by its package signature, never by a marker file: a directory named
`orchkit` holding `cli.py`, `__init__.py` and `__main__.py`, or any `tools/orchkit` path. The plugin's own
package is exempt (the directory above the package holds `.claude-plugin`). Scope: the tracked files of the
repository and of every one of its worktrees, plus a walk of each `.scratch/` to depth 4 (symlinks are not
followed). The scan runs at most once per `disk_check_min` minutes (the result is kept in
`ctx["meta"]["vendored"]`). It stops when the sweep's remaining budget would leave less than the idle probe
needs, and then adds a `+partial` finding and does not cache the result.
"""

import os

from orchkit import paths
from orchkit.checks import idle, run_cmd

NAME = "vendored"
LABEL = "vendored copy"

RESERVE_S = idle.TIMEOUT_S + 3  # same reserve as disk_budget: idle runs after the checks
SIGNATURE = frozenset({"cli.py", "__init__.py", "__main__.py"})
SCRATCH_DEPTH = 4
VALUE = "copy of orchkit; delete it and call orchkit"
PARTIAL_KEY = "+partial"  # a leading "+" cannot start a relative path or an absolute one


def _exempt(wt: str, parts: list[str]) -> bool:
    """The plugin's own package: the directory holding it holds `.claude-plugin`."""
    return os.path.isdir(os.path.join(wt, *parts[:-1], ".claude-plugin"))


def _key(root: str, wt: str, parts: list[str]) -> str:
    full = os.path.join(wt, *parts)
    rel = os.path.relpath(full, root)
    return full if rel == ".." or rel.startswith(".." + os.sep) else rel


def _tracked_copies(files: list[str]) -> list[list[str]]:
    """Directory part lists of every copy among the tracked paths (relative, `/`-separated)."""
    holds: dict[tuple, set] = {}
    tools: set[tuple] = set()
    for rel in files:
        parts = rel.split("/")
        for i, part in enumerate(parts[:-1]):
            if part != "orchkit":
                continue
            if i > 0 and parts[i - 1] == "tools":
                tools.add(tuple(parts[:i + 1]))
            if i + 2 == len(parts) and parts[-1] in SIGNATURE:
                holds.setdefault(tuple(parts[:i + 1]), set()).add(parts[-1])
    found = set(tools) | {d for d, names in holds.items() if names == SIGNATURE}
    return [list(d) for d in sorted(found)]


def _worktrees(ctx) -> list[str]:
    root = str(ctx["repo_root"])
    out = run_cmd(["git", "worktree", "list", "--porcelain", "-z"], ctx, "git worktree list", cwd=root)
    found = [root]
    for field in out.split("\0"):
        if field.startswith("worktree "):
            found.append(field[len("worktree "):])
    unique, seen = [], set()
    for wt in found:
        real = os.path.realpath(wt)
        if real not in seen and os.path.exists(os.path.join(wt, ".git")):
            seen.add(real)
            unique.append(wt)
    return unique


def _scratch_copies(wt: str, left) -> tuple[list[list[str]], bool]:
    """Copies under `<wt>/.scratch` to depth 4, and whether the walk stopped early."""
    found: list[list[str]] = []
    todo = [([".scratch"], 0)]
    while todo:
        if left() <= RESERVE_S:
            return found, True
        parts, depth = todo.pop()
        here = os.path.join(wt, *parts)
        try:
            with os.scandir(here) as it:
                entries = list(it)
        except OSError:
            continue
        names = {e.name for e in entries if e.is_file(follow_symlinks=False)}
        if parts[-1] == "orchkit" and (SIGNATURE <= names or (len(parts) > 1 and parts[-2] == "tools")):
            found.append(parts)
            continue  # a copy is reported once, not again for what is inside it
        if depth >= SCRATCH_DEPTH:
            continue
        for e in sorted(entries, key=lambda e: e.name, reverse=True):
            if e.is_dir(follow_symlinks=False):
                todo.append((parts + [e.name], depth + 1))
    return found, False


def _scan(ctx) -> tuple[dict, bool]:
    root = str(ctx["repo_root"])
    left = ctx["remaining"]
    found: dict[str, str] = {}
    if left() <= RESERVE_S:
        return found, True
    for wt in _worktrees(ctx):
        if left() <= RESERVE_S:
            return found, True
        out = run_cmd(["git", "--no-optional-locks", "ls-files", "-z"], ctx, f"git ls-files {wt}", cwd=wt)
        copies = _tracked_copies([f for f in out.split("\0") if f])
        scratch, stopped = _scratch_copies(wt, left)
        every = {tuple(p) for p in copies + scratch}
        for parts in copies + scratch:
            if any(tuple(parts[:k]) in every for k in range(1, len(parts))):
                continue  # inside a copy already reported: deleting the outer one deletes this one
            if not _exempt(wt, parts):
                found.setdefault(_key(root, wt, parts), VALUE)
        if stopped:
            return found, True
    return found, False


def run(ctx) -> dict:
    meta = ctx["meta"]
    now = paths.now()
    prev = meta.get("vendored")
    window = ctx["cfg"]["sweep"]["disk_check_min"] * 60
    if isinstance(prev, dict) and isinstance(prev.get("findings"), dict) and 0 <= now - prev.get("measured", -1) < window:
        return dict(prev["findings"])
    found, partial = _scan(ctx)
    if partial:
        found[PARTIAL_KEY] = "vendored: partial scan"
        return found
    meta["vendored"] = {"measured": now, "findings": dict(found)}
    return found
