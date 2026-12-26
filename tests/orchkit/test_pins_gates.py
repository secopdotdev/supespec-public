import os
import subprocess

import pytest

from orchkit import parallel

GATE = "GATE TESTS: tests/test_a.py tests/test_b.py::test_x"


def repo_with(tmp_path, rules):
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "tests" / "test_a.py").write_text("x\n")
    if rules is not None:
        (repo / ".supespec").mkdir()
        (repo / ".supespec" / "project-rules.md").write_text(rules)
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    subprocess.run(["git", "init", "-q", str(repo)], check=True, env=env, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, env=env, capture_output=True)
    plan = tmp_path / "plan.md"
    plan.write_text("# Plan\n\n### Task 1: t\n\nDepends: none\nPins: none\n\n**Files:**\n- Modify: `src/registry.py`\n")
    return repo, plan


def pins(tmp_path, capsys, rules):
    repo, plan = repo_with(tmp_path, rules)
    rc = parallel.main(["pins", str(plan), "--root", str(repo)], {"cfg": {}})
    return rc, capsys.readouterr().out.splitlines()


def test_pins_prints_gate_tests_from_project_rules(tmp_path, capsys):
    rc, out = pins(tmp_path, capsys, "# Rules\n\n- **Gate tests:** `tests/test_a.py`, `tests/test_b.py::test_x`\n")
    assert [l for l in out if l.startswith("GATE TESTS:")] == [GATE]


def test_pins_prints_no_gate_line_without_the_rule(tmp_path, capsys):
    assert pins(tmp_path, capsys, "# Rules\n\nPin search: nomatch{stem}\n") == (0, [])


@pytest.mark.parametrize("line", [
    "Gate tests: tests/test_a.py tests/test_b.py::test_x",
    "**Gate tests:** `tests/test_a.py`, `tests/test_b.py::test_x`",
    "- Gate tests: `tests/test_a.py`,`tests/test_b.py::test_x`",
    "* **Gate tests**: tests/test_a.py, tests/test_b.py::test_x",
    "  - gate tests: tests/test_a.py  tests/test_b.py::test_x",
])
def test_pins_gate_line_accepts_the_same_label_shapes_as_pin_search(tmp_path, capsys, line):
    assert pins(tmp_path, capsys, f"# Rules\n\n{line}\n")[1] == [GATE]


def test_pins_exit_code_is_unchanged_by_gate_tests(tmp_path, capsys):
    assert pins(tmp_path, capsys, "Gate tests: `tests/test_a.py`\n")[0] == 0
