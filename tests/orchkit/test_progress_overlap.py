"""`orchkit progress overlap`: the JSON contract a hook calls before a session edits or commits."""
import json
import os
import subprocess
from pathlib import Path

import pytest

from test_progress_read import LEGACY, PLANS, git, make_repo, plan, run, write

ORCHKIT = Path(__file__).resolve().parents[2] / "plugins" / "supespec" / "bin" / "orchkit"
TOUCHES = {"R2": "src/a.py, lib/", "R3": "lib/deep/", "R4": "docs/*.md", "R5": "other/"}


def page(touches):
    lines = [f"| {i} | [Plan {i}]({PLANS}/{i}.md) | - | {t} | open | | |" for i, t in touches.items()]
    return "\n".join(["# Progress", "", "## Sequence to 100%", "", "| ID | Plan | Needs | Touches | State | Tasks | Proof |",
                      "|---|---|---|---|---|---|---|", *lines, ""])


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    files = {f"{PLANS}/{i}.md": plan(i, ("-", "open")) for i in TOUCHES}
    path = make_repo(tmp_path / "proj", {"progress.md": page(TOUCHES), "src/a.py": "a\n", **files})
    monkeypatch.chdir(path)
    return path


def claim(monkeypatch, capsys, session, ident):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", session)
    monkeypatch.setenv("CLAUDE_PID", str(os.getpid()))  # a process that is live for the whole test
    assert run(capsys, "doing", ident)[0] == 0


def call(repo, stdin):
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CODE_SESSION_ID", "CLAUDE_PID")}
    return subprocess.run([str(ORCHKIT), "progress", "overlap", "--json"], cwd=str(repo), env=env, input=stdin,
                          capture_output=True, text=True, timeout=60)


def ask(repo, *paths, session="phone", commit=False):
    done = call(repo, json.dumps({"session": session, "paths": [str(p) for p in paths], "commit": commit}))
    assert done.returncode == 0, done.stderr
    assert done.stdout.count("\n") == 1
    return json.loads(done.stdout)


def test_phone_session_is_refused_once(repo, tmp_path, monkeypatch, capsys):
    claim(monkeypatch, capsys, "desk", "R2")
    monkeypatch.chdir(tmp_path)  # the caller stands above the repo and sends absolute paths
    got = ask(repo, repo / "src/a.py", repo / "lib/deep/y.py", tmp_path / "outside.py")
    assert got["decision"] == "refuse"
    assert got["with"] == [{"plan": "R2", "branch": "main", "worktree": str(repo), "session": "desk",
                            "paths": ["src/a.py", "lib/deep/y.py"]}]
    for part in ("R2", "main", "desk", "src/a.py", "R4"):
        assert part in got["reason"]
    assert got["next"] == {"id": "R4", "title": "Plan R4", "path": f"{PLANS}/R4.md"}  # R3 meets lib/
    assert ask(repo, repo / "src/a.py") == {"decision": "ok"}
    assert ask(repo, repo / "src/a.py", session="other")["decision"] == "refuse"


def test_own_claim_and_disjoint_paths_are_ok(repo, monkeypatch, capsys):
    claim(monkeypatch, capsys, "desk", "R2")
    assert ask(repo, "src/a.py", session="desk") == {"decision": "ok"}
    assert ask(repo, "src/b.py", "library.py", "../outside.py") == {"decision": "ok"}


def test_glob_entry_and_a_second_plan_refuses_again(repo, monkeypatch, capsys):
    claim(monkeypatch, capsys, "desk", "R2")
    assert ask(repo, "src/a.py")["decision"] == "refuse"
    claim(monkeypatch, capsys, "laptop", "R4")
    got = ask(repo, "src/a.py", "docs/notes.md")
    assert [w["plan"] for w in got["with"]] == ["R4"]
    assert ask(repo, "src/a.py", "docs/notes.md") == {"decision": "ok"}


def test_commit_adds_the_changed_files(repo, monkeypatch, capsys):
    claim(monkeypatch, capsys, "desk", "R2")
    write(repo, "src/a.py", "changed\n")
    git(repo, "add", "src/a.py")
    assert ask(repo) == {"decision": "ok"}
    assert ask(repo, commit=True)["with"][0]["paths"] == ["src/a.py"]


def test_pushed_branch_claims_without_worktree_or_session(repo, tmp_path):
    git(tmp_path, "init", "--bare", "-b", "main", "origin.git")
    git(repo, "remote", "add", "origin", str(tmp_path / "origin.git"))
    git(repo, "push", "origin", "main")
    git(repo, "checkout", "-b", "feat/r2-cloud")
    git(repo, "commit", "--allow-empty", "-m", "work")
    git(repo, "push", "origin", "feat/r2-cloud")
    git(repo, "checkout", "main")
    got = ask(repo, "src/a.py")
    assert got["with"] == [{"plan": "R2", "branch": "origin/feat/r2-cloud", "worktree": "", "session": "",
                            "paths": ["src/a.py"]}]


def test_no_claims_no_page_and_a_legacy_page_are_ok(repo, monkeypatch, capsys):
    assert ask(repo, "src/a.py") == {"decision": "ok"}
    claim(monkeypatch, capsys, "desk", "R2")
    write(repo, "progress.md", LEGACY.read_text(encoding="utf-8"))
    git(repo, "commit", "-am", "legacy")
    assert ask(repo, "src/a.py") == {"decision": "ok"}
    git(repo, "rm", "-q", "progress.md")
    git(repo, "commit", "-m", "no page")
    assert ask(repo, "src/a.py") == {"decision": "ok"}


@pytest.mark.parametrize("stdin", ["not json", "[]", '{"paths": []}', '{"session": "s", "paths": "a"}',
                                   '{"session": "s", "paths": [1]}', '{"session": "s", "paths": [], "commit": "no"}'])
def test_bad_input_exits_64(repo, stdin):
    done = call(repo, stdin)
    assert done.returncode == 64 and done.stdout == ""


def test_a_folder_entry_without_the_slash_covers_its_files(repo, monkeypatch, capsys):
    write(repo, "progress.md", page({**TOUCHES, "R2": "src"}))
    git(repo, "commit", "-qam", "touches")
    claim(monkeypatch, capsys, "desk", "R2")
    assert ask(repo, "srcery.py") == {"decision": "ok"}
    assert ask(repo, "src/a.py")["decision"] == "refuse"


@pytest.mark.parametrize("entry", ["/src/", "`./src`", "src and docs"])
def test_a_touches_entry_written_another_way_still_covers_its_files(repo, monkeypatch, capsys, entry):
    write(repo, "progress.md", page({**TOUCHES, "R2": entry}))
    git(repo, "commit", "-qam", "touches")
    claim(monkeypatch, capsys, "desk", "R2")
    assert ask(repo, "src/a.py")["decision"] == "refuse"
