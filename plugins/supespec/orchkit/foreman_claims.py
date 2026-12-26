"""Who holds a plan of a foreman run: the claim is taken before a session is started or resumed.

The rule is enforced by `take_for_start`, which `supervisor.start` calls for every session. `guard` runs early in a
pass: it takes the claim for each run that has or may get a session, and holds the run when another live session has it.
`settle` runs after the watch tick: it moves the claim to the session that is there now and drops the claims no session
needs. Neither ends a session.
"""
import os
import sys
from pathlib import Path

from orchkit import foreman_batch, gate, paths, progress_claims, statefile, supervisor, supervisor_status

REASON = "claimed by another session"
# A run in one of these can be given a session.
STARTABLE = ("running", "queued", *supervisor_status.RESUMABLE)


def _named(records: list, ready: dict) -> dict:
    """{name: (the plans its session holds, the session ids it may take them from)}, for the names that have plans. A
    record `super launch` wrote names none, so a name keeps those of its earlier records. A landing run (`lands`) holds
    the still ready plans of its last record that names any, taken from the sessions that readied them; while it is
    going they are no other run's. A triage run (`triage`) holds the held plans it looks at, a ready job (`filling`) those
    it fills in."""
    plans: dict = {}
    lands: dict = {}
    looks: dict = {}
    for record in sorted(records, key=lambda r: r.get("n", 0)):
        plans.setdefault(record.get("name"), {}).update(dict.fromkeys(record.get("plans") or ()))
        if record.get("triage") or record.get("filling"):
            looks[record.get("name")] = record.get("triage") or record["filling"]
        if record.get("lands"):
            lands[record.get("name")] = [p for p in record["lands"] if p in ready and not ready[p].get("failed") or p in record.get("built", ())]
    landing = {p for name, idents in lands.items()
               if (supervisor_status._newest(records, name) or {}).get("status") in STARTABLE for p in idents}
    named = {}
    for name, idents in plans.items():
        sessions = {r.get("session_id") for r in records if r.get("name") == name}
        sessions |= {ready[p]["session"] for p in lands.get(name, ()) if p in ready}
        idents = lands[name] if name in lands else looks.get(name) or [p for p in idents if p not in landing]
        if idents:
            named[name] = (list(idents), sessions)
    return named


def _runs(cfg) -> list:
    """(newest record of the name, its plans, its session ids) of every foreman run."""
    records = supervisor.load_runs(cfg)
    ready = foreman_batch.read(supervisor._registry(cfg).parent)
    return [(supervisor_status._newest(records, name), *held) for name, held in _named(records, ready).items()]


def take(ctx: dict, worktree: Path, idents: list, pid: int, ticks: int, session: str, ours=()) -> str | None:
    """Claim every plan for the session. The first one another live session holds, with nothing left claimed by this
    process; None when all are taken."""
    for ident in idents:
        if not progress_claims.claim_for(ctx, worktree, ident, pid, ticks, session, ours):
            drop(ctx, idents)
            return ident
    return None


def take_for_start(run: dict, pid: int, ticks: int) -> str | None:
    """`take` for the record about to be started, in the project whose registry it is in; None for a run the foreman
    did not start. A plan of a landed record is finished and needs no claim."""
    registry = Path(run["registry"]) if run.get("registry") else None
    records = supervisor._records(statefile.load(registry)) if registry else []
    mine = [r for r in records if r.get("name") == run["name"]]
    ready = foreman_batch.read(registry.parent) if registry else {}
    idents, sessions = _named([*mine, run], ready).get(run["name"], ([], set()))
    landed = {p for r in mine if r.get("landed") for p in r.get("plans") or ()}
    idents = [p for p in idents if p not in landed]
    if not idents:
        return None
    # A foreman record with no registry raises here: it must not start unclaimed.
    ctx = {"state_dir": Path(run["registry"]).parent}
    return take(ctx, Path(run["cwd"]), idents, pid, ticks, run["session_id"], sessions)


def drop(ctx: dict, idents: list) -> None:
    """Remove the claims this process took for a session that is not there."""
    for ident in idents:
        progress_claims.unclaim(ctx, ident, os.getpid())


def hold(cfg, run: dict) -> None:
    if run.get("status") == "queued":
        gate.drop(supervisor._registry(cfg), run["name"], run.get("n"))
    supervisor.update_run(cfg, run["name"], status="held", reason=REASON)


def _take_for(ctx, root: Path, run: dict, idents: list, sessions: set) -> str | None:
    if supervisor_status._alive(run):
        pid, ticks = run["pid"], run["start_ticks"]
    else:
        pid, ticks = os.getpid(), paths.start_ticks(os.getpid())
    worktree = Path(str(run.get("cwd", "")))
    return take(ctx, worktree if worktree.is_dir() else root, idents, pid, ticks, run.get("session_id"), sessions)


def guard(ctx: dict, root: Path, done: set) -> None:
    for run, plans, sessions in _runs(ctx["cfg"]):
        alive = supervisor_status._alive(run)
        if run.get("landed") or not (run.get("status") in STARTABLE or (alive and run.get("status") == "parked")):
            continue
        if not alive and run.get("status") == "running" \
                and supervisor_status.classify(ctx["cfg"], run)[0] not in supervisor_status.RESUMABLE:
            continue  # it ended and nothing resumes it
        if _take_for(ctx, root, run, [p for p in plans if p not in done], sessions):
            hold(ctx["cfg"], run)


def settle(ctx: dict, root: Path, done: set) -> None:
    for run, plans, sessions in _runs(ctx["cfg"]):
        idents = [p for p in plans if p not in done]
        if supervisor_status._alive(run):
            if run.get("landed") or run.get("status") not in (*STARTABLE, "parked"):
                continue
            if _take_for(ctx, root, run, idents, sessions):
                hold(ctx["cfg"], run)  # it took its claim to start: the session is left running
        elif run.get("status") != "queued":
            drop(ctx, idents)


def load_state(path) -> dict:
    """A state file of the foreman's own. A damaged one is moved aside and read as empty."""
    try:
        return statefile.load(path)
    except statefile.StateCorrupt as exc:
        os.replace(path, f"{path}.damaged")
        print(f"orchkit: foreman: moved aside, starting it again: {exc}", file=sys.stderr)
        return {}
