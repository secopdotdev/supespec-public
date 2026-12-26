"""`super timer --foreman` and the launcher it installs, which runs whatever plugin version is installed."""
import json
import os
import subprocess
import sys

from orchkit import cli, paths, roots

LAUNCHER = roots.package_root() / "templates" / "run-installed.py"


def install(home, folder, version) -> str:
    """A plugin copy whose `bin/orchkit` says which version ran, and with what."""
    root = home / folder / version
    tool = root / "bin" / "orchkit"
    tool.parent.mkdir(parents=True)
    tool.write_text(f'#!/bin/sh\necho "ran {version} $*"\n')
    tool.chmod(0o755)
    return str(root)


def record(home, *entries):
    file = home / ".claude" / "plugins" / "installed_plugins.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps({"version": 2, "plugins": {"supespec@supespec": [dict(e) for e in entries]}}))


def launch(home):
    return subprocess.run([sys.executable, "-I", str(LAUNCHER), "super", "tick", "--all-projects"],
                          env={**os.environ, "HOME": str(home)}, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=60)


CACHE = ".claude/plugins/cache/supespec/supespec"


def test_the_recorded_version_runs(tmp_path):
    install(tmp_path, CACHE, "1.0.0")
    recorded = install(tmp_path, CACHE, "2.0.0")
    install(tmp_path, CACHE, "3.0.0")
    record(tmp_path, {"scope": "user", "installPath": recorded})
    done = launch(tmp_path)
    assert (done.returncode, done.stdout) == (0, "ran 2.0.0 super tick --all-projects\n")


def test_the_user_install_wins_over_a_project_one(tmp_path):
    old, new = install(tmp_path, CACHE, "1.0.0"), install(tmp_path, CACHE, "2.0.0")
    record(tmp_path, {"scope": "project", "installPath": old}, {"scope": "user", "installPath": new})
    assert launch(tmp_path).stdout.startswith("ran 2.0.0 ")


def test_a_path_outside_the_plugin_cache_is_refused(tmp_path):
    outside = install(tmp_path, "elsewhere", "1.0.0")
    cache = tmp_path / ".claude" / "plugins" / "cache"
    cache.mkdir(parents=True)
    for path in (outside, f"{cache}/../../../elsewhere/1.0.0"):
        record(tmp_path, {"scope": "user", "installPath": path})
        done = launch(tmp_path)
        assert done.returncode == 1 and done.stdout == ""
        assert "outside" in done.stderr and len(done.stderr.splitlines()) == 1


def test_an_unreadable_or_empty_record_exits_1_with_a_line(tmp_path):
    file = tmp_path / ".claude" / "plugins" / "installed_plugins.json"
    for text in (None, "not json", "[]", '{"plugins": {}}', '{"plugins": {"supespec@supespec": [{}]}}'):
        if text is not None:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text)
        done = launch(tmp_path)
        assert done.returncode == 1 and len(done.stderr.splitlines()) == 1, (text, done.stderr)


def test_the_units_are_printed_with_their_targets_and_no_versioned_path(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    assert cli.main(["super", "timer", "--foreman"]) == 0
    out = capsys.readouterr().out
    for target in ("~/.config/systemd/user/supespec-foreman.service", "~/.config/systemd/user/supespec-foreman.timer",
                   "~/.local/share/orchkit/run-installed.py"):
        assert f"# {target}\n" in out
    assert "ExecStart=python3 -I %h/.local/share/orchkit/run-installed.py super tick --all-projects\n" in out
    assert "KillMode=process" in out and "OnUnitActiveSec=5min" in out
    assert LAUNCHER.read_text() in out
    units = out.split("# ~/.local/share/orchkit/run-installed.py\n")[0]
    assert str(roots.package_root().parent) not in units and "plugins/cache" not in units and "@" not in units
    assert not (paths.home() / ".config").exists() and not (paths.home() / ".local" / "share").exists()
