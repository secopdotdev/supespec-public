import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[2] / "plugins" / "supespec"
HOOKS_JSON = PLUGIN / "hooks" / "hooks.json"
COMMAND = ('[ -f "$CLAUDE_PROJECT_DIR/.supespec/orchkit.toml" ] || exit 0; '
           'exec python3 -I "${CLAUDE_PLUGIN_ROOT}/orchkit/templates/hooks/orchkit-bash-wait-guard.py"')
REFUSED = {"tool_name": "Bash", "tool_input": {"command": "cat > /tmp/x"}}
ALLOWED = {"tool_name": "Bash", "tool_input": {"command": "ls -la"}}


def _hook():
    assert HOOKS_JSON.is_file(), "plugin hook file missing"
    data = json.loads(HOOKS_JSON.read_text())
    group, _ = data["hooks"]["PreToolUse"]  # the wait-guard, then the watcher
    (hook,) = group["hooks"]
    return group, hook


def _git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
                   env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
                        "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})


def _run(payload, project_dir, cwd, plugin_root=PLUGIN, path=None):
    _, hook = _hook()
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_PROJECT_DIR", "CLAUDE_PLUGIN_ROOT")}
    env["CLAUDE_PLUGIN_ROOT"] = str(plugin_root)
    if path is not None:
        env["PATH"] = path
    if project_dir is not None:
        env["CLAUDE_PROJECT_DIR"] = str(project_dir)
    return subprocess.run(["sh", "-c", hook["command"]], input=json.dumps(payload), capture_output=True,
                          text=True, env=env, cwd=cwd, timeout=60)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _git("init", "-q", cwd=root)
    return root


def _add_config(root):
    (root / ".supespec").mkdir()
    (root / ".supespec" / "orchkit.toml").write_text("")


def test_hook_shape():
    group, hook = _hook()
    assert group["matcher"] == "Bash"
    assert hook["type"] == "command"
    assert hook["command"] == COMMAND


def test_hook_noop_without_config(repo):
    for payload in (REFUSED, ALLOWED):
        done = _run(payload, repo, repo)
        assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


def test_hook_guards_with_config(repo):
    _add_config(repo)
    done = _run(REFUSED, repo, repo)
    assert done.returncode == 2
    assert done.stderr.startswith("orchkit: refused: ")
    assert "Use: " in done.stderr
    ok = _run(ALLOWED, repo, repo)
    assert (ok.returncode, ok.stdout, ok.stderr) == (0, "", "")


def test_hook_in_worktree(repo, tmp_path):
    _add_config(repo)
    _git("add", ".supespec/orchkit.toml", cwd=repo)
    _git("commit", "-q", "-m", "config", cwd=repo)
    wt = tmp_path / "wt"
    _git("worktree", "add", "-q", str(wt), cwd=repo)
    done = _run(REFUSED, wt, wt)
    assert done.returncode == 2 and done.stderr.startswith("orchkit: refused: ")


def test_hook_noop_in_worktree_without_config(repo, tmp_path):
    (repo / "f").write_text("x")
    _git("add", "f", cwd=repo)
    _git("commit", "-q", "-m", "init", cwd=repo)
    wt = tmp_path / "wt"
    _git("worktree", "add", "-q", str(wt), cwd=repo)
    done = _run(REFUSED, wt, wt)
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


def test_hook_noop_outside_any_repo(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    for project_dir in (None, outside):
        done = _run(REFUSED, project_dir, outside)
        assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


def test_hook_with_spaces_in_the_project_dir_and_the_plugin_root(tmp_path):
    root = tmp_path / "my project"
    root.mkdir()
    _git("init", "-q", cwd=root)
    spaced_plugin = tmp_path / "plug in"
    spaced_plugin.symlink_to(PLUGIN)
    quiet = _run(REFUSED, root, root, plugin_root=spaced_plugin)  # no config: inert
    assert (quiet.returncode, quiet.stdout, quiet.stderr) == (0, "", "")
    _add_config(root)
    refused = _run(REFUSED, root, root, plugin_root=spaced_plugin)
    assert refused.returncode == 2 and refused.stderr.startswith("orchkit: refused: ")
    allowed = _run(ALLOWED, root, root, plugin_root=spaced_plugin)
    assert (allowed.returncode, allowed.stdout, allowed.stderr) == (0, "", "")


def test_hook_from_a_subagent_payload_is_guarded_the_same(repo):
    _add_config(repo)
    refused = _run({**REFUSED, "agent_id": "agent-abc123", "agent_type": "supespec:executor-haiku"}, repo, repo)
    assert refused.returncode == 2 and refused.stderr.startswith("orchkit: refused: ")
    # A subagent call with no timeout now also gets a note (rule 5 / C1), so the allowed call carries one.
    allowed = _run({**ALLOWED, "tool_input": {**ALLOWED["tool_input"], "timeout": 120000}, "agent_id": "agent-abc123"},
                   repo, repo)
    assert (allowed.returncode, allowed.stdout, allowed.stderr) == (0, "", "")


def test_hook_with_config_but_no_python3_fails_loud_not_silent(repo, tmp_path):
    # A configured project whose PATH has no python3 gets a non-blocking error (exit 127 and a stderr line)
    # on every Bash call. That is the intended fail mode: the guard is visibly absent, not silently skipped.
    _add_config(repo)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "sh").symlink_to(shutil.which("sh"))
    done = _run(REFUSED, repo, repo, path=str(bindir))
    assert done.returncode == 127 and done.stderr.strip() != ""


@pytest.mark.skipif(shutil.which("claude") is None, reason="claude CLI not on PATH")
def test_hook_plugin_validate(tmp_path):
    done = subprocess.run(["claude", "plugin", "validate", str(PLUGIN)], capture_output=True, text=True,
                          cwd=tmp_path, timeout=120, env={**os.environ, "HOME": str(tmp_path)})
    assert done.returncode == 0, done.stdout + done.stderr
