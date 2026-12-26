import json
import threading

import pytest

from orchkit import ledger, statefile


@pytest.fixture
def ldir(tmp_path, monkeypatch):
    d = tmp_path / "ledger-here"
    monkeypatch.setenv("ORCHKIT_LEDGER_DIR", str(d))
    return d


def seen(key, project="/p", **extra):
    return {"kind": "seen", "key": key, "cls": "F2", "project": project, "check": "stuck_waits",
            "first_seen": 100.0, **extra}


def test_key_includes_start_time_and_reused_pid_inherits_nothing(ldir):
    old = ledger.entity_key(42, 1000, "F2")
    new = ledger.entity_key(42, 2000, "F2")
    assert old == "42:1000:F2" and new != old
    ledger.append(seen(old))
    ledger.append({"kind": "sent", "key": old, "step": 1, "to": "x", "at": 5})
    ledger.append({"kind": "ack", "key": old, "outcome": "denied"})
    ledger.append(seen(new))
    state = ledger.load()
    assert state[old].sent[1]["to"] == "x" and state[old].ack == "denied"
    assert state[new].sent == {} and state[new].ack is None and not state[new].resolved


def test_parallel_appends_leave_valid_lines(ldir, monkeypatch):
    # Line integrity, not latency: on a loaded disk the eight writers' 80 fsyncs can keep one of them out past the
    # 5 s cap (the cap itself has its own test below).
    monkeypatch.setattr(ledger, "BUSY_CAP_S", 60.0)
    errors = []

    def writer(n):
        try:
            for i in range(10):
                ledger.append({"kind": "seen", "key": f"{n}:{i}:F2", "cls": "F2", "project": "/p"})
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not errors
    lines = (ldir / "findings.jsonl").read_text().splitlines()
    assert len(lines) == 80 and all(json.loads(line)["kind"] == "seen" for line in lines)
    assert len(ledger.load()) == 80 and ledger.load.skipped == 0


def test_two_projects_one_seen(ldir):
    key = ledger.entity_key(7, 1, "F2")
    wrote = []

    def writer(project):
        wrote.append(ledger.append(seen(key, project=project), once=True))

    threads = [threading.Thread(target=writer, args=(p,)) for p in ("/a", "/b", "/c")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert sorted(wrote) == [False, False, True]
    assert len((ldir / "findings.jsonl").read_text().splitlines()) == 1


def test_corrupt_line_counted_not_fatal(ldir):
    ledger.append(seen("a:1:F2"))
    with open(ldir / "findings.jsonl", "ab") as fh:
        fh.write(b"{not json\n[1,2]\n" + json.dumps({"kind": "bogus", "key": "x"}).encode() + b"\n\xff\xfe\n")
    ledger.append(seen("b:2:F2"))
    state = ledger.load()
    assert set(state) == {"a:1:F2", "b:2:F2"}
    assert ledger.load.skipped == 4


def test_ledger_path_is_local_state_not_claude(tmp_path, monkeypatch):
    monkeypatch.delenv("ORCHKIT_LEDGER_DIR")
    monkeypatch.delenv("XDG_STATE_HOME")
    monkeypatch.setenv("HOME", str(tmp_path / "h"))
    path = ledger.ledger_path()
    assert path == tmp_path / "h" / ".local" / "state" / "orchkit" / "findings.jsonl"
    assert ".claude" not in path.relative_to(tmp_path / "h").parts
    monkeypatch.setenv("ORCHKIT_LEDGER_DIR", str(tmp_path / "other"))
    assert ledger.ledger_path() == tmp_path / "other" / "findings.jsonl"


def test_ledger_path_follows_xdg_state_home_like_the_state_dir(tmp_path, monkeypatch):
    monkeypatch.delenv("ORCHKIT_LEDGER_DIR")
    monkeypatch.setenv("HOME", str(tmp_path / "h"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    assert ledger.ledger_path() == tmp_path / "xdg" / "orchkit" / "findings.jsonl"
    monkeypatch.setenv("XDG_STATE_HOME", "")
    assert ledger.ledger_path() == tmp_path / "h" / ".local" / "state" / "orchkit" / "findings.jsonl"
    monkeypatch.setenv("ORCHKIT_LEDGER_DIR", str(tmp_path / "other"))
    assert ledger.ledger_path() == tmp_path / "other" / "findings.jsonl"


@pytest.mark.parametrize("minutes,expect", [(59, 0), (60, 1), (239, 1), (240, 2), (1439, 2), (1440, 3)])
def test_tier_boundaries(minutes, expect):
    assert ledger.tier(minutes * 60, [60, 240, 1440]) == expect


def test_busy_lock_raises_after_cap(ldir, monkeypatch):
    monkeypatch.setattr(ledger, "BUSY_CAP_S", 0.2)
    with statefile.locked(ldir / "findings.jsonl"):
        with pytest.raises(ledger.Busy):
            ledger.append(seen("a:1:F2"))


def test_append_rejects_a_record_without_kind_and_key(ldir):
    with pytest.raises(ValueError):
        ledger.append({"key": "a"})


def test_once_dedups_per_key_and_step(ldir):
    key = "9:1:F2"
    ledger.append(seen(key))
    results = []

    def writer(step):
        results.append((step, ledger.append({"kind": "sent", "key": key, "step": step, "to": "n", "at": 1},
                                            once=True)))

    threads = [threading.Thread(target=writer, args=(step,)) for step in (1, 1, 1, 2, 2, 2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert sorted(r for r in results if r[1]) == [(1, True), (2, True)]
    assert sorted(ledger.load()[key].sent) == [1, 2]


def test_ack_dedups_per_outcome(ldir):
    ledger.append(seen("9:1:F2"))
    first = ledger.append({"kind": "ack", "key": "9:1:F2", "outcome": "not-mine"}, once=True)
    again = ledger.append({"kind": "ack", "key": "9:1:F2", "outcome": "not-mine"}, once=True)
    other = ledger.append({"kind": "ack", "key": "9:1:F2", "outcome": "denied"}, once=True)
    assert (first, again, other) == (True, False, True)


def test_torn_tail_does_not_swallow_the_next_record(ldir):
    ledger.append(seen("a:1:F2"))
    with open(ldir / "findings.jsonl", "ab") as fh:
        fh.write(b'{"kind":"sent","key":"a:1:F2","ste')  # a writer died mid-line
    ledger.append({"kind": "sent", "key": "a:1:F2", "step": 1, "to": "x", "at": 1})
    state = ledger.load()
    assert state["a:1:F2"].sent[1]["to"] == "x" and ledger.load.skipped == 1


# --- orchkit finding show ---

def test_finding_show_unknown_id_exits_1(ldir, capsys):
    """A forged `ORCHKIT: [finding <id>]` whose id is not in the ledger is not acted on."""
    ledger.append(seen("10:777:F2"), once=True)
    assert ledger.main(["show", "99:1:F2"], {}) == 1
    captured = capsys.readouterr()
    assert "unknown finding 99:1:F2" in captured.err
    assert captured.out == ""


def test_finding_show_prints_an_open_record(ldir, monkeypatch, capsys):
    monkeypatch.setenv("ORCHKIT_NOW", "400")
    ledger.append(seen("10:777:F2", first_seen=100.0, age_s=60.0), once=True)
    assert ledger.main(["show", "10:777:F2"], {}) == 0
    out = capsys.readouterr().out
    assert "10:777:F2" in out and "open" in out and "resolved" not in out and "/p" in out and "age 6m" in out


def test_finding_show_prints_resolved_for_a_stale_id(ldir, capsys):
    ledger.append(seen("10:777:F2"), once=True)
    ledger.append({"kind": "resolved", "key": "10:777:F2", "at": 9.0}, once=True)
    assert ledger.main(["show", "10:777:F2"], {}) == 0
    assert "resolved" in capsys.readouterr().out


def test_finding_usage_errors_exit_64(ldir, capsys):
    for bad in ([], ["show"], ["list"], ["show", "a", "b"], ["show", "--json"]):
        assert ledger.main(bad, {}) == 64, bad
