"""Unset-variable guards: flow-next with GIT_CEILING_DIRECTORIES unset, resolve-route with HOME unset."""
import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FLOW_NEXT = ROOT / "plugins/supespec/skills/flow/scripts/flow-next"
RESOLVE = ROOT / "plugins/supespec/routing/resolve-route"
AGENT = "my-local-agent"


def _git_repo(path):
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


def _env(**extra):
    env = {k: v for k, v in os.environ.items()
           if k not in ("GIT_CEILING_DIRECTORIES", "HOME", "CLAUDE_CODE_EFFORT_LEVEL", "ORCHKIT_CONFIG")}
    env.update(extra)
    return env


def _flow(repo, env):
    return subprocess.run(["bash", str(FLOW_NEXT), "--opening", "--progress"], cwd=repo, env=env,
                          capture_output=True, text=True, timeout=120)


def _seat_repo(tmp_path, agent_dir_root):
    repo = _git_repo(tmp_path / "repo")
    (repo / ".supespec").mkdir()
    override = {"schema": 2, "tiers": {"T1": {"start": {"agent": AGENT, "model": "sonnet", "effort": "medium"}}}}
    (repo / ".supespec" / "routing-map.json").write_text(json.dumps(override), encoding="utf-8")
    agents = agent_dir_root / ".claude" / "agents"
    agents.mkdir(parents=True)
    (agents / f"{AGENT}.md").write_text(f"---\nname: {AGENT}\n---\nbody\n", encoding="utf-8")
    return repo


def _route(repo, env):
    return subprocess.run(["bash", str(RESOLVE), "T1", "start"], cwd=repo, env=env,
                          capture_output=True, text=True, timeout=60)


def test_flow_next_runs_with_ceiling_unset(tmp_path):
    repo = _git_repo(tmp_path / "r")
    r = _flow(repo, _env(HOME=str(tmp_path)))
    assert r.returncode == 0, r.stderr
    assert "unbound variable" not in r.stderr


def test_flow_next_output_same_with_ceiling_set(tmp_path):
    repo = _git_repo(tmp_path / "r")
    unset = _flow(repo, _env(HOME=str(tmp_path)))
    empty = _flow(repo, _env(HOME=str(tmp_path), GIT_CEILING_DIRECTORIES=""))
    ceil = _flow(repo, _env(HOME=str(tmp_path), GIT_CEILING_DIRECTORIES=str(tmp_path)))
    assert unset.returncode == empty.returncode == ceil.returncode == 0, (unset.stderr, ceil.stderr)
    assert ceil.stdout == empty.stdout == unset.stdout


def test_resolve_route_finds_project_agent_with_home_unset(tmp_path):
    repo = _seat_repo(tmp_path, tmp_path / "repo")
    r = _route(repo, _env())
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith(AGENT)


def test_resolve_route_still_uses_global_agents_dir(tmp_path):
    home = tmp_path / "home"
    repo = _seat_repo(tmp_path, home)
    r = _route(repo, _env(HOME=str(home)))
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith(AGENT)


def test_resolve_route_home_unset_global_only_agent_not_found(tmp_path):
    home = tmp_path / "home"
    repo = _seat_repo(tmp_path, home)
    r = _route(repo, _env())
    assert r.returncode == 3
    assert "unbound variable" not in r.stderr
