"""The split progress layout: an index page with one row per plan, and one table of tasks per plan file.

Pure text in, text out. A line number is 1-based. Tables and headings inside fences are ignored, and a write changes
only the cells it names: every other byte, CRLF included, is kept.
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from datetime import date, datetime

from orchkit import paths
from orchkit.parallel import TASK
from orchkit.progress_page import PageError, _cells, _fence_step, _is_row, _is_sep, _unescape, _UNESCAPED_PIPE

INDEX_SECTION = "Sequence to 100%"
INDEX_HEADER = ("ID", "Plan", "Needs", "Touches", "State", "Tasks", "Proof")
TASK_HEADER = ("ID", "Task", "Done when", "Needs", "State", "Proof")
TASKS_SECTION = "Tasks"
# The current layout. The headers above are the earlier one: its pages keep reading, and writes keep their layout.
NEW_INDEX_HEADER = ("ID", "Plan", "Needs", "Touches", "State", "Built", "Done")
NO_BUILT_HEADER = ("ID", "Plan", "Needs", "Touches", "State", "Done")  # the current layout before it had Built
NEW_INDEX_HEADERS = (NEW_INDEX_HEADER, NO_BUILT_HEADER)
MAX_CELL = 60  # characters of a Task cell of the current layout
FULL = "Full task: "  # under a task's heading, when its cell is a short name
NEW_TASK_HEADER = ("ID", "Task", "Check", "State", "Proof")
NOTES_SECTION = "Notes"
MAX_NAME = 40  # characters of a plan name
OBJECTIVE_SECTION = "Objective"
MAX_SENTENCES = 3  # of an objective
_SENTENCE_END = re.compile(r"[.!?](?=\s|$)")
_VARIANTS = {INDEX_HEADER: (INDEX_HEADER, *NEW_INDEX_HEADERS), TASK_HEADER: (TASK_HEADER, NEW_TASK_HEADER)}
_SECTION_OF = {INDEX_HEADER: INDEX_SECTION, NEW_INDEX_HEADER: INDEX_SECTION, NO_BUILT_HEADER: INDEX_SECTION,
               TASK_HEADER: TASKS_SECTION, NEW_TASK_HEADER: TASKS_SECTION}

_PLAN_ID = re.compile(r"R\d+[a-z]?|S")
_TASK_ID = re.compile(r"(?:R\d+[a-z]?|S)\.\d+")
_PLAN_CELL = re.compile(r"\[(.*?)\]\((.*)\)")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_HEADING = re.compile(r"^(#{1,6})\s")
_META = re.compile(r"^([A-Za-z][\w-]*):\s*(.*)$")

# What only the user can do, so what a task may wait on them for; orchkit/README.md names these for Super-doctrine.
WAIT_REASONS = ("sign-in", "password", "payment", "signature", "physical", "approval")
_REASONED = re.compile(rf" Pick: .+ Reason: (?:{'|'.join(WAIT_REASONS)})\. Tried: .*[A-Za-z0-9]")

_warned: set[str] = set()  # unknown rows already named on stderr, so each is named once a run


@dataclass
class State:
    """The kind is the same in both layouts; the words for it are not (`build` is open, `blocked R3` is waiting R3,
    `yours` is waiting you)."""
    kind: str  # open | waiting | done | dropped, and in the current layout also land (built) | later
    arg: str = ""  # waiting: "you", an ID or (current layout) `A, B`, all to be done; done and dropped: the date
    why: str = ""  # dropped only
    new: bool = field(default=False, compare=False)  # read from the current layout, so written in its words


@dataclass
class Row:
    id: str
    title: str
    path: str
    needs: list[str]
    touches: list[str]
    state: State
    tasks: str
    proof: str
    line: int
    built: str = ""  # the current layout only


@dataclass
class Task:
    id: str
    title: str
    done_when: str
    needs: list[str]
    state: State
    proof: str
    line: int


@dataclass
class Plan:
    meta: dict[str, str]
    requirement: str
    tasks: list[Task]
    text: str


@dataclass
class _Table:
    header: tuple[str, ...]
    section: str  # title of the enclosing H2, "" before the first
    line: int  # of the header
    rows: list[tuple[int, str]]  # (line number, line without its ending)


def today() -> str:
    return datetime.fromtimestamp(paths.now()).date().isoformat()


# ---------------------------------------------------------------- scanning

def _lines(text: str):
    """Yield (line number, line without its ending, inside a fence or a fence line)."""
    fence = None
    for n, raw in enumerate(text.split("\n"), 1):
        line = raw.rstrip("\r")
        fence, is_fence = _fence_step(fence, line)
        yield n, line, is_fence or fence is not None


def _tables(text: str) -> list[_Table]:
    out: list[_Table] = []
    section, block = "", []

    def flush():
        if len(block) >= 2 and _is_sep(block[1][1]):
            out.append(_Table(tuple(_unescape(c) for c in _cells(block[0][1])), section, block[0][0], block[2:]))
        block.clear()

    for n, line, fenced in _lines(text):
        if not fenced and _is_row(line):
            block.append((n, line))
            continue
        flush()
        if not fenced and line.startswith("## "):
            section = line[3:].strip()
    flush()
    return out


def _find_table(text: str, header: tuple[str, ...]) -> _Table | None:
    """The table with this header; the index and task headers find their table in either layout."""
    want, headers = _SECTION_OF.get(header), _VARIANTS.get(header, (header,))
    return next((t for t in _tables(text) if t.header in headers and (want is None or t.section == want)), None)


def layout(text: str) -> str:
    return "split" if _find_table(text, INDEX_HEADER) else "legacy"


# ---------------------------------------------------------------- states

def parse_state(cell: str, new: bool = False, row: bool = False) -> State:
    """A State cell of the earlier layout; with `new`, of the current one, and with `row` too, of its index, where
    the cell is derived: `blocked` names nothing and `done` has no date."""
    word, _, rest = cell.strip().partition(" ")
    arg, _, why = rest.strip().partition(" ")
    why = why.strip()
    ref = bool(_PLAN_ID.fullmatch(arg) or _TASK_ID.fullmatch(arg))
    if word == "done":
        ok = not why and (_is_date(arg) or row and not arg)
    elif word == "dropped":
        ok = bool(why) and _is_date(arg)
    elif not new:
        ok = word == "open" and not rest or word == "waiting" and not why and (arg == "you" or ref)
    elif word == "superseded":  # derived from the plan's header, so only a row says it
        ok = not why and row and (not arg or bool(_PLAN_ID.fullmatch(arg)))
    elif word == "blocked":
        refs = [r.strip() for r in rest.split(",")] if rest.strip() else []
        ok = all(_PLAN_ID.fullmatch(r) or _TASK_ID.fullmatch(r) for r in refs) and bool(refs or row)
        arg, why = ", ".join(refs), ""
    else:
        ok = word in ("build", "land", "later", "yours") and not rest
    if not ok:
        raise PageError("state", f"not a state: {cell!r}")
    if new and word == "yours":
        return State("waiting", "you", new=True)
    kind = {"build": "open", "blocked": "waiting"}.get(word, word) if new else word
    return State(kind, arg, why, new)


def waits(state: State) -> list[str]:
    """The IDs a waiting state waits for, all of them to be done; none when it waits for the user."""
    return [] if state.kind != "waiting" or state.arg in ("", "you") else state.arg.split(", ")


def _either(cell: str, row: bool) -> State | None:
    """The cell in whichever layout's words it is."""
    for new in (True, False):
        try:
            return parse_state(cell, new, row and new)
        except PageError:
            pass
    return None


def _is_date(s: str) -> bool:
    if not _DATE.fullmatch(s):
        return False
    try:
        date.fromisoformat(s)
    except ValueError:
        return False
    return True


def format_state(state: State, row: bool = False) -> str:
    """The cell, in the words of the layout the state was read from; `row` for an index of the current layout."""
    words = [state.kind, state.arg, state.why]
    if state.new or row:
        if state.kind == "open":
            words = ["build"]
        elif state.kind == "waiting":
            words = ["yours"] if state.arg == "you" else ["blocked", "" if row else state.arg]
        elif row and state.kind != "superseded":
            words = [state.kind]
    return " ".join(p for p in words if p)


# ---------------------------------------------------------------- reading

def _fields(table: _Table, n: int, line: str) -> list[str]:
    cells = [_unescape(c) for c in _cells(line)]
    if len(cells) != len(table.header):
        raise PageError("columns", f"line {n}: {len(cells)} cells, expected {len(table.header)}")
    return cells


def _list(cell: str) -> list[str]:
    return [] if cell == "-" else [item.strip() for item in cell.split(",") if item.strip()]


def _state_at(cell: str, n: int, new: bool = False, row: bool = False) -> State:
    try:
        return parse_state(cell, new, row)
    except PageError as e:
        raise PageError(e.rule, f"line {n}: {e.detail}") from None


def _plan_link(cell: str, n: int) -> tuple[str, str]:
    m = _PLAN_CELL.fullmatch(cell)
    if not m:
        raise PageError("plan-link", f"line {n}: Plan is not [title](path): {cell!r}")
    title, path = m.groups()
    if not path or re.match(r"[/\\]|[A-Za-z]:", path) or ".." in re.split(r"[/\\]", path):
        raise PageError("plan-link", f"line {n}: path must be relative, without '..': {path!r}")
    return title, path


def _unknown(ident: str) -> bool:
    """No known form: neither a plan ID nor a task ID (a task row in the index is misplaced, which still stops)."""
    return not (_PLAN_ID.fullmatch(ident) or _TASK_ID.fullmatch(ident))


def unknown_rows(text: str) -> list[tuple[int, str]]:
    """(line, ID) of each index row `read_index` leaves out for its ID."""
    table = _find_table(text, INDEX_HEADER)
    return [(n, ident) for n, line in (table.rows if table else []) if _unknown(ident := _unescape(_cells(line)[0]))]


def read_index(text: str) -> list[Row]:
    """A row whose ID has no known form is left out, with a warning; writers change only the lines they name."""
    table = _find_table(text, INDEX_HEADER)
    if not table:
        raise PageError("index-columns", f"no index table under '## {INDEX_SECTION}'")
    rows = []
    new = table.header in NEW_INDEX_HEADERS
    for n, line in table.rows:
        ident, plan, needs, touches, state, *rest = _fields(table, n, line)
        built = rest.pop(0) if table.header == NEW_INDEX_HEADER else ""
        tasks, *proof = rest
        if _unknown(ident):
            if line not in _warned:
                _warned.add(line)
                print(f"progress: warning: line {n}: not a plan ID: {ident!r}; row skipped", file=sys.stderr)
            continue
        if not _PLAN_ID.fullmatch(ident):
            raise PageError("id", f"line {n}: not a plan ID: {ident!r}")
        title, path = _plan_link(plan, n)
        rows.append(Row(ident, title, path, _list(needs), _list(touches), _state_at(state, n, new, new), tasks,
                        "".join(proof), n, built))
    return rows


def _front_matter(text: str) -> dict[str, str]:
    lines = [line.rstrip() for line in text.split("\n")]
    if lines[0] != "---" or "---" not in lines[1:]:
        return {}
    end = lines.index("---", 1)
    return {m.group(1): m.group(2) for m in map(_META.match, lines[1:end]) if m}


def _section_body(text: str, title: str) -> str:
    out, inside = [], False
    for _n, line, fenced in _lines(text):
        if not fenced and line.startswith(("# ", "## ")):
            inside = line.startswith("## ") and line[3:].strip() == title
            continue
        if inside:
            out.append(line)
    return "\n".join(out).strip()


def asked(question: str, pick: str, reason: str, tried: str) -> str:
    """A question for the user, as every writer of a wait records it."""
    return f"{question} Pick: {pick} Reason: {reason}. Tried: {tried}"


def reasoned(line: str) -> bool:
    """Whether a waiting line says a reason that holds and what was tried."""
    return _REASONED.search(line.rstrip()) is not None


def objective(text: str) -> str:
    """The `## Objective` of a plan file, on one line."""
    return " ".join(_section_body(text, OBJECTIVE_SECTION).split())


def sentences(said: str) -> int:
    return len(_SENTENCE_END.findall(said)) + bool(said and said[-1] not in ".!?")


def replaced_by(meta: dict[str, str]) -> str | None:
    """None unless the header says `status: superseded`; then the plan ID of its `superseded_by`, "" without one."""
    if meta.get("status", "").strip() != "superseded":
        return None
    by = meta.get("superseded_by", "").strip()
    return by if _PLAN_ID.fullmatch(by) else ""


def later(task: Task) -> bool:
    """Whether the task's State is `later`, or its Task cell ends with `(Later)`, in any case; every other task is
    Core."""
    return task.state.kind == "later" or task.title.rstrip().lower().endswith("(later)")


def open_core(tasks: list[Task], done: set[str] = frozenset()) -> list[str]:
    """The IDs of the Core tasks neither done nor dropped; one that waits on the user is still unfinished."""
    return [t.id for t in tasks if not later(t) and t.state.kind not in ("done", "dropped") and t.id not in done]


def held_back(tasks: list[Task], done: set[str] = frozenset()) -> set[str]:
    """The IDs of the Later tasks that may not start: all of them while a Core task is unfinished, but for those an
    unfinished Core task needs or waits on, itself or through another: held back, neither could ever move."""
    queue = open_core(tasks, done)
    if not queue:
        return set()
    by_id, wanted = {t.id: t for t in tasks}, set()
    while queue:
        task = by_id[queue.pop()]
        for ref in (*task.needs, *waits(task.state)):
            if ref in by_id and ref not in wanted and by_id[ref].state.kind not in ("done", "dropped"):
                wanted.add(ref)
                queue.append(ref)
    return {t.id for t in tasks if later(t)} - wanted


def read_plan(text: str) -> Plan:
    """A plan with no table under `## Tasks` has no tasks; a table with other columns there is refused. A task of the
    current layout has no Needs: what it waits for is its `blocked <ID>` State."""
    tasks = []
    table = next((t for t in _tables(text) if t.section == TASKS_SECTION), None)
    if table:
        if table.header not in (TASK_HEADER, NEW_TASK_HEADER):
            raise PageError("plan-columns", f"line {table.line}: expected {' | '.join(TASK_HEADER)} "
                                            f"or {' | '.join(NEW_TASK_HEADER)}")
        new = table.header == NEW_TASK_HEADER
        for n, line in table.rows:
            cells = _fields(table, n, line)
            ident, title, done_when, needs, state, proof = [*cells[:3], "-", *cells[3:]] if new else cells
            if not _TASK_ID.fullmatch(ident):
                raise PageError("id", f"line {n}: not a task ID: {ident!r}")
            tasks.append(Task(ident, title, done_when, _list(needs), _state_at(state, n, new), proof, n))
    return Plan(_front_matter(text), _section_body(text, "Requirement"), tasks, text)


def task_section(text: str, n: int) -> str:
    """Task `n`'s heading (`### R5.n`, or `### Task n`) and its text, up to the next heading of the same or a
    higher level."""
    start = end = level = None
    offset = 0
    for num, line, fenced in _lines(text):
        heading = None if fenced else _HEADING.match(line)
        if heading:
            if start is not None and len(heading.group(1)) <= level:
                end = offset
                break
            task = TASK.match(line)
            if start is None and task and task.group(1) == str(n):
                start, level = offset, len(heading.group(1))
        offset = text.find("\n", offset) + 1 or len(text)
    if start is None:
        raise PageError("task-section", f"no '### Task {n}' heading")
    return text[start:end]


# ---------------------------------------------------------------- writing

def short_name(title: str) -> str:
    """A Task cell of at most `MAX_CELL` characters: a leading bold phrase, else the title cut between words. The
    `Check live: ` and `(Later)` marks stay."""
    title = " ".join(title.splitlines()).strip()
    if len(title) <= MAX_CELL:
        return title
    head, core, tail = re.fullmatch(r"(Check live: )?(.*?)(\s*\(later\))?", title, re.I).groups(default="")
    room = MAX_CELL - len(head) - len(tail)
    bold = re.match(r"\*\*(.+?)\*\*", core)
    if bold and " " in bold[1].strip() and len(bold[1]) <= room:
        return f"{head}{bold[1].strip(' .:')}{tail}"
    cut = core[:room + 1].rsplit(" ", 1)[0] if " " in core[:room + 1] else core[:room]
    for opened, closed in (("(", ")"), ("[", "]")):
        if cut.count(opened) > cut.count(closed):
            cut = cut[:cut.rindex(opened)]
    for mark in ("**", "`"):
        if cut.count(mark) % 2:
            at = cut.rindex(mark)
            cut = cut[:at] + cut[at + len(mark):]
    return f"{head}{cut.rstrip(' ,;:.-(&+') or core[:room]}{tail}"


def said_in_full(title: str) -> list[str]:
    """The lines under a task's heading that hold the title its cell cuts; none when the cell holds all of it."""
    title = " ".join(title.splitlines()).strip()
    return [] if short_name(title) == title else [f"{FULL}{title}", ""]


def full_title(section: str) -> str:
    return next((line.rstrip("\r")[len(FULL):] for line in section.split("\n") if line.startswith(FULL)), "")

def _escape(value: str) -> str:
    return " ".join(value.splitlines()).strip().replace("|", "\\|")


def _pad(value: str) -> str:
    return f" {value} " if value else " "


def _new_state(value: str, row: bool) -> str:
    """A State as any writer names it, in the current layout's words; anything else stays, for the reader to refuse."""
    state = _either(value, row)
    if state is None:
        return value
    state.new = True
    return format_state(state, row)


def _new_values(header: tuple[str, ...], values: dict[str, str]) -> dict[str, str]:
    """Cells a writer names by the earlier layout's columns and words, as the current layout has them."""
    row = header in NEW_INDEX_HEADERS
    out = {}
    for column, value in values.items():
        if column == "Needs" and not row:
            if value != "-":
                raise PageError("columns", f"a task table has no Needs column to hold {value!r}")
            continue
        if column == "Built" and row and column not in header:
            continue
        column = {"Tasks": "Done"}.get(column, column) if row else {"Done when": "Check"}.get(column, column)
        out[column] = _new_state(value, row) if column == "State" else value
    return out


def new_task_cells(cells: list[str]) -> list[str]:
    """A task row's cells, from the earlier layout's order to the current one. A new task that needs others is
    `blocked` on all of them."""
    ident, title, done_when, needs, state, proof = cells
    if needs != "-" and state == "open":
        state = f"blocked {', '.join(_list(needs))}"
    return [ident, title, done_when, _new_state(state, False), proof]


def set_cells(text: str, line: int, values: dict[str, str]) -> str:
    """`text` with the named cells of the table row on `line` replaced; an unchanged value keeps its padding."""
    table = next((t for t in _tables(text) if any(n == line for n, _ in t.rows)), None)
    if not table:
        raise PageError("row", f"line {line}: not a table row")
    if table.header in (*NEW_INDEX_HEADERS, NEW_TASK_HEADER):
        values = _new_values(table.header, values)
    lines = text.split("\n")
    body = lines[line - 1].rstrip("\r")
    ending = lines[line - 1][len(body):]
    _fields(table, line, body)
    parts = _UNESCAPED_PIPE.split(body)
    first = 1 if body.lstrip().startswith("|") else 0
    for column, value in values.items():
        if column not in table.header:
            raise PageError("columns", f"line {line}: no column {column!r}")
        i = first + table.header.index(column)
        new = _escape(value)
        if parts[i].strip() != new:
            parts[i] = _pad(new)
    lines[line - 1] = "|".join(parts) + ending
    return "\n".join(lines)


def append_row(text: str, header: tuple[str, ...], cells: list[str]) -> str:
    """`text` with a row added at the end of the table that has this header. Cells for the index or a task table
    come in the earlier layout's order and are written as the table found has them."""
    table = _find_table(text, header)
    if table and table.header != header and len(cells) == len(header):
        if table.header == NEW_TASK_HEADER:
            cells = new_task_cells(cells)
        else:
            built = [cells[5]] if table.header == NEW_INDEX_HEADER else []  # `rebuild` counts both
            cells = [*cells[:4], _new_state(cells[4], True), *built, cells[5]]
        header = table.header
    if not table:
        raise PageError("columns", f"no table with columns {' | '.join(header)}")
    if len(cells) != len(header):
        raise PageError("columns", f"{len(cells)} cells, expected {len(header)}")
    row = "|" + "".join(_pad(_escape(c)) + "|" for c in cells)
    lines = text.split("\n")
    last = table.rows[-1][0] if table.rows else table.line + 1  # 1-based, so also the insert index
    cr = "\r" if lines[table.line - 1].endswith("\r") else ""
    if last == len(lines):  # the table ends the file without a newline: keep it that way
        lines[-1] += cr
        lines.append(row)
    else:
        lines.insert(last, row + cr)
    return "\n".join(lines)
