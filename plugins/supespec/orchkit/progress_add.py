"""`orchkit progress add`: a plan file and its index row, committed together on the integration branch.

Four shapes: tasks moved out of a plan into a new one (`--from`), a new plan from a title and tasks, an existing plan file (a writing-plans one gets the header, the
requirement and the task table above its text; one that has the table already gets only its row), and one task of the
standing small-changes plan. On another branch a new or converted plan file is written into this worktree too.
"""
from __future__ import annotations

import posixpath
import re
import sys
from pathlib import Path
from typing import Callable

from orchkit import OK, REPORT, USAGE, progress_claims, progress_index as pi, progress_read as pr, progress_write
from orchkit import progress_overview, progress_scope
from orchkit.parallel import CONSUMES, DEPENDS, TASK, TASK_REF, depends_of
from orchkit.progress_page import PageError, _cells, _is_row, _unescape

MAX_TASKS = 15
MAX_BYTES = 40 * 1024
SMALL_FILE = "small-changes.md"
SMALL_ID = "S"
MANY = ("--requirement", "--proposal")  # each may be given more than once
VALUED = ("--from", "--tasks", "--objective", "--title", "--needs", "--touches", "--requirement-id", "--plan", "--small", "--owner")

_NEW_ID = re.compile(r"R\d+[a-z]?")
_NUMBER = re.compile(r"R(\d+)")
_COMMON = {"plan", "implementation", "with", "from", "into"}  # words that make no two titles alike
_DONE_WHEN = re.compile(r"^\s*(?:[-*]\s+)?(?:\*\*)?(Done when|Proof)(?::\*\*|\*\*:|:)\s*(.+)$", re.I)
_TABLE_HEAD = ["| " + " | ".join(pi.TASK_HEADER) + " |", "|---" * len(pi.TASK_HEADER) + "|"]


def _refuse(message: str) -> progress_write.Refused:
    return progress_write.Refused(message)


def _text(path: Path) -> str | None:
    if not path.is_file():
        return None
    try:
        return path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise _refuse(f"cannot read {path}: {exc}") from exc


# ---------------------------------------------------------------- the index and the IDs

def _index(work: Path, cfg: dict) -> tuple[str, list[pi.Row]]:
    text = _text(work / cfg["progress"]["page"])
    if text is None or pi.layout(text) != "split":
        raise _refuse(pr.NOT_SPLIT.removeprefix("progress: "))
    return text, pi.read_index(text)


def _done_ids(work: Path, cfg: dict) -> set[str]:
    out = set()
    for _n, line, fenced in pi._lines(_text(work / cfg["progress"]["done_page"]) or ""):
        if not fenced and _is_row(line):
            first = _unescape(_cells(line)[0])
            if pr._DONE_ID.fullmatch(first):
                out.add(first)
    return out


def _used(work: Path, root: Path, cfg: dict, rows: list[pi.Row], skip: str = "") -> set[str]:
    """Plan IDs taken by the index, the finished-plans page and the plan headers of both trees; `skip` is a plan path."""
    used = {r.id for r in rows} | {i.partition(".")[0] for i in _done_ids(work, cfg)}
    plan_dir = cfg["progress"]["plan_dir"]
    for tree in (work, root):
        for path in sorted((tree / plan_dir).glob("*.md")):
            if path.relative_to(tree).as_posix() == skip:
                continue
            item = pi._front_matter(path.read_bytes().decode("utf-8", "replace")).get("item", "")
            used.add(item.strip().partition(".")[0])
    return used


def _new_id(used: set[str], wanted: str | None) -> str:
    if wanted and wanted not in used:
        return wanted
    ident = f"R{max((int(m[1]) for m in map(_NUMBER.match, used) if m), default=0) + 1}"
    if wanted:
        print(f"progress: {wanted} is taken; used {ident}")
    return ident


def _within_limits(ident: str, tasks: int, text: str) -> None:
    size = len(text.encode("utf-8"))
    if tasks <= MAX_TASKS and size <= MAX_BYTES:
        return
    what = f"{tasks} tasks, {size} bytes; at most {MAX_TASKS} tasks and {MAX_BYTES} bytes"
    if ident == SMALL_ID:
        raise _refuse(f"{SMALL_FILE} is full ({what}): move its finished tasks to the finished-plans page")
    raise _refuse(f"{what}: split into {ident}a, {ident}b")


def _with_core(ident: str, text: str) -> None:
    """A new plan needs a Core task: with none, nothing says what has to work first."""
    if all(pi.later(t) for t in pi.read_plan(text).tasks):
        raise _refuse(f"{ident} has no Core task: every task name ends with (Later); mark at least one Core")


def _count(tasks: list[pi.Task]) -> str:
    return f"{sum(t.state.kind == 'done' for t in tasks)} of {len(tasks)}"


def _cells_of(ident: str, title: str, rel: str, needs: str, touches: str, tasks: str) -> list[str]:
    link = title.replace("](", "] (")
    return [ident, f"[{link}]({rel})", needs, touches, "open", tasks, ""]


# ---------------------------------------------------------------- similar plans

def _named(title: str) -> str:
    if len(title) > pi.MAX_NAME:
        raise _refuse(f"the plan name {title!r} has {len(title)} characters; at most {pi.MAX_NAME}, saying what is "
                      "delivered")
    return title


def _words(title: str) -> set[str]:
    return {w for w in re.findall(r"\w+", title.lower()) if len(w) >= 4} - _COMMON


def _similar(work: Path, cfg: dict, rows: list[pi.Row], title: str, ident: str) -> list[str]:
    """Plans, open or finished, whose title shares 2 words and half of the shorter title with `title`.

    A plan with `ident`'s number is left out: `R7b` beside `R7a` is a part of it.
    """
    known = [(r.id, r.title, r.path) for r in rows]
    for _n, line, fenced in pi._lines(_text(work / cfg["progress"]["done_page"]) or ""):
        if not fenced and _is_row(line):
            cells = [_unescape(c) for c in _cells(line)]
            if len(cells) > 1 and pr._DONE_ID.fullmatch(cells[0]):
                link = progress_overview._LINK.fullmatch(cells[1])
                known.append((cells[0], link[1] if link else cells[1], "finished"))
    new, out = _words(title), []
    for other, name, where in known:
        if other == SMALL_ID or "." in other or _NUMBER.match(other)[1] == _NUMBER.match(ident)[1]:
            continue
        theirs = _words(name)
        shared = len(new & theirs)
        if shared >= 2 and 2 * shared >= min(len(new), len(theirs)):
            out.append(f"similar: {other} {name} ({where})")
    return out


# ---------------------------------------------------------------- plan text

def _row(cells: list[str]) -> str:
    return "|" + "".join(pi._pad(pi._escape(c)) + "|" for c in cells)


def _quoted(said: list[str], proposed: list[str] = []) -> list[str]:
    """The requirement: `U<n>` for words the user typed, `P<n>` for text Claude wrote."""
    out = []
    for mark, who, texts in (("U", "user", said), ("P", "Claude", proposed)):
        for n, text in enumerate(texts, 1):
            lines = [line.rstrip() for line in text.strip().splitlines() if line.strip()]
            lines[0] = f'{mark}{n}: "{lines[0]}'
            lines[-1] += f'" ({who}, {pi.today()})'
            out += [f"> {lines[0]}", *(f">   {line}" for line in lines[1:])]
    return out


def _new_layout(page: str) -> bool:
    return pi._find_table(page, pi.INDEX_HEADER).header in pi.NEW_INDEX_HEADERS


def _renamed(state: pi.State, ids: dict[str, str]) -> pi.State:
    """The waiting state with each moved ID under its new name."""
    return pi.State(state.kind, ", ".join(ids.get(ref, ref) for ref in pi.waits(state)), new=state.new)


def _head(ident: str, quoted: list[str], rows: list[list[str]], title: str | None = None,
          new: bool = False, objective: str = "") -> list[str]:
    """Front matter, requirement and task table, as lines; `title` adds the `# ` heading of a new plan. `rows` come in
    the earlier layout's order, and `new` writes the current one."""
    table = _TABLE_HEAD
    if new:
        table = ["| " + " | ".join(pi.NEW_TASK_HEADER) + " |", "|---" * len(pi.NEW_TASK_HEADER) + "|"]
        rows = [pi.new_task_cells([cells[0], pi.short_name(cells[1]), *cells[2:]]) for cells in rows]
    heading = [f"# {title} Implementation Plan", ""] if title else []
    said = [f"## {pi.OBJECTIVE_SECTION}", "", objective, ""] if objective else []
    return ["---", "type: plan", f"date: {pi.today()}", f"item: {ident}", "status: open", "---", *heading, *said,
            "## Requirement", "", *quoted, "", "## Tasks", "", *table, *(_row(r) for r in rows), ""]


def _objective(opts: dict) -> str:
    return " ".join(opts.get("--objective", "").split())


def _with_objective(text: str, said: str) -> str:
    """`text` with the objective above `## Requirement`, when it has none."""
    if not said or pi.objective(text):
        return text
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.split("\n")
    at = next((n for n, line, fenced in pi._lines(text) if not fenced and line == "## Requirement"), None)
    if at is None:
        return text
    cr = newline[:-1]
    lines[at - 1:at - 1] = [line + cr for line in (f"## {pi.OBJECTIVE_SECTION}", "", said, "")]
    return "\n".join(lines)


def _asked(opts: dict) -> list[str]:
    return _quoted(opts.get("--requirement", []), opts.get("--proposal", []))


def _stub(ident: str, n: int, title: str, done_when: str, new: bool = False) -> list[str]:
    """A task's section. In the current layout it is headed by the task ID and repeats the title only when the Task
    cell cuts it."""
    if new:
        return [f"### {ident}.{n}", "", *pi.said_in_full(title)]
    return [f"### Task {n}: {title}", "", f"Done when: {done_when}", ""]


def _noted(source: str) -> str:
    """A writing-plans file for the current layout: its task sections under `## Notes`. Their headings stay as written:
    `task-brief` and the executors read them."""
    newline = "\r\n" if "\r\n" in source else "\n"
    lines = source.split("\n")
    first = next((n for n, line, fenced in pi._lines(source) if not fenced and TASK.match(line)), None)
    if first is not None and lines[first - 1].startswith("###"):
        lines[first - 1] = f"## {pi.NOTES_SECTION}{newline * 2}{lines[first - 1]}"
    return "\n".join(lines)


def _plan_title(text: str) -> str:
    for _n, line, fenced in pi._lines(text):
        if not fenced and line.startswith("# "):
            return line[2:].strip().removesuffix("Implementation Plan").strip() or line[2:].strip()
    raise _refuse("the plan has no '# ' heading to take its title from")


def _raw_tasks(text: str, ident: str) -> list[list[str]]:
    """Table rows for a writing-plans file, from its `### Task N` headings."""
    found = [(line, m) for _n, line, fenced in pi._lines(text) if not fenced and (m := TASK.match(line))]
    numbers = [m.group(1) for _line, m in found]
    if not numbers or numbers != [str(n) for n in range(1, len(numbers) + 1)]:
        raise _refuse(f"'### Task N' headings must number 1..n, found: {', '.join(numbers) or 'none'}")
    rows = []
    for n, (line, match) in enumerate(found, 1):
        title = line[match.end():].lstrip(" :.-\u2013\u2014").strip() or f"Task {n}"
        said, needs = {}, set()
        for _k, inner, fenced in pi._lines(pi.task_section(text, n)):
            if fenced:
                continue
            if hit := _DONE_WHEN.match(inner):
                said.setdefault(hit[1].lower(), hit[2].strip())
            if hit := DEPENDS.match(inner):
                needs |= depends_of(hit[1])
        if unknown := sorted(needs - set(numbers)):
            raise _refuse(f"Task {n} depends on {', '.join(unknown)}, which is not a task of the plan")
        need_ids = ", ".join(f"{ident}.{i}" for i in sorted(needs, key=int)) or "-"
        rows.append([f"{ident}.{n}", title, said.get("done when") or said.get("proof") or "its tests pass",
                     need_ids, "open", ""])
    return rows


# ---------------------------------------------------------------- the three shapes

def _new_plan(work: Path, root: Path, cfg: dict, opts: dict, tasks: list[tuple[str, str]]):
    title = _named(" ".join(opts["--title"].split()))
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60].strip("-") or "plan"
    rel = posixpath.join(cfg["progress"]["plan_dir"], f"{pi.today()}-{slug}.md")
    if (work / rel).exists() or (root / rel).exists():
        raise _refuse(f"{rel} already exists; choose another title")
    page, rows = _index(work, cfg)
    ident = _new_id(_used(work, root, cfg, rows), opts.get("--requirement-id"))
    table = [[f"{ident}.{n}", name, done_when, "-", "open", ""] for n, (name, done_when) in enumerate(tasks, 1)]
    new = _new_layout(page)
    stubs = [line for n, (name, done_when) in enumerate(tasks, 1) for line in _stub(ident, n, name, done_when, new)]
    if new:
        stubs = [f"## {pi.NOTES_SECTION}", "", *stubs]
    head = _head(ident, _asked(opts), table, title, new, _objective(opts))
    text = "\n".join(head + stubs).rstrip("\n") + "\n"
    _within_limits(ident, len(tasks), text)
    _with_core(ident, text)
    return ident, rel, text, page, title, f"0 of {len(tasks)}"


def _existing_plan(work: Path, root: Path, cfg: dict, opts: dict, rel: str, source: str):
    page, rows = _index(work, cfg)
    if any(r.path == rel for r in rows):
        raise _refuse(f"{rel} already has a row in the index")
    title = _named(_plan_title(source))
    used = _used(work, root, cfg, rows, skip=rel)
    table = next((t for t in pi._tables(source) if t.section == pi.TASKS_SECTION), None)
    if table:
        plan = pi.read_plan(source)  # any other `## Tasks` table is refused here
        ident = plan.meta.get("item", "").strip()
        if not _NEW_ID.fullmatch(ident):
            raise _refuse(f"{rel}: its header needs an 'item: R<n>' line")
        if ident in used:
            raise _refuse(f"{rel}: {ident} is taken")
        if any(t.id.partition(".")[0] != ident for t in plan.tasks):
            raise _refuse(f"{rel}: every task ID must start with {ident}.")
        if any(pr.unfinished(t.state) for t in plan.tasks) and not progress_scope.user_lines(plan.requirement):
            raise _refuse(f"{rel}: quote what the user typed under ## Requirement as '> U1: \"<their words>\" (<where>, "
                          "<date>)', and text Claude wrote as '> P1: ...'")
        on_branch = _text(work / rel)  # a committed copy stays as it is
        _within_limits(ident, len(plan.tasks), source)
        _with_core(ident, source)
        return ident, rel, _with_objective(on_branch or source, _objective(opts)), page, title, _count(plan.tasks)
    if not opts.get("--requirement"):
        raise _refuse("--requirement is needed for a plan without a task table")
    if (work / rel).is_file() and _text(work / rel) != source:
        raise _refuse(f"{rel} differs on the integration branch; bring this copy up to date first")
    ident = _new_id(used, opts.get("--requirement-id"))
    tasks = _raw_tasks(source, ident)
    newline = "\r\n" if "\r\n" in source else "\n"
    new = _new_layout(page)
    head = _head(ident, _asked(opts), tasks, new=new, objective=_objective(opts))
    text = newline.join(head) + newline + (_noted(source) if new else source)
    _within_limits(ident, len(tasks), text)
    _with_core(ident, text)
    return ident, rel, text, page, title, f"0 of {len(tasks)}"


def _small(work: Path, cfg: dict, title: str, done_when: str) -> tuple[str, list[Path]]:
    rel = posixpath.join(cfg["progress"]["plan_dir"], SMALL_FILE)
    page, rows = _index(work, cfg)
    text = _text(work / rel)
    tasks = pi.read_plan(text).tasks if text is not None else []
    taken = [t.id for t in tasks] + [i for i in _done_ids(work, cfg) if i.startswith(f"{SMALL_ID}.")]
    n = max((int(i.partition(".")[2]) for i in taken if "." in i), default=0) + 1
    cells = [f"{SMALL_ID}.{n}", title, done_when, "-", "open", ""]
    if text is None:
        new = _new_layout(page)
        head = _head(SMALL_ID, ['> "Requests of one or two small tasks."'], [cells], "Small changes", new)
        notes = [f"## {pi.NOTES_SECTION}", ""] if new else []
        text = "\n".join(head + notes + _stub(SMALL_ID, n, title, done_when, new)).rstrip("\n") + "\n"
    else:
        newline = "\r\n" if "\r\n" in text else "\n"
        new = pi._find_table(text, pi.TASK_HEADER).header == pi.NEW_TASK_HEADER
        if new:
            cells[1] = pi.short_name(title)
        text = pi.append_row(text, pi.TASK_HEADER, cells)
        stub = newline.join(_stub(SMALL_ID, n, title, done_when, new)).rstrip("\r\n")
        text = text.rstrip("\r\n") + newline * 2 + stub + newline
    plan = pi.read_plan(text)
    _within_limits(SMALL_ID, len(plan.tasks), text)
    if not taken:
        _with_core(SMALL_ID, text)
    row = next((r for r in rows if r.id == SMALL_ID), None)
    if row is None:
        page = pi.append_row(page, pi.INDEX_HEADER,
                             _cells_of(SMALL_ID, "Small changes", rel, "-", "-", _count(plan.tasks)))
    else:  # a new task that can start opens a waiting row again; a held-back Later one does not
        state = {} if f"{SMALL_ID}.{n}" in pi.held_back(plan.tasks) else {"State": "open"}
        page = pi.set_cells(page, row.line, {**state, "Tasks": _count(plan.tasks)})
    progress_write.save(work, work / rel, text)
    progress_write.save(work, work / cfg["progress"]["page"], page)
    return f"{SMALL_ID}.{n}", [work / rel, work / cfg["progress"]["page"]]


# ---------------------------------------------------------------- moving tasks into a new plan

_HEADING = re.compile(r"^(#{1,6})\s")
_SEPARATOR = re.compile(r"(\([^)]*\)|,|;|\band\b)", re.I)  # of a Depends value; a note in brackets stays as it is
_ITEM = re.compile(r"(\s*(?:tasks?\s+)?)(\d+)(\s*\.?\s*)", re.I)


def _number(task: pi.Task) -> int:
    return int(task.id.partition(".")[2])


def _sections(text: str) -> list[tuple[int, int, int]]:
    """(task number, first line, line after the last) of every `### Task n` section, 1-based."""
    heads = [(n, len(m[1]), line) for n, line, fenced in pi._lines(text)
             if not fenced and (m := _HEADING.match(line))]
    out: list[tuple[int, int, int]] = []
    end = 0
    for i, (n, level, line) in enumerate(heads):
        task = TASK.match(line)
        if n < end or not task or not task[1].isdigit():
            continue
        end = next((m for m, other, _ in heads[i + 1:] if other <= level), len(text.split("\n")) + 1)
        out.append((int(task[1]), n, end))
    return out


def _renamed(line: str, rename: Callable[[str, str], str]) -> str:
    """A `Depends:` or `Consumes:` line with each task it names passed to `rename(prefix, number)`."""
    if hit := DEPENDS.match(line):
        parts = _SEPARATOR.split(hit[1])
        for i in range(0, len(parts), 2):
            if item := _ITEM.fullmatch(parts[i]):
                parts[i] = rename(item[1], item[2]) + item[3]
        return line[:hit.start(1)] + "".join(parts)
    if CONSUMES.match(line):
        return TASK_REF.sub(lambda m: rename(m[0][:m.start(1) - m.start()], m[1]), line)
    return line


def _approvals(text: str, ident: str, moved: dict[int, int]) -> list[tuple[int, str | None]]:
    """(line, new Task cell, or None to stay) of each pre-approval row. A row naming no task stays."""
    out = []
    for table in pi._tables(text):
        if table.section != "Pre-approvals" or "Task" not in table.header:
            continue
        for n, line in table.rows:
            cell = pi._fields(table, n, line)[table.header.index("Task")]
            plain = cell.replace(f"{ident}.", "")
            named = {int(x) for x in re.findall(r"\d+", plain)}
            if re.search(r"\d\s*[-\u2013]\s*\d", plain) or named & moved.keys() and named - moved.keys():
                raise _refuse(f"pre-approval row on line {n} covers moved and kept tasks ({cell!r}); "
                              "give each task its own row first")
            new = re.sub(r"\d+", lambda m: str(moved[int(m[0])]), plain) if named & moved.keys() else None
            out.append((n, new))
    return out


def _without(text: str, gone: set[int]) -> str:
    newline = "\r\n" if "\r\n" in text else "\n"
    kept = [line for n, line in enumerate(text.split("\n"), 1) if n not in gone]
    return "\n".join(kept).rstrip("\r\n") + newline


def _split_plan(text: str, ident: str, new: str, moved: dict[int, int], title: str) -> tuple[str, str, bool, bool]:
    """(old text, new text, the new plan needs the old, the old plan needs the new). `moved` is old number: new."""
    plan = pi.read_plan(text)
    sections = _sections(text)
    known = {_number(t) for t in plan.tasks} | {n for n, _, _ in sections}
    for n in moved:
        if (found := sum(number == n for number, _, _ in sections)) != 1:
            raise _refuse(f"{ident}.{n} needs one '### {ident}.{n}' (or '### Task {n}') section, found {found}")
    ids = {f"{ident}.{n}": f"{new}.{k}" for n, k in moved.items()}
    approvals = _approvals(text, ident, moved)
    needs_old = needs_new = False
    sides = []
    for leaving in (False, True):
        out = text
        for task in plan.tasks:
            if (_number(task) in moved) != leaving:
                continue
            open_ = task.state.kind in ("open", "waiting", "later")
            # a task of the current layout names what it needs in its State
            waits = pi.waits(task.state) if task.state.new else []
            values = {}
            if leaving:
                needs = [ids[x] for x in task.needs if x in ids]
                across = [x for x in task.needs if x not in ids]
                across += [x for x in waits if x not in ids and x not in across]
                needs_old |= any(t.id in across and t.state.kind != "done" for t in plan.tasks)
                values["ID"] = ids[task.id]
            else:
                needs = [x for x in task.needs if x not in ids]
                needs_new |= open_ and (len(needs) < len(task.needs) or any(x in ids for x in waits))
            values["Needs"] = ", ".join(needs) or "-"
            if any(x in ids for x in pi.waits(task.state)):
                values["State"] = pi.format_state(_renamed(task.state, ids))
            out = pi.set_cells(out, task.line, values)
        gone = {t.line for t in plan.tasks if (_number(t) in moved) != leaving}
        for line, cell in approvals:
            if (cell is not None) != leaving:
                gone.add(line)
            elif leaving:
                out = pi.set_cells(out, line, {"Task": cell})

        def rename(prefix: str, number: str) -> str:
            n = int(number)
            lead = prefix[:len(prefix) - len(prefix.lstrip())]
            if n not in known or not leaving and n not in moved:
                return prefix + number
            if leaving:
                return prefix + str(moved[n]) if n in moved else f"{lead}{ident}.{n}"
            return f"{lead}{new}.{moved[n]}"

        lines = out.split("\n")
        for number, start, end in sections:
            if (number in moved) != leaving:
                gone.update(range(start, end))
                continue
            for n, line, fenced in list(pi._lines(out))[start - 1:end - 1]:
                if fenced:
                    continue
                ending = lines[n - 1][len(line):]
                if leaving and n == start:
                    head = TASK.match(line)
                    lead = re.sub(rf"(?<=\s){re.escape(ident)}\.$", f"{new}.", line[:head.start(1)])
                    line = lead + str(moved[number]) + line[head.end(1):]
                lines[n - 1] = _renamed(line, rename) + ending
        heading = ""  # the scope check's core lines go with their tasks, under the new IDs
        for n, line, fenced in pi._lines(out):
            if not fenced and line.startswith("## "):
                heading = line[3:].strip()
            elif not fenced and heading == progress_scope.SECTION and (kept := progress_scope._KEPT.match(line)):
                if (kept[1] in ids) != leaving:
                    gone.add(n)
                elif leaving:
                    lines[n - 1] = line[:kept.start(1)] + ids[kept[1]] + lines[n - 1][kept.end(1):]
        if leaving:
            front = False
            for n, line, fenced in pi._lines(out):
                ending = lines[n - 1][len(line):]
                if line.rstrip() == "---" and (n == 1 or front):
                    front = n == 1
                elif front and line.startswith("item:"):
                    lines[n - 1] = f"item: {new}{ending}"
                elif not front and not fenced and line.startswith("# "):
                    lines[n - 1] = f"# {title} Implementation Plan{ending}"
                    break
        sides.append(_without("\n".join(lines), gone))
    return sides[0], sides[1], needs_old, needs_new


def _row_state(tasks: list[pi.Task], done: set[str]) -> str | None:
    """`open` when a task can run, else the first waiting task's state, else None."""
    done = done | {t.id for t in tasks if t.state.kind == "done"}
    held = pi.held_back(tasks, done)
    if any(t.state.kind == "open" and t.id not in held and all(n in done for n in t.needs) for t in tasks):
        return "open"
    return next((pi.format_state(t.state) for t in tasks if t.state.kind == "waiting"), None)


def _copies(work: Path, root: Path, rel: str, ident: str):
    """(where, commit, text) of `rel` in every worktree of the repository and on each plan branch with none."""
    out = pr._git(root, "worktree", "list", "--porcelain")[1]
    checked_out = set()
    for block in out.split("\n\n"):
        fields = dict(line.partition(" ")[::2] for line in block.splitlines())
        tree = Path(fields.get("worktree", ""))
        if "HEAD" not in fields or tree.resolve() == work.resolve() or not tree.is_dir():
            continue
        checked_out.add(fields.get("branch"))
        yield str(tree), fields["HEAD"], _text(tree / rel)
    refs = pr._git(root, "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads/plan/")[1]
    for ref, sha in (line.split() for line in refs.splitlines()):
        if ref not in checked_out:
            code, text = pr._git(root, "show", f"{sha}:{rel}")
            yield f"branch {ref.removeprefix('refs/heads/')}", sha, text if code == 0 else None


def _same_everywhere(work: Path, root: Path, rel: str, ident: str, numbers: list[int], text: str) -> None:
    """Refuse the move while any copy of the plan holds what the integration branch lacks: a run's ticks stay on its
    branch until it lands, so a task it built still reads as open here. A copy that is only behind holds nothing."""
    def plain(value: str | None) -> str | None:
        return None if value is None else value.replace("\r\n", "\n")

    for where, sha, copy in _copies(work, root, rel, ident):
        if copy is None or plain(copy) == plain(text):
            continue
        base = pr._git(work, "merge-base", sha, "HEAD")[1].strip()
        code, before = pr._git(work, "show", f"{base}:{rel}") if base else (1, "")  # `:rel` alone is the index
        if code == 0 and plain(copy) == plain(before):
            continue
        for task in pi.read_plan(copy).tasks:
            if _number(task) in numbers and task.state.kind not in ("open", "waiting", "later"):
                raise _refuse(f"{ident}.{_number(task)} is {task.state.kind} in {where}; only open or waiting tasks move")
        raise _refuse(f"{where} holds another version of {rel}: no task moves until it has landed or matches")


def _move(ctx: dict, work: Path, root: Path, cfg: dict, opts: dict) -> tuple[str, str, list[Path]]:
    """`--from`: (the new ID, its path, the files written)."""
    ident, numbers = opts["--from"], [int(n) for n in re.split(r"[,\s]+", opts["--tasks"].strip())]
    page, rows = _index(work, cfg)
    row = next((r for r in rows if r.id == ident), None)
    if row is None or ident == SMALL_ID:
        raise _refuse(f"--from takes a plan of the index other than {SMALL_ID}, not {ident}")
    text = _text(work / row.path)
    if text is None:
        raise _refuse(f"no plan file {row.path}")
    tasks = {_number(t): t for t in pi.read_plan(text).tasks}
    for n in numbers:
        if n not in tasks:
            raise _refuse(f"no task {ident}.{n} in {row.path}")
        if tasks[n].state.kind not in ("open", "waiting", "later"):
            raise _refuse(f"{ident}.{n} is {tasks[n].state.kind}; only open or waiting tasks move")
    if set(numbers) >= tasks.keys():
        raise _refuse(f"the move leaves no task in {ident}")
    _same_everywhere(work, root, row.path, ident, numbers, text)
    claims = progress_claims.Claims(ctx)
    for held in (ident, *(f"{ident}.{n}" for n in numbers)):
        if claims.claimed(held):
            raise progress_claims._busy(held, claims.all()[held])
    used = _used(work, root, cfg, rows)
    base = f"R{_NUMBER.match(ident)[1]}"
    new = next((base + s for s in "bcdefghijklmnopqrstuvwxyz" if base + s not in used), None)
    if new is None:
        raise _refuse(f"no free ID for a part of {base}")
    title = _named(" ".join(opts["--title"].split()))
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60].strip("-") or "plan"
    rel = posixpath.join(cfg["progress"]["plan_dir"], f"{pi.today()}-{slug}.md")
    if (work / rel).exists() or (root / rel).exists():
        raise _refuse(f"{rel} already exists; choose another title")
    moved = {n: k for k, n in enumerate((n for n in tasks if n in set(numbers)), 1)}
    old_text, new_text, needs_old, needs_new = _split_plan(text, ident, new, moved, title)
    if needs_old and needs_new:
        raise _refuse(f"{ident} and {new} would need each other; move the tasks that hang together")
    _within_limits(new, len(moved), new_text)
    _with_core(new, new_text)
    done = {i for i in _done_ids(work, cfg)}
    kept, gone = pi.read_plan(old_text).tasks, pi.read_plan(new_text).tasks
    held, still = pi.held_back(list(tasks.values()), done), pi.held_back(kept, done)
    if freed := [t.id for t in kept if t.id in held - still - done and t.state.kind in ("open", "waiting")]:
        raise _refuse(f"the move would free {', '.join(freed)}: no unfinished Core task stays in {ident}; move those "
                      "too, or keep a Core task there")
    if "--new" not in opts and (found := _similar(work, cfg, rows, title, new)):
        print("\n".join(found[:5]))
        raise _refuse("add it there, or repeat with --new")

    row_wait = row.state.kind == "waiting" and not any(t.state.kind == "waiting" for t in tasks.values())
    new_state = pi.format_state(row.state) if row_wait else _row_state(gone, done) or "open"
    old_state = _row_state(kept, done)
    ids = {f"{ident}.{n}": f"{new}.{k}" for n, k in moved.items()}
    for other in rows:  # by line number, so before the new row is added
        values = {}
        needs_it = ident in other.needs and other.state.kind not in ("done", "dropped")
        if needs_it or other.id == ident and needs_new:
            values["Needs"] = ", ".join([*other.needs, new])
        if any(x in ids for x in pi.waits(other.state)):
            values["State"] = pi.format_state(_renamed(other.state, ids))
        if other.id == ident:
            values["Tasks"] = _count(kept)
            turn = (row.state.kind == "open" and old_state not in (None, "open")
                    or row.state.kind == "waiting" and not row_wait and old_state is not None)
            if turn:
                values["State"] = old_state
        if values:
            page = pi.set_cells(page, other.line, values)
    needs = [*row.needs, *([ident] if needs_old else [])]
    cells = _cells_of(new, title, rel, ", ".join(needs) or "-", ", ".join(row.touches) or "-", _count(gone))
    cells[pi.INDEX_HEADER.index("State")] = new_state
    page = pi.append_row(page, pi.INDEX_HEADER, cells)
    files = [work / row.path, work / rel, work / cfg["progress"]["page"]]
    for path, content in zip(files, (old_text, new_text, page)):
        progress_write.save(work, path, content)
    return new, rel, files


# ---------------------------------------------------------------- the row order

def _ordered(page: str, ident: str, before: str) -> str:
    """The index with `ident`'s row moved to just above `before`'s; line endings stay where they are."""
    at = {r.id: r.line - 1 for r in pi.read_index(page)}
    if missing := [i for i in (ident, before) if i not in at]:
        raise _refuse(f"no plan {', '.join(missing)} in the index")
    lines = page.split("\n")
    bodies = [line.rstrip("\r") for line in lines]
    endings = [line[len(body):] for line, body in zip(lines, bodies)]
    order = list(range(len(lines)))
    if ident != before:
        order.remove(at[ident])
        order.insert(order.index(at[before]), at[ident])
    return "\n".join(bodies[i] + end for i, end in zip(order, endings))


def order_cmd(argv: list[str], ctx: dict, root: Path) -> int:
    """`order <ID> --before <ID> [--owner O] [--push]`."""
    args = list(argv)
    push = "--push" in args
    args = [a for a in args if a != "--push"]
    opts = dict(zip(args[1::2], args[2::2]))
    if len(args) not in (3, 5) or "--before" not in opts or set(opts) - {"--before", "--owner"}:
        print("orchkit: progress: order: takes <ID> --before <ID> [--owner O] [--push]", file=sys.stderr)
        return USAGE
    ident, before, cfg = args[0], opts["--before"], ctx["cfg"]

    def mutate(work: Path) -> list[Path]:
        page = work / cfg["progress"]["page"]
        progress_write.save(work, page, _ordered(_index(work, cfg)[0], ident, before))
        return [page, *progress_overview.rebuild(work, cfg)]

    def guarded() -> int:
        try:
            sha = progress_write.commit(ctx, mutate, f"progress: {ident} before {before}", opts.get("--owner"), push)
        except progress_write.Refused as exc:
            raise pr._Stop(exc.code, f"progress: {exc.message}") from exc
        except PageError as exc:
            raise pr._Stop(REPORT, f"progress: {exc}") from exc
        print(f"progress: {ident} is before {before} ({sha[:10]})")
        return OK

    return pr._run("order", guarded)


# ---------------------------------------------------------------- filling what a ready plan lacks

# lines of a section that `fill` may not drop
_DECLARED = (DEPENDS, CONSUMES, re.compile(r"^\s*(?:[-*]\s+)?(?:\*\*)?Approvals(?::\*\*|\*\*:|:)"))

def _filled(rel: str, text: str, given: str) -> str:
    """`text` with its `### Task N` sections replaced by those of `given`, which must be the table's: one a task, under
    its number and title. Nothing outside the sections changes."""
    plan = pi.read_plan(text)
    if not plan.tasks:
        raise _refuse(f"{rel} has no task table")
    lines = [line.rstrip("\r") for line in given.split("\n")]
    found = _sections(given)
    titles = [(n, " ".join(lines[start - 1][TASK.match(lines[start - 1]).end():].lstrip(" :.-\u2013\u2014").split()))
              for n, start, _end in found]
    wanted = [(_number(t), " ".join(t.title.split())) for t in plan.tasks]
    if len(titles) != len(wanted):
        raise _refuse(f"{len(titles)} sections given; the table of {rel} has {len(wanted)} tasks")
    if wrong := sorted(set(titles) - set(wanted)):
        raise _refuse(f"no task of the table has this number and title: {'; '.join(f'{n}: {t}' for n, t in wrong)}")
    if len(set(titles)) != len(titles):
        raise _refuse("a task has two sections")
    inside = {n for _number_, start, end in found for n in range(start, end)}
    if outside := [n for n, line in enumerate(lines, 1) if n not in inside and line.strip() not in ("", "---")]:
        raise _refuse(f"line {outside[0]} of the sections file is outside the '### Task N' sections")
    blocks = {}
    for number, first, last in found:
        block = lines[first - 1:last - 1]
        while block and not block[-1].strip():
            block.pop()
        if list(pi._lines("\n".join([*block, "end"])))[-1][2]:
            raise _refuse(f"the section of task {number} leaves a code fence open")
        blocks[number] = [*block, ""]
    body = [line.rstrip("\r") for line in text.rstrip("\r\n").split("\n")]
    there = _sections(text)
    # also one nested under an outer section of its number, which `_sections` does not list
    heads = {n: int(task[1]) for n, line, fenced in pi._lines(text)
             if not fenced and (m := _HEADING.match(line)) and len(m[1]) <= 3
             and (task := TASK.match(line)) and task[1].isdigit()}
    numbers = list((heads | {first: number for number, first, _last in there}).values())
    if twice := [n for n in sorted(blocks) if numbers.count(n) > 1]:
        raise _refuse(f"{rel} has two sections for task {twice[0]}: `fill` would delete one; retitle it first")
    for number, first, last in there:
        kept = {line.strip() for line in blocks.get(number, ())}
        for line in body[first - 1:last - 1] if number in blocks else ():
            if any(p.match(line) for p in _DECLARED) and line.strip() not in kept:
                raise _refuse(f"the new section of task {number} drops the line {line.strip()!r}")
    old = {first: (number, last) for number, first, last in there if number in blocks}
    out, n, at = [], 1, None
    while n <= len(body):
        if n in old:  # in its place, so whatever stands between two sections stays between them
            number, last = old[n]
            out += blocks.pop(number, [])
            n, at = last, len(out)
        else:
            out.append(body[n - 1])
            n += 1
    rest = [line for number in sorted(blocks) for line in blocks[number]]  # tasks that had no section
    if at is None:
        out += ["", *rest]
    else:
        out[at:at] = rest
    newline = "\r\n" if "\r\n" in text else "\n"
    new = newline.join(out).rstrip() + newline

    def table(value: pi.Plan) -> list:
        return [(t.id, t.title, t.done_when, t.needs, t.state) for t in value.tasks]

    if table(pi.read_plan(new)) != table(plan):
        raise _refuse(f"the sections would change the task table of {rel}")
    return new


def _fill(ctx: dict, root: Path, ident: str, touches: str, given: str, push: bool) -> int:
    cfg = ctx["cfg"]
    made: dict = {}

    def mutate(work: Path) -> list[Path]:
        page, rows = _index(work, cfg)
        row = next((r for r in rows if r.id == ident), None)
        if row is None:
            raise _refuse(f"no plan {ident} in the index")
        text = _text(work / row.path)
        if text is None:
            raise _refuse(f"no plan file {row.path}")
        claims = progress_claims.Claims(ctx, root)
        for held in (ident, *(t.id for t in pi.read_plan(text).tasks if t.state.kind in ("open", "waiting"))):
            if claims.claimed(held):
                claim = claims.all().get(held) or claims.all().get(ident)
                if claim:
                    raise progress_claims._busy(held, claim)
                raise _refuse(f"BUSY {held}: a pushed branch claims it")
        new = _filled(row.path, text, given)
        _within_limits(ident, len(pi.read_plan(new).tasks), new)
        progress_write.save(work, work / row.path, new)
        page_path = work / cfg["progress"]["page"]
        progress_write.save(work, page_path, pi.set_cells(page, row.line, {"Touches": touches}))
        made.update(row=row, text=new, done=_done_ids(work, cfg))
        return [work / row.path, page_path, *progress_overview.rebuild(work, cfg)]

    sha = progress_write.commit(ctx, mutate, f"progress: fill {ident}", None, push)
    print(f"progress: filled {ident} ({sha[:10]})")
    row = made["row"]
    row.touches = touches.split(", ")
    if missing := pr.unready(row, pi.read_plan(made["text"]), made["done"]):
        print(f"still not ready: {missing}")
    return OK


def fill_cmd(argv: list[str], ctx: dict, root: Path) -> int:
    """`fill <plan ID> --touches <paths> --sections FILE [--push]`."""
    push = "--push" in argv
    args = [a for a in argv if a != "--push"]
    opts = dict(zip(args[1::2], args[2::2]))
    touches = ", ".join(p.strip() for p in opts.get("--touches", "").split(",") if p.strip())
    if (len(args) != 5 or set(opts) != {"--touches", "--sections"} or not pi._PLAN_ID.fullmatch(args[0])
            or touches in ("", "-") or not touches.isprintable()):
        print("orchkit: progress: fill: takes <plan ID> --touches <paths> --sections FILE [--push]", file=sys.stderr)
        return USAGE

    def guarded() -> int:
        try:
            given = _text(Path(opts["--sections"]).resolve())
            if given is None:
                raise pr._Stop(REPORT, f"progress: no file {opts['--sections']}")
            return _fill(ctx, root, args[0], touches, given, push)
        except progress_write.Refused as exc:
            raise pr._Stop(exc.code, f"progress: {exc.message}") from exc
        except PageError as exc:
            raise pr._Stop(REPORT, f"progress: {exc}") from exc

    return pr._run("fill", guarded)


# ---------------------------------------------------------------- the command

def _in_repo(root: Path, value: str) -> str:
    target = (Path.cwd() / value).resolve()
    if not target.is_file():
        target = (root / value).resolve()
    if not target.is_file() or not target.is_relative_to(root.resolve()):
        raise pr._Stop(REPORT, f"progress: no plan file {value} in {root}")
    return target.relative_to(root.resolve()).as_posix()


def _copy_back(ctx: dict, root: Path, rel: str, text: str, read: bytes | None, where: str) -> None:
    """The new plan text into this worktree, only over the bytes the command read (None: no file then)."""
    target = root / rel
    with progress_write.plan_lock(ctx, target):
        if (target.read_bytes() if target.is_file() else None) != read:
            print(f"progress: {rel} changed while the command ran; your copy is kept as it is (the new text is on {where})")
            return
        progress_write.save(root, target, text)


def _add(ctx: dict, root: Path, opts: dict, tasks: list[tuple[str, str]], small: tuple[str, str] | None,
         push: bool) -> int:
    cfg = ctx["cfg"]
    needs = [n for n in re.split(r"[,\s]+", opts.get("--needs", "")) if n]
    if bad := [n for n in needs if not pi._PLAN_ID.fullmatch(n)]:
        raise pr._Stop(REPORT, f"progress: --needs takes plan IDs, not {', '.join(bad)}")
    wanted = opts.get("--requirement-id")
    if wanted and not _NEW_ID.fullmatch(wanted):
        raise pr._Stop(REPORT, f"progress: not a requirement ID: {wanted!r}")
    touches = ", ".join(p.strip() for p in opts.get("--touches", "").split(",") if p.strip())
    expect: dict[str, bytes] = {}
    source = rel_in = None
    if "--plan" in opts:
        rel_in = _in_repo(root, opts["--plan"])
        expect[rel_in] = (root / rel_in).read_bytes()
        source = _text(root / rel_in)
    made: dict = {}

    def mutate(work: Path) -> list[Path]:
        if "--from" in opts:
            ident, rel, files = _move(ctx, work, root, cfg, opts)
            made.update(id=ident, rel=rel)
            return [*files, *progress_overview.rebuild(work, cfg)]
        if small:
            made["id"], files = _small(work, cfg, *small)
            return [*files, *progress_overview.rebuild(work, cfg)]
        if source is None:
            ident, rel, text, page, title, count = _new_plan(work, root, cfg, opts, tasks)
        else:
            ident, rel, text, page, title, count = _existing_plan(work, root, cfg, opts, rel_in, source)
        if "--new" not in opts and (found := _similar(work, cfg, pi.read_index(page), title, ident)):
            print("\n".join(found[:5]))
            raise _refuse("add it there, or repeat with --new")
        page = pi.append_row(page, pi.INDEX_HEADER,
                             _cells_of(ident, title, rel, ", ".join(needs) or "-", touches or "-", count))
        progress_write.save(work, work / rel, text)
        progress_write.save(work, work / cfg["progress"]["page"], page)
        made.update(id=ident, rel=rel, text=text)
        return [work / rel, *progress_overview.rebuild(work, cfg)]

    what = "move tasks" if "--from" in opts else "small task" if small else "add plan"
    sha = progress_write.commit(ctx, mutate, f"progress: {what}", opts.get("--owner"), push, expect)
    if small:
        print(f"progress: added {made['id']} ({sha[:10]})")
        return OK
    if "--from" in opts:  # no copy into this worktree: the old plan's copy here would still hold the moved tasks
        print(f"progress: moved {opts['--tasks']} of {opts['--from']} to {made['id']} {made['rel']} ({sha[:10]})")
        return OK
    branch = cfg["project"]["integration_branch"]
    if progress_claims._branch(root) != branch and (source is None or made["text"] != source):
        _copy_back(ctx, root, made["rel"], made["text"], expect.get(made["rel"]), f"{branch} {sha[:10]}")
    print(f"progress: added {made['id']} {made['rel']} ({sha[:10]})")
    if source is None or progress_scope.refusal(pi.read_plan(made["text"]), made["id"]):
        print(f"next: `orchkit progress scope {made['id']}`, before any task gets details")
    return OK


def _parse(argv: list[str]) -> tuple[dict, list[tuple[str, str]], tuple[str, str] | None, bool]:
    """(options, tasks, small task, --push); raises ValueError on a wrong combination."""
    opts, tasks, push, rest = {}, [], False, list(argv)

    def pair(value: str) -> tuple[str, str]:
        title, found, done_when = value.partition("::")
        title, done_when = " ".join(title.split()), " ".join(done_when.split())
        if not (found and title and done_when):
            raise ValueError('a task is "<title> :: <done when>"')
        return title, done_when

    while rest:
        arg = rest.pop(0)
        if arg == "--push":
            push = True
        elif arg == "--new":
            opts[arg] = ""
        elif arg in VALUED or arg in MANY or arg == "--task":
            if not rest:
                raise ValueError(f"{arg} needs a value")
            if arg == "--task":
                tasks.append(pair(rest.pop(0)))
            elif arg in MANY:
                if not rest[0].strip():
                    raise ValueError(f"{arg} needs words")
                opts.setdefault(arg, []).append(rest.pop(0))
            else:
                opts[arg] = rest.pop(0)
        else:
            raise ValueError(f"unknown argument {arg!r}")
    if "--from" in opts or "--tasks" in opts:
        if set(opts) - {"--from", "--tasks", "--title", "--owner", "--new"} or tasks:
            raise ValueError("--from takes only --tasks, --title, --new, --owner and --push")
        if not ("--from" in opts and opts.get("--title", "").strip()
                and re.fullmatch(r"\s*\d+(?:[,\s]+\d+)*\s*", opts.get("--tasks", ""))):
            raise ValueError("--from <ID> needs --title and --tasks <n,n>")
        return opts, tasks, None, push
    shapes = [f for f in ("--title", "--plan", "--small") if f in opts]
    if len(shapes) != 1:
        raise ValueError("needs one of --title, --plan, --small")
    if shapes == ["--title"] and not (opts["--title"].strip() and opts.get("--requirement") and tasks):
        raise ValueError("--title needs --requirement and at least one --task")
    if tasks and shapes != ["--title"]:
        raise ValueError("--task goes with --title")
    if shapes == ["--small"] and set(opts) - {"--small", "--owner"}:
        raise ValueError("--small takes only --owner and --push")
    return opts, tasks, pair(opts["--small"]) if "--small" in opts else None, push


def add_cmd(argv: list[str], ctx: dict, root: Path) -> int:
    """`add --title T --requirement W [--proposal P] --task "t :: done" ...`, `add --plan FILE`, `add --small "t :: done"`,
    `add --from ID --tasks 3,4 --title T`."""
    try:
        opts, tasks, small, push = _parse(argv)
    except ValueError as exc:
        print(f"orchkit: progress: add: {exc}", file=sys.stderr)
        return USAGE

    def guarded() -> int:
        try:
            return _add(ctx, root, opts, tasks, small, push)
        except progress_write.Refused as exc:
            raise pr._Stop(exc.code, f"progress: {exc.message}") from exc
        except PageError as exc:
            raise pr._Stop(REPORT, f"progress: {exc}") from exc

    return pr._run("add", guarded)
