"""The foreman's proof with a fake claude: F1 to F4 and F6 to F10 of the foreman design."""
import json
import os
import re
import shlex
import signal
import subprocess
import uuid
from pathlib import Path

from test_foreman_end import edit, end, gone, land, told, triages
from test_foreman_tick import brief, env, git, opened, plan  # noqa: F401  (`env` is a fixture)

from orchkit import cli, paths

PLAN = "docs/superpowers/plans/R1.md"
SKIP = "Skip tasks already `done`."


def commit(project, *files):
    git(project, "add", *files)
    git(project, "commit", "-q", "-m", "change")


def git_out(cwd, *args) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                          check=True).stdout.strip()


def kill(run):
    os.killpg(run["pid"], signal.SIGKILL)
    assert gone(run["pid"])


def test_f3_plan_b_starts_only_after_plan_a_has_landed(env, capsys):
    proj = env.project("p", [("R2", "open", "R1"), ("R1", "open", "-")])  # B is listed first
    for _ in range(2):
        env.tick(capsys)
    [first] = env.runs(proj)
    assert first["plans"] == ["R1"]
    end(first)
    env.tick(capsys)  # ended, R1 still open: it is R1 again, not R2
    assert [r["plans"] for r in env.runs(proj)] == [["R1"], ["R1"]]
    second = env.runs(proj)[-1]
    land(proj, "R1", ("R2", "open", "R1"))
    end(second)
    env.tick(capsys)
    assert [r["plans"] for r in env.runs(proj)] == [["R1"], ["R1"], ["R2"]]


def test_f4_a_session_killed_mid_plan_goes_on_in_its_worktree(env, capsys):
    proj = env.project("p", opened("R1"), plans={"R1": plan("R1", 2)})
    env.tick(capsys)
    [first] = env.runs(proj)
    tree = Path(first["cwd"])
    ticked = (tree / PLAN).read_text().replace("| R1.1 | t | true | - | open |", "| R1.1 | t | true | - | done 2026-12-23 |")
    (tree / PLAN).write_text(ticked)
    commit(tree, PLAN)
    kill(first)
    env.tick(capsys)  # the watch tick continues the same session
    resumed = env.runs(proj)[-1]
    assert (resumed["session_id"], resumed["cwd"]) == (first["session_id"], first["cwd"])
    assert set(env.claims(proj)) <= {"R1"}
    edit(proj, last_exit_at=0)
    kill(resumed)
    env.tick(capsys)  # then a new session, from the brief
    runs = env.runs(proj)
    again = runs[-1]
    assert again["session_id"] != first["session_id"]
    assert {(r["name"], r["cwd"]) for r in runs} == {(first["name"], first["cwd"])}
    assert [r["status"] for r in runs].count("running") == 1 and paths.pid_alive(again["pid"], again["start_ticks"])
    assert SKIP in brief(first) and Path(again["workspace"]) == Path(first["workspace"])
    assert (tree / PLAN).read_text() == ticked
    assert set(env.claims(proj)) <= {"R1"}


def test_f10_with_nothing_open_no_session_probe_or_model_call(env, capsys, monkeypatch):
    calls = env.tmp / "claude-argv"
    monkeypatch.setenv("FAKE_CLAUDE_ARGV", str(calls))
    listed = [env.project("a", [("R1", "waiting you", "-")]), env.project("b", [("R2", "done 2026-12-23", "-")]),
              env.project("c", [])]
    for _ in range(3):
        code, _out = env.tick(capsys)
        assert code == 0
    assert [env.runs(p) for p in listed] == [[], [], []]
    assert not calls.exists()
    log = env.tmp / "tmux-log"
    assert not log.exists() or "new-" not in log.read_text()
    assert not (paths.home() / ".local" / "state" / "supespec" / "foreman-limit.json").exists()


def test_f9_a_phone_session_is_left_alone_and_continued_once_when_closed_mid_plan(env, capsys, monkeypatch):
    proj = env.project("p", [("R1", "open", "-")], plans={"R1": plan("R1", 2)})
    tree = proj / ".claude" / "worktrees" / "phone"
    git(proj, "worktree", "add", "-q", "-b", "feat/R1-phone", str(tree))
    session = str(uuid.uuid4())
    phone = subprocess.Popen(["sleep", "60"], start_new_session=True)
    try:
        record = paths.home() / ".local" / "state" / "claude-sessions" / f"{session}.json"
        record.parent.mkdir(parents=True)
        record.write_text(json.dumps({"id": session, "pid": phone.pid, "cwd": str(tree), "entrypoint": "remote-control",
                                      "phone": True, "remote_control": True, "started": int(paths.now())}))
        with monkeypatch.context() as ours:
            act_as(ours, {"cwd": str(tree), "session_id": session})
            ours.setenv("CLAUDE_PID", str(phone.pid))
            code, out = orch(capsys, "progress", "doing", "R1")
            assert code == 0, out
        for _ in range(3):
            env.tick(capsys)
        assert env.runs(proj) == []
    finally:
        phone.kill()  # closed mid-plan: no SessionEnd, so the record stays
        phone.wait()
    for _ in range(3):
        env.tick(capsys)
    [run] = env.runs(proj)
    assert (run["plans"], run["cwd"], run["status"]) == (["R1"], str(tree), "running")
    assert "p-R1-cont-1" in (env.tmp / "tmux-log").read_text()
    assert env.claims(proj)["R1"]["session"] == run["session_id"]


APART = {"R1": "a/", "R2": "b/"}
BOTH = [("R1", "open", "-"), ("R2", "open", "-")]


def act_as(monkeypatch, run):
    """Commands from here on are that session's: its worktree, its session id, a git identity."""
    monkeypatch.chdir(run["cwd"])
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", run["session_id"])
    monkeypatch.delenv("CLAUDE_PID", raising=False)
    for key, value in (("GIT_AUTHOR_NAME", "T"), ("GIT_AUTHOR_EMAIL", "t@example.com"),
                       ("GIT_COMMITTER_NAME", "T"), ("GIT_COMMITTER_EMAIL", "t@example.com")):
        monkeypatch.setenv(key, value)


def orch(capsys, *argv) -> tuple[int, str]:
    capsys.readouterr()
    code = cli.main(list(argv))
    out, err = capsys.readouterr()
    return code, out + err


def test_f1_two_plans_apart_run_in_their_own_windows_and_worktrees(env, capsys):
    proj = env.project("p", BOTH, touches=APART)
    for _ in range(2):
        env.tick(capsys)
    first, second = env.runs(proj)
    assert [r["plans"] for r in (first, second)] == [["R1"], ["R2"]]
    assert all(paths.pid_alive(r["pid"], r["start_ticks"]) for r in (first, second))
    assert [Path(r["cwd"]).name for r in (first, second)] == ["plan-R1", "plan-R2"]
    windows = (env.tmp / "tmux-log").read_text()
    assert "p-R1-1" in windows and "p-R2-1" in windows
    claims = env.claims(proj)
    assert [claims[i]["session"] for i in ("R1", "R2")] == [first["session_id"], second["session_id"]]


def test_f2_an_overlapping_plan_starts_only_after_the_first_has_landed(env, capsys):
    proj = env.project("p", BOTH, touches={"R1": "a/", "R2": "a/x.py"})
    for _ in range(3):
        env.tick(capsys)
    assert [r["plans"] for r in env.runs(proj)] == [["R1"]]
    land(proj, "R1", ("R2", "open", "-"))
    env.tick(capsys)
    assert [r["plans"] for r in env.runs(proj)] == [["R1"], ["R2"]]


def test_f6_two_runs_without_progress_give_one_triage_that_splits_and_the_next_plan_starts(env, capsys, monkeypatch):
    proj = env.project("p", BOTH, touches=APART, plans={"R1": plan("R1", 2) + "\n### Task 1: a\n\n### Task 2: b\n"})
    env.tick(capsys)
    env.tick(capsys)
    for _ in range(2):
        end([r for r in env.runs(proj) if r.get("plans") == ["R1"]][-1])
        env.tick(capsys)
    [look] = triages(env, proj)
    assert [r["status"] for r in env.runs(proj) if r.get("plans") == ["R2"]] == ["running"]
    act_as(monkeypatch, look)
    code, out = orch(capsys, "progress", "add", "--from", "R1", "--tasks", "2", "--title", "Other part", "--new", "--push")
    assert code == 0, out
    end(look)
    for _ in range(3):
        env.tick(capsys)
    assert len(triages(env, proj)) == 1
    assert "| R1b |" in git_out(proj, "show", "origin/main:progress.md")


def test_f7_a_plan_branch_that_edits_the_index_fails_the_check(env, capsys, monkeypatch):
    proj = env.project("p", [("R1", "open", "-")])
    env.tick(capsys)
    [run] = env.runs(proj)
    tree = Path(run["cwd"])
    (tree / "progress.md").write_text((tree / "progress.md").read_text().replace("| open |", "| done 2026-12-23 |"))
    commit(tree, "progress.md")
    act_as(monkeypatch, run)
    code, out = orch(capsys, "progress", "check")
    assert code == 1, out
    [found] = [line for line in out.splitlines() if line.startswith("branch-edit:")]
    assert "progress.md" in found and "orchkit progress add|wait|land" in found


def test_f8_two_plans_finishing_together_land_one_after_the_other(env, capsys, monkeypatch):
    proj = env.project("p", BOTH, touches=APART, plans={i: "---\nstatus: open\n---\n" + plan(i, 1) for i in APART})
    for _ in range(2):
        env.tick(capsys)
    first, second = env.runs(proj)
    for run, ident in ((first, "R1"), (second, "R2")):
        tree = Path(run["cwd"])
        rel = f"docs/superpowers/plans/{ident}.md"
        proof = f"{git_out(tree, 'rev-parse', '--short=10', 'HEAD')}; t exit=0"
        (tree / rel).write_text((tree / rel).read_text().replace("| - | open | |", f"| - | done 2026-12-23 | {proof} |"))
        commit(tree, rel)
    steps = brief(first).partition("\n## Land\n")[2]
    acquire = shlex.split(re.search(r"`(orchkit merge-lock acquire[^`]*)`", steps)[1])[1:]
    acquire[acquire.index("--wait-s") + 1] = "0"  # no real wait in a test

    def lands(run, ident, token):
        act_as(monkeypatch, run)
        tree = Path(run["cwd"])
        git(tree, "fetch", "-q", "origin")
        git(tree, "merge", "-q", "--no-edit", "origin/main")
        git(tree, "push", "-q", "origin", "HEAD:main")
        git(proj, "pull", "-q", "--ff-only", "origin", "main")
        code, out = orch(capsys, "progress", "land", ident, "--merge", git_out(tree, "rev-parse", "HEAD"),
                         "--proof", "live ok", "--owner", token, "--push")
        assert code == 0, out
        assert orch(capsys, "merge-lock", "release", "--owner", token)[0] == 0

    def token_of(run):
        act_as(monkeypatch, run)
        code, out = orch(capsys, *acquire)
        return code, re.search(r"^owner=(\S+)$", out, re.M), out

    code, token, out = token_of(first)
    assert code == 0, out
    code, _none, out = token_of(second)
    assert code != 0 and "BUSY" in out, out  # the second waits while the first lands
    lands(first, "R1", token[1])
    code, token, out = token_of(second)
    assert code == 0, out
    lands(second, "R2", token[1])
    monkeypatch.chdir(env.tmp)
    assert sorted(told(env.tick(capsys)[1])) == ["DONE p R1", "DONE p R2"]
    done = git_out(proj, "show", "origin/main:docs/progress-done.md")
    assert all(re.search(rf"^\| {i} \|.*live ok", done, re.M) for i in ("R1", "R2")), done
