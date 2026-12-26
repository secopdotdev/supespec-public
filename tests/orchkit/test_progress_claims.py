"""`orchkit progress doing`, `claims` and `used`: one session per plan, and the command's own record."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from test_progress_read import PLANS, basic, git, plan, run

ORCHKIT = Path(__file__).resolve().parents[2] / "plugins" / "supespec" / "bin" / "orchkit"


@pytest.fixture
def procs():
    """Stand-ins for other sessions: live processes, killed at the end."""
    made = []

    def start():
        made.append(subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]))
        return made[-1]

    yield start
    for p in made:
        p.kill()
        p.wait()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    files = {f"{PLANS}/{i}.md": plan(i, ("-", "open"), ("-", "open")) for i in ("R7", "R8", "S")}
    return basic(tmp_path, monkeypatch, [("R7", "-", "open"), ("R8", "-", "open"), ("S", "-", "open"),
                                          ("R9", "-", "waiting you")], files)


def be(monkeypatch, session, pid):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", session)
    monkeypatch.setenv("CLAUDE_PID", str(pid))


def ids(capsys, *args):
    return [r["id"] for r in json.loads(run(capsys, *args)[1])]


def test_doing_claims_and_prints_the_plan(repo, procs, monkeypatch, capsys):
    be(monkeypatch, "a", procs().pid)
    code, out, _ = run(capsys, "doing", "R7")
    assert code == 0
    assert "doing main" in out and '"R7 works."' in out and "| R7.2 |" in out
    assert "doing" not in (repo / PLANS / "R7.md").read_text() + (repo / "progress.md").read_text()


def test_two_processes_at_once_one_wins(repo, procs):
    started = []
    for session in ("a", "b"):
        env = {**os.environ, "CLAUDE_CODE_SESSION_ID": session, "CLAUDE_PID": str(procs().pid)}
        started.append(subprocess.Popen([str(ORCHKIT), "progress", "doing", "R7"], cwd=str(repo),
                                        env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True))
    got = [(p.communicate(timeout=60)[0], p.returncode) for p in started]
    assert sorted(code for _, code in got) == [0, 1]
    assert next(out for out, code in got if code == 1).startswith("BUSY R7 claimed by main (pid ")


def test_dead_claim_is_taken_over_and_same_session_reclaims(repo, procs, monkeypatch, capsys):
    holder = procs()
    be(monkeypatch, "a", holder.pid)
    assert run(capsys, "doing", "R7")[0] == 0
    assert run(capsys, "doing", "R7")[0] == 0
    be(monkeypatch, "b", procs().pid)
    code, out, _ = run(capsys, "doing", "R7")
    assert code == 1 and out == f"BUSY R7 claimed by main (pid {holder.pid})\n"
    holder.kill()
    holder.wait()
    assert run(capsys, "doing", "R7")[0] == 0


def test_next_skips_a_live_claim_until_its_process_ends(repo, procs, monkeypatch, capsys):
    holder = procs()
    be(monkeypatch, "a", holder.pid)
    run(capsys, "doing", "R7")
    run(capsys, "doing", "S.1")
    assert ids(capsys, "next", "--plan", "--json") == ["R7", "R8", "S"]  # its own claim
    assert json.loads(run(capsys, "next", "--plan", "--json")[1])[0]["state"] == "doing main"
    be(monkeypatch, "b", procs().pid)
    assert ids(capsys, "next", "--plan", "--json") == ["R8", "S"]
    assert run(capsys, "next", "R7")[0] == 1
    assert run(capsys, "next", "S")[1].startswith("S.2 ")
    assert "doing main" in run(capsys, "show", "R7.1")[1]
    holder.kill()
    holder.wait()
    assert ids(capsys, "next", "--plan", "--json") == ["R7", "R8", "S"]
    assert not list((repo / ".scratch" / "orchkit" / "claims").glob("*.json"))  # the dead one was removed


def test_release_only_by_the_holder(repo, procs, monkeypatch, capsys):
    be(monkeypatch, "a", procs().pid)
    run(capsys, "doing", "R7")
    a = os.environ["CLAUDE_PID"]
    be(monkeypatch, "b", procs().pid)
    assert run(capsys, "doing", "--release", "R7")[0] == 1
    be(monkeypatch, "a", a)
    assert run(capsys, "doing", "--release", "R7")[0] == 0
    assert json.loads(run(capsys, "claims", "--json")[1]) == []


def handoff(folder, name, item, status="open"):
    path = folder / "docs" / "handoffs" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\ndate: 2026-12-23\nitem: {item}\nstatus: {status}\n---\nsecret body\n", encoding="utf-8")
    return path


def takeover(branch, worktree):
    return f"taken over from {branch} at {worktree}: check that worktree for uncommitted work and ticks\n"


def test_a_takeover_names_the_dead_claim_and_the_open_handoffs(repo, tmp_path, procs, monkeypatch, capsys):
    git(repo, "worktree", "add", "-b", "lane", str(tmp_path / "lane"))
    lane = tmp_path / "lane"
    holder = procs()
    be(monkeypatch, "a", holder.pid)
    monkeypatch.chdir(lane)
    assert run(capsys, "doing", "R7")[0] == 0
    page = lane / PLANS / "R7.md"
    page.write_text(page.read_text().replace("| open |", "| done |", 1), encoding="utf-8")  # a tick, not committed
    theirs = handoff(lane, "a.md", "R7")
    task = handoff(lane, "b.md", "R7.2")
    mine = handoff(repo, "c.md", "R7")
    handoff(lane, "closed.md", "R7", "closed")
    handoff(lane, "other.md", "R71")
    holder.kill()
    holder.wait()
    assert json.loads(run(capsys, "claims", "--json")[1]) == []  # an earlier reader removes the dead claim
    monkeypatch.chdir(repo)
    be(monkeypatch, "b", procs().pid)
    code, out, _ = run(capsys, "doing", "R7")
    assert code == 0 and "secret body" not in out
    assert out.endswith(takeover("lane", lane) + "".join(f"handoff: {p}\n" for p in (theirs, task, mine)))
    out = run(capsys, "doing", "R7")[1]  # said once
    assert "taken over" not in out and "handoff:" not in out


def test_a_refused_takeover_keeps_the_dead_claim(repo, origin, procs, monkeypatch, capsys):
    holder = procs()
    be(monkeypatch, "a", holder.pid)
    assert run(capsys, "doing", "R7")[0] == 0
    holder.kill()
    holder.wait()
    push(origin, "feat/r7-restore")
    be(monkeypatch, "b", procs().pid)
    assert run(capsys, "doing", "R7")[0] == 1
    git(origin, "push", "origin", "--delete", "feat/r7-restore")
    assert takeover("main", repo) in run(capsys, "doing", "R7")[1]


def test_a_clean_release_leaves_nothing_to_take_over(repo, procs, monkeypatch, capsys):
    holder = procs()
    be(monkeypatch, "a", holder.pid)
    run(capsys, "doing", "R7")
    handoff(repo, "a.md", "R7")
    assert run(capsys, "doing", "--release", "R7")[0] == 0
    holder.kill()
    holder.wait()
    be(monkeypatch, "b", procs().pid)
    code, out, _ = run(capsys, "doing", "R7")
    assert code == 0 and "taken over" not in out and "handoff:" not in out


def test_refusals(repo, procs, monkeypatch, capsys):
    be(monkeypatch, "a", procs().pid)
    code, out, _ = run(capsys, "doing", "R9")
    assert code == 1 and "no plan file" in out  # a waiting row may be claimed; R9 has no file
    for bad in ("S", "R7.1", "R99", "../x", "S.9"):
        assert run(capsys, "doing", bad)[0] == 1, bad
    for args in (("doing",), ("claims", "--x"), ("used",), ("used", "--session", "a", "--since", "x")):
        assert run(capsys, *args)[0] == 64, args
    assert json.loads(run(capsys, "claims", "--json")[1]) == []


def test_claims_lists_branch_and_worktree(repo, procs, monkeypatch, capsys):
    holder = procs()
    be(monkeypatch, "a", holder.pid)
    run(capsys, "doing", "R7")
    got = json.loads(run(capsys, "claims", "--json")[1])
    assert len(got) == 1
    assert (got[0]["plan"], got[0]["branch"], got[0]["worktree"], got[0]["pid"], got[0]["session"]) == (
        "R7", "main", str(repo), holder.pid, "a")
    assert "main" in run(capsys, "claims")[1]


@pytest.fixture
def origin(repo, tmp_path, procs, monkeypatch):
    """A bare `origin` of the repo, and a second clone that pushes branches to it."""
    git(tmp_path, "init", "--bare", "-b", "main", "origin.git")
    git(repo, "remote", "add", "origin", str(tmp_path / "origin.git"))
    git(repo, "push", "origin", "main")
    git(tmp_path, "clone", "origin.git", "other")
    be(monkeypatch, "a", procs().pid)
    return tmp_path / "other"


def push(other, branch):
    """A branch with one commit of its own."""
    git(other, "checkout", "-b", branch, "origin/main")
    git(other, "commit", "--allow-empty", "-m", "work")
    git(other, "push", "origin", branch)


def refusal(ident, branch):
    return f"BUSY {ident} claimed by origin/{branch} (pushed branch); delete it if its work is merged\n"


def test_a_pushed_branch_refuses_doing_and_next_skips_it_after_a_fetch(repo, origin, capsys):
    push(origin, "feat/r7-restore")
    code, out, _ = run(capsys, "doing", "R7")  # not fetched: cannot be shown merged
    assert (code, out) == (1, refusal("R7", "feat/r7-restore"))
    assert json.loads(run(capsys, "claims", "--json")[1]) == []
    assert ids(capsys, "next", "--plan", "--json") == ["R7", "R8", "S"]  # `next` reads fetched refs only
    git(repo, "fetch", "origin")
    assert ids(capsys, "next", "--plan", "--json") == ["R8", "S"]
    assert run(capsys, "next", "R7")[0] == 1
    assert run(capsys, "doing", "R8")[0] == 0


def test_this_worktrees_own_branch_does_not_claim(repo, origin, capsys):
    git(repo, "checkout", "-b", "feat/r7-restore")
    git(repo, "commit", "--allow-empty", "-m", "work")
    git(repo, "push", "origin", "feat/r7-restore")
    assert ids(capsys, "next", "--plan", "--json") == ["R7", "R8", "S"]
    assert run(capsys, "doing", "R7")[0] == 0


def test_a_claim_already_held_is_not_refused_by_a_pushed_branch(repo, origin, capsys):
    assert run(capsys, "doing", "R7")[0] == 0
    push(origin, "feat/r7-restore")
    git(repo, "fetch", "origin")
    assert run(capsys, "doing", "R7")[0] == 0
    assert ids(capsys, "next", "--plan", "--json") == ["R7", "R8", "S"]


@pytest.mark.parametrize("branch", ["feat/r71-x", "feat/r7.1-x", "feat/r7b-x", "feat/xr7-x"])
def test_only_the_whole_id_in_a_branch_name_claims(repo, origin, capsys, branch):
    push(origin, branch)
    git(repo, "fetch", "origin")
    assert ids(capsys, "next", "--plan", "--json") == ["R7", "R8", "S"]
    assert run(capsys, "doing", "R7")[0] == 0


def test_a_branch_named_s_claims_nothing(repo, origin, capsys):
    push(origin, "feat/s-small")
    git(repo, "fetch", "origin")
    assert ids(capsys, "next", "--plan", "--json") == ["R7", "R8", "S"]
    assert run(capsys, "doing", "S.1")[0] == 0


def test_a_merged_branch_is_ignored_and_one_at_the_tip_is_not(repo, origin, capsys):
    git(origin, "push", "origin", "origin/main:refs/heads/feat/R8-new")  # claimed, no commit yet
    git(repo, "fetch", "origin")
    assert ids(capsys, "next", "--plan", "--json") == ["R7", "S"]
    push(origin, "feat/r7-restore")
    git(origin, "commit", "--allow-empty", "-m", "later")
    git(origin, "push", "origin", "HEAD:main")  # merged, and main moved on
    git(repo, "fetch", "origin")  # local main stays behind: it is not the tip
    assert ids(capsys, "next", "--plan", "--json") == ["R7", "R8", "S"]  # R8's branch is behind the tip now too
    assert run(capsys, "doing", "R7")[0] == 0


def test_an_unreachable_origin_still_claims(repo, origin, tmp_path, capsys):
    push(origin, "feat/r7-restore")
    git(repo, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    code, _, err = run(capsys, "doing", "R7")
    assert code == 0 and "no answer from origin" in err
    assert [c["plan"] for c in json.loads(run(capsys, "claims", "--json")[1])] == ["R7"]


def test_used_records_successful_verbs_only(repo, monkeypatch, capsys):
    be(monkeypatch, "a", os.getpid())
    assert run(capsys, "used", "--session", "a")[0] == 1
    run(capsys, "show", "R99")
    assert run(capsys, "used", "--session", "a")[0] == 1
    run(capsys, "next", "--plan")
    assert run(capsys, "used", "--session", "a")[0] == 0
    assert run(capsys, "used", "--session", "b")[0] == 1
    assert run(capsys, "used", "--session", "a", "--since", "0")[0] == 0
    assert run(capsys, "used", "--session", "a", "--since", "99999999999")[0] == 1
    log = repo / ".scratch" / "orchkit" / "progress-log.jsonl"
    lines = [json.loads(ln) for ln in log.read_text().splitlines()]
    assert [(ln["session"], ln["verb"], ln["id"]) for ln in lines] == [("a", "next", "")]


@pytest.mark.parametrize("claimed_on", ["its-branch", "before-the-switch"])
def test_a_dead_claims_pushed_branch_does_not_block_a_takeover_from_the_main_checkout(
        repo, origin, tmp_path, procs, monkeypatch, capsys, claimed_on):
    lane = tmp_path / "lane"
    git(repo, "worktree", "add", "-b", "feat/r7-restore" if claimed_on == "its-branch" else "lane", str(lane))
    holder = procs()
    be(monkeypatch, "a", holder.pid)
    monkeypatch.chdir(lane)
    assert run(capsys, "doing", "R7")[0] == 0
    if claimed_on != "its-branch":
        git(lane, "checkout", "-q", "-b", "feat/r7-restore")
    git(lane, "commit", "--allow-empty", "-m", "work")
    git(lane, "push", "-q", "origin", "feat/r7-restore")
    holder.kill()
    holder.wait()
    monkeypatch.chdir(repo)
    git(repo, "fetch", "-q", "origin")
    second = procs()
    be(monkeypatch, "b", second.pid)
    assert ids(capsys, "next", "--plan", "--json") == ["R7", "R8", "S"]
    code, out, _ = run(capsys, "doing", "R7")
    assert code == 0 and "taken over from" in out, out
    second.kill()  # the successor dies too: the branch it inherited still blocks nobody
    second.wait()
    be(monkeypatch, "c", procs().pid)
    assert ids(capsys, "next", "--plan", "--json") == ["R7", "R8", "S"]
    assert run(capsys, "doing", "R7")[0] == 0


def test_another_pushed_branch_still_blocks_beside_a_dead_claim(repo, origin, tmp_path, procs, monkeypatch, capsys):
    lane = tmp_path / "lane"
    git(repo, "worktree", "add", "-b", "feat/r7-mine", str(lane))
    holder = procs()
    be(monkeypatch, "a", holder.pid)
    monkeypatch.chdir(lane)
    assert run(capsys, "doing", "R7")[0] == 0
    holder.kill()
    holder.wait()
    monkeypatch.chdir(repo)
    push(origin, "feat/r7-theirs")
    be(monkeypatch, "b", procs().pid)
    assert run(capsys, "doing", "R7")[:2] == (1, refusal("R7", "feat/r7-theirs"))


def test_a_branch_name_is_printed_without_control_characters_and_capped(repo, origin, capsys):
    push(origin, "feat/r7-\u009b31m\u202e" + "x" * 150)
    code, out, _ = run(capsys, "doing", "R7")
    name = out.split("origin/")[1].split(" (pushed")[0]
    assert code == 1 and name.isprintable() and name.startswith("feat/r7-?31m?x") and len(name) <= 100, out
