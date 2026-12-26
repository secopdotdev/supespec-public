"""A plan claimed by a session the user opened is continued when that session dies or waits out a usage limit."""
import json
import os
import signal
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from test_foreman_e2e import act_as, orch
from test_foreman_end import end, gone, told, triages
from test_foreman_tick import brief, env, git, opened, plan  # noqa: F401  (`env` is a fixture)

from orchkit import cli, foreman, foreman_job, foreman_limit, gate, paths, progress_claims


class Phone:
    """A session the user opened: a process, its record, and its claim on a plan in a worktree of its own."""

    def __init__(self, project, ident="R1", session=None, tree=None):
        self.project, self.ident = project, ident
        self.session = str(uuid.uuid4()) if session is None else session
        self.tree = tree
        if tree is None:
            self.tree = project / ".claude" / "worktrees" / "mine"
            git(project, "worktree", "add", "-q", "-b", f"feat/{ident}-mine", str(self.tree))
        self.proc = subprocess.Popen(["sleep", "60"], start_new_session=True)
        assert progress_claims.claim_for({"state_dir": project / ".scratch" / "orchkit"}, self.tree, ident,
                                         self.proc.pid, paths.start_ticks(self.proc.pid), self.session)
        self.write()

    @property
    def record(self) -> Path:
        return paths.home() / ".local" / "state" / "claude-sessions" / f"{self.session}.json"

    def write(self, pid=None, cwd=None, **more):
        if not self.session:
            return
        self.record.parent.mkdir(parents=True, exist_ok=True)
        self.record.write_text(json.dumps({
            "id": self.session, "pid": pid or self.proc.pid, "cwd": str(cwd or self.tree), "entrypoint": "cli",
            "phone": False, "remote_control": True, "started": int(paths.now()) - 60, **more}))

    def read(self) -> dict:
        return json.loads(self.record.read_text())

    def die(self):
        self.proc.kill()
        self.proc.wait()


@pytest.fixture
def phones():
    made = []

    def open_one(*args, **kwargs):
        made.append(Phone(*args, **kwargs))
        return made[-1]

    yield open_one
    for phone in made:
        phone.die()


def ticks(env, capsys, project, n=2) -> list:
    for _ in range(n):
        code, _out = env.tick(capsys)
        assert code == 0
    return env.runs(project)


def branches(project) -> str:
    return subprocess.run(["git", "-C", str(project), "for-each-ref", "--format=%(refname)", "refs/heads"],
                          capture_output=True, text=True, check=True, stdin=subprocess.DEVNULL).stdout


def test_a_live_claim_is_left_alone(env, capsys, phones):
    proj = env.project("p", opened("R1"))
    phone = phones(proj)
    assert ticks(env, capsys, proj, 3) == []
    assert env.claims(proj)["R1"]["session"] == phone.session


def test_a_dead_claim_is_continued_once_in_its_own_worktree(env, capsys, phones):
    proj = env.project("p", opened("R1"))
    phone = phones(proj)
    phone.die()
    before = branches(proj)
    [run] = ticks(env, capsys, proj, 3)
    assert (run["plans"], run["cwd"], run["status"]) == (["R1"], str(phone.tree), "running")
    assert run["session_id"] != phone.session
    assert branches(proj) == before and "branch feat/R1-mine" in brief(run)
    claim = env.claims(proj)["R1"]
    assert (claim["session"], claim["worktree"]) == (run["session_id"], str(phone.tree))


def test_a_continuation_that_ends_goes_on_in_the_same_worktree_and_is_then_held(env, capsys, phones):
    proj = env.project("p", opened("R1"))
    phone = phones(proj)
    phone.die()
    before = branches(proj)
    [first] = ticks(env, capsys, proj, 1)
    end(first)
    _one, again = ticks(env, capsys, proj, 1)
    assert (again["name"], again["cwd"]) == (first["name"], str(phone.tree))
    end(again)
    assert [r["status"] for r in ticks(env, capsys, proj, 3) if r.get("plans")][-1] == "held"
    assert len([r for r in env.runs(proj) if r.get("plans")]) == 2 and branches(proj) == before


class Bare(Phone):
    """A live session with a record and no claim."""

    def __init__(self, cwd):
        self.session, self.tree = str(uuid.uuid4()), cwd
        self.proc = subprocess.Popen(["sleep", "60"], start_new_session=True)
        self.write()


def at_work_in(runs, tree) -> list:
    return [r for r in runs if r["cwd"] == str(tree)]


def held_lines(env, capsys, n=3) -> list:
    return [line for _ in range(n) for line in told(env.tick(capsys)[1]) if line.startswith("HELD ")]


def linked(project, name, branch) -> Path:
    path = project.parent / name
    git(project, "worktree", "add", "-q", "-b", branch, str(path))
    return path


def listed(env, *folders):
    """The project list as given; `env` still cleans up the runs of the projects it made."""
    file = paths.home() / ".config" / "supespec" / "projects.toml"
    file.write_text("".join(f'[[project]]\npath = "{folder}"\npriority = 1\n' for folder in folders))


def test_the_main_checkout_is_never_worked_in(env, capsys, phones):
    proj = env.project("p", opened("R1"))
    phone = phones(proj, tree=proj)  # on the claim's own branch, with the user's edit in it
    (proj / "draft.txt").write_text("uncommitted")
    phone.die()
    assert len(held_lines(env, capsys)) == 1 and env.runs(proj) == []


@pytest.mark.parametrize("where", ["the main checkout of a project listed elsewhere", "a listed project folder"])
def test_no_main_checkout_and_no_listed_folder_is_worked_in(env, capsys, phones, where):
    proj = env.project("p", opened("R1"))
    other = linked(proj, "linked", "integration")
    tree = proj if where.startswith("the main") else other
    listed(env, *([other] if tree == proj else [proj, other]))
    phone = phones(proj, tree=tree)
    phone.die()
    lines = held_lines(env, capsys)
    listed(env, proj)
    assert at_work_in(env.runs(proj), tree) == [] and lines


def test_a_worktree_that_moved_to_another_branch_is_not_worked_in(env, capsys, phones):
    proj = env.project("p", opened("R1"))
    phone = phones(proj)
    phone.die()
    git(phone.tree, "checkout", "-q", "-b", "user/other-work")
    (phone.tree / "draft.txt").write_text("uncommitted")
    assert len(held_lines(env, capsys)) == 1 and env.runs(proj) == []


@pytest.mark.parametrize("report", ["MERGED abc1234\n", None])
def test_a_continuation_is_not_started_again_once_its_worktree_moved(env, capsys, phones, report):
    proj = env.project("p", opened("R1"))
    phone = phones(proj)
    phone.die()
    [first] = ticks(env, capsys, proj, 1)
    if report:
        end(first, report)  # it finished: the pick would start it again
    else:
        os.killpg(first["pid"], signal.SIGKILL)  # it crashed: the watch tick would resume it
        assert gone(first["pid"])
    git(phone.tree, "checkout", "-q", "-b", "user/other-work")
    windows = (env.tmp / "tmux-log").read_text().count("new-window")
    assert len(held_lines(env, capsys)) == 1
    assert (env.tmp / "tmux-log").read_text().count("new-window") == windows
    assert [r["status"] for r in env.runs(proj)] == ["held"]


DAYS = 2 * 86400


def age(phone, claim=DAYS, record=DAYS, transcript=DAYS, **mark):
    """Set how long ago each sign of life of the session was. Only while its claim lives."""
    path = phone.project / ".scratch" / "orchkit" / "claims" / f"{phone.ident}.json"
    data = json.loads(path.read_text())
    path.write_text(json.dumps({**data, "ts": data["ts"] - claim}))
    phone.write(started=int(paths.now()) - record, **mark)
    log = paths.home() / ".claude" / "projects" / "x" / f"{phone.session}.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(json.dumps({"type": "user"}) + "\n")
    os.utime(log, (paths.now() - transcript,) * 2)


@pytest.mark.parametrize("fresh", [None, "claim", "record", "transcript"])
def test_age_is_taken_from_the_last_sign_of_life(env, capsys, phones, fresh):
    proj = env.project("p", opened("R1"))
    phone = phones(proj)
    age(phone, **({fresh: 60} if fresh else {}))
    phone.die()
    lines = held_lines(env, capsys)
    if fresh:
        assert len(at_work_in(env.runs(proj), phone.tree)) == 1 and lines == []
    else:
        assert env.runs(proj) == [] and len(lines) == 1 and "24 h" in lines[0]


def test_an_old_limit_mark_holds_no_start_back_and_is_not_continued(env, capsys, phones, probe):
    proj = env.project("p", opened("R1", "R2"), touches={"R1": "a/", "R2": "b/"})
    phone = phones(proj)
    age(phone, limited=int(paths.now()) - DAYS)
    assert [r["plans"] for r in ticks(env, capsys, proj, 3)] == [["R2"]] and probe.calls == 0


@pytest.mark.parametrize("kind", [{"entrypoint": "sdk-cli"}, {"remote_control": False}])
def test_a_headless_or_terminal_session_is_not_continued(env, capsys, phones, kind):
    proj = env.project("p", opened("R1"))
    phone = phones(proj)
    phone.write(**kind)
    phone.die()
    runs = ticks(env, capsys, proj)
    assert at_work_in(runs, phone.tree) == [] and not [r for r in runs if "continues" in r]


def test_a_session_another_starter_admitted_is_not_continued_at_a_limit(env, capsys, phones, probe):
    proj = env.project("p", opened("R1"))
    phone = phones(proj)
    assert gate.seat("lane", lambda: (phone.proc.pid, paths.start_ticks(phone.proc.pid))) is None
    limited(phone)
    probe.answer = True
    assert ticks(env, capsys, proj) == [] and "limited" in phone.read()


@pytest.mark.parametrize("starter", [False, True])
def test_the_claim_keeps_what_the_session_was_when_its_record_is_gone(env, capsys, phones, monkeypatch, starter):
    proj = env.project("p", opened("R1"), plans={"R1": plan("R1", 2)})
    phone = phones(proj)
    if starter:
        assert gate.seat("lane", lambda: (phone.proc.pid, paths.start_ticks(phone.proc.pid))) is None
    with monkeypatch.context() as theirs:
        act_as(theirs, {"cwd": str(phone.tree), "session_id": phone.session})
        theirs.setenv("CLAUDE_PID", str(phone.proc.pid))
        code, out = orch(capsys, "progress", "doing", "R1")
        assert code == 0, out
    phone.record.unlink()  # another session's start prunes a dead one
    phone.die()
    assert len(at_work_in(ticks(env, capsys, proj), phone.tree)) == (0 if starter else 1)


def test_the_second_plan_of_one_session_waits_for_its_worktree(env, capsys, phones):
    proj = env.project("p", opened("R1", "R2"), touches={"R1": "a/", "R2": "b/"})
    phone = phones(proj)
    assert progress_claims.claim_for({"state_dir": proj / ".scratch" / "orchkit"}, phone.tree, "R2", phone.proc.pid,
                                     paths.start_ticks(phone.proc.pid), phone.session)
    age(phone, claim=0, record=60, transcript=60)
    other = proj / ".scratch" / "orchkit" / "claims" / "R2.json"
    other.write_text(json.dumps({**json.loads(other.read_text()), "ts": paths.now() - 100}))  # made before R1's
    phone.die()
    [first] = ticks(env, capsys, proj, 3)
    assert (first["plans"], first["cwd"]) == (["R1"], str(phone.tree))
    end(first)
    [_one, again] = ticks(env, capsys, proj, 1)
    end(again)
    runs = ticks(env, capsys, proj, 1)  # R1 is held and looked at once; R2 waits for that session too
    [triage] = triages(env, proj)
    assert not [r for r in runs if r.get("plans") == ["R2"]]
    end(triage)
    runs = ticks(env, capsys, proj, 3)  # its worktree is free for R2
    assert [r["cwd"] for r in runs if r.get("plans") == ["R2"]] == [str(phone.tree)]


def test_a_reused_pid_does_not_block_the_continuation(env, capsys, phones):
    proj = env.project("p", opened("R1"))
    phone = phones(proj)
    phone.die()
    other = subprocess.Popen(["sleep", "60"], start_new_session=True)
    try:
        phone.write(pid=other.pid)
        os.utime(phone.record, (paths.now() - 3600,) * 2)  # written before that process started
        assert len(at_work_in(ticks(env, capsys, proj), phone.tree)) == 1
    finally:
        other.kill()
        other.wait()


def test_a_session_cleared_before_the_limit_is_still_known_by_its_process(env, capsys, phones, probe):
    proj = env.project("p", opened("R1", "R2"), touches={"R1": "a/", "R2": "b/"})
    phone = phones(proj)
    claimed_by = phone.session
    phone.record.unlink()
    phone.session = str(uuid.uuid4())  # `/clear`: the same process, a new id
    limited(phone)
    assert ticks(env, capsys, proj) == [] and env.claims(proj)["R1"]["session"] == claimed_by
    probe.answer = True
    probe.again()
    [run] = [r for r in ticks(env, capsys, proj, 3) if r["plans"] == ["R1"]]
    assert run["cwd"] == str(phone.tree) and "limited" not in phone.read()


@pytest.mark.parametrize("change", ["the mark goes", "the session is back", "the worktree moves"])
def test_it_is_looked_at_again_before_the_start(env, capsys, phones, probe, monkeypatch, change):
    proj = env.project("p", opened("R1"))
    phone = phones(proj)
    other = subprocess.Popen(["sleep", "60"], start_new_session=True)
    prepare = foreman_job.prepare_continuation

    def meanwhile(*args):
        job = prepare(*args)
        if change == "the mark goes":
            phone.write()
        elif change == "the session is back":
            phone.write(pid=other.pid)
        else:
            git(phone.tree, "checkout", "-q", "-b", "user/other-work")
        return job

    try:
        if change == "the mark goes":
            limited(phone)
            probe.answer = True
        else:
            phone.die()
        monkeypatch.setattr(foreman_job, "prepare_continuation", meanwhile)
        assert ticks(env, capsys, proj, 1) == []
    finally:
        other.kill()
        other.wait()


@pytest.mark.parametrize("why", ["the same session in another process", "another session in its worktree"])
def test_nothing_starts_while_a_session_may_still_be_at_work(env, capsys, phones, why):
    proj = env.project("p", opened("R1", "R2"), touches={"R1": "a/", "R2": "a/"})
    phone = phones(proj)
    phone.die()
    other = subprocess.Popen(["sleep", "60"], start_new_session=True)
    try:
        if why == "the same session in another process":  # resumed: the record names the new process
            phone.write(pid=other.pid)
        else:  # a record and no claim: only `_beside` can see it
            elsewhere = Bare(phone.tree / "docs")
        runs = ticks(env, capsys, proj, 3)
        assert not [r for r in runs if "R1" in r["plans"]]
        if why == "the same session in another process":
            assert runs == []  # R2 is on the same paths as the plan that session may be working on
        else:
            elsewhere.die()
    finally:
        other.kill()
        other.wait()


def test_a_claim_made_outside_a_claude_session_is_not_continued(env, capsys, phones):
    proj = env.project("p", opened("R1"))
    phone = phones(proj, session="")
    phone.die()
    [run] = ticks(env, capsys, proj)
    assert run["cwd"] != str(phone.tree) and "continues" not in run


def test_a_claim_whose_worktree_is_gone_is_said_once_and_never_rebuilt(env, capsys, phones):
    proj = env.project("p", opened("R1"))
    phone = phones(proj)
    phone.die()
    git(proj, "worktree", "remove", "--force", str(phone.tree))
    before = branches(proj)
    lines = told(env.tick(capsys)[1]) + told(env.tick(capsys)[1])
    assert len(lines) == 1 and lines[0].startswith("HELD p R1 ")
    assert env.runs(proj) == [] and branches(proj) == before


def test_a_moved_project_checkout_is_not_worked_in(env, capsys, phones):
    proj = env.project("p", opened("R1"))
    phone = phones(proj, tree=proj)
    phone.die()
    git(proj, "checkout", "-q", "-b", "other")
    assert told(env.tick(capsys)[1])[0].startswith("HELD p R1 ")
    assert env.runs(proj) == []


def test_a_paused_foreman_continues_nothing(env, capsys, phones):
    proj = env.project("p", opened("R1"))
    phones(proj).die()
    assert cli.main(["super", "pause-all"]) == 0
    assert ticks(env, capsys, proj) == []


@pytest.fixture
def probe(monkeypatch):
    """The reset check: `answer` says whether the limit is over; `again` lets the next pass ask."""
    class Probe:
        answer, calls = False, 0

        def __call__(self, _claude_bin):
            self.calls += 1
            return self.answer

        def again(self):
            marker = foreman.lock_path().with_name("foreman-limit.json")
            data = json.loads(marker.read_text())
            marker.write_text(json.dumps({**data, "probed": 0}))

    fake = Probe()
    monkeypatch.setattr(foreman_limit, "probe", fake)
    return fake


def limited(phone) -> int:
    mark = int(paths.now()) - 10
    phone.write(limited=mark)
    return mark


def test_a_limited_session_is_continued_once_after_the_reset(env, capsys, phones, probe):
    proj = env.project("p", opened("R1", "R2"), touches={"R1": "a/", "R2": "b/"})
    phone = phones(proj)
    limited(phone)
    assert ticks(env, capsys, proj) == []  # at the limit nothing starts, R2 neither
    assert probe.calls == 1 and env.claims(proj)["R1"]["session"] == phone.session
    probe.answer = True
    probe.again()
    runs = ticks(env, capsys, proj, 3)
    [run] = [r for r in runs if r["plans"] == ["R1"]]
    assert run["cwd"] == str(phone.tree) and paths.pid_alive(phone.proc.pid)
    assert env.claims(proj)["R1"]["session"] == run["session_id"]
    assert "limited" not in phone.read()


def test_a_mark_removed_before_the_reset_leaves_the_session_alone(env, capsys, phones, probe):
    proj = env.project("p", opened("R1"))
    phone = phones(proj)
    limited(phone)
    assert ticks(env, capsys, proj) == []
    phone.write()  # the user wrote in the old session
    probe.answer = True
    probe.again()
    assert ticks(env, capsys, proj, 3) == []
    assert env.claims(proj)["R1"]["session"] == phone.session


def test_a_session_whose_transcript_went_on_after_the_limit_is_left_alone(env, capsys, phones, probe):
    proj = env.project("p", opened("R1"))
    phone = phones(proj)
    limited(phone)
    transcript = paths.home() / ".claude" / "projects" / "x" / f"{phone.session}.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text(json.dumps({"type": "assistant"}) + "\n")
    probe.answer = True
    assert ticks(env, capsys, proj, 3) == []


def test_a_continuation_that_cannot_start_keeps_the_claim_and_is_tried_again(env, capsys, phones, probe, monkeypatch):
    proj = env.project("p", opened("R1"))
    phone = phones(proj)
    mark = limited(phone)
    probe.answer = True
    monkeypatch.setenv("FAKE_TMUX_RC", "1")
    assert env.tick(capsys)[0] != 0
    assert env.runs(proj) == [] and phone.read()["limited"] == mark
    monkeypatch.delenv("FAKE_TMUX_RC")
    [run] = ticks(env, capsys, proj, 2)
    assert run["cwd"] == str(phone.tree)


def test_a_limited_session_that_died_waits_for_the_reset(env, capsys, phones, probe):
    proj = env.project("p", opened("R1"))
    phone = phones(proj)
    limited(phone)
    phone.die()
    assert ticks(env, capsys, proj) == []
    probe.answer = True
    probe.again()
    [run] = ticks(env, capsys, proj)
    assert run["cwd"] == str(phone.tree)


def test_a_foreman_runs_own_record_is_not_continued(env, capsys, probe):
    proj = env.project("p", opened("R1"))
    [run] = ticks(env, capsys, proj, 1)
    record = paths.home() / ".local" / "state" / "claude-sessions" / f"{run['session_id']}.json"
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps({"id": run["session_id"], "pid": run["pid"], "cwd": run["cwd"], "entrypoint": "cli",
                                  "phone": False, "remote_control": True, "started": 1, "limited": 2}))
    probe.answer = True
    assert len(ticks(env, capsys, proj, 2)) == 1  # one session, as before


# One eligibility check at the launch point: a restart or a resume of a continuation passes it too.


def windows(env) -> int:
    log = (env.tmp / "tmux-log").read_text()
    return log.count("new-window\0") + log.count("new-session\0")


def limit_hit_in(run):
    path = paths.home() / ".claude" / "projects" / "x" / f"{run['session_id']}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"type": "assistant", "apiError": "usage_limit_reached",
                                "timestamp": datetime.now(timezone.utc).isoformat()}) + "\n")


def kill(run):
    os.killpg(run["pid"], signal.SIGKILL)
    assert gone(run["pid"])


PATHS = ["crash", "done-restart", "limit resume", "queued drain", "resume-all"]


def interrupted(env, capsys, proj, path, probe):
    """A first continuation run, left where `path` would start or resume it: the returned call lets that happen."""
    phone_runs = ticks(env, capsys, proj, 1)
    [first] = phone_runs
    seat = None
    if path == "done-restart":
        end(first)
    elif path == "limit resume":
        limit_hit_in(first)
        kill(first)
        probe.answer = True
    elif path == "crash":
        kill(first)
    else:
        kill(first)
        if path == "queued drain":
            env.limits(max_sessions=1)
            seat = subprocess.Popen(["sleep", "60"], start_new_session=True)
            assert gate.seat("lane", lambda: (seat.pid, paths.start_ticks(seat.pid))) is None
        else:
            assert cli.main(["super", "pause-all"]) == 0
        ticks(env, capsys, proj, 1)
        assert env.runs(proj)[-1]["status"] == "queued"
        if seat:
            seat.kill()
            seat.wait()
            env.limits(max_sessions=10)

    def go():
        if path == "resume-all":
            os.chdir(proj)
            assert cli.main(["super", "resume-all"]) == 0
        ticks(env, capsys, proj, 3)

    return go


@pytest.mark.parametrize("who", ["the original session", "another session"])
@pytest.mark.parametrize("path", PATHS)
def test_no_start_or_resume_beside_a_session_in_the_worktree(env, capsys, phones, probe, path, who):
    proj = env.project("p", opened("R1"))
    phone = phones(proj)
    phone.die()
    go = interrupted(env, capsys, proj, path, probe)
    if who == "the original session":  # the user resumed it: the same id, a new process, no new claim
        phone.proc = subprocess.Popen(["sleep", "60"], start_new_session=True)
        phone.write()
        there = phone
    else:
        there = Bare(phone.tree)
    before = windows(env)
    try:
        go()
        assert windows(env) == before
    finally:
        there.die()
    if path == "limit resume":
        probe.again()
    ticks(env, capsys, proj, 3)  # it waited: once the session is gone it goes on
    assert windows(env) == before + 1
    assert env.runs(proj)[-1]["cwd"] == str(phone.tree)


@pytest.mark.parametrize("why", ["24 h", "branch"])
@pytest.mark.parametrize("path", PATHS)
def test_no_start_or_resume_of_a_stale_or_moved_continuation(env, capsys, phones, probe, monkeypatch, path, why):
    proj = env.project("p", opened("R1"))
    phone = phones(proj)
    phone.die()
    go = interrupted(env, capsys, proj, path, probe)
    if why == "24 h":
        real = paths.now
        monkeypatch.setattr(paths, "now", lambda: real() + 3 * 86400)
    else:
        git(phone.tree, "checkout", "-q", "-b", "user/other-work")
    before = windows(env)
    go()
    last = [r for r in env.runs(proj) if r.get("plans")][-1]
    assert windows(env) == before and last["status"] == "held"
    assert ("24 h" if why == "24 h" else "branch") in last["reason"]


def test_a_session_opened_during_the_fetch_stops_the_first_start(env, capsys, phones, monkeypatch):
    proj = env.project("p", opened("R1"))
    phone = phones(proj)
    phone.die()
    prepare, there = foreman_job.prepare_continuation, []

    def meanwhile(*args):
        job = prepare(*args)
        if not there:
            there.append(Bare(phone.tree))
        return job

    monkeypatch.setattr(foreman_job, "prepare_continuation", meanwhile)
    try:
        assert ticks(env, capsys, proj, 2) == []
    finally:
        there[0].die()
    assert len(at_work_in(ticks(env, capsys, proj), phone.tree)) == 1


def test_the_session_left_open_at_a_limit_blocks_a_restart_only_once_it_went_on(env, capsys, phones, probe):
    proj = env.project("p", opened("R1"))
    phone = phones(proj)
    limited(phone)
    probe.answer = True
    [first] = ticks(env, capsys, proj, 1)
    kill(first)
    before = windows(env)
    ticks(env, capsys, proj, 2)  # left open and idle: the continuation is resumed
    assert windows(env) == before + 1
    log = paths.home() / ".claude" / "projects" / "x" / f"{phone.session}.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(json.dumps({"type": "user"}) + "\n")
    kill(env.runs(proj)[-1])
    ticks(env, capsys, proj, 3)
    assert windows(env) == before + 1


def test_nothing_is_typed_into_a_limited_continuation_beside_another_session(env, capsys, phones, probe, monkeypatch):
    proj = env.project("p", opened("R1"))
    phone = phones(proj)
    phone.die()
    [first] = ticks(env, capsys, proj, 1)
    pane = env.tmp / "pane"
    pane.write_text("done\n-----\n\u276f \n-----\n")
    monkeypatch.setenv("FAKE_TMUX_PANE", str(pane))
    limit_hit_in(first)
    probe.answer = True
    there = Bare(phone.tree)
    try:
        ticks(env, capsys, proj, 2)
        assert "send-keys\0" not in (env.tmp / "tmux-log").read_text()
    finally:
        there.die()
    probe.again()
    ticks(env, capsys, proj, 1)
    assert "send-keys\0" in (env.tmp / "tmux-log").read_text()


@pytest.mark.parametrize("state,continued", [("done 2026-12-01", True), ("waiting you", False)])
def test_a_dead_claim_on_a_plan_with_a_later_task_left_is_continued_unless_it_waits(env, capsys, phones, state, continued):
    text = (f"# R1\n\n## Tasks\n\n| ID | Task | Done when | Needs | State | Proof |\n|---|---|---|---|---|---|\n"
            f"| R1.1 | t | true | - | {state} | |\n| R1.2 | t (Later) | true | - | open | |\n")
    proj = env.project("p", opened("R1"), plans={"R1": text})
    phone = phones(proj)
    phone.die()
    runs = ticks(env, capsys, proj)
    assert bool(at_work_in(runs, phone.tree)) is continued
