"""Whether a continuation of a session of the user's may be started or resumed now.

A continuation works in the worktree that session used. `supervisor.start`, which every start and resume goes through
(first start, restart, crash resume, limit resume, queue drain, `super resume-all`), asks `check` before it starts
anything, so no path can skip it; the foreman asks it too, to leave alone what could not start. Nothing is written.
"""
import contextlib
from pathlib import Path

from orchkit import foreman_job, foreman_projects, foreman_records, paths, statefile, supervisor, supervisor_status

STALE_S = 24 * 3600  # no sign of life for longer: nothing is continued, restarted or resumed
STALE = "no sign of life for over 24 h"
MOVED = "its folder is no longer a linked worktree on the claim's branch: nothing more starts in it"
HOLD, WAIT = "hold", "wait"  # for the user to decide; to be asked again later
# What the record of a continuation says of the session it continues; a later run of it carries these on. `original` is
# the id that session's record has, `left` what it looked like when it was left open at a usage limit.
CARRIED = ("continues", "claim_ts", "branch", "repo", "original", "left")


def logged(sessions: set) -> float:
    """When a transcript of one of these sessions was last written; 0 when there is none."""
    times = [0.0]
    for session in sessions:
        if not supervisor.NAME_RE.fullmatch(str(session)):
            continue
        for path in (paths.home() / ".claude" / "projects").glob(f"*/{session}.jsonl"):
            with contextlib.suppress(OSError):
                times.append(path.stat().st_mtime)
    return max(times)


def holds(repo, tree: Path, branch: str | None) -> bool:
    """Whether work may go on in `tree`: a linked worktree of `repo`, no listed project folder, on `branch`."""
    try:
        found = foreman_job.linked_branch(Path(repo), tree)
    except (foreman_job.JobError, OSError):
        return False
    return found is not None and found == branch and tree.resolve() not in {p.path.resolve() for p in foreman_projects.load()}


def _inside(cwd: str, tree: Path) -> bool:
    """Whether the folder is in the worktree `tree`, not in a worktree nested under it."""
    if not cwd:
        return False
    where = Path(cwd).resolve()
    return where.is_relative_to(tree.resolve()) and ".claude/worktrees/" not in f"{where.relative_to(tree.resolve())}/"


def _left_idle(record: dict, left: dict | None) -> bool:
    """Whether the session continued is still the one left open at its usage limit, and has not gone on since."""
    return bool(left) and record["pid"] == left["pid"] and record.get("limited") in (None, left["mark"]) \
        and logged({record["id"]}) <= left["log"]


def check(run: dict, records: list[dict] | None = None) -> tuple[str, str] | None:
    """(HOLD or WAIT, why) when the continuation `run` may not be started or resumed now; None when it may, or when no
    run of its name is a continuation. `records` are the project's runs, read from the run's registry when not given.

    It may while its folder is a linked worktree on the claim's branch, the job or the session it continues showed a
    sign of life within `STALE_S`, and neither that session nor any other is in the worktree. The session left open at a
    usage limit counts as gone until it goes on."""
    if records is None:
        registry = run.get("registry")
        records = supervisor._records(statefile.load(Path(registry))) if registry else []
    name = run.get("name")
    mine = [r for r in records if r.get("name") == name and r.get("continues")]
    base = run if run.get("continues") else max(mine, key=lambda r: r.get("n", 0), default=None)
    if base is None:
        return None
    tree, session, claimed = Path(run["cwd"]), base["continues"], base.get("claim_ts", 0)
    try:
        if not holds(base.get("repo") or tree, tree, base.get("branch")):
            return HOLD, MOVED
    except foreman_projects.ProjectsError as exc:
        return WAIT, f"the project list cannot be read: {exc}"
    original = {session, base.get("original") or session}
    chain = [run, *(r for r in records
                    if r.get("name") == name or (r.get("continues") == session and r.get("claim_ts") == claimed))]
    sessions = foreman_records.read()
    times = [claimed, *(r.get("ran_at", 0) for r in chain)]
    for found in (sessions[i] for i in original if i in sessions):
        times += [found["started"], found.get("limited", 0)]
    if paths.now() - max(*times, logged(original | {r.get("session_id") for r in chain})) > STALE_S:
        return HOLD, STALE
    own = run.get("pid") if supervisor_status._alive(run) else None
    for record in sessions.values():
        if own and (record["pid"] == own or record["id"] == run.get("session_id")):
            continue
        if not foreman_records.alive(record):
            continue
        if record["id"] in original:
            if not _left_idle(record, base.get("left")):
                return WAIT, "the session it continues is open"
        elif _inside(record["cwd"], tree):
            return WAIT, "another session is in its worktree"
    if any(r.get("name") != name and r.get("cwd") and Path(r["cwd"]).resolve() == tree.resolve()
           and supervisor_status._alive(r) for r in records):
        return WAIT, "another run is in its worktree"
    return None
