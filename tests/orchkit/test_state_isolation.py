"""No test may touch the real machine state directory (~/.local/state/orchkit)."""

import os
import site
import subprocess
import sys
from pathlib import Path

import pytest

import realstate
from launcher_python import BARE_PATH
from orchkit import statefile


def test_every_test_runs_with_state_under_tmp_path(tmp_path):
    assert Path(os.environ["XDG_STATE_HOME"]).is_relative_to(tmp_path)
    assert Path(os.environ["HOME"]).is_relative_to(tmp_path)
    assert Path(os.environ["ORCHKIT_LEDGER_DIR"]).is_relative_to(tmp_path)


def test_the_real_state_dir_is_captured_before_the_tests_move_it(tmp_path):
    assert not realstate.REAL_STATE.is_relative_to(tmp_path)


def test_the_guard_watches_every_place_orchkit_writes_under_home(tmp_path):
    state = tmp_path / ".local" / "state"
    assert realstate.real_dirs({"HOME": str(tmp_path)}) == [
        state / "orchkit", state / "supespec", tmp_path / ".config" / "supespec", state / "claude-meter"]
    (state / "claude-meter").mkdir(parents=True)  # a real writer lives here: its files are not a test's
    assert state / "claude-meter" not in realstate.real_dirs({"HOME": str(tmp_path)})
    assert realstate.REAL_DIRS[0] == realstate.REAL_STATE


def _pytest_run(args, **env):
    """A child pytest from the repo root; it inherits this test's scratch HOME."""
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *args],
        env={**os.environ, "PYTHONUSERBASE": site.getuserbase(), **env},
        cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, timeout=120)


def test_a_path_order_that_splits_this_folder_runs_no_test_without_the_isolation_fixtures():
    """orchkit, tests, orchkit on one command line: pytest 9.1.1 builds a second collector without this folder's
    conftest fixtures, so the run is refused; pytest 9.2.0 keeps them, so every planned test must list them."""
    done = _pytest_run(["--setup-plan", "tests/orchkit/test_limits.py", "tests/test_marketplace_version.py",
                        "tests/orchkit/test_cli.py"])
    if done.returncode == 4:
        assert "without the tests/orchkit isolation fixtures" in done.stdout + done.stderr
        return
    assert done.returncode == 0, done.stdout + done.stderr
    # one line per test: its id, then the fixtures it gets (a parent's pytest config can prefix the id)
    planned = [line.strip() for line in done.stdout.splitlines() if "tests/orchkit/" in line and "::" in line]
    assert {Path(line.split("::")[0]).name for line in planned} == {"test_limits.py", "test_cli.py"}
    assert [line for line in planned if "clean_env" not in line or "real_state_untouched" not in line] == []


def test_a_test_collected_without_the_isolation_fixtures_stops_the_run_before_any_test_starts(tmp_path):
    (tmp_path / "strip_isolation.py").write_text(
        "import pytest\n\n\n@pytest.hookimpl(tryfirst=True)\ndef pytest_collection_modifyitems(items):\n"
        "    items[-1].fixturenames.remove('clean_env')\n")
    done = _pytest_run(["-p", "strip_isolation", "tests/orchkit/test_limits.py"], PYTHONPATH=str(tmp_path))
    assert done.returncode == 4, done.stdout + done.stderr
    assert "without the tests/orchkit isolation fixtures" in done.stdout + done.stderr
    assert "passed" not in done.stdout


def test_the_snapshot_sees_added_modified_and_removed_paths(tmp_path):
    root = tmp_path / "real"
    root.mkdir()
    (root / "keep").write_text("a")
    (root / "gone").write_text("a")
    before = realstate.snapshot(root)
    (root / "gone").unlink()
    (root / "keep").write_text("longer")
    (root / "new").write_text("a")
    lines = realstate.changes(before, realstate.snapshot(root))
    assert f"added {root / 'new'}" in lines
    assert f"removed {root / 'gone'}" in lines
    assert f"modified {root / 'keep'}" in lines
    assert realstate.changes(before, before) == []
    assert realstate.snapshot(tmp_path / "absent") == {}


@pytest.mark.launcher_python
def test_a_launcher_run_outside_a_repo_with_a_bare_env_leaves_the_real_dir_alone(toolkit_root, tmp_path):
    """The guard itself: with HOME and XDG_STATE_HOME under tmp_path the run writes there, not to the real dir."""
    before = realstate.snapshot(realstate.REAL_STATE)
    env = {"PATH": BARE_PATH, "HOME": str(tmp_path / "h"), "XDG_STATE_HOME": str(tmp_path / "x"),
           "GIT_CEILING_DIRECTORIES": str(tmp_path.parent)}
    run = subprocess.run([str(toolkit_root / "bin" / "orchkit"), "sweep"], env=env, capture_output=True,
                         text=True, timeout=60, cwd=tmp_path)
    assert run.returncode in (1, 2), run.stdout + run.stderr
    assert (tmp_path / "x" / "orchkit").is_dir()  # the state went where the env said
    assert realstate.changes(before, realstate.snapshot(realstate.REAL_STATE)) == []


def _proc(root, pid, ppid, *argv):
    """A /proc/<pid> with the two files the watcher scan reads."""
    d = root / str(pid)
    d.mkdir(parents=True)
    (d / "cmdline").write_bytes(b"".join(a.encode() + b"\0" for a in argv))
    (d / "stat").write_text(f"{pid} (python3 (x)) S {ppid} 0 0\n")


def test_a_live_watcher_outside_this_run_is_found_and_one_this_run_started_is_not(tmp_path):
    proc = tmp_path / "proc"
    _proc(proc, 100, 1, "pytest")
    _proc(proc, 200, 100, "python3.14", "-c", "x", "/plugin", "super", "watch", "mine")  # a test's own child
    _proc(proc, 300, 1, "python3.14", "-c", "x", "/plugin", "super", "watch", "theirs", "--interval", "5")
    _proc(proc, 400, 1, "grep", "watch")
    assert realstate.live_watches(100, proc) == {"theirs"}


def test_changes_in_a_live_watchers_project_are_not_the_tests(tmp_path):
    root = tmp_path / "real"
    (root / "watched").mkdir(parents=True)
    (root / "watched" / "watch-theirs.json").write_text("{}")
    before = realstate.snapshot(root)
    (root / "watched" / "watch-theirs.json").write_text('{"emitted": {}}')
    (root / "watched" / "runs.json").write_text("{}")
    (root / "other-1234").mkdir()
    (root / "other-1234" / "runs.json").write_text("{}")
    lines = realstate.changes(before, realstate.snapshot(root))
    kept = realstate.without_watched(lines, root, {"theirs"})
    assert kept == [f"added {root / 'other-1234'}", f"added {root / 'other-1234' / 'runs.json'}"]
    assert realstate.without_watched(lines, root, set()) == lines  # no watcher: nothing is excused


@pytest.fixture(scope="module")
def outer_config_dir():
    """A CLAUDE_CONFIG_DIR as the machine running the tests might have one; set before the per-test fixtures."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CLAUDE_CONFIG_DIR", "/made-up/claude-config")
        yield


def test_no_test_sees_the_machines_plugin_record(outer_config_dir):
    assert "CLAUDE_CONFIG_DIR" not in os.environ


def test_the_temp_file_of_an_atomic_gate_write_is_not_a_change(tmp_path, monkeypatch):
    root = tmp_path / "supespec"
    statefile.save(root / "gate.json", {"queue": []})
    before = realstate.snapshot(root)
    seen = []
    real = os.replace

    def look_then_replace(tmp, path):
        seen.append(realstate.changes(before, realstate.snapshot(root)))  # the temp file is there now
        real(tmp, path)

    monkeypatch.setattr(statefile.os, "replace", look_then_replace)
    statefile.save(root / "gate.json", {"queue": []})
    assert seen == [[]]
    for other in (root / ".other.json.abcd1234.tmp", root / ".gate.json.leak.tmp"):
        other.write_text("x")
        assert f"added {other}" in realstate.changes(before, realstate.snapshot(root))


def test_a_watcher_tick_that_only_moves_meter_readings_is_not_a_change(tmp_path):
    root = tmp_path / "supespec"
    root.mkdir()
    gate = root / "gate.json"
    gate.write_text('{"meter": {"a": 1}, "queue": []}')
    before = realstate.snapshot(root)
    fresh = root / "gate.tmp"
    fresh.write_text('{"meter": {"a": 22222}, "queue": []}')
    fresh.replace(gate)
    assert realstate.changes(before, realstate.snapshot(root)) == []
    gate.write_text('{"meter": {"a": 22222}, "queue": ["job"]}')
    assert realstate.changes(before, realstate.snapshot(root)) == [f"modified {gate}"]
    (root / "leak").write_text("x")
    assert f"added {root / 'leak'}" in realstate.changes(before, realstate.snapshot(root))
