import importlib.util
import json
import re
import resource
import subprocess
import sys
from pathlib import Path

import pytest

TOOLKIT = Path(__file__).resolve().parents[2] / "plugins" / "supespec"
HOOKS = TOOLKIT / "orchkit" / "templates" / "hooks"
SCRIPT = HOOKS / "orchkit-bash-wait-guard.py"
CORPUS = json.loads((Path(__file__).parent / "fixtures" / "wait_guard_corpus.json").read_text())
SAFE_FORM = re.compile(r"^orchkit: refused: .+\(rule (\d)\)\. Use: \S.+$")


def run_hook(stdin_text: str, limit: float = 20):
    return subprocess.run([sys.executable, "-I", str(SCRIPT)], input=stdin_text, capture_output=True,
                          text=True, timeout=limit)


def bash_payload(command) -> str:
    return json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Bash",
                       "tool_input": {"command": command}})


@pytest.mark.parametrize("item", CORPUS, ids=[c["id"] for c in CORPUS])
def test_corpus_expectations(item):
    result = run_hook(bash_payload(item["command"]))
    if item["expect"] == "allow":
        assert (result.returncode, result.stderr) == (0, ""), item["command"]
        return
    assert result.returncode == 2, item["command"]
    lines = result.stderr.strip().splitlines()
    parsed = [SAFE_FORM.match(line) for line in lines]
    assert all(parsed), result.stderr
    assert sorted(int(m.group(1)) for m in parsed) == item["rules"], result.stderr


def test_corpus_holds_real_commands_and_both_labels():
    sources = {c["source"] for c in CORPUS}
    assert "transcript" in sources and any(s.startswith("docs/orchestration/") for s in sources)
    assert {c["expect"] for c in CORPUS} == {"allow", "refuse"}
    assert all(len(c["command"]) <= 300 for c in CORPUS if c["source"] == "transcript")


def test_non_bash_tool_allowed():
    payload = json.dumps({"tool_name": "Write", "tool_input": {"command": "until false; do sleep 1; done"}})
    result = run_hook(payload)
    assert (result.returncode, result.stderr) == (0, "")


@pytest.mark.parametrize("stdin_text", ["", "{", "not json", "[]", "null", '"Bash"', "{}",
                                        '{"tool_name": "Bash"}', '{"tool_name": "Bash", "tool_input": null}',
                                        '{"tool_name": "Bash", "tool_input": {"command": 5}}'])
def test_malformed_json_allowed(stdin_text):
    result = run_hook(stdin_text)
    assert (result.returncode, result.stderr) == (0, "")


@pytest.mark.parametrize("command", ["", "   \n", None])
def test_empty_command_allowed(command):
    result = run_hook(bash_payload(command))
    assert (result.returncode, result.stderr) == (0, "")


CPU_LIMIT_S = 2  # CPU seconds, not wall: a loaded host cannot fail these; the healthy runs use under 0.5


# The hook with its own BUDGET_S taken away; argv[1] is its path.
UNBUDGETED = ("import importlib.util, sys; s = importlib.util.spec_from_file_location('wait_guard', sys.argv[1]); "
              "m = importlib.util.module_from_spec(s); s.loader.exec_module(m); m.BUDGET_S = float('inf'); "
              "sys.exit(m.main())")


def run_cpu_bounded(stdin_text: str, own_budget: bool = True):
    """The hook under a CPU-time limit: a run that needs more is killed (negative returncode). The wall timeout only
    ends a hook that hangs without using CPU. At its own BUDGET_S the hook fails open, and whether a large parse ends
    inside it depends on the speed of the CPU: a run that asserts the finding passes own_budget=False, which leaves
    the CPU limit as the one bound."""
    def limit():
        resource.setrlimit(resource.RLIMIT_CPU, (CPU_LIMIT_S, CPU_LIMIT_S))

    hook = [str(SCRIPT)] if own_budget else ["-c", UNBUDGETED, str(SCRIPT)]
    return subprocess.run([sys.executable, "-I", *hook], input=stdin_text, capture_output=True, text=True,
                          preexec_fn=limit, timeout=120)


def test_200kb_command_returns_within_its_cpu_limit():
    """Linear work only: a slower parse is killed by the CPU limit (no test reads a clock)."""
    big = "echo hello world; " * 11_500
    assert len(big) >= 200_000
    assert run_cpu_bounded(bash_payload(big)).returncode in (0, 2)
    nested = ("echo 'a b' \"c $(echo d)\" | cat; " * 6_000) + "until false; do sleep 1; done"
    assert run_cpu_bounded(bash_payload(nested)).returncode in (0, 2)
    assert run_cpu_bounded(bash_payload(nested), own_budget=False).returncode == 2


class FakeTime:
    """The hook's clocks: each read of the named one moves it a second on, the other stands still."""

    def __init__(self, fast):
        self.fast, self.now = fast, 0.0

    def _read(self, name):
        if name == self.fast:
            self.now += 1.0
            return self.now
        return 0.0

    def monotonic(self):
        return self._read("monotonic")

    def process_time(self):
        return self._read("process_time")


def load_hook():
    spec = importlib.util.spec_from_file_location("wait_guard", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_wall_time_lost_to_a_loaded_host_does_not_spend_the_budget(monkeypatch):
    mod = load_hook()
    monkeypatch.setattr(mod, "time", FakeTime("monotonic"))
    assert mod.check("until false; do sleep 1; done") == [1]


def test_the_budget_still_stops_a_parse_that_uses_the_cpu_too_long(monkeypatch):
    mod = load_hook()
    monkeypatch.setattr(mod, "time", FakeTime("process_time"))
    with pytest.raises(mod.Stop):
        mod.check("until false; do sleep 1; done")


@pytest.mark.parametrize("pattern", ["(a+)+$", "(.*a){12}x"])
def test_pathological_pgrep_pattern_returns_without_stalling(pattern):
    """The regex runs under a timer and fails open; unguarded this takes over a minute."""
    command = f"pgrep -f '{pattern}'; echo {'a' * 60}!"
    result = run_hook(bash_payload(command), limit=5)
    assert (result.returncode, result.stderr) == (0, "")


def test_settings_entry_is_valid_json_matcher_bash():
    entry = json.loads((HOOKS / "settings-pretooluse.json").read_text())
    assert entry["matcher"] == "Bash"
    assert entry["hooks"] == [{"type": "command",
                               "command": 'python3 "$HOME/.claude/hooks/orchkit-bash-wait-guard.py"'}]


# --- rule 4 (0.6.2): a standalone `sleep N` poll that then reads a log or background output -------------------
# Pilot evidence (pilot plan 2): build seats polled with `sleep 100; tail <task>.output` in separate calls.
POLL_REFUSE = [
    "sleep 100; cat /tmp/claude-1002/proj/tasks/b2r9w2duz.output | tail -5",
    "sleep 60; tail -5 /tmp/x/tasks/ba6x48l82.output",
    "sleep 30 && tail -c 400 build.log",
    "cd /repo && sleep 45\ngrep -c passed .scratch/run.log",
    "sleep 90 ; tail -n 20 /tmp/b.out | cut -c1-200",
    "bash -c 'sleep 30; tail -3 gate.txt'",
    "sleep 1m; head -5 /tmp/run.log",
    "timeout 110 sleep 100; tail -5 /tmp/x/tasks/b1.output",   # review F4: the form rule 4's own message points to
    "timeout -k 5 110 sleep 100; cat /tmp/x/tasks/b1.output | tail -3",
    "sleep 10; tail -5 build.log",                              # the 10 s boundary
    "sleep 20; less run.log",
    "timeout 100 bash -c 'sleep 30; tail x.log'",               # a bounded -c script is still a sleep poll
    "sleep -- 30; tail x.log",                                  # an option word before the duration
    "sleep 1d; tail x.log",
    "sleep 30; echo waited; tail -5 x.log",                     # a harmless command between the sleep and the read
    "sleep 45; cd /repo && grep -c passed x.log",
    "sleep 30; date; wc -l x.log",
    "sleep 30; sed -n 1,20p report.md",
    "sleep 30; rg -c ok x.log",
    "N=3; sleep 30; tail x.log",
    "grep -n foo src/a.py; sleep 100; tail -5 /tmp/x/tasks/b1.output",   # re-check R1: an unrelated earlier read explains nothing
    "cat /dev/null; sleep 100; tail -5 /tmp/x/tasks/b1.output",
    "tail -1 x.log; sleep 30; tail -1 y.log",                              # a different file after the sleep: a wait for y.log
    "grep -c ok x.log; sleep 30; grep -c ok y.log",                        # the same pattern is not the same file
]
POLL_ALLOW = [
    "sleep 9; tail -5 build.log",                                 # under the 10 s boundary
    "sleep 20; grep -c pattern",                                  # a pattern and no file: it reads stdin
    "sleep 20; tail -n 5",                                        # a digit is not a file
    "sleep 30; for f in a b; do echo $f; done; cat x.log",        # a loop between them: not at once
    "timeout 100 bash -c 'until grep -q ok x.log; do sleep 3; done'; sleep 15; tail x.log",  # a bounded wait came first
    "nohup ./server.sh > server.log 2>&1 & sleep 15; tail -5 server.log",  # a startup settle after a background launch
    "tail -1 x.log; sleep 30; tail -1 x.log",                     # a read, a sleep and a read: a rate, not a wait
    "sleep 30; git status; tail x.log",                           # an unrelated command breaks the pair
    "sleep 100",                                                  # no reader in the same call: not provably a poll
    "sleep 2; tail -5 build.log",                                 # a short settle, not a poll
    "sleep 1; curl -s http://127.0.0.1:8765/health",              # a settle before a health probe, no log read
    "tail -5 build.log; sleep 60",                                # the read comes first
    "echo 'sleep 60; tail -5 build.log'",                         # quoted text, not a command
    "timeout 270 bash -c 'until grep -q passed run.log; do sleep 3; done'; tail -4 run.log",  # rule 1's safe form
    "timeout 270 bash -c 'until grep -q passed run.log; do sleep 15; done'; tail -4 run.log",  # a long loop sleep stays rule 1's
    "while ! grep -q ok run.log; do sleep 30; done; tail -3 run.log",  # an untimed loop is rule 1's alone (see the next test)
    "for i in 1 2 3; do sleep 20; tail -1 run.log; done",         # a loop is rule 1's concern, not rule 4's
    "git log --oneline | head -3; sleep 20; make test",
    "sleep 60; cp qj.orig quickjump.js; python3 edit.py; grep -n jump src/quickjump.js",  # the read is not what the sleep waits for
    "cat > note.txt <<'EOF_a'\nsleep 60; tail -5 build.log\nEOF_a",  # heredoc body is data
    "timeout 120 pytest tests/ -q 2>&1 | tail -5",                # the safe form
    "orchkit wait report.md --timeout 100; tail -3 report.md",
]


@pytest.mark.parametrize("command", POLL_REFUSE)
def test_rule4_refuses_a_standalone_sleep_poll_of_a_log(command):
    result = run_hook(bash_payload(command))
    assert result.returncode == 2, command
    lines = result.stderr.strip().splitlines()
    assert len(lines) == 1 and SAFE_FORM.match(lines[0]) and "(rule 4)" in lines[0], result.stderr
    assert "run the job itself" in lines[0] and "end the turn" in lines[0] and "240000" in lines[0], result.stderr


@pytest.mark.parametrize("command", [c for c in POLL_ALLOW if c.startswith("while")])
def test_rule4_stays_off_a_loops_own_sleep(command):
    result = run_hook(bash_payload(command))
    rules = sorted(int(SAFE_FORM.match(line).group(1)) for line in result.stderr.strip().splitlines())
    assert result.returncode == 2 and rules == [1], result.stderr


@pytest.mark.parametrize("command", [c for c in POLL_ALLOW if not c.startswith("while")])
def test_rule4_allows_what_is_not_a_standalone_sleep_poll(command):
    result = run_hook(bash_payload(command))
    assert (result.returncode, result.stderr) == (0, ""), command


def test_rule4_leaves_rules_1_to_3_unchanged_when_combined():
    result = run_hook(bash_payload("pkill -f 'pkill -f'; sleep 30; tail -3 run.log"))
    rules = sorted(int(SAFE_FORM.match(line).group(1)) for line in result.stderr.strip().splitlines())
    assert result.returncode == 2 and rules == [2, 4], result.stderr
    # an untimed loop before the sleep is rule 1's alone: the loop explains the wait
    result = run_hook(bash_payload("until grep -q ok run.log; do sleep 5; done; sleep 30; tail -3 run.log"))
    rules = sorted(int(SAFE_FORM.match(line).group(1)) for line in result.stderr.strip().splitlines())
    assert result.returncode == 2 and rules == [1], result.stderr


# --- T5: the loop rule reads the loop's own condition; remedies name no project script --------------------------
def _remedies():
    spec = importlib.util.spec_from_file_location("orchkit_bash_wait_guard", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.RULES


def test_no_remedy_names_a_project_script():
    assert all("scripts/orch" not in text for pair in _remedies().values() for text in pair)


def test_rule1_remedy_names_the_blocking_command():
    remedy = _remedies()[1][1]
    assert remedy == "No watch loop: run the job itself as the blocking command."
    result = run_hook(bash_payload("until grep -q ok run.log; do sleep 5; done"))
    assert f"Use: {remedy}" in result.stderr


@pytest.mark.parametrize("command", ["until grep -q ok run.log; do sleep 5; done", "sleep 30; tail -3 run.log"])
@pytest.mark.parametrize("installed", [True, False])
def test_only_the_main_session_is_told_to_wait_once_in_the_background(command, installed, tmp_path, monkeypatch):
    if installed:
        tool = tmp_path / ".claude" / "tools" / "await.py"
        tool.parent.mkdir(parents=True)
        tool.write_text("")
    monkeypatch.setenv("HOME", str(tmp_path))
    main = run_hook(agent_payload(command, agent_id=None))
    assert main.returncode == 2 and "start the job with run_in_background" in main.stderr
    assert ("~/.claude/tools/await.py" in main.stderr) is installed
    sub = run_hook(agent_payload(command, timeout=170000))
    assert sub.returncode == 2 and "run_in_background" not in sub.stderr and "await.py" not in sub.stderr


def test_rule4_remedy_names_the_blocking_command():
    assert _remedies()[4][1] == "No sleep: run the job itself as the blocking command."


@pytest.mark.parametrize("command", [
    "while (( n < 60 )); do sleep 5; n=$((n+1)); done",
    "until (( SECONDS >= 300 )); do sleep 5; done",
    "while [[ $n -le 20 ]]; do pgrep -x foo; sleep 5; n=$((n+1)); done",
    "while test $n -ne 10; do sleep 5; n=$((n+1)); done",
    "while [ $n -lt 60 ]\ndo\n  sleep 5\n  n=$((n+1))\ndone",
])
def test_loop_whose_own_condition_compares_a_number_is_allowed(command):
    result = run_hook(bash_payload(command))
    assert (result.returncode, result.stderr) == (0, ""), command


@pytest.mark.parametrize("command", [
    "while true; do sleep 5; done",
    "while ! grep -q ok run.log; do sleep 5; done",
    "while grep -ne x f; do sleep 5; done",                                     # a grep option is not a comparison
    "while true; do (( n < 60 )) || break; sleep 5; done",                      # the bound is in the body
    "while [ $n -lt 3 ]; do until [ -f done.flag ]; do sleep 5; done; n=$((n+1)); done",  # an unbounded inner loop
])
def test_loop_without_a_counter_or_deadline_condition_is_refused(command):
    result = run_hook(bash_payload(command))
    rules = sorted(int(SAFE_FORM.match(line).group(1)) for line in result.stderr.strip().splitlines())
    assert result.returncode == 2 and rules == [1], (command, result.stderr)


# --- T5 fix round 1: a bound is a deadline or a counter the body assigns; strings and comments do not count ---
@pytest.mark.parametrize("command", [
    "while (( n == 60 )); do sleep 5; n=$((n+1)); done",
    "while (( n != 60 )); do sleep 5; n=$((n+1)); done",
    "while (( n >= 60 )); do sleep 5; n=$((n+1)); done",
    "while (( n++ < 60 )); do sleep 5; done",
    "while (( ++n <= 60 )); do sleep 5; done",
    "while (( n+=1, n < 60 )); do sleep 5; done",
    "while (( n < 60 )); do sleep 5; ((n++)); done",
    "while (( n < 60 )); do sleep 5; ((n+=2)); done",
    "while [ $n -lt 60 ]; do sleep 5; let n++; done",
    "while [ \"$n\" -lt 60 ]; do sleep 5; n=$((n+1)); done",
    "while [ ${n} -lt 60 ]; do sleep 5; n=$((n+1)); done",
    "until [ \"$SECONDS\" -ge 300 ]; do sleep 5; done",
    "until [ $SECONDS -ge $end ]; do sleep 5; done",
    "until [ $(date +%s) -ge $end ]; do sleep 5; done",
    "until [ $end -le `date +%s` ]; do sleep 5; done",
    "while [ -f lock ] && [ $n -lt 60 ]; do sleep 5; n=$((n+1)); done",
    "while echo $((n<3)) >/dev/null && (( n < 60 )); do sleep 5; n=$((n+1)); done",
])
def test_loop_with_a_deadline_or_an_assigned_counter_is_allowed(command):
    result = run_hook(bash_payload(command))
    assert (result.returncode, result.stderr) == (0, ""), command


@pytest.mark.parametrize("command", [
    "while [ $n -lt 60 ]; do sleep 5; done",                                    # compared, never assigned
    "n=0; while [ $n -lt 60 ]; do sleep 5; done",                               # assigned before the loop only
    "while (( n < 60 )); do sleep 5; done",
    "while n=$(pgrep -c foo); [ $n -gt 0 ]; do sleep 5; done",                  # a plain assignment in the condition is no counter
    "while [ $(pgrep -c foo) -gt 0 ]; do sleep 5; done",
    "while [ \"$(pgrep -c foo)\" -gt 0 ]; do sleep 5; done",
    "while [ $(wc -l < f) -lt 100 ]; do sleep 5; done",
    "while [ `pgrep -c foo` -gt 0 ]; do sleep 5; done",
    "while (( $(pgrep -c foo) > 0 )); do sleep 5; done",
    "while [ -f lock ] || [ $n -lt 60 ]; do sleep 5; n=$((n+1)); done",
    "while [ $n -lt 60 ] || true; do sleep 5; n=$((n+1)); done",
    "while grep -q \"((a<b))\" f; do sleep 5; done",
    "while echo '(( n < 60 ))' | grep -q x; do sleep 5; n=$((n+1)); done",
    "while [ -f x ] # (( n<3 ))\ndo sleep 5; n=$((n+1)); done",
    "while [ -f x ] # [ $n -lt 3 ]\ndo sleep 5; n=$((n+1)); done",
    "while [ -f \"a -lt b\" ]; do sleep 5; n=$((n+1)); done",
    "while [ -f x ] && echo -lt; do sleep 5; n=$((n+1)); done",
    "while echo $((n<3)) >/dev/null; do sleep 5; n=$((n+1)); done",             # $(( )) is an expansion, not a test
    "while [ '$SECONDS' -ge 300 ]; do sleep 5; done",                           # a single-quoted name is a literal
])
def test_loop_whose_condition_is_no_deadline_or_assigned_counter_is_refused(command):
    result = run_hook(bash_payload(command))
    rules = sorted(int(SAFE_FORM.match(line).group(1)) for line in result.stderr.strip().splitlines())
    assert result.returncode == 2 and rules == [1], (command, result.stderr)


@pytest.mark.parametrize("loop", ["while true; do sleep 1; ", "while [ $n -lt 3 ]; do sleep 1; n=5; ",
                                  "while true; "])
def test_6000_unclosed_loops_return_within_their_cpu_limit(loop):
    """Rule 1 stays linear: 6000 unclosed loops (about 144 KB) once took 21 s, far past the CPU limit."""
    big = loop * 6000
    assert len(big) >= 60_000
    assert run_cpu_bounded(bash_payload(big)).returncode in (0, 2)
    if "sleep" in loop and "n=" not in loop:
        assert run_cpu_bounded(bash_payload(big), own_budget=False).returncode == 2


# --- T5 bound rule, one minimal pair per clause ------------------------------------------------------------------
# Each clause has an allow row bounded by that clause alone and a refuse row that differs from it in one place and
# breaks only that clause (every other clause still holds, so the clause is the only reason for the refusal).
# A mutant that drops or loosens one clause flips at least one row of its pair.
BOUND_RULE_CASES = [
    # clause                 expect    command
    # test-form operators and commands: [ ], [[ ]], test, each of the six operators
    ("op-lt",           "allow",  "while [ $n -lt 60 ]; do sleep 5; n=$((n+1)); done"),
    ("op-lt",           "refuse", "while [ $n -lt 60 ]; do sleep 5; done"),
    ("op-le",           "allow",  "while [[ $n -le 20 ]]; do sleep 5; n=$((n+1)); done"),
    ("op-le",           "refuse", "while [[ $n -le 20 ]]; do sleep 5; done"),
    ("op-gt",           "allow",  "while [ $n -gt 0 ]; do sleep 5; n=$((n-1)); done"),
    ("op-gt",           "refuse", "while [ $n -gt 0 ]; do sleep 5; done"),
    ("op-ge",           "allow",  "until [ $n -ge 60 ]; do sleep 5; n=$((n+1)); done"),
    ("op-ge",           "refuse", "until [ $n -ge 60 ]; do sleep 5; done"),
    ("op-eq",           "allow",  "until [ $n -eq 10 ]; do sleep 5; n=$((n+1)); done"),
    ("op-eq",           "refuse", "until [ $n -eq 10 ]; do sleep 5; done"),
    ("op-ne",           "allow",  "while test $n -ne 10; do sleep 5; n=$((n+1)); done"),
    ("op-ne",           "refuse", "while test $n -ne 10; do sleep 5; done"),
    ("test-needs-bracket", "allow",  "while ! [ $n -ge 60 ]; do sleep 5; n=$((n+1)); done"),
    ("test-needs-bracket", "refuse", "while grep -ne $n f; do sleep 5; n=$((n+1)); done"),
    ("test-and-chain",  "allow",  "while [ -f lock ] && [ $n -lt 60 ]; do sleep 5; n=$((n+1)); done"),
    ("test-and-chain",  "refuse", "while [ -f lock ] && echo $n -lt 60; do sleep 5; n=$((n+1)); done"),
    # arithmetic operators: (( )), each of the six operators; $(( )) is an expansion, not a test
    ("op-arith-lt",     "allow",  "while (( n < 60 )); do sleep 5; n=$((n+1)); done"),
    ("op-arith-lt",     "refuse", "while (( n < 60 )); do sleep 5; done"),
    ("op-arith-le",     "allow",  "while (( n <= 60 )); do sleep 5; ((n++)); done"),
    ("op-arith-le",     "refuse", "while (( n <= 60 )); do sleep 5; done"),
    ("op-arith-gt",     "allow",  "while (( n > 0 )); do sleep 5; ((n--)); done"),
    ("op-arith-gt",     "refuse", "while (( n > 0 )); do sleep 5; done"),
    ("op-arith-ge",     "allow",  "until (( n >= 60 )); do sleep 5; ((n+=2)); done"),
    ("op-arith-ge",     "refuse", "until (( n >= 60 )); do sleep 5; done"),
    ("op-arith-eq",     "allow",  "until (( n == 60 )); do sleep 5; let n++; done"),
    ("op-arith-eq",     "refuse", "until (( n == 60 )); do sleep 5; done"),
    ("op-arith-ne",     "allow",  "while (( n != 60 )); do sleep 5; n=$((n+1)); done"),
    ("op-arith-ne",     "refuse", "while (( n != 60 )); do sleep 5; done"),
    ("arith-expansion", "allow",  "while echo $((n<3)) >/dev/null && (( n < 60 )); do sleep 5; n=$((n+1)); done"),
    ("arith-expansion", "refuse", "while echo $((n<3)) >/dev/null; do sleep 5; n=$((n+1)); done"),
    ("arith-and-split", "allow",  "while (( x && n < 3 )); do sleep 5; n=$((n+1)); done"),
    ("arith-and-split", "refuse", "while (( n && x < 3 )); do sleep 5; n=$((n+1)); done"),
    ("arith-comma-split", "allow",  "while (( n+=1, n < 60 )); do sleep 5; done"),
    ("arith-comma-split", "refuse", "while (( n, x < 60 )); do sleep 5; n=$((n+1)); done"),
    # (a) a deadline: $SECONDS or $(date +%s), either side, either syntax
    ("deadline-seconds-test",  "allow",  "until [ $SECONDS -ge 300 ]; do sleep 5; done"),
    ("deadline-seconds-test",  "refuse", "until [ $SECOND -ge 300 ]; do sleep 5; done"),
    ("deadline-seconds-arith", "allow",  "until (( SECONDS >= 300 )); do sleep 5; done"),
    ("deadline-seconds-arith", "refuse", "until (( SECOND >= 300 )); do sleep 5; done"),
    ("deadline-right-side",    "allow",  "until [ $end -le $SECONDS ]; do sleep 5; done"),
    ("deadline-right-side",    "refuse", "until [ $end -le $SECOND ]; do sleep 5; done"),
    ("deadline-right-arith",   "allow",  "until (( end <= SECONDS )); do sleep 5; done"),
    ("deadline-right-arith",   "refuse", "until (( end <= SECOND )); do sleep 5; done"),
    ("deadline-in-expression", "allow",  "until (( end - SECONDS <= 0 )); do sleep 5; done"),
    ("deadline-in-expression", "refuse", "until (( end - SECOND <= 0 )); do sleep 5; done"),
    ("deadline-quotes",        "allow",  "until [ \"$SECONDS\" -ge 300 ]; do sleep 5; done"),
    ("deadline-quotes",        "refuse", "until [ '$SECONDS' -ge 300 ]; do sleep 5; done"),
    ("deadline-date-test",     "allow",  "until [ $(date +%s) -ge $end ]; do sleep 5; done"),
    ("deadline-date-test",     "refuse", "until [ $(date +%S) -ge $end ]; do sleep 5; done"),
    ("deadline-date-arith",    "allow",  "until (( $(date +%s) >= end )); do sleep 5; done"),
    ("deadline-date-arith",    "refuse", "until (( $(date) >= end )); do sleep 5; done"),
    ("deadline-date-backtick", "allow",  "until [ $end -le `date +%s` ]; do sleep 5; done"),
    ("deadline-date-backtick", "refuse", "until [ $end -le `date` ]; do sleep 5; done"),
    ("deadline-date-exact",    "allow",  "until (( $(date +%s) - start >= 300 )); do sleep 5; done"),
    ("deadline-date-exact",    "refuse", "until (( $(date +%s; pgrep -c x) - start >= 300 )); do sleep 5; done"),
    # (b) a counter: a variable the loop body assigns, or one the condition itself increments
    ("counter-body-forms",     "allow",  "while [ $n -lt 60 ]; do sleep 5; let n+=1; done"),
    ("counter-body-forms",     "refuse", "while [ $n -lt 60 ]; do sleep 5; let m+=1; done"),
    ("counter-exact-name",     "allow",  "while [ ${n} -lt 60 ]; do sleep 5; n=$((n+1)); done"),
    ("counter-exact-name",     "refuse", "while [ ${n} -lt 60 ]; do sleep 5; nn=$((nn+1)); done"),
    ("counter-quoted-brace",   "allow",  "while [ \"${n}\" -lt 60 ]; do sleep 5; n=$((n+1)); done"),
    ("counter-quoted-brace",   "refuse", "while [ '${n}' -lt 60 ]; do sleep 5; n=$((n+1)); done"),
    ("counter-not-before",     "allow",  "n=0; while [ $n -lt 60 ]; do sleep 5; n=$((n+1)); done"),
    ("counter-not-before",     "refuse", "n=0; while [ $n -lt 60 ]; do sleep 5; done"),
    ("counter-not-after",      "allow",  "while [ $n -lt 60 ]; do sleep 5; n=$((n+1)); done; echo ok"),
    ("counter-not-after",      "refuse", "while [ $n -lt 60 ]; do sleep 5; done; n=$((n+1))"),
    ("counter-not-compare",    "allow",  "while [ $n -lt 60 ]; do sleep 5; (( n += 1 )); done"),
    ("counter-not-compare",    "refuse", "while [ $n -lt 60 ]; do sleep 5; (( n == 5 )) && echo five; done"),
    ("counter-not-in-comment", "allow",  "while [ $n -lt 60 ]; do sleep 5\n  n=$((n+1))\ndone"),
    ("counter-not-in-comment", "refuse", "while [ $n -lt 60 ]; do sleep 5\n  # n=$((n+1))\ndone"),
    ("counter-cond-increment", "allow",  "while (( n++ < 60 )); do sleep 5; done"),
    ("counter-cond-increment", "refuse", "while n=$(pgrep -c foo); [ $n -gt 0 ]; do sleep 5; done"),
    ("counter-pre-increment",  "allow",  "while (( ++n <= 60 )); do sleep 5; done"),
    ("counter-pre-increment",  "refuse", "while (( +n <= 60 )); do sleep 5; done"),
    # any other command substitution is never a bound, even when a counter name sits inside it
    ("subst-test",             "allow",  "while [ $n -lt 100 ]; do sleep 5; n=$((n+1)); done"),
    ("subst-test",             "refuse", "while [ $(wc -l < $n) -lt 100 ]; do sleep 5; n=$((n+1)); done"),
    ("subst-test-quoted",      "allow",  "while [ \"$n\" -lt 100 ]; do sleep 5; n=$((n+1)); done"),
    ("subst-test-quoted",      "refuse", "while [ \"$(cat $n)\" -lt 100 ]; do sleep 5; n=$((n+1)); done"),
    ("subst-test-prefix",      "allow",  "while [ x$n -lt 100 ]; do sleep 5; n=$((n+1)); done"),
    ("subst-test-prefix",      "refuse", "while [ x$(cat $n) -lt 100 ]; do sleep 5; n=$((n+1)); done"),
    ("subst-arith",            "allow",  "while (( n < 5 )); do sleep 5; n=$((n+1)); done"),
    ("subst-arith",            "refuse", "while (( $(cat $n) < 5 )); do sleep 5; n=$((n+1)); done"),
    ("subst-arith-backtick",   "allow",  "while (( n < 5 )); do sleep 5; n=$((n+1)); done"),
    ("subst-arith-backtick",   "refuse", "while (( `cat $n` < 5 )); do sleep 5; n=$((n+1)); done"),
    ("subst-nested",           "allow",  "while (( n < 5 )); do sleep 5; n=$((n+1)); done"),
    ("subst-nested",           "refuse", "while (( $(cat $(echo $n)) < 5 )); do sleep 5; n=$((n+1)); done"),
    # any || in the condition (outside strings and comments) makes it unbounded; || elsewhere does not
    ("or-test",                "allow",  "while [ $n -lt 60 ] && true; do sleep 5; n=$((n+1)); done"),
    ("or-test",                "refuse", "while [ $n -lt 60 ] || true; do sleep 5; n=$((n+1)); done"),
    ("or-inside-brackets",     "allow",  "while [[ $n -lt 60 && -f x ]]; do sleep 5; n=$((n+1)); done"),
    ("or-inside-brackets",     "refuse", "while [[ $n -lt 60 || -f x ]]; do sleep 5; n=$((n+1)); done"),
    ("or-arith",               "allow",  "while (( n < 60 && x )); do sleep 5; n=$((n+1)); done"),
    ("or-arith",               "refuse", "while (( n < 60 || x )); do sleep 5; n=$((n+1)); done"),
    ("or-in-string",           "allow",  "while [ $n -lt 60 ] && grep -q \"a||b\" f; do sleep 5; n=$((n+1)); done"),
    ("or-in-string",           "refuse", "while [ $n -lt 60 ] && grep -q a||b f; do sleep 5; n=$((n+1)); done"),
    ("or-in-comment",          "allow",  "while (( n < 60 )) # x || y\ndo sleep 5; n=$((n+1)); done"),
    ("or-in-comment",          "refuse", "while (( n < 60 )) || y\ndo sleep 5; n=$((n+1)); done"),
    ("or-in-body",             "allow",  "while [ $n -lt 60 ]; do sleep 5 || true; n=$((n+1)); done"),
    ("or-in-body",             "refuse", "while [ $n -lt 60 ] || false; do sleep 5; n=$((n+1)); done"),
    # quoted strings and comments are not conditions
    ("string-not-test",        "allow",  "while [ $n -lt 60 ] && grep -q x f; do sleep 5; n=$((n+1)); done"),
    ("string-not-test",        "refuse", "while grep -q \"[ $n -lt 60 ]\" f; do sleep 5; n=$((n+1)); done"),
    ("string-not-arith",       "allow",  "while (( n < 60 )) && grep -q x f; do sleep 5; n=$((n+1)); done"),
    ("string-not-arith",       "refuse", "while echo '(( n < 60 ))' | grep -q x; do sleep 5; n=$((n+1)); done"),
    ("comment-not-test",       "allow",  "while [ $n -lt 3 ] # check\ndo sleep 5; n=$((n+1)); done"),
    ("comment-not-test",       "refuse", "while [ -f x ] # [ $n -lt 3 ]\ndo sleep 5; n=$((n+1)); done"),
    # the loop: its own condition, its own body, its own done
    ("own-condition",          "allow",  "while [ $n -lt 60 ]; do [ -f x ] && break; sleep 5; n=$((n+1)); done"),
    ("own-condition",          "refuse", "while true; do [ $n -ge 60 ] && break; sleep 5; n=$((n+1)); done"),
    ("loop-ends-at-done",      "allow",  "while true; do echo hi; break; done; sleep 5"),
    ("loop-ends-at-done",      "refuse", "while true; do echo hi; sleep 5; done"),
    ("unclosed-loop",          "allow",  "while [ $n -lt 60 ]; do sleep 5; n=$((n+1))"),
    ("unclosed-loop",          "refuse", "while true; do sleep 5"),
    ("nested-inner",           "allow",  "while [ $n -lt 3 ]; do until [ $SECONDS -ge 9 ]; do sleep 5; done; n=$((n+1)); done"),
    ("nested-inner",           "refuse", "while [ $n -lt 3 ]; do until [ -f done.flag ]; do sleep 5; done; n=$((n+1)); done"),
    ("nested-counter",         "allow",  "while [ $m -lt 9 ]; do sleep 5; for k in 1 2; do m=$((m+1)); done; done"),
    ("nested-counter",         "refuse", "while [ $m -lt 9 ]; do sleep 5; while [ $k -lt 2 ]; do k=$((k+1)); done; done"),
    # the normalizer's escape, `$((`, `$name`, `#` clauses and the extractor's separators (review B5 to B9)
    ("string-escaped-quote",   "allow",  "while grep -q \"a\\\"b\" f && [ $n -lt 60 ]; do sleep 5; n=$((n+1)); done"),
    ("string-escaped-quote",   "refuse", "while grep -q \"a\\\" [ $n -lt 60 ]\" f; do sleep 5; n=$((n+1)); done"),
    ("arith-expansion-operand", "allow",  "while [ $((n+1)) -lt 60 ]; do sleep 5; n=$((n+1)); done"),
    ("arith-expansion-operand", "refuse", "while [ $((x+1)) -lt 60 ]; do sleep 5; n=$((n+1)); done"),
    ("counter-not-dollar-name", "allow",  "while [ $n -lt 60 ]; do sleep 5; n=5; done"),
    ("counter-not-dollar-name", "refuse", "while [ $n -lt 60 ]; do sleep 5; [ \"$n\" = 5 ] && echo five; done"),
    ("comment-needs-boundary", "allow",  "while [ $# -gt 0 ] && [ $n -lt 60 ]; do sleep 5; n=$((n+1)); done"),
    ("comment-needs-boundary", "refuse", "while [ -f x ] && [ $n -lt 3 ] # [ $m -lt 3 ] || x\ndo sleep 5; done"),
    ("comment-after-separator", "allow",  "while [ $n -lt 60 ];# a || b\ndo sleep 5; n=$((n+1)); done"),
    ("comment-after-separator", "refuse", "while [ -f x ];# [ $n -lt 3 ]\ndo sleep 5; n=$((n+1)); done"),
    ("arith-second-group",     "allow",  "while (( x )) && (( n < 60 )); do sleep 5; n=$((n+1)); done"),
    ("arith-second-group",     "refuse", "while (( n )) && (( x < 60 )); do sleep 5; n=$((n+1)); done"),
    ("test-after-command",     "allow",  "while echo x; [ $n -lt 60 ]; do sleep 5; n=$((n+1)); done"),
    ("test-after-command",     "refuse", "while echo x; [ -f lock ]; do sleep 5; n=$((n+1)); done"),
    ("test-after-newline",     "allow",  "while true\n[ $n -lt 60 ]\ndo sleep 5; n=$((n+1)); done"),
    ("test-after-newline",     "refuse", "while true\n[ -f lock ]\ndo sleep 5; n=$((n+1)); done"),
    ("test-after-pipe",        "allow",  "while echo | [ $n -lt 60 ]; do sleep 5; n=$((n+1)); done"),
    ("test-after-pipe",        "refuse", "while echo | [ -f lock ]; do sleep 5; n=$((n+1)); done"),
    ("counter-cond-compound-op", "allow",  "while (( n -= 1, n > 0 )); do sleep 5; done"),
    ("counter-cond-compound-op", "refuse", "while (( n = 1, n > 0 )); do sleep 5; done"),
    # minor: rows for clauses the review found cheap to pin (M12, M13)
    ("subst-escaped-paren",    "allow",  "while [ $(echo \\)) -ge $SECONDS ]; do sleep 5; done"),
    ("subst-escaped-paren",    "refuse", "while [ $(echo \\) n) -lt 60 ]; do sleep 5; n=$((n+1)); done"),
    ("date-extra-space",       "allow",  "while [ $(date  +%s) -lt $end ]; do sleep 5; done"),
    ("date-extra-space",       "refuse", "while [ $(date  +%s -d x) -lt $end ]; do sleep 5; done"),
    ("left-operand-needed",    "allow",  "while [ $n -lt 60 ]; do sleep 5; n=$((n+1)); done"),
    ("left-operand-needed",    "refuse", "while [ -lt $n ]; do sleep 5; n=$((n+1)); done"),
    ("sleep-in-quoted-body",   "allow",  "while [ $n -lt 60 ]; do bash -c 'sleep 5'; n=$((n+1)); done"),
    ("sleep-in-quoted-body",   "refuse", "while true; do bash -c 'sleep 5'; done"),
]


@pytest.mark.parametrize("clause,expect,command", BOUND_RULE_CASES,
                         ids=[f"{c}-{e}" for c, e, _ in BOUND_RULE_CASES])
def test_bound_rule_clause(clause, expect, command):
    result = run_hook(bash_payload(command))
    if expect == "allow":
        assert (result.returncode, result.stderr) == (0, ""), command
    else:
        rules = sorted(int(SAFE_FORM.match(line).group(1)) for line in result.stderr.strip().splitlines())
        assert result.returncode == 2 and rules == [1], (command, result.stderr)


def test_every_bound_clause_has_an_allow_and_a_refuse_row():
    by_clause = {}
    for clause, expect, _ in BOUND_RULE_CASES:
        by_clause.setdefault(clause, set()).add(expect)
    assert all(v == {"allow", "refuse"} for v in by_clause.values()), by_clause


# --- Task 6 (C1): subagent Bash calls (payload carries agent_id); warn-only build ---------------------------------
RULE5_WHAT = "a subagent's background Bash call"
LONGER = ("if Claude Code moves it to the background, end your turn with no tool call: the completion notice wakes "
          "you (CI: `gh pr checks --watch`; a process already running: `orchkit wait-pid PID`)")
RULE5_SAFE = f"run the job itself as one foreground call with the Bash tool's timeout (up to 170000 ms); {LONGER}."


def agent_payload(command="make test", agent_id="agent-1", **tool_input) -> str:
    data = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
            "tool_input": {"command": command, **tool_input}}
    if agent_id is not None:
        data["agent_id"] = agent_id
    return json.dumps(data)


def test_subagent_background_call_is_refused_by_rule_5():
    result = run_hook(agent_payload(run_in_background=True, timeout=170000))
    assert result.returncode == 2 and result.stdout == ""
    assert result.stderr == f"orchkit: refused: {RULE5_WHAT} (rule 5). Use: {RULE5_SAFE}\n"
    assert SAFE_FORM.match(result.stderr.strip())


def test_subagent_background_call_with_a_rule_hit_lists_both_rules():
    result = run_hook(agent_payload("until grep -q ok run.log; do sleep 5; done", run_in_background=True))
    rules = sorted(int(SAFE_FORM.match(line).group(1)) for line in result.stderr.strip().splitlines())
    assert result.returncode == 2 and rules == [1, 5], result.stderr


def test_subagent_call_without_timeout_gets_a_note_and_no_updated_input():
    result = run_hook(agent_payload())
    assert (result.returncode, result.stderr) == (0, "")
    out = json.loads(result.stdout)
    assert set(out) == {"hookSpecificOutput"}
    inner = out["hookSpecificOutput"]
    assert inner["hookEventName"] == "PreToolUse"
    assert "timeout: 170000" in inner["additionalContext"]
    assert "updatedInput" not in inner


@pytest.mark.parametrize("extra", [{}, {"run_in_background": False}, {"run_in_background": None}])
def test_subagent_foreground_call_without_timeout_is_noted_not_refused(extra):
    result = run_hook(agent_payload(**extra))
    assert result.returncode == 0 and "timeout: 170000" in result.stdout


def test_subagent_call_with_a_timeout_is_silent():
    result = run_hook(agent_payload(timeout=120000))
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")


@pytest.mark.parametrize("timeout, noted", [(None, True), (0, False)])
def test_a_null_timeout_is_unset_and_a_zero_timeout_is_set(timeout, noted):
    result = run_hook(agent_payload(timeout=timeout))
    assert result.returncode == 0 and ("timeout: 170000" in result.stdout) is noted


def test_subagent_rule_1_to_4_refusals_stay_as_before():
    result = run_hook(agent_payload("until grep -q ok run.log; do sleep 5; done"))
    assert result.returncode == 2 and result.stdout == ""
    assert [int(SAFE_FORM.match(line).group(1)) for line in result.stderr.strip().splitlines()] == [1]


@pytest.mark.parametrize("item", CORPUS, ids=[c["id"] for c in CORPUS])
def test_main_session_corpus_unchanged_by_the_subagent_rule(item):
    plain = run_hook(bash_payload(item["command"]))
    assert plain.stdout == ""
    result = run_hook(agent_payload(item["command"], agent_id=None, timeout=1000))
    assert (result.returncode, result.stdout, result.stderr) == (plain.returncode, "", plain.stderr)


def test_main_session_background_call_is_not_refused_and_gets_no_note():
    result = run_hook(agent_payload(agent_id=None, run_in_background=True))
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    result = run_hook(agent_payload(agent_id=None))
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")


@pytest.mark.parametrize("flag", ["true", 1, "yes", [True]])
def test_non_boolean_run_in_background_is_not_refused(flag):
    for aid in ("agent-1", None):
        result = run_hook(agent_payload(agent_id=aid, run_in_background=flag, timeout=1000))
        assert (result.returncode, result.stdout, result.stderr) == (0, "", ""), (flag, aid)


@pytest.mark.parametrize("stdin_text", ['{"agent_id": "a", "tool_name": "Bash"}',
                                        '{"agent_id": "a", "tool_name": "Bash", '
                                        '"tool_input": {"command": "x", "run_in_background": true',
                                        '{"agent_id": "a", "tool_name": "Bash", "tool_input": []}',
                                        '{"agent_id": 5, "tool_name": "Bash", "tool_input": {"command": 3}}'])
def test_subagent_malformed_payload_fails_open(stdin_text):
    result = run_hook(stdin_text)
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")


def _load_guard(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_rule5_is_listed_in_the_docstring_and_the_rules_table():
    mod = _load_guard("orchkit_bash_wait_guard_r5")
    assert mod.RULES[5] == (RULE5_WHAT, RULE5_SAFE)
    assert "  5. " in mod.__doc__
    assert mod.SUBAGENT_TIMEOUT_UPDATES_INPUT is False


def test_takes_effect_build_adds_updated_input(monkeypatch, capsys):
    import io
    mod = _load_guard("orchkit_bash_wait_guard_te")
    monkeypatch.setattr(mod, "SUBAGENT_TIMEOUT_UPDATES_INPUT", True)
    monkeypatch.setattr(sys, "stdin", io.StringIO(agent_payload("make test", description="d")))
    assert mod.main() == 0
    inner = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
    assert inner["updatedInput"] == {"command": "make test", "description": "d", "timeout": 170000}


# --- the advice stays inside the guard's own limits (240 s; 170 s for a subagent) -------
MAIN_MAX_MS, SUBAGENT_MAX_MS = 240000, 170000


def advised_ms(text):
    return [int(n) for n in re.findall(r"(?<!\d)(\d{5,})(?!\d)", text)]


@pytest.mark.parametrize("command", ["until grep -q ok run.log; do sleep 5; done", "sleep 30; tail -3 run.log"])
def test_a_refusal_names_the_limit_of_the_session_that_made_the_call(command):
    main = run_hook(agent_payload(command, agent_id=None)).stderr
    assert advised_ms(main) == [MAIN_MAX_MS] and "run_in_background" in main and "nohup" not in main
    sub = run_hook(agent_payload(command, timeout=1000)).stderr
    assert advised_ms(sub) == [SUBAGENT_MAX_MS] and "run_in_background" not in sub and LONGER in sub
    assert len(main.splitlines()) == len(sub.splitlines()) == 1


def test_no_subagent_text_advises_more_than_the_subagent_limit():
    note = run_hook(agent_payload()).stdout
    background = run_hook(agent_payload(run_in_background=True)).stderr
    for text in (note, background):
        assert advised_ms(text) and max(advised_ms(text)) <= SUBAGENT_MAX_MS, text
        assert LONGER in text, text
    assert _load_guard("orchkit_bash_wait_guard_cap").SUBAGENT_TIMEOUT <= SUBAGENT_MAX_MS


def test_no_message_tells_anyone_to_poll_or_wait_in_steps():
    mod = _load_guard("orchkit_bash_wait_guard_texts")
    texts = [t for pair in mod.RULES.values() for t in pair]
    texts += [mod.__doc__, mod.SUBAGENT_LIMIT, mod.SUBAGENT_NOTE, mod.MAIN_WAIT, mod.MAIN_WAIT_TOOL]
    for text in texts:
        assert not re.search(r"in steps|nohup|detach|poll loop|until \.\.\.|until \[", text, re.I), text
