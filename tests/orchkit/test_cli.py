import importlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from launcher_python import BARE_PATH

import orchkit
from orchkit import cli, config, progress

EXPECTED_TABLE = {
    "sweep": "orchkit.sweep",
    "post-merge": "orchkit.postmerge",
    "cleanup": "orchkit.cleanup",
    "state": "orchkit.statemd",
    "classify": "orchkit.classify",
    "auditpkg": "orchkit.auditpkg",
    "measure": "orchkit.measure",
    "procs": "orchkit.keep",
    "agent": "orchkit.finished",
    "warn": "orchkit.warn",
    "finding": "orchkit.ledger",
    "wait": "orchkit.wait",
    "wait-pid": "orchkit.wait",
    "slot": "orchkit.parallel",
    "merge-lock": "orchkit.parallel",
    "waves": "orchkit.parallel",
    "pins": "orchkit.parallel",
    "ledger": "orchkit.ledgerview",
    "progress": "orchkit.progress",
    "spend": "orchkit.spend",
    "suite": "orchkit.suite",
    "super launch": "orchkit.supervisor",
    "super status": "orchkit.supervisor_status",
    "super resume": "orchkit.supervisor_status",
    "super stop": "orchkit.supervisor_status",
    "super watch": "orchkit.supervisor_watch",
    "super supervise": "orchkit.supervisor_watch",
    "super tick": "orchkit.supervisor_watch",
    "super pause-all": "orchkit.gate", "super resume-all": "orchkit.gate", "super timer": "orchkit.gate", "super admit": "orchkit.gate",
    "super ready": "orchkit.foreman_batch",
    "new": "orchkit.layout_new",
    "layout check": "orchkit.layout_check", "layout migrate": "orchkit.layout_migrate", "layout map": "orchkit.layout",
    "links table": "orchkit.doclinks", "links stamp": "orchkit.doclinks", "links check": "orchkit.doclinks",
}
ARGV = {
    "sweep": ["sweep"], "post-merge": ["post-merge"], "cleanup": ["cleanup"], "state": ["state"],
    "classify": ["classify"], "auditpkg": ["auditpkg"], "measure": ["measure"],
    "procs": ["procs"], "agent": ["agent"], "warn": ["warn"], "finding": ["finding"], "wait": ["wait"],
    "wait-pid": ["wait-pid"],
    "slot": ["slot"], "merge-lock": ["merge-lock"], "waves": ["waves"], "pins": ["pins"], "ledger": ["ledger"],
    "progress": ["progress"], "spend": ["spend"], "suite": ["suite"],
    "super launch": ["super", "launch"], "super status": ["super", "status"],
    "super resume": ["super", "resume"], "super stop": ["super", "stop"],
    "super watch": ["super", "watch"], "super supervise": ["super", "supervise"],
    "super tick": ["super", "tick"], "super pause-all": ["super", "pause-all"],
    "super resume-all": ["super", "resume-all"], "super timer": ["super", "timer"],
    "super admit": ["super", "admit"], "super ready": ["super", "ready"],
    "new": ["new"], "layout check": ["layout", "check"], "layout migrate": ["layout", "migrate"],
    "layout map": ["layout", "map"],
    "links table": ["links", "table"], "links stamp": ["links", "stamp"], "links check": ["links", "check"],
}


@pytest.fixture
def planted(tmp_path, monkeypatch):
    """Write modules into a directory searched before the package's own."""
    d = tmp_path / "planted"
    d.mkdir()
    monkeypatch.setattr(orchkit, "__path__", [str(d), *orchkit.__path__])
    importlib.invalidate_caches()
    saved = {}  # modname -> (sys.modules entry, package attribute), as found before the first plant

    def plant(modname: str, body: str) -> None:
        short = modname.split(".")[1]
        saved.setdefault(modname, (sys.modules.get(modname), getattr(orchkit, short, None)))
        sys.modules.pop(modname, None)
        (d / f"{short}.py").write_text(body)
        importlib.invalidate_caches()

    yield plant
    # importing a planted module leaves it in sys.modules and as an attribute of the package; put the
    # real ones back so a later `from orchkit import <name>` sees the real module
    for modname, (mod, attr) in saved.items():
        short = modname.split(".")[1]
        if mod is None:
            sys.modules.pop(modname, None)
        else:
            sys.modules[modname] = mod
        if attr is None:
            orchkit.__dict__.pop(short, None)
        else:
            setattr(orchkit, short, attr)


def test_the_table_maps_every_subcommand_to_its_module():
    assert cli.DISPATCH == EXPECTED_TABLE


def test_version_prints_the_plugin_manifest_version(capsys):
    manifest = Path(orchkit.__file__).resolve().parent.parent / ".claude-plugin" / "plugin.json"
    version = json.loads(manifest.read_text())["version"]
    assert cli.main(["--version"]) == 0
    assert capsys.readouterr().out == f"orchkit {version}\n"


def test_help_lists_every_subcommand(capsys):
    assert cli.main(["--help"]) == 0
    out = capsys.readouterr().out
    for name in ["sweep", "post-merge", "cleanup", "super", "state", "classify", "auditpkg", "measure"]:
        assert name in out
    assert "acquire, renew, release, run" in next(l for l in out.splitlines() if l.startswith("  slot "))
    assert cli.main([]) == 64


def test_the_progress_help_line_lists_every_progress_verb(capsys):
    assert cli.main(["--help"]) == 0
    out = capsys.readouterr().out
    line = next(l for l in out.splitlines() if l.startswith("  progress "))
    assert line.partition(": ")[2].split(", ") == list(progress.VERBS)


def test_an_unbuilt_subcommand_says_so_and_exits_two(monkeypatch, capsys):
    monkeypatch.setitem(cli.DISPATCH, "sweep", "orchkit.no_such_module_here")
    assert cli.main(["sweep"]) == 2
    assert "orchkit: sweep not built" in capsys.readouterr().err


def test_a_budget_above_the_cap_is_a_usage_error(capsys):
    assert cli.main(["--budget-s", "171", "sweep"]) == 64
    assert cli.main(["sweep", "--budget-s", "171"]) == 64
    assert cli.main(["--budget-s", "0", "sweep"]) == 64
    assert cli.main(["--budget-s", "soon", "sweep"]) == 64
    assert cli.main(["--budget-s"]) == 64


@pytest.mark.parametrize("raw", ["1.5", "1e2", "160.0", "-1", "+5", "", " 5", "nan", "inf", "0x10"])
def test_a_budget_that_is_not_a_whole_number_is_a_usage_error(raw, capsys):
    assert cli.main(["--budget-s", raw, "sweep"]) == 64
    assert "--budget-s" in capsys.readouterr().err


def test_the_budget_reaches_a_module_as_an_integer(planted):
    planted("orchkit.sweep", "def main(argv, ctx):\n    return 0 if type(ctx['budget_s']) is int else 9\n")
    assert cli.main(["--budget-s", "100", "sweep"]) == 0
    assert cli.main(["sweep"]) == 0


def test_a_budget_at_the_cap_is_accepted(planted):
    planted("orchkit.sweep", "def main(argv, ctx):\n    return 0 if ctx['budget_s'] == 170 else 9\n")
    assert cli.main(["--budget-s", "170", "sweep"]) == 0


def test_an_unknown_subcommand_is_a_usage_error(capsys):
    assert cli.main(["frobnicate"]) == 64
    assert cli.main(["super"]) == 64
    assert cli.main(["super", "frobnicate"]) == 64


@pytest.mark.parametrize("key", sorted(EXPECTED_TABLE))
def test_each_subcommand_routes_to_its_module_and_returns_its_code(key, planted, capsys):
    modname = EXPECTED_TABLE[key]
    planted(modname, "import json\n"
                     "def main(argv, ctx):\n"
                     "    print(json.dumps({'mod': __name__, 'argv': argv,\n"
                     "                      'ctx': sorted(ctx), 'budget': ctx['budget_s']}))\n"
                     "    return 7\n"
                     "main_pid = main\n")  # the entry `wait-pid` routes to
    argv = ARGV[key] + ["--flag", "x"]
    assert cli.main(["--budget-s", "55", *argv]) == 7
    import json

    got = json.loads(capsys.readouterr().out)
    assert got["mod"] == modname
    assert got["ctx"] == ["budget_s", "cfg", "command", "repo_root", "state_dir", "worktree_root"]
    assert got["budget"] == 55
    verb = ARGV[key][1:] if key.startswith("super") else []
    assert got["argv"] == verb + ["--flag", "x"]


def test_the_default_budget_is_160(planted):
    planted("orchkit.sweep", "def main(argv, ctx):\n    return 0 if ctx['budget_s'] == 160 else 9\n")
    assert cli.main(["sweep"]) == 0


def test_a_module_that_raises_import_error_inside_is_broken_not_unbuilt(planted, capsys):
    planted("orchkit.sweep", "import a_dependency_that_is_not_installed\n\ndef main(argv, ctx):\n    return 0\n")
    assert cli.main(["sweep"]) == 2
    err = capsys.readouterr().err
    assert "BROKEN sweep" in err
    assert "a_dependency_that_is_not_installed" in err
    assert "not built" not in err


def test_a_module_without_main_or_that_raises_is_broken(planted, capsys):
    planted("orchkit.sweep", "x = 1\n")
    assert cli.main(["sweep"]) == 2
    assert "BROKEN sweep" in capsys.readouterr().err
    planted("orchkit.sweep", "def main(argv, ctx):\n    raise RuntimeError('boom')\n")
    assert cli.main(["sweep"]) == 2
    assert "boom" in capsys.readouterr().err


def test_a_bad_config_is_broken_before_dispatch(tmp_path, capsys):
    bad = tmp_path / "bad.toml"
    bad.write_text("[sweep]\nbogus = 1\n")
    assert cli.main(["--config", str(bad), "sweep"]) == 2
    assert "sweep.bogus" in capsys.readouterr().err


def _shadow_tomllib(tmp_path):
    shadow = tmp_path / "shadow"
    shadow.mkdir()
    (shadow / "tomllib.py").write_text("raise SystemExit('SHADOWED tomllib')\n")
    return shadow


def _bare_env(tmp_path, shadow):
    """A hand-built launcher env; HOME and XDG_STATE_HOME stay under tmp_path so no state reaches the real dir."""
    return {"PATH": BARE_PATH, "PYTHONPATH": str(shadow), "ORCHKIT_LEDGER_DIR": str(tmp_path / "ledger"),
            "HOME": str(tmp_path / "home"), "XDG_STATE_HOME": str(tmp_path / "xdg-state"),
            "GIT_CEILING_DIRECTORIES": str(tmp_path.parent)}


@pytest.mark.launcher_python
def test_the_launcher_ignores_a_shadow_stdlib_module_on_pythonpath(toolkit_root, tmp_path):
    shadow = _shadow_tomllib(tmp_path)
    env = _bare_env(tmp_path, shadow)
    launcher = str(toolkit_root / "bin" / "orchkit")
    # `sweep` loads the config module (and so tomllib) before it dispatches.
    run = subprocess.run([launcher, "sweep"], env=env, capture_output=True, text=True,
                         timeout=60, cwd=tmp_path)
    assert "SHADOWED" not in run.stdout + run.stderr
    assert run.returncode in (1, 2) and "sweep: " in run.stdout
    ok = subprocess.run([launcher, "--help"], env=env, capture_output=True, text=True, timeout=60)
    assert ok.returncode == 0 and "sweep" in ok.stdout
    bad = subprocess.run([launcher, "--budget-s", "171", "sweep"], env=env, capture_output=True,
                         text=True, timeout=60)
    assert bad.returncode == 64
    # the launcher resolves itself through a symlink too
    link = tmp_path / "ln"
    link.symlink_to(launcher)
    via = subprocess.run([str(link), "sweep"], env=env, capture_output=True, text=True,
                         timeout=60, cwd=tmp_path)
    assert via.returncode in (1, 2) and "sweep: " in via.stdout


@pytest.mark.launcher_python
def test_the_shadow_module_control_bites_without_isolated_mode(toolkit_root, tmp_path):
    """Negative control: the same run through a launcher copy without -I is broken by the shadow."""
    shadow = _shadow_tomllib(tmp_path)
    text = (toolkit_root / "bin" / "orchkit").read_text()
    assert '"$py" -I -c' in text
    copy = tmp_path / "tk" / "bin"
    copy.mkdir(parents=True)
    (copy / "orchkit").write_text(text.replace('"$py" -I -c', '"$py" -c'))
    (copy / "orchkit").chmod(0o755)
    (tmp_path / "tk" / "orchkit").symlink_to(toolkit_root / "orchkit")
    env = _bare_env(tmp_path, shadow)
    run = subprocess.run([str(copy / "orchkit"), "sweep"], env=env, capture_output=True, text=True,
                         timeout=60, cwd=tmp_path)
    assert "SHADOWED tomllib" in run.stdout + run.stderr
    assert run.returncode != 2


def _config_failure(capsys, argv):
    code = cli.main(argv)
    err = capsys.readouterr().err.strip()
    assert code == 2
    assert err.startswith("orchkit: BROKEN config:")
    assert "\n" not in err and "Traceback" not in err
    return err


def test_a_config_that_is_not_utf8_exits_two_with_a_one_line_cause(tmp_path, capsys):
    f = tmp_path / "bad.toml"
    f.write_bytes(b"[project]\n\xff\n")
    err = _config_failure(capsys, ["--config", str(f), "sweep"])
    assert "UnicodeDecodeError" in err and str(f) in err


def test_a_state_dir_that_cannot_be_created_exits_two_with_a_one_line_cause(tmp_path, capsys):
    (tmp_path / "afile").write_text("x")
    f = tmp_path / "c.toml"
    f.write_text('[project]\nstate_dir = "afile/x"\n')
    err = _config_failure(capsys, ["--config", str(f), "sweep"])
    assert "NotADirectoryError" in err and "afile" in err


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file modes")
def test_an_unreadable_config_exits_two(tmp_path, capsys):
    f = tmp_path / "c.toml"
    f.write_text("")
    f.chmod(0)
    try:
        err = _config_failure(capsys, ["--config", str(f), "sweep"])
    finally:
        f.chmod(0o644)
    assert "cannot read" in err


@pytest.mark.parametrize("exc", [PermissionError("no access"), RuntimeError("Symlink loop"),
                                 ValueError("odd")])
def test_any_failure_while_finding_the_config_exits_two(exc, monkeypatch, capsys):
    def boom(start=None):
        raise exc

    monkeypatch.setattr(config, "find_config", boom)
    err = _config_failure(capsys, ["sweep"])
    assert type(exc).__name__ in err


def test_a_good_config_and_state_dir_still_reach_the_module(tmp_path, planted):
    planted("orchkit.sweep", "def main(argv, ctx):\n    return 0 if ctx['state_dir'].is_dir() else 9\n")
    f = tmp_path / "c.toml"
    f.write_text('[project]\nstate_dir = "made/here"\n')
    assert cli.main(["--config", str(f), "sweep"]) == 0


# --- outside a project (F5) -----------------------------------------------------------------

STATELESS = ["agent", "wait", "wait-pid", "warn", "finding", "classify", "auditpkg", "measure", "waves", "ledger", "procs", "progress", "spend", "suite"]


def _readonly_dir(tmp_path, monkeypatch):
    """A non-git cwd nobody can write to, like `/` or a systemd unit's working directory."""
    d = tmp_path / "ro"
    d.mkdir()
    d.chmod(0o555)
    monkeypatch.chdir(d)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    return d


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory modes")
def test_read_only_verbs_work_from_an_unwritable_non_git_cwd(tmp_path, monkeypatch, capsys):
    report = tmp_path / "x.md"
    report.write_text("not a report\n")
    d = _readonly_dir(tmp_path, monkeypatch)
    try:
        for argv in (["agent", "finished", "researcher", str(report)], ["wait", str(report), "--timeout", "1"]):
            code = cli.main(argv)
            err = capsys.readouterr().err
            assert code != 2 and "BROKEN" not in err and "Permission" not in err, (argv, code, err)
    finally:
        d.chmod(0o755)


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory modes")
def test_a_verb_that_keeps_state_uses_the_xdg_state_dir_outside_a_project(tmp_path, monkeypatch, planted):
    planted("orchkit.sweep", "def main(argv, ctx):\n    print(ctx['state_dir'])\n    return 0\n")
    xdg = tmp_path / "xdg"
    monkeypatch.setenv("XDG_STATE_HOME", str(xdg))
    d = _readonly_dir(tmp_path, monkeypatch)
    try:
        assert cli.main(["sweep"]) == 0
    finally:
        d.chmod(0o755)
    assert xdg.is_dir() and any((xdg / "orchkit").iterdir())


def test_inside_a_repo_without_a_config_state_stays_in_the_repo(tmp_path, monkeypatch, planted, capsys):
    planted("orchkit.sweep", "def main(argv, ctx):\n    print(ctx['state_dir'])\n    return 0\n")
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    monkeypatch.chdir(repo)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    assert cli.main(["sweep"]) == 0
    assert capsys.readouterr().out.strip() == str(repo.resolve() / ".scratch" / "orchkit")


@pytest.mark.parametrize("verb", STATELESS)
def test_a_stateless_verb_leaves_no_scratch_folder_behind(verb, tmp_path, monkeypatch, planted):
    planted(EXPECTED_TABLE[verb], "def main(argv, ctx):\n    return 0\n\n\nmain_pid = main\n")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    for where in (repo, tmp_path / "work"):
        monkeypatch.chdir(where)
        assert cli.main(ARGV[verb]) == 0
        assert not (where / ".scratch").exists(), (verb, where)
    assert not (tmp_path / "xdg").exists()
