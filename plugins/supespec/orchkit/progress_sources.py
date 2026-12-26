"""Source readers for the progress page: plan files, spec folders, git facts and STATE.md files.

Read only: nothing here writes a file, calls the network, or raises on a malformed input. Every git call is an argument
list run without a shell; a git failure (not a repo, unknown rev, timeout) gives None, [] or {}, never an exception.

  plans(root, cfg)              PlanInfo per file matching `progress.plans` and not `progress.plans_exclude`, sorted by path
  specs(root, cfg)              repo-relative spec folders matching `progress.specs`, sorted, no trailing slash
  states(root, cfg)             STATE.md of every worktree (`project.workspaces` globs), one PlanState per plan
  current_branch / head         the checked-out branch (None when detached) and the short sha of HEAD
  reachable                     is a commit an ancestor of a branch (True/False; None when unknown)
  unmerged_branches             local branches not merged into a branch
  merged_by_subject             the first-parent merge whose source branch is the plan
  behind_line                   the notice line when the branch of record is behind its upstream

Display conventions in PlanState: a field the file leaves empty or writes as `none` is None; `blockers` joins the
`Blockers:` line and its `- ` lines with "; "; `updated` is the file's text, compared as an ISO-8601 time (a value that
does not parse is older than any that does). Plan and STATE.md files are read as UTF-8 with a leading BOM removed.
"""
from __future__ import annotations

import datetime
import fnmatch
import functools
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from orchkit import integration as _integration
from orchkit.config import ConfigError
from orchkit.parallel import TASK
from orchkit import layout
from orchkit.integration import Resolved

GIT_TIMEOUT_S = 30
_FENCE = re.compile(r"^\s*(```|~~~)")
SPECS = layout.place(layout.load(), "spec")
_SPEC_LINE = re.compile(rf"{re.escape(SPECS)}/([^/\s`)\]>\"']+)")
_DATE_PREFIX = re.compile(r"^\d{4}-\d{2}-\d{2}-")
_NUM_PREFIX = re.compile(r"^\d+-")
_SDD_SUFFIX = re.compile(r"-sdd-plan$")
# The three merge subjects git and GitHub write; group 1 is the source branch. Anything else names no branch.
_PR_MERGE = re.compile(r"Merge pull request #\d+ from \S+/(\S+)")
_BRANCH_MERGE = re.compile(r"Merge (?:remote-tracking )?branch '([^']+)'(?: of \S+)?(?: into \S+)?")
_DONE = re.compile(r"(\d+)\s*/\s*(\d+)\s*(?:;\s*(.*))?$")


@dataclass
class PlanInfo:
    path: str  # repo-relative, forward slashes
    name: str
    summary: str | None
    spec_dir: str | None
    heading_total: int | None  # count of `### Task ` headings (0 when there are none; None when the file cannot be read)


@dataclass
class PlanState:
    plan: str
    status: str
    done: int | None
    total: int | None
    last: str | None
    next: str | None
    blockers: str | None
    updated: str | None
    file: Path
    worktree: Path
    branch: str | None
    count: int = 1  # distinct STATE.md files found for this plan across all worktrees


# ---- git -------------------------------------------------------------------------------------------------------


@functools.cache
def _repo_variables() -> frozenset[str]:
    """The variables that point git at one repository, such as the GIT_DIR and GIT_INDEX_FILE a hook runs with."""
    try:
        done = subprocess.run(["git", "rev-parse", "--local-env-vars"], stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=GIT_TIMEOUT_S, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return frozenset()
    return frozenset(done.stdout.decode("utf-8", "replace").split())


def git_env() -> dict[str, str]:
    """The environment for a git call that means the repository of its `cwd`."""
    kept = {name: value for name, value in os.environ.items() if name not in _repo_variables()}
    return dict(kept, GIT_TERMINAL_PROMPT="0")


def _git(root, *args) -> tuple[int | None, str]:
    """(exit code, stdout); (None, "") when git cannot run or times out."""
    try:
        done = subprocess.run(
            ["git", *args], cwd=str(root), stdin=subprocess.DEVNULL, capture_output=True,
            timeout=GIT_TIMEOUT_S, check=False, env=git_env(),
        )
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None, ""
    return done.returncode, done.stdout.decode("utf-8", "replace")


def current_branch(root: Path) -> str | None:
    code, out = _git(root, "symbolic-ref", "--short", "-q", "HEAD")
    return out.strip() or None if code == 0 else None


def integration(root: Path, cfg: dict, strict: bool = False) -> "Resolved":
    """The branch of record as a ref (`integration.resolve`): the local branch, else `origin/<b>`. Lenient (the default): a
    name that resolves to neither comes back as itself, so every reader still finds it unresolved, and `broken_input` names
    that to the user. `strict` lets the `ConfigError` (it names `integration_branch`) and a git `RuntimeError` through, for
    the verbs that write and must not decide against a ref that does not exist."""
    try:
        return _integration.resolve(str(root), cfg)
    except (ConfigError, RuntimeError):
        if strict:
            raise
        return Resolved(cfg["project"]["integration_branch"], cfg["project"]["integration_branch"], None)


def head(root: Path) -> str | None:
    code, out = _git(root, "rev-parse", "--short=7", "--verify", "-q", "HEAD")
    return out.strip() or None if code == 0 else None


def reachable(root: Path, rev: str, branch: str) -> bool | None:
    """True when `rev` is an ancestor of `branch`, False when not; None when `rev` or `branch` does not resolve."""
    if not rev or rev.startswith("-") or not branch or branch.startswith("-"):
        return None
    for ref in (rev, branch):
        code, _ = _git(root, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}")
        if code != 0:
            return None
    code, _ = _git(root, "merge-base", "--is-ancestor", rev, branch)
    if code == 0:
        return True
    return False if code == 1 else None


def unmerged_branches(root: Path, branch: str, remote: str = "") -> list[str] | None:
    """The branches not merged into `branch`; [] when git cannot say. With `remote`, that remote's branches too, a name
    once, and None when git cannot say, so that a caller never takes it for none."""
    if not branch or branch.startswith("-"):
        return None if remote else []
    prefixes = ("refs/heads/", *([f"refs/remotes/{remote}/"] if remote else []))
    from orchkit import progress_sync  # here: it writes, and its imports lead back to this module

    code, out = _git(root, "for-each-ref", f"--no-merged={branch}", "--format=%(refname)",
                     *(p.rstrip("/") for p in prefixes))
    if code != 0:
        return None if remote else []
    names = {ln.strip().removeprefix(prefixes[0]).removeprefix(prefixes[-1]) for ln in out.splitlines()
             if ln.strip() and not progress_sync.only_copies(root, ln.strip(), branch)}
    return sorted(names - {"HEAD"})


def _slug(stem: str) -> str:
    """Slug of a worktree branch or plan stem for `unfinished-plan-has-state`: a date, then a number, stripped (not the merge rule)."""
    return _NUM_PREFIX.sub("", _DATE_PREFIX.sub("", stem))


def _fold(text: str) -> str:
    """Lowercase, with `.` and `_` as `-`: the last step of both slugs."""
    return text.lower().replace(".", "-").replace("_", "-")


def plan_slug(stem: str) -> str:
    """The plan's slug: its file stem less one leading `YYYY-MM-DD-` and one trailing `-sdd-plan`, then folded (`_fold`)."""
    return _fold(_SDD_SUFFIX.sub("", _DATE_PREFIX.sub("", stem)))


def plan_slugs(stem: str) -> set[str]:
    """Every slug a branch may carry for the plan: `plan_slug`, and the one that keeps a `-sdd-plan` the branch is named with."""
    return {plan_slug(stem), _fold(_DATE_PREFIX.sub("", stem))} - {""}


def branch_slug(branch: str) -> str:
    """The branch's slug: its last `/` segment less one leading run of digits and `-` (`015-`), then folded."""
    return _fold(_NUM_PREFIX.sub("", branch.rsplit("/", 1)[-1]))


def merge_source_slug(subject: str) -> str | None:
    """Slug (`branch_slug`) of the branch a merge subject names as its source, else None.

    Only the whole subject in one of three shapes counts: `Merge pull request #<n> from <owner>/<branch>`,
    `Merge branch '<branch>'[ of <url>][ into <target>]` and `Merge remote-tracking branch '<remote>/<branch>'
    [ into <target>]`. The target after `into` and any free text are never read.
    """
    hit = _PR_MERGE.fullmatch(subject) or _BRANCH_MERGE.fullmatch(subject)
    if hit is None:
        return None
    return branch_slug(hit.group(1))


def names_plan(subject: str, stem: str) -> bool:
    """True when the merge subject's source branch slug equals the plan stem's slug: whole-string equality, never a prefix."""
    source = merge_source_slug(subject)
    return source is not None and source in plan_slugs(stem)


def behind_upstream(root: Path, branch: str) -> tuple[str, int] | None:
    """(upstream ref, commits) when local `branch` has an upstream and is behind it, else None. Reads existing refs only."""
    if not branch or branch.startswith("-"):
        return None
    code, out = _git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", f"{branch}@{{u}}")
    upstream = out.strip()
    if code != 0 or not upstream:
        return None
    code, out = _git(root, "rev-list", "--count", f"{branch}..{branch}@{{u}}")
    try:
        behind = int(out.strip()) if code == 0 else 0
    except ValueError:
        return None
    return (upstream, behind) if behind > 0 else None


def behind_line(root: Path, branch: str) -> str | None:
    """The one notice line when `branch` is behind its upstream, else None."""
    found = behind_upstream(root, branch)
    if found is None:
        return None
    upstream, n = found
    return f"behind: local {branch} is {n} commits behind {upstream}; update it to see recent merges"


def merged_by_subject(root: Path, plan: PlanInfo, branch: str) -> str | None:
    """Full sha of the newest first-parent merge on `branch` whose source branch is the plan (`names_plan`), else None."""
    if not branch or branch.startswith("-"):
        return None
    code, out = _git(root, "log", "--first-parent", "--merges", "--format=%H%x09%s", branch, "--")
    if code != 0:
        return None
    stem = Path(plan.path).stem
    for line in out.splitlines():
        sha, _, subject = line.partition("\t")
        if sha and names_plan(subject, stem):
            return sha
    return None


def _worktrees(root: Path) -> list[tuple[Path, str | None]]:
    """(resolved path, branch or None) per worktree, the one at `root` first. Not a repo: just `root`."""
    top = Path(root).resolve()
    code, out = _git(root, "worktree", "list", "--porcelain")
    found: list[tuple[Path, str | None]] = []
    if code == 0:
        path, branch = None, None
        for raw in out.splitlines() + [""]:
            word, _, rest = raw.partition(" ")
            if word == "worktree":
                path, branch = Path(rest).resolve(), None
            elif word == "branch" and path is not None:
                branch = rest[len("refs/heads/"):] if rest.startswith("refs/heads/") else rest
            elif not raw.strip() and path is not None:
                found.append((path, branch))
                path = None
    if not any(p == top for p, _ in found):
        found.insert(0, (top, current_branch(root)))
    return found


def locked_branches(root: Path) -> set[str]:
    """Branches whose worktree carries the porcelain `locked` line (bare, or `locked <reason>`)."""
    code, out = _git(root, "worktree", "list", "--porcelain")
    found: set[str] = set()
    if code != 0:
        return found
    branch, locked = None, False
    for raw in out.splitlines() + [""]:
        word, _, rest = raw.partition(" ")
        if word == "worktree":
            branch, locked = None, False
        elif word == "branch":
            branch = rest[len("refs/heads/"):] if rest.startswith("refs/heads/") else rest
        elif word == "locked":
            locked = True
        elif not raw.strip():
            if locked and branch:
                found.add(branch)
            branch, locked = None, False
    return found


# ---- plans and specs -------------------------------------------------------------------------------------------


def _glob(root: Path, pattern: str) -> list[Path]:
    pattern = pattern.strip()
    if not pattern or Path(pattern).is_absolute() or ".." in Path(pattern).parts:
        return []
    try:
        return sorted(Path(root).glob(pattern.rstrip("/")))
    except (OSError, ValueError, NotImplementedError):
        return []


def _rel(root: Path, path: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _is_rulings(rel: str) -> bool:
    """A review's rulings file, never a plan, whatever the folder above `reviews/`."""
    return fnmatch.fnmatch(f"/{rel}", "*/reviews/*-rulings.md")


def _excluded(rel: str, patterns) -> bool:
    return any(fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(Path(rel).name, pat) for pat in patterns)


def specs(root: Path, cfg: dict) -> list[str]:
    root = Path(root)
    found = {_rel(root, p) for pat in cfg["progress"]["specs"] for p in _glob(root, pat) if p.is_dir()}
    return sorted(found)


def _plan_info(root: Path, rel: str, spec_dirs: list[str]) -> PlanInfo:
    stem = Path(rel).stem
    name, summary, spec_dir, total = None, None, None, None
    try:
        text = (Path(root) / rel).read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        text = None
    if text is not None:
        total, fenced = 0, False
        for line in text.splitlines():
            if _FENCE.match(line):
                fenced = not fenced
                continue
            if fenced:
                continue
            if name is None and line.startswith("# "):
                title = re.sub(r"\s+Implementation Plan\s*$", "", line[2:].strip())
                name = title or None
            elif summary is None and line.startswith("**Goal:**"):
                summary = line[len("**Goal:**"):].strip() or None
            elif spec_dir is None and line.startswith("**Spec:**"):
                hit = _SPEC_LINE.search(line)
                spec_dir = f"{SPECS}/{hit.group(1)}" if hit and f"{SPECS}/{hit.group(1)}" in spec_dirs else None  # a design file is no spec folder
            elif line.startswith("### ") and TASK.match(line):
                total += 1
    if spec_dir is None:
        spec_dir = spec_fallback(stem, spec_dirs)
    return PlanInfo(rel, name or stem.replace("-", " "), summary, spec_dir, total)


def spec_fallback(stem: str, spec_dirs: list[str]) -> str | None:
    """The spec dir whose slug (name less `NNN-`) is a whole run of `-` words of the plan stem; the longest wins."""
    words = f"-{stem}-"
    hits = []
    for candidate in spec_dirs:
        slug = _NUM_PREFIX.sub("", Path(candidate).name)
        if slug and f"-{slug}-" in words:
            hits.append((len(slug), candidate))
    return max(hits, key=lambda hit: hit[0])[1] if hits else None


def plans(root: Path, cfg: dict) -> list[PlanInfo]:
    root = Path(root)
    conf = cfg["progress"]
    rels = {_rel(root, p) for pat in conf["plans"] for p in _glob(root, pat) if p.is_file()}
    rels = {r for r in rels if not _excluded(r, conf["plans_exclude"]) and not _is_rulings(r)}
    spec_dirs = specs(root, cfg)
    return [_plan_info(root, rel, spec_dirs) for rel in sorted(rels)]


# ---- STATE.md --------------------------------------------------------------------------------------------------


def _none(text: str | None) -> str | None:
    text = (text or "").strip()
    return None if not text or text.lower() == "none" else text


def _plan_key(value: str, worktree: Path, patterns) -> str:
    """The repo-relative plan path when the value names a file under the worktree or matches a plan glob, else the value."""
    value = value.strip()
    if os.path.isabs(value):
        try:
            return Path(value).resolve().relative_to(worktree).as_posix()
        except (ValueError, OSError):
            return value
    key = value[2:] if value.startswith("./") else value
    if "/" in key and any(fnmatch.fnmatch(key, pat) for pat in patterns):
        return key
    return key if key.endswith(".md") and "/" in key else value


def _parse_state(file: Path, worktree: Path, branch: str | None, patterns) -> PlanState | None:
    try:
        text = file.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return None
    lines = text.splitlines()
    first = next((ln for ln in lines if ln.strip()), "")
    if not first.startswith("# STATE ") or not first[len("# STATE "):].strip():
        return None
    fields: dict[str, str] = {}
    extra: list[str] = []
    key = None
    for line in lines[lines.index(first) + 1:]:
        hit = re.match(r"([A-Za-z]+):(?:\s+(.*))?$", line.rstrip())
        if hit:
            key = hit.group(1)
            fields.setdefault(key, (hit.group(2) or "").strip())
        elif key == "Blockers" and line.lstrip().startswith("- "):
            extra.append(line.lstrip()[2:].strip())
        else:
            key = None
    done = total = None
    last = None
    match = _DONE.match(fields.get("Done", ""))
    if match:
        done, total = int(match.group(1)), int(match.group(2))
        last = _none(match.group(3)[len("last"):] if (match.group(3) or "").startswith("last") else match.group(3))
        if last is not None and set(last.lower().split()) == {"none"}:
            last = None
    blockers = "; ".join(p for p in [_none(fields.get("Blockers")), *extra] if p) or None
    return PlanState(
        plan=_plan_key(first[len("# STATE "):], worktree, patterns), status=fields.get("Status", ""),
        done=done, total=total, last=last, next=_none(fields.get("Next")), blockers=blockers,
        updated=_none(fields.get("Updated")), file=file, worktree=worktree, branch=branch,
    )


def _when(state: PlanState) -> tuple[datetime.datetime, float]:
    parsed = datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)
    if state.updated:
        try:
            got = datetime.datetime.fromisoformat(state.updated.replace("Z", "+00:00"))
            parsed = got if got.tzinfo else got.replace(tzinfo=datetime.timezone.utc)
        except ValueError:
            pass
    try:
        mtime = state.file.stat().st_mtime
    except OSError:
        mtime = 0.0
    return parsed, mtime


def states(root: Path, cfg: dict) -> dict[str, PlanState]:
    """One PlanState per plan: the newest `Updated:` among every STATE.md in every worktree; `count` is the files found."""
    trees = _worktrees(root)
    patterns = cfg["progress"]["plans"]
    seen: dict[Path, PlanState | None] = {}
    for tree, _branch in trees:
        for pat in cfg["project"]["workspaces"]:
            for workspace in _glob(tree, pat):
                try:
                    file = (workspace / "STATE.md").resolve()
                except OSError:
                    continue
                if file in seen or not file.is_file():
                    continue
                owner, owner_branch = max(
                    ((t, b) for t, b in trees if t == file.parent or t in file.parents),
                    key=lambda tb: len(tb[0].parts), default=(tree, _branch),
                )
                seen[file] = _parse_state(file, owner, owner_branch, patterns)
    groups: dict[str, list[PlanState]] = {}
    for state in seen.values():
        if state is not None:
            groups.setdefault(state.plan, []).append(state)
    out: dict[str, PlanState] = {}
    for plan, group in groups.items():
        best = max(group, key=_when)
        best.count = len(group)
        out[plan] = best
    return dict(sorted(out.items()))
