"""`orchkit super tick --all-projects`: the foreman, a script that starts one visible session per open plan.

For each listed project, in priority order: close the runs whose plan has landed (it is in the done record on the
fetched integration branch), the usual watch tick over the others, then at most one session: one plan, or several small ones of one area. The standing plan S waits until
nothing else in the project is open. No model runs here. A project has `max_plans` sessions going at most, and a plan
starts only when its `Touches` overlap those of no plan being worked on, another session's claim included; with no
`Touches` on either side it runs alone. A plan with `urgent: yes` in its front matter is picked first. A run that ended
with its plan still open is started again, twice at most while no task closes; a held one is not. A plan whose open
tasks all wait on the user is not started, and the claim is taken before any start (`foreman_claims.py`). The record is saved before the session starts, so a
tick killed in between cannot start it twice. A project whose `[post_merge] steps` hold nothing but clean-up steps gets
no new session that would land: none from the pick (a restart of an ended run included), no continuation and no landing
session, since none could check what it lands. Triage and runs already going are not held back.

The user gets one line, once, per event, on stdout and in `foreman.log`: `DONE <project> <ID>`,
`HELD <project> <ID> <why>`, `WAITING <project> <ID> <question>`.

In a project with `land = "batch"` a plan job stops at `super ready` (`foreman_batch.py`). While no landing session is
going, one is started on the ready plans: their idle sessions are closed and it takes their claims. A plan whose branch
moved, whose session still works or which another session claims is left out, and so is one sharing a branch with a plan
that is not ready. A landing session with a live process, parked or not, keeps a second one from starting.

A plan claimed by a session the foreman did not start (one the user opened) is left alone while that claim lives. Once
it is dead, and no record (`foreman_records.py`) shows the session or another one still in its worktree, one visible
session continues the plan in that worktree; no branch is made. A session its record marks `limited` is continued the
same way after the reset, unless the mark goes first. Only a phone or remote-controlled session that no starter launched
is continued, only in a linked worktree that is still on the claim's branch (never a main checkout or a listed project
folder), and only within 24 h of its last sign of life. Its restarts and resumes pass the same check, made where every
session is started (`foreman_eligible.py`).

The first time a plan is held, one triage session looks at it (`templates/triage.md`): it splits the plan, reorders it
or asks the user one question. It counts at the start gate, not toward `max_plans`, and the pick does not wait for it.

A plan is picked fresh only when it is ready (`progress_read.unready`): its Touches filled and a `Check:` line for each
open Core task. With fewer than three ready plans, one job per project (`templates/ready.md`) fills in the next ones
with `progress fill`; like a triage it takes their claims and counts at the start gate only, and it is given the same
tasks once, after which a plan still unready is said (NOTREADY). A plan already begun (a restart or a continuation)
is not asked for this again, except the standing plan `S`, whose run never ends for good. A page with a `**Parked`
line in its header gets no new session of any kind.

While any run is at a usage limit (`foreman_limit.py`), no watch tick runs and nothing starts, in any project.
"""
import contextlib
import hashlib
import os
import sys
from pathlib import Path

from orchkit import BROKEN, OK, foreman_batch, foreman_claims, foreman_eligible, foreman_job, foreman_limit, foreman_projects
from orchkit import foreman_records, gate, paths, progress_claims
from orchkit import progress_read as pr
from orchkit import config, limits, progress_index as pi, progress_tick, statefile, supervisor, supervisor_status
from orchkit import parallel, progress_sync, supervisor_watch

MODEL, EFFORT = "sonnet", "medium"
# A run in one of these still has, or will get, a session.
GOING = ("running", "stopping", "queued", *supervisor_status.RESUMABLE)
# A run in one of these waits for the user; `super launch --release` starts it again.
STUCK = ("held", "blocked", "broken", "stopped-budget", "parked")
RESTARTS = 2  # starts again of a run that closed no task, then the plan is held
READY_AHEAD = 3  # ready plans a project should have waiting
UNREADABLE = "its job record cannot be read: its window stays open"


class _Fetched(pr.Source):
    """The integration branch as last fetched, and nothing from a working tree or the local branch."""

    def _ref(self) -> str:
        return f"origin/{self.cfg['project']['integration_branch']}"

    def shared(self, rel: str) -> str | None:
        return self._at_ref(rel)


def lock_path():
    """One pass at a time on this machine; `statefile` adds `.lock`."""
    return paths.home() / ".local" / "state" / "supespec" / "foreman"


def log_path():
    return lock_path().with_name("foreman.log")


def _say(project, kind: str, ident: str, detail: str = "", once: str | None = None) -> None:
    """Print and log one line, once per (project, kind, plan, `once`): the key is saved before the line goes out."""
    line = supervisor_watch._plain(f"{kind} {project.path.name} {ident} {detail}")[:supervisor_watch.LINE_MAX]
    store = lock_path().with_name("foreman-told.json")
    data = foreman_claims.load_state(store)
    key = f"{project.path}|{kind}|{ident}|{detail if once is None else once}"
    if key in data:
        return
    data[key] = paths.now()
    statefile.save(store, data)
    with open(log_path(), "a", encoding="utf-8") as handle:
        handle.write(line + "\n")
    print(line, flush=True)


def _going(run: dict) -> bool:
    return run.get("status") in GOING or (run.get("status") != "parked" and supervisor_status._alive(run))


def _claimed(ctx: dict, root):
    claims = progress_claims.Claims(ctx, root)
    return lambda ident: claims.doing(ident) is not None or claims.claimed(ident)


def _holders(records: list[dict]) -> dict[str, dict]:
    """{plan ID: newest run of the name that last held it}. A record `super launch` wrote names no plans, so a name
    keeps the plans of its earlier records."""
    plans: dict = {}
    for record in records:
        plans.setdefault(record.get("name"), {}).update(dict.fromkeys(record.get("plans") or ()))
    owner = {ident: record.get("name") for record in records for ident in plans[record.get("name")]}
    return {ident: supervisor_status._newest(records, name) for ident, name in owner.items()}


def _close_landed(project, ctx: dict) -> None:
    """Say DONE for each plan of a run that is in the done record, and end a run whose plans all are. A missing row alone
    lands nothing. A run with subagents or a test run listed is left until they end; a live session then gets one timer
    period to finish its report."""
    cfg = ctx["cfg"]
    holders = _holders(supervisor.load_runs(cfg))
    if any(not run.get("landed") for run in holders.values()):
        try:
            foreman_job._git(project.path, "fetch", "origin")
        except foreman_job.JobError as exc:
            print(f"orchkit: foreman: {exc}", file=sys.stderr)
    fetched = _Fetched(ctx, project.path)
    done = fetched.done_ids()
    listed = {row.id for row in pr.Source(ctx, project.path).index()}
    try:
        listed |= {row.id for row in fetched.index()}
    except pr._Stop:
        pass
    runs: dict = {}
    for ident, run in holders.items():
        runs.setdefault((run["name"], run.get("n")), (run, []))[1].append(ident)
    for run, plans in runs.values():
        for ident in plans:
            if ident in done:
                _say(project, "DONE", ident)
            elif ident not in listed and not run.get("landed"):
                _say(project, "HELD", ident, "gone from the index with no done record: its run is left as it is")
        if run.get("landed") or not all(ident in done for ident in plans):
            continue
        alive = supervisor_status._alive(run)
        busy = supervisor.live_work(run) if alive else False
        if busy is None:  # it may still have live work
            _say(project, "HELD", plans[0], UNREADABLE, once=str(run.get("n")))
            continue
        seen = run.get("landed_at")
        if seen is None or busy:  # the period for the report starts when the work has ended
            seen = paths.now()
            supervisor.update_run(cfg, run["name"], landed_at=seen)
        if busy or (run.get("status") == "running" and alive
                    and paths.now() - seen < limits.load()["timer_minutes"] * 60):
            continue
        supervisor.close_window(run)
        if run.get("status") == "queued":
            gate.drop(supervisor._registry(cfg), run["name"], run.get("n"))
        supervisor.update_run(cfg, run["name"], status="done", landed=True)


def _question(project, row, run: dict | None) -> str:
    return _asked(project, row, run) or f"see {row.path}"


def _asked(project, row, run: dict | None) -> str | None:
    """The first waiting question of the plan, read from the run's worktree when there is one."""
    for root in ([Path(run["cwd"])] if run else []) + [project.path]:
        try:
            text = pr._working(root, row.path)
            for task in pi.read_plan(text).tasks if text else ():
                if task.state.kind != "waiting":
                    continue
                section = pi.task_section(text, int(task.id.partition(".")[2]))
                for line in section.splitlines():
                    if line.startswith(progress_tick.WAITING):
                        return line[len(progress_tick.WAITING):].split(" Pick: ", 1)[0].strip()
        except (pr._Stop, pr.PageError, ValueError):
            continue
    return None


def _tell(project, rows: list, records: list[dict]) -> None:
    holders = _holders(records)
    looked = {ident for record in records for ident in record.get("triage") or ()}
    for row in rows:
        run = holders.get(row.id)
        if row.state.kind == "waiting" and row.state.arg == "you":
            _say(project, "WAITING", row.id, _question(project, row, run))
        elif row.state.kind == "open" and run is not None and run.get("status") in STUCK:
            why = run.get("reason") or f"status {run['status']}"
            if run["status"] == "blocked":  # the answer alone starts nothing
                why += "; after you answer: super launch --release"
            _say(project, "HELD", row.id, why, once=str(run.get("n")))
            if row.id in looked and (question := _asked(project, row, run)):
                _say(project, "WAITING", row.id, f"{question}; after you answer: super launch --release")
    for run in supervisor_status._newest_per_name(records):
        if run.get("filling") and run.get("status") in STUCK:
            for ident in run["filling"]:
                _say(project, "HELD", ident, run.get("reason") or f"status {run['status']}", once=f"ready:{run.get('n')}")


def _tell_stuck(project, ctx: dict, source, rows: list, records: list[dict]) -> None:
    """One HELD line for a plan with tasks left of which none can ever start, and one for work that waits for a parked
    plan no session is on: neither is offered to a session, so nothing else would say so. A plan that waits on the user
    or on unfinished work, or has only deferred tasks, is otherwise not held."""
    holders, claimed = _holders(records), _claimed(ctx, project.path)
    plans = {}
    for row in rows:
        if pr.unfinished(row.state):
            try:
                plans[row.id] = pr._read_plan(_copy(project, ctx, holders.get(row.id)), row)
            except pr._Stop:
                plans[row.id] = None  # unreadable: `check` names it
    done = source.done_ids()
    stuck = pr.never(rows, plans, done)
    for row in rows:
        plan = plans.get(row.id)
        left = [t.id for t in plan.tasks if t.state.kind in ("open", "waiting") and t.id not in done] if plan else []
        run = holders.get(row.id)
        if not left or any(i not in stuck for i in left) or claimed(row.id) or (run and _going(run)):
            continue
        ref, wrong = stuck[left[0]]
        _say(project, "HELD", row.id, f"no task can start: {left[0]} needs {ref}, which {wrong}; "
             "see orchkit progress check")
    for waiter, aside in pr.behind_parked(rows, plans, done):
        run = holders.get(aside)
        # a run of the foreman's own that ended is started again, and goes on to the Later tasks
        resumed = _ended(run) and pr.startable(plans[aside], done, resumed=True)
        if claimed(aside) or (run and _going(run)) or resumed:
            continue
        _say(project, "HELD", waiter, pr.behind_words(waiter, aside).removeprefix(f"{waiter} "))


def _ended(run: dict | None) -> bool:
    """Whether the run finished and its process is gone, so an open plan of it may start again."""
    return run is not None and run.get("status") == "done" and not run.get("landed") and not supervisor_status._alive(run)


def _open_tasks(plan, done: set[str]) -> int:
    return sum(pr.movable(task.state, done) and task.id not in done for task in plan.tasks)


def _small(source, row, done: set[str]) -> int | None:
    """Open tasks of a plan that may share a session, else None: the standing plan, no Touches, no task table (size
    unknown), its own deploy, or `own_session_tasks` open tasks or more."""
    if row.id == "S" or not row.touches:
        return None
    plan = pr._read_plan(source, row)
    if plan is None or not plan.tasks or plan.meta.get("deploy") == "own":
        return None
    count = _open_tasks(plan, pr.finished(source, done, plan))
    return count if count < limits.load()["own_session_tasks"] else None


def _grouped(source, lead, others: list, done: set[str]) -> list:
    """`lead`, with the small plans after it whose Touches overlap the group's, `shared_session_tasks` open tasks
    together at most."""
    total, group = _small(source, lead, done), [lead]
    if total is None:
        return group
    for row in others:
        count = _small(source, row, done)
        if count is None or total + count > limits.load()["shared_session_tasks"]:
            continue
        if any(parallel.paths_overlap(a, b) for member in group for a in member.touches for b in row.touches):
            group.append(row)
            total += count
    return group


def _parked(source, row, done: set[str]) -> bool:
    try:
        return pr.parked(pr._read_plan(source, row), done)
    except pr._Stop:  # unreadable: it may still have work
        return False


def _standing(source, row, rows: list, done: set[str]) -> bool:
    """Whether the standing plan may start: it has a task that can start and no other plan of the project is open. A
    parked plan is not one: it has no session, and only the user takes it up again."""
    there = pr.finished(source, done)
    if any(other.id != "S" and pr.live(other, there) and other.state.kind not in ("land", "later") and other.id not in done and not _parked(source, other, done)
           for other in rows):
        return False
    plan = pr._read_plan(source, row)
    return plan is not None and bool(plan.tasks) and pr.startable(plan, pr.finished(source, done, plan), resumed=True)


def _copy(project, ctx: dict, run: dict | None):
    """Where a plan is read: the run's worktree while it exists, else the project."""
    tree = Path(run["cwd"]) if run and run.get("cwd") else None
    return pr.Source(ctx, tree if tree and tree.is_dir() else project.path)


def _nothing_to_start(plan, done: set[str], resumed: bool = False) -> bool:
    """Whether the plan has tasks left and none of them can start. With none left it is still to be landed."""
    if pi.replaced_by(plan.meta) is not None:
        return True
    left = any(pr.unfinished(t.state) and t.id not in done for t in plan.tasks)
    return left and not pr.startable(plan, done, resumed)


def _on_you(plan, done: set[str]) -> bool:
    return pi.replaced_by(plan.meta) is None and any(
        t.state.kind == "waiting" and t.state.arg == "you" and t.id not in done for t in plan.tasks)


def _counts(source, rows: list, done: set[str]) -> dict[str, int]:
    """{plan ID: open tasks}."""
    plans = {row.id: pr._read_plan(source, row) for row in rows}
    return {ident: _open_tasks(plan, pr.finished(source, done, plan)) if plan else 0 for ident, plan in plans.items()}


def _stalls(project, ctx: dict, last: dict, rows: list, done: set[str]) -> int:
    """Starts in a row, this one included, since the ended run `last` closed a task of its plans."""
    before = last.get("open0")
    if not before:
        return 0
    there = [row for row in rows if row.id in before and row.id not in done]
    now = {**before, **{ident: 0 for ident in before if ident in done},
           **_counts(_copy(project, ctx, last), there, done)}
    return 0 if sum(now.values()) < sum(before.values()) else last.get("stalls", 0) + 1


def _running(ctx: dict, root, records: list[dict], going=_going) -> dict[str, list[str]]:
    """{plan ID: Touches} of each plan being worked on: a plan of a `going` run, or one another session claims. A plan
    in the fetched done record is over; one the index has no row for counts as having no Touches."""
    rows = pr.Source(ctx, root).index()
    holders = _holders(records)
    claims = progress_claims.Claims(ctx, root)
    busy = {ident for ident, run in holders.items() if going(run)}
    # a triage or a ready job changes no code: no paths are taken
    looking = {r.get("session_id") for r in records if r.get("triage") or r.get("filling")}
    busy |= {ident.partition(".")[0] for ident, claim in claims.all().items() if claim["session"] not in looking}
    busy |= set(foreman_batch.read(ctx["state_dir"]))  # built, not landed
    sessions = foreman_records.read()  # a claim can die while its session goes on
    busy |= {ident.partition(".")[0] for ident, claim in progress_claims.dead(ctx).items()
             if (record := sessions.get(claim["session"])) and foreman_records.alive(record)}
    busy |= {r.id for r in rows if r.state.kind == "open" and r.id not in holders and claims.claimed(r.id)
             and claims.all().get(r.id, {}).get("session") not in looking}
    touches = {r.id: r.touches for r in rows}
    return {ident: touches.get(ident, []) for ident in busy - _Fetched(ctx, root).done_ids()}


def _clash(a: list[str], b: list[str]) -> bool:
    """Whether two plans' Touches may name one file; a plan with none runs alone."""
    return not (a and b) or any(parallel.paths_overlap(x, y) for x in a for y in b)


def _free(row, running: dict[str, list[str]]) -> bool:
    """Whether the plan may start beside every running one."""
    return not any(_clash(row.touches, other) for other in running.values())


def release_check(ctx: dict, root, records: list[dict], name: str) -> tuple[bool, str] | None:
    """(refuse, why) when `super launch --release` would start `name` beside another session on the paths of one of its
    plans: refused when both declare paths that overlap, else only said. A run that is gone and whose report shows it
    finished counts no more: nothing continues it."""
    mine = {ident for ident, run in _holders(records).items() if run.get("name") == name}
    if not mine:
        return None

    def going(run: dict) -> bool:
        over = not supervisor_status._alive(run) and supervisor_status._finished(run)[0]
        return run.get("name") != name and _going(run) and not over

    try:
        rows = {row.id: row for row in pr.Source(ctx, root).index()}
        running = _running(ctx, root, records, going)
    except (pr._Stop, pr.PageError) as exc:
        return True, f"the plans' paths cannot be read: {getattr(exc, 'message', exc)}"
    unsure = None
    for ident in sorted(mine & rows.keys()):
        for other, touches in sorted(running.items()):
            if other in mine or not _clash(rows[ident].touches, touches):
                continue
            if rows[ident].touches and touches:
                return True, f"{other} has a session on the same paths as {ident}; release it after that ends"
            unsure = f"{other} has a session, and {ident} or it declares no Touches: they may meet"
    return (False, unsure) if unsure else None


def _lacks(source, row, done: set[str]) -> str:
    """`pr.unready` of the plan as the integration branch has it, which a new session's worktree is cut from."""
    plan = pr.shared_plan(source, row)
    return pr.unready(row, plan, pr.finished(source, done, plan))


def _fill_next(project, ctx: dict, source, rows: list) -> tuple[int, bool]:
    """With fewer than three ready plans waiting, start the one job that fills in the next ones. A plan whose open
    tasks a ready job was already given is not given to another. Returns (exit code, whether the start gate refused)."""
    cfg = ctx["cfg"]
    name = f"{foreman_job._slug(project.path.name, 'project')}-ready"
    records = supervisor.load_runs(cfg)
    if _landing(records, name) is not None:  # one at a time
        return OK, False
    done = source.done_ids()
    holders = _holders(records)
    begun = {ident for ident, run in holders.items() if ident != "S" or _going(run)}
    begun |= set(foreman_batch.read(ctx["state_dir"])) | set(_orphans(project, ctx))
    begun |= set(pr.later_held(source, rows, done))
    given = {ident for record in records for ident in record.get("filled") or ()}
    ready, short, urgent = 0, [], set()
    for row in pr.eligible(rows, pr.finished(source, done), _claimed(ctx, project.path)):
        if row.id in begun or (row.id == "S" and not _standing(source, row, rows, done)):
            continue
        plan = pr.shared_plan(source, row)
        there = pr.finished(source, done, plan)
        if not pr.startable(plan, there):
            continue
        missing = pr.unready(row, plan, there)
        if not missing:
            ready += 1
        else:  # `fill` needs a task table
            tasks = [t.id for t in pr.to_check(plan, there)] or [row.id] if plan is not None and plan.tasks else []
            if set(tasks) <= given:  # no table, or a job had these tasks already: no job will fill it
                _say(project, "NOTREADY", row.id, missing)
                continue
            short.append((row, missing, tasks))
            if plan.meta.get("urgent") == "yes":
                urgent.add(row.id)
    short.sort(key=lambda item: item[0].id not in urgent)  # stable: urgent first, else the index order
    chosen = short[:max(0, READY_AHEAD - ready)]
    if not chosen:
        return OK, False
    idents = [row.id for row, _missing, _tasks in chosen]
    refused = _refused(project, cfg, ", ".join(idents))
    if refused is not None:
        return refused, False
    n = (supervisor_status._newest(records, name) or {}).get("n", 0) + 1
    cwd, workspace, brief = foreman_job.prepare_ready(project, name, n, [(row, missing) for row, missing, _ in chosen])
    return _launch(project, ctx, (name, cwd, workspace, brief), idents,
                   lambda now, _last: _landing(now, name) is not None,
                   {"filling": idents, "filled": [ident for _row, _missing, tasks in chosen for ident in tasks]})


def _pick(project, ctx: dict, source, rows: list) -> tuple[list, dict | None, int]:
    """(the rows of one session, the ended run it starts again, its starts without a closed task): the plans left of a
    run that ended with them open, else the first with no run and the small ones that go with it; an urgent plan goes
    before both. No rows while `max_plans` sessions are going."""
    cfg = ctx["cfg"]
    waits: set = set()  # continuations that may not start yet: the next plan goes
    while True:
        records = supervisor.load_runs(cfg)
        holders = _holders(records)
        if len({run["name"] for run in holders.values() if _going(run)}) >= project.max_plans:
            return [], None, 0
        done = source.done_ids()
        running = _running(ctx, project.path, records)
        ready, urgent = [], set()
        waiting = foreman_batch.read(ctx["state_dir"])  # ready for the landing session: nothing left to build
        others = _orphans(project, ctx)  # continued in their own worktree (`_continue`), never picked as new
        later = pr.later_held(source, rows, done)
        for row in pr.eligible(rows, pr.finished(source, done), _claimed(ctx, project.path)):
            if row.id in waiting or row.id in others:
                continue
            plan = pr._read_plan(_copy(project, ctx, holders.get(row.id)), row)
            # a run of the foreman's own that ended goes on to the Later tasks, like a continued session
            if plan is not None and _nothing_to_start(plan, pr.finished(source, done, plan),
                                                      resumed=_ended(holders.get(row.id))):
                if _on_you(plan, done):
                    _say(project, "WAITING", row.id, _question(project, row, holders.get(row.id)))
                continue
            if row.id in later:  # after the question: a held plan's task may still wait on the user
                continue
            # its run never lands, so every start of the standing plan is asked whether it is ready
            if row.id == "S" and (not _standing(source, row, rows, done) or _lacks(source, row, done)):
                continue
            if not _free(row, running):
                continue
            ready.append(row)
            if plan is not None and plan.meta.get("urgent") == "yes":
                urgent.add(row.id)
        names = {r.get("name") for r in records}
        fresh = [r for r in ready if r.id not in holders and foreman_job.job_name(project, r) not in names
                 and not _lacks(source, r, done)]
        usable = [r for r in ready if r in fresh or (_ended(holders.get(r.id)) and holders[r.id]["name"] not in waits)]
        pool = [r for r in usable if r.id in urgent] or usable
        again = next((r for r in pool if _ended(holders.get(r.id))), None)
        if again is None:
            break
        last = holders[again.id]
        mine = [r for r in ready if (holders.get(r.id) or {}).get("name") == last["name"]]
        stalls = _stalls(project, ctx, last, rows, done)
        gone = last.get("continues") and not Path(last["cwd"]).is_dir()
        verdict = foreman_eligible.check(last, records) if last.get("continues") and not gone else None
        if verdict and verdict[0] == foreman_eligible.WAIT:
            waits.add(last["name"])
            continue
        if stalls <= RESTARTS and not gone and not verdict:
            return mine, last, stalls
        why = ("its worktree is gone: none is made for it" if gone
               else verdict[1] if verdict else f"{RESTARTS} restarts closed no task")
        supervisor.update_run(cfg, last["name"], status="held", reason=why)
        for row in mine:
            _say(project, "HELD", row.id, why, once=str(last.get("n")))
    if not pool:
        return [], None, 0
    return _grouped(source, pool[0], [r for r in fresh if r != pool[0]], done), None, 0


def _start(project, ctx: dict, rows: list, kept: dict | None, stalls: int) -> tuple[int, bool]:
    """Start one session on `rows`, again under the run `kept` when given. Returns (exit code, whether the start gate refused)."""
    cfg = ctx["cfg"]
    idents = [row.id for row in rows]
    refused = _refused(project, cfg, ", ".join(idents))
    if refused is not None:
        return refused, False
    name, cwd, workspace, brief = foreman_job.prepare(project, rows, kept)
    claimed = _claimed(ctx, project.path)
    running = _running(ctx, project.path, supervisor.load_runs(cfg))  # `prepare` fetched, and a session may have
    if any(claimed(row.id) or not _free(row, running) for row in rows):  # claimed one of these paths meanwhile
        return OK, False
    open0 = _counts(pr.Source(ctx, cwd), rows, pr.Source(ctx, project.path).done_ids())

    def taken(records, newest) -> bool:
        holders = _holders(records)
        if any(held is not None and not (_ended(held) and held.get("name") == name)
               for held in [holders.get(row.id) or newest for row in rows]):
            return True
        running = _running(ctx, project.path, records)  # again under the lock: a release may have got in
        return any(not _free(row, running) for row in rows)

    return _launch(project, ctx, (name, cwd, workspace, brief), idents, taken,
                   {"plans": idents, "open0": open0, "stalls": stalls,
                    **{key: kept[key] for key in foreman_eligible.CARRIED if kept and key in kept}})


def _yours(claim: dict, record: dict | None) -> bool:
    """Whether a phone or remote-controlled session made the claim and no starter launched it: by its record, else by
    what the claim saw."""
    if claim.get("starter"):
        return False
    if record is None:
        return claim.get("remote") is True
    return foreman_records.by_phone(record) and not (foreman_records.alive(record) and gate.launched(record["pid"]))


def _seen(claim: dict, record: dict | None) -> float:
    """The last sign of life of a claiming session: its claim, its record's times, its transcripts."""
    times, sessions = [claim["ts"]], {claim["session"]}
    if record:
        times += [record["started"], record.get("limited", 0)]
        sessions.add(record["id"])
    return max(*times, foreman_eligible.logged(sessions))


def _hold_moved(project, ctx: dict) -> None:
    """A continuation run whose folder is no longer a linked worktree on its branch is held at once, before anything
    asks to start it. A gone folder is left to the pick."""
    cfg = ctx["cfg"]
    for run in supervisor_status._newest_per_name(supervisor.load_runs(cfg)):
        if (not run.get("continues") or run.get("landed") or supervisor_status._alive(run)
                or run.get("status") not in ("done", "running", *supervisor_status.RESUMABLE)):
            continue
        tree = Path(run["cwd"])
        if tree.is_dir() and not foreman_eligible.holds(project.path, tree, run.get("branch")):
            supervisor.update_run(cfg, run["name"], status="held", reason=foreman_eligible.MOVED)


def _orphans(project, ctx: dict) -> dict[str, dict]:
    """{plan ID: {claim, record, stale}} of the open plans claimed by a phone session (`_yours`) the foreman did not
    start, that it may have to continue: the claim is dead, or the session's record says `limited`."""
    dead = progress_claims.dead(ctx)
    claims = {**dead, **progress_claims.Claims(ctx).all()}
    if not claims:
        return {}
    records = supervisor.load_runs(ctx["cfg"])
    ours = {r.get("session_id") for r in records}
    continued: dict = {}
    for r in records:
        for ident in r.get("plans") or ():
            key = (r.get("continues"), ident)
            continued[key] = max(continued.get(key, 0), r.get("claim_ts", 0))
    sessions = foreman_records.read()
    ready = foreman_batch.read(ctx["state_dir"])
    done = _Fetched(ctx, project.path).done_ids() | pr.Source(ctx, project.path).done_ids()
    open_ids = {row.id for row in pr.Source(ctx, project.path).index() if row.state.kind == "open"} - done - set(ready)
    found = {}
    for ident, claim in claims.items():
        session = claim["session"]  # without one, no Claude session made it
        if ident == "S" or ident not in open_ids or not session or session in ours:
            continue
        record = sessions.get(session)
        if record is None and ident not in dead:  # `/clear` gives the same process a new id
            record = next((r for r in sessions.values() if r["pid"] == claim["pid"]), None)
        if claim["ts"] <= continued.get((session, ident), -1) or (ident not in dead and "limited" not in (record or {})):
            continue
        if _yours(claim, record):
            found[ident] = {"claim": claim, "record": record, "stale": paths.now() - _seen(claim, record) > foreman_eligible.STALE_S}
    return found


def _limit_ok() -> float:
    """When the last probe that found the usage limit reset began."""
    return foreman_claims.load_state(lock_path().with_name("foreman-limit.json")).get("ok", 0)


def _wait_for(found: dict, ok: float) -> str | None:
    """Why a claimed plan cannot be continued yet: "limit" (not reset), "alive" (its session may still be at work)."""
    record = found["record"]
    if record is None:
        return None
    mark, alive = record.get("limited"), foreman_records.alive(record)
    if mark is None:
        return "alive" if alive else None
    if mark > ok and not found["stale"]:  # an old mark holds no start back
        return "limit"
    # a session that went on by itself after the limit has a later answer in its transcript
    return "alive" if alive and foreman_limit.limit_hit({"session_id": record["id"]}) is False else None


def _taken_up(records: list[dict], own: str | None, tree: Path) -> bool:
    """Whether a run other than `own` has a session in the worktree `tree`, or has one started there again."""
    return any(run["name"] != own and run.get("cwd") and Path(run["cwd"]).resolve() == tree.resolve()
               and (_going(run) or (run.get("plans") and _ended(run)))
               for run in supervisor_status._newest_per_name(records))


def _continue(project, ctx: dict, rows: list) -> tuple[int, bool, bool]:
    """Start at most one session on a plan whose session died or waited out a usage limit, in that session's worktree.
    Returns (exit code, whether the start gate refused, whether a start was tried)."""
    cfg = ctx["cfg"]
    orphans, ok = _orphans(project, ctx), _limit_ok()
    for row in rows:
        found = orphans.get(row.id)
        if not found or _wait_for(found, ok):
            continue
        claim, session, record = found["claim"], found["claim"]["session"], found["record"]
        known = record["id"] if record else session  # the id its record has now
        tree, mark = Path(claim["worktree"]), (record or {}).get("limited")
        records = supervisor.load_runs(cfg)
        holders = _holders(records)
        if row.id in holders and _going(holders[row.id]):
            continue
        why = None
        if found["stale"]:
            why = "no sign of its session for over 24 h"
        elif not foreman_eligible.holds(project.path, tree, claim["branch"]):
            why = "its folder is not a linked worktree on the claim's branch"
        if why:
            _say(project, "HELD", row.id, f"not continued, {why}: `orchkit progress doing {row.id}`, then "
                 f"`doing --release {row.id}`, frees it ({tree})", once=str(claim["ts"]))
            continue
        fields = {"continues": session, "claim_ts": claim["ts"], "branch": claim["branch"], "repo": str(project.path),
                  "original": known}
        if record and foreman_records.alive(record):  # left open at its limit (`_wait_for`)
            fields["left"] = {"pid": record["pid"], "mark": mark, "log": foreman_eligible.logged({known})}
        prospect = {"name": foreman_job.continuation_name(project, row), "cwd": str(tree), **fields}
        if foreman_eligible.check(prospect, records) or _taken_up(records, holders.get(row.id, {}).get("name"), tree):
            continue
        plan = pr._read_plan(pr.Source(ctx, tree), row)
        there = pr.Source(ctx, project.path)
        done = there.done_ids()
        if plan is not None and _nothing_to_start(plan, pr.finished(there, done, plan), resumed=True):
            if _on_you(plan, done):
                _say(project, "WAITING", row.id, _question(project, row, {"cwd": str(tree)}))
            continue
        if len({run["name"] for run in holders.values() if _going(run)}) >= project.max_plans:
            break

        def free(now) -> bool:
            running = _running(ctx, project.path, now)
            running.pop(row.id, None)  # its own claim
            return _free(row, running)

        if not free(records):
            continue
        refused = _refused(project, cfg, row.id)
        if refused is not None:
            return refused, False, True
        job = foreman_job.prepare_continuation(project, row, tree)

        def taken(now, _newest) -> bool:
            """Looked at again under the registry lock: the user may have written, or the session may be back."""
            held = _holders(now).get(row.id)
            record = foreman_records.read().get(known)
            if ((held is not None and _going(held)) or (record or {}).get("limited") != mark or not free(now)
                    or foreman_eligible.check(prospect, now)):
                return True
            progress_claims.retire(ctx, row.id, session)
            return False

        code, full = _launch(project, ctx, job, [row.id], taken, {
            "plans": [row.id], "open0": _counts(pr.Source(ctx, tree), [row], set()), "stalls": 0, **fields}, {session})
        if mark is not None and any(r.get("continues") == session and r.get("claim_ts") == claim["ts"]
                                    for r in supervisor.load_runs(cfg)):
            foreman_records.unmark(known, mark)
        return code, full, True
    return OK, False, False


def _refused(project, cfg, ids: str) -> int | None:
    """The exit code when no session can be started now (and why, printed), else None."""
    sup = cfg["supervisor"]
    if sup["permission_mode"] not in supervisor.PERMISSION_MODES or not supervisor.shutil.which(sup["claude_bin"]):
        print(f"orchkit: BROKEN foreman {project.path}: unusable supervisor.permission_mode or claude_bin",
              file=sys.stderr)
        return BROKEN
    code, message = supervisor._capacity(cfg, supervisor.CAPACITY_TIMEOUT_S)
    if code:
        print(f"foreman: {project.path.name} {ids} not started: {message}")
        return OK
    return None


def _launch(project, ctx: dict, job: tuple, idents: list, taken, fields: dict, ours=()) -> tuple[int, bool]:
    """Record and start the session of `job` (name, cwd, workspace, brief), with the claim on `idents` taken first.
    `taken(records, newest of the name)` stops it under the registry lock; `ours` are sessions whose claims it may take
    over. Returns (exit code, whether the start gate refused)."""
    cfg = ctx["cfg"]
    name, cwd, workspace, brief = job
    path = supervisor._registry(cfg)
    with supervisor._registry_lock(path, supervisor.UPDATE_LOCK_WAIT_S):
        data = statefile.load(path)
        records = supervisor._records(data)
        newest = supervisor_status._newest(records, name)
        if taken(records, newest):
            return OK, False
        last = newest or {}
        run = supervisor.new_record(
            cfg, name=name, n=last.get("n", 0) + 1, job=supervisor.job_name(path, name), cwd=cwd, workspace=workspace,
            brief=brief, model=MODEL, effort=EFFORT, idle_runs=last.get("idle_runs", 0))
        run.update(fields, registry=str(path), status="broken", reason="the start was interrupted")
        # The claim comes first, under this process until the session has one of its own.
        lost = foreman_claims.take(ctx, cwd, idents, os.getpid(), paths.start_ticks(os.getpid()), run["session_id"],
                                   {r.get("session_id") for r in records if r.get("name") == name} | set(ours))
        if lost:
            print(f"foreman: {project.path.name} {lost} not started: {foreman_claims.REASON}")
            return OK, False
        records.append(run)
        data["runs"] = records
        statefile.save(path, data)

        def begin():
            supervisor.start(run)
            return run["pid"], run["start_ticks"]

        try:
            why = gate.seat(name, begin, run["job"])
            if why is None:
                run.pop("reason")
                statefile.save(path, data)
        except supervisor.ClaimLost as lost:
            statefile.save(path, data)  # the record stays, held
            foreman_claims.drop(ctx, idents)
            print(f"foreman: {project.path.name} {lost}: {name} held")
            return OK, False
        except supervisor.NotYet as later:
            foreman_claims.drop(ctx, idents)
            records.remove(run)
            statefile.save(path, data)
            print(f"foreman: {project.path.name} {', '.join(idents)} not started: {later}")
            return OK, False
        except BaseException:
            if "pid" in run:
                supervisor._kill_group(run["pid"])
            records.remove(run)
            statefile.save(path, data)
            foreman_claims.drop(ctx, idents)
            raise
        if why is not None:
            foreman_claims.drop(ctx, idents)
            records.remove(run)
            statefile.save(path, data)
            print(f"foreman: nothing more starts: {why}")
            return OK, True
    print(f"foreman: launched {name}-{run['n']} for {', '.join(idents)} pid {run['pid']} session {run['session_id']}")
    return OK, False


def _triage(project, ctx: dict, rows: list) -> tuple[int, bool]:
    """Start the one triage session of each run whose plans are held and had none yet. A hold because another session
    claims the plan gets none. Returns (exit code, whether the start gate refused)."""
    cfg = ctx["cfg"]
    records = supervisor.load_runs(cfg)
    looked = {ident for record in records for ident in record.get("triage") or ()}
    done = _Fetched(ctx, project.path).done_ids()
    holders, claims = _holders(records), progress_claims.Claims(ctx)
    held: dict = {}
    for row in rows:
        run = holders.get(row.id)
        if (run is None or run.get("status") != "held" or run.get("reason") == foreman_claims.REASON
                or run.get("landed") or supervisor_status._alive(run) or row.state.kind != "open"
                or row.id in done or row.id in looked or claims.claimed(row.id)):
            continue
        # a triage of a continuation works in that folder too, so it is checked like one
        if run.get("continues") and Path(run["cwd"]).is_dir() and foreman_eligible.check(run, records):
            continue
        held.setdefault(run["name"], (run, []))[1].append(row)
    code = OK
    for run, plans in held.values():
        idents = [row.id for row in plans]
        refused = _refused(project, cfg, ", ".join(idents))
        if refused is not None:
            return max(code, refused), False
        cwd, workspace, brief = foreman_job.prepare_triage(project, run, plans)
        name = f"{run['name']}-triage"
        carried = {key: run[key] for key in foreman_eligible.CARRIED if key in run and str(cwd) == run["cwd"]}
        started, full = _launch(project, ctx, (name, cwd, workspace, brief), idents,
                                lambda _records, last: last is not None, {"triage": idents, **carried}, {run["session_id"]})
        code = max(code, started)
        if full:
            return code, True
    return code, False


def _tip(root, record: dict, base: str) -> str:
    """The branch's tip; the recorded sha while only page sync commits came after it."""
    tip = pr._git(Path(root), "rev-parse", "--verify", "-q", f"refs/heads/{record['branch']}")[1].strip()
    if tip and tip != record["sha"] and progress_sync.base_tip(root, tip, base) == progress_sync.base_tip(
            root, record["sha"], base):
        return record["sha"]
    return tip


def _dirty(record: dict) -> bool:
    tree = Path(record["worktree"])
    return tree.is_dir() and bool(pr._git(tree, "status", "--porcelain", "--untracked-files=no")[1].strip())


def _unready(holders: dict, run: dict, ready: dict, done: set[str]) -> list[str]:
    """The plans on the run's branch that are neither ready nor landed."""
    return sorted(ident for ident, other in holders.items()
                  if other.get("name") == run["name"] and ident not in ready and ident not in done)


def _not_ready(run: dict | None, why: str) -> None:
    """Leave the reason where the plan's next session reads it."""
    if run is not None and Path(run["workspace"]).is_dir():
        (Path(run["workspace"]) / "not-ready.md").write_text(why + "\n", encoding="utf-8")


def _settle_ready(project, ctx: dict) -> None:
    """The ready records against what is there now: a landed one is removed; a failed one sends its plan back to be
    built, with the reason; a ready session that is gone is not resumed. One that is gone and left a changed file, a
    moved branch or an unfinished plan on its branch is started again."""
    cfg, state = ctx["cfg"], ctx["state_dir"]
    ready = foreman_batch.read(state)
    records = supervisor.load_runs(cfg)
    if not ready and not any(run.get("status") == "ready" for run in records):
        return
    try:
        foreman_job._git(project.path, "fetch", "origin")
    except foreman_job.JobError as exc:
        print(f"orchkit: foreman: {exc}", file=sys.stderr)
    done = _Fetched(ctx, project.path).done_ids()
    holders = _holders(records)
    rows = {row.id: row for row in pr.Source(ctx, project.path).index()}
    for ident, record in ready.items():
        run = holders.get(ident)
        alive = run is not None and supervisor_status._alive(run)
        if ident in done:
            foreman_batch.drop(state, ident)
        elif why := record.get("failed"):
            if alive and run.get("status") == "ready":
                continue  # its closed window is still going
            _not_ready(run, f"The landing left {ident} out: {why}")
            foreman_batch.drop(state, ident)
            _say(project, "NOTREADY", ident, str(why), once=str(record["ts"]))
        elif run is not None and not alive and not run.get("landed"):
            status = run.get("status")
            moved = _tip(project.path, record, cfg["project"]["integration_branch"]) != record["sha"]
            unsaid = status in ("running", *supervisor_status.RESUMABLE)
            if not (unsaid or status in ("ready", "done")) or (unsaid and moved):
                continue  # held for the user, or the watch tick continues it
            unbuilt = _unready(holders, run, ready, done)
            if _dirty(record):
                why = "its worktree has uncommitted changes and its session is gone"
                _not_ready(run, f"{ident} was not landed: {why}")
                _say(project, "NOTREADY", ident, f"{why}: started again", once=str(record["ts"]))
            elif unbuilt and all(i in rows and rows[i].state.kind == "open" for i in unbuilt):
                why = f"{', '.join(unbuilt)} of its branch is not ready"  # one session finishes them all
            elif not moved:
                if unsaid:
                    supervisor.update_run(cfg, run["name"], status="ready")
                continue
            foreman_batch.drop(state, ident)
            if status != "done":
                supervisor.update_run(cfg, run["name"], status="done")
    ready = foreman_batch.read(state)
    for ident, run in _holders(supervisor.load_runs(cfg)).items():  # closed, and a plan of it is to be built again
        if (run.get("status") == "ready" and not run.get("landed") and ident not in ready and ident not in done
                and not supervisor_status._alive(run)):
            supervisor.update_run(cfg, run["name"], status="done")


def _landable(project, ctx: dict) -> dict[str, dict]:
    """The ready records a landing session may take now. One is left out while its branch moved, its worktree has
    changes, another session claims it, its own session has live work, an unreadable job record or said `ready` less
    than a timer period ago, or a plan on its branch is not ready: a shared branch lands whole or not at all."""
    cfg = ctx["cfg"]
    ready = {i: r for i, r in foreman_batch.read(ctx["state_dir"]).items() if not r.get("failed")}
    done = _Fetched(ctx, project.path).done_ids()
    records = supervisor.load_runs(cfg)
    holders, claims = _holders(records), progress_claims.Claims(ctx).all()
    chosen = {}
    for ident, record in ready.items():
        if ident in done:
            continue
        if _tip(project.path, record, cfg["project"]["integration_branch"]) != record["sha"]:
            _say(project, "NOTREADY", ident, "its branch moved after ready: left out", once=str(record["ts"]))
            continue
        if _dirty(record):
            continue
        claim = claims.get(ident)
        if claim and claim["session"] != record["session"]:
            continue
        run = holders.get(ident)
        if run is not None and supervisor_status._alive(run):
            busy = supervisor.live_work(run)
            if busy is None:
                _say(project, "NOTREADY", ident, UNREADABLE, once=f"{record['ts']}:unreadable")
                continue
            if busy or paths.now() - record["ts"] < limits.load()["timer_minutes"] * 60:
                continue
        chosen[ident] = record
    for ident, record in list(chosen.items()):
        run = holders.get(ident)
        if run is None:
            continue
        if waits := [i for i, other in holders.items()
                     if other.get("name") == run["name"] and i not in chosen and i not in done]:
            del chosen[ident]
            _say(project, "NOTREADY", ident, f"waits for {', '.join(sorted(waits))} on the same branch",
                 once=f"{record['ts']}:shared")
    return chosen


def _landing(records: list[dict], name: str) -> dict | None:
    """A landing run that has a session or will get one. A live process counts whatever its status says."""
    return next((r for r in records if r.get("name") == name and (_going(r) or supervisor_status._alive(r))), None)


def _built(project, ctx: dict) -> dict[str, dict]:
    """{plan ID: {path, ts}} of each plan with a `land` task, nothing left to build and no ready record: built earlier,
    so it goes to the landing session and never to a build job. `ts` changes when the plan does."""
    source = _Fetched(ctx, project.path)
    try:
        rows = source.index()
    except pr._Stop:
        return {}
    done = source.done_ids()
    reached = pr.finished(source, done)
    ready = foreman_batch.read(ctx["state_dir"])
    holders = _holders(supervisor.load_runs(ctx["cfg"]))
    claimed = _claimed(ctx, project.path)
    found = {}
    for row in rows:
        run = holders.get(row.id)
        if (not row.state.new or row.id == "S" or row.id in done or row.id in ready or not pr.unfinished(row.state)
                or not all(need in reached for need in row.needs) or claimed(row.id)
                or run is not None and (_going(run) or supervisor_status._alive(run))):
            continue
        text = source.shared(row.path)
        try:
            plan = pi.read_plan(text or "")
        except pr.PageError:
            continue
        if pi.replaced_by(plan.meta) is None and any(t.state.kind == "land" for t in plan.tasks) \
                and not pr.startable(plan, pr.finished(source, done, plan)):
            found[row.id] = {"path": row.path, "ts": hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]}
    return found


def _land(project, ctx: dict) -> tuple[int, bool, bool]:
    """Start the one landing session on the ready and the built plans. Returns (exit code, gate refused, whether one was tried)."""
    cfg = ctx["cfg"]
    name = f"{foreman_job._slug(project.path.name, 'project')}-land"
    records = supervisor.load_runs(cfg)
    newest = supervisor_status._newest(records, name)
    if (there := _landing(records, name)) is not None:
        if there.get("status") == "parked":
            for ident in foreman_batch.read(ctx["state_dir"]):
                _say(project, "HELD", ident, "the landing session is parked: no other starts while it is alive",
                     once=str(there.get("n")))
        return OK, False, False
    def landable() -> dict[str, dict]:
        return {**_landable(project, ctx), **_built(project, ctx)}

    chosen = landable()
    if not chosen:
        return OK, False, False
    tried = {ident: record["ts"] for ident, record in chosen.items()}
    before = [r for r in records if r.get("name") == name and r.get("lands")]
    if before and max(before, key=lambda r: r.get("n", 0)).get("tried") == tried:
        for ident in chosen:
            _say(project, "HELD", ident, "the last landing session closed none of these plans", once=str(newest.get("n")))
        return OK, False, False
    refused = _refused(project, cfg, ", ".join(chosen))
    if refused is not None:
        return refused, False, True
    n = (newest or {}).get("n", 0) + 1
    cwd, workspace, brief = foreman_job.prepare_landing(project, name, n, chosen)
    chosen = {ident: record for ident, record in landable().items() if ident in chosen}  # after the fetch
    if not chosen:
        return OK, False, False
    holders = _holders(supervisor.load_runs(cfg))
    for run in {run["name"]: run for ident, run in holders.items() if ident in chosen}.values():
        supervisor.close_window(run)  # idle, and its branch is what lands
        if run.get("status") in ("running", *supervisor_status.RESUMABLE):
            supervisor.update_run(cfg, run["name"], status="ready")
    built = [ident for ident, record in chosen.items() if "path" in record]
    started, full = _launch(project, ctx, (name, cwd, workspace, brief), list(chosen),
                            lambda now, _last: _landing(now, name) is not None,
                            {"lands": list(chosen), "tried": tried, **({"built": built} if built else {})},
                            {r["session"] for r in chosen.values() if "session" in r})
    return started, full, True


def _config(project) -> dict:
    return config.load(start=project.path)


def _context(project, ctx: dict) -> dict:
    """`ctx` for this project; the project is the working folder."""
    cfg = _config(project)
    return {**ctx, "cfg": cfg, "repo_root": paths.repo_root(), "worktree_root": paths.worktree_root(),
            "state_dir": paths.state_dir(cfg)}


def _paused() -> bool:
    return gate.view()["paused"]


def _has_landing_steps(cfg) -> bool:
    """Whether a landing has anything to run beside the clean-up."""
    return any(step.get("cleanup") is not True for step in cfg["post_merge"]["steps"])


def _project(project, ctx: dict, full: bool, limited: bool) -> tuple[int, bool]:
    """Landed runs, the watch tick, the lines for the user, then the pick; the project is the working folder. While a
    run is limited the watch tick and the pick wait: either could start a session."""
    ctx = _context(project, ctx)
    cfg = ctx["cfg"]
    stale_s = supervisor_watch._stale_s(cfg)
    if stale_s is None:
        return BROKEN, full
    foreman_runs = any(r.get("plans") or r.get("lands") or r.get("filling") for r in supervisor.load_runs(cfg))
    if foreman_runs:
        _close_landed(project, ctx)  # before the watch tick, which would resume a landed run that died
    _settle_ready(project, ctx)  # before the watch tick too: a ready session that is gone is not resumed
    code = OK
    if not limited:
        names = sorted({r["name"] for r in supervisor.load_runs(cfg) if r.get("name")})
        with contextlib.redirect_stdout(sys.stderr):  # the watch tick's push lines are for the journal
            code = supervisor_watch._pass(cfg, names, ctx, stale_s)
    if foreman_runs:
        foreman_claims.settle(ctx, project.path, _Fetched(ctx, project.path).done_ids())
    source = pr.Source(ctx, project.path)
    rows = source.index()
    _tell(project, rows, supervisor.load_runs(cfg))
    _tell_stuck(project, ctx, source, rows, supervisor.load_runs(cfg))
    # A refusal stops the picking, not the ticks: a later project's tick is what frees its finished slots.
    # While paused not even the worktree is prepared.
    landing = False
    if (parked := pr.parked_page(source)) is not None:  # no new session of any kind; runs going are left alone
        _say(project, "PARKED", parked)
        return code, full
    if not (full or limited or _paused()):  # before the pick: a held plan is looked at, the next one goes too
        started, full = _triage(project, ctx, rows)
        code = max(code, started)
    lands = _has_landing_steps(cfg)  # without them, nothing that would end in a landing is started
    if lands and not (full or limited or _paused()):  # in every land mode: built plans have no job of their own
        started, full, landing = _land(project, ctx)
        code = max(code, started)
    continued = False
    if lands and not (full or limited or landing or _paused()):  # one session a pass; work already begun goes first
        started, full, continued = _continue(project, ctx, rows)
        code = max(code, started)
    if not lands:
        _say(project, "SKIPPED", "no landing steps in .supespec/orchkit.toml")
    elif not (full or limited or landing or continued or _paused()):
        picked, kept, stalls = _pick(project, ctx, source, rows)
        if picked:
            started, full = _start(project, ctx, picked, kept, stalls)
            code = max(code, started)
    if lands and not (full or limited or _paused()):  # after the pick: work that can start takes the slot first
        started, full = _fill_next(project, ctx, source, rows)
        code = max(code, started)
    return code, full


def _within(project, work) -> int:
    """Run `work()` with the project as the working folder (config, state folder and claims resolve from it); one
    broken project must not stop the others."""
    back = os.getcwd()
    try:
        os.chdir(project.path)
        return work()
    except pr._Stop as stop:
        print(f"orchkit: foreman {project.path}: {stop.message}", file=sys.stderr)
        return stop.code
    except Exception as exc:
        print(f"orchkit: BROKEN foreman {project.path}: {type(exc).__name__}: {exc}", file=sys.stderr)
        return BROKEN
    finally:
        os.chdir(back)


def _guard(projects: list, ctx: dict) -> int:
    """Take the claims of every project's runs, and hold those another session has, before the pass goes on."""
    def take(project):
        here = _context(project, ctx)
        if any(r.get("plans") or r.get("lands") or r.get("filling") for r in supervisor.load_runs(here["cfg"])):
            done = _Fetched(here, project.path).done_ids()
            foreman_claims.guard(here, project.path, done)
        return OK

    return max([_within(project, lambda: take(project)) for project in projects], default=OK)


def _limits(projects: list, ctx: dict) -> tuple[int, bool]:
    """Find the runs, and the claimed sessions of the user's, waiting at a usage limit, in every project, before anything
    could start; continue the runs when a probe says it reset (`_continue` takes the others). Returns (exit code,
    whether anything still waits)."""
    waiting: list = []
    opened: list = []  # the claude binary of each project with a limited session of the user's

    def find(project):
        here = _context(project, ctx)
        cfg = here["cfg"]
        _hold_moved(project, here)  # before anything resumes a run: the limit here, the watch tick later
        waiting.extend((project, cfg, run) for run in foreman_limit.limited(cfg))
        ok = _limit_ok()
        if any(_wait_for(found, ok) == "limit" for found in _orphans(project, here).values()):
            opened.append(supervisor.shutil.which(cfg["supervisor"]["claude_bin"]))
        return OK

    def go_on(project, cfg, run):
        ident = (run.get("plans") or run.get("lands") or run.get("filling") or run["triage"])[0]
        once = f"{run['name']}-{run.get('n')} {run.get('limit_resumed')}"
        # A line typed into a live session resumes it too; a dead one is checked where it is started.
        verdict = foreman_eligible.check(run) if supervisor_status._alive(run) else None
        if verdict and verdict[0] == foreman_eligible.HOLD:
            supervisor.update_run(cfg, run["name"], status="held", reason=verdict[1])
        elif verdict:
            _say(project, "WAITING", ident, f"{verdict[1]}: it goes on once that session is gone", once=once)
        elif foreman_limit.go_on(cfg, run):
            _say(project, "WAITING", ident, "text is in its prompt: send or clear it, then it goes on", once=once)
        return OK

    code = max([_within(project, lambda: find(project)) for project in projects], default=OK)
    binary = waiting[0][2]["claude_bin"] if waiting else next((b for b in opened if b), None)
    reset = bool(binary) and not _paused() and foreman_limit.reset(lock_path().with_name("foreman-limit.json"), binary)
    if reset:
        for project, cfg, run in waiting:
            code = max(code, _within(project, lambda: go_on(project, cfg, run)))
    return code, bool(waiting) or (bool(opened) and not reset)


def run(ctx: dict) -> int:
    """One pass over every listed project. A second pass at the same time does nothing."""
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(statefile.locked(lock_path(), nonblocking=True))
        except statefile.Busy:
            return OK
        try:
            projects = foreman_projects.load()
        except foreman_projects.ProjectsError as exc:
            print(f"orchkit: BROKEN super tick: {exc}", file=sys.stderr)
            return BROKEN
        guarded = _guard(projects, ctx)
        code, limited = _limits(projects, ctx)
        code = max(code, guarded)
        full = False
        for project in projects:
            def one():
                nonlocal full
                done, full = _project(project, ctx, full, limited)
                return done

            code = max(code, _within(project, one))
        return code
