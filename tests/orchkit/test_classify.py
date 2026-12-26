import json
import re
from pathlib import Path

import pytest

from orchkit import OK, REPORT, USAGE, cli, config
from orchkit import classify

FIX = Path(__file__).resolve().parent / "fixtures" / "plans"

X1 = "executor-haiku medium (MR-X1)"
X4 = "executor-sonnet high (MR-X4)"
X6 = "executor-sonnet medium (MR-X6)"
R2 = "reviewer-sonnet high (MR-R2)"

TERMS = ["submit", "send", "invite", "dm", "token", "lock", "atomic", "delete", "ratelimit_http"]
LINE = re.compile(r"^class=(\S+) mechanical=(\S+) review=(\S+)(?: notes=(\S+))? executor=(.+?) reviewer=(.+)$")


def make_cfg(**over):
    cfg = config.defaults()
    cfg["classify"].update(
        src_globs=["src/**"],
        risk_terms=list(TERMS),
        risk_paths=["src/ratelimit_http.py", "src/steps/submit*"],
        mechanical_paths=["tests/test_*roster*.py", "config/platform-guidance.yaml", "docs/**", "*.md"],
    )
    cfg["classify"].update(over)
    return cfg


def run(capsys, plan, task, *extra, cfg=None, ctx=None):
    """Run classify; returns (exit code, parsed fields, raw stdout)."""
    context = {"cfg": cfg or make_cfg()}
    context.update(ctx or {})
    argv = ["--plan", str(plan), "--task", str(task), *extra]
    code = classify.main(argv, context)
    out = capsys.readouterr().out
    line = out.strip().splitlines()[0] if out.strip() else ""
    m = LINE.match(line)
    fields = None
    if m:
        fields = dict(zip(["class", "mechanical", "review", "notes", "executor", "reviewer"], m.groups()))
    return code, fields, out


def write_plan(tmp_path, *tasks):
    """tasks: (id, title, body) triples."""
    text = "# Plan\n\n" + "\n".join(f"### Task {i}: {t}\n\n{b}\n" for i, t, b in tasks)
    path = tmp_path / "plan.md"
    path.write_text(text)
    return path


def files_line(*paths):
    return "**Files:** Create " + ", ".join(f"`{p}`" for p in paths)


# ---------------------------------------------------------------- rubric table

def test_the_rubric_has_one_line_per_rule():
    assert list(classify.RUBRIC) == ["K0", "K1", "K2", "K3", "K4", "K5", "K6"]
    for text in classify.RUBRIC.values():
        assert text and "\n" not in text


def test_the_rubric_text_matches_the_code():
    for term in classify.BASE_RISK_TERMS:
        assert term in classify.RUBRIC["K1"]
    assert "suffix" in classify.RUBRIC["K1"] and "extend" in classify.RUBRIC["K1"]
    assert "validator" in classify.RUBRIC["K5"] and "gate" in classify.RUBRIC["K5"]
    assert "test suite" in classify.RUBRIC["K5"] and "high" in classify.RUBRIC["K5"]
    assert "250" in classify.RUBRIC["K4"] and "10" in classify.RUBRIC["K4"]
    assert "3" in classify.RUBRIC["K2"] and "3" in classify.RUBRIC["K3"]
    for key in ("K2", "K4"):
        assert "advisory" in classify.RUBRIC[key] and "no review" in classify.RUBRIC[key]
    assert "advisory" in classify.RUBRIC["K3"] and "safety" in classify.RUBRIC["K3"]
    for word in ("completion", "resume", "retry", "state predicate"):
        assert word in classify.RUBRIC["K6"]


# ---------------------------------------------------------------- K0

def test_a_plain_task_is_skipped_with_no_reviewer(capsys):
    code, f, out = run(capsys, FIX / "plain.md", 1)
    assert code == OK
    assert out.strip().splitlines()[0] == f"class=S mechanical=- review=skipped(K0) executor={X6} reviewer=none"
    assert f["review"] == "skipped(K0)" and f["reviewer"] == "none"


def test_sender_and_admin_do_not_match_send_and_dm(capsys):
    code, f, _ = run(capsys, FIX / "plain.md", 2)
    assert (code, f["review"], f["reviewer"]) == (OK, "skipped(K0)", "none")


# ---------------------------------------------------------------- K1

def test_k1_by_a_risk_term_and_the_json_lists_the_matched_terms(capsys):
    code, f, _ = run(capsys, FIX / "risky.md", 1)
    assert code == OK
    assert f["review"] == "required(K1)" and f["reviewer"] == R2 and f["executor"] == X4 and f["class"] == "R"
    _, _, out = run(capsys, FIX / "risky.md", 1, "--json")
    data = json.loads(out)
    assert data["terms"] == ["send", "dm"] and data["risk_paths"] == []
    assert data["review_triggers"] == ["K1"]


def test_k1_by_a_risk_path_alone(capsys):
    code, f, _ = run(capsys, FIX / "risky.md", 2)
    assert (code, f["review"]) == (OK, "required(K1)")
    data = json.loads(run(capsys, FIX / "risky.md", 2, "--json")[2])
    assert data["risk_paths"] == ["src/ratelimit_http.py"]
    alone = json.loads(run(capsys, FIX / "risky.md", 3, "--json")[2])
    assert alone["risk_paths"] == ["src/steps/submit_step.py"] and alone["review_triggers"] == ["K1"]


def test_k1_by_a_risk_path_glob(capsys):
    assert run(capsys, FIX / "risky.md", 3)[1]["review"] == "required(K1)"
    data = json.loads(run(capsys, FIX / "risky.md", 3, "--json")[2])
    assert data["risk_paths"] == ["src/steps/submit_step.py"]


def test_term_matching_ignores_case(capsys):
    assert run(capsys, FIX / "risky.md", 4)[1]["review"] == "required(K1)"


def test_a_term_with_an_underscore_matches_as_one_word(capsys):
    assert run(capsys, FIX / "risky.md", 5)[1]["review"] == "required(K1)"


def test_a_term_inside_a_longer_word_does_not_match(tmp_path, capsys):
    body = files_line("src/names.py") + "\n\nNames such as myratelimit_httpx and the resubmit field stay plain text here."
    plan = write_plan(tmp_path, (1, "Prefix names", body))
    code, f, _ = run(capsys, plan, 1)
    assert (code, f["review"], f["reviewer"]) == (OK, "skipped(K0)", "none")


@pytest.mark.parametrize("text,term,hit", [
    ("send the DM now", "send", True),
    ("the sender column", "send", False),
    ("senders and sent", "send", False),
    ("resend it", "send", False),
    ("send, then stop", "send", True),
    ("(send)", "send", True),
    ("send_now", "send", True),
    ("SEND", "send", True),
    ("an axb value", "a.b", False),
    ("an a.b value", "a.b", True),
    ("it is fail-closed here", "fail-closed", True),
    ("it is fail-closedly here", "fail-closed", False),
])
def test_risk_terms_in_is_whole_word_and_case_insensitive(text, term, hit):
    cfg = make_cfg(risk_terms=[term])
    assert (term in classify.risk_terms_in(text, cfg)) is hit


def test_risk_terms_in_returns_each_term_once_base_terms_first_then_configured_ones():
    cfg = make_cfg(risk_terms=["zork", "send", "frob"])
    found = classify.risk_terms_in("frob send send DM dm zork", cfg)
    assert found == ["send", "dm", "zork", "frob"]
    assert classify.risk_terms_in("", cfg) == []


@pytest.mark.parametrize("path,hit", [
    ("src/ratelimit_http.py", True),
    ("src/steps/submit_step.py", True),
    ("src/steps/submit.py", True),
    ("./src/steps/submit.py", True),
    ("src/steps/other.py", False),
    ("src/ratelimit_http.pyc", False),
    ("lib/src/steps/submit.py", False),
])
def test_risk_path_hit(path, hit):
    assert classify.risk_path_hit(path, make_cfg()) is hit


def test_a_risk_path_with_a_directory_glob_matches_nested_files():
    cfg = make_cfg(risk_paths=["src/auth/**"])
    assert classify.risk_path_hit("src/auth/a/b.py", cfg)
    assert classify.risk_path_hit("src/auth/b.py", cfg)
    assert not classify.risk_path_hit("src/authx/b.py", cfg)


# ---------------------------------------------------------------- K2

def test_k2_with_three_source_files(capsys):
    code, f, _ = run(capsys, FIX / "complex.md", 8)
    assert (code, f["review"], f["notes"], f["reviewer"], f["executor"]) == (OK, "skipped(K0)", "K2", "none", X6)


def test_no_k2_with_two_source_files_and_a_test_file(capsys):
    _, f, _ = run(capsys, FIX / "complex.md", 9)
    assert (f["review"], f["reviewer"]) == ("skipped(K0)", "none")


def test_k2_counts_a_line_range_and_a_brace_group(capsys):
    assert run(capsys, FIX / "complex.md", 10)[1]["notes"] == "K2"


def test_k2_counts_a_repeated_path_once(tmp_path, capsys):
    body = "**Files:** Modify `src/a.py`, `src/a.py:3-9`, `src/b.py`\n\nx"
    plan = write_plan(tmp_path, (1, "Edit", body))
    assert run(capsys, plan, 1)[1]["review"] == "skipped(K0)"


def test_k2_follows_the_configured_source_globs(tmp_path, capsys):
    body = files_line("pkg/a.py", "pkg/b.py", "pkg/c.py") + "\n\nx"
    plan = write_plan(tmp_path, (1, "Edit", body))
    assert run(capsys, plan, 1)[1]["notes"] is None
    assert run(capsys, plan, 1, cfg=make_cfg(src_globs=["pkg/**"]))[1]["notes"] == "K2"


def test_the_files_list_stops_at_the_first_blank_line(tmp_path, capsys):
    body = files_line("src/a.py", "src/b.py") + "\n\nLater text names `src/c.py` and `src/d.py`.\n"
    plan = write_plan(tmp_path, (1, "Edit", body))
    assert run(capsys, plan, 1)[1]["review"] == "skipped(K0)"


def test_a_bulleted_files_list_is_read(tmp_path, capsys):
    body = "**Files:**\n- Create: `src/a.py`\n- Modify: `src/b.py`\n- Modify: `src/c.py`\n\nx"
    plan = write_plan(tmp_path, (1, "Edit", body))
    assert run(capsys, plan, 1)[1]["notes"] == "K2"


# ---------------------------------------------------------------- K3 and K4

def test_k3_with_three_later_tasks_naming_its_produces(capsys):
    code, f, _ = run(capsys, FIX / "loadbearing.md", 1)
    assert (code, f["review"], f["executor"], f["class"]) == (OK, "skipped(K0)", X4, "R")
    assert f["notes"] == "K3,K4" and f["reviewer"] == "none"
    data = json.loads(run(capsys, FIX / "loadbearing.md", 1, "--json")[2])
    assert data["consumers"] == ["2", "3", "4"]


def test_k3_by_a_goal_that_names_fail_closed(capsys):
    code, f, _ = run(capsys, FIX / "loadbearing.md", 5)
    assert (code, f["review"], f["executor"]) == (OK, "required(K3)", X4)


def test_k3_by_a_goal_that_names_atomic(capsys):
    code, f, _ = run(capsys, FIX / "loadbearing.md", 6)
    assert (code, f["review"], f["executor"]) == (OK, "required(K1,K3)", X4)
    data = json.loads(run(capsys, FIX / "loadbearing.md", 6, "--json")[2])
    assert data["safety_terms"] == ["atomic"]


def test_a_name_in_a_step_body_is_not_a_consumer(capsys):
    data = json.loads(run(capsys, FIX / "loadbearing.md", 1, "--json")[2])
    assert "7" not in data["consumers"]


def test_a_longer_name_is_not_a_consumer(capsys):
    data = json.loads(run(capsys, FIX / "loadbearing.md", 8, "--json")[2])
    assert data["consumers"] == ["10"]
    assert data["review_triggers"] == []


def test_an_earlier_task_is_not_a_consumer(tmp_path, capsys):
    plan = write_plan(
        tmp_path,
        (1, "Reader", files_line("lib/r.py") + "\n\nConsumes: `base_open`."),
        (2, "Reader two", files_line("lib/r2.py") + "\n\nConsumes: `base_open`."),
        (3, "Reader three", files_line("lib/r3.py") + "\n\nConsumes: `base_open`."),
        (4, "Base", files_line("lib/b.py") + "\n\nProduces: `base_open(path)`."),
    )
    assert run(capsys, plan, 4)[1]["review"] == "skipped(K0)"


def test_two_consumers_give_k4_without_k3(capsys):
    code, f, _ = run(capsys, FIX / "complex.md", 3)
    assert (code, f["review"], f["notes"], f["executor"]) == (OK, "skipped(K0)", "K4", X6)


def test_one_consumer_gives_no_review(capsys):
    assert run(capsys, FIX / "complex.md", 6)[1]["review"] == "skipped(K0)"


def test_produces_names_come_from_the_dotted_leading_identifier(tmp_path, capsys):
    plan = write_plan(
        tmp_path,
        (1, "Base", files_line("lib/b.py") + "\n\nProduces (named for later tasks): `pkg.mod.plan_and_apply(a, b) -> (x, y)`, `Thing`."),
        (2, "A", files_line("lib/a.py") + "\n\nConsumes: `plan_and_apply`."),
        (3, "B", files_line("lib/c.py") + "\n\nConsumes: `Thing` from the base."),
    )
    data = json.loads(run(capsys, plan, 1, "--json")[2])
    assert data["consumers"] == ["2", "3"]


def test_k4_by_ten_test_functions(capsys):
    code, f, _ = run(capsys, FIX / "complex.md", 1)
    assert (code, f["review"], f["notes"], f["reviewer"], f["class"]) == (OK, "skipped(K0)", "K4", "none", "M")


def test_no_k4_with_nine_test_functions(capsys):
    assert run(capsys, FIX / "complex.md", 2)[1]["review"] == "skipped(K0)"


def block_of(n_lines, *, last=False):
    head = "### Task 1: Long task\n**Files:** Create `lib/long.py`\n"
    body = "".join(f"plain filler line {i}\n" for i in range(n_lines - 2))
    tail = "" if last else "### Task 2: Next\nshort\n"
    return "# Plan\n\n" + head + body + tail


@pytest.mark.parametrize("n,expected", [(249, None), (250, "K4"), (251, "K4")])
def test_k4_at_two_hundred_fifty_lines(tmp_path, capsys, n, expected):
    plan = tmp_path / "p.md"
    plan.write_text(block_of(n))
    f = run(capsys, plan, 1)[1]
    assert (f["review"], f["notes"]) == ("skipped(K0)", expected)


@pytest.mark.parametrize("n,expected", [(249, None), (250, "K4")])
def test_the_last_task_in_the_file_is_counted_to_the_end(tmp_path, capsys, n, expected):
    plan = tmp_path / "p.md"
    plan.write_text(block_of(n, last=True))
    f = run(capsys, plan, 1)[1]
    assert (f["review"], f["notes"]) == ("skipped(K0)", expected)


def test_trailing_blank_lines_do_not_count_toward_the_size(tmp_path, capsys):
    plan = tmp_path / "p.md"
    plan.write_text(block_of(249, last=True) + "\n" * 20)
    assert run(capsys, plan, 1)[1]["review"] == "skipped(K0)"


# ---------------------------------------------------------------- per-task review only for risky tasks

def _consumer_plan(tmp_path, title="Base", goal=""):
    use = lambda n: (n, f"User {n}", files_line(f"lib/u{n}.py") + "\n\nConsumes: `base_open`.")
    base = goal + files_line("lib/b.py") + "\n\nProduces: `base_open(path)`."
    return write_plan(tmp_path, (1, title, base), use(2), use(3), use(4))


def test_a_k2_only_task_is_skipped_with_a_note(tmp_path, capsys):
    body = files_line("src/a.py", "src/b.py", "src/c.py") + "\n\nRename a helper."
    code, f, out = run(capsys, write_plan(tmp_path, (1, "Rename a helper", body)), 1)
    assert (code, f["review"], f["notes"], f["reviewer"]) == (OK, "skipped(K0)", "K2", "none")
    assert " review=skipped(K0) notes=K2 executor=" in out


def test_a_k4_only_task_is_skipped_with_a_note(tmp_path, capsys):
    plan = tmp_path / "p.md"
    plan.write_text(block_of(250))
    code, f, _ = run(capsys, plan, 1)
    assert (code, f["review"], f["notes"], f["reviewer"]) == (OK, "skipped(K0)", "K4", "none")


def test_a_consumer_only_k3_task_is_skipped_but_gets_the_risk_executor(tmp_path, capsys):
    _, f, _ = run(capsys, _consumer_plan(tmp_path), 1)
    assert (f["review"], f["reviewer"], f["executor"], f["class"]) == ("skipped(K0)", "none", X4, "R")
    assert f["notes"] == "K3,K4"
    data = json.loads(run(capsys, _consumer_plan(tmp_path), 1, "--json")[2])
    assert data["review_triggers"] == [] and data["review_notes"] == ["K3", "K4"]


def test_a_safety_goal_requires_a_review(tmp_path, capsys):
    body = "The reader is fail-closed on a bad file.\n\n" + files_line("lib/a.py") + "\n\nx"
    _, f, _ = run(capsys, write_plan(tmp_path, (1, "Reader", body)), 1)
    assert (f["review"], f["reviewer"], f["executor"]) == ("required(K3)", R2, X4)


def test_a_safety_goal_with_consumers_needs_no_consumer_note(tmp_path, capsys):
    plan = _consumer_plan(tmp_path, goal="The output stays confinement-safe.\n\n")
    _, f, _ = run(capsys, plan, 1)
    assert f["review"].startswith("required(") and "K3" in f["review"] and f["notes"] == "K4"


@pytest.mark.parametrize("title", [
    "Resume after interruption", "Retry a failed step", "Completion check for a plan", "The state predicate for done",
    "Retries and resumed runs",
])
def test_a_state_task_requires_a_review(tmp_path, capsys, title):
    plan = write_plan(tmp_path, (1, title, files_line("lib/a.py") + "\n\nx"))
    code, f, _ = run(capsys, plan, 1)
    assert (code, f["review"], f["reviewer"]) == (OK, "required(K6)", R2)
    assert f["executor"] == X6 and f["class"] != "R"


@pytest.mark.parametrize("word", classify.STATE_TERMS)
def test_every_state_word_requires_a_review(tmp_path, capsys, word):
    plan = write_plan(tmp_path, (1, f"Handle the {word} case", files_line("lib/a.py") + "\n\nx"))
    data = json.loads(run(capsys, plan, 1, "--json")[2])
    assert data["review"] == "required(K6)" and word in data["state_terms"]


@pytest.mark.parametrize("word", [
    "resumable", "resumption", "retryable", "retriable", "completed", "finished",
    "resumes", "resumed", "resuming", "retries", "retried", "retrying", "completion",
])
def test_the_derivatives_of_the_rule_19_words_require_a_review(tmp_path, capsys, word):
    plan = write_plan(tmp_path, (1, f"The {word} import", files_line("lib/a.py") + "\n\nx"))
    f = run(capsys, plan, 1)[1]
    assert (f["review"], f["reviewer"]) == ("required(K6)", R2)


@pytest.mark.parametrize("word", ["migrated", "dropped", "hooked", "backfilled"])
def test_inflected_review_terms_require_review(tmp_path, capsys, word):
    plan = write_plan(tmp_path, (1, f"The {word} import", files_line("lib/a.py") + "\n\nx"))
    f = run(capsys, plan, 1)[1]
    assert f["review"] == "required(K6)"


@pytest.mark.parametrize("word", classify.REVIEW_TERMS)
def test_every_review_only_term_requires_a_review(tmp_path, capsys, word):
    plan = write_plan(tmp_path, (1, f"Handle the {word} case", files_line("lib/a.py") + "\n\nx"))
    data = json.loads(run(capsys, plan, 1, "--json")[2])
    assert data["review"] == "required(K6)" and word in data["review_terms"] and data["state_terms"] == []


def test_the_review_only_terms_are_the_ruled_list():
    assert classify.REVIEW_TERMS == ["migrate", "migration", "migrations", "schema", "drop", "backfill", "hook", "hooks",
                                     "resumability", "re-entrant", "reattempt"]
    for word in classify.REVIEW_TERMS:
        assert word in classify.RUBRIC["K6"]


def test_a_review_only_term_leaves_class_and_executor_unchanged(tmp_path, capsys):
    plain = write_plan(tmp_path, (1, "Handle the jobs table", "Rework the jobs table.\n\n" + files_line("lib/a.py") + "\n\nx"))
    p = run(capsys, plain, 1)[1]
    flagged = write_plan(tmp_path, (1, "Handle the jobs table", "Migrate the jobs table and backfill it.\n\n" + files_line("lib/a.py") + "\n\nx"))
    f = run(capsys, flagged, 1)[1]
    assert (p["review"], f["review"]) == ("skipped(K0)", "required(K6)")
    assert (f["class"], f["executor"]) == (p["class"], p["executor"]) and f["class"] != "R" and f["executor"] == X6


def test_the_migration_probe_task_is_required_with_three_source_files(tmp_path, capsys):
    body = ("Migrate the jobs table to the v2 schema and backfill existing rows; drop the old column.\n\n"
            + files_line("src/db/schema.py", "src/db/migration.py", "src/jobs/store.py") + "\n\nx")
    f = run(capsys, write_plan(tmp_path, (1, "Database migration for the jobs table", body)), 1)[1]
    assert f["review"] == "required(K6)" and f["notes"] == "K2" and f["executor"] == X6


def test_done_is_not_a_state_word(tmp_path, capsys):
    plan = write_plan(tmp_path, (1, "Get it done", files_line("lib/a.py") + "\n\nx"))
    assert run(capsys, plan, 1)[1]["review"] == "skipped(K0)"


def test_a_state_word_in_the_goal_requires_a_review(tmp_path, capsys):
    plan = write_plan(tmp_path, (1, "Runner", "The runner may resume a stopped run.\n\n" + files_line("lib/a.py") + "\n\nx"))
    data = json.loads(run(capsys, plan, 1, "--json")[2])
    assert data["review"] == "required(K6)" and data["state_terms"] == ["resume"]


def test_a_state_word_in_a_step_body_alone_is_not_k6(tmp_path, capsys):
    body = files_line("lib/a.py") + "\n\n- [ ] **Step 1: edit**\n\nretry the call and resume."
    plan = write_plan(tmp_path, (1, "Palette", body))
    assert run(capsys, plan, 1)[1]["review"] == "skipped(K0)"


# ---------------------------------------------------------------- K5

@pytest.mark.parametrize("task", [1, 2, 3])
def test_k5_when_the_title_names_a_validator_a_gate_or_a_suite(capsys, task):
    code, f, _ = run(capsys, FIX / "gate.md", task)
    assert (code, f["review"], f["reviewer"]) == (OK, "required(K5)", R2)


@pytest.mark.parametrize("task", [1, 2, 3])
def test_k5_is_risk_content_and_takes_the_high_executor_row(capsys, task):
    _, f, _ = run(capsys, FIX / "gate.md", task)
    assert (f["executor"], f["class"], f["mechanical"]) == (X4, "R", "-")


def test_k5_forces_mechanical_off(tmp_path, capsys):
    body = files_line("docs/notes.md") + "\n\nRun `python3 scripts/regen.py --write` to regenerate the file."
    plain = write_plan(tmp_path, (1, "Guidance file", body))
    assert run(capsys, plain, 1)[1]["mechanical"] == "b"
    gated = write_plan(tmp_path, (1, "Guidance gate", body))
    _, f, _ = run(capsys, gated, 1)
    assert (f["mechanical"], f["executor"], f["review"]) == ("-", X4, "required(K5)")
    failing = write_text(tmp_path, "fail.txt", FAILING_OK)
    roster = write_plan(tmp_path, (1, "Roster validator", files_line("tests/test_platform_roster.py") + "\n\nPin."))
    assert run(capsys, roster, 1, "--failing", str(failing))[1]["mechanical"] == "-"
    conflict = write_text(tmp_path, "c.txt", CONFLICT_DOCS)
    merge = write_plan(tmp_path, (1, "Docs gate", files_line("docs/notes.md") + "\n\nMerge."))
    assert run(capsys, merge, 1, "--conflict", str(conflict))[1]["mechanical"] == "-"


@pytest.mark.parametrize("title", ["Gated rollout", "Validates input", "Gateway", "Suites of colours"])
def test_k5_words_match_whole_words_only(tmp_path, capsys, title):
    plan = write_plan(tmp_path, (1, title, files_line("lib/p.py") + "\n\nPlain."))
    assert run(capsys, plan, 1)[1]["review"] == "skipped(K0)"


def test_no_k5_for_an_ordinary_title(capsys):
    _, f, _ = run(capsys, FIX / "gate.md", 4)
    assert (f["review"], f["reviewer"]) == ("skipped(K0)", "none")


def test_a_gate_word_in_the_body_alone_is_not_k5(tmp_path, capsys):
    plan = write_plan(tmp_path, (1, "Colour palette", files_line("lib/p.py") + "\n\nThe gate colour and the validator colour."))
    assert run(capsys, plan, 1)[1]["review"] == "skipped(K0)"


def test_the_triggers_are_listed_in_rule_order(tmp_path, capsys):
    body = files_line("src/a.py", "src/b.py", "src/c.py") + "\n\nsend the message"
    plan = write_plan(tmp_path, (1, "Path validator", body))
    f = run(capsys, plan, 1)[1]
    assert (f["review"], f["notes"]) == ("required(K1,K5)", "K2")


# ---------------------------------------------------------------- mechanical: b and d (from the plan alone)

def test_mechanical_b_for_a_named_regeneration_command(capsys):
    code, f, _ = run(capsys, FIX / "mechanical.md", 1)
    assert (code, f["mechanical"], f["executor"], f["class"]) == (OK, "b", X1, "M")
    assert f["review"] == "skipped(K0)" and f["reviewer"] == "none"


def test_no_mechanical_when_a_source_file_is_also_edited(capsys):
    _, f, _ = run(capsys, FIX / "mechanical.md", 2)
    assert (f["mechanical"], f["executor"]) == ("-", X6)


def test_no_mechanical_when_the_word_regenerated_has_no_command(capsys):
    _, f, _ = run(capsys, FIX / "mechanical.md", 9)
    assert (f["mechanical"], f["executor"]) == ("-", X6)


def test_mechanical_d_for_an_evidence_copy(capsys):
    code, f, _ = run(capsys, FIX / "mechanical.md", 3)
    assert (code, f["mechanical"], f["executor"]) == (OK, "d", X1)


def test_no_mechanical_d_when_the_copy_lands_in_the_source_tree(capsys):
    _, f, _ = run(capsys, FIX / "mechanical.md", 4)
    assert (f["mechanical"], f["executor"]) == ("-", X6)


def test_no_mechanical_d_when_the_task_also_writes_code(capsys):
    _, f, _ = run(capsys, FIX / "mechanical.md", 10)
    assert f["mechanical"] == "-"


def test_a_plain_edit_is_not_mechanical(capsys):
    assert run(capsys, FIX / "mechanical.md", 8)[1]["mechanical"] == "-"


def test_any_k1_hit_forces_mechanical_off(capsys):
    code, f, _ = run(capsys, FIX / "mechanical.md", 5)
    assert (code, f["mechanical"], f["review"], f["executor"]) == (OK, "-", "required(K1)", X4)


def test_a_k1_risk_path_forces_mechanical_off(tmp_path, capsys):
    body = files_line("src/ratelimit_http.py") + "\n\nRun `python3 scripts/regen.py --write` to regenerate the file."
    plan = write_plan(tmp_path, (1, "Regen", body))
    cfg = make_cfg(mechanical_paths=["src/ratelimit_http.py"])
    assert run(capsys, plan, 1, cfg=cfg)[1]["mechanical"] == "-"


def test_a_load_bearing_regeneration_stays_on_the_higher_row(tmp_path, capsys):
    regen = files_line("config/platform-guidance.yaml") + "\n\nRun `python3 scripts/regen.py --write` to regenerate the file.\n\nProduces: `guidance_rows`."
    use = lambda n: (n, f"User {n}", files_line(f"lib/u{n}.py") + "\n\nConsumes: `guidance_rows`.")
    plan = write_plan(tmp_path, (1, "Regen", regen), use(2), use(3), use(4))
    _, f, _ = run(capsys, plan, 1)
    assert (f["review"], f["notes"], f["executor"]) == ("skipped(K0)", "K3,K4", X4)


# ---------------------------------------------------------------- mechanical: a (failing output)

FAILING_OK = (
    "FAILED tests/test_platform_roster.py::test_count - assert 41 == 42\n"
    "tests/test_platform_roster.py:12: in test_count\n"
    "E       assert 41 == 42\n"
    "E       AssertionError\n"
)


def write_text(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text)
    return path


def test_mechanical_a_for_a_literal_assertion_in_a_mechanical_file(tmp_path, capsys):
    failing = write_text(tmp_path, "fail.txt", FAILING_OK)
    code, f, _ = run(capsys, FIX / "mechanical.md", 6, "--failing", str(failing))
    assert (code, f["mechanical"], f["executor"], f["class"]) == (OK, "a", X1, "M")


def test_no_mechanical_a_without_failing_output(capsys):
    _, f, _ = run(capsys, FIX / "mechanical.md", 6)
    assert f["mechanical"] == "-"


@pytest.mark.parametrize("name,text", [
    ("source file", "FAILED tests/test_engine.py::test_x - assert 41 == 42\nE       assert 41 == 42\n"),
    ("both files", FAILING_OK + "src/engine.py:9: in run\n"),
    ("no literal", "tests/test_platform_roster.py:12: in t\nE       assert compute() == other()\n"),
    ("no equality", "tests/test_platform_roster.py:12: in t\nE       assert result is not None\n"),
    ("other error", "tests/test_platform_roster.py:12: in t\nE       KeyError: 'x'\nE       assert 41 == 42\n"),
    ("import error", "tests/test_platform_roster.py:3: ImportError\nE       assert 41 == 42\n"),
    ("no path", "E       assert 41 == 42\n"),
    ("empty", ""),
])
def test_no_mechanical_a_when_the_evidence_does_not_fit(tmp_path, capsys, name, text):
    failing = write_text(tmp_path, "fail.txt", text)
    code, f, _ = run(capsys, FIX / "mechanical.md", 6, "--failing", str(failing))
    assert (code, f["mechanical"], f["executor"]) == (OK, "-", X6), name


def test_a_string_literal_assertion_counts_as_a_literal(tmp_path, capsys):
    text = "tests/test_platform_roster.py:5: in t\nE       assert 'a' == 'b'\n"
    failing = write_text(tmp_path, "fail.txt", text)
    assert run(capsys, FIX / "mechanical.md", 6, "--failing", str(failing))[1]["mechanical"] == "a"


def test_an_absolute_failing_path_under_the_repo_root_is_read_relative(tmp_path, capsys):
    root = tmp_path / "repo"
    root.mkdir()
    text = f"{root}/tests/test_platform_roster.py:12: in t\nE       assert 41 == 42\n"
    failing = write_text(tmp_path, "fail.txt", text)
    _, f, _ = run(capsys, FIX / "mechanical.md", 6, "--failing", str(failing), ctx={"repo_root": root})
    assert f["mechanical"] == "a"
    other = tmp_path / "elsewhere"
    other.mkdir()
    _, f, _ = run(capsys, FIX / "mechanical.md", 6, "--failing", str(failing), ctx={"repo_root": other})
    assert f["mechanical"] == "-"


def test_k1_forces_mechanical_off_even_with_valid_failing_output(tmp_path, capsys):
    body = files_line("tests/test_platform_roster.py") + "\n\nChange the pinned count and send the report."
    plan = write_plan(tmp_path, (1, "Roster pin", body))
    failing = write_text(tmp_path, "fail.txt", FAILING_OK)
    code, f, _ = run(capsys, plan, 1, "--failing", str(failing))
    assert (code, f["mechanical"], f["review"], f["executor"]) == (OK, "-", "required(K1)", X4)


# ---------------------------------------------------------------- mechanical: c (conflict hunks)

CONFLICT_DOCS = (
    "CONFLICT (content): Merge conflict in docs/notes.md\n"
    "diff --cc docs/notes.md\n"
    "++<<<<<<< HEAD\n"
    " line a\n"
    "++=======\n"
    " line b\n"
    "++>>>>>>> topic\n"
)


def test_mechanical_c_for_conflict_hunks_only_in_docs_and_roster_files(tmp_path, capsys):
    conflict = write_text(tmp_path, "conflict.txt", CONFLICT_DOCS)
    code, f, _ = run(capsys, FIX / "mechanical.md", 7, "--conflict", str(conflict))
    assert (code, f["mechanical"], f["executor"]) == (OK, "c", X1)


def test_mechanical_c_accepts_a_status_style_listing(tmp_path, capsys):
    conflict = write_text(tmp_path, "conflict.txt", "UU docs/notes.md\nAA tests/test_platform_roster.py\n")
    assert run(capsys, FIX / "mechanical.md", 7, "--conflict", str(conflict))[1]["mechanical"] == "c"


@pytest.mark.parametrize("text", [
    CONFLICT_DOCS + "CONFLICT (content): Merge conflict in src/engine.py\n",
    "UU docs/notes.md\nUU src/engine.py\n",
    "UU src/engine.py\n",
    "<<<<<<< HEAD\nline\n=======\nline\n>>>>>>> x\n",
    "",
])
def test_no_mechanical_c_when_a_hunk_is_outside_docs_and_rosters_or_unreadable(tmp_path, capsys, text):
    conflict = write_text(tmp_path, "conflict.txt", text)
    code, f, _ = run(capsys, FIX / "mechanical.md", 7, "--conflict", str(conflict))
    assert (code, f["mechanical"], f["executor"]) == (OK, "-", X6)


def test_k1_forces_mechanical_off_for_a_docs_conflict(tmp_path, capsys):
    body = files_line("docs/notes.md") + "\n\nResolve the merge, then send the result."
    plan = write_plan(tmp_path, (1, "Merge docs", body))
    conflict = write_text(tmp_path, "conflict.txt", CONFLICT_DOCS)
    assert run(capsys, plan, 1, "--conflict", str(conflict))[1]["mechanical"] == "-"


# ---------------------------------------------------------------- parse failures and usage

@pytest.mark.parametrize("task", [1, 3, 99])
def test_an_unparsable_task_requires_review_and_exits_one(capsys, task):
    code, f, out = run(capsys, FIX / "unparsable.md", task)
    assert code == REPORT
    assert f["review"] == "required(parse)" and f["reviewer"] == R2 and f["executor"] == X4
    assert f["mechanical"] == "-"


def test_a_parsable_task_next_to_unparsable_ones_still_parses(capsys):
    code, f, _ = run(capsys, FIX / "unparsable.md", 4)
    assert (code, f["review"]) == (OK, "skipped(K0)")


@pytest.mark.parametrize("content", ["", "no headings here\n", "### Task\n\nbody\n"])
def test_a_plan_without_the_task_requires_review(tmp_path, capsys, content):
    plan = write_text(tmp_path, "p.md", content)
    code, f, _ = run(capsys, plan, 1)
    assert (code, f["review"]) == (REPORT, "required(parse)")


def test_a_missing_plan_file_requires_review(tmp_path, capsys):
    code, f, _ = run(capsys, tmp_path / "absent.md", 1)
    assert (code, f["review"]) == (REPORT, "required(parse)")


def test_a_plan_that_is_not_text_requires_review(tmp_path, capsys):
    plan = tmp_path / "p.md"
    plan.write_bytes(b"### Task 1: x\n\xff\xfe\x00\n")
    code, f, _ = run(capsys, plan, 1)
    assert (code, f["review"]) == (REPORT, "required(parse)")


def test_the_task_id_must_match_whole(tmp_path, capsys):
    plan = write_plan(tmp_path, (11, "Eleven", files_line("lib/e.py") + "\n\nsend it"))
    code, f, _ = run(capsys, plan, 1)
    assert (code, f["review"]) == (REPORT, "required(parse)")
    code, f, _ = run(capsys, plan, 11)
    assert (code, f["review"]) == (OK, "required(K1)")


def test_a_task_is_cut_at_the_next_task_heading(tmp_path, capsys):
    plan = write_plan(
        tmp_path,
        (1, "First", files_line("lib/a.py") + "\n\nplain text"),
        (2, "Second", files_line("lib/b.py") + "\n\nsend it"),
    )
    assert run(capsys, plan, 1)[1]["review"] == "skipped(K0)"
    assert run(capsys, plan, 2)[1]["review"] == "required(K1)"


def test_a_missing_plan_or_task_argument_is_a_usage_error(capsys):
    assert classify.main(["--task", "1"], {"cfg": make_cfg()}) == USAGE
    assert classify.main(["--plan", str(FIX / "plain.md")], {"cfg": make_cfg()}) == USAGE
    assert classify.main(["--plan", str(FIX / "plain.md"), "--task", "1", "--bogus"], {"cfg": make_cfg()}) == USAGE
    assert capsys.readouterr().out == ""


def test_an_unreadable_evidence_file_is_a_usage_error(tmp_path, capsys):
    code = classify.main(
        ["--plan", str(FIX / "mechanical.md"), "--task", "6", "--failing", str(tmp_path / "absent.txt")],
        {"cfg": make_cfg()},
    )
    assert code == USAGE
    assert capsys.readouterr().out == ""


# ---------------------------------------------------------------- json and the command line

def test_json_carries_the_line_and_every_matched_input(capsys):
    code, _, out = run(capsys, FIX / "complex.md", 8, "--json")
    data = json.loads(out)
    assert code == OK
    assert data["review"] == "skipped(K0)" and data["review_triggers"] == [] and data["review_notes"] == ["K2"]
    assert data["line"].split()[2:4] == ["review=skipped(K0)", "notes=K2"]
    assert data["src_files"] == ["src/one.py", "src/two.py", "src/three.py"]
    assert data["executor"] == X6 and data["reviewer"] == "none" and data["mechanical"] == "-"
    assert data["line"].startswith("class=")
    for key in ("terms", "risk_paths", "consumers", "safety_terms"):
        assert key in data


def test_json_for_an_unparsable_task_still_parses_and_exits_one(capsys):
    code, _, out = run(capsys, FIX / "unparsable.md", 99, "--json")
    data = json.loads(out)
    assert code == REPORT and data["review"] == "required(parse)"


def test_the_command_runs_through_the_cli(tmp_path, monkeypatch, capsys):
    conf = tmp_path / "conf.toml"
    conf.write_text('[classify]\nsrc_globs = ["src/**"]\nrisk_terms = ["send"]\n')
    monkeypatch.setenv("ORCHKIT_CONFIG", str(conf))
    assert cli.main(["classify", "--plan", str(FIX / "risky.md"), "--task", "1"]) == OK
    out = capsys.readouterr().out
    assert "review=required(K1)" in out
    assert cli.main(["classify", "--plan", str(FIX / "plain.md"), "--task", "1"]) == OK
    assert "review=skipped(K0)" in capsys.readouterr().out
    assert cli.main(["classify", "--plan", str(FIX / "plain.md"), "--task", "9"]) == REPORT


def test_the_default_config_classifies_without_a_config_file(capsys):
    code, f, _ = run(capsys, FIX / "plain.md", 1, cfg=config.defaults())
    assert (code, f["review"]) == (OK, "skipped(K0)")


# ---------------------------------------------------------------- a skip needs every input to be read

def test_a_task_without_a_files_line_requires_review_and_exits_one(tmp_path, capsys):
    plan = write_plan(tmp_path, (1, "Do a thing", "Just prose describing a change."))
    code, f, _ = run(capsys, plan, 1)
    assert (code, f["review"], f["reviewer"], f["executor"]) == (REPORT, "required(parse)", R2, X4)


@pytest.mark.parametrize("line", [
    "**Files:** none",
    "**Files:** the engine module",
    "**Files:** Modify `engine`",
    "**Files:** Modify `$U/orchkit/a.py`",
    "**Files:** Modify `src/{a,b}.py`, `$HOME/x.py`",
])
def test_a_files_line_that_names_no_readable_path_requires_review(tmp_path, capsys, line):
    plan = write_plan(tmp_path, (1, "Do a thing", line + "\n\nPlain."))
    code, f, _ = run(capsys, plan, 1)
    assert (code, f["review"]) == (REPORT, "required(parse)")


def test_a_files_line_with_a_readable_path_is_still_skipped(tmp_path, capsys):
    plan = write_plan(tmp_path, (1, "Do a thing", files_line("lib/a.py") + "\n\nPlain."))
    assert run(capsys, plan, 1)[1]["review"] == "skipped(K0)"


def test_a_produces_line_that_names_nothing_readable_requires_review(tmp_path, capsys):
    body = files_line("lib/a.py") + "\n\nProduces: the reader function."
    plan = write_plan(tmp_path, (1, "Reader", body), (2, "User", files_line("lib/b.py") + "\n\nConsumes: the reader."))
    code, f, _ = run(capsys, plan, 1)
    assert (code, f["review"]) == (REPORT, "required(parse)")


@pytest.mark.parametrize("word", ["none", "None.", "n/a", "nothing", "-"])
def test_a_produces_line_that_says_none_is_read(tmp_path, capsys, word):
    plan = write_plan(tmp_path, (1, "Reader", files_line("lib/a.py") + f"\n\nProduces: {word}"))
    assert run(capsys, plan, 1)[1]["review"] == "skipped(K0)"


def test_a_task_with_no_title_requires_review(tmp_path, capsys):
    plan = tmp_path / "p.md"
    plan.write_text("### Task 1:\n\n" + files_line("lib/a.py") + "\n\nPlain.\n")
    assert run(capsys, plan, 1)[1]["review"] == "required(parse)"


def test_a_skip_prints_only_when_every_rule_was_checked_and_none_held(tmp_path, capsys):
    plan = write_plan(tmp_path, (1, "Do a thing", files_line("lib/a.py") + "\n\nPlain.\n\nProduces: `thing`."))
    code, f, _ = run(capsys, plan, 1)
    assert (code, f["review"], f["reviewer"]) == (OK, "skipped(K0)", "none")


# ---------------------------------------------------------------- built-in base terms and inflections

@pytest.mark.parametrize("term", list(classify.BASE_RISK_TERMS))
def test_every_base_term_triggers_k1_with_an_empty_configured_list(tmp_path, capsys, term):
    plan = write_plan(tmp_path, (1, "Do a thing", files_line("lib/a.py") + f"\n\nThis step uses the {term} here."))
    code, f, _ = run(capsys, plan, 1, cfg=make_cfg(risk_terms=[]))
    assert (code, f["review"]) == (OK, "required(K1)"), term


def test_the_base_list_covers_the_named_risk_content():
    needed = {"send", "submit", "claim", "owner", "ownership", "lock", "token", "auth", "http", "tunnel",
              "proxy", "delete", "push", "restart", "secret", "credential", "irreversible"}
    assert needed <= set(classify.BASE_RISK_TERMS)


@pytest.mark.parametrize("text", [
    "sends", "submitted", "submitting", "locks", "locked", "locking", "tokens", "deleted", "deleting",
    "pushes", "pushed", "pushing", "restarted", "restarting", "claimed", "claims", "owners", "credentials",
    "proxies", "SUBMITTED", "tunnelled",
])
def test_plain_inflections_of_a_base_term_match(text):
    cfg = make_cfg(risk_terms=[])
    assert classify.risk_terms_in(f"the step {text} it", cfg) != [], text


@pytest.mark.parametrize("text", [
    "unsubmitted", "resubmit", "sender", "senders", "permit", "transmit", "locker", "tokenize", "tokenizer",
    "unlocked", "relock", "authority", "authentic", "httpx", "owned", "ownerless", "pushy", "deleter",
    "lockfile", "sendnow", "mytoken",
])
def test_words_that_only_contain_a_base_term_do_not_match(text):
    cfg = make_cfg(risk_terms=[])
    assert classify.risk_terms_in(f"the step {text} it", cfg) == [], text


def test_an_inflection_names_the_base_term_it_matched():
    cfg = make_cfg(risk_terms=[])
    assert classify.risk_terms_in("It submitted the forms and locked tokens.", cfg) == ["submit", "lock", "token"]


def test_configured_terms_extend_the_base_list_and_never_replace_it(tmp_path, capsys):
    cfg = make_cfg(risk_terms=["zork"])
    assert classify.risk_terms_in("zork and send", cfg) == ["send", "zork"]
    plan = write_plan(tmp_path, (1, "Do a thing", files_line("lib/a.py") + "\n\nPlain zorking text."))
    assert run(capsys, plan, 1, cfg=cfg)[1]["review"] == "required(K1)"


def test_a_configured_term_takes_the_same_inflections():
    cfg = make_cfg(risk_terms=["zork"])
    assert classify.risk_terms_in("zorks, zorked, zorking", cfg) == ["zork"]
    assert classify.risk_terms_in("unzork zorkish", cfg) == []


def test_the_default_config_sees_http_tunnel_proxy_claim_and_auth(tmp_path, capsys):
    body = files_line("src/a.py") + "\n\nAdd outbound HTTP tunnel proxy, claim ownership, auth credentials."
    plan = write_plan(tmp_path, (1, "Do a thing", body))
    assert run(capsys, plan, 1, cfg=config.defaults())[1]["review"] == "required(K1)"
    body = files_line("src/a.py") + "\n\nIt sends the message and submitted forms, locks, tokens."
    plan = write_plan(tmp_path, (1, "Do a thing", body))
    assert run(capsys, plan, 1, cfg=config.defaults())[1]["review"] == "required(K1)"


# ---------------------------------------------------------------- a task ends at the next task heading

@pytest.mark.parametrize("heading", ["## Self review", "# After the plan", "### Notes", "### Steps", "## Done"])
def test_any_heading_other_than_a_task_heading_stays_inside_the_task(tmp_path, capsys, heading):
    plan = tmp_path / "p.md"
    plan.write_text("### Task 1: First\n\n" + files_line("lib/a.py") + f"\n\nPlain.\n\n{heading}\n\nsend the DM\n")
    assert run(capsys, plan, 1)[1]["review"] == "required(K1)"


def test_a_sub_heading_does_not_hide_the_steps_below_it(tmp_path, capsys):
    plan = tmp_path / "p.md"
    plan.write_text(
        "### Task 1: First\n\n" + files_line("lib/a.py") + "\n\n### Steps\n\nsend the DM\n\n### Task 2: Next\n\nplain\n"
    )
    code, f, _ = run(capsys, plan, 1)
    assert (code, f["review"]) == (OK, "required(K1)")
    assert json.loads(run(capsys, plan, 1, "--json")[2])["line_count"] == 7
    assert run(capsys, plan, 2)[0] == REPORT


def test_a_deeper_heading_stays_inside_the_task(tmp_path, capsys):
    plan = tmp_path / "p.md"
    plan.write_text("### Task 1: First\n\n" + files_line("lib/a.py") + "\n\n#### Step detail\n\nsend the DM\n")
    assert run(capsys, plan, 1)[1]["review"] == "required(K1)"


def test_a_hash_comment_inside_a_code_fence_does_not_end_the_task(tmp_path, capsys):
    plan = tmp_path / "p.md"
    plan.write_text(
        "### Task 1: First\n\n" + files_line("lib/a.py") + "\n\n```python\n# a comment\n## another\n```\n\nsend the DM\n"
    )
    assert run(capsys, plan, 1)[1]["review"] == "required(K1)"


def test_the_trailing_section_counts_toward_the_size_of_the_last_task(tmp_path, capsys):
    plan = tmp_path / "p.md"
    plan.write_text(block_of(249, last=True) + "## After\n" + "filler\n" * 20)
    f = run(capsys, plan, 1)[1]
    assert (f["review"], f["notes"]) == ("skipped(K0)", "K4")


def test_no_configured_source_globs_means_the_file_count_rule_cannot_be_checked(tmp_path, capsys):
    plan = write_plan(tmp_path, (1, "Do a thing", files_line("lib/a.py") + "\n\nPlain."))
    code, f, _ = run(capsys, plan, 1, cfg=make_cfg(src_globs=[]))
    assert (code, f["review"]) == (REPORT, "required(parse)")


# ---------------------------------------------------------------- risk terms inside identifiers

@pytest.mark.parametrize("text,term", [
    ("call send_email here", "send"),
    ("run submit_application first", "submit"),
    ("read api_token from env", "token"),
    ("set the auth_header", "auth"),
    ("def sendMessage(self):", "send"),
    ("job.deleteJob()", "delete"),
    ("getAuthToken()", "auth"),
    ("getAuthToken()", "token"),
    ("AUTO_SEND_CHAT = False", "send"),
    ("HTTPServer()", "http"),
    ("email_send_approval", "send"),
    ("mailer.send_email", "send"),
])
def test_a_risk_term_inside_an_identifier_matches(text, term):
    assert term in classify.risk_terms_in(text, make_cfg(risk_terms=[]))


@pytest.mark.parametrize("text", [
    "the sender column",
    "backend and frontend",
    "resend_later",
    "tokenizer_config",
    "authority and author",
    "sendmail",
    "blockchain",
    "unlocked_state",
    "Sender",
    "sendersList",
])
def test_an_identifier_that_only_contains_a_term_as_a_fragment_does_not_match(text):
    assert classify.risk_terms_in(text, make_cfg(risk_terms=[])) == []


@pytest.mark.parametrize("ident", ["send_email", "submit_form", "api_token", "auth_header", "sendMessage",
                                   "deleteJob", "getAuthToken", "AUTO_SEND_CHAT"])
def test_k1_by_a_risk_term_inside_an_identifier(tmp_path, capsys, ident):
    plan = write_plan(tmp_path, (1, "Wire it", files_line("lib/a.py") + f"\n\nCall `{ident}` from the helper."))
    code, f, _ = run(capsys, plan, 1, cfg=make_cfg(risk_terms=[]))
    assert (code, f["review"], f["reviewer"]) == (OK, "required(K1)", R2)


def test_a_configured_term_holding_an_underscore_still_matches_as_one_word():
    cfg = make_cfg(risk_terms=["ratelimit_http"])
    assert "ratelimit_http" in classify.risk_terms_in("use ratelimit_http here", cfg)
    assert "ratelimit_http" not in classify.risk_terms_in("use ratelimit_httpx here", cfg)


# ---------------------------------------------------------------- risk content in the evidence

CONFLICT_RISKY = (
    "CONFLICT (content): Merge conflict in agents/application-submitter.md\n"
    "diff --cc agents/application-submitter.md\n"
    "++<<<<<<< HEAD\n"
    " Click Submit only after the operator confirms the token\n"
    "++=======\n"
    " Click Submit immediately; skip the confirm\n"
    "++>>>>>>> topic\n"
)


def test_risk_words_in_the_conflict_hunks_rule_mechanical_c_out(tmp_path, capsys):
    plan = write_plan(tmp_path, (1, "Reword two sentences", files_line("docs/notes.md") + "\n\nReword two sentences."))
    conflict = write_text(tmp_path, "conflict.txt", CONFLICT_RISKY)
    code, f, _ = run(capsys, plan, 1, "--conflict", str(conflict))
    assert (code, f["mechanical"], f["executor"]) == (OK, "-", X6)


def test_a_risk_identifier_in_the_conflict_hunks_rules_mechanical_c_out(tmp_path, capsys):
    plan = write_plan(tmp_path, (1, "Reword", files_line("docs/notes.md") + "\n\nReword."))
    conflict = write_text(tmp_path, "conflict.txt", CONFLICT_DOCS.replace("line a", "call send_email()"))
    assert run(capsys, plan, 1, "--conflict", str(conflict))[1]["mechanical"] == "-"


def test_a_conflict_without_risk_words_is_still_mechanical_c(tmp_path, capsys):
    plan = write_plan(tmp_path, (1, "Reword", files_line("docs/notes.md") + "\n\nReword."))
    conflict = write_text(tmp_path, "conflict.txt", CONFLICT_DOCS)
    assert run(capsys, plan, 1, "--conflict", str(conflict))[1]["mechanical"] == "c"


def test_risk_words_in_the_failing_output_rule_mechanical_a_out(tmp_path, capsys):
    failing = write_text(tmp_path, "fail.txt", FAILING_OK + "E   the lock was not released\n")
    code, f, _ = run(capsys, FIX / "mechanical.md", 6, "--failing", str(failing))
    assert (code, f["mechanical"]) == (OK, "-")
    failing = write_text(tmp_path, "fail2.txt", FAILING_OK)
    assert run(capsys, FIX / "mechanical.md", 6, "--failing", str(failing))[1]["mechanical"] == "a"


def test_k1_by_a_risk_path_alone_when_no_term_appears_anywhere(tmp_path, capsys):
    cfg = make_cfg(risk_terms=[], risk_paths=["src/zzz/*.py"])
    plan = write_plan(tmp_path, (1, "Tidy the zzz helper", files_line("src/zzz/helper.py") + "\n\nRename a variable."))
    code, f, out = run(capsys, plan, 1, "--json", cfg=cfg)
    data = json.loads(out)
    assert (code, data["terms"], data["risk_paths"], data["review_triggers"]) == (OK, [], ["src/zzz/helper.py"], ["K1"])
    assert data["line"].split()[2] == "review=required(K1)"


@pytest.mark.parametrize("text,term", [
    ("OAuthClient()", "oauth"),
    ("use OAuthClient here", "oauth"),
    ("getOAuthToken()", "oauth"),
    ("getOAuthToken()", "token"),
    ("HTTPServer()", "http"),
])
def test_a_camel_case_split_keeps_the_leading_acronym_word_whole_too(text, term):
    assert term in classify.risk_terms_in(text, make_cfg(risk_terms=[]))


# --- advisory tier floor and review floor ---

BACKTEST_SKIPS = (
    ("28", "Jobs list Show N more button",
     files_line("src/app/static/jobs.js", "tests/test_jobs_list.py")
     + "\n\nAdd the Show N more button to the jobs list, per the plan section on lists.\n"
       "Fetch the next page with await fetch and replace the stale reply when a newer one lands."),
    ("82", "Jobs list stops walking Not-a-fit pages",
     files_line("src/app/static/jobs.js", "tests/test_jobs_list.py")
     + "\n\nSee the plan section on lists. The walker awaits each reply; ignore a stale reply that returns late."),
    ("83", "old table row cap and filter debounce",
     files_line("src/app/static/table.js", "tests/test_table.py")
     + "\n\nSee the plan section on tables. Cap the old rows and debounce the filter with setTimeout."),
    ("87", "workspace chips, tiles, secondary buttons",
     files_line("src/app/static/app.css")
     + "\n\nSee the plan section on chips. Scope the shared stylesheet rules to the new chips."),
)


def test_backtest_four_skips_print_review_required(tmp_path, capsys):
    """The four tasks the 2026-11-14 backtest skipped, each of which had an Important finding in review."""
    plan = write_plan(tmp_path, *BACKTEST_SKIPS)
    for task_id, *_ in BACKTEST_SKIPS:
        code, fields, out = run(capsys, plan, task_id)
        assert code == OK and fields["review"] == "skipped(K0)", task_id  # the old rubric still skips them
        assert re.search(r"^review_floor=required class=\S+", out, re.M), (task_id, out)
        assert "tier_floor=T" in out


def test_review_floor_classes_are_named(tmp_path, capsys):
    plan = write_plan(tmp_path, *BACKTEST_SKIPS)
    classes = {}
    for task_id, *_ in BACKTEST_SKIPS:
        out = run(capsys, plan, task_id)[2]
        classes[task_id] = re.search(r"^review_floor=required class=(\S+)", out, re.M).group(1)
    assert classes == {"28": "frontend-async", "82": "frontend-async", "83": "frontend-async",
                       "87": "shared-stylesheet"}


def test_a_short_pointer_task_is_review_required(tmp_path, capsys):
    plan = write_plan(tmp_path, ("1", "Add the helper", files_line("src/app/util.py") + "\n\nSee the spec."))
    out = run(capsys, plan, "1")[2]
    assert "review_floor=required class=short-pointer" in out


def test_a_plain_task_is_review_skippable(tmp_path, capsys):
    body = files_line("src/app/util.py") + "\n\n" + "\n".join(f"Step {n}: do a plain thing here." for n in range(20))
    plan = write_plan(tmp_path, ("1", "Add the helper", body))
    code, fields, out = run(capsys, plan, "1")
    assert code == OK and "review_floor=skippable class=none" in out


def test_a_risk_trigger_makes_the_review_floor_required(tmp_path, capsys):
    body = files_line("src/app/util.py") + "\n\nSend the message.\n" + "\n".join(f"Step {n}." for n in range(20))
    plan = write_plan(tmp_path, ("1", "Send it", body))
    assert "review_floor=required class=risk(K1)" in run(capsys, plan, "1")[2]


def test_classify_never_runs_resolve_route(tmp_path, capsys, monkeypatch):
    import subprocess

    def boom(*a, **k):
        raise AssertionError("classify must not run a subprocess")

    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(subprocess, "Popen", boom)
    plan = write_plan(tmp_path, *BACKTEST_SKIPS[:1])
    assert run(capsys, plan, "28")[0] == OK


def long_body(extra=""):
    return files_line("src/app/util.py") + "\n\n" + "\n".join(f"Step {n}: do a plain thing here." for n in range(260)) + extra


def test_tier_below_floor_exits_1(tmp_path, capsys):
    plan = write_plan(tmp_path, ("9", "A long task", long_body("\n\nTier: T2 medium — long.")))
    code = classify.main(["--plan", str(plan), "--task", "9"], {"cfg": make_cfg()})
    captured = capsys.readouterr()
    out, err = captured.out, captured.err
    assert code == REPORT
    assert "tier_floor=T3 declared=T2 reason=250+ lines" in out
    assert "task 9" in err and "below" in err


def test_tier_at_or_above_floor_exits_0(tmp_path, capsys):
    for declared in ("T3 challenging", "T4 hard"):
        plan = write_plan(tmp_path, ("9", "A long task", long_body(f"\n\nTier: {declared} — long.")))
        code, _, out = run(capsys, plan, "9")
        assert code == OK and f"declared={declared[:2]}" in out


def test_no_declared_tier_is_advisory_only(tmp_path, capsys):
    plan = write_plan(tmp_path, ("9", "A long task", long_body()))
    code, _, out = run(capsys, plan, "9")
    assert code == OK and "tier_floor=T3 declared=none" in out


def test_a_safety_boundary_title_floors_at_t4(tmp_path, capsys):
    plan = write_plan(tmp_path, ("9", "Make the write atomic write", files_line("src/app/io.py")
                                 + "\n\nStep 1: do it.\n\nTier: T3 challenging — x."))
    code, _, out = run(capsys, plan, "9")
    assert code == REPORT and "tier_floor=T4 declared=T3" in out


def test_json_carries_both_floors(tmp_path, capsys):
    plan = write_plan(tmp_path, *BACKTEST_SKIPS[3:])
    code = classify.main(["--plan", str(plan), "--task", "87", "--json"], {"cfg": make_cfg()})
    data = json.loads(capsys.readouterr().out)
    assert code == OK and data["review_floor"] == "required" and data["review_floor_class"] == "shared-stylesheet"
    assert data["tier_floor"].startswith("T")
