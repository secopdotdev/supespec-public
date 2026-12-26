"""Turn legacy rows into states, proofs and plans, for `orchkit progress split`. Pure: reads and writes nothing.

`group(items, packets, plans, today)` puts every item in exactly one plan. `plans` maps the repo-relative path of each
file in the plans folder to its text. A State cell that `read_state` does not accept is refused; a need or an ID that
cannot be placed is listed in `unmatched` as (old ID, reason). A packet table groups the rows it closes, the others by
ID stem or heading; without one, plans are cut by what can start (`_by_start`), so that no plan needs a plan that needs
it. A done task always has a proof, `MARK` when the old page
gave none. A done or dropped row takes the date of its state, else of its date column, else the one date of its proof
(dropped: of its reason) outside code and paths, else `today`. The words of a proof or a reason are carried verbatim.
"""
from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field
from typing import Callable

from orchkit import progress_index as pi, progress_split_fix as fixes, progress_split_map as plan_map, progress_write
from orchkit.parallel import TASK
from orchkit.progress_split_read import CARRIED, CHECK, NEEDS, REASON, REPORTED, Item, Packet, marked, open_words, roles
from orchkit.progress_split_state import Stated, built, read_state, valid_date

MARK = "split: recorded done on the old page"
MAX_TASKS = 15
# A plan file may hold 40 KB; the rest is for its header, requirement and task headings.
MAX_BYTES = 36 * 1024
_ROW_OVERHEAD = 100

_STAMP = re.compile(r"(\d{4}-\d{2}-\d{2})(?:T\d[\d:.+Z-]*)?")  # a date that is a word of its own
_AROUND = "()[]{}<>*_~\"'.,:;!?\u2013\u2014\u2705\u2713\u2714\ufe0f"
_CODE = re.compile(r"`[^`]*`")
_NOTHING = {"", "none", "nothing", "n/a"}
_COMMAS = re.compile(r"[,;]")
_JOINS = re.compile(r"[+&]|\band\b")
DONE_GROUP = "Done before the move"
NEEDED_GROUP = "Later work that other work needs"
DEFERRED_GROUP = "Deferred until after the objectives"
STATUS = ("proof", "evidence")  # columns that say how far a row got, not how to check it
_MARKS = " \t`*."  # what surrounds a name without being part of it
_STEMS = (re.compile(r"(.+)[-.]\d+[a-z]?"), re.compile(r"([A-Za-z]+)\d+[a-z]?"))  # G5-3 -> G5, P01 -> P
_PATH = re.compile(r"(?<![\w./-])[\w./-]+\.md")  # tried once per run of path characters, so linear


@dataclass
class NewPlan:
    id: str
    name: str  # packet name, ID stem or heading; "" for the one group of the rest
    title: str
    path: str | None  # the existing plan file that takes the table
    needs: list[str] = field(default_factory=list)  # plan IDs
    tasks: list[pi.Task] = field(default_factory=list)  # `line` is the row's line on the old page
    done: bool = False  # finished rows only, so that the plan goes straight to the done page


@dataclass
class Grouping:
    plans: list[NewPlan]
    ids: dict[str, str]  # old ID -> new task ID; a repeated old ID keeps its first
    unmatched: list[tuple[str, str]]
    loose: list[tuple[int, str, str]]  # (line, old ID, why) of each need of an unfinished row that holds nothing back
    via: dict[tuple[str, str], list[tuple[int, str]]]  # (task ID, need) -> (line, old ID) of the rows with it
    parked: list[tuple[int, str, str, int]]  # (line, old ID, need, its line): unfinished work on a set-aside row
    dropped: list[tuple[int, str, str]]  # (line, old ID, need): unfinished work on a dropped row
    notes: dict[str, list[str]] = field(default_factory=dict)  # task ID -> the lines under its `### Task n` heading
    said: dict[int, str] = field(default_factory=dict)  # line -> the kind the plan map gives it over the page's
    added: list[str] = field(default_factory=list)  # task IDs the plan map has and the page does not
    merged: int = 0  # rows folded into another task


@dataclass
class _Row:
    item: Item
    title: str
    done_when: str
    state: pi.State
    proof: str
    notes: list[str] = field(default_factory=list)

    def size(self) -> int:
        text = "\n".join((self.title, self.done_when, self.proof, *self.notes))
        return len(text.encode("utf-8")) + _ROW_OVERHEAD


def _text(cell: str) -> str:
    return "" if cell.strip() in ("-", "\u2013", "\u2014") else cell.strip()


def _dates(text: str) -> list[str]:
    """The dates that stand on their own: one inside a path, a file name or a code span is not a date of the row."""
    found = (_STAMP.fullmatch(token.strip(_AROUND)) for token in _CODE.sub(" ", text).split())
    return list(dict.fromkeys(m[1] for m in found if m and valid_date(m[1])))


def _join(*parts: str) -> str:
    return "; ".join(dict.fromkeys(p for p in parts if p))


def state_of(cell: str, fix: bool) -> Stated | None:
    """`read_state`, and with `fix` the leading open or waiting word of a cell that says more."""
    found = read_state(cell)
    if found is None and open_words(cell):
        return Stated("open", "", "")  # never done, whatever follows the word
    if found is None and fix and (kind := fixes.leading(cell)):
        return Stated(kind, "", "")
    return found


def _extras(item: Item, kind: str) -> list[str]:
    """`name: value` of each cell that no part of the task takes by itself, for `--fix`."""
    ident, text = roles(list(item.cells))
    placed = {ident, text, "state", *(c.lower() for c in CHECK), *CARRIED,
              next((c.lower() for c in NEEDS if c.lower() in item.cells), "")}
    if kind in ("done", "dropped"):
        placed |= {"date", kind}
    if kind == "dropped":
        placed |= set(REASON)
    return [f"{name}: {value}" for name, cell in item.cells.items()
            if (value := _text(cell)) and name not in placed and (name not in REPORTED or looks_proven(value))
            and not no_owner(name, value)]


def no_owner(name: str, value: str) -> bool:
    """An owner cell that names nobody: a leftover of the old page that no plan file repeats."""
    return name == "owner" and value.strip(_MARKS).lower() in _NOTHING


def looks_proven(value: str) -> bool:
    """A cell that would refuse the split if it stayed in the archive only."""
    from orchkit import progress_split_check  # it imports this module

    return progress_split_check.looks_proven(value)


def _row(item: Item, today: str) -> _Row:
    text = _text(item.text)
    # a table with no State column has the bare word of its heading as the state
    stated = state_of(item.state, item.fix)
    if stated is None:
        raise progress_write.Refused(f"line {item.line} ({item.id}): the State cell {item.state!r} is not a plain state; "
                                     "nothing written")
    kind = "waiting" if item.user and stated.kind == "open" else stated.kind
    extras = _extras(item, kind) if item.fix else []
    status = [(name, value) for name in STATUS if (value := _text(item.cells.get(name, "")))]
    own = _text(item.check)
    check = _join(own if own not in [value for _name, value in status] else "",
                  *(_text(item.cells.get(name.lower(), "")) for name in CHECK if name.lower() not in STATUS))
    reason = _join(*(_text(item.cells.get(name, "")) for name in REASON))
    title = marked(f"{item.id} {text}".strip(), item.check_live and kind not in ("done", "dropped"))
    carried = [f"- {name}: {v}" for name in CARRIED if (v := _text(item.cells.get(name, "")))]
    needs = [f"- Needs on the old page: {v}"] if (v := _text(item.needs)) else []
    said = [f"- {e}" for e in extras]
    if kind not in ("done", "dropped"):
        notes = [f"- {name.title()} on the old page: {value}" for name, value in status]
        if item.state.lower() != "open":
            notes.append(f"- State on the old page: {item.state}")
        state = pi.State("waiting", "you") if kind == "waiting" else pi.State("open")
        if state.kind == "open" and built(item.state, " ; ".join(v for _name, v in status)):
            state = pi.State("land")
        return _Row(item, title, check or "not stated", state, "", [*notes, *needs, *carried, *said])
    date = stated.date or _text(item.cells.get("date", "") or item.cells.get(kind, ""))
    check_said = _join(check, *(value for _name, value in status))
    if not date:
        found = _dates(f"{stated.evidence} ; {check_said}" if kind == "done" else reason)
        date = found[0] if len(found) == 1 else today
    if kind == "dropped":
        notes = [f"- {name.title()} on the old page: {value}" for name, value in status]
        return _Row(item, title, check or "not stated", pi.State(kind, date, _join(reason, *extras) or "on the old page"),
                    "", [*notes, *needs, *carried])
    bare = not check_said and (not stated.evidence or valid_date(stated.evidence))
    return _Row(item, title, check or "not stated", pi.State(kind, date),
                _join(MARK if bare else "", stated.evidence, check_said, *extras), [*needs, *carried])


def _by_name(known: set[str]) -> dict[str, str]:
    """Each old ID under what a cell may call it: itself, and itself without emphasis and code marks, which a cell
    leaves off. Two IDs that differ only in those are named by neither."""
    plain: dict[str, list[str]] = {}
    for old in known:
        plain.setdefault(old.strip(_MARKS), []).append(old)
    return {name: olds[0] for name, olds in plain.items() if name and len(olds) == 1} | {old: old for old in known}


def _finder(known: set[str]) -> Callable[[str], str | None]:
    """The old ID a whole name stands for: as written, else in another letter case where just one ID then has it."""
    names = _by_name(known)
    folded: dict[str, set[str]] = {}
    for name, old in names.items():
        folded.setdefault(name.casefold(), set()).add(old)

    def named(token: str) -> str | None:
        hits = folded.get(token.casefold(), set())
        return names.get(token) or (next(iter(hits)) if len(hits) == 1 else None)

    return named


def _references(cell: str, known: set[str]) -> tuple[list[str], list[str]]:
    """The old IDs a Needs or Closes cell names, and the parts of it that name none. A part between commas is tried
    whole before it is cut at `and`, `+` or `&`: a name may hold them."""
    found, unknown = [], []
    names, named = _by_name(known), _finder(known)
    for comma_part in _COMMAS.split(cell):
        whole = comma_part.strip(_MARKS)
        if whole.lower() not in _NOTHING and _text(whole) and (old := named(whole)):
            found.append(old)
            continue
        for part in _JOINS.split(comma_part):
            token = part.strip(_MARKS)
            if token.lower() in _NOTHING or not _text(token):
                continue
            words = [w.strip("`*") for w in token.split()]
            if token in names:
                found.append(names[token])
            elif all(w in names for w in words):
                found += [names[w] for w in words]
            else:
                unknown.append(token)
    return found, unknown


def _stem(item: Item) -> tuple[str, str]:
    ident = item.id.strip()
    found = _STEMS[0].fullmatch(ident) or _STEMS[1].fullmatch(ident)
    if found and re.search(r"[A-Za-z]", found[1]):
        return "stem", found[1]
    return "heading", item.heading


def _finished(row: _Row) -> bool:
    return row.state.kind in ("done", "dropped")


def _open_needs(rows: list[_Row]) -> tuple[dict[int, list[int]], set[int]]:
    """{each unfinished row: the unfinished rows it needs}, and the rows that unfinished work that is not parked needs,
    itself or through another. Rows are named by their place in `rows`."""
    known = {r.item.id for r in rows if r.item.id}
    first: dict[str, int] = {}
    for i, row in enumerate(rows):
        first.setdefault(row.item.id, i)
    left = {i: r for i, r in enumerate(rows) if not _finished(r)}
    needs = {i: [n for old in _references(r.item.needs, known)[0] if (n := first[old]) in left and n != i]
             for i, r in left.items()}
    wanted: set[int] = set()
    queue = [i for i, r in left.items() if not r.item.later]
    while queue:
        for need in needs[queue.pop()]:
            if need not in wanted:
                wanted.add(need)
                queue.append(need)
    return needs, wanted


def _by_section(rows: list[_Row]) -> list[tuple[str, str, list[_Row], bool]]:
    """(name, title, rows, finished) without a packet table: the unfinished rows by the section of the page they stand
    in, then the set-aside rows that other work needs (a plan of their own keeps them parked), then the finished rows.
    An order of work is what each task is blocked on, never a plan of its own."""
    out: dict[str, list[_Row]] = {}
    done: list[_Row] = []
    wanted = _open_needs(rows)[1]
    aside = [r for i, r in enumerate(rows) if i in wanted and r.item.later]
    for i, row in enumerate(rows):
        if i in wanted and row.item.later:
            continue
        if _finished(row):
            done.append(row)
        else:
            out.setdefault(row.item.heading or row.item.section or "Open work", []).append(row)
    found = [(name, name, members, False) for name, members in out.items()]
    found += [(NEEDED_GROUP, NEEDED_GROUP, aside, False)] if aside else []
    return found + ([(DONE_GROUP, DONE_GROUP, done, True)] if done else [])


def _groups(rows: list[_Row], packets: list[Packet], unmatched: list[tuple[str, str]],
            proven: Callable[[str], bool]) -> list[tuple[str, str, list[_Row], bool]]:
    """(name, title, rows, finished). With a packet table: packets in its order, then the other rows by stem or heading,
    then the set-aside rows that other work needs, in a plan of their own so that they stay parked, and last the done
    rows `land` would refuse, in no plan that has to be landed."""
    if not packets:
        return _by_section(rows)
    known = {r.item.id for r in rows}
    unproven = {i for i, r in enumerate(rows) if r.state.kind == "done" and not proven(r.proof)}
    aside = sorted(i for i in _open_needs(rows)[1] if rows[i].item.later)
    taken = unproven | set(aside)
    out = []
    for packet in packets:
        closes, unknown = _references(packet.closes, known)
        unmatched += [(packet.name, f"closes unknown item: {token}") for token in unknown]
        members = [i for i, r in enumerate(rows) if r.item.id in closes and i not in taken]
        taken.update(members)
        if members:
            out.append((packet.name, packet.cells.get("goal", "") or packet.name, [rows[i] for i in members], False))
    rest: dict[tuple[str, str], list[_Row]] = {}
    for i, row in enumerate(rows):
        if i not in taken:
            rest.setdefault(_stem(row.item), []).append(row)
    out += [(name, (members[0].item.heading or name), members, False) for (_kind, name), members in rest.items()]
    if aside:
        out.append((NEEDED_GROUP, NEEDED_GROUP, [rows[i] for i in aside], False))
    if unproven:
        out.append((DONE_GROUP, DONE_GROUP, [rows[i] for i in sorted(unproven)], True))
    return out


def _linked(rows: list[_Row], plans: dict[str, str]) -> str | None:
    """The one existing plan file the rows link, None when they link none or several."""
    found = set()
    for row in rows:
        for cell in row.item.cells.values():
            found |= {path for raw in _PATH.findall(cell) if (path := posixpath.normpath(raw).lstrip("/")) in plans}
    return found.pop() if len(found) == 1 else None


def _meta_id(text: str) -> str:
    return pi._front_matter(text.replace("\r\n", "\n")).get("item", "").strip().partition(".")[0]


def task_numbers(text: str) -> list[int]:
    """The numbers of the `Task n` headings outside fences; `2b` counts as 2, a heading with no digit not at all."""
    return [int(digits[0]) for _n, line, fenced in pi._lines(text)
            if not fenced and (m := TASK.match(line)) and (digits := re.match(r"\d+", m[1]))]


def _held(text: str) -> tuple[int, int, int]:
    """(highest task number, table rows, bytes) a plan file already has."""
    table = next((t for t in pi._tables(text) if t.section == pi.TASKS_SECTION), None)
    numbers = task_numbers(text)
    rows = table.rows if table else []
    numbers += [int(m[1]) for _n, line in rows if (m := re.match(r"\s*\|\s*(?:R\d+[a-z]?|S)\.(\d+)\s*\|", line))]
    return max(numbers, default=0), len(rows), len(text.encode("utf-8"))


def _chunks(rows: list[_Row], tasks: int, size: int) -> list[list[_Row]]:
    """Rows cut to the plan limits; the first chunk has what is left beside `tasks` and `size`, and may be empty."""
    out: list[list[_Row]] = [[]]
    for row in rows:
        full = tasks >= MAX_TASKS or size + row.size() > MAX_BYTES
        if full and (out[-1] or (len(out) == 1 and size)):
            out.append([])
            tasks, size = 0, 0
        out[-1].append(row)
        tasks, size = tasks + 1, size + row.size()
    return out


def _suffix(n: int) -> str:
    return (_suffix(n // 26 - 1) if n >= 26 else "") + chr(ord("a") + n % 26)


def _mapped(rows: list[_Row], mapped: plan_map.PlanMap, today: str) -> tuple[list[_Row], list[_Row], dict[int, str]]:
    """(the rows that stay, with the map's state; the rows that fold into another; {line: the kind the map gives}). A row
    of the map the page does not have is added, unless it is finished."""
    stay: list[_Row] = []
    folded: list[_Row] = []
    said: dict[int, str] = {}
    lost: list[str] = []
    seen: set[str] = set()
    for row in rows:
        name = plan_map.key(row.item.id)
        task = mapped.tasks.get(name)
        if task is None or name in seen:
            if not row.item.later:
                lost.append(f"\n  line {row.item.line}: {row.item.id}")
            stay.append(row)
            continue
        seen.add(name)
        if task.state == "merged":
            folded.append(row)
            continue
        was = row.state
        row.item.later = task.state == "later"
        if task.state == "later" and not _finished(row):
            row.state = pi.State("later")
        elif task.state in ("done", "dropped") and was.kind != task.state:
            why = task.reason or ("no reason recorded" if task.state == "dropped" else "marked done at the move")
            row.state = pi.State(task.state, today, why if task.state == "dropped" else "")
            row.proof = why if task.state == "done" else ""
        elif task.state == "kept" and _finished(row):
            row.state, row.proof = pi.State("land"), ""
        elif task.state == "kept" and was.kind == "later":
            row.state = pi.State("open")
        if task.state in ("done", "dropped") or task.state == "later" and not _finished(row):
            said[row.item.line] = task.state if task.state != "later" else "open"
        elif task.state == "kept" and _finished(rows_was := _Row(row.item, "", "", was, "")):
            said[rows_was.item.line] = "open"
        if task.reason:  # why it was dropped or put off; why it stays is the mover's own talk
            if task.state == "later" and not _finished(row):
                row.notes.append(f"- Later: {task.reason}")
            elif task.state == "dropped" and was.kind == "dropped":
                row.notes.append(f"- Dropped: {task.reason}")
        stay.append(row)
    if lost:
        raise progress_write.Refused(f"--plan-map names no plan for:{''.join(lost)}\nnothing written")
    for name, task in mapped.tasks.items():
        if name not in seen and task.state in ("kept", "later"):
            item = Item(task.name, task.name, "", "", "open", "", 0, {}, later=task.state == "later")
            stay.append(_Row(item, task.name, "not stated",
                             pi.State("later" if task.state == "later" else "open"), "",
                             [f"- Not a row of the old page: {task.reason}"]))
    return stay, folded, said


def _by_map(rows: list[_Row], mapped: plan_map.PlanMap) -> list[tuple[str, str, list[_Row], bool]]:
    """(plan ID, title, rows, finished): the unfinished rows in the plan the map names, then the deferred ones it names
    none for, then the finished rows. The deferred and the finished take the IDs after the last plan of the map."""
    out: dict[str, list[_Row]] = {}
    deferred: list[_Row] = []
    done: list[_Row] = []
    for row in rows:
        task = mapped.tasks.get(plan_map.key(row.item.id))
        if _finished(row):
            done.append(row)
        elif task and task.plan:
            out.setdefault(task.plan, []).append(row)
        else:
            deferred.append(row)
    last = max((int(t.plan[1:]) for t in mapped.tasks.values() if t.plan), default=0)
    found = [(i, mapped.names[i].name if i in mapped.names else i, out[i], False)
             for i in sorted(out, key=lambda i: int(i[1:]))]
    found += [(f"R{last + 1}", DEFERRED_GROUP, deferred, False)] if deferred else []
    return found + ([(f"R{last + 2}", DONE_GROUP, done, True)] if done else [])


def group(items: list[Item], packets: list[Packet], plans: dict[str, str], today: str,
          proven: Callable[[str], bool] = lambda _proof: False,
          mapped: plan_map.PlanMap | None = None) -> Grouping:
    """`proven` says whether `land` would accept a proof."""
    unmatched: list[tuple[str, str]] = []
    loose: list[tuple[int, str, str]] = []
    via: dict[tuple[str, str], list[tuple[int, str]]] = {}
    rows = [_row(item, today) for item in sorted(items, key=lambda i: i.line)]
    folded: list[_Row] = []
    said: dict[int, str] = {}
    if mapped:
        rows, folded, said = _mapped(rows, mapped, today)
    wanted = set() if mapped else _open_needs(rows)[1]
    for i, row in enumerate(rows):  # parked work that nothing needs
        if row.item.later and i not in wanted and row.state.kind in ("open", "land"):
            row.state = pi.State("later")
    number = max((int(m[1]) for text in plans.values() if (m := re.match(r"R(\d+)", _meta_id(text)))), default=0)

    out: list[NewPlan] = []
    members: list[list[_Row]] = []
    claimed: set[str] = set()
    offsets: list[int] = []
    for name, title, group_rows, done in (_by_map(rows, mapped) if mapped else
                                          _groups(rows, packets, unmatched, proven)):
        path = None if done or mapped else _linked(group_rows, plans)
        if path in claimed:
            path = None
        last, tasks, size = _held(plans[path]) if path else (0, 0, 0)
        # finished and deferred work is one bundle each, whatever its size: a plan never appears twice
        chunks = [group_rows] if done or title == DEFERRED_GROUP else _chunks(group_rows, tasks, size)
        if not chunks[0]:  # the linked file is full
            path, last, chunks = None, 0, chunks[1:]
        own = _meta_id(plans[path]) if path else ""
        if mapped:  # the map's IDs, a letter after each when a plan is over the limit
            idents = [name] if len(chunks) == 1 else [name + _suffix(i) for i in range(len(chunks))]
            name = {DONE_GROUP: DONE_GROUP, DEFERRED_GROUP: DEFERRED_GROUP}.get(title, name)
        elif path:
            claimed.add(path)
        if mapped:
            pass
        elif not own:
            number += 1
            base = f"R{number}"
            idents = [base] if len(chunks) == 1 else [base + _suffix(i) for i in range(len(chunks))]
        else:  # the file keeps its ID; the overflow takes letters after it
            base = own.rstrip("abcdefghijklmnopqrstuvwxyz") or own
            used = {_meta_id(text) for text in plans.values()} | {p.id for p in out}
            idents, k = [own], 0
            while len(idents) < len(chunks):
                if (candidate := base + _suffix(k)) not in used:
                    idents.append(candidate)
                k += 1
        for i, (ident, chunk) in enumerate(zip(idents, chunks)):
            out.append(NewPlan(ident, name, title, path if i == 0 else None, done=done))
            members.append(chunk)
            offsets.append(last if i == 0 else 0)

    ids: dict[str, str] = {}
    notes: dict[str, list[str]] = {}
    added: list[str] = []
    for plan, chunk, offset in zip(out, members, offsets):
        for n, row in enumerate(chunk, offset + 1):
            new = f"{plan.id}.{n}"
            plan.tasks.append(pi.Task(new, row.title, row.done_when, [], row.state, row.proof, row.item.line))
            notes[new] = row.notes
            if not row.item.line:
                added.append(new)
            if not row.item.id:
                unmatched.append(("", f"line {row.item.line}: row has no ID"))
            elif row.item.id in ids:
                unmatched.append((row.item.id, f"line {row.item.line}: repeated ID, needs point at the first"))
            else:
                ids[row.item.id] = new

    first: dict[str, _Row] = {}
    for row in rows:
        first.setdefault(row.item.id, row)
    by_name = {plan_map.key(old): old for old in ids}
    for row in folded:
        target = by_name.get(mapped.target(mapped.tasks[plan_map.key(row.item.id)]))
        if target is None:
            raise progress_write.Refused(f"--plan-map: line {row.item.line}: the row {row.item.id!r} folds into is not "
                                         "on the page; nothing written")
        check = row.done_when if row.done_when != "not stated" else "no check stated"
        notes[ids[target]].append(f"- Merged in: {row.item.id} (state on the old page: {row.item.state}). "
                                  f"{row.item.text.strip().rstrip('.')}. Still to check: {check}")
        ids[row.item.id], first[row.item.id] = ids[target], first[target]
    parked: list[tuple[int, str, str, int]] = []
    dropped: list[tuple[int, str, str]] = []
    for plan, chunk in zip(out, members):
        for task, row in zip(plan.tasks, chunk):
            at = (row.item.line, row.item.id)
            needs, unknown = _references(row.item.needs, set(ids))
            if not _finished(row):
                loose += [(*at, f"the Needs cell names {token!r}, which no task takes") for token in unknown]
            if mapped:  # the plan's Needs come from the map: what a cell says beyond that stays in the task's notes
                needs = [n for n in needs if first[n].state.kind not in ("dropped", "later") and ids[n] != task.id]
            for old in needs:
                new, target = ids[old], first[old]
                if new == task.id:
                    unmatched.append((row.item.id, "needs itself: left out"))
                    if not _finished(row):
                        loose.append((*at, "needs itself"))
                    continue
                if _finished(row):
                    continue
                if target.state.kind == "dropped":
                    dropped.append((*at, old))
                    continue
                if not (row.item.later or _finished(target)) and target.item.later:
                    parked.append((*at, old, target.item.line))
                if not _finished(target) and new not in task.needs:  # a done need holds nothing back
                    via.setdefault((task.id, new), []).append(at)
                    task.needs.append(new)
            if unknown:
                # the whole cell when the unknown parts are not its own words between commas
                whole = any(u not in [p.strip() for p in re.split(r"[,;]", row.item.needs)] for u in unknown)
                if not mapped:
                    task.title += f" (needs: {row.item.needs.strip() if whole else ', '.join(unknown)})"
                unmatched += [(row.item.id, f"unknown need: {token}") for token in unknown]
            task.title = marked(task.title, later=row.item.later)
    return Grouping(out, ids, unmatched, loose, via, list(dict.fromkeys(parked)), list(dict.fromkeys(dropped)), notes, said,
                    added, len(folded))


def plan_needs(plans: dict[str, list[pi.Task]], needs: dict[str, list[str]]) -> None:
    """Add to `needs` the plan B of each plan A all of whose tasks to build wait, itself or through another, for B, and
    for every unfinished task of B: only then does waiting for the whole of B hold nothing back that could start."""
    tasks = {t.id: t for found in plans.values() for t in found}
    open_of = {i: {t.id for t in found if t.state.kind not in ("done", "dropped")} for i, found in plans.items()}

    def behind(ident: str) -> set[str]:
        seen: set[str] = set()
        queue = [ident]
        while queue:
            for need in tasks[queue.pop()].needs:
                if need in tasks and need not in seen:
                    seen.add(need)
                    queue.append(need)
        return seen

    def reaches(start: str, goal: str) -> bool:
        seen, queue = set(), [start]
        while queue:
            if (at := queue.pop()) == goal:
                return True
            if at not in seen:
                seen.add(at)
                queue += needs.get(at, [])
        return False

    for ident, found in plans.items():
        waits = [behind(t.id) for t in found if t.state.kind == "open"]
        if not waits:
            continue
        every = set.union(*waits)
        for other, left in open_of.items():
            if other != ident and left and left <= every and all(w & left for w in waits) \
                    and other not in needs[ident] and not reaches(other, ident):
                needs[ident].append(other)
