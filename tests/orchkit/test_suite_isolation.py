"""orchkit suite: the base run is trusted only when it is observed running base code (canary),
and the solo command follows the CMD's own xdist state."""
import json
import os
import subprocess
import sys

import pytest

from orchkit import suite
from test_suite import FAIL, PASS, _shim, _src_layout, commit, git, only_main_worktree, two, world  # noqa: F401, F811  (world is a fixture)

import dep_guards

needs_base_pytest = pytest.mark.skipif(not dep_guards.base_python_has_pytest(),
                                       reason="the base interpreter cannot import pytest")


HOOK = ("import importlib.abc, importlib.util\n"
        "class _Editable(importlib.abc.MetaPathFinder):  # the shape of setuptools' editable finder: no sys.path entry\n"
        "    def find_spec(self, name, path=None, target=None):\n"
        "        if name == 'pkg':\n"
        "            return importlib.util.spec_from_file_location(name, {init!r}, submodule_search_locations=[])\n"
        "sys.meta_path.append(_Editable())\n")


def test_an_import_hook_into_the_head_tree_is_new(world, capsys, tmp_path):
    base = _src_layout(world, head_ok=False)
    init = world.repo / "src" / "pkg" / "__init__.py"
    assert world.run("--base", base, cmd=[_shim(tmp_path, HOOK.format(init=str(init))), *world.cmd[3:]]) == 1
    out = capsys.readouterr().out
    assert f"NEW tests/test_t.py::test_x (base run imported head code: module pkg {init})\n" in out
    assert "PRE-EXISTING" not in out


def test_a_distribution_installed_from_the_head_tree_is_new(world, capsys, tmp_path):
    base = two(world, FAIL.format(n="x"), FAIL.format(n="x") + "\n# head\n")  # red on both: PRE-EXISTING unless caught
    info = tmp_path / "site" / "pkg-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: pkg\nVersion: 1.0\n")
    (info / "direct_url.json").write_text(json.dumps({"url": world.repo.as_uri(), "dir_info": {}}))  # `pip install .`
    cmd = [_shim(tmp_path, f"sys.path.append({str(tmp_path / 'site')!r})"), *world.cmd[3:]]
    assert world.run("--base", base, cmd=cmd) == 1
    assert f"NEW tests/test_t.py::test_x (base run imported head code: distribution pkg {world.repo})\n" in capsys.readouterr().out


def test_a_head_config_file_above_the_base_worktree_is_new(world, capsys):
    warn = "import warnings\n\ndef test_x():\n    warnings.warn('old api', UserWarning)\n"
    base = commit(world.repo, {"tests/test_t.py": warn}, "base: no pytest config")
    commit(world.repo, {"pytest.ini": "[pytest]\nfilterwarnings = error\n"}, "head: warnings are errors")
    assert world.run("--base", base) == 1  # the base worktree sits under the head tree, so pytest finds head's ini
    out = capsys.readouterr().out
    assert f"NEW tests/test_t.py::test_x (base run imported head code: config {world.repo / 'pytest.ini'})\n" in out
    assert "PRE-EXISTING" not in out


def test_a_path_entry_into_the_head_tree_is_new(world, capsys, monkeypatch):
    base = two(world, FAIL.format(n="x"), FAIL.format(n="x") + "\n# head\n")
    (world.repo / "bin").mkdir()
    monkeypatch.setenv("PATH", f"{world.repo / 'bin'}{os.pathsep}{os.environ['PATH']}")  # direnv's PATH_add bin
    assert world.run("--base", base) == 1
    assert f"NEW tests/test_t.py::test_x (base run imported head code: PATH {world.repo / 'bin'})\n" in capsys.readouterr().out


def test_a_base_run_the_canary_never_saw_is_new(world, capsys, tmp_path):
    base = two(world, FAIL.format(n="x"), FAIL.format(n="x") + "\n# head\n")
    cmd = [_shim(tmp_path, "import os\nos.environ.pop('PYTEST_PLUGINS', None)  # a wrapper that cleans the environment"),
           *world.cmd[3:]]
    assert world.run("--base", base, cmd=cmd) == 1
    out = capsys.readouterr().out
    assert "NEW tests/test_t.py::test_x (base run not observed: the import check did not run)\n" in out
    assert "PRE-EXISTING" not in out
    only_main_worktree(world.repo)  # the canary directory is removed with the base worktree


@needs_base_pytest
def test_a_venv_inside_the_repo_does_not_block_pre_existing(world, capsys):
    base = two(world, FAIL.format(n="x"), FAIL.format(n="x") + "\n# head\n")
    venv = world.repo / ".venv"  # untracked; its site-packages is on sys.path and under the head tree
    subprocess.run([sys.executable, "-m", "venv", "--system-site-packages", "--without-pip", str(venv)], check=True)
    assert world.run("--base", base, cmd=[str(venv / "bin" / "python"), *world.cmd[1:]]) == 0
    assert "PRE-EXISTING tests/test_t.py::test_x\n" in capsys.readouterr().out


def _fake_pytest(tmp_path, body):
    script = tmp_path / "fake" / "pytest"
    script.parent.mkdir(exist_ok=True)
    script.write_text(f"#!/bin/sh\n{body}\n")
    script.chmod(0o755)
    return str(script)


XDIST_HELP = 'case "$*" in *no:xdist*) echo "usage: pytest";; *) echo "  -n numprocesses, --numprocesses=numprocesses";; esac'


@pytest.mark.parametrize("argv, expect", [([], True), (["-p", "no:xdist"], False)])
def test_xdist_is_read_from_the_commands_own_help(tmp_path, argv, expect):
    assert suite._xdist_active([_fake_pytest(tmp_path, XDIST_HELP), *argv], tmp_path) is expect


def test_an_xdist_probe_that_fails_reads_as_inactive(tmp_path):
    assert suite._xdist_active([_fake_pytest(tmp_path, 'echo "--numprocesses"; exit 4')], tmp_path) is False


@pytest.mark.parametrize("extra", [[], ["-p", "no:xdist"]])
def test_the_solo_command_matches_the_commands_xdist_state(world, capsys, extra):
    base = two(world, PASS.format(n="x"), FAIL.format(n="x"))
    assert world.run("--base", base, cmd=[*world.cmd, *extra]) == 1
    assert "NEW tests/test_t.py::test_x\n" in capsys.readouterr().out


SCRATCH_IMPORT = ("import importlib, sys\n\n\ndef test_x(tmp_path):\n    (tmp_path / 'made.py').write_text('X = 1')\n"
                  "    sys.path.insert(0, str(tmp_path))\n    importlib.import_module('made')\n    assert False\n")


def test_code_a_test_writes_under_the_scratch_dir_does_not_block_pre_existing(world, capsys, monkeypatch):
    base = two(world, SCRATCH_IMPORT, SCRATCH_IMPORT + "\n# head\n")
    (world.repo / ".scratch" / "tmp").mkdir(parents=True)
    monkeypatch.setenv("TMPDIR", str(world.repo / ".scratch" / "tmp"))  # the project rule: temp under .scratch
    assert world.run("--base", base) == 0
    assert "PRE-EXISTING tests/test_t.py::test_x\n" in capsys.readouterr().out


def test_a_leak_into_a_sibling_worktree_is_new(world, capsys, tmp_path):
    base = two(world, FAIL.format(n="x"), FAIL.format(n="x") + "\n# head\n")  # red on both: PRE-EXISTING unless caught
    sib = tmp_path / "sib"  # another task's worktree of the same repository, e.g. where a shared venv was `pip install -e`'d
    git(world.repo, "worktree", "add", "--detach", str(sib), "HEAD")
    (sib / "src").mkdir()
    cmd = [_shim(tmp_path, f"sys.path.append({str(sib / 'src')!r})"), *world.cmd[3:]]
    assert world.run("--base", base, cmd=cmd) == 1
    out = capsys.readouterr().out
    assert f"NEW tests/test_t.py::test_x (base run imported head code: sys.path {sib / 'src'})\n" in out
    assert "PRE-EXISTING" not in out


def _canary(monkeypatch, tmp_path, session):
    """Load the canary source as pytest would, run its session hook, return (report text, the module namespace)."""
    out = tmp_path / "report.txt"
    monkeypatch.setenv("ORCHKIT_SUITE_CANARY_OUT", str(out))
    monkeypatch.setenv("ORCHKIT_SUITE_BASE", str(tmp_path / "base"))
    monkeypatch.setenv("ORCHKIT_SUITE_TREES", str(tmp_path / "head"))
    ns = {}
    exec(suite.CANARY_SOURCE, ns)  # noqa: S102
    assert "ORCHKIT_SUITE_CANARY_OUT" not in os.environ  # popped at import: a child pytest of the run never rewrites the report
    ns["pytest_sessionfinish"](session)
    return out.read_text(), ns


def test_a_pytest_without_inipath_reads_as_a_leak_config_not_checked(monkeypatch, tmp_path):
    from types import SimpleNamespace
    text, _ = _canary(monkeypatch, tmp_path, SimpleNamespace(config=SimpleNamespace(inifile="x")))  # pytest before 6.1
    assert text.splitlines()[0] == "LEAK"
    assert "config not checked" in text.splitlines()


def test_a_pytest_with_inipath_outside_the_trees_reads_clean(monkeypatch, tmp_path):
    from types import SimpleNamespace
    text, _ = _canary(monkeypatch, tmp_path, SimpleNamespace(config=SimpleNamespace(inipath=tmp_path / "elsewhere.ini")))
    assert "config not checked" not in text
