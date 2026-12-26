"""`run_is_green` gaps (carry-over of the review fix wave, F1 and F3).

A counted runner that failed to load a suite, a pattern runner that ended in `make: *** Error 2`, and a go run with an
`ok` line plus `panic:` are not green. A genuinely green output of every runner profile still is.
"""

import importlib.util
import re
import sys
from pathlib import Path

import pytest

PROFILES = Path(__file__).resolve().parents[2] / "plugins" / "supespec" / "scripts" / "runner_profiles.py"


@pytest.fixture(scope="module")
def rp():
    spec = importlib.util.spec_from_file_location("runner_profiles_green_under_test", PROFILES)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


JEST_LOAD_FAIL = """\
 FAIL  src/broken.test.js
  ● Test suite failed to run

    Cannot find module './missing' from 'src/broken.test.js'

 PASS  src/sum.test.js

Test Suites: 1 failed, 1 passed, 2 total
Tests:       3 passed, 3 total
"""

VITEST_LOAD_FAIL = """\
 FAIL  src/broken.test.ts [ src/broken.test.ts ]
Error: Failed to resolve import "./missing" from "src/broken.test.ts". Does the file exist?

 Test Files  1 failed | 1 passed (2)
      Tests  3 passed (3)
"""

MAKE_ERROR = """\
running checks
check one ok
make: *** [Makefile:4: test] Error 2
"""

GO_OK_PANIC = """\
ok  \texample.com/a\t0.002s
panic: runtime error: index out of range [recovered]
goroutine 1 [running]:
"""

GREEN = {
    "pytest": "tests/test_a.py ..   [100%]\n\n============================== 2 passed in 0.03s ===============================\n",
    "cargo": "running 2 tests\ntest a ... ok\ntest b ... ok\n\ntest result: ok. 2 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out\n",
    "go -v": "=== RUN   TestA\n--- PASS: TestA (0.00s)\nPASS\nok  \texample.com/a\t0.002s\n",
    "go": "ok  \texample.com/a\t0.002s\n",
    "jest": " PASS  src/sum.test.js\n\nTest Suites: 1 passed, 1 total\nTests:       3 passed, 3 total\n",
    "vitest": " ✓ src/sum.test.ts (3 tests) 3ms\n\n Test Files  1 passed (1)\n      Tests  3 passed (3)\n",
    "bats": "1..2\nok 1 first\nok 2 second\n",
}


def _pattern():
    return re.compile(r"FAILED")


@pytest.mark.parametrize("name", sorted(GREEN))
def test_a_genuinely_green_output_of_every_runner_profile_is_green(rp, name):
    assert rp.run_is_green(GREEN[name], False, None) is True


def test_a_jest_suite_that_failed_to_load_is_not_green(rp):
    assert rp.run_is_green(JEST_LOAD_FAIL, False, None) is False


def test_a_vitest_suite_that_failed_to_load_is_not_green(rp):
    assert rp.run_is_green(VITEST_LOAD_FAIL, False, None) is False


def test_a_pattern_runner_ending_in_make_error_is_not_green(rp):
    assert rp.run_is_green(MAKE_ERROR, False, _pattern) is False


def test_a_pattern_runner_without_an_error_is_green(rp):
    assert rp.run_is_green("running checks\ncheck one ok\n", False, _pattern) is True


def test_a_go_ok_line_with_a_panic_and_no_fail_line_is_not_green(rp):
    assert rp.run_is_green(GO_OK_PANIC, False, None) is False


def test_a_go_failed_package_is_not_green(rp):
    assert rp.run_is_green("ok  \texample.com/a\t0.002s\nFAIL\texample.com/b\t0.002s\n", False, None) is False


def test_a_go_build_failure_is_not_green(rp):
    assert rp.run_is_green("ok  \texample.com/a\t0.002s\nFAIL\texample.com/b [build failed]\n", False, None) is False


def test_a_go_output_without_counts_or_ok_line_is_not_green(rp):
    assert rp.run_is_green("=== RUN   TestA\nPASS\n", False, None) is False


MAKE_NO_RULE = "running checks\nmake: *** No rule to make target 'tests'.  Stop.\n"
MAKE_INDENTED = "running checks\n  make: *** [t] Error 1\n"
GO_V_BARE_PANIC = "=== RUN   TestA\npanic: this is only printed text\n--- PASS: TestA (0.00s)\nPASS\nok  \texample.com/a\t0.002s\n"
GO_V_REAL_PANIC = "=== RUN   TestA\npanic: boom\n\ngoroutine 7 [running]:\nmain.f()\nFAIL\texample.com/a\t0.002s\n"


def test_a_pattern_runner_ending_in_make_no_rule_is_not_green(rp):
    assert rp.run_is_green(MAKE_NO_RULE, False, _pattern) is False


def test_a_pattern_runner_with_an_indented_make_line_is_green(rp):
    """make never indents its own error line; an indented one is quoted output inside a green run."""
    assert rp.run_is_green(MAKE_INDENTED, False, _pattern) is True


def test_a_green_go_v_run_printing_a_bare_panic_line_stays_green(rp):
    assert rp.run_is_green(GO_V_BARE_PANIC, False, None) is True


def test_a_real_go_panic_with_a_goroutine_line_is_not_green(rp):
    assert rp.run_is_green(GO_V_REAL_PANIC, False, None) is False
    assert rp.run_is_green("ok  \texample.com/a\t0.002s\npanic: x\n\ngoroutine 1 [running]:\n", False, None) is False
