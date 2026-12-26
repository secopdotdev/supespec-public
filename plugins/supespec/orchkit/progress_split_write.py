"""Build and write every file of the split layout from a legacy progress page, for `orchkit progress split`.

`build(root, cfg, today)` reads this tree and writes nothing in it: every file is made in memory (the counts and the
page for people in a throwaway copy). `write(root, files)` writes them all or leaves the tree as it was. The old page
is kept byte for byte in `ARCHIVE`. No file is written through a link or outside the tree, and no hand-written file is
written over: the build is refused instead.
"""
from __future__ import annotations

import json
import posixpath
import re
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from orchkit import layout, progress_index as pi, progress_land, progress_overview as po, progress_read as pr
from orchkit import progress_starter, progress_tick, progress_write
from orchkit import progress_split_account as accounting, progress_split_check as source_check
from orchkit import progress_split_group as grouping, progress_split_lists as lists, progress_split_map as plan_map
from orchkit.progress_add import SMALL_FILE
from orchkit.progress_index_check import MAX_INDEX_BYTES, MAX_PLAN_BYTES
from orchkit.progress_page import PageError, _cells, _is_row, _is_sep, _unescape
from orchkit.progress_split_read import Item, marked, read, says_check_live, says_later, says_user_kind, seen_rows

ARCHIVE = "docs/progress-archive.md"
RULINGS = posixpath.join(layout.place(layout.load(), "decision"),
                         next(n for n in layout.load().types["decision"].also if n.endswith(".md")))
SMALL_ID = "S"
FINISHED = ("done", "dropped")
_TITLE = pi.MAX_NAME
_HEADER_BYTES = 2048  # of header text kept in an index that would not fit otherwise
_NO_PICK = "none recorded on the old page: say how to go on, or defer it"
_BY_PICK = re.compile(r"\bdeferred by (?:a|your) pick\b", re.I)
_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_LEAD_BOLD = re.compile(r"\*\*(.+?)\*\*")
# the user's own words with their date: `user 2026-12-25 03:29Z: "..."`, `you, 2026-12-25: "..."`
_SAID = re.compile(r'\b(?:user|you|your (?:answer|words|note|ruling|request))\b,? *(\d{4}-\d{2}-\d{2})[^"\n]{0,60}"([^"\n]{2,})"',
                   re.I)
_FILE_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_SECTIONS = ("waiting on you", "carry-over", "deferred", "steps only you can do")
_WAITING = ("waiting on you", "steps only you can do")  # these become tasks that wait on the user; read at `###` too
_PLAN_ID = re.compile(r"R\d+[a-z]?")
_BULLET = re.compile(r"(?:[-*+]|\d+[.)])\s+(?:\[([ xX])\]\s+)?(.*)")
_OPEN_SUB = re.compile(r"\s+(?:[-*+]|\d+[.)])\s+\[ \]\s+(.*)")
_LIST = "list"  # the `section` of a box item that is in none of `_SECTIONS`
_COMPARE = "compare"  # the `section` of the task that compares an archived section with the plans
_ARCHIVE_ROLE = "archive"
_UNDONE = re.compile(r"\bLeft[:,]|(?i:\bnot yet\b|\bstill\b)")  # a ticked item with these words says work is left
_MD_LINK = re.compile(r"\[[^\[\]]*\]\(([^)#]+)(?:#[^)]*)?\)")
_NOTHING = re.compile(r"\W*(?:(?:none|nothing|n/a)\W*)?", re.I)  # one way to match, so linear
_BOX_MARK = re.compile(r"^[^\[]*\[.\]\s*")
_MARKER = "[//]: # (orchkit:"
_GOAL = re.compile(r"\*{0,2}goal\b", re.I)
_NUMBERED = re.compile(r"^\s*\d+[.)]\s+")
_PICKS = "user-only steps"  # a list that holds the picks of the rows it names in bold
_NAMED_ITEM = re.compile(r"(?:\d+[.)]|[-*+])\s+\*\*(.+?)\*\*(.*)")
_QUESTION = "Your call on this task?"  # the task's text stands in the table
_NO_REQUEST = "No user request is recorded."


class AlreadySplit(progress_write.Refused):
    """The page is split: there is nothing to do."""


@dataclass
class Split:
    files: dict[str, bytes]  # repo path -> new content; only files that change
    plans: list[tuple[str, str, list[str]]]  # (plan ID, path, task IDs made from the old page)
    ids: dict[str, str]  # old ID -> new task ID
    extra: list[str]  # task IDs made from sections that are not task tables
    unmatched: list[tuple[str, str]]
    skipped: list[tuple[str, int]]
    cycles: list[tuple[str, str]]  # (ID, need left out because it made a cycle)
    notes: list[str] = field(default_factory=list)  # what was shortened, replaced or left only in the archive
    left: list[accounting.Found] = field(default_factory=list)  # rows and list items placed nowhere in the new layout
    rows: dict[int, str] = field(default_factory=dict)  # line of a task row on the old page -> its task ID
    entries: list = field(default_factory=list)  # (_Entry, task ID) of each row made from another section
    items: list[Item] = field(default_factory=list)  # the task rows of the old page that become tasks
    listed: list[str] = field(default_factory=list)  # task IDs made from box lists
    boxes: list[str] = field(default_factory=list)  # their states, counted from the page again
    leftovers: list[tuple[int, str, str]] = field(default_factory=list)  # `--fix`: (line, name, why) no rule covers
    unresolved: list[tuple[int, str, str]] = field(default_factory=list)  # needs that refuse the write
    # (heading, items, their lines, lines of plain text) of each section left in the archive by `--section`
    archived: list[tuple[str, int, list[int], list[int]]] = field(default_factory=list)
    written: list[pi.Task] = field(default_factory=list)  # every task made from the old page, as its table says it
    said: dict[int, str] = field(default_factory=dict)  # line -> the kind the plan map gives it over the page's
    merged: int = 0  # rows the plan map folds into another task
    by_map: bool = False
    was: dict[str, tuple[pi.State, str]] = field(default_factory=dict)  # task ID -> (state, proof) before an override


@dataclass
class _Entry:
    """One row or list item of a waiting, carry-over, deferred or steps section."""

    section: str
    cells: dict[str, str]  # empty for a list item
    text: str
    raw: list[str]
    checked: bool = False
    lines: list[int] = field(default_factory=list)  # 1-based lines of the old page that the task holds
    heading: str = ""  # of a box list
    role: str = ""  # of a box list: what `--section` gave its heading
    later: bool = False  # parked, deferred or out of scope
    check_live: bool = False  # `unproven` or `merged`
    user: bool = False  # `kind: user`


@dataclass
class _Doc:
    id: str
    path: str
    title: str
    source: str | None  # the file as it is; None for a new one
    name: str = ""
    requirement: str = ""
    needs: list[str] = field(default_factory=list)
    old: list[pi.Task] = field(default_factory=list)  # rows the file already has
    new: list[tuple[pi.Task, list[str]]] = field(default_factory=list)  # (task, extra lines under its heading)
    done: bool = False  # made of finished rows: it takes no open task
    objective: str = ""
    touches: str = ""

    def tasks(self) -> list[pi.Task]:
        return self.old + [t for t, _ in self.new]


# ---------------------------------------------------------------- safety

def _check_target(root: Path, rel: str) -> None:
    """Refuse a path that leaves the tree or goes through a link."""
    parts = Path(rel).parts
    if Path(rel).is_absolute() or ".." in parts:
        raise progress_write.Refused(f"not a path of the repo: {rel}")
    step = root
    for part in parts:
        step = step / part
        if step.is_symlink():
            raise progress_write.Refused(f"{rel} is or goes through a symlink; nothing written")
    if step.exists() and not step.is_file():
        raise progress_write.Refused(f"{rel} is not a plain file; nothing written")


def _existing(root: Path, rel: str) -> bytes | None:
    _check_target(root, rel)
    path = root / rel
    return path.read_bytes() if path.is_file() else None


def _decode(data: bytes, rel: str) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise progress_write.Refused(f"{rel} is not UTF-8; nothing written") from exc


# ---------------------------------------------------------------- the old page

def _sections(text: str) -> tuple[list[str], list[tuple[str, int, int]]]:
    """(lines split on \\n, [(H2 title, first line index, end index)]); headings in fences do not count."""
    lines = text.split("\n")
    heads = [(line[3:].strip() if line.startswith("## ") else "", n - 1)
             for n, line, fenced in pi._lines(text) if not fenced and line.startswith(("# ", "## "))]
    ends = [at for _title, at in heads[1:]] + [len(lines)]
    return lines, [(title, at, end) for (title, at), end in zip(heads, ends) if title]


def _spans(text: str) -> list[tuple[str, int, int, bool]]:
    """[(title, first line index, end index, its own `###`)]: the `_sections`, cut at each `###` heading. A `###`
    waiting or steps heading is a section of its own; any other goes on with the `##` section it is in."""
    heads = [(len(line) - len(line.lstrip("#")), line.lstrip("#").strip(), n - 1)
             for n, line, fenced in pi._lines(text) if not fenced and line.startswith(("# ", "## ", "### "))]
    ends = [at for _level, _title, at in heads[1:]] + [len(text.split("\n"))]
    out: list[tuple[str, int, int, bool]] = []
    parent = ""
    for (level, title, at), end in zip(heads, ends):
        if level < 3:
            parent = title if level == 2 else ""
        own = level == 3 and title.lower().startswith(_WAITING)
        if name := title if own else parent:
            out.append((name, at, end, own))
    return out


def _preamble(text: str, listed: set[int] = frozenset()) -> tuple[str, set[int]]:
    """(the title and the goal, their line numbers): the `# ` heading, the goal lines above the first `## ` heading, and
    a `## Goal` section. Every other line of the old header, its counts and completion lines included, would be stale on
    the new page and stays in the archive; the header block is generated."""
    lines, sections = _sections(text)
    first = sections[0][1] if sections else len(lines)
    keep, goal = [], False
    for i in range(first):
        line = lines[i].rstrip("\r")
        goal = bool(_GOAL.match(line)) or goal and bool(line.strip()) and not line.startswith((_MARKER, "- ", "**", "#"))
        if goal or line.startswith("# "):
            keep.append(i)
    for title, start, end in sections:
        if title.lower() == "goal":
            keep += range(start, end)
    moved = {i for _title, start, end, own in _spans(text) if own for i in range(start, end)}
    out: list[str] = []
    held: set[int] = set()
    for i in dict.fromkeys(keep):
        line = lines[i].rstrip("\r")
        if i in moved or i + 1 in listed or _is_row(line) or line.startswith(_MARKER) or not line.strip():
            continue
        out += ["", line] if out else [line]
        held.add(i + 1)
    return "\n".join(out).strip() or "# Progress", held


def _brief(preamble: str) -> str:
    """The first `_HEADER_BYTES` of the header text, stopped before a fence so none is left open."""
    out: list[str] = []
    size = 0
    for line in preamble.split("\n"):
        size += len(line.encode("utf-8")) + 2
        if size > _HEADER_BYTES or line.lstrip().startswith(("```", "~~~")):
            break
        out.append(line)
    kept = "\n".join(out).strip() or "# Progress"
    return f"{kept}\n\nThe rest of the old page's header is in `{ARCHIVE}`."


def _fit(preamble: str, facts: list[str], rows: list[list[str]], newline: str) -> tuple[str, list[str]]:
    """(the index page within its size limit, notes on what was shortened); Refused when it cannot fit. The header text
    gives way first, then the link titles; no row is ever left out."""
    notes: list[str] = []
    for width in (_TITLE, 24):
        for head in (preamble, _brief(preamble)):
            table = [_row([ident, f"[{_cut(title, width)}]({target})", *cells])
                     for ident, title, target, *cells in rows]
            page = newline.join([*head.split("\n"), *facts, *table]) + newline
            if len(page.encode("utf-8")) <= MAX_INDEX_BYTES:
                if head != preamble:
                    notes.append(f"the header text is shortened to fit the index; it is whole in {ARCHIVE}")
                if width != _TITLE:
                    notes.append(f"plan titles in the index are shortened to {width} characters")
                return page, notes
    raise progress_write.Refused(f"{len(rows)} unfinished plans do not fit an index of {MAX_INDEX_BYTES} bytes; finish "
                                 "or drop work on the old page, then split again; nothing written")


def _rulings(text: str) -> str:
    lines, sections = _sections(text)
    return "".join("\n".join(lines[a:b]) + ("\n" if b < len(lines) else "")
                   for title, a, b in sections if title.lower().startswith("operator rulings"))


def _entries(text: str, taken: set[int], unmatched: list[tuple[str, str]], loose: list[tuple[int, str]],
             archived: set[str], kept: dict[str, tuple[list[_Entry], set[int], list[int]]]) -> list[_Entry]:
    """The rows and list items of the sections that become tasks; `taken` are the lines already read as task rows.
    `loose` gets (line number, section) of every other line there outside tables and fences. A heading of `archived`
    gives none: `kept` gets its items, all its lines and its lines of plain text, by its title."""
    lines = text.split("\n")
    fenced = {n - 1 for n, _line, inside in pi._lines(text) if inside}
    out: list[_Entry] = []
    for title, start, end, _own in _spans(text):
        section = next((s for s in _SECTIONS if title.lower().startswith(s)), None)
        if not section:
            continue
        found, i, current, prose = [], start + 1, None, False
        before = len(loose)
        loose.append((start + 1, section))  # the heading
        while i < end:
            line = lines[i].rstrip("\r")
            bullet = None if i in fenced else _BULLET.fullmatch(line)
            if i not in fenced and _is_row(line) and i + 1 < end and _is_sep(lines[i + 1].rstrip("\r")):
                header, current, i = [c.lower() for c in _cells(line)], None, i + 2
                while i < end and _is_row(lines[i].rstrip("\r")):
                    values = [_unescape(c) for c in _cells(lines[i].rstrip("\r"))]
                    said = [v for v in values if not _NOTHING.fullmatch(v)]  # the first cell may be only a mark
                    if i + 1 not in taken and said:
                        cells = {name: values[k] if k < len(values) else "" for k, name in enumerate(header)}
                        found.append(_Entry(section, cells, said[0], [lines[i].rstrip("\r")], lines=[i + 1]))
                    i += 1
                continue
            # an open box under a ticked item is work of its own, never part of a done task
            sub = _OPEN_SUB.fullmatch(line) if current and current.checked and i not in fenced else None
            if bullet or sub:
                text_of, mark = (bullet[2], bullet[1]) if bullet else (sub[1], " ")
                current = _Entry(section, {}, text_of.strip(), [line], (mark or "") in ("x", "X"), [i + 1])
                found.append(current)
            elif current and (i in fenced or line[:1] in (" ", "\t") or not line.strip()):
                current.raw.append(line)
                current.lines.append(i + 1)
            else:
                if i not in fenced:
                    loose.append((i + 1, section))
                if line.strip() and not line.startswith("#"):
                    current = None
                    prose = prose or not (_NOTHING.fullmatch(line) or line.startswith(("*", "_", _MARKER)))
            i += 1
        loose += [(n, section) for e in found if _NOTHING.fullmatch(e.text) for n in e.lines if n - 1 not in fenced]
        found = [e for e in found if not _NOTHING.fullmatch(e.text)]
        if lists.title_key(title) in archived:
            items, held, text_lines = kept.setdefault(title, ([], set(), []))
            text_lines += [n for n, _section in loose[before:]
                           if not (_NOTHING.fullmatch(said := lines[n - 1].strip()) or said.startswith(("#", _MARKER)))]
            del loose[before:]
            items += found
            held.update(range(start + 1, end + 1))
            continue
        for e in found:
            state = e.cells.get("state") or e.cells.get("status", "")
            said = [e.text, *(e.cells.get(name, "") for name in ("task", "idea", "item", "open task"))]
            e.later = section == "deferred" or says_later(state) or any(says_later(text=s) for s in said)
            e.check_live = says_check_live(state)
            e.user = says_user_kind(e.cells, e.raw)
        out += found
        note = (title, "text that is not a table or a list: kept only in the archive")
        if prose and note not in unmatched:  # a section cut at its `###` headings is named once
            unmatched.append(note)
    return out


def _pick(entry: _Entry, *names: str) -> str:
    return next((v for n in names if not _NOTHING.fullmatch(v := entry.cells.get(n, "").strip(" "))), "")


def _short(title: str, width: int = 80) -> str:
    title = " ".join(title.replace("](", "] (").split()) or "Tasks"
    return title if len(title) <= width else title[:width - 3].rstrip() + "..."


def _cut(title: str, width: int = pi.MAX_NAME) -> str:
    """A plan name: no list number or emphasis, at most `width` characters, cut between words."""
    title = " ".join(_NUMBERED.sub("", title).replace("**", "").replace("](", "] (").split()) or "Tasks"
    if len(title) <= width:
        return title
    head = title[:width + 1]
    cut = head.rsplit(" ", 1)[0] if " " in head else title[:width]
    if cut.count("(") > cut.count(")"):
        cut = cut[:cut.rindex("(")]
    return cut.rstrip(" ,;:.-(&+") or title[:width]


def _picks(text: str) -> dict[str, str]:
    """{bold item name: its pick} of the `User-only steps` list."""
    out: dict[str, str] = {}
    level, name, said = 0, "", []

    def close() -> None:
        found = " ".join(said).partition("Pick:")
        if name and found[1] and found[2].strip():
            out.setdefault(name, found[2].strip())

    for _n, line, fenced in pi._lines(text):
        if not fenced and line.startswith("#"):
            depth, title = len(line) - len(line.lstrip("#")), line.lstrip("#").strip().lower()
            close()
            name, said = "", []
            if title.startswith(_PICKS):
                level = depth
            elif depth <= level:
                level = 0
            continue
        if not level or fenced:
            continue
        if found := _NAMED_ITEM.fullmatch(line):
            close()
            name, said = _name_key(found[1]), [found[2].strip()]
        elif line[:1] in (" ", "\t"):
            said.append(line.strip())
    close()
    return out


def _deferred_sentences(text: str) -> list[str]:
    """The sentences of the `User-only steps` prose that say work was deferred by a pick."""
    out, level = [], 0
    for _n, line, fenced in pi._lines(text):
        if not fenced and line.startswith("#"):
            depth, title = len(line) - len(line.lstrip("#")), line.lstrip("#").strip().lower()
            level = depth if title.startswith(_PICKS) else 0 if depth <= level else level
        elif level and not fenced and line[:1] not in (" ", "\t") and not _NAMED_ITEM.fullmatch(line):
            out += [said for said in _SENTENCE.split(line.strip()) if _BY_PICK.search(said)]
    return out


def _title_key(title: str) -> str:
    """A task's name: its bold lead, else its whole title without the Later mark."""
    bold = _LEAD_BOLD.match(title)
    return _name_key(bold[1] if bold else re.sub(r"\s*\(later\)\s*$", "", title, flags=re.I))


def _set_state(task: pi.Task, extra: list[str], state: pi.State, note: str, today: str,
               was: dict[str, tuple[pi.State, str]]) -> None:
    was.setdefault(task.id, (task.state, task.proof))
    extra[:] = [line for line in extra if not line.startswith(progress_tick.WAITING)]
    while extra and not extra[0]:
        del extra[0]
    title = re.sub(r"\s*\(later\)\s*$", "", task.title, flags=re.I)
    task.title = marked(title, later=state == "later")
    task.proof = note if state == "done" else ""
    if state == "yours":
        extra[:0] = [_waiting_line(_LEAD_BOLD.match(title)[1] if _LEAD_BOLD.match(title) else title, _NO_PICK), ""]
        task.state = pi.State("waiting", "you")
    else:
        task.state = pi.State("open" if state == "build" else state, today if state == "done" else "")
    while extra and not extra[-1]:
        del extra[-1]
    extra.append(f"- {note}")


def _override(docs: list[_Doc], text: str, states: list[tuple[str, str, str]], today: str) -> dict:
    """Give the tasks a pick deferred, then those `--states` names, their state; {task ID: what it had}."""
    was: dict[str, tuple[pi.State, str]] = {}
    made = [(task, extra) for doc in docs for task, extra in doc.new]
    for said in _deferred_sentences(text):
        for task, extra in made:
            if task.state.kind == "waiting" and re.search(rf"(?<!\w){re.escape(_title_key(task.title))}(?!\w)",
                                                          said.casefold()):
                _set_state(task, extra, "later", f"Old page, User-only steps: {said}", today, was)
    named: dict[str, list] = {}
    for task, extra in made:
        named.setdefault(_title_key(task.title), []).append((task, extra))
    bad = [title for title, *_rest in states if len(named.get(_name_key(title), ())) != 1]
    if bad:
        raise progress_write.Refused(f"--states: not the title of one task: {', '.join(map(repr, bad))}; "
                                     "nothing written")
    for title, state, evidence in states:
        task, extra = named[_name_key(title)][0]
        _set_state(task, extra, state, evidence, today, was)
    return was


def _quoted(doc: _Doc, items: dict[int, Item]) -> str:
    """The user's dated words that the rows and notes of the plan's tasks hold, as quote lines."""
    said: dict[str, str] = {}
    for task, extra in doc.new:
        item = items.get(task.line)
        for text in (*(item.cells.values() if item else ()), *extra):
            for day, words in _SAID.findall(text):
                said.setdefault(words, day)
    return "\n".join(f'> "{words}" (user, {day})\n>' for words, day in said.items()).removesuffix("\n>")


def _headed(rel: str, text: str, today: str) -> str:
    """An old plan file with the header lines `progress check` asks for added; unchanged without front matter."""
    said = text.replace("\r\n", "\n")
    if not (found := re.match(r"(\ufeff?---\n(?:.*?\n)??)---\n", said, re.S)):
        return text
    meta = pi._front_matter(said.removeprefix("\ufeff"))
    day = _FILE_DATE.match(posixpath.basename(rel))
    want = {"type": "plan", "date": day[0] if day else today, "item": "none (historical plan)", "status": "draft"}
    added = "".join(f"{k}: {v}\n" for k, v in want.items() if not meta.get(k, "").strip())
    if not added:
        return text
    kept = "".join(line for line in found[1].splitlines(keepends=True)
                   if not ((m := pi._META.match(line.rstrip("\n"))) and m[1] in want and not m[2].strip()))
    out = f"{kept}{added}---\n{said[found.end():]}"
    return out.replace("\n", "\r\n") if "\r\n" in text else out


def _name_key(name: str) -> str:
    return " ".join(name.split()).strip(" `*.:").casefold()


def _waiting_line(name: str, pick: str) -> str:
    plain = name.strip(" `*.:")
    short = plain and len(plain) <= pi.MAX_NAME
    question = (plain if plain.endswith("?") else f"{plain}?") if short else _QUESTION
    return f"{progress_tick.WAITING} {question} Pick: {pick}"


def _entry_task(entry: _Entry, today: str) -> tuple[str, str, pi.State, str, list[str]]:
    """(title, check, state, proof, lines under the task's heading)."""
    body = ["", f"From `{entry.section}` on the old page:", "",
            *([f"- {k}: {v}" for k, v in entry.cells.items()] if entry.cells else entry.raw)]
    pick = ""
    if entry.section == _COMPARE:
        body[1] = (f"From `{entry.heading}` on the old page, kept in `{ARCHIVE}` only. Add what no plan holds with "
                   "`orchkit progress add`:")
        title = entry.text
        done_when, state = "each item is in a plan, or repeats one", pi.State("open")
    elif entry.section == _LIST:
        body[1] = f"From the list under `{entry.heading or 'the top'}` on the old page:"
        title = entry.text
        done_when = "done as written"
        state = pi.State("waiting", "you") if entry.role == "waiting" else pi.State("open")
    elif entry.section == "waiting on you":
        question = _pick(entry, "question") or entry.text
        pick = _pick(entry, "pick", "recommendation")
        question, found, inline = question.partition("Pick:")
        title = question.strip()
        pick = pick or (inline.strip() if found else "")
        done_when, state = "you have answered", pi.State("waiting", "you")
    elif entry.section == "steps only you can do":
        title = _pick(entry, "step", "action", "what") or entry.text
        pick = _pick(entry, "pick")
        done_when, state = "you have done the step", pi.State("waiting", "you")
    else:
        names = ("open task", "task", "item") if entry.section == "carry-over" else ("idea", "item", "task")
        title = _pick(entry, *names) or entry.text
        why = _pick(entry, "why it is open", "why", "reason")
        kind = "carried over" if entry.section == "carry-over" else "deferred"
        done_when, state = f"done as written ({kind}{': ' + why if why else ''})", pi.State("open")
    if state.kind == "open" and entry.user:
        state = pi.State("waiting", "you")
    if state.kind == "open" and entry.later:
        state = pi.State("later")
    name = marked(title, entry.check_live and not entry.checked, entry.later)
    # what the table holds is not said again
    if entry.cells:
        body[3:] = [line for line, value in zip(body[3:], entry.cells.values())
                    if value and value not in name and value not in done_when]
    elif entry.section != _COMPARE and source_check._ITEM.sub("", entry.raw[0]).strip() in name:
        body[3:] = entry.raw[1:]
    if entry.section != _COMPARE and not any(line.strip() for line in body[3:]):
        body = body[:2]
    if state.kind == "waiting":
        bold = re.match(r"\*\*(.+?)\*\*", title)
        pick = pick or _NO_PICK
        body = ["", _waiting_line(bold[1] if bold else title, pick), *body]
    if entry.checked:
        return name, done_when, pi.State("done", today), grouping.MARK, body
    return name, done_when, state, "", body


def _picked(task: tuple, picks: dict[str, str]) -> tuple:
    """The entry's task with the pick the `User-only steps` list has for it."""
    title, *_rest, body = task
    bold = re.match(r"\*\*(.+?)\*\*", title)
    found = picks.get(_name_key(bold[1] if bold else title))
    if found:
        body[:] = [line.replace(f"Pick: {_NO_PICK}", f"Pick: {found}") for line in body]
    return task


def _named(entry: _Entry, docs: list[_Doc], ids: dict[str, str]) -> _Doc | None:
    """The one plan the row names, by ID, old ID, name, title or link; never a guess."""
    for column in ("target plan", "suggested for", "plan", "from plan", "source plan"):
        cell = entry.cells.get(column, "").strip(" `*.")
        if cell in ("", "-"):
            continue
        links = {posixpath.basename(p) for p in _MD_LINK.findall(cell)}
        word = cell.casefold()
        owner = ids.get(cell, "").partition(".")[0]
        hits = [d for d in docs if posixpath.basename(d.path) in links or d.id == owner
                or word in {d.id.casefold(), d.name.casefold(), d.title.casefold(),
                            posixpath.basename(d.path).casefold(), posixpath.basename(d.path)[:-3].casefold()}]
        if len(hits) == 1:
            return hits[0]
    return None


# ---------------------------------------------------------------- needs

def _break_cycles(graph: dict[str, list[str]]) -> list[tuple[str, str]]:
    """Cut, in place, every edge that closes a cycle. Later nodes are walked first, so a later one keeps its need."""
    cut: list[tuple[str, str]] = []
    state: dict[str, int] = {}
    for start in reversed(list(graph)):
        if start in state:
            continue
        state[start] = 1
        stack = [(start, iter(list(graph[start])))]  # a stack of its own: a chain may be thousands long
        while stack:
            node, needs = stack[-1]
            for need in needs:
                if need not in graph:
                    continue
                if state.get(need) == 1:
                    graph[node].remove(need)
                    cut.append((node, need))
                elif need not in state:
                    state[need] = 1
                    stack.append((need, iter(list(graph[need]))))
                    break
            else:
                state[node] = 2
                stack.pop()
    return cut


# ---------------------------------------------------------------- plan files

def _row(cells: list[str]) -> str:
    return "|" + "".join(pi._pad(pi._escape(c)) + "|" for c in cells)


def _says(state: pi.State, needs: list[str]) -> str:
    """The State cell of the current layout: an open task that needs others is blocked on all of them."""
    if state.kind == "open" and needs:
        state = pi.State("waiting", ", ".join(needs))
    return pi.format_state(pi.State(state.kind, state.arg, state.why, new=True))


def _task_cells(t: pi.Task, new: bool) -> list[str]:
    if new:
        return [t.id, pi.short_name(t.title), t.done_when, _says(t.state, t.needs), t.proof]
    state = pi.State("open") if t.state.kind in ("land", "later") else t.state  # the earlier layout has neither word
    return [t.id, t.title, t.done_when, ", ".join(t.needs) or "-", pi.format_state(state), t.proof]


def _stub(t: pi.Task, extra: list[str], new: bool) -> list[str]:
    """The task's section. A current-layout one is headed by the ID and holds the title its cell cuts, under the
    waiting line, which stays first."""
    body = list(extra[1:] if extra[:1] == [""] else extra)
    if new and (full := pi.said_in_full(t.title)):
        at = 1 if body and body[0].startswith(progress_tick.WAITING) else 0
        rest = body[at:]
        while rest and not rest[0]:
            del rest[0]
        body = [*body[:at], *([""] if at else []), *full, *rest]
    heading = f"### {t.id}" if new else f"### Task {t.id.partition('.')[2]}"
    return [heading, "", *body, *([""] if body and body[-1] else [])]


def _status(tasks: list[pi.Task]) -> str:
    if not tasks or any(t.state.kind not in FINISHED for t in tasks):
        return "open"
    return "dropped" if all(t.state.kind == "dropped" for t in tasks) else "done"


def _table(doc: _Doc) -> list[str]:
    return ["| " + " | ".join(pi.NEW_TASK_HEADER) + " |", "|---" * len(pi.NEW_TASK_HEADER) + "|",
            *(_row(_task_cells(t, True)) for t, _ in doc.new)]


def _render(doc: _Doc, today: str) -> str:
    """The plan file with the new tasks in it; a file that gets none is returned as it is."""
    if not doc.new:
        return doc.source or ""
    found = pi._find_table(doc.source, pi.TASK_HEADER) if doc.source else None
    new = found is None or found.header == pi.NEW_TASK_HEADER
    stubs = [line for t, extra in doc.new for line in _stub(t, extra, new)]
    header = {"type": "plan", "date": today, "item": doc.id, "status": _status(doc.tasks())}
    if doc.source is None:
        said = [f"## {pi.OBJECTIVE_SECTION}", "", doc.objective, ""] if doc.objective else []
        lines = ["---", *(f"{k}: {v}" for k, v in header.items()), "---", f"# {doc.title}", "",
                 *said, "## Requirement", "", doc.requirement, "", "## Tasks", "", *_table(doc), "",
                 f"## {pi.NOTES_SECTION}", "", *stubs]
        return "\n".join(lines).rstrip("\n") + "\n"
    newline = "\r\n" if "\r\n" in doc.source else "\n"
    lines = doc.source.replace("\r\n", "\n").split("\n")
    meta = pi._front_matter("\n".join(lines))
    if meta or (lines[0] == "---" and "---" in lines[1:]):
        end = lines.index("---", 1)
        for key, value in header.items():
            at = next((i for i in range(1, end) if lines[i].startswith(f"{key}:")), None)
            if at is None:
                lines.insert(end, f"{key}: {value}")
                end += 1
            elif key == "item":
                lines[at] = f"item: {value}"
        top = end + 1
    else:
        lines[:0] = ["---", *(f"{k}: {v}" for k, v in header.items()), "---"]
        top = 6
    text = "\n".join(lines)
    if table := pi._find_table(text, pi.TASK_HEADER):
        for t, _ in doc.new:
            text = pi.append_row(text, table.header, _task_cells(t, table.header == pi.NEW_TASK_HEADER))
    else:
        at = next((n for n, line, fenced in pi._lines(text) if not fenced and line.strip() == "## Tasks"), None)
        block = ["", *_table(doc), ""]
        if at is None:
            at = next((n - 1 for n, line, fenced in pi._lines(text)
                       if not fenced and n > top and line.startswith("## ")), len(lines))
            block = ["## Tasks", *block]
        lines[at:at] = block
        text = "\n".join(lines)
    if not any(not fenced and line.strip() == f"## {pi.NOTES_SECTION}" for _n, line, fenced in pi._lines(text)):
        stubs = [f"## {pi.NOTES_SECTION}", "", *stubs]
    text = text.rstrip("\n") + "\n\n" + "\n".join(stubs).rstrip("\n") + "\n"
    if doc.objective and not pi._section_body(text, pi.OBJECTIVE_SECTION).strip():
        lines = text.split("\n")
        at = next((n - 1 for n, line, fenced in pi._lines(text) if not fenced and n > top and line.startswith("## ")),
                  len(lines))
        lines[at:at] = [f"## {pi.OBJECTIVE_SECTION}", "", doc.objective, ""]
        text = "\n".join(lines)
    return text.replace("\n", newline)


def _plan_files(root: Path, plan_dir: str, unmatched: list[tuple[str, str]]) -> dict[str, str]:
    folder = root / plan_dir
    _check_target(root, posixpath.join(plan_dir, SMALL_FILE))
    out = {}
    for path in sorted(folder.glob("*.md")):
        rel = path.relative_to(root).as_posix()
        if path.is_symlink() or not path.is_file():
            unmatched.append((rel, "not a plain file: left alone"))
            continue
        try:
            out[rel] = path.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            unmatched.append((rel, "not UTF-8: left alone"))
    return out


def _linkable(files: dict[str, str], done_page: str) -> dict[str, str]:
    """What `group` sees: a file that must not take a table keeps its ID under a key no row can link."""
    seen: dict[str, str] = {}
    out = {}
    for rel, text in files.items():
        meta = pi._front_matter(text.replace("\r\n", "\n"))
        item = meta.get("item", "").strip()
        table = next((t for t in pi._tables(text) if t.section == pi.TASKS_SECTION), None)
        head = f"---\nitem: {item}\n---\n"
        if (posixpath.basename(rel) == SMALL_FILE or meta.get("status", "").strip() in FINISHED
                or (table and table.header != pi.TASK_HEADER) or (item and item in seen)):
            out["\0" + rel] = head if _PLAN_ID.fullmatch(item) else ""
        elif item and not _PLAN_ID.fullmatch(item):
            out[rel] = "\n".join(line for line in text.split("\n") if not line.startswith("item:"))
        else:
            out[rel] = text
        if item:
            seen[item] = rel
    finished = [int(m[1]) for _n, line, fenced in pi._lines(done_page)
                if not fenced and (m := re.match(r"\s*\|\s*R(\d+)", line))]
    if finished:
        out["\0done"] = f"---\nitem: R{max(finished)}\n---\n"
    return out


def _standard(rel: str, text: str, unmatched: list[tuple[str, str]]) -> _Doc | None:
    """A plan file already in the standard form."""
    meta = pi._front_matter(text.replace("\r\n", "\n"))
    item = meta.get("item", "").strip()
    if not (_PLAN_ID.fullmatch(item) or (item == SMALL_ID and posixpath.basename(rel) == SMALL_FILE)):
        return None
    try:
        tasks = pi.read_plan(text).tasks
    except PageError as exc:
        unmatched.append((rel, f"table not readable, left alone: {exc}"))
        return None
    if not tasks:
        return None
    heading = next((line[2:].strip() for _n, line, fenced in pi._lines(text)
                    if not fenced and line.startswith("# ")), posixpath.basename(rel)[:-3])
    return _Doc(item, rel, _cut(heading.removesuffix("Implementation Plan")), text, old=tasks)


# ---------------------------------------------------------------- build

def _new_path(plan_dir: str, today: str, title: str, used: set[str]) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60].strip("-") or "plan"
    rel, n = posixpath.join(plan_dir, f"{today}-{slug}.md"), 1
    while rel in used:
        n += 1
        rel = posixpath.join(plan_dir, f"{today}-{slug}-{n}.md")
    used.add(rel)
    return rel


def _objective(group: str) -> str:
    of = f"`{_cut(group, _TITLE * 2)}`" if group else "the list"
    return f"Finish the open work of {of} on the old page."


def _rename(docs: list[_Doc], names: dict) -> None:
    """Each doc a `--names` line names, by plan ID or old section, takes its name and objective; Refused for a line that
    names nothing."""
    def plain(said: str) -> str:
        return _NUMBERED.sub("", said).strip().casefold()

    used: set[str] = set()
    for doc in docs:
        for key, said in names.items():
            if key == doc.id or doc.name and plain(key) == plain(doc.name):
                used.add(key)
                doc.title, doc.objective = said.name, said.objective or doc.objective
                doc.touches = said.touches or doc.touches
    if unused := [key for key in names if key not in used]:
        raise progress_write.Refused(f"--names: no section or plan {', '.join(map(repr, unused))}; nothing written")


def _needs_of_map(docs: list[_Doc], mapped: plan_map.PlanMap, unmatched: list[tuple[str, str]]) -> None:
    """Each plan needs what the map's names say. A task cannot wait for one of a plan that needs its own: that would
    hold both for ever, so the need is left out and said."""
    for doc in docs:
        said = mapped.names.get(doc.id)
        doc.needs = [n for n in said.needs if n] if said else []
        if doc.name == grouping.DEFERRED_GROUP:
            doc.objective = "Hold the work put off until after the main objectives."
    needs = {d.id: d.needs for d in docs}

    def behind(start: str) -> set[str]:
        seen: set[str] = set()
        queue = [start]
        while queue:
            for n in needs.get(queue.pop(), []):
                if n not in seen:
                    seen.add(n)
                    queue.append(n)
        return seen

    for doc in docs:
        for task, extra in doc.new:
            for need in list(task.needs):
                other = need.partition(".")[0]
                if other != doc.id and doc.id in behind(other):
                    task.needs.remove(need)
                    unmatched.append((task.id, f"need {need} left out: the map has {other} need {doc.id}"))


def _add_entries(entries: list[_Entry], docs: list[_Doc], ids: dict[str, str], files: dict[str, str],
                 context: tuple, unmatched: list[tuple[str, str]], picks: dict[str, str],
                 by_map: bool = False) -> list[str]:
    """Each entry becomes a task of the plan it names, else of S, else (S full) of a new plan."""
    plan_dir, today, used_paths, done_ids, taken = context
    small_rel = posixpath.join(plan_dir, SMALL_FILE)
    spill: list[_Doc] = []
    number = max((int(m[1]) for i in taken if (m := re.match(r"R(\d+)", i))), default=0)
    made = []

    def small() -> _Doc:
        doc = next((d for d in docs if d.path == small_rel), None)
        if doc is None:
            if small_rel in files:
                if pi._find_table(files[small_rel], pi.TASK_HEADER) is None:
                    raise progress_write.Refused(f"{small_rel} has no task table; nothing written")
            doc = _Doc(SMALL_ID, small_rel, "Small changes", files.get(small_rel), "",
                       "Requests of one or two small tasks.", objective="Do the small requests.")
            docs.append(doc)
        return doc

    def fits(doc: _Doc, task: pi.Task, extra: list[str]) -> bool:
        if doc.done or doc.name == grouping.DEFERRED_GROUP:  # one bundle each, never a second file
            return True
        if len(doc.tasks()) >= grouping.MAX_TASKS:
            return False
        trial = _Doc(doc.id, doc.path, doc.title, doc.source, doc.name, doc.requirement, [], doc.old,
                     [*doc.new, (task, extra)], objective=doc.objective)
        return len(_render(trial, today).encode("utf-8")) <= grouping.MAX_BYTES + 4096

    def put(doc: _Doc, title: str, done_when: str, state: pi.State, proof: str, extra: list[str]) -> bool:
        numbers = [int(t.id.partition(".")[2]) for t in doc.tasks()]
        numbers += [int(i.partition(".")[2]) for i in done_ids if i.startswith(f"{doc.id}.")]
        numbers += grouping.task_numbers(doc.source or "")
        task = pi.Task(f"{doc.id}.{max(numbers, default=0) + 1}", title, done_when, [], state, proof, 0)
        if not fits(doc, task, extra):
            return False
        doc.new.append((task, extra))
        made.append(task.id)
        return True

    def new_plan(title: str, group: str, done: bool = False) -> _Doc:
        nonlocal number
        number += 1
        doc = _Doc(f"R{number}", _new_path(plan_dir, today, title, used_paths), title, None, group, _NO_REQUEST,
                   done=done, objective=_objective(group))
        docs.append(doc)
        return doc

    grouped: dict[str, _Doc] = {}  # heading of a box list -> the plan that takes its items
    for entry in entries:
        task = _picked(_entry_task(entry, today), picks)
        if entry.checked:  # no proof to land it with: a plan of finished rows takes it
            finished = next((d for d in reversed(docs) if d.done), None)
            if finished and put(finished, *task):
                continue
            if not put(new_plan(grouping.DONE_GROUP, grouping.DONE_GROUP, True), *task):
                raise progress_write.Refused(f"line {entry.lines[0]}: the list item is too large for a plan file; "
                                             "nothing written")
            continue
        if entry.section == _LIST:
            if entry.heading in grouped and put(grouped[entry.heading], *task):
                continue
            grouped[entry.heading] = new_plan(_cut(entry.heading or "Progress list"), entry.heading)
            if not put(grouped[entry.heading], *task):
                raise progress_write.Refused(f"line {entry.lines[0]}: the list item is too large for a plan file; "
                                             "nothing written")
            continue
        if by_map and entry.later:  # deferred work goes with the rest of it
            deferred = [d for d in docs if d.name == grouping.DEFERRED_GROUP]
            if not (deferred and put(deferred[-1], *task)):
                if not put(new_plan(grouping.DEFERRED_GROUP, grouping.DEFERRED_GROUP), *task):
                    raise progress_write.Refused(f"line {entry.lines[0]}: too large for a plan file; nothing written")
            continue
        named = _named(entry, [d for d in docs if not d.done], ids)
        if named and pi._front_matter((named.source or "").replace("\r\n", "\n")).get("status") not in FINISHED:
            if put(named, *task):
                continue
        if put(small(), *task) or (spill and put(spill[-1], *task)):
            continue
        spill.append(new_plan("Carried over", "Carried over"))
        if not put(spill[-1], *task):
            raise progress_write.Refused(f"an entry of `{entry.section}` is too large for a plan file; nothing written")
    return made


def _refuse(checked: list[tuple[int, str, str]]) -> None:
    """Refuse the split with every (line, name, why) that has a reason, so one edit of the page can answer them all."""
    if bad := sorted(c for c in checked if c[2]):
        raise progress_write.Refused(f"{len(bad)} lines to edit first; nothing written:"
                                     + "".join(f"\n  {text}" for text in source_check.by_reason(bad)))


def _settings(stage: Path, overview: str) -> bytes:
    try:
        progress_starter._settings(stage, overview)
    except (progress_starter._Skip, ValueError) as exc:
        raise progress_write.Refused(f"{progress_starter.SETTINGS}: {exc}; nothing written") from exc
    target = stage / progress_starter.SETTINGS
    data = json.loads(target.read_bytes().decode("utf-8"))
    deny = data["permissions"]["deny"]
    missing = [rule for rel in (overview, ARCHIVE) if (rule := f"Read(./{rel})") not in deny]
    if not missing:
        return target.read_bytes()
    deny += missing
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _roles(text: str, sections: list[tuple[str, str]]) -> tuple[dict[int, tuple[str, str]], set[str]]:
    """(line number -> (heading, role) from the `--section` values, the headings given the role `archive`); Refused for
    a title that is no heading of the page, a role other than `archive` for a section that is read as tasks without one,
    and `archive` for any other heading."""
    heads = {lists.title_key(title) for _n, _level, title in lists.headings(text)}
    given: dict[str, str] = {}
    archived: set[str] = set()
    for title, role in sections:
        key = lists.title_key(title)
        if key not in heads:
            raise progress_write.Refused(f"--section: no heading {title!r} on the page; nothing written")
        if role == _ARCHIVE_ROLE:
            if not key.startswith(_SECTIONS):
                raise progress_write.Refused(f"--section: `{title}`: `archive` is only for a waiting, carry-over, "
                                             "deferred or steps heading; nothing written")
            archived.add(key)
        elif key.startswith((*_SECTIONS, "operator rulings")):
            raise progress_write.Refused(f"--section: `{title}` is already read by its name, and takes no role but "
                                         "`archive`; nothing written")
        else:
            given[key] = role
    return lists.roles(text, given), archived


def _proven(root: Path, proof: str) -> bool:
    """Whether `done` and `land` accept the proof."""
    try:
        progress_tick._check_proof(root, proof)
    except pr._Stop:
        return False
    return True


def _left_in_ticked(text: str) -> list[str]:
    """A note, with its text, for each ticked box item that says work is left."""
    out = []
    for box in lists.items(text, set()):
        said = _BOX_MARK.sub("", " ".join(" ".join(box.raw).split()))
        if box.checked and _UNDONE.search(said):
            out.append(f"line {box.lines[0]}: ticked, and says work is left: {said}")
    return out


def _lost(text: str, held: set[int]) -> None:
    """Refuse the split when an unticked box line is in no task: it would be only in the archive."""
    if not (lost := [n for n, _box, ticked in lists.boxes(text) if not ticked and n not in held]):
        return
    heads = lists.headings(text)
    found: dict[str, list[str]] = {}
    for n in lost:
        title = next((title for at, _level, title in reversed(heads) if at < n), "(no heading)")
        found.setdefault(title, []).append(str(n))
    raise progress_write.Refused(
        f"{len(lost)} open box lines would be only in the archive; give their section a role (`--section "
        '"Title=open|waiting"`), make each a plain `- [ ]` item, or tick it; nothing written:'
        + "".join(f"\n  `{title}`: {len(at)} open box line{'s' * (len(at) > 1)} "
                  f"(line{'s' * (len(at) > 1)} {', '.join(at)})" for title, at in found.items()))


def build(root: Path, cfg: dict, today: str, fix: bool = False, sections: list[tuple[str, str]] = (),
          names: dict | None = None, plan_map_text: str | None = None,
          states: list[tuple[str, str, str]] = ()) -> Split:
    conf = cfg["progress"]
    page_rel, plan_dir, done_rel, overview_rel = (conf[k] for k in ("page", "plan_dir", "done_page", "overview"))
    outputs = [page_rel, done_rel, overview_rel, ARCHIVE, RULINGS, progress_starter.SETTINGS,
               posixpath.join(plan_dir, SMALL_FILE)]
    for rel, times in Counter(posixpath.normpath(o) for o in outputs).items():
        if times > 1:
            raise progress_write.Refused(f"{rel} is set for two outputs; change [progress] in the config; "
                                         "nothing written")
    old = _existing(root, page_rel)
    if old is None:
        raise progress_write.Refused(f"no {page_rel}")
    text = _decode(old, page_rel)
    if pi.layout(text) == "split":
        raise AlreadySplit(f"{page_rel} is already split")

    rulings = _rulings(text).encode("utf-8")
    for rel, data in ((ARCHIVE, old), (RULINGS, rulings)):
        there = _existing(root, rel)
        if data and there is not None and there != data:
            raise progress_write.Refused(f"{rel} already exists with other content; nothing written")
    if _existing(root, ARCHIVE) == old:  # the first file written, the last put back: the mark of a stopped run
        raise progress_write.Refused(f"{ARCHIVE} already holds this page, which is not split: an earlier run stopped "
                                     "part way. `git status` shows what it wrote; restore or remove all of it, then "
                                     "split again; nothing written")
    overview = _existing(root, overview_rel)
    if overview is not None and not overview.startswith(po.FIRST_LINE.encode("utf-8")):
        raise progress_write.Refused(f"{overview_rel} was not made by this tool; nothing written")
    done_old = _existing(root, done_rel)
    done_text = "" if done_old is None else _decode(done_old, done_rel)
    done_ids = {first for _n, line, fenced in pi._lines(done_text)
                if not fenced and _is_row(line) and (first := _unescape(_cells(line)[0]))}
    role_of, archived = _roles(text, list(sections))
    mapped = None if plan_map_text is None else plan_map.read_map(plan_map_text, names or {})

    unmatched: list[tuple[str, str]] = []
    items, packets, skipped = read(text, fix)
    files = _plan_files(root, plan_dir, unmatched)
    loose: list[tuple[int, str]] = []
    kept: dict[str, tuple[list[_Entry], set[int], list[int]]] = {}
    entries = _entries(text, {i.line for i in items}, unmatched, loose, archived, kept)
    set_aside = {n for _found, held, _text in kept.values() for n in held}  # every line of an archived section
    source = text.split("\n")
    rows_bad = [(i.line, i.id, why) for i in items if (why := source_check.row_refusal(source, i.line, fix))]
    checked = [(e, source_check.entry_refusal(source, e.lines, e.section in _WAITING, fix)) for e in entries]
    entries_bad = [(n, e.section, why) for e, (n, why) in checked if why]
    refusals = (rows_bad + entries_bad
                + [(n, section, why) for n, section in loose
                   if (why := source_check.loose_refusal(source, n, fix))]
                + [r for r in source_check.table_refusals(text, fix) if r[0] not in set_aside])
    leftovers: list[tuple[int, str, str]] = []
    unread: set[int] = set()  # every line a leftover holds
    if fix:
        leftovers = sorted(set(refusals))
        unread = {n for n, _name, _why in leftovers} | {n for e, (_n, why) in checked if why for n in e.lines}
        items = [i for i in items if i.line not in {n for n, _name, _why in rows_bad}]
        entries = [e for e, (_n, why) in checked if not why]
    else:
        _refuse(refusals)
    # a ticked item of work that waits or was deferred has no proof to be written done with: it stays in the archive
    entries = [e for e in entries if not (e.checked and e.section in (*_WAITING, "deferred"))]
    spans = {i for title, start, end, _own in _spans(text) if title.lower().startswith(_SECTIONS)
             for i in range(start, end)}
    spans |= {i for title, start, end in _sections(text)[1] if title.lower().startswith("operator rulings")
              for i in range(start, end)}
    listing = [box for box in lists.items(text, spans) if not box.checked and box.lines[0] in role_of]
    listed_lines = {n for box in listing for n in box.lines}
    entries += [_Entry(_LIST, {}, box.text, box.raw, False, box.lines, box.heading, role_of[box.lines[0]][1],
                       says_later("", box.text, box.heading), False, says_user_kind({}, box.raw)) for box in listing]
    for title, (found, _held, text_lines) in kept.items():
        listed_here = sorted([(e.lines[0], _BOX_MARK.sub("", e.text)) for e in found]
                             + [(n, source[n - 1].strip()) for n in text_lines])
        if listed_here:
            what = f"{len(found)} item{'s' * (len(found) > 1)}" if found else "text"
            entries.append(_Entry(_COMPARE, {}, f"Compare the {what} of `{title}` in the archive with the plans",
                                  [f"- line {n}: {_short(said)}" for n, said in listed_here],
                                  lines=[listed_here[0][0]], heading=title))
    result = grouping.group(items, packets, _linkable(files, done_text), today, lambda proof: _proven(root, proof),
                            mapped)
    folded = {i.line for i in items} - {t.line for plan in result.plans for t in plan.tasks} if mapped else set()
    items = [i for i in items if i.line not in folded]
    unmatched += result.unmatched

    docs: list[_Doc] = []
    used_paths = set(files)
    replaced: list[str] = []
    for plan in result.plans:
        if plan.path and plan.tasks:
            item = pi._front_matter(files[plan.path].replace("\r\n", "\n")).get("item", "").strip()
            if item and item != plan.id:
                replaced.append(f"{plan.path}: `item: {item}` is replaced by `item: {plan.id}`")
        title = _cut(plan.title or plan.name)
        rel = plan.path or _new_path(plan_dir, today, title, used_paths)
        try:
            held = pi.read_plan(files[rel]).tasks if plan.path else []
        except PageError as exc:
            raise progress_write.Refused(f"{rel}: {exc}; nothing written") from exc
        docs.append(_Doc(plan.id, rel, title, files.get(rel), plan.name, _NO_REQUEST, list(plan.needs),
                         held, [(t, result.notes[t.id]) for t in plan.tasks], plan.done,
                         "" if plan.done else _objective(plan.name)))
    picks = _picks(text)
    old_names = {i.line: i.id for i in items}
    for doc in docs:
        for task, extra in doc.new:
            if task.state.kind == "waiting":
                name = old_names.get(task.line, "")
                extra[:0] = [_waiting_line(name, picks.get(_name_key(name), _NO_PICK)), ""]

    linked = {d.path for d in docs}
    known = {d.id for d in docs}
    # a map says what every old plan file is: none of them gets a row of its own
    others = [] if mapped else [d for rel, t in files.items()
                                if rel not in linked and (d := _standard(rel, t, unmatched))]
    for doc in sorted(others, key=lambda d: (d.id == SMALL_ID, [int(n) for n in re.findall(r"\d+", d.id)], d.id)):
        if doc.id in known:
            unmatched.append((doc.path, f"{doc.id} is used by another plan: no row"))
            continue
        known.add(doc.id)
        docs.append(doc)

    taken = known | done_ids
    taken |= {pi._front_matter(t.replace("\r\n", "\n")).get("item", "").strip() for t in files.values()}
    extra_ids = result.added + _add_entries(entries, docs, result.ids, files, (plan_dir, today, used_paths, done_ids, taken),
                             unmatched, picks, bool(mapped))
    docs.sort(key=lambda d: d.id == SMALL_ID)
    _rename(docs, mapped.names if mapped else names or {})
    if mapped:
        _needs_of_map(docs, mapped, unmatched)
    was = _override(docs, text, list(states), today)
    by_line = {i.line: i for i in items}
    for doc in docs:
        if doc.source is None and (words := _quoted(doc, by_line)):
            doc.requirement = words

    cycles: list[tuple[str, str]] = []
    open_docs = {d.id: d for d in docs if d.id == SMALL_ID or _status(d.tasks()) == "open"}
    made_tasks = {t.id: t for d in docs for t, _ in d.new if t.state.kind not in FINISHED}
    cycles += _break_cycles({i: t.needs for i, t in made_tasks.items()})
    cycles += _break_cycles({i: d.needs for i, d in open_docs.items()})
    if not mapped:
        grouping.plan_needs({i: d.tasks() for i, d in open_docs.items()}, {i: d.needs for i, d in open_docs.items()})
    for doc in docs:  # a table of the earlier layout names only its own tasks: another plan is a need of the plan
        table = pi._find_table(doc.source or "", pi.TASK_HEADER)
        if table and table.header == pi.TASK_HEADER:
            for t, _ in doc.new:
                for need in [n for n in t.needs if n.partition(".")[0] != doc.id]:
                    t.needs.remove(need)
                    if (other := need.partition(".")[0]) not in doc.needs:
                        doc.needs.append(other)
    for holder, need in cycles:
        unmatched.append((holder, f"need {need} left out: it made a cycle"))
        owner = next(d for d in docs if d.id == holder.partition(".")[0])
        said = f"Need of {holder} on {need} left out: it made a cycle."
        notes = next((extra for t, extra in owner.new if t.id == holder), None) if mapped else None
        if notes is None:
            owner.requirement += f"\n\n{said}"
        else:  # the Requirement is the user's: a task's note is where this belongs
            notes.append(f"- {said}")

    out: dict[str, bytes] = {ARCHIVE: old}
    if rulings:
        out[RULINGS] = rulings
    newline = "\r\n" if "\r\n" in text else "\n"
    facts = ["", f"- Plans: one file each, under `{plan_dir}/`", f"- Finished plans: `{done_rel}`",
             "", f"## {pi.INDEX_SECTION}", "", "| " + " | ".join(pi.NEW_INDEX_HEADER) + " |",
             "|---" * len(pi.NEW_INDEX_HEADER) + "|"]
    index: list[list[str]] = []
    finished = []
    with tempfile.TemporaryDirectory() as temp:
        stage = Path(temp)
        rendered = dict(files)
        for doc in docs:
            rendered[doc.path] = _render(doc, today)
            tasks = doc.tasks()
            if doc.new:
                out[doc.path] = rendered[doc.path].encode("utf-8")
                size = len(out[doc.path])
                if size > MAX_PLAN_BYTES and (doc.id == SMALL_ID or _status(tasks) == "open"):
                    largest = max((t for t, _ in doc.new), key=lambda t: len(t.title + t.done_when + t.proof))
                    where = f"the row at line {largest.line} of {page_rel}" if largest.line else f"`{largest.title[:80]}`"
                    raise progress_write.Refused(f"{doc.path} would be {size} bytes, over the {MAX_PLAN_BYTES} of a "
                                                 f"plan; shorten {where}, then split again; nothing written")
            if doc.id != SMALL_ID and _status(tasks) != "open":
                if doc.id in done_ids:
                    continue
                dropped = _status(tasks) == "dropped"
                finished.append([doc.id, progress_land._title_link(cfg, doc.title, doc.path),
                                 max(t.state.arg for t in tasks),
                                 po.MOVED if doc.done else "dropped" if dropped else "-",
                                 "dropped on the old page" if dropped else grouping.MARK])
            else:
                index.append([doc.id, doc.title, po.link(doc.path, page_rel), ", ".join(doc.needs) or "-",
                              doc.touches or "-",
                              "build", po.built(tasks), po.count(tasks)])
        later = {d.id for d in docs if (left := [t for t in d.tasks() if t.state.kind not in FINISHED])
                 and all(t.state.kind == "later" for t in left)}
        index = po.build_order(index, later)
        preamble, header_lines = _preamble(text, listed_lines)
        page, notes = _fit(preamble, facts, index, newline)
        for rel, body in [*rendered.items(), (page_rel, page)]:
            progress_write.save(stage, stage / rel, body)
        if done_old is not None:
            progress_write.save(stage, stage / done_rel, done_text)
        if finished or done_old is None:
            progress_land._add_finished(stage, cfg, finished)
        po.rebuild(stage, cfg)
        settings = _existing(root, progress_starter.SETTINGS)
        if settings is not None:
            progress_write.save(stage, stage / progress_starter.SETTINGS, _decode(settings, progress_starter.SETTINGS))
        out[progress_starter.SETTINGS] = _settings(stage, overview_rel)
        for rel in (done_rel, overview_rel, page_rel):  # the index last: it is what makes the tree split
            out[rel] = (stage / rel).read_bytes()

    headed = {rel: said for rel, body in files.items() if rel not in out and (said := _headed(rel, body, today)) != body}
    for rel, state, by in mapped.files if mapped else []:
        if state in ("superseded", "merged") and by in {d.id for d in docs} and rel in files and rel not in out:
            out[rel] = plan_map.superseded(headed.get(rel, files[rel]), by).encode("utf-8")
    for rel, said in headed.items():
        out.setdefault(rel, said.encode("utf-8"))
    out = {rel: data for rel, data in out.items() if _existing(root, rel) != data}
    plans = [(d.id, d.path, [t.id for t, _ in d.new]) for d in docs]

    placed = {i.line for i in items} | folded | {n for e in entries for n in e.lines} | set_aside
    if not any(note.startswith("the header text is shortened") for note in notes):
        placed |= header_lines
    lines, sections = _sections(text)
    for title, start, end in sections:
        if title.lower().startswith("operator rulings"):
            placed.update(range(start + 1, end + 1))
    seen = seen_rows(text)
    # the task of an archived section has no line of its own on the old page to be checked against
    made = [(e, ident) for e, ident in zip(entries, extra_ids[len(result.added):]) if e.section != _COMPARE]
    states = {t.id: t.state.kind for d in docs for t, _ in d.new}
    held = {n for entry, ident in made if states[ident] not in FINISHED for n in entry.lines} | folded
    held |= {i + 1 for title, start, end in sections if title.lower().startswith("operator rulings")
             for i in range(start, end)}
    _lost(text, held | set_aside)
    left = [f for f in accounting.account(text, placed, seen) if f.line not in unread]
    _refuse([(f.line, f.heading, source_check.unmoved_refusal(source, f.line)) for f in left if f.line in seen])
    for title, start, end in sections:
        if (title.lower() != "goal" and not placed.intersection(range(start + 1, end + 1))
                and any(line.strip() for line in lines[start + 1:end])):
            notes.append(f"section kept only in the archive: {title}")
    rows = {t.line: t.id for plan in result.plans for t in plan.tasks}
    listed = [ident for entry, ident in made if entry.section == _LIST]
    users = {e.lines[0] for e in entries if e.section == _LIST and e.user}
    boxed = ["waiting" if role_of[n][1] == "waiting" or n in users else "open"
             for n, _box, ticked in lists.boxes(text) if not ticked and n - 1 not in spans and n in role_of]
    moved = [(i, states.get(rows.get(i.line))) for i in items] + [(e, states[ident]) for e, ident in made]
    unfinished = [(row, state) for row, state in moved if state not in FINISHED]
    by_kind = sum(i.user and grouping.state_of(i.state, i.fix).kind == "open" for i in items) + sum(
        e.user and not e.checked and e.section not in _WAITING and e.role != "waiting" for e, _ident in made)
    notes.append(f"rows changed by rule: (Later) {sum(row.later for row, _ in moved)}, "
                 f"kind: user to waiting you {by_kind}, Check live {sum(row.check_live for row, _ in unfinished)}")
    unresolved: list[tuple[int, str, str]] = []
    if not mapped and (fix or result.parked):  # parked rows in a plan of their own can close a cycle that the rows do not have
        unresolved = [(n, old, f"its need closes a cycle, so {holder} would lose its need on {need}")
                      for holder, need in cycles for n, old in result.via.get((holder, need), [])]
    if mapped:
        pass  # the plans' Needs are the map's; a task keeps the old cell in its notes
    elif fix:  # a need that holds nothing back, or for ever: the task that waits would be offered, or never
        unresolved += result.loose
        unresolved += [(n, old, f"needs {need!r}, which is parked: drop the need or unpark that row")
                       for n, old, need, _at in result.parked]
        unresolved += [(n, old, f"needs {need!r}, which is dropped: drop the need or reopen that row")
                       for n, old, need in result.dropped]
    else:
        unmatched += [(old, f"need on a dropped row: {need}") for _n, old, need in result.dropped]
        needing: dict[int, list[int]] = {}
        for n, _old, _need, at in result.parked:
            needing.setdefault(at, []).append(n)
        if needing:
            notes.append("set aside but needed by other work, so still (Later): " + "; ".join(
                f"line {at} (needed by line{'s' * (len(by) > 1)} {', '.join(map(str, by))})"
                for at, by in sorted(needing.items())) + "; that work waits until you unpark the row or drop the need")
    kept_out = [(title, len(found), [n for e in found for n in e.lines if source[n - 1].strip()], text_lines)
                for title, (found, _held, text_lines) in kept.items()]
    return Split(out, plans, result.ids, extra_ids, unmatched, skipped, cycles,
                 [*notes, *replaced, *_left_in_ticked(text)], left, rows, made, items, listed, boxed, leftovers,
                 sorted(unresolved), kept_out, [t for d in docs for t, _ in d.new], result.said, result.merged, bool(mapped),
                 was)


# ---------------------------------------------------------------- write

def write(root: Path, files: dict[str, bytes]) -> list[Path]:
    """Every file, or none: on any failure or stop signal the tree is put back as it was. A file that cannot be put
    back is named, and `ARCHIVE` then stays, so that `build` refuses the next run."""
    before = {rel: _existing(root, rel) for rel in files}  # checks every path before the first write
    made: list[Path] = []  # folders, outermost first
    for rel in files:
        for folder in reversed((root / rel).parents):
            if folder.is_relative_to(root) and not folder.exists() and folder not in made:
                made.append(folder)
    done: list[str] = []
    with progress_write._stoppable():
        try:
            for rel, data in files.items():
                done.append(rel)
                progress_write.save(root, root / rel, data.decode("utf-8"))
        except BaseException as exc:
            progress_write._ignore_stops()
            if failed := _restore(root, before, done, made):
                raise OSError(f"{exc}; not restored: {', '.join(failed)}. Restore them by hand (`git status`), and "
                              f"remove {ARCHIVE} if it is new, before another split") from exc
            raise
    return [root / rel for rel in files]


def _restore(root: Path, before: dict[str, bytes | None], done: list[str], made: list[Path]) -> list[str]:
    """Put back every file of `done`, going on past one that cannot be; the files left changed are returned."""
    failed: list[str] = []
    for rel in reversed(done):
        path, was = root / rel, before[rel]
        try:
            if was is None:
                if rel != ARCHIVE or not failed:
                    path.unlink(missing_ok=True)
            elif path.read_bytes() != was:
                progress_write.save(root, path, was.decode("utf-8"))
        except OSError:
            failed.append(rel)
    for folder in reversed(made):
        try:
            folder.rmdir()  # only an empty one goes
        except OSError:
            pass
    return failed
