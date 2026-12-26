"""Tests for the report-only `trailers` sweep check: commits ahead of the integration branch with no Task: trailer."""

import subprocess

import pytest

from orchkit import config
from orchkit.checks import trailers


def git(repo, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
        cwd=repo, check=True, capture_output=True,
    )


def short(repo, rev="HEAD"):
    return subprocess.run(["git", "rev-parse", "--short", rev], cwd=repo, check=True, capture_output=True,
                          text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    git(r, "init", "-q", "-b", "main")
    git(r, "commit", "-q", "--allow-empty", "-m", "base")
    return r


def ctx_for(repo):
    cfg = config.defaults()
    cfg["project"]["integration_branch"] = "main"
    return {"cfg": cfg, "repo_root": repo, "state_dir": repo, "meta": {}, "remaining": lambda: 60.0}


def test_trailers_lists_commit_without_trailer(repo):
    git(repo, "checkout", "-q", "-b", "feature")
    git(repo, "commit", "-q", "--allow-empty", "-m", "has one\n\nTask: T1 something")
    git(repo, "commit", "-q", "--allow-empty", "-m", "bare")
    bare = short(repo)
    git(repo, "commit", "-q", "--allow-empty", "-m", "other trailer only\n\nReviewed-by: x")
    other = short(repo)
    found = trailers.run(ctx_for(repo))
    assert found == {bare: "commit has no Task: trailer", other: "commit has no Task: trailer"}


def test_trailers_ignores_merge_commits(repo):
    git(repo, "checkout", "-q", "-b", "feature")
    git(repo, "commit", "-q", "--allow-empty", "-m", "f\n\nTask: T1 x")
    git(repo, "checkout", "-q", "main")
    git(repo, "commit", "-q", "--allow-empty", "-m", "m\n\nTask: T0 y")
    git(repo, "checkout", "-q", "feature")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge main", "main")
    assert trailers.run(ctx_for(repo)) == {}


def test_trailers_silent_on_integration_branch(repo):
    git(repo, "commit", "-q", "--allow-empty", "-m", "bare on main")
    assert trailers.run(ctx_for(repo)) == {}


def test_trailers_uses_origin_ref_when_no_local_branch(tmp_path, repo):
    git(repo, "commit", "-q", "--allow-empty", "-m", "bare on main")
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", str(repo), str(clone))
    git(clone, "checkout", "-q", "-b", "feature")
    git(clone, "branch", "-q", "-D", "main")
    git(clone, "commit", "-q", "--allow-empty", "-m", "bare")
    assert list(trailers.run(ctx_for(clone))) == [short(clone)]  # only the commit past origin/main
