"""The landing steps of the plan job (`templates/plan-job.md`): their order, and two branches that run them in turn.

The commands are taken from the prompt itself, so a step the prompt leaves out or gets wrong fails here.
"""
import re
import shlex
import subprocess

import pytest

from orchkit import cli, progress_write, roots

from test_progress_read import PLANS, basic, git, plan

DONE = "docs/progress-done.md"
ORDER = ("merge-lock acquire", "git merge {BASE}", "full suite", "merge-lock renew", "orchkit progress check",
         "Merge {BRANCH}", "orchkit post-merge", "orchkit progress land", "merge-lock release")


def land_section() -> str:
    text = (roots.package_root() / "templates" / "plan-job.md").read_text(encoding="utf-8")
    return text.partition("\n## Land\n")[2].partition("\n## ")[0]


def command(start: str, **slots) -> list[str]:
    """The arguments of the one `orchkit <start> ...` command the prompt gives, its `<...>` slots filled."""
    [found] = [c for c in re.findall(r"`(orchkit [^`]+)`", land_section()) if c.startswith(f"orchkit {start}")]
    for name, value in slots.items():
        found = found.replace(f"<{name.replace('_', ' ')}>", value)
    assert "<" not in found, found
    return shlex.split(found)[1:]


def orch(capsys, argv) -> tuple[int, str]:
    capsys.readouterr()
    code = cli.main(argv)
    out, err = capsys.readouterr()
    return code, out + err


def acquire(capsys, wait="0") -> tuple[int, str]:
    argv = command("merge-lock acquire")
    argv[argv.index("--wait-s") + 1] = wait  # no real wait in a test
    return orch(capsys, argv)


def held_token(capsys) -> str:
    code, out = acquire(capsys)
    assert code == 0, out
    return re.search(r"^owner=(\S+)$", out, re.M)[1]


@pytest.fixture
def landing(tmp_path, monkeypatch):
    """Two plans, each built in its own worktree and branch, its task ticked there; `origin` has `main`."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    for key, value in (("GIT_AUTHOR_NAME", "T"), ("GIT_AUTHOR_EMAIL", "t@example.com"),
                       ("GIT_COMMITTER_NAME", "T"), ("GIT_COMMITTER_EMAIL", "t@example.com")):
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("CLAUDE_PID", raising=False)
    files = {f"{PLANS}/{i}.md": plan(i, ("-", "open")) for i in ("R1", "R2")}
    repo = basic(tmp_path, monkeypatch, [("R1", "-", "open"), ("R2", "-", "open")], files)
    origin = tmp_path / "origin.git"
    git(tmp_path, "clone", "-q", "--bare", str(repo), str(origin))
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "fetch", "-q", "origin")
    trees = {}
    for ident in ("R1", "R2"):
        tree = trees[ident] = tmp_path / f"tree-{ident}"
        git(repo, "worktree", "add", "-q", str(tree), "-b", f"plan/{ident}-x", "origin/main")
        (tree / f"{ident}.txt").write_text("built\n")
        git(tree, "add", f"{ident}.txt")
        git(tree, "commit", "-q", "-m", f"{ident} built")
        rel = f"{PLANS}/{ident}.md"
        proof = f"{git(tree, 'rev-parse', '--short=10', 'HEAD')}; t exit=0"
        (tree / rel).write_text(files[rel].replace("| - | open | |", f"| - | done 2026-12-01 | {proof} |"),
                                encoding="utf-8", newline="\n")
        git(tree, "commit", "-q", "-m", f"{ident} ticked", "--", rel)
    return repo, origin, trees


def merged(tree) -> str:
    """The prompt's update and merge steps: take the integration branch, then put the plan branch on it."""
    git(tree, "fetch", "-q", "origin")
    git(tree, "merge", "-q", "--no-edit", "origin/main")
    git(tree, "push", "-q", "origin", "HEAD:main")
    return git(tree, "rev-parse", "--short=10", "HEAD")


def close(capsys, ident, sha, token) -> tuple[int, str]:
    return orch(capsys, command("progress land <plan ID>", plan_ID=ident, sha=sha, live_check="curl: 200", token=token))


def test_the_prompt_lands_in_order_and_frees_the_lock_when_a_step_fails():
    text = land_section()
    found = [text.find(mark) for mark in ORDER]
    assert -1 not in found and found == sorted(found), dict(zip(ORDER, found))
    failed = text[found[-1]:]
    assert "A step that fails" in failed and "release the lock" in failed and "handoff" in failed
    assert "STALE" in text and "BUSY" in text


def batch_text() -> str:
    return (roots.package_root() / "templates" / "land-batch.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("name", ["plan-job.md", "land-batch.md"])
def test_the_prompt_resumes_only_after_pending_and_needs_the_completion_line(name):
    text = (roots.package_root() / "templates" / name).read_text(encoding="utf-8")
    assert "Add `--resume` only after a `PENDING` line" in text
    assert "`post-merge complete: {BRANCH}`" in text
    fetch, forward = (text.find(f"git -C <main checkout> {c}") for c in ("fetch origin", "merge --ff-only {BASE}"))
    assert -1 < fetch < forward and "push that checkout" in text


def test_an_unticked_task_fails_the_check_on_the_landing_branch(landing, monkeypatch, capsys, tmp_path):
    repo, _origin, trees = landing
    (trees["R2"] / "R2.txt").write_text("more\n")
    git(trees["R2"], "commit", "-q", "-m", "R2.1 more", "--", "R2.txt")
    rel = f"{PLANS}/R2.md"
    (trees["R2"] / rel).write_text(plan("R2", ("-", "open")), encoding="utf-8", newline="\n")
    git(trees["R2"], "commit", "-q", "-m", "tick undone", "--", rel)

    tree = tmp_path / "tree-land"
    git(repo, "worktree", "add", "-q", str(tree), "-b", "p-land", "origin/main")
    monkeypatch.chdir(tree)
    for ident in ("R1", "R2"):
        code, out = orch(capsys, ["progress", "doing", ident])
        assert code == 0, out
    [step] = [ln for ln in batch_text().splitlines() if "orchkit progress check" in ln]
    assert "in the branch's worktree" not in step
    assert step.find("`git merge --no-edit <sha>`") < step.rfind("`orchkit progress check`")
    [undo] = re.findall(r"`(git reset [^`]+)`", step)

    git(tree, "merge", "-q", "--no-edit", git(trees["R1"], "rev-parse", "HEAD"))
    code, out = orch(capsys, ["progress", "check"])
    assert code == 0, out
    before = git(tree, "rev-parse", "HEAD")
    git(tree, "merge", "-q", "--no-edit", git(trees["R2"], "rev-parse", "HEAD"))
    code, out = orch(capsys, ["progress", "check"])
    assert code != 0 and "task-not-ticked" in out and "R2.1" in out, out
    assert "--reason" in out and "--tried" in out, out  # `progress wait` exits 64 without them

    (tree / "note.txt").write_text("kept\n")
    git(tree, *undo.replace("<that sha>", before).split()[1:])
    assert git(tree, "rev-parse", "HEAD") == before and (tree / "note.txt").read_text() == "kept\n"


def test_the_prompt_runs_the_projects_own_steps_as_its_live_check():
    argv = command("post-merge")
    assert "--apply" in argv and "{BRANCH}" in argv
    text = land_section()
    assert "--resume" in text and "PENDING" in text and "`FAIL`" in text and "--proof" in text


def test_two_branches_land_in_turn_under_one_lock(landing, monkeypatch, capsys):
    repo, origin, trees = landing
    monkeypatch.setattr(progress_write, "WAIT_S", 0)  # a held lock refuses at once
    monkeypatch.chdir(trees["R1"])
    first = held_token(capsys)

    monkeypatch.chdir(trees["R2"])
    code, out = acquire(capsys)
    assert code == 1 and "BUSY" in out and first in out
    main = git(origin, "rev-parse", "main")
    code, out = close(capsys, "R2", main[:10], "someone-else")
    assert code == 1 and "BUSY" in out and git(origin, "rev-parse", "main") == main

    monkeypatch.chdir(trees["R1"])
    assert orch(capsys, command("merge-lock renew", token=first))[0] == 0
    one = merged(trees["R1"])
    code, out = close(capsys, "R1", one, first)
    assert code == 0, out
    assert orch(capsys, command("merge-lock release", token=first))[0] == 0

    monkeypatch.chdir(trees["R2"])
    second = held_token(capsys)
    two = merged(trees["R2"])
    code, out = close(capsys, "R2", two, second)
    assert code == 0, out
    assert orch(capsys, command("merge-lock release", token=second))[0] == 0

    done = git(origin, "show", f"main:{DONE}")
    for ident, sha in (("R1", one), ("R2", two)):
        assert re.search(rf"^\| {ident} \|.*\| {sha} \| curl: 200 \|$", done, re.M), done
    assert not list((repo / ".scratch" / "orchkit").glob("merge.lock"))


def test_a_dead_holder_is_reported_stale_and_not_taken_over(landing, monkeypatch, capsys):
    repo, origin, trees = landing
    monkeypatch.chdir(trees["R1"])
    holder = subprocess.Popen(["sleep", "60"])
    assert orch(capsys, ["merge-lock", "acquire", "--pid", str(holder.pid)])[0] == 0
    holder.kill()
    holder.wait()
    lock = repo / ".scratch" / "orchkit" / "merge.lock"
    held, main = lock.read_text(), git(origin, "rev-parse", "main")
    code, out = acquire(capsys)
    assert code == 1 and "STALE" in out
    code, out = close(capsys, "R1", main[:10], "someone-else")
    assert code == 1 and "STALE" in out
    assert lock.read_text() == held and git(origin, "rev-parse", "main") == main
