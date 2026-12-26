"""`orchkit progress check` on a split page: the tables, their sizes, their ticks, the four header lines, and what a
plan branch may not edit. Reads this tree and git; never writes a tracked file."""
from __future__ import annotations

import fnmatch
import json
import posixpath
import re
import tomllib
from collections import Counter
from pathlib import Path

from orchkit import layout, progress_claims, progress_index as pi, progress_overview as po, progress_read as pr, progress_sources
from orchkit import progress_tick, progress_write
from orchkit.progress_add import SMALL_FILE
from orchkit.progress_land import FINISHED, SMALL_ID
from orchkit.progress_page import PageError, _cells, _is_row, _unescape

MAX_INDEX_BYTES = 16 * 1024
MAX_PLAN_BYTES = 40 * 1024
MAX_PLAN_TASKS = 15
_PROOF = 'orchkit progress done <task ID> --proof "<sha>; <check>"'
HANDOFFS = layout.place(layout.load(), "handoff")
_HEADER_KEYS = ("type", "date", "item", "status")
_NONE_WITH_REASON = re.compile(r"none\b\W*\w.*")
_NEAR_LATER = re.compile(r"[(\[]\s*later\s*[)\]]", re.IGNORECASE)


def _repeated(idents: list[str]) -> list[str]:
    return [i for i, n in Counter(idents).items() if n > 1]


def _done_lines(root: Path, rel: str) -> list[list[str]]:
    """The cells of every line of the finished-plans page whose first cell is a plan or task ID."""
    out = []
    for _n, line, fenced in pi._lines(pr._working(root, rel) or ""):
        if not fenced and _is_row(line):
            cells = [_unescape(c) for c in _cells(line)]
            if pr._DONE_ID.fullmatch(cells[0]):
                out.append(cells)
    return out


def _plan(root: Path, rel: str, problems: list) -> tuple[str, pi.Plan] | None:
    text = pr._working(root, rel)
    if text is None:
        return None
    try:
        plan = pi.read_plan(text)
    except PageError as exc:
        rule = "plan-columns" if exc.rule == "columns" else exc.rule
        problems.append((rule, f"{rel}: {exc.detail}; fix the table, then run `orchkit progress check`"))
        return None
    if pi._find_table(text, pi.TASK_HEADER) is None:
        problems.append(("plan-columns", f"{rel}: no table {' | '.join(pi.TASK_HEADER)} under ## {pi.TASKS_SECTION}; "
                                         "`orchkit progress add --plan` writes one"))
        return None
    return text, plan


def _long_name(index: str, row: pi.Row) -> str:
    return (f"{index}: {row.id}: the plan name has {len(row.title)} characters, at most {pi.MAX_NAME}; shorten the text "
            "of its link")


def _objective(row: pi.Row, plan: pi.Plan) -> list[str]:
    """A warning for an unfinished plan of the current layout without a short objective."""
    if not row.state.new or row.id == SMALL_ID or row.state.kind == "done" or pi.replaced_by(plan.meta) is not None:
        return []
    said = pi.objective(plan.text)
    if said and pi.sentences(said) <= pi.MAX_SENTENCES:
        return []
    what = f"has {pi.sentences(said)} sentences" if said else "is missing"
    return [f"objective: warning: {row.path}: {row.id}: its ## {pi.OBJECTIVE_SECTION} {what}; write 1 to "
            f"{pi.MAX_SENTENCES} sentences above ## Requirement"]


def _sizes(row: pi.Row, text: str, plan: pi.Plan, problems: list) -> None:
    size = len(text.encode("utf-8"))
    # parked work is one bundle: its size in bytes is limited, its task count is not
    many = len(plan.tasks) > MAX_PLAN_TASKS and row.state.kind != "later"
    if row.state.kind in ("done", "dropped", "superseded") or size <= MAX_PLAN_BYTES and not many:
        return
    fix = (f"`orchkit progress land {SMALL_ID}` moves finished tasks" if row.id == SMALL_ID
           else f"split into {row.id}a, {row.id}b with `orchkit progress add`")
    problems.append(("plan-size", f"{row.path}: {row.id} has {len(plan.tasks)} tasks, {size} bytes (at most "
                                  f"{MAX_PLAN_TASKS} and {MAX_PLAN_BYTES}); {fix}"))


def _tasks(row: pi.Row, plan: pi.Plan, finished: set[str], problems: list) -> None:
    """The rules about one plan's task table."""
    own = {t.id for t in plan.tasks} | {i for i in finished if i.startswith(f"{row.id}.")}
    for ident in _repeated([t.id for t in plan.tasks]) + sorted(finished & {t.id for t in plan.tasks}):
        problems.append(("unique-ids", f"{row.path}: {ident} is used twice; renumber it, or add the task again with "
                                       "`orchkit progress add --small`"))
    for t in plan.tasks:
        if t.id.partition(".")[0] != row.id:
            problems.append(("task-in-two-plans", f"{row.path}: {t.id} belongs to another plan; delete the line, "
                                                  f"`orchkit progress show {t.id}` prints its own"))
            continue
        if t.state.kind == "done" and t.proof in ("", "-"):
            problems.append(("tick-without-proof", f"{row.path}: {t.id} is done without proof; set it open, then "
                                                   f"run `{_PROOF}`"))
        for need in t.needs:
            if need not in own:
                problems.append(("bad-need", f"{row.path}: {t.id} needs {need}, not a task of {row.id}; name its own "
                                             f"task, or put a plan in the index Needs (`orchkit progress show {row.id}`)"))


def _unreasoned(row: pi.Row, plan: pi.Plan) -> list[str]:
    """Warnings: the tasks that wait on the user with no reason that holds, or with no tried text."""
    out = []
    for t in plan.tasks if pi.replaced_by(plan.meta) is None else []:
        if (t.state.kind, t.state.arg) != ("waiting", "you"):
            continue
        try:
            section = pi.task_section(plan.text, int(t.id.partition(".")[2]))
        except PageError:
            section = ""
        line = next((s for s in section.split("\n") if s.startswith(progress_tick.WAITING)), "")
        if not pi.reasoned(line):
            out.append(f"wait-without-reason: warning: {row.path}: {t.id} waits on you with no reason or no tried text; "
                       f"do the step yourself or hand it to a session that can, else run `orchkit progress wait {t.id} "
                       f'--question "<question>" --pick "<pick>" --reason <{"|".join(pi.WAIT_REASONS)}> '
                       '--tried "<what was tried>"`')
    return out


def _no_core(row: pi.Row, plan: pi.Plan) -> list[str]:
    """A warning for an unfinished plan with no Core task. The standing plan is never new, so it is left out."""
    if row.id == SMALL_ID or row.state.kind in ("done", "dropped", "later") or not plan.tasks \
            or pi.replaced_by(plan.meta) is not None \
            or all(t.state.kind == "later" for t in plan.tasks) or not all(pi.later(t) for t in plan.tasks):
        return []
    return [f"no-core-task: warning: {row.path}: {row.id} has no Core task; take (Later) off the tasks that must work "
            f"first, then `orchkit progress scope {row.id}`"]


def _near_later(row: pi.Row, plan: pi.Plan) -> list[str]:
    """Warnings: open tasks that say later in brackets but not as the mark, so they are built as Core."""
    return [f"later-mark: warning: {row.path}: {t.id} is Core; only a Task cell that ends with (Later) is Later"
            for t in (plan.tasks if pi.replaced_by(plan.meta) is None else [])
            if t.state.kind in ("open", "waiting") and _NEAR_LATER.search(t.title) and not pi.later(t)]


# ---------------------------------------------------------------- header lines


def _files(root: Path, folder: str) -> list[str]:
    return [p.relative_to(root).as_posix() for p in sorted((root / folder).glob("*.md"))]


def _ids(text: str | None) -> set[str]:
    """The plan IDs of an index page; none when it cannot be read as one."""
    try:
        return {r.id for r in pi.read_index(text or "")}
    except PageError:
        return set()


def _header_lines(root: Path, ctx: dict, page: str) -> list[tuple[str, str]]:
    cfg = ctx["cfg"]["progress"]
    # A row added on this branch's behalf is committed on the integration branch only, so that index counts too.
    known = _ids(page) | _ids(pr.Source(ctx, root).shared(cfg["page"]) if not _on_integration(root, ctx) else None)
    judge = bool(_ids(page))  # an index that cannot be read is its own problem; no item is judged against it
    known |= {c[0] for c in _done_lines(root, cfg["done_page"])}
    headed = []
    for folder, handoff in ((cfg["plan_dir"], False), (HANDOFFS, True)):
        for rel in _files(root, folder):
            text = (pr._working(root, rel) or "").removeprefix("\ufeff")
            if not handoff:
                try:
                    known |= {t.id for t in pi.read_plan(text).tasks}
                except PageError:
                    pass  # the table rules name it
            lines = [line.rstrip() for line in text.split("\n")]
            meta = pi._front_matter(text)
            if lines[0] == "---" and "---" in lines[1:] and (not handoff or meta.get("status") == "open"):
                headed.append((rel, meta))
    problems = []
    for rel, meta in headed:
        item = meta.get("item", "").strip()
        if missing := [k for k in _HEADER_KEYS if not meta.get(k, "").strip()]:
            problems.append(("header-lines", f"{rel}: front matter lacks {', '.join(missing)}; add the line(s) "
                                             "(`orchkit progress add` writes all four)"))
        elif judge and item not in known and not _NONE_WITH_REASON.fullmatch(item):
            problems.append(("header-lines", f"{rel}: item {item} names no plan or task; correct it, or add the plan "
                                             "with `orchkit progress add` (else `none` and the reason)"))
    return problems


# ---------------------------------------------------------------- what a plan branch may not edit


def _on_integration(root: Path, ctx: dict) -> bool:
    return progress_claims._branch(root) == ctx["cfg"]["project"]["integration_branch"]


def _show(root: Path, ref: str, rel: str) -> str | None:
    code, out = pr._git(root, "show", f"{ref}:{rel}")
    return out if code == 0 else None


def _merge_base(root: Path, ctx: dict) -> str | None:
    """The newest commit shared with the integration branch, local or on origin."""
    branch = ctx["cfg"]["project"]["integration_branch"]
    refs = [r for r in (f"refs/heads/{branch}", f"refs/remotes/origin/{branch}")
            if pr._git(root, "rev-parse", "--verify", "-q", r)[0] == 0]
    if not refs:
        return None
    code, out = pr._git(root, "merge-base", "HEAD", *refs)
    return out.strip() if code == 0 and out.strip() else None


def split_before(root: Path, ctx: dict) -> bool:
    """A plan branch cut from a split page: it is checked as split whatever it has done to the page since."""
    if _on_integration(root, ctx) or (base := _merge_base(root, ctx)) is None:
        return False
    return pi.layout(_show(root, base, ctx["cfg"]["progress"]["page"]) or "") == "split"


def _changed(root: Path, base: str) -> set[str] | None:
    """Paths that differ from `base` in HEAD, the index or the tree, and untracked ones; None when git fails."""
    out: set[str] = set()
    diff = ("diff", "--name-only", "--no-renames", "--no-ext-diff", "-z")
    for args in ((*diff, base, "HEAD"), (*diff, "--cached", base), ("ls-files", "--others", "--exclude-standard", "-z")):
        code, names = pr._git(root, *args, "--")
        if code != 0:
            return None
        out.update(n for n in names.split("\0") if n)
    # The tree against the index: `git diff` would rewrite the index, which runs the post-index-change hook.
    code, entries = pr._git(root, "status", "--porcelain", "-z", "--no-renames", "--untracked-files=no", "--")
    if code != 0:
        return None
    out.update(e[3:] for e in entries.split("\0") if e[1:2].strip())
    return out


def _cells_of(text: str | None) -> list[list[str]]:
    """Every row of every task table."""
    return [[c.strip() for c in _cells(line)]
            for table in pi._tables(text or "") if table.header in (pi.TASK_HEADER, pi.NEW_TASK_HEADER)
            for _n, line in table.rows]


# A layout migration moves documents and rewrites their paths on the page and in the plans, on a branch of its own.

_PATH_TOKEN = re.compile(r"[\w.~@%+-]*/[\w./~@%+-]*|[\w~@%+-][\w.~@%+-]*\.[A-Za-z0-9]+")


def _setting(text: str | None, table: str, key: str) -> object:
    try:
        return tomllib.loads(text or "").get(table, {}).get(key)
    except (tomllib.TOMLDecodeError, AttributeError):
        return None


def _renamed(root: Path, base: str) -> dict[str, str]:
    """{old path: new path} of the files git sees as renamed since `base`, committed or staged."""
    code, out = pr._git(root, "diff", "--cached", "--name-status", "-z", "-M", "--no-ext-diff", base, "--")
    fields, found = iter(out.split("\0") if code == 0 else []), {}
    for status in fields:
        if status:
            old = next(fields)
            if status[0] in "RC":
                found[old] = next(fields)
    return found


def _went(root: Path, base: str) -> dict[str, str]:
    """{path at `base`: where it went}: the renames of each commit since, then of the index. A migration commits the
    moves alone first, so this holds even when the rewrites that follow leave git no rename from `base`."""
    went: dict[str, str] = {}
    for args in (("log", "--reverse", "--topo-order", "--no-show-signature", "--format=%x01", f"{base}..HEAD"),
                 ("diff", "--cached", "HEAD"), ("diff", "--cached", base)):
        code, out = pr._git(root, *args[:1], "--name-status", "-z", "-M", "--no-ext-diff", *args[1:], "--")
        for block in out.split("\x01") if code == 0 else []:
            before, fields = {new: old for old, new in went.items()}, iter(block.split("\0"))
            for field in fields:
                if status := field.strip("\n"):
                    old = next(fields)
                    if status[0] in "RC":
                        new = next(fields)
                        if args != ("diff", "--cached", base):
                            went[before.get(old, old)] = new
                        elif new not in before:
                            went.setdefault(old, new)
    return went


def _same_name(old: str, new: str) -> bool:
    """`new` keeps the name of `old`: a migration only adds a date, a suffix or the folder's name to it."""
    def bare(path: str) -> str:
        stem = posixpath.basename(path).rsplit(".", 1)[0]
        return re.sub(r"[^a-z0-9]+", "-", layout.DATE.sub("", stem).lower()).strip("-")

    return posixpath.basename(old) == posixpath.basename(new) or bool(bare(old)) and bare(old) in bare(new)


def _moved_path(root: Path, base: str, went: dict, old_file: str, new_file: str, old: str, new: str) -> bool:
    """`new` names where `old` went: `old` was there at `base` and is gone at HEAD, and `new` is the file or folder it
    became. Both are read from the folder of the file that holds them, else from the root."""
    dots = len(old) - len(old.rstrip("."))  # a sentence's full stop
    if dots:
        old, new = old[:-dots], new.removesuffix("." * dots)

    def there(ref: str, rel: str) -> bool:
        return rel != "." and pr._git(root, "cat-file", "-e", f"{ref}:{rel}")[0] == 0

    for before_dir, after_dir in ((posixpath.dirname(old_file), posixpath.dirname(new_file)), ("", "")):
        was = posixpath.normpath(posixpath.join(before_dir, old.lstrip("/")))
        now = posixpath.normpath(posixpath.join(after_dir, new.lstrip("/")))
        if not there(base, was) or there("HEAD", was) or not there("HEAD", now):
            continue
        under = [to for path, to in went.items() if path.startswith(f"{was}/")]
        if was in went:
            found = went[was] == now
        elif under:
            found = all(to.startswith(f"{now}/") for to in under)
        else:  # git could not follow it: a file that is new here and keeps the name
            found = not there(base, now) and _same_name(was, now)
        if found:
            return True
    return False


def _only_paths(root: Path, base: str, went: dict, old_file: str, new_file: str, before: str, after: str) -> bool:
    """`after` is `before` with nothing changed but the paths of moved files."""
    old_lines, new_lines = before.split("\n"), after.split("\n")
    if len(old_lines) != len(new_lines):
        return False
    return all(old == new or (
        _PATH_TOKEN.sub("\0", old) == _PATH_TOKEN.sub("\0", new)
        and all(a == b or _moved_path(root, base, went, old_file, new_file, a, b)
                for a, b in zip(_PATH_TOKEN.findall(old), _PATH_TOKEN.findall(new))))
        for old, new in zip(old_lines, new_lines))


def _rows_text(cells: list[list[str]]) -> str:
    return "\n".join(" | ".join(row) for row in cells)


def _state_plan(root: Path, ctx: dict, paths_of: dict[str, str]) -> str | None:
    """The plan of this worktree's newest STATE.md that names a row of the index."""
    nested = (root / ctx["cfg"]["project"]["worktrees"]).resolve()
    found = []
    for pattern in ctx["cfg"]["project"]["workspaces"]:
        for folder in root.glob(pattern):
            file = (folder / "STATE.md").resolve()
            if file.is_relative_to(nested) and not root.resolve().is_relative_to(nested) or not file.is_file():
                continue
            state = progress_sources._parse_state(file, root.resolve(), None, ctx["cfg"]["progress"]["plans"])
            if state:
                found.append(state)
    for state in sorted(found, key=progress_sources._when, reverse=True):
        for ident, rel in paths_of.items():
            if state.plan in (ident, rel) or posixpath.basename(state.plan).removesuffix(".md") == Path(rel).stem:
                return rel
    return None


def _by_id(root: Path, base: str, ref: str, rows: list, pages: tuple, paths_only) -> tuple[list, set]:
    """(old plan files whose table changed, IDs no longer on the page), in HEAD, the index and the tree."""
    differs, gone = [], set()
    for version, page in zip(("HEAD", "", None), pages):
        try:
            now = {r.id: r.path for r in pi.read_index(page or "")}
        except PageError:
            continue  # the page rules name it
        for row in rows:
            old = _show(root, base, row.path)
            if row.id == SMALL_ID or old is None:
                continue
            if row.id not in now:
                gone.add(row.id)
                continue
            rel = now[row.id]
            text = pr._working(root, rel) if version is None else _show(root, version, rel)
            there = _show(root, ref, rel)
            if (row.path not in differs and not paths_only(row.path, rel, _rows_text(_cells_of(old)),
                                                           [_rows_text(_cells_of(text))])
                    and (there is None or _cells_of(text) != _cells_of(there))):
                differs.append(row.path)
    return differs, gone


def _branch_edits(root: Path, ctx: dict) -> list[tuple[str, str]]:
    if _on_integration(root, ctx):
        return []
    cfg = ctx["cfg"]["progress"]
    branch = ctx["cfg"]["project"]["integration_branch"]
    base = _merge_base(root, ctx)
    changed = None if base is None else _changed(root, base)
    if changed is None:
        return [("branch-edit", f"{cfg['page']}: cannot compare this branch with {branch}; fetch {branch}, "
                                "then run `orchkit progress check`")]
    before = _show(root, base, cfg["page"])
    if pi.layout(before or "") != "split":
        return []  # this branch is the one that makes the split layout
    # The branch that migrates the project: `[layout] migrated` turns true on it.
    config = layout.load().files["config"]
    old_config = _show(root, base, config)
    migrated = (_setting(pr._working(root, config), "layout", "migrated") is True
                and _setting(old_config, "layout", "migrated") is not True)

    went = _went(root, base) if migrated else {}

    def versions(rel: str) -> tuple:
        return _show(root, "HEAD", rel), _show(root, "", rel), pr._working(root, rel)

    def paths_only(old_rel: str, new_rel: str, old: str | None, new: list) -> bool:
        return migrated and old is not None and all(
            v is not None and _only_paths(root, base, went, old_rel, new_rel, old, v) for v in new)

    problems = [("branch-edit", f"{rel}: changed on this branch; it changes on {branch} only, so undo the edit and use "
                                "`orchkit progress add|wait|land`")
                for rel in (cfg["page"], cfg["done_page"], cfg["overview"])
                if rel in changed and not paths_only(rel, rel, _show(root, base, rel), versions(rel))]

    ref = pr.Source(ctx, root).ref
    small = posixpath.join(cfg["plan_dir"], SMALL_FILE)
    moved = {}
    if migrated:
        try:
            listed = {posixpath.dirname(r.path) for r in pi.read_index(before)}
        except PageError:
            listed = set()
        was = _setting(old_config, "progress", "plan_dir")
        listed |= {was.rstrip("/")} if isinstance(was, str) else set()
        moved = {old: new for old, new in _renamed(root, base).items()
                 if old.endswith(".md") and posixpath.dirname(old) in listed | {cfg["plan_dir"]}}
        changed -= set(moved.values())
    edited = []
    for rel in sorted(changed):
        if rel not in moved and not (fnmatch.fnmatchcase(rel, posixpath.join(cfg["plan_dir"], "*.md"))
                                     and posixpath.dirname(rel) == cfg["plan_dir"]):
            continue
        old = _show(root, base, rel)
        if old is None:
            continue  # new on this branch: no other plan's file
        new_rel = moved.get(rel, rel)
        new = [_cells_of(v) for v in versions(new_rel)]
        if paths_only(rel, new_rel, _rows_text(_cells_of(old)), [_rows_text(cells) for cells in new]):
            continue
        # equal to the integration branch's table: `add` wrote the same there, so the merge changes nothing
        allowed = [_cells_of(old)] + ([_cells_of(there)] if (there := _show(root, ref, new_rel)) is not None else [])
        if any(cells not in allowed for cells in new):
            edited.append(rel)

    try:
        rows = pi.read_index(before)
    except PageError:
        rows = []
    if migrated:  # by plan ID, whatever git calls the file it names now
        differs, gone = _by_id(root, base, ref, rows, versions(cfg["page"]), paths_only)
        edited += [rel for rel in differs if rel not in edited]
        problems += [("branch-edit", f"{cfg['page']}: {ident} is gone from the page; a migration only changes paths, "
                                     "so put its row back") for ident in sorted(gone)]
    paths_of = {r.id: r.path for r in rows if r.id != SMALL_ID and r.path != small}
    here = progress_claims._branch(root)
    claimed = {i.partition(".")[0] for i, c in progress_claims.Claims(ctx).all().items() if c["branch"] == here}
    own = {paths_of[i] for i in claimed if i in paths_of}
    if not own and (rel := _state_plan(root, ctx, paths_of)):
        own = {rel}
    others = [rel for rel in edited if rel != small]
    if not own and len(others) == 1 and not migrated:  # a migration branch is no plan's own
        own = set(others)
    for rel in edited:
        if rel not in own:
            ident = next((r.id for r in rows if r.path == rel), "its plan")
            problems.append(("branch-edit", f"{rel}: the table of {ident} changed, which is not this branch's own plan; "
                                            f"undo it and use `orchkit progress add|wait|land` on {branch}, or claim "
                                            "your plan with `orchkit progress doing <ID>`"))
    return problems


# ---------------------------------------------------------------- ticks against commits


def _code_commits(root: Path, cfg: dict, *revs: str) -> list[tuple[str, str]] | None:
    """(sha, subject) of the commits of `revs` that change code, newest first; None when git cannot list them. A commit
    of the tool (`progress:`), or one touching only the page, the plans, the specs, the handoffs, the finished-plans
    page or the overview, is no work on a task."""
    code, out = pr._git(root, "-c", "core.quotepath=false", "log", "--no-show-signature", "--no-renames",
                        "--diff-merges=first-parent", "--name-only", "--format=%x01%H %s", *revs, "--")
    if code != 0:
        return None
    own = {cfg["progress"][key] for key in ("page", "done_page", "overview")} | {po.OLD_OVERVIEW}
    plan_dir = cfg["progress"]["plan_dir"].rstrip("/")
    folders = (f"{plan_dir}/", f"{posixpath.join(posixpath.dirname(plan_dir), 'specs')}/", f"{HANDOFFS}/")
    specs = [f"{glob.rstrip('/')}/*" for glob in cfg["progress"]["specs"]]
    rulings = f"{layout.place(layout.load(), 'rulings')}/*-rulings.md"

    def paper(name: str) -> bool:
        return (name in own or name.startswith(folders) or fnmatch.fnmatchcase(name, rulings)
                or any(fnmatch.fnmatchcase(name, spec) for spec in specs))

    found = []
    for block in out.split("\x01")[1:]:
        head, *names = block.split("\n")
        sha, _, subject = head.partition(" ")
        if not subject.startswith("progress:") and any(n and not paper(n) for n in names):
            found.append((sha, subject))
    return found


def _names(subject: str, pattern: str) -> bool:
    """`pattern` as a whole token: `R1.1` is in neither `R1.10` nor `XR1.1`."""
    return re.search(rf"(?<![A-Za-z0-9])(?:{pattern})(?![A-Za-z0-9]|\.\d)", subject) is not None


def _reverted(root: Path, ref: str) -> set[str]:
    """The commits of `ref` that a later `git revert` there took back (a reverted revert takes back nothing)."""
    code, out = pr._git(root, "log", "--no-show-signature", "--grep=This reverts commit", "--format=%x01%H%n%B", ref, "--")
    gone: set[str] = set()
    for block in out.split("\x01")[1:] if code == 0 else []:  # newest first
        sha, _, body = block.partition("\n")
        if sha in gone:
            continue
        for target in re.findall(r"This reverts commit ([0-9a-f]{40,64})", body):
            gone.add(target)
            if pr._git(root, "rev-parse", "--verify", "-q", f"{target}^2")[0] == 0:  # a merge: all it brought in
                code, listed = pr._git(root, "rev-list", target, f"^{target}^1")
                gone.update(listed.split() if code == 0 else ())
    return gone


def _merged(root: Path, ctx: dict, ref: str) -> list[str]:
    """Warnings: the task states of the integration branch against its commits. Nothing is ticked, nothing fails."""
    cfg = ctx["cfg"]
    try:
        rows = pi.read_index(_show(root, ref, cfg["progress"]["page"]) or "")
    except PageError:
        return []  # not split there yet, or a table the rules above name
    commits = _code_commits(root, cfg, ref)
    if commits is None:
        return [f"merged-unchecked: warning: git cannot list the commits of {ref}; ticks were not compared"]
    gone = _reverted(root, ref)
    commits = [(sha, subject) for sha, subject in commits if sha not in gone]
    warnings = []
    for row in rows:
        if row.state.kind == "superseded":
            continue
        try:
            tasks = pi.read_plan(_show(root, ref, row.path) or "").tasks
        except PageError:
            continue
        try:  # a tick this tree already carries needs no reminder
            here = {t.id for t in pi.read_plan(pr._working(root, row.path) or "").tasks if t.state.kind == "done"}
        except PageError:
            here = set()
        for task in tasks:
            sha, subject = next(((s, m) for s, m in commits if _names(m, re.escape(task.id))), (None, ""))
            # a revert that says no commit (an edited message) still takes the task back
            undone = subject.startswith("Revert ") and not subject.startswith('Revert "Revert ')
            if task.state.kind in ("open", "waiting") and sha and not undone and task.id not in here:
                warnings.append(f"merged-not-ticked: warning: {row.path}: {task.id} is {task.state.kind} but commit "
                                f"{sha[:10]} on {ref} names it; run `orchkit progress done {task.id} --proof "
                                f'"{sha[:10]}; <check that passed>"`')
            elif task.state.kind == "done" and not sha:
                # only a commit this repository has can be shown unmerged
                proofs = [p for p in progress_tick._SHA.findall(task.proof)
                          if pr._git(root, "rev-parse", "--verify", "-q", f"{p}^{{commit}}")[0] == 0]
                if proofs and all(pr._git(root, "merge-base", "--is-ancestor", p, ref)[0] != 0 for p in proofs):
                    warnings.append(f"tick-not-merged: warning: {row.path}: {task.id} is done with {proofs[0]}, which "
                                    f"is not on {ref}, and no commit there names it; check that its code was merged")
    return warnings


def _without_id(root: Path, ctx: dict) -> list[str]:
    """On a branch holding a claim: its code commits that name nothing of the claimed plan."""
    if _on_integration(root, ctx):
        return []
    here = progress_claims._branch(root)
    claimed = sorted({i.partition(".")[0] for i, c in progress_claims.Claims(ctx).all().items() if c["branch"] == here})
    if not claimed or (base := _merge_base(root, ctx)) is None:
        return []
    # `S` alone is too common a word to name the small-changes plan
    pattern = "|".join(rf"{i}\.\d+" if i == SMALL_ID else rf"{re.escape(i)}(?:\.\d+)?" for i in claimed)
    return [f"commit-without-id: warning: {sha[:10]} \"{subject}\" names no task of {', '.join(claimed)}; "
            "name the task ID in the commit subject"
            for sha, subject in _code_commits(root, ctx["cfg"], "--no-merges", f"{base}..HEAD") or []
            if not _names(subject, pattern)]


def _not_ticked(root: Path, ctx: dict, rows: list[pi.Row], plans: dict[str, pi.Plan]) -> list[tuple[str, str]]:
    """On a branch holding a claim: a task of the claimed plan or of `S` that its code commits name, still open here."""
    if _on_integration(root, ctx):
        return []
    here = progress_claims._branch(root)
    claimed = {i.partition(".")[0] for i, c in progress_claims.Claims(ctx).all().items() if c["branch"] == here}
    if not claimed or (base := _merge_base(root, ctx)) is None:
        return []
    gone = _reverted(root, "HEAD")
    commits = [(sha, subject) for sha, subject in
               _code_commits(root, ctx["cfg"], "--no-merges", f"{base}..HEAD") or []
               if sha not in gone and (not subject.startswith("Revert ") or subject.startswith('Revert "Revert '))]
    ref = pr.Source(ctx, root).ref
    problems = []
    for row in rows:
        if row.id not in claimed | {SMALL_ID} or row.id not in plans or row.state.kind == "superseded":
            continue
        ticked = set()  # `done` ticks an `S` task on the integration branch, not in this tree
        if row.id == SMALL_ID:
            try:
                there = pi.read_plan(_show(root, ref, row.path) or "").tasks
                ticked = {t.id for t in there if t.state.kind != "open"}
            except PageError:
                pass
        for task in plans[row.id].tasks:
            if task.state.kind != "open" or task.id in ticked:
                continue
            ident = re.escape(task.id)
            part = rf"\(part of {ident}\)"  # work on a task that goes on
            sha = next((s for s, m in commits if _names(re.sub(part, "", m), ident)), None)
            if sha:
                problems.append(("task-not-ticked", f"{row.path}: {task.id} is open but commit {sha[:10]} on this "
                                                    f"branch names it; run `orchkit progress done {task.id} --proof "
                                                    f'"{sha[:10]}; <check that passed>"` or `orchkit progress wait '
                                                    f'{task.id} --question "<question>" --pick "<pick>" --reason <{"|".join(pi.WAIT_REASONS)}> '
                                                    f'--tried "<what was tried>"`, or name it in the commit as `(part of {task.id})`'))
    return problems


# ---------------------------------------------------------------- warnings


def _stale(root: Path, ctx: dict, rows: list[pi.Row], plans: dict[str, pi.Plan]) -> list[str]:
    cfg = ctx["cfg"]["progress"]
    out = [f"stale-counts: warning: {cfg['page']}: {r.id} says {r.tasks or 'nothing'}, its plan {po.counted(r, plans[r.id])}; "
           "run `orchkit progress overview`"
           for r in rows if r.id in plans and r.tasks != po.counted(r, plans[r.id])]
    out += [f"stale-counts: warning: {cfg['page']}: {r.id} says {r.built} built, its plan "
            f"{po.counted(r, plans[r.id], po.built)}; run `orchkit progress overview`"
            for r in rows if r.id in plans and r.built and r.built != po.counted(r, plans[r.id], po.built)]
    try:
        want = po._render(root, ctx["cfg"], [(r, plans.get(r.id)) for r in rows])
        have = po.read(root / cfg["overview"])
    except (PageError, progress_write.Refused):
        return out  # the rules above name what is wrong
    if have is None or po.steady(have) != po.steady(want):
        out.append(f"stale-overview: warning: {cfg['overview']}: behind the plans; run `orchkit progress overview`")
    return out


def _readable(root: Path, ctx: dict) -> list[str]:
    overview = ctx["cfg"]["progress"]["overview"]
    try:
        denied = json.loads((root / ".claude" / "settings.json").read_text(encoding="utf-8-sig"))["permissions"]["deny"]
        for rule in denied:
            if (hit := re.fullmatch(r"Read\((?:\./|/)?(.+)\)", str(rule))) and fnmatch.fnmatchcase(overview, hit[1]):
                return []
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return [f"overview-readable: warning: .claude/settings.json: add \"Read(./{overview})\" to permissions.deny "
            "(`orchkit progress overview` is for people)"]


def run(root: Path, ctx: dict, page: str) -> tuple[list[tuple[str, str]], list[str]]:
    """(problems as (rule, message), warning lines) of the split page `page`."""
    cfg = ctx["cfg"]["progress"]
    index, done_page = cfg["page"], cfg["done_page"]
    problems = _branch_edits(root, ctx) + _header_lines(root, ctx, page)
    size = len(page.encode("utf-8"))
    if size > MAX_INDEX_BYTES:
        problems.append(("index-size", f"{index}: {size} bytes, at most {MAX_INDEX_BYTES}; move finished plans out with "
                                       "`orchkit progress land <ID>`"))
    stray = set()
    for table in pi._tables(page):
        for n, line in table.rows:
            ident = _unescape(_cells(line)[0])
            if pi._TASK_ID.fullmatch(ident):
                stray.add(n)
                problems.append(("task-in-index", f"{index}: line {n}: task {ident} belongs in its plan's file; delete "
                                                  f"the line and see `orchkit progress show {ident.partition('.')[0]}`"))
    try:
        rows = pi.read_index("\n".join(line for n, line in enumerate(page.split("\n"), 1) if n not in stray))
    except PageError as exc:
        rule = "index-columns" if exc.rule == "columns" else exc.rule
        problems.append((rule, f"{index}: {exc.detail}; fix the row, then run `orchkit progress check`"))
        return problems, _readable(root, ctx)

    problems += [("id", f"{index}: line {n}: not a plan ID: {ident!r}; correct the ID or take the row out, then run "
                        "`orchkit progress check`") for n, ident in pi.unknown_rows(page)]
    done_lines = _done_lines(root, done_page)
    listed = {c[0] for c in done_lines}
    for ident in _repeated([r.id for r in rows]) + sorted(listed & {r.id for r in rows}):
        problems.append(("unique-ids", f"{index}: {ident} is used twice (index and {done_page}); give the new plan "
                                       "another ID with `orchkit progress add`"))
    finished_tasks = {i for i in listed if "." in i}
    plans: dict[str, pi.Plan] = {}
    notes: list[str] = []
    for row in rows:
        if len(row.title) > pi.MAX_NAME:  # a page of the earlier layout keeps its names until it is regenerated
            if row.state.new:
                problems.append(("plan-name", _long_name(index, row)))
            else:
                notes.append(f"plan-name: warning: {_long_name(index, row)}")
        if pr._working(root, row.path) is None:
            problems.append(("missing-plan", f"{index}: {row.id}: no file {row.path}; restore it, or make it with "
                                             "`orchkit progress add`"))
            continue
        if (found := _plan(root, row.path, problems)) is None:
            continue
        text, plan = found
        plans[row.id] = plan
        _sizes(row, text, plan, problems)
        _tasks(row, plan, finished_tasks, problems)
        notes += _unreasoned(row, plan) + _no_core(row, plan) + _near_later(row, plan) + _objective(row, plan)
        if (by := pi.replaced_by(plan.meta)) is not None and (by == row.id or by not in {r.id for r in rows} | listed):
            what = f"superseded_by {by} names no other plan" if by else "status: superseded needs superseded_by: <plan ID>"
            problems.append(("superseded-by", f"{row.path}: {row.id}: {what}; name the plan that replaces it"))

    named = {r.id for r in rows} | listed
    for row in rows:
        for need in row.needs:
            if need not in named:
                problems.append(("bad-need", f"{index}: {row.id} needs {need}, which names no row and no line of "
                                             f"{done_page}; correct it (`orchkit progress next --plan` shows the rows)"))
    closed = [(r.id, r.path, plans.get(r.id)) for r in rows if r.state.kind == "done"]
    for cells in done_lines:
        link = po._LINK.fullmatch(cells[1]) if "." not in cells[0] and len(cells) > 1 else None
        if link:
            rel = posixpath.normpath(posixpath.join(posixpath.dirname(done_page), link[2]))
            found = _plan(root, rel, problems)
            closed.append((cells[0], rel, found[1] if found else None))
    for ident, rel, plan in closed:
        if plan and (left := [t.id for t in plan.tasks if t.state.kind not in FINISHED]):
            problems.append(("closed-over-open", f"{rel}: {ident} is closed but {', '.join(left)} is open; finish it "
                                                 f"with `{_PROOF}`, or set the plan open again"))
    problems += _not_ticked(root, ctx, rows, plans)
    compared = _merged(root, ctx, pr.Source(ctx, root).ref)
    wrong_needs = any(rule in ("bad-need", "task-in-two-plans") for rule, _ in problems)
    stuck = [] if wrong_needs else _never_starts(rows, plans, done_lines) + _behind_parked(ctx, rows, plans, done_lines)
    warnings = notes + stuck + _out_of_order(ctx, index, rows, plans, listed) + compared + _without_id(root, ctx)
    if _on_integration(root, ctx):
        warnings += _stale(root, ctx, rows, plans)
    return problems, warnings + _readable(root, ctx)


def _done_listed(done_lines: list[list[str]]) -> set[str]:
    return {c[0] for c in done_lines if not ("." in c[0] and c[3:4] == ["dropped"])}


def _behind_parked(ctx: dict, rows: list[pi.Row], plans: dict[str, pi.Plan],
                   done_lines: list[list[str]]) -> list[str]:
    """Warnings: work that waits for a parked plan no session holds, so it stands until the user unparks it."""
    claimed = {i.partition(".")[0] for i in progress_claims.Claims(ctx).all()}
    paths_of = {r.id: r.path for r in rows}
    return [f"parked-need: warning: {paths_of[waiter]}: {pr.behind_words(waiter, aside)}"
            for waiter, aside in pr.behind_parked(rows, plans, _done_listed(done_lines)) if aside not in claimed]


def _never_starts(rows: list[pi.Row], plans: dict[str, pi.Plan], done_lines: list[list[str]]) -> list[str]:
    """Warnings: the tasks nobody will be offered, ever. A warning, so a page that passed stays green. Not judged while
    a Need is wrong: that is its own failure, and everything behind it would be listed too."""
    done = _done_listed(done_lines)
    paths_of = {r.id: r.path for r in rows}
    return [f"never-starts: warning: {paths_of[ident.partition('.')[0]]}: {ident} can never start: it needs {ref}, "
            f"which {wrong}; correct its Needs or its wait, or drop it"
            for ident, (ref, wrong) in pr.never(rows, plans, done).items()]


def _out_of_order(ctx: dict, index: str, rows: list[pi.Row], plans: dict[str, pi.Plan], listed: set[str]) -> list[str]:
    """A later row is done while an earlier one is open with every Need done and no claim."""
    done = pr.replaced(listed | {r.id for r in rows if r.state.kind == "done"}, pr.targets(rows))
    claimed = {i.partition(".")[0] for i in progress_claims.Claims(ctx).all()}
    last = max((n for n, r in enumerate(rows) if r.state.kind == "done"), default=0)
    return [f"out-of-order: warning: {index}: {r.id} is open and ready but a later plan is done; take it with "
            f"`orchkit progress doing {r.id}`"
            for r in rows[:last]
            if r.state.kind == "open" and r.id not in claimed and all(n in done for n in r.needs)]
