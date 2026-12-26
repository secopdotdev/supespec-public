import os
import subprocess
import sys
import textwrap

import pytest

from pathlib import Path

from orchkit import parallel

TOOLKIT = Path(__file__).resolve().parents[2] / "plugins" / "supespec"

KB = 1024 * 1024


def ctx(tmp_path):
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    return {"state_dir": state}


def meminfo(tmp_path, monkeypatch, total_gb=32, avail_gb=30):
    f = tmp_path / "meminfo"
    f.write_text(f"MemTotal: {total_gb * KB} kB\nMemAvailable: {avail_gb * KB} kB\n")
    monkeypatch.setenv("ORCHKIT_MEMINFO", str(f))


def slot(tmp_path, *args):
    return parallel.main(["slot", *args], ctx(tmp_path))


def claim_files(tmp_path):
    return sorted(p for p in (tmp_path / "state" / "slots").glob("*.[0-9]"))


def test_acquire_gb_admits_when_budget_allows(tmp_path, monkeypatch, capsys):
    meminfo(tmp_path, monkeypatch, 32, 30)
    assert slot(tmp_path, "acquire", "heavy", "--gb", "8", "--owner", "a") == 0
    assert "gb=8" in claim_files(tmp_path)[0].read_text()


def test_acquire_gb_refuses_with_wait_reason_when_reservations_fill_the_budget(tmp_path, monkeypatch, capsys):
    meminfo(tmp_path, monkeypatch, 32, 30)  # budget 26
    assert slot(tmp_path, "acquire", "heavy", "--max", "3", "--gb", "20", "--owner", "a") == 0
    capsys.readouterr()
    assert slot(tmp_path, "acquire", "heavy", "--max", "3", "--gb", "8", "--owner", "b") == 1
    out = capsys.readouterr().out
    assert out.startswith("BUSY") and "need 8 GB" in out and "short by 4.0 GB" in out


def test_admission_uses_reservations_not_current_usage(tmp_path, monkeypatch, capsys):
    meminfo(tmp_path, monkeypatch, 26, 25)  # budget 20, 1 GB used
    for owner in ("a", "b"):
        assert slot(tmp_path, "acquire", "heavy", "--max", "3", "--gb", "8", "--owner", owner) == 0
    capsys.readouterr()
    assert slot(tmp_path, "acquire", "heavy", "--max", "3", "--gb", "8", "--owner", "c") == 1
    assert capsys.readouterr().out.startswith("BUSY")


def test_floor_refuses_when_memavailable_is_below_mem_floor_gb(tmp_path, monkeypatch, capsys):
    meminfo(tmp_path, monkeypatch, 64, 10)  # headroom 1 leaves budget 63, so the budget fits 7 GB; the floor (4) does not
    c = ctx(tmp_path)
    c["cfg"] = {"slot": {"mem_headroom_gb": 1, "mem_floor_gb": 4}}
    assert parallel.main(["slot", "acquire", "heavy", "--gb", "7", "--owner", "a"], c) == 1
    assert "mem_floor_gb" in capsys.readouterr().out


def test_old_claim_file_without_gb_counts_as_zero(tmp_path, monkeypatch, capsys):
    meminfo(tmp_path, monkeypatch, 32, 31)
    c = ctx(tmp_path)
    slots = c["state_dir"] / "slots"
    slots.mkdir()
    (slots / "other.0").write_text(f"owner=old\nexpires=9999999999\nat=0\n")
    assert parallel._read_claim(slots / "other.0").gb == 0.0
    assert slot(tmp_path, "acquire", "heavy", "--gb", "20", "--owner", "a") == 0


def test_renew_keeps_the_gb_reservation(tmp_path, monkeypatch):
    meminfo(tmp_path, monkeypatch)
    assert slot(tmp_path, "acquire", "heavy", "--gb", "8", "--owner", "a") == 0
    assert slot(tmp_path, "renew", "heavy", "--owner", "a") == 0
    assert "gb=8" in claim_files(tmp_path)[0].read_text()


def test_a_claim_without_gb_writes_no_gb_line(tmp_path, monkeypatch):
    assert slot(tmp_path, "acquire", "heavy", "--owner", "a") == 0
    assert "gb" not in claim_files(tmp_path)[0].read_text()


def test_dead_pid_reservation_is_pruned(tmp_path, monkeypatch, capsys):
    meminfo(tmp_path, monkeypatch, 32, 31)
    c = ctx(tmp_path)
    slots = c["state_dir"] / "slots"
    slots.mkdir()
    (slots / "other.0").write_text("owner=pid:999999999\nexpires=0\nat=0\npid=999999999\nticks=1\ngb=25\n")
    assert slot(tmp_path, "acquire", "heavy", "--gb", "20", "--owner", "a") == 0


def test_slot_run_admits_runs_and_releases(tmp_path, monkeypatch):
    meminfo(tmp_path, monkeypatch)
    rc = slot(tmp_path, "run", "heavy", "--gb", "2", "--", sys.executable, "-c", "import sys; sys.exit(7)")
    assert rc == 7
    assert claim_files(tmp_path) == []


def test_slot_run_holds_the_claim_while_running(tmp_path, monkeypatch):
    meminfo(tmp_path, monkeypatch)
    probe = tmp_path / "probe"
    code = f"import glob; open({str(probe)!r}, 'w').write(str(len(glob.glob({str(tmp_path / 'state' / 'slots' / '*.0')!r}))))"
    assert slot(tmp_path, "run", "heavy", "--gb", "2", "--", sys.executable, "-c", code) == 0
    assert probe.read_text() == "1"


def test_slot_run_timeout_exits_124_and_releases(tmp_path, monkeypatch):
    meminfo(tmp_path, monkeypatch)
    rc = slot(tmp_path, "run", "heavy", "--gb", "2", "--timeout", "0.5", "--", sys.executable, "-c", "import time; time.sleep(30)")
    assert rc == 124
    assert claim_files(tmp_path) == []


def test_slot_run_timeout_is_no_total_limit_for_a_run_that_still_works(tmp_path, monkeypatch):
    meminfo(tmp_path, monkeypatch)
    busy = "import sys, time\nend = time.monotonic() + 4\nwhile time.monotonic() < end:\n    pass\nsys.exit(3)\n"
    rc = slot(tmp_path, "run", "heavy", "--gb", "2", "--timeout", "2", "--", sys.executable, "-c", busy)
    assert rc == 3
    assert claim_files(tmp_path) == []


def test_slot_run_timeout_passes_output_through_and_output_counts_as_progress(tmp_path, monkeypatch, capfd):
    meminfo(tmp_path, monkeypatch)
    code = "import sys, time\nfor n in range(10):\n    print('line', n, flush=True)\n    time.sleep(0.4)\nprint('oops', file=sys.stderr)\n"
    rc = slot(tmp_path, "run", "heavy", "--gb", "2", "--timeout", "2", "--", sys.executable, "-c", code)
    got = capfd.readouterr()
    assert rc == 0
    assert "line 9\n" in got.out and "oops\n" in got.err


def test_slot_run_timeout_does_not_stop_a_command_whose_reader_has_gone(tmp_path, monkeypatch):
    """`orchkit slot run --timeout ... | head`: the command hears of the closed pipe, as it does without --timeout."""
    meminfo(tmp_path, monkeypatch)
    ctx(tmp_path)
    ended = tmp_path / "ended"
    child = ("import os\ntry:\n    for n in range(40000):\n        print('x' * 100, flush=True)\n"
             "except BrokenPipeError:\n    pass\n"
             f"open({str(ended)!r}, 'w').close()\nos._exit(7)\n")
    runner = ("import sys; from orchkit import parallel; sys.exit(parallel.main(['slot', 'run', 'heavy', '--gb', '1', "
              "'--timeout', '2', '--', sys.executable, '-c', sys.argv[2]], {'state_dir': sys.argv[1]}))")
    proc = subprocess.Popen([sys.executable, "-c", runner, str(tmp_path / "state"), child], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env={**os.environ, "PYTHONPATH": str(TOOLKIT)})
    proc.stdout.readline()
    proc.stdout.close()  # the reader is done
    err = proc.stderr.read()
    proc.stderr.close()
    assert proc.wait(timeout=60) == 7, err
    assert ended.exists() and b"no progress" not in err
    assert claim_files(tmp_path) == []


def test_slot_run_releases_when_the_command_cannot_start(tmp_path, monkeypatch):
    meminfo(tmp_path, monkeypatch)
    rc = slot(tmp_path, "run", "heavy", "--gb", "2", "--", str(tmp_path / "no-such-binary"))
    assert rc == 127
    assert claim_files(tmp_path) == []


def test_slot_run_not_admitted_exits_1(tmp_path, monkeypatch, capsys):
    meminfo(tmp_path, monkeypatch, 32, 30)
    assert slot(tmp_path, "acquire", "other", "--gb", "20", "--owner", "a") == 0  # fills the budget of 26
    capsys.readouterr()
    assert slot(tmp_path, "run", "heavy", "--gb", "20", "--", sys.executable, "-c", "pass") == 1
    assert capsys.readouterr().out.startswith("BUSY")


def test_slot_run_without_command_is_usage_64(tmp_path, monkeypatch):
    meminfo(tmp_path, monkeypatch)
    assert slot(tmp_path, "run", "heavy", "--gb", "2") == 64
    assert slot(tmp_path, "run", "heavy", "--gb", "2", "--") == 64


def test_reservations_count_across_different_slot_names(tmp_path, monkeypatch, capsys):
    meminfo(tmp_path, monkeypatch, 32, 31)  # budget 26
    assert slot(tmp_path, "acquire", "alpha", "--gb", "20", "--owner", "a") == 0
    capsys.readouterr()
    assert slot(tmp_path, "acquire", "beta", "--gb", "8", "--owner", "b") == 1
    assert capsys.readouterr().out.startswith("BUSY")


def fake_proc(tmp_path, procs):
    proc = tmp_path / "proc"
    for pid, (ppid, rss_kb) in procs.items():
        d = proc / str(pid)
        d.mkdir(parents=True)
        (d / "stat").write_text(f"{pid} (x) S " + " ".join(["0"] * 30) + "\n")
        (d / "status").write_text(f"Name:\tx\nPPid:\t{ppid}\nVmRSS:\t{rss_kb} kB\n")
    return proc


def test_own_tree_rss_is_not_counted_as_unreserved_use(tmp_path, monkeypatch, capsys):
    # A pid-bound 10 GB claim whose process tree holds 9 GB: 10 GB used, 1 GB of it unreserved.
    proc = fake_proc(tmp_path, {4242: (1, 4 * KB), 4243: (4242, 5 * KB)})
    monkeypatch.setenv("ORCHKIT_PROC_DIR", str(proc))
    meminfo(tmp_path, monkeypatch, 32, 22)  # budget 26
    slots = ctx(tmp_path)["state_dir"] / "slots"
    slots.mkdir()
    (slots / "other.0").write_text("owner=pid:4242\nexpires=0\nat=0\npid=4242\nticks=0\ngb=10\n")
    assert slot(tmp_path, "acquire", "heavy", "--max", "2", "--gb", "16", "--owner", "a") == 1  # 10 + 16 + 1 > 26
    assert slot(tmp_path, "acquire", "heavy", "--max", "2", "--gb", "15", "--owner", "a") == 0  # 10 + 15 + 1 = 26


RACER = textwrap.dedent("""
    import os, sys, time
    sys.path.insert(0, {toolkit!r})
    from pathlib import Path
    from orchkit import parallel
    state, name, go = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
    while not go.exists():
        pass
    sys.exit(parallel.main(["slot", "acquire", name, "--gb", "20", "--owner", name], {{"state_dir": state}}))
""")


def test_two_processes_acquiring_different_names_never_both_fit(tmp_path, monkeypatch):
    meminfo(tmp_path, monkeypatch, 32, 31)  # budget 26: only one 20 GB claim fits
    script = tmp_path / "racer.py"
    script.write_text(RACER.format(toolkit=str(TOOLKIT)))
    for n in range(25):
        state, go = tmp_path / f"s{n}", tmp_path / f"go{n}"
        procs = [subprocess.Popen([sys.executable, str(script), str(state), name, str(go)], stdout=subprocess.DEVNULL)
                 for name in ("alpha", "beta")]
        go.write_text("go")
        rcs = sorted(p.wait(timeout=60) for p in procs)
        assert rcs == [0, 1], (n, rcs)


def test_slot_run_admission_line_is_flushed_before_the_command_runs(tmp_path, monkeypatch):
    meminfo(tmp_path, monkeypatch, 32, 30)
    seen = []
    monkeypatch.setattr(parallel, "print", lambda *a, **k: seen.append((a[0] if a else "", k.get("flush"))), raising=False)
    assert slot(tmp_path, "run", "heavy", "--gb", "2", "--", sys.executable, "-c", "pass") == 0
    assert [flush for msg, flush in seen if str(msg).startswith("OK slot")] == [True]
