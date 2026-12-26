"""Worktrees with uncommitted changes that look abandoned: no process cwd inside, and no recent write.

Report-only: it runs `git status --porcelain` and reads /proc and file mtimes, nothing else; no setting makes it
act: `--no-optional-locks` keeps git from rewriting the index. A worktree is reported only when all three hold:
it has uncommitted changes; no process has its cwd equal to the worktree or under it (any same-uid process counts,
not only an agent); and no changed file (tracked or untracked) was written within `stale_output_min` minutes.
A Claude Code subagent runs inside its parent process and its shells exist only while a command runs, so it is
usually invisible to the cwd test; the recent-write test is what keeps its worktree out of the report. A worktree
whose `git status` fails is reported as its own `unreadable` finding; the other worktrees are still checked.
"""

import glob
import os

from orchkit import paths
from orchkit.checks import fmt_age, processes, run_cmd

NAME = "dirty_worktrees"
LABEL = "dirty worktree"


def _cwds() -> list[str]:
    found = []
    for proc in processes():
        try:
            found.append(os.readlink(paths.proc_dir() / str(proc["pid"]) / "cwd"))
        except OSError:
            continue  # exited, or not readable
    return found


def _inside(cwd: str, root: str) -> bool:
    return cwd == root or cwd.startswith(root.rstrip("/") + "/")


def _changed(out: str) -> list[str]:
    """Paths from `git status --porcelain -z`: one per changed entry (a rename's old name is not a second entry)."""
    entries = out.split("\0")
    paths_ = []
    k = 0
    while k < len(entries):
        ent = entries[k]
        k += 1
        if len(ent) < 4:
            continue
        if ent[0] in "RC":
            k += 1  # the rename or copy source follows as its own field
        paths_.append(ent[3:])
    return paths_


def run(ctx) -> dict:
    quiet_s = ctx["cfg"]["sweep"]["stale_output_min"] * 60
    pattern = os.path.join(ctx["repo_root"], ctx["cfg"]["project"]["worktrees"], "*")
    cwds = None
    found = {}
    for wt in sorted(glob.glob(pattern)):
        if not os.path.isdir(wt) or not os.path.exists(os.path.join(wt, ".git")):
            continue
        try:
            out = run_cmd(["git", "--no-optional-locks", "status", "--porcelain", "-z", "-uall"], ctx, f"git status {wt}", cwd=wt)
        except RuntimeError as exc:
            found[wt] = f"{wt}: unreadable, {exc}"
            continue
        changed = _changed(out)
        if not changed:
            continue
        if cwds is None:
            cwds = _cwds()
        real = os.path.realpath(wt)
        if any(_inside(c, wt) or _inside(c, real) for c in cwds):
            continue
        mtimes = []
        for rel in changed:
            full = os.path.join(wt, rel)
            while True:  # a deleted file has no mtime: its nearest existing directory's mtime says when it went
                try:
                    mtimes.append(os.lstat(full).st_mtime)
                    break
                except OSError:
                    if full == wt or not full.startswith(wt):
                        break
                    full = os.path.dirname(full)
        newest = max(mtimes, default=None)
        if newest is not None and paths.now() - newest <= quiet_s:
            continue  # written recently: someone, perhaps an in-process subagent, is working here
        n = len(changed)
        quiet = f", quiet {fmt_age(paths.now() - newest)}" if newest is not None else ""
        found[wt] = (f"{wt}: {n} changed {'file' if n == 1 else 'files'}, no process cwd inside, "
                     f"no change in the last {ctx['cfg']['sweep']['stale_output_min']} min{quiet}")
    return found
