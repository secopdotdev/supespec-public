"""Session census and attribution: which live Claude session owns a process.

`sessions(ctx)` lists live sessions from `claude agents --json`; when that fails it falls back to
`~/.claude/sessions/*.json` (never the `.key` files), keeping only records whose pid is alive and
whose `procStart` equals field 22 of the pid's stat. `attribute(pid, ctx)` names the owner of a
process. The only environ keys it reads are `CLAUDE_PID` and `CLAUDE_CODE_SESSION_ID`; every other
key, the messaging token included, is dropped while parsing and never stored or printed.
Nothing here signals a process.

Verified 2026-11-16 on the live machine: `claude agents --json` prints a list of objects with the
keys `pid, cwd, kind, startedAt, sessionId, name, status` only (no `procStart`, no socket path), so
each listed pid is checked against /proc and enriched from `~/.claude/sessions/<pid>.json` when
that record's `procStart` matches. Launcher hypothesis (a background task id, the `b*.output`
name under `/tmp/claude-$UID/<slug>/<sessionId>/tasks/`, appears in the launching agent's
transcript): confirmed on 40 task outputs. The id appears in a `subagents/agent-*.jsonl`
transcript for 11 of them (the launcher was a subagent) and in the session's own main transcript
for 26 (the launcher was the session itself, so `launcher_agent` stays None there).
"""

import json
import os
from dataclasses import dataclass
from pathlib import Path

from orchkit import paths
from orchkit.checks import run_cmd

ENV_KEYS = (b"CLAUDE_PID", b"CLAUDE_CODE_SESSION_ID")
TRANSCRIPT_FILES_MAX = 200


@dataclass(frozen=True)
class Session:
    pid: int
    proc_start: int
    session_id: str | None
    name: str | None
    cwd: str | None
    kind: str | None
    status: str | None
    waiting_for: str | None
    status_at: int | None
    socket_path: str | None
    project: str | None
    name_unique: bool
    permission_mode: str | None = None  # `permissionMode` when the record carries it; none of today's records do


@dataclass(frozen=True)
class Attribution:
    project: str | None = None
    session_name: str | None = None
    session_id: str | None = None
    owner_pid: int | None = None
    origin_pid: int | None = None
    origin_session_id: str | None = None
    output: str | None = None
    launcher_agent: str | None = None
    parent_agent: str | None = None
    spawn_depth: int | None = None
    launcher_finished: bool | None = None

    def owned(self) -> bool:
        return self.owner_pid is not None


def _cache(ctx) -> dict:
    return ctx.setdefault("cache", {})


def _common_root(d, g) -> str | None:
    """For a worktree's `.git` file, the main repo root (parent of the common dir); None otherwise."""
    try:
        if not g.is_file():
            return None
        text = g.read_text().strip()
        if not text.startswith("gitdir:"):
            return None
        gitdir = d / text[len("gitdir:"):].strip()  # an absolute path wins the join
        common = gitdir / (gitdir / "commondir").read_text().strip()
        common = Path(os.path.normpath(common))
        # Only a `.git` common dir names a main checkout. A bare repo, a separate
        # git dir elsewhere or a non-standard commondir has no checkout root, so the worktree stands alone.
        # A `.git` common dir's parent is what `git worktree list` reports as the main worktree, even for a
        # `--separate-git-dir=<x>/.git` target: git cannot tell the two layouts apart, so neither do we.
        return str(common.parent) if common.name == ".git" else None
    except (OSError, ValueError):
        return None


def _project(cwd) -> str | None:
    """The project of cwd: its nearest ancestor holding `.git`, else cwd itself.

    A linked worktree (`.git` is a `gitdir:` file) maps to its main checkout, one project.
    """
    if not cwd:
        return None
    start = Path(cwd)
    for d in (start, *start.parents):
        try:
            g = d / ".git"
            if g.exists():
                return _common_root(d, g) or str(d)
        except OSError:
            break
    return str(start)


def _int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _live_ticks(pid) -> int | None:
    """Start ticks of a live pid, else None (absent, or vanished while being read)."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return None
    if not paths.pid_alive(pid):
        return None
    try:
        return paths.start_ticks(pid)
    except (OSError, ValueError, IndexError):
        return None


def _claude_bin(ctx) -> str:
    if ctx.get("claude_bin"):
        return str(ctx["claude_bin"])
    try:
        return str(ctx["cfg"]["supervisor"]["claude_bin"])
    except (KeyError, TypeError):
        return "claude"


def _session_files() -> dict[int, dict]:
    """Records of `~/.claude/sessions/*.json` by pid; the `.key` files are never opened."""
    found = {}
    folder = paths.home() / ".claude" / "sessions"
    try:
        names = sorted(p for p in folder.glob("*.json") if p.is_file())
    except OSError:
        return found
    for path in names:
        try:
            rec = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(rec, dict) and isinstance(rec.get("pid"), int):
            found[rec["pid"]] = rec
    return found


def _mode(rec: dict, extra: dict) -> str | None:
    """The receiver's permission mode; two sources that disagree give `conflict`, which no caller trusts."""
    modes = {m for m in (rec.get("permissionMode"), extra.get("permissionMode")) if isinstance(m, str)}
    return modes.pop() if len(modes) == 1 else ("conflict" if modes else None)


def _build(rec: dict, ticks: int, extra: dict | None) -> Session:
    extra = extra or {}

    def pick(key):
        return rec[key] if rec.get(key) is not None else extra.get(key)

    cwd = pick("cwd")
    return Session(
        pid=rec["pid"], proc_start=ticks, session_id=pick("sessionId"), name=pick("name"),
        cwd=cwd, kind=pick("kind"), status=pick("status"), waiting_for=pick("waitingFor"),
        status_at=pick("statusUpdatedAt"), socket_path=pick("messagingSocketPath"),
        project=_project(cwd), name_unique=True, permission_mode=_mode(rec, extra))


def _from_agents(ctx) -> list[Session] | None:
    try:
        text = run_cmd([_claude_bin(ctx), "agents", "--json"], ctx, "claude agents")
        data = json.loads(text)
    except (RuntimeError, ValueError):
        return None
    if not isinstance(data, list):
        return None
    files = _session_files()
    out = []
    for rec in data:
        if not isinstance(rec, dict) or not isinstance(rec.get("pid"), int):
            continue
        ticks = _live_ticks(rec["pid"])
        if ticks is None:
            continue
        extra = files.get(rec["pid"])
        if extra is not None and _int(extra.get("procStart")) != ticks:
            extra = None
        out.append(_build(rec, ticks, extra))
    return out


def _from_files() -> list[Session]:
    out = []
    for pid, rec in _session_files().items():
        ticks = _live_ticks(pid)
        if ticks is None or _int(rec.get("procStart")) != ticks:
            continue
        out.append(_build(rec, ticks, None))
    return out


def sessions(ctx) -> list[Session]:
    """Live sessions, cached in `ctx["cache"]`; each name is marked unique or duplicated."""
    cache = _cache(ctx)
    if "sessions" in cache:
        return cache["sessions"]
    found = _from_agents(ctx)
    if found is None:
        found = _from_files()
    counts: dict = {}
    for s in found:
        counts[s.name] = counts.get(s.name, 0) + 1
    result = [Session(**{**s.__dict__, "name_unique": s.name is not None and counts[s.name] == 1})
              for s in sorted(found, key=lambda s: s.pid)]
    cache["sessions"] = result
    return result


def fd_index(ctx) -> dict[str, list[int]]:
    """Open fd target to the pids holding it, for processes of the current uid."""
    cache = _cache(ctx)
    if "fd_index" in cache:
        return cache["fd_index"]
    index: dict[str, list[int]] = {}
    me = paths.uid()
    try:
        entries = sorted((e for e in paths.proc_dir().iterdir() if e.name.isdigit()),
                         key=lambda e: int(e.name))
    except OSError:
        entries = []
    for entry in entries:
        try:
            if entry.stat().st_uid != me:
                continue
            names = os.listdir(entry / "fd")
        except OSError:
            continue  # exited while being read
        for name in names:
            try:
                target = os.readlink(entry / "fd" / name)
            except OSError:
                continue
            holders = index.setdefault(target, [])
            if int(entry.name) not in holders:
                holders.append(int(entry.name))
    cache["fd_index"] = index
    return index


def _origin(pid: int) -> tuple[int | None, str | None]:
    """(CLAUDE_PID, CLAUDE_CODE_SESSION_ID) of pid; every other environ key is discarded."""
    try:
        raw = (paths.proc_dir() / str(pid) / "environ").read_bytes()
    except OSError:
        return None, None
    values = {}
    for item in raw.split(b"\0"):
        key, sep, value = item.partition(b"=")
        if sep and key in ENV_KEYS:
            values[key] = value.decode(errors="replace")
    return _int(values.get(b"CLAUDE_PID")), values.get(b"CLAUDE_CODE_SESSION_ID")


def _origin_is_live(origin_pid, pid, ctx) -> bool:
    if origin_pid is None:
        return False
    origin_ticks = next((s.proc_start for s in sessions(ctx) if s.pid == origin_pid), None)
    if origin_ticks is None:
        origin_ticks = _live_ticks(origin_pid)
    if origin_ticks is None:
        return False
    try:
        own = paths.start_ticks(pid)
    except (OSError, ValueError, IndexError):
        return False
    return origin_ticks <= own  # a parent never starts after its child: later means a reused pid


def origin_live(pid, ctx) -> bool:
    """True when the claude pid named in pid's environ is still the process that started it."""
    return _origin_is_live(_origin(pid)[0], pid, ctx)


def _task_output(pid: int, ctx) -> str | None:
    """The `.../tasks/<id>.output` path this pid holds open, if any."""
    for raw, pids in sorted(fd_index(ctx).items()):
        target = raw.removesuffix(" (deleted)")  # the output file may be deleted while held open
        if pid in pids and target.endswith(".output") and Path(target).parent.name == "tasks":
            return target
    return None


def agent_meta(session_dir, agent_id) -> dict | None:
    """`<session_dir>/subagents/agent-<id>.meta.json` as a dict, or None when absent or malformed."""
    try:
        data = json.loads((Path(session_dir) / "subagents" / f"agent-{agent_id}.meta.json").read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _first_seen(path: Path, needle: str) -> str | None:
    """Timestamp of the first transcript line that holds needle ("" when it has none), else None."""
    try:
        with open(path, errors="replace") as fh:
            for line in fh:
                if needle not in line:
                    continue
                try:
                    stamp = json.loads(line).get("timestamp")
                except (ValueError, AttributeError):
                    stamp = None
                return stamp if isinstance(stamp, str) else ""
    except OSError:
        return None
    return None


def _launcher(output: str) -> tuple[str | None, dict | None]:
    """The subagent transcript that saw this task id first, and its meta."""
    out = Path(output)
    session_dir = paths.home() / ".claude" / "projects" / out.parent.parent.parent.name / out.parent.parent.name
    folder = session_dir / "subagents"
    try:
        files = []
        for p in folder.glob("agent-*.jsonl"):
            try:
                files.append((p.stat().st_mtime, p))
            except OSError:
                continue
    except OSError:
        return None, None
    files.sort(key=lambda item: item[0], reverse=True)
    best = None
    for _mtime, path in files[:TRANSCRIPT_FILES_MAX]:
        stamp = _first_seen(path, out.stem)
        if stamp is None:
            continue
        if best is None or (stamp or "~") < (best[0] or "~"):
            best = (stamp, path)
    if best is None:
        return None, None
    agent_id = best[1].name[len("agent-"):-len(".jsonl")]
    return agent_id, agent_meta(session_dir, agent_id)


def attribute(pid, ctx) -> Attribution:
    """Who owns pid: the owning session, the origin from environ, the output path and its launcher."""
    live = sessions(ctx)
    by_pid = {s.pid: s for s in live}
    origin_pid, origin_sid = _origin(pid)
    output = _task_output(pid, ctx)
    owner = None
    if _origin_is_live(origin_pid, pid, ctx):
        owner = origin_pid
    elif output is not None:
        sid = Path(output).parent.parent.name
        match = [s for s in live if s.session_id == sid]
        if len(match) == 1:
            owner = match[0].pid
    session = by_pid.get(owner)
    project = session.project if session else None
    if project is None:
        try:
            project = _project(os.readlink(paths.proc_dir() / str(pid) / "cwd"))
        except OSError:
            pass
    launcher, meta = (None, None)
    if output is not None:
        launcher, meta = _launcher(output)
    meta = meta or {}
    finished = meta.get("finished")
    depth = meta.get("spawnDepth")
    return Attribution(
        project=project,
        session_name=session.name if session else None,
        session_id=session.session_id if session else origin_sid,
        owner_pid=owner, origin_pid=origin_pid, origin_session_id=origin_sid, output=output,
        launcher_agent=launcher,
        parent_agent=meta.get("parentAgentId") if isinstance(meta.get("parentAgentId"), str) else None,
        spawn_depth=depth if isinstance(depth, int) and not isinstance(depth, bool) else None,
        launcher_finished=finished if isinstance(finished, bool) else None)
