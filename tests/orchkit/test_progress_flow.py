"""The split layout end to end: one repo with a bare origin, two plans built on their own branches, both landed."""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from orchkit import cli, parallel

from test_progress_read import git, run

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dep_guards import cache_root  # noqa: E402

# The newest installed Superpowers copy of the skill; looked up at import, before the test moves HOME.
SKILL_DIR = max(cache_root().glob("*/superpowers/*/skills/subagent-driven-development"),
                key=lambda p: [int(n) for n in re.findall(r"\d+", p.parents[1].name)], default=None)

PLAN_IDS = ("R1", "R2")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    for key, value in (("GIT_AUTHOR_NAME", "T"), ("GIT_AUTHOR_EMAIL", "t@example.com"),
                       ("GIT_COMMITTER_NAME", "T"), ("GIT_COMMITTER_EMAIL", "t@example.com")):
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("CLAUDE_PID", raising=False)
    git(tmp_path, "init", "-q", "--bare", "-b", "main", "origin.git")
    path = tmp_path / "proj"
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    git(path, "remote", "add", "origin", str(tmp_path / "origin.git"))
    monkeypatch.chdir(path)
    assert cli.main(["progress", "init"]) == 0
    git(path, "add", "progress.md")
    git(path, "commit", "-q", "-m", "page")
    git(path, "push", "-q", "origin", "main")
    return path


def ok(capsys, *args):
    code, out, err = run(capsys, *args)
    assert code == 0, f"progress {args}: {code} {out}{err}"
    return out


def worktree(repo, name):
    path = repo.parent / name
    git(repo, "worktree", "add", "-q", "-b", name, str(path), "main")
    return path


def add_plan(tree, title, capsys):
    """A three-task plan as writing-plans leaves it, given its row by `add --plan`; returns its path in `tree`."""
    path = tree / "docs/superpowers/plans" / f"{title.lower()}.md"
    tasks = [f"### Task {n}: {title} step {n}\n\n**Files:**\n- Modify: `src/{title.lower()}{n}.py`\n\nsteps\n"
             for n in (1, 2, 3)]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join([f"# {title} Implementation Plan", "", *tasks]))
    ok(capsys, "add", "--plan", str(path), "--requirement", f"{title} works.", "--push")
    return path


def all_core(repo, ident, capsys, count=3):
    """The scope check of a plan of `count` tasks, in which the reader keeps every one."""
    answer = repo.parent / "answer.txt"
    answer.write_text("".join(f"{ident}.{n} core U1\n" for n in range(1, count + 1)))
    ok(capsys, "scope", ident, "--record", str(answer))


def test_two_plans_are_added_built_on_branches_merged_and_landed(repo, monkeypatch, capsys):
    def session(name, cwd):
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", name)
        monkeypatch.chdir(cwd)

    # add two plans from a branch
    scout = worktree(repo, "scout")
    session("scout", scout)
    added = [add_plan(scout, title, capsys) for title in ("Alpha", "Beta")]
    plans = {ident: repo / path.relative_to(scout) for ident, path in zip(PLAN_IDS, added)}
    for plan in plans.values():
        three_tasks(plan, repo.parent, capsys)

    # each branch claims, ticks and commits its own plan
    trees = {ident: worktree(repo, f"build-{ident}") for ident in PLAN_IDS}
    for ident, tree in trees.items():
        session(f"s-{ident}", tree)
        assert run(capsys, "doing", ident)[0] == 1  # not before a fresh reader has seen the task titles
        all_core(repo, ident, capsys)
        ok(capsys, "doing", ident)
    for ident, tree in trees.items():
        session(f"s-{ident}", tree)
        (tree / f"{ident}.txt").write_text("code\n")
        git(tree, "add", f"{ident}.txt")
        git(tree, "commit", "-q", "-m", "code")
        for n in (1, 2, 3):
            ok(capsys, "done", f"{ident}.{n}", "--proof", f"{git(tree, 'rev-parse', 'HEAD')}; t exit=0")
        rel = plans[ident].relative_to(repo).as_posix()
        assert git(tree, "status", "--porcelain", "--untracked-files=no").split() == ["M", rel]
        git(tree, "commit", "-q", "-m", "tick", "--", rel)
        ok(capsys, "check")

    # both merge with no conflict (`git` asserts exit 0), then each is landed
    session("main", repo)
    merges = {}
    for ident in PLAN_IDS:
        git(repo, "merge", "-q", "--no-ff", "-m", f"merge {ident}", f"build-{ident}")
        merges[ident] = git(repo, "rev-parse", "HEAD")
    git(repo, "push", "-q", "origin", "main")  # `land --push` publishes its own commit and nothing else
    for ident, merge in merges.items():
        session(f"s-{ident}", repo)
        ok(capsys, "land", ident, "--merge", merge, "--proof", "live: ok", "--push")

    ok(capsys, "check")
    assert git(repo, "rev-parse", "origin/main") == git(repo, "rev-parse", "main")
    assert ok(capsys, "claims", "--json") == "[]\n"
    for name in ("scout", "s-R1", "s-R2"):
        assert run(capsys, "used", "--session", name)[0] == 0, name
    assert run(capsys, "used", "--session", "nobody")[0] == 1
    finished = (repo / "docs/progress-done.md").read_text()
    assert all(f"| {ident} |" in finished and merges[ident] in finished for ident in PLAN_IDS)


def three_tasks(plan, scratch, capsys):
    """`parallel` and `classify` each find exactly three tasks in an added plan."""
    assert [t["id"] for t in parallel.parse_plan(plan.read_text())] == ["1", "2", "3"]
    for n in (1, 2, 3, 4):
        capsys.readouterr()
        cli.main(["classify", "--plan", str(plan), "--task", str(n)])
        out = capsys.readouterr()
        assert (f"no heading for task {n}" in out.err) == (n == 4), out
        if n < 4:
            assert "unreadable" not in out.out + out.err and "class=" in out.out, out


def test_the_readme_examples_have_the_keys_the_contract_commands_print(repo, monkeypatch, capsys):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "me")
    ok(capsys, "add", "--title", "Alpha", "--requirement", "It works.", "--task", "a :: b")
    all_core(repo, "R1", capsys, count=1)
    ok(capsys, "doing", "R1")
    readme = (Path(__file__).resolve().parents[2] / "plugins/supespec/orchkit/README.md").read_text()
    examples = [json.loads(line) for line in readme.splitlines() if line.startswith("[{")]
    printed = [json.loads(ok(capsys, "next", "--plan", "--json")), json.loads(ok(capsys, "claims", "--json"))]
    assert [[(k, type(v)) for k, v in found[0].items()] for found in examples] == \
        [[(k, type(v)) for k, v in found[0].items()] for found in printed]


@pytest.mark.skipif(SKILL_DIR is None, reason="the Superpowers plugin is not installed")
def test_task_brief_finds_three_tasks_in_an_added_plan(repo, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "me")
    plan = add_plan(repo, "Alpha", capsys)
    for n in (1, 2, 3, 4):
        out = tmp_path / f"brief-{n}.md"
        done = subprocess.run(["bash", str(SKILL_DIR / "scripts" / "task-brief"), str(plan), str(n), str(out)],
                              capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
        assert done.returncode == (3 if n == 4 else 0), done.stderr
        if n < 4:
            text = out.read_text()
            assert text.startswith(f"### Task {n}: Alpha step {n}") and text.count("### Task ") == 1
