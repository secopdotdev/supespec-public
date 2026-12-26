"""`orchkit progress unnamed [--all]`: work that no ledger row names, or that a row still calls open. Writes nothing.

Sources: open PRs (`gh`); local and `origin` branches not merged into the integration branch; handoffs of
`docs/handoffs/` with `status: open`; and, on a split ledger, the open or waiting tasks that a merged commit names.
Those are reported and never ticked: a commit that names a task proves neither that it is finished nor that a check
passed. A row is a table row of the page, a plan or the finished-plans page (of a page that is not split, a list item
too), read from this tree. Each source prints its count and its first `MAX_LINES` lines, with `--all` every line. Exit 0
nothing listed, 1 something listed, 2 a source could not be read: never clean.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

from orchkit import BROKEN, OK, REPORT, USAGE, layout, progress_index as pi, progress_index_check as checks
from orchkit import progress_read as pr, progress_sources

PR_LIMIT = 500
GH_TIMEOUT_S = 60
MAX_LINES = 20
HANDOFFS = layout.place(layout.load(), "handoff")
_LIST_ITEM = re.compile(r"\s*(?:[-*+]|\d{1,9}[.)])\s+\S")


def _whole(name: str, text: str) -> bool:
    return re.search(rf"(?<![\w/.-]){re.escape(name)}(?![\w/-]|\.\w)", text) is not None


def _rows(root: Path, cfg: dict, unchecked: list[str]) -> str:
    """Every ledger row, one a line."""
    conf = cfg["progress"]
    files = [root / conf["page"], root / conf["done_page"], *sorted((root / conf["plan_dir"]).glob("*.md"))]
    out: list[str] = []
    for n, path in enumerate(files):
        if not path.exists() and n:
            continue
        try:
            text = path.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            unchecked.append(f"ledger rows of {path.relative_to(root).as_posix()}")
            continue
        listed = n == 0 and pi.layout(text) != "split"
        out += [line.strip() for line in text.split("\n")
                if line.lstrip().startswith("|") or (listed and _LIST_ITEM.match(line))]
    return "\n".join(out)


def _open_prs(root: Path) -> tuple[list[dict] | None, str]:
    """(the open PRs, ""), or (None, why `gh` did not say): never an empty list for a source not read."""
    env = dict(progress_sources.git_env(), GH_PROMPT_DISABLED="1", GH_NO_UPDATE_NOTIFIER="1")
    command = ["gh", "pr", "list", "--state", "open", "--limit", str(PR_LIMIT), "--json", "number,title,headRefName"]
    try:
        done = subprocess.run(command, cwd=str(root), env=env, stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=GH_TIMEOUT_S, check=False)
        if done.returncode != 0:
            said = done.stderr.decode("utf-8", "replace").strip().splitlines()
            return None, f"gh exit {done.returncode}" + (f": {said[0]}" if said else "")
        found = json.loads(done.stdout.decode("utf-8"))
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return None, f"gh did not answer ({type(exc).__name__})"
    if not isinstance(found, list):
        return None, "gh printed no list"
    return found, ""


def _prs(root: Path, rows: str, unchecked: list[str]) -> list[tuple[str, bool]] | None:
    found, why = _open_prs(root)
    if found is None:
        unchecked.append(f"open PRs: {why}")
        return None
    if len(found) >= PR_LIMIT:
        unchecked.append(f"open PRs past the first {PR_LIMIT}")
    out = []
    for item in found:
        number, head = item.get("number"), str(item.get("headRefName", ""))
        named = bool(re.search(rf"(?:#|/pull/|\bPR ){number}(?!\d)", rows)) or (bool(head) and _whole(head, rows))
        out.append((f"pr: #{number} {item.get('title', '')} (branch {head})", named))
    return out


def _branches(source: pr.Source, rows: str, unchecked: list[str]) -> list[tuple[str, bool]] | None:
    names = progress_sources.unmerged_branches(source.root, source.ref, "origin")
    if names is None:
        unchecked.append(f"unmerged branches: git cannot compare them with {source.ref}")
        return None
    kept = source.cfg["project"]["integration_branch"]
    return [(f"branch: {name}", _whole(name, rows)) for name in names if name != kept]


def _handoffs(root: Path, rows: str, unchecked: list[str]) -> list[tuple[str, bool]] | None:
    folder = root / HANDOFFS
    if folder.exists() and not folder.is_dir():
        unchecked.append(f"open handoffs: {HANDOFFS} is not a folder")
        return None
    out = []
    for path in sorted(folder.rglob("*.md")):
        rel = path.relative_to(root).as_posix()
        try:
            text = path.read_bytes().decode("utf-8").replace("\r\n", "\n")
        except (OSError, UnicodeDecodeError):
            unchecked.append(f"{rel}: cannot be read")
            continue
        if pi._front_matter(text).get("status", "").strip() == "open":
            out.append((f"handoff: {rel}", _whole(path.name, rows.replace("/", " "))))
    return out


def _since_row(source: pr.Source, rel: str, ident: str) -> set[str]:
    """The commits of the integration branch that came after the one that first wrote the row of `ident` in `rel`."""
    row = f"^[|] *{ident.replace('.', '[.]')} *[|]"
    code, out = pr._git(source.root, "log", "--no-show-signature", "--format=%H", "-G", row, source.ref, "--", rel)
    if code != 0 or not out.split():
        return set()
    code, out = pr._git(source.root, "rev-list", f"{out.split()[-1]}..{source.ref}")
    return set(out.split()) if code == 0 else set()


def _named_tasks(source: pr.Source, unchecked: list[str]) -> list[tuple[str, bool]] | None:
    """Each open or waiting task that a code commit of the integration branch names, newer than its row. An older use
    of the number does not count, nor a commit a revert took back."""
    commits = checks._code_commits(source.root, source.cfg, source.ref)
    if commits is None:
        unchecked.append(f"tasks named by a merged commit: git cannot list the commits of {source.ref}")
        return None
    gone = checks._reverted(source.root, source.ref)
    commits = [(sha, subject) for sha, subject in commits if sha not in gone
               and not (subject.startswith("Revert ") and not subject.startswith('Revert "Revert '))]
    out = []
    for row in source.index():
        if not pr.unfinished(row.state):
            continue
        plan = pr._read_plan(source, row)
        if plan is None:
            unchecked.append(f"tasks of {row.id}: no plan file {row.path}")
            continue
        for task in plan.tasks:
            if task.state.kind not in ("open", "waiting"):
                continue
            named = [(sha, subject) for sha, subject in commits if checks._names(subject, re.escape(task.id))]
            if not named:
                continue
            since = _since_row(source, row.path, task.id)
            if hit := next((n for n in named if n[0] in since), None):
                out.append((f"{task.id} ({pi.format_state(task.state)}; {hit[0][:10]} {hit[1]})", False))
    return out


def _unnamed(ctx: dict, root: Path, every: bool) -> int:
    source = pr.Source(ctx, root)
    unchecked: list[str] = []
    rows = _rows(root, ctx["cfg"], unchecked)
    sources = [("open PRs", _prs(root, rows, unchecked)),
               ("unmerged branches", _branches(source, rows, unchecked)),
               ("open handoffs", _handoffs(root, rows, unchecked))]
    page = source.shared(ctx["cfg"]["progress"]["page"])
    if page is not None and pi.layout(page) == "split":
        sources.append(("named by a merged commit, still open", _named_tasks(source, unchecked)))
    else:
        print("note: the page is not split: it has no task IDs a commit could name")
    total = 0
    for title, found in sources:
        if found is None:
            continue
        lost = [text for text, named in found if not named]
        total += len(lost)
        if title.startswith("named by"):
            print(f"{title}: {len(lost)}")
        else:
            print(f"{title}: {len(found)} read, {len(lost)} no row names")
        shown = lost if every else lost[:MAX_LINES]
        for text in shown:
            print(f"  {text}")
        if more := len(lost) - len(shown):
            print(f"  and {more} more (`orchkit progress unnamed --all` lists every one)")
    for what in unchecked:
        print(f"not checked: {what}")
    print(f"unnamed: {total}")
    return BROKEN if unchecked else REPORT if total else OK


def unnamed_cmd(argv: list[str], ctx: dict, root: Path) -> int:
    if argv not in ([], ["--all"]):
        print(f"orchkit: progress: unnamed: takes --all or nothing, got {' '.join(argv)!r}", file=sys.stderr)
        return USAGE
    try:
        return _unnamed(ctx, root, bool(argv))
    except pr._Stop as exc:
        print(f"orchkit: progress: unnamed: {exc.message}", file=sys.stderr)
        return BROKEN
