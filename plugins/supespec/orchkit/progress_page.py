"""The progress page: parse and render the generated zones of `progress.md`, never the hand-written text.

The page is CommonMark with tables, no raw HTML. Seven H2 sections, in order (`SECTIONS`). Six zones (`ZONES`), each
fenced by two marker lines:

    [//]: # (orchkit:begin <zone>)
    [//]: # (orchkit:end <zone>)

Every marker line has a blank line before and after it (the start or end of the file counts). A zone body is the text
between the blank line after the begin marker and the end marker, so it normally ends with the blank line that
precedes the end marker. `render` rewrites zone bodies only; every other byte of the page is kept.

Tables are read by header name, so a refresh may add a column without breaking a reader:
  plans             `Plan` (first cell, `[name](plan path)`), `Status`, `Tasks`, `Note`
  objective-marks   the last cell of each data row is the Done cell; links in the middle cells name the plans
  Carry-over        first cell the open task, second cell the plan it came from
Group rows are `- <glob>: <descriptive name>` bullets in the Plans section outside the `landed` zone; landed lines are
`- <plan path>: <sha>` inside it.

`mask` gives the file-derived form of a zone for the staleness check: anything that moves with git or local state, with
no file edit, is blanked.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

SECTIONS: tuple[str, ...] = ("Objectives", "Missing", "Plans", "Resume point", "Waiting on you", "Carry-over", "Deferred")
ZONES: tuple[str, ...] = ("header", "objective-marks", "missing", "plans", "landed", "resume")

REQUIRED = "required-sections-present"
READABLE = "ledger-readable"

_MARKER = re.compile(r"^\[//\]: # \(orchkit:(begin|end) (\S+)\)$")
_LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_UNPLANNED = re.compile(r"unplanned since (\d{4}-\d{2}-\d{2})")
_LANDED = re.compile(r"^\s*[-*]\s+(\S+):\s+([0-9a-fA-F]{7,40})\s*$")
_GROUP = re.compile(r"^\s*[-*]\s+(\S*[*?\[]\S*):\s+(.+?)\s*$")
_SEP_CELL = re.compile(r"^:?-{1,}:?$")
_HEADER_FACT = re.compile(r"^\s*[-*]\s+(?:\*\*)?(Plans merged|Refreshed):")
_UNESCAPED_PIPE = re.compile(r"(?<!\\)\|")


class PageError(ValueError):
    """A page the tool cannot work on. `.rule` names the gate rule it breaks."""

    def __init__(self, rule: str, detail: str = ""):
        self.rule = rule
        self.detail = detail
        super().__init__(f"{rule}: {detail}" if detail else rule)


@dataclass
class Objective:
    row: int  # 0-based index among the data rows of the objective-marks table
    requirement: str
    plans: list[str]  # link targets
    unplanned_since: str | None
    done_cell: str


@dataclass
class Page:
    text: str
    zones: dict[str, str]  # zone name -> body
    sections: list[str]  # H2 titles found, in page order
    objectives: list[Objective]
    notes: dict[str, str]  # plan repo-relative path -> Note
    groups: list[tuple[str, str]]  # (glob, descriptive name)
    carry_over: list[tuple[str, str]]  # (task, from-plan name)
    landed: dict[str, str]  # plan path -> sha
    spans: dict[str, tuple[int, int]] = field(default_factory=dict, repr=False, compare=False)  # zone -> (start, end) of the raw inner text


# ---------------------------------------------------------------- tables

def _cells(line: str) -> list[str]:
    """Cells of a table row, split on unescaped pipes, each stripped."""
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    return [c.strip() for c in _UNESCAPED_PIPE.split(s)]


def _is_row(line: str) -> bool:
    return line.lstrip().startswith("|")


def _is_sep(line: str) -> bool:
    return _is_row(line) and all(_SEP_CELL.match(c) for c in _cells(line))


def _unescape(cell: str) -> str:
    return cell.replace("\\|", "|")


def _table_lines(body: str) -> list[tuple[int, str, str]]:
    """(line index, kind, line) for each table line of `body`; kind is header, sep or data."""
    lines = body.split("\n")
    out = []
    for i, line in enumerate(lines):
        if not _is_row(line):
            continue
        if _is_sep(line):
            kind = "sep"
        elif i + 1 < len(lines) and _is_row(lines[i + 1]) and _is_sep(lines[i + 1]) and (i == 0 or not _is_row(lines[i - 1])):
            kind = "header"
        else:
            kind = "data"
        out.append((i, kind, line))
    return out


def _data_rows(body: str) -> list[tuple[int, list[str]]]:
    return [(i, _cells(line)) for i, kind, line in _table_lines(body) if kind == "data"]


def _header_cells(body: str) -> list[str]:
    for _i, kind, line in _table_lines(body):
        if kind == "header":
            return [c.lower() for c in _cells(line)]
    return []


def _column(header: list[str], name: str, default: int) -> int:
    return header.index(name) if name in header else default


def carry_columns(body: str) -> tuple[int, int]:
    """(open-task column, from-plan column) of a Carry-over table, by header name; positions 0 and 1 when unnamed."""
    header = _header_cells(body)
    return _column(header, "open task", 0), _column(header, "from plan", 1)


# ---------------------------------------------------------------- parse

def _scan(text: str):
    """Yield (offset, line without newline, line with newline) for every line."""
    pos = 0
    for raw in text.splitlines(keepends=True):
        yield pos, raw.rstrip("\n").rstrip("\r"), raw
        pos += len(raw)


def _fence_step(fence: str | None, line: str) -> tuple[str | None, bool]:
    """Fence state after `line` and whether `line` is a fence line: one opens on 3+ backticks or tildes, and closes
    only on the same character at least as long; an unclosed fence runs to the end."""
    m = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
    if not m:
        return fence, False
    if fence and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence):
        return None, True
    return fence or m.group(1), True


def _h2_titles(text: str) -> list[str]:
    titles, fence = [], None
    for _pos, line, _raw in _scan(text):
        fence, is_fence = _fence_step(fence, line)
        if is_fence:
            continue
        if fence is None and line.startswith("## "):
            titles.append(line[3:].strip())
    return titles


def _find_zones(text: str) -> tuple[dict[str, str], dict[str, tuple[int, int]]]:
    lines = list(_scan(text))
    marks: dict[str, dict[str, int]] = {}
    for idx, (_pos, line, _raw) in enumerate(lines):
        m = _MARKER.match(line)
        if not m:
            continue
        kind, name = m.groups()
        if name not in ZONES:  # any marker-like line with another name is refused, never read as a hand line
            raise PageError(REQUIRED, f"unknown zone {name}")
        if kind in marks.setdefault(name, {}):
            raise PageError(REQUIRED, f"{kind} marker of {name} appears twice")
        marks[name][kind] = idx
        before_ok = idx == 0 or not lines[idx - 1][1].strip()
        after_ok = idx + 1 >= len(lines) or not lines[idx + 1][1].strip()
        if not (before_ok and after_ok):
            raise PageError(REQUIRED, f"{kind} marker of {name} needs a blank line before and after it")
    zones, spans = {}, {}
    for name in ZONES:
        pair = marks.get(name, {})
        if "begin" not in pair or "end" not in pair:
            raise PageError(REQUIRED, f"zone {name} needs a begin and an end marker")
    order = sorted(ZONES, key=lambda n: marks[n]["begin"])
    for first, second in zip(order, order[1:]):  # zones may not nest or interleave: render splices each by its own offsets
        if marks[first]["end"] > marks[second]["begin"]:
            raise PageError(REQUIRED, f"zones {first} and {second} overlap")
    for name in ZONES:
        b, e = marks[name]["begin"], marks[name]["end"]
        if e <= b + 1:
            raise PageError(REQUIRED, f"zone {name} needs its end marker after a blank line after its begin marker")
        start = lines[b][0] + len(lines[b][2])
        end = lines[e][0]
        spans[name] = (start, end)
        zones[name] = text[start + len(lines[b + 1][2]):end]  # drop the blank line after the begin marker
    return zones, spans


def _check_sections(titles: list[str]) -> None:
    found = [t for t in titles if t in SECTIONS]
    if found != list(SECTIONS):
        missing = [s for s in SECTIONS if s not in found]
        raise PageError(REQUIRED, f"missing section {missing[0]}" if missing else "sections out of order or repeated")


def _section_text(text: str, title: str) -> str:
    out, inside, fence = [], False, None
    for _pos, line, raw in _scan(text):
        m = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if m:
            fence = None if fence else m.group(1)
        if fence is None and line.startswith("## "):
            inside = line[3:].strip() == title
            continue
        if inside:
            out.append(raw)
    return "".join(out)


def _parse_objectives(body: str) -> list[Objective]:
    out = []
    for n, (_i, cells) in enumerate(_data_rows(body)):
        if len(cells) < 2:
            continue
        middle = cells[1:-1]
        plans = [m.group(2) for c in middle for m in _LINK.finditer(c)]
        um = _UNPLANNED.search(" ".join(cells))
        out.append(Objective(n, cells[0], plans, um.group(1) if um else None, cells[-1]))
    return out


def _parse_notes(body: str) -> dict[str, str]:
    header = _header_cells(body)
    note_col = _column(header, "note", -1)
    notes = {}
    for _i, cells in _data_rows(body):
        if len(cells) < 2:
            continue
        link = _LINK.search(cells[0])
        note = _unescape(cells[note_col]) if -len(cells) <= note_col < len(cells) else ""
        if link and note:
            notes[link.group(2)] = note
    return notes


def parse(text: str) -> Page:
    if not text.strip():
        raise PageError(READABLE, "the page is empty")
    zones, spans = _find_zones(text)
    titles = _h2_titles(text)
    _check_sections(titles)
    landed = {}
    for line in zones["landed"].split("\n"):
        m = _LANDED.match(line)
        if m:
            landed[m.group(1)] = m.group(2)
    groups = []
    for line in _section_text(text, "Plans").split("\n"):
        m = _GROUP.match(line)
        if m and not _LANDED.match(line):
            groups.append((m.group(1), m.group(2)))
    carry = []
    carry_body = _section_text(text, "Carry-over")
    task_col, plan_col = carry_columns(carry_body)
    for _i, cells in _data_rows(carry_body):
        if len(cells) >= 2 and len(cells) > max(task_col, plan_col) and cells[task_col]:
            carry.append((cells[task_col], cells[plan_col]))
    return Page(text, zones, titles, _parse_objectives(zones["objective-marks"]), _parse_notes(zones["plans"]),
                groups, carry, landed, spans)


# ---------------------------------------------------------------- render

def _inner(body: str) -> str:
    """The raw text between the begin marker line and the end marker line for a zone body."""
    if body == "":
        return "\n"
    if not body.endswith("\n\n"):
        body = body.rstrip("\n") + "\n\n"
    return "\n" + body


def render(page: Page, zones: dict[str, str]) -> str:
    """The page text with zone bodies replaced; `zones` may name some zones only. Nothing outside a zone changes."""
    for name, body in zones.items():
        if name not in page.spans:
            raise ValueError(f"unknown zone {name}")
        if any(_MARKER.match(line.rstrip("\r")) for line in body.split("\n")):
            raise ValueError(f"zone {name} body holds a marker line")
    text = page.text
    for name in sorted(page.spans, key=lambda n: page.spans[n][0], reverse=True):
        if name not in zones or zones[name] == page.zones[name]:
            continue
        start, end = page.spans[name]
        text = text[:start] + _inner(zones[name]) + text[end:]
    return text


def with_done(body: str, marks: dict[int, str]) -> str:
    """The objective-marks body with the Done cell of each named data row (0-based, as `Objective.row`) replaced.

    Only the last cell of those rows changes; its padding and every other byte of the body stay."""
    if not marks:
        return body
    lines = body.split("\n")
    for n, (i, _cells_) in enumerate(_data_rows(body)):
        if n not in marks:
            continue
        line = lines[i]
        stripped = line.rstrip()
        trail = line[len(stripped):]
        if not stripped.endswith("|") or stripped.endswith("\\|"):
            raise ValueError(f"row {n} does not end with a pipe")
        pipes = [m.start() for m in _UNESCAPED_PIPE.finditer(stripped)]
        if len(pipes) < 2:
            raise ValueError(f"row {n} has no Done cell")
        cell = stripped[pipes[-2] + 1:pipes[-1]]
        lead = cell[:len(cell) - len(cell.lstrip())] or " "
        tail = cell[len(cell.rstrip()):] or " "
        lines[i] = stripped[:pipes[-2] + 1] + lead + marks[n] + tail + stripped[pipes[-1]:] + trail
    return "\n".join(lines)


# ---------------------------------------------------------------- mask

def _norm_row(cells: list[str]) -> str:
    return "| " + " | ".join(cells) + " |"


def mask(zone: str, body: str) -> str:
    """The file-derived form of a zone body, for the staleness comparison (see the module docstring)."""
    if zone in ("landed", "resume", "missing"):
        return ""
    if zone == "header":
        out = []
        for line in body.strip().split("\n"):
            m = _HEADER_FACT.match(line)
            out.append(f"- {m.group(1)}: ~" if m else line.rstrip())
        return "\n".join(out)
    header = _header_cells(body)
    blank = {_column(header, "status", 2), _column(header, "tasks", 3)} if zone == "plans" else set()
    kinds = {i: kind for i, kind, _l in _table_lines(body)}
    out = []
    for i, line in enumerate(body.split("\n")):
        kind = kinds.get(i)
        if kind is None:
            out.append(line.rstrip())
        elif kind == "data":
            cells = _cells(line)
            if zone == "objective-marks":
                cells[-1] = "~"
            else:
                for c in blank:
                    if 0 <= c < len(cells):
                        cells[c] = "~"
            out.append(_norm_row(cells))
        else:
            out.append(_norm_row(_cells(line)))
    return "\n".join(out).strip()


def normalize(body: str) -> str:
    """A zone body with table rows written in one form and trailing blanks cut: compares two bodies that mean the same."""
    kinds = {i: kind for i, kind, _l in _table_lines(body)}
    return "\n".join(_norm_row(_cells(line)) if i in kinds else line.rstrip() for i, line in enumerate(body.split("\n"))).strip()


# ---------------------------------------------------------------- trim

def trim(text: str, limit: int = 80) -> str:
    """The Delivers cap: at most `limit` characters, cut at a word boundary, `…` appended when it cuts."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if text[limit] != " " and " " in cut:
        cut = cut[:cut.rindex(" ")]
    return cut.rstrip() + "…"
