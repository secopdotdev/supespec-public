"""The gate of the progress page: `check` verifies `progress.md` against its rules and never writes.

`run(root, cfg, text, strict, disabled, notes)` returns one `Problem` per broken rule. `text=None` means the page is
missing. The caller maps that, and a tree that is not a repository or has no commit, to exit 2 (`broken_input`).
Lines that are not failures (`lag:`, `unclassified:`) are appended to `notes` when a list is given.

Order. The structural and coverage rules run first: `ledger-readable`, `required-sections-present`, `row-shape`,
`every-plan-file-covered`, `every-spec-directory-covered`, `row-points-to-real-file`. `generated-zone-current` runs only
when none of them fired (a rule in `disabled` still counts as fired), so a wrong input names one rule. The rules that
judge a claim run always: `merged-row-is-true`, `merged-row-tasks-resolved`, `objective-has-plans`,
`in-flight-branch-claimed`, `unfinished-plan-has-state`, `deferrals-have-carry-rows` (reads the committed
`<plan-stem>-rulings.md` files, never the ledger), `one-progress-page` (no second tracked file of the
page's name, `templates/` folders and `docs/research/*/ledgers/` aside). `disabled` removes a rule's problems from the result.

Choices a reader needs:
  - `generated-zone-current` compares `mask(zone, build(include_state=False))` with `mask(zone, page zone)` for every
    zone, so a merge landing, a branch moving or a STATE.md changing never fires it (lag, not staleness); the Done
    cells, the Missing table and the `Plans merged` count are then judged against the plan rows the page itself holds
    (`_page_consistency`), which no merge changes until the next refresh;
  - a branch is "named" by a text when it equals a whole token of it (split on whitespace, then strip surrounding
    backticks, quotes, parentheses and `,.;:`); never a substring;
  - the plan of a worktree's branch is the plan whose file stem has the same slug as the branch's last `/` segment
    (the slug rule of `progress_sources.merge_source_slug`);
  - the rebuild holds lag (`build(hold_lag=True)`): a plan is merged only when the page records its landed sha, so a
    plan a group glob claims keeps its own row after it merges, until the next refresh folds it into the group row;
  - a spec folder is named by a row when any link of the row points into it, or when a plan whose spec it is is covered
    by a group glob (the group row keeps no link).
"""
from __future__ import annotations

import fnmatch
import posixpath
import re
from dataclasses import dataclass
from pathlib import Path

from orchkit import layout, progress_build as pb, progress_page as pp, progress_sources as src

RULES: tuple[str, ...] = (
    "ledger-readable", "required-sections-present", "generated-zone-current", "every-plan-file-covered",
    "every-spec-directory-covered", "row-points-to-real-file", "merged-row-is-true", "merged-row-tasks-resolved",
    "objective-has-plans", "in-flight-branch-claimed", "unfinished-plan-has-state", "row-shape", "deferrals-have-carry-rows",
    "one-progress-page",
)
UNCLASSIFIED_RULE = "unclassified"  # not a gate rule: `--strict` turns each unclassified row into this failure
HAND_TICK_RULE = "objective-hand-tick"  # likewise: a WARN note, and under `--strict` a problem

_SHA = r"[0-9a-fA-F]{7,40}"
_STATUS_MERGED = re.compile(rf"^✅ ({_SHA})$")
_STATUS_MERGING = re.compile(rf"^merging \(tip ({_SHA})\)$")
_STATUS_PLAIN = frozenset({"🔶", "⬜", "⛔", "⬜ unclassified"})
_DONE_MARKS = frozenset({"✅", "🔶", "⬜", "⛔"})
_COUNT = re.compile(r"(\d+)\s*/\s*(\d+)\s*$")
_EDGE = "`\"'(),.;:"


@dataclass
class Problem:
    rule: str
    message: str


@dataclass
class _Row:
    n: int  # 1-based data row number in the Plans table
    cells: list[str]
    kind: str  # plan, spec, group or other
    link: tuple[str, str] | None  # (text, target as written) of the link in the first cell
    status: str

    @property
    def label(self) -> str:
        first = self.cells[0] if self.cells else ""
        return f"row {self.n} ({first[:50]})"


class _Page:
    """The page plus everything the rules read: rows, plan list, paths relative to the page."""

    def __init__(self, root: Path, cfg: dict, page: pp.Page):
        self.root, self.cfg, self.page = root, cfg, page
        self.branch = src.integration(root, cfg).ref
        self.strict = False
        self.page_dir = posixpath.dirname(cfg["progress"]["page"].replace("\\", "/")) or "."
        self.plans = src.plans(root, cfg)
        self.plan_paths = {p.path for p in self.plans}
        self.rows = self._rows()

    def resolve(self, link: str) -> str:
        return posixpath.normpath(posixpath.join(self.page_dir, link.split("#")[0]))

    def _rows(self) -> list[_Row]:
        body = self.page.zones["plans"]
        header = pp._header_cells(body)
        status_col = pp._column(header, "status", 2)
        rows = []
        for n, (_i, cells) in enumerate(pp._data_rows(body), 1):
            link = pp._LINK.search(cells[0]) if cells else None
            if link and cells[0].startswith("no plan:"):
                kind = "spec"
            elif link:
                kind = "plan"
            elif cells and pb._GROUP_ROW.match(cells[0]):
                kind = "group"
            else:
                kind = "other"
            status = cells[status_col] if 0 <= status_col < len(cells) else ""
            rows.append(_Row(n, cells, kind, (link.group(1), link.group(2)) if link else None, status))
        return rows

    def row_paths(self) -> set[str]:
        return {self.resolve(r.link[1]) for r in self.rows if r.link}

    def in_group(self, path: str) -> bool:
        return any(fnmatch.fnmatchcase(path, glob) for glob, _name in self.page.groups)

    def has_row(self, path: str) -> bool:
        return path in self.row_paths() or self.in_group(path)

    def notes_by_path(self) -> dict[str, str]:
        return {self.resolve(k): v for k, v in self.page.notes.items()}


# ---------------------------------------------------------------- the gate

def broken_input(root: Path, text: str | None, branch: str | None = None) -> str | None:
    """Why the gate cannot judge (exit 2), or None: no page, not a git repository, no commit yet, or (when `branch`, the
    branch of record, is given) a branch of record that names no commit: every claim is judged against it."""
    if text is None:
        return "no page"
    code, _ = src._git(root, "rev-parse", "--git-dir")
    if code != 0:
        return "not a git repository"
    if src.head(root) is None:
        return "no commit yet: HEAD is unborn"
    if branch is not None and (branch.startswith("-") or src._git(root, "rev-parse", "--verify", "-q", f"{src.integration(root, {'project': {'integration_branch': branch}}).ref}^{{commit}}")[0] != 0):
        return f"branch of record {branch} does not resolve (set [project] integration_branch)"
    return None


def run(root: Path, cfg: dict, text: str | None, strict: bool, disabled: frozenset[str] = frozenset(),
        notes: list[str] | None = None) -> list[Problem]:
    root = Path(root)
    notes = notes if notes is not None else []
    reason = broken_input(root, text, cfg["project"]["integration_branch"])
    if reason:
        return _keep([Problem("ledger-readable", reason)], disabled)
    try:
        page = pp.parse(text)
    except pp.PageError as exc:
        return _keep([Problem(exc.rule, exc.detail or "the page is not readable")], disabled)
    ctx = _Page(root, cfg, page)
    ctx.strict = strict
    problems: list[Problem] = []
    for rule, check in _STRUCTURAL:
        problems += [Problem(rule, m) for m in check(ctx)]
    if not problems:
        problems += [Problem("generated-zone-current", m) for m in _generated_zone_current(ctx)]
    for rule, check in _CLAIMS:
        problems += [Problem(rule, m) for m in check(ctx, notes)]
    problems += [Problem(HAND_TICK_RULE, m) for m in _objective_hand_tick(ctx, notes)]
    unclassified = [r for r in ctx.rows if r.status == pb.UNCLASSIFIED]
    if strict:
        problems += [Problem(UNCLASSIFIED_RULE, f"{r.label} is unclassified; classify it or claim it with a Note") for r in unclassified]
    elif unclassified:
        notes.append(f"unclassified: {len(unclassified)} rows")
    return _keep(problems, disabled)


def _keep(problems: list[Problem], disabled: frozenset[str]) -> list[Problem]:
    return [p for p in problems if p.rule not in disabled]


# ---------------------------------------------------------------- structural and coverage rules

def _row_shape(ctx: _Page) -> list[str]:
    out = []
    body = ctx.page.zones["plans"]
    header = pp._header_cells(body)
    width = len(header) or 5
    for row in ctx.rows:
        if len(row.cells) != width:
            out.append(f"Plans {row.label} has {len(row.cells)} cells, expected {width}")
            continue
        status = row.status
        ok = (status in _STATUS_PLAIN or _STATUS_MERGED.match(status) or _STATUS_MERGING.match(status)
              or (status == "✅" and row.kind == "group"))
        if not ok:
            out.append(f"Plans {row.label} has the status {status!r}, which is not one of the status marks")
    obj_body = ctx.page.zones["objective-marks"]
    obj_width = len(pp._header_cells(obj_body))
    for n, (_i, cells) in enumerate(pp._data_rows(obj_body), 1):
        label = f"Objectives row {n} ({cells[0][:50] if cells else ''})"
        if obj_width and len(cells) != obj_width:
            out.append(f"{label} has {len(cells)} cells, expected {obj_width}")
        elif cells and cells[-1] not in _DONE_MARKS:
            out.append(f"{label} has the Done mark {cells[-1]!r}, which is not one of the status marks")
    return out


def _every_plan_file_covered(ctx: _Page) -> list[str]:
    return [f"{p.path} has no row on the page and no group glob covers it" for p in ctx.plans if not ctx.has_row(p.path)]


def _every_spec_directory_covered(ctx: _Page) -> list[str]:
    links = {ctx.resolve(m.group(2)) for r in ctx.rows for c in r.cells for m in pp._LINK.finditer(c)}
    out = []
    for spec in src.specs(ctx.root, ctx.cfg):
        named = any(link == spec or link.startswith(spec + "/") for link in links) or any(
            r.kind == "other" and r.cells and r.cells[0] == f"no plan: {Path(spec).name} {pb.NO_SPEC_MD}" for r in ctx.rows)
        by_group = any(p.spec_dir == spec and ctx.in_group(p.path) for p in ctx.plans)
        if not (named or by_group):
            out.append(f"the spec folder {spec} is named by no row")
    return out


def _glob_matches(ctx: _Page, glob: str) -> bool:
    return bool(src._glob(ctx.root, glob)) or any(fnmatch.fnmatchcase(p, glob) for p in ctx.plan_paths)


def _row_points_to_real_file(ctx: _Page) -> list[str]:
    out = []
    for row in ctx.rows:
        if row.kind in ("plan", "spec") and row.link:
            target = ctx.resolve(row.link[1])
            if target.startswith("..") or not (ctx.root / target).exists():
                out.append(f"Plans {row.label} links {target}, which does not exist")
    for glob, _name in ctx.page.groups:
        if not _glob_matches(ctx, glob):
            out.append(f"the group glob {glob} matches no file")
    return out


_STRUCTURAL = (
    ("row-shape", _row_shape),
    ("every-plan-file-covered", _every_plan_file_covered),
    ("every-spec-directory-covered", _every_spec_directory_covered),
    ("row-points-to-real-file", _row_points_to_real_file),
)


# ---------------------------------------------------------------- staleness

def _generated_zone_current(ctx: _Page) -> list[str]:
    try:
        fresh = pb.build(ctx.root, ctx.cfg, ctx.page, include_state=False, hold_lag=True)
    except pb.BuildError as exc:
        return [str(exc)]
    out = [f"the {zone} zone differs from what `orchkit progress refresh` would write"
           for zone in pp.ZONES if pp.mask(zone, fresh[zone]) != pp.mask(zone, ctx.page.zones[zone])]
    return out + _page_consistency(ctx)


_MERGED_FACT = re.compile(r"^\s*[-*]\s+(?:\*\*)?Plans merged:(?:\*\*)?\s*(.*?)\s*$", re.M)


def _mark_of(status: str) -> str:
    for mark in (pb.DONE, pb.MERGING, pb.ACTIVE, pb.BLOCKED):
        if status.startswith(mark):
            return mark
    return pb.TODO


def _page_plans(ctx: _Page) -> dict[str, pb._Plan]:
    """Each listed plan as the page states it: its own row, or `✅ <sha>` from the landed zone when a group row holds it."""
    header = pp._header_cells(ctx.page.zones["plans"])
    tasks_col = pp._column(header, "tasks", 3)
    rows = {ctx.resolve(r.link[1]): r for r in ctx.rows if r.kind == "plan" and r.link}
    out = {}
    for info in ctx.plans:
        row = rows.get(info.path)
        if row is not None:
            tasks = row.cells[tasks_col] if 0 <= tasks_col < len(row.cells) else ""
            out[info.path] = pb._Plan(info, _mark_of(row.status), row.status, tasks, None, None)
        elif info.path in ctx.page.landed and ctx.in_group(info.path):
            out[info.path] = pb._Plan(info, pb.DONE, f"{pb.DONE} {ctx.page.landed[info.path][:7]}", "", None, None)
    return out


def page_view(ctx: _Page) -> tuple[list[pp.Objective], dict[int, str], list[list[str]], str]:
    """What the Done cells, the Missing table and the `Plans merged` bar must say, worked out from the plan rows the page
    holds: (the objectives judged, their Done marks, the Missing rows, the bar). An objective that names no listed plan
    and is marked ✅ is a hand mark (nothing the page holds can contradict it) and is left out."""
    plans = _page_plans(ctx)
    judged = [o for o in ctx.page.objectives
              if not (o.done_cell == pb.DONE and not any(ctx.resolve(t) in plans for t in o.plans))]
    marks, missing = pb.derive_objectives(judged, plans, ctx.resolve, lambda path: posixpath.relpath(path, ctx.page_dir))
    return judged, marks, missing, pb.bar(pb.merged_count(list(plans.values()))[0], len(ctx.plans))


def _page_consistency(ctx: _Page) -> list[str]:
    """What the masked comparison leaves open: the Done cells, the Missing table and the `Plans merged` count move with
    git and STATE.md, so they are judged against the plan rows the page itself holds. Those rows are gated by the claim
    rules, and a refresh writes all of them from one build, so a merge that lands later changes none of them."""
    page = ctx.page
    judged, marks, missing, want = page_view(ctx)
    out = []
    for obj in judged:
        if obj.done_cell != marks[obj.row]:
            out.append(f"the objective {obj.requirement[:50]!r} is marked {obj.done_cell}, but its plans on this page make it {marks[obj.row]}")
    if pp.normalize(pb.scrub(pb.missing_zone(page.objectives, missing))) != pp.normalize(page.zones["missing"]):
        out.append("the missing zone differs from the objectives and plan rows on this page; run `orchkit progress refresh`")
    hit = _MERGED_FACT.search(page.zones["header"])
    if hit and hit.group(1) != want:
        out.append(f"the header says Plans merged {hit.group(1)}, but the plan rows on this page make it {want}")
    return out


# ---------------------------------------------------------------- claims

def _merged_row_is_true(ctx: _Page, notes: list[str]) -> list[str]:
    out = []
    branch = ctx.branch
    for row in ctx.rows:
        merged = _STATUS_MERGED.match(row.status)
        if merged and row.kind == "plan":
            path = ctx.resolve(row.link[1])
            sha = ctx.page.landed.get(path)
            if sha is None:
                out.append(f"Plans {row.label} claims {row.status} but the landed zone has no line for {path}")
            elif sha[:7].lower() != merged.group(1)[:7].lower():
                out.append(f"Plans {row.label} claims {merged.group(1)[:7]} but the landed line of {path} says {sha[:7]}")
            else:
                got = src.reachable(ctx.root, sha, branch)
                if got is None:
                    out.append(f"Plans {row.label}: the landed sha {sha} does not resolve")
                elif got is False:
                    out.append(f"Plans {row.label}: the landed sha {sha} is not reachable from {branch}")
        elif merged:
            out.append(f"Plans {row.label} claims {row.status} but names no plan file")
        tip = _STATUS_MERGING.match(row.status)
        if tip:
            sha = tip.group(1)
            name = row.link[0] if row.link else row.cells[0]
            if src.reachable(ctx.root, sha, branch) is True:
                notes.append(f"lag: {name} merged; run orchkit progress refresh")
            elif src.reachable(ctx.root, sha, "HEAD") is not True:
                out.append(f"Plans {row.label} says merging (tip {sha}), but the tip is not an ancestor of HEAD "
                           f"and not reachable from {branch}, or does not resolve")
    for path in ctx.page.landed:
        if not ctx.has_row(path):
            out.append(f"the landed zone names {path}, which has no row")
    return out


def _merged_row_tasks_resolved(ctx: _Page, notes: list[str]) -> list[str]:
    out = []
    notes_by_path = ctx.notes_by_path()
    for row in ctx.rows:
        if not (row.kind == "plan" and row.link and _STATUS_MERGED.match(row.status)):
            continue
        count = _COUNT.search(row.cells[3]) if len(row.cells) > 3 else None
        if not count or int(count.group(1)) >= int(count.group(2)):
            continue
        path = ctx.resolve(row.link[1])
        if notes_by_path.get(path, "").strip().startswith("dropped:"):
            continue
        keys = {row.link[0].lower(), path.lower(), Path(path).stem.lower(), row.link[1].lower()}
        if any(keys & _carry_keys(ctx, cell) for _task, cell in ctx.page.carry_over):
            continue
        out.append(f"Plans {row.label} is merged with {count.group(1)}/{count.group(2)} tasks and neither a Carry-over "
                   f"row from it nor a Note starting `dropped:` accounts for the rest")
    return out


def _carry_keys(ctx: _Page, cell: str) -> set[str]:
    return pb.carry_keys(cell, ctx.resolve)


def _deferrals_have_carry_rows(ctx: _Page, notes: list[str]) -> list[str]:
    """A deferral in a committed `<plan-stem>-rulings.md`, in the rulings place or in `reviews/` beside a plan, needs a
    Carry-over row from that plan. The ledger is never read (it is git-ignored and may be gone); a plan with no rulings
    file has no known deferrals."""
    out = []
    stems = {posixpath.splitext(posixpath.basename(p.path))[0] for p in ctx.plans}
    place = layout.place(layout.load(), "rulings")
    folders = sorted({posixpath.join(posixpath.dirname(p.path), "reviews") for p in ctx.plans})
    if ctx.plans and place not in folders:
        folders.append(place)
    for rel in folders:
        folder = ctx.root / rel
        for file in sorted(folder.glob("*-rulings.md")) if folder.is_dir() else []:
            stem = pb.rulings_stem(file.name, stems)
            if rel == place and stem not in stems:
                continue  # the rulings place also holds documents that are no plan's
            try:
                text = file.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                out.append(f"{posixpath.join(rel, file.name)} cannot be read: {getattr(exc, 'strerror', None) or exc}")
                continue
            whys = pb.carry_whys(ctx.page)
            for task, finding, _why in pb.deferrals(text):
                if not pb.carry_covers(ctx.page.carry_over, stem, finding, ctx.resolve, task, whys):
                    out.append(f"{posixpath.join(rel, file.name)} defers {finding} ({task}), and Carry-over has no row "
                               f"from {stem} for it; run `orchkit progress refresh --finishing` or add the row")
    return out


def _one_progress_page(ctx: _Page, notes: list[str]) -> list[str]:
    """The page is the one log: no other tracked file has its name. Not logs: `templates/`, SDD run ledgers (any
    `.superpowers/` or `sdd/` directory, `docs/research/*/ledgers/`) and `[progress] other_pages` globs."""
    page = posixpath.normpath(ctx.cfg["progress"]["page"].replace("\\", "/"))
    _code, out = src._git(ctx.root, "ls-files", "-z")
    return [f"{path} is a second progress page; {page} is the one log" for path in out.split("\0")
            if path != page and posixpath.basename(path) == posixpath.basename(page)
            and not {"templates", ".superpowers", "sdd"} & set(path.split("/")[:-1])
            and not any(fnmatch.fnmatchcase(path, glob) for glob in [f"{layout.place(layout.load(), 'research')}/*/ledgers/*", *ctx.cfg["progress"]["other_pages"]])]


def _objective_has_plans(ctx: _Page, notes: list[str]) -> list[str]:
    out = []
    patterns = ctx.cfg["progress"]["plans"]
    for obj in ctx.page.objectives:
        named = [ctx.resolve(t) for t in obj.plans]
        plan_links = [t for t in named if any(fnmatch.fnmatch(t, pat) for pat in patterns)]
        for t in plan_links:
            if t not in ctx.plan_paths and not ctx.in_group(t):
                out.append(f"the objective {obj.requirement[:50]!r} names the plan {t}, which has no row")
        if not obj.done_cell.startswith("✅") and not plan_links and obj.unplanned_since is None:
            out.append(f"the objective {obj.requirement[:50]!r} is open, names no plan and has no `unplanned since <date>`")
    return out


def _objective_hand_tick(ctx: _Page, notes: list[str]) -> list[str]:
    """A ✅ objective with no plan link and no `unplanned since`: a WARN note, a problem under --strict."""
    patterns = ctx.cfg["progress"]["plans"]
    out = []
    for obj in ctx.page.objectives:
        plan_links = [t for t in (ctx.resolve(t) for t in obj.plans) if any(fnmatch.fnmatch(t, pat) for pat in patterns)]
        if obj.done_cell.startswith("✅") and not plan_links and obj.unplanned_since is None:
            line = f'objective "{obj.requirement}": ticked by hand with no plan'
            if ctx.strict:
                out.append(line)
            else:
                notes.append(f"WARN {line}")
    return out


def names_branch(branch: str, text: str) -> bool:
    """True when `branch` equals a whole token of `text` (split on whitespace, edges `` ` " ' ( ) , . ; : `` stripped)."""
    return any(t.strip(_EDGE) == branch for t in text.split())


_GENERATED_SECTIONS = ("Missing", "Plans", "Resume point")  # their rows are generated; a Plans Note and the resume zone are read separately


def _row_texts(text: str) -> list[str]:
    """The cells a human wrote in table rows: Objectives rows without the Done cell, every row of Waiting on you,
    Carry-over, Deferred and any extra H2 section. Generated rows, prose, headings, markers and fenced code add none."""
    out, fence, section = [], None, None
    for _pos, line, _raw in pp._scan(text):
        fence, is_fence = pp._fence_step(fence, line)
        if is_fence or fence is not None:
            continue
        if line.startswith("## "):
            section = line[3:].strip()
        elif section is not None and section not in _GENERATED_SECTIONS and pp._is_row(line) and not pp._is_sep(line):
            cells = pp._cells(line)
            out.append(" ".join(cells[:-1] if section == "Objectives" else cells))
    return out


def _in_flight_branch_claimed(ctx: _Page, notes: list[str]) -> list[str]:
    texts = [ctx.page.zones["resume"], *_row_texts(ctx.page.text), *ctx.page.notes.values(),
             *pb._dropped_lines(ctx.page.zones["plans"]).values()]
    ignored = ctx.cfg["progress"]["ignore_branches"]
    locked = src.locked_branches(ctx.root)
    out = []
    for b in src.unmerged_branches(ctx.root, ctx.branch):
        if any(names_branch(b, t) for t in texts) or any(fnmatch.fnmatchcase(b, pat) for pat in ignored):
            continue
        if b.startswith("worktree-agent-") and b in locked:
            notes.append(f"skipped: locked by a live session ({b})")
            continue
        out.append(f"the unmerged branch {b} is named by no table row, the resume zone or a dropped note and is not in [progress] ignore_branches")
    return out


def _branch_of_plan(branch: str, stem: str) -> bool:
    """The merge rule's slugs agree (`plan_slug`, `branch_slug`), or the plan's date-stripped slug equals the branch's
    last segment less a date and a number (`feature/2026-11-01-001-mail-receipts`), both folded."""
    last = branch.rsplit("/", 1)[-1]
    return src.branch_slug(branch) in src.plan_slugs(stem) or (
        bool(src._slug(stem)) and src._fold(src._slug(stem)) == src._fold(src._slug(last)))


def _unfinished_plan_has_state(ctx: _Page, notes: list[str]) -> list[str]:
    open_rows = [r for r in ctx.rows if r.kind == "plan" and r.link and r.status in ("🔶", "⛔")]
    if not open_rows:
        return []
    states = src.states(ctx.root, ctx.cfg)
    branches = [b for _path, b in src._worktrees(ctx.root) if b]
    out = []
    for row in open_rows:
        path = ctx.resolve(row.link[1])
        stem = Path(path).stem
        for b in branches:
            if path not in states and stem and _branch_of_plan(b, stem):
                out.append(f"Plans {row.label} is {row.status}, and the worktree of branch {b} has no STATE.md for {path}")
                break
    return out


_CLAIMS = (
    ("merged-row-is-true", _merged_row_is_true),
    ("merged-row-tasks-resolved", _merged_row_tasks_resolved),
    ("objective-has-plans", _objective_has_plans),
    ("in-flight-branch-claimed", _in_flight_branch_claimed),
    ("unfinished-plan-has-state", _unfinished_plan_has_state),
    ("deferrals-have-carry-rows", _deferrals_have_carry_rows),
    ("one-progress-page", _one_progress_page),
)
