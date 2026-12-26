"""`orchkit progress split [--dry-run] [--section "Title=open|waiting|archive"]... [--fix] [--leftovers PATH]
[--map PATH] [--names TSV]
[--plan-map TSV] [--states TSV]`: move a legacy page to the split layout and prove the count. A page that is split already is nothing to do
(exit 0).

The rows of the old page are counted by state, then counted again in the files about to be written, and the proof and
date of each row are looked up in the task written for it. Any State cell outside the accepted forms, any row that is
not in exactly one plan, any count that differs, and any proof or date not carried verbatim, exits 1 with nothing
written. It never commits or pushes. `--fix` (`progress_split_fix`) does not refuse a line no rule covers: it lists it
as a leftover, and writes only when `--leftovers` names a new file for that list. A need that would not hold as written
(listed as unresolved) refuses the write of `--fix` until its cell or row is corrected. Without `--fix` only a need cut
for a cycle does, and only when work needs a parked row.
"""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

from orchkit import BROKEN, OK, REPORT, USAGE, progress_index as pi, progress_split_group as grouping
from orchkit import progress_split_check as source, progress_split_map as plan_map
from orchkit import progress_split_write as writer, progress_write
from orchkit.progress_page import PageError
from orchkit.progress_split_read import LATER, REPORTED, Item

_KINDS = ("open", "waiting", "done", "dropped")
_ROLES = ("open", "waiting", "archive")
# above this many, lines of one sort are printed together
_LONG_NOTES, _LONG_ARCHIVE = 10, 20


def _counts(kinds: list[str]) -> str:
    total = Counter(kinds)
    return " ".join(f"{k}={total[k]}" for k in _KINDS)


def _counted(state: pi.State) -> str:
    """The kind a task is counted as: built, parked and blocked work is open work of the old page."""
    return "open" if state.kind in ("land", "later") or pi.waits(state) else state.kind


def _written(split: writer.Split) -> str:
    """The State words written, the blocked ones apart from the user's."""
    words = Counter(writer._says(t.state, t.needs).partition(" ")[0] for t in split.written)
    return " ".join(f"{w}={words[w]}" for w in ("build", "land", "blocked", "later", "yours", "done", "dropped"))


def _said(split: writer.Split, items: list[Item]) -> list[str]:
    """The state each row of the old page says."""
    return [split.said.get(i.line) or source.said_kind(i.state, i.fix, i.user) for i in items]


def _prove(split: writer.Split, items: list[Item], lines: list[str], today: str) -> tuple[list[str], list[str]]:
    """(state of each task written for a source row, state of each made from another section); Refused when a source
    row is not in exactly one plan of the written files, a count differs, or a source line is not carried."""
    extra = set(split.extra)
    made = Counter(i for _plan, _path, idents in split.plans for i in idents)
    found: list[pi.Task] = []
    for _plan, path, idents in split.plans:
        if idents:
            text = split.files[path].decode("utf-8").replace("\r\n", "\n")
            for t in pi.read_plan(text).tasks:
                if t.id in idents:  # what a task says is its table row and the lines under its heading
                    section = pi.task_section(text, int(t.id.partition('.')[2]))
                    t.title = pi.full_title(section) or t.title
                    t.done_when = f"{t.done_when}\n{section}"
                    if t.id in split.was:  # the count is against what the old page says
                        t.state, t.proof = split.was[t.id]
                    found.append(t)
    if Counter(t.id for t in found) != made or any(n != 1 for n in made.values()):
        raise progress_write.Refused("a task is not in exactly one plan file; nothing written")
    rows = [t for t in found if t.id not in extra]
    listed = [t for t in found if t.id in set(split.listed)]
    if Counter(split.boxes) != Counter(_counted(t.state) for t in listed):
        raise progress_write.Refused(f"boxes on the old page: {_counts(split.boxes)}; in the plans: "
                                     f"{_counts([_counted(t.state) for t in listed])}; nothing written")
    if len(rows) != len(items):
        raise progress_write.Refused(f"{len(items)} rows on the old page, {len(rows)} in the plans; nothing written")

    titles = [" ".join(t.title.split()) for t in rows]
    want = [" ".join(grouping._row(item, today).title.split()) for item in items]
    for title, item in sorted(zip(want, items), key=lambda pair: -len(pair[0])):
        at = next((n for n, full in enumerate(titles) for t in (full, full.removesuffix(f" {LATER}"))
                   if t == title or t.startswith(f"{title} (needs: ")), None)
        if at is None:
            raise progress_write.Refused(f"line {item.line} ({item.id}) is not in exactly one plan; nothing written")
        del titles[at]

    before, after = _said(split, items), [_counted(t.state) for t in rows]
    if Counter(before) != Counter(after):
        raise progress_write.Refused(f"counts differ, before: {_counts(before)}, after: {_counts(after)}; "
                                     "nothing written")
    written = {t.id: t for t in rows}
    for t in written.values():  # `land`, `later` and a wait for a task are open work in the old page's words
        kind = _counted(t.state)
        t.state = pi.State(kind, "" if kind == "open" else t.state.arg, t.state.why)
    writer._refuse([(i.line, i.id, source.task_row(lines, i.line, written[split.rows[i.line]], today, set(split.ids), i.fix,
                                                   i.user, split.by_map)) for i in items if i.line not in split.said])
    split_day = f"no one date on the row; dated the day of the split, {today}"
    split.notes += [f"line {i.line} ({i.id}): {split_day}" for i in items
                    if (kind := written[split.rows[i.line]].state.kind) in writer.FINISHED
                    and not source.stated_date(lines, i.line, kind)]
    made_from = {}
    for _plan, path, idents in split.plans:
        if not idents:
            continue
        text = split.files[path].decode("utf-8").replace("\r\n", "\n")
        for t in pi.read_plan(text).tasks:
            title = t.title
            if t.id in idents:  # a short cell: the whole title stands under the heading
                title = pi.full_title(pi.task_section(text, int(t.id.partition(".")[2]))) or title
            made_from[t.id] = (_counted(split.was.get(t.id, (t.state,))[0]), text, f"{title}\n{t.done_when}")
    writer._refuse([(entry.lines[0], entry.section, source.entry_row(lines, entry.lines, *made_from[ident]))
                    for entry, ident in split.entries])
    split.notes += [f"line {entry.lines[0]} ({entry.section}): {split_day}" for entry, _id in split.entries if entry.checked]
    return (after + [_counted(t.state) for t in listed],
            [_counted(t.state) for t in found if t.id in extra - set(split.listed)])


def _ranges(numbers: list[int]) -> str:
    """`5-9, 12` for sorted line numbers."""
    spans: list[list[int]] = []
    for n in sorted(set(numbers)):
        if spans and n == spans[-1][1] + 1:
            spans[-1][1] = n
        else:
            spans.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in spans)


def _notes(notes: list[str], today: str) -> list[str]:
    """`notes`, with the many rows dated the day of the split in one."""
    day = f": no one date on the row; dated the day of the split, {today}"
    undated = [note for note in notes if note.endswith(day)]
    if len(undated) <= _LONG_NOTES:
        return notes
    at = [int(note.split()[1]) for note in undated]
    return [f"{len(undated)} rows have no one date; dated the day of the split, {today}: lines {_ranges(at)}",
            *(note for note in notes if not note.endswith(day))]


def _unmatched(found: list[tuple[str, str]], fix: bool, by_map: bool = False) -> list[str]:
    if len(found) <= _LONG_NOTES:
        return [f"unmatched: {old or '(no ID)'}: {why}" for old, why in found]
    reasons: dict[str, list[str]] = {}
    needing: list[str] = []
    for old, why in found:
        head, _, rest = why.partition(": ")
        if head == "unknown need":  # each of these tasks keeps the words, so they are counted and not repeated
            needing.append(old)
        else:
            reasons.setdefault(head, []).append(f"{old or '(no ID)'}" + (f" ({rest})" if rest else ""))
    lines = [f"unmatched: {head}: {', '.join(olds)}" for head, olds in reasons.items()]
    if needing:
        effect = "see `unresolved needs`" if fix else "`next` does not hold those tasks back"
        kept = "as `(needs: ...)` in its plan file"
        if by_map:
            effect, kept = "the plans' Needs from the map order them", "in the notes under its task"
        lines.append(f"unmatched: unknown need: {len(needing)} needs of {len(set(needing))} rows, none guessed, so "
                     f"{effect}; each keeps the words {kept}")
    return lines


def _archived(left: list) -> list[str]:
    if len(left) <= _LONG_ARCHIVE:
        return [f"kept in the archive only: line {f.line} ({f.heading or 'no heading'}): {f.name}" for f in left]
    headings: dict[str, list[int]] = {}
    for f in left:
        headings.setdefault(f.heading or "no heading", []).append(f.line)
    return [f"kept in the archive only: {len(left)} lines, by heading (the text is in {writer.ARCHIVE})",
            *(f"  {heading}: lines {_ranges(at)}" for heading, at in headings.items())]


def _report(split: writer.Split, after: list[str], others: list[str], fix: bool, today: str) -> None:
    items = split.items
    print(f"before: {_counts(_said(split, items) + split.boxes)}")
    print(f"after: {_counts(after)}")
    print(f"states written: {_written(split)}")
    print(f"from other sections: {_counts(others)}")
    if split.merged or split.said:
        print(f"plan map: {split.merged} rows folded into another task, {len(split.said)} rows with the map's state "
              "over the page's")
    if split.was:
        print(f"states overridden: {len(split.was)} tasks, by a pick on the old page or by --states")
    for note in _notes(split.notes, today):
        print(f"note: {note}")
    for name in REPORTED:
        if count := sum(bool(i.cells.get(name, "").strip("-\u2013\u2014 ")) for i in items):
            print(f"note: column `{name}` is kept only in the archive ({count} rows)")
    for title, count, lines, text_lines in split.archived:
        said = [f"{count} item{'s' * (count != 1)}, lines {_ranges(lines)}"] if count or not text_lines else []
        said += [f"text lines {_ranges(text_lines)}"] if text_lines else []
        print(f"note: `{title}` is kept in the archive only: {'; '.join(said)}")
    for text in _unmatched(split.unmatched, fix, split.by_map):
        print(text)
    archived = {title for title, *_rest in split.archived}
    for heading, rows in split.skipped:
        moved = " (a section whose rows become tasks: see `from other sections`)" \
            if heading.lower().startswith(writer._SECTIONS) and heading not in archived else ""
        print(f"skipped: {heading or '(no heading)'}: {rows} rows{moved}")
    for text in _archived(split.left):
        print(text)
    extra = set(split.extra)
    for ident, path, idents in split.plans:
        other = sum(i in extra for i in idents)
        also = f", {other} from other sections" if other else ""
        print(f"plan {ident} {path}: {len(idents) - other} tasks from the old page{also}")
    if fix:
        print(f"leftovers: {len(split.leftovers)}")
        for text in source.by_reason(split.leftovers):
            print(f"leftover: {text}" if text.startswith("line ") else text)
    if fix or split.unresolved:
        print(f"unresolved needs: {len(split.unresolved)}")
        for text in source.by_reason(split.unresolved):
            print(f"need: {text}" if text.startswith("line ") else text)


def _parse(argv: list[str]) -> tuple:
    dry, fix, rest = False, False, list(argv)
    paths: dict[str, str | None] = dict.fromkeys(("--map", "--leftovers", "--names", "--plan-map", "--states"))
    sections: list[tuple[str, str]] = []
    while rest:
        arg = rest.pop(0)
        if arg == "--dry-run":
            dry = True
        elif arg == "--fix":
            fix = True
        elif arg == "--section":
            title, mark, role = (rest.pop(0) if rest else "").rpartition("=")
            if not (mark and title.strip() and role in _ROLES):
                raise ValueError('--section needs "Title=open|waiting|archive": open or waiting, or archive for a '
                                 'section read by name')
            sections.append((title.strip(), role))
        elif arg in paths and rest:
            paths[arg] = rest.pop(0)
        else:
            raise ValueError(f"{arg} needs a path" if arg in paths else f"unknown argument {arg!r}")
    if paths["--leftovers"] and not fix:
        raise ValueError("--leftovers goes with --fix")
    return dry, fix, paths["--map"], paths["--leftovers"], sections, paths["--names"], paths["--plan-map"], paths["--states"]


def _names(path: str | None) -> dict[str, plan_map.Named]:
    return plan_map.read_names(Path(path).read_text(encoding="utf-8")) if path else {}


def _new_file(root: Path, flag: str, target: str | None, split: writer.Split) -> Path | None:
    if not target:
        return None
    path = Path(target).resolve()
    if path.exists() or not path.parent.is_dir() or path in {(root / rel).resolve() for rel in split.files}:
        raise progress_write.Refused(f"{flag} {target}: the file exists or its folder does not; nothing written")
    return path


def _save_new(path: Path | None, text: str) -> None:
    if path:
        with open(path, "x", encoding="utf-8", newline="\n") as handle:
            handle.write(text)


def split_cmd(argv: list[str], ctx: dict, root: Path) -> int:
    try:
        dry, fix, target, listing, sections, names, plans_by, states_by = _parse(argv)
    except ValueError as exc:
        print(f"orchkit: progress: split: {exc}", file=sys.stderr)
        return USAGE
    today = pi.today()
    try:
        by_map = Path(plans_by).read_text(encoding="utf-8") if plans_by else None
        states = plan_map.read_states(Path(states_by).read_text(encoding="utf-8")) if states_by else []
        split = writer.build(root, ctx["cfg"], today, fix, sections, _names(names), by_map, states)
        # `build` has read the page: it exists and is UTF-8.
        page = (root / ctx["cfg"]["progress"]["page"]).read_bytes().decode("utf-8")
        after, others = _prove(split, split.items, page.split("\n"), today)
        map_path = None if dry else _new_file(root, "--map", target, split)
        leftovers = None if dry else _new_file(root, "--leftovers", listing, split)
        _report(split, after, others, fix, today)
        if dry:
            print("dry run: nothing written")
            return OK
        if split.unresolved:
            raise progress_write.Refused(f"{len(split.unresolved)} needs (listed above) are unresolved; correct those "
                                         "Needs cells or rows, then split again; nothing written")
        if split.leftovers and not leftovers:
            raise progress_write.Refused(f"{len(split.leftovers)} leftovers (listed above) would be in no plan; give "
                                         "--leftovers PATH, a new file for the list; nothing written")
        writer.write(root, split.files)
        _save_new(map_path, "".join(f"{old}\t{new}\n" for old, new in split.ids.items()))
        _save_new(leftovers, "".join(f"line {n}\t{name}\t{why}\n" for n, name, why in split.leftovers))
    except writer.AlreadySplit as exc:
        print(f"nothing to do: {exc.message}")
        return OK
    except (progress_write.Refused, PageError) as exc:
        print(f"orchkit: progress: split: {getattr(exc, 'message', exc)}", file=sys.stderr)
        return REPORT
    except OSError as exc:
        print(f"orchkit: progress: split: {exc}", file=sys.stderr)
        return BROKEN
    print(f"wrote {len(split.files)} files; run `orchkit progress check`, then commit them on a docs-only branch")
    return OK
