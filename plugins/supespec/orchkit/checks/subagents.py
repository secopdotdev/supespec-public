"""Orphaned subagents: unfinished depth-2+ agents whose parent agent already finished.

An agent of a live session is flagged when its `spawnDepth` is 2 or more, it has no
`finished: true` (nor `stoppedByUser: true`, the operator's own stop), and its parent agent's meta
says `finished: true` and was last written more than `stuck_wait_min` ago. A depth-1 child of the live session is never flagged. Missing or malformed
meta is skipped.
"""

import glob
import os
from pathlib import Path

from orchkit import census, paths
from orchkit.checks import Entity, Finding, fmt_age

NAME = "subagents"
LABEL = "subagent"
TIERED = True


def _depth(meta) -> int | None:
    d = meta.get("spawnDepth")
    return d if isinstance(d, int) and not isinstance(d, bool) else None


def run(ctx) -> dict:
    limit = ctx["cfg"]["sweep"]["stuck_wait_min"] * 60
    now = paths.now()
    found = {}
    for s in census.sessions(ctx):
        if not s.session_id:
            continue
        pattern = str(paths.home() / ".claude" / "projects" / "*" / s.session_id / "subagents" / "agent-*.meta.json")
        for raw in sorted(glob.glob(pattern)):
            path = Path(raw)
            session_dir = path.parent.parent
            agent_id = path.name[len("agent-"):-len(".meta.json")]
            meta = census.agent_meta(session_dir, agent_id)
            if not meta or meta.get("finished") is True or meta.get("stoppedByUser") is True:
                continue  # `stoppedByUser` is how a live meta records an agent the operator stopped
            depth, parent_id = _depth(meta), meta.get("parentAgentId")
            if depth is None or depth < 2 or not isinstance(parent_id, str):
                continue
            parent = census.agent_meta(session_dir, parent_id)
            if not parent or parent.get("finished") is not True:
                continue
            try:
                mtime = os.stat(session_dir / "subagents" / f"agent-{parent_id}.meta.json").st_mtime
            except OSError:
                continue
            age = now - mtime
            if age <= limit:
                continue
            att = census.Attribution(
                project=s.project, session_name=s.name, session_id=s.session_id, owner_pid=s.pid,
                origin_pid=s.pid, origin_session_id=s.session_id, launcher_agent=agent_id,
                parent_agent=parent_id, spawn_depth=depth, launcher_finished=True)
            text = f"agent {agent_id} depth {depth} unfinished, parent {parent_id} finished"
            shown = f"{fmt_age(age)} {text} (session {s.name or s.pid})"
            found[agent_id] = Finding(text, shown, Entity("F3", agent_id, int(mtime), age, att, text))
    return found
