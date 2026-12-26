"""Count every table row and list item of a legacy page, for `orchkit progress split`. Pure: reads and writes nothing.

It shares no code with the readers that place rows, so a line they do not see is still counted here. `account` compares
the count with what they placed: a line that is placed nowhere is listed by name, and a row that no reader saw at all
(no header above it, no leading pipe, inside a fence that never closes) refuses the split.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from orchkit import progress_write

_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)")
_QUOTE = re.compile(r"^\s{0,3}(?:>\s?)+")
_ITEM = re.compile(r"(?:[-*+]|\d{1,9}[.)])\s+(?:\[[ xX]\]\s+)?(\S.*)")
_RULE = re.compile(r"(?:[-*_]\s*){3,}")
_CELL = re.compile(r":?-+:?")
_PIPE = re.compile(r"(?<!\\)\|")
_CODE = re.compile(r"`[^`]*`")
_HEADING = re.compile(r"#{1,6}\s+(.*)")
_NAME = 80


@dataclass
class Found:
    line: int  # 1-based
    name: str
    heading: str
    is_row: bool


def _fences(lines: list[str]) -> tuple[set[int], int | None]:
    """(indexes of the lines in closed fences, index of a fence that never closes). Lines after that one are read as
    text, so nothing in them goes uncounted."""
    inside: set[int] = set()
    opened, mark = None, ""
    for i, line in enumerate(lines):
        found = _FENCE.match(line)
        if opened is None:
            if found and not (found[1][0] == "`" and "`" in found[2]):
                opened, mark = i, found[1]
        elif found and found[1][0] == mark[0] and len(found[1]) >= len(mark) and not found[2].strip():
            inside.update(range(opened, i + 1))
            opened = None
    return inside, opened


def _cells(text: str) -> list[str]:
    return [c.strip() for c in _PIPE.split(text.removeprefix("|").removesuffix("|"))]


def _is_separator(text: str) -> bool:
    return "|" in text and all(_CELL.fullmatch(c) for c in _cells(text))


def _name(cells: list[str]) -> str:
    name = " ".join(" | ".join(c for c in cells if c).split())
    return name if len(name) <= _NAME else name[:_NAME - 3] + "..."


def scan(text: str) -> tuple[list[Found], int | None]:
    """(every table row and list item outside closed fences, line of a fence that never closes or None)."""
    lines = [_QUOTE.sub("", line).strip() if line.lstrip().startswith(">") else line.rstrip("\r")
             for line in text.lstrip("\ufeff").split("\n")]
    fenced, unclosed = _fences(lines)
    out: list[Found] = []
    heading, table = "", False
    for i, line in enumerate(lines):
        s = line.strip()
        if i in fenced or not s:
            table = False
            continue
        following = lines[i + 1].strip() if i + 1 < len(lines) else ""
        if _is_separator(s):
            table = True
        elif found := _HEADING.match(s):
            heading, table = found[1].strip(), False
        elif (found := _ITEM.match(s)) and not _RULE.fullmatch(s):
            out.append(Found(i + 1, _name([found[1]]), heading, False))
            table = False
        elif (s.startswith("|") or ((table or _is_separator(following)) and _PIPE.search(s))
              or len(_PIPE.findall(_CODE.sub("", s))) >= 2):  # a row that lost its leading pipe and its table
            header = not table and _is_separator(following)
            if not header and any(cells := _cells(s)):
                out.append(Found(i + 1, _name(cells), heading, True))
        else:
            table = False
    # A table without leading pipes is not read by any reader: its header line above the separator is not a row.
    return out, None if unclosed is None else unclosed + 1


def account(text: str, placed: set[int], seen: set[int]) -> list[Found]:
    """What is placed nowhere in the new layout. `seen`: the lines the table reader read as rows. Refused when a row was
    neither placed nor seen, or a fence that never closes hides anything."""
    if re.search(r"\r(?!\n)", text):
        raise progress_write.Refused("the page has a lone carriage return as a line break, so its lines cannot be "
                                     "counted; use LF or CRLF; nothing written")
    found, unclosed = scan(text)
    hidden = [f for f in found if unclosed is not None and f.line > unclosed]
    lost = [f for f in found if f.is_row and f.line not in placed and f.line not in seen]
    if hidden:
        why = f"the code fence on line {unclosed} is never closed; close it"
        lost = hidden
    elif lost:
        why = ("not read as a row of any table (no header above it, a blank or comment line inside the table, no "
               "leading pipe, or a quoted table); fix the table")
    if lost:
        names = "".join(f"\n  line {f.line}: {f.name}" for f in lost)
        raise progress_write.Refused(f"{why}, then split again; nothing written:{names}")
    return [f for f in found if f.line not in placed]
