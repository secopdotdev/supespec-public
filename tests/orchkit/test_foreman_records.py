"""The sessions the user opened, from Super-doctrine's session records, count at the start gate."""
import json
import os
import signal
import subprocess
import uuid

import pytest

from orchkit import cli, gate, jobs, paths, statefile


@pytest.fixture
def procs():
    started = []

    def spawn():
        proc = subprocess.Popen(["sleep", "60"], start_new_session=True)
        started.append(proc)
        return proc

    yield spawn
    for proc in started:
        proc.kill()
        proc.wait()


def folder():
    return paths.home() / ".local" / "state" / "claude-sessions"


def record(pid, ident=None, **over):
    """A record as `session_record_hook.py` writes it."""
    ident = ident or str(uuid.uuid4())
    data = {"id": ident, "pid": pid, "cwd": "/x/app", "entrypoint": "cli", "phone": False, "remote_control": False,
            "started": 1700000000, **over}
    folder().mkdir(parents=True, exist_ok=True)
    (folder() / f"{ident}.json").write_text(json.dumps(data))
    return ident


def gate_sessions(procs, n) -> list:
    held = [procs() for _ in range(n)]
    for number, proc in enumerate(held):
        assert gate.seat(f"s{number}", lambda: (proc.pid, paths.start_ticks(proc.pid))) is None
    return held


def start(procs):
    proc = procs()
    return gate.seat("auto", lambda: (proc.pid, paths.start_ticks(proc.pid)))


def test_a_live_record_counts_toward_max_sessions(procs):
    gate_sessions(procs, 7)
    record(procs().pid)
    assert start(procs) == "8 of 8 sessions running"
    assert gate.view()["sessions"] == 8


def test_a_dead_record_does_not_count(procs):
    gate_sessions(procs, 7)
    dead = procs()
    dead.kill()
    dead.wait()
    record(dead.pid)
    assert gate.view()["sessions"] == 7
    assert start(procs) is None


def test_a_record_of_a_process_the_gate_holds_counts_once(procs):
    held = gate_sessions(procs, 7)
    record(held[0].pid)
    assert gate.view()["sessions"] == 7
    assert start(procs) is None


def test_a_parked_jobs_record_does_not_take_its_slot_back(procs, tmp_path):
    ident = record(procs().pid)
    jobs.register("j.1", ident, tmp_path)
    jobs.update("j.1", lambda rec: rec.update(parked={"at_usd": 1, "spent_usd": 1}))
    assert gate.view()["sessions"] == 0


def test_a_reused_pid_holds_no_slot(procs):
    ident = record(procs().pid)
    path = folder() / f"{ident}.json"
    os.utime(path, (paths.now() - 3600,) * 2)  # written before the process that has the pid now started
    assert gate.view()["sessions"] == 0


def test_the_record_of_a_session_below_an_admitted_shell_counts_once():
    shell = subprocess.Popen(["/usr/bin/bash", "-c", "sleep 60 & echo $!; wait"], stdout=subprocess.PIPE, text=True,
                             start_new_session=True)
    try:
        child = int(shell.stdout.readline())
        assert cli.main(["super", "admit", "--name", "lane", "--pid", str(shell.pid)]) == 0
        record(child)
        assert gate.view()["sessions"] == 1
    finally:
        os.killpg(shell.pid, signal.SIGKILL)
        shell.wait()
        shell.stdout.close()


@pytest.mark.parametrize("change", [
    {"pid": "1234"}, {"pid": True}, {"pid": 0}, {"phone": "yes"}, {"limited": "soon"}, {"extra": 1}, {"id": "x"},
    {"cwd": None}, {"cwd": "a\x00b"}, {"cwd": "/x/\ud800"}, {"cwd": "relative"}, {"entrypoint": "\ud800"}])
def test_a_record_with_a_wrong_key_or_type_is_ignored(procs, change):
    ident = str(uuid.uuid4())
    record(procs().pid, ident)
    path = folder() / f"{ident}.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), **change}))
    assert gate.view()["sessions"] == 0


def test_junk_files_are_ignored_and_no_folder_means_the_gate_alone(procs):
    gate_sessions(procs, 1)
    assert gate.view()["sessions"] == 1 and not folder().exists()
    folder().mkdir(parents=True)
    (folder() / "junk.json").write_text("{not json")
    (folder() / f"{uuid.uuid4()}.json").write_text("[]")
    (folder() / ".half.tmp").write_text("{")
    assert gate.view()["sessions"] == 1


def test_status_lists_them_as_phone_or_terminal(procs, capsys):
    gate_sessions(procs, 1)
    record(procs().pid, phone=True, entrypoint="remote-control", cwd="/x/phoned")
    record(procs().pid, cwd="/x/typed\n\x1b[31m")
    capsys.readouterr()
    assert cli.main(["super", "status"]) == 0
    out = capsys.readouterr().out
    assert [line.split()[2] for line in out.splitlines() if line.startswith("session ")].count("phone") == 1
    assert "phone /x/phoned" in out and "terminal /x/typed" in out and "\x1b" not in out
    assert cli.main(["super", "status", "--all"]) == 0
    assert capsys.readouterr().out.count("phone /x/phoned") == 1
    assert cli.main(["super", "status", "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)["opened"]
    assert sorted(r["phone"] for r in listed) == [False, True]


def test_the_gate_file_never_stores_a_record(procs):
    record(procs().pid)
    gate_sessions(procs, 1)
    assert len(statefile.load(gate.state_file())["sessions"]) == 1
