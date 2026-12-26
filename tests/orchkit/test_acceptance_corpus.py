"""Acceptance corpus (R14): one fixture per historical stuck-task class, each run through the real check.

F1 blocked shell, F2 unterminated wait loop, F3 orphaned subagent, F8 runaway process, F11
cross-session conflict, the two trigger cases (a alpha shell blocked 3 h on a socket stdin, a
wait loop 28 h old on a finished producer), and a developer machine's known-good processes, which no
check may list. Fixtures only: a fake /proc, a fake `claude agents --json`, fake agent meta files.
"""

import json
import os
import subprocess
from pathlib import Path

import pytest

from orchkit import census, config, ladder, ledger, sweep
from orchkit.checks import blocked_shell, procs, runaway, sessions, stuck_waits, subagents, task_outputs

FIXTURES = Path(__file__).parent / "fixtures" / "corpus"
HOUR = 3600
SLUG_ALPHA = "-home-user-dev-tool-alpha"
SLUG_SUPER = "-home-user-dev-tool-beta-migrate"
SID_OWNER = "bde6aab3-1111-4222-8333-000000000001"
SID_BETA = "bde6aab3-1111-4222-8333-000000000002"
GB_KB = 1024 * 1024


def git(repo, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
                   cwd=repo, check=True, capture_output=True)


@pytest.fixture
def world(tree, tmp_path, monkeypatch):
    """The fake machine: `tree` (fake /proc, clock, HOME), a project, a session registry and task outputs."""
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal: 33554432 kB\nMemAvailable: 25165824 kB\n")
    monkeypatch.setenv("ORCHKIT_MEMINFO", str(meminfo))
    cfg = config.defaults()
    cfg["sweep"]["idle"] = "none"
    cfg["sweep"]["long_jobs"] = []
    cfg["sweep"]["task_outputs"] = str(tmp_path / "claude-1000" / "*" / "*" / "tasks" / "b*.output")
    stub = tmp_path / "claude-stub"
    cfg["supervisor"]["claude_bin"] = str(stub)
    pauses = []

    class World:
        pass

    w = World()
    w.tree, w.tmp, w.cfg, w.records, w.pauses = tree, tmp_path, cfg, [], pauses
    w.on_pause = lambda: None
    w.project = tmp_path / "alpha"
    (w.project / ".git").mkdir(parents=True)
    w.repo = w.project
    w.state = tmp_path / "state"
    w.state.mkdir()
    w.ctx = {"cfg": cfg, "repo_root": w.repo, "state_dir": w.state, "meta": {}, "remaining": lambda: 100.0}

    def pause(_seconds):
        pauses.append(1)
        w.on_pause()

    monkeypatch.setattr(blocked_shell, "_pause", pause)

    def publish():
        out = tmp_path / "agents-out.json"
        out.write_text(json.dumps(w.records))
        stub.write_text(f"#!/bin/sh\ncat {out}\n")
        stub.chmod(0o755)

    def session(pid, name, sid, project=None, kind="interactive", status="busy", age_s=5 * HOUR):
        tree.add(pid, argv=("claude",), age_s=age_s, cwd=project or w.project)
        w.records.append({"pid": pid, "cwd": str(project or w.project), "kind": kind, "sessionId": sid,
                          "name": name, "status": status})
        publish()
        return pid

    def output(slug, sid, task, text="", age_s=3 * HOUR, uid=1000):
        path = tmp_path / f"claude-{uid}" / slug / sid / "tasks" / f"{task}.output"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        os.utime(path, (tree.now - age_s, tree.now - age_s))
        return str(path)

    w.session, w.output, w.publish = session, output, publish
    publish()
    return w


def environ_of(owner_pid, sid):
    return {"CLAUDE_PID": str(owner_pid), "CLAUDE_CODE_SESSION_ID": sid, "CLAUDE_CODE_MESSAGING_TOKEN": "never-read"}


def entity_key(ent):
    return ledger.entity_key(ent.ident, ent.proc_start, ent.cls)


def blocked_shell_at(world, pid, argv, out, owner, sid, age_s=3 * HOUR, project=None):
    """A harness shell on a task output whose only leaf is a `cat` blocked on a socket stdin, zero ticks."""
    world.tree.add(pid, ppid=owner, argv=argv, age_s=age_s, fds={1: out, 2: out}, cwd=project or world.project,
                   environ=environ_of(owner, sid))
    world.tree.add(pid + 1, ppid=pid, argv=("cat",), age_s=age_s, wchan="unix_stream_read_generic",
                   fds={0: "socket:[7]"}, cwd=project or world.project)


# F1

def test_F1_blocked_stdin_shell(world):
    owner = world.session(4101, "alpha-ci", SID_OWNER)
    out = world.output(SLUG_ALPHA, SID_OWNER, "b2k8j4m1x", "writing payload\n")
    blocked_shell_at(world, 100, ("bash", "-c", "source /home/user/.claude/shell-snapshots/snapshot-bash-1.sh && "
                                  "cat > /tmp/payload.json <<EOF\n{\"a\": 1}\n"), out, owner, SID_OWNER)
    got = blocked_shell.run(world.ctx)
    assert list(got) == ["100"] and "blocked on cat stdin" in got["100"].shown
    ent = got["100"].entity
    assert (ent.cls, ent.ident, ent.proc_start) == ("F1", 100, world.tree.start_ticks(100))
    assert ent.age_s == 3 * HOUR
    att = ent.attribution
    assert (att.session_name, att.project, att.output, att.owner_pid) == ("alpha-ci", str(world.project), out, owner)
    assert len(world.pauses) == 1  # one sample gap for the whole sweep


def test_trigger_alpha_shell(world):
    world.cfg["sweep"]["ignore_procs"] = ["bash", "claude", "node", "systemd"]  # the vendored alpha config
    owner = world.session(4101, "alpha-ci", SID_OWNER)
    out = world.output(SLUG_ALPHA, SID_OWNER, "b7h49n5kb", "running trigger\n")
    wrapper = ("source /home/user/.claude/shell-snapshots/snapshot-bash-1.sh 2>/dev/null || true && "
               "eval 'run=$(cat) && echo \"$run\"' < /dev/null && pwd -P >| /tmp/claude-1a2b-cwd")
    blocked_shell_at(world, 3642342, ("bash", "-c", wrapper), out, owner, SID_OWNER)
    got = blocked_shell.run(world.ctx)  # ignore_procs never reaches this check (R3)
    assert list(got) == ["3642342"]
    att = got["3642342"].entity.attribution
    assert (att.session_name, att.project, att.output) == ("alpha-ci", str(world.project), out)
    assert "3h00m blocked on cat stdin" in got["3642342"].shown
    # the age-only check no longer hides a shell that belongs to a live session
    listed = procs.run(world.ctx)
    assert "3642342" in listed and "owner alpha-ci" in listed["3642342"].shown


# F2

def test_F2_unterminated_wait_loops(world):
    owner = world.session(4101, "alpha-ci", SID_OWNER)
    env = environ_of(owner, SID_OWNER)
    shapes = {
        200: "until grep -qE 'passed|failed|error' /tmp/claude-1000/x/y/tasks/b1.output; do sleep 5; done",
        201: "while ! pgrep -f \"node --test\" >/dev/null; do sleep 2; done",
        202: "pgrep -f 'vitest run' >/dev/null && echo up",  # the pattern is in this shell's own command line
    }
    for pid, text in shapes.items():
        world.tree.add(pid, ppid=owner, argv=("bash", "-c", text), age_s=2 * HOUR, environ=env, cwd=world.project)
    got = stuck_waits.run(world.ctx)
    assert sorted(got) == ["200", "201", "202"]
    for pid in ("200", "201", "202"):
        ent = got[pid].entity
        assert ent.cls == "F2" and ent.ident == int(pid) and ent.age_s == 2 * HOUR
        assert (ent.attribution.session_name, ent.attribution.project) == ("alpha-ci", str(world.project))
        assert got[pid].shown.startswith("2h00m ")


def test_trigger_28h_wait_on_finished_producer(world):
    owner = world.session(4101, "beta-1c", SID_OWNER, project=world.project)
    finished = world.output(SLUG_SUPER, SID_OWNER, "b9iacileu", "tests failed\n[exited with code 2]\n", age_s=28 * HOUR)
    held = world.output(SLUG_SUPER, SID_OWNER, "bpq0ovpqw", "waiting\n", age_s=28 * HOUR)
    text = f"until grep -qE 'passed|failed|error' {finished}; do sleep 5; done"
    world.tree.add(709575, ppid=owner, argv=("bash", "-c", text), age_s=28 * HOUR, fds={1: held, 2: held},
                   environ=environ_of(owner, SID_OWNER), cwd=world.project)
    sub = world.tree.home / ".claude" / "projects" / SLUG_SUPER / SID_OWNER / "subagents"
    sub.mkdir(parents=True)
    (sub / "agent-launch1.jsonl").write_text(
        json.dumps({"timestamp": "2026-11-15T17:52:00.000Z", "msg": "started bpq0ovpqw"}) + "\n")
    (sub / "agent-launch1.meta.json").write_text(json.dumps({"spawnDepth": 2, "finished": True, "parentAgentId": "p0"}))
    got = stuck_waits.run(world.ctx)
    assert list(got) == ["709575"]
    assert "producer finished" in got["709575"].shown and got["709575"].shown.startswith("28h00m ")
    ent = got["709575"].entity
    assert ent.attribution.launcher_finished is True and ent.attribution.launcher_agent == "launch1"
    key = entity_key(ent)
    ledger.append({"kind": "seen", "key": key, "cls": "F2", "project": ent.attribution.project, "check": "stuck_waits",
                   "first_seen": world.tree.now, "at": world.tree.now, "age_s": ent.age_s, "command": ent.command})
    entities = {key: ("stuck_waits", "709575", got["709575"], ent)}
    acts = ladder.plan(entities, ledger.load(), census.sessions(world.ctx), ent.attribution.project,
                       world.tree.now, world.cfg)
    assert [a.kind for a in acts] == ["operator"] and acts[0].command == "kill -TERM 709575"
    assert not [a for a in acts if a.kind == "relay"]


# F3

def test_F3_orphan_subagent(world):
    owner = world.session(4101, "alpha-ci", SID_OWNER)
    folder = world.tree.home / ".claude" / "projects" / SLUG_ALPHA / SID_OWNER / "subagents"
    folder.mkdir(parents=True)
    for agent, meta, age in (("a4f0b2", {"spawnDepth": 1, "finished": True}, 4 * HOUR),
                             ("a666c1", {"spawnDepth": 2, "parentAgentId": "a4f0b2"}, 0),
                             ("a777d2", {"spawnDepth": 1}, 0)):  # a depth-1 child of the session is never flagged
        path = folder / f"agent-{agent}.meta.json"
        path.write_text(json.dumps(meta))
        os.utime(path, (world.tree.now - age, world.tree.now - age))
    got = subagents.run(world.ctx)
    assert list(got) == ["a666c1"]
    ent = got["a666c1"].entity
    assert (ent.cls, ent.ident, ent.age_s) == ("F3", "a666c1", 4 * HOUR)
    att = ent.attribution
    assert (att.session_name, att.project, att.owner_pid, att.parent_agent) == (
        "alpha-ci", str(world.project), owner, "a4f0b2")


def test_F3_stopped_by_user_agent_is_not_an_orphan(world):
    """The live meta key `stoppedByUser: true` marks an agent the operator stopped on purpose."""
    world.session(4101, "alpha-ci", SID_OWNER)
    folder = world.tree.home / ".claude" / "projects" / SLUG_ALPHA / SID_OWNER / "subagents"
    folder.mkdir(parents=True)
    for agent, meta in (("a4f0b2", {"spawnDepth": 1, "finished": True}),
                        ("a666c1", {"spawnDepth": 2, "parentAgentId": "a4f0b2", "stoppedByUser": True}),
                        ("a666c2", {"spawnDepth": 2, "parentAgentId": "a4f0b2"})):
        path = folder / f"agent-{agent}.meta.json"
        path.write_text(json.dumps(meta))
        os.utime(path, (world.tree.now - 4 * HOUR, world.tree.now - 4 * HOUR))
    assert list(subagents.run(world.ctx)) == ["a666c2"]


# F8

def test_F8_runaway_node(world):
    world.cfg["sweep"]["ignore_procs"] = ["node"]
    owner = world.session(4101, "alpha-ci", SID_OWNER)
    world.tree.add(6001, ppid=owner, argv=("node", "--test", "tests/"), age_s=60, rss_kb=int(19.8 * GB_KB),
                   environ=environ_of(owner, SID_OWNER), cwd=world.project)
    world.tree.add(6002, ppid=owner, argv=("node", "server.js"), age_s=60, rss_kb=2 * GB_KB,
                   environ=environ_of(owner, SID_OWNER))
    got = runaway.run(world.ctx)
    assert list(got) == ["6001"]  # at any age, and `ignore_procs` does not hide a harness child
    ent = got["6001"].entity
    assert (ent.cls, ent.ident, ent.age_s) == ("F8", 6001, 60)
    assert "19GB rss" in got["6001"].shown and "owner alpha-ci" in got["6001"].shown
    assert ent.attribution.owner_pid == owner


# F11

def test_F11_cross_session(world, capsys):
    """The F2 finding owned by project B, seen from project A, then from B."""
    proj_a, proj_b = world.tmp / "proj-a", world.tmp / "proj-b"
    for repo in (proj_a, proj_b):
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        (repo / "f").write_text("1")
        git(repo, "add", "f")
        git(repo, "commit", "-q", "-m", "first")
    world.session(4101, "alpha", SID_OWNER, project=proj_a)
    beta = world.session(4102, "beta", SID_BETA, project=proj_b)
    text = "until grep -qE 'passed|failed' /tmp/claude-1000/x/y/tasks/b9.output; do sleep 5; done"
    world.tree.add(10, ppid=beta, argv=("bash", "-c", text), age_s=28 * HOUR, environ=environ_of(beta, SID_BETA),
                   cwd=proj_b)

    def project_ctx(repo, name):
        state = world.tmp / f"state-{name}"
        state.mkdir()
        cfg = json.loads(json.dumps(world.cfg))
        cfg["project"]["state_dir"] = str(state)
        return {"cfg": cfg, "budget_s": 120, "repo_root": repo, "state_dir": state}

    def sweep_out(ctx, capsys):
        sweep.main([], ctx)
        return capsys.readouterr().out

    def seen():
        path = world.tmp / "ledger" / "findings.jsonl"
        return [json.loads(x) for x in path.read_text().splitlines() if json.loads(x)["kind"] == "seen"]

    ctx_a, ctx_b = project_ctx(proj_a, "a"), project_ctx(proj_b, "b")
    from_a = sweep_out(ctx_a, capsys)
    assert "+ stuck 10 " in from_a  # printed
    assert "RELAY" not in from_a and "OPERATOR" not in from_a and "BROKEN" not in from_a  # never relayed from A
    assert [r["project"] for r in seen()] == [str(proj_b)]
    assert "RELAY" not in sweep_out(ctx_a, capsys)
    from_b = sweep_out(ctx_b, capsys)
    relay = [x for x in from_b.splitlines() if x.startswith("RELAY 1 ")]
    assert len(relay) == 1 and " beta: ORCHKIT: [finding " in relay[0]
    assert len(seen()) == 1  # one `seen` across both projects


# known good

def known_good():
    return json.loads((FIXTURES / "known_good.json").read_text())


def load_known_good(world):
    spec = known_good()
    world.cfg["sweep"]["ignore_procs"] = spec["ignore_procs"]
    ticking = []
    for p in spec["processes"]:
        fds = {int(k): v for k, v in p.get("fds", {}).items()}
        if "output" in p:
            out = world.output(SLUG_ALPHA, SID_OWNER, p["output"].removesuffix(".output"), "tick\n", age_s=60)
            fds.update({1: out, 2: out})
        world.tree.add(p["pid"], ppid=p["ppid"], argv=tuple(p["argv"]), age_s=p["age_min"] * 60,
                       rss_kb=p.get("rss_mb", 0) * 1024, wchan=p.get("wchan", "0"), fds=fds or None,
                       cwd=world.project)
        if p.get("ticking"):
            ticking.append(p["pid"])
        if "session" in p:
            s = p["session"]
            world.records.append({"pid": p["pid"], "cwd": str(world.project), "kind": s["kind"],
                                  "sessionId": s["sid"], "name": s["name"], "status": s["status"]})
    world.publish()

    def tick():
        for pid in ticking:
            world.tree.set_cpu(pid, world.tree._stat[pid]["cpu"] + 50)

    world.on_pause = tick
    return spec


def test_known_good_stay_silent(world, capsys):
    spec = load_known_good(world)
    assert len(spec["processes"]) >= 18
    for _ in range(2):  # the sessions check needs two sweeps to call a session stalled
        for check in (procs, task_outputs, stuck_waits, blocked_shell, sessions, subagents, runaway):
            assert check.run(world.ctx) == {}, check.NAME
    assert len(world.pauses) >= 2  # blocked_shell did sample the ticking shells
    cfg = json.loads(json.dumps(world.cfg))
    state = world.tmp / "state-sweep"
    state.mkdir()
    cfg["project"]["state_dir"] = str(state)
    repo = world.tmp / "sweep-repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f").write_text("1")
    git(repo, "add", "f")
    git(repo, "commit", "-q", "-m", "first")
    code = sweep.main(["--full"], {"cfg": cfg, "budget_s": 120, "repo_root": repo, "state_dir": state})
    out = capsys.readouterr().out
    assert code in (0, 1), out
    for p in spec["processes"]:
        assert " ".join(p["argv"])[:40] not in out
    for word in ("RELAY", "OPERATOR", "STANDING", "BROKEN"):
        assert word not in out
