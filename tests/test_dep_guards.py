"""The skips a bare snapshot needs: allowed only for a dependency this file's probes find truly absent."""
import subprocess
from pathlib import Path

import pytest

import dep_guards
from test_bash_suites import run_suite

def _suite(tmp_path: Path, line: str) -> Path:
    script = tmp_path / "suite.sh"
    script.write_text(f'echo "ok 1"\necho "{line}"\nexit 0\n')
    return script


def test_superpowers_is_absent_only_when_no_install_is_under_the_cache(tmp_path):
    assert not dep_guards.has_superpowers(tmp_path / "cache")
    (tmp_path / "cache/mp/superpowers/1.0/skills/subagent-driven-development").mkdir(parents=True)
    assert dep_guards.has_superpowers(tmp_path / "cache")


def test_an_absent_line_for_a_truly_absent_dependency_skips_with_the_reason(tmp_path, monkeypatch):
    monkeypatch.setitem(dep_guards.PRESENT, "specify", lambda: False)
    with pytest.raises(pytest.skip.Exception, match="absent here: specify"):
        run_suite(_suite(tmp_path, "⊘ SKIP(absent: specify): Test 1"))


def test_an_absent_line_for_a_present_dependency_fails(tmp_path, monkeypatch):
    monkeypatch.setitem(dep_guards.PRESENT, "specify", lambda: True)
    with pytest.raises(pytest.fail.Exception, match="skipped"):
        run_suite(_suite(tmp_path, "⊘ SKIP(absent: specify): Test 1"))


def test_an_absent_line_naming_an_unknown_dependency_fails(tmp_path):
    with pytest.raises(pytest.fail.Exception, match="skipped"):
        run_suite(_suite(tmp_path, "⊘ SKIP(absent: patience): Test 1"))


def test_a_real_failure_beside_an_absent_line_still_fails(tmp_path, monkeypatch):
    monkeypatch.setitem(dep_guards.PRESENT, "specify", lambda: False)
    script = tmp_path / "suite.sh"
    script.write_text('echo "⊘ SKIP(absent: specify): Test 1"\nexit 1\n')
    with pytest.raises(pytest.fail.Exception, match="exited 1"):
        run_suite(script)
