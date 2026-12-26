"""Harness shells whose subtree sits idle, blocked reading an input nobody will write.

A harness shell has fd 1 or 2 on a `tasks/b*.output`. Its subtree's cpu ticks are summed twice with
one pause between (one pause per sweep for every shell); an unchanged sum, no `claude` process in the
subtree, and a leaf blocked in a read on a stdin that is not `/dev/null` (and not a pipe a live
writer in the subtree still holds) means the shell waits for input that cannot come. The shell's age
comes from its start ticks, never from session timestamps.
"""

import os
import time
from pathlib import Path

from orchkit import census, paths
from orchkit.checks import LINE_MAX, SHELLS, Entity, Finding, fmt_age, processes

NAME = "blocked_shell"
LABEL = "blocked"
TIERED = True
SAMPLE_GAP_S = 2.0
RESERVE_S = 1.0  # same as sweep.RESERVE_S (not imported: sweep imports this module)
BLOCKED_WCHAN = {"anon_pipe_read", "pipe_read", "unix_stream_read_generic", "sk_wait_data",
                 "n_tty_read", "tty_read"}


def _pause(seconds):
    time.sleep(seconds)


def _is_task_output(target: str) -> bool:
    p = Path(target.removesuffix(" (deleted)"))
    return p.parent.name == "tasks" and p.name.startswith("b") and p.name.endswith(".output")


def _link(pid, fd):
    try:
        return os.readlink(paths.proc_dir() / str(pid) / "fd" / str(fd))
    except OSError:
        return None


def _subtree(root, children) -> list[int]:
    out, todo = [], [root]
    while todo:
        pid = todo.pop()
        out.append(pid)
        todo.extend(children.get(pid, ()))
    return sorted(out)


def _ticks(pids) -> int | None:
    """utime+stime summed over pids, or None when any of them vanished while being read."""
    total = 0
    for pid in pids:
        try:
            text = (paths.proc_dir() / str(pid) / "stat").read_text(errors="replace")
            rest = text.rsplit(")", 1)[1].split()
            total += int(rest[14 - 3]) + int(rest[15 - 3])
        except (OSError, ValueError, IndexError):
            return None
    return total


def _wchan(pid) -> str | None:
    try:
        return (paths.proc_dir() / str(pid) / "wchan").read_text(errors="replace").strip()
    except OSError:
        return None


def _blocked_leaf(subtree, children, procs) -> str | None:
    """Name of a leaf that is blocked reading a stdin nobody in the subtree can write, else None."""
    for pid in subtree:
        if children.get(pid):
            continue
        if _wchan(pid) not in BLOCKED_WCHAN:
            continue
        stdin = _link(pid, 0)
        if stdin is None or stdin == "/dev/null":
            continue
        if stdin.startswith("pipe:") and any(
                other != pid and any(_link(other, fd) == stdin for fd in (1, 2))
                for other in subtree):
            continue  # a producer in the subtree still holds the write end
        return os.path.basename(procs[pid]["argv"][0]) if pid in procs else str(pid)
    return None


def run(ctx) -> dict:
    limit = ctx["cfg"]["sweep"]["blocked_min"] * 60
    procs = {p["pid"]: p for p in processes()}
    children: dict[int, list[int]] = {}
    for p in procs.values():
        children.setdefault(p["ppid"], []).append(p["pid"])
    candidates = []
    for pid, proc in sorted(procs.items()):
        if os.path.basename(proc["argv"][0]).lstrip("-") not in SHELLS or proc["age_s"] <= limit:
            continue
        if not any((t := _link(pid, fd)) is not None and _is_task_output(t) for fd in (1, 2)):
            continue
        tree = _subtree(pid, children)
        if any(os.path.basename(procs[q]["argv"][0]) == "claude" for q in tree if q in procs):
            continue
        candidates.append((pid, tree, _ticks(tree)))
    if not candidates:
        return {}
    if ctx["remaining"]() < SAMPLE_GAP_S + RESERVE_S:
        return {"blocked_shell": "skipped: too little budget"}
    _pause(SAMPLE_GAP_S)
    found = {}
    for pid, tree, before in candidates:
        if before is None or _ticks(tree) != before:
            continue
        leaf = _blocked_leaf(tree, children, procs)
        if leaf is None:
            continue
        proc = procs[pid]
        text = " ".join(proc["argv"])[:LINE_MAX]
        att = census.attribute(pid, ctx)
        try:
            start = paths.start_ticks(pid)
        except (OSError, ValueError, IndexError):
            continue  # exited while being read
        shown = f"{fmt_age(proc['age_s'])} blocked on {leaf} stdin {text}"
        found[str(pid)] = Finding(text, shown, Entity("F1", pid, start, proc["age_s"], att, text))
    return found
