import json
import os

import pytest

from orchkit import cli, config, statemd

NOW = 1_100_000  # well after the fake boot time (1_000_000), so ticks below sit in the past
ISO_NOW = "1970-01-13T17:33:20+00:00"  # NOW as an ISO-8601 stamp


class World:
    def __init__(self, tmp_path, proc, monkeypatch):
        monkeypatch.setenv("ORCHKIT_NOW", str(NOW))
        self.tmp = tmp_path
        self.proc = proc
        self.state = tmp_path / "state"
        self.state.mkdir()
        self.repo = tmp_path / "repo"
        self.repo.mkdir()
        self.ws = tmp_path / "ws"
        self.ws.mkdir()
        self.ledger = self.ws / "ledger.md"
        self.ledger.write_text("ledger\n")
        os.utime(self.ledger, (NOW, NOW))
        self.cfg = config.defaults()
        self.cfg["project"]["state_dir"] = str(self.state)
        self.file = self.ws / "STATE.md"

    @property
    def ctx(self):
        return {"cfg": self.cfg, "budget_s": 160, "repo_root": self.repo, "state_dir": self.state}

    def run(self, *argv):
        return statemd.main(list(argv), self.ctx)

    def init(self, plan="plan-a"):
        return self.run("init", str(self.ws), "--plan", plan, "--ledger", str(self.ledger))

    def lines(self):
        return self.file.read_text().splitlines()

    def edit(self, fn):
        lines = self.lines()
        self.file.write_text("\n".join(fn(lines)) + "\n")

    def set_runs(self, records):
        (self.state / "runs.json").write_text(json.dumps({"runs": records}))

    def pidfile(self, name, pid, mtime=NOW):
        f = self.repo / name
        f.write_text(f"{pid}\n")
        os.utime(f, (mtime, mtime))
        return f


@pytest.fixture
def world(tmp_path, fake_proc, monkeypatch):
    return World(tmp_path, fake_proc, monkeypatch)


def problems(capsys):
    return [line for line in capsys.readouterr().out.splitlines() if line.strip()]


# init

def test_init_writes_the_ten_line_layout_with_an_empty_live_block(world):
    assert world.init() == 0
    assert world.lines() == [
        "# STATE plan-a",
        f"Updated: {ISO_NOW}",
        "Status: building",
        "Done: 0/0; last none none",
        "Next: none",
        "Blockers: none",
        "Live:",
        f"Ledger: {world.ledger}",
        "Handoff: none",
        "Questions: none",
    ]


def test_check_passes_on_a_fresh_init(world, capsys):
    world.init()
    capsys.readouterr()
    assert world.run("check", str(world.file)) == 0
    assert problems(capsys) == []


def test_init_refuses_to_overwrite_an_existing_file(world, capsys):
    world.init()
    before = world.file.read_bytes()
    assert world.init("other") == 1
    assert world.file.read_bytes() == before
    assert "exists" in capsys.readouterr().out


def test_init_into_a_missing_workspace_is_broken(world, capsys):
    code = world.run("init", str(world.tmp / "nope"), "--plan", "p", "--ledger", str(world.ledger))
    assert code == 2
    assert capsys.readouterr().err.count("\n") == 1


def test_init_usage_errors_exit_64(world):
    assert world.run("init", str(world.ws), "--ledger", str(world.ledger)) == 64
    assert world.run("init", str(world.ws), "--plan", "p") == 64
    assert world.run("init", str(world.ws), "--plan", "a\nb", "--ledger", "l") == 64
    assert world.run("nonsense") == 64
    assert world.run() == 64
    assert world.run("check") == 64


def test_init_stores_a_relative_ledger_as_an_absolute_path(world):
    world.run("init", str(world.ws), "--plan", "p", "--ledger", "rel/ledger.md")
    ledger_line = [x for x in world.lines() if x.startswith("Ledger: ")][0]
    assert os.path.isabs(ledger_line[len("Ledger: "):])


# check: each failure

def test_check_fails_on_more_than_twenty_lines(world, capsys):
    world.init()
    world.edit(lambda lines: lines + ["extra"] * 11)  # 21 lines
    capsys.readouterr()
    assert world.run("check", str(world.file)) == 1
    assert any("21 lines" in p for p in problems(capsys))


def test_check_fails_on_a_missing_key(world, capsys):
    world.init()
    world.edit(lambda lines: [x for x in lines if not x.startswith("Next:")])
    capsys.readouterr()
    assert world.run("check", str(world.file)) == 1
    out = problems(capsys)
    assert len(out) == 1 and "Next" in out[0]


def test_check_fails_on_reordered_keys(world, capsys):
    world.init()

    def swap(lines):
        lines[2], lines[3] = lines[3], lines[2]
        return lines

    world.edit(swap)
    capsys.readouterr()
    assert world.run("check", str(world.file)) == 1
    assert any("order" in p for p in problems(capsys))


def test_check_fails_on_a_missing_title(world, capsys):
    world.init()
    world.edit(lambda lines: ["plan-a"] + lines[1:])
    capsys.readouterr()
    assert world.run("check", str(world.file)) == 1
    assert any("title" in p for p in problems(capsys))


@pytest.mark.parametrize("status", ["done", "", "Building", "building now"])
def test_check_fails_on_a_status_outside_the_set(world, capsys, status):
    world.init()
    world.edit(lambda lines: [f"Status: {status}" if x.startswith("Status:") else x for x in lines])
    capsys.readouterr()
    assert world.run("check", str(world.file)) == 1
    assert any("Status" in p for p in problems(capsys))


@pytest.mark.parametrize("status", ["building", "waiting", "handoff", "blocked", "merged"])
def test_check_accepts_every_status_in_the_set(world, status):
    world.init()
    world.edit(lambda lines: [f"Status: {status}" if x.startswith("Status:") else x for x in lines])
    assert world.run("check", str(world.file)) == 0


def test_check_fails_on_a_malformed_done_line(world, capsys):
    world.init()
    world.edit(lambda lines: ["Done: lots" if x.startswith("Done:") else x for x in lines])
    capsys.readouterr()
    assert world.run("check", str(world.file)) == 1
    assert any("Done" in p for p in problems(capsys))


def test_check_fails_on_a_dead_live_pid(world, capsys):
    world.init()
    world.edit(lambda lines: lines[:7] + ["pid 4242 build - 12:00"] + lines[7:])
    capsys.readouterr()
    assert world.run("check", str(world.file)) == 1
    out = problems(capsys)
    assert len(out) == 1 and "4242" in out[0] and "dead" in out[0]


def test_check_passes_on_a_live_pid_with_matching_pidfile_and_runs_record(world, capsys):
    world.proc.add(4242, 500)
    pf = world.pidfile("job.pid", 4242)
    world.set_runs([{"name": "p", "n": 1, "pid": 4242, "start_ticks": 500, "status": "running"}])
    world.init()
    world.edit(lambda lines: lines[:7] + [f"pid 4242 build {pf} 12:00"] + lines[7:])
    capsys.readouterr()
    assert world.run("check", str(world.file)) == 0
    assert problems(capsys) == []


def test_check_fails_when_the_start_ticks_differ_from_the_registry(world, capsys):
    world.proc.add(4242, 900)
    world.set_runs([{"name": "p", "n": 1, "pid": 4242, "start_ticks": 500, "status": "running"}])
    world.init()
    world.edit(lambda lines: lines[:7] + ["pid 4242 build - 12:00"] + lines[7:])
    capsys.readouterr()
    assert world.run("check", str(world.file)) == 1
    out = problems(capsys)
    assert len(out) == 1 and "4242" in out[0] and "start" in out[0]


def test_check_fails_when_the_pid_was_reused_after_the_pidfile_was_written(world, capsys):
    world.proc.add(4242, 20_000_000)  # started far after the pid file's mtime
    pf = world.pidfile("job.pid", 4242, mtime=NOW)
    world.init()
    world.edit(lambda lines: lines[:7] + [f"pid 4242 build {pf} 12:00"] + lines[7:])
    capsys.readouterr()
    assert world.run("check", str(world.file)) == 1
    assert any("4242" in p for p in problems(capsys))


def test_check_fails_when_the_pidfile_names_another_pid(world, capsys):
    world.proc.add(4242, 500)
    world.proc.add(77, 500)
    pf = world.pidfile("job.pid", 77)
    world.init()
    world.edit(lambda lines: lines[:7] + [f"pid 4242 build {pf} 12:00"] + lines[7:])
    capsys.readouterr()
    assert world.run("check", str(world.file)) == 1
    assert any("4242" in p for p in problems(capsys))


def test_check_fails_when_a_live_pidfile_is_missing(world, capsys):
    world.proc.add(4242, 500)
    world.init()
    world.edit(lambda lines: lines[:7] + [f"pid 4242 build {world.repo}/gone.pid 12:00"] + lines[7:])
    capsys.readouterr()
    assert world.run("check", str(world.file)) == 1
    assert any("gone.pid" in p for p in problems(capsys))


def test_check_resolves_a_relative_pidfile_against_the_repo_root(world, capsys):
    world.proc.add(4242, 500)
    world.pidfile("job.pid", 4242)
    world.init()
    world.edit(lambda lines: lines[:7] + ["pid 4242 build job.pid 12:00"] + lines[7:])
    capsys.readouterr()
    assert world.run("check", str(world.file)) == 0


def test_check_fails_on_a_malformed_live_line(world, capsys):
    world.init()
    world.edit(lambda lines: lines[:7] + ["pid abc"] + lines[7:])
    capsys.readouterr()
    assert world.run("check", str(world.file)) == 1
    assert any("Live" in p for p in problems(capsys))


def test_check_fails_on_more_than_five_live_lines(world, capsys):
    for pid in range(100, 106):
        world.proc.add(pid, 500)
    world.init()
    live = [f"pid {pid} job - -" for pid in range(100, 106)]
    world.edit(lambda lines: lines[:7] + live + lines[7:])
    capsys.readouterr()
    assert world.run("check", str(world.file)) == 1
    out = problems(capsys)
    assert any("6" in p and "Live" in p for p in out)


def test_check_accepts_five_live_lines(world, capsys):
    for pid in range(100, 105):
        world.proc.add(pid, 500)
    world.init()
    live = [f"pid {pid} job - -" for pid in range(100, 105)]
    world.edit(lambda lines: lines[:7] + live + lines[7:])
    capsys.readouterr()
    assert world.run("check", str(world.file)) == 0


def test_check_fails_when_updated_is_over_fifteen_minutes_older_than_the_ledger(world, capsys):
    world.init()
    os.utime(world.ledger, (NOW + 901, NOW + 901))
    capsys.readouterr()
    assert world.run("check", str(world.file)) == 1
    out = problems(capsys)
    assert len(out) == 1 and "Updated" in out[0]


def test_check_allows_exactly_fifteen_minutes_of_lag(world):
    world.init()
    os.utime(world.ledger, (NOW + 900, NOW + 900))
    assert world.run("check", str(world.file)) == 0


def test_check_fails_on_an_unparsable_updated_stamp(world, capsys):
    world.init()
    world.edit(lambda lines: ["Updated: yesterday" if x.startswith("Updated:") else x for x in lines])
    capsys.readouterr()
    assert world.run("check", str(world.file)) == 1
    assert any("Updated" in p for p in problems(capsys))


def test_check_treats_a_naive_updated_stamp_as_utc(world):
    world.init()
    world.edit(lambda lines: ["Updated: 1970-01-13T17:33:20" if x.startswith("Updated:") else x for x in lines])
    assert world.run("check", str(world.file)) == 0


def test_check_fails_when_the_ledger_path_does_not_exist(world, capsys):
    world.init()
    world.ledger.unlink()
    capsys.readouterr()
    assert world.run("check", str(world.file)) == 1
    out = problems(capsys)
    assert len(out) == 1 and "Ledger" in out[0]


@pytest.mark.parametrize("key", ["Handoff", "Questions"])
def test_check_fails_when_a_named_handoff_or_questions_path_is_missing(world, capsys, key):
    world.init()
    world.edit(lambda lines: [f"{key}: {world.ws}/gone.md" if x.startswith(f"{key}:") else x for x in lines])
    capsys.readouterr()
    assert world.run("check", str(world.file)) == 1
    assert any(key in p for p in problems(capsys))


def test_check_passes_when_the_handoff_path_exists(world):
    world.init()
    (world.ws / "HANDOFF.md").write_text("h\n")
    world.edit(lambda lines: [f"Handoff: {world.ws}/HANDOFF.md" if x.startswith("Handoff:") else x for x in lines])
    assert world.run("check", str(world.file)) == 0


def test_check_reports_one_line_per_problem(world, capsys):
    world.init()
    world.ledger.unlink()

    def mangle(lines):
        return ["Status: zzz" if x.startswith("Status:") else x for x in lines]

    world.edit(mangle)
    capsys.readouterr()
    assert world.run("check", str(world.file)) == 1
    out = problems(capsys)
    assert len(out) == 2
    assert any("Status" in p for p in out) and any("Ledger" in p for p in out)


def test_check_allows_up_to_three_blockers_and_refuses_four(world, capsys):
    world.init()
    world.edit(lambda lines: [x if not x.startswith("Blockers:") else "Blockers: one" for x in lines])
    world.edit(lambda lines: lines[:6] + ["- two", "- three"] + lines[6:])
    assert world.run("check", str(world.file)) == 0
    world.edit(lambda lines: lines[:6] + ["- four"] + lines[6:])
    capsys.readouterr()
    assert world.run("check", str(world.file)) == 1
    assert any("Blockers" in p for p in problems(capsys))


def test_check_fails_on_a_stray_line(world, capsys):
    world.init()
    world.edit(lambda lines: lines[:4] + ["stray words"] + lines[4:])
    capsys.readouterr()
    assert world.run("check", str(world.file)) == 1
    assert any("stray" in p for p in problems(capsys))


# check: unreadable input is exit 2, one line

def test_check_of_a_missing_file_is_broken(world, capsys):
    assert world.run("check", str(world.ws / "nope.md")) == 2
    assert capsys.readouterr().err.count("\n") == 1


def test_check_of_a_non_utf8_file_is_broken_not_a_traceback(world, capsys):
    world.file.write_bytes(b"# STATE p\n\xff\xfe\n")
    assert world.run("check", str(world.file)) == 2
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "UTF-8" in err


def test_check_of_a_directory_is_broken(world, capsys):
    assert world.run("check", str(world.ws)) == 2
    assert capsys.readouterr().err.count("\n") == 1


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file modes")
def test_check_of_an_unreadable_file_is_broken(world, capsys):
    world.init()
    world.file.chmod(0)
    try:
        assert world.run("check", str(world.file)) == 2
    finally:
        world.file.chmod(0o644)
    assert capsys.readouterr().err.count("\n") == 1


def test_check_with_a_corrupt_registry_is_broken_when_a_live_line_needs_it(world, capsys):
    world.proc.add(4242, 500)
    (world.state / "runs.json").write_text("{nope")
    world.init()
    world.edit(lambda lines: lines[:7] + ["pid 4242 build - 12:00"] + lines[7:])
    capsys.readouterr()
    assert world.run("check", str(world.file)) == 2
    assert capsys.readouterr().err.count("\n") == 1


def test_check_of_an_empty_file_reports_problems_not_a_crash(world, capsys):
    world.file.write_bytes(b"")
    assert world.run("check", str(world.file)) == 1
    assert problems(capsys)


# live

def test_live_rewrites_only_the_live_block(world):
    world.proc.add(4242, 500)
    world.set_runs([{"name": "plan", "n": 2, "pid": 4242, "start_ticks": 500, "status": "running"}])
    world.init()
    before = world.file.read_bytes().split(b"\n")
    assert world.run("live", str(world.file)) == 0
    after = world.file.read_bytes().split(b"\n")
    assert after[:6] == before[:6]
    assert after[6] == b"Live:"
    assert after[7] == b"pid 4242 plan-2 - -"
    assert after[8:] == before[7:]
    assert world.run("check", str(world.file)) == 0


def test_live_leaves_every_other_byte_unchanged(world):
    world.proc.add(4242, 500)
    world.set_runs([{"name": "plan", "n": 1, "pid": 4242, "start_ticks": 500, "status": "running"}])
    head = "# STATE plan-a\r\nUpdated: x\t\r\nStatus: building  \r\nDone: 0/0; last none none\r\n".encode()
    odd = "Next: café \xff\r\n".encode("latin-1", errors="replace")
    old_live = b"Live:\r\npid 9 stale - -\r\n"
    tail = b"Ledger: /x\r\nHandoff: none\r\nQuestions: none"  # no trailing newline
    middle = b"Blockers: none\r\n"
    world.file.write_bytes(head + odd + middle + old_live + tail)
    assert world.run("live", str(world.file)) == 0
    got = world.file.read_bytes()
    assert got == head + odd + middle + b"Live:\r\npid 4242 plan-1 - -\r\n" + tail


def test_live_with_nothing_running_empties_the_block(world):
    world.init()
    world.edit(lambda lines: lines[:7] + ["pid 9 old - -"] + lines[7:])
    assert world.run("live", str(world.file)) == 0
    assert world.lines()[6:8] == ["Live:", world.lines()[7]]
    assert world.lines()[7].startswith("Ledger:")


def test_live_is_a_no_op_byte_for_byte_when_the_block_is_already_right(world):
    world.init()
    before = world.file.read_bytes()
    assert world.run("live", str(world.file)) == 0
    assert world.file.read_bytes() == before


def test_live_skips_runs_that_are_not_running_or_whose_ticks_differ(world):
    world.proc.add(1, 500)
    world.proc.add(2, 900)
    world.proc.add(3, 500)
    world.set_runs([
        {"name": "a", "n": 1, "pid": 1, "start_ticks": 500, "status": "done"},
        {"name": "b", "n": 1, "pid": 2, "start_ticks": 500, "status": "running"},
        {"name": "c", "n": 1, "pid": 3, "start_ticks": 500, "status": "running"},
        {"name": "d", "n": 1, "pid": 99, "start_ticks": 500, "status": "running"},
    ])
    world.init()
    world.run("live", str(world.file))
    live = [x for x in world.lines() if x.startswith("pid ")]
    assert live == ["pid 3 c-1 - -"]


def test_live_lists_a_stopping_run_with_a_live_pid_and_not_a_stopped_one(world):
    world.proc.add(1, 500)
    world.proc.add(2, 500)
    world.set_runs([
        {"name": "a", "n": 1, "pid": 1, "start_ticks": 500, "status": "stopping"},
        {"name": "b", "n": 1, "pid": 2, "start_ticks": 500, "status": "stopped"},
    ])
    world.init()
    world.run("live", str(world.file))
    live = [x for x in world.lines() if x.startswith("pid ")]
    assert live == ["pid 1 a-1 - -"]


def test_live_adds_live_pid_files_from_the_configured_globs(world):
    world.proc.add(53, 500)
    world.proc.add(54, 20_000_000)  # reused: started long after the file was written
    world.repo.joinpath("jobs").mkdir()
    pf = world.pidfile("jobs/g.pid", 53)
    world.pidfile("jobs/h.pid", 54)
    world.cfg["sweep"]["long_jobs"] = ["jobs/*.pid"]
    world.init()
    world.run("live", str(world.file))
    live = [x for x in world.lines() if x.startswith("pid ")]
    assert live == [f"pid 53 g {pf} -"]
    assert world.run("check", str(world.file)) == 0


def test_live_keeps_the_expected_end_already_written_for_a_pid(world):
    world.proc.add(4242, 500)
    world.set_runs([{"name": "plan", "n": 1, "pid": 4242, "start_ticks": 500, "status": "running"}])
    world.init()
    world.edit(lambda lines: lines[:7] + ["pid 4242 plan-1 - 14:30 UTC"] + lines[7:])
    world.run("live", str(world.file))
    assert "pid 4242 plan-1 - 14:30 UTC" in world.lines()


def test_live_writes_at_most_five_lines_and_says_what_it_left_out(world, capsys):
    records = []
    for pid in range(100, 107):
        world.proc.add(pid, 500)
        records.append({"name": "p", "n": pid, "pid": pid, "start_ticks": 500, "status": "running"})
    world.set_runs(records)
    world.init()
    capsys.readouterr()
    assert world.run("live", str(world.file)) == 0
    assert len([x for x in world.lines() if x.startswith("pid ")]) == 5
    assert "2" in capsys.readouterr().err
    assert world.run("check", str(world.file)) == 0


def test_live_on_a_file_without_a_live_block_is_broken_and_changes_nothing(world, capsys):
    world.file.write_bytes(b"# STATE p\nUpdated: x\n")
    assert world.run("live", str(world.file)) == 2
    assert world.file.read_bytes() == b"# STATE p\nUpdated: x\n"
    assert capsys.readouterr().err.count("\n") == 1


def test_live_of_a_missing_file_is_broken(world, capsys):
    assert world.run("live", str(world.ws / "nope.md")) == 2
    assert capsys.readouterr().err.count("\n") == 1


def test_live_with_a_corrupt_registry_is_broken_and_changes_nothing(world, capsys):
    world.init()
    before = world.file.read_bytes()
    (world.state / "runs.json").write_text("{nope")
    assert world.run("live", str(world.file)) == 2
    assert world.file.read_bytes() == before
    assert capsys.readouterr().err.count("\n") == 1


def test_live_keeps_the_file_mode_and_leaves_no_temp_files(world):
    world.proc.add(4242, 500)
    world.set_runs([{"name": "plan", "n": 1, "pid": 4242, "start_ticks": 500, "status": "running"}])
    world.init()
    world.file.chmod(0o640)
    before = world.file.read_bytes()
    world.run("live", str(world.file))
    assert world.file.read_bytes() != before  # a write really happened
    assert (world.file.stat().st_mode & 0o777) == 0o640
    assert sorted(p.name for p in world.ws.iterdir()) == ["STATE.md", "ledger.md"]


def test_live_replaces_only_its_own_lines_when_other_lines_sit_before_ledger(world):
    world.proc.add(4242, 500)
    world.set_runs([{"name": "plan", "n": 1, "pid": 4242, "start_ticks": 500, "status": "running"}])
    world.file.write_bytes(
        b"# STATE p\nUpdated: x\nStatus: building\nDone: 0/0; last none none\nNext: none\n"
        b"Blockers: none\nLive:\npid 9 old - -\nHandoff: none\nNOTE keep me\n"
        b"Ledger: /x\nQuestions: none\n"
    )
    assert world.run("live", str(world.file)) == 0
    assert world.file.read_bytes() == (
        b"# STATE p\nUpdated: x\nStatus: building\nDone: 0/0; last none none\nNext: none\n"
        b"Blockers: none\nLive:\npid 4242 plan-1 - -\nHandoff: none\nNOTE keep me\n"
        b"Ledger: /x\nQuestions: none\n"
    )


def test_check_and_live_agree_on_a_live_line_with_trailing_space(world, capsys):
    world.init()
    world.edit(lambda lines: ["Live: " if x == "Live:" else x for x in lines])
    capsys.readouterr()
    check = world.run("check", str(world.file))
    live = world.run("live", str(world.file))
    assert (check == 0) == (live == 0)
    assert check == 1 and live == 2


def test_live_lists_a_process_whose_pid_file_path_has_a_space_without_the_path(world):
    world.proc.add(53, 500)
    spaced = world.repo / "my jobs"
    spaced.mkdir()
    f = spaced / "g.pid"
    f.write_text("53\n")
    os.utime(f, (NOW, NOW))
    world.cfg["sweep"]["long_jobs"] = ["my jobs/*.pid"]
    world.init()
    world.run("live", str(world.file))
    assert [x for x in world.lines() if x.startswith("pid ")] == ["pid 53 g - -"]
    assert world.run("check", str(world.file)) == 0


def test_check_does_not_block_on_a_pid_file_that_is_a_fifo(world, capsys):
    import signal

    world.proc.add(4242, 500)
    fifo = world.repo / "job.pid"
    os.mkfifo(fifo)
    world.init()
    world.edit(lambda lines: lines[:7] + [f"pid 4242 build {fifo} 12:00"] + lines[7:])
    capsys.readouterr()

    def too_slow(*_):
        raise AssertionError("check blocked reading a FIFO")

    old = signal.signal(signal.SIGALRM, too_slow)
    signal.alarm(5)
    try:
        code = world.run("check", str(world.file))
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)
    assert code == 1
    assert any("4242" in p for p in problems(capsys))


# through the command line

def test_the_state_command_is_reachable_through_the_cli(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ORCHKIT_NOW", str(NOW))
    ws = tmp_path / "ws"
    ws.mkdir()
    ledger = ws / "ledger.md"
    ledger.write_text("x\n")
    os.utime(ledger, (NOW, NOW))
    conf = tmp_path / "c.toml"
    conf.write_text(f'[project]\nstate_dir = "{tmp_path}/st"\n')
    base = ["--config", str(conf), "state"]
    assert cli.main(base + ["init", str(ws), "--plan", "p", "--ledger", str(ledger)]) == 0
    assert cli.main(base + ["check", str(ws / "STATE.md")]) == 0
    assert cli.main(base + ["live", str(ws / "STATE.md")]) == 0
    ledger.unlink()
    assert cli.main(base + ["check", str(ws / "STATE.md")]) == 1
    capsys.readouterr()


def test_check_resolves_relative_paths_against_the_worktree_not_the_main_checkout(world, capsys):
    # From a linked worktree ctx["repo_root"] and cfg.config_dir name the main checkout; the plan's own
    # files (the pid file here) live in the worktree.
    main = world.tmp / "main"
    main.mkdir()
    wt = world.tmp / "wt"
    wt.mkdir()
    world.proc.add(4242, 500)
    f = wt / "job.pid"
    f.write_text("4242\n")
    os.utime(f, (NOW, NOW))
    cfg = config.Config(world.cfg)
    cfg.config_dir = main
    world.cfg = cfg
    world.init()
    world.edit(lambda lines: lines[:7] + ["pid 4242 build job.pid 12:00"] + lines[7:])
    capsys.readouterr()
    ctx = {"cfg": cfg, "budget_s": 160, "repo_root": main, "worktree_root": wt, "state_dir": world.state}
    assert statemd.main(["check", str(world.file)], ctx) == 0


def test_state_vocabulary_is_a_separate_layer_from_report_status_codes():
    from orchkit import statemd
    codes = {"DONE", "DONE_WITH_CONCERNS", "BLOCKED", "NEEDS_CONTEXT"}
    assert not codes & set(statemd.STATUSES)
    assert set(statemd.STATUSES) == {"building", "waiting", "handoff", "blocked", "merged"}
    assert statemd.HANDOFF_ACTION == "relaunch a fresh session; do not dispatch a review"


# set

def _seed(world):
    world.init()
    world.edit(lambda ls: [
        "Done: 2/5; last t1 abc1234" if x.startswith("Done:") else
        "Next: old next" if x.startswith("Next:") else x for x in ls])


def _later(monkeypatch):
    monkeypatch.setenv("ORCHKIT_NOW", str(NOW + 3600))


def test_set_updates_named_fields_only(world, monkeypatch):
    _seed(world)
    before = world.lines()
    _later(monkeypatch)
    assert world.run("set", str(world.file), "--status", "waiting", "--next", "ship it") == 0
    after = world.lines()
    assert len(after) == len(before)
    changed = {b.split(":")[0] for b, a in zip(before, after) if b != a}
    assert changed == {"Updated", "Status", "Next"}
    assert "Status: waiting" in after and "Next: ship it" in after
    assert after[1] == "Updated: 1970-01-13T18:33:20+00:00"


def test_set_keeps_every_other_byte_and_line_endings(world, monkeypatch):
    _seed(world)
    world.file.write_bytes(world.file.read_bytes().replace(b"\n", b"\r\n"))
    _later(monkeypatch)
    assert world.run("set", str(world.file), "--status", "merged") == 0
    data = world.file.read_bytes()
    assert data.count(b"\r\n") == data.count(b"\n") == 10
    assert b"Done: 2/5; last t1 abc1234\r\n" in data and b"Status: merged\r\n" in data


def test_set_with_no_fields_only_bumps_updated(world, monkeypatch):
    _seed(world)
    before = world.lines()
    _later(monkeypatch)
    assert world.run("set", str(world.file)) == 0
    assert [i for i, (b, a) in enumerate(zip(before, world.lines())) if b != a] == [1]


def test_set_done_keeps_last_and_last_keeps_done(world):
    _seed(world)
    assert world.run("set", str(world.file), "--done", "3/5") == 0
    assert "Done: 3/5; last t1 abc1234" in world.lines()
    assert world.run("set", str(world.file), "--last", "t2 def5678") == 0
    assert "Done: 3/5; last t2 def5678" in world.lines()
    assert world.run("set", str(world.file), "--done", "4/5", "--last", "t3 0123abc") == 0
    assert "Done: 4/5; last t3 0123abc" in world.lines()
    assert world.run("set", str(world.file), "--done", "5/5") == 0
    assert "Done: 5/5; last t3 0123abc" in world.lines()


def test_set_blockers_replaces_continuations(world):
    _seed(world)
    world.edit(lambda ls: [y for x in ls for y in
                           ([x, "- second", "- third"] if x.startswith("Blockers:") else [x])])
    assert world.run("set", str(world.file), "--blockers", "waiting on review") == 0
    lines = world.lines()
    assert lines[lines.index("Blockers: waiting on review") + 1] == "Live:"
    assert "- second" not in lines and "- third" not in lines
    assert world.run("set", str(world.file), "--blockers", "none") == 0
    assert "Blockers: none" in world.lines()


def test_set_without_blockers_keeps_continuations(world):
    _seed(world)
    world.edit(lambda ls: [y for x in ls for y in ([x, "- second"] if x.startswith("Blockers:") else [x])])
    assert world.run("set", str(world.file), "--next", "x") == 0
    assert "- second" in world.lines()


def test_set_rejects_bad_status_and_count(world):
    _seed(world)
    before = world.file.read_bytes()
    for args in (["--status", "done"], ["--status", ""], ["--done", "6/5"], ["--done", "five"],
                 ["--done", "1/5; last x y"], ["--last", "onlyone"], ["--last", "a b c"],
                 ["--next", "a\nb"], ["--next", " "], ["--next"], ["--bogus", "x"],
                 ["--status", "waiting", "--status", "blocked"]):
        assert world.run("set", str(world.file), *args) == 64, args
    assert world.run("set") == 64
    assert world.run("set", str(world.file), "extra") == 64
    assert world.file.read_bytes() == before
    assert world.run("set", str(world.file), "--done", "5/5") == 0  # N == M is allowed
    assert world.run("set", str(world.file), "--done", "0/0") == 0


def test_set_result_passes_check(world, capsys):
    _seed(world)
    assert world.run("set", str(world.file), "--status", "blocked", "--done", "3/5", "--last", "t2 def5678",
                     "--next", "fix it", "--blockers", "needs input") == 0
    capsys.readouterr()
    assert world.run("check", str(world.file)) == 0
    assert problems(capsys) == []


def test_set_result_round_trips_through_the_progress_reader(world):
    from orchkit import progress_sources as src
    _seed(world)
    assert world.run("set", str(world.file), "--status", "blocked", "--done", "3/5", "--last", "t2 def5678",
                     "--next", "fix it", "--blockers", "needs input") == 0
    got = src._parse_state(world.file, world.ws, None, [])
    assert (got.status, got.done, got.total, got.last) == ("blocked", 3, 5, "t2 def5678")
    assert (got.next, got.blockers, got.updated) == ("fix it", "needs input", ISO_NOW)


def test_set_on_missing_file_is_broken(world, capsys):
    assert world.run("set", str(world.ws / "none.md"), "--status", "waiting") == 2
    assert capsys.readouterr().err.count("\n") == 1
    assert not (world.ws / "none.md").exists()


def test_set_on_a_file_without_the_layout_is_broken(world):
    world.file.write_text("hello\nStatus: building\n")
    assert world.run("set", str(world.file), "--status", "waiting") == 2
    assert world.file.read_text() == "hello\nStatus: building\n"
    world.file.write_text("# STATE p\nUpdated: x\nStatus: building\n")
    assert world.run("set", str(world.file), "--next", "n") == 2  # no Next line
    world.file.write_text("# STATE p\nUpdated: x\nDone: garbage\n")
    assert world.run("set", str(world.file), "--done", "1/2") == 2


def test_set_resolves_a_relative_file_in_the_worktree(world):
    _seed(world)
    ctx = dict(world.ctx, worktree_root=world.ws)
    assert statemd.main(["set", "STATE.md", "--status", "handoff"], ctx) == 0
    assert "Status: handoff" in world.lines()


def test_set_rejects_a_non_utf8_file(world):
    world.file.write_bytes(b"# STATE p\n\xff\n")
    assert world.run("set", str(world.file), "--status", "waiting") == 2


def test_set_on_a_file_with_every_key_but_no_title_is_broken(world):
    _seed(world)
    world.edit(lambda ls: ["not a title"] + ls[1:])
    before = world.file.read_bytes()
    assert world.run("set", str(world.file), "--status", "waiting") == 2
    assert world.file.read_bytes() == before


def test_set_blockers_only_drops_continuations_directly_under_blockers(world):
    _seed(world)
    world.edit(lambda ls: [y for x in ls for y in
                           ([x, "- mine", "stray", "- orphan"] if x.startswith("Blockers:") else [x])])
    assert world.run("set", str(world.file), "--blockers", "new") == 0
    lines = world.lines()
    assert "- mine" not in lines and "- orphan" in lines and "stray" in lines


def test_set_last_accepts_a_multi_word_task_and_round_trips(world):
    from orchkit import progress_sources as src
    _seed(world)
    assert world.run("set", str(world.file), "--last", "Task 7 abc1234") == 0
    assert "Done: 2/5; last Task 7 abc1234" in world.lines()
    got = src._parse_state(world.file, world.ws, None, [])
    assert got.last == "Task 7 abc1234" and got.done == 2


def test_set_last_sha_bounds(world):
    _seed(world)
    assert world.run("set", str(world.file), "--last", "Task 7 " + "a" * 40) == 0
    assert world.run("set", str(world.file), "--last", "Task 7 " + "a" * 7) == 0
    assert world.run("set", str(world.file), "--last", "Task 7 " + "A" * 7) == 0


def test_set_last_refuses_a_bad_sha_naming_the_reason(world, capsys):
    _seed(world)
    before = world.file.read_bytes()
    for bad in ("Task 7 nothex1", "Task 7 abc123", "Task 7 " + "a" * 41, "Task 7 abc1234 extra"):
        capsys.readouterr()
        assert world.run("set", str(world.file), "--last", bad) == 64, bad
        assert "sha" in capsys.readouterr().err
    assert world.file.read_bytes() == before


def test_set_last_refuses_one_word(world, capsys):
    _seed(world)
    assert world.run("set", str(world.file), "--last", "abc1234") == 64
    assert "a task name" in capsys.readouterr().err
