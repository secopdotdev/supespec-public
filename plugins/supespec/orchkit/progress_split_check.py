"""Check the source lines of a legacy page for `orchkit progress split`. Pure.

Before anything is built, `row_refusal`, `entry_refusal` and `unmoved_refusal` say why a line cannot be moved: a State
cell that is not a stated form is refused, and so is done or date wording where no state is read. After it, `task_row` and `entry_row` compare the line with what was
written for it. The cells are always cut from the line again here, never taken from the reader. Each gives "" when the
line is fine.
"""
from __future__ import annotations

import re

from orchkit import progress_index as pi, progress_split_fix as fixes, progress_split_group as grouping
from orchkit.progress_split_read import CARRIED, CHECK, CHECK_LIVE, NEEDS, REASON, REPORTED, roles, stated_by, unstated
from orchkit.progress_split_state import FILE, read_state, valid_date

_PIPE = re.compile(r"(?<!\\)\|")
_SEP_ROW = re.compile(r"\s*\|(?:\s*:?-+:?\s*\|)*(?:\s*:?-+:?\s*)?")
_CODE = re.compile(r"`[^`]*`")
_FENCE = re.compile(r"\s*(?:```|~~~)")
_LINK = re.compile(r"\]\([^()\s]*\)")
_MARKER = re.compile(r"\s*(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?")
_DONE_MARKS = "\u2705\u2713\u2714"
_ENDS = r"(?!(?!T\d)[\w/\\-]|\.\w)"  # a date goes on as no path or file name; a time may follow
_ALONE = re.compile(r"(?<![\w./\\-])\d{4}-\d{2}-\d{2}" + _ENDS)
_WORDING = re.compile(rf"~~|[{_DONE_MARKS}]|\[[xX]\]|\b(?:done|dropped|completed|finished)\b|{_ALONE.pattern}", re.I)
_RESULT = re.compile(rf"[{_DONE_MARKS}]|\brc=\d|\bexit \d|\b\d+ pass|\b(?:done|ran|passed|failed)\b", re.I)
_PROOFS = ("proof", "evidence")
# The one fixed line with such wording that the old progress template shipped; matched whole, as written there.
_TEMPLATE_LINE = "*Open tasks left behind by merged plans. Remove a row only when it is done or you drop it.*"
_PIPE_CUT = "a cell has an unpaired backtick: a `|` cut it (write a `|` inside a cell as `\\|`)"
_NO_COLUMN = "a cell is under no column of its own (write a `|` inside a cell as `\\|`)"
# a quoted value of a reason, as `repr` writes it
_QUOTED = re.compile(r"'(?:[^'\\\n]|\\.)*'|\"(?:[^\"\\\n]|\\.)*\"")


def _cut(text: str, width: int) -> str:
    return text if len(text) <= width else text[:width - 3] + "..."


def by_reason(found: list[tuple[int, str, str]]) -> list[str]:
    """The (line, name, why) of `found` for printing: a reason of one line is printed whole; a reason of several is
    printed once, with its quoted values left out, then each line with its name and values."""
    reasons: dict[str, list[tuple[int, str, str]]] = {}
    for entry in found:
        reasons.setdefault(_QUOTED.sub("...", entry[2]), []).append(entry)
    out = []
    for reason, entries in reasons.items():
        if len(entries) == 1:
            n, name, why = entries[0]
            out.append(f"line {n} ({name}): {why}")
            continue
        cells = [f"line {n} ({_cut(name, 24)})" + "".join(f" {_cut(v, 40)}" for v in _QUOTED.findall(why))
                 for n, name, why in entries]
        out += [f"{len(entries)} lines: {reason}", "  " + "; ".join(cells)]
    return out


def _cells(line: str) -> list[str]:
    parts = _PIPE.split(line.strip())
    if parts and not parts[0]:
        del parts[0]
    if parts and not parts[-1]:
        del parts[-1]
    return [p.strip().replace("\\|", "|") for p in parts]


def _row(lines: list[str], n: int) -> tuple[list[str], list[tuple[str, str]], str]:
    """(header, [(column, cell with text)], why the row cannot be read) of the table row on line `n`, 1-based."""
    top = n - 1
    while top and lines[top - 1].lstrip().startswith("|"):
        top -= 1
    sep = next(i for i in range(top, n) if _SEP_ROW.fullmatch(lines[i].rstrip()))
    header = [c.lower() for c in _cells(lines[sep - 1])]
    values = _cells(lines[n - 1])
    said = [(k, v) for k, v in enumerate(values) if v not in ("", "-", "\u2013", "\u2014")]
    if any(k >= len(header) or header.count(header[k]) > 1 for k, _v in said):
        return header, [], _NO_COLUMN
    if any(v.count("`") % 2 for _k, v in said):
        return header, [], _PIPE_CUT
    return header, [(header[k], v) for k, v in said], ""


def _quote(text: str) -> str:
    return repr(text if len(text) <= 120 else text[:117] + "...")


def _outside_paths(text: str) -> str:
    """`text` without its code spans, link targets and file names."""
    text = _LINK.sub("] ", _CODE.sub(" ", text))  # one pass each, so linear
    return re.sub(r"[^\s()\[\],;]+", lambda m: " " if FILE.fullmatch(m[0].strip("*_.:\"'")) else m[0], text)


# ---------------------------------------------------------------- before the build

def _bad_state(column: str, cell: str) -> str:
    if not cell:
        return f"the `{column}` cell is empty; write the state there (a cell left out before it moves the rest)"
    return (f"the `{column}` cell {_quote(cell)} is not a plain State cell; write only the state and its date there, "
            "and move the other words to a proof, reason or check column")


def looks_proven(value: str) -> bool:
    return bool(_RESULT.search(" ".join([_outside_paths(value), *_CODE.findall(value)])))


def _date_only(text: str) -> bool:
    return all(_ALONE.fullmatch(found[0]) for found in _WORDING.finditer(_outside_paths(text)))


def _bad_wording(text: str, fix: bool = False) -> str:
    if fix and _date_only(text):
        return ""
    if found := _WORDING.search(_outside_paths(text)):
        return (f"{_quote(text.strip())} has done or date wording ({found[0]!r}) outside code and file names, so its "
                "state is not certain; reword it, or move it to a task table with its state and date")
    return ""


def row_refusal(lines: list[str], n: int, fix: bool = False) -> str:
    """Why the task row on line `n` cannot be moved with certainty."""
    header, said, why = _row(lines, n)
    if why:
        return why
    cells = dict(said)
    found = grouping.state_of(cells.get("state", ""), fix)
    if "state" in header and not found:
        return _bad_state("state", cells.get("state", ""))
    for name in ("date", "done", "dropped"):
        if fix and not (found and found.kind in ("done", "dropped")):
            break  # carried as `name: value`: it dates nothing
        if (value := cells.get(name)) and not valid_date(value):
            return f"the `{name}` cell {_quote(value)} is not a date (YYYY-MM-DD)"
        if value and found and found.date and found.date != value:
            return f"the State cell says {found.date} and the `{name}` cell {value}; keep one"
    for name in () if fix else REPORTED:
        value = cells.get(name, "")
        if looks_proven(value):
            return (f"the `{name}` cell {_quote(value)} looks like a proof and would be kept only in the archive; "
                    "move it to the proof column (a `|` inside a cell is written `\\|`)")
    return ""


def _entry_cells(lines: list[str], n: int, waiting: bool, fix: bool) -> str:
    _header, said, why = _row(lines, n)
    if why:
        return why
    for name, value in said:
        moved = f"the `{name}` cell says {_quote(value)}, so its state would change; move it to a task table"
        if name in ("state", "status"):
            if not (found := grouping.state_of(value, fix)):
                return _bad_state(name, value)
            if found.kind != "open" and not (waiting and found.kind == "waiting"):
                return moved
        elif name in ("done", "dropped"):
            return moved
        elif not (name == "date" and valid_date(value)) and (why := _bad_wording(value, fix)):
            return f"the `{name}` cell: {why}"
    return ""


def entry_refusal(lines: list[str], numbers: list[int], waiting: bool, fix: bool = False) -> tuple[int, str]:
    """(line, why) for a row or list item of a waiting, carry-over, deferred or steps section, on the lines `numbers`."""
    if lines[numbers[0] - 1].lstrip().startswith("|"):
        return numbers[0], _entry_cells(lines, numbers[0], waiting, fix)
    fenced = False
    for n in numbers:
        line = lines[n - 1].rstrip("\r")
        if n == numbers[0]:
            line = _MARKER.sub("", line, count=1)
            if re.match(r"\[.?\](?!\()", line):
                return n, "it begins with a box that is not `[ ]` or `[x]`"
        if _FENCE.match(line):
            fenced = not fenced
        elif not fenced and (why := _bad_wording(line, fix)):
            return n, why
    return numbers[0], ""


def loose_refusal(lines: list[str], n: int, fix: bool = False) -> str:
    """Why line `n` of a waiting, carry-over, deferred or steps section, a heading, label or other line outside its
    rows and items, cannot be left behind."""
    line = lines[n - 1].rstrip("\r")
    return "" if line.startswith("[//]:") or line == _TEMPLATE_LINE else _bad_wording(line, fix)


def table_refusals(text: str, fix: bool = False) -> list[tuple[int, str, str]]:
    """(line, name, why) of each heading or label above a table with no State column that leaves its state unclear:
    done, date or `open` wording that is not a whole stated line, two states, or another label beside a stated one.
    With `fix` each row of such a table is listed instead, by its own line."""
    out = []
    for (at, heading), labels, rows in unstated(text):
        above = [(at, heading), *labels]
        given = [state for _n, line in above if (state := stated_by(line, fix))]
        if fix and not given and any(fixes.dropped_label(line) for _n, line in above):
            continue  # not open work: the rows stay in the archive
        for n, line in above:
            if state := stated_by(line, fix):
                clear = state == given[0]
            elif fix and given and fixes.proof_note(line):
                clear = True
            else:
                says = _WORDING.search(_outside_paths(line)) or re.search(r"\bopen\b", line, re.I)
                clear = not says and (not given or n == at)
            if not clear:
                why = (f"{_quote(line)} leaves the state of the table under it unclear; add a State column, or keep "
                       "only a whole `Done`, `Done, with proof:` or `Dropped` as its heading or label")
                if fix:
                    out += [(row, " | ".join(v for v in values if v)[:80], why) for row, values in rows]
                    break
                out.append((n, "table with no State column", why))
    return sorted(set(out))


def unmoved_refusal(lines: list[str], n: int) -> str:
    """Why the table row on line `n`, which becomes no task, may not stay in the archive only."""
    _header, said, _why = _row(lines, n)
    name = next((name for name, _value in said if name in _PROOFS), "")
    return f"its `{name}` cell would be kept only in the archive; give the table ID and State columns" if name else ""


# ---------------------------------------------------------------- after it

_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?")


def _needs_lost(value: str, title: str, known: set[str]) -> bool:
    if value in title:
        return False
    names, named = grouping._by_name(known), grouping._finder(known)
    for part in re.split(r"[,;]", value):
        raw = part.strip()
        if raw and raw in title or named(raw.strip(" \t`*.")):  # a whole name may hold `and`
            continue
        for sub in re.split(r"[+&]|\band\b", raw):
            token = sub.strip(" \t`*.")
            if not (token.lower() in grouping._NOTHING or not grouping._text(token) or token in names
                    or all(w.strip("`*") in names for w in token.split())):
                return True
    return False


def _held(task: pi.Task) -> str:
    return {"done": task.proof, "dropped": task.state.why}.get(task.state.kind, task.done_when)


def _column_lost(name: str, value: str, ident: str, text: str, needs: str, task: pi.Task, known: set[str],
                 by_map: bool = False) -> str:
    kind = task.state.kind
    if name == ident:
        ok = task.title.removeprefix(CHECK_LIVE).startswith(value)
    elif name == text:
        ok = value in task.title or value in task.done_when
    elif name == needs:
        ok = not _needs_lost(value, task.title, known) or (  # under a plan map the cell is a note, not a title mark
            by_map and f"- Needs on the old page: {' '.join(value.split())}" in task.done_when)
    elif name in (c.lower() for c in CHECK):
        if value not in (_held(task) if kind == "done" else task.done_when):
            return f"the proof column `{name}` is not carried verbatim"
        return ""
    elif name in CARRIED:
        ok = f"{name}: {value}" in task.done_when
    elif name in ("date", "done", "dropped"):
        ok = kind in ("done", "dropped") and name in ("date", kind) and value == task.state.arg
    elif name in REASON:
        ok = kind == "dropped" and value in _held(task)
    elif name == "state" or name in REPORTED:
        ok = True
    else:
        return f"column `{name}` is unknown and has text; rename it or move the text"
    return "" if ok else f"the `{name}` cell would not be carried"


def said_kind(cell: str, fix: bool = False, user: bool = False) -> str:
    """The state a State cell begins with, read without `read_state`: a fault there must not pass here too. With `fix`
    a cell that is no strict form is read by its leading word (`done` with more words is open); open work of `kind: user`
    waits."""
    if fix and read_state(cell) is None and (kind := fixes.leading(cell)):
        return "waiting" if user and kind == "open" else kind
    start = cell.lstrip("*").casefold()
    if start.startswith(("done", *_DONE_MARKS)):
        return "done"
    if start.startswith("dropped"):
        return "dropped"
    return "waiting" if user or start.startswith(("waiting", "blocked", "user", "\U0001f64b")) else "open"


def stated_date(lines: list[str], n: int, kind: str) -> str:
    """The date the done or dropped row on line `n` states: beside its state, else in its date column, else the one date
    of its proof (dropped: of its reason) outside code and file names; "" when there is none, or several."""
    header, said, _why = _row(lines, n)
    cells = dict(said)
    cell = cells.get("state", "") if "state" in header else ""
    own = re.match(rf"[^\w.,:;`]*(?:{kind})?[*\s(]*(\d{{4}}-\d{{2}}-\d{{2}})", cell, re.I)
    if own or (column := cells.get("date") or cells.get(kind, "")):
        return own[1] if own else column
    proofs = [cell, *(cells.get(c.lower(), "") for c in CHECK)] if kind == "done" else [cells.get(c, "") for c in REASON]
    found = {d for d in _ALONE.findall(" ; ".join(_CODE.sub(" ", p) for p in proofs)) if valid_date(d)}
    return found.pop() if len(found) == 1 else ""


def task_row(lines: list[str], n: int, task: pi.Task, today: str, known: set[str], fix: bool = False,
             user: bool = False, by_map: bool = False) -> str:
    """Why line `n` of the page is not carried whole by `task`."""
    header, said, why = _row(lines, n)
    if why:
        return why
    ident, text = roles(header)
    needs = next((c.lower() for c in NEEDS if c.lower() in header), "")
    for name, value in said:
        if grouping.no_owner(name, value):
            continue
        lost = _column_lost(name, value, ident, text, needs, task, known, by_map)
        if fix and (lost or (name in REPORTED and looks_proven(value))):  # then it is carried as `name: value`
            lost = "" if f"{name}: {value}" in _held(task) else lost or f"the `{name}` cell would not be carried"
        if lost:
            return lost
    kind, cell = task.state.kind, dict(said).get("state", "")
    if "state" in header and said_kind(cell, fix, user) != kind:
        return f"the State cell {_quote(cell)} is written as {kind}"
    if kind not in ("done", "dropped"):
        return "" if cell.lower() == "open" or cell in task.done_when else "the State cell is not carried verbatim"
    if task.state.arg != (stated_date(lines, n, kind) or today):
        return f"the date {task.state.arg} is not the one the row states"
    head = rf"[*\s\ufe0f{_DONE_MARKS}]*(?:{kind})?[*\s]*(?:\(?{task.state.arg}\)?)?[*\s:;,.]*"
    if cell[re.match(head, cell, re.I).end():] not in _held(task):
        return "the proof is not carried verbatim"
    return ""


def entry_row(lines: list[str], numbers: list[int], kind: str, written: str, table: str = "") -> str:
    """Why the row or list item on the lines `numbers` is not carried whole, as a `kind` task with its text in the plan
    file `written`; `table` is what the task's table row holds, which is not said again under its heading."""
    first = lines[numbers[0] - 1].strip()
    if (kind == "done") != bool(re.match(r"(?:[-*+]|\d+[.)])\s+\[[xX]\]\s", first)):
        return f"it is written as {kind}"
    if first.lstrip().startswith("|"):
        _header, said, why = _row(lines, numbers[0])
        lost = next((name for name, value in said
                     if value not in table and f"\n- {name}: {value}\n" not in written
                     and not grouping.no_owner(name, value)), None)
        return why or (f"the `{lost}` cell would not be carried" if lost is not None else "")
    whole = [lines[n - 1].rstrip("\r") for n in numbers]
    held = [_ITEM.sub("", s).strip() for s in whole]
    return "a line of it would not be carried" if any(s and f"\n{s}\n" not in written and h not in table
                                                     for s, h in zip(whole, held)) else ""
