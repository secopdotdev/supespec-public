"""Builds the generated zone bodies of the progress page from plan files, spec folders, git and STATE.md files.

`build(root, cfg, page)` returns a body for every zone in `progress_page.ZONES`; nothing here writes a file. The
hand-written text of the page is only read: the Objectives table (its Done cells are recomputed), the Note column of the
Plans table, the `Dropped notes:` lines, the group claims and the `landed` lines.

Choices a reader needs (the rest follows the module docstrings of `progress_page` and `progress_sources`):
  - the branch of record is `[project] integration_branch`; a plan is merged when its landed sha is reachable from it;
  - a plan with no landed line gets one only from `merged_by_subject` or from an earlier `merging (tip <sha>)` row whose
    sha is now reachable; a `landed` line is never removed;
  - an earlier `merging (tip <sha>)` row is carried by a plain refresh while its sha is still an ancestor of HEAD and
    not yet on the branch of record; a new one is written only when `finishing` is given;
  - links in generated rows are written relative to the directory of the page and read back relative to it;
  - a group row `<name> (<n> plans)` replaces the merged plans a group glob claims; its Status is a bare `✅`;
  - a spec with no plan gets a `no plan: [<title>](<spec>)` row, so its Note survives like any other.
"""
from __future__ import annotations

import datetime
import fnmatch
import glob
import posixpath
import re
from dataclasses import dataclass
from pathlib import Path

from orchkit.config import ConfigError
from orchkit import layout, ledgerview, paths, progress_index as pi, progress_page as pp, progress_sources as src, roots

DONE, MERGING, ACTIVE, BLOCKED, TODO = "✅", "merging", "🔶", "⛔", "⬜"
UNCLASSIFIED = "⬜ unclassified"
_MERGING_ROW = re.compile(r"^merging \(tip ([0-9a-fA-F]{7,40})\)$")
_CONFLICT = re.compile(r"^(<{7}|={7}|>{7})(?: |$)")
_DROPPED = re.compile(r"^\s*[-*]\s+(\S+):\s+(.*?)\s*$")
_GROUP_ROW = re.compile(r"^(.+) \((\d+) plans\)$")
_AGENT_ID = re.compile(r"(?<![A-Za-z0-9])agent-[0-9a-f]{6,}(?![A-Za-z0-9])")
_SPEC_TITLE = re.compile(r"^#\s+(?:Feature Specification:\s*)?(.+?)\s*$")


class BuildError(ValueError):
    """Input the page cannot be built from; the message names the reason."""


# ---------------------------------------------------------------- small helpers

def bar(done: int | None, total: int | None) -> str:
    """Ten cells of `▰` and `▱`, then ` <done>/<total>`; `–` when there is no count."""
    if not total or total < 0:
        return "–"
    done = max(0, min(done or 0, total))
    filled = int(10 * done / total + 0.5)
    return "▰" * filled + "▱" * (10 - filled) + f" {done}/{total}"


def scrub(text: str) -> str:
    """Generated text never carries an `agent-<id>` (ledgerview reads those lines from the root page)."""
    return _AGENT_ID.sub("agent-…", text)


def _cell(text: str) -> str:
    """Text safe inside a table cell of generated content: no pipe, no raw HTML."""
    return " ".join(text.split()).replace("|", "\\|").replace("<", "&lt;")


def _note_cell(text: str) -> str:
    """A hand Note as a cell: its bytes as written, with only the pipes escaped again (the parse took them out)."""
    return text.replace("|", "\\|")


def _row(cells: list[str]) -> str:
    return "| " + " | ".join(cells) + " |"


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    return [_row(header), "|" + "---|" * len(header)] + [_row(r) for r in rows]


def _body(lines: list[str]) -> str:
    return "\n".join(lines) + "\n\n"


def _age(updated: str | None, now: float) -> str:
    if not updated:
        return "unknown"
    try:
        got = datetime.datetime.fromisoformat(updated.replace("Z", "+00:00"))
    except ValueError:
        return "unknown"
    if got.tzinfo is None:
        got = got.replace(tzinfo=datetime.timezone.utc)
    seconds = max(0, int(now - got.timestamp()))
    if seconds < 60:
        return "<1 min"
    if seconds < 3600:
        return f"{seconds // 60} min"
    if seconds < 48 * 3600:
        return f"{seconds // 3600} h"
    return f"{seconds // 86400} d"


@dataclass
class _Plan:
    info: src.PlanInfo
    mark: str  # DONE, MERGING, ACTIVE, BLOCKED or TODO
    status: str  # the Status cell text
    tasks: str  # the Tasks cell text
    sha: str | None  # landed sha7 when merged
    state: src.PlanState | None


# ---------------------------------------------------------------- reading the existing page

def _existing_status(page: pp.Page) -> dict[str, str]:
    """Plan path (as written on the page, resolved by the caller) -> Status cell, from the current plans zone."""
    body = page.zones["plans"]
    header = pp._header_cells(body)
    col = pp._column(header, "status", 2)
    out = {}
    for _i, cells in pp._data_rows(body):
        link = pp._LINK.search(cells[0]) if cells else None
        if link and 0 <= col < len(cells):
            out[link.group(2)] = cells[col]
    return out


def _dropped_lines(body: str) -> dict[str, str]:
    out, inside = {}, False
    for line in body.split("\n"):
        line = line.rstrip("\r")
        if line.strip() == "Dropped notes:":
            inside = True
            continue
        m = _DROPPED.match(line) if inside else None
        if m:
            out[m.group(1)] = m.group(2)
    return out


NO_SPEC_MD = "(no spec.md)"
_PLAIN_SPEC = re.compile(r"^no plan: (.+) " + re.escape(NO_SPEC_MD) + "$")


def _plain_spec_notes(body: str) -> dict[str, str]:
    """first cell -> Note of each `no plan: <folder> (no spec.md)` row: it has no link, so `progress_page` reads no Note from it."""
    header = pp._header_cells(body)
    col = pp._column(header, "note", -1)
    out = {}
    for _i, cells in pp._data_rows(body):
        if cells and _PLAIN_SPEC.match(cells[0]) and -len(cells) <= col < len(cells):
            out[cells[0]] = pp._unescape(cells[col])
    return out


def row_keys(body: str) -> list[tuple[str, str]]:
    """(kind, key) for each row of a plans body: plan and spec rows by path, group rows by name."""
    out = []
    for _i, cells in pp._data_rows(body):
        if not cells:
            continue
        link = pp._LINK.search(cells[0])
        group = _GROUP_ROW.match(cells[0])
        if link and cells[0].startswith("no plan:"):
            out.append(("spec", link.group(2)))
        elif link:
            out.append(("plan", link.group(2)))
        elif _PLAIN_SPEC.match(cells[0]):
            out.append(("spec", _PLAIN_SPEC.match(cells[0]).group(1)))
        elif group:
            out.append(("group", group.group(1)))
    return out


def settle_objectives(body: str) -> str:
    """The objectives body with conflict marker lines removed and then-identical lines merged; unchanged when it has none."""
    lines = body.split("\n")
    if not any(_CONFLICT.match(line.rstrip("\r")) for line in lines):
        return body
    out, seen = [], set()
    for line in lines:
        bare = line.rstrip("\r")
        if _CONFLICT.match(bare):
            continue
        if pp._is_row(bare):
            if bare in seen:
                continue
            seen.add(bare)
        out.append(line)
    return "\n".join(out)


def _updated(state: src.PlanState) -> datetime.datetime:
    return src._when(state)[0]


def _finishing_state(named: list[src.PlanState], branch: str | None) -> src.PlanState:
    """The STATE.md `--finishing` is about, when a worktree holds several: the one whose plan has the slug of the current
    branch, else the newest `Updated:`. A tie on that is ambiguous and raises, naming the candidates."""
    if len(named) == 1:
        return named[0]
    pool = named
    if branch:
        mine = [s for s in named if src.branch_slug(branch) in src.plan_slugs(Path(s.plan).stem)]
        pool = mine or named
    ranked = sorted(pool, key=_updated, reverse=True)
    if len(ranked) > 1 and _updated(ranked[0]) == _updated(ranked[1]):
        names = ", ".join(sorted(s.plan for s in pool))
        raise BuildError(f"--finishing: several STATE.md files in this worktree, none newer than the rest and none matching "
                         f"the branch; remove the stopped ones or name the plan by its branch: {names}")
    return ranked[0]


def derive_objectives(objectives: list[pp.Objective], by_path: dict[str, "_Plan"], resolve, link_to) -> tuple[dict[int, str], list[list[str]]]:
    """(Done mark by objective row, Missing rows) worked out from the plan rows alone. `build` calls it with the rows it is
    writing and `check` with the rows the page holds, so a Done cell or a Missing table that no plan row supports shows."""
    done_marks: dict[int, str] = {}
    missing: list[list[str]] = []
    for obj in objectives:
        found = [by_path[resolve(t)] for t in obj.plans if resolve(t) in by_path]
        if found and all(p.mark == DONE for p in found):
            mark = DONE
        elif any(p.mark != TODO for p in found):
            mark = ACTIVE
        else:
            mark = TODO
        done_marks[obj.row] = mark
        if mark != DONE:
            if found:
                delivered = ", ".join(f"[{_cell(p.info.name)}]({link_to(p.info.path)})" for p in found)
                state = ", ".join(p.status if p.mark != ACTIVE else f"{p.status} {p.tasks}" for p in found)
            else:
                delivered, state = "nobody yet", "–"
            missing.append([obj.requirement, delivered, state])
    return done_marks, missing


def missing_zone(objectives: list[pp.Objective], missing: list[list[str]]) -> str:
    if missing:
        return _body(_table(["Missing functionality", "Delivered by", "Plan state"], missing))
    if objectives:
        return "*Nothing missing: every objective is done.*\n\n"
    return "*No objectives listed yet.*\n\n"


def merged_count(plans: list["_Plan"]) -> tuple[int, int]:
    """(plans merged or merging, plans listed): the header's `Plans merged` bar."""
    return sum(1 for p in plans if p.mark in (DONE, MERGING)), len(plans)


# ---------------------------------------------------------------- build

def build(root: Path, cfg: dict, page: pp.Page, include_state: bool = True, finishing: str | None = None,
          hold_lag: bool = False, picked: dict | None = None) -> dict[str, str]:
    """The zone bodies. `hold_lag` is for the gate: a plan counts as merged only when the page already records it (a
    `landed` line), so a merge that landed since the last refresh changes no row (a group glob would otherwise fold
    the plan into its group row). Status cells are blanked by `progress_page.mask`, so none is worked out for it.
    With `finishing`, a dict given as `picked` receives the STATE.md the finish is about, as `picked["state"]`."""
    root = Path(root)
    head7 = src.head(root)
    if head7 is None:
        raise BuildError("no commit yet: HEAD is unborn")
    try:
        branch = src.integration(root, cfg, strict=not hold_lag).ref  # the gate (`hold_lag`) is judged by `broken_input` first
    except (ConfigError, RuntimeError) as exc:  # the page is never rebuilt against a ref that does not exist
        raise BuildError(str(exc)) from exc
    page_dir = posixpath.dirname(cfg["progress"]["page"].replace("\\", "/")) or "."

    def link_to(path: str) -> str:
        return posixpath.relpath(path, page_dir)

    def resolve(link: str) -> str:
        return posixpath.normpath(posixpath.join(page_dir, link.split("#")[0]))

    plan_list = src.plans(root, cfg)
    spec_dirs = src.specs(root, cfg)
    state_map = src.states(root, cfg) if include_state else {}
    now = paths.now()
    project = roots.project_root(root)

    # ---- notes: hand-written column plus kept dropped lines; table notes win
    notes = _dropped_lines(page.zones["plans"])
    notes.update({resolve(k): v for k, v in page.notes.items()})
    plain_notes = _plain_spec_notes(page.zones["plans"])

    # ---- merged: landed lines, earlier merging rows, subject matches
    landed = dict(page.landed)
    reach_cache: dict[tuple[str, str], bool | None] = {}

    def reach(sha: str, ref: str = branch) -> bool | None:
        key = (sha, ref)
        if key not in reach_cache:
            reach_cache[key] = src.reachable(root, sha, ref)
        return reach_cache[key]

    old_status = {resolve(k): v for k, v in _existing_status(page).items()}
    merged: dict[str, str] = {}
    carried: dict[str, str] = {}
    for plan in plan_list:
        path = plan.path
        if path in landed:
            if reach(landed[path]) is True:
                merged[path] = landed[path][:7]
            continue
        hit = _MERGING_ROW.match(old_status.get(path, ""))
        tip = hit.group(1) if hit else None
        if hold_lag:
            continue  # the page does not record this plan as landed: it stays an ordinary row
        if tip and reach(tip) is True:
            landed[path] = tip
            merged[path] = tip[:7]
            continue
        if tip and reach(tip, "HEAD") is True:
            carried[path] = tip[:7]
        found = src.merged_by_subject(root, plan, branch)
        if found:
            landed[path] = found[:7]
            merged[path] = found[:7]
            carried.pop(path, None)

    merging = dict(carried)
    if finishing:
        mine = Path(root).resolve()
        named = [s for s in state_map.values() if Path(s.worktree).resolve() == mine]
        if not named:
            raise BuildError("--finishing needs a STATE.md in this worktree that names the plan being finished")
        chosen = _finishing_state(named, src.current_branch(root))
        if chosen.plan not in {p.path for p in plan_list}:
            raise BuildError(f"--finishing: the plan {chosen.plan} named by STATE.md is not one of the listed plans")
        if picked is not None:
            picked["state"] = chosen
        if chosen.plan not in merged:
            merging[chosen.plan] = finishing[:7]

    # ---- objectives
    objectives = page.objectives
    linked: set[str] = {resolve(t) for obj in objectives for t in obj.plans}

    # ---- plan rows
    plans: list[_Plan] = []
    for info in plan_list:
        state = state_map.get(info.path)
        if info.path in merged:
            mark, sha = DONE, merged[info.path]
            status = f"{DONE} {sha}"
            tasks = bar(info.heading_total, info.heading_total)
        else:
            sha = None
            if info.path in merging:
                mark, status = MERGING, f"merging (tip {merging[info.path]})"
            elif state is not None:
                mark = BLOCKED if state.status.strip().lower() == "blocked" else ACTIVE
                status = mark
            else:
                mark = TODO
                status = UNCLASSIFIED if info.path not in linked and not notes.get(info.path) else TODO
            if state is not None:
                tasks = bar(state.done, state.total) if state.total is not None else bar(0, info.heading_total)
            else:
                tasks = bar(0, info.heading_total)
        plans.append(_Plan(info, mark, status, tasks, sha, state))
    by_path = {p.info.path: p for p in plans}

    # ---- specs and titles
    title_cache: dict[str, tuple[str, str]] = {}

    def spec_link(spec_dir: str) -> tuple[str, str | None]:
        """(title, link target) of a spec folder; the target is None when the folder has no spec.md (no link is written)."""
        if spec_dir not in title_cache:
            file = Path(root) / spec_dir / "spec.md"
            title = Path(spec_dir).name
            try:
                for line in file.read_text(encoding="utf-8-sig", errors="replace").splitlines():
                    m = _SPEC_TITLE.match(line)
                    if m and line.startswith("# "):
                        title = m.group(1)
                        break
            except OSError:
                pass
            target = f"{spec_dir}/spec.md" if file.is_file() else None
            title_cache[spec_dir] = (title, target)
        return title_cache[spec_dir]

    def delivers(info: src.PlanInfo) -> str:
        parts = []
        if info.summary:
            parts.append(_cell(pp.trim(info.summary)))
        if info.spec_dir:
            title, target = spec_link(info.spec_dir)
            parts.append(f"([{_cell(title)}]({link_to(target)}))" if target else f"({_cell(title)} {NO_SPEC_MD})")
        return " ".join(parts)

    # ---- plans zone
    claimed: dict[str, list[str]] = {}  # group index -> merged plan paths it collapses
    taken: set[str] = set()
    for gi, (glob, _name) in enumerate(page.groups):
        for p in plans:
            if p.mark == DONE and p.info.path not in taken and fnmatch.fnmatchcase(p.info.path, glob):
                claimed.setdefault(str(gi), []).append(p.info.path)
                taken.add(p.info.path)
    rows: list[list[str]] = []
    live: set[str] = set()
    for p in plans:
        live.add(p.info.path)
        if p.info.path in taken:
            continue
        rows.append([scrub(f"[{_cell(p.info.name)}]({link_to(p.info.path)})"), scrub(delivers(p.info)), p.status, p.tasks,
                     _note_cell(notes.get(p.info.path, ""))])
    for gi, (glob, name) in enumerate(page.groups):
        members = claimed.get(str(gi))
        if members:
            rows.append([scrub(f"{_cell(name)} ({len(members)} plans)"), scrub(f"`{_cell(glob)}`"), DONE, "–", ""])
    planned_specs = {p.info.spec_dir for p in plans if p.info.spec_dir}
    for spec_dir in spec_dirs:
        if spec_dir in planned_specs:
            continue
        title, target = spec_link(spec_dir)
        if target is None:  # no spec.md: plain text, so no link names it; the Note is read back from the row's own text
            first = scrub(f"no plan: {_cell(title)} {NO_SPEC_MD}")
            note = plain_notes.get(first, "")
            rows.append([first, "", TODO if note else UNCLASSIFIED, "–", _note_cell(note)])
            continue
        key = target
        live.add(key)
        status = UNCLASSIFIED if key not in linked and not notes.get(key) else TODO  # the plan rows' rule
        rows.append([scrub(f"no plan: [{_cell(title)}]({link_to(target)})"), "", status, "–", _note_cell(notes.get(key, ""))])
    dropped = {k: v for k, v in notes.items() if k not in live and v}
    if rows or dropped:
        lines = _table(["Plan", "Delivers", "Status", "Tasks", "Note"], rows)
        if dropped:
            lines += ["", "Dropped notes:", ""] + [f"- {k}: {v}" for k, v in sorted(dropped.items())]
        plans_body = _body(lines)
    else:
        plans_body = "*No plans found. Check `[progress] plans` in `.supespec/orchkit.toml`.*\n\n"

    # ---- objective marks and missing
    done_marks, missing = derive_objectives(objectives, by_path, resolve, link_to)
    try:
        objective_body = settle_objectives(pp.with_done(page.zones["objective-marks"], done_marks))
    except ValueError as exc:
        raise BuildError(f"the Objectives table cannot take a Done mark: {exc}") from exc
    missing_body = missing_zone(objectives, missing)

    # ---- landed
    if landed:
        landed_body = _body([f"- {k}: {v}" for k, v in sorted(landed.items())])
    else:
        landed_body = "*No merged plan recorded yet.*\n\n"

    # ---- resume
    resume_rows = []
    for p in plans:
        if p.mark == DONE:
            continue
        st = p.state
        link = f"[{_cell(p.info.name)}]({link_to(p.info.path)})"
        if st is None:
            resume_rows.append([link, "–", "–", "–", "no state"])
            continue
        stopped = " ".join(x for x in [st.last or "", f"(blockers: {st.blockers})" if st.blockers else ""] if x) or "–"
        place = posixpath.relpath(Path(st.worktree).resolve().as_posix(), project.as_posix())  # no home directory in the page
        where = f"`{st.branch}` at {place}" if st.branch else place
        try:
            shown = Path(st.file).relative_to(st.worktree).as_posix()
        except ValueError:  # linked from outside its worktree
            shown = posixpath.relpath(Path(st.file).as_posix(), project.as_posix())
        extra = f" ({st.count} states)" if st.count > 1 else ""
        resume_rows.append([link, _cell(stopped), _cell(st.next or "–"), _cell(where),
                            f"{shown} updated {_age(st.updated, now)}{extra}"])
    if resume_rows:
        resume_body = _body(_table(["Plan", "Stopped at", "Next", "Resume in", "State"], resume_rows))
    else:
        resume_body = "*No unfinished plan.*\n\n"

    # ---- header
    count, total = merged_count(plans)
    date = datetime.datetime.fromtimestamp(now, datetime.timezone.utc).date().isoformat()
    header_body = _body([f"- Plans merged: {bar(count, total)}", f"- Refreshed: {date} ({head7})",
                         f"- Branch of record: {cfg['project']['integration_branch']}"])
    bodies = {"header": header_body, "objective-marks": objective_body, "missing": missing_body, "plans": plans_body,
              "landed": landed_body, "resume": resume_body}
    # Hand bytes stay as they are, and a hand Note outranks the scrub (FR-004): the Objectives table (but for its Done marks),
    # the Note cells and the Dropped notes lines of the plans zone are not scrubbed; every generated cell of it is, above.
    return {name: body if name in ("objective-marks", "plans") else scrub(body) for name, body in bodies.items()}


# ---------------------------------------------------------------- rulings and deferred findings (`--finishing`)
# A deferral is a ledger line `T<n>: deferred <finding>: <why>` (also as `ledger note --event note` writes it:
# `T<n>: note: deferred <finding>: <why>`). The finding is the text up to the first colon; the idempotence key of a
# Carry-over row is the plan stem plus that finding. `harvest` reads the ledger the chosen STATE.md names and works out
# the committed rulings file and the Carry-over rows still missing; `add_carry_rows` appends them; nothing here writes.

DEFERRAL = re.compile(r"(?i)^\s*(?:[-*+]\s+|\d+[.)]\s+)?\**(T\d+[a-z]?)\**:\s*(?:note:\s*)?deferred\s+([^:\n]+?)\s*(?::\s*(.*?))?\s*$")
_STATE_LEDGER = re.compile(r"^Ledger:[ \t]*(.*?)\s*$", re.M)
_CARRY_COLUMNS = {"open task": 0, "from plan": 1, "why it is open": 2, "target plan": 3}


@dataclass
class Harvest:
    path: str | None  # repo-relative rulings file; None when there is no ledger to read
    body: str | None
    rows: list[list[str]]  # Carry-over rows to add: open task, from plan, why it is open, target plan
    added: list[str]  # `added carry-over <stem>: <finding>`, one per row
    notes: list[str]  # one line saying what was or was not written


_DATED = re.compile(r"(\d{4}-\d{2}-\d{2})-(.+)")
_RULINGS_END = "-rulings.md"


def rulings_stem(name: str, stems: set[str]) -> str:
    """The plan stem a rulings file is for: its name without the ending, or also without a date the plan's name lacks."""
    stem = name[: -len(_RULINGS_END)]
    dated = _DATED.fullmatch(stem)
    return dated[2] if stem not in stems and dated and dated[2] in stems else stem


def rulings_relpath(root: Path, plan: str) -> str:
    """The committed rulings file of a plan. One already beside the plan (`reviews/`, the old place) is kept up to date;
    else it goes to the table's rulings place, under its table name. A plan name with no date gets the plan's own `date:`
    header, else today's, and a later run finds that file again."""
    stem = posixpath.splitext(posixpath.basename(plan))[0]
    old = posixpath.join(posixpath.dirname(plan), "reviews", f"{stem}{_RULINGS_END}")
    if (Path(root) / old).is_file():
        return old
    table = layout.load()
    place = layout.place(table, "rulings")
    dated = _DATED.fullmatch(stem)
    if dated:
        day, topic = dated.groups()
    else:
        found = sorted((Path(root) / place).glob(f"????-??-??-{glob.escape(stem)}{_RULINGS_END}"))
        if found:
            return f"{place}/{found[-1].name}"
        try:
            head = pi._front_matter((Path(root) / plan).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            head = {}
        day, topic = head.get("date", "").strip(), stem
        if not layout.DATE.fullmatch(day):
            day = pi.today()
    return f"{place}/{table.types['rulings'].name.format(date=day, topic=topic)}"


def deferrals(text: str) -> list[tuple[str, str, str]]:
    """(task, finding, why) of each deferral line of `text`, in order."""
    out = []
    for line in text.splitlines():
        m = DEFERRAL.match(line)
        if m:
            out.append((m.group(1).upper(), " ".join(m.group(2).split()), " ".join((m.group(3) or "").split())))
    return out


def _deferral_line(task: str, finding: str, why: str) -> str:
    return f"{task}: deferred {finding}" + (f": {why}" if why else "")


def rulings_body(stem: str, ledger: str) -> tuple[str, list[tuple[str, str, str]]]:
    """(the rulings file text, the deferrals): the ruling lines without their `L<n>:` prefix, then the deferral lines."""
    rulings = [m.group(1).rstrip() for line in ledger.splitlines() if (m := ledgerview.RULING.match(line))]
    found = deferrals(ledger)
    lines = [f"# Rulings and deferred findings: {stem}", "",
             "Written by `orchkit progress refresh --finishing` from the build ledger; each run overwrites it.", "",
             "## Rulings", ""]
    lines += [f"- {r}" for r in rulings] or ["None recorded."]
    lines += ["", "## Deferred findings", ""]
    lines += [f"- {_deferral_line(*d)}" for d in found] or ["None recorded."]
    return "\n".join(lines) + "\n", found


def carry_keys(cell: str, resolve) -> set[str]:
    """What a Carry-over `From plan` cell can name: its text, and each link's text, target and resolved path."""
    keys = {cell.strip().lower()}
    for m in pp._LINK.finditer(cell):
        keys |= {m.group(1).strip().lower(), m.group(2).strip().lower(), resolve(m.group(2)).lower()}
    return keys


_TASK_TAG = re.compile(r"\(\s*(T\d+[a-z]?)\s*\)\s*$", re.I)


def carry_whys(page: pp.Page) -> list[str]:
    """The `Why it is open` cell of each Carry-over row, aligned with `page.carry_over`."""
    body = pp._section_text(page.text, "Carry-over")
    col = pp._column(pp._header_cells(body), "why it is open", 2)
    task_col, plan_col = pp.carry_columns(body)
    return [cells[col] if len(cells) > col else "" for _i, cells in pp._data_rows(body)
            if len(cells) >= 2 and len(cells) > max(task_col, plan_col) and cells[task_col]]


def carry_covers(carry: list[tuple[str, str]], stem: str, finding: str, resolve, task: str | None = None,
                 whys: list[str] | None = None) -> bool:
    """True when a Carry-over row comes from the plan `stem` and its Open task starts with `finding`. With `task` and
    `whys` (the Why cells), a row tagged `(T<n>)` covers only that task; an untagged (older) row covers any task."""
    want = _cell(finding).lower()
    for n, (row_task, origin) in enumerate(carry):
        keys = carry_keys(origin, resolve)
        named = stem.lower() in keys or any(posixpath.splitext(posixpath.basename(k))[0] == stem.lower() for k in keys if k.endswith(".md"))
        have = row_task.strip().lower()
        if not (named and (have == want or have.startswith(want + ":"))):
            continue
        tag = _TASK_TAG.search(whys[n]) if whys and n < len(whys) else None
        if task and tag and tag.group(1).upper() != task.upper():
            continue
        return True
    return False


def _ledger_text(state: src.PlanState) -> tuple[str | None, str]:
    """(the ledger text the STATE.md names, why there is none)."""
    try:
        hit = _STATE_LEDGER.search(state.file.read_text(encoding="utf-8-sig", errors="replace"))
    except OSError as exc:
        return None, f"cannot read {state.file}: {exc.strerror or exc}"
    value = hit.group(1).strip() if hit else ""
    if not value or value.lower() == "none":
        return None, "STATE.md names no ledger"
    path = Path(value)
    path = path if path.is_absolute() else Path(state.worktree) / path
    try:
        return path.read_text(encoding="utf-8"), ""
    except (OSError, UnicodeDecodeError) as exc:
        return None, f"cannot read the ledger {value}: {getattr(exc, 'strerror', None) or exc}"


def split_rulings(root: Path, cfg: dict) -> Harvest:
    """`--finishing` on a split page: the rulings file only (no Carry-over table there, so no rows and no merging row)."""
    mine = Path(root).resolve()
    named = [s for s in src.states(Path(root), cfg).values() if Path(s.worktree).resolve() == mine]
    if not named:
        return Harvest(None, None, [], [], ["rulings: no STATE.md in this worktree; no rulings file written"])
    state = _finishing_state(named, src.current_branch(Path(root)))
    stem = posixpath.splitext(posixpath.basename(state.plan))[0]
    ledger, why = _ledger_text(state)
    if ledger is None:
        return Harvest(None, None, [], [], [f"rulings: no ledger for {stem} ({why}); no rulings file written"])
    path = rulings_relpath(root, state.plan)
    body, found = rulings_body(stem, ledger)
    return Harvest(path, body, [], [], [f"rulings: wrote {path} ({len(found)} deferred)"])


def harvest(root: Path, cfg: dict, state: src.PlanState, page: pp.Page) -> Harvest:
    stem = posixpath.splitext(posixpath.basename(state.plan))[0]
    ledger, why = _ledger_text(state)
    if ledger is None:
        return Harvest(None, None, [], [], [f"rulings: no ledger for {stem} ({why}); no rulings file written"])
    page_dir = posixpath.dirname(cfg["progress"]["page"].replace("\\", "/")) or "."

    def resolve(link: str) -> str:
        return posixpath.normpath(posixpath.join(page_dir, link.split("#")[0]))

    path = rulings_relpath(root, state.plan)
    body, found = rulings_body(stem, ledger)
    rows, added, seen = [], [], set()
    whys = carry_whys(page)
    for task, finding, reason in found:
        key = (task, finding.lower())
        if key in seen or carry_covers(page.carry_over, stem, finding, resolve, task, whys):
            continue
        seen.add(key)
        rows.append([_cell(f"{finding}: {reason}" if reason else finding), _cell(stem), f"deferred at review ({task})", "unassigned"])
        added.append(f"added carry-over {stem}: {finding}")
    return Harvest(path, body, rows, added, [f"rulings: wrote {path} ({len(found)} deferred)"])


def add_carry_rows(text: str, rows: list[list[str]]) -> str:
    """`text` with each row (open task, from plan, why it is open, target plan) appended to the Carry-over table; the
    page is otherwise untouched. A Carry-over section with no table gets one."""
    if not rows:
        return text
    section, fence, header, last, end = None, None, None, None, len(text)
    for pos, line, raw in pp._scan(text):
        fence, is_fence = pp._fence_step(fence, line)
        if is_fence or fence is not None:
            continue
        if line.startswith("## "):
            if section == "Carry-over":
                end = pos
                break
            section = line[3:].strip()
        elif section == "Carry-over" and pp._is_row(line):
            if header is None and not pp._is_sep(line):
                header = [c.lower() for c in pp._cells(line)]
            last = (pos, raw)
    eol = "\r\n" if "\r\n" in text else "\n"
    if last is not None:
        names = header or list(_CARRY_COLUMNS)
        block = "".join(_row([r[_CARRY_COLUMNS[n]] if n in _CARRY_COLUMNS else "" for n in names]) + eol for r in rows)
        at = last[0] + len(last[1])
        return text[:at] + ("" if last[1].endswith("\n") else eol) + block + text[at:]
    head = _row(["Open task", "From plan", "Why it is open", "Target plan"]) + eol + _row(["---"] * 4) + eol
    lead = "" if end == 0 or text[:end].endswith(eol + eol) else (eol if text[:end].endswith("\n") else eol + eol)
    tail = eol if end < len(text) else ""
    return text[:end] + lead + head + "".join(_row(r) + eol for r in rows) + tail + text[end:]
