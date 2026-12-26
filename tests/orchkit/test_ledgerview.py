import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from orchkit import config, ledgerview

TOOLKIT = Path(__file__).resolve().parents[2] / "plugins" / "supespec"
DOCTOR = TOOLKIT / "scripts" / "doctor"


def transcript(path, model, effort):
    rows = [
        {"type": "user", "agentId": "a1", "isSidechain": True, "message": {"role": "user", "content": "go"}},
        {"type": "api-request-blob", "agentId": "a1", "hash": "h1",
         "message": {"role": "user", "content": [{"type": "text", "text": "y"}], "output_config": {"effort": effort}}},
        {"type": "assistant", "agentId": "a1", "message": {"role": "assistant", "model": model, "content": [{"type": "text", "text": "ok"}]}},
    ]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")


def test_ledger_routes_accepted_by_doctor_audit_dispatch(tmp_path, capsys):
    progress = tmp_path / "progress.md"
    progress.write_text(
        "# progress\n\n"
        "- Task 1 dispatched. agent-aaa1 supespec:executor-sonnet model=sonnet effort=medium\n"
        "- noise line with no route\n"
        "- Task 2 review: agent-bbb2 supespec:reviewer-opus model=opus effort=high\n"
    )
    events = tmp_path / ".orchkit-events.jsonl"
    events.write_text(json.dumps({"v": 1, "event": "dispatch", "agent_id": "ccc3", "route": "supespec:executor-haiku model=haiku effort=low"}) + "\n"
                      + json.dumps({"v": 1, "event": "merge", "task": "3"}) + "\n")
    routes = tmp_path / "routes.txt"
    assert ledgerview.main(["routes", str(progress), str(events), "--out", str(routes)], {}) == 0
    assert routes.read_text().splitlines() == [
        "agent-aaa1 supespec:executor-sonnet model=sonnet effort=medium",
        "agent-bbb2 supespec:reviewer-opus model=opus effort=high",
        "agent-ccc3 supespec:executor-haiku model=haiku effort=low",
    ]
    ts = []
    for stem, model, effort in (("agent-aaa1", "claude-sonnet-5-5", "medium"), ("agent-bbb2", "claude-opus-5-5", "high"),
                                ("agent-ccc3", "claude-haiku-4-5", "low")):
        t = tmp_path / f"{stem}.jsonl"
        transcript(t, model, effort)
        ts.append(str(t))
    r = subprocess.run([sys.executable, "-I", str(DOCTOR), "audit-dispatch", "--ci", "--routes-file", str(routes), *ts],
                       capture_output=True, text=True, cwd=tmp_path, env={"HOME": str(tmp_path), "PATH": os.environ["PATH"]})
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.count("PASS") >= 3


def test_routes_to_stdout_and_usage(tmp_path, capsys):
    p = tmp_path / "p.md"
    p.write_text("agent-x1 a:b model=sonnet effort=high\n")
    assert ledgerview.main(["routes", str(p)], {}) == 0
    assert capsys.readouterr().out == "agent-x1 a:b model=sonnet effort=high\n"
    assert ledgerview.main([], {}) == 64
    assert ledgerview.main(["routes", str(tmp_path / "none.md")], {}) == 2


def test_a_route_in_markdown_backticks_or_a_table_row_is_collected_clean(tmp_path):
    text = (
        "- agent-aa1 `x model=sonnet effort=medium`\n"
        "| agent-bb2 | x model=opus effort=high | notes |\n"
        "| agent-cc3 `y model=haiku effort=low` |\n"
        "- agent-dd4 `z` `model=opus` effort=high`\n"
    )
    assert ledgerview.collect(text) == {
        "agent-aa1": "x model=sonnet effort=medium",
        "agent-bb2": "x model=opus effort=high",
        "agent-cc3": "y model=haiku effort=low",
        "agent-dd4": "z model=opus effort=high",
    }


def test_bridge_hand_named_seat_ledger_lines_are_read_by_ledger_routes_and_accepted_by_audit_dispatch(tmp_path):
    import re
    bridge = (Path(__file__).resolve().parents[2] / "plugins" / "supespec" / "skills" / "flow" / "bridge.md").read_text()
    paragraph = " ".join(bridge.split("Routing (supespec):", 1)[1].split("The final whole-branch review", 1)[0].split())
    examples = re.findall(r"`(Routing: Task <N> (?:start|test) \(by hand[^`]*\) -> agent-<id> (\S+ model=\S+ effort=\S+))`", paragraph)
    assert {route for _, route in examples} == {"supespec:executor-haiku model=haiku effort=medium", "supespec:executor-opus model=opus effort=high"}
    progress = tmp_path / "progress.md"
    progress.write_text("\n".join("- " + ex.replace("<N>", str(i)).replace("<id>", f"h{i}").replace("<n>", "2") for i, (ex, _) in enumerate(examples, 1)) + "\n")
    routes = tmp_path / "routes.txt"
    assert ledgerview.main(["routes", str(progress), "--out", str(routes)], {}) == 0
    assert sorted(ln.split()[0] for ln in routes.read_text().splitlines()) == ["agent-h1", "agent-h2"]
    ts = []
    for ln in routes.read_text().splitlines():
        stem, _, route = ln.partition(" ")
        model, effort = ("claude-haiku-4-5", "medium") if "haiku" in route else ("claude-opus-5-5", "high")
        t = tmp_path / f"{stem}.jsonl"
        transcript(t, model, effort)
        ts.append(str(t))
    r = subprocess.run([sys.executable, "-I", str(DOCTOR), "audit-dispatch", "--ci", "--routes-file", str(routes), *ts],
                       capture_output=True, text=True, cwd=tmp_path, env={"HOME": str(tmp_path), "PATH": os.environ["PATH"]})
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.count("PASS") >= 2


# --- `orchkit ledger rereview LEDGER [--task T<n>]` (0.6.2) ---------------------------------------------------------
# A ledgered fix round on a risky or load-bearing task needs a later line `T<n>: re-review: approve ...`.
PILOT = Path(__file__).parent / "fixtures" / "pilot_ledger_excerpt.md"


def rereview(path, *extra, capsys):
    code = ledgerview.main(["rereview", str(path), *extra], {})
    return code, capsys.readouterr()


def flagged(out):
    return [line.split()[1].rstrip(":") for line in out.out.splitlines() if line.startswith("FLAG ")]


def ledger_of(tmp_path, *lines):
    path = tmp_path / "ledger.md"
    path.write_text("".join(f"{line}\n" for line in lines))
    return path


def pilot_shaped(tmp_path, *extra):
    """The pilot ledger plus one shaped `T<n>: fix round 1` line for each task that ran a fix round (the pilot wrote them as prose)."""
    path = tmp_path / "pilot.md"
    rounds = "".join(f"T{n}: fix round 1\n" for n in (1, 3, 4, 6, 7))
    path.write_text(PILOT.read_text() + rounds + "".join(f"{line}\n" for line in extra))
    return path


def test_rereview_flags_every_pilot_fix_round_that_had_none_and_passes_the_tasks_without_a_fix(tmp_path, capsys):
    # pilot plan 2: T1, T3, T4, T6, T7 each ran a fix round on a risky or load-bearing task and none had a re-review.
    # PR 1: the pilot wrote them as prose on the task line, which no longer counts; the shaped lines `ledger note` writes do.
    ledger = pilot_shaped(tmp_path)
    code, out = rereview(ledger, capsys=capsys)
    assert code == 1 and flagged(out) == ["T1", "T3", "T4", "T6", "T7"], out
    assert all("no re-review line" in line for line in out.out.splitlines() if line.startswith("FLAG "))
    assert "T2" not in out.out and "T5" not in out.out and "T8" not in out.out  # no fix round: research, 0 blocking, no review
    for task, want in (("T3", 1), ("T2", 0), ("T5", 0)):
        code, out = rereview(ledger, "--task", task, capsys=capsys)
        assert code == want, (task, out)


def test_rereview_pilot_prose_fix_rounds_are_not_flagged_but_the_unshaped_mentions_warn(capsys):
    code, out = rereview(PILOT, capsys=capsys)
    assert (code, out.out) == (0, "ok\n"), out
    warned = [ln.split(":")[0] for ln in out.err.splitlines() if "mentions a fix round" in ln]
    assert warned == ["WARN T6", "WARN T4", "WARN T7"], out  # the prose lines that say `fix round` on a risky task


def test_rereview_passes_a_task_once_a_later_line_gives_an_approve_verdict(tmp_path, capsys):
    ledger = pilot_shaped(tmp_path, "- T3: re-review: approve, blocking=0 (same reviewer, resumed; F1 fixed, no variant)")
    code, out = rereview(ledger, capsys=capsys)
    assert code == 1 and flagged(out) == ["T1", "T4", "T6", "T7"], out
    code, out = rereview(ledger, "--task", "T3", capsys=capsys)
    assert (code, out.out) == (0, "ok T3\n")


def test_rereview_allows_what_needs_no_re_review(tmp_path, capsys):
    ledger = ledger_of(
        tmp_path,
        "- T1: risky=no complex=no load-bearing=no review=run: 1 blocking fixed in one fix round",   # explicitly not risky
        "- T2: risky=yes complex=no review=run: 0 blocking, 2 minor deferred",                         # risky, no fix round
        "- T3: fix round 1; risky=yes complex=yes review=run: 1 blocking",                               # the re-review is after it
        "- T3: re-review: approve, blocking=0",
        "- T4: risky=yes review=skipped",
        "- see T5: risky=yes fix round, the id is not at the start of the line",
        "T6 merged; risky=yes fix round: a line that starts T6 but not T6:",
    )
    code, out = rereview(ledger, capsys=capsys)
    assert (code, out.out) == (0, "ok\n"), out


def test_rereview_the_line_shape_is_strict(tmp_path, capsys):
    # review F2: only `T<n>: re-review: approve` clears a fix round; a mention does not
    for mention in ("re-review pending", "re-review skipped", "no re-review", "re-review is not needed", "re-review: approve"):
        ledger = ledger_of(tmp_path, f"- T3: fix round 1; risky=yes review=run: 1 blocking. Fix round takes F1; {mention}.")
        code, out = rereview(ledger, capsys=capsys)
        assert code == 1 and flagged(out) == ["T3"], (mention, out)  # one line holding both the fix round and the words
    for verdict in ("pending", "skipped", "approve with fixes, blocking=1", "reject, blocking=2"):
        ledger = ledger_of(tmp_path, "- T3: fix round 1; risky=yes review=run: 1 blocking. Fix round takes F1.", f"- T3: re-review: {verdict}")
        code, out = rereview(ledger, capsys=capsys)
        assert code == 1 and flagged(out) == ["T3"], (verdict, out)  # a re-review that still finds a blocking finding clears nothing
    for spelled in ("rereview: approve", "Re-review: approve", "re-review:approve"):
        ledger = ledger_of(tmp_path, "- T3: fix round 1; risky=yes review=run: 1 blocking. Fix round takes F1.", f"- T3: {spelled}")
        assert rereview(ledger, capsys=capsys)[0] == 0, spelled


def test_rereview_the_last_fix_round_needs_its_own_re_review(tmp_path, capsys):
    # 0.7.0: the approve-with-fixes row now carries its class (a class-less one is `unclassified`, see the class check tests)
    ledger = ledger_of(tmp_path, "- T3: fix round 1; risky=yes review=run", "- T3: re-review: approve with fixes, blocking=1; class: new",
                       "- T3: fix round 2", "- T3: re-review: approve")
    assert rereview(ledger, capsys=capsys)[0] == 0
    ledger = ledger_of(tmp_path, "- T3: fix round 1; risky=yes review=run", "- T3: re-review: approve", "- T3: fix round 2")
    code, out = rereview(ledger, capsys=capsys)
    assert code == 1 and "ledger line 3" in out.out, out  # the first re-review is before the last fix round


def test_rereview_a_fix_round_with_no_risk_marker_is_unclassified_not_passed(tmp_path, capsys):
    # review F3: the controller writes `risky=yes|no` and `load-bearing=yes` on the task's line (pilot ledger)
    ledger = ledger_of(tmp_path, "- T3: risk=high complexity=high review=run: 1 blocking (F1)", "- T3: fix round 1: takes F1")
    code, out = rereview(ledger, capsys=capsys)
    assert code == 1 and flagged(out) == ["T3"] and "unclassified" in out.out, out
    ledger = ledger_of(tmp_path, "- T3: risky=no load-bearing=yes review=run: 1 blocking", "- T3: fix round 1: takes F1")
    code, out = rereview(ledger, capsys=capsys)
    assert code == 1 and "no re-review line" in out.out, out  # load-bearing alone makes it risky for this rule
    ledger = ledger_of(tmp_path, "- T3: risky=no complex=no review=run: 1 blocking", "- T3: fix round 1: takes F1")
    assert rereview(ledger, capsys=capsys)[0] == 0


def test_rereview_reads_the_other_task_line_shapes_and_fix_phrasings(tmp_path, capsys):
    # PR 1: a fix round is the shape `T<n>: fix round <k>` only; the other task-line heads are still task lines, but a fix round
    # written behind them (or as `Fix:`, `fixed <sha>`, `fixer` prose) is not counted, and a hand-written one draws a WARN
    for head in ("**T3**:", "* T3:", "t3:", "T03:"):
        ledger = ledger_of(tmp_path, f"- T3: risky=yes review=run", f"{head} fix round 1: takes F1")
        code, out = rereview(ledger, capsys=capsys)
        assert code == 1 and flagged(out) == ["T3"], (head, out)
    for head in ("**T3:**", "1. T3:", "Task 3:", "Routing: Task 3"):
        ledger = ledger_of(tmp_path, f"- T3: risky=yes review=run", f"{head} 1 blocking. Fix round takes F1")
        code, out = rereview(ledger, "--task", "T3", capsys=capsys)
        assert (code, out.out) == (0, "ok T3\n"), (head, out)  # a task line, so T3 is known, but no counted fix round
    for phrase in ("fixed abc1234 in the worktree", "fixer resumed on F1", "Fix: test seat then build seat"):
        ledger = ledger_of(tmp_path, f"- T3: risky=yes review=run; {phrase}")
        code, out = rereview(ledger, capsys=capsys)
        assert (code, out.out) == (0, "ok\n") and "WARN T3: hand-written ledger line 1" in out.err, (phrase, out)
    ledger = ledger_of(tmp_path, "- T3: risky=yes review=run", "- T3: fix round 1", "- T03: re-review: approve")
    assert rereview(ledger, capsys=capsys)[0] == 0  # T03 and T3 are the same task
    ledger = ledger_of(tmp_path, "- T03: risky=yes review=run", "- T03: fix round 1")
    assert rereview(ledger, "--task", "T3", capsys=capsys)[0] == 1 and rereview(ledger, "--task", "T03", capsys=capsys)[0] == 1


def test_rereview_needs_an_explicit_ledger_and_a_known_task(tmp_path, capsys):
    # review F1: the old default read the root progress.md and printed ok for every task
    assert ledgerview.main(["rereview"], {"worktree_root": str(tmp_path)}) == 64
    assert ledgerview.main(["rereview", "--task", "T3"], {"worktree_root": str(tmp_path)}) == 64
    capsys.readouterr()
    code, out = rereview(PILOT, "--task", "3", capsys=capsys)
    assert code == 64 and "T<n>" in out.err and "ok" not in out.out
    code, out = rereview(PILOT, "--task", "T99", capsys=capsys)
    assert code == 2 and "no ledger line for T99" in out.err and "ok" not in out.out
    code, out = rereview(tmp_path / "missing.md", capsys=capsys)
    assert code == 2 and "BROKEN ledger rereview" in out.err
    assert ledgerview.main(["rereview", str(PILOT), "--bogus"], {}) == 64
    assert ledgerview.main(["nope"], {}) == 64


def test_rereview_hyphenated_approve_with_fixes_clears_nothing(tmp_path, capsys):
    # re-check R3
    for verdict in ("approve-with-fixes", "Approve-With-Fixes, blocking=1", "approve - with - fixes"):
        ledger = ledger_of(tmp_path, "- T3: fix round 1; risky=yes review=run", f"- T3: re-review: {verdict}")
        assert rereview(ledger, capsys=capsys)[0] == 1, verdict


def test_rereview_a_file_with_no_ledger_shaped_task_line_is_an_error_not_ok(tmp_path, capsys):
    # re-check R4: a plan file passed as LEDGER has `### Task N:` headings and no `T<n>:` lines
    plan = tmp_path / "plan.md"
    plan.write_text("# Plan\n\n### Task 1: Build it\n\nFiles: a.py\n\n### Task 2: Test it\n")
    for extra in ((), ("--task", "T1")):
        code, out = rereview(plan, *extra, capsys=capsys)
        assert code == 2 and "no ledger-shaped task line" in out.err and "ok" not in out.out, (extra, out)
    empty = tmp_path / "empty.md"
    empty.write_text("")
    assert rereview(empty, capsys=capsys)[0] == 2


def test_rereview_on_the_pilot_ledger_exit_code_per_task(tmp_path, capsys):
    # T8's own line is `- T8 merged; ...` (no `T8:`), so --task T8 is exit 2 on the real ledger; the CHANGELOG says so
    want = {"T1": 1, "T3": 1, "T4": 1, "T6": 1, "T7": 1, "T2": 0, "T5": 0}
    ledger = pilot_shaped(tmp_path)
    got = {t: rereview(ledger, "--task", t, capsys=capsys)[0] for t in want}
    assert got == want


# --- the class check (0.7.0): `T<n>: re-review: <verdict>; class: same|similar|new` -----------------------------------
# class same|similar needs a `T<n>: root-cause: <text>` line before the task's next fix round; 3 consecutive `class: new`
# rounds on one task are flagged (the cap: after 2 new-class rounds the next counts as similar). Rows with no `class:` key
# are the 0.6.2 shape and are not class-checked.
RISKY_T3 = "- T3: fix round 1; risky=yes complex=no review=run: 1 blocking"


def new_round(task, n, verdict="approve with fixes, blocking=1", cls="new"):
    return [f"- T{task}: re-review: {verdict}; class: {cls}", f"- T{task}: fix round {n}"]


def test_class_same_or_similar_with_no_root_cause_line_is_flagged_one_line_per_task(tmp_path, capsys):
    for cls in ("same", "similar", "SAME", "Similar"):
        ledger = ledger_of(tmp_path, RISKY_T3, f"- T3: re-review: reject, blocking=1; class: {cls}", "- T3: fix round 2",
                           "- T3: re-review: approve")
        code, out = rereview(ledger, capsys=capsys)
        assert code == 1 and flagged(out) == ["T3"], (cls, out)
        assert "no root-cause line" in out.out and "T3: root-cause:" in out.out and "ledger line 2" in out.out, out
    # the value is case-insensitive: NEW is new, so two of them pass
    ledger = ledger_of(tmp_path, RISKY_T3, *new_round(3, 2, cls="NEW"), *new_round(3, 3, cls="New"), "- T3: re-review: approve")
    assert rereview(ledger, capsys=capsys)[0] == 0
    # the last round is same-class with nothing after it, and an approve that follows does not clear it either
    ledger = ledger_of(tmp_path, RISKY_T3, "- T3: re-review: reject, blocking=1; class: same")
    code, out = rereview(ledger, capsys=capsys)
    assert code == 1 and flagged(out) == ["T3"], out
    # two class rows on one task and a root-cause line for neither: still one FLAG line for the task
    ledger = ledger_of(tmp_path, RISKY_T3, "- T3: re-review: reject; class: same", "- T3: fix round 2", "- T3: re-review: reject; class: similar")
    code, out = rereview(ledger, capsys=capsys)
    assert code == 1 and flagged(out) == ["T3"] and len(out.out.splitlines()) == 1, out
    assert "ledger line 2" in out.out and "class: same" in out.out, out  # the first offending row is the one named


def test_a_root_cause_line_before_the_next_fix_round_clears_the_class_row(tmp_path, capsys):
    ledger = ledger_of(tmp_path, RISKY_T3, "- T3: re-review: reject, blocking=1; class: same", "- T3: root-cause: the resend path re-reads the buffer",
                       "- T3: fix round 2 from the root-cause handoff", "- T3: re-review: approve")
    code, out = rereview(ledger, capsys=capsys)
    assert (code, out.out) == (0, "ok\n"), out
    # forms of the line: bullet, bold, case, no bullet
    for line in ("T3: root-cause: x", "- **T3:** root-cause: x", "* t03: Root-Cause: x", "1. T3: rootcause: x"):
        ledger = ledger_of(tmp_path, RISKY_T3, "- T3: re-review: reject; class: similar", line, "- T3: re-review: approve")
        assert rereview(ledger, capsys=capsys)[0] == 0, line


def test_a_root_cause_line_must_be_a_line_for_that_task_with_text_and_come_in_time(tmp_path, capsys):
    base = [RISKY_T3, "- T3: re-review: reject; class: same"]
    cases = {
        "after the next fix round": [*base, "- T3: fix round 2", "- T3: root-cause: too late"],
        "before the class row": [RISKY_T3, "- T3: root-cause: too early", "- T3: re-review: reject; class: same"],
        "no text": [*base, "- T3: root-cause:"],
        "another task": [*base, "- T4: root-cause: not mine", "- T4: risky=no"],
        "a mention": [*base, "- T3: see the root-cause: notes"],
        "mid-line": [*base, "- T3: risky=yes root-cause: x"],
    }
    for name, lines in cases.items():
        # a closing approve satisfies the 0.6.2 rule, so only the class check can flag these
        code, out = rereview(ledger_of(tmp_path, *lines, "- T3: re-review: approve"), "--task", "T3", capsys=capsys)
        assert code == 1 and flagged(out) == ["T3"] and "no root-cause line" in out.out, (name, out)
    # the root-cause line is not itself a fix round: its text may say "fix round" and it asks for no re-review after it
    ledger = ledger_of(tmp_path, RISKY_T3, "- T3: re-review: approve; class: new", "- T3: root-cause: the fix round 1 patched the symptom")
    assert rereview(ledger, capsys=capsys)[0] == 0
    # it clears the row even when its text says "fixer"
    ledger = ledger_of(tmp_path, RISKY_T3, "- T3: re-review: reject; class: same", "- T3: root-cause: the fixer skipped the guard", "- T3: re-review: approve")
    assert rereview(ledger, capsys=capsys)[0] == 0


def test_two_consecutive_new_class_rounds_pass_and_three_are_flagged(tmp_path, capsys):
    two = ledger_of(tmp_path, RISKY_T3, *new_round(3, 2), *new_round(3, 3)[:1], "- T3: re-review: approve")
    code, out = rereview(two, capsys=capsys)
    assert (code, out.out) == (0, "ok\n"), out
    three = ledger_of(tmp_path, RISKY_T3, *new_round(3, 2), *new_round(3, 3), "- T3: re-review: approve with fixes; class: new")
    code, out = rereview(three, capsys=capsys)
    assert code == 1 and flagged(out) == ["T3"] and "3 consecutive" in out.out and "ledger line 6" in out.out, out
    # the third new row counts as similar: a root-cause line before the next fix round clears it ...
    cured = ledger_of(tmp_path, RISKY_T3, *new_round(3, 2), *new_round(3, 3)[:1], "- T3: re-review: reject; class: new",
                      "- T3: root-cause: one shared lock", "- T3: fix round 4", "- T3: re-review: approve")
    assert rereview(cured, capsys=capsys)[0] == 0
    # ... and a fourth with no root cause in between is still flagged
    four = ledger_of(tmp_path, RISKY_T3, *new_round(3, 2), *new_round(3, 3), *new_round(3, 4), "- T3: re-review: approve")
    assert rereview(four, capsys=capsys)[0] == 1
    # after a root cause the count starts again: two more new rounds pass
    reset = ledger_of(tmp_path, RISKY_T3, *new_round(3, 2), *new_round(3, 3), "- T3: re-review: reject; class: new", "- T3: root-cause: x",
                      "- T3: fix round 4", *new_round(3, 5), "- T3: re-review: approve; class: new", "- T3: re-review: approve")
    assert rereview(reset, capsys=capsys)[0] == 0


def test_a_mixed_round_resets_the_new_class_count(tmp_path, capsys):
    # new, new, same(root-caused), new, new: no 3 in a row
    ledger = ledger_of(tmp_path, RISKY_T3, *new_round(3, 2), *new_round(3, 3), "- T3: re-review: reject; class: same", "- T3: root-cause: x",
                       "- T3: fix round 4", *new_round(3, 5), "- T3: re-review: approve with fixes; class: new", "- T3: re-review: approve")
    assert rereview(ledger, capsys=capsys)[0] == 0
    # new, new, similar (cured), new: the similar row broke the run, so nothing is flagged by the cap
    ledger = ledger_of(tmp_path, RISKY_T3, *new_round(3, 2), *new_round(3, 3), "- T3: re-review: reject; class: similar", "- T3: root-cause: y",
                       "- T3: fix round 4", "- T3: re-review: reject; class: new", "- T3: fix round 5", "- T3: re-review: approve")
    assert rereview(ledger, capsys=capsys)[0] == 0
    # new, similar (not cured), new, new: flagged for the similar row, not for the cap
    ledger = ledger_of(tmp_path, RISKY_T3, *new_round(3, 2), "- T3: re-review: reject; class: similar", "- T3: fix round 3", *new_round(3, 4),
                       "- T3: re-review: reject; class: new", "- T3: re-review: approve")
    code, out = rereview(ledger, capsys=capsys)
    assert code == 1 and "no root-cause line" in out.out and "3 consecutive" not in out.out, out
    # a class-less non-approve row counts as similar: it breaks the run of new rounds and is itself flagged
    ledger = ledger_of(tmp_path, RISKY_T3, *new_round(3, 2), "- T3: re-review: approve with fixes, blocking=1", *new_round(3, 3), *new_round(3, 4),
                       "- T3: re-review: approve")
    code, out = rereview(ledger, capsys=capsys)
    assert code == 1 and "unclassified" in out.out and "ledger line 4" in out.out and "3 consecutive" not in out.out, out
    # a class-less approve row neither counts nor resets, and is not flagged
    ledger = ledger_of(tmp_path, RISKY_T3, *new_round(3, 2), "- T3: re-review: approve", *new_round(3, 3), "- T3: re-review: approve")
    assert rereview(ledger, capsys=capsys)[0] == 0
    ledger = ledger_of(tmp_path, RISKY_T3, *new_round(3, 2), "- T3: re-review: approve", *new_round(3, 3), *new_round(3, 4), "- T3: re-review: approve")
    code, out = rereview(ledger, capsys=capsys)
    assert code == 1 and "3 consecutive" in out.out, out


def test_an_unknown_or_empty_class_value_counts_as_similar(tmp_path, capsys):
    for value in ("", "unknown", "other", "same|similar|new", "newish", "n3w", "-", "newer"):
        ledger = ledger_of(tmp_path, RISKY_T3, f"- T3: re-review: reject; class: {value}".rstrip(), "- T3: fix round 2", "- T3: re-review: approve")
        code, out = rereview(ledger, capsys=capsys)
        assert code == 1 and flagged(out) == ["T3"] and "unknown or empty class" in out.out, (value, out)
        ledger = ledger_of(tmp_path, RISKY_T3, f"- T3: re-review: reject; class: {value}".rstrip(), "- T3: root-cause: x", "- T3: re-review: approve")
        assert rereview(ledger, capsys=capsys)[0] == 0, value
    # the value is the text up to `;` or the end of the row, trimmed: a trailing period or `;` is fine, anything else is not one of the three
    for tail in ("class: new.", "class: new;", "class: new ; blocking=1", "class:  new  ", "class:\tnew", "class: new. ", "class: new .", "class: new.\t"):
        ledger = ledger_of(tmp_path, RISKY_T3, f"- T3: re-review: reject; {tail}", "- T3: fix round 2", "- T3: re-review: approve")
        assert rereview(ledger, capsys=capsys)[0] == 0, tail
    for tail in ("class: new, blocking=1", "class: new)", "class: new or similar", "class: new, maybe same", "class: same/new", "class: **new**"):
        ledger = ledger_of(tmp_path, RISKY_T3, f"- T3: re-review: reject; {tail}", "- T3: fix round 2", "- T3: re-review: approve")
        code, out = rereview(ledger, capsys=capsys)
        assert code == 1 and "unknown or empty class" in out.out, (tail, out)
    for key in ("subclass: same", "sub-class: same", "classes: same"):  # not the key: the row has no class at all, so `unclassified`
        ledger = ledger_of(tmp_path, RISKY_T3, f"- T3: re-review: reject; {key}", "- T3: fix round 2", "- T3: re-review: approve")
        code, out = rereview(ledger, capsys=capsys)
        assert code == 1 and "unclassified" in out.out and "same" not in out.out.split("ledger")[0], (key, out)


def test_class_rows_of_two_interleaved_tasks_do_not_cross_count_or_cross_clear(tmp_path, capsys):
    lines = [
        "- T3: fix round 1; risky=yes review=run", "- T4: fix round 1; risky=yes review=run",
        "- T3: re-review: reject; class: new", "- T4: re-review: reject; class: new", "- T3: fix round 2", "- T4: fix round 2",
        "- T3: re-review: reject; class: new", "- T4: re-review: reject; class: new", "- T3: fix round 3", "- T4: fix round 3",
        "- T3: re-review: approve", "- T4: re-review: approve",
    ]
    code, out = rereview(ledger_of(tmp_path, *lines), capsys=capsys)
    assert (code, out.out) == (0, "ok\n"), out  # 2 + 2 is not 4 on one task
    # a third new round on T4 only
    more = lines[:-1] + ["- T4: re-review: reject; class: new", "- T3: re-review: approve"]
    code, out = rereview(ledger_of(tmp_path, *more), capsys=capsys)
    assert code == 1 and flagged(out) == ["T4"], out
    # T4's root-cause line does not clear T3's same-class row, and T3's fix round does not close T4's window
    cross = ledger_of(tmp_path, "- T3: fix round 1; risky=yes", "- T4: fix round 1; risky=yes", "- T3: re-review: reject; class: same",
                      "- T4: root-cause: for T4", "- T4: re-review: reject; class: same", "- T3: fix round 2", "- T3: re-review: approve",
                      "- T4: re-review: approve")
    code, out = rereview(cross, capsys=capsys)
    assert code == 1 and flagged(out) == ["T3", "T4"], out
    code, out = rereview(cross, "--task", "T4", capsys=capsys)
    assert code == 1 and flagged(out) == ["T4"], out


def test_class_rows_of_a_task_named_as_a_prefix_of_another_do_not_mix(tmp_path, capsys):
    ledger = ledger_of(tmp_path, "- T1: risky=no: ok", "- T10: risky=no: fix round 1", "- T10: re-review: reject; class: same",
                       "- T1: root-cause: this is T1's, not T10's", "- T10: re-review: approve")
    code, out = rereview(ledger, capsys=capsys)
    assert code == 1 and flagged(out) == ["T10"], out
    assert rereview(ledger, "--task", "T1", capsys=capsys)[0] == 0
    code, out = rereview(ledger, "--task", "T10", capsys=capsys)
    assert code == 1 and flagged(out) == ["T10"]
    ledger = ledger_of(tmp_path, "- T1: risky=no: ok", "- T10: risky=no: fix round 1", "- T10: re-review: reject; class: same", "- T10: root-cause: x")
    assert rereview(ledger, capsys=capsys)[0] == 0


def test_class_check_reads_crlf_ledgers_and_keeps_the_exit_codes(tmp_path, capsys):
    path = tmp_path / "crlf.md"
    path.write_bytes(("\r\n".join([RISKY_T3, "- T3: re-review: reject; class: same", "- T3: fix round 2", "- T3: re-review: approve"]) + "\r\n").encode())
    code, out = rereview(path, capsys=capsys)
    assert code == 1 and flagged(out) == ["T3"], out
    path.write_bytes(("\r\n".join([RISKY_T3, "- T3: re-review: reject; class: same", "- T3: root-cause: x", "- T3: re-review: approve"]) + "\r\n").encode())
    assert rereview(path, capsys=capsys)[0] == 0
    path.write_bytes(("\r\n".join([RISKY_T3, "- T3: re-review: reject; class: new", "- T3: fix round 2", "- T3: re-review: approve"]) + "\r\n").encode())
    assert rereview(path, capsys=capsys)[0] == 0  # a trailing CR is not part of the value
    # exit 2 and 64 are unchanged with class rows present
    ledger = ledger_of(tmp_path, RISKY_T3, "- T3: re-review: reject; class: same")
    assert rereview(ledger, "--task", "T9", capsys=capsys)[0] == 2
    assert rereview(ledger, "--task", "3", capsys=capsys)[0] == 64


def test_class_is_checked_on_a_task_with_no_risk_marker_and_the_zero_six_two_rows_are_untouched(tmp_path, capsys):
    # the ruling is about the defect, not the risk label: a risky=no task still needs its root cause
    ledger = ledger_of(tmp_path, "- T3: risky=no complex=no review=run: 1 blocking", "- T3: re-review: reject; class: same")
    code, out = rereview(ledger, capsys=capsys)
    assert code == 1 and flagged(out) == ["T3"] and "no root-cause line" in out.out, out
    # a class row also alongside the existing no-re-review flag is still one line per task
    ledger = ledger_of(tmp_path, RISKY_T3, "- T3: re-review: reject; class: same", "- T3: fix round 2")
    code, out = rereview(ledger, capsys=capsys)
    assert code == 1 and flagged(out) == ["T3"] and len(out.out.splitlines()) == 1, out
    # approve with fixes, class new, never clears the 0.6.2 rule
    ledger = ledger_of(tmp_path, RISKY_T3, "- T3: re-review: approve-with-fixes; class: new")
    assert rereview(ledger, capsys=capsys)[0] == 1
    # an approve row that carries class: new still clears a fix round
    ledger = ledger_of(tmp_path, RISKY_T3, "- T3: re-review: approve; class: new")
    assert rereview(ledger, capsys=capsys)[0] == 0


def test_a_non_approve_row_with_no_class_on_a_risky_or_load_bearing_task_is_unclassified_and_flagged(tmp_path, capsys):
    # operator ruling 2026-11-19: an uncertain relation counts as similar; a controller that omits `class:` cannot evade the check
    for verdict in ("approve with fixes, blocking=1", "approve-with-fixes", "reject, blocking=2", "pending", "skipped", "changes requested"):
        for head in ("- T3: fix round 1; risky=yes review=run", "- T3: fix round 1; risky=no load-bearing=yes review=run"):
            ledger = ledger_of(tmp_path, head, f"- T3: re-review: {verdict}", "- T3: root-cause: x", "- T3: re-review: approve")
            assert rereview(ledger, capsys=capsys)[0] == 0, (verdict, "root cause clears it")
            ledger = ledger_of(tmp_path, head, f"- T3: re-review: {verdict}", "- T3: fix round 2", "- T3: re-review: approve")
            code, out = rereview(ledger, capsys=capsys)
            assert code == 1 and flagged(out) == ["T3"] and "unclassified" in out.out and "ledger line 2" in out.out, (verdict, head, out)
    # a risk label may follow the re-review row: the task is still risky
    ledger = ledger_of(tmp_path, "- T3: review=run: fix round 1", "- T3: re-review: reject", "- T3: fix round 2", "- T3: risky=yes: noted late", "- T3: re-review: approve")
    code, out = rereview(ledger, capsys=capsys)
    assert code == 1 and "unclassified" in out.out, out
    # an approve row needs no class, whatever the task
    ledger = ledger_of(tmp_path, RISKY_T3, "- T3: re-review: approve, blocking=0")
    assert rereview(ledger, capsys=capsys)[0] == 0
    # a task that is explicitly not risky and not load-bearing keeps the 0.6.2 reading: no class needed
    ledger = ledger_of(tmp_path, "- T3: fix round 1; risky=no complex=no review=run", "- T3: re-review: reject, blocking=1", "- T3: fix round 2")
    assert rereview(ledger, capsys=capsys)[0] == 0
    # one FLAG line per task even with an unclassified row and a no-re-review fix round
    ledger = ledger_of(tmp_path, RISKY_T3, "- T3: re-review: reject", "- T3: fix round 2")
    code, out = rereview(ledger, capsys=capsys)
    assert code == 1 and len(out.out.splitlines()) == 1 and "unclassified" in out.out, out
    # another task's class-less row does not flag this one
    ledger = ledger_of(tmp_path, RISKY_T3, "- T3: re-review: approve", "- T4: risky=no: ok", "- T4: re-review: reject")
    assert rereview(ledger, capsys=capsys)[0] == 0


def test_a_row_with_two_class_values_that_disagree_or_a_hedge_is_unknown_and_flagged(tmp_path, capsys):
    # review F1/F3: the controller's class is the row's last `; class:` field; any other `class:` in the row must say the same
    for row in ("reject (the finding says class: new); class: same", "reject; class: same; class: new", "reject; class: new; class: same",
                "reject (class: same); class: new", "reject; class: new or similar"):
        ledger = ledger_of(tmp_path, RISKY_T3, f"- T3: re-review: {row}", "- T3: fix round 2", "- T3: re-review: approve")
        code, out = rereview(ledger, capsys=capsys)
        assert code == 1 and flagged(out) == ["T3"] and "unknown or empty class" in out.out, (row, out)
        ledger = ledger_of(tmp_path, RISKY_T3, f"- T3: re-review: {row}", "- T3: root-cause: x", "- T3: re-review: approve")
        assert rereview(ledger, capsys=capsys)[0] == 0, row
    # the same value twice is still that value
    ledger = ledger_of(tmp_path, RISKY_T3, "- T3: re-review: reject; class: new; class: NEW", "- T3: fix round 2", "- T3: re-review: approve")
    assert rereview(ledger, capsys=capsys)[0] == 0
    ledger = ledger_of(tmp_path, RISKY_T3, "- T3: re-review: reject; class: same; class: same", "- T3: fix round 2", "- T3: re-review: approve")
    assert rereview(ledger, capsys=capsys)[0] == 1


def test_the_class_key_is_case_insensitive_and_takes_a_tab(tmp_path, capsys):
    # review F2: on an explicitly risky=no task only the class check can flag these
    head = "- T3: risky=no complex=no review=run: 1 blocking"
    for key in ("class:", "Class:", "CLASS:", "class:\t", "Class:\t", "class: \t"):
        ledger = ledger_of(tmp_path, head, f"- T3: re-review: reject; {key}same")
        code, out = rereview(ledger, capsys=capsys)
        assert code == 1 and flagged(out) == ["T3"] and "class: same" in out.out, (key, out)
        two_new = ledger_of(tmp_path, head, f"- T3: re-review: reject; {key}New", "- T3: fix round 2", f"- T3: re-review: reject; {key}new", "- T3: fix round 3",
                            f"- T3: re-review: reject; {key}NEW", "- T3: fix round 4")
        code, out = rereview(two_new, capsys=capsys)
        assert code == 1 and "3 consecutive" in out.out, (key, out)


def test_an_approve_row_ends_the_round_and_its_class_is_ignored(tmp_path, capsys):
    # review F5 (controller ruling): `approve; class: same` is not flagged and `approve; class: new` does not count toward the cap
    for cls in ("same", "similar", "new", "bogus", ""):
        ledger = ledger_of(tmp_path, RISKY_T3, f"- T3: re-review: approve; class: {cls}")
        assert rereview(ledger, capsys=capsys)[0] == 0, cls
    ledger = ledger_of(tmp_path, RISKY_T3, *new_round(3, 2), *new_round(3, 3)[:1], "- T3: re-review: approve; class: new", "- T3: fix round 4",
                       "- T3: re-review: approve; class: new")
    assert rereview(ledger, capsys=capsys)[0] == 0  # two new rows and two approvals: not three
    ledger = ledger_of(tmp_path, RISKY_T3, *new_round(3, 2), "- T3: re-review: approve; class: new", *new_round(3, 3), *new_round(3, 4)[:1],
                       "- T3: re-review: approve")
    code, out = rereview(ledger, capsys=capsys)
    assert code == 1 and "3 consecutive" in out.out, out  # an approve row neither counts nor resets


def test_root_cause_restarts_the_new_class_count_only_with_text(tmp_path, capsys):
    # review F6 (controller ruling)
    for rc, want in (("- T3: root-cause: the shared lock", 0), ("- T3: root-cause:", 1), ("- T3: root-cause:   ", 1)):
        ledger = ledger_of(tmp_path, RISKY_T3, *new_round(3, 2), *new_round(3, 3)[:1], rc, "- T3: fix round 3", "- T3: re-review: reject; class: new",
                           "- T3: fix round 4", "- T3: re-review: approve")
        code, out = rereview(ledger, capsys=capsys)
        assert code == want, (rc, out)
        if want:
            assert "3 consecutive" in out.out, out


def test_a_near_miss_re_review_row_is_flagged_unparsed(tmp_path, capsys):
    # review F4: `T<n>:` then `re-review` that is not followed by `:` is not read as a re-review, so it is flagged, never silently skipped
    for row in ("re-review (round 1): reject; class: same", "re-review round 1: reject; class: same", "Re-Review : reject; class: same",
                "**re-review** reject; class: same"):
        for head in ("- T3: fix round 1; risky=no complex=no review=run", "- T3: fix round 1; risky=yes review=run"):
            ledger = ledger_of(tmp_path, head, f"- T3: {row}", "- T3: fix round 2", "- T3: root-cause: x", "- T3: re-review: approve")
            code, out = rereview(ledger, capsys=capsys)
            assert code == 1 and flagged(out) == ["T3"] and "unparsed re-review row" in out.out and "ledger line 2" in out.out, (row, head, out)
    # on a risky or load-bearing task a near-miss with no class is flagged too; on a risk=no task with no class it is only prose
    ledger = ledger_of(tmp_path, "- T3: fix round 1; risky=yes review=run", "- T3: re-review round 1: approve")
    code, out = rereview(ledger, capsys=capsys)
    assert code == 1 and "unparsed re-review row" in out.out, out
    ledger = ledger_of(tmp_path, "- T3: fix round 1; risky=no complex=no", "- T3: re-review not needed: low risk")
    assert rereview(ledger, capsys=capsys)[0] == 0
    # a word that merely starts with re-review, and a mention inside another row, are not near-miss rows
    ledger = ledger_of(tmp_path, "- T3: fix round 1; risky=yes review=run", "- T3: re-reviewed by hand", "- T3: re-review: approve")
    assert rereview(ledger, capsys=capsys)[0] == 0


def test_unparsed_rows_name_the_first_one_and_yield_to_a_class_flag_on_the_same_task(tmp_path, capsys):
    ledger = ledger_of(tmp_path, "- T3: fix round 1; risky=yes review=run", "- T3: re-review round 1: reject", "- T3: fix round 2",
                       "- T3: re-review round 2: reject", "- T3: re-review: approve")
    code, out = rereview(ledger, capsys=capsys)
    assert code == 1 and flagged(out) == ["T3"] and "unparsed re-review row at ledger line 2" in out.out, out
    # one FLAG line per task: the class flag (which names the row to root-cause) comes first, then the unparsed row would show after a fix
    ledger = ledger_of(tmp_path, "- T3: fix round 1; risky=yes review=run", "- T3: re-review: reject; class: same", "- T3: re-review round 2: reject",
                       "- T3: re-review: approve")
    code, out = rereview(ledger, capsys=capsys)
    assert code == 1 and flagged(out) == ["T3"] and len(out.out.splitlines()) == 1 and "no root-cause line" in out.out and "unparsed" not in out.out, out


def test_a_near_miss_row_is_not_also_read_as_a_fix_round_or_a_risk_label(tmp_path, capsys):
    # re-check R3: `re-review pending, fix round 2 planned` is an unparsed re-review row, not a fix round: on an unlabelled task it must not
    # become an `unclassified` fix-round flag, and on a risk=no task it is only prose
    for head in ("- T1: review=run: 1 blocking", "- T1: risky=no complex=no review=run: 1 blocking"):
        ledger = ledger_of(tmp_path, head, "- T1: re-review pending, fix round 2 planned")
        code, out = rereview(ledger, capsys=capsys)
        assert (code, out.out) == (0, "ok\n"), (head, out)
    # a risk label inside the near-miss row does not make the task risky either
    ledger = ledger_of(tmp_path, "- T1: risky=no complex=no review=run", "- T1: re-review risky=yes, fix round 2 planned")
    code, out = rereview(ledger, capsys=capsys)
    assert (code, out.out) == (0, "ok\n"), out


def test_a_parsed_re_review_row_is_not_also_read_as_a_fix_round_or_a_risk_label(tmp_path, capsys):
    # the words in a re-review row's own text (what the next step will be, a label it quotes) are not ledger facts about the task
    ledger = ledger_of(tmp_path, "- T1: review=run: 1 blocking", "- T1: re-review: reject, blocking=1 (fix round 2 next); class: new")
    code, out = rereview(ledger, capsys=capsys)
    assert (code, out.out) == (0, "ok\n"), out
    ledger = ledger_of(tmp_path, "- T1: fix round 1; risky=no complex=no review=run", "- T1: re-review: reject (risky=yes would need more); class: new")
    code, out = rereview(ledger, capsys=capsys)
    assert (code, out.out) == (0, "ok\n"), out


# --- review fixes: new_class_cap is read, `ledger opus`, F8 and F9 wording ----------------------------------------------
def with_config(tmp_path, monkeypatch, body):
    cfg = tmp_path / "orchkit.toml"
    cfg.write_text(body)
    monkeypatch.setenv("ORCHKIT_CONFIG", str(cfg))


def test_new_class_cap_comes_from_the_config_and_two_means_flag_the_third(tmp_path, capsys, monkeypatch):
    for sub in ("a", "b", "c"):
        (tmp_path / sub).mkdir()
    two = ledger_of(tmp_path / "a", RISKY_T3, *new_round(3, 2), "- T3: re-review: reject; class: new", "- T3: re-review: approve")
    three = ledger_of(tmp_path / "b", RISKY_T3, *new_round(3, 2), *new_round(3, 3), "- T3: re-review: reject; class: new", "- T3: re-review: approve")
    monkeypatch.setenv("ORCHKIT_CONFIG", str(tmp_path / "none.toml"))  # absent file: fails closed, not default
    assert rereview(three, capsys=capsys)[0] == 2
    with_config(tmp_path, monkeypatch, "[approvals]\nnew_class_cap = 1\n")
    code, out = rereview(two, capsys=capsys)
    assert code == 1 and flagged(out) == ["T3"] and "2 consecutive" in out.out, out
    with_config(tmp_path, monkeypatch, "[approvals]\nnew_class_cap = 0\n")
    code, out = rereview(ledger_of(tmp_path / "c", RISKY_T3, "- T3: re-review: reject; class: new", "- T3: re-review: approve"), capsys=capsys)
    assert code == 1 and "1 consecutive" in out.out, out
    with_config(tmp_path, monkeypatch, "[approvals]\nnew_class_cap = 3\n")
    assert rereview(three, capsys=capsys)[0] == 0
    with_config(tmp_path, monkeypatch, "[approvals]\nnew_class_cap = 2\n")
    assert rereview(two, capsys=capsys)[0] == 0
    code, out = rereview(three, capsys=capsys)
    assert code == 1 and "3 consecutive" in out.out, out
    with_config(tmp_path, monkeypatch, "[approvals]\nnew_class_cap = \"x\"\n")
    assert rereview(three, capsys=capsys)[0] == 2
    with_config(tmp_path, monkeypatch, "[approvals\n")
    assert rereview(two, capsys=capsys)[0] == 2


def test_new_class_cap_is_taken_from_a_loaded_cfg_in_ctx(tmp_path, capsys):
    from orchkit import config
    cfg = config.load(tmp_path / "missing-ok.toml") if False else None
    three = ledger_of(tmp_path, RISKY_T3, *new_round(3, 2), *new_round(3, 3), "- T3: re-review: approve")
    ctx = {"cfg": {"approvals": {"new_class_cap": 5}}}
    assert ledgerview.main(["rereview", str(three)], ctx) == 0


def opus(path, *extra, capsys):
    code = ledgerview.main(["opus", str(path), *extra], {})
    return code, capsys.readouterr()


def test_ledger_opus_counts_opus_lines_against_the_allowance(tmp_path, capsys, monkeypatch):
    with_config(tmp_path, monkeypatch, "[approvals]\nopus_root_cause = 2\n")
    led = ledger_of(tmp_path, "T1: risky=no", "opus: auditor-opus root cause for T1", "- opus: executor-opus rebuild", "mention opus: x y",
                    "T2: opus: z")
    code, out = opus(led, capsys=capsys)
    assert (code, out.out) == (1, "opus: used 2 of 2\n"), out
    one = ledger_of(tmp_path, "opus: auditor-opus root cause")
    code, out = opus(one, capsys=capsys)
    assert (code, out.out) == (0, "opus: used 1 of 2\n")
    led = ledger_of(tmp_path, "T1: risky=no", "opus: auditor-opus root cause for T1", "- opus: executor-opus rebuild", "mention opus: x y",
                    "T2: opus: z")
    code, out = opus(led, "--allowance", "3", capsys=capsys)
    assert (code, out.out) == (0, "opus: used 2 of 3\n")
    code, out = opus(led, "--allowance", "0", capsys=capsys)
    assert (code, out.out) == (1, "opus: used 2 of 0\n")
    code, out = opus(ledger_of(tmp_path, "T1: x"), "--allowance", "0", capsys=capsys)
    assert (code, out.out) == (1, "opus: used 0 of 0\n")


def test_ledger_opus_ask_and_malformed_input_never_exit_zero(tmp_path, capsys, monkeypatch):
    led = ledger_of(tmp_path, "opus: auditor-opus why")
    with_config(tmp_path, monkeypatch, "")
    code, out = opus(led, capsys=capsys)
    assert code == 1 and "allowance not set; ask" in out.err and out.out == "opus: used 1 of ask\n", out
    assert opus(led, "--allowance", "2", capsys=capsys)[0] == 0
    for bad in ("-1", "x", "1.5", ""):
        assert opus(led, "--allowance", bad, capsys=capsys)[0] == 64, bad
    assert opus(tmp_path / "missing.md", "--allowance", "2", capsys=capsys)[0] == 2
    assert ledgerview.main(["opus"], {}) == 64
    assert opus(ledger_of(tmp_path, "opus:", "opus: ", "opus:   "), "--allowance", "5", capsys=capsys)[0] == 2
    with_config(tmp_path, monkeypatch, "[approvals]\nopus_root_cause = \"many\"\n")
    assert opus(led, capsys=capsys)[0] == 2
    assert opus(led, "--allowance", "2", capsys=capsys)[0] == 2  # an unreadable config fails closed even with the flag
    bad = tmp_path / "bin.md"
    bad.write_bytes(b"\xff\xfe\x00")
    assert opus(bad, "--allowance", "2", capsys=capsys)[0] == 2


def test_ledger_opus_through_the_cli_and_the_help_names_it(tmp_path):
    from orchkit import cli
    led = ledger_of(tmp_path, "opus: auditor-opus why")
    assert cli.main(["ledger", "opus", str(led), "--allowance", "2"]) == 0
    assert "opus" in cli.HELP.split("ledger ", 1)[1].splitlines()[0]


def test_config_comment_says_auto_approve_listed_is_reserved_and_unread():
    src = (TOOLKIT / "orchkit" / "config.py").read_text()
    line = next(l for l in src.splitlines() if '"auto_approve_listed"' in l)
    assert "reserved" in line and "unread" in line and "without asking" not in line


def test_review_protocol_states_the_class_scope_and_stays_in_budget():
    text = (TOOLKIT / "reference" / "review-protocol.md").read_text()
    assert "A missing one counts only on a risky or load-bearing task" in text
    assert len(text.encode()) <= 7344 + 551 + 109 + 54 + 20 + 356 + 603 + 400 + 85  # 85: the pointer to Super-doctrine's copy and the subject it needs (R13); 400: risk reviews stay high, stated here (R11.8, operator 2026-12-23); 603: one first review per merge batch and the documents-only seat (operator, 2026-12-22); 20: the branch re-check seat (0.16.1; the one standing byte growth, flagged for approval); 356: the probe and deferral rules (0.13.0; measured 8414 B); 109: the reviewer resume rule, stated once here (0.11.0); 54: the re-review file rule, net of trims (0.12.0; measured 8058 B)


def _note(ledger, *args):
    return ledgerview.main(["note", str(ledger), *args], {})


def test_note_appends_one_ledger_line(tmp_path):
    led = tmp_path / "ledger.md"
    led.write_text("T1: risky=no review=run\n")
    assert _note(led, "--task", "T1", "--event", "merged", "--text", "abc1234") == 0
    assert led.read_text().splitlines() == ["T1: risky=no review=run", "T1: merged: abc1234"]
    assert _note(led, "--task", "T1", "--event", "ready") == 0
    assert _note(led, "--task", "T1", "--event", "note", "--text", "waiting on T2") == 0
    assert led.read_text().splitlines()[2:] == ["T1: ready", "T1: note: waiting on T2"]
    assert not list(tmp_path.rglob("*.tsv"))  # without --timeline: the ledger line only


def test_note_adds_missing_newline_and_creates_file(tmp_path):
    led = tmp_path / "ledger.md"
    led.write_text("T1: risky=no")
    assert _note(led, "--task", "T1", "--event", "ready") == 0
    assert led.read_text() == "T1: risky=no\nT1: ready\n"
    new = tmp_path / "new.md"
    assert _note(new, "--task", "T2", "--event", "ready") == 0
    assert new.read_text() == "T2: ready\n"


def test_note_line_is_parsed_by_rereview(tmp_path, capsys):
    led = tmp_path / "ledger.md"
    led.write_text("T3: risky=yes load-bearing=yes review=run\n")
    assert _note(led, "--task", "T3", "--event", "fix-round", "--text", "round 1") == 0
    assert led.read_text().splitlines()[1] == "T3: fix round: round 1"
    assert ledgerview.main(["rereview", str(led)], {}) == 1
    assert "FLAG T3" in capsys.readouterr().out
    assert _note(led, "--task", "T3", "--event", "re-review", "--text", "reject", "--class", "same") == 0
    assert led.read_text().splitlines()[2] == "T3: re-review: reject; class: same"
    assert ledgerview.main(["rereview", str(led)], {}) == 1
    assert "root-cause" in capsys.readouterr().out
    assert _note(led, "--task", "T3", "--event", "note", "--text", "x") == 0
    assert _note(led, "--task", "T3", "--event", "re-review", "--text", "approve", "--class", "new") == 0
    assert ledgerview.main(["rereview", str(led)], {}) == 1  # the same-class row still has no root cause
    capsys.readouterr()
    led2 = tmp_path / "l2.md"
    led2.write_text("T3: risky=yes review=run\n")
    assert _note(led2, "--task", "T3", "--event", "fix-round") == 0
    assert _note(led2, "--task", "T3", "--event", "re-review", "--text", "approve") == 0
    assert led2.read_text().splitlines()[2] == "T3: re-review: approve"
    assert ledgerview.main(["rereview", str(led2)], {}) == 0
    assert capsys.readouterr().out.strip() == "ok"


def test_note_class_only_on_re_review(tmp_path, capsys):
    led = tmp_path / "ledger.md"
    led.write_text("T1: risky=yes\n")
    assert _note(led, "--task", "T1", "--event", "fix-round", "--class", "new") == 64
    assert _note(led, "--task", "T1", "--event", "merged", "--class", "same") == 64
    assert _note(led, "--task", "T1", "--event", "re-review", "--text", "reject", "--class", "bogus") == 64
    assert led.read_text() == "T1: risky=yes\n"
    assert _note(led, "--task", "T1", "--event", "fix-round", "--text", "fix round 2") == 0


def test_note_usage_errors_exit_64(tmp_path):
    led = tmp_path / "ledger.md"
    led.write_text("T1: risky=no\n")
    for args in (
        ["--event", "ready"],
        ["--task", "T1"],
        ["--task", "1", "--event", "ready"],
        ["--task", "T1", "--event", "bogus"],
        ["--task", "T1", "--event", "note"],
        ["--task", "T1", "--event", "re-review"],
        ["--task", "T1", "--event", "ready", "--text", "two\nlines"],
        ["--task", "T1", "--event", "merged", "--text", "fix round 2"],
        ["--task", "T1", "--event", "ready", "--bogus"],
        ["--task", "T", "--event", "ready"],
        ["--task", "T1", "--event", "ready", "--text", "a\nb"],
        ["--task", "T1", "--event", "ready", "--text", "a\rb"],
        ["--task", "T1", "--event", "note", "--text", "  "],
        ["--task", "T1", "--event", "re-review", "--text", ""],
        ["--task", "T1", "--event", "re-review", "--text", "approve", "--class", "x"],
        ["--task", "T1", "--event", "re-review", "--text", "approve", "--class", "Same"],
        ["--task", "T1", "--event", "ready", "--text", "fixed abcdef1 round 2"],
        ["--task", "T1", "--event", "note", "--text", "fix round"],
    ):
        assert _note(led, *args) == 64, args
    assert ledgerview.main(["note"], {}) == 64
    assert led.read_text() == "T1: risky=no\n"


def test_note_unwritable_ledger_exits_2(tmp_path, capsys):
    assert _note(tmp_path, "--task", "T1", "--event", "ready") == 2  # a directory
    assert _note(tmp_path / "missing" / "l.md", "--task", "T1", "--event", "ready") == 2
    assert "orchkit: BROKEN ledger note" in capsys.readouterr().err


TL_HEADER = "iso_time\tevent\ttask\tseat\tagent_id"
ISO = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d"


def test_note_timeline_appends_one_row_in_the_pilot_columns(tmp_path):
    import re
    led, tl = tmp_path / "ledger.md", tmp_path / "timeline.tsv"
    led.write_text("T3: risky=no\n")
    assert _note(led, "--task", "T3", "--event", "merged", "--text", "abc1234", "--timeline", str(tl),
                 "--seat", "executor-sonnet/high", "--agent", "ad3ba6de8c5490d29") == 0
    assert led.read_text().splitlines() == ["T3: risky=no", "T3: merged: abc1234"]
    rows = tl.read_text().splitlines()
    assert rows[0] == TL_HEADER and len(rows) == 2
    assert re.fullmatch(ISO + r"\tmerged\tT3\texecutor-sonnet/high\tad3ba6de8c5490d29", rows[1]), rows[1]
    assert _note(led, "--task", "T3", "--event", "ready", "--timeline", str(tl)) == 0
    rows = tl.read_text().splitlines()
    assert len(rows) == 3 and rows[0] == TL_HEADER and re.fullmatch(ISO + r"\tready\tT3\t\t", rows[2]), rows
    assert len(led.read_text().splitlines()) == 3


def test_note_timeline_keeps_an_existing_header_and_adds_a_missing_newline(tmp_path):
    led, tl = tmp_path / "ledger.md", tmp_path / "timeline.tsv"
    tl.write_text(TL_HEADER + "\nold\trow")  # an existing file keeps its header; no second header
    assert _note(led, "--task", "T1", "--event", "fix-round", "--timeline", str(tl), "--seat", "s", "--agent", "a") == 0
    rows = tl.read_text().splitlines()
    assert rows[:2] == [TL_HEADER, "old\trow"] and len(rows) == 3 and rows[2].split("\t")[1:] == ["fix-round", "T1", "s", "a"]
    empty = tmp_path / "empty.tsv"
    empty.write_text("")  # an empty existing file gets the header too
    assert _note(led, "--task", "T1", "--event", "ready", "--timeline", str(empty)) == 0
    assert empty.read_text().splitlines()[0] == TL_HEADER and len(empty.read_text().splitlines()) == 2


def test_note_seat_and_agent_need_timeline_and_one_field(tmp_path):
    led, tl = tmp_path / "ledger.md", tmp_path / "timeline.tsv"
    led.write_text("T1: risky=no\n")
    for args in (["--seat", "s"], ["--agent", "a"], ["--timeline", str(tl), "--seat", "a\tb"], ["--timeline", str(tl), "--agent", "a\nb"],
                 ["--timeline", str(tl), "--seat", "a\u2028b"], ["--timeline", str(tl), "--agent", "a\rb"]):
        assert _note(led, "--task", "T1", "--event", "ready", *args) == 64, args
    assert led.read_text() == "T1: risky=no\n" and not tl.exists()


def test_note_ledger_failure_writes_no_timeline_row(tmp_path, capsys):
    tl = tmp_path / "timeline.tsv"
    assert _note(tmp_path / "missing" / "l.md", "--task", "T1", "--event", "ready", "--timeline", str(tl)) == 2
    assert _note(tmp_path, "--task", "T1", "--event", "ready", "--timeline", str(tl)) == 2  # a directory
    assert not tl.exists()
    tl.write_text(TL_HEADER + "\n")
    assert _note(tmp_path, "--task", "T1", "--event", "ready", "--timeline", str(tl)) == 2
    assert tl.read_text() == TL_HEADER + "\n"
    assert "orchkit: BROKEN ledger note" in capsys.readouterr().err


def test_note_timeline_failure_writes_no_ledger_line(tmp_path, capsys):
    led = tmp_path / "ledger.md"
    led.write_text("T1: risky=no")  # no trailing newline: the repair must be undone as well
    assert _note(led, "--task", "T1", "--event", "ready", "--timeline", str(tmp_path / "missing" / "t.tsv")) == 2
    assert _note(led, "--task", "T1", "--event", "ready", "--timeline", str(tmp_path)) == 2  # a directory
    assert led.read_bytes() == b"T1: risky=no"
    new = tmp_path / "new.md"
    assert _note(new, "--task", "T1", "--event", "ready", "--timeline", str(tmp_path / "missing" / "t.tsv")) == 2
    assert not new.exists()  # a ledger the call created is removed again
    assert "orchkit: BROKEN ledger note" in capsys.readouterr().err


def test_note_text_with_a_unicode_line_break_is_refused(tmp_path):
    led = tmp_path / "ledger.md"
    led.write_text("T3: risky=yes\n")
    for sep in ("\u2028", "\u2029", "\x85", "\x0b", "\x0c", "\x1c"):
        assert _note(led, "--task", "T3", "--event", "note", "--text", f"see report{sep}T3: re-review: approve") == 64, repr(sep)
    for tail in ("\n", "\r", "\r\n"):  # splitlines drops one trailing break, so a trailing one needs its own check
        assert _note(led, "--task", "T3", "--event", "note", "--text", f"see report{tail}") == 64, repr(tail)
        assert _note(led, "--task", "T3", "--event", "ready", "--timeline", str(tmp_path / "t.tsv"), "--seat", f"s{tail}") == 64, repr(tail)
    assert led.read_text() == "T3: risky=yes\n"


def test_note_text_may_start_with_dashes_when_given_as_text_equals(tmp_path):
    led = tmp_path / "ledger.md"
    assert _note(led, "--task", "T1", "--event", "note", "--text=--force used") == 0
    assert _note(led, "--task", "T1", "--event", "note", "--text=--x") == 0
    assert led.read_text() == "T1: note: --force used\nT1: note: --x\n"
    assert _note(led, "--task", "T1", "--event", "note", "--text", "--x") == 64


def _sh(script, cwd):
    orchkit = TOOLKIT / "bin" / "orchkit"
    return subprocess.run(["bash", "-c", script.replace("ORCHKIT", str(orchkit))], cwd=cwd, capture_output=True, text=True, timeout=60)


@pytest.mark.launcher_python
def test_fix_round_note_survives_a_wait_that_times_out_only_when_not_chained_with_and(tmp_path):
    """The bridge.md ordering: a `fix-round` note joined with `;` (or written first) survives a timed-out wait (124); `&&` loses it."""
    cmds = {
        "and": "ORCHKIT wait none.md --timeout 1 && ORCHKIT ledger note {l} --task T3 --event fix-round --text x",
        "semi": "ORCHKIT wait none.md --timeout 1; ORCHKIT ledger note {l} --task T3 --event fix-round --text x",
        "first": "ORCHKIT ledger note {l} --task T3 --event fix-round --text x && ORCHKIT wait none.md --timeout 1",
    }
    flags = {}
    for name, cmd in cmds.items():
        led = tmp_path / f"{name}.md"
        led.write_text("T3: risky=yes review=run\n")
        _sh(cmd.format(l=led), tmp_path)
        r = _sh(f"ORCHKIT ledger rereview {led} --task T3", tmp_path)
        flags[name] = (r.returncode, r.stdout.startswith("FLAG T3"))
    assert flags == {"and": (0, False), "semi": (1, True), "first": (1, True)}, flags


# --- hand-written fix-round and re-review lines (0.9.0): a warning, never an exit-code change ----------------------------
def test_rereview_note_written_ledger_has_no_hand_warning(tmp_path, capsys):
    lines = [
        "T3: risky=yes complex=no review=run",
        ledgerview.note_line("T3", "fix-round", "F1 root cause fixed", None),
        ledgerview.note_line("T3", "fix-round", None, None),
        ledgerview.note_line("T3", "re-review", "approve with fixes, blocking=1", "new"),
        ledgerview.note_line("T3", "fix-round", "second pass", None),
        ledgerview.note_line("T3", "re-review", "approve, blocking=0", "new"),
        ledgerview.note_line("T3", "merged", "abc1234", None),
    ]
    code, out = rereview(ledger_of(tmp_path, *lines), capsys=capsys)
    assert "WARN" not in out.out + out.err and (code, out.out) == (0, "ok\n"), out


def test_rereview_warns_on_pilot_hand_lines_without_changing_flags(capsys):
    code, out = rereview(PILOT, capsys=capsys)
    assert code == 0 and flagged(out) == [], out  # PR 1: the pilot's prose fix rounds are not shaped, so nothing is flagged
    warns = [ln for ln in out.err.splitlines() if ln.startswith("WARN") and "hand-written ledger line" in ln]
    assert len(warns) >= 1, out
    lines = PILOT.read_text().splitlines()
    for warn in warns:
        n = int(warn.split("ledger line ")[1].split(";")[0])
        assert ledgerview.FIX_LEGACY.search(lines[n - 1]) or ledgerview.RE_REVIEW.match(lines[n - 1].split(":", 1)[1]), warn


def test_rereview_hand_warning_names_line_number(tmp_path, capsys):
    code, out = rereview(ledger_of(tmp_path, "T3: risky=yes", "- T3: fixed in abc1234, round 2"), capsys=capsys)
    assert "WARN T3: hand-written ledger line 2; write it with orchkit ledger note" in out.err, out
    assert "--task T3 --event fix-round|re-review" in out.err
    assert ledgerview.hand_written("T3: risky=yes\n- T3: fixed in abc1234, round 2\n") == [("T3", 2)]


def test_rereview_task_filter_applies_to_warnings(tmp_path, capsys):
    ledger = ledger_of(tmp_path, "- T1: risky=yes fix round", "- T3: risky=no fixed in abc1234, round 2", "- T4: risky=no fix round 1")
    code, out = rereview(ledger, "--task", "T3", capsys=capsys)
    warns = [ln for ln in out.err.splitlines() if ln.startswith("WARN")]
    assert code == 0 and len(warns) == 1 and warns[0].startswith("WARN T3:"), out
    assert out.out.splitlines()[-1] == "ok T3", out


# --- the same warning for a fix-round or re-review line with no task id (the pilot 0.7.0 case) -------------------
def no_id_warns(out):
    return [ln for ln in out.err.splitlines() if ln.startswith("WARN") and "(no task id)" in ln]


def test_rereview_warns_on_a_fix_round_line_with_no_task_id_and_keeps_the_exit_code(tmp_path, capsys):
    ledger = ledger_of(tmp_path, "# fix round notes", "- T3: risky=no merged", "", "- the fixer re-ran the suite after a fix round", "re-review: approve")
    code, out = rereview(ledger, capsys=capsys)
    assert (code, out.out) == (0, "ok\n"), out
    warns = no_id_warns(out)
    assert [w.split("ledger line ")[1].split(" ")[0] for w in warns] == ["4", "5"], out  # the heading and the blank line are never warned
    assert all("--task T<n> --event fix-round|re-review" in w for w in warns)


def test_rereview_task_filter_suppresses_the_no_task_id_warning(tmp_path, capsys):
    ledger = ledger_of(tmp_path, "- T3: risky=no merged", "- fix round on the settings page")
    assert len(no_id_warns(rereview(ledger, capsys=capsys)[1])) == 1
    code, out = rereview(ledger, "--task", "T3", capsys=capsys)
    assert (code, out.out) == (0, "ok T3\n") and "WARN" not in out.err, out


def test_rereview_note_line_written_ledger_gives_no_warning_of_either_kind(tmp_path, capsys):
    lines = ["# progress", "T3: risky=yes complex=no review=run", ledgerview.note_line("T3", "fix-round", "F1", None),
             ledgerview.note_line("T3", "re-review", "approve, blocking=0", "new"), ledgerview.note_line("T3", "merged", "abc1234", None)]
    code, out = rereview(ledger_of(tmp_path, *lines), capsys=capsys)
    assert (code, out.out) == (0, "ok\n") and "WARN" not in out.err, out


# --- fix round 1: tagged hand-written shapes, one test per way the note shape can be loosened ----------------------------
def tagged_warn_lines(out):
    return [int(ln.split("ledger line ")[1].split(";")[0].split(" ")[0]) for ln in out.err.splitlines()
            if ln.startswith("WARN T") and "hand-written ledger line" in ln]


def test_rereview_warns_on_a_hand_written_re_review_line_with_a_task_id(tmp_path, capsys):
    code, out = rereview(ledger_of(tmp_path, "T3: risky=no", "- T3: re-review: approve"), capsys=capsys)
    assert (code, out.out) == (0, "ok\n"), out
    assert "WARN T3: hand-written ledger line 2;" in out.err, out


def test_rereview_warns_on_fix_round_text_after_the_words_but_not_on_the_note_shapes(tmp_path, capsys):
    code, out = rereview(ledger_of(tmp_path, "T3: risky=no", "T3: fix round 2 done", "T3: fix round", "T3: fix round: x"), capsys=capsys)
    assert (code, out.out) == (0, "ok\n"), out
    assert tagged_warn_lines(out) == [2], out


def test_rereview_warns_on_a_re_review_with_an_empty_verdict_but_not_on_the_note_shape(tmp_path, capsys):
    code, out = rereview(ledger_of(tmp_path, "T3: risky=no", "T3: re-review:", "T3: re-review: approve; class: new"), capsys=capsys)
    assert (code, out.out) == (0, "ok\n"), out
    assert tagged_warn_lines(out) == [2], out


def test_rereview_never_warns_no_task_id_on_a_bridge_mandated_shape_line(tmp_path, capsys):
    mandated = [
        "- Ruling: keep the retry loop - cheaper than a rewrite - if wrong, one fix round",
        "* Routing: fixer seat -> agent-a1 x model=sonnet effort=high; fixed in round 1",
        "Gate: fix round 1 passed", "opus: root-cause seat, one fix round", "Controller: fix round noted", "- Hand off: fixer takes it",
    ]
    code, out = rereview(ledger_of(tmp_path, "- T3: risky=no merged", *mandated), capsys=capsys)
    assert (code, out.out) == (0, "ok\n") and "WARN" not in out.err, out
    code, out = rereview(ledger_of(tmp_path, "- T3: risky=no merged", "- Rulings: kept; fix round later"), capsys=capsys)
    assert len(no_id_warns(out)) == 1, out  # `Rulings:` is not a mandated shape


# --- fix-round prose is not a fix round; lettered task ids (PR 1, T1) ---------------------------------------------------
def test_fix_round_prose_on_risky_task_is_not_flagged(tmp_path, capsys):
    ledger = ledger_of(tmp_path, "T5: risky=yes", "T5: merged; no fix round was needed")
    code, out = rereview(ledger, capsys=capsys)
    assert (code, out.out) == (0, "ok\n") and "FLAG" not in out.out, out
    assert 'WARN T5: line 2 mentions a fix round but is not "T5: fix round <k>"' in out.err, out


def test_fix_colon_prose_is_not_a_fix_round(tmp_path, capsys):
    code, out = rereview(ledger_of(tmp_path, "T5: risky=yes Fix: the parser"), capsys=capsys)
    assert code == 0 and "FLAG" not in out.out, out


def test_shaped_fix_round_without_rereview_still_flags(tmp_path, capsys):
    code, out = rereview(ledger_of(tmp_path, "T5: risky=yes", "T5: fix round 1"), capsys=capsys)
    assert code == 1 and flagged(out) == ["T5"], out
    code, out = rereview(ledger_of(tmp_path, "T5: risky=yes", "T5: fix round 1", "T5: re-review: approve"), capsys=capsys)
    assert code == 0, out


def test_lettered_task_id_is_a_task_line(tmp_path, capsys):
    code, out = rereview(ledger_of(tmp_path, "T8b: risky=yes", "T8b: fix round 1"), capsys=capsys)
    assert code == 1 and flagged(out) == ["T8b"], out
    seen, flags = ledgerview.check_ledger("T8b: risky=yes\nT8b: fix round 1\nT03: risky=no\n")
    assert seen == {"T8b", "T3"} and flags == [("T8b", 2, "no re-review")], (seen, flags)
    assert ledgerview.hand_written("T8b: risky=yes\nT8b: fix round 2 done\n") == [("T8b", 2)]


def test_rereview_accepts_lettered_task(tmp_path, capsys):
    ledger = ledger_of(tmp_path, "T8b: risky=yes", "T8b: fix round 1")
    code, out = rereview(ledger, "--task", "T8b", capsys=capsys)
    assert code == 1 and flagged(out) == ["T8b"], out
    code, out = rereview(ledger_of(tmp_path, "T8b: risky=yes"), "--task", "T8b", capsys=capsys)
    assert (code, out.out) == (0, "ok T8b\n"), out
    code, out = rereview(ledger, "--task", "T8", capsys=capsys)
    assert code == 2, out  # T8 and T8b are different tasks
    code, out = rereview(ledger, "--task", "T8bb", capsys=capsys)
    assert code == 64 and "T<n><letter>" in out.err, out


def test_leading_zero_ids_still_fold(tmp_path, capsys):
    ledger = ledger_of(tmp_path, "T03: risky=yes", "T3: fix round 1")
    assert ledgerview.check_ledger(ledger.read_text()) == ({"T3"}, [("T3", 2, "no re-review")])
    assert rereview(ledger, "--task", "T03", capsys=capsys)[0] == 1


# --- fix round 1 (review of T1): pin the shape predicate, the lettered-id branches and the mention WARN -------------------
def test_fix_round_shape_is_strict_about_what_follows_and_what_precedes_it(tmp_path, capsys):
    # on a risky T5: none of these is the shape `T5: fix round <k>`, `T5: fix round` or `T5: fix round: <text>`
    for line in ("T5: fix round was not needed", "T5: fix round-up", "T5: fix rounds 2", "T5: fix round 1b",
                 "T5: noted; T6: fix round 1", "see T5: fix round 1"):
        code, out = rereview(ledger_of(tmp_path, "T5: risky=yes", line), capsys=capsys)
        assert code == 0 and "FLAG" not in out.out, (line, out)
    for line in ("T5: fix round 1.", "T5: fix round 2: text", "- T5: fix round 3", "T5: fix round"):
        code, out = rereview(ledger_of(tmp_path, "T5: risky=yes", line), capsys=capsys)
        assert code == 1 and flagged(out) == ["T5"], (line, out)


def test_lettered_routing_head_is_a_task_line_and_the_letter_is_lowercased(tmp_path, capsys):
    seen, _ = ledgerview.check_ledger("T3: risky=no\nRouting: Task 8b start (by hand) -> agent-h1 x model=haiku effort=low\n")
    assert seen == {"T3", "T8b"}, seen
    ledger = ledger_of(tmp_path, "T8B: risky=yes", "T8B: fix round 1")
    code, out = rereview(ledger, capsys=capsys)
    assert code == 1 and flagged(out) == ["T8b"], out
    assert rereview(ledger, "--task", "T8b", capsys=capsys)[0] == 1


def test_flags_are_ordered_by_number_then_letter(tmp_path, capsys):
    lines = []
    for task in ("T10", "T2b", "T2"):
        lines += [f"{task}: risky=yes", f"{task}: fix round 1"]
    code, out = rereview(ledger_of(tmp_path, *lines), capsys=capsys)
    assert code == 1 and flagged(out) == ["T2", "T2b", "T10"], out
    _, flags = ledgerview.check_ledger("\n".join(lines) + "\n")
    assert [f[0] for f in flags] == ["T2", "T2b", "T10"], flags


def test_note_writes_lettered_task_lines_that_rereview_reads_without_a_hand_warning(tmp_path, capsys):
    ledger = ledger_of(tmp_path, "T8b: risky=yes review=run")
    assert ledgerview.main(["note", str(ledger), "--task", "T8b", "--event", "fix-round", "--text", "F1 fixed"], {}) == 0
    assert ledger.read_text().splitlines()[-1] == "T8b: fix round: F1 fixed"
    capsys.readouterr()
    code, out = rereview(ledger, capsys=capsys)
    assert code == 1 and flagged(out) == ["T8b"] and "WARN" not in out.err, out
    assert ledgerview.main(["note", str(ledger), "--task", "T8b", "--event", "re-review", "--text", "approve, blocking=0"], {}) == 0
    capsys.readouterr()
    code, out = rereview(ledger, "--task", "T8b", capsys=capsys)
    assert (code, out.out) == (0, "ok T8b\n") and "WARN" not in out.err, out
    assert ledgerview.main(["note", str(ledger), "--task", "T8bb", "--event", "fix-round"], {}) == 64


def test_mention_warn_is_for_risky_tasks_only_and_skips_re_review_and_root_cause_lines(tmp_path, capsys):
    ledger = ledger_of(
        tmp_path,
        "T5: risky=yes",                                          # 1
        "T5: merged; no fix round was needed",                    # 2: the one mention WARN
        "T5: re-review: approve; no fix round needed",            # 3: a re-review row, not a mention
        "T5: root-cause: no fix round helped",                    # 4: a root-cause row, not a mention
        "T6: risky=no",                                           # 5
        "T6: merged; no fix round was needed",                    # 6: not risky, so no mention WARN
    )
    code, out = rereview(ledger, capsys=capsys)
    assert (code, out.out) == (0, "ok\n"), out
    mentions = [ln for ln in out.err.splitlines() if "mentions a fix round" in ln]
    assert mentions == ['WARN T5: line 2 mentions a fix round but is not "T5: fix round <k>"'], out
    assert "hand-written ledger line 2;" not in out.err, out  # the mention WARN replaces the hand-written one on that line
    assert "WARN T6: hand-written ledger line 6;" in out.err, out


def test_summary_lists_each_task_once_in_order(tmp_path, capsys):
    led = tmp_path / "progress.md"
    led.write_text("T2: risky=no dispatched\nT1: risky=yes dispatched\nT2: fix round 1\nT1: merged\nT8b: started\nT2: risky=no more\n")
    code = ledgerview.main(["summary", "--ledger", str(led)], {})
    out = capsys.readouterr().out.splitlines()
    assert out == [
        "T2 risky=no rounds=1 rereview=n/a state=open",
        "T1 risky=yes rounds=0 rereview=n/a state=complete",
        "T8b risky=? rounds=0 rereview=n/a state=open",
        "summary: 3 tasks, 1 complete, 0 flagged",
    ] and code == 0


def test_summary_exits_one_when_a_risky_round_lacks_rereview(tmp_path, capsys):
    led = tmp_path / "progress.md"
    led.write_text("T3: risky=yes dispatched\nT3: fix round 1\nT4: risky=yes x\nT4: fix round 1\nT4: re-review: approve\n")
    code = ledgerview.main(["summary", "--ledger", str(led)], {})
    out = capsys.readouterr().out.splitlines()
    assert code == 1
    assert out[0] == "T3 risky=yes rounds=1 rereview=missing state=open flag=no re-review"
    assert out[1] == "T4 risky=yes rounds=1 rereview=ok state=open"
    assert out[-1] == "summary: 2 tasks, 0 complete, 1 flagged"


def test_rulings_lists_ruling_lines_with_line_numbers(tmp_path, capsys):
    led = tmp_path / "progress.md"
    led.write_text("# p\nRuling: keep A\nT1: x\n- Ruling: B\nT2: Ruling: C\nnot a Ruling: D\n")
    assert ledgerview.main(["rulings", "--ledger", str(led)], {}) == 0
    assert capsys.readouterr().out.splitlines() == ["L2: Ruling: keep A", "L4: Ruling: B", "L5: Ruling: C", "rulings: 3"]


def test_rulings_on_empty_ledger_prints_zero(tmp_path, capsys):
    led = tmp_path / "progress.md"
    led.write_text("")
    assert ledgerview.main(["rulings", "--ledger", str(led)], {}) == 0
    assert capsys.readouterr().out.splitlines() == ["rulings: 0"]


OLD_LEDGER = Path(__file__).resolve().parent / "fixtures" / "ledger_old_shape.md"


def test_summary_warns_on_lines_naming_a_task_in_no_known_shape(tmp_path, capsys):
    led = tmp_path / "progress.md"
    led.write_text("T1: risky=no x\nT4 scoped-context hook minors: complete (commits a..b)\n- T5 built abc\n")
    assert ledgerview.main(["summary", "--ledger", str(led)], {}) == 0
    cap = capsys.readouterr()
    assert "unparsed: 2 lines name a task id in no known shape" in cap.err.splitlines()
    assert cap.out.splitlines()[0].startswith("T1 ")


def test_summary_on_the_older_shape_ledger_reports_unparsed(capsys):
    ledgerview.main(["summary", "--ledger", str(OLD_LEDGER)], {})
    lines = [l for l in capsys.readouterr().err.splitlines() if l.startswith("unparsed: ")]
    assert lines == ["unparsed: 3 lines name a task id in no known shape"]


def test_rulings_accepts_the_parenthesised_form(tmp_path, capsys):
    led = tmp_path / "progress.md"
    led.write_text("Ruling (wait-guard perf): keep linear\nRuling: plain\nRuling (x) no colon\n")
    assert ledgerview.main(["rulings", "--ledger", str(led)], {}) == 0
    assert capsys.readouterr().out.splitlines() == ["L1: Ruling (wait-guard perf): keep linear", "L2: Ruling: plain", "rulings: 2"]


def test_rulings_on_the_older_shape_ledger_finds_five(capsys):
    ledgerview.main(["rulings", "--ledger", str(OLD_LEDGER)], {})
    out = capsys.readouterr().out.splitlines()
    assert out[-1] == "rulings: 5" and sum("Ruling (" in l for l in out) == 3


# --- review seat and findings per review (operator, 2026-12-22) -----------------------------------


@pytest.mark.parametrize("paths,docs", [
    (["README.md", "docs/a/b.md", "docs/notes.txt", "specs/1/plan.md", "CHANGELOG.rst"], True),
    (["README.md", "src/a.py"], False),
    (["plugins/x/skills/flow/SKILL.md"], False),
    (["plugins/x/agents/executor.md"], False),
    (["plugins/x/hooks/hooks.json"], False),
    (["plugins/x/reference/review-protocol.md"], False),
    (["x/templates/brief.md"], False),
    (["x/commands/go.md"], False),
    ([".claude/notes.md"], False),
    ([".supespec/project-rules.md"], False),
    (["CLAUDE.md"], False),
    (["sub/AGENTS.md"], False),
    (["docs/resume-prompt.md"], False),
    (["CLAUDE.local.md"], False),
    (["sub/AGENTS.override.md"], False),
    (["x/output-styles/terse.md"], False),
    (["x/rules/python.md"], False),
    (["tests/orchkit/fixtures/plans/a.md"], False),
    (["x/fixtures/a.md"], False),
    (["pyproject.toml"], False),
    (["requirements.txt"], False),
    ([], False),
])
def test_what_only_changes_documents(paths, docs):
    assert ledgerview.only_documents(paths) is docs


def _git(tree, *args):
    subprocess.run(["git", "-C", str(tree), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                   check=True, capture_output=True)


def test_first_review_names_the_seat_for_the_range(tmp_path, capsys):
    tree = tmp_path / "repo"
    tree.mkdir()
    _git(tree, "init", "-q")
    (tree / "a.py").write_text("x = 1\n")
    _git(tree, "add", "a.py")
    _git(tree, "commit", "-qm", "base")
    _git(tree, "tag", "base")
    (tree / "README.md").write_text("words\n")
    _git(tree, "add", "README.md")
    _git(tree, "commit", "-qm", "docs")
    ctx = {"repo_root": tree}
    assert ledgerview.main(["first-review", "base..HEAD"], ctx) == 0
    assert capsys.readouterr().out == "supespec:reviewer-sonnet model=sonnet effort=medium (documents only)\n"
    _git(tree, "mv", "a.py", "a.md")  # a renamed script is not a document change: its old name counts
    _git(tree, "commit", "-qm", "rename")
    assert ledgerview.main(["first-review", "base..HEAD"], ctx) == 0
    assert capsys.readouterr().out == "supespec:auditor-opus model=opus effort=high\n"
    assert ledgerview.main(["first-review", "nothing..HEAD"], ctx) == 2
    assert ledgerview.main(["first-review", "--output=x..HEAD"], ctx) == 64


def test_first_review_keeps_off_opus_when_the_allowance_is_zero(tmp_path, capsys):
    tree = tmp_path / "repo"
    tree.mkdir()
    _git(tree, "init", "-q")
    (tree / "a.py").write_text("x = 1\n")
    _git(tree, "add", "a.py")
    _git(tree, "commit", "-qm", "base")
    _git(tree, "tag", "base")
    (tree / "a.py").write_text("x = 2\n")
    _git(tree, "commit", "-qam", "code")
    sonnet = "supespec:reviewer-sonnet model=sonnet effort=medium (opus-allowance 0: no Opus)\n"
    opus = "supespec:auditor-opus model=opus effort=high\n"

    def seat(configured, *flags, span="base..HEAD"):
        cfg = config.defaults()
        cfg["approvals"]["opus_root_cause"] = configured
        code = ledgerview.main(["first-review", span, *flags], {"repo_root": tree, "cfg": cfg})
        return code, capsys.readouterr()

    assert seat(0)[1].out == sonnet  # the config says so
    assert seat("ask", "--allowance", "0")[1].out == sonnet  # the flow record's `opus-allowance: 0`
    assert seat("ask")[1].out == opus  # not set: unchanged
    assert seat(2)[1].out == opus
    assert seat(0, "--allowance", "2")[1].out == opus  # the flag wins, as for `ledger opus`
    code, got = seat(0, span="nothing..HEAD")
    assert code == 2 and "use the review seat" in got.err and "Opus seat" not in got.err
    code, got = seat(0, "--risky", span="nothing..HEAD")  # the risky batch keeps its high-effort seat on the error path
    assert code == 2 and "resolve-route T4 review --boundary security" in got.err
    assert seat(0, "--allowance", "x")[0] == 64
    risky = "supespec:reviewer-sonnet model=sonnet effort=high (opus-allowance 0: no Opus)\n"
    assert seat(0, "--risky")[1].out == risky  # a batch holding a plan with a risky task stays at high
    assert seat("ask", "--allowance", "0", "--risky")[1].out == risky
    assert seat(2, "--risky")[1].out == opus
    (tree / "README.md").write_text("words\n")
    _git(tree, "add", "README.md")
    _git(tree, "commit", "-qm", "docs")
    assert seat(0, "--risky", span="HEAD~1..HEAD")[1].out == (
        "supespec:reviewer-sonnet model=sonnet effort=medium (documents only)\n")  # documents stay medium


def _report(path, blocking, minor, mtime):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"Status: DONE\nKind: review\nVerdict: approve\nCounts: blocking={blocking} minor={minor} attacks=1\n")
    os.utime(path, (mtime, mtime))


def test_reviews_counts_findings_per_first_review_before_and_after(tmp_path, capsys):
    before, after = 1_700_000_000, 1_900_000_000
    _report(tmp_path / "a" / "one-review.md", 1, 2, before)
    _report(tmp_path / "a" / "two-review.md", 0, 4, before)
    _report(tmp_path / "a" / "one-review-rereview.md", 0, 0, before)
    _report(tmp_path / "b" / "batch-review.md", 3, 1, after)
    (tmp_path / "b" / "notes.md").write_text("Counts: blocking=9 minor=9\n")  # not a review report
    assert ledgerview.main(["reviews", str(tmp_path), "--split", "2027-01-01"], {}) == 0
    assert capsys.readouterr().out.splitlines() == [
        "before 2027-01-01: first reviews=2 blocking=1 (0.50 per review) minor=6 (3.00 per review); re-checks=1",
        "from 2027-01-01: first reviews=1 blocking=3 (3.00 per review) minor=1 (1.00 per review); re-checks=0",
    ]
    assert ledgerview.main(["reviews", str(tmp_path)], {}) == 0
    assert capsys.readouterr().out == "all: first reviews=3 blocking=4 (1.33 per review) minor=7 (2.33 per review); re-checks=1\n"
    assert ledgerview.main(["reviews", str(tmp_path / "none")], {}) == 2
    assert ledgerview.main(["reviews", str(tmp_path), "--split", "soon"], {}) == 64
