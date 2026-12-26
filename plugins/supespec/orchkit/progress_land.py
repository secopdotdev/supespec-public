"""`orchkit progress land`: the one commit on the integration branch that closes a plan.

The plan's status, its index row, its line on the finished-plans page, its handoffs' status, the counts and the
overview change together.
`land S` moves the finished tasks of the standing small-changes plan instead; that plan and its row stay.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

from orchkit import OK, REPORT, USAGE, layout, progress_claims, progress_index as pi, progress_overview as po
from orchkit import progress_read as pr, progress_tick, progress_write
from orchkit.progress_page import PageError

SMALL_ID = "S"
SMALL_BATCH = 15
FINISHED = ("done", "dropped")
HANDOFFS = layout.place(layout.load(), "handoff")
_DONE_PAGE = "\n".join(["# Finished plans", "", "| " + " | ".join(po.DONE_HEADER) + " |",
                        "|---" * len(po.DONE_HEADER) + "|", ""])


def _refuse(message: str) -> progress_write.Refused:
    return progress_write.Refused(message)


def _open_row(work: Path, cfg: dict, ident: str) -> tuple[str, pi.Row, str]:
    """(index text, the plan's row, the plan's text)."""
    page = po.read(work / cfg["progress"]["page"])
    if page is None or pi.layout(page) != "split":
        raise _refuse(pr.NOT_SPLIT.removeprefix("progress: "))
    row = next((r for r in pi.read_index(page) if r.id == ident), None)
    if row is None:
        raise _refuse(f"no plan {ident} in the index")
    text = po.read(work / row.path)
    if text is None:
        raise _refuse(f"no plan file {row.path}")
    return page, row, text


def _without_lines(text: str, numbers: set[int]) -> str:
    return "\n".join(line for n, line in enumerate(text.split("\n"), 1) if n not in numbers)


def _add_finished(work: Path, cfg: dict, lines: list[list[str]]) -> Path:
    path = work / cfg["progress"]["done_page"]
    text = po.read(path) or _DONE_PAGE
    if not any(t.header == po.DONE_HEADER for t in pi._tables(text)):
        text = text.rstrip("\r\n") + "\n\n" + _DONE_PAGE.partition("\n\n")[2]
    for cells in lines:
        text = pi.append_row(text, po.DONE_HEADER, cells)
    progress_write.save(work, path, text)
    return path


def _title_link(cfg: dict, title: str, rel: str) -> str:
    return f"[{title.replace('](', '] (')}]({po.link(rel, cfg['progress']['done_page'])})"


def _whole(text: str, task: pi.Task) -> str:
    """The task's title; the done page keeps all of it, since its section leaves the plan."""
    try:
        return pi.full_title(pi.task_section(text, int(task.id.partition(".")[2]))) or task.title
    except PageError:
        return task.title


def _set_status(text: str, status: str, rel: str) -> str:
    lines = text.split("\n")
    if pi._front_matter(text).get("status") is None:
        raise _refuse(f"{rel}: its header has no 'status:' line")
    n = next(i for i, line in enumerate(lines) if line.startswith("status:"))
    lines[n] = f"status: {status}" + ("\r" if lines[n].endswith("\r") else "")
    return "\n".join(lines)


def _tick(work: Path, rel: str, ticks: dict[str, str], done: set[str]) -> None:
    """Apply the `--done` ticks in an order their Needs allow."""
    left = dict(ticks)
    while left:
        plan = pi.read_plan(po.read(work / rel))
        have = done | {t.id for t in plan.tasks if t.state.kind == "done"}
        ready = next((t.id for t in plan.tasks if t.id in left and all(n in have for n in t.needs)), next(iter(left)))
        progress_write.save(work, work / rel, progress_tick._ticked(work, rel, ready, left.pop(ready), done))


def _check_merge(work: Path, merge: str, branch: str) -> None:
    if not progress_tick._SHA.fullmatch(merge) or pr._git(work, "merge-base", "--is-ancestor", merge, "HEAD")[0] != 0:
        raise _refuse(f"--merge {merge} is not a commit reachable from {branch}")


def _check_proofs(work: Path, tasks: list[pi.Task]) -> None:
    """A done task leaves its plan, or closes it, only with a proof, however its State was set."""
    bad = []
    for task in tasks:
        try:
            progress_tick._check_proof(work, task.proof)
        except pr._Stop:
            bad.append(task.id)
    if bad:
        raise _refuse(f'{", ".join(bad)}: done without a proof "<sha>; <check that passed>"; set each open, then run '
                      '`orchkit progress done <task ID> --proof "<sha>; <check>"`')


def _handoffs(work: Path):
    """(path, text) of each handoff that can be read as one; a link or a file outside the tree is not."""
    for path in sorted((work / HANDOFFS).glob("*.md")):
        if path.is_symlink() or not path.resolve().is_relative_to(work.resolve()):
            continue
        try:
            yield path, path.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue


def _value(meta: dict[str, str], key: str) -> str:
    """A header value without the quotes around it."""
    value = meta.get(key, "").strip()
    return value[1:-1] if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'" else value


def _left_open(work: Path, ident: str) -> set[str]:
    """The open handoffs that mention the plan or a task of it."""
    named = re.compile(rf"(?<![A-Za-z0-9]){ident}(?![A-Za-z0-9])")
    return {path.relative_to(work).as_posix() for path, text in _handoffs(work)
            if named.search(text) and _value(pi._front_matter(text.removeprefix("\ufeff")), "status") == "open"}


def _close_handoffs(work: Path, ident: str) -> list[Path]:
    """Set `status: done` in every open handoff of the plan, changing no other byte. A file that cannot be read as one
    is left alone, so it never blocks a landing."""
    closed = []
    for path, text in _handoffs(work):
        meta = pi._front_matter(text)
        if _value(meta, "item") != ident or _value(meta, "status") != "open":
            continue
        lines = text.split("\n")
        for n in range(1, next(i for i in range(1, len(lines)) if lines[i].rstrip() == "---")):
            if lines[n].startswith("status:"):
                lines[n] = "status: done" + ("\r" if lines[n].endswith("\r") else "")
        progress_write.save(work, path, "\n".join(lines))
        closed.append(path)
    return closed


def _close(work: Path, cfg: dict, ident: str, merge: str | None, proof: str, why: str | None,
           ticks: dict[str, str], done: set[str]) -> list[Path]:
    page, row, _text = _open_row(work, cfg, ident)
    if (by := pi.replaced_by(pi._front_matter(_text))) is not None:
        raise _refuse(f"{ident} is superseded {by}: it is never landed".replace("  ", " "))
    if merge is not None:
        _check_merge(work, merge, cfg["project"]["integration_branch"])
    if why is None:  # landing is what was left of a built task
        built = [t.id for t in pi.read_plan(_text).tasks if t.state.kind == "land"]
        ticks = {**{ident: f"{merge[:10]}; {proof}" for ident in built}, **ticks}
    _tick(work, row.path, ticks, done)
    text = po.read(work / row.path)
    tasks = pi.read_plan(text).tasks
    if not tasks:
        raise _refuse(f"{ident} has no tasks in {row.path}")
    allowed = FINISHED if why is None else ("dropped",)
    if left := [t.id for t in tasks if t.state.kind not in allowed]:
        raise _refuse(f"{ident} stays open: {', '.join(left)} not {' or '.join(allowed)}")
    _check_proofs(work, [t for t in tasks if t.state.kind == "done"])
    status, sha, check = ("done", merge, proof) if why is None else ("dropped", "dropped", why)
    progress_write.save(work, work / row.path, _set_status(text, status, row.path))
    progress_write.save(work, work / cfg["progress"]["page"], _without_lines(page, {row.line}))
    finished = _add_finished(work, cfg, [[ident, _title_link(cfg, row.title, row.path), pi.today(), sha, check]])
    return [work / row.path, finished, *_close_handoffs(work, ident), *po.rebuild(work, cfg)]


def _close_small(work: Path, cfg: dict) -> tuple[list[Path], int]:
    _page, row, text = _open_row(work, cfg, SMALL_ID)
    finished = [t for t in pi.read_plan(text).tasks if t.state.kind in FINISHED]
    if len(finished) < SMALL_BATCH:
        raise _refuse(f"{len(finished)} finished tasks in {row.path}; they move at {SMALL_BATCH}")
    _check_proofs(work, [t for t in finished if t.state.kind == "done"])
    lines = []
    for t in finished:
        if t.state.kind == "dropped":
            sha, check = "dropped", t.state.why
        else:
            found = progress_tick._SHA.search(t.proof)
            sha, check = found[0], t.proof
        lines.append([t.id, _title_link(cfg, _whole(text, t), row.path), t.state.arg, sha, check])
    newline = "\r\n" if "\r\n" in text else "\n"
    text = _without_lines(text, {t.line for t in finished})
    for t in finished:
        try:
            section = pi.task_section(text, int(t.id.partition(".")[2]))
        except PageError:
            continue  # a task without a section has only its row
        text = text.replace(section, "", 1)
    progress_write.save(work, work / row.path, text.rstrip("\r\n") + newline)
    done_page = _add_finished(work, cfg, lines)
    return [work / row.path, done_page, *po.rebuild(work, cfg)], len(finished)


def _land(ctx: dict, root: Path, ident: str, opts: dict, ticks: dict[str, str], push: bool) -> int:
    cfg, owner = ctx["cfg"], opts.get("--owner")
    if ident == SMALL_ID:
        moved: dict = {}

        def mutate(work: Path) -> list[Path]:
            files, moved["n"] = _close_small(work, cfg)
            return files

        sha = progress_write.commit(ctx, mutate, "progress: finished S tasks", owner, push)
        print(f"progress: moved {moved['n']} finished S tasks ({sha[:10]})")
        return OK
    for proof in ticks.values():
        progress_tick._check_proof(root, proof)
    claims = progress_claims.Claims(ctx)
    held = [i for i in claims.all() if i.partition(".")[0] == ident]
    for i in [ident, *held, *ticks]:
        progress_tick._check_free(ctx, i)
    source = pr.Source(ctx, root)
    done = source.done_ids() | {r.id for r in source.index() if r.state.kind == "done"}
    done = pr.replaced(done, pr.targets(source.index()))
    why = opts.get("--dropped")
    left: set[str] = set()

    def closing(work: Path) -> list[Path]:
        files = _close(work, cfg, ident, opts.get("--merge"), opts.get("--proof", ""), why, ticks, done)
        left.update(_left_open(work, ident))
        return files

    sha = progress_write.commit(ctx, closing, f"progress: {ident} {'landed' if why is None else 'dropped'}", owner, push)
    print(f"progress: {ident} {'landed' if why is None else 'dropped'} ({sha[:10]})")
    # an untracked handoff of this tree is in no commit, so the landing did not see it
    code, out = pr._git(root, "ls-files", "--others", "--exclude-standard", "-z", "--", HANDOFFS)
    untracked = set(out.split("\0")) if code == 0 else set()
    left |= {rel for rel in _left_open(root, ident) if rel in untracked}
    if left:
        print(f"progress: open handoffs that mention {ident} and were not closed: {', '.join(sorted(left))}")
    for i in held:
        progress_claims._release(ctx, i)
    return OK


def _parse(argv: list[str]) -> tuple[str, dict[str, str], dict[str, str], bool]:
    """(ID, options, --done ticks, --push); raises ValueError on a wrong combination."""
    ids, opts, ticks, push, rest = [], {}, {}, False, list(argv)
    while rest:
        arg = rest.pop(0)
        if arg == "--push":
            push = True
        elif arg in ("--merge", "--proof", "--done", "--dropped", "--owner"):
            if not rest:
                raise ValueError(f"{arg} needs a value")
            value = rest.pop(0)
            if arg != "--done":
                opts[arg] = " ".join(value.split())
                continue
            task, found, proof = value.partition("=")
            if not found or not re.fullmatch(pi._TASK_ID, task) or task in ticks:
                raise ValueError("--done is <task ID>=<proof>, once for each task")
            ticks[task] = " ".join(proof.split())
        elif arg.startswith("-"):
            raise ValueError(f"unknown argument {arg!r}")
        else:
            ids.append(arg)
    if len(ids) != 1 or not pi._PLAN_ID.fullmatch(ids[0]):
        raise ValueError("needs one plan ID")
    given = set(opts) - {"--owner"}
    if ids[0] == SMALL_ID:
        if given or ticks:
            raise ValueError("S takes only --owner and --push")
    elif not (given == {"--merge", "--proof"} and opts["--merge"] and opts["--proof"]
              or given == {"--dropped"} and opts["--dropped"] and not ticks):
        raise ValueError('needs --merge <sha> --proof "<live check>", or --dropped "<why>"')
    if any(task.partition(".")[0] != ids[0] for task in ticks):
        raise ValueError(f"--done takes tasks of {ids[0]}")
    return ids[0], opts, ticks, push


def land_cmd(argv: list[str], ctx: dict, root: Path) -> int:
    """`land <ID> --merge <sha> --proof C [--done <task>=<proof>]...`, `land <ID> --dropped W`, `land S`."""
    try:
        ident, opts, ticks, push = _parse(argv)
    except ValueError as exc:
        print(f"orchkit: progress: land: {exc}", file=sys.stderr)
        return USAGE

    def guarded() -> int:
        try:
            return _land(ctx, root, ident, opts, ticks, push)
        except progress_write.Refused as exc:
            raise pr._Stop(exc.code, f"progress: {exc.message}") from exc
        except PageError as exc:
            raise pr._Stop(REPORT, f"progress: {exc}") from exc

    return pr._run("land", guarded)
