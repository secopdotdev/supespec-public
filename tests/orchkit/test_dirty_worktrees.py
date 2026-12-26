import os
import subprocess

import pytest
from procfs import FakeProc

from orchkit import config, paths
from orchkit.checks import dirty_worktrees


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
                   cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def world(tmp_path, monkeypatch):
    fake = FakeProc(tmp_path / "proc")
    monkeypatch.setenv("ORCHKIT_PROC_DIR", str(fake.root))
    monkeypatch.setenv("ORCHKIT_NOW", str(fake.now))
    repo = tmp_path / "repo"
    (repo / ".claude" / "worktrees").mkdir(parents=True)
    wt = repo / ".claude" / "worktrees" / "wt-a"
    wt.mkdir()
    git(wt, "init", "-q")
    (wt / "tracked.txt").write_text("one\n")
    git(wt, "add", "tracked.txt")
    git(wt, "commit", "-q", "-m", "init")

    class World:
        pass

    w = World()
    w.proc, w.repo, w.wt = fake, repo, wt
    w.ctx = {"cfg": config.defaults(), "repo_root": repo, "state_dir": tmp_path / "state", "meta": {},
             "remaining": lambda: 100.0}
    return w


def age(path, minutes):
    """Set the file's mtime `minutes` before the check's clock (ORCHKIT_NOW)."""
    when = paths.now() - minutes * 60
    os.utime(path, (when, when))


def dirty(wt, n=2, minutes=120):
    for i in range(n):
        (wt / f"new{i}.txt").write_text("x\n")
        age(wt / f"new{i}.txt", minutes)


def test_clean_worktree_has_no_finding(world):
    assert dirty_worktrees.run(world.ctx) == {}


def test_dirty_with_live_process_has_no_finding(world):
    dirty(world.wt)
    world.proc.add(77, argv=("claude",), cwd=world.wt)
    assert dirty_worktrees.run(world.ctx) == {}


def test_process_in_subdirectory_counts_as_live(world):
    dirty(world.wt)
    (world.wt / "sub").mkdir()
    world.proc.add(78, argv=("claude",), cwd=world.wt / "sub")
    assert dirty_worktrees.run(world.ctx) == {}


def test_dirty_without_process_gives_one_finding_with_path_and_count(world):
    dirty(world.wt, 3)
    world.proc.add(79, argv=("claude",), cwd=world.repo)  # elsewhere: not live for the worktree
    got = dirty_worktrees.run(world.ctx)
    assert list(got) == [str(world.wt)]
    assert str(world.wt) in got[str(world.wt)] and "3 changed files" in got[str(world.wt)]


def test_apply_leaves_files_unchanged(world):
    # The sweep has no --apply; the nearest switch is [safety.apply]. Turn every verb on: the check still only reports.
    world.ctx["cfg"]["safety"]["apply"] = {"cleanup": True, "post_merge": True, "super_stop": True}
    dirty(world.wt)
    snap = lambda: sorted((p.name, p.read_text()) for p in world.wt.iterdir() if p.is_file())
    status = lambda: subprocess.run(["git", "--no-optional-locks", "status", "--porcelain"], cwd=world.wt,
                                    capture_output=True, text=True).stdout
    index = world.wt / ".git" / "index"
    os.utime(world.wt / "tracked.txt", (1_000_000, 1_000_000))  # stale stat data: a plain `git status` would rewrite the index
    before_files, before_index, before_status = snap(), index.read_bytes(), status()
    assert len(dirty_worktrees.run(world.ctx)) == 1
    assert snap() == before_files and index.read_bytes() == before_index
    assert status() == before_status


def test_process_in_sibling_with_shared_prefix_is_not_live(world):
    dirty(world.wt)
    sibling = world.wt.parent / (world.wt.name + "-2")
    sibling.mkdir()
    world.proc.add(80, argv=("claude",), cwd=sibling)
    assert list(dirty_worktrees.run(world.ctx)) == [str(world.wt)]


def test_dirty_sibling_is_reported_when_only_the_other_has_a_process(world):
    sibling = world.wt.parent / (world.wt.name + "-2")
    sibling.mkdir()
    git(sibling, "init", "-q")
    (sibling / "new.txt").write_text("x\n")
    age(sibling / "new.txt", 120)
    world.proc.add(81, argv=("claude",), cwd=world.wt)  # the first is clean and live; the sibling is dirty with none
    assert list(dirty_worktrees.run(world.ctx)) == [str(sibling)]


def test_worktree_reached_through_a_symlinked_repo_root_counts_as_live(world, tmp_path):
    dirty(world.wt)
    link = tmp_path / "repo-link"
    link.symlink_to(world.repo)
    world.ctx["repo_root"] = link  # the kernel reports the real path as a process cwd
    world.proc.add(82, argv=("claude",), cwd=world.wt)
    assert dirty_worktrees.run(world.ctx) == {}


def test_plain_directory_without_git_is_skipped(world):
    (world.wt.parent / "plain").mkdir()
    assert dirty_worktrees.run(world.ctx) == {}


def test_untracked_directory_counts_each_file(world):
    (world.wt / "d").mkdir()
    for i in range(5):
        (world.wt / "d" / f"f{i}").write_text("x")
        age(world.wt / "d" / f"f{i}", 120)
    assert "5 changed files" in dirty_worktrees.run(world.ctx)[str(world.wt)]


def test_recent_change_with_no_cwd_process_is_a_live_subagent_not_abandoned(world):
    # A Claude Code subagent runs inside its parent process: no process has the worktree as its cwd,
    # but its files were just written. The check stays silent.
    dirty(world.wt, 3, minutes=2)
    assert dirty_worktrees.run(world.ctx) == {}


def test_one_recent_file_among_old_ones_keeps_the_worktree_unreported(world):
    dirty(world.wt, 3)
    age(world.wt / "new1.txt", 1)
    assert dirty_worktrees.run(world.ctx) == {}


def test_a_recently_edited_tracked_file_counts_as_recent(world):
    dirty(world.wt, 1)
    (world.wt / "tracked.txt").write_text("two\n")
    age(world.wt / "tracked.txt", 5)
    assert dirty_worktrees.run(world.ctx) == {}


def test_the_quiet_window_is_stale_output_min_minutes(world):
    world.ctx["cfg"]["sweep"]["stale_output_min"] = 10
    dirty(world.wt, 2, minutes=10)  # exactly at the edge is still recent
    assert dirty_worktrees.run(world.ctx) == {}
    for name in ("new0.txt", "new1.txt"):
        age(world.wt / name, 10 + 1 / 60)  # one second past the window
    got = dirty_worktrees.run(world.ctx)
    assert list(got) == [str(world.wt)] and "quiet" in got[str(world.wt)]


def test_a_fresh_deletion_only_worktree_is_not_reported(world):
    (world.wt / "tracked.txt").unlink()  # a deleted file has no mtime: its directory's mtime says when it went
    assert dirty_worktrees.run(world.ctx) == {}


def test_an_old_deletion_only_worktree_is_reported(world):
    (world.wt / "tracked.txt").unlink()
    age(world.wt, 120)
    got = dirty_worktrees.run(world.ctx)
    assert list(got) == [str(world.wt)] and "1 changed file," in got[str(world.wt)]


def test_a_process_inside_still_hides_an_old_dirty_worktree(world):
    dirty(world.wt, 2, minutes=600)
    world.proc.add(90, argv=("claude",), cwd=world.wt)
    assert dirty_worktrees.run(world.ctx) == {}


def test_finding_text_says_in_process_subagents_are_invisible(world):
    dirty(world.wt, 2)
    text = dirty_worktrees.run(world.ctx)[str(world.wt)]
    assert "no process cwd inside" in text and "no change in the last 30 min" in text
    assert "no live" not in text  # the old text claimed a liveness the check cannot see


def test_one_unreadable_worktree_is_its_own_finding_and_keeps_the_others(world):
    dirty(world.wt, 2)
    broken = world.wt.parent / "wt-broken"
    broken.mkdir()
    (broken / ".git").write_text("gitdir: /nonexistent/admin/dir\n")
    got = dirty_worktrees.run(world.ctx)
    assert set(got) == {str(world.wt), str(broken)}
    assert "unreadable" in got[str(broken)] and "2 changed files" in got[str(world.wt)]
