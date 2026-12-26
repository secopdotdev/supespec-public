import json
import os
import subprocess
from pathlib import Path

import pytest

from orchkit import ledger

PLUGIN = Path(__file__).resolve().parents[2] / "plugins" / "supespec"
LAUNCHER = PLUGIN / "bin" / "orchkit"


def _entry():
    data = json.loads((PLUGIN / "hooks.example.json").read_text())
    (group,) = data["hooks"]["UserPromptSubmit"]
    (hook,) = group["hooks"]
    return data, hook


@pytest.fixture
def shim(tmp_path):
    bin_dir = tmp_path / "shim"
    bin_dir.mkdir()
    (bin_dir / "orchkit").symlink_to(LAUNCHER)
    return bin_dir


def _run(shim, tmp_path, role=None, stdin="{}"):
    _, hook = _entry()
    env = {k: v for k, v in os.environ.items() if not k.startswith("ORCHKIT_") and k != "PYTHONPATH"}
    env["PATH"] = f"{shim}:{env['PATH']}"
    env["ORCHKIT_LEDGER_DIR"] = str(tmp_path / "ledger")
    env["HOME"] = str(tmp_path / "home")
    if role:
        env["ORCHKIT_ROLE"] = role
    return subprocess.run(["sh", "-c", hook["command"]], input=stdin, capture_output=True, text=True,
                          env=env, cwd=tmp_path, timeout=60)


def _record_open(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHKIT_LEDGER_DIR", str(tmp_path / "ledger"))
    (tmp_path / "ledger").mkdir(exist_ok=True)
    ledger.append({"kind": "seen", "key": "42:1000:F2", "cls": "F2", "project": str(tmp_path.resolve()),
                   "check": "stuck_waits", "first_seen": 100.0})


def test_hook_shape_timeout_5():
    data, hook = _entry()
    assert list(data["hooks"]) == ["UserPromptSubmit"]
    assert hook["type"] == "command" and hook["timeout"] == 5


def test_hook_silent_when_healthy(shim, tmp_path):
    done = _run(shim, tmp_path, role="controller")
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


def test_hook_exits_without_role(shim, tmp_path, monkeypatch):
    _record_open(tmp_path, monkeypatch)
    done = _run(shim, tmp_path)
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


@pytest.mark.launcher_python
def test_hook_prints_one_line_once_for_open_finding(shim, tmp_path, monkeypatch):
    _record_open(tmp_path, monkeypatch)
    first = _run(shim, tmp_path, role="controller")
    lines = first.stdout.splitlines()
    assert first.returncode == 0 and len(lines) == 1 and len(lines[0]) <= 300
    assert lines[0].startswith("ORCHKIT: [finding 42:1000:F2] class F2 ")
    assert lines[0].endswith("Verify: orchkit finding show 42:1000:F2")
    second = _run(shim, tmp_path, role="controller")
    assert (second.returncode, second.stdout) == (0, "")


def test_hook_never_blocks_on_broken_ledger(shim, tmp_path):
    (tmp_path / "ledger").mkdir()
    (tmp_path / "ledger" / "findings.jsonl").write_text("{not json\n")
    done = _run(shim, tmp_path, role="controller")
    assert (done.returncode, done.stdout) == (0, "")


def test_plugin_registers_only_the_opt_in_bash_guard_and_resume_line():
    data = json.loads((PLUGIN / "hooks" / "hooks.json").read_text())
    assert list(data["hooks"]) == ["PreToolUse", "PostToolUse", "PostToolUseFailure", "PostToolBatch",
                                   "SubagentStart", "SubagentStop", "Stop", "SessionStart"]
    gate = '[ -f "$CLAUDE_PROJECT_DIR/.supespec/orchkit.toml" ] || exit 0; '
    # every other registration is the watcher's, gated on a registered job
    watched = [h["command"] for groups in data["hooks"].values() for g in groups for h in g["hooks"]
               if not h["command"].startswith(gate)]
    assert len(watched) == 8 and len(set(watched)) == 1
    assert watched[0].startswith('[ -d "${XDG_STATE_HOME:-$HOME/.local/state}/orchkit/jobs" ] || exit 0; ')
    group, _ = data["hooks"]["PreToolUse"]
    assert group["matcher"] == "Bash"
    (hook,) = group["hooks"]
    assert hook["command"].startswith(gate)
    start, _ = data["hooks"]["SessionStart"]
    assert start["matcher"] == "resume|compact"
    (start_hook,) = start["hooks"]
    assert start_hook["command"] == gate + ('exec python3 -I "${CLAUDE_PLUGIN_ROOT}/orchkit/templates/hooks/'
                                            'orchkit-resume-line.py"')
    assert sorted(p.name for p in (PLUGIN / "hooks").iterdir()) == ["hooks.json"]


def _session(sid):
    return json.dumps({"session_id": sid, "hook_event_name": "UserPromptSubmit"})


@pytest.mark.launcher_python
def test_hook_line_carries_the_bracketed_finding_tag(shim, tmp_path, monkeypatch):
    _record_open(tmp_path, monkeypatch)
    line = _run(shim, tmp_path, role="controller").stdout.splitlines()[0]
    assert line.startswith("ORCHKIT: [finding 42:1000:F2] ")


@pytest.mark.launcher_python
def test_hook_shows_only_this_projects_findings(shim, tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHKIT_LEDGER_DIR", str(tmp_path / "ledger"))
    (tmp_path / "ledger").mkdir()
    ledger.append({"kind": "seen", "key": "7:1:F2", "cls": "F2", "project": "/elsewhere/other-project",
                   "check": "stuck_waits", "first_seen": 100.0})
    done = _run(shim, tmp_path, role="controller")
    assert (done.returncode, done.stdout) == (0, "")
    _record_open(tmp_path, monkeypatch)  # this project's own finding is still shown, the other one stays unmarked
    assert "42:1000:F2" in _run(shim, tmp_path, role="controller").stdout
    assert ledger.load()["7:1:F2"].hook_sessions == set()


@pytest.mark.launcher_python
def test_hook_shows_each_finding_once_per_session(shim, tmp_path, monkeypatch):
    _record_open(tmp_path, monkeypatch)
    a1 = _run(shim, tmp_path, role="controller", stdin=_session("sess-a"))
    a2 = _run(shim, tmp_path, role="controller", stdin=_session("sess-a"))
    b1 = _run(shim, tmp_path, role="controller", stdin=_session("sess-b"))
    b2 = _run(shim, tmp_path, role="controller", stdin=_session("sess-b"))
    assert "[finding 42:1000:F2]" in a1.stdout and a2.stdout == ""
    assert "[finding 42:1000:F2]" in b1.stdout and b2.stdout == ""
    assert ledger.load()["42:1000:F2"].hook_sessions == {"sess-a", "sess-b"}


@pytest.mark.launcher_python
@pytest.mark.parametrize("stdin", ["", "not json", "[]", json.dumps({"session_id": "../x y"}), json.dumps({"session_id": 5})])
def test_hook_without_a_usable_session_id_still_shows_once(shim, tmp_path, monkeypatch, stdin):
    _record_open(tmp_path, monkeypatch)
    assert "[finding 42:1000:F2]" in _run(shim, tmp_path, role="controller", stdin=stdin).stdout
    assert _run(shim, tmp_path, role="controller", stdin=stdin).stdout == ""
