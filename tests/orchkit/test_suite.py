import os
import shlex
import signal
import site
import subprocess
import sys
import time
from pathlib import Path

import pytest

from orchkit import config, suite
from orchkit.checks import disk_budget

import dep_guards

needs_base_pytest = pytest.mark.skipif(not dep_guards.base_python_has_pytest(),
                                       reason="the base interpreter cannot import pytest")

USER_BASE = site.USER_BASE  # read before the conftest points HOME at a temp dir

PASS = "def test_{n}():\n    assert True\n"
FAIL = "def test_{n}():\n    assert False\n"


def git(repo, *argv):
    return subprocess.run(["git", *argv], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


def commit(repo, files, msg):
    for rel, body in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)
    git(repo, "add", *files)
    git(repo, "commit", "-q", "-m", msg)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def world(tmp_path, monkeypatch):
    for key, val in (("GIT_AUTHOR_NAME", "t"), ("GIT_AUTHOR_EMAIL", "t@example.invalid"),
                     ("GIT_COMMITTER_NAME", "t"), ("GIT_COMMITTER_EMAIL", "t@example.invalid")):
        monkeypatch.setenv(key, val)
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    monkeypatch.setenv("PYTHONUSERBASE", USER_BASE)  # the inner pytest still finds a user-site install
    monkeypatch.setattr(suite, "KILL_AFTER_S", 5)
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n")  # what a real project ignores
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-q", "-m", "ignore")

    class World:
        pass

    w = World()
    w.repo = repo
    w.ctx = {"cfg": config.defaults(), "repo_root": repo, "worktree_root": repo, "state_dir": tmp_path / "state",
             "budget_s": 160, "command": "suite"}
    w.cmd = [sys.executable, "-m", "pytest", "tests/test_t.py", "-q", "-p", "no:cacheprovider"]
    monkeypatch.chdir(repo)

    def run(*flags, cmd=None):
        return suite.main([*flags, "--", *(cmd or w.cmd)], w.ctx)

    w.run = run
    return w


def only_main_worktree(repo):
    listed = git(repo, "worktree", "list").splitlines()
    assert len(listed) == 1, listed
    assert not (repo / ".scratch" / "orchkit-suite").exists()


def two(world, base_body, head_body):
    base = commit(world.repo, {"tests/test_t.py": base_body}, "base")
    commit(world.repo, {"tests/test_t.py": head_body}, "head")
    return base


def test_green_run_exits_0_and_prints_green(world, capsys):
    commit(world.repo, {"tests/test_t.py": PASS.format(n="a")}, "base")
    assert world.run() == 0
    out = capsys.readouterr().out
    assert out.startswith("GREEN")
    assert "0 failed first run" in out


def test_a_test_that_passes_alone_is_flake_exit_0(world, capsys, tmp_path):
    marker = tmp_path / "marker"
    body = (f"import os\n\ndef test_flaky():\n    if not os.path.exists({str(marker)!r}):\n"
            f"        open({str(marker)!r}, 'w').close()\n        assert False\n")
    base = two(world, body, body + "\n# head\n")
    assert world.run("--base", base) == 0
    out = capsys.readouterr().out
    assert "FLAKE tests/test_t.py::test_flaky\n" in out
    assert "1 failed first run, 1 flake, 0 pre-existing, 0 new" in out
    only_main_worktree(world.repo)


def test_a_test_that_fails_alone_and_on_base_is_pre_existing_exit_0(world, capsys):
    base = two(world, FAIL.format(n="bad"), FAIL.format(n="bad") + "\n# head\n")
    assert world.run("--base", base) == 0
    out = capsys.readouterr().out
    assert "PRE-EXISTING tests/test_t.py::test_bad\n" in out
    assert "0 new" in out
    only_main_worktree(world.repo)


def test_a_test_that_fails_alone_and_passes_on_base_is_new_exit_1(world, capsys):
    base = two(world, PASS.format(n="x"), FAIL.format(n="x"))
    assert world.run("--base", base) == 1
    out = capsys.readouterr().out
    assert "NEW tests/test_t.py::test_x\n" in out
    assert "1 new" in out
    only_main_worktree(world.repo)


def test_mixed_table_lists_each_node_once_with_its_class(world, capsys, tmp_path):
    marker = tmp_path / "marker"
    base_body = PASS.format(n="new") + FAIL.format(n="old")
    head_body = (FAIL.format(n="new") + FAIL.format(n="old")
                 + f"import os\n\ndef test_flaky():\n    if not os.path.exists({str(marker)!r}):\n"
                   f"        open({str(marker)!r}, 'w').close()\n        assert False\n")
    base = two(world, base_body, head_body)
    assert world.run("--base", base) == 1
    lines = capsys.readouterr().out.splitlines()
    nodes = [ln for ln in lines if not ln.startswith("suite:")]
    assert sorted(nodes) == sorted([
        "NEW tests/test_t.py::test_new", "PRE-EXISTING tests/test_t.py::test_old", "FLAKE tests/test_t.py::test_flaky"])
    assert lines[-1] == "suite: 3 failed first run, 1 flake, 1 pre-existing, 1 new"


def test_known_flakes_file_marks_flakes_known(world, capsys, tmp_path):
    marker = tmp_path / "marker"
    body = (f"import os\n\ndef test_flaky():\n    if not os.path.exists({str(marker)!r}):\n"
            f"        open({str(marker)!r}, 'w').close()\n        assert False\n")
    base = two(world, body, body + "\n# head\n")
    flakes = tmp_path / "flakes.txt"
    flakes.write_text("# known\n\ntests/test_t.py::test_fla\n")
    assert world.run("--base", base, "--flakes", str(flakes)) == 0
    assert "FLAKE tests/test_t.py::test_flaky (known)\n" in capsys.readouterr().out


def test_no_pytest_summary_and_nonzero_exit_is_broken_2(world, capsys):
    commit(world.repo, {"tests/test_t.py": PASS.format(n="a")}, "base")
    got = world.run(cmd=[sys.executable, "-m", "pytest", "-c", "/nonexistent/none.ini", "-q"])
    assert got == 2
    assert "BROKEN" in capsys.readouterr().err


def test_main_run_timeout_is_broken_2(world, capsys):
    commit(world.repo, {"tests/test_t.py": "import time\n\ndef test_slow():\n    time.sleep(60)\n"}, "base")
    assert world.run("--timeout", "2") == 2
    assert "made no progress for 2s" in capsys.readouterr().err
    only_main_worktree(world.repo)


def test_a_run_longer_than_the_timeout_that_still_works_ends_with_its_result(world, capsys):
    busy = "import time\n\ndef test_busy():\n    end = time.monotonic() + 5\n    while time.monotonic() < end:\n        pass\n"
    commit(world.repo, {"tests/test_t.py": busy}, "base")
    assert world.run("--timeout", "2") == 0
    assert capsys.readouterr().out.startswith("GREEN")


def test_base_worktree_is_removed_after_success_timeout_and_crash(world, capsys, monkeypatch):
    base = two(world, "import time\n\ndef test_x():\n    time.sleep(20)\n", FAIL.format(n="x"))
    assert world.run("--base", "HEAD") == 0  # success path: red on HEAD too, so PRE-EXISTING
    assert "PRE-EXISTING" in capsys.readouterr().out
    only_main_worktree(world.repo)
    assert world.run("--base", base, "--solo-timeout", "3") == 1  # base run sleeps, no progress: NEW
    assert "NEW tests/test_t.py::test_x (base run made no progress)" in capsys.readouterr().out
    only_main_worktree(world.repo)  # stopped-run path
    real = suite._run

    def crashing(argv, cwd, timeout, env=None):
        if "orchkit-suite" in str(cwd):
            raise ValueError("boom")
        return real(argv, cwd, timeout, env)

    monkeypatch.setattr(suite, "_run", crashing)
    with pytest.raises(ValueError):
        world.run("--base", base)
    only_main_worktree(world.repo)  # crash path


def test_over_disk_budget_skips_base_run_and_reports_new_with_reason(world, capsys, monkeypatch):
    base = two(world, PASS.format(n="x"), FAIL.format(n="x"))
    monkeypatch.setattr(disk_budget, "GB", 1024 * 1024)
    cfg = world.ctx["cfg"]
    cfg["sweep"]["scratch_budget_gb"] = 1
    cfg["sweep"]["budget_paths"] = [".scratch"]
    (world.repo / ".scratch").mkdir()
    (world.repo / ".scratch" / "big").write_bytes(b"x" * (3 * 1024 * 1024))
    assert world.run("--base", base) == 1
    assert "NEW tests/test_t.py::test_x (base not checked: disk budget)" in capsys.readouterr().out
    only_main_worktree_after = git(world.repo, "worktree", "list").splitlines()
    assert len(only_main_worktree_after) == 1
    assert not (world.repo / ".scratch" / "orchkit-suite").exists()


def test_a_command_with_no_pytest_invocation_is_usage_64(world, capsys):
    assert world.run(cmd=["make", "test"]) == 64
    assert "suite needs a pytest command" in capsys.readouterr().err


def test_missing_double_dash_is_usage_64(world):
    assert suite.main(["--base", "x"], world.ctx) == 64


def test_base_defaults_to_merge_base_with_integration_branch(world, capsys):
    commit(world.repo, {"tests/test_t.py": PASS.format(n="x")}, "base")
    git(world.repo, "checkout", "-q", "-b", "feature")
    commit(world.repo, {"tests/test_t.py": FAIL.format(n="x")}, "head")
    git(world.repo, "checkout", "-q", "main")
    commit(world.repo, {"other.txt": "moved on\n"}, "main moved")  # main now differs from the merge base
    git(world.repo, "checkout", "-q", "feature")
    assert world.run() == 1
    assert "NEW tests/test_t.py::test_x\n" in capsys.readouterr().out
    only_main_worktree(world.repo)


def test_a_failing_node_that_does_not_exist_on_base_is_new_exit_1(world, capsys):
    base = commit(world.repo, {"tests/test_other.py": PASS.format(n="o")}, "base")
    commit(world.repo, {"tests/test_t.py": FAIL.format(n="added")}, "head")
    assert world.run("--base", base) == 1
    assert "NEW tests/test_t.py::test_added (not on base)\n" in capsys.readouterr().out
    only_main_worktree(world.repo)


def _alive(pid):
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return False
    return stat.rsplit(")", 1)[1].split()[0] != "Z"


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_a_signal_during_the_base_run_removes_the_worktree_and_kills_the_child(world, tmp_path, sig):
    pidfile = tmp_path / "child.pid"
    slow = (f"import os, time\n\ndef test_x():\n    open({str(pidfile)!r}, 'w').write(str(os.getpid()))\n"
            "    time.sleep(300)\n")
    base = two(world, slow, FAIL.format(n="x"))
    env = dict(os.environ, PYTHONPATH=str(Path(suite.__file__).resolve().parents[1]), PYTHONDONTWRITEBYTECODE="1")
    proc = subprocess.Popen([sys.executable, "-m", "orchkit", "suite", "--base", base, "--", *world.cmd],
                            cwd=world.repo, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for _ in range(450):  # up to about 90 s for the base run to start
            if pidfile.exists() and pidfile.read_text():
                break
            assert proc.poll() is None, proc.communicate()
            time.sleep(0.2)
        assert pidfile.exists(), "the base run never started"
        child = int(pidfile.read_text())
        proc.send_signal(sig)
        proc.wait(timeout=60)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    assert proc.returncode == 128 + sig
    only_main_worktree(world.repo)
    for _ in range(100):
        if not _alive(child):
            break
        time.sleep(0.1)
    assert not _alive(child)


@needs_base_pytest
def test_a_base_run_that_cannot_start_is_new_not_pre_existing(world, capsys):
    base = two(world, PASS.format(n="x"), FAIL.format(n="x"))
    (world.repo / ".gitignore").write_text(".venv/\n")
    (world.repo / ".venv" / "bin").mkdir(parents=True)
    (world.repo / ".venv" / "bin" / "python").symlink_to(sys.executable)  # exists on head, not in the base tree
    cmd = [".venv/bin/python", *world.cmd[1:]]
    assert world.run("--base", base, cmd=cmd) == 1
    out = capsys.readouterr().out
    assert "NEW tests/test_t.py::test_x (base run unreadable: exit 127)\n" in out
    assert "PRE-EXISTING" not in out
    only_main_worktree(world.repo)


def test_solo_command_keeps_options_but_not_targets_or_xdist(world):
    (world.repo / "tests").mkdir()
    cmd = ["python3", "-m", "pytest", "-q", "tests", "tests/a.py::t", "-n", "4", "--dist", "loadfile", "-nauto",
           "--mode", "good", "-c", "tests", "-p", "no:x", "--numprocesses=2"]
    assert suite._solo_head(cmd, 2, world.repo) == ["python3", "-m", "pytest", "-q", "--mode", "good", "-c", "tests", "-p", "no:x"]


def test_options_after_the_pytest_invocation_reach_the_solo_and_base_runs(world, capsys):
    conf = ("def pytest_addoption(parser):\n    parser.addoption('--mode', default='bad')\n")
    commit(world.repo, {"tests/conftest.py": conf}, "conftest")
    body = "def test_x(request):\n    assert request.config.getoption('--mode') == 'good'\n"
    base = two(world, body, body + "    assert False\n")
    assert world.run("--base", base, cmd=[*world.cmd, "--mode", "good"]) == 1
    assert "NEW tests/test_t.py::test_x\n" in capsys.readouterr().out


def test_a_parametrized_id_with_a_space_is_kept_whole(world, capsys):
    body = "import pytest\n\n@pytest.mark.parametrize('v', ['a b'])\ndef test_p(v):\n    assert {ok}\n"
    base = two(world, body.format(ok="True"), body.format(ok="False"))
    assert world.run("--base", base) == 1
    assert "NEW tests/test_t.py::test_p[a b]\n" in capsys.readouterr().out


ERRORS = ("import pytest\n\n@pytest.fixture\ndef broken():\n    raise RuntimeError('x')\n\n"
          "def test_{n}(broken):\n    pass\n")


def test_a_command_with_rf_still_lists_and_classifies_erroring_tests(world, capsys):
    base_body = FAIL.format(n="old") + ERRORS.format(n="old_err")
    base = two(world, base_body, base_body + "\ndef test_new_err(broken):\n    pass\n")
    assert world.run("--base", base, cmd=[*world.cmd, "-rf"]) == 1
    out = capsys.readouterr().out
    assert "NEW tests/test_t.py::test_new_err (not on base)\n" in out
    assert "PRE-EXISTING tests/test_t.py::test_old_err\n" in out
    assert "3 failed first run, 0 flake, 2 pre-existing, 1 new" in out


def test_the_added_report_option_goes_before_a_double_dash_in_the_command(world, capsys):
    commit(world.repo, {"tests/test_t.py": PASS.format(n="a")}, "base")
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--", "tests/test_t.py"]
    assert world.run(cmd=cmd) == 0
    assert capsys.readouterr().out.startswith("GREEN")


LOGS_ERROR = "import logging\n\ndef test_{n}():\n    logging.getLogger().error('boom')\n    assert False\n"


def test_a_failing_test_that_logs_at_error_level_is_classified_not_broken(world, capsys):
    base = two(world, LOGS_ERROR.format(n="x"), LOGS_ERROR.format(n="x") + "\n# head\n")
    assert world.run("--base", base) == 0
    out = capsys.readouterr().out
    assert "PRE-EXISTING tests/test_t.py::test_x\n" in out
    assert "1 failed first run, 0 flake, 1 pre-existing, 0 new" in out


NESTED = "=================== short test summary info ====================="


def test_a_summary_header_inside_a_failure_message_does_not_drop_earlier_nodes(world, capsys, monkeypatch):
    monkeypatch.setenv("CI", "1")  # pytest then prints each full failure message inside the summary
    nested = f"\nimport pytest\n\ndef test_b():\n    pytest.fail('x\\n{NESTED}\\nnested')\n" + FAIL.format(n="c")
    base = two(world, PASS.format(n="a") + nested, FAIL.format(n="a") + nested)
    assert world.run("--base", base) == 1
    out = capsys.readouterr().out
    assert "NEW tests/test_t.py::test_a\n" in out
    assert "3 failed first run, 0 flake, 2 pre-existing, 1 new" in out


def test_a_base_run_that_passes_but_prints_a_summary_is_new_not_pre_existing(world, capsys):
    printed = f"def test_x():\n    print('\\n{NESTED}\\nFAILED tests/test_t.py::test_x')\n"
    base = two(world, printed, FAIL.format(n="x"))
    assert world.run("--base", base, cmd=[*world.cmd, "-s"]) == 1
    assert "NEW tests/test_t.py::test_x\n" in capsys.readouterr().out


def test_base_equal_to_head_with_uncommitted_changes_is_broken_2(world, capsys):
    commit(world.repo, {"tests/test_t.py": FAIL.format(n="x")}, "head")
    (world.repo / "notes.txt").write_text("uncommitted\n")
    assert world.run() == 2
    assert "suite: base is HEAD and the tree has uncommitted changes; commit them or pass --base" in capsys.readouterr().err
    only_main_worktree(world.repo)


def test_base_equal_to_head_on_a_clean_tree_is_pre_existing(world, capsys):
    commit(world.repo, {"tests/test_t.py": FAIL.format(n="x")}, "head")
    (world.repo / ".scratch").mkdir()
    (world.repo / ".scratch" / "junk").write_text("x")  # .scratch is ignored by the check
    assert world.run() == 0
    assert "PRE-EXISTING tests/test_t.py::test_x\n" in capsys.readouterr().out


# --- branch-review fix wave A ---

def test_a_collection_error_that_is_also_on_base_is_broken_2_not_pre_existing(world, capsys):
    broken = "import module_that_does_not_exist\n\ndef test_b():\n    assert True\n"
    good = "def test_a():\n    assert True\n"
    base = commit(world.repo, {"tests/test_a.py": good, "tests/test_b.py": broken}, "base")
    commit(world.repo, {"tests/test_a.py": FAIL.format(n="a")}, "head: a real regression")
    got = world.run("--base", base, cmd=[sys.executable, "-m", "pytest", "tests", "-q", "-p", "no:cacheprovider"])
    assert got == 2
    captured = capsys.readouterr()
    assert "interrupted, internal error or usage error: exit 2" in captured.err
    assert "PRE-EXISTING" not in captured.out
    only_main_worktree(world.repo)


def test_a_run_that_collects_no_tests_is_broken_2(world, capsys):
    commit(world.repo, {"tests/test_t.py": PASS.format(n="a")}, "base")
    got = world.run(cmd=[sys.executable, "-m", "pytest", "tests/test_t.py", "-q", "-p", "no:cacheprovider", "-k", "nomatch"])
    assert got == 2
    assert "exit 5" in capsys.readouterr().err


@pytest.mark.parametrize("code", [2, 3, 4])
def test_a_head_solo_run_that_was_never_measured_is_broken_2(world, capsys, monkeypatch, code):
    base = two(world, PASS.format(n="x"), FAIL.format(n="x"))
    real = suite._run

    def fake(argv, cwd, timeout, env=None):
        if "tests/test_t.py::test_x" in argv:
            return code, "boom", False
        return real(argv, cwd, timeout, env)

    monkeypatch.setattr(suite, "_run", fake)
    assert world.run("--base", base) == 2
    err = capsys.readouterr().err
    assert "head solo run" in err and f"exited {code}" in err
    only_main_worktree(world.repo)


def test_a_base_exit_1_without_the_nodes_own_failed_line_is_new_not_pre_existing(world, capsys, monkeypatch):
    base = two(world, PASS.format(n="x"), FAIL.format(n="x"))
    real = suite._run

    def fake(argv, cwd, timeout, env=None):
        if "orchkit-suite" in str(cwd) and "-c" not in argv:  # the base run: red, but it names no failed node
            return 1, "1 failed in 0.01s\n", False
        return real(argv, cwd, timeout, env)

    monkeypatch.setattr(suite, "_run", fake)
    assert world.run("--base", base) == 1
    out = capsys.readouterr().out
    assert "NEW tests/test_t.py::test_x (base run unreadable: exit 1)\n" in out
    assert "PRE-EXISTING" not in out


@pytest.mark.parametrize("flag", ["-qrx", "-rx", "-vk", "-qkx"])
def test_a_short_cluster_whose_x_is_a_value_is_not_an_early_stop(flag):
    assert suite._early_stop_flag(["python3", "-m", "pytest", flag], 2) is None


EARLY = [["-x"], ["--exitfirst"], ["--maxfail=1"], ["--maxfail", "2"], ["--sw"], ["--stepwise"], ["--stepwise-skip"], ["-xq"]]


@pytest.mark.parametrize("flag", EARLY, ids=[" ".join(f) for f in EARLY])
def test_a_command_that_stops_early_is_usage_64(world, capsys, flag):
    commit(world.repo, {"tests/test_t.py": PASS.format(n="a")}, "base")
    assert world.run(cmd=[*world.cmd, *flag]) == 64
    err = capsys.readouterr().err
    assert f"suite: CMD stops early ({flag[0]}" in err
    assert "suite needs the whole run" in err


def test_a_run_whose_output_says_stopping_after_is_broken_2(world, capsys, monkeypatch):
    base = commit(world.repo, {"tests/test_t.py": FAIL.format(n="a") + FAIL.format(n="b")}, "base")
    monkeypatch.setenv("PYTEST_ADDOPTS", "-x")  # reaches pytest without showing in CMD
    assert world.run("--base", base) == 2
    assert "stopping after" in capsys.readouterr().err
    only_main_worktree(world.repo)


def _src_layout(world, head_ok):
    pkg = "def add(a, b):\n    return a + b{}\n"
    test = "from pkg import add\n\ndef test_x():\n    assert add(1, 1) == 2\n"
    base = commit(world.repo, {"src/pkg/__init__.py": pkg.format(""), "tests/test_t.py": test}, "base")
    commit(world.repo, {"src/pkg/__init__.py": pkg.format("" if head_ok else " + 1")}, "head breaks pkg")
    return base


def test_pythonpath_into_the_head_tree_is_rewritten_to_the_base_worktree(world, capsys, monkeypatch):
    base = _src_layout(world, head_ok=False)
    monkeypatch.setenv("PYTHONPATH", str(world.repo / "src"))
    assert world.run("--base", base) == 1
    out = capsys.readouterr().out
    assert "NEW tests/test_t.py::test_x\n" in out
    assert "PRE-EXISTING" not in out
    only_main_worktree(world.repo)


def test_base_env_rewrites_only_entries_under_the_head_root(tmp_path, monkeypatch):
    head, base = tmp_path / "head", tmp_path / "wt"
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(head / "src"), "/elsewhere/lib", str(head), "rel/dir"]))
    env = suite._base_env(head, base)
    assert env["PYTHONPATH"].split(os.pathsep) == [str(base / "src"), "/elsewhere/lib", str(base), "rel/dir"]


def _shim(tmp_path, before=""):
    """A console-script `pytest` on this interpreter (not `<python> -m pytest`). `before` runs first, as a .pth
    line, an editable import hook or a wrapper would."""
    script = tmp_path / "shim" / "pytest"
    script.parent.mkdir(exist_ok=True)
    script.write_text(f"#!{sys.executable}\nimport sys\n{before}\nimport pytest\nsys.exit(pytest.main())\n")
    script.chmod(0o755)
    return str(script)


def test_a_console_script_whose_sys_path_reaches_the_head_tree_is_new(world, capsys, tmp_path):
    base = _src_layout(world, head_ok=False)  # head breaks pkg; the base copy is right
    src = world.repo / "src"
    cmd = [_shim(tmp_path, f"sys.path.append({str(src)!r})  # what pip install -e writes into a .pth"), *world.cmd[3:]]
    assert world.run("--base", base, cmd=cmd) == 1
    out = capsys.readouterr().out
    assert f"NEW tests/test_t.py::test_x (base run imported head code: sys.path {src})\n" in out
    assert "PRE-EXISTING" not in out
    only_main_worktree(world.repo)


def test_a_sys_path_entry_outside_the_trees_does_not_block_pre_existing(world, capsys, tmp_path):
    base = two(world, FAIL.format(n="x"), FAIL.format(n="x") + "\n# head\n")
    cmd = [_shim(tmp_path, "sys.path.append('/somewhere/else/lib')"), *world.cmd[3:]]
    assert world.run("--base", base, cmd=cmd) == 0
    assert "PRE-EXISTING tests/test_t.py::test_x\n" in capsys.readouterr().out
    only_main_worktree(world.repo)


def test_a_wrapper_command_is_observed_and_can_be_pre_existing(world, capsys, tmp_path):
    base = two(world, FAIL.format(n="x"), FAIL.format(n="x") + "\n# head\n")
    wrapper = tmp_path / "pytest"
    wrapper.write_text(f'#!/bin/sh\nexec {sys.executable} -m pytest "$@"\n')
    wrapper.chmod(0o755)
    assert world.run("--base", base, cmd=[str(wrapper), *world.cmd[3:]]) == 0
    captured = capsys.readouterr()
    assert "PRE-EXISTING tests/test_t.py::test_x\n" in captured.out
    assert "NOTE" not in captured.err
    only_main_worktree(world.repo)


@pytest.mark.parametrize("xdist, expect", [(True, ["-n", "0"]), (False, ["-p", "no:xdist"])])
def test_solo_command_uses_n_0_when_xdist_is_active(world, monkeypatch, xdist, expect):
    base = two(world, PASS.format(n="x"), FAIL.format(n="x"))
    monkeypatch.setattr(suite, "_xdist_active", lambda solo_head, cwd: xdist)
    seen = []
    real = suite._run

    def spy(argv, cwd, timeout, env=None):
        if "tests/test_t.py::test_x" not in argv:
            return real(argv, cwd, timeout, env)  # the first run is real
        seen.append(list(argv))  # a solo run: answered here, so no real pytest ever sees `-n 0`
        return (0, "1 passed\n", False) if env is not None else (1, "FAILED tests/test_t.py::test_x\n1 failed\n", False)

    monkeypatch.setattr(suite, "_run", spy)
    assert world.run("--base", base) == 1
    assert len(seen) == 2 and all(a[-2:] == expect for a in seen)
    if xdist:
        assert all("no:xdist" not in a for a in seen)


# --- the first whole run on the test VM: fake remote_suite.py and await.py under a tmp_path HOME, no real host ---

FAKE_REMOTE = """import json, shlex, sys
from pathlib import Path

here = Path(__file__).resolve().parent
(here / "argv.json").write_text(json.dumps(sys.argv[1:]))
plan = json.loads((here / "plan.json").read_text())
if plan.get("refuse"):
    print("remote_suite: no such host", file=sys.stderr)
    sys.exit(2)
log, done = here / "run.log", here / "run.exit"
log.write_text("REMOTE_SUITE sha=x run=r1\\n" + plan["log"])
done.write_text("")
(here / "pending").write_text("" if plan["exit"] is None else "EXIT=%d run=r1\\n" % plan["exit"])
print("RUN id=r1 exit=%s log=%s" % (done, log))
print(shlex.join(["python3", str(here / "await.py"), "--file", str(done), "--log", str(log),
                  "--done-regex", "^EXIT=[0-9]+ run=r1$", "--stall-min", "35"]))
"""
FAKE_AWAIT = """import sys
from pathlib import Path

seen = Path(__file__).resolve().parent / "awaited"
calls = len(seen.read_text()) if seen.exists() else 0
seen.write_text("x" * (calls + 1))
if not calls:
    sys.exit(75)  # a heartbeat: the run is still going and has no exit line yet
(seen.parent / "run.exit").write_text((seen.parent / "pending").read_text())
"""
GREEN_LOG = "1 passed in 0.10s\n"
RED_LOG = ("=========== short test summary info ===========\nFAILED tests/test_t.py::test_x - assert False\n"
           "1 failed in 0.10s\n")


@pytest.fixture
def vm(world, tmp_path):
    tools = tmp_path / "home" / ".claude" / "tools"
    tools.mkdir(parents=True)
    (tools / "remote_suite.py").write_text(FAKE_REMOTE)
    (tools / "await.py").write_text(FAKE_AWAIT)
    world.ctx["cfg"]["suite"]["remote_host"] = "runner-a"
    world.tools = tools
    world.plan = lambda **plan: (tools / "plan.json").write_text(__import__("json").dumps(plan))
    return world


def remote_argv(vm):
    path = vm.tools / "argv.json"
    return __import__("json").loads(path.read_text()) if path.exists() else None


def test_remote_green_run_is_the_first_run(vm, capsys):
    head = commit(vm.repo, {"tests/test_t.py": FAIL.format(n="x")}, "head")  # red here, so GREEN is the VM's result
    vm.plan(log=GREEN_LOG, exit=0)
    quoted = ["-k", "a or b'c"]
    assert vm.run(cmd=[*vm.cmd, *quoted]) == 0
    assert capsys.readouterr().out.startswith("GREEN")
    argv = remote_argv(vm)
    assert argv[:-1] == ["run", "--host", "runner-a", "--sha", head, "--", "bash", "-c"]
    assert shlex.split(argv[-1]) == [*vm.cmd, *quoted, "-rfE"]
    assert (vm.tools / "awaited").read_text() == "xx"  # the heartbeat exit was waited out


def test_remote_red_run_is_classified_with_local_solo_and_base_runs(vm, capsys):
    base = two(vm, PASS.format(n="x"), FAIL.format(n="x"))
    vm.plan(log=RED_LOG, exit=1)
    assert vm.run("--base", base) == 1
    assert "NEW tests/test_t.py::test_x\n" in capsys.readouterr().out
    only_main_worktree(vm.repo)


def test_remote_failure_is_a_result_never_a_local_rerun(vm, capsys):
    commit(vm.repo, {"tests/test_t.py": PASS.format(n="a")}, "base")
    vm.plan(log="collection broke\n", exit=2)
    assert vm.run() == 2
    captured = capsys.readouterr()
    assert "GREEN" not in captured.out and "exit 2" in captured.err


@pytest.mark.parametrize("plan, why", [
    ({"log": "still going\n", "exit": None}, "no exit line"),
    ({"log": "", "exit": None, "refuse": True}, "no such host"),
    ({"log": "setup failed\n", "exit": 69}, "exit 69"),
    ({"log": "queued\n", "exit": 75}, "exit 75"),
])
def test_remote_tool_error_runs_here_and_says_why(vm, capsys, plan, why):
    commit(vm.repo, {"tests/test_t.py": PASS.format(n="a")}, "base")
    vm.plan(**plan)
    assert vm.run() == 0
    captured = capsys.readouterr()
    assert captured.out.startswith("GREEN")
    assert "running here" in captured.err and why in captured.err


@pytest.mark.parametrize("breaker, why", [("dirty", "uncommitted"), ("no_script", "remote_suite.py"),
                                          ("untracked_hidden", "uncommitted"), ("renamed_from_scratch", "uncommitted")])
def test_dirty_tree_or_no_script_runs_here_and_says_why(vm, capsys, breaker, why):
    commit(vm.repo, {"tests/test_t.py": PASS.format(n="a"), ".scratch/a.py": "x = 1\n"}, "base")
    vm.plan(log=RED_LOG, exit=1)
    if breaker == "dirty":
        (vm.repo / "new.txt").write_text("x")
    elif breaker == "untracked_hidden":
        git(vm.repo, "config", "status.showUntrackedFiles", "no")
        (vm.repo / "new.txt").write_text("x")
    elif breaker == "renamed_from_scratch":
        git(vm.repo, "mv", ".scratch/a.py", "tests/moved.py")
    else:
        (vm.tools / "remote_suite.py").unlink()
    assert vm.run() == 0
    assert why in capsys.readouterr().err
    assert remote_argv(vm) is None


def test_remote_run_from_a_subdirectory_changes_into_it(vm):
    commit(vm.repo, {"sub/tests/test_t.py": PASS.format(n="a")}, "base")
    os.chdir(vm.repo / "sub")  # the fixture's monkeypatch.chdir restores the old directory
    vm.plan(log=GREEN_LOG, exit=0)
    assert vm.run() == 0
    assert remote_argv(vm)[-1].startswith("cd sub/ && ")


def test_no_remote_host_leaves_the_output_unchanged(vm, capsys):
    commit(vm.repo, {"tests/test_t.py": PASS.format(n="a")}, "base")
    vm.ctx["cfg"]["suite"]["remote_host"] = ""
    vm.plan(log=RED_LOG, exit=1)
    assert vm.run() == 0
    captured = capsys.readouterr()
    assert captured.out == "GREEN\nsuite: 0 failed first run, 0 flake, 0 pre-existing, 0 new\n"
    assert captured.err == "" and remote_argv(vm) is None
