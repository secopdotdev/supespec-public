import os
from pathlib import Path
import stat

import pytest

from orchkit import BROKEN, OK, config
from orchkit.checks import idle


def cfg_with(mode="auto", cmd=None):
    cfg = config.defaults()
    cfg["sweep"]["idle"] = mode
    cfg["sweep"]["idle_cmd"] = cmd or []
    return cfg


@pytest.fixture
def env(tmp_path, monkeypatch, toolkit_root):
    """PATH holds only the fakes directory; no WSL marker; empty Windows root."""
    fakes = Path(__file__).resolve().parent / "fakes"
    monkeypatch.setenv("PATH", f"{fakes}:/usr/bin:/bin")
    monkeypatch.setenv("ORCHKIT_WSL_MARKER", str(tmp_path / "no-marker"))
    monkeypatch.setenv("ORCHKIT_WINDOWS_ROOT", str(tmp_path / "no-windows"))
    monkeypatch.setenv("FAKE_PS_ARGV", str(tmp_path / "argv"))
    return tmp_path


@pytest.fixture
def no_powershell(env, monkeypatch):
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    return env


def test_fake_is_executable(toolkit_root):
    mode = (Path(__file__).resolve().parent / "fakes" / "powershell.exe").stat().st_mode
    assert mode & stat.S_IXUSR


def test_none_is_not_applicable(env):
    assert idle.check(cfg_with("none")) == ("n/a", OK)


def test_auto_without_marker_or_powershell_skips(no_powershell):
    assert idle.check(cfg_with("auto")) == ("SKIP idle not WSL", OK)


@pytest.mark.parametrize("minutes,bucket", [("5", "<10"), ("15", "10-30"), ("42", ">30"),
                                            ("9", "<10"), ("10", "10-30"), ("30", "10-30"), ("31", ">30")])
def test_buckets(env, monkeypatch, minutes, bucket):
    monkeypatch.setenv("FAKE_PS_OUT", minutes)
    assert idle.check(cfg_with("auto")) == (bucket, OK)


def test_windows_mode_uses_powershell(env, monkeypatch):
    monkeypatch.setenv("FAKE_PS_OUT", "42")
    assert idle.check(cfg_with("windows")) == (">30", OK)


def test_empty_output_is_broken_with_reason(env):
    text, code = idle.check(cfg_with("auto"))
    assert code == BROKEN
    assert "no output" in text


def test_nonzero_exit_is_broken_with_reason(env, monkeypatch):
    monkeypatch.setenv("FAKE_PS_RC", "1")
    monkeypatch.setenv("FAKE_PS_OUT", "5")
    text, code = idle.check(cfg_with("auto"))
    assert code == BROKEN
    assert "exit 1" in text


def test_non_integer_output_is_broken(env, monkeypatch):
    monkeypatch.setenv("FAKE_PS_OUT", "soon")
    text, code = idle.check(cfg_with("auto"))
    assert code == BROKEN and "soon" in text


def test_windows_mode_without_powershell_is_broken(no_powershell):
    text, code = idle.check(cfg_with("windows"))
    assert code == BROKEN and "powershell.exe" in text


def test_marker_without_powershell_is_broken(no_powershell):
    marker = no_powershell / "marker"
    marker.write_text("")
    os.environ["ORCHKIT_WSL_MARKER"] = str(marker)
    text, code = idle.check(cfg_with("auto"))
    assert code == BROKEN


def test_powershell_found_under_windows_root(no_powershell, monkeypatch):
    root = no_powershell / "winroot"
    exe = root / "Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("#!/bin/sh\necho 20\n")
    exe.chmod(0o755)
    monkeypatch.setenv("ORCHKIT_WINDOWS_ROOT", str(root))
    assert idle.check(cfg_with("auto")) == ("10-30", OK)


def test_hung_powershell_is_broken(env, monkeypatch):
    monkeypatch.setattr(idle, "TIMEOUT_S", 0.2)
    sleeper = env / "bin"
    sleeper.mkdir()
    exe = sleeper / "powershell.exe"
    exe.write_text("#!/bin/sh\nexec sleep 5\n")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{sleeper}:/usr/bin:/bin")
    text, code = idle.check(cfg_with("auto"))
    assert code == BROKEN and "timed out" in text


def test_argv_has_noprofile_and_last_input_probe(env, monkeypatch):
    monkeypatch.setenv("FAKE_PS_OUT", "5")
    idle.check(cfg_with("auto"))
    argv = (env / "argv").read_text().split("\n")
    assert "-NoProfile" in argv
    script = "\n".join(argv)
    assert "GetLastInputInfo" in script
    assert "TickCount" in script
    assert "60000" in script


def test_command_mode_uses_first_integer_line(env):
    cmd = ["sh", "-c", "echo header; echo 17; echo 99"]
    assert idle.check(cfg_with("command", cmd)) == ("10-30", OK)


def test_command_mode_failures_are_broken(env):
    text, code = idle.check(cfg_with("command", ["sh", "-c", "echo nothing"]))
    assert code == BROKEN and "integer" in text
    text, code = idle.check(cfg_with("command", ["sh", "-c", "exit 3"]))
    assert code == BROKEN and "exit 3" in text
    text, code = idle.check(cfg_with("command", []))
    assert code == BROKEN and "idle_cmd" in text
    text, code = idle.check(cfg_with("command", ["/nonexistent/cmd"]))
    assert code == BROKEN


def test_superscript_digits_are_not_an_integer(env):
    text, code = idle.check(cfg_with("command", ["printf", "\xb2\n"]))
    assert code == BROKEN and "no integer" in text
