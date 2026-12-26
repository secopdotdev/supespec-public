"""Read every task table on a legacy progress page, for `orchkit progress split`. Never writes.

`read(text)` gives the task rows, the work packets (tables with a `Closes` column) and every other table as
(heading, row count), so no table is dropped without a trace. Tables in fences are ignored. Header names are matched
without regard to case.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from orchkit import progress_split_fix as fixes
from orchkit.progress_page import _cells, _fence_step, _is_row, _is_sep, _unescape

# Field -> column names, first match wins.
ID = ("ID", "Id", "Item", "Dropped item")
TEXT = ("Item (what must be true)", "What must be true", "Must be true", "Done when", "What is true", "What")
CHECK = ("Check (command or evidence that proves it)", "Check that proves it", "Check", "Proof", "Evidence")
CARRIED = ("now -> target",)  # carried under `Done when` as `name: value`
REPORTED = ("source",)  # kept only in the archive, and said so
REASON = ("why", "reason", "ruling")  # of a dropped row
NEEDS = ("Depends", "Depends on", "Needs", "After")
_HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(.*)")
# The only headings and labels that give a table with no State column its state: the WHOLE line, bare or in `**`.
_STATED = re.compile(r"(\*\*)?(?:done(?:, with proof)?|(dropped)):?(?(1)\*\*)", re.I)
_UNSEEN = re.compile(r"\s*(?:\[//\]:.*|(?:[-*_]\s*){3,})")  # a comment or a rule is no label
LATER, CHECK_LIVE = "(Later)", "Check live: "
_MARKUP = r"[\s*`]*"  # not `\W*`: a check mark before the word is done wording
_SET_ASIDE = _MARKUP + r"(?:parked|deferred|out[- ]of[- ]scope)\b"
_LATER_STATE = re.compile(rf"{_SET_ASIDE}|.*\(deferred \d", re.I)
_LATER_HEADING = re.compile(rf"{_SET_ASIDE}|{_MARKUP}later\s*:", re.I)
# in a task's own words only as a mark (`Parked: ...`): "Deferred findings fixed" is work to do
_LATER_TEXT = re.compile(rf"{_SET_ASIDE}[\s*`]*(?:$|[:;,.(\[\u2013\u2014]|- )", re.I)
_CHECK_STATE = re.compile(_MARKUP + r"(?:unproven|merged)\b", re.I)
# the literal form only as a mark, in brackets or a line of its own: prose that names it marks nothing
_USER_KIND = re.compile(r"(?:^\s*(?:[-*+]\s+)?|[(\[])[\s*`]*kind:[\s*`]*user[\s*`]*(?:$|[)\]])", re.I)


def says_later(state: str = "", text: str = "", *headings: str) -> bool:
    """Whether a row is parked, deferred or out of scope: by its State cell, a mark that begins its text, or a heading."""
    return bool(_LATER_STATE.match(state) or _LATER_TEXT.match(text) or any(map(_LATER_HEADING.match, headings)))


def says_check_live(state: str) -> bool:
    """Whether the work is built and only its live check is missing: `unproven` or `merged`."""
    return bool(_CHECK_STATE.match(state))


def says_user_kind(cells: dict[str, str], lines: list[str] = ()) -> bool:
    """Whether the `Kind` cell is `user`, or a cell or line holds the mark `kind: user`."""
    return cells.get("kind", "").strip(" *`_").casefold() == "user" or any(map(_USER_KIND.search, [*cells.values(), *lines]))


def open_words(cell: str) -> bool:
    """A State cell that is open work however it goes on: it begins with a word of the two rules above."""
    return says_check_live(cell) or bool(_LATER_HEADING.match(cell))


def marked(title: str, check_live: bool = False, later: bool = False) -> str:
    """The task name with the marks: `Check live: ` in front, so that nobody builds it again, `(Later)` at the end."""
    if check_live and not title.startswith(CHECK_LIVE):
        title = CHECK_LIVE + title
    if later and not title.rstrip().lower().endswith(LATER.lower()):
        title = f"{title} {LATER}"
    return title


@dataclass
class Item:
    id: str
    text: str
    check: str
    needs: str
    state: str  # the State cell as written; "done" or "dropped" for a table with no State column
    heading: str  # nearest `###` or `####` heading, "" when none
    line: int  # 1-based
    cells: dict[str, str]  # lower-cased column name -> cell, every column
    fix: bool = False  # read by the `--fix` rules too
    later: bool = False  # parked, deferred or out of scope
    check_live: bool = False  # `unproven` or `merged`
    user: bool = False  # `kind: user`
    section: str = ""  # nearest `##` heading


@dataclass
class Packet:
    name: str
    closes: str
    heading: str
    line: int
    cells: dict[str, str]


def _pick(cells: dict[str, str], names: tuple[str, ...]) -> str:
    return next((cells[n.lower()] for n in names if n.lower() in cells), "")


def _has(header: list[str], names: tuple[str, ...]) -> bool:
    return any(n.lower() in header for n in names)


def roles(header: list[str]) -> tuple[str, str]:
    """(the ID column, the text column) of a lower-cased header. `Item` or `Task` is the text when another column is
    the ID; `#` is the ID of a table whose only other name for it is `Item`."""
    lower = [n.lower() for n in TEXT]
    ident = next((n.lower() for n in ID if n.lower() in header), "")
    if ident == "item" and "#" in header and not any(n in header for n in lower):
        return "#", "item"
    return ident, next((n for n in (*lower, "item", "task") if n in header and n != ident), "")


def stated_by(line: str, fix: bool = False) -> str:
    """`done` or `dropped` when the whole heading or label says it, else ""."""
    if fix and fixes.done_label(line):
        return "done"
    found = _STATED.fullmatch(line)
    return "" if not found else "dropped" if found[2] else "done"


def _tables(lines: list[str]):
    """((line number, nearest heading), nearest group heading, header, [(line number, cells)], labels) for each table
    outside a fence; `labels` are the (line number, text) between the heading or table before it and this one."""
    fence, heading, group, labels, i = None, (0, ""), "", [], 0
    while i < len(lines):
        line = lines[i]
        fence, is_fence = _fence_step(fence, line)
        if is_fence or fence is not None:
            i += 1
            continue
        found = _HEADING.match(line)
        if found:
            level, heading, labels = len(found.group(1)), (i + 1, found.group(2).rstrip()), []
            if level <= 2:
                group = ""
            elif level <= 4:
                group = heading[1]
        elif _is_row(line) and i + 1 < len(lines) and _is_sep(lines[i + 1]):
            header = [c.lower() for c in _cells(line)]
            rows, i = [], i + 2
            while i < len(lines) and _is_row(lines[i]):
                values = [_unescape(c) for c in _cells(lines[i])]
                if any(values):
                    rows.append((i + 1, values))
                i += 1
            yield heading, group, header, rows, labels
            labels = []
            continue
        elif line.strip() and not _UNSEEN.fullmatch(line):
            labels.append((i + 1, line.strip()))
        i += 1


def seen_rows(text: str) -> set[int]:
    """The line numbers of the table rows `read` reads, whatever it then does with them."""
    tables = _tables([line.rstrip("\r") for line in text.split("\n")])
    return {n for _heading, _group, _header, rows, _labels in tables for n, _values in rows}


def unstated(text: str):
    """((line number, heading), labels, rows as (line number, cells)) of each table whose rows could take a state from
    the lines above it: an ID table with rows and no State or Closes column. Line 0 is no heading."""
    for heading, _group, header, rows, labels in _tables([line.rstrip("\r") for line in text.split("\n")]):
        if rows and _has(header, ID) and "state" not in header and "closes" not in header:
            yield heading, labels, rows


def read(text: str, fix: bool = False) -> tuple[list[Item], list[Packet], list[tuple[str, int]]]:
    items: list[Item] = []
    packets: list[Packet] = []
    skipped: list[tuple[str, int]] = []
    lines = [line.rstrip("\r") for line in text.split("\n")]
    tops = [(n, line[3:].strip()) for n, line in enumerate(lines, 1) if line.startswith("## ")]
    for (_at, heading), group, header, rows, labels in _tables(lines):
        stated = "state" in header
        # one state, stated by whole lines; `progress_split_check.table_refusals` refuses every unclear case
        given = set() if stated else {stated_by(t, fix) for t in (heading, *(t for _n, t in labels))} - {""}
        closed = given.pop() if len(given) == 1 else ""
        if closed == "done" and "proof" not in header:
            closed = ""
        records = [(n, {name: values[k] if k < len(values) else "" for k, name in enumerate(header)})
                   for n, values in rows]
        if "closes" in header:
            packets += [Packet(cells.get("packet", ""), cells["closes"], group, n, cells) for n, cells in records]
        elif (stated or closed) and _has(header, ID):
            ident, what = roles(header)
            found = [Item(cells.get(ident, ""), cells.get(what, ""), _pick(cells, CHECK), _pick(cells, NEEDS),
                          cells["state"] if stated else closed, group, n, cells, fix) for n, cells in records]
            for item in found:
                item.section = next((title for at, title in reversed(tops) if at < item.line), "")
                item.later = says_later(item.state, item.text, heading, group)
                item.check_live = says_check_live(item.state)
                item.user = says_user_kind(item.cells)
            items += found
        else:
            skipped.append((heading, len(rows)))
    return items, packets, skipped
