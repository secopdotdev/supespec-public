import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from orchkit import cli, config, supervisor

LAUNCHER = Path(__file__).resolve().parents[2] / "plugins" / "supespec" / "bin" / "orchkit"


def _env(**extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith("ORCHKIT_") and k != "PYTHONPATH"}
    env.update(extra)
    return env


@pytest.mark.launcher_python
def test_launcher_runs_from_temp_cwd(tmp_path):
    done = subprocess.run([str(LAUNCHER), "--help"], capture_output=True, text=True,
                          env=_env(), cwd=tmp_path, timeout=60)
    assert done.returncode == 0, done.stderr
    assert "sweep" in done.stdout


@pytest.mark.launcher_python
def test_launcher_ignores_planted_pythonpath_package(tmp_path):
    plant = tmp_path / "plant" / "orchkit"
    plant.mkdir(parents=True)
    (plant / "__init__.py").write_text("")
    (plant / "cli.py").write_text("def main(argv):\n    print('PLANTED')\n    return 0\n")
    done = subprocess.run([str(LAUNCHER), "--help"], capture_output=True, text=True,
                          env=_env(PYTHONPATH=str(tmp_path / "plant")), cwd=tmp_path, timeout=60)
    assert "PLANTED" not in done.stdout + done.stderr
    assert done.returncode == 0 and "sweep" in done.stdout


def test_launcher_exit_2_without_python314(tmp_path):
    stub = tmp_path / "stub"
    stub.mkdir()
    (stub / "python3").write_text("#!/bin/sh\necho 'Python 3.12.0'\n")
    (stub / "python3").chmod(0o755)
    done = subprocess.run(["/bin/bash", str(LAUNCHER), "--help"], capture_output=True, text=True,
                          env={"PATH": str(stub)}, cwd=tmp_path, timeout=60)
    assert done.returncode == 2
    assert done.stderr.strip() == "orchkit: needs Python 3.14 or newer (found: Python 3.12.0)"


def _run_sh(script, cwd, **kw):
    return subprocess.run(["/bin/bash", "-c", script], capture_output=True, text=True,
                          env=_env(), cwd=cwd, timeout=60, **kw)


def _git_repo(path):
    path.mkdir(exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    return path


@pytest.mark.launcher_python
def test_slot_and_merge_lock_claims_hold_across_launcher_calls_in_one_shell(tmp_path):
    # The owner is a token, not a pid, so a second claim is BUSY whichever process makes it.
    repo = _git_repo(tmp_path / "repo")
    script = f"""
        L={LAUNCHER}
        $L slot acquire suite --owner s1; echo "a1=$?"
        $L slot acquire suite --owner s2; echo "a2=$?"
        $L slot release suite --owner s1; echo "r1=$?"
        $L merge-lock acquire --owner s1; echo "m1=$?"
        $L merge-lock acquire --owner s2; echo "m2=$?"
        $L merge-lock release --owner s1; echo "mr=$?"
    """
    out = _run_sh(script, repo).stdout
    assert "a1=0" in out and "a2=1" in out and "BUSY slot suite" in out, out
    assert "r1=0" in out, out
    assert "m1=0" in out and "m2=1" in out and "STALE" not in out, out
    assert "mr=0" in out, out


@pytest.mark.launcher_python
def test_second_process_cannot_claim_a_slot_while_the_first_holder_lives(tmp_path):
    repo = _git_repo(tmp_path / "repo")
    holder = subprocess.Popen(
        ["/bin/bash", "-c", f"{LAUNCHER} slot acquire suite --owner holder-1 && echo HELD && sleep 30"],
        stdout=subprocess.PIPE, text=True, env=_env(), cwd=repo)
    try:
        first = holder.stdout.readline()
        assert first.startswith("OK"), first
        line = holder.stdout.readline()
        assert line.strip() == "HELD", line
        second = _run_sh(f"{LAUNCHER} slot acquire suite --owner second-1", repo)
        assert second.returncode == 1 and "BUSY slot suite" in second.stdout, second.stdout + second.stderr
    finally:
        holder.kill()
        holder.wait()


# --- no dollar cap: a total never stops or asks, whatever [approvals] budget_usd says -----------------

FAKE_CLAUDE = Path(__file__).resolve().parent / "fakes" / "claude"


def _launch(tmp_path, monkeypatch, approvals):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for tool in ("cat", "sleep", "env"):
        os.symlink(shutil.which(tool), bindir / tool)
    os.symlink(FAKE_CLAUDE.parent / "tmux", bindir / "tmux")
    os.symlink(FAKE_CLAUDE, bindir / "claude")
    argv_file = tmp_path / "argv"
    monkeypatch.setenv("PATH", str(bindir))
    monkeypatch.setenv("FAKE_CLAUDE_ARGV", str(argv_file))
    monkeypatch.setenv("FAKE_CLAUDE_STDIN", str(tmp_path / "stdin"))
    root, wt = tmp_path / "proj", tmp_path / "wt"
    root.mkdir()
    wt.mkdir()
    (tmp_path / "brief.md").write_text("go\n")
    cfg_file = root / ".orchkit.toml"
    cfg_file.write_text('[project]\nstate_dir = "state"\n' + approvals)
    rc = cli.main(["--config", str(cfg_file), "super", "launch", "--name", "alpha",
                   "--workspace", str(tmp_path / "ws"), "--cwd", str(wt), "--brief", str(tmp_path / "brief.md"),
                   "--model", "sonnet", "--effort", "high"])
    run = supervisor.load_runs(config.load(cfg_file))[-1]
    for _ in range(3000):  # at most about 30 s, counted, not timed; the stub is not our child
        if argv_file.exists() and "--" in argv_file.read_text().splitlines():
            break
        time.sleep(0.01)
    return rc, run, argv_file.read_text().splitlines()


def test_a_launch_passes_no_dollar_cap_to_claude(tmp_path, monkeypatch):
    rc, run, argv = _launch(tmp_path, monkeypatch, "[approvals]\nbudget_usd = 12.5\n")
    assert rc == 0
    assert "--max-budget-usd" not in argv
    assert "--max-budget-usd" not in supervisor.build_argv(run, resume=True)
