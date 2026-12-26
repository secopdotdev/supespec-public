"""The `- [ ]` and `- [x]` lists of a legacy page, for `orchkit progress split`. Pure: reads and writes nothing.

`items` reads each box line as one box, a nested box as one of its own; `roles` says which heading's `--section` role
covers each line: only an unticked box under a role becomes a task. `boxes` counts every box again, quoted, empty or
with another mark too, and shares no code with `items`: an open box that no task holds refuses the split.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from orchkit import progress_index as pi, progress_split_account as accounting

_BOX = re.compile(r"(\s*)(?:[-*+]|\d{1,9}[.)])\s+\[([ xX])\]\s+(\S.*)")
_ANY_BOX = re.compile(r"(?:\s*>)*\s*(?:[-*+]|\d{1,9}[.)])\s+\[([ xX~/?!>*-])\](?:\s+\S|\s*$)")
_HEADING = re.compile(r" {0,3}(#{1,6})\s+(.*)")
# a line that begins a block of its own, so it does not go on with the paragraph of an item
_BLOCK = re.compile(r"\s*(?:(?:[-*+]|\d+[.)])\s|#|\||```|~~~|<!--|\[//\]|>)")


@dataclass
class Box:
    lines: list[int]  # 1-based lines of the old page that are the item
    raw: list[str]
    text: str  # its first paragraph on one line
    heading: str  # nearest heading above it, "" when none
    checked: bool


def _fenced(text: str) -> set[int]:
    return {n - 1 for n, _line, inside in pi._lines(text) if inside}


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def title_key(heading: str) -> str:
    """A heading or a `--section` title as they are compared: no marks, one space, any case."""
    return " ".join(heading.strip().rstrip("#").strip(" *_`").split()).casefold()


def headings(text: str) -> list[tuple[int, int, str]]:
    """(line number, level, title) of every heading outside fences."""
    fenced = _fenced(text)
    return [(n, len(found[1]), found[2].strip()) for n, line in enumerate(text.split("\n"), 1)
            if n - 1 not in fenced and (found := _HEADING.match(line.rstrip("\r")))]


def roles(text: str, given: dict[str, str]) -> dict[int, tuple[str, str]]:
    """line number -> (heading key, role) for each line under a heading `given` names, by title key. A role covers the
    headings below its own, but for those with a role of their own."""
    heads = {n: (level, title_key(title)) for n, level, title in headings(text)}
    out: dict[int, tuple[str, str]] = {}
    above: list[tuple[int, str]] = []  # (level, title key) of the headings that hold the line
    for n in range(1, len(text.split("\n")) + 1):
        if n in heads:
            above = [(level, key) for level, key in above if level < heads[n][0]] + [heads[n]]
        if key := next((key for _level, key in reversed(above) if key in given), None):
            out[n] = (key, given[key])
    return out


def items(text: str, skip: set[int]) -> list[Box]:
    """Every box item outside fences and outside the line indexes of `skip`, in page order."""
    lines = [line.rstrip("\r") for line in text.split("\n")]
    fenced = _fenced(text)
    out: list[Box] = []
    heading, i = "", 0
    while i < len(lines):
        found = None if i in fenced or i in skip else _BOX.fullmatch(lines[i])
        if not found:
            if i not in fenced and (title := _HEADING.match(lines[i])):
                heading = title[2].strip()
            i += 1
            continue
        indent, words, paragraph, j = len(found[1]), [found[3]], True, i + 1
        while j < len(lines) and j not in skip:
            line = lines[j]
            if not line.strip():
                after = next((k for k in range(j + 1, len(lines)) if lines[k].strip()), None)
                if after is None or after in skip or _indent(lines[after]) <= indent or _BOX.fullmatch(lines[after]):
                    break
                paragraph = False
            elif j not in fenced and _BOX.fullmatch(line):
                break
            elif _indent(line) > indent:
                paragraph = paragraph and j not in fenced and not _BLOCK.match(line)
                if paragraph:
                    words.append(line.strip())
            elif paragraph and j not in fenced and not _BLOCK.match(line):
                words.append(line.strip())
            else:
                break
            j += 1
        out.append(Box(list(range(i + 1, j + 1)), lines[i:j], " ".join(" ".join(words).split()), heading,
                       found[2] != " "))
        i = j
    return out


def boxes(text: str) -> list[tuple[int, str, bool]]:
    """(line number, line, ticked) of every box line outside fences; a fence that never closes hides none."""
    fenced = _fenced(text)
    _closed, opened = accounting._fences(text.split("\n"))
    if opened is not None:
        fenced = {i for i in fenced if i < opened}
    return [(n, line.strip(), found[1] in "xX") for n, line in enumerate(text.lstrip("\ufeff").split("\n"), 1)
            if n - 1 not in fenced and (found := _ANY_BOX.match(line))]
