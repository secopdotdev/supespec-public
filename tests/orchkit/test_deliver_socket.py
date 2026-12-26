import dataclasses
import json
import os
import re
import shutil
import socket
import tempfile
import threading
from pathlib import Path

import pytest
from test_census import SECRET, add_sessions, make_ctx, stub_claude

from orchkit import census, deliver_socket, ladder, ledger, sweep, warn

SID = "11111111-aaaa-4bbb-8ccc-000000000001"
KEY = "10:777:F2"
TEXT = f"{ladder.tag(KEY)} step 1 class F2 pid 10 age 40m cmd `sleep 99` output none task none."


class Inbox:
    """A real AF_UNIX server in a short /tmp path; collects what each client sends until it closes."""

    def __init__(self, backlog=8):
        self.dir = tempfile.mkdtemp(dir="/tmp")
        self.path = os.path.join(self.dir, "s.sock")
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(self.path)
        self.srv.listen(backlog)
        self.chunks: list[bytes] = []
        self.stopping = False
        self.got = threading.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            if self.stopping:
                conn.close()
                return
            data = b""
            conn.settimeout(2)
            try:
                while chunk := conn.recv(4096):
                    data += chunk
            except OSError:
                pass
            conn.close()
            self.chunks.append(data)
            self.got.set()

    def data(self, wait=True) -> bytes:
        if wait:
            self.got.wait(2)
        return b"".join(self.chunks)

    def stop_listening(self):
        """Stop accepting but keep the socket file: a later connect is refused (ECONNREFUSED)."""
        self.stopping = True
        wake = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        wake.connect(self.path)
        wake.close()
        self.thread.join(2)
        self.srv.close()

    def close(self):
        self.srv.close()
        shutil.rmtree(self.dir, ignore_errors=True)


@pytest.fixture
def inbox():
    box = Inbox()
    yield box
    box.close()


def record(path, mode="default", pid=4101):
    rec = {"pid": pid, "cwd": "/work/proj-a", "kind": "interactive", "startedAt": 1,
           "sessionId": SID, "name": "alpha", "status": "idle", "messagingSocketPath": path}
    if mode is not None:
        rec["permissionMode"] = mode
    return rec


@pytest.fixture
def world(tree, tmp_path):
    """Live-session builder: world(path, mode) -> (live census Session, ctx)."""
    def build(path, mode="default", live=True):
        if live:
            add_sessions(tree, [4101])
        ctx = make_ctx(stub_claude(tmp_path, [record(path, mode)]))
        found = census.sessions(ctx)
        session = found[0] if found else census.Session(
            pid=4101, proc_start=1, session_id=SID, name="alpha", cwd=None, kind="interactive", status="idle",
            waiting_for=None, status_at=None, socket_path=path, project=None, name_unique=True)
        return session, make_ctx(ctx["claude_bin"])
    return build


def test_posts_exact_wire_bytes(inbox, world):
    session, ctx = world(inbox.path)
    assert deliver_socket.post(session, TEXT, ctx) == "sent"
    want = json.dumps({"type": "user", "message": {"role": "user", "content": TEXT}}, separators=(",", ":"))
    assert inbox.data() == want.encode() + b"\n"
    assert deliver_socket.frame(TEXT) == want.encode() + b"\n"


@pytest.mark.parametrize("mode", ["default", "acceptEdits"])
def test_posts_to_a_prompting_mode(inbox, world, mode):
    session, ctx = world(inbox.path, mode)
    assert deliver_socket.post(session, TEXT, ctx) == "sent"
    assert inbox.data()


@pytest.mark.parametrize("mode,why", [
    ("bypassPermissions", "bypassPermissions mode"), (None, "mode is unknown"), ("", "in  mode"),
    ("auto", "in auto mode"), ("dontAsk", "in dontAsk mode"), ("plan", "in plan mode"), ("BYPASSPERMISSIONS", "mode")])
def test_never_posts_to_bypass_or_unknown_mode(inbox, world, mode, why):
    session, ctx = world(inbox.path, mode)
    got = deliver_socket.post(session, TEXT, ctx)
    assert got.startswith("refused: ") and why in got
    assert inbox.data(wait=False) == b""


def test_a_caller_asserted_mode_is_not_trusted(inbox, world):
    session, ctx = world(inbox.path, "bypassPermissions")
    claimed = dataclasses.replace(session, permission_mode="default")  # the live record decides
    assert deliver_socket.post(claimed, TEXT, ctx).startswith("refused: ")
    assert inbox.data(wait=False) == b""


def test_refuses_when_session_not_live(inbox, world):
    session, ctx = world(inbox.path, live=False)  # no process 4101 in the fake /proc
    assert deliver_socket.post(session, TEXT, ctx) == "refused: the session is not live in the census"
    assert inbox.data(wait=False) == b""


def test_refuses_a_reused_pid(inbox, world):
    session, ctx = world(inbox.path)
    other = dataclasses.replace(session, proc_start=session.proc_start + 1)
    assert "not live" in deliver_socket.post(other, TEXT, ctx)
    assert inbox.data(wait=False) == b""


def test_refuses_path_not_from_census(inbox, world):
    other = Inbox()
    try:
        session, ctx = world(inbox.path)
        guessed = dataclasses.replace(session, socket_path=other.path)
        assert "not the one in the live census record" in deliver_socket.post(guessed, TEXT, ctx)
        assert other.data(wait=False) == b"" and inbox.data(wait=False) == b""
    finally:
        other.close()


@pytest.mark.parametrize("path", ["relative.sock", "", "/tmp/" + "x" * 120 + ".sock"])
def test_refuses_an_unusable_live_path(world, path):
    session, ctx = world(path)
    assert deliver_socket.post(session, TEXT, ctx).startswith("refused: ")


def test_refuses_a_path_that_is_not_a_socket(world, tmp_path_factory):
    plain = tmp_path_factory.mktemp("s") / "p"  # short names: the per-test tmp_path alone can pass the AF_UNIX cap in a deep basetemp
    plain.write_text("x")
    session, ctx = world(str(plain))
    assert "not a socket" in deliver_socket.post(session, TEXT, ctx)


@pytest.mark.parametrize("text", [
    "", "   ", f"{TEXT}\nsecond line", f"{TEXT}\r", "x" * 2001, "just a note", "ORCHKIT: no finding id",
    f"say hi {TEXT}"])
def test_multiline_and_overlong_refused(inbox, world, text):
    session, ctx = world(inbox.path)
    assert deliver_socket.post(session, text, ctx).startswith("refused: ")
    assert inbox.data(wait=False) == b""


def test_a_message_of_exactly_the_limit_is_sent(inbox, world):
    session, ctx = world(inbox.path)
    text = TEXT + "x" * (deliver_socket.MAX_CHARS - len(TEXT))
    assert len(text) == 2000 and deliver_socket.post(session, text, ctx) == "sent"
    assert json.loads(inbox.data())["message"]["content"] == text


def test_no_token_ever_sent(inbox, world, tree, monkeypatch):
    tree.add(4101, age_s=500, argv=("claude",), environ={"CLAUDE_CODE_MESSAGING_TOKEN": SECRET})
    monkeypatch.setenv("CLAUDE_CODE_MESSAGING_TOKEN", SECRET)
    session, ctx = world(inbox.path)
    assert deliver_socket.post(session, TEXT, ctx) == "sent"
    data = inbox.data()
    lines = data.splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["type"] == "user"
    assert b"auth" not in data and SECRET.encode() not in data


def test_connect_timeout_returns_refused(world, monkeypatch):
    folder = tempfile.mkdtemp(dir="/tmp")
    path = os.path.join(folder, "s.sock")
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(path)
    srv.listen(0)  # nobody accepts
    fillers = []
    try:
        monkeypatch.setattr(deliver_socket, "TIMEOUT_S", 0.3)
        for _ in range(3):  # the queue holds one; a further connect blocks
            c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            c.setblocking(False)
            try:
                c.connect(path)
            except OSError:
                pass
            fillers.append(c)
        session, ctx = world(path)
        got = deliver_socket.post(session, TEXT, ctx)
        assert got.startswith("refused: send failed"), got
    finally:
        for c in fillers:
            c.close()
        srv.close()
        shutil.rmtree(folder, ignore_errors=True)


def test_a_timed_out_send_is_refused_not_raised(inbox, world, monkeypatch):
    session, ctx = world(inbox.path)

    def slow(path, data):
        raise TimeoutError("timed out")

    monkeypatch.setattr(deliver_socket, "_send", slow)
    assert deliver_socket.post(session, TEXT, ctx) == "refused: send failed (TimeoutError: timed out)"


def test_owner_gone_is_refused_once_without_retry(world, monkeypatch, tmp_path):
    box = Inbox()
    session, ctx = world(box.path)
    calls = []
    real = deliver_socket._send
    monkeypatch.setattr(deliver_socket, "_send", lambda p, d: (calls.append(p), real(p, d)))
    box.stop_listening()  # the file stays, nothing listens: ECONNREFUSED
    got = deliver_socket.post(session, TEXT, ctx)
    assert got == "refused: owner gone (errno 111)" and len(calls) == 1
    os.unlink(box.path)  # the file is gone: ENOENT
    gone = deliver_socket.post(session, TEXT, ctx)
    assert gone.startswith(deliver_socket.OWNER_GONE) and len(calls) == 1
    shutil.rmtree(box.dir, ignore_errors=True)


def test_enoent_at_connect_is_owner_gone(inbox, world, monkeypatch):
    session, ctx = world(inbox.path)

    def vanish(path, data):
        raise FileNotFoundError(2, "No such file or directory")

    monkeypatch.setattr(deliver_socket, "_send", vanish)
    assert deliver_socket.post(session, TEXT, ctx) == "refused: owner gone (errno 2)"


# --- orchkit warn post ---

def ctx_for(tmp_path, claude_bin):
    ctx = {**make_ctx(claude_bin), "budget_s": 30, "repo_root": Path("/work/proj-a"), "state_dir": tmp_path}
    ctx["cfg"]["watch"]["deliver"] = "socket"  # socket delivery is opt-in
    return ctx


@pytest.fixture
def posting(inbox, world, tmp_path, monkeypatch):
    """A relay owed to session alpha (step 1) and a ledger finding for it; returns (ctx, relay text)."""
    ledger.append({"kind": "seen", "key": KEY, "cls": "F2", "project": "/work/proj-a", "first_seen": 5.0,
                   "at": 5.0, "age_s": 60.0, "check": "stuck_waits"}, once=True)
    monkeypatch.setenv("ORCHKIT_NOW", "1234")

    def arrange(mode="default"):
        session, wctx = world(inbox.path, mode)
        act = ladder.Action("relay", 1, KEY, "alpha", SID, TEXT, None)
        monkeypatch.setattr(sweep, "planned_actions", lambda ctx: [act])
        return ctx_for(tmp_path, wctx["claude_bin"])
    return arrange


def ledger_lines(tmp_path):
    return [json.loads(x) for x in (tmp_path / "ledger" / "findings.jsonl").read_text().splitlines()]


def test_warn_post_records_sent_via_socket(inbox, posting, tmp_path, capsys, monkeypatch):
    ctx = posting()
    seen_at_send = []
    real = deliver_socket._send
    monkeypatch.setattr(deliver_socket, "_send", lambda p, d: (seen_at_send.append(
        [r for r in ledger_lines(tmp_path) if r["kind"] == "sent"]), real(p, d)))
    assert warn.main(["post", KEY, "--step", "1"], ctx) == 0
    assert "sent: step 1" in capsys.readouterr().out
    assert [r["result"] for r in seen_at_send[0]] == ["pending"]  # recorded before the send
    sent = ledger.load()[KEY].sent[1]
    assert (sent["via"], sent["to"], sent["result"], sent["at"]) == ("socket", "alpha", "delivered", 1234.0)
    assert json.loads(inbox.data())["message"]["content"] == TEXT


def test_warn_post_posts_once_per_finding_and_step(inbox, posting, capsys):
    ctx = posting()
    assert warn.main(["post", KEY, "--step", "1"], ctx) == 0
    assert warn.main(["post", KEY, "--step", "1"], ctx) == 0
    assert "already recorded" in capsys.readouterr().out
    assert len(inbox.data().splitlines()) == 1


@pytest.mark.parametrize("mode", ["bypassPermissions", None])
def test_warn_post_refused_leaves_the_relay_pending(inbox, posting, tmp_path, capsys, mode):
    ctx = posting(mode)
    assert warn.main(["post", KEY, "--step", "1"], ctx) == 1
    out = capsys.readouterr().out
    assert "refused: " in out and "SendMessage" in out
    assert 1 not in ledger.load()[KEY].sent and inbox.data(wait=False) == b""


def test_warn_post_owner_gone_records_and_goes_to_the_next_step(inbox, posting, tmp_path, monkeypatch, capsys):
    ctx = posting()
    calls = []

    def refuse(path, data):
        calls.append(path)
        raise ConnectionRefusedError(111, "Connection refused")

    monkeypatch.setattr(deliver_socket, "_send", refuse)
    assert warn.main(["post", KEY, "--step", "1"], ctx) == 1
    assert warn.main(["post", KEY, "--step", "1"], ctx) == 0  # no retry
    assert len(calls) == 1
    rec = ledger.load()[KEY].sent[1]
    assert rec["owner_gone"] is True and rec["result"] == "owner gone (errno 111)" and rec["via"] == "socket"
    assert "owner gone" in capsys.readouterr().out


def test_warn_post_without_a_relay_owed_or_unknown_key(inbox, posting, tmp_path, monkeypatch, capsys):
    ctx = posting()
    monkeypatch.setattr(sweep, "planned_actions", lambda c: [])
    assert warn.main(["post", KEY, "--step", "1"], ctx) == 1
    assert warn.main(["post", "9:9:F2", "--step", "1"], ctx) == 2
    for bad in (["post"], ["post", KEY], ["post", KEY, "--step", "3"], ["post", KEY, "--step", "x"],
                ["post", KEY, "--step", "1", "--to", "a"]):
        assert warn.main(bad, ctx) == 64, bad
    assert inbox.data(wait=False) == b""


def test_a_symlinked_socket_path_is_refused(inbox, world):
    link = os.path.join(inbox.dir, "link.sock")
    os.symlink(inbox.path, link)
    session, ctx = world(link)
    assert "not a socket" in deliver_socket.post(session, TEXT, ctx)
    assert inbox.data(wait=False) == b""


@pytest.mark.parametrize("sep", ["\u2028", "\u2029", "\x0b", "\x0c", "\x85", "\x1c", "\x00", "\x1b[2J"])
def test_other_line_breaks_and_control_text_refused(inbox, world, sep):
    session, ctx = world(inbox.path)
    assert deliver_socket.post(session, f"{TEXT} a{sep}b", ctx).startswith("refused: ")
    assert inbox.data(wait=False) == b""


def test_a_path_with_a_lone_surrogate_is_refused_not_raised(world):
    session, ctx = world("/tmp/\udcff.sock")
    assert deliver_socket.post(session, TEXT, ctx).startswith("refused: ")


def test_two_sources_naming_different_modes_are_never_trusted(inbox, tree, tmp_path):
    add_sessions(tree, [4101])
    rec = record(inbox.path, "default")
    file_rec = dict(rec, procStart=str(tree.start_ticks(4101)), permissionMode="bypassPermissions")
    d = tree.home / ".claude" / "sessions"
    d.mkdir(parents=True)
    (d / "4101.json").write_text(json.dumps(file_rec))
    ctx = make_ctx(stub_claude(tmp_path, [rec]))
    [session] = census.sessions(ctx)
    assert session.permission_mode == "conflict"
    assert "conflict" in deliver_socket.post(session, TEXT, make_ctx(ctx["claude_bin"]))
    assert inbox.data(wait=False) == b""


def test_warn_post_refuses_an_operator_action(inbox, posting, monkeypatch, capsys):
    ctx = posting()
    op = ladder.Action("operator", 1, KEY, "proj/alpha", SID, f"{ladder.tag(KEY)} send by hand", None)
    monkeypatch.setattr(sweep, "planned_actions", lambda c: [op])
    assert warn.main(["post", KEY, "--step", "1"], ctx) == 1
    assert "no relay is owed" in capsys.readouterr().out
    assert 1 not in ledger.load()[KEY].sent and inbox.data(wait=False) == b""


def test_warn_post_goes_to_the_ladders_session_not_a_same_named_one(inbox, tree, tmp_path, monkeypatch):
    other = Inbox()
    ledger.append({"kind": "seen", "key": KEY, "cls": "F2", "project": "/work/proj-a", "first_seen": 5.0}, once=True)
    try:
        add_sessions(tree, [4101, 4102])
        recs = [record(other.path, pid=4101), dict(record(inbox.path, pid=4102), sessionId="sid-two")]
        recs[0]["name"] = recs[1]["name"] = "alpha"
        ctx = ctx_for(tmp_path, stub_claude(tmp_path, recs))
        act = ladder.Action("relay", 1, KEY, "alpha", "sid-two", TEXT, None)
        monkeypatch.setattr(sweep, "planned_actions", lambda c: [act])
        assert warn.main(["post", KEY, "--step", "1"], ctx) == 0
        assert inbox.data() and other.data(wait=False) == b""
        # a session id with no match, and a missing one, never fall back to another session
        for sid, name in (("sid-none", "alpha"), (None, "alpha"), ("sid-two", "renamed")):
            ledger.append({"kind": "seen", "key": "9:9:F2", "cls": "F2", "project": "/work/proj-a",
                           "first_seen": 5.0}, once=True)  # (same key each round: nothing is ever recorded)
            bad = ladder.Action("relay", 1, "9:9:F2", name, sid, TEXT, None)
            monkeypatch.setattr(sweep, "planned_actions", lambda c, a=bad: [a])
            assert warn.main(["post", "9:9:F2", "--step", "1"], ctx) == 1
        assert other.data(wait=False) == b""
    finally:
        other.close()


def test_planned_actions_owes_a_relay_only_for_this_projects_ledgered_finding(world, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from orchkit.checks import Entity

    att = census.Attribution(project="/work/proj-a", session_name="alpha", session_id=SID, owner_pid=4101,
                             output=None)
    ent = Entity("F2", 10, 777, 2400.0, att, "sleep 99")
    fake = SimpleNamespace(NAME="fake", TIERED=True, run=lambda c: {"k": SimpleNamespace(entity=ent, shown="x")})
    monkeypatch.setattr(sweep, "BUILTIN", [fake])
    session, wctx = world("/tmp/x.sock")
    ctx = ctx_for(tmp_path, wctx["claude_bin"])
    ctx["cfg"]["supervisor"]["claude_bin"] = str(wctx["claude_bin"])
    assert sweep.planned_actions(ctx) == []  # nothing in the ledger: no relay is owed
    ledger.append({"kind": "seen", "key": KEY, "cls": "F2", "project": "/work/proj-a", "first_seen": 5.0}, once=True)
    [act] = sweep.planned_actions(ctx)
    assert (act.kind, act.step, act.key, act.to_name, act.to_session_id) == ("relay", 1, KEY, "alpha", SID)
    assert not (tmp_path / "sweep.json").exists()  # read-only: no state saved
    assert sweep.planned_actions({**ctx, "repo_root": Path("/work/proj-b")}) == []


def test_ladder_goes_to_step_2_at_once_after_an_owner_gone_post():
    from test_ladder import KEY as LKEY, NOW, entity, plan, session, state
    sessions = [session(4101, "sid-owner", "alpha"), session(4102, "sid-ctl", "ctl")]
    st = state(sent={1: NOW - 5})
    assert plan(st=st, sessions=sessions) == []  # window not over
    st[LKEY].sent[1]["owner_gone"] = True
    [act] = plan(st=st, sessions=sessions)
    assert (act.kind, act.step, act.to_name) == ("relay", 2, "ctl")


def test_step_2_owner_gone_goes_to_the_operator_step_3_and_never_runs_anything():
    from test_ladder import KEY as LKEY, NOW, plan, session, state
    sessions = [session(4101, "sid-owner", "alpha"), session(4102, "sid-ctl", "ctl")]
    st = state(sent={1: NOW - 5000, 2: NOW - 10})
    assert plan(st=st, sessions=sessions) == []  # step 2 sent, owner may still answer
    st[LKEY].sent[2]["owner_gone"] = True
    [act] = plan(st=st, sessions=sessions)
    assert (act.kind, act.step, act.command) == ("operator", 3, "kill -TERM 10")
    assert "gone" in act.text and act.text.startswith(ladder.tag(LKEY))
    st[LKEY].ack = "owned"
    assert plan(st=st, sessions=sessions) == []  # an owned finding needs nothing


def test_socket_is_imported_only_by_deliver_socket():
    base = Path(deliver_socket.__file__).parent
    users = [p.name for p in sorted(base.rglob("*.py")) if re.search(r"^\s*(import|from)\s+socket\b", p.read_text(), re.M)]
    assert users == ["deliver_socket.py"]


def test_deliver_socket_never_signals_or_reads_a_token():
    text = Path(deliver_socket.__file__).read_text()
    assert not re.search(r"os\.kill|killpg|\bsignal\.[a-zA-Z]|import signal", text)
    assert not re.search(r"os\.environ|getenv|TOKEN|\.key\b", text)
    assert "~/.claude" not in text and ".claude" not in text
