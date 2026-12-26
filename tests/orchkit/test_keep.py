import os
import subprocess
import sys
from pathlib import Path

import pytest

from orchkit import cli, config, keep
from orchkit.checks import keepfile, procs

NOW = 2_000_000
BTIME = 1_000_000
HOUR = 3600
TICKS = os.sysconf("SC_CLK_TCK")
ME = 4242
LAUNCHER = Path(__file__).resolve().parents[2] / "plugins" / "supespec" / "bin" / "orchkit"


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
                   cwd=cwd, check=True, capture_output=True)


class World:
    """A fake /proc, a config whose state_dir is absolute, and the caller's own pid set to ME."""

    def __init__(self, tmp_path, monkeypatch):
        self.proc = tmp_path / "proc"
        self.proc.mkdir()
        (self.proc / "stat").write_text(f"cpu 1\nbtime {BTIME}\n")
        monkeypatch.setenv("ORCHKIT_PROC_DIR", str(self.proc))
        monkeypatch.setenv("ORCHKIT_NOW", str(NOW))
        monkeypatch.setattr(keep, "_me", lambda: ME)
        self.repo = tmp_path / "repo"
        self.repo.mkdir()
        self.state = tmp_path / "state"
        self.state.mkdir()
        self.cfg = config.defaults()
        self.cfg["project"]["state_dir"] = str(self.state)
        self.ctx = {"cfg": self.cfg, "claude_bin": str(tmp_path / "no-such-claude"), "budget_s": 100, "repo_root": self.repo, "state_dir": self.state,
                    "meta": {}, "remaining": lambda: 100.0}
        self.file = self.state / "keep.txt"

    def add(self, pid, argv, age_s=2 * HOUR, ppid=1):
        d = self.proc / str(pid)
        d.mkdir(exist_ok=True)
        ticks = int((NOW - age_s - BTIME) * TICKS)
        tail = " ".join([str(ppid)] + ["0"] * 17 + [str(ticks)] + ["0"] * 10)
        (d / "stat").write_text(f"{pid} ({os.path.basename(argv[0])}) S {tail}\n")
        (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")

    def keep(self, *args):
        return keep.main(list(args), self.ctx)

    def lines(self):
        return self.file.read_text().splitlines() if self.file.exists() else []


@pytest.fixture
def w(tmp_path, monkeypatch):
    world = World(tmp_path, monkeypatch)
    world.add(ME, ["python3", "-I", "-c", "code", "procs", "keep"], age_s=5, ppid=900)
    world.add(900, ["bash", "-c", "orchkit procs keep server-xyz-1 --reason because"], age_s=60, ppid=800)
    world.add(800, ["claude", "-p", "--model", "opus", "agent-brief-text-here"], age_s=HOUR, ppid=1)
    return world


# adding

def test_keep_appends_pattern_tab_reason_and_lists_it(w, capsys):
    assert w.keep("keep", "server-xyz-1", "--reason", "dev server for tests") == 0
    assert w.lines() == ["server-xyz-1\tdev server for tests"]
    capsys.readouterr()
    assert w.keep("list") == 0
    assert capsys.readouterr().out == "server-xyz-1\tdev server for tests\n"


def test_a_shell_ancestor_is_tested_by_argv0_only_so_its_own_command_text_is_accepted(w):
    # the bash parent's -c text names the pattern, as every agent shell does
    assert w.keep("keep", "server-xyz-1", "--reason", "dev server for tests") == 0


@pytest.mark.launcher_python
def test_a_real_bash_parent_whose_c_text_holds_the_pattern_is_accepted(tmp_path):
    cfg = tmp_path / "cfg.toml"
    state = tmp_path / "st"
    cfg.write_text(f'[project]\nstate_dir = "{state}"\n')
    line = f'{LAUNCHER} procs keep server-xyz-1 --reason "dev server for tests"; true'
    env = {k: v for k, v in os.environ.items() if not k.startswith("ORCHKIT_")}
    env.update(ORCHKIT_CONFIG=str(cfg), HOME=str(tmp_path))
    done = subprocess.run(["bash", "-c", line], capture_output=True, text=True, env=env, cwd=tmp_path)
    assert done.returncode == 0, done.stderr
    assert (state / "keep.txt").read_text() == "server-xyz-1\tdev server for tests\n"


def test_a_non_shell_ancestor_is_tested_by_its_full_command_line(w, capsys):
    assert w.keep("keep", "agent-brief-text", "--reason", "would hide the agent") == 64
    assert "matches" in capsys.readouterr().err
    assert w.keep("keep", "claude", "--reason", "would hide the agent") == 64
    assert w.lines() == []


def test_a_shell_ancestor_is_still_refused_by_its_argv0(w):
    w.add(900, ["/usr/bin/bash", "-c", "x"], ppid=800)
    assert w.keep("keep", "/usr/bin/bash", "--reason", "would hide the shell") == 64


def test_the_caller_itself_is_not_tested_by_its_own_command_line(w):
    w.add(ME, ["python3", "procs", "keep", "caller-only-text"], age_s=5, ppid=900)
    assert w.keep("keep", "caller-only-text", "--reason", "fine to keep this") == 0


@pytest.mark.parametrize("pattern", ["orchkit sweep", "bin/orchkit", "-m orchkit sweep"])
def test_a_pattern_that_matches_the_sweep_is_refused(w, pattern):
    assert w.keep("keep", pattern, "--reason", "would hide the sweep") == 64
    assert w.lines() == []


@pytest.mark.parametrize("pattern, reason", [
    ("short", "a perfectly long reason"),
    ("1234567", "a perfectly long reason"),
    ("long-enough-pattern", "short"),
    ("long-enough-pattern", "1234567"),
    ("long-enough-pattern", "        "),
    ("        ", "a perfectly long reason"),
    ("", "a perfectly long reason"),
    ("   padded-pattern   ", "a perfectly long reason"),
    ("tab\tinside-pattern", "a perfectly long reason"),
    ("long-enough-pattern", "reason with\nnewline"),
])
def test_keep_refuses_a_short_or_blank_pattern_or_reason(w, pattern, reason):
    assert w.keep("keep", pattern, "--reason", reason) == 64
    assert w.lines() == []


def test_keep_needs_a_reason_and_a_known_verb(w):
    assert w.keep("keep", "long-enough-pattern") == 64
    assert w.keep("frobnicate") == 64
    assert w.keep() == 64


def test_keeping_a_pattern_twice_writes_one_line_and_drop_removes_it(w, capsys):
    assert w.keep("keep", "server-xyz-1", "--reason", "dev server for tests") == 0
    assert w.keep("keep", "server-xyz-1", "--reason", "dev server for tests") == 0
    assert "already kept" in capsys.readouterr().out
    assert len(w.lines()) == 1
    assert w.keep("keep", "second-pattern-1", "--reason", "another long reason") == 0
    assert w.keep("drop", "server-xyz-1") == 0
    assert w.lines() == ["second-pattern-1\tanother long reason"]
    assert w.keep("drop", "server-xyz-1") == 1


# the sweep

def test_procs_skips_a_kept_pattern_and_still_lists_the_rest(w):
    w.add(10, ["node", "server-xyz-1", "--port", "9"])
    w.add(11, ["node", "other-server"])
    w.file.write_text("server-xyz-1\tdev server for tests\n")
    assert list(procs.run(w.ctx)) == ["11"]
    assert keepfile.run(w.ctx) == {}


@pytest.mark.parametrize("bad", [
    "\tno pattern but a reason",
    "          \ta padded blank pattern",
    "short\ta perfectly long reason",
    "no-tab-and-no-reason-at-all",
    "node-pattern-x\tshort",
    "orchkit sweep\twould hide the sweep",
    "",
    "claude -p --model\twould hide the agent",
])
def test_a_corrupt_line_hides_nothing_and_is_reported(w, bad):
    w.add(10, ["node", "server-xyz-1", "--port", "9"])
    w.add(11, ["node", "short", "orchkit sweep"])
    w.file.write_text(f"{bad}\nserver-xyz-1\tdev server for tests\n")
    assert list(procs.run(w.ctx)) == ["11"]  # the good line still works, the bad one hides nothing
    with pytest.raises(RuntimeError, match="line 1"):
        keepfile.run(w.ctx)


def test_a_keep_file_that_is_not_a_regular_file_is_reported_and_hides_nothing(w):
    w.add(10, ["node", "server-xyz-1"])
    os.mkfifo(w.file)
    assert "10" in procs.run(w.ctx)
    with pytest.raises(RuntimeError, match="not a readable regular file"):
        keepfile.run(w.ctx)


def test_no_keep_file_is_not_a_problem(w):
    assert keepfile.run(w.ctx) == {}


def test_list_exits_two_and_names_a_corrupt_line(w, capsys):
    w.file.write_text("short\tlong enough reason\nserver-xyz-1\tdev server for tests\n")
    assert w.keep("list") == 2
    captured = capsys.readouterr()
    assert captured.out == "server-xyz-1\tdev server for tests\n"
    assert "line 1" in captured.err


# the state directory

def test_a_worktree_reads_and_writes_the_main_checkouts_keep_file(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    main = tmp_path / "main"
    main.mkdir()
    git(main, "init", "-q", "-b", "main")
    (main / ".orchkit.toml").write_text('[project]\nstate_dir = ".scratch/orchkit"\n')
    git(main, "add", ".orchkit.toml")
    git(main, "commit", "-q", "-m", "first")
    tree = main / "wt" / "t1"
    git(main, "worktree", "add", "-q", str(tree), "-b", "t1")
    monkeypatch.chdir(tree)
    code = cli.main(["procs", "keep", "server-xyz-1", "--reason", "dev server for tests"])
    assert code == 0, capsys.readouterr().err
    assert (main / ".scratch" / "orchkit" / "keep.txt").read_text() == "server-xyz-1\tdev server for tests\n"
    assert not list(tree.rglob("keep.txt"))
    capsys.readouterr()
    monkeypatch.chdir(main)
    assert cli.main(["procs", "list"]) == 0
    assert capsys.readouterr().out == "server-xyz-1\tdev server for tests\n"


def test_a_relative_state_dir_resolves_against_the_main_checkout_from_a_worktree(tmp_path):
    main = tmp_path / "main"
    main.mkdir()
    git(main, "init", "-q", "-b", "main")
    (main / "f").write_text("1")
    git(main, "add", "f")
    git(main, "commit", "-q", "-m", "first")
    tree = tmp_path / "wt"
    git(main, "worktree", "add", "-q", str(tree), "-b", "t1")
    cfg = config.defaults()
    assert keep.state_dir(cfg, tree) == main.resolve() / ".scratch" / "orchkit"
    assert keep.state_dir(cfg, main) == main.resolve() / ".scratch" / "orchkit"
    cfg["project"]["state_dir"] = str(tmp_path / "elsewhere")
    assert keep.state_dir(cfg, tree) == tmp_path / "elsewhere"
    assert keep.state_dir(config.defaults(), tmp_path / "not-a-repo") == tmp_path / "not-a-repo" / ".scratch" / "orchkit"


@pytest.mark.launcher_python
def test_the_launcher_routes_the_procs_command(tmp_path):
    cfg = tmp_path / "cfg.toml"
    cfg.write_text(f'[project]\nstate_dir = "{tmp_path / "st"}"\n')
    env = {k: v for k, v in os.environ.items() if not k.startswith("ORCHKIT_")}
    env["ORCHKIT_CONFIG"] = str(cfg)
    done = subprocess.run([str(LAUNCHER), "procs", "list"], capture_output=True, text=True,
                          env=env, cwd=tmp_path)
    assert (done.returncode, done.stdout) == (0, "")
