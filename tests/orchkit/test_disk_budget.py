"""Tests for the report-only `disk_budget` sweep check (spec 2026-11-22-orchkit-disk-budget).

The check measures in GB = 1024**3 bytes. These tests patch the module constant `disk_budget.GB` to 1 MiB so a
"GB" in a finding costs a megabyte of fixture; the check must read `GB` at call time (not copy it at import).
The time cap is driven through the module-level `disk_budget.clock()` and a wrapped `os.walk`.
"""

import json
import os
import re
import shutil
import subprocess

import pytest

from orchkit import config, paths
from orchkit.checks import disk_budget
from orchkit import sweep

MIB = 1024 * 1024
T0 = 1_800_000_000.0


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(disk_budget, "GB", MIB)  # one "GB" is one MiB in these tests
    monkeypatch.setenv("ORCHKIT_NOW", str(T0))
    repo = tmp_path / "repo"
    repo.mkdir()
    cfg = config.defaults()
    cfg["sweep"]["scratch_budget_gb"] = 4
    cfg["sweep"]["repo_budget_gb"] = 0  # tests that want the total finding set it

    class World:
        pass

    w = World()
    w.repo, w.cfg, w.tmp = repo, cfg, tmp_path
    w.ctx = {"cfg": cfg, "repo_root": repo, "state_dir": tmp_path / "state", "meta": {},
             "remaining": lambda: 100.0}
    return w


def blob(path, mib):
    """A file of `mib` MiB of real (non-sparse) bytes; parents are created."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(os.urandom(1024) * (1024 * mib))
    return path


def tree_snapshot(root):
    found = []
    for dirpath, dirs, files in os.walk(root):
        for name in sorted(dirs + files):
            p = os.path.join(dirpath, name)
            st = os.lstat(p)
            found.append((os.path.relpath(p, root), st.st_size, st.st_mtime_ns))
    return sorted(found)


def gb_of(text, label):
    """The first number before ' GB' after `label`, as a float."""
    m = re.search(re.escape(label) + r"\s*(?:at least )?(\d+(?:\.\d+)?) GB", text)
    assert m, (label, text)
    return float(m.group(1))


# ---- under budget, finding shape --------------------------------------------------------------------

def test_empty_repo_has_no_findings_and_stores_meta(world):
    assert disk_budget.run(world.ctx) == {}
    assert isinstance(world.ctx["meta"]["disk_budget"], dict)


def test_under_every_budget_gives_no_findings(world):
    world.cfg["sweep"]["scratch_budget_gb"] = 5
    world.cfg["sweep"]["repo_budget_gb"] = 15
    blob(world.repo / ".scratch" / "a" / "f", 3)
    blob(world.repo / "tmp" / "f", 2)
    assert disk_budget.run(world.ctx) == {}


def test_over_budget_path_finding_has_relative_path_size_budget_and_largest_children(world):
    blob(world.repo / ".scratch" / "big", 5)
    blob(world.repo / ".scratch" / "small", 1)
    got = disk_budget.run(world.ctx)
    assert list(got) == [".scratch"]
    text = got[".scratch"]
    m = re.fullmatch(r"\.scratch: (\d+\.\d) GB, over the 4 GB scratch budget; largest: (.+)", text)
    assert m, text
    assert abs(float(m.group(1)) - 6.0) < 0.1
    largest = m.group(2)
    assert largest.index("big") < largest.index("small")  # largest first
    assert abs(gb_of(largest, "big") - 5.0) < 0.1 and abs(gb_of(largest, "small") - 1.0) < 0.1


def test_finding_names_at_most_three_largest_children_biggest_first(world):
    for name, mib in {"tiny": 1, "small": 2, "medium": 3, "large": 4, "huge": 5}.items():
        blob(world.repo / ".scratch" / name / "f", mib)
    text = disk_budget.run(world.ctx)[".scratch"]
    largest = text.split("largest:", 1)[1]
    assert "tiny" not in largest and "small" not in largest
    assert largest.index("huge") < largest.index("large") < largest.index("medium")
    assert abs(gb_of(largest, "huge") - 5.0) < 0.1
    assert abs(gb_of(largest, "large") - 4.0) < 0.1
    assert abs(gb_of(largest, "medium") - 3.0) < 0.1
    assert "unreadable" not in text and "at least" not in text


def test_each_over_budget_path_is_its_own_finding_keyed_by_relative_path(world):
    blob(world.repo / ".scratch" / "f", 5)
    blob(world.repo / ".claude" / "worktrees" / "wt-a" / "f", 5)
    blob(world.repo / "tmp" / "f", 1)  # under budget
    got = disk_budget.run(world.ctx)
    assert set(got) == {".scratch", ".claude/worktrees"}
    assert got[".claude/worktrees"].startswith(".claude/worktrees: ")


def test_budget_paths_setting_selects_the_measured_paths(world):
    world.cfg["sweep"]["budget_paths"] = ["cache/*"]
    blob(world.repo / "cache" / "one" / "f", 5)
    blob(world.repo / ".scratch" / "f", 5)  # not a budget path any more
    assert set(disk_budget.run(world.ctx)) == {"cache/one"}


def test_a_file_matching_a_budget_path_is_ignored(world):
    blob(world.repo / "tmp", 6)  # `tmp` is a file, not a directory
    assert disk_budget.run(world.ctx) == {}


# ---- total finding, zero disables -------------------------------------------------------------------

def test_total_finding_when_paths_together_exceed_the_repo_budget(world):
    world.cfg["sweep"]["repo_budget_gb"] = 5
    blob(world.repo / ".scratch" / "f", 3)  # each under the 4 budget, together 6 over 5
    blob(world.repo / "tmp" / "f", 3)
    got = disk_budget.run(world.ctx)
    assert list(got) == ["/total"]
    m = re.fullmatch(r"budget paths total (\d+\.\d) GB, over the 5 GB repo budget", got["/total"])
    assert m, got["/total"]
    assert abs(float(m.group(1)) - 6.0) < 0.1


def test_path_and_total_findings_can_both_be_reported(world):
    world.cfg["sweep"]["repo_budget_gb"] = 5
    blob(world.repo / ".scratch" / "f", 5)
    blob(world.repo / "tmp" / "f", 2)
    assert set(disk_budget.run(world.ctx)) == {".scratch", "/total"}


def test_zero_scratch_budget_disables_the_per_path_finding_only(world):
    world.cfg["sweep"]["scratch_budget_gb"] = 0
    world.cfg["sweep"]["repo_budget_gb"] = 5
    blob(world.repo / ".scratch" / "f", 7)
    assert list(disk_budget.run(world.ctx)) == ["/total"]


def test_zero_repo_budget_disables_the_total_finding_only(world):
    world.cfg["sweep"]["repo_budget_gb"] = 0
    blob(world.repo / ".scratch" / "f", 3)
    blob(world.repo / "tmp" / "f", 3)
    blob(world.repo / ".superpowers" / "f", 5)
    assert list(disk_budget.run(world.ctx)) == [".superpowers"]


def test_both_budgets_zero_report_nothing(world):
    world.cfg["sweep"]["scratch_budget_gb"] = 0
    world.cfg["sweep"]["repo_budget_gb"] = 0
    blob(world.repo / ".scratch" / "f", 9)
    assert disk_budget.run(world.ctx) == {}


# ---- what is counted --------------------------------------------------------------------------------

def test_nested_match_is_counted_once_under_the_outer_path(world):
    world.cfg["sweep"]["scratch_budget_gb"] = 2
    world.cfg["sweep"]["repo_budget_gb"] = 8  # one copy (6) is under it; a double count (12) is over
    blob(world.repo / ".claude" / "worktrees" / "x" / ".scratch" / "f", 6)
    got = disk_budget.run(world.ctx)
    assert list(got) == [".claude/worktrees"]  # no ".claude/worktrees/x/.scratch" finding, no total
    assert abs(gb_of(got[".claude/worktrees"], ".claude/worktrees:") - 6.0) < 0.1


def test_symlink_inside_a_budget_path_is_not_followed(world):
    outside = world.tmp / "outside"
    blob(outside / "huge", 9)
    (world.repo / ".scratch").mkdir()
    (world.repo / ".scratch" / "link").symlink_to(outside)
    blob(world.repo / ".scratch" / "f", 1)
    assert disk_budget.run(world.ctx) == {}


def test_budget_path_that_is_a_symlink_out_of_the_repo_is_skipped(world):
    outside = world.tmp / "outside"
    blob(outside / "huge", 9)
    (world.repo / "tmp").symlink_to(outside)
    world.cfg["sweep"]["repo_budget_gb"] = 1
    assert disk_budget.run(world.ctx) == {}


def test_hard_links_are_counted_once(world):
    world.cfg["sweep"]["scratch_budget_gb"] = 10  # one copy (6) is under; three counted separately (18) is over
    first = blob(world.repo / ".scratch" / "a", 6)
    os.link(first, world.repo / ".scratch" / "b")
    (world.repo / ".scratch" / "sub").mkdir()
    os.link(first, world.repo / ".scratch" / "sub" / "c")
    assert disk_budget.run(world.ctx) == {}
    world.cfg["sweep"]["scratch_budget_gb"] = 4
    got = disk_budget.run({**world.ctx, "meta": {}})
    assert abs(gb_of(got[".scratch"], ".scratch:") - 6.0) < 0.1


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a mode-000 directory")
def test_unreadable_directory_is_counted_and_suffixed(world):
    blob(world.repo / ".scratch" / "f", 5)
    locked = world.repo / ".scratch" / "locked"
    blob(locked / "hidden", 1)
    locked.chmod(0)
    try:
        got = disk_budget.run(world.ctx)
    finally:
        locked.chmod(0o755)
    assert got[".scratch"].endswith(" (1 unreadable)"), got[".scratch"]


def test_a_fully_readable_tree_has_no_unreadable_suffix(world):
    blob(world.repo / ".scratch" / "f", 5)
    assert "unreadable" not in disk_budget.run(world.ctx)[".scratch"]


# ---- time cap ---------------------------------------------------------------------------------------

@pytest.fixture
def slow_walk(world, monkeypatch):
    """Over-budget `.scratch` (a big file at its top, a subdirectory after it) and a second budget path.
    The clock reads 0 until the walk of `.scratch` has handed back its first directory, then `after`."""
    blob(world.repo / ".scratch" / "big", 6)
    blob(world.repo / ".scratch" / "sub" / "f", 1)
    blob(world.repo / "tmp" / "f", 1)
    scratch = os.path.realpath(world.repo / ".scratch")
    state = {"after": 0.0, "late": False}
    real_walk = os.walk

    def walk(top, *args, **kwargs):
        gen = real_walk(top, *args, **kwargs)
        if os.path.realpath(top) != scratch:
            yield from gen
            return
        for i, item in enumerate(gen):
            yield item
            if i == 0:
                state["late"] = True  # the consumer has finished the top directory and asked for more

    monkeypatch.setattr(os, "walk", walk)
    monkeypatch.setattr(disk_budget, "clock", lambda: state["after"] if state["late"] else 0.0)
    return state


def test_time_cap_hit_reports_an_over_budget_path_as_at_least(world, slow_walk):
    slow_walk["after"] = 100.0  # far past the 30 s cap
    world.cfg["sweep"]["repo_budget_gb"] = 2
    got = disk_budget.run(world.ctx)
    assert re.search(r"^\.scratch: at least \d+\.\d GB, over the 4 GB scratch budget", got[".scratch"]), got
    assert re.search(r"budget paths total at least \d+\.\d GB, over the 2 GB repo budget", got["/total"]), got


def test_time_cap_not_reached_keeps_exact_wording(world, slow_walk):
    slow_walk["after"] = 29.0  # inside the 30 s cap
    got = disk_budget.run(world.ctx)
    assert re.search(r"^\.scratch: \d+\.\d GB, over", got[".scratch"]), got
    assert "at least" not in got[".scratch"]
    assert abs(gb_of(got[".scratch"], ".scratch:") - 7.0) < 0.2  # the whole tree was measured


@pytest.fixture
def stepping(world, monkeypatch):
    """A fake clock that moves by `step` seconds each time the consumer finishes a directory of the walk.
    `walked` lists the walk tops in call order."""
    state = {"t": 0.0, "step": 0.0, "walked": []}
    real_walk = os.walk

    def walk(top, *args, **kwargs):
        state["walked"].append(os.path.relpath(top, world.repo.resolve()))
        for item in real_walk(top, *args, **kwargs):
            yield item
            state["t"] += state["step"]

    monkeypatch.setattr(os, "walk", walk)
    monkeypatch.setattr(disk_budget, "clock", lambda: state["t"])
    return state


def test_cap_clock_runs_over_the_whole_check_not_per_path(world, stepping):  # kills: timer restarted per path
    stepping["step"] = 20.0
    blob(world.repo / ".scratch" / "f", 1)  # one directory: the clock reaches 20 s, inside the cap
    blob(world.repo / "tmp" / "big", 5)
    blob(world.repo / "tmp" / "sub" / "f", 1)  # a second directory: at 40 s the whole check is over 30 s
    got = disk_budget.run(world.ctx)
    assert re.search(r"^tmp: at least \d+\.\d GB, over the 4 GB", got["tmp"]), got
    assert got["/unmeasured"] == "disk budget not fully measured (time cap): tmp not measured"


def test_no_later_path_is_walked_after_the_cap(world, stepping):  # kills: later paths walked after the cap
    stepping["step"] = 100.0
    blob(world.repo / ".scratch" / "big", 5)
    blob(world.repo / ".scratch" / "sub" / "f", 1)
    blob(world.repo / "tmp" / "f", 1)
    got = disk_budget.run(world.ctx)
    assert stepping["walked"] == [".scratch"]
    assert got[".scratch"].startswith(".scratch: at least ")
    assert got["/unmeasured"] == "disk budget not fully measured (time cap): .scratch, tmp not measured"


def test_capped_run_with_nothing_over_budget_still_names_the_unmeasured_paths(world, stepping):
    stepping["step"] = 100.0
    world.cfg["sweep"]["scratch_budget_gb"] = 50
    blob(world.repo / ".claude" / "worktrees" / "a" / "f", 1)
    blob(world.repo / ".claude" / "worktrees" / "b" / "f", 1)
    blob(world.repo / ".scratch" / "f", 9)
    got = disk_budget.run(world.ctx)
    assert got == {"/unmeasured": "disk budget not fully measured (time cap): .claude/worktrees, .scratch not measured"}


def test_a_fully_measured_run_has_no_unmeasured_finding(world, stepping):
    stepping["step"] = 1.0
    blob(world.repo / ".scratch" / "a" / "f", 1)
    blob(world.repo / "tmp" / "f", 1)
    assert disk_budget.run(world.ctx) == {}


def test_cap_is_the_smaller_of_30_s_and_what_the_sweep_budget_allows(world, stepping):
    stepping["step"] = 10.0  # 10 s per directory
    world.cfg["sweep"]["scratch_budget_gb"] = 1
    world.ctx["remaining"] = lambda: disk_budget.RESERVE_S + 14.0  # leaves 14 s for the check: the third directory is too late
    assert disk_budget.RESERVE_S >= 16  # the idle probe's TIMEOUT_S + 1
    for name in ("a", "b", "c", "d"):
        blob(world.repo / ".scratch" / name / "f", 2)
    got = disk_budget.run(world.ctx)
    assert got[".scratch"].startswith(".scratch: at least "), got
    assert got["/unmeasured"].endswith(".scratch not measured")
    assert stepping["walked"] == [".scratch"]
    # with the whole 100 s left the same tree is measured in full by a 30 s cap only if it fits: 5 dirs = 40 s
    stepping["t"] = 0.0
    world.ctx["remaining"] = lambda: 1000.0
    assert "at least" in disk_budget.run({**world.ctx, "meta": {}})[".scratch"]  # the 30 s cap still applies


def test_no_room_in_the_sweep_budget_skips_the_walk_and_keeps_known_findings(world, monkeypatch):
    blob(world.repo / ".scratch" / "f", 6)
    first = disk_budget.run(world.ctx)
    assert list(first) == [".scratch"]
    monkeypatch.setenv("ORCHKIT_NOW", str(T0 + 61 * 60))  # the interval is over: a measurement is due
    monkeypatch.setattr(os, "walk", lambda *a, **k: pytest.fail("walked with no budget left"))
    world.ctx["remaining"] = lambda: 5.0  # less than the idle probe's reserve
    got = disk_budget.run(world.ctx)
    assert got[".scratch"] == first[".scratch"]
    assert "/unmeasured" in got and ".scratch" in got["/unmeasured"]
    assert world.ctx["meta"]["disk_budget"]["measured"] == T0  # not counted as a measurement: next sweep retries


def test_no_room_and_no_previous_findings_still_says_unmeasured(world, monkeypatch):
    blob(world.repo / ".scratch" / "f", 6)
    monkeypatch.setattr(os, "walk", lambda *a, **k: pytest.fail("walked with no budget left"))
    world.ctx["remaining"] = lambda: 0.0
    assert disk_budget.run(world.ctx) == {
        "/unmeasured": "disk budget not fully measured (time cap): .scratch not measured"}


def test_the_cap_is_checked_inside_a_large_directory(world, stepping, monkeypatch):
    monkeypatch.setattr(disk_budget, "ENTRIES_PER_CHECK", 10)
    ticks = iter(range(0, 10_000, 5))  # every clock read is 5 s later than the last
    monkeypatch.setattr(disk_budget, "clock", lambda: float(next(ticks)))
    for i in range(200):
        (world.repo / ".scratch").mkdir(exist_ok=True)
        (world.repo / ".scratch" / f"f{i:03}").write_bytes(os.urandom(1024))
    world.cfg["sweep"]["scratch_budget_gb"] = 0
    world.cfg["sweep"]["repo_budget_gb"] = 0
    res = disk_budget._measure(os.path.realpath(world.repo / ".scratch"), set(), disk_budget.clock(), 30)
    assert res["capped"]
    assert res["bytes"] < 150 * 4096  # about 70 of the 200 one-block files, not all of them


def test_files_on_another_filesystem_are_pruned(world, monkeypatch):  # kills: no st_dev pruning
    blob(world.repo / ".scratch" / "here" / "f", 5)
    blob(world.repo / ".scratch" / "mounted" / "f", 5)
    mounted = os.path.realpath(world.repo / ".scratch" / "mounted")
    real_lstat = os.lstat

    class Other:
        def __init__(self, st):
            self._st = st
            self.st_dev = st.st_dev + 1

        def __getattr__(self, name):
            return getattr(self._st, name)

    def lstat(path, *a, **k):
        st = real_lstat(path, *a, **k)
        return Other(st) if str(path) == mounted else st

    monkeypatch.setattr(os, "lstat", lstat)
    res = disk_budget._measure(os.path.realpath(world.repo / ".scratch"), set(), disk_budget.clock(), 30)
    assert "mounted" not in res["children"]
    assert abs(res["children"]["here"] / MIB - 5.0) < 0.1
    assert res["bytes"] < 6 * MIB


def test_sparse_file_counts_disk_blocks_not_apparent_size(world):  # kills: st_size instead of st_blocks
    (world.repo / ".scratch").mkdir()
    with open(world.repo / ".scratch" / "sparse", "wb") as fh:
        fh.truncate(50 * MIB)
    st = os.lstat(world.repo / ".scratch" / "sparse")
    if st.st_blocks * 512 >= MIB:
        pytest.skip("filesystem allocates sparse files")
    assert disk_budget.run(world.ctx) == {}  # 50 "GB" apparent, about 0 on disk, budget 4


def test_every_directory_counts_its_own_blocks(world):  # compared with `du -x -B1`
    du = shutil.which("du")
    if du is None:
        pytest.skip("no du")
    top = world.repo / ".scratch"
    for i in range(300):
        (top / "child" / f"d{i}" / "deeper").mkdir(parents=True)
    blob(top / "child" / "file", 1)
    res = disk_budget._measure(os.path.realpath(top), set(), disk_budget.clock(), 30)
    out = subprocess.run([du, "-s", "-x", "-B1", str(top)], capture_output=True, text=True, check=True).stdout
    expected = int(out.split()[0])
    assert abs(res["bytes"] - expected) <= expected * 0.001, (res["bytes"], expected)
    assert res["children"]["child"] == res["bytes"] - os.lstat(top).st_blocks * 512


def test_only_multiply_linked_files_are_tracked_for_double_counting(world):
    blob(world.repo / ".scratch" / "single", 1)
    blob(world.repo / ".scratch" / "d" / "f", 1)
    first = blob(world.repo / ".scratch" / "linked", 1)
    os.link(first, world.repo / ".scratch" / "linked2")
    seen = set()
    disk_budget._measure(os.path.realpath(world.repo / ".scratch"), seen, disk_budget.clock(), 30)
    assert len(seen) == 1  # the one inode with two links; unlinked files and directories are not remembered


def test_a_match_nested_in_another_configured_match_is_counted_only_under_the_outer_one(world):
    world.cfg["sweep"]["scratch_budget_gb"] = 2
    world.cfg["sweep"]["repo_budget_gb"] = 8  # one copy (6) is under it; counted twice (12) is over
    world.cfg["sweep"]["budget_paths"] = [".claude/worktrees", ".claude/worktrees/x/.scratch"]
    blob(world.repo / ".claude" / "worktrees" / "x" / ".scratch" / "f", 6)
    got = disk_budget.run(world.ctx)
    assert list(got) == [".claude/worktrees"]  # no finding for the inner path, no total


# ---- caching with disk_check_min -------------------------------------------------------------------

def test_second_run_inside_the_interval_returns_previous_findings_without_walking(world, monkeypatch):
    world.cfg["sweep"]["disk_check_min"] = 60
    big = blob(world.repo / ".scratch" / "f", 6)
    first = disk_budget.run(world.ctx)
    assert list(first) == [".scratch"]
    big.unlink()  # a re-walk would now find nothing
    monkeypatch.setenv("ORCHKIT_NOW", str(T0 + 59 * 60))
    assert disk_budget.run(world.ctx) == first


def test_cached_run_does_not_walk_at_all(world, monkeypatch):
    world.cfg["sweep"]["disk_check_min"] = 60
    blob(world.repo / ".scratch" / "f", 6)
    first = disk_budget.run(world.ctx)
    monkeypatch.setenv("ORCHKIT_NOW", str(T0 + 10 * 60))

    def boom(*a, **k):
        raise AssertionError("os.walk called inside the interval")

    monkeypatch.setattr(os, "walk", boom)
    assert disk_budget.run(world.ctx) == first


def test_run_after_the_interval_measures_again(world, monkeypatch):
    world.cfg["sweep"]["disk_check_min"] = 60
    big = blob(world.repo / ".scratch" / "f", 6)
    assert list(disk_budget.run(world.ctx)) == [".scratch"]
    big.unlink()
    monkeypatch.setenv("ORCHKIT_NOW", str(T0 + 61 * 60))
    assert disk_budget.run(world.ctx) == {}
    assert paths.now() == T0 + 61 * 60


def test_remeasure_picks_up_growth_and_restarts_the_interval(world, monkeypatch):
    world.cfg["sweep"]["disk_check_min"] = 60
    assert disk_budget.run(world.ctx) == {}
    blob(world.repo / ".scratch" / "f", 6)
    monkeypatch.setenv("ORCHKIT_NOW", str(T0 + 30 * 60))
    assert disk_budget.run(world.ctx) == {}  # still cached
    monkeypatch.setenv("ORCHKIT_NOW", str(T0 + 61 * 60))
    assert list(disk_budget.run(world.ctx)) == [".scratch"]
    (world.repo / ".scratch" / "f").unlink()
    monkeypatch.setenv("ORCHKIT_NOW", str(T0 + 100 * 60))  # 39 min after the second measurement
    assert list(disk_budget.run(world.ctx)) == [".scratch"]  # the interval counts from the last measurement


def test_results_and_measure_time_live_in_meta_and_survive_json(world):
    blob(world.repo / ".scratch" / "f", 6)
    disk_budget.run(world.ctx)
    stored = world.ctx["meta"]["disk_budget"]
    assert set(world.ctx["meta"]) == {"disk_budget"}
    assert json.loads(json.dumps(world.ctx["meta"])) == world.ctx["meta"]
    assert str(T0) in json.dumps(stored) or str(int(T0)) in json.dumps(stored)  # the measure time is kept
    # a fresh meta (new sweep state) has no cache: it measures
    assert list(disk_budget.run({**world.ctx, "meta": {}})) == [".scratch"]


def test_a_persisted_meta_round_trip_still_serves_the_cache(world, monkeypatch):
    world.cfg["sweep"]["disk_check_min"] = 60
    big = blob(world.repo / ".scratch" / "f", 6)
    first = disk_budget.run(world.ctx)
    reloaded = json.loads(json.dumps(world.ctx["meta"]))  # the sweep saves and reloads meta between runs
    big.unlink()
    monkeypatch.setenv("ORCHKIT_NOW", str(T0 + 5 * 60))
    assert disk_budget.run({**world.ctx, "meta": reloaded}) == first


def test_config_change_since_the_cached_measurement_measures_again(world, monkeypatch):
    world.cfg["sweep"]["disk_check_min"] = 60
    blob(world.repo / ".scratch" / "f", 6)
    assert list(disk_budget.run(world.ctx)) == [".scratch"]
    monkeypatch.setenv("ORCHKIT_NOW", str(T0 + 60))  # one minute later, inside the interval
    assert list(disk_budget.run(world.ctx)) == [".scratch"]  # unchanged config: cached
    world.cfg["sweep"]["scratch_budget_gb"] = 100
    assert disk_budget.run(world.ctx) == {}
    world.cfg["sweep"]["scratch_budget_gb"] = 4
    assert list(disk_budget.run(world.ctx)) == [".scratch"]
    world.cfg["sweep"]["scratch_budget_gb"] = 0  # 0 disables at once, not after the interval
    assert disk_budget.run(world.ctx) == {}
    world.cfg["sweep"]["scratch_budget_gb"] = 4
    world.cfg["sweep"]["repo_budget_gb"] = 1
    assert set(disk_budget.run(world.ctx)) == {".scratch", "/total"}
    world.cfg["sweep"]["budget_paths"] = ["tmp"]
    assert disk_budget.run(world.ctx) == {}
    world.cfg["sweep"]["disk_check_min"] = 90
    blob(world.repo / "tmp" / "f", 9)
    assert list(disk_budget.run(world.ctx)) == ["tmp", "/total"]


def test_the_four_config_keys_are_stored_with_the_measurement(world):
    disk_budget.run(world.ctx)
    stored = world.ctx["meta"]["disk_budget"]["config"]
    assert set(stored) == {"scratch_budget_gb", "repo_budget_gb", "budget_paths", "disk_check_min"}
    assert json.loads(json.dumps(stored)) == stored


@pytest.mark.parametrize("bad", [
    {"measured": "yesterday", "findings": {"old": "x"}, "config": None},
    {"measured": None, "findings": {"old": "x"}},
    {"measured": True, "findings": {"old": "x"}},
    {"measured": float("nan"), "findings": {"old": "x"}},
    {"measured": T0 + 3600, "findings": {"old": "x"}, "config": "GOOD"},  # from the future: the clock went backwards
    {"measured": T0, "findings": ["a"]},
    "junk",
    [],
])
def test_corrupt_or_future_meta_is_no_cache_and_never_raises(world, bad):
    if isinstance(bad, dict) and bad.get("config") == "GOOD":
        disk_budget.run(world.ctx)  # a real stored config for this setup
        bad = {**bad, "config": world.ctx["meta"]["disk_budget"]["config"]}
    world.ctx["meta"]["disk_budget"] = bad
    blob(world.repo / ".scratch" / "f", 6)
    got = disk_budget.run(world.ctx)
    assert list(got) == [".scratch"]
    assert world.ctx["meta"]["disk_budget"]["measured"] == T0


def test_meta_written_before_the_config_was_stored_measures_again(world):
    world.ctx["meta"]["disk_budget"] = {"measured": T0, "findings": {"old": "x"}}
    assert disk_budget.run(world.ctx) == {}


# ---- report-only ------------------------------------------------------------------------------------

def test_the_check_never_deletes_moves_or_writes_anything(world):
    world.cfg["safety"]["apply"] = {"cleanup": True, "post_merge": True, "super_stop": True}
    world.cfg["sweep"]["repo_budget_gb"] = 1
    blob(world.repo / ".scratch" / "a" / "f", 5)
    blob(world.repo / ".claude" / "worktrees" / "w" / "f", 5)
    blob(world.repo / "tmp" / "f", 5)
    before = tree_snapshot(world.tmp)
    assert len(disk_budget.run(world.ctx)) == 4
    assert tree_snapshot(world.tmp) == before


# ---- registration and config ------------------------------------------------------------------------

def test_check_is_registered_as_a_builtin_that_needs_no_proc():
    assert disk_budget in sweep.BUILTIN
    assert disk_budget.NAME == "disk_budget"
    assert disk_budget.LABEL == "disk budget"
    assert "disk_budget" not in sweep.NEEDS_PROC


def test_default_gb_unit_is_1024_cubed():
    assert disk_budget.GB == 1024 ** 3  # no fixture patches it here


def test_sweep_config_has_the_four_disk_budget_keys_with_spec_defaults():
    sw = config.defaults()["sweep"]
    assert sw["scratch_budget_gb"] == 5
    assert sw["repo_budget_gb"] == 15
    assert sw["budget_paths"] == [".scratch", ".superpowers", ".claude/worktrees", "tmp", ".audit/scratch"]
    assert sw["disk_check_min"] == 60
    for key in ("scratch_budget_gb", "repo_budget_gb", "disk_check_min"):
        assert config.SCHEMA["sweep"][key][0] == "int"
    assert config.SCHEMA["sweep"]["budget_paths"][0] == "list[str]"


def test_budget_path_named_total_does_not_collide(world):
    world.cfg["sweep"]["repo_budget_gb"] = 5
    blob(world.repo / "total" / "f", 5)
    world.cfg["sweep"]["budget_paths"] = ["total"]
    got = disk_budget.run(world.ctx)
    assert set(got) == {"total", "/total"}
    assert got["total"].startswith("total: ")


def test_capped_not_set_when_last_entry_ends_walk(world, monkeypatch):
    monkeypatch.setattr(disk_budget, "ENTRIES_PER_CHECK", 2)
    monkeypatch.setattr(disk_budget, "clock", lambda: 100.0 if world.ctx.get("late") else 0.0)
    real_walk = os.walk

    def walk(top, *a, **k):
        for item in real_walk(top, *a, **k):
            world.ctx["late"] = True
            yield item

    monkeypatch.setattr(os, "walk", walk)
    blob(world.repo / ".scratch" / "a", 5)
    blob(world.repo / ".scratch" / "b", 5)  # two entries: the last one ends the walk, nothing is skipped
    got = disk_budget.run(world.ctx)
    assert ".scratch" in got and "/unmeasured" not in got
    assert "at least" not in got[".scratch"]
