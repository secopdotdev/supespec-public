"""A copy older than the installed plugin says so on stderr; stdout and exit codes stay as they were."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from orchkit import cli


@pytest.fixture(autouse=True)
def running(monkeypatch):
    """The running copy says 0.19.0 and reads only the tmp HOME. Call it to run another version."""
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)

    def set_version(version: str) -> None:
        monkeypatch.setattr(cli, "_version", lambda: version)

    set_version("0.19.0")
    return set_version


def install(tmp_path, *versions, text=None, config_dir=None):
    plugins = (config_dir or tmp_path / "home" / ".claude") / "plugins"
    plugins.mkdir(parents=True, exist_ok=True)
    if text is None:
        entries = [{"scope": "user", "version": v} for v in versions]
        text = json.dumps({"version": 2, "plugins": {"supespec@supespec": entries}})
    (plugins / "installed_plugins.json").write_text(text)


def notice(run: str, installed: str) -> str:
    return (f"orchkit: this session runs {run}, {installed} is installed; "
            "run /reload-plugins or start a new session\n")


def version_run(capfd):
    assert cli.main(["--version"]) == 0
    return capfd.readouterr()


def test_an_older_copy_is_told_so(tmp_path, capfd):
    install(tmp_path, "0.20.0")
    got = version_run(capfd)
    assert got.out == "orchkit 0.19.0\n"
    assert got.err == notice("0.19.0", "0.20.0")


@pytest.mark.parametrize("installed", ["0.19.0", "0.18.0"])
def test_an_equal_or_higher_copy_says_nothing(tmp_path, capfd, installed):
    install(tmp_path, installed)
    assert version_run(capfd).err == ""


def test_no_file_says_nothing(capfd):
    assert version_run(capfd).err == ""


@pytest.mark.parametrize("text", [
    "{not json", "[]", '{"plugins": []}', '{"plugins": {"supespec@supespec": 3}}',
    '{"plugins": {"supespec@supespec": [null, {}, {"version": "unknown"}, {"version": 1}]}}',
])
def test_a_broken_or_odd_file_says_nothing(tmp_path, capfd, text):
    install(tmp_path, text=text)
    assert version_run(capfd).err == ""


def test_the_highest_of_two_entries_counts(tmp_path, capfd):
    install(tmp_path, "0.21.0", "0.18.0")
    assert version_run(capfd).err == notice("0.19.0", "0.21.0")


def test_versions_compare_as_numbers(tmp_path, capfd, running):
    running("0.9.0")
    install(tmp_path, "0.19.0")
    assert version_run(capfd).err == notice("0.9.0", "0.19.0")


def test_the_config_dir_variable_names_the_file(tmp_path, capfd, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "config"))
    install(tmp_path, "0.20.0", config_dir=tmp_path / "config")
    assert version_run(capfd).err == notice("0.19.0", "0.20.0")


@pytest.mark.parametrize("argv", [["--version"], ["warn", "list", "--json"]])
def test_stdout_and_exit_code_are_the_same_with_the_notice(tmp_path, capfd, argv):
    code = cli.main(argv)
    without = capfd.readouterr()
    install(tmp_path, "0.20.0")
    assert cli.main(argv) == code
    with_notice = capfd.readouterr()
    assert with_notice.out.encode() == without.out.encode() != b""
    assert with_notice.err == notice("0.19.0", "0.20.0") + without.err


def test_an_unknown_progress_verb_names_the_running_version(capfd):
    assert cli.main(["progress", "finish"]) == 64
    assert capfd.readouterr().err.rstrip("\n").endswith("(orchkit 0.19.0)")


@pytest.mark.parametrize("how", ["closed", "full"])
def test_an_unwritable_stderr_does_not_end_the_command(tmp_path, how):
    install(tmp_path, "999.0.0")
    toolkit = str(Path(cli.__file__).resolve().parents[1])
    code = f"import sys; sys.path.insert(0, {toolkit!r}); from orchkit import cli; sys.exit(cli.main(['--version']))"
    with open("/dev/full", "w") as full:
        done = subprocess.run([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True, timeout=60,
                              stderr=full if how == "full" else None,
                              preexec_fn=(lambda: os.close(2)) if how == "closed" else None)
    assert done.returncode == 0 and done.stdout.startswith("orchkit "), done
