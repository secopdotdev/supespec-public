"""Truthful suite outcomes (review fixes, A2): the shared runner reader and `orchkit suite`'s BROKEN paths.

`runner_profiles.read_run` reads the pass and fail counts and the first error block of a run from one real
output sample per runner (pytest, cargo, go, jest, vitest, bats; none of them needs a Python project). Output no
profile reads keeps a bounded tail. `suite` labels a first run killed by SIGKILL `killed (memory cap?)`, and on a
timeout or any BROKEN first run prints the counts and the first error block instead of the last three lines.
"""

import importlib.util
import os
import stat
import sys
import textwrap
from pathlib import Path

import pytest

from orchkit import config, suite

PLUGIN = Path(__file__).resolve().parents[2] / "plugins" / "supespec"
PROFILES = PLUGIN / "scripts" / "runner_profiles.py"


def _load():
    spec = importlib.util.spec_from_file_location("runner_profiles_under_test", PROFILES)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # a dataclass resolves its module through sys.modules
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def rp():
    return _load()


PYTEST_OUT = """\
============================= test session starts ==============================
collected 3 items

tests/test_a.py .F.                                                      [100%]

=================================== FAILURES ===================================
___________________________________ test_b _____________________________________

    def test_b():
>       assert 1 == 2
E       assert 1 == 2

tests/test_a.py:5: AssertionError
=========================== short test summary info ============================
FAILED tests/test_a.py::test_b - assert 1 == 2
========================= 1 failed, 2 passed in 0.03s ==========================
"""

CARGO_OUT = """\
   Compiling demo v0.1.0 (/w/demo)
    Finished test profile [unoptimized + debuginfo] target(s) in 0.50s
     Running unittests src/lib.rs (target/debug/deps/demo-abc)

running 3 tests
test tests::a ... ok
test tests::b ... FAILED
test tests::c ... ok

failures:

---- tests::b stdout ----
thread 'tests::b' panicked at src/lib.rs:9:9:
assertion `left == right` failed
  left: 1
 right: 2
note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace


failures:
    tests::b

test result: FAILED. 2 passed; 1 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s

error: test failed, to rerun pass `--lib`
"""

GO_OUT = """\
=== RUN   TestA
--- PASS: TestA (0.00s)
=== RUN   TestB
    b_test.go:9: got 1, want 2
--- FAIL: TestB (0.00s)
=== RUN   TestC
--- PASS: TestC (0.00s)
FAIL
FAIL\texample.com/demo\t0.002s
FAIL
"""

JEST_OUT = """\
 FAIL  src/sum.test.js
  ● sum › adds

    expect(received).toBe(expected) // Object.is equality

    Expected: 3
    Received: 2

      4 |   expect(sum(1, 1)).toBe(3);

      at Object.toBe (src/sum.test.js:4:21)

  ● sum › other

    second failure text

Test Suites: 1 failed, 1 total
Tests:       2 failed, 1 passed, 3 total
Snapshots:   0 total
Time:        0.5 s
"""

VITEST_OUT = """\
 ❯ src/sum.test.ts (2 tests | 1 failed) 3ms
   × adds 2ms
   ✓ other

⎯⎯⎯⎯⎯⎯⎯ Failed Tests 1 ⎯⎯⎯⎯⎯⎯⎯

 FAIL  src/sum.test.ts > adds
AssertionError: expected 2 to be 3 // Object.is equality

- Expected
+ Received

- 3
+ 2

 ❯ src/sum.test.ts:4:21

⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯ [1/1]⎯

 Test Files  1 failed (1)
      Tests  1 failed | 1 passed (2)
"""

BATS_OUT = """\
1..3
ok 1 first
not ok 2 second
# (in test file t.bats, line 5)
#   `[ "$a" = "b" ]' failed
ok 3 third
"""

SAMPLES = {
    "pytest": (PYTEST_OUT, 2, 1, "test_b", ["assert 1 == 2", "AssertionError"], ["short test summary"]),
    "cargo": (CARGO_OUT, 2, 1, "---- tests::b stdout ----", ["left: 1", "right: 2"], ["failures:", "test result:"]),
    "go": (GO_OUT, 2, 1, "=== RUN   TestB", ["got 1, want 2", "--- FAIL: TestB"], ["TestC"]),
    "jest": (JEST_OUT, 1, 2, "● sum › adds", ["Expected: 3", "Received: 2"], ["second failure text", "Test Suites:"]),
    "vitest": (VITEST_OUT, 1, 1, "FAIL  src/sum.test.ts > adds", ["expected 2 to be 3", "src/sum.test.ts:4:21"], ["Test Files"]),
    "bats": (BATS_OUT, 2, 1, "not ok 2 second", ["`[ \"$a\" = \"b\" ]' failed"], ["third"]),
}


@pytest.mark.parametrize("runner", sorted(SAMPLES))
def test_read_run_counts_and_first_error_block(rp, runner):
    out, passed, failed, first, inside, outside = SAMPLES[runner]
    read = rp.read_run(out)
    assert read.runner == runner
    assert (read.passed, read.failed) == (passed, failed)
    assert first in read.error_block[0] or first.strip("_ ") in read.error_block[0]
    block = "\n".join(read.error_block)
    for text in inside:
        assert text in block
    for text in outside:
        assert text not in block


def test_read_run_error_block_is_bounded(rp):
    out = PYTEST_OUT.replace("E       assert 1 == 2\n", "E       assert 1 == 2\n" + "E       more\n" * 100)
    read = rp.read_run(out, max_lines=7)
    assert read.runner == "pytest"
    assert len(read.error_block) == 7


def test_unknown_runner_gives_bounded_tail(rp):
    out = "\n".join(f"line {n}" for n in range(100)) + "\n"
    read = rp.read_run(out, max_lines=10)
    assert read.runner is None
    assert (read.passed, read.failed) == (None, None)
    assert read.error_block == [f"line {n}" for n in range(90, 100)]
    assert rp.read_run("", max_lines=10).error_block == []


def test_unknown_runner_uses_the_project_pattern_when_one_is_set(rp):
    out = "starting\nall quiet\nBOOM in module x\ndetail 1\ndetail 2\n"
    read = rp.read_run(out, pattern=r"^BOOM", max_lines=2)
    assert read.error_block == ["BOOM in module x", "detail 1"]
    assert read.runner is None
    assert rp.read_run(out, pattern=r"^NOTHERE").error_block == out.splitlines()
    assert rp.read_run(out, pattern="(unclosed").error_block == out.splitlines()  # a bad regex never breaks a BROKEN print


def test_a_traceback_without_a_failures_section_is_the_first_error_block(rp):
    out = ("tests/test_a.py ..F\n"
           "Traceback (most recent call last):\n  File \"x.py\", line 3, in f\n    g()\nValueError: first boom\n"
           "Traceback (most recent call last):\n  File \"y.py\", line 3, in f\n    g()\nKeyError: second\n")
    read = rp.read_run(out)
    assert read.runner == "pytest"
    assert (read.passed, read.failed) == (2, 1)
    assert read.error_block[0].startswith("Traceback")
    assert read.error_block[-1] == "ValueError: first boom"


def test_validate_report_still_judges_red_runs_through_the_moved_profiles(rp):
    # the move out of validate-report is a pure move: the classifiers are the ones it uses
    assert rp.classify_red_run(PYTEST_OUT, True) is None
    assert rp.classify_red_run(CARGO_OUT) is None
    assert "not a red run" in rp.classify_red_run(GO_OUT.replace("--- FAIL", "--- PASS"))
    assert rp.classify_red_run("nothing here") == rp.RED_RUN_NEEDS


# --- the suite verb -----------------------------------------------------------------------------------


def _script(tmp_path, body):
    path = tmp_path / "bin" / "pytest"
    path.parent.mkdir(exist_ok=True)
    path.write_text("#!/bin/sh\n" + textwrap.dedent(body))
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(suite, "KILL_AFTER_S", 5)
    monkeypatch.chdir(tmp_path)
    ctx = {"cfg": config.defaults(), "repo_root": tmp_path, "worktree_root": tmp_path, "state_dir": tmp_path / "state",
           "budget_s": 160, "command": "suite"}

    def run(script, *flags):
        return suite.main([*flags, "--", script], ctx)

    run.ctx = ctx
    run.tmp = tmp_path
    return run


def test_suite_labels_exit_137_killed_memory_cap(world, capsys):
    script = _script(world.tmp, "echo 'tests/test_a.py ..'\nexit 137\n")
    assert world(script, "--timeout", "30") == 2
    assert "suite: BROKEN, killed (memory cap?)" in capsys.readouterr().err


def test_suite_labels_exit_minus_9_killed_memory_cap(world, capsys):
    script = _script(world.tmp, "echo 'tests/test_a.py ..'\nkill -9 $$\n")
    assert world(script, "--timeout", "30") == 2
    assert "suite: BROKEN, killed (memory cap?)" in capsys.readouterr().err


def test_suite_timeout_prints_partial_counts_and_first_traceback(world, capsys):
    script = _script(world.tmp, """\
        echo 'tests/test_a.py ..F'
        echo 'Traceback (most recent call last):'
        echo '  File "x.py", line 3, in f'
        echo 'ValueError: first boom'
        echo 'Traceback (most recent call last):'
        echo 'KeyError: second'
        exec sleep 60
        """)
    assert world(script, "--timeout", "1") == 2
    err = capsys.readouterr().err
    assert "suite: BROKEN, the run made no progress for 1s" in err
    assert "2 passed" in err and "1 failed" in err
    assert "ValueError: first boom" in err
    assert "KeyError: second" not in err


def test_suite_broken_run_prints_first_error_block_not_last_three_lines(world, capsys):
    tail = "=============================== warnings summary ===============================\n"
    tail += "".join(f"warning line {n}\n" for n in range(8))
    head = PYTEST_OUT.split("=========================== short")[0]
    script = _script(world.tmp, f"cat <<'EOF'\n{head}{tail}EOF\nexit 2\n")
    assert world(script, "--timeout", "30") == 2
    err = capsys.readouterr().err
    assert "suite: BROKEN, interrupted, internal error or usage error: exit 2" in err
    assert "assert 1 == 2" in err and "AssertionError" in err
    assert "first error block" in err
    assert "warning line 7" not in err


def test_suite_no_summary_run_prints_the_first_error_block(world, capsys):
    script = _script(world.tmp, f"cat <<'EOF'\n{CARGO_OUT}EOF\nexit 1\n")
    assert world(script, "--timeout", "30") == 2
    err = capsys.readouterr().err
    assert "suite: BROKEN, the command exited 1 with no pytest summary line" in err
    assert "1 failed" in err and "left: 1" in err
    assert "test result:" not in err.split("first error block", 1)[-1]


def test_read_run_says_when_its_block_is_only_a_bounded_tail(rp):
    assert rp.read_run("tests/test_a.py ..F\n").is_tail is True  # a known runner, no error block yet
    assert rp.read_run("noise\nmore noise\n").is_tail is True
    assert rp.read_run(PYTEST_OUT).is_tail is False
    assert rp.read_run("a\nBOOM x\nb\n", pattern=r"^BOOM").is_tail is False
    assert rp.read_run("a\nb\n", pattern=r"^NOTHERE").is_tail is True


def test_suite_killed_run_with_only_a_progress_line_does_not_claim_an_error_block(world, capsys):
    script = _script(world.tmp, "echo 'tests/test_a.py ..F'\nkill -9 $$\n")
    assert world(script, "--timeout", "30") == 2
    err = capsys.readouterr().err
    assert "suite: BROKEN, killed (memory cap?)" in err
    assert "first error block" not in err
    assert "suite: output (bounded):" in err and "..F" in err


def test_suite_says_so_when_the_runner_reader_cannot_be_loaded(world, capsys, monkeypatch):
    monkeypatch.setattr(suite, "_PROFILES", False)
    monkeypatch.setattr(suite, "PROFILES_PATH", world.tmp / "missing" / "runner_profiles.py")
    script = _script(world.tmp, "echo 'tests/test_a.py ..'\necho 'last words'\nexit 2\n")
    assert world(script, "--timeout", "30") == 2
    err = capsys.readouterr().err
    notes = [ln for ln in err.splitlines() if ln.startswith("NOTE:")]
    assert len(notes) == 1 and "runner_profiles.py" in notes[0] and "could not be loaded" in notes[0], err
    assert err.index("NOTE:") < err.index("suite: last output:") and "last words" in err


def test_suite_prints_no_loader_note_when_the_runner_reader_loads(world, capsys):
    script = _script(world.tmp, "echo 'tests/test_a.py ..'\nexit 2\n")
    assert world(script, "--timeout", "30") == 2
    assert "NOTE:" not in capsys.readouterr().err


def test_suite_broken_run_with_an_unknown_runner_keeps_a_bounded_tail(world, capsys):
    script = _script(world.tmp, "n=0\nwhile [ $n -lt 100 ]; do echo \"noise $n\"; n=$((n+1)); done\nexit 2\n")
    assert world(script, "--timeout", "30") == 2
    err = capsys.readouterr().err
    assert "noise 99" in err
    assert "noise 0\n" not in err
    assert err.count("noise") <= 40


def test_suite_broken_run_uses_the_project_red_run_pattern_for_an_unknown_runner(world, capsys):
    world.ctx["cfg"]["red_run"]["pattern"] = r"^BOOM"
    script = _script(world.tmp, "echo start\necho 'BOOM in module x'\necho detail\nexit 2\n")
    assert world(script, "--timeout", "30") == 2
    err = capsys.readouterr().err
    assert "BOOM in module x" in err
    assert "start" not in err


def test_control_a_normal_exit_1_run_classifies_as_before(world, capsys):
    script = _script(world.tmp, """\
        case "$*" in
          *--help*) exit 0;;
          *::*) echo '1 passed in 0.01s'; exit 0;;
        esac
        echo '=========================== short test summary info ============================'
        echo 'FAILED tests/test_t.py::test_x - assert False'
        echo '========================= 1 failed in 0.01s ==========================='
        exit 1
        """)
    assert world(script, "--timeout", "30") == 0
    captured = capsys.readouterr()
    assert "FLAKE tests/test_t.py::test_x" in captured.out
    assert "suite: 1 failed first run, 1 flake, 0 pre-existing, 0 new" in captured.out
    assert "BROKEN" not in captured.err


def test_control_a_green_run_is_green(world, capsys):
    script = _script(world.tmp, "echo '3 passed in 0.01s'\nexit 0\n")
    assert world(script, "--timeout", "30") == 0
    assert capsys.readouterr().out.startswith("GREEN")


def test_the_suite_loads_the_reader_by_path_under_isolated_mode():
    # `python3 -I` leaves the scripts directory off sys.path: suite.py must load runner_profiles by explicit path
    src = (PLUGIN / "orchkit" / "suite.py").read_text()
    assert "runner_profiles" in src and "spec_from_file_location" in src
    assert os.path.isfile(PROFILES)
