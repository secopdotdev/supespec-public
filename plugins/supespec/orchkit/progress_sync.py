"""`orchkit progress sync`: the shared pages of the branch of record in every worktree and on the default branch.

Shared pages: the index page, the page for people, the finished-plans page and the plan files.

  sync [--push]             one commit of pages alone per live worktree that differs; with `--push`, then the default
                            branch of origin. Without it nothing is pushed
  sync --check <rev>        the merge check: a build branch changes only its own plan file among the shared pages
  sync --merge <rev>        the merge check, `git merge`, and each page copy settled on its newest version

A sync commit holds only page paths, each with the bytes the branch of record has, so it can be told apart from work
(`base_tip`). Nothing uncommitted is written over, nothing is rewritten and nothing is force-pushed. `sync` runs no
hook of the repo and sets nothing aside: what it is unsure of it leaves, with the reason.

The other worktrees are live. `_advance` is the only writer there: under git's `index.lock`, pages first, then the
index, then the branch, so a run stopped or killed anywhere leaves no older page than the branch had.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from orchkit import BROKEN, OK, REPORT, USAGE, layout, parallel, progress_claims, progress_index as pi, progress_read as pr
from orchkit import progress_sources, progress_write as pw, statefile, statemd

OLD_OVERVIEW = "docs/overview.md"  # its removal travels like any other change of a page
HANDOFFS = f"{layout.place(layout.load(), 'handoff')}/"
SUBJECT = "progress: sync pages from "
_COPY = re.compile(re.escape(SUBJECT) + r"([0-9a-f]{40,64})")
_GONE = ""  # the blob of a page a version does not have
_IN_PROGRESS = ("MERGE_HEAD", "rebase-merge", "rebase-apply", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG")
_NO_HOOKS = ("-c", "core.hooksPath=/dev/null")  # not for `push`: a local origin would inherit it
_LOCK_MARK = "orchkit progress sync"
_HOOKED = "the repo has a pre-push hook and sync runs none; push it yourself"


def _git(cwd, *args, timeout: float = pw.WRITE_TIMEOUT_S) -> tuple[int | None, str, str]:
    return pw._run(Path(cwd), "-c", "core.fsmonitor=false", *args, timeout=timeout)


def _out(cwd, *args) -> str:
    code, out, _ = _git(cwd, *args)
    return out.strip() if code == 0 else ""


def _ancestor(cwd, commit: str, tip: str) -> bool:
    return _git(cwd, "merge-base", "--is-ancestor", commit, tip)[0] == 0


def _blob(cwd, rev: str, rel: str) -> str:
    return _out(cwd, "rev-parse", "--verify", "-q", f"{rev}:{rel}")


def _changed(cwd, old: str, new: str) -> list[str]:
    return [p for p in pw._must(Path(cwd), "diff-tree", "-r", "--no-renames", "--name-only", "-z", old, new).split("\0") if p]


# ---------------------------------------------------------------- sync commits, as other verbs see them

def _is_copy(root, commit: str, record: str) -> bool:
    """A commit this module made: one parent, and each path it changes as the record had it at the commit it names."""
    code, out, _ = _git(root, "log", "-1", "--format=%P%n%s", commit, "--")
    parents, _, subject = out.strip().partition("\n")
    named = _COPY.fullmatch(subject)
    if code != 0 or named is None or len(parents.split()) != 1:
        return False
    origin = f"refs/remotes/origin/{record.removeprefix('refs/heads/')}"  # the local record may be behind it
    if not _ancestor(root, named[1], record) and not _ancestor(root, named[1], origin):
        return False
    return all(_blob(root, commit, p) == _blob(root, named[1], p) for p in _changed(root, parents, commit))


def base_tip(root, rev: str, record: str) -> str:
    """`rev` without the sync commits at its end: the commit that holds the branch's own work."""
    tip = _out(root, "rev-parse", "--verify", "-q", f"{rev}^{{commit}}")
    while tip and _is_copy(root, tip, record):
        tip = _out(root, "rev-parse", f"{tip}^")
    return tip


def only_copies(root, branch: str, record: str) -> bool:
    """`branch` holds nothing beyond `record` but sync commits."""
    tip = base_tip(root, branch, record)
    return bool(tip) and _ancestor(root, tip, record)


def copied(root, commits: list[str], record: str) -> list[str]:
    """`commits` without the sync commits."""
    return [c for c in commits if not _is_copy(root, c, record)]


# ---------------------------------------------------------------- the record

class _Record:
    """The branch of record: its tip and every version each shared page has had there. The tip is the local branch or
    origin's, whichever holds the other; when neither does, `diverged` is set and nothing may be copied from it."""

    def __init__(self, ctx: dict, root: Path):
        cfg = ctx["cfg"]
        self.ctx, self.root, self.cfg = ctx, root, cfg["progress"]
        self.branch = cfg["project"]["integration_branch"]
        refs = [f"refs/heads/{self.branch}", f"refs/remotes/origin/{self.branch}"]
        self.refs = [r for r in refs if _out(root, "rev-parse", "--verify", "-q", f"{r}^{{commit}}")]
        if not self.refs or self.branch.startswith("-"):
            raise pw.Refused(f"branch of record {self.branch} does not resolve (set [project] integration_branch)", BROKEN)
        tips = [_out(root, "rev-parse", f"{ref}^{{commit}}") for ref in self.refs]
        newest = next((t for t in tips if all(_ancestor(root, other, t) for other in tips)), None)
        self.diverged = newest is None
        self.tip = newest or tips[0]
        self.ref = self.refs[tips.index(self.tip)]
        self.fixed = {self.cfg["page"], self.cfg["overview"], self.cfg["done_page"], OLD_OVERVIEW}
        self.plan_dir = self.cfg["plan_dir"].rstrip("/") + "/"
        page = self.text(self.tip, self.cfg["page"])
        self.split = page is not None and pi.layout(page) == "split"
        self.ids = {r.path: r.id for r in pi.read_index(page)} if self.split else {}
        self.linked = set(self.ids)
        self.history = self._versions("-m", *self.refs)

    def _versions(self, *revs: str) -> dict[str, list[str]]:
        """{page: the blobs the commits of `revs` gave it, newest first}."""
        log = pw._must(self.root, "log", "--topo-order", "--format=", "--raw", "--no-renames", "--no-abbrev", "-z",
                       *revs, "--", *sorted(self.fixed | self.linked), self.cfg["plan_dir"])
        found: dict[str, list[str]] = {}
        parts = iter(log.split("\0"))
        for meta in parts:
            if meta.startswith(":"):
                blob = meta.split()[3]
                found.setdefault(next(parts), []).append(_GONE if not blob.strip("0") else blob)
        return found

    def since(self, base: str) -> dict[str, list[str]]:
        """The versions of each page in commits of the record that come from `base`, and so after it."""
        return self._versions("-m", "--ancestry-path", f"^{base}", *self.refs)

    def shared(self, rel: str) -> bool:
        return rel in self.fixed or rel in self.linked or (rel.startswith(self.plan_dir) and rel.endswith(".md"))

    def text(self, rev: str, rel: str) -> str | None:
        code, out, _ = _git(self.root, "show", f"{rev}:{rel}")
        return out if code == 0 else None

    def had(self, rel: str, blob: str) -> bool:
        """`blob` is a version of the page on the record; no page at all counts only where the record removed it."""
        return blob in self.history.get(rel, ())

    def newer(self, rel: str, one: str, other: str) -> str:
        """Of two versions of the record, the current one, else the one that was current last."""
        now = _blob(self.root, self.tip, rel)
        if now in (one, other):
            return now
        return min(one, other, key=self.history[rel].index)


class _Own:
    """The plans a build branch owns: claimed or reported ready by it, or named by the branch."""

    def __init__(self, record: _Record, rev: str, names: list[str], plans=()):
        ctx = record.ctx
        self.record, self.ids, self.names = record, set(plans), [n for n in names if n != record.branch]
        for ident, claim in progress_claims.Claims(ctx).all().items():
            if claim["branch"] in self.names:
                self.ids.add(ident.partition(".")[0])
        for path in sorted((Path(ctx["state_dir"]) / "ready").glob("*.json")):
            try:
                data = statefile.load(path)
            except (statefile.StateCorrupt, OSError, ValueError):
                continue
            if data.get("branch") in self.names or data.get("sha") == rev:
                self.ids.add(path.stem)

    def __call__(self, rev: str, rel: str) -> bool:
        if not rel.startswith(self.record.plan_dir) and rel not in self.record.linked:
            return False
        ident = self.record.ids.get(rel)  # the row's ID; a finished or a new plan names itself in its header
        if ident is None:
            text = self.record.text(rev, rel) or self.record.text(self.record.tip, rel) or ""
            ident = pi._front_matter(text).get("item", "").strip().partition(".")[0]
        slugs = progress_sources.plan_slugs(Path(rel).stem)
        for name in self.names:
            if ident and re.search(rf"(?<![A-Za-z0-9]){re.escape(ident)}(?![A-Za-z0-9])", name, re.I):
                return True
            if progress_sources.branch_slug(name) in slugs:
                return True
        return bool(ident) and ident in self.ids


def _names(root: Path, rev: str) -> list[str]:
    """The local branches `rev` stands for: the name itself, or the branches at it (sync commits aside)."""
    if _out(root, "rev-parse", "--verify", "-q", f"refs/heads/{rev}"):
        return [rev]
    return _out(root, "for-each-ref", "--format=%(refname:short)", "--points-at", rev, "refs/heads").split()


# ---------------------------------------------------------------- the merge check

def check(ctx: dict, root: Path, rev: str, plans=()) -> list[str]:
    """Why `rev` may not be merged, one line per shared page it changed itself. Empty: fine."""
    record = _Record(ctx, root)
    tip = _out(root, "rev-parse", "--verify", "-q", f"{rev}^{{commit}}")
    if not tip:
        raise pw.Refused(f"no commit {rev}", BROKEN)
    if not record.split or any(_ancestor(root, tip, ref) for ref in record.refs):
        return []
    base = _out(root, "merge-base", record.tip, tip)
    if not base:
        raise pw.Refused(f"{rev} shares no history with {record.branch}", BROKEN)
    own = _Own(record, tip, _names(root, rev), plans)
    newer, source = record.since(base), record.ref.removeprefix("refs/heads/").removeprefix("refs/remotes/")
    current = record.refs if record.diverged else [record.tip]  # never a stale ref: its pages are the old ones

    def copy(rel: str) -> bool:  # an older version than the branch was cut from would take the record back
        blob = _blob(root, tip, rel)
        return blob in newer.get(rel, ()) or any(blob == _blob(root, at, rel) for at in current)

    return [f"{rel}: changed on {rev}, or put back to an older version; a build branch changes only its own plan file "
            f"(put the page back with `git checkout {source} -- {rel}`)"
            for rel in _changed(root, base, tip)
            if record.shared(rel) and not own(tip, rel) and not copy(rel)]


def _put(tree: Path, source: str, rels: list[str]) -> None:
    """Index and files of `rels` as `source` has them, one it lacks removed. No checkout hook runs."""
    pw._must(tree, "reset", "-q", source, "--", *rels)
    present = [r for r in rels if _blob(tree, source, r)]
    if present:
        pw._must(tree, "checkout-index", "-q", "-f", "--", *present)
    for rel in set(rels) - set(present):
        (tree / rel).unlink(missing_ok=True)


def merge(ctx: dict, tree: Path, rev: str) -> None:
    """`git merge <rev>` in `tree`, behind the merge check. A page both sides copied from the record takes its newest
    version, so a stale copy neither conflicts nor brings an old line back."""
    record = _Record(ctx, tree)
    if record.split and record.diverged:
        raise pw.Refused(f"not merged: {record.branch} and origin/{record.branch} diverged, so no page version is the "
                         "newest; bring them together first")
    if problems := check(ctx, tree, rev):
        raise pw.Refused("not merged:\n" + "\n".join(problems))
    head = _out(tree, "rev-parse", "HEAD")
    other = _out(tree, "rev-parse", "--verify", "-q", f"{rev}^{{commit}}")
    if record.split and other:  # a page settled below is written over: none may hold uncommitted work
        if dirty := [r for r in _changed(tree, head, other) if record.shared(r) and _uncommitted(tree, r)]:
            raise pw.Refused(f"not merged: uncommitted changes in {', '.join(dirty)}")
    code, out, err = _git(tree, "merge", "--no-commit", "--no-edit", rev)
    if not _out(tree, "rev-parse", "--verify", "-q", "MERGE_HEAD"):
        if code != 0:
            raise pw.Refused(f"git merge {rev} failed: {(err or out).strip()}")
        return  # up to date, or a fast-forward
    try:
        theirs = any(_ancestor(tree, other, ref) for ref in record.refs)
        build = head if theirs else other  # the side whose plan file is its own work
        branch = progress_claims._branch(tree)
        own = _Own(record, build, [branch] if theirs else _names(tree, rev))
        if record.split:
            for rel in _changed(tree, head, other):
                one, two = _blob(tree, head, rel), _blob(tree, other, rel)
                if record.shared(rel) and not own(build, rel) and record.had(rel, one) and record.had(rel, two):
                    _put(tree, head if record.newer(rel, one, two) == one else other, [rel])
        if left := _out(tree, "diff", "--name-only", "--diff-filter=U"):
            raise pw.Refused(f"git merge {rev} conflicts in: {', '.join(left.split())}")
        pw._must(tree, "commit", "--no-edit", "--quiet")
    except BaseException:
        _git(tree, "merge", "--abort")
        raise


# ---------------------------------------------------------------- one worktree

def _stale(record: _Record, rev: str, own) -> tuple[list[str], list[str]]:
    """(pages of `rev` to bring to the record's version, pages left because `rev` changed them itself)."""
    listed = pw._must(record.root, "ls-tree", "-r", "-z", "--name-only", record.tip, "--", record.cfg["plan_dir"])
    wanted = {p for p in listed.split("\0") if p} | set(record.fixed) | record.linked | set(record.history)
    base = _out(record.root, "merge-base", record.tip, rev)
    stale, changed = [], []
    for rel in sorted(p for p in wanted if record.shared(p)):
        have, want = _blob(record.root, rev, rel), _blob(record.root, record.tip, rel)
        if have == want or own(rev, rel):
            continue
        if have:
            ours = not record.had(rel, have)
        else:  # no page here: the branch removed it only if it had one when it was cut
            ours = bool(base and _blob(record.root, base, rel))
        (changed if ours else stale).append(rel)
    return stale, changed


def _uncommitted(tree: Path, rel: str) -> bool:
    if pw._must(tree, *pw._SAFE, "status", "--porcelain", "-z", "--untracked-files=all", "--ignored", "--", rel):
        return True
    path, held = tree / rel, _blob(tree, "HEAD", rel)
    if path.is_symlink() or not path.resolve().is_relative_to(tree.resolve()):
        return True
    if not path.is_file():
        return bool(held)
    return _out(tree, "hash-object", f"--path={rel}", "--", rel) != held  # also a change git status is told to hide


def _bytes(tree: Path, *args: str) -> bytes:
    done = subprocess.run(["git", *args], cwd=str(tree), env=progress_sources.git_env(), stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=pw.WRITE_TIMEOUT_S, check=False)
    if done.returncode != 0:
        raise pw.Refused(f"git {args[0]} failed: {done.stderr.decode('utf-8', 'replace').strip()}")
    return done.stdout


def _read(path: Path) -> bytes | None:
    return path.read_bytes() if path.is_file() else None


def _write_page(path: Path, before: bytes | None, after: bytes | None) -> bool:
    """Put `after` in place of `before`, None for no file. False, and nothing written, when the file is not `before`."""
    if _read(path) != before:
        return False
    if after is None:
        path.unlink(missing_ok=True)
    elif before is None:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("xb") as new:  # never over a file made meanwhile
                new.write(after)
        except FileExistsError:
            return False
    else:
        statemd._replace_file(path, after)
    return True


def _advance(tree: Path, branch: str, head: str, new: str) -> list[str]:
    """Move `branch`, checked out in `tree`, from `head` to `new`, which differs from it in pages alone.

    git's `index.lock` keeps every git command of a session out meanwhile. The order is pages, index, branch: stopped
    or killed anywhere, the tree holds no older page than its branch, so no later commit can take the record back.
    Returns the pages that changed under the write and so were left as they are.
    """
    rels = _changed(tree, head, new)
    index = tree / pw._must(tree, "rev-parse", "--git-path", "index").strip()
    lock = index.with_name(index.name + ".lock")
    try:
        held = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    except FileExistsError:
        with lock.open("rb") as left:
            ours = left.read(len(_LOCK_MARK)) == _LOCK_MARK.encode()
        why = ("a progress sync made it: remove it if none runs" if ours else
               "a git command runs there, or one was killed")
        raise pw.Refused(f"left, {lock} exists ({why})") from None
    spare = index.with_name(f"index.orchkit-{os.getpid()}")
    missed: list[str] = []
    try:
        with os.fdopen(held, "w", encoding="ascii") as mark:
            mark.write(f"{_LOCK_MARK}, pid {os.getpid()}\n")
        ref = f"refs/heads/{branch}"
        at = _out(tree, "symbolic-ref", "-q", "HEAD"), _out(tree, "rev-parse", "HEAD")
        if at != (ref, head) or _busy_with(tree):
            raise pw.Refused(f"left, {branch} moved or a merge started meanwhile; run `orchkit progress sync` again")
        if not index.is_file():
            raise pw.Refused("left, the worktree has no index, so it is not checked out")
        before = {rel: _read(tree / rel) for rel in rels}  # read first: a change after the check below is then seen
        if dirty := [r for r in rels if _uncommitted(tree, r)]:
            raise pw.Refused(f"left with uncommitted changes: {', '.join(dirty)}")
        writes, entries = [], []
        for rel in rels:
            entry = pw._must(tree, "ls-tree", new, "--", rel).strip()  # a failed read is no removal
            if entry and not entry.startswith("100"):
                raise pw.Refused(f"left, {rel} is not a plain file on the record")
            entries.append(entry or f"0 {'0' * len(new)}\t{rel}")
            writes.append((rel, _bytes(tree, "cat-file", "--filters", f"{new}:{rel}") if entry else None))
        shutil.copy2(index, spare)  # with its time, by which git tells a file changed within that second
        done = subprocess.run(["git", *_NO_HOOKS, "update-index", "--index-info"], cwd=str(tree), check=False,
                              env={**progress_sources.git_env(), "GIT_INDEX_FILE": str(spare)}, capture_output=True,
                              input="".join(line + "\n" for line in entries), text=True, timeout=pw.WRITE_TIMEOUT_S)
        if done.returncode != 0:
            raise pw.Refused(f"git update-index failed: {done.stderr.strip()}")
        for rel, after in writes:
            if not _write_page(tree / rel, before[rel], after):
                missed.append(rel)
        os.replace(spare, index)
        code, _, err = _git(tree, *_NO_HOOKS, "update-ref", "-m", "progress sync", ref, new, head)
        if code != 0:
            raise pw.Refused(f"left, {branch} did not move; the record's pages are in the tree, not committed: "
                             f"{err.strip()}")
    finally:
        for made in (spare, spare.with_name(spare.name + ".lock"), lock):
            made.unlink(missing_ok=True)
    return missed


def _busy_with(tree: Path) -> bool:
    return any((tree / _out(tree, "rev-parse", "--git-path", name)).exists() for name in _IN_PROGRESS)


def _worktrees(root: Path) -> list[dict]:
    found: list[dict] = []
    for line in pw._must(root, "worktree", "list", "--porcelain").splitlines():
        key, _, value = line.partition(" ")
        if key == "worktree":
            found.append({"path": Path(value)})
        elif key and found:
            found[-1][key] = value
    return found


def _sync_tree(record: _Record, entry: dict, default: str | None) -> tuple[str, bool] | None:
    """(line, something was left), or None when the tree needs nothing and says nothing. `default` is origin's default
    branch, None without an origin, "" when origin has one that is not known."""
    tree = entry["path"]
    branch = entry.get("branch", "").removeprefix("refs/heads/")
    if "bare" in entry or "prunable" in entry or not tree.is_dir():
        return None
    if branch and branch in (record.branch, default):  # these two are brought up, never committed on
        return None
    head = _out(tree, "rev-parse", "HEAD")
    if not head:
        return None
    own = _Own(record, head, [branch] if branch else [])
    stale, changed = _stale(record, head, own)
    if not stale and not changed:
        return None
    if _busy_with(tree):
        return f"{tree}: left, a merge or rebase is under way", True
    if not branch:
        return f"{tree}: left, detached HEAD", True
    if "locked" in entry:
        return f"{tree}: left, the worktree is locked", True
    upstream = f"refs/remotes/origin/{branch}"
    if _out(tree, "rev-parse", "--verify", "-q", upstream) and not _ancestor(tree, upstream, head):
        return f"{tree}: left, {branch} is behind origin/{branch}; bring it up to date and run `orchkit progress sync`", True
    if default == "" and _out(tree, "rev-parse", "--verify", "-q", upstream):
        return f"{tree}: left, origin's default branch is not known and {branch} may be it", True
    said, left = [], bool(changed)
    if dirty := [r for r in stale if _uncommitted(tree, r)]:  # a session works on a page here: write none of them
        said.append(f"left with uncommitted changes: {', '.join(dirty)}")
        left = True
    elif stale:
        missed = _advance(tree, branch, head, _commit_on(record, head, stale))
        said.append(f"{len(stale)} page(s) committed on {branch}")
        if missed:
            said.append(f"changed while they were written, so left as they are: {', '.join(missed)}")
            left = True
    if changed:
        said.append(f"left, {branch} changed them itself: {', '.join(changed)}")
    return f"{tree}: {'; '.join(said)}", left


# ---------------------------------------------------------------- the record's checkout

def _bring_record(ctx: dict, root: Path, branch: str) -> str | None:
    """Fetch the branch of record and fast-forward it; why it was left behind, or None. A diverged one stays."""
    pw._remove_temp(root, Path(ctx["state_dir"]) / "index-wt")
    if _git(root, "remote", "get-url", "origin")[0] == 0:
        _git(root, *_NO_HOOKS, "fetch", "--quiet", "origin", branch, timeout=pw.FETCH_TIMEOUT_S)  # offline is fine
    local, remote = pw._sha(root, f"refs/heads/{branch}"), pw._sha(root, f"refs/remotes/origin/{branch}")
    if remote is None or remote == local or branch.startswith("-"):
        return None
    if local and (_ancestor(root, remote, local) or not _ancestor(root, local, remote)):
        return None
    checkout = next((e["path"] for e in _worktrees(root) if e.get("branch") == f"refs/heads/{branch}"), None)
    if checkout is None:
        code, out, err = _git(root, *_NO_HOOKS, "update-ref", f"refs/heads/{branch}", remote,
                              local or "0" * len(remote))
    elif not checkout.is_dir() or _busy_with(checkout):
        code, out, err = None, "", f"{checkout} is gone, or a merge or rebase is under way there"
    else:  # git refuses to write over uncommitted or ignored files
        code, out, err = _git(checkout, *_NO_HOOKS, "merge", "--ff-only", "--no-autostash", "--no-overwrite-ignore",
                              "--quiet", remote)
    if code == 0:
        return None
    return f"{branch}: not brought up to origin/{branch}: {' '.join((err or out).split())[:600]}"


# ---------------------------------------------------------------- the default branch of origin

def _origin_default(root: Path) -> tuple[str | None, bool]:
    """(origin's default branch, origin answered); (None, False) without an origin, "" for an unknown branch."""
    if _git(root, "remote", "get-url", "origin")[0] != 0:
        return None, False
    code, out, _ = _git(root, "ls-remote", "--symref", "origin", "HEAD", timeout=pw.FETCH_TIMEOUT_S)
    found = re.search(r"^ref: refs/heads/(\S+)\tHEAD$", out, re.M)
    if code == 0 and found:
        return found[1], True
    return _out(root, "symbolic-ref", "-q", "refs/remotes/origin/HEAD").removeprefix("refs/remotes/origin/"), False


def _pre_push(root: Path) -> bool:
    hook = root / _out(root, "rev-parse", "--git-path", "hooks/pre-push")
    return hook.is_file() and os.access(hook, os.X_OK)


def _push(root: Path, sha: str, branch: str) -> str | None:
    """Why the push was refused, or None. Never forced."""
    code, out, err = _git(root, "push", "--quiet", "origin", f"{sha}:refs/heads/{branch}")
    if code == 0:
        return None
    return " | ".join(line.strip() for line in (err or out).splitlines() if line.strip())[:600]


def _commit_on(record: _Record, parent: str, rels: list[str]) -> str:
    """A commit on `parent` with `rels` as the record has them, made without touching any worktree."""
    index = Path(record.ctx["state_dir"]) / f"sync-index-{os.getpid()}"  # a killed run's lock file stops no later one
    env = {**progress_sources.git_env(), "GIT_INDEX_FILE": str(index)}

    def run(*args: str, feed: str | None = None) -> str:
        done = subprocess.run(["git", *_NO_HOOKS, *args], cwd=str(record.root), env=env, input=feed,
                              capture_output=True, text=True, timeout=pw.WRITE_TIMEOUT_S, check=False)
        if done.returncode != 0:
            raise pw.Refused(f"git {args[0]} failed: {done.stderr.strip()}")
        return done.stdout.strip()

    try:
        run("read-tree", parent)
        lines = []
        for rel in rels:
            entry = pw._must(record.root, "ls-tree", record.tip, "--", rel).strip()  # a failed read is no removal
            lines.append(entry if entry else f"0 {'0' * len(record.tip)}\t{rel}")
        run("update-index", "--index-info", feed="".join(line + "\n" for line in lines))
        return run("commit-tree", run("write-tree"), "-p", parent, "-m", SUBJECT + record.tip)
    finally:
        index.unlink(missing_ok=True)
        index.with_name(index.name + ".lock").unlink(missing_ok=True)


def _only_documents(record: _Record, old: str, new: str) -> bool:
    for line in pw._must(record.root, "rev-list", "--parents", f"{old}..{new}").splitlines():
        commit, *parents = line.split()
        if len(parents) != 1 or not all(record.shared(p) or p.startswith(HANDOFFS)
                                        for p in _changed(record.root, parents[0], commit)):
            return False
    return True


def _nobody(_rev: str, _rel: str) -> bool:
    return False


def _sync_origin(record: _Record, default: str | None, reached: bool, push: bool) -> tuple[str, bool] | None:
    root = record.root
    if default is None:
        return None
    if not reached:
        return "default branch of origin: not reached, so not synced", True
    _git(root, *_NO_HOOKS, "fetch", "--quiet", "origin", default, timeout=pw.FETCH_TIMEOUT_S)
    there = _out(root, "rev-parse", "--verify", "-q", f"refs/remotes/origin/{default}")
    if not there:
        return f"origin/{default}: not fetched, so not synced", True
    if default == record.branch:
        if there == record.tip:
            return None
        if not _ancestor(root, there, record.tip):
            return f"origin/{default}: not pushed, it and {record.branch} diverged", True
        if not push:
            return f"origin/{default}: not pushed without --push (`orchkit progress sync --push`)", False
        if not _only_documents(record, there, record.tip):
            return (f"origin/{default}: not pushed, {record.branch} holds commits that are more than pages; push it "
                    "yourself"), True
        if _pre_push(root):
            return f"origin/{default}: not pushed, {_HOOKED}: `git push origin {record.branch}`", True
        if why := _push(root, record.tip, default):
            return f"origin/{default}: push refused: {why}", True
        return f"origin/{default}: pushed", False
    stale, changed = _stale(record, there, _nobody)
    said, left, sha = [], bool(changed), None
    if changed:
        said.append(f"left, it holds other versions than {record.branch} ever had: {', '.join(changed)}")
    if stale and not push:
        said.append(f"{len(stale)} page(s) not pushed without --push (`orchkit progress sync --push`)")
    elif stale and _pre_push(root):
        said.append(f"{len(stale)} page(s) not pushed, {_HOOKED}")
        left = True
    elif stale:
        sha = _commit_on(record, there, stale)
        if why := _push(root, sha, default):
            said.append(f"push refused: {why}")
            left, sha = True, None
        else:
            said.append(f"{len(stale)} page(s) pushed")
    if sha or not stale:
        for line in _follow(record, default, there, sha):
            said.append(line)
            left = True
    return (f"origin/{default}: {'; '.join(said)}", left) if said else None


def _follow(record: _Record, default: str, there: str, sha: str | None) -> list[str]:
    """Move each checkout of the default branch that was level with origin to the pushed commit; why one stayed."""
    said = []
    for entry in _worktrees(record.root):
        tree = entry["path"]
        if entry.get("branch") != f"refs/heads/{default}" or "prunable" in entry or not tree.is_dir():
            continue
        head = _out(tree, "rev-parse", "HEAD")
        if sha and head == there and "locked" not in entry and not _busy_with(tree):
            try:
                if missed := _advance(tree, default, head, sha):
                    said.append(f"{tree}: changed while they were written, so left as they are: {', '.join(missed)}")
            except (pw.Refused, OSError, subprocess.SubprocessError) as exc:
                said.append(f"{tree}: {getattr(exc, 'message', exc)}; it is behind origin/{default}")
        elif _stale(record, head, _nobody)[0]:
            said.append(f"{tree}: left, bring {default} up to date with origin/{default} yourself")
    return said


# ---------------------------------------------------------------- the command

def _sync_all(record: _Record, found: list, push: bool) -> None:
    default, reached = _origin_default(record.root)
    for entry in _worktrees(record.root):
        try:
            line = _sync_tree(record, entry, default)
        except (pw.Refused, OSError, subprocess.SubprocessError) as exc:
            line = f"{entry['path']}: {getattr(exc, 'message', exc)}", True
        found.append(line)
    try:
        found.append(_sync_origin(record, default, reached, push))
    except (pw.Refused, OSError, subprocess.SubprocessError) as exc:
        found.append((f"default branch of origin: failed: {getattr(exc, 'message', exc)}", True))


def sync(ctx: dict, root: Path, owner: str | None = None, fetch: bool = True, push: bool = False) -> int:
    """REPORT when something was left or refused, each with its line. Without `fetch` the record is as the caller's
    commit just left it. Only `push` pushes."""
    state = Path(ctx["state_dir"])
    pw.make_state(state)
    branch = ctx["cfg"]["project"]["integration_branch"]
    found, left = [], False
    with pw._stoppable(), pw._merge_lock(state, owner), parallel._guard(state / "index-wt.guard"):
        if fetch:
            try:
                why = _bring_record(ctx, root, branch)
            except (pw.Refused, OSError) as exc:
                why = f"{branch}: {getattr(exc, 'message', exc)}"
            found.append((why, True) if why else None)
        record = _Record(ctx, root)
        if not record.split:
            print(f"progress: sync: {record.cfg['page']} on {branch} is not the split layout; nothing synced")
            return OK
        if record.diverged:
            found.append((f"{branch}: left, it and origin/{branch} diverged; nothing copied or pushed. Bring them "
                          f"together (`git pull --rebase origin {branch}`, then `git push origin {branch}`) and run "
                          "`orchkit progress sync`", True))
        else:
            _sync_all(record, found, push)
    for line, was_left in filter(None, found):
        print(f"progress: sync: {line}")
        left = left or was_left
    return REPORT if left else OK


def after(ctx: dict, root: Path, argv: list[str]) -> None:
    """Sync behind a verb that changed the record. Its change stands whatever happens here."""
    owner = argv[argv.index("--owner") + 1] if "--owner" in argv[:-1] else None
    try:
        sync(ctx, root, owner, fetch=False, push="--push" in argv)
    except pw.Stopped:
        print("progress: sync was stopped; the change stands. Run `orchkit progress sync`", file=sys.stderr)
    except Exception as exc:  # the change is committed: a sync failure is reported, never raised
        print(f"progress: sync failed: {getattr(exc, 'message', exc)}; the change stands. Run `orchkit progress sync`",
              file=sys.stderr)


def sync_cmd(argv: list[str], ctx: dict, root: Path) -> int:
    """`sync [--owner O] [--push]`, `sync --check <rev> [--plan ID]...`, `sync --merge <rev>`."""
    push = "--push" in argv
    opts, plans, rest = {}, [], [arg for arg in argv if arg != "--push"]
    while rest:
        arg = rest.pop(0)
        if arg not in ("--owner", "--check", "--merge", "--plan") or not rest or rest[0].startswith("-"):
            print("orchkit: progress: sync: takes [--owner O] [--push], --check <rev> [--plan ID] or --merge <rev>",
                  file=sys.stderr)
            return USAGE
        value = rest.pop(0)
        plans.append(value) if arg == "--plan" else opts.update({arg: value})

    def guarded() -> int:
        try:
            if "--check" in opts:
                problems = check(ctx, root, opts["--check"], plans)
                for line in problems:
                    print(f"progress: merge check: {line}")
                return REPORT if problems else OK
            if "--merge" in opts:
                merge(ctx, root, opts["--merge"])
                print(f"progress: merged {opts['--merge']}")
                return OK
            return sync(ctx, root, opts.get("--owner"), push=push)
        except pw.Refused as exc:
            raise pr._Stop(exc.code, f"progress: {exc.message}") from exc

    return pr._run("sync", guarded)
