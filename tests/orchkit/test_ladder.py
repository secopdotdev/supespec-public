import re
from pathlib import Path

from orchkit import census, config, ladder, ledger
from orchkit.checks import Entity

PROJECT = "/work/proj-a"
OWNER_SID = "sid-owner"
KEY = ledger.entity_key(10, 777, "F2")
NOW = 1_000_000
WINDOW = 60 * 60
OUTPUT = "/tmp/claude-1000/-work-proj-a/sid-owner/tasks/bk7x2.output"


def cfg():
    return config.defaults()


def session(pid, sid, name, kind="interactive", project=PROJECT, unique=True):
    return census.Session(pid=pid, proc_start=1, session_id=sid, name=name, cwd=project, kind=kind,
                          status="busy", waiting_for=None, status_at=None, socket_path=None,
                          project=project, name_unique=unique)


def entity(cls="F2", ident=10, finished=None, sid=OWNER_SID, name="alpha", project=PROJECT, output=OUTPUT):
    att = census.Attribution(project=project, session_name=name, session_id=sid, owner_pid=4101,
                             output=output, launcher_finished=finished)
    return Entity(cls, ident, 777, 2400.0, att, "bash -c 'until pgrep x; do sleep 5; done'")


def state(sent=None, ack=None, project=PROJECT, resolved=False, key=KEY):
    st = ledger.EntityState(key=key, cls="F2", project=project, first_seen=NOW - 3000)
    st.sent = {n: {"kind": "sent", "key": key, "step": n, "at": at} for n, at in (sent or {}).items()}
    st.ack, st.resolved = ack, resolved
    return {key: st}


def plan(ent=None, st=None, sessions=None, project=PROJECT, now=NOW):
    ent = ent or entity()
    entities = {KEY: ("stuck_waits", "10", "shown", ent)}
    sessions = [session(4101, OWNER_SID, "alpha")] if sessions is None else sessions
    return ladder.plan(entities, st if st is not None else state(), sessions, project, now, cfg())


def test_step1_once_to_owner_and_other_project_records_only():
    [act] = plan()
    assert (act.kind, act.step, act.key, act.to_name, act.to_session_id) == ("relay", 1, KEY, "alpha", OWNER_SID)
    assert plan(st=state(sent={1: NOW})) == []  # sent once, nothing more before the window
    assert plan(project="/work/proj-b") == []  # another project's sweep never relays


def test_step2_after_window_single_controller():
    sessions = [session(4101, OWNER_SID, "alpha"), session(4102, "sid-ctl", "ctl")]
    st = state(sent={1: NOW - WINDOW})
    [act] = plan(st=st, sessions=sessions)
    assert (act.kind, act.step, act.to_name, act.to_session_id) == ("relay", 2, "ctl", "sid-ctl")
    assert plan(st=state(sent={1: NOW - WINDOW + 1}), sessions=sessions) == []  # window not over
    assert plan(st=state(sent={1: NOW - WINDOW, 2: NOW}), sessions=sessions) == []  # step 2 sent once


def test_no_step2_with_two_controllers():
    sessions = [session(4101, OWNER_SID, "alpha"), session(4102, "sid-c1", "c1"), session(4103, "sid-c2", "c2")]
    assert plan(st=state(sent={1: NOW - WINDOW}), sessions=sessions) == []
    assert plan(st=state(sent={1: NOW - WINDOW}), sessions=[session(4101, OWNER_SID, "alpha")]) == []
    # a session of another project, or one that is not interactive, is no controller
    other = [session(4101, OWNER_SID, "alpha"), session(4102, "sid-x", "x", project="/work/proj-b"),
             session(4103, "sid-y", "y", kind="background")]
    assert plan(st=state(sent={1: NOW - WINDOW}), sessions=other) == []


def test_denied_ack_goes_to_operator_never_retries():
    sessions = [session(4101, OWNER_SID, "alpha"), session(4102, "sid-ctl", "ctl")]
    for sent in ({}, {1: NOW - 10 * WINDOW}, {1: NOW - 10 * WINDOW, 2: NOW - 5 * WINDOW}):
        acts = plan(st=state(sent=sent, ack="denied"), sessions=sessions)
        assert [(a.kind, a.step, a.command) for a in acts] == [("operator", 3, "kill -TERM 10")]
        assert acts[0].to_name == "proj-a/alpha"


def test_launcher_finished_goes_to_operator():
    acts = plan(ent=entity(finished=True))
    assert [(a.kind, a.step, a.command) for a in acts] == [("operator", 3, "kill -TERM 10")]
    acts = plan(ent=entity(cls="F3", ident="agent-9", finished=True))
    assert acts[0].command == "TaskStop agent-9"
    assert plan(ent=entity(finished=False))[0].kind == "relay"


def test_not_mine_ack_moves_to_step2():
    sessions = [session(4101, OWNER_SID, "alpha"), session(4102, "sid-ctl", "ctl")]
    [act] = plan(st=state(sent={1: NOW - 5}, ack="not-mine"), sessions=sessions)  # long before the window
    assert (act.kind, act.step, act.to_name) == ("relay", 2, "ctl")
    assert plan(st=state(sent={1: NOW - 5, 2: NOW}, ack="not-mine"), sessions=sessions) == []
    assert plan(st=state(sent={1: NOW}, ack="owned"), sessions=sessions) == []


def test_owned_ack_resolves_the_finding_and_stopped_is_not_accepted():
    sessions = [session(4101, OWNER_SID, "alpha"), session(4102, "sid-ctl", "ctl")]
    assert plan(st=state(sent={1: NOW}, ack="owned"), sessions=sessions) == []
    # the skip only bites when the launcher finished: without it the owned ack would fall through to a relay
    assert plan(ent=entity(finished=True), st=state(sent={1: NOW}, ack="owned"), sessions=sessions) == []
    assert plan(ent=entity(finished=True), st=state(sent={1: NOW}, ack="stopped"), sessions=sessions) != []
    assert ladder.ACK_RE.fullmatch(f"ORCHKIT-ACK {KEY} owned").group(2) == "owned"
    assert ladder.ACK_RE.search(f"ORCHKIT-ACK {KEY} stopped") is None
    assert ladder.ACK_OUTCOMES == ("owned", "not-mine", "denied")


def test_changed_or_duplicate_name_never_relays():
    cases = {
        "duplicate": [session(4101, OWNER_SID, "alpha", unique=False), session(4102, "sid-2", "alpha", unique=False)],
        "missing": [session(4101, OWNER_SID, None)],
        "changed": [session(4101, OWNER_SID, "renamed")],
        "name moved to another session": [session(4101, OWNER_SID, "alpha"), session(4102, "sid-2", "alpha")],
    }
    for label, sessions in cases.items():
        acts = plan(sessions=sessions)
        assert [a.kind for a in acts] == ["operator"], label
        assert acts[0].command is None and acts[0].step == 1, label
        assert "send by hand" in acts[0].text and ladder.PREFIX in acts[0].text, label
    # step 2 to a controller whose name is duplicated is by hand too
    sessions = [session(4101, OWNER_SID, "alpha"), session(4102, "sid-c1", "ctl", unique=False)]
    acts = plan(st=state(sent={1: NOW - WINDOW}), sessions=sessions)
    assert [(a.kind, a.step) for a in acts] == [("operator", 2)]


def test_dead_owner_never_relays():
    assert plan(sessions=[]) == []
    assert plan(sessions=[session(4102, "someone-else", "beta")]) == []
    assert plan(ent=entity(sid=None)) == []
    assert plan(st=state(resolved=True)) == []


def test_relay_text_has_prefix_key_ack_format():
    [act] = plan()
    text = act.text
    assert text.startswith(f"ORCHKIT: [finding {KEY}] step 1 class F2") and "\n" not in text
    for want in (KEY, "class F2", "pid 10", "age 40m", OUTPUT, "task bk7x2", "TaskStop bk7x2",
                 "kill only a pid you started", "Never retry a denied action"):
        assert want in text, want
    acks = {m.group(2) for m in ladder.ACK_RE.finditer(text.replace("`", " "))}
    assert acks == {"owned", "denied", "not-mine"}
    assert ladder.ACK_RE.fullmatch(f"ORCHKIT-ACK {KEY} denied").group(1) == KEY
    assert ladder.ACK_OUTCOMES == ("owned", "not-mine", "denied")


def test_relay_text_truncates_a_long_command():
    long = entity()
    long = Entity(long.cls, long.ident, long.proc_start, long.age_s, long.attribution, "x" * 500 + "\nsecond line")
    [act] = plan(ent=long)
    assert "\n" not in act.text and "x" * 200 not in act.text and "..." in act.text


def test_no_signal_calls_in_new_modules():
    base = Path(ladder.__file__).parent
    for name in ("ladder.py", "warn.py", "ledger.py", "census.py", "sweep.py", "deliver_socket.py"):
        text = (base / name).read_text()
        assert not re.search(r"os\.kill|killpg|\bsignal\.[a-zA-Z]|import signal", text), name


def test_denied_is_final_a_later_ack_never_reopens_a_relay(tmp_path):
    ledger.append({"kind": "seen", "key": KEY, "cls": "F2", "project": PROJECT, "first_seen": 1.0})
    for outcome in ("denied", "not-mine", "owned"):
        ledger.append({"kind": "ack", "key": KEY, "outcome": outcome}, once=True)
    st = ledger.load()
    assert st[KEY].ack == "denied"
    sessions = [session(4101, OWNER_SID, "alpha"), session(4102, "sid-ctl", "ctl")]
    for sent in ({1: NOW - 10 * WINDOW}, {}):
        acts = plan(st=st, sessions=sessions, ent=entity())
        assert [(a.kind, a.step) for a in acts] == [("operator", 3)]


def test_waited_output_is_not_a_task_to_stop():
    waited = Entity("F2", 40, 777, 100800.0, census.Attribution(
        project=PROJECT, session_name="alpha", session_id=OWNER_SID, owner_pid=4101,
        output="/tmp/t/tasks/bq1.output"), "bash -c 'until grep -q done /tmp/t/tasks/bq1.output; do sleep 5; done'")
    [act] = plan(ent=waited)
    assert "TaskStop bq1 if" not in act.text and "Stop the wait loop itself (shell pid 40)" in act.text
    assert "waits-on /tmp/t/tasks/bq1.output" in act.text and "task none" in act.text
    assert act.text.startswith(f"ORCHKIT: [finding {KEY}]") and f"ORCHKIT-ACK {KEY} denied" in act.text


def test_ack_re_rejects_a_longer_word():
    assert not ladder.ACK_RE.search("ORCHKIT-ACK k deniedX")
    assert ladder.ACK_RE.search("reply `ORCHKIT-ACK k denied` now")


def test_every_action_text_starts_with_the_finding_id():
    """Relay, by-hand operator and step-3 operator text all carry the ledger key a recipient can check."""
    head = f"ORCHKIT: [finding {KEY}]"
    sessions = [session(4101, OWNER_SID, "alpha"), session(4102, "sid-ctl", "ctl")]
    acts = [
        *plan(),  # step 1 relay
        *plan(st=state(sent={1: NOW - WINDOW}), sessions=sessions),  # step 2 relay
        *plan(sessions=[session(4101, OWNER_SID, "alpha"), session(4102, OWNER_SID, "alpha", unique=False)]),  # by hand
        *plan(st=state(ack="denied")),  # step 3, denied
        *plan(ent=entity(finished=True)),  # step 3, launcher finished
    ]
    assert [(a.kind, a.step) for a in acts] == [
        ("relay", 1), ("relay", 2), ("operator", 1), ("operator", 3), ("operator", 3)]
    for act in acts:
        assert act.text.startswith(head), act
        assert act.key == KEY


def test_step2_of_a_worktree_owner_finds_the_main_repo_controller(tmp_path):
    main = tmp_path / "main"
    gitdir = main / ".git" / "worktrees" / "wt"
    gitdir.mkdir(parents=True)
    (gitdir / "commondir").write_text("../..\n")
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / ".git").write_text(f"gitdir: {gitdir}\n")
    proj = census._project(wt)
    assert proj == census._project(main) == str(main)
    sessions = [session(4101, OWNER_SID, "alpha", project=proj), session(4102, "sid-ctl", "ctl", project=census._project(main))]
    [act] = plan(ent=entity(project=proj), st=state(sent={1: NOW - WINDOW}, project=proj), sessions=sessions, project=proj)
    assert (act.step, act.to_name) == (2, "ctl")
