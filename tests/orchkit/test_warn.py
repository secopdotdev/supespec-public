import json

from orchkit import cli, ledger, warn

KEY = "10:777:F2"


def seen(key=KEY):
    ledger.append({"kind": "seen", "key": key, "cls": "F2", "project": "/work/a", "first_seen": 5.0,
                   "at": 5.0, "age_s": 60.0, "check": "stuck_waits"}, once=True)


def records(tmp_path):
    path = tmp_path / "ledger" / "findings.jsonl"
    return [json.loads(x) for x in path.read_text().splitlines()]


def test_warn_sent_records_to_ledger(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ORCHKIT_NOW", "1234")
    seen()
    assert warn.main(["sent", KEY, "--step", "1", "--to", "alpha"], {}) == 0
    assert warn.main(["sent", KEY, "--step", "1", "--to", "alpha"], {}) == 0  # once per (key, step)
    assert warn.main(["sent", KEY, "--step=2", "--to=ctl", "--via", "socket"], {}) == 0
    sent = [r for r in records(tmp_path) if r["kind"] == "sent"]
    assert [(r["step"], r["to"], r["via"], r["at"]) for r in sent] == [
        (1, "alpha", "sendmessage", 1234.0), (2, "ctl", "socket", 1234.0)]
    assert sorted(ledger.load()[KEY].sent) == [1, 2]
    assert "already recorded" in capsys.readouterr().out


def test_warn_ack_records_and_list_shows_it(tmp_path, capsys):
    seen()
    assert warn.main(["ack", KEY, "--outcome", "denied"], {}) == 0
    assert ledger.load()[KEY].ack == "denied"
    capsys.readouterr()
    assert warn.main(["list"], {}) == 0
    assert f"{KEY} open sent - ack denied /work/a" in capsys.readouterr().out
    assert warn.main(["list", "--json"], {}) == 0
    [row] = json.loads(capsys.readouterr().out)
    assert row["key"] == KEY and row["ack"] == "denied" and row["sent"] == []


def test_warn_ack_unknown_key_exits_2(tmp_path, capsys):
    assert warn.main(["ack", "9:9:F2", "--outcome", "owned"], {}) == 2
    assert warn.main(["sent", "9:9:F2", "--step", "1", "--to", "a"], {}) == 2
    assert "unknown key" in capsys.readouterr().err
    assert not (tmp_path / "ledger" / "findings.jsonl").exists()


def test_warn_busy_ledger_exits_2(monkeypatch, capsys):
    seen()

    def busy(*a, **k):
        raise ledger.Busy("held")

    monkeypatch.setattr(ledger, "append", busy)
    assert warn.main(["ack", KEY, "--outcome", "owned"], {}) == 2
    assert "BROKEN warn" in capsys.readouterr().err


def test_warn_usage_exits_64(capsys):
    seen()
    bad = [
        [], ["nope"], ["sent"], ["sent", KEY], ["sent", KEY, "--step", "1"], ["sent", KEY, "--to", "a"],
        ["sent", KEY, "--step", "x", "--to", "a"], ["sent", KEY, "--step", "3", "--to", "a"],
        ["sent", KEY, "--step", "1", "--to", "a", "--via", "carrier-pigeon"],
        ["sent", KEY, "--step", "1", "--to"], ["sent", KEY, "--step", "1", "--to", "a", "--extra", "1"],
        ["ack"], ["ack", KEY], ["ack", KEY, "--outcome", "maybe"], ["ack", KEY, "--outcome"],
        ["list", "--bogus"],
    ]
    for argv in bad:
        assert warn.main(argv, {}) == 64, argv
    assert "usage: orchkit warn" in capsys.readouterr().err


def test_warn_is_in_the_cli_table(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["warn", "list"]) == 0
    assert cli.main(["warn"]) == 64


# --- finding ids and opt-in socket delivery ---

def _owed(monkeypatch, tmp_path, mode, deliver=None):
    """A relay owed to a live session in `mode`; returns (ctx, the posts attempted)."""
    from types import SimpleNamespace

    from orchkit import census, config, deliver_socket, ladder, sweep

    seen()
    text = f"{ladder.tag(KEY)} step 1 class F2 pid 10 age 1h00m."
    act = ladder.Action("relay", 1, KEY, "alpha", "sid-1", text, None)
    monkeypatch.setattr(sweep, "planned_actions", lambda ctx: [act])
    sock = tmp_path / "inbox.sock"
    session = census.Session(pid=4101, proc_start=1, session_id="sid-1", name="alpha", cwd=None, kind="interactive",
                             status="idle", waiting_for=None, status_at=None, socket_path=str(sock),
                             project=None, name_unique=True, permission_mode=mode)
    monkeypatch.setattr(census, "sessions", lambda ctx: [session])
    monkeypatch.setattr(deliver_socket, "_path_problem", lambda path: None)
    posts = []
    monkeypatch.setattr(deliver_socket, "_send", lambda path, data: posts.append(data))
    cfg = config.defaults()
    if deliver:
        cfg["watch"]["deliver"] = deliver
    return {"cfg": cfg, "budget_s": 30, "remaining": lambda: 30.0}, posts


def test_message_carries_finding_id():
    from types import SimpleNamespace

    from orchkit import deliver_socket, ladder

    ent = SimpleNamespace(cls="F2", ident=10, command="sleep 9", attribution=SimpleNamespace(output=None))
    text = ladder.relay_text(1, KEY, ent, 3600)
    assert text.startswith(f"ORCHKIT: [finding {KEY}] ")
    assert deliver_socket._text_problem(text) is None
    assert deliver_socket._text_problem("ORCHKIT: kill 10")  # no id, so it is refused


def test_socket_delivery_off_by_default(tmp_path, monkeypatch, capsys):
    ctx, posts = _owed(monkeypatch, tmp_path, "default")
    assert ctx["cfg"]["watch"]["deliver"] == "relay"
    assert warn.main(["post", KEY, "--step", "1"], ctx) == 1
    assert "socket delivery is off" in capsys.readouterr().out
    assert posts == [] and ledger.load()[KEY].sent == {}


def test_socket_delivery_posts_when_opted_in(tmp_path, monkeypatch, capsys):
    ctx, posts = _owed(monkeypatch, tmp_path, "default", deliver="socket")
    assert warn.main(["post", KEY, "--step", "1"], ctx) == 0
    assert len(posts) == 1


import pytest


@pytest.mark.parametrize("mode", ["bypassPermissions", None])
def test_no_socket_post_to_bypass_mode(tmp_path, monkeypatch, capsys, mode):
    ctx, posts = _owed(monkeypatch, tmp_path, mode, deliver="socket")
    assert warn.main(["post", KEY, "--step", "1"], ctx) == 1
    assert "refused: " in capsys.readouterr().out
    assert posts == [] and ledger.load()[KEY].sent == {}
