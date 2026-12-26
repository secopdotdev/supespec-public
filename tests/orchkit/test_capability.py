import subprocess
import sys

from orchkit import OK, capability, config, sweep
from orchkit.checks import idle


def test_has_proc_follows_the_proc_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHKIT_PROC_DIR", str(tmp_path / "missing"))
    assert capability.has_proc() is False
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("ORCHKIT_PROC_DIR", str(empty))
    assert capability.has_proc() is False
    (empty / "stat").write_text("cpu 1\n")
    assert capability.has_proc() is True
    monkeypatch.setattr(sys, "platform", "darwin")
    assert capability.has_proc() is False


def test_is_wsl_follows_the_marker(tmp_path, monkeypatch):
    marker = tmp_path / "marker"
    monkeypatch.setenv("ORCHKIT_WSL_MARKER", str(marker))
    assert capability.is_wsl() is False
    marker.write_text("")
    assert capability.is_wsl() is True
    monkeypatch.setattr(sys, "platform", "darwin")
    assert capability.is_wsl() is False


def test_checks_skip_without_proc(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ORCHKIT_PROC_DIR", str(tmp_path / "no-proc"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    # The outside-root check reads $TMPDIR; the host's /tmp holds other sessions' new files.
    (tmp_path / "tmp").mkdir()
    monkeypatch.setenv("TMPDIR", str(tmp_path / "tmp"))
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (["init", "-q", "-b", "main"], ["add", "."], ["commit", "-q", "--allow-empty", "-m", "first"]):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
                       cwd=repo, check=True, capture_output=True)
    state = tmp_path / "state"
    state.mkdir()
    cfg = config.defaults()
    cfg["sweep"]["idle"] = "none"
    cfg["sweep"]["long_jobs"] = []
    cfg["supervisor"]["claude_bin"] = str(tmp_path / "no-such-claude")
    cfg["project"]["state_dir"] = str(state)
    ctx = {"cfg": cfg, "budget_s": 120, "repo_root": repo, "state_dir": state}
    code = sweep.main([], ctx)
    out = capsys.readouterr().out
    assert code == OK, out
    for name in ("procs", "keepfile", "stuck_waits", "blocked_shell", "sessions", "subagents", "task_outputs", "runaway", "memory"):
        assert f"SKIP {name} no /proc" in out
    assert "PASS" not in out and "BROKEN" not in out


def test_idle_check_skips_off_wsl(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setenv("ORCHKIT_WSL_MARKER", str(tmp_path / "no-marker"))
    monkeypatch.setenv("ORCHKIT_WINDOWS_ROOT", str(tmp_path / "no-windows"))
    cfg = config.defaults()
    cfg["sweep"]["idle"] = "auto"
    text, code = idle.check(cfg)
    assert text == "SKIP idle not WSL" and code == OK
    assert "PASS" not in text

