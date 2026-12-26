from pathlib import Path

from orchkit import ledgerview

FIXTURE = [
    "T3: risky=yes dispatched",
    "T1: risky=yes dispatched",
    "T3: fix round",
    "T3: re-review: approve",
    "T1: fix round",
    "T1: re-review: approve",
    "T3: note: fix round 1 done 21237ee (F1-F4); handoff header at 10/10 core lines, template 40/40",
    "T1: note: fix round 1 done 3931b34, 603c9bd, 30a659d, 18763c1; caps lowered to final sizes (7 bodies, -1642 B total), no raise",
    "Task 3: complete (commits 25d66a4..21237ee, review clean after 1 fix round; 4 minor deferred)",
]


def ledger_of(tmp_path, *lines):
    path = tmp_path / "ledger.md"
    path.write_text("".join(f"{line}\n" for line in lines))
    return path


def rereview(path, capsys):
    code = ledgerview.main(["rereview", str(path)], {})
    return code, capsys.readouterr()


def test_summary_flagged_row_ends_with_flag_reason(tmp_path, capsys):
    led = ledger_of(tmp_path, "T1: risky=yes dispatched", "T1: fix round 1", "T2: risky=no dispatched")
    code = ledgerview.main(["summary", "--ledger", str(led)], {})
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "T1 risky=yes rounds=1 rereview=missing state=open flag=no re-review", out
    assert out[1] == "T2 risky=no rounds=0 rereview=n/a state=open"
    assert out[2] == "summary: 2 tasks, 0 complete, 1 flagged" and code == 1


def test_note_line_mentioning_a_fix_round_does_not_warn(tmp_path, capsys):
    code, out = rereview(ledger_of(tmp_path, "T3: risky=yes", "T3: fix round", "T3: re-review: approve", "T3: note: fix round 1 done 21237ee (F1-F4)"), capsys)
    assert "WARN" not in out.err and code == 0, out


def test_task_complete_line_mentioning_a_fix_round_does_not_warn(tmp_path, capsys):
    code, out = rereview(ledger_of(tmp_path, "T3: risky=yes", "T3: fix round", "T3: re-review: approve", "Task 3: complete (commits a..b, review clean after 1 fix round)"), capsys)
    assert "WARN" not in out.err and code == 0, out


def test_hand_written_note_with_no_shaped_fix_round_before_it_still_warns(tmp_path, capsys):
    code, out = rereview(ledger_of(tmp_path, "T3: risky=yes", "T3: note: fix round 1 done 21237ee", "T3: complete (merged after review)"), capsys)
    assert 'WARN T3: line 2 mentions a fix round but is not "T3: fix round <k>"' in out.err, out


def test_complete_colon_fix_round_is_not_prose(tmp_path, capsys):
    code, out = rereview(ledger_of(tmp_path, "T3: risky=yes", "T3: fix round", "T3: re-review: approve", "T3: complete: fix round 2 done abc1234"), capsys)
    assert 'WARN T3: line 4 mentions a fix round but is not "T3: fix round <k>"' in out.err, out


def test_summary_flag_reasons_are_phrases_not_keys(tmp_path, capsys):
    led = ledger_of(tmp_path, "T1: risky=yes dispatched", "T1: fix round 1", "T1: re-review: approve with fixes", "T1: fix round 2")
    ledgerview.main(["summary", "--ledger", str(led)], {})
    out = capsys.readouterr().out
    assert "flag=missing" not in out and "flag=no class" in out, out


def test_other_prose_fix_round_mentions_still_warn(tmp_path, capsys):
    code, out = rereview(ledger_of(tmp_path, "T5: risky=yes", "T5: merged; no fix round was needed"), capsys)
    assert 'WARN T5: line 2 mentions a fix round but is not "T5: fix round <k>"' in out.err, out


def test_pr2_ledger_lines_47_49_51_no_longer_warn(tmp_path, capsys):
    code, out = rereview(ledger_of(tmp_path, *FIXTURE), capsys)
    assert "WARN" not in out.err and code == 0, out


def test_no_rereview_flag_points_at_the_review_protocol_resume_rule(tmp_path, capsys):
    code, out = rereview(ledger_of(tmp_path, "T1: risky=yes", "T1: fix round 1"), capsys)
    assert code == 1 and "reference/review-protocol.md" in out.out, out
    assert "once the same reviewer has checked" not in out.out
