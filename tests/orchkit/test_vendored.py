"""Tests for the report-only `vendored` sweep check: a package-signature scan for stray copies of orchkit."""

import os
import subprocess

import pytest

from orchkit import config
from orchkit.checks import vendored

T0 = 1_800_000_000.0
SIG = ("cli.py", "__init__.py", "__main__.py")


def git(repo, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
        cwd=repo, check=True, capture_output=True,
    )


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHKIT_NOW", str(T0))
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    cfg = config.defaults()

    class World:
        pass

    w = World()
    w.repo, w.cfg = repo, cfg
    w.ctx = {"cfg": cfg, "repo_root": repo, "state_dir": tmp_path / "state", "meta": {}, "remaining": lambda: 100.0}

    def put(rel, text="x", track=True):
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        if track:
            git(repo, "add", rel)
        return p

    def package(rel, track=True):
        for name in SIG:
            put(f"{rel}/{name}", track=track)

    def commit():
        git(repo, "commit", "-q", "--allow-empty", "-m", "c")

    w.put, w.package, w.commit = put, package, commit
    return w


def test_vendored_flags_tracked_tools_orchkit(world):
    world.put("tools/orchkit/notes.txt")
    world.commit()
    found = vendored.run(world.ctx)
    assert list(found) == ["tools/orchkit"]
    assert found["tools/orchkit"] == "copy of orchkit; delete it and call orchkit"


def test_vendored_flags_tracked_signature_copy_anywhere(world):
    world.package("vendor/deep/orchkit")
    world.commit()
    assert list(vendored.run(world.ctx)) == ["vendor/deep/orchkit"]


def test_vendored_reports_a_nested_copy_once(world):
    world.package("tools/orchkit/orchkit")  # tools/orchkit holds a package named orchkit: one copy to delete
    world.commit()
    assert list(vendored.run(world.ctx)) == ["tools/orchkit"]


def test_vendored_flags_scratch_copy_without_marker(world):
    world.package(".scratch/old/orchkit", track=False)  # untracked, and no VENDORED.md anywhere
    world.commit()
    found = vendored.run(world.ctx)
    assert list(found) == [".scratch/old/orchkit"]


def test_vendored_scratch_walk_stops_at_depth_4(world):
    world.package(".scratch/a/b/c/d/orchkit", track=False)  # the orchkit dir is 5 below the repo, 5 deep in .scratch
    world.package(".scratch/a/b/c/orchkit", track=False)
    world.commit()
    assert list(vendored.run(world.ctx)) == [".scratch/a/b/c/orchkit"]


def test_vendored_exempts_plugin_package(world):
    world.put("plugins/supespec/.claude-plugin/plugin.json")
    world.package("plugins/supespec/orchkit")
    world.commit()
    assert vendored.run(world.ctx) == {}


def test_vendored_ignores_state_dir_named_orchkit(world):
    world.put("state/orchkit/sweep.json")
    world.put(".scratch/x/orchkit/ledger.jsonl", track=False)
    for name in SIG[:2]:  # two of the three files is not the package
        world.put(f"state/orchkit/{name}")
    world.commit()
    assert vendored.run(world.ctx) == {}


def test_vendored_scans_other_worktrees(world, tmp_path):
    world.put("a.txt")
    world.commit()
    wt = tmp_path / "wt"
    git(world.repo, "worktree", "add", "-q", str(wt), "-b", "side")
    (wt / "tools" / "orchkit").mkdir(parents=True)
    (wt / "tools" / "orchkit" / "x").write_text("1")
    git(wt, "add", "tools/orchkit/x")
    git(wt, "commit", "-q", "-m", "w")
    found = vendored.run(world.ctx)
    assert list(found) == [os.path.join(str(wt), "tools/orchkit")]


def test_vendored_partial_when_budget_runs_out(world):
    world.put("tools/orchkit/notes.txt")
    world.commit()
    world.ctx["remaining"] = lambda: vendored.RESERVE_S
    found = vendored.run(world.ctx)
    assert found.get("+partial") == "vendored: partial scan"
    assert "tools/orchkit" not in found
    assert "vendored" not in world.ctx["meta"]  # a partial scan is not cached as complete


def test_vendored_partial_when_budget_runs_out_inside_the_scratch_walk(world):
    world.package(".scratch/a/orchkit", track=False)
    world.commit()
    calls = []

    def remaining():  # enough for the worktree list and `git ls-files`, gone once the scratch walk is under way
        calls.append(1)
        return 100.0 if len(calls) <= 3 else vendored.RESERVE_S

    world.ctx["remaining"] = remaining
    found = vendored.run(world.ctx)
    assert found.get("+partial") == "vendored: partial scan"
    assert ".scratch/a/orchkit" not in found
    assert "vendored" not in world.ctx["meta"]


def test_vendored_reuses_result_within_disk_check_min(world):
    world.put("tools/orchkit/notes.txt")
    world.commit()
    first = vendored.run(world.ctx)
    assert world.ctx["meta"].get("vendored", {}).get("findings") == first
    world.ctx["remaining"] = lambda: 0.0  # a rescan would be partial; the cached answer is returned instead
    assert vendored.run(world.ctx) == first
    monkey_now = T0 + world.cfg["sweep"]["disk_check_min"] * 60 + 1
    os.environ["ORCHKIT_NOW"] = str(monkey_now)
    try:
        assert "+partial" in vendored.run(world.ctx)  # cache expired: scanned again, and the budget is out
    finally:
        os.environ["ORCHKIT_NOW"] = str(T0)
