"""scripts/t-changed selects tests from changed files; every doubt falls back to the full suite."""
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "t-changed"
ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t",
       "GIT_COMMITTER_EMAIL": "t@x", "PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": "/nonexistent"}


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=ENV)


def write(repo, rel, text="x\n"):
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    write(tmp_path, "tests/test_alpha.py", "import widget_tool\n")
    write(tmp_path, "tests/test_beta.py", "print('other')\n")
    write(tmp_path, "tests/conftest.py")
    write(tmp_path, "tests/orchkit/conftest.py")
    write(tmp_path, "tests/orchkit/test_gamma.py", "# gamma\n")
    write(tmp_path, "src/widget_tool.py")
    write(tmp_path, "scripts/t")
    write(tmp_path, ".github/workflows/ci.yml")
    write(tmp_path, "plugins/supespec/.claude-plugin/plugin.json")
    write(tmp_path, "plugins/supespec/config.toml")
    write(tmp_path, "notes/unrelated.txt")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "base")
    git(tmp_path, "checkout", "-q", "-b", "feature")
    return tmp_path


def run(repo):
    r = subprocess.run([sys.executable, str(SCRIPT), "--dry-run", "--base", "main"], cwd=repo,
                       capture_output=True, text=True, env=ENV, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout


def commit(repo, rel, text="changed\n"):
    write(repo, rel, text)
    git(repo, "add", rel)
    git(repo, "commit", "-q", "-m", "c")


def test_empty_diff_selects_nothing(repo):
    out = run(repo)
    assert "no tests selected" in out and "FULL" not in out


def test_changed_test_selects_itself(repo):
    commit(repo, "tests/test_beta.py", "print('new')\n")
    out = run(repo)
    assert "tests/test_beta.py" in out and "test_alpha" not in out and "FULL" not in out


def test_changed_test_also_selects_its_importers(repo):
    write(repo, "tests/orchkit/test_delta.py", "from test_gamma import helper\n")
    write(repo, "tests/orchkit/test_eps.py", "def f():\n    from test_delta import x\n")
    write(repo, "tests/orchkit/test_statefile.py")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "t")
    git(repo, "branch", "-f", "main", "HEAD")
    commit(repo, "tests/orchkit/test_gamma.py")
    out = run(repo)
    assert "selected 4 test file(s)" in out and "FULL" not in out
    for name in ("gamma", "delta", "eps", "statefile"):
        assert f"tests/orchkit/test_{name}.py" in out


def test_a_helper_importing_a_changed_test_is_full(repo):
    write(repo, "tests/orchkit/conftest.py", "import test_gamma\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "t")
    git(repo, "branch", "-f", "main", "HEAD")
    commit(repo, "tests/orchkit/test_gamma.py")
    assert "FELL BACK TO FULL SUITE" in run(repo)


def test_source_py_is_full_even_when_a_test_names_it(repo):
    commit(repo, "src/widget_tool.py")
    out = run(repo)
    assert "FELL BACK TO FULL SUITE" in out and "src/widget_tool.py" in out


def test_uncommitted_change_counts(repo):
    write(repo, "src/widget_tool.py", "dirty\n")
    assert "FELL BACK TO FULL SUITE" in run(repo)


@pytest.mark.parametrize("rel", [
    "tests/conftest.py", "tests/orchkit/conftest.py", ".github/workflows/ci.yml", "scripts/t",
    "plugins/supespec/.claude-plugin/plugin.json", "plugins/supespec/config.toml",
    "notes/unrelated.txt", "setup.py",
])
def test_full_suite_fallbacks(repo, rel):
    commit(repo, rel)
    out = run(repo)
    assert "FELL BACK TO FULL SUITE" in out
    assert "tests/\n" in out or "full-suite trigger" in out


@pytest.mark.parametrize("rel", [
    "tests/contracts/conftest.py", "conftest.py", "pytest.ini", "tox.ini", "setup.cfg",
    "pyproject.toml", ".coveragerc", "tests/sub/pytest.ini", "pkg/pyproject.toml",
])
def test_pytest_config_at_any_depth_is_full(repo, rel):
    commit(repo, rel)
    out = run(repo)
    assert "FELL BACK TO FULL SUITE" in out and "full-suite trigger" in out


@pytest.mark.parametrize("rel", [
    "pytest.toml", ".pytest.toml", "tests/__init__.py", "tests/sub/__init__.py", "foo.cfg",
    "Makefile", ".editorconfig", "src/data.json", "tests/fixtures/data.txt", "tests/sub/conftest.py",
])
def test_anything_unrecognised_is_full(repo, rel):
    # a test mentions every stem; naming never narrows the scope (the R1 defect)
    write(repo, "tests/test_mentions.py", "pytest foo Makefile .editorconfig data __init__ conftest\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "t")
    git(repo, "branch", "-f", "main", "HEAD")
    out = full_out(repo, rel)
    assert "FELL BACK TO FULL SUITE" in out and rel in out


def test_unresolvable_base_falls_back_to_full(repo):
    r = subprocess.run([sys.executable, str(SCRIPT), "--dry-run", "--base", "nope"], cwd=repo,
                       capture_output=True, text=True, env=ENV, timeout=60)
    assert "FELL BACK TO FULL SUITE" in r.stdout


# ---- review follow-ups: under-selection, --base usage, renames, docs-only ----

def run_raw(repo, *args):
    return subprocess.run([sys.executable, str(SCRIPT), "--dry-run", *args], cwd=repo,
                          capture_output=True, text=True, env=ENV, timeout=60)


def full_out(repo, rel):
    commit(repo, rel)
    return run(repo)


@pytest.mark.parametrize("rel", [
    "plugins/supespec/scripts/supespec_common.py",
    "plugins/supespec/orchkit/__main__.py",
    "plugins/supespec/reference/rule.md",
    "plugins/supespec/orchkit/templates/progress.md",
    "plugins/supespec/orchkit/templates/sub/x.txt",
    "plugins/supespec/hooks.example.json",
    "plugins/supespec/permissions.example.json",
    "plugins/supespec/permissions.unrestricted.example.json",
    "plugins/supespec/templates/report-plan.md",
    "plugins/supespec/hooks/hooks.json",
])
def test_loaded_without_naming_is_full(repo, rel):
    out = full_out(repo, rel)
    assert "FELL BACK TO FULL SUITE" in out


def test_runner_profiles_is_full(repo):
    out = full_out(repo, "plugins/supespec/scripts/runner_profiles.py")
    assert "FELL BACK TO FULL SUITE" in out


def test_rr1_import_socket_added_to_orchkit_is_full(repo):
    write(repo, "plugins/supespec/orchkit/parallel.py", "x = 1\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "base2")
    git(repo, "branch", "-f", "main", "HEAD")
    out = full_out(repo, "plugins/supespec/orchkit/parallel.py")
    assert "FELL BACK TO FULL SUITE" in out and "orchkit/parallel.py" in out


def test_rr2_orchkit_docs_md_is_full(repo):
    out = full_out(repo, "plugins/supespec/orchkit/docs/risk-rubric.md")
    assert "FELL BACK TO FULL SUITE" in out


def test_scripts_tree_is_full(repo):
    assert "FELL BACK TO FULL SUITE" in full_out(repo, "scripts/t-changed")


@pytest.mark.parametrize("args", [["--base"], ["--base", "--dry-run"]])
def test_base_without_value_is_usage_error(repo, args):
    r = subprocess.run([sys.executable, str(SCRIPT), *args], cwd=repo,
                       capture_output=True, text=True, env=ENV, timeout=60)
    assert r.returncode == 64
    assert "Traceback" not in r.stderr and "usage" in r.stderr.lower()


def test_deleted_source_falls_back(repo):
    git(repo, "rm", "-q", "src/widget_tool.py")
    git(repo, "commit", "-q", "-m", "rm")
    out = run(repo)
    assert "FELL BACK TO FULL SUITE" in out and "src/widget_tool.py" in out
    assert "deleted or renamed" in out


def test_renamed_source_falls_back(repo):
    git(repo, "mv", "src/widget_tool.py", "src/widget_renamed.py")
    git(repo, "commit", "-q", "-m", "mv")
    out = run(repo)
    assert "FELL BACK TO FULL SUITE" in out and "deleted or renamed" in out


@pytest.mark.parametrize("rel", [
    "research/x/notes.md", "research/x/deep/final.md",
    "docs/research/a.md", "docs/handoffs/h.md",
])
def test_unscanned_dirs_select_nothing_and_say_why(repo, rel):
    out = full_out(repo, rel)
    assert "no tests selected" in out and "FULL" not in out
    assert "no test scans" in out and rel in out


@pytest.mark.parametrize("rel", [
    "docs/plan.md", "docs/superpowers/plans/p.md", "docs/acceptance/a.md", "progress.md", "README.md",
    "CLAUDE.md", "REVIEW.md", "specs/011/spec.md", "supespec/x/test-a.sh", "tools/t.py",
    "research/x/helper.py", "plugins/supespec/README.md", "plugins/supespec/agents/x.md",
])
def test_everything_else_including_docs_and_root_files_is_full(repo, rel):
    assert "FELL BACK TO FULL SUITE" in full_out(repo, rel)


def test_empty_diff_says_why(repo):
    assert "no tests selected: empty diff" in run(repo)


def test_test_plus_unscanned_doc_selects_only_the_test(repo):
    commit(repo, "research/x/n.md")
    commit(repo, "tests/test_beta.py", "print('new')\n")
    out = run(repo)
    assert "tests/test_beta.py" in out and "FELL BACK" not in out and "test_alpha" not in out


@pytest.mark.parametrize("rel", [
    "plugins/supespec/scripts/supespec_common.py",
    "plugins/supespec/orchkit/__main__.py",
    "plugins/supespec/reference/rule.md",
    "plugins/supespec/orchkit/templates/progress.md",
    "plugins/supespec/templates/report-plan.md",
    "plugins/supespec/hooks/hooks.json",
    "plugins/supespec/hooks.example.json",
    "plugins/supespec/permissions.example.json",
])
def test_loaded_without_naming_is_full_even_when_a_test_names_it(repo, rel):
    write(repo, "tests/test_names_it.py", f"P = '{rel}'\nimport {Path(rel).stem}\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "t")
    assert "FELL BACK TO FULL SUITE" in full_out(repo, rel)
