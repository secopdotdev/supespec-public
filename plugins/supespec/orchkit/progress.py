"""`orchkit progress`: the always-current progress page. Verbs: init, adopt, refresh, check, next, show, doing, claims, overlap, used, done, wait, add, order, scope, land, overview, split, unnamed, sync.

Every verb works on the tree the command runs in (`tree(ctx)`): the worktree when the cwd is in one, else the project.
A project that declined the page keeps a tracked file, `OPTOUT`; every verb then prints one line and exits 0.
Exit codes follow orchkit: 0 fine, 1 problems, 2 broken input, 64 usage.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath

from orchkit.config import ConfigError
from orchkit import BROKEN, OK, REPORT, USAGE, progress_add, progress_build, progress_check, progress_claims, progress_index, progress_index_check, progress_land, progress_overlap, progress_overview, progress_page, progress_read, progress_scope, progress_sources, progress_split, progress_starter, progress_sync, progress_tick, progress_unnamed, roots, statemd

VERBS = ("init", "adopt", "refresh", "check", "next", "show", "doing", "claims", "overlap", "used", "done", "wait", "add", "fill", "order", "scope", "land", "overview", "split", "unnamed", "sync")
OPTOUT = ".supespec/progress-declined"  # a tracked file: its presence records the operator's no


def tree(ctx) -> Path:
    """The tree every verb reads and writes: the worktree root, falling back to the project root."""
    return Path(ctx.get("worktree_root") or ctx["repo_root"])


def page_path(ctx) -> Path:
    return tree(ctx) / ctx["cfg"]["progress"]["page"]


def opted_out(ctx) -> bool:
    return (tree(ctx) / OPTOUT).is_file()


def _usage(msg: str) -> int:
    print(f"orchkit: progress: {msg}", file=sys.stderr)
    return USAGE


def _broken(verb: str, msg: str) -> int:
    print(f"orchkit: progress: {verb}: {msg}", file=sys.stderr)
    return BROKEN


def page_setting_problem(ctx) -> str | None:
    """Why a `[progress]` path the verbs write cannot be used, or None. Each must be a relative path inside the tree,
    with no `..`."""
    for key in ("page", "done_page", "overview", "plan_dir"):
        value = ctx["cfg"]["progress"][key]
        if not value.strip():
            return f"[progress] {key} is empty; name a path relative to the tree"
        if PurePosixPath(value).is_absolute() or PureWindowsPath(value).is_absolute() or value.startswith(("/", "\\")):
            return f"[progress] {key} {value!r} is absolute; use a path relative to the tree"
        if ".." in re.split(r"[\\/]", value):
            return f"[progress] {key} {value!r} contains '..'; it must stay inside the tree"
    return None


def _template() -> str:
    return (roots.package_root() / "templates" / "progress.md").read_text(encoding="utf-8")


def _write_new_page(target: Path) -> bool:
    """Write the template as the first page; False when a page exists already (never overwritten)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(target, "x", encoding="utf-8", newline="\n") as handle:  # exclusive: never overwrites a page
            handle.write(_template())
    except FileExistsError:
        return False
    return True


def _init(argv: list[str], ctx) -> int:
    extra = [a for a in argv if a != "--project"]
    if extra:
        return _usage(f"init takes only --project, got {extra[0]!r}")
    if (problem := page_setting_problem(ctx)):
        return _broken("init", problem)
    if argv:
        return progress_starter.run(ctx, tree(ctx))
    target = page_path(ctx)
    if not _write_new_page(target):
        print(f"{target} exists; not overwritten")
        return REPORT
    print(f"wrote {target}")
    return OK


def _crlf(text: str) -> bool:
    crlf = text.count("\r\n")
    return crlf > 0 and crlf > text.count("\n") - crlf


def _conflicts_outside_zones(text: str, page: progress_page.Page) -> int | None:
    """The 1-based line of the first conflict marker outside every zone, None when there is none."""
    lines = text.splitlines(keepends=True)
    if not any(re.match(r"(<{7}|>{7})(?: |$)", ln.rstrip("\r\n")) for ln in lines):
        return None  # no conflict at all: a bare `=======` is a heading underline
    pos = 0
    for number, raw in enumerate(lines, 1):
        if re.match(r"(<{7}|={7}|>{7})(?: |$)", raw.rstrip("\r\n")) and not any(s <= pos < e for s, e in page.spans.values()):
            return number
        pos += len(raw)
    return None


def _write_rulings(root: Path, rel: str, body: str) -> bool:
    """The committed rulings file, overwritten each run (made, with its folder, when missing); untouched (False) when already right."""
    target = root / rel
    if target.is_file():
        if target.read_bytes() == body.encode("utf-8"):
            return False
        statemd._replace_file(target, body.encode("utf-8"))
        return True
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(body)
    return True


def _refresh_page(ctx, finishing: bool, report: list[str] | None = None) -> tuple[int, list[str]]:
    """Rebuild the zones of the page. (exit code, `added <kind> <path>` lines for rows new on the page).
    With `finishing`, the rulings file and the missing Carry-over rows of the plan being finished are written too, and the
    lines to tell the operator (`added carry-over <stem>: <finding>`, what was written) are appended to `report`."""
    if (problem := page_setting_problem(ctx)):
        return _broken("refresh", problem), []
    target = page_path(ctx)
    try:
        raw = target.read_bytes()
        text = raw.decode("utf-8")
    except FileNotFoundError:
        return _broken("refresh", f"no page at {target}; run `orchkit progress adopt` first"), []
    except (OSError, UnicodeDecodeError) as exc:
        return _broken("refresh", f"cannot read {target}: {exc}"), []
    try:
        page = progress_page.parse(text)
    except progress_page.PageError as exc:
        return _broken("refresh", f"{target} is not a readable page: {exc}"), []
    if (line := _conflicts_outside_zones(text, page)) is not None:
        return _broken("refresh", f"{target} line {line}: conflict marker outside the generated zones; resolve it by hand"), []
    root = tree(ctx)
    picked: dict = {}
    try:
        tip = progress_sources.head(root)
        zones = progress_build.build(root, ctx["cfg"], page, finishing=tip if finishing else None, picked=picked)
    except progress_build.BuildError as exc:
        return _broken("refresh", str(exc)), []
    harvest = progress_build.harvest(root, ctx["cfg"], picked["state"], page) if finishing and "state" in picked else None
    crlf = _crlf(text)
    if crlf:  # a zone already right, bar its line endings, stays as it is
        zones = {n: b for n, b in zones.items() if b.replace("\r\n", "\n") != page.zones[n].replace("\r\n", "\n")}
    try:
        out = progress_page.render(page, zones)
        if crlf:  # write each regenerated zone with CRLF, so the page has no mixed line endings
            fresh = progress_page.parse(out)
            for name in sorted(fresh.spans, key=lambda n: fresh.spans[n][0], reverse=True):
                if name in zones:
                    start, end = fresh.spans[name]
                    out = out[:start] + out[start:end].replace("\r\n", "\n").replace("\n", "\r\n") + out[end:]
    except (ValueError, progress_page.PageError) as exc:
        return _broken("refresh", f"cannot render the page: {exc}"), []
    if harvest is not None:
        out = progress_build.add_carry_rows(out, harvest.rows)
    if out != text:
        try:
            statemd._replace_file(target, out.encode("utf-8"))
        except OSError as exc:
            return _broken("refresh", f"cannot write {target}: {exc.strerror or exc}"), []
    if harvest is not None:
        wrote = True
        if harvest.path is not None:
            try:
                wrote = _write_rulings(root, harvest.path, harvest.body)
            except OSError as exc:
                return _broken("refresh", f"cannot write {root / harvest.path}: {exc.strerror or exc}"), []
        if report is not None:
            notes = harvest.notes if wrote else [n.replace("rulings: wrote ", "rulings: ", 1).replace(" (", " already current (", 1)
                                                 for n in harvest.notes]
            report.extend([*harvest.added, *notes])
    before = set(progress_build.row_keys(page.zones["plans"]))
    added = [f"added {kind} {key}" for kind, key in progress_build.row_keys(zones.get("plans", page.zones["plans"]))
             if (kind, key) not in before]
    return OK, added


def _say_behind(ctx) -> None:
    """One notice line when the branch of record is behind its upstream. Not a rule hit; it never changes the exit code."""
    line = progress_sources.behind_line(tree(ctx), ctx["cfg"]["project"]["integration_branch"])
    if line:
        print(line)


def _split(ctx) -> bool:
    """True when the page in this tree is the split layout; False for a legacy, absent or unreadable page."""
    try:
        text = page_path(ctx).read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    return progress_index.layout(text) == "split"


def _refresh_split(finishing: bool, ctx) -> int:
    """Recount Tasks and rebuild the overview through the writer, from the integration branch only."""
    if finishing:
        root = tree(ctx)
        try:
            found = progress_build.split_rulings(root, ctx["cfg"])
            wrote = found.path is None or _write_rulings(root, found.path, found.body)
        except progress_build.BuildError as exc:
            return _broken("refresh", str(exc))
        except OSError as exc:
            return _broken("refresh", f"cannot write the rulings file: {exc.strerror or exc}")
        for note in found.notes:
            print(note if wrote else f"rulings: {found.path} already current")
        print("split layout: close the plan with orchkit progress land <ID>")
        return OK
    branch = ctx["cfg"]["project"]["integration_branch"]
    if progress_claims._branch(tree(ctx)) != branch:
        print(f"progress: split layout: counts and overview are rebuilt on {branch}; nothing written")
        return OK
    page = ctx["cfg"]["progress"]["page"]
    code, committed = progress_read._git(tree(ctx), "show", f"HEAD:{page}")
    if code != 0 or progress_index.layout(committed) != "split":
        print(f"progress: {page} is not committed on {branch}; commit it, then run this again")
        return REPORT
    return progress_overview.overview_cmd([], ctx, tree(ctx))


def _refresh(argv: list[str], ctx) -> int:
    flags = [a for a in argv if a != "--finishing"]
    if flags:
        return _usage(f"refresh takes only --finishing, got {flags[0]!r}")
    if page_setting_problem(ctx) is None and _split(ctx):
        return _refresh_split("--finishing" in argv, ctx)
    report: list[str] = []
    code, _added = _refresh_page(ctx, "--finishing" in argv, report)
    for line in report:
        print(line)
    if code == OK:
        _say_behind(ctx)
    return code


def _adopt(argv: list[str], ctx) -> int:
    if argv:
        return _usage(f"adopt takes no arguments, got {argv[0]!r}")
    if (problem := page_setting_problem(ctx)):
        return _broken("adopt", problem)
    if progress_sources.head(tree(ctx)) is not None:  # an unborn HEAD is named by the refresh below
        try:
            progress_sources.integration(tree(ctx), ctx["cfg"], strict=True)
        except (ConfigError, RuntimeError) as exc:  # before any page is written
            return _broken("adopt", str(exc))
    try:
        wrote = _write_new_page(page_path(ctx))
    except OSError as exc:
        return _broken("adopt", f"cannot write {page_path(ctx)}: {exc.strerror or exc}")
    if _split(ctx):
        if wrote:
            print(f"wrote {page_path(ctx)}")
            return OK
        print(f"progress: {page_path(ctx)} is already split layout; nothing to adopt")
        return REPORT
    code, added = _refresh_page(ctx, False)
    for line in added:
        print(line)
    return code


def _check(argv: list[str], ctx) -> int:
    """Verify the page against the gate rules; never writes. 0 fine, 1 problems, 2 no page or not a repository."""
    flags = [a for a in argv if a != "--strict"]
    if flags:
        return _usage(f"check takes only --strict, got {flags[0]!r}")
    if (problem := page_setting_problem(ctx)):
        return _broken("check", problem)
    target, root = page_path(ctx), tree(ctx)
    try:
        text = target.read_bytes().decode("utf-8")
    except FileNotFoundError:
        text = None
    except (OSError, UnicodeDecodeError) as exc:
        return _broken("check", f"cannot read {target}: {exc}")
    if (reason := progress_check.broken_input(root, text, ctx["cfg"]["project"]["integration_branch"])):
        return _broken("check", f"{reason} ({target})")
    if progress_index.layout(text) == "split" or progress_index_check.split_before(root, ctx):
        try:
            found, warnings = progress_index_check.run(root, ctx, text)
        except progress_read._Stop as stop:  # a file that cannot be read
            return _broken("check", stop.message)
        for rule, message in found:
            print(f"{rule}: {message}")
        for line in warnings:
            print(line)
        _say_behind(ctx)
        return REPORT if found else OK
    try:
        page = progress_page.parse(text)
    except progress_page.PageError:
        page = None  # the gate names the unreadable page as a problem
    if page is not None and (line := _conflicts_outside_zones(text, page)) is not None:
        return _broken("check", f"{target} line {line}: conflict marker outside the generated zones; resolve it by hand")
    notes: list[str] = []
    problems = progress_check.run(root, ctx["cfg"], text, "--strict" in argv, notes=notes)
    for problem in problems:
        print(f"{problem.rule}: {problem.message}")
    for line in notes:
        print(line)
    _say_behind(ctx)
    return REPORT if problems else OK


def _read_verb(verb: str, argv: list[str], ctx) -> int:
    if (problem := page_setting_problem(ctx)):
        return _broken(verb, problem)
    claims = progress_claims.Claims(ctx, tree(ctx))  # with the tree: `next` also skips pushed branches
    if verb == "next":
        return progress_read.next_cmd(argv, ctx, tree(ctx), claims.claimed, claims.doing)
    return progress_read.show_cmd(argv, ctx, tree(ctx), claims.doing,
                                  lambda ident: progress_claims.started(ctx, ident))


def _doing(argv: list[str], ctx) -> int:
    if (problem := page_setting_problem(ctx)):
        return _broken("doing", problem)
    return progress_claims.doing_cmd(argv, ctx, tree(ctx))


def _add(argv: list[str], ctx) -> int:
    if (problem := page_setting_problem(ctx)):
        return _broken("add", problem)
    return progress_add.add_cmd(argv, ctx, tree(ctx))


def _fill(argv: list[str], ctx) -> int:
    if (problem := page_setting_problem(ctx)):
        return _broken("fill", problem)
    return progress_add.fill_cmd(argv, ctx, tree(ctx))


def _order(argv: list[str], ctx) -> int:
    if (problem := page_setting_problem(ctx)):
        return _broken("order", problem)
    return progress_add.order_cmd(argv, ctx, tree(ctx))


def _tick(verb: str, argv: list[str], ctx) -> int:
    if (problem := page_setting_problem(ctx)):
        return _broken(verb, problem)
    run = progress_tick.done_cmd if verb == "done" else progress_tick.wait_cmd
    return run(argv, ctx, tree(ctx))


def _split_verb(verb: str, run, argv: list[str], ctx) -> int:
    if (problem := page_setting_problem(ctx)):
        return _broken(verb, problem)
    return run(argv, ctx, tree(ctx))


_HANDLERS = {"init": _init, "adopt": _adopt, "refresh": _refresh, "check": _check,
             "next": lambda argv, ctx: _read_verb("next", argv, ctx),
             "show": lambda argv, ctx: _read_verb("show", argv, ctx),
             "overlap": lambda argv, ctx: _split_verb("overlap", progress_overlap.overlap_cmd, argv, ctx),
             "doing": _doing, "add": _add, "fill": _fill, "order": _order, "claims": progress_claims.claims_cmd, "used": progress_claims.used_cmd,
             "done": lambda argv, ctx: _tick("done", argv, ctx),
             "wait": lambda argv, ctx: _tick("wait", argv, ctx),
             "scope": lambda argv, ctx: _split_verb("scope", progress_scope.scope_cmd, argv, ctx),
             "land": lambda argv, ctx: _split_verb("land", progress_land.land_cmd, argv, ctx),
             "overview": lambda argv, ctx: _split_verb("overview", progress_overview.overview_cmd, argv, ctx),
          "split": lambda argv, ctx: _split_verb("split", progress_split.split_cmd, argv, ctx),
          "unnamed": lambda argv, ctx: _split_verb("unnamed", progress_unnamed.unnamed_cmd, argv, ctx),
          "sync": lambda argv, ctx: _split_verb("sync", progress_sync.sync_cmd, argv, ctx)}


def main(argv: list[str], ctx: dict) -> int:
    if not argv or argv[0] not in VERBS:
        from orchkit import cli  # here: cli is the entry point that imports this module

        try:
            running = f" (orchkit {cli._version()})"  # an old copy lacks newer verbs: say which one answered
        except (OSError, ValueError, KeyError, TypeError):
            running = ""
        return _usage(f"needs one of: {', '.join(VERBS)}{running}")
    verb, rest = argv[0], argv[1:]
    if opted_out(ctx):
        print('{"decision": "ok"}' if verb == "overlap" else f"progress: opted out ({OPTOUT} exists); {verb} did nothing")
        return OK
    if verb not in ("init", "claims", "overlap", "used", "sync"):  # no branch note: these read none, or a hook calls them
        note = progress_sources.integration(tree(ctx), ctx["cfg"]).note  # one line per run, never per call site
        if note:
            print(note, file=sys.stderr)
    code = _HANDLERS[verb](rest, ctx)
    if code == OK and verb in ("add", "order", "land"):  # the record changed: its pages go to every tree
        progress_sync.after(ctx, tree(ctx), rest)
    if code == OK and verb not in ("overlap", "used", "unnamed", "sync"):  # a hook's call and asking must not count as using
        progress_claims.record(ctx, tree(ctx), verb, rest)
    return code
