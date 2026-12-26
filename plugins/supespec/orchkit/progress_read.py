"""`orchkit progress next` and `show`: the read side of the split layout. Never writes.

The index and the done page come from the integration ref (`origin/<b>` when the local branch is behind it), or from
the working file when the ref has none. A plan comes from this worktree when the file is there, else from the ref.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Callable

from orchkit import BROKEN, OK, REPORT, USAGE, progress_index as pi, progress_sources
from orchkit.parallel import TASK
from orchkit.progress_page import PageError, _cells, _is_row, _unescape

DEFAULT_LIMIT = 3
UNKNOWN = "no plan or task has"
_GIT_SAFE = ("--no-optional-locks", "-c", "core.fsmonitor=false")  # reads only: none of them rewrites the index
_DONE_ID = re.compile(r"(?:R\d+[a-z]?|S)(?:\.\d+)?")
# A task's check: a command in backticks, or `look:` with what to see and where.
_CHECK = re.compile(r"^\s*(?:[-*]\s+)?(?:\*\*)?Check(?::\*\*|\*\*:|:)\s*(?:`[^`]*[^`\s][^`]*`|look:\s*\S)", re.I)
NOT_SPLIT = "progress: this page is not split yet (orchkit progress split)"


class _Stop(Exception):
    def __init__(self, code: int, message: str):
        self.code, self.message = code, message


def _git(root: Path, *args: str) -> tuple[int | None, str]:
    return progress_sources._git(root, *_GIT_SAFE, *args)


def _working(root: Path, rel: str) -> str | None:
    """The file in this tree, None when it is absent or resolves outside the tree."""
    target = root / rel
    if not target.resolve().is_relative_to(root.resolve()) or not target.is_file():
        return None
    try:
        return target.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise _Stop(BROKEN, f"cannot read {target}: {exc}") from exc


def not_split(root: Path, cfg: dict) -> str:
    """What to say when the committed page is not split: a fresh split in the checkout only needs its commit."""
    try:
        here = (root / cfg["progress"]["page"]).read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return NOT_SPLIT
    if pi.layout(here) != "split":
        return NOT_SPLIT
    return (f"progress: the split is not committed on {cfg['project']['integration_branch']} yet; commit its files "
            "there, then run this again")


class Source:
    def __init__(self, ctx: dict, root: Path):
        self.root, self.cfg = root, ctx["cfg"]
        self.ref = self._ref()

    def _ref(self) -> str:
        branch = self.cfg["project"]["integration_branch"]
        ref = progress_sources.integration(self.root, self.cfg).ref
        upstream = f"origin/{branch}"
        if ref != branch or _git(self.root, "merge-base", "--is-ancestor", branch, upstream)[0] != 0:
            return ref
        code, out = _git(self.root, "rev-list", "--count", f"{branch}..{upstream}")
        if code != 0 or not out.strip().isdigit() or int(out) == 0:
            return ref
        print(f"local {branch} is {int(out)} behind", file=sys.stderr)
        return upstream

    def _at_ref(self, rel: str) -> str | None:
        code, out = _git(self.root, "show", f"{self.ref}:{rel}")
        return out if code == 0 else None

    def shared(self, rel: str) -> str | None:
        """A file only the integration branch changes: the ref first."""
        text = self._at_ref(rel)
        return _working(self.root, rel) if text is None else text

    def plan(self, rel: str) -> str | None:
        """A file the plan's own branch changes: this tree first."""
        text = _working(self.root, rel)
        return self._at_ref(rel) if text is None else text

    def index(self) -> list[pi.Row]:
        page = self.cfg["progress"]["page"]
        text = self.shared(page)
        if text is None:
            raise _Stop(BROKEN, f"no page at {page}")
        if pi.layout(text) != "split":
            raise _Stop(REPORT, not_split(self.root, self.cfg))
        try:
            return pi.read_index(text)
        except PageError as exc:
            raise _Stop(BROKEN, f"{page}: {exc}") from exc

    def done_ids(self) -> set[str]:
        """Plan and task IDs listed in the finished-plans page. A listed plan counts as done, dropped or not; a
        dropped task does not, as in its plan's table."""
        return listed_ids(self.shared(self.cfg["progress"]["done_page"]) or "")


def listed_ids(text: str) -> set[str]:
    """The IDs a finished-plans page counts as done."""
    out = set()
    for _n, line, fenced in pi._lines(text):
        if not fenced and _is_row(line):
            cells = [_unescape(c) for c in _cells(line)]
            if _DONE_ID.fullmatch(cells[0]) and not ("." in cells[0] and cells[3:4] == ["dropped"]):
                out.add(cells[0])
    return out


def unfinished(state: pi.State) -> bool:
    """Neither done nor dropped: to build, to land, blocked, the user's or later."""
    return state.kind not in ("done", "dropped", "superseded")


def targets(rows: list[pi.Row]) -> dict[str, str]:
    """{superseded plan ID: the plan that replaces it}."""
    return {r.id: r.state.arg for r in rows if r.state.kind == "superseded"}


def replaced(done: set[str], by: dict[str, str]) -> set[str]:
    """`done`, with each superseded plan whose replacement is done: a need on it is met by that plan alone."""
    done = set(done)
    while more := {ident for ident, other in by.items() if other in done} - done:
        done |= more
    return done


def _read_plan(source: Source, row: pi.Row) -> pi.Plan | None:
    # Several sessions share the S plan, so like the index it is read from the integration branch first.
    text = (source.shared if row.id == "S" else source.plan)(row.path)
    if text is None:
        return None
    try:
        return pi.read_plan(text)
    except PageError as exc:
        raise _Stop(BROKEN, f"{row.path}: {exc}") from exc


def _plan_of(source: Source, ident: str) -> tuple[pi.Row, pi.Plan]:
    """The row and plan that a plan or task ID belongs to."""
    plan_id = ident.partition(".")[0]
    row = next((r for r in source.index() if r.id == plan_id), None)
    if row is None:
        raise _Stop(REPORT, f"progress: no plan {plan_id} in the index")
    plan = _read_plan(source, row)
    if plan is None:
        raise _Stop(REPORT, f"progress: no plan file {row.path}")
    return row, plan


def movable(state: pi.State, done: set[str]) -> bool:
    """Open, or waiting on an ID that is done; a wait on the user is never over by itself."""
    refs = pi.waits(state)
    return state.kind == "open" or bool(refs) and all(ref in done for ref in refs)


def can_start(task: pi.Task, done: set[str], held: set[str] = frozenset()) -> bool:
    """The one test of whether a task can start, shared by `next`, the tick verbs and the foreman. `done` comes from
    `finished`."""
    return task.id not in held and movable(task.state, done) and all(n in done for n in task.needs)


def finished(source: Source, done: set[str], plan: pi.Plan | None = None) -> set[str]:
    """`done`, with the plans the index marks done, the done tasks of `plan`, and every task ID that a row or a task
    of `plan` waits for and that is done: one of a finished plan, or one done in its own plan's table."""
    rows = {r.id: r for r in source.index()}
    own = plan.tasks if plan else []
    done = done | {r.id for r in rows.values() if r.state.kind == "done"} | {t.id for t in own if t.state.kind == "done"}
    done = replaced(done, targets(list(rows.values())))
    states = [r.state for r in rows.values()] + [t.state for t in own]
    for ref in {ref for s in states for ref in pi.waits(s)} - done - {t.id for t in own}:
        plan_id, dot, _n = ref.partition(".")
        if not dot:
            continue
        if plan_id in done:
            done.add(ref)
        elif plan_id in rows and rows[plan_id].state.kind != "superseded":
            try:
                text = source.shared(rows[plan_id].path)
                there = pi.read_plan(text).tasks if text else []
            except (PageError, _Stop):  # another plan's broken file stops nothing here: its task is not done
                continue
            done |= {t.id for t in there if t.id == ref and t.state.kind == "done"}
    return done


def never(rows: list[pi.Row], plans: dict[str, pi.Plan | None], done: set[str]) -> dict[str, tuple[str, str]]:
    """{task ID: (the ID it needs, what is wrong with it)} of each unfinished task that can never start, whatever the
    user answers and whatever else gets finished: what it needs was dropped, is in a loop with it, is unknown, or can
    itself never start. A plan whose file is missing or has no task table may still finish."""
    live_rows = [r for r in rows if unfinished(r.state) and r.id not in done]
    by = targets(rows)
    done = replaced(done | {r.id for r in rows if r.state.kind == "done"}, by)
    tables = {r.id: plans[r.id].tasks if plans.get(r.id) else [] for r in live_rows}
    done |= {t.id for tasks in tables.values() for t in tasks if t.state.kind == "done"}
    by_id = {t.id: t for tasks in tables.values() for t in tasks}
    left, needs = {}, {}
    for row in live_rows:
        tasks = tables[row.id]
        core, held = pi.open_core(tasks, done), pi.held_back(tasks, done)
        for t in tasks:
            if t.state.kind in ("open", "waiting") and t.id not in done:
                wait = pi.waits(t.state)
                left[t.id] = t
                needs[t.id] = []
                for ref in (*t.needs, *wait, *row.needs, *(core if t.id in held else [])):
                    seen = set()  # a need on a superseded plan is a need on the one that replaces it
                    while ref.partition(".")[0] in by and ref not in done and ref not in seen:
                        seen.add(ref)
                        ref = by[ref.partition(".")[0]] or ref
                    needs[t.id].append(ref)
    of_plan = {ident: [t.id for t in tasks if t.id in left] for ident, tasks in tables.items()}
    # built or set aside: not stuck, so nothing behind it is stuck for its sake
    can: set[str] = {t.id for t in by_id.values() if t.state.kind in ("land", "later")}

    def met(ref: str) -> bool:
        if ref in done or ref.partition(".")[0] in done or ref in can:
            return True
        return ref in of_plan and all(i in can for i in of_plan[ref])

    grown = True
    while grown:
        grown = False
        for ident, task in left.items():
            if ident not in can and ((task.state.kind, task.state.arg) == ("waiting", "you")
                                     or all(met(ref) for ref in needs[ident])):
                can.add(ident)
                grown = True

    def loops(ref: str, ident: str) -> bool:
        seen, queue = set(), [ref]
        while queue:
            at = queue.pop()
            if at == ident:
                return True
            if at not in seen:
                seen.add(at)
                queue += needs.get(at, of_plan.get(at, []))
        return False

    out = {}
    for ident in left:
        if ident in can:
            continue
        ref = next(r for r in needs[ident] if not met(r))
        if ref in by_id and by_id[ref].state.kind == "dropped":
            wrong = "is dropped"
        elif ref not in left and ref not in of_plan:
            wrong = UNKNOWN
        elif loops(ref, ident):
            wrong = "waits on it in turn (a loop)"
        else:
            wrong = "can never start itself"
        out[ident] = (ref, wrong)
    return out


def live(row: pi.Row, done: set[str]) -> bool:
    """Whether the row may be offered: open, or waiting on an ID that is done. A derived row of the current layout is
    offered while it is not finished; its tasks say whether anything can be built."""
    if row.state.new:
        return unfinished(row.state)
    return movable(row.state, done)


def eligible(rows: list[pi.Row], done: set[str], claimed: Callable[[str], bool] = lambda _ident: False) -> list[pi.Row]:
    """Open rows, and rows whose wait is over, in index order, whose every Need is done and which no other session
    holds."""
    done = replaced(done | {r.id for r in rows if r.state.kind == "done"}, targets(rows))
    return [r for r in rows if live(r, done) and all(n in done for n in r.needs) and not claimed(r.id)]


def startable(plan: pi.Plan | None, done: set[str], resumed: bool = False) -> bool:
    """Whether a task of the plan passes `can_start`. A Later task is deferred and does not count, unless an unfinished
    Core task needs it, or `resumed`: work already begun may go on to it once the Core is finished. A plan with no file
    or no task table counts: what is left of it is unknown."""
    if plan is not None and pi.replaced_by(plan.meta) is not None:
        return False
    if plan is None or not plan.tasks:
        return True
    done = done | {t.id for t in plan.tasks if t.state.kind == "done"}
    core, held = pi.open_core(plan.tasks, done), pi.held_back(plan.tasks, done)
    return any(can_start(t, done, held) and (resumed or core or not pi.later(t)) for t in plan.tasks)


def to_check(plan: pi.Plan | None, done: set[str]) -> list[pi.Task]:
    """The open tasks, Later ones aside: what a session started on the plan now would have to prove."""
    tasks = plan.tasks if plan else []
    done = done | {t.id for t in tasks if t.state.kind == "done"}
    return [t for t in tasks if t.id not in done and movable(t.state, done) and not pi.later(t)]


def _has_check(plan: pi.Plan, task: pi.Task) -> bool:
    try:
        section = pi.task_section(plan.text, int(task.id.partition(".")[2]))
    except (PageError, ValueError):
        return False
    return any(not fenced and _CHECK.match(line.rstrip("\r")) for _n, line, fenced in pi._lines(section))


def unready(row: pi.Row, plan: pi.Plan | None, done: set[str]) -> str:
    """What a startable plan lacks before a session can finish it unattended, "" when it is ready: its Touches, and a
    `Check:` line in the section of each task `to_check` names."""
    missing = [] if row.touches else ["Touches"]
    if plan is None:
        missing.append("its plan file")
    elif bare := [t.id for t in to_check(plan, done) if not _has_check(plan, t)]:
        missing.append(f"Check line for {', '.join(bare)}")
    return ", ".join(missing)


def parked_page(source: Source) -> str | None:
    """The line of the page's header (above its first `##` heading) that parks the whole project, else None."""
    for _n, line, fenced in pi._lines(source.shared(source.cfg["progress"]["page"]) or ""):
        if not fenced and line.startswith("## "):
            break
        if not fenced and line.startswith(("**Parked", "> **Parked")):
            return line.rstrip()
    return None


def shared_plan(source: Source, row: pi.Row) -> pi.Plan | None:
    """The plan as the integration branch has it: what a session started now would be given."""
    text = source.shared(row.path)
    if text is None:
        return None
    try:
        return pi.read_plan(text)
    except PageError as exc:
        raise _Stop(BROKEN, f"{row.path}: {exc}") from exc


def later_held(source: Source, rows: list[pi.Row], done: set[str]) -> dict[str, list[str]]:
    """{plan ID: the plans with Core tasks left} for each plan that may not start because it has no Core task at all, as
    one made from a `Deferred` section has none. A plan with Core tasks is ordered by `pi.held_back` alone: its Later
    tasks follow its own Core. A plan that such a Core plan needs or waits on, itself or through
    another, is not held: neither could ever move."""
    done = done | {r.id for r in rows if r.state.kind == "done"}
    core, later, needs = [], [], {}
    for row in rows:
        plan = None if row.id in done or row.state.kind in ("dropped", "superseded") else _read_plan(source, row)
        if plan is None:
            continue
        closed = done | {t.id for t in plan.tasks if t.state.kind == "done"}
        refs = [*row.needs, *(ref for s in (row.state, *(t.state for t in plan.tasks)) for ref in pi.waits(s))]
        needs[row.id] = [ref.partition(".")[0] for ref in refs]
        if pi.open_core(plan.tasks, closed):
            core.append(row.id)
        elif all(map(pi.later, plan.tasks)) and any(t.state.kind in ("open", "waiting") and t.id not in closed
                                                    for t in plan.tasks):
            later.append(row.id)
    wanted, queue = set(), [ref for ident in core for ref in needs[ident]]
    while queue:
        if (ident := queue.pop()) not in wanted:
            wanted.add(ident)
            queue += needs.get(ident, [])
    return {ident: core for ident in later if core and ident not in wanted}


def _left(plan: pi.Plan | None, done: set[str]) -> list[pi.Task]:
    return [t for t in plan.tasks if unfinished(t.state) and t.id not in done] if plan else []


def parked(plan: pi.Plan | None, done: set[str]) -> bool:
    """Whether the plan has tasks left and every one is Later: no session takes it up until the user unparks it."""
    left = _left(plan, done)
    return bool(left) and all(map(pi.later, left))


def behind_parked(rows: list[pi.Row], plans: dict[str, pi.Plan | None], done: set[str]) -> list[tuple[str, str]]:
    """(plan ID, parked plan ID) for each parked plan that unfinished work of another plan needs or waits on."""
    live_rows = [r for r in rows if unfinished(r.state) and r.id not in done]
    done = done | {r.id for r in rows if r.state.kind == "done"}
    done |= {t.id for plan in plans.values() if plan for t in plan.tasks if t.state.kind == "done"}
    aside = {r.id for r in live_rows if parked(plans.get(r.id), done)}
    out = []
    for row in live_rows:
        if row.id in aside:
            continue
        tasks = _left(plans.get(row.id), done)
        refs = [*row.needs, *(n for t in tasks for n in t.needs),
                *(ref for s in (row.state, *(t.state for t in tasks)) for ref in pi.waits(s))]
        out += dict.fromkeys((row.id, ref.partition(".")[0]) for ref in refs
                             if ref not in done and ref.partition(".")[0] in aside)
    return out


def behind_words(plan_id: str, parked_id: str) -> str:
    return f"{plan_id} waits for {parked_id}, which is parked: unpark it or drop the need"


def _many(count: int, one: str, several: str) -> str:
    return f"1 {one}" if count == 1 else f"{count} {several}"


def _nothing(source: Source, rows: list[pi.Row], done: set[str], claimed: Callable[[str], bool]) -> str:
    """What to say when no plan is offered: open work is not finished work, so every task left is counted. It waits on
    the user, its plan is held by another session or as Later, it can never start, or it waits for other work. A plan is
    held as Later when every task left in it is Later and not all of them wait on the user."""
    open_rows = [r for r in rows if unfinished(r.state) and r.id not in done]
    plans = {row.id: _read_plan(source, row) for row in open_rows}
    stuck = never(rows, plans, done)
    asked = sessions = lost = built = other = 0
    held = []
    for row in open_rows:
        left = _left(plans[row.id], done)
        waiting = [t for t in left if t.state.kind == "waiting" and t.state.arg == "you"]
        asked += len(waiting)
        if claimed(row.id) and (left or plans[row.id] is None):
            sessions += 1
            continue
        rest = [t for t in left if t not in waiting and t.id not in stuck]
        built += sum(t.state.kind == "land" for t in rest)
        rest = [t for t in rest if t.state.kind != "land"]
        lost += sum(t.id in stuck for t in left)
        if rest and all(map(pi.later, left)):
            held.append(row.id)
        else:
            other += len(rest)
    parts = []
    if asked:
        parts.append(_many(asked, "task waits on you", "tasks wait on you"))
    if held:
        parts.append(f"{_many(len(held), 'plan', 'plans')} held as Later ({', '.join(held)})")
    if sessions:
        parts.append(_many(sessions, "plan held by another session", "plans held by another session"))
    if lost:
        parts.append(f"{_many(lost, 'task', 'tasks')} can never start (see check)")
    if built:
        parts.append(_many(built, "task is built, to land", "tasks are built, to land"))
    if other:
        parts.append(_many(other, "task waits for other work", "tasks wait for other work"))
    return f"progress: nothing to start: {', '.join(parts)}" if parts else "progress: nothing open"


def _next_plans(source: Source, limit: int, as_json: bool, claimed: Callable[[str], bool],
                doing: Callable[[str], str | None]) -> int:
    index, done = source.index(), source.done_ids()
    if line := parked_page(source):
        print(line, file=sys.stderr if as_json else sys.stdout)
        if as_json:
            print("[]")
        return REPORT
    found = []
    for row in eligible(index, finished(source, done), claimed):
        if limit and len(found) == limit:
            break
        plan = _read_plan(source, row)
        if row.state.new and row.state.kind != "open" and not (plan and plan.tasks):
            continue
        if not startable(plan, finished(source, done, plan)):
            continue
        tasks = plan.tasks if plan else []
        missing = unready(row, shared_plan(source, row), finished(source, done, plan))
        found.append({"id": row.id, "title": row.title, "path": row.path, "needs": row.needs, "touches": row.touches,
                      "state": f"doing {branch}" if (branch := doing(row.id)) else pi.format_state(row.state),
                      "tasks_done": sum(t.state.kind == "done" for t in tasks), "tasks_total": len(tasks),
                      **({"not_ready": missing} if missing else {})})
    if as_json:
        print(json.dumps(found))
    elif found:
        for r in found:
            lacks = f"  not ready: {r['not_ready']}" if "not_ready" in r else ""
            print(f"{r['id']}  {r['state']}  {r['tasks_done']}/{r['tasks_total']}  {r['title']}  ({r['path']}){lacks}")
    else:
        print(_nothing(source, index, done, claimed))
    return OK if found else REPORT


def _next_task(source: Source, plan_id: str, claimed: Callable[[str], bool]) -> int:
    from orchkit import progress_scope  # it imports this module

    _row, plan = _plan_of(source, plan_id)
    if (by := pi.replaced_by(plan.meta)) is not None:
        print(f"progress: nothing open in {plan_id}: superseded by {by or 'no plan it names'}")
        return REPORT
    done = finished(source, source.done_ids(), plan)
    held = pi.held_back(plan.tasks, done)
    if core := later_held(source, source.index(), source.done_ids()).get(plan_id):
        print(f"progress: nothing open in {plan_id}: Later tasks start after the Core tasks of {', '.join(core)}")
        return REPORT
    for task in plan.tasks:
        if can_start(task, done, held) and not claimed(task.id):
            if task.id in progress_scope.unchecked(plan, plan_id):
                print(progress_scope.refusal(plan, plan_id))
                return REPORT
            label = "check" if task.state.new else "done when"
            print(f"{task.id}  {task.title}  ({label}: {task.done_when})")
            return OK
    why = f": Later tasks start after the Core {', '.join(pi.open_core(plan.tasks, done))}" if held else ""
    print(f"progress: nothing open in {plan_id}{why}")
    return REPORT


def _table(text: str, lines: list[str], task_line: int | None = None) -> list[str]:
    """The task table's header and separator, then every row, or only the row on `task_line`."""
    table = pi._find_table(text, pi.TASK_HEADER)
    if table is None:
        return []
    rows = [n for n, _ in table.rows if task_line in (None, n)]
    return [lines[n - 1] for n in (table.line, table.line + 1, *rows)]


def _constraints(text: str) -> str:
    """`## Global Constraints`, cut at the first task heading: a plan need not put another H2 before its tasks."""
    body = pi._section_body(text, "Global Constraints")
    out = []
    for _n, line, fenced in pi._lines(body):
        if not fenced and TASK.match(line):
            break
        out.append(line)
    body = "\n".join(out).strip().removesuffix("---").strip()
    return f"## Global Constraints\n\n{body}" if body else ""


def _core_first(source: Source, plan: pi.Plan, ident: str) -> None:
    """Refuse a Later task, not yet closed, while its plan has an unfinished Core task."""
    done = source.done_ids()
    if ident in pi.held_back(plan.tasks, done) and any(
            t.id == ident and t.state.kind in ("open", "waiting") for t in plan.tasks):
        raise _Stop(REPORT, f"progress: {ident} is Later; first finish or drop the Core tasks "
                            f"{', '.join(pi.open_core(plan.tasks, done))}")


def _held(source: Source, plan: pi.Plan, plan_id: str) -> list[str]:
    """One line naming the tasks of the plan that may not start yet; empty when none is held."""
    done = source.done_ids()
    held = pi.held_back(plan.tasks, done)
    names = [t.id for t in plan.tasks if t.id in held and t.id not in done and t.state.kind in ("open", "waiting")]
    if not names:
        return []
    return [f"held until the Core tasks {', '.join(pi.open_core(plan.tasks, done))} are done or dropped: "
            f"{', '.join(names)}; take each task from `orchkit progress next {plan_id}`"]


def _show(source: Source, ident: str, doing: Callable[[str], str | None] = lambda _ident: None,
          started: Callable[[str], bool] = lambda _ident: False) -> int:
    if not (pi._PLAN_ID.fullmatch(ident) or pi._TASK_ID.fullmatch(ident)):
        raise _Stop(REPORT, f"progress: no plan or task {ident!r}")
    row, plan = _plan_of(source, ident)
    text = plan.text
    lines = [line.rstrip("\r") for line in text.split("\n")]
    held_line = []
    if "." not in ident:
        held_line = _held(source, plan, row.id)
        front = lines[:lines.index("---", 1) + 1] if plan.meta else []
        requirement = f"## Requirement\n\n{plan.requirement}" if plan.requirement else ""
        table = _table(text, lines)
        parts = ["\n".join(front), requirement, "\n".join(["## Tasks", "", *table]) if table else ""]
    else:
        task = next((t for t in plan.tasks if t.id == ident), None)
        if task is None:
            raise _Stop(REPORT, f"progress: no task {ident} in {row.path}")
        if not started(ident):
            _core_first(source, plan, ident)
        try:
            section = pi.task_section(text, int(ident.partition(".")[2]))
        except PageError as exc:
            raise _Stop(BROKEN, f"{row.path}: {exc}") from exc
        parts = [_constraints(text), "\n".join(_table(text, lines, task.line)),
                 section.replace("\r\n", "\n").strip().removesuffix("---").strip()]
    # A live claim is said here, never written to a file: the ID's own, its plan's, or the plan's tasks'.
    held = [ident, row.id] if "." in ident else [ident, *(t.id for t in plan.tasks)]
    says = [f"{i}: doing {branch}" for i in dict.fromkeys(held) if (branch := doing(i))]
    print("\n\n".join(p for p in ["\n".join(says + held_line), *parts] if p))
    return OK


def _run(verb: str, work: Callable[[], int]) -> int:
    try:
        return work()
    except _Stop as stop:
        if stop.code == BROKEN:
            print(f"orchkit: progress: {verb}: {stop.message}", file=sys.stderr)
        else:
            print(stop.message)
        return stop.code


def _usage(message: str) -> int:
    print(f"orchkit: progress: {message}", file=sys.stderr)
    return USAGE


def next_cmd(argv: list[str], ctx: dict, root: Path, claimed: Callable[[str], bool] = lambda _ident: False,
             doing: Callable[[str], str | None] = lambda _ident: None) -> int:
    """`next --plan [--limit N] [--json]` or `next <plan ID>`."""
    plans = as_json = False
    limit, ids, rest = None, [], list(argv)
    while rest:
        arg = rest.pop(0)
        if arg == "--plan":
            plans = True
        elif arg == "--json":
            as_json = True
        elif arg == "--limit":
            if not rest or not rest[0].isdigit():
                return _usage("next: --limit needs a number, 0 for all")
            limit = int(rest.pop(0))
        elif arg.startswith("-"):
            return _usage(f"next: unknown argument {arg!r}")
        else:
            ids.append(arg)
    if plans and not ids:
        limit = DEFAULT_LIMIT if limit is None else limit
        return _run("next", lambda: _next_plans(Source(ctx, root), limit, as_json, claimed, doing))
    if len(ids) == 1 and not plans and not as_json and limit is None:
        return _run("next", lambda: _next_task(Source(ctx, root), ids[0], claimed))
    return _usage("next needs --plan [--limit N] [--json], or one plan ID")


def show_cmd(argv: list[str], ctx: dict, root: Path, doing: Callable[[str], str | None] = lambda _ident: None,
             started: Callable[[str], bool] = lambda _ident: False) -> int:
    """`show <plan ID>` or `show <task ID>`."""
    if len(argv) != 1 or argv[0].startswith("-"):
        return _usage("show needs one plan or task ID")
    return _run("show", lambda: _show(Source(ctx, root), argv[0], doing, started))
