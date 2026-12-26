import errno
import os

import pytest

from orchkit import paths

CLK = os.sysconf("SC_CLK_TCK")


def test_now_honours_the_override_only_under_the_test_flag(monkeypatch):
    monkeypatch.setenv("ORCHKIT_NOW", "1700000000.5")
    monkeypatch.delenv("ORCHKIT_TEST_CLOCK")  # a production call
    assert abs(paths.now() - __import__("time").time()) < 5
    monkeypatch.setenv("ORCHKIT_TEST_CLOCK", "0")
    assert abs(paths.now() - __import__("time").time()) < 5
    monkeypatch.setenv("ORCHKIT_TEST_CLOCK", "1")
    assert paths.now() == 1700000000.5
    monkeypatch.delenv("ORCHKIT_NOW")
    assert abs(paths.now() - __import__("time").time()) < 5


def test_proc_dir_honours_the_override(monkeypatch, tmp_path):
    monkeypatch.setenv("ORCHKIT_PROC_DIR", str(tmp_path / "p"))
    assert paths.proc_dir() == tmp_path / "p"
    monkeypatch.delenv("ORCHKIT_PROC_DIR")
    assert str(paths.proc_dir()) == "/proc"


def test_start_ticks_reads_field_22(fake_proc):
    fake_proc.add(41, 123456)
    assert paths.start_ticks(41) == 123456


@pytest.mark.parametrize("comm", ["a b c", "x) 9 S (y", "name)", "(((", "two  spaces )) end"])
def test_start_ticks_survives_a_name_with_spaces_and_parens(fake_proc, comm):
    fake_proc.add(77, 987654, comm=comm)
    assert paths.start_ticks(77) == 987654


def test_pid_alive_needs_an_entry(fake_proc):
    fake_proc.add(5, 100)
    assert paths.pid_alive(5) is True
    assert paths.pid_alive(6) is False


def test_pid_alive_reads_a_process_reaped_during_the_look_as_dead(monkeypatch):
    real = os.stat

    def stat(path, *args, **kwargs):
        if str(path).endswith("/4242/stat"):
            raise ProcessLookupError(errno.ESRCH, "No such process")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", stat)
    assert paths.pid_alive(4242) is False


def test_pid_alive_with_ticks_must_match(fake_proc):
    fake_proc.add(5, 100)
    assert paths.pid_alive(5, 100) is True
    assert paths.pid_alive(5, 101) is False
    assert paths.pid_alive(6, 100) is False


def _pidfile(tmp_path, pid, mtime):
    f = tmp_path / "job.pid"
    f.write_text(f"{pid}\n")
    os.utime(f, (mtime, mtime))
    return f


def test_pidfile_alive_when_the_process_predates_the_file(fake_proc, tmp_path):
    fake_proc.set_btime(1_000_000)
    fake_proc.add(9, 10 * CLK)  # started at btime + 10 s
    assert paths.pidfile_alive(_pidfile(tmp_path, 9, 1_000_100)) is True


def test_pidfile_alive_allows_five_seconds_of_slack(fake_proc, tmp_path):
    fake_proc.set_btime(1_000_000)
    fake_proc.add(9, 104 * CLK)  # 4 s after the file was written
    assert paths.pidfile_alive(_pidfile(tmp_path, 9, 1_000_100)) is True


def test_pidfile_not_alive_when_the_pid_was_reused(fake_proc, tmp_path):
    fake_proc.set_btime(1_000_000)
    fake_proc.add(9, 106 * CLK)  # 6 s after the file was written
    assert paths.pidfile_alive(_pidfile(tmp_path, 9, 1_000_100)) is False


def test_pidfile_not_alive_without_a_process_a_file_or_a_number(fake_proc, tmp_path):
    assert paths.pidfile_alive(_pidfile(tmp_path, 12345, 1_000_100)) is False
    assert paths.pidfile_alive(tmp_path / "missing.pid") is False
    bad = tmp_path / "bad.pid"
    bad.write_text("not-a-pid")
    assert paths.pidfile_alive(bad) is False


def test_pidfile_not_alive_when_the_process_exits_mid_check(fake_proc, tmp_path, monkeypatch):
    fake_proc.add(9, 10 * CLK)
    f = _pidfile(tmp_path, 9, 1_000_100)
    assert paths.pidfile_alive(f) is True  # control: the same setup is alive until the process goes
    real = paths.start_ticks

    def vanish(pid):
        (fake_proc.path / str(pid) / "stat").unlink()
        return real(pid)

    monkeypatch.setattr(paths, "start_ticks", vanish)
    assert paths.pidfile_alive(f) is False


def test_pidfile_not_alive_when_the_stat_entry_is_empty_or_garbled(fake_proc, tmp_path):
    fake_proc.add(9, 10 * CLK)
    f = _pidfile(tmp_path, 9, 1_000_100)
    (fake_proc.path / "9" / "stat").write_text("")
    assert paths.pidfile_alive(f) is False
    (fake_proc.path / "9" / "stat").write_text("9 (x) S 1 2")
    assert paths.pidfile_alive(f) is False


def test_repo_root_is_the_git_toplevel_from_the_cwd(tmp_path, monkeypatch):
    import subprocess

    repo = tmp_path / "r"
    (repo / "sub").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    monkeypatch.chdir(repo / "sub")
    assert paths.repo_root().resolve() == repo.resolve()


def test_state_dir_is_created_under_the_repo_root(tmp_path, monkeypatch):
    import subprocess

    repo = tmp_path / "r2"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    monkeypatch.chdir(repo)
    d = paths.state_dir({"project": {"state_dir": ".scratch/orchkit"}})
    assert d.is_dir() and d.resolve() == (repo / ".scratch/orchkit").resolve()
    absolute = tmp_path / "abs"
    assert paths.state_dir({"project": {"state_dir": str(absolute)}}) == absolute
    assert absolute.is_dir()


def test_state_path_names_the_directory_without_creating_it(tmp_path):
    target = tmp_path / "nowhere" / "state"
    assert paths.state_path({"project": {"state_dir": str(target)}}) == target
    assert not target.parent.exists()
