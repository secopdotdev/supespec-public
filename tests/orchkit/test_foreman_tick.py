"""`orchkit super tick --all-projects`: the foreman picks open plans and starts them, once each (fake claude, tmux)."""
import json
import os
import re
import shutil
import signal
import subprocess
from pathlib import Path

import pytest

from orchkit import cli, config, foreman, foreman_job, gate, paths, progress_claims, statefile, supervisor

FAKES = Path(__file__).resolve().parent / "fakes"


def git(cwd, *args):
    cmd = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false", *args]
    done = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, stdin=subprocess.DEVNULL)
    assert done.returncode == 0, f"git {args}: {done.stderr}"


def index(*rows, touches=None) -> str:
    """A row without an entry in `touches` has the one folder all such rows share, so they run one after the other."""
    lines = ["# Progress", "", "## Sequence to 100%", "",
             "| ID | Plan | Needs | Touches | State | Tasks | Proof |", "|---|---|---|---|---|---|---|"]
    lines += [f"| {i} | [{i}](docs/superpowers/plans/{i}.md) | {needs} | {(touches or {}).get(i, 'src/')} | {state} | 0/1 | |"
              for i, state, needs in rows]
    return "\n".join(lines) + "\n"


def plan(ident, tasks, deploy=None) -> str:
    front = f"---\ndeploy: {deploy}\n---\n" if deploy else ""
    rows = "".join(f"| {ident}.{n} | t | true | - | open | |\n" for n in range(1, tasks + 1))
    return f"{front}# {ident}\n\n## Tasks\n\n| ID | Task | Done when | Needs | State | Proof |\n|---|---|---|---|---|---|\n{rows}"


# One landing step, so the foreman starts sessions in the project.
LANDING = '[post_merge]\nsteps = [{ name = "test", cmd = ["true"] }]\n'


def configure(project, text):
    """The project's `.supespec/orchkit.toml`, untracked, in the main checkout."""
    (project / ".supespec").mkdir(exist_ok=True)
    (project / ".supespec" / "orchkit.toml").write_text(text)


def checked(body: str) -> str:
    """`body` with a `Check:` line in the section of every task of its table, the section added where there is none."""
    for n in dict.fromkeys(re.findall(r"^\| (?:R\d+[a-z]?|S)\.(\d+) \|", body, re.M)):
        body, found = re.subn(rf"^(### Task {n}\b.*)$", r"\1\n\nCheck: `true`", body, count=1, flags=re.M)
        if not found:
            body += f"\n### Task {n}: t\n\nCheck: `true`\n"
    return body


class Env:
    def __init__(self, tmp_path, monkeypatch):
        self.tmp = tmp_path
        self.monkeypatch = monkeypatch
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        for tool in ("cat", "sleep", "env", "git"):
            os.symlink(shutil.which(tool), self.bin / tool)
        os.symlink(FAKES / "claude", self.bin / "claude")
        os.symlink(FAKES / "tmux", self.bin / "tmux")
        monkeypatch.setenv("PATH", str(self.bin))
        monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "60")
        monkeypatch.setenv("FAKE_TMUX_LOG", str(tmp_path / "tmux-log"))
        monkeypatch.setenv("FAKE_TMUX_SESSIONS", str(tmp_path / "tmux-sessions"))
        self.listed: list[tuple[Path, int]] = []

    def project(self, name, rows, priority=100, touches=None, plans=None, config=LANDING, ready=True) -> Path:
        """A listed project. Its plans are ready for the foreman (Touches and a Check per task) unless `ready` is
        False."""
        seed, origin, work = self.tmp / f"{name}-seed", self.tmp / f"{name}.git", self.tmp / name
        seed.mkdir()
        git(seed, "init", "-q", "-b", "main")
        (seed / "progress.md").write_text(index(*rows, touches=touches))
        folder = seed / "docs" / "superpowers" / "plans"
        folder.mkdir(parents=True)
        for ident, _state, _needs in rows:
            body = (plans or {}).get(ident, f"# {ident}\n")
            (folder / f"{ident}.md").write_text(checked(body) if ready else body)
        git(seed, "add", "progress.md", "docs")
        git(seed, "commit", "-q", "-m", "seed")
        git(self.tmp, "clone", "-q", "--bare", str(seed), str(origin))
        git(self.tmp, "clone", "-q", str(origin), str(work))
        if config is not None:
            configure(work, config)
        self.listed.append((work, priority))
        file = paths.home() / ".config" / "supespec" / "projects.toml"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("".join(f'[[project]]\npath = "{p}"\npriority = {n}\n' for p, n in self.listed))
        return work

    def limits(self, **values):
        path = paths.home() / ".config" / "supespec" / "limits.toml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(f"{k} = {v}\n" for k, v in values.items()))

    def cfg(self, project):
        return config.load(start=project)

    def runs(self, project):
        here = os.getcwd()
        os.chdir(project)
        try:
            return supervisor.load_runs(self.cfg(project))
        finally:
            os.chdir(here)

    def claims(self, project):
        state = project / ".scratch" / "orchkit"
        return progress_claims.Claims({"state_dir": state}).all()

    def tick(self, capsys) -> tuple[int, str]:
        capsys.readouterr()
        code = cli.main(["super", "tick", "--all-projects"])
        return code, capsys.readouterr().out


@pytest.fixture
def env(tmp_path, monkeypatch):
    e = Env(tmp_path, monkeypatch)
    yield e
    for project, _ in e.listed:
        for run in e.runs(project):
            pid = run.get("pid")
            if isinstance(pid, int) and pid > 1 and pid != os.getpgrp():
                try:
                    os.killpg(pid, signal.SIGKILL)
                    os.waitpid(pid, 0)
                except (OSError, ChildProcessError):
                    pass


def gone(pid):
    for _ in range(100000):  # counted, not timed: it is not this process's child, so init reaps it
        try:
            if Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z":
                return True
        except OSError:
            return True
        os.sched_yield()
    return False


def test_picks_the_first_open_row_of_each_project_in_priority_order(env, capsys):
    low = env.project("low", [("R1", "open", "-")], priority=9)
    high = env.project("high", [("R2", "open", "-"), ("R3", "open", "-")], priority=1)
    code, out = env.tick(capsys)
    assert code == 0
    assert out.index("high-R2") < out.index("low-R1")
    assert "R3" not in out  # one plan per project
    [run] = env.runs(high)
    assert (run["name"], run["status"], run["model"], run["effort"], run["plans"]) == (
        "high-R2", "running", "sonnet", "medium", ["R2"])
    assert run["cwd"] == str(high / ".claude" / "worktrees" / "plan-R2")
    claim = env.claims(high)["R2"]
    assert (claim["session"], claim["pid"], claim["branch"]) == (run["session_id"], run["pid"], "plan/R2-r2")
    assert [r["name"] for r in env.runs(low)] == ["low-R1"]
    held = json.loads(gate.state_file().read_text())["sessions"]
    assert [(s["name"], s["job"]) for s in held][0] == ("high-R2", run["job"])


def test_waiting_needy_claimed_and_standing_rows_are_skipped(env, capsys):
    proj = env.project("p", [("S", "open", "-"), ("R1", "waiting you", "-"), ("R2", "open", "R1"),
                             ("R3", "open", "-"), ("R4", "open", "-")], touches={"R3": "a/", "R4": "b/"})
    assert progress_claims.claim_for({"state_dir": proj / ".scratch" / "orchkit"}, proj, "R3", os.getpid(),
                                     paths.start_ticks(os.getpid()), "someone-else")
    env.tick(capsys)
    assert [r["plans"] for r in env.runs(proj)] == [["R4"]]  # R3's claim holds only R3's paths


def test_a_second_tick_starts_nothing(env, capsys):
    proj = env.project("p", [("R1", "open", "-"), ("R2", "open", "-")])
    env.tick(capsys)
    for _ in range(2):
        assert env.tick(capsys) == (0, "")
    assert len(env.runs(proj)) == 1


def test_a_plan_that_has_a_run_is_not_started_again(env, capsys):
    proj = env.project("p", [("R1", "open", "-"), ("R2", "open", "-")])
    env.tick(capsys)
    state = proj / ".scratch" / "orchkit" / "runs.json"
    data = statefile.load(state)
    data["runs"][0]["status"] = "stopped"  # by the operator
    statefile.save(state, data)
    pid = data["runs"][0]["pid"]
    os.killpg(pid, signal.SIGKILL)
    for _ in range(1000):  # counted, not timed: init reaps it, it is not this process's child
        if not Path(f"/proc/{pid}").exists():
            break
        os.sched_yield()
    env.tick(capsys)
    assert [r["plans"] for r in env.runs(proj)] == [["R1"], ["R2"]]  # R1 is still open, the next one goes


def test_refusal_at_max_sessions_ends_the_picking_and_is_said_once(env, capsys):
    env.limits(max_sessions=1)
    first = env.project("a", [("R1", "open", "-")], priority=1)
    second = env.project("b", [("R2", "open", "-")], priority=2)
    third = env.project("c", [("R3", "open", "-")], priority=3)
    code, out = env.tick(capsys)
    assert code == 0 and len(env.runs(first)) == 1
    assert env.runs(second) == [] and env.runs(third) == []
    assert out.count("sessions running") == 1
    assert env.claims(second) == {} and len(json.loads(gate.state_file().read_text())["sessions"]) == 1


def test_a_start_that_raises_leaves_no_record_claim_or_gate_entry(env, capsys, monkeypatch):
    proj = env.project("p", [("R1", "open", "-")])
    monkeypatch.setenv("FAKE_TMUX_RC", "1")
    code, _out = env.tick(capsys)
    assert code != 0
    assert env.runs(proj) == [] and env.claims(proj) == {}
    assert not gate.state_file().exists() or json.loads(gate.state_file().read_text())["sessions"] == []
    monkeypatch.delenv("FAKE_TMUX_RC")
    env.tick(capsys)  # the next tick tries again, on the worktree left behind
    assert [r["status"] for r in env.runs(proj)] == ["running"]


def test_a_broken_project_does_not_stop_the_others(env, capsys):
    bad = env.project("bad", [("R1", "open", "-")], priority=1)
    configure(bad, "not toml [")
    good = env.project("good", [("R2", "open", "-")], priority=2)
    code, _out = env.tick(capsys)
    assert code != 0
    assert [r["name"] for r in env.runs(good)] == ["good-R2"]
    (bad / ".supespec" / "orchkit.toml").unlink()


def test_a_tick_while_another_holds_the_foreman_lock_does_nothing(env, capsys):
    proj = env.project("p", [("R1", "open", "-")])
    with statefile.locked(foreman.lock_path()):
        assert env.tick(capsys) == (0, "")
    assert env.runs(proj) == []


def opened(*idents):
    return [(ident, "open", "-") for ident in idents]


def brief(run) -> str:
    return Path(run["brief"]).read_text()


def land(env, project, capsys, *rows, **kwargs):
    """Leave only `rows` in the index, then let the running session's time to report pass."""
    kept = {row[0] for row in rows}
    gone_ids = [i for i in re.findall(r"^\| (R\w+|S) \|", (project / "progress.md").read_text(), re.M) if i not in kept]
    (project / "progress.md").write_text(index(*rows, **kwargs))
    (project / "docs" / "progress-done.md").write_text(
        "| ID | Plan | Date | State | Proof |\n|---|---|---|---|---|\n"
        + "".join(f"| {i} | x | 2026-12-23 | done | ok |\n" for i in gone_ids))
    git(project, "add", "progress.md", "docs/progress-done.md")
    git(project, "commit", "-q", "-m", "landed")
    git(project, "push", "-q", "origin", "HEAD:main")
    env.tick(capsys)
    state = project / ".scratch" / "orchkit" / "runs.json"
    data = statefile.load(state)
    data["runs"][-1]["landed_at"] = 0
    statefile.save(state, data)
    env.tick(capsys)


def test_small_plans_of_one_area_share_a_session(env, capsys):
    proj = env.project("p", opened("R1", "R2"), touches={"R1": "src/*", "R2": "src/a.py"},
                       plans={"R1": plan("R1", 2), "R2": plan("R2", 2)})
    env.tick(capsys)
    [run] = env.runs(proj)
    assert (run["name"], run["plans"]) == ("p-R1", ["R1", "R2"])
    assert "docs/superpowers/plans/R1.md" in brief(run) and "docs/superpowers/plans/R2.md" in brief(run)
    assert {i: c["session"] for i, c in env.claims(proj).items()} == {"R1": run["session_id"], "R2": run["session_id"]}


def test_small_plans_of_different_areas_are_two_picks_in_turn(env, capsys):
    touches = {"R1": "a/*", "R2": "b/*"}
    proj = env.project("p", opened("R1", "R2"), touches=touches, plans={"R1": plan("R1", 2), "R2": plan("R2", 2)})
    env.tick(capsys)
    assert [r["plans"] for r in env.runs(proj)] == [["R1"]]
    land(env, proj, capsys, *opened("R2"), touches=touches)
    assert [r["plans"] for r in env.runs(proj)] == [["R1"], ["R2"]]


@pytest.mark.parametrize("sizes,deploy,first", [
    ((2, 2, 2, 2), None, ["R1", "R2", "R3"]),  # six open tasks at most
    ((2, 3, 2, 2), None, ["R1", "R3", "R4"]),  # three tasks or more: its own session
    ((3, 1, 1, 1), None, ["R1"]),
    ((1, 1, 1, 1), "R1", ["R1"]),
    ((1, 1, 1, 1), "R2", ["R1", "R3", "R4"]),
])
def test_what_shares_a_session(env, capsys, sizes, deploy, first):
    ids = ["R1", "R2", "R3", "R4"]
    proj = env.project("p", opened(*ids), touches=dict.fromkeys(ids, "src/*"),
                       plans={i: plan(i, n, "own" if i == deploy else None) for i, n in zip(ids, sizes)})
    env.tick(capsys)
    assert [r["plans"] for r in env.runs(proj)] == [first]


def test_a_shared_session_is_started_again_for_what_is_left(env, capsys):
    touches = {"R1": "src/*", "R2": "src/*"}
    proj = env.project("p", opened("R1", "R2"), touches=touches, plans={"R1": plan("R1", 2), "R2": plan("R2", 2)})
    env.tick(capsys)
    [run] = env.runs(proj)
    os.killpg(run["pid"], signal.SIGKILL)
    assert gone(run["pid"])
    (proj / "progress.md").write_text(index(*opened("R2"), touches=touches))
    git(proj, "add", "progress.md")
    git(proj, "commit", "-q", "-m", "R1 landed")
    state = proj / ".scratch" / "orchkit" / "runs.json"
    data = statefile.load(state)
    data["runs"][0]["status"] = "done"
    statefile.save(state, data)
    env.tick(capsys)
    _, again = env.runs(proj)
    assert (again["name"], again["n"], again["plans"], again["cwd"]) == ("p-R1", 2, ["R2"], run["cwd"])
    assert "plans/R2.md" in brief(again) and "plans/R1.md" not in brief(again)


@pytest.mark.parametrize("other,started", [
    (None, True), (("R1", "waiting you", "-"), True), (("R1", "open", "-"), False), (("R1", "open", "R9"), False),
])
def test_the_standing_plan_starts_only_when_nothing_else_is_open(env, capsys, other, started):
    rows = [("S", "open", "-")] + ([other] if other else [])
    proj = env.project("p", rows, plans={"S": plan("S", 1), "R1": plan("R1", 3)})
    env.tick(capsys)
    assert any(r["plans"] == ["S"] for r in env.runs(proj)) is started
    if started:
        [run] = env.runs(proj)
        assert "orchkit progress doing S.<n>" in brief(run) and "doing S`" not in brief(run)


def test_a_standing_plan_with_no_open_task_starts_nothing(env, capsys):
    proj = env.project("p", [("S", "open", "-")], plans={"S": plan("S", 0)})
    env.tick(capsys)
    assert env.runs(proj) == []


def test_a_standing_plan_whose_only_open_task_is_later_and_held_starts_nothing(env, capsys):
    held = plan("S", 2).replace("| S.1 | t | true | - | open |", "| S.1 | t | true | - | waiting R9 |") \
                       .replace("| S.2 | t |", "| S.2 | t (Later) |")
    proj = env.project("p", [("S", "open", "-")], plans={"S": held})
    env.tick(capsys)
    assert env.runs(proj) == []


def test_a_question_is_cut_at_its_first_pick(env, capsys):
    section = ("\n## Tasks detail\n\n### Task 1: t\n\nWaiting on you: Which key? Pick: the new one "
               "Reason: approval. Tried: searched for ' Pick: ' in the notes\n")
    waiting = plan("R1", 1).replace("| open |", "| waiting you |") + section
    env.project("p", [("R1", "waiting you", "-")], plans={"R1": waiting})
    _code, out = env.tick(capsys)
    [line] = [line for line in out.splitlines() if line.startswith("WAITING")]
    assert "Which key?" in line and "Pick:" not in line and "Tried:" not in line, line


def listing(project, **values):
    """Rewrite the project list with one project and these keys."""
    file = paths.home() / ".config" / "supespec" / "projects.toml"
    file.write_text(f'[[project]]\npath = "{project}"\n' + "".join(f"{k} = {v}\n" for k, v in values.items()))


def ticks(env, capsys, project, count=3) -> list:
    for _ in range(count):
        env.tick(capsys)
    return [run["plans"] for run in env.runs(project)]


@pytest.mark.parametrize("first,second,together", [
    ("a/", "b/", True),
    ("src/pkg/", "src/*.py", False),
    ("a/, docs/x.md", "b/, docs/x.md", False),  # every pair of entries counts
    ("src", "src/a.py", False),
    ("`./src/`", "src/a.py", False),
    ("the api", "docs/", False),
])
def test_two_plans_run_side_by_side_only_when_no_touches_overlap(env, capsys, first, second, together):
    touches = {i: t for i, t in (("R1", first), ("R2", second)) if t}
    proj = env.project("p", opened("R1", "R2"), touches=touches)
    env.tick(capsys)
    assert [r["plans"] for r in env.runs(proj)] == [["R1"]]  # one start a pass
    assert ticks(env, capsys, proj) == ([["R1"], ["R2"]] if together else [["R1"]])


@pytest.mark.parametrize("first,second,started", [("-", "b/", [["R2"]]), ("a/", "-", [["R1"]])])
def test_a_plan_without_touches_is_not_started(env, capsys, first, second, started):
    proj = env.project("p", opened("R1", "R2"), touches={"R1": first, "R2": second})
    assert ticks(env, capsys, proj) == started


@pytest.mark.parametrize("most,started", [(None, 2), (1, 1), (3, 3)])
def test_a_project_runs_max_plans_at_once(env, capsys, most, started):
    proj = env.project("p", opened("R1", "R2", "R3"), touches={"R1": "a/", "R2": "b/", "R3": "c/"})
    if most:
        listing(proj, max_plans=most)
    assert ticks(env, capsys, proj, 4) == [["R1"], ["R2"], ["R3"]][:started]


@pytest.mark.parametrize("claimed,touches,started", [
    ("R1", "src/a.py", []),
    ("R1.2", "src/a.py", []),  # a claim on one task holds its plan's paths
    ("R1", "docs/", [["R2"]]),
    ("R1", "-", []),  # a claimed plan without Touches: nothing runs beside it
])
def test_a_claim_without_a_run_record_blocks_an_overlapping_plan(env, capsys, claimed, touches, started):
    given = {"R1": touches, "R2": "src/"}
    proj = env.project("p", opened("R1", "R2"), touches={i: t for i, t in given.items() if t})
    assert progress_claims.claim_for({"state_dir": proj / ".scratch" / "orchkit"}, proj, claimed, os.getpid(),
                                     paths.start_ticks(os.getpid()), "someone-else")
    assert ticks(env, capsys, proj, 2) == started


def test_an_urgent_plan_is_picked_first(env, capsys):
    proj = env.project("p", opened("R1", "R2", "R3"), touches={"R1": "a/", "R2": "b/", "R3": "c/"},
                       plans={"R3": "---\nurgent: yes\n---\n# R3\n"})
    assert ticks(env, capsys, proj, 4) == [["R3"], ["R1"]]  # first, then index order, max_plans still 2


def test_an_urgent_plan_still_waits_for_a_free_path(env, capsys):
    proj = env.project("p", opened("R1", "R2"), touches={"R1": "a/", "R2": "a/x"},
                       plans={"R2": "---\nurgent: yes\n---\n# R2\n"})
    assert progress_claims.claim_for({"state_dir": proj / ".scratch" / "orchkit"}, proj, "R1", os.getpid(),
                                     paths.start_ticks(os.getpid()), "someone-else")
    assert ticks(env, capsys, proj, 2) == []


def test_a_claim_taken_while_the_worktree_is_made_stops_an_overlapping_start(env, capsys, monkeypatch):
    proj = env.project("p", opened("R1", "R2"), touches={"R1": "src/", "R2": "src/a.py"})
    real = foreman_job.prepare

    def claiming(*args):
        made = real(*args)
        assert progress_claims.claim_for({"state_dir": proj / ".scratch" / "orchkit"}, proj, "R2", os.getpid(),
                                         paths.start_ticks(os.getpid()), "someone-else")
        return made

    monkeypatch.setattr(foreman_job, "prepare", claiming)
    env.tick(capsys)
    assert env.runs(proj) == []


def test_a_claim_taken_after_the_last_check_stops_an_overlapping_start(env, capsys, monkeypatch):
    proj = env.project("p", opened("R1", "R2"), touches={"R1": "src/", "R2": "src/a.py"})
    real = foreman._counts

    def claiming(*args):  # runs after the path check and before the registry lock, as a release can
        assert progress_claims.claim_for({"state_dir": proj / ".scratch" / "orchkit"}, proj, "R1", os.getpid(),
                                         paths.start_ticks(os.getpid()), "someone-else")
        monkeypatch.setattr(foreman, "_counts", real)
        return real(*args)

    monkeypatch.setattr(foreman, "_counts", claiming)
    monkeypatch.setattr(foreman, "_pick", lambda project, ctx, source, rows: (
        [r for r in rows if r.id == "R2"], None, 0))
    env.tick(capsys)
    assert env.runs(proj) == []


def test_an_ended_run_is_not_started_again_beside_a_plan_it_overlaps(env, capsys):
    proj = env.project("p", opened("R1", "R2"), touches={"R1": "a/", "R2": "b/"})
    ticks(env, capsys, proj, 2)
    first = env.runs(proj)[0]
    os.killpg(first["pid"], signal.SIGKILL)
    assert gone(first["pid"])
    state = proj / ".scratch" / "orchkit" / "runs.json"
    data = statefile.load(state)
    data["runs"][0]["status"] = "done"
    statefile.save(state, data)
    (proj / "progress.md").write_text(index(*opened("R1", "R2"), touches={"R1": "b/x", "R2": "b/"}))
    git(proj, "add", "progress.md")
    git(proj, "commit", "-q", "-m", "R1 now touches R2's folder")
    assert ticks(env, capsys, proj, 2) == [["R1"], ["R2"]]


def test_a_plan_of_later_tasks_only_waits_for_the_core_work_of_other_plans(env, capsys):
    later = plan("R1", 1).replace("| t |", "| t (Later) |")
    proj = env.project("p", [("R1", "open", "-"), ("R2", "open", "-")], plans={"R1": later, "R2": plan("R2", 1)})
    env.tick(capsys)
    assert [r["plans"] for r in env.runs(proj)] == [["R2"]]


def later_left(ident, state="done 2026-12-01"):
    """Task 1 in `state`, task 2 Later and open."""
    return plan(ident, 2).replace(f"| {ident}.1 | t | true | - | open |", f"| {ident}.1 | t | true | - | {state} |") \
                         .replace(f"| {ident}.2 | t |", f"| {ident}.2 | t (Later) |")


@pytest.mark.parametrize("text", [later_left("R1"), later_left("R1", "waiting R9")])
def test_a_plan_with_nothing_to_start_gives_way_to_the_next(env, capsys, text):
    proj = env.project("p", opened("R1", "R2"), plans={"R1": text})
    _code, out = env.tick(capsys)
    assert [run["plans"] for run in env.runs(proj)] == [["R2"]]
    assert "WAITING" not in out


def test_a_plan_with_every_task_done_is_still_started_to_be_landed(env, capsys):
    finished = plan("R1", 1).replace("| open |", "| done 2026-12-01 |")
    proj = env.project("p", opened("R1"), plans={"R1": finished})
    env.tick(capsys)
    assert [run["plans"] for run in env.runs(proj)] == [["R1"]]


def tasks(*rows, ident="R1"):
    """A plan of (Task cell, Needs, State) rows."""
    lines = "".join(f"| {ident}.{n} | {t} | true | {needs} | {state} | |\n" for n, (t, needs, state) in enumerate(rows, 1))
    return (f"# {ident}\n\n## Tasks\n\n| ID | Task | Done when | Needs | State | Proof |\n|---|---|---|---|---|---|\n"
            f"{lines}")


DONE_TASK = ("t", "-", "done 2026-12-01")


@pytest.mark.parametrize("on", ["R1.1", "R2.1"])
def test_a_plan_whose_wait_is_over_is_started(env, capsys, on):
    proj = env.project("p", opened("R1", "R2"), plans={"R1": tasks(DONE_TASK, ("t", "-", f"waiting {on}")),
                                                      "R2": tasks(DONE_TASK, ("t", "-", "waiting you"), ident="R2")})
    _code, out = env.tick(capsys)
    assert [run["plans"] for run in env.runs(proj)] == [["R1"]], out


def test_a_standing_plan_whose_wait_is_over_is_started(env, capsys):
    proj = env.project("p", opened("S"), plans={"S": tasks(DONE_TASK, ("t", "-", "waiting S.1"), ident="S")})
    env.tick(capsys)
    assert [run["plans"] for run in env.runs(proj)] == [["S"]]


PARKED = tasks(("parked (Later)", "-", "open"))
CORE_DONE = tasks(DONE_TASK, ("parked (Later)", "-", "open"))
SMALL = tasks(("small fix", "-", "open"), ident="S")
ON_PARKED = tasks(("core", "-", "open"), ident="R2")


@pytest.mark.parametrize("parked", [PARKED, CORE_DONE])
def test_a_parked_plan_does_not_keep_the_standing_plan_from_starting(env, capsys, parked):
    proj = env.project("p", opened("R1", "S"), plans={"R1": parked, "S": SMALL})
    env.tick(capsys)
    assert [run["plans"] for run in env.runs(proj)] == [["S"]]


@pytest.mark.parametrize("parked,rows,waiter", [
    (PARKED, [("R2", "open", "R1"), ("R3", "open", "-")], ON_PARKED),
    (PARKED, [("R2", "open", "R1")], ON_PARKED),
    (CORE_DONE, [("R2", "open", "R1")], ON_PARKED),
    (CORE_DONE, [("R2", "open", "-")], tasks(("core", "-", "waiting R1.2"), ident="R2")),
])
def test_work_behind_a_parked_plan_is_said_once_and_warned(env, capsys, monkeypatch, parked, rows, waiter):
    plans = {"R1": parked, "R2": waiter, "R3": tasks(("other", "-", "open"), ident="R3")}
    proj = env.project("p", [("R1", "open", "-"), *rows], plans=plans)
    out = "".join(env.tick(capsys)[1] for _ in range(3))
    said = "R2 waits for R1, which is parked: unpark it or drop the need"
    assert [line for line in out.splitlines() if line.startswith("HELD ")] == [f"HELD p {said}"], out
    monkeypatch.chdir(proj)
    capsys.readouterr()
    cli.main(["progress", "check"])
    checked = capsys.readouterr()
    assert [line for line in (checked.out + checked.err).splitlines() if line.startswith("parked-need:")] == [
        f"parked-need: warning: docs/superpowers/plans/R2.md: {said}"]


def test_work_behind_a_parked_plan_that_a_session_holds_is_not_said(env, capsys):
    proj = env.project("p", [("R1", "open", "-"), ("R2", "open", "R1")], plans={"R1": PARKED, "R2": ON_PARKED})
    assert progress_claims.claim_for({"state_dir": proj / ".scratch" / "orchkit"}, proj, "R1", os.getpid(),
                                     paths.start_ticks(os.getpid()), "someone-else")
    _code, out = env.tick(capsys)
    assert "HELD" not in out, out


@pytest.mark.parametrize("second", ["t (Later)", "t"])
def test_an_ended_run_of_its_own_goes_on_with_what_is_left(env, capsys, second):
    proj = env.project("p", opened("R1"), plans={"R1": tasks(("t", "-", "open"), (second, "-", "open"))})
    env.tick(capsys)
    [run] = env.runs(proj)
    file = Path(run["cwd"]) / "docs/superpowers/plans/R1.md"
    file.write_text(file.read_text().replace("| R1.1 | t | true | - | open |",
                                             "| R1.1 | t | true | - | done 2026-12-01 |"))
    os.killpg(run["pid"], signal.SIGKILL)
    assert gone(run["pid"])
    registry = proj / ".scratch/orchkit/runs.json"
    data = statefile.load(registry)
    data["runs"][0]["status"] = "done"
    statefile.save(registry, data)
    for _ in range(3):
        env.tick(capsys)
    assert len(env.runs(proj)) > 1


STUCK_PLANS = {
    "dropped": {"R1": tasks(("t", "-", "dropped 2026-12-01 no"), ("t", "R1.1", "open"))},
    "loop": {"R1": tasks(("t", "R1.2", "open"), ("t", "R1.1", "open"))},
    "unknown": {"R1": tasks(("t", "-", "waiting R9"))},
    "across": {"R1": tasks(("t", "-", "waiting R2")), "R2": tasks(("t", "-", "waiting R1"), ident="R2")},
    "core": {"R1": tasks(("t", "-", "waiting R9"), ("t (Later)", "-", "open"))},
}


@pytest.mark.parametrize("name", STUCK_PLANS)
def test_a_plan_that_can_never_start_is_said_held_once(env, capsys, name):
    proj = env.project("p", opened(*STUCK_PLANS[name]), plans=STUCK_PLANS[name])
    out = "".join(env.tick(capsys)[1] for _ in range(3))
    assert env.runs(proj) == []
    assert [line.split()[2] for line in out.splitlines() if line.startswith("HELD p ")] == list(STUCK_PLANS[name]), out


@pytest.mark.parametrize("plans", [
    {"R1": tasks(DONE_TASK, ("t (Later)", "-", "open"))},  # deferred
    {"R1": tasks(("t", "-", "waiting you"), ("t", "R1.1", "open"))},
    {"R1": tasks(("t", "-", "waiting R2")), "R2": tasks(("t", "-", "waiting you"), ident="R2")},
])
def test_a_plan_that_is_only_waiting_or_deferred_is_not_held(env, capsys, plans):
    env.project("p", opened(*plans), plans=plans)
    out = "".join(env.tick(capsys)[1] for _ in range(2))
    assert "HELD" not in out
