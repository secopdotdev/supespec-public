import json
import os
import subprocess
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[2] / "plugins" / "supespec"
HOOKS_JSON = PLUGIN / "hooks" / "hooks.json"
SOURCES = ("resume", "compact")


def _command():
    data = json.loads(HOOKS_JSON.read_text())
    group, _ = data["hooks"]["SessionStart"]  # the resume line, then the watcher
    assert group["matcher"] == "resume|compact"
    (hook,) = group["hooks"]
    return hook["command"]


def _run(project, source):
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_PROJECT_DIR", "CLAUDE_PLUGIN_ROOT")}
    env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN)
    env["CLAUDE_PROJECT_DIR"] = str(project)
    env["HOME"] = str(project / "home")  # the real HOME may hold the start brief
    payload = {"hook_event_name": "SessionStart", "source": source}
    return subprocess.run(["sh", "-c", _command()], input=json.dumps(payload), capture_output=True,
                          text=True, env=env, cwd=project, timeout=60)


def _state(project, rel, status, age=0):
    path = project / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"# STATE x\nUpdated: now\nStatus: {status}\nDone: 0/0; last none none\n")
    stamp = path.stat().st_mtime - age  # read from the file just written, not a clock
    os.utime(path, (stamp, stamp))
    return path


def _config(project):
    (project / ".supespec").mkdir(exist_ok=True)
    (project / ".supespec" / "orchkit.toml").write_text("")


@pytest.mark.parametrize("source", SOURCES)
def test_no_config_is_silent(tmp_path, source):
    _state(tmp_path, ".superpowers/sdd/a/STATE.md", "building")
    done = _run(tmp_path, source)
    assert (done.returncode, done.stdout) == (0, "")


@pytest.mark.parametrize("source", SOURCES)
def test_prints_one_line_naming_the_state(tmp_path, source):
    _config(tmp_path)
    _state(tmp_path, ".superpowers/sdd/a/STATE.md", "building")
    done = _run(tmp_path, source)
    assert done.returncode == 0
    assert done.stdout == ("orchkit: active STATE.md .superpowers/sdd/a/STATE.md; "
                           "read it first, then progress.md if present.\n")
    assert len(done.stdout.rstrip("\n")) <= 160


def test_worktree_state_is_found(tmp_path):
    _config(tmp_path)
    rel = ".claude/worktrees/w1/.superpowers/sdd/b/STATE.md"
    _state(tmp_path, rel, "building")
    assert rel in _run(tmp_path, "resume").stdout


def test_picks_the_building_one_over_a_newer_merged(tmp_path):
    _config(tmp_path)
    _state(tmp_path, ".superpowers/sdd/old/STATE.md", "building", age=500)
    _state(tmp_path, ".superpowers/sdd/new/STATE.md", "merged")
    done = _run(tmp_path, "compact")
    assert len(done.stdout.splitlines()) == 1 and "sdd/old/STATE.md" in done.stdout


def test_newest_building_wins(tmp_path):
    _config(tmp_path)
    _state(tmp_path, ".superpowers/sdd/old/STATE.md", "building", age=500)
    _state(tmp_path, ".superpowers/sdd/new/STATE.md", "building")
    assert "sdd/new/STATE.md" in _run(tmp_path, "resume").stdout


def test_none_building_prints_nothing(tmp_path):
    _config(tmp_path)
    _state(tmp_path, ".superpowers/sdd/a/STATE.md", "merged")
    _state(tmp_path, ".superpowers/sdd/b/STATE.md", "waiting")
    done = _run(tmp_path, "resume")
    assert (done.returncode, done.stdout) == (0, "")


def test_silent_where_the_start_brief_is_installed(tmp_path):
    _config(tmp_path)
    _state(tmp_path, ".superpowers/sdd/a/STATE.md", "building")
    brief = tmp_path / "home" / ".claude" / "tools" / "start_brief.py"
    brief.parent.mkdir(parents=True)
    brief.write_text("")
    done = _run(tmp_path, "resume")
    assert (done.returncode, done.stdout) == (0, "")


SPLIT = "## Sequence to 100%\n\n| ID | Plan | Needs | Touches | State | Tasks | Proof |\n|---|---|---|---|---|---|---|\n"
LEGACY = "| ID | Task | State |\n|---|---|---|\n"


@pytest.mark.parametrize("page, tail", [(SPLIT, "read it first, then run `orchkit progress next`."),
                                        (LEGACY, "read it first, then progress.md if present.")])
def test_line_follows_the_page_layout(tmp_path, page, tail):
    _config(tmp_path)
    _state(tmp_path, ".superpowers/sdd/a/STATE.md", "building")
    (tmp_path / "progress.md").write_text(page)
    assert _run(tmp_path, "resume").stdout == f"orchkit: active STATE.md .superpowers/sdd/a/STATE.md; {tail}\n"


def test_split_page_of_the_state_worktree_counts(tmp_path):
    _config(tmp_path)
    _state(tmp_path, ".claude/worktrees/w1/.superpowers/sdd/b/STATE.md", "building")
    (tmp_path / ".claude/worktrees/w1/progress.md").write_text(SPLIT)
    assert "orchkit progress next" in _run(tmp_path, "resume").stdout


def test_malformed_state_exits_quietly(tmp_path):
    _config(tmp_path)
    path = tmp_path / ".superpowers/sdd/a/STATE.md"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"\xff\xfe\x00 Status: building\n")
    done = _run(tmp_path, "resume")
    assert (done.returncode, done.stdout) == (0, "")
