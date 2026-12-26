"""`orchkit progress done` and `wait`: the two writers of a task's State and Proof.

A plan's own branch changes its file, so a task of an R plan is written into this worktree and not committed: the tick
lands with the code. Several sessions share the S plan, so its tasks are committed on the integration branch. So is the
index row, which `wait` turns when no other task of the plan can move.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

from orchkit import OK, REPORT, USAGE, progress_claims, progress_index as pi, progress_read as pr, progress_write
from orchkit.progress_page import PageError

WAITING = "Waiting on you:"
_SHA = re.compile(r"\b[0-9a-f]{7,40}\b")
_WORD = re.compile(r"[A-Za-z0-9]")
_FINISHED = ("done", "dropped", "land")  # `land`: built, and `progress land` ticks it itself
_DONE_WITH = "`orchkit progress done <task ID> --proof \"<sha>; <check>\"`"
_NO_REASON = (f"needs --reason ({', '.join(pi.WAIT_REASONS)}) and --tried \"<what was tried>\". Without one of these "
              "reasons, do the step yourself or hand it to a session that can; a denied call is reported as denied")


def _land(plan_id: str) -> str:
    rest = "" if plan_id == "S" else ' --merge <sha> --proof "<live check>"'
    return f"`orchkit progress land {plan_id}{rest}`"


def _finished_hint(plan_id: str, plan: pi.Plan) -> str:
    """What closes an R plan whose tasks are all finished; "" for any other plan."""
    if plan_id == "S" or not plan.tasks or any(t.state.kind not in _FINISHED for t in plan.tasks):
        return ""
    return f"every task of {plan_id} is finished: once this is merged, close it with {_land(plan_id)}"


def _plan_step(source, ident: str) -> str:
    """The answer to `done <plan ID>`: the step that can work for this plan now."""
    from orchkit import progress_land  # it imports this module

    row = next((r for r in source.index() if r.id == ident), None)
    if row is None:
        if ident in source.done_ids():
            return f"{ident} is closed already; there is nothing to tick"
        return f"no plan {ident} in the index"
    if row.state.kind == "superseded":
        return f"{ident} is {pi.format_state(row.state)}: it is never landed"
    plan = pr._read_plan(source, row)
    if plan is None:
        return f"no plan file {row.path}"
    if (by := pi.replaced_by(plan.meta)) is not None:  # the row turns superseded only when the page is rewritten
        return f"{ident} is {f'superseded {by}'.rstrip()}: it is never landed"
    if not plan.tasks:
        return f"{ident} is a plan with no tasks in {row.path}; there is nothing to tick"
    small = ident == progress_land.SMALL_ID
    finished = progress_land.FINISHED if small else _FINISHED
    left = [t.id for t in plan.tasks if t.state.kind not in finished]
    steps = []
    if left:
        steps.append(f"{', '.join(left)} not done or dropped; tick each finished one with {_DONE_WITH}")
    if small:
        count = len(plan.tasks) - len(left)
        if count >= progress_land.SMALL_BATCH:
            steps.append(f"{count} tasks are finished: move them with {_land(ident)}")
        elif not left:
            steps.append(f"no unfinished task; its {count} finished tasks stay until there are "
                         f"{progress_land.SMALL_BATCH}")
        return f"{ident} is a plan{' and ' if left else ' with '}{'; '.join(steps)}"
    return f"{ident} is a plan" + (f" and {steps[0]}" if left else f"; {_finished_hint(ident, plan)}")


def _check_split(ctx: dict, source, what: str, by_hand: str) -> None:
    """Refuse an unsplit page before anything is asked of the ID: no verb of this module can write it."""
    page = ctx["cfg"]["progress"]["page"]
    text = source.shared(page)
    if text is not None and pi.layout(text) != "split":
        if pr.not_split(source.root, ctx["cfg"]) != pr.NOT_SPLIT:  # split here, only its commit is missing
            branch = ctx["cfg"]["project"]["integration_branch"]
            raise pr._Stop(REPORT, f"progress: the split is not committed on {branch} yet, so {by_hand} by hand in "
                                   "its plan file, or commit the split there first and run this again")
        raise pr._Stop(REPORT, f"progress: this page is not split yet, so {what} by hand in {page} "
                               "(`orchkit progress split` moves the page to the split layout, a separate job)")


def _check_task_id(ident: str) -> None:
    if not pi._TASK_ID.fullmatch(ident):
        raise pr._Stop(REPORT, f"progress: no task {ident!r}")


def _check_proof(root: Path, proof: str) -> None:
    """A commit of this repository, and at least one other word: what was run."""
    for found in _SHA.finditer(proof):
        rest = proof[:found.start()] + proof[found.end():]
        if _WORD.search(rest) and pr._git(root, "rev-parse", "--verify", "-q", f"{found[0]}^{{commit}}")[0] == 0:
            return
    raise pr._Stop(REPORT, 'progress: --proof needs "<sha>; <check that passed>", the sha a commit of this repository')


def _check_free(ctx: dict, ident: str) -> None:
    claims = progress_claims.Claims(ctx)
    for held in (ident.partition(".")[0], ident):
        if claims.claimed(held):
            raise progress_claims._busy(held, claims.all()[held])


def _load(root: Path, rel: str, ident: str, closing: bool = False) -> tuple[str, pi.Plan, pi.Task]:
    text = pr._working(root, rel)
    if text is None:
        raise pr._Stop(REPORT, f"progress: no plan file {rel} in {root}")
    plan = pi.read_plan(text)
    if (by := pi.replaced_by(plan.meta)) is not None:
        raise pr._Stop(REPORT, f"progress: {ident} is in a plan superseded {by}".rstrip())
    task = next((t for t in plan.tasks if t.id == ident), None)
    if task is None:
        raise pr._Stop(REPORT, f"progress: no task {ident} in {rel}")
    if task.state.kind in ("done", "dropped"):
        hint = _finished_hint(ident.partition(".")[0], plan) if closing else ""
        raise pr._Stop(REPORT, f"progress: {ident} is {pi.format_state(task.state)}" + (hint and f"; {hint}"))
    return text, plan, task


def _ticked(root: Path, rel: str, ident: str, proof: str, done: set[str]) -> str:
    text, plan, task = _load(root, rel, ident, closing=True)
    done = done | {t.id for t in plan.tasks if t.state.kind == "done"}
    if missing := [need for need in task.needs if need not in done]:
        raise pr._Stop(REPORT, f"progress: {ident} needs {', '.join(missing)}, not done yet")
    text = pi.set_cells(text, task.line, {"State": f"done {pi.today()}", "Proof": proof})
    return _with_waiting(text, ident, None) if task.state.kind == "waiting" else text


def _with_waiting(text: str, ident: str, line: str | None) -> str:
    """`text` with the task's waiting line replaced by `line`, directly under the heading; None only removes it. In the
    current layout a task needs no notes, so a missing heading is added for a question."""
    n = int(ident.partition(".")[2])
    try:
        section = pi.task_section(text, n)
    except PageError:
        table = pi._find_table(text, pi.TASK_HEADER)
        if table is None or table.header != pi.NEW_TASK_HEADER:
            raise
        if line is None:
            return text
        newline = "\r\n" if "\r\n" in text else "\n"
        notes = "" if f"## {pi.NOTES_SECTION}" in text else f"## {pi.NOTES_SECTION}{newline * 2}"
        text = f"{text.rstrip()}{newline * 2}{notes}### {ident}{newline}"
        section = pi.task_section(text, n)
    start = text.index(section)
    lines = section.split("\n")
    first = next((i for i in range(1, len(lines)) if lines[i].strip()), None)
    if first is not None and lines[first].startswith(WAITING):
        del lines[first]
    if line is not None:
        cr = "\r" if "\r\n" in text else ""
        lines[0] = lines[0].rstrip("\r") + cr
        lines.insert(1, line + cr)
        if len(lines) == 2:  # the heading ended the file
            lines[1] = line
    return text[:start] + "\n".join(lines) + text[start + len(section):]


def _waited(root: Path, rel: str, ident: str, state: str, line: str | None) -> tuple[str, pi.Plan]:
    """The plan's new text, and the plan it now reads as: a task just waited on may be one that can move now."""
    text, _plan, task = _load(root, rel, ident)
    text = pi.set_cells(text, task.line, {"State": state})
    text = _with_waiting(text, ident, line)
    return text, pi.read_plan(text)


def _stuck(source, plan: pi.Plan, done: set[str]) -> bool:
    """A task just waited on counts again when the ID it waits on is done already."""
    done = pr.finished(source, done, plan)
    held = pi.held_back(plan.tasks, done)
    return not any(pr.can_start(t, done, held) for t in plan.tasks)


def _turn_row(root: Path, page: str, plan_id: str, state: str) -> list[Path]:
    text = pr._working(root, page)
    if text is None or pi.layout(text) != "split":
        raise pr._Stop(REPORT, pr.NOT_SPLIT)
    row = next((r for r in pi.read_index(text) if r.id == plan_id), None)
    if row is None:
        raise pr._Stop(REPORT, f"progress: no plan {plan_id} in the index")
    if row.state.kind not in ("open", "waiting"):
        return []
    turned = pi.set_cells(text, row.line, {"State": state})
    if turned == text:
        return []
    progress_write.save(root, root / page, turned)
    return [root / page]


def _reopens(source, row: pi.Row, text: str, done: set[str]) -> bool:
    """A waiting row whose plan can move again: a task is runnable, or none waits any more."""
    if row.state.kind != "waiting":
        return False
    plan = pi.read_plan(text)
    return not _stuck(source, plan, done) or not any(t.state.kind == "waiting" for t in plan.tasks)


def _open_waits(text: str, task_id: str | None) -> str:
    """`text` with the named task, or each task that waits on an ID outside the plan, set `open` when it waits on an ID.
    A wait on a task of the same plan ends by itself when that task is done."""
    tasks = pi.read_plan(text).tasks
    own = {t.id for t in tasks}
    for t in tasks:
        refs = pi.waits(t.state)
        kept = [] if task_id else [ref for ref in refs if ref in own]
        if refs and (t.id == task_id if task_id else kept != refs):
            state = pi.State("waiting", ", ".join(kept), new=t.state.new) if kept else pi.State("open", new=t.state.new)
            text = pi.set_cells(text, t.line, {"State": pi.format_state(state)})
    return text


def reopen(ctx: dict, root: Path, row: pi.Row, task_id: str | None = None) -> None:
    """For `doing`: the waiting index row, and with `task_id` that waiting task of the S plan, set `open` on the
    integration branch. The waits on an ID are dropped too: in the S plan in the same commit, in another plan's file in
    this tree, uncommitted like a tick."""
    page = ctx["cfg"]["progress"]["page"]

    def mutate(work: Path) -> list[Path]:
        files = []
        if task_id:
            text, _plan, task = _load(work, row.path, task_id)
            if task.state.kind == "waiting":
                text = pi.set_cells(text, task.line, {"State": "open"})
                progress_write.save(work, work / row.path, _with_waiting(text, task_id, None))
                files.append(work / row.path)
        if row.id == "S" and (text := pr._working(work, row.path)) is not None and (new := _open_waits(text, task_id)) != text:
            progress_write.save(work, work / row.path, new)
            files.append(work / row.path)
        return list(dict.fromkeys(files)) + _turn_row(work, page, row.id, "open")

    progress_write.commit(ctx, mutate, f"progress: {task_id or row.id} open")
    if row.id != "S":
        with progress_write.plan_lock(ctx, root / row.path):
            text = pr._working(root, row.path)
            if text is not None and (new := _open_waits(text, task_id)) != text:
                progress_write.save(root, root / row.path, new)


def _done(ctx: dict, root: Path, ident: str, proof: str, owner: str | None, push: bool) -> int:
    source = pr.Source(ctx, root)
    _check_split(ctx, source, "no task can be ticked: mark it done", "mark the task done")
    if pi._PLAN_ID.fullmatch(ident):
        raise pr._Stop(REPORT, f"progress: {_plan_step(source, ident)}")
    _check_task_id(ident)
    _check_proof(root, proof)
    _check_free(ctx, ident)
    plan_id = ident.partition(".")[0]
    if all(r.id != plan_id for r in source.index()) and plan_id in source.done_ids():
        raise pr._Stop(REPORT, f"progress: {plan_id} is closed already; there is nothing to tick")
    row, plan = pr._plan_of(source, ident)
    if not progress_claims.started(ctx, ident):
        pr._core_first(source, plan, ident)
    done = source.done_ids() | {r.id for r in source.index() if r.state.kind == "done"}
    done = pr.replaced(done, pr.targets(source.index()))
    page = ctx["cfg"]["progress"]["page"]
    if row.id != "S":
        with progress_write.plan_lock(ctx, root / row.path):
            text = _ticked(root, row.path, ident, proof, done)
            if _reopens(source, row, text, done):  # first: a failure here leaves the task open, so the same command runs again
                progress_write.commit(ctx, lambda work: _turn_row(work, page, row.id, "open"),
                                      f"progress: {row.id} open", owner, push)
                text = _ticked(root, row.path, ident, proof, done)  # the file may have changed during the commit
            progress_write.save(root, root / row.path, text)
        print(f"progress: {ident} done; {row.path} is not committed, commit it with the code")
        if hint := _finished_hint(row.id, pi.read_plan(text)):
            print(f"progress: {hint}")
        return OK

    def mutate(work: Path) -> list[Path]:
        text = _ticked(work, row.path, ident, proof, done)
        progress_write.save(work, work / row.path, text)
        return [work / row.path, *(_turn_row(work, page, row.id, "open") if _reopens(source, row, text, done) else [])]

    sha = progress_write.commit(ctx, mutate, f"progress: {ident} done", owner, push)
    print(f"progress: {ident} done ({sha[:10]})")
    if ident in progress_claims.Claims(ctx).all():
        progress_claims._release(ctx, ident)
    return OK


def _wait(ctx: dict, root: Path, ident: str, state: str, line: str | None, owner: str | None, push: bool) -> int:
    source = pr.Source(ctx, root)
    _check_split(ctx, source, "no wait can be recorded: record it", "record the wait")
    if pi._PLAN_ID.fullmatch(ident):
        raise pr._Stop(REPORT, f"progress: {ident} is a plan; wait on one of its tasks")
    _check_task_id(ident)
    _check_free(ctx, ident)
    row, _plan = pr._plan_of(source, ident)
    done = source.done_ids() | {r.id for r in source.index() if r.state.kind == "done"}
    page = ctx["cfg"]["progress"]["page"]
    message = f"progress: {ident} {state}"

    def mutate(work: Path) -> list[Path]:
        text, plan = _waited(work, row.path, ident, state, line)
        progress_write.save(work, work / row.path, text)
        turned = _turn_row(work, page, row.id, state) if _stuck(source, plan, done) else []
        return [work / row.path, *turned]

    if row.id == "S":
        progress_write.commit(ctx, mutate, message, owner, push)
    else:
        with progress_write.plan_lock(ctx, root / row.path):
            text, plan = _waited(root, row.path, ident, state, line)
            progress_write.save(root, root / row.path, text)
            if _stuck(source, plan, done):  # a failure here leaves the question in place; the same command finishes it
                progress_write.commit(ctx, lambda work: _turn_row(work, page, row.id, state), message, owner, push)
    print(message)
    return OK


def _options(argv: list[str], valued: tuple[str, ...]) -> tuple[list[str], dict[str, str], bool]:
    """(IDs, values by flag, --push); raises ValueError on an unknown or unfinished argument."""
    ids, values, push, rest = [], {}, False, list(argv)
    while rest:
        arg = rest.pop(0)
        if arg == "--push":
            push = True
        elif arg in valued:
            if not rest:
                raise ValueError(f"{arg} needs a value")
            values[arg] = rest.pop(0)
        elif arg.startswith("-"):
            raise ValueError(f"unknown argument {arg!r}")
        else:
            ids.append(arg)
    if len(ids) != 1:
        raise ValueError("needs one task ID")
    return ids, values, push


def _usage(verb: str, message: str) -> int:
    print(f"orchkit: progress: {verb}: {message}", file=sys.stderr)
    return USAGE


def _run(verb: str, work) -> int:
    def guarded() -> int:
        try:
            return work()
        except progress_write.Refused as exc:
            raise pr._Stop(exc.code, f"progress: {exc.message}") from exc
        except PageError as exc:
            raise pr._Stop(REPORT, f"progress: {exc}") from exc

    return pr._run(verb, guarded)


def done_cmd(argv: list[str], ctx: dict, root: Path) -> int:
    """`done <task ID> --proof "<sha>; <check>" [--owner T] [--push]`."""
    try:
        ids, values, push = _options(argv, ("--proof", "--owner"))
    except ValueError as exc:
        return _usage("done", str(exc))
    proof = " ".join(values.get("--proof", "").split())
    return _run("done", lambda: _done(ctx, root, ids[0], proof, values.get("--owner"), push))


def wait_cmd(argv: list[str], ctx: dict, root: Path) -> int:
    """`wait <task ID> (--question Q --pick P --reason R --tried T | --on <ID>) [--owner T] [--push]`."""
    asking = ("--question", "--pick", "--reason", "--tried")
    try:
        ids, values, push = _options(argv, (*asking, "--on", "--owner"))
    except ValueError as exc:
        return _usage("wait", str(exc))
    question, pick, reason, tried = (" ".join(values.get(key, "").split()) for key in asking)
    on = values.get("--on")
    if on is None and question and pick:
        if reason not in pi.WAIT_REASONS or not _WORD.search(tried):
            return _usage("wait", _NO_REASON)
        state, line = "waiting you", f"{WAITING} {pi.asked(question, pick, reason, tried)}"
    elif on is not None and not (set(asking) & set(values)) and on != ids[0] \
            and (pi._PLAN_ID.fullmatch(on) or pi._TASK_ID.fullmatch(on)):
        state, line = f"waiting {on}", None
    else:
        return _usage("wait", "needs --question, --pick, --reason and --tried, or --on <another plan or task ID>")
    return _run("wait", lambda: _wait(ctx, root, ids[0], state, line, values.get("--owner"), push))
