"""One commit of progress pages on the integration branch, under the project's merge lock, from any worktree.

`mutate` always runs in a temporary worktree at the branch's tip. When the branch is checked out somewhere, the
changed files are then copied into that checkout and committed there, so a refused or failing run leaves the
checkout's own files alone. No worktree is switched to another branch. A stopped run undoes what it had not committed.
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import secrets
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from orchkit import REPORT, parallel, paths, progress_sources, statemd

WAIT_S = 120.0
FETCH_TIMEOUT_S = 30
WRITE_TIMEOUT_S = 300  # commit and push run the repo's hooks
STOP_WAIT_S = 10  # what a stopped git gets to remove its lock files before SIGKILL
STOP_SIGNALS = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)
# No read takes git's index lock, so no read rewrites the index and runs a hook on the way.
_SAFE = ("--no-optional-locks", "-c", "core.fsmonitor=false")


class Refused(Exception):
    def __init__(self, message: str, code: int = REPORT):
        super().__init__(message)
        self.code, self.message = code, message


class Stopped(BaseException):
    def __init__(self, signum: int):
        super().__init__(signum)
        self.signum = signum


def _ignore_stops() -> None:
    """For a cleanup: a second signal must not cut it short. `_stoppable` puts the handlers back."""
    if threading.current_thread() is threading.main_thread():
        for number in STOP_SIGNALS:
            signal.signal(number, signal.SIG_IGN)


@contextlib.contextmanager
def _stoppable():
    """SIGTERM, SIGHUP and SIGINT raise `Stopped` once, so every cleanup on the way out runs."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def stop(signum, _frame):
        _ignore_stops()
        raise Stopped(signum)

    before = {number: signal.getsignal(number) for number in STOP_SIGNALS}
    try:
        for number, handler in before.items():
            if handler != signal.SIG_IGN:  # `nohup` and background jobs keep what they set
                signal.signal(number, stop)
        yield
    finally:
        for number, handler in before.items():
            signal.signal(number, signal.SIG_DFL if handler is None else handler)


def _stop_git(running: subprocess.Popen) -> None:
    running.terminate()  # git removes its lock files on SIGTERM, not on SIGKILL
    try:
        running.wait(STOP_WAIT_S)  # not `communicate`: a hook git started may hold the pipes open
    except subprocess.TimeoutExpired:
        running.kill()


def _run(cwd: Path, *args: str, timeout: float = WRITE_TIMEOUT_S) -> tuple[int | None, str, str]:
    """(exit code, stdout, stderr); the code is None when git cannot run or times out."""
    try:
        running = subprocess.Popen(["git", "--literal-pathspecs", *args], cwd=str(cwd), stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=progress_sources.git_env())
    except (OSError, ValueError) as exc:
        return None, "", str(exc)
    with running:
        try:
            out, err = running.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            _stop_git(running)
            return None, "", str(exc)
        except BaseException:
            _stop_git(running)
            raise
    return running.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def _must(cwd: Path, *args: str) -> str:
    code, out, err = _run(cwd, *args)
    if code != 0:
        raise Refused(f"git {' '.join(a for a in args if a not in _SAFE)} failed: {(err or out).strip()}")
    return out


def _sha(cwd: Path, ref: str) -> str | None:
    code, out, _ = _run(cwd, *_SAFE, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}")
    return out.strip() if code == 0 else None


# ---------------------------------------------------------------- files and the state folder

def make_state(state: Path) -> None:
    """The state folder. One made here ignores itself, so a progress verb never leaves the tree looking changed."""
    if not state.is_dir():
        state.mkdir(parents=True, exist_ok=True)
        (state / ".gitignore").write_text("*\n", encoding="utf-8")


def save(tree: Path, path: Path, text: str) -> None:
    """Write a page or plan file of `tree`, never through a link and never outside it."""
    if path.is_symlink() or not path.resolve().is_relative_to(tree.resolve()):
        raise Refused(f"not a plain file of the tree, so not written: {os.path.relpath(path, tree)}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()  # _replace_file keeps the mode of an existing file
    statemd._replace_file(path, text.encode("utf-8"))


@contextlib.contextmanager
def plan_lock(ctx: dict, path: Path):
    """One writer at a time for a plan file: each reads it, changes it and saves it whole."""
    state = Path(ctx["state_dir"])
    make_state(state)
    name = hashlib.sha256(str(path.resolve()).encode()).hexdigest()[:16]
    with parallel._guard(state / "plan-locks" / f"{name}.lock"):
        yield


# ---------------------------------------------------------------- merge lock

@contextlib.contextmanager
def _merge_lock(state: Path, owner: str | None):
    """The `orchkit merge-lock` claim: `owner`'s live claim as it is, else one taken here and released."""
    lock, guard = state / "merge.lock", state / "merge.lock.guard"
    token = owner or "progress-" + secrets.token_hex(4)
    taken = False
    deadline = time.monotonic() + WAIT_S
    try:
        while True:
            with parallel._guard(guard):
                cur = parallel._read_claim(lock) if lock.exists() else None
                if not lock.exists():
                    taken = True  # first: a stop between the two still releases the lock
                    parallel._write(lock, parallel.Claim(token, None, 0, paths.now() + parallel.DEFAULT_TTL_S))
                    break
                if cur is None or not cur.live():
                    why = cur.dead_note() if cur else "the claim is unreadable"
                    raise Refused(f"STALE merge lock: {why}; not taken over. Check the tree, then "
                                  "`orchkit merge-lock release --force`")
                if owner is not None and cur.owner == owner:
                    break
            if time.monotonic() >= deadline:
                raise Refused(f"BUSY merge lock held by live {cur.who()}{cur.until()}")
            time.sleep(parallel.POLL_S)
        yield
    finally:
        if taken:
            _ignore_stops()
            with parallel._guard(guard):
                cur = parallel._read_claim(lock) if lock.exists() else None
                if cur is not None and cur.owner == token:
                    lock.unlink()


# ---------------------------------------------------------------- the branch and its worktrees

def _worktrees(root: Path) -> list[tuple[Path, str]]:
    """(path, checked-out ref or "") for every worktree."""
    out: list[tuple[Path, str]] = []
    for line in _must(root, *_SAFE, "worktree", "list", "--porcelain").splitlines():
        key, _, value = line.partition(" ")
        if key == "worktree":
            out.append((Path(value), ""))
        elif key == "branch" and out:
            out[-1] = (out[-1][0], value)
    return out


def _remove_temp(root: Path, temp: Path) -> None:
    """The temporary worktree in any state a stopped run left: registered, locked, damaged or only a folder."""
    if temp.is_symlink():  # git would remove what it points to
        temp.unlink()
        return
    remove = (*_SAFE, "worktree", "remove", "--force", "--force", str(temp))
    if _run(root, *remove)[0] == 0 or not temp.exists():
        return
    if temp.is_dir():
        shutil.rmtree(temp)
    else:
        temp.unlink()
    _run(root, *remove)  # a registration git would not remove while the folder was damaged


def _checkout_of(root: Path, branch: str, temp: Path) -> Path | None:
    """The worktree that has `branch` checked out, the temporary one aside."""
    found = None
    for path, ref in _worktrees(root):
        if path.resolve() != temp.resolve() and ref == f"refs/heads/{branch}":
            if not path.is_dir():
                raise Refused(f"{branch} is checked out in {path}, which is gone: run `git worktree prune`")
            found = path
    return found


def _sync(root: Path, branch: str, temp: Path) -> Path | None:
    """Fetch and fast-forward the local branch; return the worktree that has it checked out."""
    if _run(root, *_SAFE, "remote", "get-url", "origin")[0] == 0:
        _run(root, *_SAFE, "fetch", "--quiet", "origin", branch, timeout=FETCH_TIMEOUT_S)  # offline is fine
    local, remote = _sha(root, f"refs/heads/{branch}"), _sha(root, f"refs/remotes/origin/{branch}")
    if local is None:
        if remote is None:
            raise Refused(f"integration branch {branch}: no local branch and no origin/{branch}")
        _must(root, *_SAFE, "branch", branch, f"refs/remotes/origin/{branch}")
        local = remote
    _remove_temp(root, temp)
    checkout = _checkout_of(root, branch, temp)
    if remote is None or remote == local or _run(root, *_SAFE, "merge-base", "--is-ancestor", remote, local)[0] == 0:
        return checkout
    if _run(root, *_SAFE, "merge-base", "--is-ancestor", local, remote)[0] != 0:
        where = f"in {checkout}" if checkout else f"after `git switch {branch}`"
        raise Refused(f"{branch} diverged: local {local} and origin/{branch} {remote}. To recover, run "
                      f"`git pull --rebase origin {branch}` and then `git push origin {branch}` {where}")
    if checkout:
        _must(checkout, *_SAFE, "merge", "--ff-only", "--quiet", remote)
    else:
        _must(root, *_SAFE, "update-ref", f"refs/heads/{branch}", remote, local)
    return checkout


def _unpublished(root: Path, branch: str, tip: str) -> list[str]:
    """`<sha> <subject>` of every commit up to `tip` that origin's branch does not have."""
    remote = _sha(root, f"refs/remotes/origin/{branch}")
    if remote:
        span = [tip, f"^{remote}"]
    elif _run(root, *_SAFE, "ls-remote", "origin", timeout=FETCH_TIMEOUT_S)[0] == 0:
        span = [tip, "--not", "--remotes=origin"]  # origin answers and has no such branch
    else:
        return []  # no origin to publish to: the push fails and says so
    return _must(root, *_SAFE, "log", "--format=%h %s", *span, "--").splitlines()


def _refuse_push(branch: str, others: list[str], done: str) -> Refused:
    named = "; ".join(others[:5]) + (f"; and {len(others) - 5} more" if len(others) > 5 else "")
    return Refused(f"--push refused: it would also publish {len(others)} commit(s) of {branch} that this command did "
                   f"not make: {named}. {done}. Push them yourself (`git push origin {branch}`) and run the command "
                   "again, or run it without --push")


# ---------------------------------------------------------------- the commit

def _relative(work: Path, returned: list[Path]) -> list[str]:
    out = []
    for path in returned:
        target = (work / path).resolve()
        if not target.is_relative_to(work.resolve()):
            raise Refused(f"not a file of the repo: {path}")
        out.append(target.relative_to(work.resolve()).as_posix())
    return list(dict.fromkeys(out))


def _new_paths(cwd: Path, rels: list[str]) -> list[str]:
    return [r for r in rels if _run(cwd, *_SAFE, "cat-file", "-e", f"HEAD:{r}")[0] != 0]


def _commit_here(cwd: Path, rels: list[str], message: str) -> None:
    """Stage the new files and commit only `rels`; other staged work stays out."""
    new = [r for r in _new_paths(cwd, rels) if (cwd / r).exists()]
    if new:
        _must(cwd, "-c", "core.fsmonitor=false", "add", "--", *new)
    _must(cwd, "-c", "core.fsmonitor=false", "commit", "-m", message, "--", *rels)


def _commit_or_note(cwd: Path, rels: list[str], message: str) -> BaseException | None:
    """Commit. A failure or a stop that came after git made the commit is returned, not raised: nothing is undone."""
    before = _sha(cwd, "HEAD")
    try:
        _commit_here(cwd, rels, message)
    except BaseException as exc:  # a slow post-commit hook, a late signal
        _ignore_stops()
        if _sha(cwd, "HEAD") == before or _run(cwd, *_SAFE, "diff", "--quiet", "HEAD", "--", *rels)[0] != 0:
            raise
        return exc
    return None


def _copy(source: Path, target: Path) -> None:
    if not source.exists():
        target.unlink(missing_ok=True)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    target.touch()  # _replace_file keeps the mode of an existing file
    statemd._replace_file(target, source.read_bytes())


def _apply(checkout: Path, work: Path, rels: list[str], message: str, expect: dict[str, bytes]) -> BaseException | None:
    """Copy `rels` from `work` into the checkout that has the branch and commit them there."""
    for rel in rels:
        if (checkout / rel).is_symlink() or not (checkout / rel).resolve().is_relative_to(checkout.resolve()):
            raise Refused(f"not a plain file of {checkout}: {rel}")
    status = _must(checkout, *_SAFE, "status", "--porcelain", "-z", "--untracked-files=all", "--ignored", "--", *rels)
    dirty = [entry[3:] for entry in status.split("\0") if entry[2:3] == " "]
    # A file the caller read and built its change on may be uncommitted: nothing of it is lost.
    read = {r: data for r, data in expect.items()
            if r in dirty and (checkout / r).is_file() and (checkout / r).read_bytes() == data}
    dirty = [r for r in dirty if r not in read]
    if dirty:
        raise Refused(f"uncommitted changes in {checkout}: {', '.join(dirty)}; commit or restore them first")
    new = _new_paths(checkout, rels)
    try:
        for rel in rels:
            _copy(work / rel, checkout / rel)
        return _commit_or_note(checkout, rels, message)
    except BaseException:  # the other targets were clean, so HEAD is what they held
        _ignore_stops()
        old = [r for r in rels if r not in new and r not in read]
        if old:  # not `git checkout`, which runs the post-checkout hook
            _run(checkout, *_SAFE, "reset", "-q", "HEAD", "--", *old)
            _run(checkout, *_SAFE, "checkout-index", "-q", "-f", "--", *old)
        if new:
            _run(checkout, *_SAFE, "rm", "--cached", "-q", "--ignore-unmatch", "--", *new)
            for rel in new:
                (checkout / rel).unlink(missing_ok=True)
        for rel, data in read.items():
            (checkout / rel).write_bytes(data)
        raise


def _saying_uncommitted(mutate: Callable[[Path], list[Path]], root: Path, cfg: dict) -> Callable[[Path], list[Path]]:
    """`mutate`, whose "not split" refusal says so when the checkout holds a split that only needs its commit."""
    def run(tree: Path) -> list[Path]:
        from orchkit import progress_read as pr  # it imports modules that import this one

        try:
            return mutate(tree)
        except Refused as exc:
            if exc.message != pr.NOT_SPLIT.removeprefix("progress: "):
                raise
            raise Refused(pr.not_split(root, cfg).removeprefix("progress: "), exc.code) from exc
    return run


def commit(ctx: dict, mutate: Callable[[Path], list[Path]], message: str, owner: str | None = None,
           push: bool = False, expect: dict[str, bytes] | None = None) -> str:
    """Run `mutate(root)`, commit the files it returns on the integration branch and return the branch's sha.

    `expect` holds the uncommitted bytes of files the caller read: such a file of the checkout may be overwritten.
    `push` publishes this commit, and refuses when other unpublished commits would go with it.
    Raises `Refused`; whatever `mutate` raises passes through.
    """
    root, state = Path(ctx["repo_root"]), Path(ctx["state_dir"])
    branch = ctx["cfg"]["project"]["integration_branch"]
    if branch.startswith("-"):
        raise Refused(f"not a branch name: {branch}")
    make_state(state)
    mutate = _saying_uncommitted(mutate, root, ctx["cfg"])
    temp, ref = state / "index-wt", f"refs/heads/{branch}"
    base = None
    with _stoppable():
        try:
            # The second lock: callers that share one `owner` pass the merge lock together.
            with _merge_lock(state, owner), parallel._guard(state / "index-wt.guard"):
                checkout = _sync(root, branch, temp)
                base = _sha(root, ref)
                if push and (others := _unpublished(root, branch, base)):
                    raise _refuse_push(branch, others, "Nothing was committed")
                note = None
                try:  # no checkout of its own by `worktree add`: that would run the post-checkout hook
                    _must(root, *_SAFE, "worktree", "add", "--quiet", "--no-checkout",
                          *(["--detach", str(temp), base] if checkout else [str(temp), branch]))
                    _must(temp, *_SAFE, "read-tree", "--reset", "-u", "HEAD")
                    rels = _relative(temp, mutate(temp))
                    status = _must(temp, *_SAFE, "status", "--porcelain", "--untracked-files=all", "--ignored", "--",
                                   *rels) if rels else ""
                    if status:  # nothing to commit otherwise
                        if _sha(root, ref) != base:
                            raise Refused(f"{branch} moved while the change was prepared; run the command again")
                        if checkout:
                            if _run(checkout, *_SAFE, "symbolic-ref", "-q", "HEAD")[1].strip() != ref:
                                raise Refused(f"{checkout} switched away from {branch} while the change was "
                                              "prepared; run the command again")
                            note = _apply(checkout, temp, rels, message, expect or {})
                        else:
                            note = _commit_or_note(temp, rels, message)
                        if _sha(root, ref) == base:
                            raise Refused(f"the commit did not reach {branch}: {checkout} switched branch during the "
                                          f"commit; it is {_sha(checkout, 'HEAD')} there")
                finally:
                    _remove_temp(root, temp)
                sha = _sha(root, ref)
                if push:
                    kept = f"commit {sha} is kept. Push it with: git push origin {branch}"
                    if note is not None:
                        raise Refused(f"not pushed after a stopped or slow commit; {kept}")
                    if sha != base and _sha(root, f"{sha}^") != base:
                        raise _refuse_push(branch, _unpublished(root, branch, f"{sha}^"), f"Commit {sha} is kept")
                    code, out, err = _run(root, "-c", "core.fsmonitor=false", "push", "origin", f"{sha}:{ref}")
                    if code != 0:
                        raise Refused(f"push failed; {kept}\n{(err or out).strip()}")
        except Stopped as stop:
            now = _sha(root, ref)
            made = f"commit {now} is kept" if base and now != base else "nothing was committed"
            raise Refused(f"stopped by {signal.Signals(stop.signum).name}; {made}", 128 + stop.signum) from stop
    return sha
