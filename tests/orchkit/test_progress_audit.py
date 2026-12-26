"""The writing verbs under attack: parallel runs, stopped runs, hook environments, links and leftover state."""
import os
import signal
import subprocess
import time
from pathlib import Path

import pytest

from orchkit import parallel, paths, progress_claims, progress_index as pi, progress_index_check, progress_sources
from orchkit import progress_write as pw

from test_progress_read import PLANS, basic, git, plan, run, write

ORCHKIT = Path(__file__).resolve().parents[2] / "plugins" / "supespec" / "bin" / "orchkit"
R7 = f"{PLANS}/R7.md"
S = f"{PLANS}/S.md"
SMALL = f"{PLANS}/small-changes.md"
OPEN = ("-", "open")
RAW = "# Two Implementation Plan\n\n### Task 1: a\n\nbody\n"


@pytest.fixture(autouse=True)
def session(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "T")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "t@example.com")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "me")
    monkeypatch.delenv("CLAUDE_PID", raising=False)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    files = {R7: plan("R7", OPEN, OPEN), S: plan("S", OPEN, OPEN)}
    return basic(tmp_path, monkeypatch, [("R7", "-", "open"), ("S", "-", "open")], files)


@pytest.fixture
def ctx(repo):
    cfg = {"project": {"integration_branch": "main"}, "progress": {"page": "progress.md"}}
    return {"cfg": cfg, "repo_root": repo, "state_dir": repo / ".scratch" / "orchkit"}


def make_state_dir(ctx):
    ctx["state_dir"].mkdir(parents=True)
    (ctx["state_dir"] / ".gitignore").write_text("*\n")


def sha(repo, ref="HEAD"):
    return git(repo, "rev-parse", ref)


def hook(repo, name, body):
    path = repo / ".git" / "hooks" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)
    return path


def edit(root: Path):
    (root / "progress.md").write_text((root / "progress.md").read_text() + "x\n")
    (root / "new.md").write_text("new\n")
    return [root / "progress.md", root / "new.md"]


def task(text, ident):
    return next(t for t in pi.read_plan(text).tasks if t.id == ident)


def settled(repo, ctx):
    """Nothing is left of a run: no lock, no temporary worktree, a clean checkout."""
    assert not (ctx["state_dir"] / "merge.lock").exists()
    assert not (ctx["state_dir"] / "index-wt").exists()
    assert not (repo / ".git" / "index.lock").exists()
    assert "index-wt" not in git(repo, "worktree", "list")
    assert git(repo, "status", "--porcelain") == ""


def at_once(repo, commands):
    started = [subprocess.Popen([str(ORCHKIT), "progress", *c], cwd=repo, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) for c in commands]
    return [(p.communicate(timeout=120)[0], p.returncode) for p in started]


# ---------------------------------------------------------------- one writer at a time

def test_parallel_ticks_of_one_plan_are_all_recorded(tmp_path, monkeypatch):
    repo = basic(tmp_path, monkeypatch, [("R7", "-", "open")], {R7: plan("R7", *[OPEN] * 8)})
    proof = f"{sha(repo)}; t exit=0"
    done = at_once(repo, [("done", f"R7.{n}", "--proof", proof) for n in range(1, 9)])
    assert [code for _out, code in done] == [0] * 8, done
    assert [t.state.kind for t in pi.read_plan((repo / R7).read_text()).tasks] == ["done"] * 8


def test_parallel_s_ticks_under_one_lock_owner_are_all_recorded(tmp_path, monkeypatch, repo, ctx):
    write(repo, S, plan("S", *[OPEN] * 5))
    git(repo, "commit", "-q", "-am", "five")
    make_state_dir(ctx)
    (ctx["state_dir"] / "merge.lock").write_text(parallel.Claim("me", None, 0, paths.now() + 600).text())
    proof = f"{sha(repo)}; t exit=0"
    done = at_once(repo, [("done", f"S.{n}", "--proof", proof, "--owner", "me") for n in range(1, 6)])
    assert [code for _out, code in done] == [0] * 5, done
    assert [t.state.kind for t in pi.read_plan(git(repo, "show", f"main:{S}")).tasks] == ["done"] * 5


# ---------------------------------------------------------------- uncommitted work

def append(path):
    with open(path, "a", encoding="utf-8") as handle:
        handle.write("SESSION EDIT\n")


def test_add_keeps_an_edit_made_while_it_waited(repo, monkeypatch, capsys):
    git(repo, "switch", "-q", "-c", "feat")
    write(repo, "two.md", RAW)
    real = pw._sync

    def slow(*args):
        append(repo / "two.md")
        return real(*args)

    monkeypatch.setattr(pw, "_sync", slow)
    code, out, err = run(capsys, "add", "--plan", "two.md", "--requirement", "w")
    assert code == 0, out + err
    assert (repo / "two.md").read_text() == RAW + "SESSION EDIT\n"
    assert "two.md changed" in out and "kept" in out
    assert "## Tasks" in git(repo, "show", "main:two.md")


def test_done_keeps_an_edit_made_during_the_reopening_commit(tmp_path, monkeypatch, capsys):
    repo = basic(tmp_path, monkeypatch, [("R7", "-", "waiting you")], {R7: plan("R7", ("-", "waiting you"), OPEN)})
    real = pw.commit

    def slow(*args, **kwargs):
        out = real(*args, **kwargs)
        append(repo / R7)
        return out

    monkeypatch.setattr(pw, "commit", slow)
    code, out, err = run(capsys, "done", "R7.1", "--proof", f"{sha(repo)}; t exit=0")
    assert code == 0, out + err
    text = (repo / R7).read_text()
    assert "SESSION EDIT" in text and task(text, "R7.1").state.kind == "done"


# ---------------------------------------------------------------- stopped runs

def default_signals():
    for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, signal.SIG_DFL)


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGHUP, signal.SIGINT])
def test_a_signal_during_the_commit_leaves_nothing_behind(tmp_path, repo, ctx, number):
    marker, head = tmp_path / "in-hook", sha(repo)
    slow = hook(repo, "pre-commit", f"touch '{marker}'\nsleep 3")
    with open(tmp_path / "out", "w") as out:
        running = subprocess.Popen([str(ORCHKIT), "progress", "add", "--small", "x :: y"], cwd=repo, stdout=out,
                                   stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, preexec_fn=default_signals)
        for _ in range(1500):
            if marker.exists():
                break
            time.sleep(0.02)
        running.send_signal(number)
        code = running.wait(timeout=30)
    said = (tmp_path / "out").read_text()
    assert code == 128 + number, said
    assert "stopped by" in said and "nothing was committed" in said
    assert sha(repo) == head
    settled(repo, ctx)
    slow.unlink()
    assert at_once(repo, [("add", "--small", "x :: y")])[0][1] == 0


@pytest.mark.parametrize("branch", ["main", "feat"])
def test_a_timeout_in_a_post_commit_hook_keeps_the_commit_and_its_files(monkeypatch, repo, ctx, branch):
    if branch != "main":
        git(repo, "switch", "-q", "-c", branch)
    hook(repo, "post-commit", "sleep 3")
    monkeypatch.setattr(pw._run, "__kwdefaults__", {"timeout": 1.0})
    made = pw.commit(ctx, edit, "progress: tick")
    assert made == sha(repo, "main")
    assert git(repo, "log", "-1", "--format=%s", "main") == "progress: tick"
    assert git(repo, "show", "main:new.md") == "new"
    assert (repo / "new.md").exists() == (branch == "main")
    settled(repo, ctx)


def test_a_timeout_before_the_commit_leaves_nothing_behind(monkeypatch, repo, ctx):
    head = sha(repo)
    hook(repo, "pre-commit", "sleep 3")
    monkeypatch.setattr(pw._run, "__kwdefaults__", {"timeout": 1.0})
    with pytest.raises(pw.Refused, match="timed out"):
        pw.commit(ctx, edit, "progress: tick")
    assert sha(repo) == head and not (repo / "new.md").exists()
    settled(repo, ctx)


# ---------------------------------------------------------------- proof at land

@pytest.mark.parametrize("proof", ["", "it works"])
def test_land_refuses_a_done_task_without_proof(tmp_path, monkeypatch, capsys, proof):
    text = plan("R7", ("-", "done 2026-12-01"), OPEN).replace("| done 2026-12-01 | |", f"| done 2026-12-01 | {proof} |")
    repo = basic(tmp_path, monkeypatch, [("R7", "-", "open")], {R7: text})
    head = sha(repo)
    code, out, _ = run(capsys, "land", "R7", "--merge", head, "--proof", "ok", "--done", f"R7.2={head}; t exit=0")
    assert code == 1 and "R7.1" in out and "R7.2" not in out, out
    assert sha(repo) == head


def test_land_s_refuses_a_done_task_without_proof(tmp_path, monkeypatch, capsys):
    repo = basic(tmp_path, monkeypatch, [("S", "-", "open")], {S: plan("S", OPEN)})
    proven = f"| done 2026-12-01 | {sha(repo)}; t exit=0 |"
    text = plan("S", *[("-", "done 2026-12-01")] * 15).replace("| done 2026-12-01 | |", proven)
    write(repo, S, text.replace(f"| check7 | - {proven}", "| check7 | - | done 2026-12-01 | |"))
    git(repo, "commit", "-q", "-m", "finished", "--", S)
    head = sha(repo)
    code, out, _ = run(capsys, "land", "S")
    assert code == 1 and "S.7: done without a proof" in out, out
    assert sha(repo) == head and not (repo / "docs/progress-done.md").exists()


# ---------------------------------------------------------------- git's own variables

def test_git_hook_variables_do_not_move_the_commit(tmp_path, monkeypatch, repo, ctx):
    feature = tmp_path / "feature"
    git(repo, "worktree", "add", "-q", "-b", "feat", str(feature))
    head = sha(repo)
    private = Path(git(feature, "rev-parse", "--absolute-git-dir"))
    monkeypatch.setenv("GIT_DIR", str(private))
    monkeypatch.setenv("GIT_INDEX_FILE", str(private / "index"))
    made = pw.commit(ctx, edit, "progress: tick")
    top = progress_sources._git(repo, "rev-parse", "--show-toplevel")[1].strip()
    monkeypatch.delenv("GIT_DIR")
    monkeypatch.delenv("GIT_INDEX_FILE")
    assert Path(top) == repo.resolve()
    assert sha(repo, "main") == made and sha(repo, "feat") == head
    assert git(feature, "status", "--porcelain") == "" and git(repo, "status", "--porcelain") == ""


# ---------------------------------------------------------------- only files of the tree

@pytest.mark.parametrize("key", ["done_page", "overview", "plan_dir"])
@pytest.mark.parametrize("value", ["ABS", "../victim"])
def test_a_setting_outside_the_tree_is_refused(tmp_path, repo, capsys, key, value):
    victim, head = tmp_path / "victim", sha(repo)
    victim.write_text("precious\n")
    value = str(victim) if value == "ABS" else value
    write(repo, ".supespec/orchkit.toml", f'[progress]\n{key} = "{value}"\n')
    code, out, err = run(capsys, "add", "--small", "x :: y")
    assert code != 0 and f"[progress] {key}" in err, out + err
    assert victim.read_text() == "precious\n" and sha(repo) == head


def linked(repo, rel, victim):
    victim.write_text("precious\n")
    (repo / rel).parent.mkdir(parents=True, exist_ok=True)
    (repo / rel).symlink_to(victim)
    git(repo, "add", rel)
    git(repo, "commit", "-q", "-m", "link")


def test_a_linked_overview_is_not_written_through(tmp_path, repo, capsys):
    linked(repo, "roadmap.md", tmp_path / "victim")
    head = sha(repo)
    code, out, _ = run(capsys, "add", "--small", "x :: y")
    assert code == 1 and "not a plain file of the tree, so not written: roadmap.md" in out, out
    assert (tmp_path / "victim").read_text() == "precious\n" and sha(repo) == head


def test_a_linked_done_page_is_not_written_through(tmp_path, repo, capsys):
    linked(repo, "docs/progress-done.md", tmp_path / "victim")
    head = sha(repo)
    code, out, _ = run(capsys, "land", "R7", "--dropped", "no", "--owner", "me")
    assert code == 1
    code, out, _ = run(capsys, "land", "R7", "--merge", head, "--proof", "ok",
                       "--done", f"R7.1={head}; t exit=0", "--done", f"R7.2={head}; t exit=0")
    assert code == 1 and "not a plain file" in out, out
    assert (tmp_path / "victim").read_text() == "precious\n" and sha(repo) == head


# ---------------------------------------------------------------- push

def with_origin(tmp_path, repo):
    origin = tmp_path / "origin.git"
    git(tmp_path, "clone", "-q", "--bare", str(repo), str(origin))
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "fetch", "-q", "origin")
    return origin


def own_commit(repo, message):
    write(repo, "wip.txt", f"{message}\n")
    git(repo, "add", "wip.txt")
    git(repo, "commit", "-q", "-m", message)


@pytest.mark.parametrize("message", ["WIP private", "progress: an earlier run"])
def test_push_refuses_to_publish_commits_it_did_not_make(tmp_path, repo, ctx, message):
    origin = with_origin(tmp_path, repo)
    published = sha(origin, "main")
    own_commit(repo, message)
    head = sha(repo)
    with pytest.raises(pw.Refused, match="would also publish") as err:
        pw.commit(ctx, edit, "progress: tick", push=True)
    assert message in err.value.message
    assert sha(origin, "main") == published and sha(repo) == head
    settled(repo, ctx)


def test_push_refuses_a_branch_origin_does_not_have(tmp_path, repo, ctx):
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", str(origin))
    git(repo, "remote", "add", "origin", str(origin))
    head = sha(repo)
    with pytest.raises(pw.Refused, match="would also publish"):
        pw.commit(ctx, edit, "progress: tick", push=True)
    assert git(origin, "for-each-ref") == "" and sha(repo) == head


def test_the_diverged_refusal_says_how_to_recover(tmp_path, repo, ctx):
    origin = with_origin(tmp_path, repo)
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(origin), str(other))
    write(other, "theirs.txt", "t\n")
    git(other, "add", "theirs.txt")
    git(other, "commit", "-q", "-m", "theirs")
    git(other, "push", "-q", "origin", "main")
    own_commit(repo, "ours")
    with pytest.raises(pw.Refused) as err:
        pw.commit(ctx, edit, "progress: tick")
    assert "git pull --rebase origin main" in err.value.message and "git push origin main" in err.value.message
    assert str(repo) in err.value.message
    git(repo, "pull", "-q", "--rebase", "origin", "main")
    git(repo, "push", "-q", "origin", "main")
    assert pw.commit(ctx, edit, "progress: tick") == sha(repo, "main")


# ---------------------------------------------------------------- the branch

def test_a_checkout_that_switches_while_the_change_is_prepared_gets_no_commit(repo, ctx):
    head = sha(repo)

    def switching(root):
        files = edit(root)
        git(repo, "switch", "-q", "-c", "other")
        return files

    with pytest.raises(pw.Refused, match="switched"):
        pw.commit(ctx, switching, "progress: tick")
    assert sha(repo, "main") == head and sha(repo, "other") == head
    assert git(repo, "status", "--porcelain") == ""


def test_a_commit_that_missed_the_branch_is_not_reported_as_success(monkeypatch, repo, ctx):
    head, real = sha(repo), pw._commit_here

    def late(cwd, rels, message):
        git(repo, "switch", "-q", "-c", "other")
        real(cwd, rels, message)

    monkeypatch.setattr(pw, "_commit_here", late)
    with pytest.raises(pw.Refused, match="did not reach main") as err:
        pw.commit(ctx, edit, "progress: tick")
    assert sha(repo, "other")[:12] in err.value.message and sha(repo, "main") == head


@pytest.mark.parametrize("branch", ["main", "feat"])
def test_a_tag_named_like_the_branch_changes_nothing(tmp_path, repo, ctx, branch):
    origin = with_origin(tmp_path, repo)
    git(repo, "tag", "main")
    write(repo, "progress.md", "newer\n")
    git(repo, "commit", "-q", "-am", "newer")
    git(repo, "push", "-q", "origin", "refs/heads/main")
    if branch != "main":
        git(repo, "switch", "-q", "-c", branch)
    assert progress_claims._branch(repo) == branch
    made = pw.commit(ctx, edit, "progress: tick", push=True)
    assert git(repo, "show", "refs/heads/main:progress.md") == "newer\nx"
    assert sha(origin, "refs/heads/main") == made == sha(repo, "refs/heads/main")


# ---------------------------------------------------------------- leftovers and state

@pytest.mark.parametrize("state", ["locked", "folder", "damaged", "locked-gone"])
def test_a_leftover_temporary_worktree_does_not_block(repo, ctx, state):
    make_state_dir(ctx)
    temp = ctx["state_dir"] / "index-wt"
    if state == "folder":
        (temp / "x").mkdir(parents=True)
    else:
        git(repo, "worktree", "add", "-q", "--detach", str(temp), "main")
        if state.startswith("locked"):
            git(repo, "worktree", "lock", str(temp))
        if state == "damaged":
            (temp / ".git").unlink()
        if state == "locked-gone":
            subprocess.run(["rm", "-r", str(temp)], check=True)
    assert pw.commit(ctx, edit, "progress: tick") == sha(repo, "main")
    settled(repo, ctx)


def test_the_first_state_folder_ignores_itself(repo, ctx):
    assert not ctx["state_dir"].exists()
    pw.commit(ctx, edit, "progress: tick")
    assert (ctx["state_dir"] / ".gitignore").read_text() == "*\n"
    assert git(repo, "status", "--porcelain", "--untracked-files=all") == ""


@pytest.mark.parametrize("pid", [None, "PID"])
def test_a_claim_without_claude_pid_warns(repo, monkeypatch, capsys, pid):
    if pid:
        monkeypatch.setenv("CLAUDE_PID", str(os.getpid()))
    code, _out, err = run(capsys, "doing", "R7")
    assert code == 0
    assert ("CLAUDE_PID is not set" in err) == (pid is None)


# ---------------------------------------------------------------- hooks stay off where git is only reading

def markers(repo, tmp_path, *names):
    for name in names:
        hook(repo, name, f"echo {name} >> '{tmp_path / 'ran'}'\ncat >/dev/null 2>&1\nexit 0")


def test_reading_verbs_run_no_git_hook(tmp_path, repo, capsys):
    git(repo, "switch", "-q", "-c", "feat")
    markers(repo, tmp_path, "post-index-change", "post-checkout", "reference-transaction", "post-merge")
    for rel in ("progress.md", R7):
        os.utime(repo / rel, (0, 0))  # stat-dirty: a plain `git diff` rewrites the index, which runs a hook
    for verb in (("check",), ("next", "--plan"), ("show", "R7")):
        run(capsys, *verb)
    assert not (tmp_path / "ran").exists(), (tmp_path / "ran").read_text()


@pytest.mark.parametrize("branch", ["main", "feat"])
def test_a_commit_and_its_rollback_run_no_post_checkout_hook(tmp_path, repo, ctx, branch):
    if branch != "main":
        git(repo, "switch", "-q", "-c", branch)
    markers(repo, tmp_path, "post-checkout")
    pw.commit(ctx, edit, "progress: tick")
    hook(repo, "pre-commit", "exit 1")
    with pytest.raises(pw.Refused):
        pw.commit(ctx, edit, "progress: tick")
    assert not (tmp_path / "ran").exists()
    assert git(repo, "status", "--porcelain") == ""


def test_every_kind_of_branch_edit_is_still_seen(repo):
    base = sha(repo)
    git(repo, "switch", "-q", "-c", "feat")
    for rel in ("committed.md", "staged.md"):
        write(repo, rel, "x\n")
    git(repo, "add", "committed.md")
    git(repo, "commit", "-q", "-m", "one")
    git(repo, "add", "staged.md")
    write(repo, "progress.md", "changed in the tree\n")
    (repo / R7).unlink()
    write(repo, "untracked.md", "x\n")
    assert progress_index_check._changed(repo, base) == {"committed.md", "staged.md", "progress.md", R7, "untracked.md"}
