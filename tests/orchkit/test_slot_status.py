import os

import pytest

from orchkit import parallel

from test_slot_ram import ctx, meminfo, slot


def test_status_lists_each_claim_and_the_budget(tmp_path, monkeypatch, capsys):
    meminfo(tmp_path, monkeypatch, 32, 30)
    assert slot(tmp_path, "acquire", "heavy", "--max", "2", "--gb", "8", "--owner", "alpha") == 0
    capsys.readouterr()
    assert slot(tmp_path, "status") == 0
    out = capsys.readouterr().out
    assert "heavy" in out and "alpha" in out and "8" in out and "lease left" in out
    for word in ("MemTotal", "headroom", "reserved", "free to admit"):
        assert word in out
    assert slot(tmp_path, "status", "heavy") == 0
    assert "alpha" in capsys.readouterr().out
    assert slot(tmp_path, "status", "other") == 0
    assert "alpha" not in capsys.readouterr().out


def test_status_shows_pid_live_for_a_pid_claim(tmp_path, monkeypatch, capsys):
    meminfo(tmp_path, monkeypatch, 32, 30)
    assert slot(tmp_path, "acquire", "heavy", "--gb", "4", "--pid", str(os.getpid())) == 0
    capsys.readouterr()
    assert slot(tmp_path, "status") == 0
    out = capsys.readouterr().out
    assert "pid live" in out and str(os.getpid()) in out


def test_acquire_refuses_a_request_larger_than_total_minus_headroom(tmp_path, monkeypatch, capsys):
    meminfo(tmp_path, monkeypatch, 32, 30)  # budget 26
    def no_wait(_s):
        raise AssertionError("the refusal must not wait")

    monkeypatch.setattr(parallel.time, "sleep", no_wait)
    rc = slot(tmp_path, "acquire", "heavy", "--gb", "27", "--owner", "a", "--wait-s", "30")
    assert rc != 0
    err = capsys.readouterr().err
    assert "can never fit" in err and "27" in err and "32" in err and "mem_headroom_gb" in err


def test_run_gb_refuses_a_never_fit_request(tmp_path, monkeypatch, capsys):
    meminfo(tmp_path, monkeypatch, 32, 30)
    rc = slot(tmp_path, "run", "heavy", "--gb", "27", "--", "true")
    assert rc != 0
    assert "can never fit" in capsys.readouterr().err


def test_never_fit_skipped_without_proc_meminfo(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(parallel, "_meminfo", lambda: {})
    assert parallel._never_fits(500, ctx(tmp_path)) is None
    assert slot(tmp_path, "acquire", "heavy", "--gb", "500", "--owner", "a") == 0
    cap = capsys.readouterr()
    assert "memory unknown" in cap.err + cap.out and "NOTE" in cap.err + cap.out


def _unreadable_meminfo():
    raise OSError("no /proc/meminfo")


@pytest.mark.parametrize("unknown", [lambda: {}, _unreadable_meminfo], ids=["empty", "OSError"])
def test_status_with_memory_unknown_exits_zero_and_says_so(tmp_path, monkeypatch, capsys, unknown):
    monkeypatch.setattr(parallel, "_meminfo", unknown)
    assert slot(tmp_path, "acquire", "heavy", "--gb", "4", "--owner", "alpha") == 0
    capsys.readouterr()
    assert slot(tmp_path, "status") == 0
    out = capsys.readouterr().out
    assert "memory unknown" in out and "alpha" in out
    assert "MemTotal" not in out and "free to admit" not in out


def test_request_exactly_at_the_budget_is_admitted(tmp_path, monkeypatch, capsys):
    meminfo(tmp_path, monkeypatch, 32, 32)  # budget 26
    c = ctx(tmp_path)
    c["cfg"] = {"slot": {"mem_floor_gb": 0}}
    assert parallel._never_fits(26, c) is None
    assert parallel.main(["slot", "acquire", "heavy", "--gb", "26", "--owner", "a"], c) == 0


def test_status_free_to_admit_respects_mem_floor_gb(tmp_path, monkeypatch, capsys):
    meminfo(tmp_path, monkeypatch, 32, 10)  # budget alone leaves 4 GB; the floor of 8 leaves 2 GB
    c = ctx(tmp_path)
    c["cfg"] = {"slot": {"mem_floor_gb": 8}}
    assert parallel.main(["slot", "status"], c) == 0
    assert "free to admit 2.0 GB" in capsys.readouterr().out
