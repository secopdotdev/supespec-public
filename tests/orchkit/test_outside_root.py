"""Tests for the report-only `outside_root` sweep check: new files this user left under the temp directory.

Every fixture here is built so the right behaviour and its nearest wrong one give different results: file
names sort against their mtimes, a sibling `<root>-tmp` shares the root's prefix, symlinks sit on either
side of the inside test, and every entry the check must not list carries an mtime after `since`.
"""

import os

import pytest

from orchkit import config
from orchkit.checks import outside_root

T0 = 1_800_000_000.0
VALUE = outside_root.VALUE


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHKIT_NOW", str(T0))
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    monkeypatch.setenv("TMPDIR", str(tmp))
    (tmp_path / "repo").mkdir()
    cfg = config.defaults()

    class World:
        pass

    w = World()
    w.tmp, w.cfg = tmp, cfg
    w.ctx = {"cfg": cfg, "repo_root": tmp_path / "repo", "state_dir": tmp_path / "state", "meta": {},
             "remaining": lambda: 100.0}

    def put(rel, mtime=T0 + 10, under=None):
        p = (under or tmp) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x")
        os.utime(p, (mtime, mtime))
        return str(p)

    w.put = put
    return w


def test_outside_root_lists_new_tmp_file(world, monkeypatch):
    assert outside_root.run(world.ctx) == {}  # first run only records the start time
    assert world.ctx["meta"].get("outside_root_since") == T0
    new = world.put("scratch.txt")
    deep = world.put("d/inner.txt")
    at_start = world.put("at-start.txt", mtime=T0)  # mtime == since counts (>=, not >)
    world.put("old.txt", mtime=T0 - 5)
    too_deep = world.put("d/e/f.txt")
    monkeypatch.setenv("ORCHKIT_NOW", str(T0 + 100))  # the clock moves on: a since reset each run would hide all of them
    found = outside_root.run(world.ctx)
    assert set(found) == {new, deep, at_start}
    assert too_deep not in found
    assert world.ctx["meta"]["outside_root_since"] == T0  # not moved by later runs


def test_outside_root_never_lists_a_directory(world):
    outside_root.run(world.ctx)
    inner = world.put("d/inner.txt")
    world.put("d/e/f.txt")
    for d in (world.tmp / "d", world.tmp / "d" / "e"):
        os.utime(d, (T0 + 10, T0 + 10))  # new and mine: only "is a file" keeps them out
    assert set(outside_root.run(world.ctx)) == {inner}


def test_outside_root_honours_allow_outside(world):
    outside_root.run(world.ctx)
    keep = world.put("keep/data.bin")
    skip = world.put("cache-1/data.bin")
    world.cfg["paths"]["allow_outside"] = [str(world.tmp / "cache-*")]
    assert set(outside_root.run(world.ctx)) == {keep}
    assert skip not in outside_root.run(world.ctx)


def test_outside_root_allow_outside_dir_glob_hides_its_children(world):
    outside_root.run(world.ctx)
    world.put("cache/data.bin")  # the glob names the dir exactly; it cannot match the file's own path
    keep = world.put("keep.txt")
    world.cfg["paths"]["allow_outside"] = [str(world.tmp / "cache")]
    assert set(outside_root.run(world.ctx)) == {keep}


def test_outside_root_skips_claude_session_dir(world):
    uid = os.getuid()
    outside_root.run(world.ctx)
    world.put(f"claude-{uid}/out.txt")  # depth 2: only the skip keeps it out
    others = {
        world.put("claude-other/out.txt"),
        world.put(f"claude-{uid}0/out.txt"),  # shares the session dir's prefix: not the session dir
        world.put(f"d/claude-{uid}"),  # same name, one level down, a file: not the session dir
    }
    assert set(outside_root.run(world.ctx)) == others


def test_outside_root_lists_the_20_oldest_and_says_more_without_a_count(world):
    outside_root.run(world.ctx)
    # Names run against mtimes: f22 is the oldest, f00 the newest, so a sort by path picks the wrong 20.
    by_age = [world.put(f"f{k:02d}.txt", mtime=T0 + 10 + (22 - k)) for k in reversed(range(23))]
    found = outside_root.run(world.ctx)
    assert {k for k in found if k != "+more"} == set(by_age[:20])  # f22..f03
    assert found["+more"] == "more than 20 files"
    world.put("a-late.txt", mtime=T0 + 500)  # newest, and its name sorts first: the sweep sees the same lines
    assert outside_root.run(world.ctx) == found


def test_outside_root_breaks_mtime_ties_by_path(world):
    outside_root.run(world.ctx)
    names = [f"t{k:02d}.txt" for k in range(25)]
    paths = [world.put(names[(k * 7) % 25]) for k in range(25)]  # one mtime, created in no sorted order
    found = outside_root.run(world.ctx)
    assert {k for k in found if k != "+more"} == set(sorted(paths)[:20])


def test_outside_root_more_line_starts_past_20_files(world):
    outside_root.run(world.ctx)
    for k in range(20):
        world.put(f"f{k:02d}.txt")
    found = outside_root.run(world.ctx)
    assert len(found) == 20 and "+more" not in found
    world.put("one-more.txt")
    found = outside_root.run(world.ctx)
    assert len(found) == 21 and found["+more"] == "more than 20 files"


def test_outside_root_does_not_follow_symlinked_dirs(world, tmp_path):
    outside_root.run(world.ctx)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    behind = elsewhere / "new.txt"
    behind.write_text("x")
    os.utime(behind, (T0 + 10, T0 + 10))
    os.symlink(elsewhere, world.tmp / "link")
    found = outside_root.run(world.ctx)
    assert str(behind) not in found
    assert not any(k.startswith(str(world.tmp / "link") + os.sep) for k in found)


@pytest.mark.parametrize(("path", "root", "inside"), [
    ("/r", "/r", True),
    ("/r/x", "/r", True),
    ("/r/x", "/r/", True),
    ("/r-tmp", "/r", False),
    ("/rx/y", "/r", False),
    ("/x", "/", True),
])
def test_inside_is_equal_or_under_a_separator(path, root, inside):
    assert outside_root._inside(path, root) is inside


def test_outside_root_is_silent_when_tmpdir_is_inside_the_project_root(world, tmp_path, monkeypatch):
    inside = tmp_path / "repo" / ".scratch" / "tmp"
    inside.mkdir(parents=True)
    monkeypatch.setenv("TMPDIR", str(inside))
    outside_root.run(world.ctx)
    world.put("a.txt", under=inside)
    assert outside_root.run(world.ctx) == {}


def test_outside_root_is_silent_when_tmpdir_is_the_project_root(world, tmp_path, monkeypatch):
    monkeypatch.setenv("TMPDIR", str(tmp_path / "repo"))
    outside_root.run(world.ctx)
    world.put("a.txt", under=tmp_path / "repo")
    assert outside_root.run(world.ctx) == {}


def test_outside_root_still_reports_a_root_tmp_sibling(world, tmp_path, monkeypatch):
    sibling = tmp_path / "repo-tmp"  # shares the root's name as a prefix, but lies outside it
    sibling.mkdir()
    monkeypatch.setenv("TMPDIR", str(sibling))
    outside_root.run(world.ctx)
    a = world.put("a.txt", under=sibling)
    assert outside_root.run(world.ctx) == {a: VALUE}


def test_outside_root_is_silent_when_a_symlinked_tmpdir_points_into_the_root(world, tmp_path, monkeypatch):
    real = tmp_path / "repo" / ".scratch" / "tmp"
    real.mkdir(parents=True)
    os.symlink(real, tmp_path / "tmplink")
    monkeypatch.setenv("TMPDIR", str(tmp_path / "tmplink"))
    outside_root.run(world.ctx)
    world.put("a.txt", under=real)
    assert outside_root.run(world.ctx) == {}


def test_outside_root_is_silent_when_the_root_is_given_through_a_symlink(world, tmp_path, monkeypatch):
    real = tmp_path / "repo" / ".scratch" / "tmp"
    real.mkdir(parents=True)
    os.symlink(tmp_path / "repo", tmp_path / "repolink")
    world.ctx["repo_root"] = tmp_path / "repolink"
    monkeypatch.setenv("TMPDIR", str(real))
    outside_root.run(world.ctx)
    world.put("a.txt", under=real)
    assert outside_root.run(world.ctx) == {}


@pytest.mark.parametrize("via_link", [False, True])
def test_outside_root_does_not_report_a_project_root_that_lies_under_tmpdir(world, tmp_path, monkeypatch,
                                                                             via_link):
    if via_link:  # TMPDIR is a symlink; the root is given by its real path
        os.symlink(world.tmp, tmp_path / "tmplink")
        monkeypatch.setenv("TMPDIR", str(tmp_path / "tmplink"))
    base = tmp_path / "tmplink" if via_link else world.tmp
    world.ctx["repo_root"] = world.tmp / "proj"
    outside_root.run(world.ctx)
    world.put("proj/README.md")  # the project's own file, depth 2
    world.put("stray.txt")
    assert outside_root.run(world.ctx) == {str(base / "stray.txt"): VALUE}


def test_outside_root_ignores_files_of_other_users(world, monkeypatch):
    outside_root.run(world.ctx)
    world.put("mine.txt")
    monkeypatch.setattr(outside_root.paths, "uid", lambda: os.getuid() + 1)
    assert outside_root.run(world.ctx) == {}


def test_outside_root_stops_when_budget_runs_out(world):
    outside_root.run(world.ctx)
    world.put("a.txt")
    world.ctx["remaining"] = lambda: outside_root.RESERVE_S
    assert outside_root.run(world.ctx) == {"+partial": "outside_root: partial scan"}


def test_outside_root_stops_mid_walk_and_keeps_what_it_found(world):
    outside_root.run(world.ctx)
    a = world.put("a.txt")
    world.put("d/b.txt")
    calls = []

    def remaining():  # ample for the top level, gone before the subdirectory
        calls.append(1)
        return 100.0 if len(calls) == 1 else outside_root.RESERVE_S

    world.ctx["remaining"] = remaining
    assert outside_root.run(world.ctx) == {a: VALUE, "+partial": "outside_root: partial scan"}


def test_outside_root_prune_hides_only_the_root_not_its_ancestor_dir(world):
    world.ctx["repo_root"] = world.tmp / "a" / "proj"
    outside_root.run(world.ctx)
    world.put("a/proj/README.md")
    other = world.put("a/other.txt")
    assert outside_root.run(world.ctx) == {other: VALUE}


def test_outside_root_prune_keeps_a_sibling_that_shares_the_root_name_prefix(world):
    world.ctx["repo_root"] = world.tmp / "proj"
    outside_root.run(world.ctx)
    world.put("proj/README.md")
    old = world.put("proj-old/x.txt")
    assert outside_root.run(world.ctx) == {old: VALUE}


def test_outside_root_skips_an_unreadable_dir(world):
    outside_root.run(world.ctx)
    ok = world.put("ok.txt")
    locked = world.tmp / "locked"
    locked.mkdir()
    locked.chmod(0)
    try:
        assert outside_root.run(world.ctx) == {ok: VALUE}
    finally:
        locked.chmod(0o700)


def test_outside_root_skips_an_entry_whose_stat_fails(world, monkeypatch):
    outside_root.run(world.ctx)
    ok = world.put("ok.txt")
    gone = world.put("gone.txt")
    orig_scandir = os.scandir

    class Entry:
        def __init__(self, e):
            self._e, self.path, self.name = e, e.path, e.name

        def stat(self, follow_symlinks=True):
            if self.path == gone:
                raise PermissionError(13, "denied")
            return self._e.stat(follow_symlinks=follow_symlinks)

        def is_dir(self, follow_symlinks=True):
            return self._e.is_dir(follow_symlinks=follow_symlinks)

        def is_symlink(self):
            return self._e.is_symlink()

    class Scan:
        def __init__(self, p):
            self._it = orig_scandir(p)

        def __enter__(self):
            return [Entry(e) for e in self._it.__enter__()]

        def __exit__(self, *a):
            return self._it.__exit__(*a)

    monkeypatch.setattr(outside_root.os, "scandir", Scan)
    try:
        found = outside_root.run(world.ctx)
    finally:
        monkeypatch.undo()
    assert found == {ok: VALUE}


def test_outside_root_judges_a_symlink_by_itself_not_its_target(world, tmp_path):
    outside_root.run(world.ctx)
    old_target = tmp_path / "old-target"
    old_target.write_text("x")
    os.utime(old_target, (T0 - 5, T0 - 5))
    link = world.tmp / "newlink"
    os.symlink(old_target, link)
    os.utime(link, (T0 + 10, T0 + 10), follow_symlinks=False)
    assert outside_root.run(world.ctx) == {str(link): VALUE}
