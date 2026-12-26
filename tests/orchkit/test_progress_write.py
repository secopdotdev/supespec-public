"""`progress_write.commit`: one commit on the integration branch, under the merge lock, from any worktree."""
import subprocess
from pathlib import Path

import pytest

from orchkit import parallel, paths, progress_write as pw


def git(cwd, *args):
    done = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, stdin=subprocess.DEVNULL)
    assert done.returncode == 0, f"git {args}: {done.stderr}"
    return done.stdout.rstrip("\n")


@pytest.fixture(autouse=True)
def identity(monkeypatch):
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "Test")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "test@example.com")


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "proj"
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    for name in ("progress.md", "a.txt", "b.txt"):
        (path / name).write_text("one\n")
    git(path, "add", "progress.md", "a.txt", "b.txt")
    git(path, "commit", "-q", "-m", "start")
    return path


@pytest.fixture
def ctx(tmp_path, repo):
    return {"cfg": {"project": {"integration_branch": "main"}}, "repo_root": repo, "state_dir": tmp_path / "state"}


def edit(root: Path):
    (root / "progress.md").write_text("two\n")
    (root / "new.md").write_text("new\n")
    return [root / "progress.md", root / "new.md"]


def assert_no_leftovers(repo, ctx):
    assert not (ctx["state_dir"] / "merge.lock").exists()
    assert not (ctx["state_dir"] / "index-wt").exists()
    assert "index-wt" not in git(repo, "worktree", "list")


def hold(ctx, owner, expires=None):
    ctx["state_dir"].mkdir(exist_ok=True)
    claim = parallel.Claim(owner, None, 0, paths.now() + 600 if expires is None else expires)
    (ctx["state_dir"] / "merge.lock").write_text(claim.text())


def test_commit_from_a_feature_worktree_lands_on_main(tmp_path, monkeypatch, repo, ctx):
    feature = tmp_path / "feature"
    git(repo, "worktree", "add", "-q", "-b", "feat", str(feature))
    monkeypatch.chdir(feature)
    sha = pw.commit(ctx, edit, "progress: tick")
    assert sha == git(repo, "rev-parse", "main")
    assert git(repo, "log", "-1", "--format=%B", "main").strip() == "progress: tick"
    assert git(repo, "show", "main:progress.md") == "two"
    assert (repo / "new.md").read_text() == "new\n"
    assert git(repo, "status", "--porcelain") == ""
    assert git(feature, "status", "--porcelain") == ""
    assert git(feature, "branch", "--show-current") == "feat"
    assert_no_leftovers(repo, ctx)


def test_no_worktree_on_main_uses_a_temporary_one(repo, ctx):
    git(repo, "switch", "-q", "-c", "feat")
    sha = pw.commit(ctx, edit, "progress: tick")
    assert sha == git(repo, "rev-parse", "main")
    assert git(repo, "show", "main:new.md") == "new"
    assert git(repo, "branch", "--show-current") == "feat"
    assert (repo / "progress.md").read_text() == "one\n"
    assert_no_leftovers(repo, ctx)


def test_unrelated_staged_and_unstaged_files_stay_as_they_were(repo, ctx):
    (repo / "a.txt").write_text("staged\n")
    git(repo, "add", "a.txt")
    (repo / "b.txt").write_text("unstaged\n")
    pw.commit(ctx, edit, "progress: tick")
    assert git(repo, "status", "--porcelain").splitlines() == ["M  a.txt", " M b.txt"]
    assert git(repo, "show", "--name-only", "--format=", "HEAD").split() == ["new.md", "progress.md"]


@pytest.mark.parametrize("staged", [False, True])
def test_a_modified_target_is_refused(repo, ctx, staged):
    (repo / "progress.md").write_text("mine\n")
    if staged:
        git(repo, "add", "progress.md")
    before = git(repo, "rev-parse", "main"), git(repo, "status", "--porcelain")
    with pytest.raises(pw.Refused, match="progress.md") as err:
        pw.commit(ctx, edit, "progress: tick")
    assert err.value.code == 1
    assert (git(repo, "rev-parse", "main"), git(repo, "status", "--porcelain")) == before
    assert (repo / "progress.md").read_text() == "mine\n"
    assert_no_leftovers(repo, ctx)


def test_a_second_holder_of_the_merge_lock_gets_busy(monkeypatch, repo, ctx):
    monkeypatch.setattr(pw, "WAIT_S", 0.0)
    hold(ctx, "other")
    with pytest.raises(pw.Refused, match="BUSY.*other") as err:
        pw.commit(ctx, edit, "progress: tick", owner="me")
    assert err.value.code == 1
    assert "owner=other" in (ctx["state_dir"] / "merge.lock").read_text()


def test_a_stale_lock_is_not_taken_over(repo, ctx):
    hold(ctx, "other", expires=paths.now() - 1)
    with pytest.raises(pw.Refused, match="STALE"):
        pw.commit(ctx, edit, "progress: tick")
    assert (ctx["state_dir"] / "merge.lock").exists()


def test_the_lock_holder_passes_and_keeps_the_lock(repo, ctx):
    hold(ctx, "me")
    assert pw.commit(ctx, edit, "progress: tick", owner="me") == git(repo, "rev-parse", "main")
    assert "owner=me" in (ctx["state_dir"] / "merge.lock").read_text()


@pytest.mark.parametrize("branch", ["main", "feat"])
def test_a_failing_mutate_leaves_no_worktree_and_no_lock(repo, ctx, branch):
    if branch != "main":
        git(repo, "switch", "-q", "-c", branch)

    def boom(root):
        edit(root)
        raise ValueError("boom")

    with pytest.raises(ValueError, match="boom"):
        pw.commit(ctx, boom, "progress: tick")
    assert git(repo, "status", "--porcelain") == ""
    assert_no_leftovers(repo, ctx)


def test_a_failing_hook_stops_and_is_reported(repo, ctx):
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\necho found-a-secret >&2\nexit 1\n")
    hook.chmod(0o755)
    with pytest.raises(pw.Refused, match="found-a-secret"):
        pw.commit(ctx, edit, "progress: tick")
    assert git(repo, "status", "--porcelain") == ""
    assert not (repo / "new.md").exists()
    assert_no_leftovers(repo, ctx)


def cloned(tmp_path, repo):
    """`repo` gets an origin; returns a second clone that can move it."""
    origin, other = tmp_path / "origin.git", tmp_path / "other"
    git(tmp_path, "clone", "-q", "--bare", str(repo), str(origin))
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "fetch", "-q", "origin")
    git(tmp_path, "clone", "-q", str(origin), str(other))
    return other


def push_change(other):
    (other / "a.txt").write_text("theirs\n")
    git(other, "commit", "-q", "-m", "theirs", "--", "a.txt")
    git(other, "push", "-q", "origin", "main")
    return git(other, "rev-parse", "HEAD")


@pytest.mark.parametrize("branch", ["main", "feat"])
def test_local_behind_is_fast_forwarded_then_pushed(tmp_path, repo, ctx, branch):
    theirs = push_change(cloned(tmp_path, repo))
    if branch != "main":
        git(repo, "switch", "-q", "-c", branch)
    sha = pw.commit(ctx, edit, "progress: tick", push=True)
    assert git(repo, "rev-parse", "main^") == theirs
    assert git(tmp_path / "origin.git", "rev-parse", "main") == sha


def test_diverged_local_refuses_and_names_both(tmp_path, repo, ctx):
    theirs = push_change(cloned(tmp_path, repo))
    (repo / "b.txt").write_text("ours\n")
    git(repo, "commit", "-q", "-m", "ours", "--", "b.txt")
    ours = git(repo, "rev-parse", "HEAD")
    with pytest.raises(pw.Refused) as err:
        pw.commit(ctx, edit, "progress: tick")
    assert ours[:12] in err.value.message and theirs[:12] in err.value.message
    assert git(repo, "rev-parse", "main") == ours
    assert_no_leftovers(repo, ctx)


def test_a_failed_push_keeps_the_commit_and_prints_the_command(tmp_path, repo, ctx):
    git(repo, "remote", "add", "origin", str(tmp_path / "missing.git"))
    with pytest.raises(pw.Refused, match="git push origin main") as err:
        pw.commit(ctx, edit, "progress: tick", push=True)
    assert err.value.code == 1
    assert git(repo, "log", "-1", "--format=%s", "main") == "progress: tick"
    assert_no_leftovers(repo, ctx)
