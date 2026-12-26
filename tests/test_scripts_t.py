"""scripts/t runs the whole suite in parallel when pytest-xdist is installed, and needs it for nothing."""
import os
import subprocess
from pathlib import Path

import pytest

T = Path(__file__).resolve().parents[1] / "scripts" / "t"


def _pytest_args(tmp_path: Path, args: list[str], has_xdist: bool, workers: str = "3") -> list[str]:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    fake = tmp_path / "fake-pytest"
    fake.write_text('#!/usr/bin/env bash\nprintf "%s\\n" "$@"\n')
    fake.chmod(0o755)
    env = {**os.environ, "PYTEST": str(fake), "T_PYTHON": "true" if has_xdist else "false", "T_WORKERS": workers}
    env.pop("GIT_CEILING_DIRECTORIES", None)
    out = subprocess.run(["bash", str(T), *args], cwd=tmp_path, env=env, capture_output=True, text=True, check=True)
    return out.stdout.splitlines()


@pytest.mark.parametrize("args", [["tests/"], ["tests", "-rs"]])
def test_the_whole_suite_runs_on_workers_when_xdist_is_installed(tmp_path, args):
    assert "-n" in _pytest_args(tmp_path, args, has_xdist=True)


def test_the_whole_suite_uses_every_core_unless_told_a_count(tmp_path):
    got = _pytest_args(tmp_path, ["tests/"], has_xdist=True, workers="")
    assert got[got.index("-n") + 1] == "auto"


@pytest.mark.parametrize("args,has_xdist", [
    (["tests/"], False),  # xdist is not required
    (["tests/test_x.py", "-x"], True),  # a targeted run stays serial
    (["tests/", "-n0"], True),  # the caller's own count wins
    (["tests/", "-n", "2"], True),
])
def test_no_worker_count_is_added(tmp_path, args, has_xdist):
    got = _pytest_args(tmp_path, args, has_xdist)
    assert got.count("3") == 0, got
