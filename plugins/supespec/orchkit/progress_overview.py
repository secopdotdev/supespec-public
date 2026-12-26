"""The index's task counts and the page for people, both derived from the index, the plan files and the done page.

`rebuild` runs inside the commit that changed one of them; `orchkit progress overview` writes the page alone.
"""
from __future__ import annotations

import posixpath
import re
import subprocess
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path

from orchkit import OK, REPORT, USAGE, paths, progress_claims, progress_index as pi, progress_read as pr, progress_tick
from orchkit import progress_write, roots, statefile
from orchkit.progress_page import PageError, _is_row

FIRST_LINE = "For people. Claude: don't read this, use `orchkit progress next`."
DONE_HEADER = ("ID", "Plan", "Date", "Merge", "Live check")
OLD_OVERVIEW = "docs/overview.md"  # the page for people before the roadmap
MOVED = "moved"  # the Merge cell of the bundle of work finished before the pages moved: not a landing
_LINK = re.compile(r"\[(.*)\]\((.*)\)")


def read(path: Path) -> str | None:
    if not path.is_file():
        return None
    try:
        return path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise progress_write.Refused(f"cannot read {path}: {exc}") from exc


def count(tasks: list[pi.Task]) -> str:
    return f"{sum(t.state.kind == 'done' for t in tasks)} of {len(tasks)}"


def built(tasks: list[pi.Task]) -> str:
    """Built tasks, merged or not: `land` and `done`."""
    return f"{sum(t.state.kind in ('land', 'done') for t in tasks)} of {len(tasks)}"


def counted(row: pi.Row, plan: pi.Plan, of=count) -> str:
    """The row's count cell. A superseded plan's tasks count neither as open nor as done."""
    return "-" if row.state.new and pi.replaced_by(plan.meta) is not None else of(plan.tasks)


def link(rel: str, page: str) -> str:
    """`rel`, a path of the repo, as a link written in the file `page`."""
    return posixpath.relpath(rel, posixpath.dirname(page) or ".")


def _moved(done_page: str) -> set[str]:
    return {cells[0] for _n, line, fenced in pi._lines(done_page) if not fenced and _is_row(line)
            and (cells := [pi._unescape(c) for c in pi._cells(line)])[3:4] == [MOVED]}


def _plan(work: Path, rel: str) -> pi.Plan | None:
    """None when the file is absent or unreadable: one broken plan must not stop another plan's change."""
    try:
        text = read(work / rel)
        return None if text is None else pi.read_plan(text)
    except (PageError, progress_write.Refused):
        return None


def _question(plan: pi.Plan, task: pi.Task) -> str:
    try:
        section = pi.task_section(plan.text, int(task.id.partition(".")[2]))
    except PageError:
        return ""
    return next((line.strip().removeprefix(progress_tick.WAITING).strip() for line in section.split("\n")
                 if line.startswith(progress_tick.WAITING)), "")


_HEADER_BEGIN = "[//]: # (orchkit:begin header)"
_HEADER_END = "[//]: # (orchkit:end header)"
_COUNTED = ("build", "land", "blocked", "yours", "later", "done")  # and `superseded`, when there is one
_OBJECTIVES_BEGIN = "[//]: # (orchkit:begin objectives)"
_OBJECTIVES_END = "[//]: # (orchkit:end objectives)"
MAX_PAGE_BYTES = 16 * 1024


def _derived(row: pi.Row, plan: pi.Plan, done: set[str]) -> pi.State:
    """The State of a plan's row in the current layout, from its tasks and Needs."""
    left = [t for t in plan.tasks if t.state.kind not in ("done", "dropped")]
    if not left:
        return pi.State("done", new=True)
    if all(map(pi.later, left)):
        return pi.State("later", new=True)
    if any(need not in done for need in row.needs):
        return pi.State("waiting", new=True)
    if pr.startable(plan, done):
        return pi.State("open", new=True)
    if any(t.state.kind == "land" for t in left):
        return pi.State("land", new=True)
    if any(t.state.kind == "waiting" and t.state.arg == "you" for t in left):
        return pi.State("waiting", "you", new=True)
    return pi.State("waiting", new=True)


def _with_header(text: str, lines: list[str]) -> str:
    """The index with its generated header block replaced, or put above the index section."""
    cr = "\r" if "\r\n" in text else ""
    old = text.split("\n")
    bare = [line.rstrip("\r") for line in old]
    block = [line + cr for line in (_HEADER_BEGIN, *lines, _HEADER_END)]
    if _HEADER_BEGIN in bare and _HEADER_END in bare[bare.index(_HEADER_BEGIN):]:
        start = bare.index(_HEADER_BEGIN)
        old[start:bare.index(_HEADER_END, start) + 1] = block
    else:
        at = next((n for n, line in enumerate(bare) if line == f"## {pi.INDEX_SECTION}"), 0)
        old[at:at] = [*block, cr]
    return "\n".join(old)


def _with_objectives(text: str, said: list[tuple[str, str]]) -> str:
    """The index with its generated `## Objectives` block replaced, or put under the table; long ones are cut so the
    page stays within its limit."""
    cr = "\r" if "\r\n" in text else ""
    old = text.split("\n")
    bare = [line.rstrip("\r") for line in old]
    if _OBJECTIVES_BEGIN in bare and _OBJECTIVES_END in bare[bare.index(_OBJECTIVES_BEGIN):]:
        start = bare.index(_OBJECTIVES_BEGIN)
        end = bare.index(_OBJECTIVES_END, start) + 1
    else:
        table = pi._find_table(text, pi.INDEX_HEADER)
        start = end = table.rows[-1][0] if table.rows else table.line + 1
    head, tail = old[:start], old[end:]
    if not said:
        return "\n".join(head + tail)
    fixed = [_OBJECTIVES_BEGIN, "## Objectives", "", _OBJECTIVES_END]
    if end == start:
        fixed = ["", *fixed]
    room = MAX_PAGE_BYTES - len("\n".join([*head, *(line + cr for line in fixed), *tail]).encode("utf-8"))
    bullets = [f"- {ident}: {words}" for ident, words in said]
    cap = max(map(len, bullets))
    while cap > 20 and sum(len(b.encode("utf-8")) + len(cr) + 1 for b in bullets) > room:
        cap = cap * 9 // 10
        bullets = [b if len(b) <= cap else b[:cap - 3].rstrip() + "..."
                   for b in (f"- {ident}: {words}" for ident, words in said)]
    block = [*fixed[:-1], *bullets, fixed[-1]]
    return "\n".join(head + [line + cr for line in block] + tail)


def _summary(work: Path, cfg: dict, text: str, plans: list[tuple[pi.Row, pi.Plan | None]]) -> str:
    """The current layout's row States, header block and objectives."""
    done_text = read(work / cfg["progress"]["done_page"]) or ""
    listed = pr.listed_ids(done_text)
    by = {row.id: target for row, plan in plans if plan and (target := pi.replaced_by(plan.meta)) is not None}
    kept = [(row, plan) for row, plan in plans if plan and row.id not in by]
    done = listed | {t.id for _row, plan in kept for t in plan.tasks if t.state.kind == "done"}
    done |= {row.id for row, plan in kept
             if plan.tasks and all(t.state.kind in ("done", "dropped") for t in plan.tasks)}
    done = pr.replaced(done, by)
    for row, plan in plans:
        if plan and (plan.tasks or row.id in by):
            row.state = pi.State("superseded", by[row.id], new=True) if row.id in by else _derived(row, plan, done)
            text = pi.set_cells(text, row.line, {"State": pi.format_state(row.state, row=True)})
    words = [pi.format_state(row.state, row=True).partition(" ")[0] for row, _plan in plans]
    closed = {i for i in listed if "." not in i} | {row.id for row, _plan in plans if row.state.kind == "done"}
    closed -= by.keys() | _moved(done_text)
    counts = [f"{word} {len(closed) if word == 'done' else words.count(word)}"
              for word in (*_COUNTED, *(["superseded"] if by else []))]
    said = [(row.id, words_) for row, plan in kept
            if row.state.kind != "done" and (words_ := pi.objective(plan.text))]
    text = _with_objectives(text, [(ident, what.replace("|", "/")) for ident, what in said])
    return _with_header(text, [f"Branch of record: `{cfg['project']['integration_branch']}`",
                               f"Plans by state: {', '.join(counts)}"])


_MAX_LINES = 60  # one screen
_MAX_OPEN = 8  # decisions listed as open now
_MAX_BUILDING = 4
_LANDED = 5
_ASK = 200  # characters of one decision
_STATUS_TAIL = re.compile(r", foreman [a-z ]+\.$")
_BUILDING = "## Building now"


@dataclass
class Live:
    """What the page says that no file of the repo holds; a test may give its own."""
    foreman: str = "not set up"  # on | off | not set up
    building: list[tuple[str, str]] = field(default_factory=list)  # (plan or task ID, branch)


def timer_active() -> bool:
    """Whether the systemd user timer that runs the foreman is active; False where that cannot be asked."""
    try:  # named after the template `orchkit super timer --foreman` prints; asking changes nothing
        unit = next(p.name for p in (roots.package_root() / "templates" / "systemd-foreman").glob("supespec-foreman.*")
                    if "[Timer]" in p.read_text(encoding="utf-8"))
        return subprocess.run(["systemctl", "--user", "is-active", "--quiet", unit], capture_output=True,
                              timeout=10, check=False).returncode == 0
    except (OSError, StopIteration, subprocess.SubprocessError):
        return False


def live_state(cfg: dict) -> Live:
    """Read where the foreman reads: its project list and the gate's pause; claims and runs from the state folder."""
    from orchkit import foreman_projects, gate, supervisor  # they import modules that import this one

    here = paths.repo_root().resolve()
    try:
        listed = any(roots.project_root(p.path) == here for p in foreman_projects.load())
        foreman = "not set up" if not listed else "on" if not gate.view()["paused"] and timer_active() else "off"
    except (foreman_projects.ProjectsError, statefile.StateCorrupt, statefile.Busy, OSError, ValueError):
        foreman = "off"  # a list or a gate it cannot read starts nothing
    building: dict[str, str] = {}
    try:
        state = paths.state_path(cfg)
        if (state / "claims").is_dir():
            claims = progress_claims.Claims({"cfg": cfg, "state_dir": state}).all()
            building = {ident: claim["branch"] for ident, claim in claims.items()}
        for run in supervisor.load_runs(cfg) if state.is_dir() else []:  # it would make the folder
            if run.get("status") == "running":
                for ident in run.get("plans") or ():
                    building.setdefault(ident, run.get("name") or "")
    except (statefile.StateCorrupt, statefile.Busy, OSError, ValueError, KeyError):
        pass  # the page is still written; `orchkit progress claims` says what is wrong
    return Live(foreman, sorted(building.items()))


def steady(text: str) -> str:
    """The page without what changes by itself (the foreman's state, what is building), for a staleness check."""
    out, skip = [], False
    for line in text.replace("\r\n", "\n").split("\n"):
        if line.startswith("## "):
            skip = line == _BUILDING
        if not skip:
            out.append(_STATUS_TAIL.sub("", line))
    return "\n".join(out)


def _short(title: str, size: int) -> str:
    if len(title) <= size:
        return title
    return (title[:size - 3].rsplit(" ", 1)[0] if size > 3 else "") + "..."


def _ask(plan: pi.Plan, task: pi.Task) -> str:
    """The question and the pick of the task's "Waiting on you" line; the task itself without one."""
    line = _question(plan, task).split(" Reason: ")[0]
    if not line:
        return task.title
    question, mark, pick = line.partition(" Pick: ")
    tail = mark + _short(pick, _ASK // 2)
    return _short(question, _ASK - len(tail)) + tail


def _landed(work: Path, done_page: str, page: str) -> list[str]:
    """The newest landed plans of the finished-plans page."""
    found = []
    for table in pi._tables(read(work / done_page) or ""):
        if table.header != DONE_HEADER:
            continue
        for n, line in table.rows:
            cells = [pi._unescape(c) for c in pi._cells(line)]
            if len(cells) != len(DONE_HEADER) or not pi._PLAN_ID.fullmatch(cells[0]) or cells[3] in ("dropped", MOVED):
                continue
            name = cells[1]
            if hit := _LINK.fullmatch(name):
                target = posixpath.normpath(posixpath.join(posixpath.dirname(done_page), hit[2]))
                name = f"[{hit[1]}]({link(target, page)})"
            found.append((cells[2], n, f"- {cells[0]} {name}, {cells[2]}"))
    return [text for _date, _n, text in sorted(found, reverse=True)[:_LANDED]]


def _number(ident: str) -> tuple[int, str]:
    digits = re.search(r"\d+", ident)
    return (int(digits[0]) if digits else 0, ident)


@dataclass
class _Open:
    """A plan that is neither done nor superseded."""
    id: str
    title: str
    word: str  # its state
    needs: list[str]  # IDs it needs that are not done
    asked: list[tuple[str, str]]  # (ID, question and pick)
    counts: str = ""  # "built x of n, done y of n"; "" without a plan file


def _open_plans(work: Path, cfg: dict, plans: list[tuple[pi.Row, pi.Plan | None]]) -> tuple[list[_Open], int]:
    """The plans still open, in index order, and how many are done."""
    done_text = read(work / cfg["progress"]["done_page"]) or ""
    listed = pr.listed_ids(done_text)
    by = {row.id: target for row, plan in plans if plan and (target := pi.replaced_by(plan.meta)) is not None}
    by |= pr.targets([row for row, _plan in plans])
    kept = [(row, plan) for row, plan in plans if row.id not in by]
    tasks = [t for _row, plan in kept if plan for t in plan.tasks]
    done = listed | {t.id for t in tasks if t.state.kind == "done"}
    closed = {row.id for row, plan in kept if row.state.kind in ("done", "dropped") or plan and plan.tasks
              and all(t.state.kind in ("done", "dropped") for t in plan.tasks)}
    done = pr.replaced(done | closed, by)
    out = []
    for row, plan in kept:
        if row.id in closed:
            continue
        refs = list(row.needs)
        if row.state.kind == "waiting" and row.state.arg != "you" and row.state.arg:
            refs.append(row.state.arg)  # the earlier layout says a need in the row's State
        needs = []
        for ref in refs:
            seen = set()
            while ref not in done and ref in by and by[ref] and ref not in seen:
                seen.add(ref)
                ref = by[ref]
            if ref not in done and ref.partition(".")[0] != row.id:
                needs.append(ref)
        asked = [(t.id, _ask(plan, t)) for t in plan.tasks
                 if t.state.kind == "waiting" and t.state.arg == "you"] if plan else []
        if plan and plan.tasks:
            word = pi.format_state(_derived(replace(row, needs=needs), plan, done), row=True)
        else:
            word = pi.format_state(row.state, row=True) if row.state.kind != "waiting" or needs or \
                row.state.arg == "you" else "build"
        if not asked and row.state.kind == "waiting" and row.state.arg == "you":
            asked, word = [(row.id, row.title)], "yours"
        if word == "blocked" and not needs and plan:  # a task waits on another plan the index does not say
            others = [t.state.arg for t in plan.tasks if t.state.kind == "waiting" and t.state.arg != "you"
                      and t.state.arg not in done and t.state.arg.partition(".")[0] != row.id]
            if others:
                word = f"blocked {others[0]}"
        if plan is None:
            word += ", plan file missing"
        counts = f"built {built(plan.tasks)}, done {count(plan.tasks)}" if plan else ""
        out.append(_Open(row.id, row.title, word, needs, asked, counts))
    finished = {i for i in listed if "." not in i} | {row.id for row, _plan in kept if row.id in closed
                                                       and row.state.kind != "dropped"}
    return out, len(finished - by.keys() - _moved(done_text))


def build_order(rows: list[list[str]], later: set[str]) -> list[list[str]]:
    """New index rows (ID first, Needs fourth) in the order the stages build them."""
    open_ = [_Open(row[0], "", "later" if row[0] in later else "",
                   [n.strip() for n in row[3].split(",") if n.strip() != "-"], []) for row in rows]
    place = {p.id: at for at, p in enumerate(p for _head, members in _stages(open_) for p in members)}
    return sorted(rows, key=lambda row: place[row[0]])


def _stages(open_: list[_Open]) -> list[tuple[str, list[_Open]]]:
    """(heading, plans) per level of the Needs graph, the plans marked later (and what needs one) last."""
    of = {p.id: p for p in open_}
    later = {p.id for p in open_ if p.word.startswith("later")}
    grown = True
    while grown:
        more = {p.id for p in open_ if p.id not in later and any(n.partition(".")[0] in later for n in p.needs)}
        grown = bool(more)
        later |= more
    levels: dict[str, int] = {}

    def level(ident: str, seen: frozenset) -> int:
        if ident not in levels:
            above = [n.partition(".")[0] for n in of[ident].needs]
            found = 1 + max((level(a, seen | {ident}) if a in of and a not in seen else int(a not in of)
                             for a in above), default=0)
            if seen:
                return found  # inside a chain that may be a loop: not remembered
            levels[ident] = found
        return levels[ident]

    grouped: dict[int, list[_Open]] = {}
    for p in open_:
        if p.id not in later:
            grouped.setdefault(level(p.id, frozenset()), []).append(p)
    out = []
    for number, (depth, members) in enumerate(sorted(grouped.items()), 1):
        head = f"**Stage {number}**, open now" if depth == 1 else f"**Stage {number}**"
        out.append((head, members))
    if later:
        out.append(("**Later**", [p for p in open_ if p.id in later]))
    return out


def _plan_row(p: _Open, path: str, page: str, name: int, asks: int) -> list[str]:
    """One plan's row with the unfinished plans it waits for; with `asks` 0 its decisions are named on the row."""
    waits = list(dict.fromkeys(n.partition(".")[0] for n in p.needs))
    said = ", ".join(x for x in (p.word, p.counts) if x)
    said = f"{p.word}; {p.counts}" if p.counts else said
    line = " ".join(x for x in (f"[{p.id}]({link(path, page)})", _short(p.title, name) if name else "", f"({said})") if x)
    if waits:
        line += f", waits for {', '.join(waits[:8])}" + (", ..." if len(waits) > 8 else "")
    if not asks and p.asked:
        ids = [i for i, _a in p.asked]
        line += f"; yours then: {', '.join(ids[:4])}" + (", ..." if len(ids) > 4 else "")
    return [line]


def _stage_lines(head: str, members: list[_Open], paths_of: dict[str, str], page: str, name: int,
                 asks: int, grouped: bool) -> list[str]:
    """The rows of one stage; under a plan of a stage not open yet, its decisions. Without `grouped` the stage has no
    line of its own: each row says what it waits for."""
    lead = "  - " if grouped else "- "
    lines = [f"- {head}:"] if grouped else []
    for p in members:
        yours = [] if head.endswith("open now") else p.asked
        lines.append(lead + _plan_row(p, paths_of[p.id], page, name, asks if yours else 1)[0])
        if yours and asks:
            lines += [f"    - yours when it opens, {ident}: {ask}" for ident, ask in yours[:asks]]
            if rest := yours[asks:]:
                lines.append(f"    - {len(rest)} more yours when it opens: {', '.join(i for i, _a in rest[:8])}"
                             + (", ..." if len(rest) > 8 else ""))
    return lines


def _render(work: Path, cfg: dict, plans: list[tuple[pi.Row, pi.Plan | None]], live: Live | None = None) -> str:
    """The page for people, at most one screen. Without `live` it says nothing that is not in the repo."""
    page, live = cfg["progress"]["overview"], live or Live()
    open_, finished = _open_plans(work, cfg, plans)
    stages = _stages(open_)
    now = {p.id for head, members in stages if head.endswith("open now") for p in members}
    asked: dict[str, list[str]] = {}  # each question once, under every ID that asks it
    for p in open_:
        if p.id in now:
            for ident, ask in p.asked:
                asked.setdefault(ask, []).append(ident)
    yours = [f"- {', '.join(ids)}: {ask}" for ask, ids in asked.items()]
    if len(yours) > _MAX_OPEN:
        rest = [i for ids in list(asked.values())[_MAX_OPEN:] for i in ids]
        yours = [*yours[:_MAX_OPEN], f"- {len(rest)} more: {', '.join(rest[:12])}" + (", ..." if len(rest) > 12 else "")]
    titles = {row.id: row.title for row, _plan in plans}
    building = [f"- {ident} {titles.get(ident.partition('.')[0], '')} ({branch})" for ident, branch in live.building]
    if len(building) > _MAX_BUILDING:
        building = [*building[:_MAX_BUILDING - 1], f"- {len(building) - _MAX_BUILDING + 1} more: `orchkit progress claims`"]
    index = read(work / cfg["progress"]["page"]) or ""
    skipped = [f"- Row skipped, not a plan ID: {ident or '(empty)'} (line {n})" for n, ident in pi.unknown_rows(index)]
    if len(skipped) > 2:
        skipped = [skipped[0], f"- {len(skipped) - 1} more rows skipped: `orchkit progress check`"]
    ready = sum(p.word.split(",")[0] in ("build", "land") for p in open_)
    count_yours = sum(len(ids) for ids in asked.values())
    status = f"{finished} plan{"" if finished == 1 else "s"} done, {ready} to build or land, {count_yours} yours, foreman {live.foreman}."
    top = [FIRST_LINE, "", "# Roadmap", "", status, "", "## Yours now", *(yours or ["Nothing."]), "", _BUILDING]
    landed = ["## Newest landed", *(_landed(work, cfg["progress"]["done_page"], page) or ["None."])]
    # Room for the stages: what is left, with Building at its largest, so the page does not move as claims do.
    room = _MAX_LINES - len(top) - _MAX_BUILDING - 1 - len(landed) - 2 - len(skipped)
    paths_of = {row.id: row.path for row, _plan in plans}
    for name, asks, grouped in ((pi.MAX_NAME, 3, True), (pi.MAX_NAME, 1, True), (pi.MAX_NAME, 1, False),
                                (pi.MAX_NAME, 0, False)):
        shown = [line for head, members in stages
                 for line in _stage_lines(head, members, paths_of, page, name, asks, grouped)]
        if len(shown) <= room:
            break
    if len(shown) > room:  # past one row a plan: the last ones are counted
        members = [p for _head, found in stages for p in found]
        kept = max(room - 1, 0)
        hidden = members[kept:]
        shown = [*shown[:kept], f"- {len(hidden)} more plans, {sum(len(p.asked) for p in hidden)} yours: see "
                                f"{cfg['progress']['page']}"]
    lines = [*top, *(building or ["Nothing."]), "", "## Stages", *(shown or ["Nothing open."]), *skipped, "", *landed]
    return "\n".join(lines) + "\n"


def _drop_old(work: Path, cfg: dict) -> list[Path]:
    """The page this one replaced, removed when this tool made it."""
    old = work / OLD_OVERVIEW
    if (cfg["progress"]["overview"] == OLD_OVERVIEW or old.is_symlink() or not old.is_file()
            or not old.resolve().is_relative_to(work.resolve())
            or not old.read_bytes().startswith(FIRST_LINE.encode("utf-8"))):
        return []
    old.unlink()
    return [old]


def rebuild(work: Path, cfg: dict, live: Live | None = None) -> list[Path]:
    """Recount every row's Tasks (and in the current layout derive its State and the header block) and write the
    roadmap under `work`; returns the files written, and the old overview when it removes it."""
    page = work / cfg["progress"]["page"]
    text = read(page)
    if text is None or pi.layout(text) != "split":
        raise progress_write.Refused(pr.NOT_SPLIT.removeprefix("progress: "))
    target = work / cfg["progress"]["overview"]
    if not target.is_symlink() and (held := read(target)) is not None and not held.startswith(FIRST_LINE):
        raise progress_write.Refused(f"{cfg['progress']['overview']} was not made by this tool; nothing written")
    plans = []
    for row in pi.read_index(text):
        plan = _plan(work, row.path)
        if plan is not None:
            values = {"Tasks": counted(row, plan)}
            if pi._find_table(text, pi.INDEX_HEADER).header == pi.NEW_INDEX_HEADER:
                values["Built"] = counted(row, plan, built)
            text = pi.set_cells(text, row.line, values)
        plans.append((row, plan))
    if pi._find_table(text, pi.INDEX_HEADER).header in pi.NEW_INDEX_HEADERS:
        text = _summary(work, cfg, text, plans)
    progress_write.save(work, page, text)
    progress_write.save(work, target, _render(work, cfg, plans, live or live_state(cfg)))
    return [page, target, *_drop_old(work, cfg)]


def _uncommitted_split(root: Path, cfg: dict) -> bool:
    """A fresh `split`: this checkout's page is split and the committed one is not."""
    page = cfg["progress"]["page"]
    here = read(root / page)
    if here is None or pi.layout(here) != "split":
        return False
    code, committed = pr._git(root, "show", f"HEAD:{page}")
    return code != 0 or pi.layout(committed) != "split"


def overview_cmd(argv: list[str], ctx: dict, root: Path) -> int:
    """`overview [--owner T] [--push]`: rebuild the counts and the page for people, on the integration branch only."""
    owner, push, rest = None, False, list(argv)
    while rest:
        arg = rest.pop(0)
        if arg == "--push":
            push = True
        elif arg == "--owner" and rest:
            owner = rest.pop(0)
        else:
            print(f"orchkit: progress: overview: unknown or unfinished argument {arg!r}", file=sys.stderr)
            return USAGE
    cfg = ctx["cfg"]

    def work() -> int:
        branch = cfg["project"]["integration_branch"]
        if progress_claims._branch(root) != branch:
            raise pr._Stop(REPORT, f"progress: overview is written on {branch}; run it from there")
        if _uncommitted_split(root, cfg):
            try:
                rebuild(root, cfg)
            except PageError as exc:
                raise pr._Stop(REPORT, f"progress: {exc}") from exc
            print(f"progress: overview {cfg['progress']['overview']} rewritten here; nothing committed, because the "
                  f"split is not committed yet: commit its files on {branch}")
            return OK
        try:
            sha = progress_write.commit(ctx, lambda tree: rebuild(tree, cfg), "progress: overview", owner, push)
        except progress_write.Refused as exc:
            raise pr._Stop(exc.code, f"progress: {exc.message}") from exc
        except PageError as exc:
            raise pr._Stop(REPORT, f"progress: {exc}") from exc
        print(f"progress: overview {cfg['progress']['overview']} ({sha[:10]})")
        return OK

    return pr._run("overview", work)
