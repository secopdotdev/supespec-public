"""`orchkit cleanup --all-merged`: every merged worktree whose tip reached its remote, one line each.

Every repo is built under the test's own tmp_path by the builders of test_cleanup.py.
"""

import pytest

from orchkit import cleanup
from test_cleanup import Repo  # noqa: F401
from test_cleanup import repo  # noqa: F401  (fixture)


def ctx_of(repo):
    return {"cfg": repo.cfg, "budget_s": 160, "repo_root": repo.root, "state_dir": repo.state}


def bulk(repo, capsys, *flags):
    code = cleanup.main(["--all-merged", *flags], ctx_of(repo))
    return code, capsys.readouterr().out.splitlines()


def track(repo, name, remote="origin"):
    repo.git("config", f"branch.{name}.remote", remote)
    repo.git("config", f"branch.{name}.merge", f"refs/heads/{name}")


def kept(lines, branch):
    return [ln for ln in lines if ln.startswith(f"kept {branch}: ")]


def test_a_merged_branch_that_reached_its_remote_is_removed_with_apply_and_only_reported_without(repo, capsys):
    path = repo.branch("feat")
    track(repo, "feat")
    code, lines = bulk(repo, capsys)
    assert code == 1 and path.is_dir(), lines
    assert any(ln.startswith(f"WOULD REMOVE {path} ") for ln in lines), lines
    assert not any(a[:2] == ["worktree", "remove"] for a in repo.argv())
    code, lines = bulk(repo, capsys, "--apply")
    assert code == 0 and not path.exists(), lines
    assert any(ln.startswith(f"REMOVED {path} ") for ln in lines), lines
    assert repo.has_ref("feat")


def test_an_unmerged_branch_is_kept_with_a_reason(repo, capsys):
    path = repo.branch("wip", merge=False)
    track(repo, "wip")
    repo.branch("feat")
    track(repo, "feat")
    code, lines = bulk(repo, capsys, "--apply")
    assert code == 1, lines
    assert kept(lines, "wip") and "not merged" in kept(lines, "wip")[0], lines
    assert path.is_dir() and repo.has_ref("wip")
    assert not (repo.wtdir / "feat").exists(), "the merged one is still removed"


def test_a_locked_worktree_is_kept_and_listed(repo, capsys):
    path = repo.branch("feat")
    track(repo, "feat")
    repo.git("worktree", "lock", str(path))
    code, lines = bulk(repo, capsys, "--apply")
    assert code == 1 and path.is_dir(), lines
    assert kept(lines, "feat") and kept(lines, "feat")[0].endswith(": locked"), lines


@pytest.mark.parametrize("lock", [False, True])
def test_a_detached_worktree_is_kept_and_listed_with_one_reason(repo, capsys, lock):
    path = repo.wtdir / "scratch-base"
    path.parent.mkdir(parents=True, exist_ok=True)
    repo.git("worktree", "add", "-q", "--detach", str(path), "main")
    if lock:
        repo.git("worktree", "lock", str(path))
    merged = repo.branch("feat")
    track(repo, "feat")
    code, lines = bulk(repo, capsys, "--apply")
    assert path.is_dir(), lines
    assert f"kept {path}: detached HEAD (no branch)" in lines, lines
    assert code == 1 and not merged.exists(), "a branch worktree is still handled beside it"
    assert not any(a[:2] == ["worktree", "remove"] and str(path) in a for a in repo.argv())


def test_a_run_with_no_detached_worktree_lists_none(repo, capsys):
    repo.branch("feat")
    track(repo, "feat")
    code, lines = bulk(repo, capsys, "--apply")
    assert code == 0 and not any("detached HEAD" in ln for ln in lines), lines


def test_a_branch_with_no_commits_off_integration_counts_as_merged(repo, capsys):
    path = repo.branch("fresh", commits=0, merge=False, push=False, ledger=False)
    track(repo, "fresh")
    code, lines = bulk(repo, capsys, "--apply")
    assert code == 0 and not path.exists(), lines


def test_no_upstream_is_kept_with_a_reason(repo, capsys):
    path = repo.branch("feat")  # pushed, but no upstream configured for it
    code, lines = bulk(repo, capsys, "--apply")
    assert code == 1 and path.is_dir(), lines
    assert kept(lines, "feat") and "no upstream" in kept(lines, "feat")[0], lines


def test_no_remote_at_all_is_kept_with_a_reason(repo, capsys):
    path = repo.branch("feat")
    track(repo, "feat")
    repo.git("remote", "remove", "origin")
    code, lines = bulk(repo, capsys, "--apply")
    assert code == 1 and path.is_dir(), lines
    assert kept(lines, "feat") and "no remote" in kept(lines, "feat")[0], lines


def test_a_tip_that_never_reached_the_remote_is_kept(repo, capsys):
    path = repo.branch("feat", push=False)
    track(repo, "feat")
    code, lines = bulk(repo, capsys, "--apply")
    assert code == 1 and path.is_dir(), lines
    assert kept(lines, "feat") and "remote" in kept(lines, "feat")[0], lines


def test_a_tip_on_the_remote_branch_only_counts_as_reached(repo, capsys):
    path = repo.branch("feat", push=False)  # merged into the local main, which is never pushed
    repo.git("push", "-q", "origin", "feat")
    track(repo, "feat")
    code, lines = bulk(repo, capsys, "--apply")
    assert code == 0 and not path.exists(), lines


def test_a_non_default_integration_branch_and_worktrees_dir(repo, capsys):
    repo.git("branch", "-m", "main", "trunk")
    repo.git("push", "-q", "origin", "trunk")
    repo.cfg["project"]["integration_branch"] = "trunk"
    repo.cfg["project"]["worktrees"] = str(repo.tmp / "elsewhere")  # outside the repo root
    path = repo.tmp / "elsewhere" / "feat"
    repo.git("worktree", "add", "-q", "-b", "feat", str(path), "trunk")
    (path / "f.txt").write_text("f\n")
    repo.git("add", "f.txt", cwd=path)
    repo.git("commit", "-q", "-m", "f", cwd=path)
    repo.git("merge", "-q", "--no-ff", "-m", "merge feat", "feat")
    repo.git("push", "-q", "origin", "trunk", "feat")
    track(repo, "feat")
    code, lines = bulk(repo, capsys, "--apply")
    assert code == 0 and not path.exists(), lines
    assert not any("trunk" in ln for ln in lines), lines


def test_a_remote_named_upstream_works(repo, capsys):
    path = repo.branch("feat")
    repo.git("remote", "rename", "origin", "upstream")
    track(repo, "feat", "upstream")
    assert repo.cfg["cleanup"]["remote"] == "origin"
    code, lines = bulk(repo, capsys, "--apply")
    assert code == 0 and not path.exists(), lines


def test_a_dirty_tree_is_kept_with_the_per_branch_reason(repo, capsys):
    path = repo.branch("feat")
    track(repo, "feat")
    (path / "feat-0.txt").write_text("changed\n")
    code, lines = bulk(repo, capsys, "--apply")
    assert code == 1 and path.is_dir(), lines
    assert kept(lines, "feat") and "tracked change" in kept(lines, "feat")[0], lines


def test_a_live_process_is_kept_with_the_per_branch_reason(repo, capsys):
    path = repo.branch("feat")
    track(repo, "feat")
    repo.add_proc(4242, "worker", cwd=path)
    code, lines = bulk(repo, capsys, "--apply")
    assert code == 1 and path.is_dir(), lines
    assert kept(lines, "feat") and "live process 4242" in kept(lines, "feat")[0], lines


def test_the_main_worktree_is_never_a_candidate(repo, capsys):
    repo.git("branch", "side", "main")
    repo.git("push", "-q", "origin", "side")
    track(repo, "side")
    repo.git("checkout", "-q", "side")  # the main worktree now holds a merged, pushed branch
    code, lines = bulk(repo, capsys, "--apply")
    assert code == 0 and repo.root.is_dir(), lines
    assert not any("side" in ln or str(repo.root) + " " in ln for ln in lines), lines
    assert not any(a[:2] == ["worktree", "remove"] for a in repo.argv())


def test_only_the_worktrees_of_other_branches_are_touched_by_one_run_each(repo, capsys):
    a = repo.branch("a1")
    b = repo.branch("b1")
    track(repo, "a1")
    track(repo, "b1")
    code, lines = bulk(repo, capsys, "--apply")
    assert code == 0 and not a.exists() and not b.exists(), lines
    assert sum(1 for ln in lines if ln.startswith("REMOVED ")) == 2, lines


@pytest.mark.parametrize("argv", [["--all-merged", "--branch", "x"], ["--branch", "x", "--all-merged"]])
def test_all_merged_is_exclusive_with_branch(repo, capsys, argv):
    repo.branch("x")
    assert cleanup.main(argv, ctx_of(repo)) == 64
    assert "usage" in capsys.readouterr().err
    assert not any(a[:2] == ["worktree", "remove"] for a in repo.argv())
