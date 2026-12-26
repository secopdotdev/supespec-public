import os
import re
import shutil
import subprocess
import sys
import textwrap
import time

import pytest
from pathlib import Path

from orchkit import parallel

TOOLKIT = Path(__file__).resolve().parents[2] / "plugins" / "supespec"


def ctx(tmp_path):
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    return {"state_dir": state}


def dead_pid():
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


CHILD = textwrap.dedent("""
    import os, sys, time
    sys.path.insert(0, {toolkit!r})
    from pathlib import Path
    from orchkit import parallel
    state, log, name, hold = Path(sys.argv[1]), sys.argv[2], sys.argv[3], float(sys.argv[4])
    kind = sys.argv[5]
    argv = [kind, "acquire"] + ([name] if kind == "slot" else []) + ["--pid", str(os.getpid()), "--wait-s", "20"]
    if kind == "slot":
        argv += ["--max", "1"]
    rc = parallel.main(argv, {{"state_dir": state}})
    with open(log, "a") as fh:
        fh.write(f"in {{os.getpid()}} {{time.time()}}\\n")
    time.sleep(hold)
    with open(log, "a") as fh:
        fh.write(f"out {{os.getpid()}} {{time.time()}}\\n")
    parallel.main([kind, "release"] + ([name] if kind == "slot" else []) + ["--pid", str(os.getpid())], {{"state_dir": state}})
    sys.exit(rc)
""")


def race(tmp_path, kind):
    state = ctx(tmp_path)["state_dir"]
    log = tmp_path / "race.log"
    script = tmp_path / "child.py"
    script.write_text(CHILD.format(toolkit=str(TOOLKIT)))
    procs = [subprocess.Popen([sys.executable, "-I", str(script), str(state), str(log), "suite", "1.0", kind]) for _ in range(2)]
    assert [p.wait(timeout=60) for p in procs] == [0, 0]
    rows = [line.split() for line in log.read_text().splitlines()]
    assert [r[0] for r in rows] == ["in", "out", "in", "out"], rows  # never two inside at once
    assert rows[0][1] == rows[1][1] and rows[2][1] == rows[3][1] and rows[0][1] != rows[2][1]
    assert float(rows[2][2]) >= float(rows[1][2])


def test_slot_blocks_beyond_max(tmp_path):
    race(tmp_path, "slot")


def test_slot_max_two_allows_two_holders(tmp_path, capsys):
    c = ctx(tmp_path)
    assert parallel.main(["slot", "acquire", "suite", "--max", "2", "--pid", str(os.getpid())], c) == 0
    assert parallel.main(["slot", "acquire", "suite", "--max", "2", "--pid", str(os.getppid())], c) == 0
    assert parallel.main(["slot", "acquire", "suite", "--max", "2", "--pid", "1"], c) == 1
    assert "BUSY" in capsys.readouterr().out


def test_slot_released_on_holder_death(tmp_path, capsys):
    c = ctx(tmp_path)
    holder = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        assert parallel.main(["slot", "acquire", "suite", "--max", "1", "--pid", str(holder.pid)], c) == 0
        assert parallel.main(["slot", "acquire", "suite", "--max", "1", "--pid", str(os.getpid())], c) == 1
    finally:
        holder.kill()
        holder.wait()
    capsys.readouterr()
    assert parallel.main(["slot", "acquire", "suite", "--max", "1", "--pid", str(os.getpid())], c) == 0
    out = capsys.readouterr().out
    assert "RECLAIMED" in out and str(holder.pid) in out  # reported, not silent


def test_slot_release_by_non_holder_is_refused(tmp_path):
    c = ctx(tmp_path)
    assert parallel.main(["slot", "acquire", "suite", "--pid", str(os.getpid())], c) == 0
    assert parallel.main(["slot", "release", "suite", "--pid", "1"], c) == 1
    assert parallel.main(["slot", "release", "suite", "--pid", str(os.getpid())], c) == 0


def test_merge_lock_serialises(tmp_path):
    race(tmp_path, "merge-lock")


def test_merge_lock_stale_is_reported_never_stolen(tmp_path, capsys):
    c = ctx(tmp_path)
    pid = dead_pid()
    lock = c["state_dir"] / "merge.lock"
    lock.write_text(f"pid={pid}\nticks=1\nat=1.0\n")
    before = lock.read_text()
    assert parallel.main(["merge-lock", "acquire", "--pid", str(os.getpid())], c) == 1
    err = capsys.readouterr()
    assert "STALE" in err.out + err.err and str(pid) in err.out + err.err
    assert lock.read_text() == before  # not stolen
    assert parallel.main(["merge-lock", "release", "--pid", str(os.getpid())], c) == 1  # not the holder
    assert lock.read_text() == before
    assert parallel.main(["merge-lock", "release", "--force"], c) == 0  # explicit, operator-chosen
    assert not lock.exists()
    assert parallel.main(["merge-lock", "acquire", "--pid", str(os.getpid())], c) == 0


def test_merge_lock_busy_with_live_holder(tmp_path, capsys):
    c = ctx(tmp_path)
    assert parallel.main(["merge-lock", "acquire", "--pid", str(os.getpid())], c) == 0
    assert parallel.main(["merge-lock", "acquire", "--pid", str(os.getppid())], c) == 1
    assert "BUSY" in capsys.readouterr().out



# ---------------------------------------------------------------- owner token + lease (separate agent Bash calls)

LAUNCHER = TOOLKIT / "bin" / "orchkit"
T0 = 1_000_000.0


def orchkit(tmp_path, *argv, now=T0, **extra_env):
    """One agent Bash call: a fresh launcher process, its own pid, gone when it returns."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("ORCHKIT_") and k != "PYTHONPATH"}
    env["ORCHKIT_NOW"] = str(now)
    env["ORCHKIT_TEST_CLOCK"] = "1"  # without it a production call ignores ORCHKIT_NOW
    env.update(extra_env)
    return subprocess.run([str(LAUNCHER), *argv], capture_output=True, text=True, env=env,
                          cwd=tmp_path / "work", timeout=60)


@pytest.mark.launcher_python
def test_a_claim_outlives_the_bash_call_that_took_it(tmp_path):
    a = orchkit(tmp_path, "slot", "acquire", "suite", "--owner", "tok-a")
    assert a.returncode == 0 and a.stdout.startswith("OK slot suite 1/1 held by owner tok-a"), a.stdout + a.stderr
    b = orchkit(tmp_path, "slot", "acquire", "suite", "--owner", "tok-b")  # another call, while the lease is live
    assert b.returncode == 1 and "BUSY slot suite" in b.stdout and "tok-a" in b.stdout, b.stdout + b.stderr
    assert "RECLAIMED" not in b.stdout and "EXPIRED" not in b.stdout
    refused = orchkit(tmp_path, "slot", "release", "suite", "--owner", "tok-b")
    assert refused.returncode == 1
    assert orchkit(tmp_path, "slot", "acquire", "suite", "--owner", "tok-b").returncode == 1  # still held
    assert orchkit(tmp_path, "slot", "release", "suite", "--owner", "tok-a").returncode == 0
    c = orchkit(tmp_path, "slot", "acquire", "suite", "--owner", "tok-b")
    assert c.returncode == 0 and "held by owner tok-b" in c.stdout, c.stdout + c.stderr


@pytest.mark.launcher_python
def test_acquire_without_an_owner_makes_one_and_prints_it(tmp_path):
    a = orchkit(tmp_path, "slot", "acquire", "suite")
    assert a.returncode == 0, a.stdout + a.stderr
    token = [ln for ln in a.stdout.splitlines() if ln.startswith("owner=")][0].split("=", 1)[1]
    assert token and token in a.stdout.splitlines()[0]
    assert orchkit(tmp_path, "slot", "acquire", "suite").returncode == 1  # a second call makes another owner: BUSY
    assert orchkit(tmp_path, "slot", "release", "suite", "--owner", token).returncode == 0


@pytest.mark.launcher_python
def test_a_session_wide_owner_in_the_environment_is_not_an_owner(tmp_path):
    shared = {"ORCHKIT_OWNER": "env-tok"}
    a = orchkit(tmp_path, "slot", "acquire", "suite", **shared)
    b = orchkit(tmp_path, "slot", "acquire", "suite", **shared)
    assert a.returncode == 0 and "env-tok" not in a.stdout, a.stdout
    assert b.returncode == 1 and "BUSY" in b.stdout and "env-tok" not in b.stdout, b.stdout  # the made-up tokens differ
    assert orchkit(tmp_path, "slot", "release", "suite", **shared).returncode == 64  # needs the printed token


@pytest.mark.launcher_python
def test_release_and_renew_need_an_owner(tmp_path):
    for verb in ("release", "renew"):
        r = orchkit(tmp_path, "slot", verb, "suite")
        assert r.returncode == 64 and "--owner" in r.stderr, (verb, r.stdout, r.stderr)
    assert orchkit(tmp_path, "slot", "acquire", "suite", "--owner", "a", "--pid", "1").returncode == 64
    assert orchkit(tmp_path, "slot", "acquire", "suite", "--ttl", "0").returncode == 64
    assert orchkit(tmp_path, "slot", "acquire", "suite", "--ttl", "abc").returncode == 64


@pytest.mark.launcher_python
def test_an_expired_lease_is_taken_over_loudly_never_silently(tmp_path):
    assert orchkit(tmp_path, "slot", "acquire", "suite", "--owner", "tok-a", "--ttl", "60").returncode == 0
    live = orchkit(tmp_path, "slot", "acquire", "suite", "--owner", "tok-b", now=T0 + 59)
    assert live.returncode == 1 and "BUSY" in live.stdout
    late = orchkit(tmp_path, "slot", "acquire", "suite", "--owner", "tok-b", now=T0 + 61)
    assert late.returncode == 0, late.stdout + late.stderr
    assert "EXPIRED" in late.stdout and "tok-a" in late.stdout and "held by owner tok-b" in late.stdout
    gone = orchkit(tmp_path, "slot", "release", "suite", "--owner", "tok-a", now=T0 + 62)  # the old owner no longer holds it
    assert gone.returncode == 1


@pytest.mark.launcher_python
def test_renew_extends_the_lease_and_only_for_the_owner(tmp_path):
    assert orchkit(tmp_path, "slot", "acquire", "suite", "--owner", "tok-a", "--ttl", "60").returncode == 0
    assert orchkit(tmp_path, "slot", "renew", "suite", "--owner", "tok-b", now=T0 + 10).returncode == 1
    r = orchkit(tmp_path, "slot", "renew", "suite", "--owner", "tok-a", "--ttl", "600", now=T0 + 50)
    assert r.returncode == 0 and "RENEWED slot suite" in r.stdout, r.stdout + r.stderr
    assert orchkit(tmp_path, "slot", "acquire", "suite", "--owner", "tok-b", now=T0 + 500).returncode == 1  # would have lapsed
    assert orchkit(tmp_path, "slot", "acquire", "suite", "--owner", "tok-b", now=T0 + 700).returncode == 0
    taken = orchkit(tmp_path, "slot", "renew", "suite", "--owner", "tok-a", now=T0 + 701)  # tok-b holds it now
    assert taken.returncode == 1 and "tok-a" in taken.stderr


@pytest.mark.launcher_python
def test_renew_after_expiry_works_while_nobody_took_the_slot(tmp_path):
    assert orchkit(tmp_path, "slot", "acquire", "suite", "--owner", "tok-a", "--ttl", "60").returncode == 0
    assert orchkit(tmp_path, "slot", "renew", "suite", "--owner", "tok-a", now=T0 + 90).returncode == 0
    assert orchkit(tmp_path, "slot", "acquire", "suite", "--owner", "tok-b", now=T0 + 91).returncode == 1


@pytest.mark.launcher_python
def test_the_same_owner_acquiring_again_is_busy_never_a_co_holder(tmp_path):
    assert orchkit(tmp_path, "slot", "acquire", "suite", "--owner", "tok-a", "--ttl", "60").returncode == 0
    again = orchkit(tmp_path, "slot", "acquire", "suite", "--owner", "tok-a", "--ttl", "600", now=T0 + 50)
    assert again.returncode == 1 and "BUSY" in again.stdout and "tok-a" in again.stdout, again.stdout + again.stderr
    assert "renew" in again.stdout  # the way to extend a lease
    # the refused acquire did not extend the lease
    assert orchkit(tmp_path, "slot", "acquire", "suite", "--owner", "tok-b", now=T0 + 70).returncode == 0


@pytest.mark.launcher_python
def test_the_same_owner_cannot_take_a_second_slot_of_a_max_two_pool(tmp_path):
    assert orchkit(tmp_path, "slot", "acquire", "suite", "--max", "2", "--owner", "tok-a").returncode == 0
    again = orchkit(tmp_path, "slot", "acquire", "suite", "--max", "2", "--owner", "tok-a")
    assert again.returncode == 1 and "tok-a" in again.stdout
    assert orchkit(tmp_path, "slot", "acquire", "suite", "--max", "2", "--owner", "tok-b").returncode == 0


@pytest.mark.launcher_python
def test_the_same_token_from_two_separate_processes_second_one_fails(tmp_path):
    first = orchkit(tmp_path, "slot", "acquire", "suite", "--owner", "executor-sonnet")
    second = orchkit(tmp_path, "slot", "acquire", "suite", "--owner", "executor-sonnet")
    assert (first.returncode, second.returncode) == (0, 1), (first.stdout, second.stdout, second.stderr)
    assert "BUSY" in second.stdout and "executor-sonnet" in second.stdout
    lock_first = orchkit(tmp_path, "merge-lock", "acquire", "--owner", "executor-sonnet")
    lock_second = orchkit(tmp_path, "merge-lock", "acquire", "--owner", "executor-sonnet")
    assert (lock_first.returncode, lock_second.returncode) == (0, 1)
    assert "BUSY" in lock_second.stdout and "executor-sonnet" in lock_second.stdout


@pytest.mark.launcher_python
def test_the_same_token_raced_from_two_processes_lets_exactly_one_in(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith("ORCHKIT_") and k != "PYTHONPATH"}
    procs = [subprocess.Popen([str(LAUNCHER), "slot", "acquire", "suite", "--owner", "same"], env=env, cwd=tmp_path / "work",
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) for _ in range(4)]
    codes = sorted(p.wait(timeout=60) for p in procs)
    for p in procs:
        p.stdout.close()
    assert codes == [0, 1, 1, 1]


@pytest.mark.launcher_python
def test_a_production_call_ignores_orchkit_now(tmp_path):
    """No test flag: a far-future ORCHKIT_NOW must not make a live lease look ended."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("ORCHKIT_") and k != "PYTHONPATH"}
    run = lambda *a, **e: subprocess.run([str(LAUNCHER), *a], capture_output=True, text=True, cwd=tmp_path / "work", timeout=60,
                                         env={**env, **e})
    assert run("slot", "acquire", "suite", "--owner", "tok-a", "--ttl", "60").returncode == 0
    far = run("slot", "acquire", "suite", "--owner", "tok-b", ORCHKIT_NOW=str(10**10))
    assert far.returncode == 1 and "BUSY" in far.stdout and "EXPIRED" not in far.stdout, far.stdout
    merge = run("merge-lock", "acquire", "--owner", "m1", "--ttl", "60")
    assert merge.returncode == 0
    assert "STALE" not in run("merge-lock", "acquire", "--owner", "m2", ORCHKIT_NOW=str(10**10)).stdout


@pytest.mark.launcher_python
def test_slot_max_two_with_tokens(tmp_path):
    for tok in ("a", "b"):
        assert orchkit(tmp_path, "slot", "acquire", "suite", "--max", "2", "--owner", tok).returncode == 0
    assert orchkit(tmp_path, "slot", "acquire", "suite", "--max", "2", "--owner", "c").returncode == 1
    assert orchkit(tmp_path, "slot", "release", "suite", "--owner", "a").returncode == 0
    assert orchkit(tmp_path, "slot", "acquire", "suite", "--max", "2", "--owner", "c").returncode == 0


@pytest.mark.launcher_python
def test_a_pid_bound_claim_still_follows_its_process_not_a_lease(tmp_path):
    holder = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        assert orchkit(tmp_path, "slot", "acquire", "suite", "--pid", str(holder.pid)).returncode == 0
        far = orchkit(tmp_path, "slot", "acquire", "suite", "--owner", "x", now=T0 + 10**7)  # no lease on a pid claim
        assert far.returncode == 1 and "BUSY" in far.stdout
    finally:
        holder.kill()
        holder.wait()
    dead = orchkit(tmp_path, "slot", "acquire", "suite", "--owner", "x")
    assert dead.returncode == 0 and "RECLAIMED" in dead.stdout and str(holder.pid) in dead.stdout


@pytest.mark.launcher_python
def test_merge_lock_lease_busy_then_stale_never_stolen(tmp_path):
    assert orchkit(tmp_path, "merge-lock", "acquire", "--owner", "m1", "--ttl", "60").returncode == 0
    busy = orchkit(tmp_path, "merge-lock", "acquire", "--owner", "m2", now=T0 + 30)
    assert busy.returncode == 1 and "BUSY" in busy.stdout and "m1" in busy.stdout
    assert orchkit(tmp_path, "merge-lock", "release", "--owner", "m2", now=T0 + 30).returncode == 1
    stale = orchkit(tmp_path, "merge-lock", "acquire", "--owner", "m2", now=T0 + 61)
    assert stale.returncode == 1 and "STALE" in stale.stdout and "m1" in stale.stdout  # expired is reported, not taken
    renewed = orchkit(tmp_path, "merge-lock", "renew", "--owner", "m1", "--ttl", "600", now=T0 + 62)
    assert renewed.returncode == 0 and "RENEWED merge lock" in renewed.stdout
    assert orchkit(tmp_path, "merge-lock", "acquire", "--owner", "m2", now=T0 + 63).returncode == 1
    assert orchkit(tmp_path, "merge-lock", "release", "--owner", "m1", now=T0 + 64).returncode == 0
    assert orchkit(tmp_path, "merge-lock", "acquire", "--owner", "m2", now=T0 + 65).returncode == 0


@pytest.mark.launcher_python
def test_merge_lock_expired_lease_is_cleared_only_by_force(tmp_path):
    assert orchkit(tmp_path, "merge-lock", "acquire", "--owner", "m1", "--ttl", "60").returncode == 0
    assert orchkit(tmp_path, "merge-lock", "acquire", "--owner", "m2", now=T0 + 99).returncode == 1
    assert orchkit(tmp_path, "merge-lock", "release", "--force", now=T0 + 99).returncode == 0
    assert orchkit(tmp_path, "merge-lock", "acquire", "--owner", "m2", now=T0 + 100).returncode == 0

PLAN = """# Plan

### Task 1: A

**Files:**
- Create: `src/a.py` with two verbs:
  - `tool x|y`, nested
- Test: `tests/test_a.py`

- [ ] **Step 1:** do it

### Task 2: B

**Files:**
- Modify: `src/a.py:10-20`
- Test: `tests/test_b.py`

### Task 3: C

**Files:**
- Create: `src/c.py`, `src/d.py`
"""


def test_waves_split_overlapping_files(tmp_path, capsys):
    plan = tmp_path / "plan.md"
    plan.write_text(PLAN)
    assert parallel.main(["waves", str(plan)], ctx(tmp_path)) == 0
    out = capsys.readouterr().out.splitlines()
    assert out == ["wave 1: Task 1, Task 3", "wave 2: Task 2"]


def test_waves_declared_overlap_exits_1(tmp_path, capsys):
    plan = tmp_path / "plan.md"
    plan.write_text("## Wave 1\n" + PLAN)
    assert parallel.main(["waves", str(plan)], ctx(tmp_path)) == 1
    assert "OVERLAP" in capsys.readouterr().out


def test_waves_cli_dispatch(tmp_path):
    plan = tmp_path / "plan.md"
    plan.write_text(PLAN)
    r = subprocess.run([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(TOOLKIT)!r}); from orchkit import cli; sys.exit(cli.main(['waves', {str(plan)!r}]))"],
                       cwd=tmp_path, capture_output=True, text=True, env={"HOME": str(tmp_path), "PATH": os.environ["PATH"]})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "wave 1: Task 1, Task 3" in r.stdout


def test_usage_errors(tmp_path):
    c = ctx(tmp_path)
    assert parallel.main([], c) == 64
    assert parallel.main(["slot", "acquire"], c) == 64
    assert parallel.main(["slot", "acquire", "../x"], c) == 64
    assert parallel.main(["waves"], c) == 64
    assert parallel.main(["waves", str(tmp_path / "missing.md")], c) == 2


def test_the_docs_tell_agents_to_carry_an_owner_token_and_renew():
    for doc in (TOOLKIT / "README.md", TOOLKIT / "orchkit" / "README.md"):
        text = doc.read_text()
        assert "--owner" in text and "renew" in text, doc
    guide = (TOOLKIT / "orchkit" / "README.md").read_text()
    assert "separate Bash calls" in guide and "--ttl" in guide and "EXPIRED" in guide and "STALE" in guide
    assert "unique per claimant" in guide and "ORCHKIT_OWNER" not in guide and "agent's name" not in guide


UHH = Path(__file__).resolve().parent / "fixtures" / "plans" / "http-writes-files-consumes.md"  # made-up, long-plan shapes


def test_files_line_notes_and_symbols_are_not_files():
    tasks = {t["id"]: t for t in parallel.parse_plan(UHH.read_text())}
    assert all(f and not f.startswith(":") for t in tasks.values() for f in t["files"])  # a `:line` note is no file
    assert tasks["4"]["files"] == {
        "src/write_outcome.py", "src/steps/order_retry.py", "src/export.py", "tests/test_write_outcome.py",
        "tests/test_export.py", "tests/test_order_retry_export.py", "tests/test_order_gated_export.py",
    }  # no `AMBIGUOUS_HTTP_STATUSES`, `_attempt` or other symbol
    assert tasks["5"]["files"] == {
        "src/stock_client.py", "src/notifier.py", "scripts/stock-live-check.py", "tests/test_stock_client.py",
        "tests/test_stock_ratelimit_routing.py", "tests/test_notifier.py",
    }


def test_a_line_range_suffix_is_stripped_and_a_bare_line_note_is_dropped():
    plan = "### Task 1: a\n\n**Files:**\n- Modify: `run.py:3055-3063` (add `:632`, `_close_harvest`)\n- Test: `tests/t.py:10`\n"
    assert parallel.parse_plan(plan)[0]["files"] == {"run.py", "tests/t.py"}


def test_consumes_task_references_and_explicit_depends_become_dependencies():
    tasks = {t["id"]: t for t in parallel.parse_plan(UHH.read_text())}
    assert tasks["4"]["depends"] == {"3"} and tasks["5"]["depends"] == {"3"}
    assert tasks["6"]["depends"] == {"2", "3"} and tasks["7"]["depends"] == {"3"}
    assert tasks["1"]["depends"] == set()
    plan = "### Task 1: a\n\n**Files:**\n- Create: `a.py`\n\n### Task 2: b\n**Depends:** Task 1\n\n**Files:**\n- Create: `b.py`\n\n### Task 3: c\n- Depends: 1, 2\n"
    assert [t["depends"] for t in parallel.parse_plan(plan)] == [set(), {"1"}, {"1", "2"}]


def test_real_plan_waves_use_true_file_overlap_and_dependencies(tmp_path, capsys):
    assert parallel.main(["waves", str(UHH)], ctx(tmp_path)) == 0
    assert capsys.readouterr().out.splitlines() == [
        "wave 1: Task 1, Task 2, Task 3",
        "wave 2: Task 4, Task 5, Task 6, Task 8",
        "wave 3: Task 7",
    ]


def test_a_dependent_task_waits_for_its_dependency_even_with_disjoint_files(tmp_path, capsys):
    plan = tmp_path / "p.md"
    plan.write_text("### Task 1: a\n\n**Files:**\n- Create: `a.py`\n\n### Task 2: b\n\n**Files:**\n- Create: `b.py`\n- Consumes: Task 1 `thing`\n")
    assert parallel.main(["waves", str(plan)], ctx(tmp_path)) == 0
    assert capsys.readouterr().out.splitlines() == ["wave 1: Task 1", "wave 2: Task 2"]


def test_declared_waves_report_a_dependency_in_the_same_or_a_later_wave(tmp_path, capsys):
    plan = tmp_path / "p.md"
    plan.write_text("## Wave 1\n### Task 1: a\n**Files:**\n- Create: `a.py`\n### Task 2: b\n**Depends:** Task 1\n**Files:**\n- Create: `b.py`\n")
    assert parallel.main(["waves", str(plan)], ctx(tmp_path)) == 1
    assert "DEPENDS wave 1: Task 2 needs Task 1 (wave 1)" in capsys.readouterr().out


def test_a_task_with_no_depends_line_is_a_warning_not_a_failure(tmp_path, capsys):
    plan = tmp_path / "p.md"
    plan.write_text("### Task 1: a\n**Depends:** none\n**Pins:** none\n**Files:**\n- Create: `a.py`\n### Task 2: b\n**Pins:** none\n**Files:**\n- Create: `b.py`\n### Task 3: c\n- Depends: Task 1\n**Pins:** none\n**Files:**\n- Create: `c.py`\n")
    assert parallel.main(["waves", str(plan)], ctx(tmp_path)) == 0  # exit 0: a missing line never fails the run
    out, err = capsys.readouterr()
    assert out.splitlines() == ["wave 1: Task 1, Task 2", "wave 2: Task 3"]  # the wave lines are untouched
    assert err.splitlines() == ["WARN depends: Task 2 has no Depends line (write `Depends: none` if its Interfaces consume nothing)"]


def test_every_task_with_a_depends_line_draws_no_warning_and_declared_waves_warn_too(tmp_path, capsys):
    ok = tmp_path / "ok.md"
    ok.write_text("### Task 1: a\n**Depends:** none\n**Pins:** none\n**Files:**\n- Create: `a.py`\n### Task 2: b\n**Depends:** Task 1\n**Pins:** none\n**Files:**\n- Create: `b.py`\n")
    assert parallel.main(["waves", str(ok)], ctx(tmp_path)) == 0
    assert capsys.readouterr().err == ""
    declared = tmp_path / "declared.md"
    declared.write_text("## Wave 1\n### Task 1: a\n**Pins:** none\n**Files:**\n- Create: `a.py`\n### Task 2: b\n**Pins:** none\n**Files:**\n- Create: `b.py`\n")
    assert parallel.main(["waves", str(declared)], ctx(tmp_path)) == 0
    err = capsys.readouterr().err.splitlines()
    assert [ln.split(" has ")[0] for ln in err] == ["WARN depends: Task 1", "WARN depends: Task 2"]


SHARED_FILE_SHAPES = ["Makefile", "Dockerfile", ".gitignore", ".eslintrc", "LICENSE", "CODEOWNERS", "build.gradle",
                      "app/(auth)/login/page.tsx", "config/a=b.txt", "src/x.py", "src/x.py:12", "src/x.py:40-50"]


@pytest.mark.parametrize("shape", SHARED_FILE_SHAPES)
def test_two_tasks_sharing_any_file_shape_are_serialised_not_merged(tmp_path, capsys, shape):
    plan = tmp_path / "p.md"
    plan.write_text(f"### Task 1: a\n\n**Files:**\n- Modify: `{shape}`\n\n### Task 2: b\n\n**Files:**\n- Modify: `{shape}`\n")
    assert parallel.main(["waves", str(plan)], ctx(tmp_path)) == 0
    assert capsys.readouterr().out.splitlines() == ["wave 1: Task 1", "wave 2: Task 2"]


@pytest.mark.parametrize("shape", ["Makefile", "app/(auth)/login/page.tsx", "LICENSE"])
def test_declared_waves_report_overlap_on_any_file_shape(tmp_path, capsys, shape):
    plan = tmp_path / "p.md"
    plan.write_text(f"## Wave 1\n### Task 1: a\n**Files:**\n- Modify: `{shape}`\n### Task 2: b\n**Files:**\n- Modify: `{shape}`\n")
    assert parallel.main(["waves", str(plan)], ctx(tmp_path)) == 1
    assert f"OVERLAP wave 1: Task 1 and Task 2 both touch {shape}" in capsys.readouterr().out


def test_only_notes_outside_the_path_are_dropped():
    plan = ("### Task 1: a\n\n**Files:**\n"
            "- Modify: `Makefile` (target `lint`, `:12`); `app/(auth)/page.tsx:3-9` (`_sym` `:40`)\n"
            "- Test: `:77`\n")
    assert parallel.parse_plan(plan)[0]["files"] == {"Makefile", "app/(auth)/page.tsx"}


def test_depends_none_with_prose_adds_no_dependency():
    plan = "### Task 1: a\n\n### Task 2: b\nDepends: none (independent of section 1)\n\n### Task 3: c\n- Depends: n/a\n"
    assert [t["depends"] for t in parallel.parse_plan(plan)] == [set(), set(), set()]
    assert parallel.parse_plan("### Task 1: a\n\n### Task 2: b\n**Depends:** Task 1 (the schema), 1 and Task 1\n")[1]["depends"] == {"1"}


def test_a_dependency_on_a_later_task_is_reported(tmp_path, capsys):
    plan = tmp_path / "p.md"
    plan.write_text("### Task 3: a\n**Depends:** Task 5\n\n**Files:**\n- Create: `a.py`\n\n### Task 5: b\n\n**Files:**\n- Create: `b.py`\n")
    assert parallel.main(["waves", str(plan)], ctx(tmp_path)) == 1
    out = capsys.readouterr().out
    assert "DEPENDS: Task 3 needs Task 5, which comes later in the plan" in out


def test_waves_warns_on_a_task_with_no_pins_line(tmp_path, capsys):
    plan = tmp_path / "p.md"
    plan.write_text("### Task 1: a\n**Depends:** none\n**Files:**\n- Create: `a.py`\n### Task 2: b\n**Depends:** none\n**Pins:** none\n**Files:**\n- Create: `b.py`\n")
    assert parallel.main(["waves", str(plan)], ctx(tmp_path)) == 0
    out, err = capsys.readouterr()
    assert out.splitlines() == ["wave 1: Task 1, Task 2"]
    assert err.splitlines() == ["WARN Task 1: no Pins line"]


def test_waves_warns_on_a_pins_path_that_does_not_exist(tmp_path, capsys):
    (tmp_path / "t").mkdir()
    (tmp_path / "t" / "real.test.ts").write_text("")
    plan = tmp_path / "p.md"
    plan.write_text("### Task 1: a\n**Depends:** none\n**Pins:** `t/real.test.ts::it works`, `t/gone_test.go`, `t/new_spec.rb`, `t/gone2.py::test_x`\n"
                    "**Files:**\n- Create: `a.py`\n### Task 2: b\n**Depends:** none\n**Pins:** none\n**Files:**\n- Test: `t/new_spec.rb`\n")
    assert parallel.main(["waves", str(plan)], ctx(tmp_path)) == 0
    out, err = capsys.readouterr()
    assert out.splitlines() == ["wave 1: Task 1, Task 2"]
    assert err.splitlines() == ["WARN Task 1: Pins names a missing test path t/gone_test.go",
                                "WARN Task 1: Pins names a missing test path t/gone2.py"]


def test_waves_flags_an_empty_pins_line(tmp_path, capsys):
    plan = tmp_path / "p.md"
    plan.write_text("### Task 1: a\n**Depends:** none\n**Pins:**\n**Files:**\n- Create: `a.py`\n")
    assert parallel.main(["waves", str(plan)], ctx(tmp_path)) == 0
    assert capsys.readouterr().err.splitlines() == ["WARN Task 1: Pins is empty (write `Pins: none` if no test pins a seam)"]


def test_waves_accepts_pins_none(tmp_path, capsys):
    plan = tmp_path / "p.md"
    plan.write_text("### Task 1: a\n**Depends:** none\n**Pins:** none\n**Files:**\n- Create: `a.py`\n### Task 2: b\n**Depends:** none\n- Pins: None.\n**Files:**\n- Create: `b.py`\n")
    assert parallel.main(["waves", str(plan)], ctx(tmp_path)) == 0
    assert capsys.readouterr().err == ""


def test_waves_never_fails_on_a_plan_with_no_pins_lines(tmp_path, capsys):
    plan = tmp_path / "p.md"
    plan.write_text("### Task 1: a\n**Depends:** none\n**Files:**\n- Create: `a.py`\n### Task 2: b\n**Depends:** Task 1\n**Files:**\n- Create: `b.py`\n")
    assert parallel.main(["waves", str(plan)], ctx(tmp_path)) == 0
    out, err = capsys.readouterr()
    assert out.splitlines() == ["wave 1: Task 1", "wave 2: Task 2"]
    assert err.splitlines() == ["WARN Task 1: no Pins line", "WARN Task 2: no Pins line"]


def test_waves_pins_path_may_sit_beside_the_repo_root_of_the_plan(tmp_path, capsys):
    (tmp_path / "docs" / "plans").mkdir(parents=True)
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "a_test.go").write_text("")
    plan = tmp_path / "docs" / "plans" / "p.md"
    plan.write_text("### Task 1: a\n**Depends:** none\n**Pins:** `tests/a_test.go` (TestA)\n**Files:**\n- Create: `a.go`\n")
    assert parallel.main(["waves", str(plan)], ctx(tmp_path)) == 0
    assert capsys.readouterr().err == ""


def test_waves_pins_accepts_line_suffix_and_unquoted_comma_lists(tmp_path, capsys):
    (tmp_path / "t").mkdir()
    for n in ("a.py", "b.py"):
        (tmp_path / "t" / n).write_text("")
    plan = tmp_path / "p.md"
    plan.write_text("### Task 1: a\n**Depends:** none\n**Pins:** `t/a.py:12`, `t/b.py test_b`\n**Files:**\n- Create: `x.py`\n"
                    "### Task 2: b\n**Depends:** none\n**Pins:** t/a.py::test_a, t/nope.py\n**Files:**\n- Create: `y.py`\n")
    assert parallel.main(["waves", str(plan)], ctx(tmp_path)) == 0
    assert capsys.readouterr().err.splitlines() == ["WARN Task 2: Pins names a missing test path t/nope.py"]


def test_waves_pins_path_resolves_from_the_working_directory(tmp_path, capsys, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "t").mkdir(parents=True)
    (repo / "t" / "a_test.go").write_text("")
    plan = tmp_path / "elsewhere" / "p.md"
    plan.parent.mkdir()
    plan.write_text("### Task 1: a\n**Depends:** none\n**Pins:** `t/a_test.go`\n**Files:**\n- Create: `x.go`\n")
    monkeypatch.chdir(repo)
    assert parallel.main(["waves", str(plan)], ctx(tmp_path)) == 0
    assert capsys.readouterr().err == ""


def test_pins_of_reads_both_backticked_and_plain_items():
    assert parallel.pins_of("etc/passwd, `README.md`") == ["README.md", "etc/passwd"]
    assert parallel.pins_of("`a/b.py::t`, c/d.go, `e/f.rb:3`") == ["a/b.py", "e/f.rb", "c/d.go"]
    assert parallel.pins_of("t/a.py::test_a, t/b.py") == ["t/a.py", "t/b.py"]
    assert parallel.pins_of("none") is None and parallel.pins_of("") == []


def test_pins_of_skips_a_command_and_a_bare_word():
    assert parallel.pins_of("`npm test -- x`") == []
    assert parallel.pins_of("go test ./..., cargo test foo") == []
    assert parallel.pins_of("`cargo test foo`, `go test`") == []
    assert parallel.pins_of("`Makefile`, `t/a_test.go`") == ["t/a_test.go"]


def test_waves_pins_ancestor_walk_stops_at_the_git_top_level(tmp_path, capsys, monkeypatch):
    (tmp_path / "etc").mkdir()
    (tmp_path / "etc" / "passwd").write_text("")  # beside the repo, outside it
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / "docs").mkdir()
    (repo / "t").mkdir()
    (repo / "t" / "a_test.go").write_text("")
    plan = repo / "docs" / "p.md"
    plan.write_text("### Task 1: a\n**Depends:** none\n**Pins:** `t/a_test.go`, `etc/passwd`\n**Files:**\n- Create: `x.go`\n")
    monkeypatch.chdir(repo)
    assert parallel.main(["waves", str(plan)], ctx(tmp_path)) == 0
    assert capsys.readouterr().err.splitlines() == ["WARN Task 1: Pins names a missing test path etc/passwd"]


def test_waves_pins_path_at_the_git_top_level_is_found_from_another_working_directory(tmp_path, capsys, monkeypatch):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / "docs" / "plans").mkdir(parents=True)
    (repo / "t").mkdir()
    (repo / "t" / "a_test.go").write_text("")
    plan = repo / "docs" / "plans" / "p.md"
    plan.write_text("### Task 1: a\n**Depends:** none\n**Pins:** `t/a_test.go`\n**Files:**\n- Create: `x.go`\n")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    assert parallel.main(["waves", str(plan)], ctx(tmp_path)) == 0
    assert capsys.readouterr().err == ""


# ---------------------------------------------------------------- orchkit pins: unlisted tests that pin a task's files

REPO = Path(__file__).resolve().parents[2]
PIN_LINE = re.compile(r"^WARN Task (\S+): tests mention (\S+) but are not in Pins or Files: (.+?)(?: \(\+(\d+) more\))?$")
SPEC_TEST_SEGMENTS = {"test", "tests", "spec", "specs", "__tests__"}  # the task's test-file rule, written out for the oracle


def git_env():
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def make_repo(tmp_path, files, untracked=()):
    """A temp git work tree: every path in `files` written and `git add`ed; `untracked` written only."""
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True, env=git_env(), capture_output=True)
    for rel, body in {**files, **dict.fromkeys(untracked, "registry\n")}.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    tracked = [rel for rel in files]
    if tracked:
        subprocess.run(["git", "-C", str(repo), "add", "--", *tracked], check=True, env=git_env(), capture_output=True)
    return repo


def pin_plan(tmp_path, *tasks):
    """tasks: dicts with modify/create/test path lists and pins (a list of paths, or None for `Pins: none`)."""
    out = ["# Plan", ""]
    for i, t in enumerate(tasks, 1):
        out += [f"### Task {i}: t{i}", "", "Depends: none"]
        pins = t.get("pins")
        out.append("Pins: " + (", ".join(f"`{p}`" for p in pins) if pins else "none"))
        out += ["", "**Files:**"]
        out += [f"- Modify: `{p}`" for p in t.get("modify", [])]
        out += [f"- Create: `{p}`" for p in t.get("create", [])]
        out += [f"- Test: `{p}`" for p in t.get("test", [])]
        out += ["", "- [ ] **Step 1:** do it", ""]
    plan = tmp_path / "plan.md"
    plan.write_text("\n".join(out))
    return plan


def run_pins(tmp_path, capsys, plan, root):
    rc = parallel.main(["pins", str(plan), "--root", str(root)], ctx(tmp_path))
    return rc, capsys.readouterr().out.splitlines()


def parsed(line):
    m = PIN_LINE.match(line)
    assert m, line
    tid, stem, paths, more = m.groups()
    return tid, stem, paths.split(", "), int(more or 0)


def oracle_tests(root, stem, skip=()):
    """Tracked test files of `root` (git ls-files) whose text mentions `stem` as a word, minus `skip`."""
    names = subprocess.run(["git", "-C", str(root), "ls-files"], capture_output=True, text=True, check=True, env=git_env()).stdout.splitlines()
    word = re.compile(rf"\b{re.escape(stem)}\b")
    found = []
    for rel in names:
        base = rel.rsplit("/", 1)[-1]
        if not (SPEC_TEST_SEGMENTS & set(rel.split("/")[:-1]) or re.match(r"test_|.+_test\.|.+\.test\.|.+\.spec\.", base)):
            continue
        p = root / rel
        if rel in skip or not p.is_file() or p.stat().st_size > 1_000_000:
            continue
        if word.search(p.read_text(encoding="utf-8", errors="ignore")):
            found.append(rel)
    return found


def test_pins_flags_unlisted_test_that_mentions_stem(tmp_path, capsys):
    repo = make_repo(tmp_path, {
        "src/registry.py": "x = 1\n",
        "tests/test_counts.py": "from src import registry\n",
        "tests/test_other.py": "nothing here\n",
        "tests/test_boundary.py": "preregistry registrys\n",  # `\bregistry\b` does not match inside a longer word
    })
    plan = pin_plan(tmp_path, {"modify": ["src/registry.py"]})
    rc, out = run_pins(tmp_path, capsys, plan, repo)
    assert rc == 0
    assert out == ["WARN Task 1: tests mention registry but are not in Pins or Files: tests/test_counts.py"]


def test_pins_quiet_when_listed_in_pins_or_files(tmp_path, capsys):
    repo = make_repo(tmp_path, {
        "src/registry.py": "x = 1\n",
        "tests/test_counts.py": "registry\n",
        "tests/test_files.py": "registry\n",
    })
    plan = pin_plan(tmp_path, {"modify": ["src/registry.py"], "test": ["tests/test_files.py"], "pins": ["tests/test_counts.py::test_one"]})
    rc, out = run_pins(tmp_path, capsys, plan, repo)
    assert (rc, out) == (0, [])


def test_pins_only_lists_tracked_files(tmp_path, capsys):
    repo = make_repo(tmp_path, {"src/registry.py": "x\n", "tests/test_a.py": "registry\n"}, untracked=["tests/test_untracked.py"])
    rc, out = run_pins(tmp_path, capsys, pin_plan(tmp_path, {"modify": ["src/registry.py"]}), repo)
    assert rc == 0 and [parsed(l)[2] for l in out] == [["tests/test_a.py"]]


def test_pins_ignores_create_only_and_short_stems(tmp_path, capsys):
    repo = make_repo(tmp_path, {
        "src/cli.py": "x\n",
        "tests/test_all.py": "registry cli\n",
    })
    plan = pin_plan(tmp_path, {"create": ["src/registry.py"]}, {"modify": ["src/cli.py"]})  # a Create: stem, then a 3-character Modify: stem
    rc, out = run_pins(tmp_path, capsys, plan, repo)
    assert (rc, out) == (0, [])


def test_pins_warns_for_a_four_character_stem(tmp_path, capsys):
    repo = make_repo(tmp_path, {"src/core.py": "x\n", "tests/test_a.py": "core\n"})
    rc, out = run_pins(tmp_path, capsys, pin_plan(tmp_path, {"modify": ["src/core.py"]}), repo)
    assert rc == 0 and [parsed(l)[:3] for l in out] == [("1", "core", ["tests/test_a.py"])]


@pytest.mark.parametrize("n, shown, more", [(5, 5, 0), (6, 5, 1), (8, 5, 3), (40, 5, 35)])
def test_pins_caps_at_five_paths(tmp_path, capsys, n, shown, more):
    names = [f"tests/test_m{i:02d}.py" for i in range(n)]
    repo = make_repo(tmp_path, {"src/registry.py": "x\n", **{p: "registry\n" for p in names}})
    rc, out = run_pins(tmp_path, capsys, pin_plan(tmp_path, {"modify": ["src/registry.py"]}), repo)
    assert rc == 0 and len(out) == 1  # one line for the task, however many tests match
    tid, stem, paths, rest = parsed(out[0])
    assert (tid, stem, len(paths), rest) == ("1", "registry", shown, more)
    assert len(set(paths)) == shown and set(paths) <= set(names)
    assert out[0].endswith(f"(+{more} more)") if more else "more" not in out[0]


@pytest.mark.parametrize("stem, ext", [("config", "py"), ("utils", "py"), ("index", "js")])
def test_pins_a_common_word_stem_floods_neither_the_line_nor_the_count(tmp_path, capsys, stem, ext):
    """Review Focus: a stem that is a common word lists at most 5 paths plus a count of the rest."""
    names = [f"tests/test_{stem}_{i}.py" for i in range(12)]
    repo = make_repo(tmp_path, {f"src/{stem}.{ext}": "x\n", **{p: f"use {stem}\n" for p in names}})
    rc, out = run_pins(tmp_path, capsys, pin_plan(tmp_path, {"modify": [f"src/{stem}.{ext}"]}), repo)
    assert rc == 0 and len(out) == 1
    assert parsed(out[0])[1] == stem
    assert len(parsed(out[0])[2]) == 5 and parsed(out[0])[3] == 7 and out[0].endswith("(+7 more)")


@pytest.mark.parametrize("stem", ["db", "ui", "app", "cli", "api"])
def test_pins_a_short_common_stem_with_many_matching_tests_is_silent(tmp_path, capsys, stem):
    repo = make_repo(tmp_path, {f"src/{stem}.py": "x\n", **{f"tests/test_{i}.py": f"{stem}\n" for i in range(12)}})
    rc, out = run_pins(tmp_path, capsys, pin_plan(tmp_path, {"modify": [f"src/{stem}.py"]}), repo)
    assert (rc, out) == (0, [])


def test_pins_uses_project_pattern(tmp_path, capsys):
    repo = make_repo(tmp_path, {
        "src/registry.py": "x\n",
        "tests/test_import.py": "import   registry\n",
        "tests/test_word.py": "registry = 1\n",  # a plain word match, not the project's pattern
        ".supespec/project-rules.md": "# Rules\n\nPin search: import\\s+{stem}\\b\n",
    })
    rc, out = run_pins(tmp_path, capsys, pin_plan(tmp_path, {"modify": ["src/registry.py"]}), repo)
    assert rc == 0 and [parsed(l)[2] for l in out] == [["tests/test_import.py"]]


def test_pins_the_stem_is_escaped_in_the_default_and_the_project_pattern(tmp_path, capsys):
    files = {"src/my.mod.py": "x\n", "tests/test_dot.py": "my.mod\n", "tests/test_any.py": "myXmod\n"}
    repo = make_repo(tmp_path, files)
    rc, out = run_pins(tmp_path, capsys, pin_plan(tmp_path, {"modify": ["src/my.mod.py"]}), repo)
    assert rc == 0 and [parsed(l)[2] for l in out] == [["tests/test_dot.py"]]
    (repo / ".supespec").mkdir()
    (repo / ".supespec" / "project-rules.md").write_text("Pin search: use\\s+{stem}\n")
    (repo / "tests" / "test_dot.py").write_text("use my.mod\n")
    (repo / "tests" / "test_any.py").write_text("use myXmod\n")
    rc, out = run_pins(tmp_path, capsys, pin_plan(tmp_path, {"modify": ["src/my.mod.py"]}), repo)
    assert rc == 0 and [parsed(l)[2] for l in out] == [["tests/test_dot.py"]]


def test_pins_language_neutral(tmp_path, capsys):
    repo = make_repo(tmp_path, {
        "pkg/registry.go": "package pkg\n",
        "pkg/registry_test.go": "package pkg\n// registry\n",
        "pkg/other.go": "registry\n",  # mentions the stem but is not a test file
    })
    rc, out = run_pins(tmp_path, capsys, pin_plan(tmp_path, {"modify": ["pkg/registry.go"]}), repo)
    assert rc == 0
    assert out == ["WARN Task 1: tests mention registry but are not in Pins or Files: pkg/registry_test.go"]


@pytest.mark.parametrize("path", [
    "tests/a.py", "test/a.c", "spec/a.rb", "specs/a.rb", "web/__tests__/a.ts", "pkg/deep/tests/a.go",
    "test_a.py", "pkg/test_a.py", "pkg/a_test.go", "web/a.test.ts", "web/a.spec.js",
])
def test_pins_recognises_a_test_file(tmp_path, capsys, path):
    repo = make_repo(tmp_path, {"src/registry.py": "x\n", path: "registry\n"})
    rc, out = run_pins(tmp_path, capsys, pin_plan(tmp_path, {"modify": ["src/registry.py"]}), repo)
    assert rc == 0 and [parsed(l)[2] for l in out] == [[path]]


@pytest.mark.parametrize("path", [
    "src/contest.py", "latest/a.py", "src/attest_helper.py", "docs/testing/a.md", "src/a_tests.py", "src/a.testing.ts", "src/inspector.py",
])
def test_pins_does_not_take_a_non_test_file_for_a_test(tmp_path, capsys, path):
    repo = make_repo(tmp_path, {"src/registry.py": "x\n", path: "registry\n"})
    rc, out = run_pins(tmp_path, capsys, pin_plan(tmp_path, {"modify": ["src/registry.py"]}), repo)
    assert (rc, out) == (0, [])


def test_pins_one_line_per_task_and_none_for_a_task_with_nothing_to_report(tmp_path, capsys):
    repo = make_repo(tmp_path, {
        "src/registry.py": "x\n", "src/ledger.py": "x\n",
        "tests/test_a.py": "registry\n", "tests/test_b.py": "ledger\n",
    })
    plan = pin_plan(tmp_path, {"modify": ["src/registry.py"]}, {"create": ["src/new.py"]}, {"modify": ["src/ledger.py"]})
    rc, out = run_pins(tmp_path, capsys, plan, repo)
    assert rc == 0 and [parsed(l)[:3] for l in out] == [("1", "registry", ["tests/test_a.py"]), ("3", "ledger", ["tests/test_b.py"])]


def test_pins_root_defaults_to_the_working_directory(tmp_path, capsys, monkeypatch):
    repo = make_repo(tmp_path, {"src/registry.py": "x\n", "tests/test_a.py": "registry\n"})
    plan = pin_plan(tmp_path, {"modify": ["src/registry.py"]})
    monkeypatch.chdir(repo)
    assert parallel.main(["pins", str(plan)], ctx(tmp_path)) == 0
    assert [parsed(l)[2] for l in capsys.readouterr().out.splitlines()] == [["tests/test_a.py"]]


def test_pins_skips_a_file_over_one_megabyte_and_reads_bad_utf8(tmp_path, capsys):
    repo = make_repo(tmp_path, {
        "src/registry.py": "x\n",
        "tests/test_big.py": "registry\n" + "#" * 1_100_000,
    })
    (repo / "tests" / "test_bad.py").write_bytes(b"\xff\xfe registry \xff\n")
    subprocess.run(["git", "-C", str(repo), "add", "--", "tests/test_bad.py"], check=True, env=git_env(), capture_output=True)
    rc, out = run_pins(tmp_path, capsys, pin_plan(tmp_path, {"modify": ["src/registry.py"]}), repo)
    assert rc == 0 and [parsed(l)[2] for l in out] == [["tests/test_bad.py"]]


def test_pins_unreadable_plan_exit_2(tmp_path, capsys):
    repo = make_repo(tmp_path, {"src/registry.py": "x\n"})
    assert parallel.main(["pins", str(tmp_path / "missing.md"), "--root", str(repo)], ctx(tmp_path)) == 2
    assert capsys.readouterr().out == ""


def test_pins_a_root_that_is_not_a_git_work_tree_exit_2(tmp_path, capsys):
    plain = tmp_path / "plain"
    plain.mkdir()
    plan = pin_plan(tmp_path, {"modify": ["src/registry.py"]})
    assert parallel.main(["pins", str(plan), "--root", str(plain)], ctx(tmp_path)) == 2
    assert parallel.main(["pins", str(plan), "--root", str(tmp_path / "nowhere")], ctx(tmp_path)) == 2
    assert capsys.readouterr().out == ""


def test_pins_usage_exit_64(tmp_path):
    c = ctx(tmp_path)
    repo = make_repo(tmp_path, {"src/registry.py": "x\n"})
    plan = pin_plan(tmp_path, {"modify": ["src/registry.py"]})
    assert parallel.main(["pins", str(plan), "--root", str(repo)], c) == 0  # the verb exists; only a malformed call is usage
    assert parallel.main(["pins"], c) == 64
    assert parallel.main(["pins", str(plan), "extra"], c) == 64
    assert parallel.main(["pins", str(plan), "--bogus"], c) == 64
    assert parallel.main(["pins", str(plan), "--root"], c) == 64


def test_pins_cli_dispatch_help_and_readme_row(tmp_path):
    from orchkit import cli
    repo = make_repo(tmp_path, {"src/registry.py": "x\n", "tests/test_a.py": "registry\n"})
    plan = pin_plan(tmp_path, {"modify": ["src/registry.py"]})
    r = subprocess.run([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(TOOLKIT)!r}); from orchkit import cli; sys.exit(cli.main(['pins', {str(plan)!r}, '--root', {str(repo)!r}]))"],
                       cwd=tmp_path, capture_output=True, text=True, env={"HOME": str(tmp_path), "PATH": os.environ["PATH"]})
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.splitlines() == ["WARN Task 1: tests mention registry but are not in Pins or Files: tests/test_a.py"]
    assert "pins" in cli.COMMANDS and "pins" in cli.HELP
    assert "orchkit pins" in (TOOLKIT / "orchkit" / "README.md").read_text()


# Real content: the files of this checkout, as a scratch git work tree (no `.git` or history needed here).

@pytest.fixture(scope="module")
def real_repo(tmp_path_factory):
    repo = tmp_path_factory.mktemp("real") / "repo"
    for part in ("plugins", "scripts", "supespec", "tests"):
        shutil.copytree(REPO / part, repo / part, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    for args in (["init", "-q", str(repo)], ["-C", str(repo), "add", "--", "."]):
        subprocess.run(["git", *args], check=True, env=git_env(), capture_output=True)
    return repo


def test_pins_real_repo_three_character_stem_is_silent(tmp_path, capsys, real_repo):
    assert oracle_tests(real_repo, "cli")  # this repo has tests that mention `cli`
    plan = pin_plan(tmp_path, {"modify": ["plugins/supespec/orchkit/cli.py"]})
    assert run_pins(tmp_path, capsys, plan, real_repo) == (0, [])


def test_pins_real_repo_common_word_stem_is_capped_and_counted(tmp_path, capsys, real_repo):
    pinned = "tests/orchkit/test_parallel.py"
    expected = oracle_tests(real_repo, "config", skip={pinned})
    assert len(expected) > 5  # `config` is a common word here: it floods an uncapped finder
    plan = pin_plan(tmp_path, {"modify": ["plugins/supespec/orchkit/config.py"], "pins": [pinned]})
    rc, out = run_pins(tmp_path, capsys, plan, real_repo)
    assert rc == 0 and len(out) == 1
    tid, stem, paths, more = parsed(out[0])
    assert (tid, stem, len(paths), more) == ("1", "config", 5, len(expected) - 5)
    assert set(paths) <= set(expected) and pinned not in paths


def test_pins_real_repo_names_the_tests_that_mention_a_real_stem(tmp_path, capsys, real_repo):
    pinned = {"tests/orchkit/test_parallel.py", "tests/orchkit/test_cli.py", "tests/orchkit/test_docs_text.py"}
    expected = oracle_tests(real_repo, "parallel", skip=pinned)
    assert expected
    plan = pin_plan(tmp_path, {"modify": ["plugins/supespec/orchkit/parallel.py"], "pins": sorted(pinned)})
    rc, out = run_pins(tmp_path, capsys, plan, real_repo)
    assert rc == 0 and len(out) == 1
    _tid, stem, paths, more = parsed(out[0])
    assert stem == "parallel" and len(paths) == min(5, len(expected)) and more == max(0, len(expected) - 5)
    assert set(paths) <= set(expected)


# ---------------------------------------------------------------- orchkit pins: fix round 1 (review F1-F5)

def test_pins_size_limit_boundary_is_one_million_bytes_inclusive(tmp_path, capsys):
    """F1: a test file of exactly 1,000,000 bytes is read (and listed); one byte more is skipped."""
    head = b"registry\n"
    repo = make_repo(tmp_path, {"src/registry.py": "x\n", "tests/test_exact.py": "", "tests/test_over.py": ""})
    (repo / "tests" / "test_exact.py").write_bytes(head + b"#" * (1_000_000 - len(head)))
    (repo / "tests" / "test_over.py").write_bytes(head + b"#" * (1_000_001 - len(head)))
    assert (repo / "tests" / "test_exact.py").stat().st_size == 1_000_000 and (repo / "tests" / "test_over.py").stat().st_size == 1_000_001
    rc, out = run_pins(tmp_path, capsys, pin_plan(tmp_path, {"modify": ["src/registry.py"]}), repo)
    assert rc == 0 and [parsed(l)[2] for l in out] == [["tests/test_exact.py"]]


@pytest.mark.parametrize("line", [
    "- Pin search: `import\\s+{stem}\\b`",
    "Pin search: `import\\s+{stem}\\b` ",
    "**Pin search:** `import\\s+{stem}\\b`",
    "Pin search: import\\s+{stem}\\b",
])
def test_pins_a_backticked_pin_search_value_is_the_pattern_without_its_backticks(tmp_path, capsys, line):
    """F2: markdown users write the pattern in backticks; only a file matching the pattern is listed."""
    repo = make_repo(tmp_path, {
        "src/registry.py": "x\n",
        "tests/test_import.py": "import   registry\n",
        "tests/test_word.py": "registry = 1\n",
        ".supespec/project-rules.md": f"# Rules\n\n{line}\n",
    })
    rc, out = run_pins(tmp_path, capsys, pin_plan(tmp_path, {"modify": ["src/registry.py"]}), repo)
    assert rc == 0 and [parsed(l)[2] for l in out] == [["tests/test_import.py"]]


def test_pins_a_tie_between_two_stems_names_the_first_in_plan_order(tmp_path, capsys):
    """F3: equal unlisted-test counts: the stem the plan lists first wins, whatever its alphabetical place."""
    repo = make_repo(tmp_path, {
        "src/alpha_mod.py": "x\n", "src/beta_mod.py": "x\n",
        "tests/test_a.py": "alpha_mod\n", "tests/test_b.py": "beta_mod\n",
    })
    rc, out = run_pins(tmp_path, capsys, pin_plan(tmp_path, {"modify": ["src/alpha_mod.py", "src/beta_mod.py"]}), repo)
    assert rc == 0 and [parsed(l)[:3] for l in out] == [("1", "alpha_mod", ["tests/test_a.py"])]
    rc, out = run_pins(tmp_path, capsys, pin_plan(tmp_path, {"modify": ["src/beta_mod.py", "src/alpha_mod.py"]}), repo)
    assert rc == 0 and [parsed(l)[:3] for l in out] == [("1", "beta_mod", ["tests/test_b.py"])]


@pytest.mark.parametrize("order", [("small_mod", "large_mod"), ("large_mod", "small_mod")])
def test_pins_the_stem_with_more_unlisted_tests_wins_whatever_its_place(tmp_path, capsys, order):
    repo = make_repo(tmp_path, {
        "src/small_mod.py": "x\n", "src/large_mod.py": "x\n",
        "tests/test_s1.py": "small_mod\n",
        "tests/test_l1.py": "large_mod\n", "tests/test_l2.py": "large_mod\n",
    })
    plan = pin_plan(tmp_path, {"modify": [f"src/{s}.py" for s in order]})
    rc, out = run_pins(tmp_path, capsys, plan, repo)
    assert rc == 0 and [parsed(l)[:3] for l in out] == [("1", "large_mod", ["tests/test_l1.py", "tests/test_l2.py"])]


@pytest.mark.parametrize("name", ["spec", "test", "tests", "specs", "__tests__", "lib/spec", "lib/tests"])
def test_pins_a_file_named_like_a_test_directory_is_not_a_test_file(tmp_path, capsys, name):
    """F4: a path segment means a directory; a tracked file called `spec` or `tests` (no directory) is not a test."""
    repo = make_repo(tmp_path, {"src/registry.py": "x\n", name: "registry\n"})
    assert run_pins(tmp_path, capsys, pin_plan(tmp_path, {"modify": ["src/registry.py"]}), repo) == (0, [])


def test_pins_ranks_test_directories_and_test_names_before_spec_only_paths(tmp_path, capsys):
    """F5: a basename pattern or a test/tests/__tests__ segment outranks a spec/specs-only path; sorted within each rank."""
    rank1 = ["pkg/x_test.go", "specs/test_c.py", "tests/z.py", "web/__tests__/m.ts"]  # `specs/test_c.py`: the basename pattern makes it rank 1
    rank2 = ["docs/specs/a.md", "spec/b.rb"]
    repo = make_repo(tmp_path, {"src/registry.py": "x\n", **{p: "registry\n" for p in rank2 + rank1}})
    rc, out = run_pins(tmp_path, capsys, pin_plan(tmp_path, {"modify": ["src/registry.py"]}), repo)
    assert rc == 0 and len(out) == 1
    _tid, _stem, paths, more = parsed(out[0])
    assert (paths, more) == (sorted(rank1) + [sorted(rank2)[0]], 1)


def test_pins_spec_only_paths_come_after_and_sort_among_themselves(tmp_path, capsys):
    rank1 = ["tests/test_b.py", "web/m.spec.ts"]
    rank2 = ["specs/z.md", "docs/specs/y.md", "spec/x.rb"]
    repo = make_repo(tmp_path, {"src/registry.py": "x\n", **{p: "registry\n" for p in rank1 + rank2}})
    rc, out = run_pins(tmp_path, capsys, pin_plan(tmp_path, {"modify": ["src/registry.py"]}), repo)
    assert rc == 0 and [parsed(l)[2:] for l in out] == [(sorted(rank1) + sorted(rank2), 0)]
