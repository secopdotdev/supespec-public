import json
import os
from pathlib import Path

import pytest

from orchkit import census, config

FIXTURES = Path(__file__).parent / "fixtures"
SECRET = "SECRETVALUE"
SID = "22222222-bbbb-4ccc-8ddd-000000000009"
SLUG = "-work-proj-a"


def make_ctx(claude_bin="claude"):
    return {"cfg": config.defaults(), "claude_bin": str(claude_bin), "remaining": lambda: 100.0}


def stub_claude(tmp_path, records=None, fail=False):
    """A claude stub that prints `records` (default: the agents.json fixture) or exits 1."""
    out = tmp_path / "agents-out.json"
    out.write_text(json.dumps(records) if records is not None else (FIXTURES / "agents.json").read_text())
    stub = tmp_path / "claude-stub"
    stub.write_text("#!/bin/sh\n" + ("exit 1\n" if fail else f"cat {out}\n"))
    stub.chmod(0o755)
    return stub


def agents_records():
    return json.loads((FIXTURES / "agents.json").read_text())


def add_sessions(tree, pids):
    for pid in pids:
        tree.add(pid, age_s=500, argv=("claude",))


def write_session_file(home, record, name=None):
    d = home / ".claude" / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    (d / (name or f"{record['pid']}.json")).write_text(json.dumps(record))


def test_sessions_from_agents_json(tree, tmp_path):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / "src").mkdir()
    plain = tmp_path / "plain"
    (plain / ".git").mkdir(parents=True)  # a project root of its own, so no .git above tmp_path (the checkout) is found
    recs = agents_records()
    recs[0]["cwd"] = str(repo / "src")
    recs[1]["cwd"] = str(plain)
    add_sessions(tree, [4101, 4102])  # 4103 is not live
    got = census.sessions(make_ctx(stub_claude(tmp_path, recs)))
    by_pid = {s.pid: s for s in got}
    assert sorted(by_pid) == [4101, 4102]
    a = by_pid[4101]
    assert a.name == "alpha" and a.kind == "interactive" and a.status == "busy"
    assert a.session_id == "11111111-aaaa-4bbb-8ccc-000000000001"
    assert a.proc_start == tree.start_ticks(4101)
    assert a.project == str(repo)
    assert by_pid[4102].project == str(plain)
    assert a.name_unique is True


def test_sessions_cached_in_ctx(tree, tmp_path):
    add_sessions(tree, [4101])
    ctx = make_ctx(stub_claude(tmp_path))
    first = census.sessions(ctx)
    assert census.sessions(ctx) is first
    assert "cache" in ctx


def test_failure_falls_back_to_session_files(tree, tmp_path):
    record = json.loads((FIXTURES / "session_record.json").read_text())
    add_sessions(tree, [4101])
    record["procStart"] = str(tree.start_ticks(4101))
    write_session_file(tree.home, record)
    # A .key file must never be read, even when it looks like a record for a live pid.
    other = dict(record, pid=4102, name="from-key-file")
    add_sessions(tree, [4102])
    other["procStart"] = str(tree.start_ticks(4102))
    write_session_file(tree.home, other, name="4102.abcdef.key")
    got = census.sessions(make_ctx(stub_claude(tmp_path, fail=True)))
    assert [s.pid for s in got] == [4101]
    s = got[0]
    assert s.name == "alpha" and s.socket_path == record["messagingSocketPath"]
    assert s.status_at == record["statusUpdatedAt"]
    assert s.proc_start == tree.start_ticks(4101)


def test_fallback_drops_dead_and_reused_pid(tree, tmp_path):
    base = json.loads((FIXTURES / "session_record.json").read_text())
    add_sessions(tree, [4101, 4102])
    live = dict(base, pid=4101, procStart=str(tree.start_ticks(4101)))
    reused = dict(base, pid=4102, name="reused", procStart=str(tree.start_ticks(4102) + 7))
    dead = dict(base, pid=4199, name="dead", procStart="5")  # no /proc/4199
    for rec in (live, reused, dead):
        write_session_file(tree.home, rec)
    got = census.sessions(make_ctx(stub_claude(tmp_path, fail=True)))
    assert [s.pid for s in got] == [4101]


def test_duplicate_names_marked(tree, tmp_path):
    add_sessions(tree, [4101, 4102, 4103])
    got = {s.pid: s for s in census.sessions(make_ctx(stub_claude(tmp_path)))}
    assert got[4101].name_unique is False and got[4103].name_unique is False
    assert got[4102].name_unique is True


def test_attribute_reads_only_two_environ_keys(tree, tmp_path, capsys, monkeypatch):
    add_sessions(tree, [4101])
    tree.add(
        5001, ppid=4101, age_s=100,
        environ={"CLAUDE_PID": "4101", "CLAUDE_CODE_SESSION_ID": "sess-x",
                 "CLAUDE_CODE_MESSAGING_TOKEN": SECRET, "OTHER": "value"})
    ctx = make_ctx(stub_claude(tmp_path))
    attr = census.attribute(5001, ctx)
    assert attr.origin_pid == 4101 and attr.origin_session_id == "sess-x"
    assert attr.owned() and attr.owner_pid == 4101 and attr.session_name == "alpha"
    assert census.origin_live(5001, ctx) is True
    shown = repr(attr) + repr(census.sessions(ctx)) + repr(census.fd_index(ctx)) + repr(ctx)
    assert SECRET not in shown and "OTHER" not in shown
    out = capsys.readouterr()
    assert SECRET not in out.out + out.err


def test_attribution_follows_output_fd(tree, tmp_path):
    add_sessions(tree, [4101])
    out = f"/tmp/claude-1000/{SLUG}/11111111-aaaa-4bbb-8ccc-000000000001/tasks/bq1w2e3r4.output"
    tree.add(5002, ppid=1, age_s=100, argv=("bash", "-c", "sleep 99"),
             fds={0: "/dev/null", 1: out, 2: "socket:[1]"})
    ctx = make_ctx(stub_claude(tmp_path))
    index = census.fd_index(ctx)
    assert index[out] == [5002] and index["socket:[1]"] == [5002]
    attr = census.attribute(5002, ctx)
    assert attr.output == out
    assert attr.owned() and attr.owner_pid == 4101 and attr.session_name == "alpha"
    assert attr.session_id == "11111111-aaaa-4bbb-8ccc-000000000001"
    assert attr.origin_pid is None and census.origin_live(5002, ctx) is False


def test_dead_claude_pid_is_not_owned(tree, tmp_path):
    add_sessions(tree, [4101])
    tree.add(5003, ppid=4101, age_s=100,
             environ={"CLAUDE_PID": "4999", "CLAUDE_CODE_SESSION_ID": "sess-dead"})
    ctx = make_ctx(stub_claude(tmp_path))
    attr = census.attribute(5003, ctx)
    assert attr.origin_pid == 4999
    assert attr.owned() is False and attr.owner_pid is None
    assert census.origin_live(5003, ctx) is False


def test_launcher_agent_from_transcripts(tree, tmp_path):
    add_sessions(tree, [4101])
    sid = "11111111-aaaa-4bbb-8ccc-000000000001"
    task = "bzz9yy8xx"
    out = f"/tmp/claude-1000/{SLUG}/{sid}/tasks/{task}.output"
    tree.add(5004, ppid=1, age_s=100, fds={1: out})
    sub = tree.home / ".claude" / "projects" / SLUG / sid / "subagents"
    sub.mkdir(parents=True)
    early = sub / "agent-a1.jsonl"
    late = sub / "agent-a2.jsonl"
    early.write_text(
        json.dumps({"timestamp": "2026-11-16T10:00:00.000Z", "msg": "nothing"}) + "\n"
        + json.dumps({"timestamp": "2026-11-16T10:00:05.000Z", "msg": f"started {task}"}) + "\n")
    late.write_text(json.dumps({"timestamp": "2026-11-16T11:00:00.000Z", "msg": f"read {task}"}) + "\n")
    (sub / "agent-a1.meta.json").write_text(
        json.dumps({"spawnDepth": 2, "finished": True, "parentAgentId": "a0"}))
    os.utime(early, (1, 1))  # a2 is newer, a1 holds the earliest timestamp
    attr = census.attribute(5004, make_ctx(stub_claude(tmp_path)))
    assert attr.launcher_agent == "a1"
    assert attr.spawn_depth == 2 and attr.launcher_finished is True and attr.parent_agent == "a0"
    meta = census.agent_meta(sub.parent, "a1")
    assert meta["spawnDepth"] == 2
    assert census.agent_meta(sub.parent, "a9") is None


def test_launcher_agent_absent_when_id_not_in_transcripts(tree, tmp_path):
    add_sessions(tree, [4101])
    sid = "11111111-aaaa-4bbb-8ccc-000000000001"
    tree.add(5005, age_s=100, fds={1: f"/tmp/claude-1000/{SLUG}/{sid}/tasks/bnone.output"})
    sub = tree.home / ".claude" / "projects" / SLUG / sid / "subagents"
    sub.mkdir(parents=True)
    (sub / "agent-a1.jsonl").write_text(json.dumps({"timestamp": "2026-11-16T10:00:00Z"}) + "\n")
    attr = census.attribute(5005, make_ctx(stub_claude(tmp_path)))
    assert attr.launcher_agent is None and attr.spawn_depth is None
    assert attr.parent_agent is None and attr.launcher_finished is None


def test_malformed_meta_and_vanished_proc_skipped(tree, tmp_path, monkeypatch):
    add_sessions(tree, [4101])
    sid = "11111111-aaaa-4bbb-8ccc-000000000001"
    task = "bmal1"
    tree.add(5006, age_s=100, fds={1: f"/tmp/claude-1000/{SLUG}/{sid}/tasks/{task}.output"})
    sub = tree.home / ".claude" / "projects" / SLUG / sid / "subagents"
    sub.mkdir(parents=True)
    (sub / "agent-a1.jsonl").write_text(json.dumps({"timestamp": "2026-11-16T10:00:00Z", "m": task}) + "\n")
    (sub / "agent-a1.meta.json").write_text("{not json")
    (sub / "agent-a2.meta.json").write_text("[1, 2]")
    assert census.agent_meta(sub.parent, "a1") is None
    assert census.agent_meta(sub.parent, "a2") is None
    ctx = make_ctx(stub_claude(tmp_path))
    attr = census.attribute(5006, ctx)
    assert attr.launcher_agent == "a1" and attr.spawn_depth is None and attr.launcher_finished is None
    # A /proc entry that vanished mid-read: an empty directory, an unreadable fd link, an absent pid.
    (tree.root / "5007").mkdir()
    (tree.root / "5007" / "fd").mkdir()
    (tree.root / "5007" / "fd" / "1").write_text("a regular file, not a link")
    tree.add(5008, age_s=1, fds={1: "/dev/null"})
    real_readlink = os.readlink

    def flaky(path, *a, **kw):
        if f"{os.sep}5008{os.sep}" in str(path):
            raise FileNotFoundError(path)
        return real_readlink(path, *a, **kw)

    monkeypatch.setattr(os, "readlink", flaky)
    index = census.fd_index(ctx)
    assert 5006 in sum(index.values(), []) and 5007 not in sum(index.values(), [])
    assert 5008 not in sum(index.values(), [])
    for pid in (5007, 5008, 9999):
        attr = census.attribute(pid, ctx)
        assert attr.owned() is False and attr.output is None
        assert census.origin_live(pid, ctx) is False


def test_reused_session_pid_is_not_the_origin(tree, tmp_path):
    # An orphan shell (age 1000 s) names claude pid 4101, now a NEW session (age 10 s): pid reuse.
    tree.add(4101, age_s=10, argv=("claude",))
    tree.add(5009, age_s=1000, environ={"CLAUDE_PID": "4101", "CLAUDE_CODE_SESSION_ID": "old"})
    ctx = make_ctx(stub_claude(tmp_path))
    assert [s.pid for s in census.sessions(ctx)] == [4101]
    attr = census.attribute(5009, ctx)
    assert census.origin_live(5009, ctx) is False
    assert attr.owned() is False and attr.owner_pid is None


def test_deleted_output_fd_is_still_attributed(tree, tmp_path):
    add_sessions(tree, [4101])
    out = f"/tmp/claude-1000/{SLUG}/11111111-aaaa-4bbb-8ccc-000000000001/tasks/bdel1.output"
    tree.add(5010, age_s=100, fds={1: out + " (deleted)"})
    attr = census.attribute(5010, make_ctx(stub_claude(tmp_path)))
    assert attr.output == out and attr.owner_pid == 4101


# A /proc entry that vanishes between two reads must never raise out of the census (each guard has its own test).

def vanish_start_ticks(monkeypatch, *pids):
    """paths.start_ticks raises FileNotFoundError for `pids` (the entry exited after its stat file was seen)."""
    from orchkit import paths

    real = paths.start_ticks

    def flaky(pid):
        if pid in pids:
            raise FileNotFoundError(pid)
        return real(pid)

    monkeypatch.setattr(paths, "start_ticks", flaky)


def test_a_session_that_vanishes_while_its_start_ticks_are_read_is_dropped_from_agents_json(tree, tmp_path, monkeypatch):
    add_sessions(tree, [4101, 4102])
    vanish_start_ticks(monkeypatch, 4101)
    got = census.sessions(make_ctx(stub_claude(tmp_path)))
    assert [s.pid for s in got] == [4102]


def test_a_session_that_vanishes_while_its_start_ticks_are_read_is_dropped_from_the_session_files(tree, tmp_path, monkeypatch):
    add_sessions(tree, [4101, 4102])
    for pid in (4101, 4102):
        write_session_file(tree.home, {"pid": pid, "procStart": tree.start_ticks(pid), "sessionId": f"s{pid}"})
    ctx = make_ctx(stub_claude(tmp_path, fail=True))
    assert [s.pid for s in census.sessions(dict(ctx))] == [4101, 4102]
    vanish_start_ticks(monkeypatch, 4101)
    assert [s.pid for s in census.sessions(dict(ctx))] == [4102]


def test_a_shell_that_vanishes_while_its_start_ticks_are_read_has_no_live_origin(tree, tmp_path, monkeypatch):
    tree.add(4101, age_s=1000, argv=("claude",))
    tree.add(5020, age_s=100, environ={"CLAUDE_PID": "4101", "CLAUDE_CODE_SESSION_ID": "s"})
    ctx = make_ctx(stub_claude(tmp_path, records=[]))
    assert census.origin_live(5020, ctx) is True
    vanish_start_ticks(monkeypatch, 5020)
    assert census.origin_live(5020, dict(ctx)) is False


def test_an_origin_that_vanishes_while_its_start_ticks_are_read_is_not_live(tree, tmp_path, monkeypatch):
    tree.add(4101, age_s=1000, argv=("claude",))
    tree.add(5020, age_s=100, environ={"CLAUDE_PID": "4101", "CLAUDE_CODE_SESSION_ID": "s"})
    ctx = make_ctx(stub_claude(tmp_path, records=[]))  # no listed session: the origin is read from /proc itself
    vanish_start_ticks(monkeypatch, 4101)
    assert census.origin_live(5020, ctx) is False


def test_a_process_whose_fd_directory_vanishes_is_left_out_of_the_fd_index(tree, tmp_path, monkeypatch):
    tree.add(5030, age_s=10, fds={1: "/dev/null"})
    tree.add(5031, age_s=10, fds={1: "/dev/null"})
    real = os.listdir

    def flaky(path="."):
        if f"{os.sep}5030{os.sep}" in str(path):
            raise FileNotFoundError(path)
        return real(path)

    monkeypatch.setattr(os, "listdir", flaky)
    assert census.fd_index(make_ctx(stub_claude(tmp_path)))["/dev/null"] == [5031]


@pytest.mark.parametrize("bad", [["acceptEdits"], {"mode": "x"}, [1, [2]], 7, True])
def test_a_non_string_permission_mode_is_unknown_not_a_crash(bad):
    assert census._mode({"permissionMode": bad}, {}) is None
    assert census._mode({"permissionMode": bad}, {"permissionMode": "default"}) == "default"
    assert census._mode({"permissionMode": "default"}, {"permissionMode": bad}) == "default"
    assert census._mode({"permissionMode": "default"}, {"permissionMode": "acceptEdits"}) == "conflict"


def make_worktree(tmp_path, gitdir_text=None, relative=False):
    main = tmp_path / "main"
    gitdir = main / ".git" / "worktrees" / "wt"
    gitdir.mkdir(parents=True)
    (gitdir / "commondir").write_text("../..\n")
    wt = tmp_path / "wt"
    (wt / "src").mkdir(parents=True)
    target = os.path.relpath(gitdir, wt) if relative else str(gitdir)
    (wt / ".git").write_text(gitdir_text if gitdir_text is not None else f"gitdir: {target}\n")
    return main, wt


def test_project_of_a_worktree_is_the_main_repo(tmp_path):
    main, wt = make_worktree(tmp_path)
    assert census._project(wt / "src") == str(main)
    main2, wt2 = make_worktree(tmp_path / "rel", relative=True)
    assert census._project(wt2) == str(main2)


def test_project_of_a_plain_repo_is_unchanged(tmp_path):
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    (tmp_path / "repo" / "a").mkdir()
    assert census._project(tmp_path / "repo" / "a") == str(tmp_path / "repo")


def test_project_with_a_malformed_git_file_falls_back(tmp_path):
    _, wt = make_worktree(tmp_path, gitdir_text="garbage\n")
    assert census._project(wt / "src") == str(wt)
    _, wt2 = make_worktree(tmp_path / "x", gitdir_text="gitdir: /nonexistent/zzz\n")
    assert census._project(wt2) == str(wt2)


def make_linked(tmp_path, common_name, commondir_text):
    """A worktree whose admin dir lives under `<tmp>/<common_name>/worktrees/wt`."""
    common = tmp_path / common_name
    gitdir = common / "worktrees" / "wt"
    gitdir.mkdir(parents=True)
    (gitdir / "commondir").write_text(commondir_text)
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / ".git").write_text(f"gitdir: {gitdir}\n")
    return wt


def test_project_of_a_bare_repo_worktree_is_the_worktree(tmp_path):
    wt = make_linked(tmp_path, "repo.git", "../..\n")
    assert census._project(wt) == str(wt)


def test_project_of_a_separate_git_dir_worktree_is_the_worktree(tmp_path):
    wt = make_linked(tmp_path, "gitdirs/main-abc", "../..\n")
    assert census._project(wt) == str(wt)


def test_project_of_a_common_dir_named_dot_git_is_its_parent_as_git_reports(tmp_path):
    # `git worktree list` itself names the parent of a `.git` common dir as the main worktree, whether it is a
    # checkout holding only `.git` (all work in worktrees) or a `--separate-git-dir=<x>/.git` target; git cannot
    # tell them apart, so neither does the census.
    wt = make_linked(tmp_path, "elsewhere/.git", "../..\n")
    assert census._project(wt) == str(tmp_path / "elsewhere")


def test_main_checkout_holding_only_dot_git_still_groups_its_worktree(tmp_path):
    main = tmp_path / "main"
    gitdir = main / ".git" / "worktrees" / "wt"
    gitdir.mkdir(parents=True)
    (gitdir / "commondir").write_text("../..\n")
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / ".git").write_text(f"gitdir: {gitdir}\n")
    assert census._project(wt) == str(main)


def test_project_with_a_non_standard_commondir_is_the_worktree(tmp_path):
    wt = make_linked(tmp_path, ".git", "../../../elsewhere\n")
    assert census._project(wt) == str(wt)
