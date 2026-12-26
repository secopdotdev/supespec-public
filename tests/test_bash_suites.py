"""Run this repo's bash test suites under pytest, so one command runs everything.

Why this file exists
--------------------
A bash suite that only runs when somebody remembers to run it does not protect
anything. Wiring the suites in here means `pytest tests/` picks up a new suite
with no second place to remember.

Discovery is a glob over roots that hold only real suites, guarded by
`test_discovery_floor` below -- a broken glob that finds nothing must fail,
never pass vacuously.

Note on skips: a run that treats a pytest skip as a failure still cannot see a
skip printed inside a bash suite. So `run_suite` fails any suite whose output
carries a `SKIP` line. The one exception is a `SKIP(absent: <name>)` line for a
dependency `dep_guards` finds truly absent: the suite must still exit 0, and the
test is then reported skipped with that reason. A missing or non-executable suite
is a failure.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

import dep_guards

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.append(str(REPO_ROOT / "plugins" / "supespec"))
from orchkit import stall  # noqa: E402

# Globs, relative to the repo root, over directories that contain only real
# bash test suites. Deliberately not a repo-wide `test*.sh` sweep: that would
# also collect fixture scripts that are not suites.
SUITE_GLOBS = ("supespec/*/tests/test_*.sh",)

# Raise this when suites are added; never lower it to make a red run green.
# Equals the live count of SUITE_GLOBS matches.
MINIMUM_EXPECTED_SUITES = 4

# A suite line that reports a skip: "SKIP: ..." or "<marker> SKIP: ...".
SKIP_LINE = re.compile(r"^\W*SKIP\b", re.MULTILINE)
# The one skip a suite may report: "⊘ SKIP(absent: <name>): ...", and only while dep_guards finds <name> absent.
ABSENT_LINE = re.compile(r"^\W*SKIP\(absent: ([^)]+)\)")


def skip_lines(output: str) -> list[str]:
    return [line for line in output.splitlines() if SKIP_LINE.match(line)]


# Task 12: suites whose fixture projects are built under the temp root and must never see the repository that can hold it.
# flow-next's config walk-up reads .supespec/orchkit.toml upward, so a temp root inside this repo made its config-offer cases
# find this repo's own config. The ceiling is the suite's temp root, which git (and flow-next's walk) never steps up into.
CEILING_SUITES = frozenset({"test_flow-next.sh"})


# A hung suite must not block the run, and a slow one must not fail for being slow. So there is no total time limit:
# a suite is stopped only after this long with no new output and no CPU use (orchkit/stall.py).
SUITE_STALL_S = 900


def suite_env(suite: Path) -> dict[str, str]:
    env = dict(os.environ)
    if suite.name in CEILING_SUITES:
        root = str(Path(env.get("TMPDIR") or "/tmp").resolve())
        env["GIT_CEILING_DIRECTORIES"] = ":".join(p for p in (env.get("GIT_CEILING_DIRECTORIES"), root) if p)
    return env


def run_suite(suite: Path, stall_s: int = SUITE_STALL_S) -> None:
    """Run one suite; fail on a non-zero exit, a suite stopped for no progress, or any SKIP line in its output."""
    proc = subprocess.Popen(
        ["bash", str(suite)],
        cwd=REPO_ROOT,
        env=suite_env(suite),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,  # same process group as pytest: whatever stops the whole run (Ctrl-C) ends the suite too
    )
    got: dict[str, list[bytes]] = {"out": [], "err": []}
    try:
        stalled = stall.follow(proc, stall_s, lambda name, data: got[name].append(data))
    except BaseException:
        stall.stop(proc, 0)  # an interrupted test must not leave the suite running
        raise
    finally:
        proc.stdout.close()
        proc.stderr.close()
    stdout, stderr = (b"".join(got[name]).decode(errors="replace") for name in ("out", "err"))
    if stalled:
        pytest.fail(f"{suite.name} made no progress for {stall_s} s and was stopped\n--- stdout tail ---\n"
                    f"{stdout[-4000:]}\n--- stderr tail ---\n{stderr[-4000:]}")
    result = subprocess.CompletedProcess(proc.args, proc.returncode, stdout, stderr)
    name = suite.relative_to(REPO_ROOT) if suite.is_relative_to(REPO_ROOT) else suite
    if result.returncode != 0:
        pytest.fail(
            f"{name} exited {result.returncode}\n"
            f"--- stdout ---\n{result.stdout}\n"
            f"--- stderr ---\n{result.stderr}"
        )
    skipped = skip_lines(result.stdout + "\n" + result.stderr)
    absent = {}
    for line in list(skipped):
        match = ABSENT_LINE.match(line)
        if match and match[1] in dep_guards.PRESENT and not dep_guards.PRESENT[match[1]]():
            absent[match[1]] = absent.get(match[1], 0) + 1
            skipped.remove(line)
    if skipped:
        pytest.fail(
            f"{name} reported {len(skipped)} skipped check(s); a skip in a bash "
            f"suite is a failure, not a pass:\n" + "\n".join(skipped)
        )
    if absent:
        named = ", ".join(f"{dep} ({count} check line(s))" for dep, count in sorted(absent.items()))
        pytest.skip(f"{name} passed every other check; absent here: {named}")


def discover_suites() -> list[Path]:
    found: set[Path] = set()
    for pattern in SUITE_GLOBS:
        found.update(p for p in REPO_ROOT.glob(pattern) if p.is_file())
    return sorted(found)


SUITES = discover_suites()


def test_discovery_floor():
    """A glob that silently stops matching must fail, not quietly run nothing."""
    assert len(SUITES) >= MINIMUM_EXPECTED_SUITES, (
        f"discovered only {len(SUITES)} bash suite(s), expected at least "
        f"{MINIMUM_EXPECTED_SUITES}. Either a suite moved and a glob in "
        f"SUITE_GLOBS needs updating, or discovery is broken. Discovered: "
        f"{[str(p.relative_to(REPO_ROOT)) for p in SUITES]}"
    )


@pytest.mark.parametrize("suite", SUITES, ids=lambda p: p.stem)
def test_bash_suite_passes(suite: Path):
    """Each tracked bash suite must exit 0.

    Run with cwd=REPO_ROOT because several suites resolve fixtures relative to
    the repository root. The environment is inherited deliberately: CI's
    provisioning step exports ADAPTER_PLUGIN_CACHE_ROOT, which the adapter
    suites need in order to find the pinned Superpowers plugin.
    """
    run_suite(suite)


def _write_suite(tmp_path: Path, body: str) -> Path:
    script = tmp_path / "suite.sh"
    script.write_text(body)
    return script


def test_suite_with_skip_line_fails(tmp_path: Path):
    """A suite that exits 0 but prints a SKIP line must fail."""
    suite = _write_suite(tmp_path, 'echo "ok 1"\necho "⊘ SKIP: Test 9: not installed"\nexit 0\n')
    with pytest.raises(pytest.fail.Exception, match="skipped"):
        run_suite(suite)


def test_suite_with_bare_skip_line_fails(tmp_path: Path):
    suite = _write_suite(tmp_path, 'echo "SKIP: real script not found"\nexit 0\n')
    with pytest.raises(pytest.fail.Exception, match="skipped"):
        run_suite(suite)


def test_hung_suite_is_stopped_for_no_progress(tmp_path: Path):
    """A hung suite, child processes included, must fail the test instead of blocking the run."""
    suite = _write_suite(tmp_path, 'echo "ok 1"\nsleep 60\n')
    began = time.monotonic()
    with pytest.raises(pytest.fail.Exception, match="made no progress for 1 s"):
        run_suite(suite, stall_s=1)
    assert time.monotonic() - began < 20


def test_slow_suite_that_keeps_working_is_not_stopped(tmp_path: Path):
    """There is no total time limit: a suite that runs past the window but still reports ends with its own result."""
    suite = _write_suite(tmp_path, 'for n in 1 2 3 4 5 6 7 8; do echo "ok $n"; sleep 0.5; done\n')
    began = time.monotonic()
    run_suite(suite, stall_s=2)
    assert time.monotonic() - began > 3.5


def test_suite_without_skip_passes(tmp_path: Path):
    """The gate must not reject a clean suite, nor prose that merely says 'skip'."""
    suite = _write_suite(tmp_path, 'echo "ok 1"\necho "all done, nothing was skipped"\nexit 0\n')
    run_suite(suite)


def test_flow_next_suite_runs_under_a_scratch_home(tmp_path: Path):
    """No flow-next check may read the real HOME: the suite's opening lines move HOME to a scratch folder."""
    real = tmp_path / "real-home"
    real.mkdir()
    suite = REPO_ROOT / "supespec" / "flow-next" / "tests" / "test_flow-next.sh"
    opening = suite.read_text(encoding="utf-8").split("# Test counters")[0]
    script = _write_suite(tmp_path, opening + 'printf "%s\\n%s\\n" "$HOME" "$SUITE_START_HOME"\n')
    out = subprocess.run(["bash", str(script)], env={**os.environ, "HOME": str(real)},
                         capture_output=True, text=True, check=True).stdout.splitlines()
    home, start = out[-2:]
    assert start == str(real)  # the vendor lookup still finds the real plugin cache
    assert home and home != str(real) and not Path(home).is_relative_to(real)


FLOW_NEXT = REPO_ROOT / "plugins" / "supespec" / "skills" / "flow" / "scripts" / "flow-next"


def _flow_next_opening(project: Path, ceiling: str | None) -> subprocess.CompletedProcess:
    """Run flow-next --opening in project; ceiling None leaves GIT_CEILING_DIRECTORIES out of the environment."""
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_CEILING_DIRECTORIES", "ORCHKIT_CONFIG")}
    if ceiling is not None:
        env["GIT_CEILING_DIRECTORIES"] = ceiling
    return subprocess.run(
        ["bash", str(FLOW_NEXT), "--opening"],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
    )


def test_flow_next_config_walk_runs_with_ceiling_unset(tmp_path: Path):
    """ad_config_walk reads GIT_CEILING_DIRECTORIES under set -u: unset must act as empty, not abort the run."""
    project = tmp_path / "project"
    project.mkdir()
    unset = _flow_next_opening(project, None)
    empty = _flow_next_opening(project, "")
    assert "unbound variable" not in unset.stderr, unset.stderr
    assert unset.returncode == empty.returncode, (unset.returncode, empty.returncode, unset.stderr)
    assert unset.stdout == empty.stdout
