"""Live sessions that need the operator: waiting on an answer, or busy with nothing moving.

Informational: no entity, no relay. A session whose registry status is `shell` is never flagged
(its timer resets on our own warnings). `busy` is flagged only when the transcript is older than
`stalled_min` and the cpu ticks of the session's subtree did not advance since the previous sweep.
"""

import glob
import os

from orchkit import census, paths
from orchkit.checks import Finding, fmt_age

NAME = "sessions"
LABEL = "session"


def _seconds(stamp, now) -> float | None:
    """Registry stamps are epoch milliseconds; a value far above `now` is read that way."""
    if not isinstance(stamp, (int, float)) or isinstance(stamp, bool):
        return None
    return stamp / 1000 if stamp > now * 10 else float(stamp)


def _transcript_mtime(session_id) -> float | None:
    if not session_id:
        return None
    found = []
    for path in glob.glob(str(paths.home() / ".claude" / "projects" / "*" / f"{session_id}.jsonl")):
        try:
            found.append(os.stat(path).st_mtime)
        except OSError:
            continue
    return max(found) if found else None


def _tick_total(root) -> int | None:
    """utime+stime summed over root and its descendants; None when root is unreadable."""
    children: dict[int, list[int]] = {}
    base = paths.proc_dir()
    try:
        entries = [e for e in base.iterdir() if e.name.isdigit()]
    except OSError:
        return None
    stats = {}
    for entry in entries:
        try:
            rest = (entry / "stat").read_text(errors="replace").rsplit(")", 1)[1].split()
            stats[int(entry.name)] = (int(rest[1]), int(rest[14 - 3]) + int(rest[15 - 3]))
        except (OSError, ValueError, IndexError):
            continue  # exited while being read
    if root not in stats:
        return None
    for pid, (ppid, _t) in stats.items():
        children.setdefault(ppid, []).append(pid)
    total, todo, seen = 0, [root], set()
    while todo:
        pid = todo.pop()
        if pid in seen or pid not in stats:
            continue
        seen.add(pid)
        total += stats[pid][1]
        todo.extend(children.get(pid, ()))
    return total


def run(ctx) -> dict:
    sweep = ctx["cfg"]["sweep"]
    now = paths.now()
    prev = ctx["meta"].get("session_ticks")
    prev = prev if isinstance(prev, dict) else {}
    current = {}
    found = {}
    for s in census.sessions(ctx):
        who = s.name or str(s.pid)
        at = _seconds(s.status_at, now)
        if s.waiting_for and at is not None and now - at > sweep["waiting_min"] * 60:
            wait = " ".join(str(s.waiting_for).split())[:80]
            found[str(s.pid)] = Finding(f"{who} needs the operator: waiting for {wait}",
                                        f"{fmt_age(now - at)} {who} needs the operator: waiting for {wait}")
            continue
        if s.status != "busy":
            continue
        key = f"{s.pid}:{s.proc_start}"
        total = _tick_total(s.pid)
        if total is None:
            continue
        current[key] = total
        mtime = _transcript_mtime(s.session_id)
        if mtime is None or now - mtime <= sweep["stalled_min"] * 60 or prev.get(key) != total:
            continue
        found[str(s.pid)] = Finding(
            f"{who} busy but stalled", f"{fmt_age(now - mtime)} {who} busy but stalled: no transcript or cpu activity")
    ctx["meta"]["session_ticks"] = current
    return found

