import ast
import json
import os
import select
import stat
import subprocess
from pathlib import Path
import sys

import pytest

from orchkit import statefile

TOOLKIT = str(Path(__file__).resolve().parents[2] / "plugins" / "supespec")


def run_py(code, *args, **kw):
    return subprocess.Popen(
        [sys.executable, "-c", code, TOOLKIT, *map(str, args)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **kw,
    )


def leftovers(directory, keep):
    return sorted(p.name for p in directory.iterdir() if p.name not in keep)


@pytest.fixture
def sd(tmp_path):
    """A state directory holding nothing but state files."""
    d = tmp_path / "state"
    d.mkdir()
    return d


# --- load / save ---------------------------------------------------------

def test_load_of_a_missing_file_is_empty(tmp_path):
    assert statefile.load(tmp_path / "nope.json") == {}


def test_save_then_load_round_trips(tmp_path):
    path = tmp_path / "s.json"
    statefile.save(path, {"proc": {"1": "a"}, "n": 3})
    assert statefile.load(path) == {"proc": {"1": "a"}, "n": 3}


def test_save_creates_the_state_directory(tmp_path):
    path = tmp_path / "deep" / "er" / "s.json"
    statefile.save(path, {"a": 1})
    assert statefile.load(path) == {"a": 1}


@pytest.mark.parametrize("text", ["{not json", "", "[1, 2]", '"str"', "\x00\x01"])
def test_a_corrupt_file_raises_instead_of_reading_as_empty(tmp_path, text):
    path = tmp_path / "s.json"
    path.write_text(text)
    with pytest.raises(statefile.StateCorrupt):
        statefile.load(path)


def test_corrupt_file_is_not_replaced_by_a_failed_load(tmp_path):
    path = tmp_path / "s.json"
    path.write_text("{broken")
    with pytest.raises(statefile.StateCorrupt):
        statefile.load(path)
    assert path.read_text() == "{broken"


# --- crash safety ---------------------------------------------------------

def test_save_goes_through_a_temp_file_in_the_same_dir_and_os_replace(tmp_path, monkeypatch):
    path = tmp_path / "s.json"
    seen = {}
    real = os.replace

    def spy(src, dst):
        seen["src"], seen["dst"] = str(src), str(dst)
        seen["content"] = open(src).read()
        return real(src, dst)

    monkeypatch.setattr(statefile.os, "replace", spy)
    statefile.save(path, {"k": 1})
    assert seen["dst"] == str(path)
    assert os.path.dirname(seen["src"]) == str(tmp_path)
    assert seen["src"] != str(path)
    assert json.loads(seen["content"]) == {"k": 1}  # fully written before the swap


def test_a_crash_after_the_temp_write_keeps_the_old_content_and_leaves_no_temp(sd, monkeypatch):
    path = sd / "s.json"
    statefile.save(path, {"old": True})

    def boom(src, dst):
        raise RuntimeError("crash between temp write and swap")

    monkeypatch.setattr(statefile.os, "replace", boom)
    with pytest.raises(RuntimeError):
        statefile.save(path, {"new": True})
    monkeypatch.undo()
    assert statefile.load(path) == {"old": True}
    assert leftovers(sd, {"s.json", "s.json.lock"}) == []


def test_a_crash_with_no_prior_file_leaves_no_file_and_no_temp(sd, monkeypatch):
    path = sd / "s.json"
    monkeypatch.setattr(statefile.os, "replace", lambda s, d: (_ for _ in ()).throw(OSError("x")))
    with pytest.raises(OSError):
        statefile.save(path, {"new": True})
    monkeypatch.undo()
    assert statefile.load(path) == {}
    assert leftovers(sd, {"s.json.lock"}) == []


def test_a_kill_between_temp_write_and_swap_keeps_the_old_content_readable(sd):
    path = sd / "s.json"
    statefile.save(path, {"old": list(range(50))})
    code = (
        "import os, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from orchkit import statefile\n"
        "def die(src, dst):\n"
        "    os._exit(7)\n"
        "statefile.os.replace = die\n"
        "statefile.save(sys.argv[2], {'new': 'x' * 100000})\n"
    )
    proc = run_py(code, path)
    proc.communicate(timeout=60)
    assert proc.returncode == 7
    assert statefile.load(path) == {"old": list(range(50))}


def test_save_failing_on_unserialisable_data_keeps_old_content_and_no_temp(sd):
    path = sd / "s.json"
    statefile.save(path, {"old": 1})
    with pytest.raises(TypeError):
        statefile.save(path, {"bad": object()})
    assert statefile.load(path) == {"old": 1}
    assert leftovers(sd, {"s.json", "s.json.lock"}) == []


READER_WRITER = (
    "import sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from orchkit import statefile\n"
    "path, role, n = sys.argv[2], sys.argv[3], int(sys.argv[4])\n"
    "blob = 'x' * 400000\n"
    "bad = 0\n"
    "for i in range(n):\n"
    "    if role == 'w':\n"
    "        statefile.save(path, {'i': i, 'blob': blob})\n"
    "    else:\n"
    "        try:\n"
    "            statefile.load(path)\n"
    "        except statefile.StateCorrupt:\n"
    "            bad += 1\n"
    "print(bad)\n"
)


def test_a_reader_never_sees_a_torn_file_while_writers_save(sd):
    path = sd / "s.json"
    statefile.save(path, {"i": -1, "blob": ""})
    writers = [run_py(READER_WRITER, path, "w", 60) for _ in range(2)]
    readers = [run_py(READER_WRITER, path, "r", 400) for _ in range(2)]
    for p in writers:
        out, err = p.communicate(timeout=100)
        assert p.returncode == 0, err
    torn = 0
    for p in readers:
        out, err = p.communicate(timeout=100)
        assert p.returncode == 0, err
        torn += int(out.strip())
    assert torn == 0
    assert leftovers(sd, {"s.json", "s.json.lock"}) == []


# --- lock -----------------------------------------------------------------

HOLDER = (
    "import sys, time\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from orchkit import statefile\n"
    "with statefile.locked(sys.argv[2]):\n"
    "    print('held', flush=True)\n"
    "    time.sleep(float(sys.argv[3]))\n"
    "    print('released', flush=True)\n"
)


def start_holder(path, seconds):
    proc = run_py(HOLDER, path, seconds)
    assert proc.stdout.readline().strip() == "held"
    return proc


def test_nonblocking_lock_raises_busy_while_another_process_holds_it(tmp_path):
    path = tmp_path / "s.json"
    holder = start_holder(path, 30)
    try:
        with pytest.raises(statefile.Busy):
            with statefile.locked(path, nonblocking=True):
                pytest.fail("entered a lock another process holds")
    finally:
        holder.kill()
        holder.communicate()


def test_blocking_lock_returns_only_after_the_holder_released(tmp_path):
    path = tmp_path / "s.json"
    holder = start_holder(path, 0.5)
    with statefile.locked(path):
        # The holder prints this line just before leaving its lock, so it can
        # already be in the pipe only if the lock was handed over after that.
        ready, _, _ = select.select([holder.stdout.fileno()], [], [], 0)
        assert ready, "locked() returned while the holder still held the lock"
        assert holder.stdout.readline().strip() == "released"
    holder.communicate(timeout=30)


def test_lock_is_free_after_release_and_after_the_holder_dies(tmp_path):
    path = tmp_path / "s.json"
    with statefile.locked(path, nonblocking=True):
        pass
    with statefile.locked(path, nonblocking=True):
        pass
    holder = start_holder(path, 60)
    holder.kill()
    holder.communicate()
    with statefile.locked(path, nonblocking=True):
        pass


def test_lock_is_released_when_the_body_raises(tmp_path):
    path = tmp_path / "s.json"
    with pytest.raises(ValueError):
        with statefile.locked(path):
            raise ValueError("body failed")
    with statefile.locked(path, nonblocking=True):
        pass


def test_lock_survives_the_state_file_being_replaced(tmp_path):
    """The lock is on a sidecar, so a save (inode swap) inside the lock does not free it."""
    path = tmp_path / "s.json"
    with statefile.locked(path):
        statefile.save(path, {"a": 1})
        other = run_py(
            "import sys\nsys.path.insert(0, sys.argv[1])\nfrom orchkit import statefile\n"
            "try:\n    with statefile.locked(sys.argv[2], nonblocking=True):\n        print('GOT')\n"
            "except statefile.Busy:\n    print('BUSY')\n",
            path,
        )
        out, err = other.communicate(timeout=30)
    assert out.strip() == "BUSY", err


def test_nested_saves_inside_locked_do_not_deadlock(tmp_path):
    path = tmp_path / "s.json"
    with statefile.locked(path):
        statefile.save(path, {"a": 1})
    assert statefile.load(path) == {"a": 1}


COUNTER = (
    "import sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from orchkit import statefile\n"
    "path, n = sys.argv[2], int(sys.argv[3])\n"
    "for _ in range(n):\n"
    "    with statefile.locked(path):\n"
    "        data = statefile.load(path)\n"
    "        data['count'] = data.get('count', 0) + 1\n"
    "        statefile.save(path, data)\n"
)


def test_concurrent_writers_lose_no_update(sd):
    path = sd / "s.json"
    procs, n, per = 6, 6, 25
    running = [run_py(COUNTER, path, per) for _ in range(procs)]
    for p in running:
        _, err = p.communicate(timeout=100)
        assert p.returncode == 0, err
    assert statefile.load(path)["count"] == n * per
    assert leftovers(sd, {"s.json", "s.json.lock"}) == []


# --- diff -----------------------------------------------------------------

def test_diff_reports_sorted_added_removed_and_changed_per_check():
    prev = {"proc": {"b": 1, "a": 1, "c": 1, "d": 1}}
    cur = {"proc": {"b": 2, "z": 1, "m": 1, "c": 1}}
    got = statefile.diff(prev, cur)
    assert got == {"proc": {"added": ["m", "z"], "removed": ["a", "d"], "changed": ["b"]}}


def test_diff_of_identical_state_reports_empty_lists():
    state = {"proc": {"a": 1}, "wt": {"x": "y"}}
    assert statefile.diff(state, state) == {
        "proc": {"added": [], "removed": [], "changed": []},
        "wt": {"added": [], "removed": [], "changed": []},
    }


def test_diff_new_check_is_all_added_and_vanished_check_is_all_removed():
    got = statefile.diff({"old": {"k": 1, "j": 2}}, {"new": {"b": 1, "a": 2}})
    assert got["new"] == {"added": ["a", "b"], "removed": [], "changed": []}
    assert got["old"] == {"added": [], "removed": ["j", "k"], "changed": []}


def test_diff_from_empty_previous_state_is_all_added():
    got = statefile.diff({}, {"proc": {"a": 1}})
    assert got == {"proc": {"added": ["a"], "removed": [], "changed": []}}


def test_a_broken_check_absent_from_cur_reports_nothing_removed():
    prev = {"proc": {"a": 1, "b": 2}, "wt": {"x": 1}}
    cur = {"wt": {"x": 1}}
    got = statefile.diff(prev, cur, broken={"proc"})
    assert got["proc"] == {"added": [], "removed": [], "changed": []}
    assert got["wt"] == {"added": [], "removed": [], "changed": []}


def test_a_broken_check_with_partial_current_data_reports_nothing_removed():
    prev = {"proc": {"a": 1, "b": 2}}
    cur = {"proc": {"a": 1}}
    got = statefile.diff(prev, cur, broken=["proc"])
    assert got["proc"]["removed"] == []


def test_the_same_vanish_without_the_broken_mark_does_report_removed():
    got = statefile.diff({"proc": {"a": 1}}, {}, broken=set())
    assert got["proc"]["removed"] == ["a"]


def test_diff_does_not_mutate_its_inputs():
    prev = {"proc": {"a": 1}}
    cur = {"proc": {"a": 2, "b": 1}}
    statefile.diff(prev, cur, broken={"proc"})
    assert prev == {"proc": {"a": 1}} and cur == {"proc": {"a": 2, "b": 1}}


# --- durability, hygiene, permissions -------------------------------------

def test_save_syncs_the_directory_after_the_swap(tmp_path, monkeypatch):
    path = tmp_path / "s.json"
    events = []
    real_fsync, real_replace = os.fsync, os.replace

    def fsync(fd):
        kind = "dir" if stat.S_ISDIR(os.fstat(fd).st_mode) else "file"
        events.append(kind)
        return real_fsync(fd)

    def replace(src, dst):
        events.append("swap")
        return real_replace(src, dst)

    monkeypatch.setattr(statefile.os, "fsync", fsync)
    monkeypatch.setattr(statefile.os, "replace", replace)
    statefile.save(path, {"a": 1})
    assert events == ["file", "swap", "dir"]


def test_a_save_removes_old_stray_temps_of_the_same_file_only(sd):
    path = sd / "s.json"
    long_ago = 1_000_000_000
    strays = [
        sd / ".s.json.abcd1234.tmp",       # this file's own leftover, old: removed
        sd / ".other.json.abcd1234.tmp",   # another file's old temp: kept
        sd / ".s.json.x.abcd1234.tmp",     # old temp of a file named "s.json.x": kept
        sd / ".s.json.abcd1234.tmp.keep",  # not a temp name: kept
        sd / "s.json.lock",
    ]
    for p in strays:
        p.write_text("stale")
        os.utime(p, (long_ago, long_ago))
    fresh = sd / ".s.json.zzzz9999.tmp"    # another writer's in-flight temp: kept
    fresh.write_text("in flight")
    statefile.save(path, {"a": 1})
    left = {p.name for p in sd.iterdir()}
    assert ".s.json.abcd1234.tmp" not in left
    assert {".other.json.abcd1234.tmp", ".s.json.x.abcd1234.tmp", ".s.json.abcd1234.tmp.keep",
            ".s.json.zzzz9999.tmp", "s.json", "s.json.lock"} <= left


def test_a_hard_kill_leaves_a_temp_that_the_next_old_enough_save_removes(sd):
    path = sd / "s.json"
    statefile.save(path, {"old": 1})
    code = (
        "import os, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from orchkit import statefile\n"
        "statefile.os.replace = lambda s, d: os._exit(9)\n"
        "statefile.save(sys.argv[2], {'new': 1})\n"
    )
    proc = run_py(code, path)
    proc.communicate(timeout=60)
    assert proc.returncode == 9
    (stray,) = [p for p in sd.iterdir() if p.name.endswith(".tmp")]
    os.utime(stray, (1_000_000_000, 1_000_000_000))
    statefile.save(path, {"new": 2})
    assert leftovers(sd, {"s.json", "s.json.lock"}) == []


def test_save_through_a_symlink_writes_the_target_and_keeps_the_link(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    target = real / "s.json"
    link = tmp_path / "link.json"
    link.symlink_to(target)
    statefile.save(link, {"a": 1})
    assert link.is_symlink()
    assert json.loads(target.read_text()) == {"a": 1}
    assert statefile.load(link) == {"a": 1}
    with statefile.locked(link):
        holder_view = run_py(
            "import sys\nsys.path.insert(0, sys.argv[1])\nfrom orchkit import statefile\n"
            "try:\n    with statefile.locked(sys.argv[2], nonblocking=True):\n        print('GOT')\n"
            "except statefile.Busy:\n    print('BUSY')\n",
            target,
        )
        out, err = holder_view.communicate(timeout=30)
    assert out.strip() == "BUSY", err  # the link and its target share one lock


def test_state_file_lock_and_new_directory_are_private(tmp_path):
    state_dir = tmp_path / "fresh"
    path = state_dir / "s.json"
    with statefile.locked(path):
        statefile.save(path, {"a": 1})
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(state_dir / "s.json.lock").st_mode) == 0o600
    assert stat.S_IMODE(os.stat(state_dir).st_mode) == 0o700


def test_a_save_over_an_existing_wider_file_leaves_it_private(tmp_path):
    path = tmp_path / "s.json"
    path.write_text("{}")
    os.chmod(path, 0o666)
    statefile.save(path, {"a": 1})
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


# --- diff input validation ------------------------------------------------

def test_a_bare_string_broken_is_refused_not_split_into_characters():
    with pytest.raises(TypeError):
        statefile.diff({"proc": {"a": 1}}, {}, broken="proc")


def test_diff_refuses_non_string_keys_and_non_dict_check_values():
    with pytest.raises(TypeError):
        statefile.diff({}, {"proc": {1: "a", "b": "c"}})
    with pytest.raises(TypeError):
        statefile.diff({"proc": {"a": 1}}, {"proc": ["a"]})
    with pytest.raises(TypeError):
        statefile.diff({"proc": None}, {"proc": {}})
    with pytest.raises(TypeError):
        statefile.diff({1: {"a": 1}}, {})
    with pytest.raises(TypeError):
        statefile.diff([], {})
    with pytest.raises(TypeError):
        statefile.diff({}, {}, broken=[1])


# --- test-suite hygiene: no wall-clock assertions -------------------------

TIMING_NAMES = {"time", "monotonic", "perf_counter", "process_time", "time_ns", "monotonic_ns",
                "perf_counter_ns", "process_time_ns"}


def timing_reads(source):
    """Line numbers where the source reads a clock through the time module."""
    hits = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in TIMING_NAMES and isinstance(node.func.value, ast.Name) \
                    and node.func.value.id == "time":
                hits.append(node.lineno)
        elif isinstance(node, ast.ImportFrom) and node.module == "time":
            if any(a.name in TIMING_NAMES for a in node.names):
                hits.append(node.lineno)
    return sorted(hits)


def test_the_clock_scan_flags_planted_clock_reads_and_spares_clean_code(tmp_path):
    planted = tmp_path / "test_planted.py"
    planted.write_text("import time\n\ndef test_x():\n    t = time.monotonic()\n    assert time.perf_counter() - t < 1\n")
    assert timing_reads(planted.read_text()) == [4, 5]
    assert timing_reads("from time import monotonic\n") == [1]
    assert timing_reads("import time\ntime.sleep(1)\nx = 'time.monotonic()'\n") == []
    assert timing_reads("") == []


def test_no_toolkit_test_reads_a_clock():
    tests_dir = os.path.dirname(os.path.abspath(__file__))
    offenders = {}
    for name in sorted(os.listdir(tests_dir)):
        if name.endswith(".py"):
            with open(os.path.join(tests_dir, name)) as handle:
                lines = timing_reads(handle.read())
            if lines:
                offenders[name] = lines
    assert offenders == {}
