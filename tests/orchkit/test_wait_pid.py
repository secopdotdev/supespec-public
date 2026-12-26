import subprocess
import pytest

from orchkit import cli, wait


def _dead_pid():
    proc = subprocess.Popen(["true"])
    proc.wait()
    return proc.pid


@pytest.fixture
def sleeper():
    proc = subprocess.Popen(["sleep", "30"])
    yield proc
    proc.kill()
    proc.wait()


def test_a_dead_pid_returns_zero_at_once(monkeypatch):
    def no_sleep(_):
        raise AssertionError("a dead pid must not be polled")

    monkeypatch.setattr(wait.time, "sleep", no_sleep)
    assert wait.main_pid([str(_dead_pid())], {"budget_s": 160}) == 0


def test_a_live_pid_times_out_with_124(sleeper):
    assert wait.main_pid([str(sleeper.pid), "--timeout", "1"], {"budget_s": 160}) == 124


def test_a_pid_that_exits_mid_wait_returns_zero():
    proc = subprocess.Popen(["sleep", "0.5"])  # never reaped here: a zombie counts as gone
    assert wait.main_pid([str(proc.pid), "--timeout", "10"], {"budget_s": 160}) == 0
    proc.wait()


def test_the_timeout_is_capped_at_the_budget(sleeper):
    # the sleeper lives 30 s: an uncapped 999 s wait would end 0 when it exits, only the cap gives 124
    assert wait.main_pid([str(sleeper.pid), "--timeout", "999"], {"budget_s": 1}) == 124


def test_the_cli_caps_the_timeout_at_the_global_budget(sleeper):
    assert cli.main(["--budget-s", "1", "wait-pid", str(sleeper.pid), "--timeout", "999"]) == 124


def test_the_cli_answers_for_a_dead_pid(capsys):
    assert cli.main(["wait-pid", str(_dead_pid())]) == 0
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("argv", [
    [],
    ["abc"],
    ["-5"],
    ["0"],
    ["12", "34"],
    ["12", "--timeout", "0"],
    ["12", "--timeout", "x"],
    ["12", "--timeout"],
    ["12", "--bogus"],
])
def test_bad_usage_is_64(argv, capsys):
    assert wait.main_pid(argv, {"budget_s": 160}) == 64
    assert "usage: orchkit wait-pid" in capsys.readouterr().err


def test_wait_pid_is_registered_and_writes_no_state():
    assert "wait-pid" not in cli.STATE_COMMANDS
    assert "wait-pid" in cli.COMMANDS
    assert cli.DISPATCH["wait-pid"] == "orchkit.wait"
    assert "wait-pid" in cli.HELP
