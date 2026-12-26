"""`orchkit progress sync` against live sessions, hooks, a record behind or apart from origin, and a killed run.

Each test is one way the first version lost or reverted work (docs/reviews/2026-12-25-project-pages-review.md).
"""
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from orchkit import cli, progress_sources, progress_sync as ps

from test_progress_read import PLANS, plan
from test_progress_sync import PAGE, R2, commit, git, head, lab, record, show, sync, write  # noqa: F401

PLUGIN = Path(ps.__file__).resolve().parents[1]
SESSION = "x = 'session work, not committed'\n"


def status(tree, ref="HEAD"):
    return [line for line in show(tree, ref, PAGE).splitlines() if line.startswith("Status")]


def clone_push(lab, old, new, rel=PAGE):
    """Another machine moves origin/main."""
    other = lab / "elsewhere"
    if not other.exists():
        git(lab, "clone", "-q", str(lab / "origin.git"), str(other))
    git(other, "pull", "-q", "--ff-only")
    commit(other, rel, (other / rel).read_text().replace(old, new))
    git(other, "push", "-q", "origin", "HEAD:main")


def hook(lab, name, body):
    """A hook of the repo, shared by every worktree; each run is noted in the returned file."""
    ran = lab / "hooks-ran"
    path = lab / "proj" / ".git" / "hooks" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(f"#!/bin/sh\necho {name} \"$PWD\" >> '{ran}'\n{body}\n")
    os.chmod(path, 0o755)
    return ran


def other_default(lab):
    """origin's default branch is `release`, not the record."""
    repo, bare = lab / "proj", lab / "origin.git"
    git(repo, "push", "-q", "origin", "main:release")
    git(bare, "symbolic-ref", "HEAD", "refs/heads/release")
    git(repo, "fetch", "-q", "origin")


# ---------------------------------------------------------------- C1: the record is the newest ref

def test_merge_of_origin_with_a_stale_local_record_keeps_the_new_page(lab, capsys, monkeypatch):
    repo, one, bare = lab / "proj", lab / "one", lab / "origin.git"
    record(lab, PAGE, "First", "Second")
    assert sync(capsys)[0] == 0
    commit(one, "code.py", "x = 3\n", "work")
    clone_push(lab, "Second", "Third")  # local main is one behind from here on
    git(one, "fetch", "-q", "origin")
    monkeypatch.chdir(one)
    code, out, err = sync(capsys, "--merge", "origin/main")
    assert code == 0, out + err
    assert status(one) == ["Status: Third"]
    git(one, "push", "-q", "origin", "HEAD:main")
    assert status(bare, "main") == ["Status: Third"]
    assert head(repo, "main") != head(bare, "main")


def test_merge_of_origin_with_no_earlier_copy_keeps_another_plans_done_task(lab, capsys, monkeypatch):
    one = lab / "one"
    commit(one, "code.py", "x = 3\n", "work")
    clone_push(lab, "First", "Second")
    clone_push(lab, "open", "done 2026-12-24", R2)
    git(one, "fetch", "-q", "origin")
    monkeypatch.chdir(one)
    code, out, err = sync(capsys, "--merge", "origin/main")
    assert code == 0, out + err
    assert status(one) == ["Status: Second"] and "done 2026-12-24" in show(one, "HEAD", R2)


def test_a_landing_worktree_cut_from_origin_keeps_the_new_page(lab, capsys, monkeypatch):
    repo, one, landing = lab / "proj", lab / "one", lab / "land"
    record(lab, PAGE, "First", "Second")
    sync(capsys)
    commit(one, "code.py", "x = 3\n", "work")
    sha = head(one)
    clone_push(lab, "Second", "Third")
    git(repo, "fetch", "-q", "origin")
    git(repo, "worktree", "add", "-q", "--no-track", "-b", "land/batch-1", str(landing), "origin/main")
    monkeypatch.chdir(landing)
    code, out, err = sync(capsys, "--merge", sha)
    assert code == 0, out + err
    assert status(landing) == ["Status: Third"]


def test_sync_merge_is_refused_when_the_record_diverged(lab, capsys, monkeypatch):
    repo, one = lab / "proj", lab / "one"
    commit(one, "other.py", "y = 3\n", "work")
    clone_push(lab, "First", "Newer")
    git(repo, "fetch", "-q", "origin")
    commit(repo, "code.py", "x = 5\n")
    before = head(one)
    monkeypatch.chdir(one)
    code, out, err = sync(capsys, "--merge", "origin/main")
    assert code == 1 and "diverged" in out + err, out + err
    assert head(one) == before


def test_copies_of_a_newer_origin_are_still_copies_while_local_record_is_behind(lab, capsys):
    repo, one = lab / "proj", lab / "one"
    write(repo, PAGE, "typed in the main folder\n")  # so the record cannot be brought up
    clone_push(lab, "First", "Second")
    code, out, _ = sync(capsys)
    assert code == 1 and "not brought up" in out, out
    assert (repo / PAGE).read_text() == "typed in the main folder\n"
    assert status(one) == ["Status: Second"]
    assert progress_sources.unmerged_branches(repo, "main") == []


# ---------------------------------------------------------------- C2, I4, I5: live worktrees

def test_sync_runs_no_hook_and_never_sets_a_sessions_edit_aside(lab, capsys):
    one = lab / "one"
    record(lab, PAGE, "First", "Second")
    git(lab / "proj", "push", "-q", "origin", "main")
    clone_push(lab, "Second", "Third")  # the main folder is fast-forwarded too
    write(one, "code.py", SESSION)
    for name in ("pre-commit", "prepare-commit-msg", "commit-msg", "post-commit", "post-checkout", "post-merge",
                 "post-index-change", "reference-transaction"):
        ran = hook(lab, name, "git checkout -q -- . 2>/dev/null; true" if name == "pre-commit" else "true")
    code, out, err = sync(capsys)
    assert code == 0, out + err
    assert not ran.exists(), ran.read_text()
    assert (one / "code.py").read_text() == SESSION
    assert git(one, "status", "--porcelain").split() == ["M", "code.py"]
    assert status(one) == status(lab / "proj") == ["Status: Third"]


def test_a_checkout_that_follows_origins_default_runs_no_hook(lab, capsys):
    repo, rel = lab / "proj", lab / "rel"
    other_default(lab)
    git(repo, "worktree", "add", "-q", "-b", "release", str(rel), "origin/release")
    record(lab, PAGE, "First", "Second")
    write(rel, "code.py", SESSION)
    for name in ("pre-commit", "post-commit", "post-merge", "post-checkout", "post-index-change"):
        ran = hook(lab, name, "true")  # not reference-transaction: the push itself runs it, for origin's tracking ref
    code, out, err = sync(capsys)
    assert code == 0, out + err
    assert not ran.exists(), ran.read_text()
    assert (rel / "code.py").read_text() == SESSION and status(rel) == ["Status: Second"]
    assert head(rel) == head(lab / "origin.git", "release")


def test_a_pre_push_hook_means_nothing_is_pushed(lab, capsys):
    record(lab, PAGE, "First", "Second")
    was = head(lab / "origin.git", "main")
    ran = hook(lab, "pre-push", "true")
    code, out, err = sync(capsys)
    assert code == 1 and "pre-push hook" in out, out + err
    assert not ran.exists() and head(lab / "origin.git", "main") == was
    assert status(lab / "one") == ["Status: Second"]  # the worktrees are still synced


def test_a_failing_hook_cannot_cost_a_line_the_session_typed(lab, capsys):
    one = lab / "one"
    record(lab, PAGE, "First", "Second")
    ran = hook(lab, "pre-commit", "printf 'the session typed this\\n' >> progress.md\nexit 1")
    code, out, err = sync(capsys)
    assert code == 0, out + err
    assert not ran.exists()
    assert status(one) == ["Status: Second"] and git(one, "status", "--porcelain") == ""


def test_a_failed_commit_keeps_what_the_session_typed_meanwhile(lab, capsys, monkeypatch):
    one = lab / "one"
    record(lab, PAGE, "First", "Second")
    real = ps._git

    def fails(cwd, *args, **kw):
        if "update-ref" in args and Path(cwd) == one:
            with (one / PAGE).open("a") as page:
                page.write("the session typed this\n")
            return 1, "", "cannot lock ref"
        return real(cwd, *args, **kw)
    monkeypatch.setattr(ps, "_git", fails)
    code, out, _ = sync(capsys)
    assert code == 1 and str(one) in out, out
    assert "the session typed this" in (one / PAGE).read_text()
    assert not Path(git(one, "rev-parse", "--absolute-git-dir"), "index.lock").exists()


def test_a_page_typed_just_before_the_write_is_kept(lab, capsys, monkeypatch):
    one = lab / "one"
    record(lab, PAGE, "First", "Second")
    real = ps._write_page

    def typed(path, before, after):
        if path == one / PAGE:
            write(one, PAGE, "typed by the session\n")
        return real(path, before, after)
    monkeypatch.setattr(ps, "_write_page", typed)
    code, out, _ = sync(capsys)
    assert code == 1 and "changed while" in out and PAGE in out, out
    assert (one / PAGE).read_text() == "typed by the session\n"


def test_a_session_cannot_commit_between_the_check_and_the_write(lab, capsys, monkeypatch):
    one = lab / "one"
    record(lab, PAGE, "First", "Second")
    write(one, "code.py", SESSION)
    real, tried = ps._write_page, []

    def commits(path, before, after):
        if path == one / PAGE:
            tried.append(subprocess.run(["git", "commit", "-q", "-m", "mine", "--", "code.py"], cwd=one,
                                        capture_output=True, text=True))
        return real(path, before, after)
    monkeypatch.setattr(ps, "_write_page", commits)
    code, out, err = sync(capsys)
    assert code == 0, out + err
    assert tried[0].returncode != 0 and "index.lock" in tried[0].stderr
    assert (one / "code.py").read_text() == SESSION


def test_a_commit_made_before_the_lock_stops_the_sync_of_that_tree(lab, capsys, monkeypatch):
    one = lab / "one"
    record(lab, PAGE, "First", "Second")
    real = ps._commit_on

    def overtaken(rec, parent, rels):
        made = real(rec, parent, rels)
        if parent == head(one):
            commit(one, "code.py", "x = 7\n", "mine")
        return made
    monkeypatch.setattr(ps, "_commit_on", overtaken)
    code, out, _ = sync(capsys)
    assert code == 1 and "moved" in out, out
    assert git(one, "log", "-1", "--format=%s") == "mine" and status(one) == ["Status: First"]
    assert git(one, "status", "--porcelain") == ""


def test_a_held_index_lock_leaves_the_tree_alone(lab, capsys):
    one = lab / "one"
    record(lab, PAGE, "First", "Second")
    lock = Path(git(one, "rev-parse", "--absolute-git-dir"), "index.lock")
    lock.write_text("someone else")
    was = head(one)
    code, out, _ = sync(capsys)
    assert code == 1 and "index.lock" in out, out
    assert lock.read_text() == "someone else" and head(one) == was
    assert (one / PAGE).read_text() == show(one, was, PAGE) + "\n"


def test_a_worktree_without_an_index_is_left(lab, capsys):
    repo, one = lab / "proj", lab / "one"
    commit(repo, f"{PLANS}/R3.md", plan("R3", ("-", "open")))  # only a new page is stale
    index = Path(git(one, "rev-parse", "--absolute-git-dir"), "index")
    index.unlink()
    was = head(one)
    code, out, _ = sync(capsys)
    assert code == 1 and "no index" in out, out
    assert head(one) == was and not index.exists()


def test_a_stop_after_the_commit_rolls_nothing_back(lab, capsys, monkeypatch):
    repo, one = lab / "proj", lab / "one"
    commit(repo, f"{PLANS}/R3.md", plan("R3", ("-", "open")))
    real = ps._git

    def stopped(cwd, *args, **kw):
        done = real(cwd, *args, **kw)
        if "update-ref" in args and Path(cwd) == one:
            raise ps.pw.Stopped(signal.SIGTERM)
        return done
    monkeypatch.setattr(ps, "_git", stopped)
    with pytest.raises(ps.pw.Stopped):
        sync(capsys)
    assert (one / f"{PLANS}/R3.md").is_file() and git(one, "status", "--porcelain") == ""


def test_a_slow_post_commit_hook_is_not_run(lab, capsys):
    repo, one = lab / "proj", lab / "one"
    commit(repo, f"{PLANS}/R3.md", plan("R3", ("-", "open")))
    ran = hook(lab, "post-commit", f"kill -TERM {os.getpid()}\nsleep 2")
    code, out, err = sync(capsys)
    assert code == 0, out + err
    assert not ran.exists() and git(one, "status", "--porcelain") == ""


# ---------------------------------------------------------------- a killed or a concurrent sync loses nothing

KILL = """
import os, signal, sys
from pathlib import Path
from orchkit import cli, progress_sync as ps
point, tree = sys.argv[1], Path(sys.argv[2])
die = lambda: os.kill(os.getpid(), signal.SIGKILL)
write, git = ps._write_page, ps._git
def writes(path, before, after):
    mine = tree in path.parents
    if mine and point == "before-write": die()
    done = write(path, before, after)
    if mine and point == "after-write": die()
    return done
def calls(cwd, *args, **kw):
    mine = "update-ref" in args and Path(cwd) == tree
    if mine and point == "before-ref": die()
    done = git(cwd, *args, **kw)
    if mine and point == "after-ref": die()
    return done
ps._write_page, ps._git = writes, calls
sys.exit(cli.main(["progress", "sync", "--push"]))
"""


def child(lab, *argv):
    env = dict(os.environ, PYTHONPATH=str(PLUGIN))
    return subprocess.Popen([sys.executable, "-c", KILL, *argv], cwd=lab / "proj", env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True)


@pytest.mark.parametrize("point", ["before-write", "after-write", "before-ref", "after-ref"])
def test_a_killed_sync_loses_and_reverts_nothing(lab, capsys, point):
    repo, one = lab / "proj", lab / "one"
    record(lab, PAGE, "First", "Second")
    record(lab, R2, "open", "done 2026-12-01")
    write(one, "code.py", SESSION)
    old = {rel: show(one, "HEAD", rel) for rel in (PAGE, R2)}
    new = {rel: show(repo, "main", rel) for rel in (PAGE, R2)}
    running = child(lab, point, str(one))
    out = running.communicate(timeout=60)[0]
    assert running.returncode == -signal.SIGKILL, out
    assert (one / "code.py").read_text() == SESSION
    for rel in (PAGE, R2):
        at = [show(one, "HEAD", rel), git(one, "show", f":{rel}"), (one / rel).read_text().strip()]
        assert all(text in (old[rel], new[rel]) for text in at), (rel, at)
        if at[0] == new[rel]:  # the commit is made: no later `git commit -a` can put the old page back
            assert at[1] == at[2] == new[rel], (rel, at)
    # what a person does after a killed git command, and the merge lock of the killed run
    lock = Path(git(one, "rev-parse", "--absolute-git-dir"), "index.lock")
    assert cli.main(["merge-lock", "release", "--force"]) == 0
    if lock.exists():  # left by every point but the last: the next run writes nothing there and says why
        assert lock.read_text().startswith("orchkit progress sync")
        was = head(one)
        code, out, _ = sync(capsys)
        why = "a progress sync made it" if point == "before-write" else "left with uncommitted changes"
        if point != "after-ref":  # there the tree already has its commit and needs nothing, so the run says nothing
            assert code == 1 and why in out, out
        assert head(one) == was
        lock.unlink()
    code, out, err = sync(capsys)
    assert (one / "code.py").read_text() == SESSION
    pages = [(one / rel).read_text().strip() for rel in (PAGE, R2)]
    if pages == [new[PAGE], new[R2]] and not git(one, "status", "--porcelain", "--", PAGE, R2):
        assert code == 0, out + err
    else:  # what the killed run wrote and did not commit is left, and said
        assert code == 1 and f"{one}: left with uncommitted changes" in out, out + err
    assert status(lab / "two") == ["Status: Second"]


def test_two_syncs_at_once_end_the_same(lab):
    one = lab / "one"
    record(lab, PAGE, "First", "Second")
    write(one, "code.py", SESSION)
    both = [child(lab, "no-kill", str(one)) for _ in range(2)]
    outs = [running.communicate(timeout=90)[0] for running in both]
    assert [running.returncode for running in both] == [0, 0], outs
    assert (one / "code.py").read_text() == SESSION and status(one) == ["Status: Second"]
    assert git(one, "status", "--porcelain").split() == ["M", "code.py"]
    assert git(one, "log", "--format=%s", "-2").splitlines()[1] != git(one, "log", "-1", "--format=%s")


def test_a_worktree_with_an_edited_page_gets_nothing(lab, capsys):
    one = lab / "one"
    record(lab, PAGE, "First", "Second")
    record(lab, R2, "open", "done 2026-12-01")
    write(one, PAGE, "my own words\n")
    was = head(one)
    code, out, _ = sync(capsys)
    assert code == 1 and f"left with uncommitted changes: {PAGE}" in out, out
    assert head(one) == was and git(one, "status", "--porcelain").split() == ["M", PAGE]


# ---------------------------------------------------------------- I1: a diverged record is not copied

def test_a_diverged_record_is_neither_copied_nor_pushed(lab, capsys):
    repo, one, bare = lab / "proj", lab / "one", lab / "origin.git"
    clone_push(lab, "First", "Newer")
    git(one, "fetch", "-q", "origin")
    git(one, "merge", "-q", "--ff-only", "origin/main")
    commit(repo, "code.py", "x = 5\n")
    was = head(one), head(lab / "two"), head(bare, "main")
    code, out, _ = sync(capsys)
    assert code == 1 and "diverged" in out, out
    assert (head(one), head(lab / "two"), head(bare, "main")) == was


def test_a_diverged_record_does_not_touch_another_default_branch(lab, capsys):
    repo, bare = lab / "proj", lab / "origin.git"
    clone_push(lab, "First", "Newer")
    git(repo, "fetch", "-q", "origin")
    git(repo, "push", "-q", "origin", "origin/main:refs/heads/release")
    git(bare, "symbolic-ref", "HEAD", "refs/heads/release")
    commit(repo, "code.py", "x = 5\n")
    was = head(bare, "release")
    code, out, _ = sync(capsys)
    assert code == 1 and "diverged" in out, out
    assert head(bare, "release") == was


# ---------------------------------------------------------------- I2: an older page is a revert, not a copy

def test_the_merge_check_refuses_an_older_page_put_back(lab, capsys, monkeypatch):
    repo, one = lab / "proj", lab / "one"
    record(lab, PAGE, "First", "Second")
    git(repo, "push", "-q", "origin", "main")
    git(one, "merge", "-q", "--ff-only", "main")
    git(one, "checkout", "-q", "HEAD~1", "--", PAGE)
    git(one, "commit", "-q", "-m", "an old page put back")
    code, out, _ = sync(capsys, "--check", "plan/R1-x")
    assert code == 1 and PAGE in out, out
    was = head(repo)
    monkeypatch.chdir(repo)
    assert sync(capsys, "--merge", "plan/R1-x")[0] == 1
    assert head(repo) == was and status(repo) == ["Status: Second"]


def test_a_stale_local_record_does_not_make_an_old_page_current(lab, capsys):
    one = lab / "one"
    clone_push(lab, "First", "Second")  # local main still has First
    git(one, "fetch", "-q", "origin")
    git(one, "merge", "-q", "--ff-only", "origin/main")
    git(one, "checkout", "-q", "HEAD~1", "--", PAGE)
    git(one, "commit", "-q", "-m", "an old page put back")
    code, out, _ = sync(capsys, "--check", "plan/R1-x")
    assert code == 1 and PAGE in out, out


def test_the_merge_check_takes_a_copy_after_a_branch_landed_by_fast_forward(lab, capsys):
    repo, one, two = lab / "proj", lab / "one", lab / "two"
    commit(two, "other.py", "y = 2\n", "work")
    record(lab, PAGE, "First", "Second")
    git(one, "checkout", "-q", "main", "--", PAGE)  # one's copy of Second
    git(one, "commit", "-q", "-m", "copy")
    record(lab, PAGE, "Second", "Third")
    git(two, "merge", "-q", "--no-edit", "main")  # two's side is now the first parent
    git(repo, "merge", "-q", "--ff-only", "plan/R2-y")
    code, out, _ = sync(capsys, "--check", "plan/R1-x")
    assert code == 0, out


def test_the_merge_check_refuses_a_removed_page(lab, capsys):
    git(lab / "one", "rm", "-q", PAGE)
    git(lab / "one", "commit", "-q", "-m", "gone")
    code, out, _ = sync(capsys, "--check", "plan/R1-x")
    assert code == 1 and PAGE in out, out


# ---------------------------------------------------------------- I3: origin's default branch gets one commit

def test_a_checked_out_default_branch_stays_level_with_origin(lab, capsys):
    repo, rel = lab / "proj", lab / "rel"
    other_default(lab)
    git(repo, "worktree", "add", "-q", "-b", "release", str(rel), "origin/release")
    commit(repo, "code.py", "x = 9\n")
    git(repo, "push", "-q", "origin", "main")
    for old, new in (("First", "Second"), ("Second", "Third")):
        record(lab, PAGE, old, new)
        code, out, err = sync(capsys)
        assert code == 0, out + err
        git(repo, "fetch", "-q", "origin")
        assert git(repo, "rev-list", "--left-right", "--count", "release...origin/release").split() == ["0", "0"]
        assert status(rel) == [f"Status: {new}"] and git(rel, "status", "--porcelain") == ""


def test_a_default_branch_with_its_own_commits_is_left_and_said(lab, capsys):
    repo, rel = lab / "proj", lab / "rel"
    other_default(lab)
    git(repo, "worktree", "add", "-q", "-b", "release", str(rel), "origin/release")
    commit(rel, "other.py", "y = 4\n", "unpublished")
    record(lab, PAGE, "First", "Second")
    was = head(rel)
    code, out, _ = sync(capsys)
    assert code == 1 and str(rel) in out, out
    assert head(rel) == was


def test_without_origins_default_a_published_branch_is_left(lab, capsys):
    repo, one, two = lab / "proj", lab / "one", lab / "two"
    git(repo, "push", "-q", "origin", "plan/R1-x")
    git(repo, "remote", "set-url", "origin", str(lab / "gone.git"))
    record(lab, PAGE, "First", "Second")
    was = head(one)
    code, out, _ = sync(capsys)
    assert code == 1 and "default branch is not known" in out, out
    assert head(one) == was and status(two) == ["Status: Second"]


@pytest.mark.parametrize("which", ["record", "branch"])
def test_a_page_read_that_dies_removes_no_page(lab, which):
    """One `git ls-tree <commit> -- <page>` is killed, as the out-of-memory killer does it: that is no removal."""
    repo, one = lab / "proj", lab / "one"
    record(lab, PAGE, "First", "Second")
    git(repo, "push", "-q", "origin", "main")
    tip = head(repo, "main")
    real = subprocess.run(["which", "git"], capture_output=True, text=True).stdout.strip()
    shim = lab / "shim"
    shim.mkdir()
    test = "==" if which == "record" else "!="
    (shim / "git").write_text(f"""#!/bin/bash
case "$*" in *"ls-tree "*"-- {PAGE}")
  if [ ! -e {lab}/died ] && [[ "$*" {test} *{tip}* ]]; then touch {lab}/died; kill -KILL $$; fi;; esac
exec {real} "$@"
""")
    (shim / "git").chmod(0o755)
    env = dict(os.environ, PYTHONPATH=str(Path(ps.__file__).parents[1]), PATH=f"{shim}:{os.environ['PATH']}")
    subprocess.run([sys.executable, "-c", "import sys; from orchkit import cli; sys.exit(cli.main(['progress', 'sync', '--push']))"],
                   cwd=repo, env=env, capture_output=True, text=True)
    assert (lab / "died").exists()
    assert (one / PAGE).exists()
    assert git(one, "ls-tree", "--name-only", "HEAD", "--", PAGE)
