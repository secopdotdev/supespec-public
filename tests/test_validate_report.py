"""Report Validator And Shared Helper (BU-03) checks for the Supespec Agent Bundle (spec 011).

`validate-report` is a gate: a pass on a bad report is the worst failure, so
most of this file is wrong reports that must fail and name the check that
caught them. For each of the six report kinds (implement, review, research,
diagnose, plan, orchestrate) the tests hold a right report, wrong reports and
an empty report. The task handoff form has the same three. Reports are built
here from the grammar in `reference/handoff-contract.md`; the shipped templates
are also fed to the validator and must fail, since they hold placeholders.

The shared helper `supespec_common.py` is loaded by explicit path, the way a
`python3 -I` script loads it. Nothing here skips.
"""

from __future__ import annotations

import importlib.util
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugins" / "supespec"
VALIDATOR = PLUGIN / "scripts" / "validate-report"
COMMON = PLUGIN / "scripts" / "supespec_common.py"
RESOLVER = PLUGIN / "routing" / "resolve-route"
TEMPLATES = PLUGIN / "templates"

KINDS = ["implement", "review", "research", "diagnose", "plan", "orchestrate"]

GIT_CMDS = "$ git status --short\n{status}\n$ git log --oneline -3\n{log}"
LOG = "abc1234 add the validator"


def fence(body: str) -> str:
    return "```\n" + body + "\n```"


def git_block(status: str = "(no output)", log: str = LOG) -> str:
    return fence(GIT_CMDS.format(status=status, log=log))


def cmd_block(cmd: str, out: str = "(no output)") -> str:
    return fence(f"$ {cmd}\n{out}")


# --- right reports, one builder per kind (and a few variants) ----------------


def implement_ok(path: str) -> str:
    return f"""Status: DONE
Kind: implement
Handoff: BU-03 build the validator
Source: specs/011-supespec-agent-bundle/spec.md BU-03
Commit: abc1234

## Summary
Built validate-report and the shared helper.

## Files touched
- `plugins/supespec/scripts/validate-report`

## Concerns
None.

## Evidence
{git_block()}
{cmd_block("python3 -m pytest tests/test_validate_report.py -q", "40 passed")}
{git_block()}

Report: {path}
"""


def review_ok(path: str) -> str:
    return f"""Status: DONE
Kind: review
Verdict: approve with fixes
Counts: blocking=1 minor=1 attacks=1
Reviewed: abc1234 against specs/011-supespec-agent-bundle/spec.md BU-03

## Findings
| # | Severity | Finding | File:line | Reproduce | Fix |
|---|---|---|---|---|---|
| F1 | blocking | an empty file passes | `plugins/supespec/scripts/validate-report:10` | `$ python3 -I plugins/supespec/scripts/validate-report /dev/null` | reject empty input |
| F2 | minor | a loose name | `plugins/supespec/scripts/validate-report:20` | n/a | rename it |

## Attacks
| # | Attack | Result |
|---|---|---|
| A1 | fed an empty file | produced F1 |

## Evidence
{git_block()}
{cmd_block("python3 -I plugins/supespec/scripts/validate-report /dev/null", "exit 0")}
{git_block()}

Report: {path}
"""


def review_clean(path: str) -> str:
    return f"""Status: DONE
Kind: review
Verdict: approve
Counts: blocking=0 minor=0 attacks=0
Reviewed: abc1234..def5678 against specs/011-supespec-agent-bundle/spec.md BU-03

## Findings
| # | Severity | Finding | File:line | Reproduce | Fix |
|---|---|---|---|---|---|
None.

## Attacks
Attacks: none enumerated

## Evidence
{git_block()}
{git_block()}

Report: {path}
"""


def research_ok(path: str) -> str:
    return f"""Status: DONE
Kind: research
Date: 2026-11-15

## Claims
| Claim | Source | Kind | Status |
|---|---|---|---|
| pytest 9 is installed | `python3 -m pytest --version` | local | verified |
| a flag exists | https://example.invalid/docs | web-search | unverified |

## Evidence
{cmd_block("python3 -m pytest --version", "pytest 9.1.1")}

Report: {path}
"""


def diagnose_ok(path: str) -> str:
    return f"""Status: DONE
Kind: diagnose
Symptom: the resolver exits 2 on a schema-1 override
Cause: proven
Root cause: the override carries schema 1 and the resolver rejects it by design
Reproduce: `$ bash plugins/supespec/routing/resolve-route map`
Fix: rewrite the override as schema 2 in `.supespec/routing-map.json`

## Evidence
{git_block()}
{cmd_block("bash plugins/supespec/routing/resolve-route map", "resolve-route: schema 1 override")}
{git_block()}

Report: {path}
"""


def plan_ok(path: str) -> str:
    return f"""Status: DONE
Kind: plan
Plan: specs/011-supespec-agent-bundle/plan-x.md
Size: 2 tasks; none

## Tasks
| Task | Tier | Files |
|---|---|---|
| 1 | T1 trivial | `plugins/supespec/scripts/a.py` |
| 2 | T2 standard | `plugins/supespec/scripts/b.py`, `tests/test_b.py` |

## Evidence
{cmd_block("grep -rn validate plugins/supespec", "(no output)")}

Report: {path}
"""


def orchestrate_ok(path: str) -> str:
    return f"""Status: DONE
Kind: orchestrate
Objective: build BU-03 and review it

## Children
| Child | Route | Report | Exit |
|---|---|---|---|
| BU-03 executor | supespec:executor-sonnet model=sonnet effort=medium | `specs/x/reviews/bu03-executor-done.md` | 0 |
| BU-03 review | supespec:reviewer-sonnet model=sonnet effort=high | `specs/x/reviews/bu03-review.md` | 1 |

## Rulings I made
Ruling: re-dispatch the review — the first run timed out — one extra review

## Evidence
{git_block()}
{cmd_block("python3 -I plugins/supespec/scripts/doctor audit-dispatch t", "ok")}
{git_block(status=" M tasks.md")}

Report: {path}
"""


def handoff_ok(path: str) -> str:
    return f"""Handoff: BU-03 build the validator
Objective: validate-report rejects every malformed report
Source: specs/011-supespec-agent-bundle/spec.md BU-03
Worktree path: /home/user/work/tree
Report path: {path}

## Task
Tier: T2 standard — one script and its tests
Check command: `$ python3 -m pytest tests/test_validate_report.py -q`

**Files:**
- Create: `plugins/supespec/scripts/validate-report`

**Interfaces:**
- Consumes: None.
- Produces: validate-report CLI

**Steps:**
- [ ] **Step 1: Write the failing test and run it to see it fail**
- [ ] **Step 2: Implement it**
"""


BUILDERS = {
    "implement": implement_ok,
    "review": review_ok,
    "research": research_ok,
    "diagnose": diagnose_ok,
    "plan": plan_ok,
    "orchestrate": orchestrate_ok,
}
ALL_BUILDERS = dict(BUILDERS, handoff=handoff_ok, review_clean=review_clean)


# --- harness ----------------------------------------------------------------


def run(*args, cwd=None, env=None):
    return subprocess.run(
        [sys.executable, "-I", str(VALIDATOR), *map(str, args)],
        capture_output=True,
        text=True,
        cwd=cwd,
        env=env,
        timeout=60,
    )


def place(tmp: Path, text: str, name: str = "fixture-one.md") -> Path:
    """Write `text` to <tmp>/specs/x/reviews/<name> and return the path."""
    p = tmp / "specs" / "x" / "reviews" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text.replace("REPORTPATH", f"specs/x/reviews/{name}"))
    return p


def build(kind: str, name: str = "fixture-one.md") -> str:
    return ALL_BUILDERS[kind](f"specs/x/reviews/{name}")


def mutate(text: str, old: str, new: str, count: int = 1) -> str:
    assert old in text, f"mutation target not found: {old!r}"
    return text.replace(old, new, count)


def check(tmp_path: Path, text: str, *flags, name: str = "fixture-one.md"):
    p = place(tmp_path, text.replace("fixture-one.md", name), name)
    return run(p, *flags)


def assert_fails(r, check_name: str):
    assert r.returncode == 1, (r.returncode, r.stdout, r.stderr)
    assert check_name in r.stderr, r.stderr


def assert_passes(r):
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)


# --- right reports pass ------------------------------------------------------


@pytest.mark.parametrize("kind", sorted(ALL_BUILDERS))
def test_right_report_passes(tmp_path, kind):
    assert_passes(check(tmp_path, build(kind)))


@pytest.mark.parametrize("kind", KINDS + ["handoff"])
def test_right_report_passes_with_matching_kind_flag(tmp_path, kind):
    assert_passes(check(tmp_path, build(kind), "--kind", kind))


@pytest.mark.parametrize("kind", KINDS + ["handoff"])
def test_kind_flag_mismatch_fails(tmp_path, kind):
    other = "plan" if kind != "plan" else "research"
    assert_fails(check(tmp_path, build(kind), "--kind", other), "kind-line")


# --- empty reports fail, exit 1 not 2 ---------------------------------------


@pytest.mark.parametrize("kind", KINDS + ["handoff"])
def test_empty_file_fails_for_each_kind(tmp_path, kind):
    r = check(tmp_path, "", "--kind", kind)
    assert_fails(r, "status-line-first" if kind != "handoff" else "handoff-fields")


def test_empty_file_without_kind_fails(tmp_path):
    assert_fails(check(tmp_path, ""), "status-line-first")


def test_dev_null_fails_with_exit_1():
    r = run("/dev/null")
    assert r.returncode == 1, (r.stdout, r.stderr)
    assert "status-line-first" in r.stderr


@pytest.mark.parametrize("junk", ["\n", "   \n\n", "\n\n\n"])
def test_blank_file_fails(tmp_path, junk):
    assert_fails(check(tmp_path, junk), "status-line-first")


HEADER_ONLY = {
    "implement": "Status: DONE\nKind: implement\n",
    "review": "Status: DONE\nKind: review\n",
    "research": "Status: DONE\nKind: research\n",
    "diagnose": "Status: DONE\nKind: diagnose\n",
    "plan": "Status: DONE\nKind: plan\n",
    "orchestrate": "Status: DONE\nKind: orchestrate\n",
}


@pytest.mark.parametrize("kind", KINDS)
def test_header_only_report_fails_for_each_kind(tmp_path, kind):
    r = check(tmp_path, HEADER_ONLY[kind])
    assert_fails(r, "required-headings")
    assert "report-path-last-line" in r.stderr


def test_handoff_header_only_fails(tmp_path):
    assert_fails(check(tmp_path, "Handoff: x\n"), "handoff-fields")


# --- optional State line: only `State: handoff` on DONE_WITH_CONCERNS -------


def handoff_report(status: str, state: str) -> str:
    text = mutate(build("review"), "Status: DONE\n", f"Status: {status}\n")
    return mutate(text, "Kind: review\n", f"Kind: review\nState: {state}\n")


def test_handoff_state_with_concerns_accepted(tmp_path):
    assert_passes(check(tmp_path, handoff_report("DONE_WITH_CONCERNS", "handoff")))


def test_handoff_state_with_done_rejected(tmp_path):
    assert_fails(check(tmp_path, handoff_report("DONE", "handoff")), "handoff-state")


def test_handoff_state_unknown_value_rejected(tmp_path):
    assert_fails(check(tmp_path, handoff_report("DONE_WITH_CONCERNS", "later")), "handoff-state")


@pytest.mark.parametrize("line", ["state: handoff", "STATE: handoff", " State: handoff", "State : handoff"])
def test_near_miss_state_key_in_header_rejected(tmp_path, line):
    text = mutate(build("review"), "Status: DONE\n", "Status: DONE_WITH_CONCERNS\n")
    text = mutate(text, "Kind: review\n", f"Kind: review\n{line}\n")
    assert_fails(check(tmp_path, text), "handoff-state")


def test_state_handoff_line_in_the_body_rejected(tmp_path):
    text = mutate(build("review"), "Status: DONE\n", "Status: DONE_WITH_CONCERNS\n")
    lines = text.split("\n")
    first_blank = lines.index("")
    lines.insert(first_blank + 1, "State: handoff")
    assert_fails(check(tmp_path, "\n".join(lines)), "handoff-state")


# --- usage and environment: exit 2 ------------------------------------------


def test_no_argument_is_usage_error():
    assert run().returncode == 2


def test_missing_file_is_environment_error(tmp_path):
    assert run(tmp_path / "nope.md").returncode == 2


def test_directory_is_environment_error(tmp_path):
    assert run(tmp_path).returncode == 2


def test_unknown_flag_is_usage_error(tmp_path):
    p = place(tmp_path, build("plan"))
    assert run(p, "--nonsense").returncode == 2


def test_unknown_kind_value_is_usage_error(tmp_path):
    p = place(tmp_path, build("plan"))
    assert run(p, "--kind", "nope").returncode == 2


def test_repo_not_a_directory_is_environment_error(tmp_path):
    p = place(tmp_path, build("plan"))
    assert run(p, "--repo", tmp_path / "nope").returncode == 2


def test_repo_not_a_git_repo_is_environment_error(tmp_path):
    p = place(tmp_path, build("review"))
    plain = tmp_path / "plain"
    plain.mkdir()
    # a pytest --basetemp under a repo would put `plain` inside that repo: stop git's search at tmp_path
    env = {**os.environ, "GIT_CEILING_DIRECTORIES": str(tmp_path)}
    assert run(p, "--repo", plain, env=env).returncode == 2


def test_binary_junk_fails_not_crashes(tmp_path):
    p = tmp_path / "fixture-bin.md"
    p.write_bytes(b"\xff\xfe\x00\x01Status: DONE\n")
    r = run(p)
    assert r.returncode == 1, (r.stdout, r.stderr)


def test_pass_message_goes_to_stdout(tmp_path):
    r = check(tmp_path, build("plan"))
    assert r.returncode == 0 and "plan" in r.stdout


# --- status-line-first, kind-line -------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
def test_blank_line_before_status_fails(tmp_path, kind):
    assert_fails(check(tmp_path, "\n" + build(kind)), "status-line-first")


@pytest.mark.parametrize("kind", KINDS)
def test_kind_line_first_fails(tmp_path, kind):
    t = build(kind)
    lines = t.split("\n")
    lines[0], lines[1] = lines[1], lines[0]
    assert_fails(check(tmp_path, "\n".join(lines)), "status-line-first")


@pytest.mark.parametrize(
    "bad",
    [
        "Status: DONE|DONE_WITH_CONCERNS|BLOCKED|NEEDS_CONTEXT",
        "Status: done",
        "Status: Done",
        "Status: FINISHED",
        "Status: DONE and dusted",
        "Status: DONE ",  # trailing text after the code is fine only if whitespace
        "Status:",
        "Status:DONE",
        "status: DONE",
        "**Status:** DONE",
        "Status: DONE_WITH_CONCERNS extra",
        "Status: BLOCKED NEEDS_CONTEXT",
    ],
)
def test_status_value_must_be_exact_code(tmp_path, bad):
    t = mutate(build("plan"), "Status: DONE", bad)
    r = check(tmp_path, t)
    if bad == "Status: DONE ":
        assert_passes(r)
    else:
        assert_fails(r, "status-line-first")


@pytest.mark.parametrize("code", ["DONE", "DONE_WITH_CONCERNS", "BLOCKED", "NEEDS_CONTEXT"])
def test_each_status_code_is_accepted_on_a_plan(tmp_path, code):
    assert_passes(check(tmp_path, mutate(build("plan"), "Status: DONE", f"Status: {code}")))


@pytest.mark.parametrize("kind", KINDS)
def test_wrong_kind_value_fails(tmp_path, kind):
    t = mutate(build(kind), f"Kind: {kind}", "Kind: banana")
    assert_fails(check(tmp_path, t), "kind-line")


@pytest.mark.parametrize("kind", KINDS)
def test_kind_with_option_list_fails(tmp_path, kind):
    t = mutate(build(kind), f"Kind: {kind}", "Kind: implement|review")
    assert_fails(check(tmp_path, t), "kind-line")


@pytest.mark.parametrize("kind", KINDS)
def test_missing_kind_line_fails(tmp_path, kind):
    t = mutate(build(kind), f"Kind: {kind}\n", "")
    assert_fails(check(tmp_path, t), "kind-line")


def test_kind_naming_another_template_fails_its_headings(tmp_path):
    # A plan report relabelled as a review has no review fields.
    t = mutate(build("plan"), "Kind: plan", "Kind: review")
    assert_fails(check(tmp_path, t), "required-headings")


def test_duplicate_header_field_fails(tmp_path):
    t = mutate(build("plan"), "Kind: plan\n", "Kind: plan\nKind: plan\n")
    assert_fails(check(tmp_path, t), "required-headings")


def test_second_status_in_header_fails(tmp_path):
    t = mutate(build("plan"), "Kind: plan\n", "Kind: plan\nStatus: BLOCKED\n")
    assert_fails(check(tmp_path, t), "required-headings")


# --- report-path-last-line ---------------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
def test_missing_report_line_fails(tmp_path, kind):
    t = build(kind)
    t = t[: t.rindex("Report:")]
    assert_fails(check(tmp_path, t), "report-path-last-line")


@pytest.mark.parametrize("kind", KINDS)
def test_text_after_report_line_fails(tmp_path, kind):
    assert_fails(check(tmp_path, build(kind) + "trailing note\n"), "report-path-last-line")


@pytest.mark.parametrize("kind", KINDS)
def test_report_line_pointing_elsewhere_fails(tmp_path, kind):
    t = mutate(build(kind), "Report: specs/x/reviews/fixture-one.md", "Report: specs/x/reviews/other-file.md")
    assert_fails(check(tmp_path, t), "report-path-last-line")


@pytest.mark.parametrize(
    "bad",
    [
        "Report: <repo-relative path>",
        "Report: /abs/specs/x/reviews/fixture-one.md",
        "Report: ../specs/x/reviews/fixture-one.md",
        "Report:",
        "Report: two words.md",
    ],
)
def test_bad_report_line_forms_fail(tmp_path, bad):
    t = mutate(build("plan"), "Report: specs/x/reviews/fixture-one.md", bad)
    assert_fails(check(tmp_path, t), "report-path-last-line")


@pytest.mark.parametrize("base", ["report-x.md", "Summary-x.md", "FINDINGS.md", "analysis.md", "ReportBU3.md"])
def test_report_basename_guard(tmp_path, base):
    t = build("plan", base)
    assert_fails(check(tmp_path, t, name=base), "report-path-last-line")


def test_trailing_blank_lines_after_report_line_are_fine(tmp_path):
    assert_passes(check(tmp_path, build("plan") + "\n\n"))


def test_crlf_line_endings_are_accepted(tmp_path):
    t = build("plan").replace("\n", "\r\n")
    p = tmp_path / "specs" / "x" / "reviews" / "fixture-one.md"
    p.parent.mkdir(parents=True)
    p.write_bytes(t.encode())
    assert_passes(run(p))


# --- required-headings, per kind --------------------------------------------

REQUIRED = {
    "implement": ["## Summary", "## Files touched", "## Evidence"],
    "review": ["## Findings", "## Attacks", "## Evidence"],
    "research": ["## Claims", "## Evidence"],
    "diagnose": ["## Evidence"],
    "plan": ["## Tasks", "## Evidence"],
    "orchestrate": ["## Children", "## Rulings I made", "## Evidence"],
}
HEADER_FIELDS = {
    "implement": ["Handoff", "Source", "Commit"],
    "review": ["Verdict", "Counts", "Reviewed"],
    "research": ["Date"],
    "diagnose": ["Symptom", "Cause", "Root cause", "Reproduce", "Fix"],
    "plan": ["Plan", "Size"],
    "orchestrate": ["Objective"],
}


@pytest.mark.parametrize("kind,heading", [(k, h) for k in KINDS for h in REQUIRED[k]])
def test_missing_heading_fails(tmp_path, kind, heading):
    t = mutate(build(kind), heading + "\n", "")
    assert_fails(check(tmp_path, t), "required-headings")


@pytest.mark.parametrize("kind,heading", [(k, h) for k in KINDS for h in REQUIRED[k]])
def test_heading_renamed_fails(tmp_path, kind, heading):
    t = mutate(build(kind), heading + "\n", heading + " and more\n")
    assert_fails(check(tmp_path, t), "required-headings")


@pytest.mark.parametrize("kind,field", [(k, f) for k in KINDS for f in HEADER_FIELDS[k]])
def test_missing_header_field_fails(tmp_path, kind, field):
    t = build(kind)
    lines = [ln for ln in t.split("\n") if not ln.startswith(f"{field}: ")]
    assert len(lines) < len(t.split("\n"))
    assert_fails(check(tmp_path, "\n".join(lines)), "required-headings")


@pytest.mark.parametrize("kind,field", [(k, f) for k in KINDS for f in HEADER_FIELDS[k]])
def test_empty_header_field_fails(tmp_path, kind, field):
    t = build(kind)
    out = []
    for ln in t.split("\n"):
        out.append(f"{field}:" if ln.startswith(f"{field}: ") else ln)
    assert_fails(check(tmp_path, "\n".join(out)), "required-headings")


@pytest.mark.parametrize("kind,field", [(k, f) for k in KINDS for f in HEADER_FIELDS[k]])
def test_placeholder_header_field_fails(tmp_path, kind, field):
    t = build(kind)
    out = []
    for ln in t.split("\n"):
        out.append(f"{field}: <the value goes here>" if ln.startswith(f"{field}: ") else ln)
    assert_fails(check(tmp_path, "\n".join(out)), "required-headings")


def test_heading_inside_a_fence_does_not_count(tmp_path):
    t = mutate(build("plan"), "## Tasks\n", "```\n## Tasks\n```\n")
    assert_fails(check(tmp_path, t), "required-headings")


def test_duplicate_heading_fails(tmp_path):
    t = mutate(build("plan"), "## Tasks\n", "## Tasks\n## Tasks\n")
    assert_fails(check(tmp_path, t), "required-headings")


def test_leftover_template_instruction_line_fails(tmp_path):
    t = mutate(build("review"), "## Findings\n", "## Findings\n<Zero findings is a valid result: write None. under it.>\n")
    assert_fails(check(tmp_path, t), "required-headings")


# --- evidence-blocks-have-output --------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
def test_command_without_output_fails(tmp_path, kind):
    t = build(kind)
    last_cmd = [ln for ln in t.split("\n") if ln.startswith("$ ") and "git" not in ln][-1]
    out_line = t.split("\n")[t.split("\n").index(last_cmd) + 1]
    t = mutate(t, last_cmd + "\n" + out_line + "\n", last_cmd + "\n")
    assert_fails(check(tmp_path, t), "evidence-blocks-have-output")


@pytest.mark.parametrize("kind", KINDS)
def test_evidence_without_any_block_fails(tmp_path, kind):
    t = build(kind)
    head, _, tail = t.partition("## Evidence\n")
    tail = tail[tail.rindex("Report:"):]
    assert_fails(check(tmp_path, head + "## Evidence\n\n" + tail), "evidence-blocks-have-output")


def test_empty_fence_fails(tmp_path):
    t = mutate(build("plan"), "```\n$ grep", "```\n```\n```\n$ grep")
    assert_fails(check(tmp_path, t), "evidence-blocks-have-output")


def test_block_not_starting_with_a_command_fails(tmp_path):
    t = mutate(build("plan"), "```\n$ grep", "```\njust prose\n$ grep")
    assert_fails(check(tmp_path, t), "evidence-blocks-have-output")


def test_template_placeholder_output_fails(tmp_path):
    t = mutate(build("plan"), "(no output)\n```", "<verbatim output, or (no output)>\n```")
    assert_fails(check(tmp_path, t), "evidence-blocks-have-output")


def test_template_placeholder_command_fails(tmp_path):
    t = mutate(build("plan"), "$ grep -rn validate plugins/supespec", "$ <each repo search or check run>")
    assert_fails(check(tmp_path, t), "evidence-blocks-have-output")


def test_unclosed_fence_fails(tmp_path):
    t = mutate(build("plan"), "(no output)\n```\n", "(no output)\n")
    assert_fails(check(tmp_path, t), "evidence-blocks-have-output")


def test_no_output_marker_with_extra_lines_fails(tmp_path):
    t = mutate(build("plan"), "$ grep -rn validate plugins/supespec\n(no output)", "$ grep -rn validate plugins/supespec\n(no output)\nsurprise")
    assert_fails(check(tmp_path, t), "evidence-blocks-have-output")


def test_two_commands_one_block_each_needs_output(tmp_path):
    t = mutate(build("plan"), "$ grep -rn validate plugins/supespec\n(no output)", "$ true\n$ grep -rn validate plugins/supespec\n(no output)")
    assert_fails(check(tmp_path, t), "evidence-blocks-have-output")


def test_multi_line_output_passes(tmp_path):
    t = mutate(build("plan"), "$ grep -rn validate plugins/supespec\n(no output)", "$ grep -rn validate plugins/supespec\na:1:x\nb:2:y\n\nc:3:z")
    assert_passes(check(tmp_path, t))


# --- implement ----------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    ["Commit: <sha>", "Commit: sha", "Commit: abc", "Commit: abc1234 and def", "Commit: none, but see below", "Commit: None", "Commit: none|abc1234"],
)
def test_implement_bad_commit_fails(tmp_path, bad):
    assert_fails(check(tmp_path, mutate(build("implement"), "Commit: abc1234", bad)), "required-headings")


@pytest.mark.parametrize("good", ["Commit: abc1234", "Commit: 0123456789abcdef0123456789abcdef01234567", "Commit: abc1234..def5678", "Commit: none"])
def test_implement_good_commit_forms_pass(tmp_path, good):
    assert_passes(check(tmp_path, mutate(build("implement"), "Commit: abc1234", good)))


def test_implement_summary_over_five_lines_fails(tmp_path):
    t = mutate(build("implement"), "Built validate-report and the shared helper.\n", "1\n2\n3\n4\n5\n6\n")
    assert_fails(check(tmp_path, t), "required-headings")


def test_implement_empty_summary_fails(tmp_path):
    t = mutate(build("implement"), "Built validate-report and the shared helper.\n", "")
    assert_fails(check(tmp_path, t), "required-headings")


def test_implement_placeholder_file_bullet_fails(tmp_path):
    t = mutate(build("implement"), "- `plugins/supespec/scripts/validate-report`", "- `<repo-relative path>`")
    assert_fails(check(tmp_path, t), "required-headings")


def test_implement_files_touched_none_is_allowed_when_blocked(tmp_path):
    t = build("implement")
    t = mutate(t, "Status: DONE", "Status: BLOCKED")
    t = mutate(t, "- `plugins/supespec/scripts/validate-report`", "None.")
    t = mutate(t, "None.\n\n## Evidence", "one line: the check could not run\n\n## Evidence")
    assert_passes(check(tmp_path, t))


@pytest.mark.parametrize("status", ["DONE_WITH_CONCERNS", "BLOCKED", "NEEDS_CONTEXT"])
def test_implement_non_done_with_none_concerns_fails(tmp_path, status):
    assert_fails(check(tmp_path, mutate(build("implement"), "Status: DONE", f"Status: {status}")), "required-headings")


def test_implement_done_may_drop_the_concerns_section(tmp_path):
    t = mutate(build("implement"), "## Concerns\nNone.\n\n", "")
    assert_passes(check(tmp_path, t))


def test_implement_concerns_placeholder_fails(tmp_path):
    t = mutate(build("implement"), "None.\n\n## Evidence", "<None., or one line per concern>\n\n## Evidence")
    assert_fails(check(tmp_path, t), "required-headings")


def test_implement_missing_git_bookend_fails(tmp_path):
    t = build("implement")
    # drop the closing git block
    last = t.rindex("```\n$ git status --short")
    end = t.index("\n\nReport:")
    assert_fails(check(tmp_path, t[:last].rstrip("\n") + t[end:]), "git-state-equal")


def test_implement_bookend_must_run_exact_git_commands(tmp_path):
    t = mutate(build("implement"), "$ git status --short\n(no output)\n$ git log --oneline -3", "$ git status\n(no output)\n$ git log --oneline -3")
    assert_fails(check(tmp_path, t), "git-state-equal")


def _with_git_c(path, worktree=None):
    t = build("implement")
    t = t.replace("$ git status --short", f"$ git -C {path} status --short").replace("$ git log --oneline -3", f"$ git -C {path} log --oneline -3")
    if worktree:
        t = t.replace("Commit: ", f"Worktree path: {worktree}\nCommit: ", 1)
    return t


def test_git_c_with_named_worktree_passes(tmp_path):
    assert_passes(check(tmp_path, _with_git_c("/w/tree", "/w/tree")))


def test_git_c_dot_passes_when_no_worktree_named(tmp_path):
    assert_passes(check(tmp_path, _with_git_c(".")))


def test_git_c_with_other_path_fails(tmp_path):
    assert_fails(check(tmp_path, _with_git_c("/other/tree", "/w/tree")), "git-state-equal")
    assert_fails(check(tmp_path, _with_git_c("/other/tree")), "git-state-equal")


def test_git_plain_form_still_passes(tmp_path):
    assert_passes(check(tmp_path, build("implement")))


def test_git_c_with_wrong_command_fails(tmp_path):
    t = _with_git_c("/w/tree", "/w/tree").replace("git -C /w/tree log --oneline -3", "git -C /w/tree log --oneline -5")
    assert_fails(check(tmp_path, t), "git-state-equal")


def test_implement_single_block_cannot_be_both_bookends(tmp_path):
    t = f"""Status: DONE
Kind: implement
Handoff: x
Source: y
Commit: abc1234

## Summary
Built.

## Files touched
- `a.py`

## Evidence
{git_block()}

Report: specs/x/reviews/fixture-one.md
"""
    assert_fails(check(tmp_path, t), "git-state-equal")


def test_implement_with_commit_sha_status_drift_fails(tmp_path):
    t = build("implement")
    i = t.rindex("(no output)")
    t = t[:i] + " M plugins/supespec/scripts/validate-report" + t[i + len("(no output)") :]
    assert_fails(check(tmp_path, t), "git-state-equal")


def test_implement_with_commit_none_status_drift_is_legitimate(tmp_path):
    t = build("implement")
    i = t.rindex("(no output)")
    t = t[:i] + " M plugins/supespec/scripts/validate-report" + t[i + len("(no output)") :]
    t = mutate(t, "Commit: abc1234", "Commit: none")
    assert_passes(check(tmp_path, t))


def test_implement_commit_range_status_drift_fails(tmp_path):
    t = build("implement")
    i = t.rindex("(no output)")
    t = t[:i] + "?? stray.txt" + t[i + len("(no output)") :]
    t = mutate(t, "Commit: abc1234", "Commit: abc1234..def5678")
    assert_fails(check(tmp_path, t), "git-state-equal")


def test_implement_log_may_differ_between_bookends(tmp_path):
    t = build("implement")
    i = t.rindex(LOG)
    t = t[:i] + "def5678 a later commit\n" + LOG + t[i + len(LOG) :]
    assert_passes(check(tmp_path, t))


def test_status_equal_ignores_the_report_files_own_line(tmp_path):
    t = build("review")
    i = t.rindex("(no output)")
    t = t[:i] + "?? specs/x/reviews/fixture-one.md" + t[i + len("(no output)") :]
    assert_passes(check(tmp_path, t))


def test_status_equal_ignores_the_untracked_parent_directory_line(tmp_path):
    t = build("review")
    i = t.rindex("(no output)")
    t = t[:i] + "?? specs/x/reviews/" + t[i + len("(no output)") :]
    assert_passes(check(tmp_path, t))


def test_status_equal_does_not_ignore_other_untracked_files(tmp_path):
    t = build("review")
    i = t.rindex("(no output)")
    t = t[:i] + "?? specs/x/reviews/other.md" + t[i + len("(no output)") :]
    assert_fails(check(tmp_path, t), "git-state-equal")


def test_status_equal_ignores_a_modified_report_path(tmp_path):
    # inverted (T11, #51): a reviewer appending to its committed report leaves ` M <report>` in the last block only
    t = build("review")
    i = t.rindex("(no output)")
    t = t[:i] + " M specs/x/reviews/fixture-one.md" + t[i + len("(no output)") :]
    assert_passes(check(tmp_path, t))


def test_status_equal_ignores_an_untracked_scratch_directory(tmp_path):
    # right: the agent's own `.scratch/` probes never fail the closing status
    t = build("review")
    i = t.rindex("(no output)")
    t = t[:i] + "?? .scratch/" + t[i + len("(no output)") :]
    assert_passes(check(tmp_path, t))


def test_status_equal_does_not_ignore_other_untracked_paths(tmp_path):
    # wrong: only `.scratch/` is exempt, a stray untracked file still fails
    t = build("review")
    i = t.rindex("(no output)")
    t = t[:i] + "?? stray.txt" + t[i + len("(no output)") :]
    assert_fails(check(tmp_path, t), "git-state-equal")


def test_status_equal_does_not_ignore_a_modified_scratch_path(tmp_path):
    # wrong: a tracked change under `.scratch/` is still a change
    t = build("review")
    i = t.rindex("(no output)")
    t = t[:i] + " M .scratch/x.sh" + t[i + len("(no output)") :]
    assert_fails(check(tmp_path, t), "git-state-equal")


# --- review -------------------------------------------------------------------


def drift_last_status(t: str) -> str:
    i = t.rindex("(no output)")
    return t[:i] + " M edited.py" + t[i + len("(no output)") :]


def test_review_status_drift_fails(tmp_path):
    assert_fails(check(tmp_path, drift_last_status(build("review"))), "git-state-equal")


def test_review_clean_passes_with_none_and_none_enumerated(tmp_path):
    assert_passes(check(tmp_path, build("review_clean")))


@pytest.mark.parametrize(
    "verdict,counts,ok",
    [
        ("approve", "blocking=0 minor=1 attacks=1", True),
        ("approve", "blocking=1 minor=1 attacks=1", False),
        ("approve with fixes", "blocking=1 minor=1 attacks=1", True),
        ("approve with fixes", "blocking=0 minor=1 attacks=1", False),
        ("reject", "blocking=1 minor=1 attacks=1", True),
        ("reject", "blocking=0 minor=1 attacks=1", False),
    ],
)
def test_review_verdict_agrees_with_counts(tmp_path, verdict, counts, ok):
    t = build("review")
    t = mutate(t, "Verdict: approve with fixes", f"Verdict: {verdict}")
    t = mutate(t, "Counts: blocking=1 minor=1 attacks=1", f"Counts: {counts}")
    if counts.startswith("blocking=0"):
        # keep the table honest with the count: F1 becomes minor
        t = mutate(t, "| F1 | blocking |", "| F1 | minor |")
        t = mutate(t, f"Counts: {counts}", "Counts: blocking=0 minor=2 attacks=1")
    r = check(tmp_path, t)
    if ok:
        assert_passes(r)
    else:
        assert_fails(r, "review-verdict-counts")


@pytest.mark.parametrize(
    "bad",
    [
        "approve with",
        "approve with fix",
        "approve with fixes.",
        "Approve",
        "APPROVE WITH FIXES",
        "approve  with fixes",
        "approved",
        "approve|approve with fixes|reject",
        "approve with fixes|reject",
        "rejected",
        "",
        "approve, with fixes",
        "changes required",
    ],
)
def test_review_verdict_grammar_is_exact(tmp_path, bad):
    t = mutate(build("review"), "Verdict: approve with fixes", f"Verdict: {bad}".rstrip())
    assert_fails(check(tmp_path, t), "review-verdict-counts")


def test_review_plain_approve_must_not_match_approve_with_fixes(tmp_path):
    # blocking=1 with a bare `approve` is the confusion the exact grammar prevents.
    t = mutate(build("review"), "Verdict: approve with fixes", "Verdict: approve")
    assert_fails(check(tmp_path, t), "review-verdict-counts")


@pytest.mark.parametrize(
    "bad",
    [
        "Counts: blocking=<n> minor=<n> attacks=<n>",
        "Counts: blocking=1 minor=1",
        "Counts: blocking=1 minor=1 attacks=1 extra=2",
        "Counts: minor=1 blocking=1 attacks=1",
        "Counts: blocking=one minor=1 attacks=1",
        "Counts: blocking=-1 minor=1 attacks=1",
        "Counts: blocking=1,minor=1,attacks=1",
    ],
)
def test_review_counts_grammar_fails(tmp_path, bad):
    t = mutate(build("review"), "Counts: blocking=1 minor=1 attacks=1", bad)
    assert_fails(check(tmp_path, t), "review-verdict-counts")


@pytest.mark.parametrize(
    "bad",
    [
        "Counts: blocking=2 minor=1 attacks=1",
        "Counts: blocking=1 minor=0 attacks=1",
        "Counts: blocking=1 minor=1 attacks=2",
        "Counts: blocking=1 minor=1 attacks=0",
    ],
)
def test_review_counts_must_equal_the_rows(tmp_path, bad):
    t = mutate(build("review"), "Counts: blocking=1 minor=1 attacks=1", bad)
    assert_fails(check(tmp_path, t), "review-verdict-counts")


def test_review_blocking_row_without_command_fails(tmp_path):
    t = mutate(build("review"), "| `$ python3 -I plugins/supespec/scripts/validate-report /dev/null` |", "| n/a |")
    assert_fails(check(tmp_path, t), "blocking-rows-carry-command")


@pytest.mark.parametrize("cell", ["", "see above", "`python3 -I x`", "`$ `", "`$ <command>`", "$"])
def test_review_blocking_reproduce_must_hold_a_command(tmp_path, cell):
    t = mutate(build("review"), "`$ python3 -I plugins/supespec/scripts/validate-report /dev/null`", cell)
    r = check(tmp_path, t)
    assert r.returncode == 1, (r.stdout, r.stderr)
    assert "blocking-rows-carry-command" in r.stderr or "required-headings" in r.stderr


def test_review_blocking_command_must_appear_in_evidence(tmp_path):
    t = mutate(build("review"), "$ python3 -I plugins/supespec/scripts/validate-report /dev/null\nexit 0", "$ true\nexit 0")
    assert_fails(check(tmp_path, t), "blocking-rows-carry-command")


def test_review_blocking_command_matches_whole_commands_only(tmp_path):
    # a fragment of an evidence command is not a command that was run
    t = mutate(build("review"), "`$ python3 -I plugins/supespec/scripts/validate-report /dev/null`", "`$ validate-report`")
    assert_fails(check(tmp_path, t), "blocking-rows-carry-command")


def test_review_minor_row_needs_no_command(tmp_path):
    assert_passes(check(tmp_path, build("review")))


def test_review_unknown_severity_fails(tmp_path):
    t = mutate(build("review"), "| F2 | minor |", "| F2 | major |")
    assert_fails(check(tmp_path, t), "review-verdict-counts")


def test_review_severity_option_list_fails(tmp_path):
    t = mutate(build("review"), "| F2 | minor |", "| F2 | blocking or minor |")
    assert_fails(check(tmp_path, t), "review-verdict-counts")


def test_review_row_with_wrong_cell_count_fails(tmp_path):
    t = mutate(build("review"), "| F2 | minor | a loose name |", "| F2 | minor |")
    assert_fails(check(tmp_path, t), "review-verdict-counts")


def test_review_duplicate_finding_ids_fail(tmp_path):
    t = mutate(build("review"), "| F2 | minor |", "| F1 | minor |")
    assert_fails(check(tmp_path, t), "review-verdict-counts")


def test_review_findings_header_row_required(tmp_path):
    t = mutate(build("review"), "| # | Severity | Finding | File:line | Reproduce | Fix |\n|---|---|---|---|---|---|\n", "")
    assert_fails(check(tmp_path, t), "review-verdict-counts")


def test_review_zero_rows_without_none_fails(tmp_path):
    t = mutate(build("review_clean"), "None.\n", "")
    assert_fails(check(tmp_path, t), "review-verdict-counts")


def test_review_none_with_rows_fails(tmp_path):
    t = mutate(build("review"), "\n## Attacks", "\nNone.\n\n## Attacks")
    assert_fails(check(tmp_path, t), "review-verdict-counts")


def test_review_escaped_pipe_in_a_cell_is_one_cell(tmp_path):
    t = mutate(build("review"), "| a loose name |", "| a \\| b name |")
    assert_passes(check(tmp_path, t))


def test_review_attacks_empty_table_fails(tmp_path):
    t = mutate(build("review"), "| A1 | fed an empty file | produced F1 |\n", "")
    t = mutate(t, "attacks=1", "attacks=0")
    assert_fails(check(tmp_path, t), "attack-table-nonempty")


def test_review_attacks_without_table_or_none_line_fails(tmp_path):
    t = mutate(build("review_clean"), "Attacks: none enumerated\n", "")
    assert_fails(check(tmp_path, t), "attack-table-nonempty")


def test_review_attacks_none_line_and_table_together_fail(tmp_path):
    t = mutate(build("review"), "## Attacks\n", "## Attacks\nAttacks: none enumerated\n")
    assert_fails(check(tmp_path, t), "attack-table-nonempty")


def test_review_attacks_template_instruction_left_fails(tmp_path):
    t = mutate(build("review"), "## Attacks\n", "## Attacks\n<At least one row, or replace the table with the line: Attacks: none enumerated>\n")
    assert_fails(check(tmp_path, t), "required-headings")


def test_review_attack_row_with_empty_result_fails(tmp_path):
    t = mutate(build("review"), "| produced F1 |", "|  |")
    assert_fails(check(tmp_path, t), "attack-table-nonempty")


def test_review_attack_row_placeholder_fails(tmp_path):
    t = mutate(build("review"), "| fed an empty file |", "| <what you tried in order to break it> |")
    assert_fails(check(tmp_path, t), "attack-table-nonempty")


def test_review_none_enumerated_requires_zero_attack_count(tmp_path):
    t = mutate(build("review_clean"), "attacks=0", "attacks=1")
    assert_fails(check(tmp_path, t), "review-verdict-counts")


def test_review_finding_placeholder_row_fails(tmp_path):
    t = mutate(build("review"), "| F2 | minor | a loose name |", "| F2 | minor | <what is wrong and why it matters> |")
    assert_fails(check(tmp_path, t), "review-verdict-counts")


def test_review_blocking_row_file_line_must_be_path_colon_line(tmp_path):
    t = mutate(build("review"), "`plugins/supespec/scripts/validate-report:10`", "`validate-report`")
    assert_fails(check(tmp_path, t), "review-verdict-counts")


def test_review_blocking_row_empty_fix_fails(tmp_path):
    t = mutate(build("review"), "| reject empty input |", "|  |")
    assert_fails(check(tmp_path, t), "review-verdict-counts")


# --- research ----------------------------------------------------------------


@pytest.mark.parametrize("bad", ["<the brief's date>", "yesterday", "2026-13-01", "2026-02-30", "15-11-2026", "2026-11-15T10:00", "2026-11-15 and 2026-11-16", "20261115"])
def test_research_date_must_be_a_real_iso_date(tmp_path, bad):
    assert_fails(check(tmp_path, mutate(build("research"), "Date: 2026-11-15", f"Date: {bad}")), "research-claims-table")


def test_research_empty_claims_table_fails(tmp_path):
    t = build("research")
    rows = [ln for ln in t.split("\n") if ln.startswith("| pytest") or ln.startswith("| a flag")]
    for ln in rows:
        t = t.replace(ln + "\n", "")
    assert_fails(check(tmp_path, t), "research-claims-table")


def test_research_claims_header_must_match(tmp_path):
    t = mutate(build("research"), "| Claim | Source | Kind | Status |", "| Claim | Origin | Kind | Status |")
    assert_fails(check(tmp_path, t), "research-claims-table")


@pytest.mark.parametrize("kind", ["", "guess", "ctx7 or local", "ctx7|local", "<ctx7, local, llms.txt, docs, github or web-search>"])
def test_research_claim_kind_must_be_one_of_the_set(tmp_path, kind):
    t = mutate(build("research"), "| local | verified |", f"| {kind} | verified |")
    assert_fails(check(tmp_path, t), "research-claims-table")


@pytest.mark.parametrize("kind", ["ctx7", "local", "llms.txt", "docs", "github", "web-search"])
def test_research_every_listed_claim_kind_is_accepted(tmp_path, kind):
    assert_passes(check(tmp_path, mutate(build("research"), "| local | verified |", f"| {kind} | verified |")))


@pytest.mark.parametrize("status", ["", "maybe", "verified or unverified", "verified|unverified", "Verified", "true"])
def test_research_claim_status_must_be_verified_or_unverified(tmp_path, status):
    t = mutate(build("research"), "| local | verified |", f"| local | {status} |")
    assert_fails(check(tmp_path, t), "research-claims-table")


def test_research_empty_claim_or_source_fails(tmp_path):
    t = mutate(build("research"), "| pytest 9 is installed |", "|  |")
    assert_fails(check(tmp_path, t), "research-claims-table")
    t = mutate(build("research"), "| `python3 -m pytest --version` |", "|  |")
    assert_fails(check(tmp_path, t, name="fixture-two.md"), "research-claims-table")


def test_research_placeholder_row_fails(tmp_path):
    t = mutate(build("research"), "| pytest 9 is installed |", "| <one fact> |")
    assert_fails(check(tmp_path, t), "research-claims-table")


def test_research_no_claims_allowed_only_when_not_done(tmp_path):
    t = build("research")
    for ln in [ln for ln in t.split("\n") if ln.startswith("| pytest") or ln.startswith("| a flag")]:
        t = t.replace(ln + "\n", "")
    t_none = mutate(t, "|---|---|---|---|\n", "|---|---|---|---|\nNone.\n")
    assert_fails(check(tmp_path, t_none), "research-claims-table")
    assert_passes(check(tmp_path, mutate(t_none, "Status: DONE", "Status: NEEDS_CONTEXT"), name="fixture-two.md"))


# --- diagnose ----------------------------------------------------------------


@pytest.mark.parametrize("bad", ["Cause: maybe", "Cause: proven|unproven", "Cause: Proven", "Cause: proven and unproven", "Cause: <proven or unproven>"])
def test_diagnose_cause_field_exact(tmp_path, bad):
    assert_fails(check(tmp_path, mutate(build("diagnose"), "Cause: proven", bad)), "diagnose-cause-field")


@pytest.mark.parametrize("status", ["DONE", "DONE_WITH_CONCERNS"])
def test_diagnose_unproven_cannot_be_done(tmp_path, status):
    t = mutate(build("diagnose"), "Cause: proven", "Cause: unproven")
    t = mutate(t, "Status: DONE", f"Status: {status}")
    assert_fails(check(tmp_path, t), "diagnose-cause-field")


@pytest.mark.parametrize("status", ["NEEDS_CONTEXT", "BLOCKED"])
def test_diagnose_unproven_with_a_stopped_status_passes(tmp_path, status):
    t = mutate(build("diagnose"), "Cause: proven", "Cause: unproven")
    assert_passes(check(tmp_path, mutate(t, "Status: DONE", f"Status: {status}")))


@pytest.mark.parametrize("bad", ["Reproduce: bash x", "Reproduce: `bash x`", "Reproduce: `$ `", "Reproduce: `$ <command that shows the failure>`", "Reproduce: $"])
def test_diagnose_reproduce_must_be_a_command(tmp_path, bad):
    t = mutate(build("diagnose"), "Reproduce: `$ bash plugins/supespec/routing/resolve-route map`", bad)
    assert_fails(check(tmp_path, t), "diagnose-cause-field")


def test_diagnose_reproduce_command_must_be_in_evidence(tmp_path):
    t = mutate(build("diagnose"), "Reproduce: `$ bash plugins/supespec/routing/resolve-route map`", "Reproduce: `$ bash never-run`")
    assert_fails(check(tmp_path, t), "diagnose-cause-field")


def test_diagnose_status_drift_fails(tmp_path):
    assert_fails(check(tmp_path, drift_last_status(build("diagnose"))), "git-state-equal")


def test_diagnose_missing_bookend_fails(tmp_path):
    t = build("diagnose")
    last = t.rindex("```\n$ git status --short")
    end = t.index("\n\nReport:")
    assert_fails(check(tmp_path, t[:last].rstrip("\n") + t[end:]), "git-state-equal")


def test_diagnose_root_cause_unproven_marker_text_is_free(tmp_path):
    assert_passes(check(tmp_path, mutate(build("diagnose"), "Root cause: the override carries schema 1", "Root cause: leading hypothesis: the override carries schema 1")))


# --- plan ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        "Size: 2 tasks",
        "Size: <n> tasks; <none, or one reason per task over 12>",
        "Size: two tasks; none",
        "Size: 3 tasks; none",
        "Size: 1 task; none",
        "Size: 2 tasks none",
        "Size: 2 tasks;",
        "Size: 2 tasks; ",
    ],
)
def test_plan_size_line_exact(tmp_path, bad):
    assert_fails(check(tmp_path, mutate(build("plan"), "Size: 2 tasks; none", bad)), "plan-size-line")


def _plan_with(n: int, size: str) -> str:
    rows = "\n".join(f"| {i} | T1 trivial | `a{i}.py` |" for i in range(1, n + 1))
    return f"""Status: DONE
Kind: plan
Plan: specs/x/plan.md
Size: {size}

## Tasks
| Task | Tier | Files |
|---|---|---|
{rows}

## Evidence
{cmd_block("ls", "x")}

Report: specs/x/reviews/fixture-one.md
"""


def test_plan_of_twelve_with_none_passes(tmp_path):
    assert_passes(check(tmp_path, _plan_with(12, "12 tasks; none")))


def test_plan_over_twelve_needs_a_reason(tmp_path):
    assert_fails(check(tmp_path, _plan_with(13, "13 tasks; none")), "plan-size-line")
    assert_passes(check(tmp_path, _plan_with(13, "13 tasks; task 7 touches the shared fixture"), name="fixture-two.md"))


def test_plan_over_fifteen_is_never_valid(tmp_path):
    assert_fails(check(tmp_path, _plan_with(16, "16 tasks; every one is large")), "plan-size-line")


def test_plan_empty_tasks_table_fails(tmp_path):
    t = mutate(build("plan"), "| 1 | T1 trivial | `plugins/supespec/scripts/a.py` |\n", "")
    t = mutate(t, "| 2 | T2 standard | `plugins/supespec/scripts/b.py`, `tests/test_b.py` |\n", "")
    t = mutate(t, "Size: 2 tasks; none", "Size: 0 tasks; none")
    assert_fails(check(tmp_path, t), "plan-size-line")


def test_plan_tasks_header_must_match(tmp_path):
    assert_fails(check(tmp_path, mutate(build("plan"), "| Task | Tier | Files |", "| Task | Level | Files |")), "plan-size-line")


@pytest.mark.parametrize("tier", ["", "<T<n> label>", "high", "T9 huge", "1"])
def test_plan_tier_cell_must_name_a_tier(tmp_path, tier):
    assert_fails(check(tmp_path, mutate(build("plan"), "| T1 trivial |", f"| {tier} |")), "plan-size-line")


def test_plan_files_cell_placeholder_fails(tmp_path):
    t = mutate(build("plan"), "`plugins/supespec/scripts/a.py`", "`<repo-relative path>`")
    assert_fails(check(tmp_path, t), "plan-size-line")


def test_plan_task_numbers_must_run_one_to_n(tmp_path):
    assert_fails(check(tmp_path, mutate(build("plan"), "| 2 | T2 standard |", "| 7 | T2 standard |")), "plan-size-line")


@pytest.mark.parametrize("bad", ["Plan: <repo-relative path of the one plan file written>", "Plan: /abs/plan.md", "Plan: ../plan.md", "Plan: two words.md"])
def test_plan_path_must_be_repo_relative(tmp_path, bad):
    t = mutate(build("plan"), "Plan: specs/011-supespec-agent-bundle/plan-x.md", bad)
    r = check(tmp_path, t)
    assert r.returncode == 1 and ("plan-size-line" in r.stderr or "required-headings" in r.stderr), r.stderr


def test_plan_needs_no_git_bookends(tmp_path):
    assert_passes(check(tmp_path, build("plan")))


# --- orchestrate -------------------------------------------------------------


def test_orchestrate_ignores_status_drift(tmp_path):
    # The orchestrator's tree legitimately changes (tasks.md, ledger).
    assert_passes(check(tmp_path, build("orchestrate")))


def test_orchestrate_missing_bookend_fails(tmp_path):
    t = build("orchestrate")
    last = t.rindex("```\n$ git status --short")
    end = t.index("\n\nReport:")
    assert_fails(check(tmp_path, t[:last].rstrip("\n") + t[end:]), "git-state-equal")


def test_orchestrate_children_header_must_match(tmp_path):
    t = mutate(build("orchestrate"), "| Child | Route | Report | Exit |", "| Child | Route | Path | Exit |")
    assert_fails(check(tmp_path, t), "required-headings")


@pytest.mark.parametrize("exit_cell", ["", "ok", "<validate-report exit code>", "0 or 1", "-1"])
def test_orchestrate_child_exit_must_be_a_number(tmp_path, exit_cell):
    t = mutate(build("orchestrate"), "`specs/x/reviews/bu03-review.md` | 1 |", f"`specs/x/reviews/bu03-review.md` | {exit_cell} |")
    assert_fails(check(tmp_path, t), "required-headings")


@pytest.mark.parametrize("route", ["", "sonnet", "<the resolve-route line>", "supespec:executor-sonnet"])
def test_orchestrate_child_route_must_be_a_route_line(tmp_path, route):
    t = mutate(build("orchestrate"), "supespec:reviewer-sonnet model=sonnet effort=high", route)
    assert_fails(check(tmp_path, t), "required-headings")


def test_orchestrate_child_report_placeholder_fails(tmp_path):
    t = mutate(build("orchestrate"), "`specs/x/reviews/bu03-review.md`", "`<child report path>`")
    assert_fails(check(tmp_path, t), "required-headings")


def test_orchestrate_no_children_requires_none_and_not_done(tmp_path):
    t = build("orchestrate")
    for ln in [ln for ln in t.split("\n") if ln.startswith("| BU-03")]:
        t = t.replace(ln + "\n", "")
    assert_fails(check(tmp_path, t), "required-headings")
    t2 = mutate(t, "|---|---|---|---|\n", "|---|---|---|---|\nNone.\n")
    assert_fails(check(tmp_path, t2, name="fixture-two.md"), "required-headings")
    assert_passes(check(tmp_path, mutate(t2, "Status: DONE", "Status: BLOCKED"), name="fixture-three.md"))


def test_orchestrate_rulings_none_passes(tmp_path):
    assert_passes(check(tmp_path, mutate(build("orchestrate"), "Ruling: re-dispatch the review — the first run timed out — one extra review", "None.")))


@pytest.mark.parametrize(
    "bad",
    [
        "Ruling: <decision> — <why> — <cost if wrong>",
        "Ruling: re-dispatch the review",
        "I re-dispatched the review",
        "Ruling: a — b",
        "",
    ],
)
def test_orchestrate_rulings_must_follow_the_form(tmp_path, bad):
    t = mutate(build("orchestrate"), "Ruling: re-dispatch the review — the first run timed out — one extra review", bad)
    assert_fails(check(tmp_path, t), "required-headings")


def test_orchestrate_objective_empty_fails(tmp_path):
    assert_fails(check(tmp_path, mutate(build("orchestrate"), "Objective: build BU-03 and review it", "Objective:")), "required-headings")


# --- handoff -----------------------------------------------------------------


def test_handoff_with_status_line_fails(tmp_path):
    t = build("handoff") + "\nStatus: DONE\n"
    assert_fails(check(tmp_path, t), "handoff-fields")


def test_handoff_with_report_line_fails(tmp_path):
    t = build("handoff") + "\nReport: specs/x/reviews/fixture-one.md\n"
    assert_fails(check(tmp_path, t), "handoff-fields")


@pytest.mark.parametrize("field", ["Objective", "Source", "Worktree path", "Report path"])
def test_handoff_missing_field_fails(tmp_path, field):
    t = build("handoff")
    t = "\n".join(ln for ln in t.split("\n") if not ln.startswith(field + ":"))
    assert_fails(check(tmp_path, t), "handoff-fields")


@pytest.mark.parametrize("field", ["Handoff", "Objective", "Source", "Worktree path", "Report path"])
def test_handoff_empty_field_fails(tmp_path, field):
    t = build("handoff")
    t = "\n".join(f"{field}:" if ln.startswith(field + ":") else ln for ln in t.split("\n"))
    assert_fails(check(tmp_path, t), "handoff-fields")


@pytest.mark.parametrize("field", ["Handoff", "Objective", "Source", "Worktree path", "Report path"])
def test_handoff_placeholder_field_fails(tmp_path, field):
    t = build("handoff")
    t = "\n".join(f"{field}: <fill me>" if ln.startswith(field + ":") else ln for ln in t.split("\n"))
    assert_fails(check(tmp_path, t), "handoff-fields")


def test_handoff_worktree_path_must_be_absolute(tmp_path):
    assert_fails(check(tmp_path, mutate(build("handoff"), "Worktree path: /home/user/work/tree", "Worktree path: work/tree")), "handoff-fields")


@pytest.mark.parametrize("form", ["", " at base 25d66a4", " at base 25d66a4f0c1e2b3a4d5e6f708192a3b4c5d6e7f8"])
def test_handoff_worktree_path_takes_the_old_and_the_at_base_form(tmp_path, form):
    t = mutate(build("handoff"), "Worktree path: /home/user/work/tree", f"Worktree path: /home/user/work/tree{form}")
    assert_passes(check(tmp_path, t))


def test_a_filled_template_keeps_its_preflight_line_and_validates(tmp_path):
    # the template's standing Preflight line survives filling; only the Worktree line's placeholders are replaced
    preflight = next(ln for ln in (PLUGIN / "templates" / "task-handoff.md").read_text().splitlines() if ln.startswith("Preflight:"))
    t = mutate(build("handoff"), "Report path:", f"{preflight}\nScratch: .scratch/t3/ under the Worktree path; /home/user/work/tree/.scratch/t3 is its absolute path\nReport path:")
    t = mutate(t, "Worktree path: /home/user/work/tree", "Worktree path: /home/user/work/tree at base 25d66a4")
    assert_passes(check(tmp_path, t))


def test_handoff_scratch_line_is_accepted(tmp_path):
    t = mutate(build("handoff"), "Report path:", "Scratch: .scratch/t3/ (TMPDIR=.scratch/t3/tmp)\nReport path:")
    assert_passes(check(tmp_path, t))


@pytest.mark.parametrize("form", [" at base", " at base not-a-sha", " at base 25d66a4 extra", " at base 25d66a"])
def test_handoff_worktree_path_at_base_needs_a_sha(tmp_path, form):
    t = mutate(build("handoff"), "Worktree path: /home/user/work/tree", f"Worktree path: /home/user/work/tree{form}")
    assert_fails(check(tmp_path, t), "handoff-fields")


@pytest.mark.parametrize("form", ["", " at base 25d66a4"])
def test_report_copying_the_worktree_line_stays_inside_root(repo, form):
    p = repo_review(repo)
    with_line(p, "## Attacks", f"Worktree path: {repo}{form}")
    r = run(p, "--repo", repo)
    assert "outside-root" not in r.stderr
    assert_passes(r)


@pytest.mark.parametrize("form", [" at base 25d66a4", " at base 25d66a4f0c1e2b3a4d5e6f708192a3b4c5d6e7f8", " at base `25d66a4`"])
def test_repo_option_takes_the_at_base_worktree_value(repo, form):
    # branch review F8: an executor may paste the whole `Worktree path:` value into --repo; the part before ` at base` is the directory
    p = repo_review(repo)
    r = run(p, "--repo", f"{repo}{form}")
    assert "is not a directory" not in r.stderr
    assert_passes(r)


def test_repo_option_still_refuses_a_missing_directory_with_an_at_base_tail(repo, tmp_path):
    p = repo_review(repo)
    r = run(p, "--repo", f"{tmp_path / 'nope'} at base 25d66a4")
    assert r.returncode == 2
    assert "is not a directory" in r.stderr


@pytest.mark.parametrize("base", ["report-x.md", "summary.md", "Findings-1.md", "ANALYSIS.md"])
def test_handoff_report_path_basename_guard(tmp_path, base):
    t = mutate(build("handoff"), "Report path: specs/x/reviews/fixture-one.md", f"Report path: specs/x/reviews/{base}")
    assert_fails(check(tmp_path, t), "handoff-fields")


def test_handoff_report_path_must_be_relative(tmp_path):
    t = mutate(build("handoff"), "Report path: specs/x/reviews/fixture-one.md", "Report path: /abs/fixture-one.md")
    assert_fails(check(tmp_path, t), "handoff-fields")


def test_handoff_missing_task_heading_fails(tmp_path):
    assert_fails(check(tmp_path, mutate(build("handoff"), "## Task\n", "")), "handoff-fields")


def test_handoff_empty_task_section_fails(tmp_path):
    t = build("handoff")
    t = t[: t.index("## Task\n") + len("## Task\n")]
    assert_fails(check(tmp_path, t), "handoff-fields")


@pytest.mark.parametrize("gone", ["Tier:", "Check command:", "**Files:**", "**Steps:**"])
def test_handoff_non_plan_task_needs_tier_check_files_steps(tmp_path, gone):
    t = build("handoff")
    t = "\n".join(ln for ln in t.split("\n") if not ln.startswith(gone))
    assert_fails(check(tmp_path, t), "handoff-fields")


def test_handoff_check_command_must_be_a_command(tmp_path):
    t = mutate(build("handoff"), "Check command: `$ python3 -m pytest tests/test_validate_report.py -q`", "Check command: run the tests")
    assert_fails(check(tmp_path, t), "handoff-fields")


def test_handoff_template_residue_fails(tmp_path):
    t = mutate(build("handoff"), "## Task\n", "## Task\n<A plan task: paste its block exactly as superpowers task-brief extracts it>\n")
    assert_fails(check(tmp_path, t), "handoff-fields")


def test_handoff_plan_task_block_is_accepted_verbatim(tmp_path):
    t = """Handoff: Task 3: add the parser
Objective: parse frontmatter
Source: specs/x/plan.md task 3
Worktree path: /home/user/work/tree
Report path: specs/x/reviews/fixture-one.md

## Task
### Task 3: add the parser

**Goal:** parse frontmatter

**Files:**
- Create: `a.py`

- [ ] **Step 1: write the failing test**
Run: `pytest -q`
"""
    assert_passes(check(tmp_path, t))


def test_handoff_without_a_commit_identity_field_is_accepted(tmp_path):
    t = build("handoff")
    assert "Commit identity" not in t
    assert_passes(check(tmp_path, t))


def test_handoff_header_over_ten_lines_fails(tmp_path):
    t = mutate(build("handoff"), "Report path:", "Cause: x\nNote1: a\nNote2: b\nNote3: c\nNote4: d\nNote5: e\nReport path:")
    assert_fails(check(tmp_path, t), "handoff-fields")


def test_handoff_first_line_must_be_handoff(tmp_path):
    t = "\n" + build("handoff")
    assert_fails(check(tmp_path, t, "--kind", "handoff"), "handoff-fields")
    assert_fails(check(tmp_path, t, name="fixture-two.md"), "status-line-first")


# --- the shipped templates and the real pre-template review fail -------------


@pytest.mark.parametrize("name", [f"report-{k}.md" for k in KINDS] + ["task-handoff.md"])
def test_unfilled_shipped_template_fails(tmp_path, name):
    p = tmp_path / "specs" / "x" / "reviews" / "fixture-copy.md"
    p.parent.mkdir(parents=True)
    p.write_text((TEMPLATES / name).read_text())
    r = run(p)
    assert r.returncode == 1, (r.stdout, r.stderr)


def test_pre_template_review_fails_naming_the_first_line_rule(tmp_path):
    # A fixture copy of the shape of the real pre-template BU-02 review: no Status line, a Verdict first.
    t = "Verdict: changes required\n\n# BU-02 Routing Switch review (commit eb80eb4)\n\n1. a finding\n"
    r = check(tmp_path, t)
    assert_fails(r, "status-line-first")


# --- fix cycle: false fails on real content, with controls that must still fail ---------------


def handoff_with_task(task_block: str) -> str:
    return (
        "Handoff: Task\nObjective: x\nSource: p2.md task 1\nWorktree path: /home/user/repo\n"
        "Report path: specs/x/reviews/fixture-one.md\n\n## Task\n" + task_block
    )


# verbatim output of superpowers task-brief 7.0.2 for three heading shapes
TASK_BRIEF_OUTPUT = {
    "depth2-id1": "## Task 1: Top-level headings\n\n**Goal:** parse things\n\n**Files:**\n- Create: `a.py`\n\n"
    "- [ ] **Step 1: write the failing test**\nRun: `pytest -q`\n",
    "depth3-idA1": "### Task A1: Letter id\n\n**Files:**\n- Modify: `b.py`\n\n- [ ] **Step 1: x**\n",
    "depth3-id2.1": "### Task 2.1: Dotted\n\n**Files:**\n- Modify: `c.py`\n\n- [ ] **Step 1: y**\n",
    "depth1-id3": "# Task 3: Shallow\n\n**Files:**\n- Modify: `d.py`\n\n- [ ] **Step 1: z**\n",
    "depth5-id6b": "##### Task 6b: Deep\n\n**Files:**\n- Modify: `e.py`\n\n- [ ] **Step 1: w**\n",
}


@pytest.mark.parametrize("shape", sorted(TASK_BRIEF_OUTPUT))
def test_handoff_accepts_real_task_brief_output(tmp_path, shape):
    assert_passes(check(tmp_path, handoff_with_task(TASK_BRIEF_OUTPUT[shape])))


def test_handoff_task_heading_without_a_digit_id_is_not_a_plan_task(tmp_path):
    # "Task Overview" is not a task boundary in task-brief; it falls to the non-plan rules and fails them.
    t = handoff_with_task("## Task Overview\n\n**Files:**\n- Modify: `d.py`\n\n- [ ] **Step 1: z**\n")
    assert_fails(check(tmp_path, t), "handoff-fields")


def test_handoff_plan_block_without_steps_still_fails(tmp_path):
    t = handoff_with_task("## Task 1: No steps\n\n**Files:**\n- Create: `a.py`\n")
    assert_fails(check(tmp_path, t), "handoff-fields")


def test_handoff_plan_block_without_files_still_fails(tmp_path):
    t = handoff_with_task("## Task 1: No files\n\n- [ ] **Step 1: x**\n")
    assert_fails(check(tmp_path, t), "handoff-fields")


def test_handoff_template_task_section_still_fails(tmp_path):
    p = tmp_path / "specs" / "x" / "reviews" / "fixture-copy.md"
    p.parent.mkdir(parents=True)
    p.write_text((TEMPLATES / "task-handoff.md").read_text())
    assert_fails(run(p), "handoff-fields")


EVIDENCE_ANGLE_OUTPUT = (
    "<Module test_a.py>\n  <Function test_x>\n<div class=\"a\">hi, there</div>\n<?xml version=\"1.0\"?>\n<!-- a, b -->"
)


@pytest.mark.parametrize("kind", ["implement", "plan", "research"])
def test_evidence_output_in_angle_brackets_is_verbatim_content(tmp_path, kind):
    t = build(kind)
    cmd_out = {
        "implement": ("python3 -m pytest tests/test_validate_report.py -q", "40 passed"),
        "plan": ("grep -rn validate plugins/supespec", "(no output)"),
        "research": ("python3 -m pytest --version", "pytest 9.1.1"),
    }[kind]
    t = mutate(t, f"$ {cmd_out[0]}\n{cmd_out[1]}", f"$ {cmd_out[0]}\n{EVIDENCE_ANGLE_OUTPUT}")
    assert_passes(check(tmp_path, t))


@pytest.mark.parametrize(
    "leftover",
    [
        "<verbatim output, or (no output)>",
        "<verbatim output>",
        "<verbatim output, or (no output); a long output gives the line range kept and what was cut>",
        "<each command or lookup run>",
        "<the brief's Check command>",
    ],
)
def test_evidence_template_output_placeholders_still_fail(tmp_path, leftover):
    t = mutate(build("plan"), "$ grep -rn validate plugins/supespec\n(no output)", f"$ grep -rn validate plugins/supespec\n{leftover}")
    assert_fails(check(tmp_path, t), "evidence-blocks-have-output")


@pytest.mark.parametrize(
    "field,old,new",
    [
        ("diagnose", "Fix: rewrite the override as schema 2 in `.supespec/routing-map.json`", "Fix: rename the file to report-<kind>.md in src/a.py"),
        ("diagnose", "Root cause: the override carries schema 1", "Root cause: a field typed Option<String> is never set"),
        ("review", "Reviewed: abc1234 against", "Reviewed: abc1234 against the <spec> section of"),
    ],
)
def test_inline_angle_token_in_a_header_field_is_real_content(tmp_path, field, old, new):
    assert_passes(check(tmp_path, mutate(build(field), old, new)))


def test_inline_angle_token_in_a_handoff_header_is_real_content(tmp_path):
    t = mutate(build("handoff"), "Objective: validate-report rejects every malformed report", "Objective: rename report-<kind>.md to a legal name")
    assert_passes(check(tmp_path, t))


@pytest.mark.parametrize(
    "field,old,new",
    [
        ("diagnose", "Symptom: the resolver exits 2 on a schema-1 override", "Symptom: <what fails, in one line>"),
        ("review", "Reviewed: abc1234 against specs/011-supespec-agent-bundle/spec.md BU-03", "Reviewed: <sha or base..head> against <spec section or brief path>"),
        ("review", "Reviewed: abc1234 against specs/011-supespec-agent-bundle/spec.md BU-03", "Reviewed: abc1234 against <spec section or brief path>"),
        ("plan", "Size: 2 tasks; none", "Size: <n> tasks; <none, or one reason per task over 12>"),
        ("implement", "Source: specs/011-supespec-agent-bundle/spec.md BU-03", "Source: <the brief's Source line>"),
        ("orchestrate", "Objective: build BU-03 and review it", "Objective: <the brief's Objective>"),
    ],
)
def test_unfilled_template_header_values_still_fail(tmp_path, field, old, new):
    assert_fails(check(tmp_path, mutate(build(field), old, new)), "required-headings" if field != "plan" else "plan-size-line")


def test_unfilled_template_handoff_header_value_still_fails(tmp_path):
    t = mutate(build("handoff"), "Objective: validate-report rejects every malformed report", "Objective: <the outcome in one or two lines>")
    assert_fails(check(tmp_path, t), "handoff-fields")


def test_placeholder_phrase_in_the_middle_of_a_summary_line_fails(tmp_path):
    t = mutate(build("implement"), "Built validate-report and the shared helper.", "Added parser. TODO <each brief step not done, and why>")
    assert_fails(check(tmp_path, t), "required-headings")


def test_blocking_row_may_name_a_missing_file_with_n_a_when_fix_names_the_path(tmp_path):
    t = mutate(build("review"), "`plugins/supespec/scripts/validate-report:10`", "n/a")
    t = mutate(t, "| reject empty input |", "| create plugins/supespec/scripts/validate-report |")
    assert_passes(check(tmp_path, t))


def test_blocking_row_n_a_file_line_without_a_path_in_fix_fails(tmp_path):
    t = mutate(build("review"), "`plugins/supespec/scripts/validate-report:10`", "n/a")
    assert_fails(check(tmp_path, t), "review-verdict-counts")


def test_files_touched_may_name_a_directory(tmp_path):
    t = mutate(build("implement"), "- `plugins/supespec/scripts/validate-report`", "- `plugins/supespec/scripts/`")
    assert_passes(check(tmp_path, t))


@pytest.mark.parametrize("bad", ["/abs/dir/", "../up/", "a//b/", "<dir>/"])
def test_files_touched_bad_directory_forms_fail(tmp_path, bad):
    t = mutate(build("implement"), "- `plugins/supespec/scripts/validate-report`", f"- `{bad}`")
    assert_fails(check(tmp_path, t), "required-headings")


# --- --repo: git-state re-run -------------------------------------------------


def git(repo: Path, *args):
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        capture_output=True,
        text=True,
        check=True,
    ).stdout


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    git(r, "init", "-q")
    (r / "a.txt").write_text("a\n")
    git(r, "add", "a.txt")
    git(r, "commit", "-q", "-m", "first")
    return r


def real_log(repo: Path) -> str:
    return git(repo, "log", "--oneline", "-3").rstrip("\n")


def repo_review(repo: Path, first_status="(no output)", last_status="(no output)", last_log=None, name="fixture-r.md") -> Path:
    log = real_log(repo)
    text = f"""Status: DONE
Kind: review
Verdict: approve
Counts: blocking=0 minor=0 attacks=0
Reviewed: {log.split()[0]} against specs/x/spec.md

## Findings
| # | Severity | Finding | File:line | Reproduce | Fix |
|---|---|---|---|---|---|
None.

## Attacks
Attacks: none enumerated

## Evidence
{git_block(first_status, log)}
{git_block(last_status, last_log if last_log is not None else log)}

Report: reviews/{name}
"""
    p = repo / "reviews" / name
    p.parent.mkdir(exist_ok=True)
    p.write_text(text)
    return p


def test_repo_rerun_passes_when_the_blocks_are_true(repo):
    p = repo_review(repo)
    r = run(p, "--repo", repo)
    assert_passes(r)


def test_repo_rerun_fails_when_the_log_block_was_edited(repo):
    p = repo_review(repo, last_log="deadbee a commit that never happened")
    assert_fails(run(p, "--repo", repo), "repo-state-rerun")


def test_repo_rerun_fails_when_the_status_blocks_were_edited_together(repo):
    # first and last agree, so git-state-equal passes; only the re-run catches it.
    (repo / "dirty.txt").write_text("x\n")
    p = repo_review(repo, first_status="(no output)", last_status="(no output)")
    r = run(p, "--repo", repo)
    assert_fails(r, "repo-state-rerun")
    assert "git-state-equal" not in r.stderr


def test_repo_rerun_passes_when_status_blocks_are_true_and_dirty(repo):
    (repo / "dirty.txt").write_text("x\n")
    p = repo_review(repo, first_status="?? dirty.txt", last_status="?? dirty.txt")
    assert_passes(run(p, "--repo", repo))


def test_repo_rerun_fails_when_the_tree_changed_after_the_report(repo):
    p = repo_review(repo)
    (repo / "later.txt").write_text("x\n")
    assert_fails(run(p, "--repo", repo), "repo-state-rerun")


def test_repo_rerun_ignores_the_report_file_itself(repo):
    p = repo_review(repo, first_status="(no output)", last_status="?? reviews/fixture-r.md")
    assert_passes(run(p, "--repo", repo))


def commit_report(repo, name="fixture-r.md") -> Path:
    """A review report, committed, then rewritten so the log matches the new HEAD and the file shows ` M`."""
    repo_review(repo, name=name)
    git(repo, "add", f"reviews/{name}")
    git(repo, "commit", "-q", "-m", "add report")
    return repo_review(repo, name=name, last_status=f" M reviews/{name}")


def test_git_state_equal_ignores_own_committed_report_edit(repo):
    p = commit_report(repo)
    r = run(p, "--repo", repo)
    assert_passes(r)
    assert "git-state-equal" not in r.stderr


@pytest.mark.parametrize("code", ["??", " M", "M ", "A ", "MM", "AM"])
def test_git_state_equal_ignores_own_report_at_every_status_code(tmp_path, code):
    t = build("review")
    i = t.rindex("(no output)")
    t = t[:i] + f"{code} specs/x/reviews/fixture-one.md" + t[i + len("(no output)") :]
    assert_passes(check(tmp_path, t))


@pytest.mark.parametrize(
    "line",
    [
        "R  specs/x/reviews/old.md -> specs/x/reviews/fixture-one.md",
        "R  specs/x/reviews/fixture-one.md -> specs/x/reviews/elsewhere.md",
    ],
)
def test_git_state_equal_ignores_own_report_rename(tmp_path, line):
    t = build("review")
    i = t.rindex("(no output)")
    t = t[:i] + line + t[i + len("(no output)") :]
    assert_passes(check(tmp_path, t))


def test_git_state_equal_stays_strict_for_a_rename_of_another_file(tmp_path):
    t = build("review")
    i = t.rindex("(no output)")
    t = t[:i] + "R  specs/x/old.md -> specs/x/new.md" + t[i + len("(no output)") :]
    assert_fails(check(tmp_path, t), "git-state-equal")


def test_repo_rerun_ignores_own_report_for_review(repo):
    # the report is committed, then edited after the blocks were taken: both blocks are clean, the re-run shows ` M`
    repo_review(repo)
    git(repo, "add", "reviews/fixture-r.md")
    git(repo, "commit", "-q", "-m", "add report")
    p = repo_review(repo)
    assert " M reviews/fixture-r.md" in git(repo, "status", "--short")
    r = run(p, "--repo", repo)
    assert_passes(r)
    assert "repo-state-rerun" not in r.stderr


def test_repo_rerun_stays_strict_for_a_sibling_after_the_report_edit(repo):
    p = commit_report(repo)
    (repo / "a.txt").write_text("changed\n")
    assert_fails(run(p, "--repo", repo), "repo-state-rerun")


def test_repo_rerun_ignores_the_report_files_untracked_parent_dir(repo):
    p = repo_review(repo, first_status="?? reviews/", last_status="?? reviews/")
    assert_passes(run(p, "--repo", repo))


def test_repo_rerun_does_not_ignore_a_sibling_file(repo):
    p = repo_review(repo)
    (repo / "reviews" / "sibling.md").write_text("x\n")
    # parent dir shows as untracked either way; commit the dir first to expose the sibling
    git(repo, "add", "reviews/fixture-r.md")
    git(repo, "commit", "-q", "-m", "add report")
    p2 = repo_review(repo, name="fixture-r2.md")
    assert_fails(run(p2, "--repo", repo), "repo-state-rerun")


def test_repo_report_line_must_exist_in_the_repo(repo, tmp_path):
    p = repo_review(repo)
    elsewhere = tmp_path / "copy" / "fixture-r.md"
    elsewhere.parent.mkdir()
    elsewhere.write_text(p.read_text())
    assert_fails(run(elsewhere, "--repo", repo), "report-path-last-line")


def _orchestrate_in_repo(repo, last_status, last_log=None):
    log = real_log(repo)
    text = (
        orchestrate_ok("reviews/fixture-o.md")
        .replace(LOG, log)
        .replace(" M tasks.md", last_status)
    )
    if last_log is not None:
        # edit only the closing block's log (the last occurrence)
        head, _, tail = text.rpartition(log)
        text = head + last_log + tail
    p = repo / "reviews" / "fixture-o.md"
    p.parent.mkdir()
    p.write_text(text)
    return p


def test_repo_rerun_passes_for_orchestrate_with_true_blocks(repo):
    (repo / "tasks.md").write_text("x\n")
    p = _orchestrate_in_repo(repo, "?? tasks.md")
    assert_passes(run(p, "--repo", repo))


def test_repo_rerun_fails_for_orchestrate_with_an_edited_last_block(repo):
    # the tree is dirty, the closing block claims it is clean
    (repo / "tasks.md").write_text("x\n")
    p = _orchestrate_in_repo(repo, "(no output)")
    assert_fails(run(p, "--repo", repo), "repo-state-rerun")


def test_repo_rerun_fails_for_orchestrate_with_an_edited_last_log(repo):
    (repo / "tasks.md").write_text("x\n")
    p = _orchestrate_in_repo(repo, "?? tasks.md", last_log="deadbee a commit that never happened")
    assert_fails(run(p, "--repo", repo), "repo-state-rerun")


def _implement_none_in_repo(repo, last_status, last_log=None):
    log = real_log(repo)
    text = implement_ok("reviews/fixture-i.md").replace("Commit: abc1234", "Commit: none").replace(LOG, log)
    text = text.replace("```\n$ git status --short\n(no output)\n$ git log --oneline -3\n" + log + "\n```\n\nReport:", "```\n$ git status --short\n" + last_status + "\n$ git log --oneline -3\n" + (last_log or log) + "\n```\n\nReport:")
    p = repo / "reviews" / "fixture-i.md"
    p.parent.mkdir()
    p.write_text(text)
    return p


def test_repo_rerun_passes_for_implement_commit_none_with_true_blocks(repo):
    # Commit: none leaves the edits in the tree; the closing block says so and the re-run agrees
    (repo / "a.txt").write_text("changed\n")
    p = _implement_none_in_repo(repo, " M a.txt")
    assert_passes(run(p, "--repo", repo))


def test_repo_rerun_fails_for_implement_commit_none_with_an_edited_last_block(repo):
    (repo / "a.txt").write_text("changed\n")
    p = _implement_none_in_repo(repo, "(no output)")
    r = run(p, "--repo", repo)
    assert_fails(r, "repo-state-rerun")
    assert "git-state-equal" not in r.stderr


def test_repo_rerun_fails_for_implement_commit_none_with_an_edited_last_log(repo):
    p = _implement_none_in_repo(repo, "(no output)", last_log="deadbee a commit that never happened")
    assert_fails(run(p, "--repo", repo), "repo-state-rerun")


def test_repo_rerun_applies_to_implement_with_a_commit(repo):
    log = real_log(repo)
    text = implement_ok("reviews/fixture-i.md").replace("Commit: abc1234", f"Commit: {log.split()[0]}").replace(LOG, "deadbee fake")
    p = repo / "reviews" / "fixture-i.md"
    p.parent.mkdir()
    p.write_text(text)
    assert_fails(run(p, "--repo", repo), "repo-state-rerun")


def test_repo_rerun_applies_to_diagnose(repo):
    text = diagnose_ok("reviews/fixture-d.md").replace(LOG, "deadbee fake")
    p = repo / "reviews" / "fixture-d.md"
    p.parent.mkdir()
    p.write_text(text)
    assert_fails(run(p, "--repo", repo), "repo-state-rerun")


def test_without_repo_the_rerun_check_is_not_run(tmp_path):
    r = check(tmp_path, build("review_clean"))
    assert_passes(r)
    assert "repo-state-rerun" not in r.stderr


# --- shared helper -----------------------------------------------------------


def load_common():
    spec = importlib.util.spec_from_file_location("supespec_common", COMMON)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def common():
    return load_common()


def test_validator_is_executable_python():
    assert VALIDATOR.is_file()
    assert VALIDATOR.stat().st_mode & stat.S_IXUSR
    assert VALIDATOR.read_text().startswith("#!")


def test_validator_loads_the_helper_by_explicit_path():
    src = VALIDATOR.read_text()
    assert "supespec_common" in src and "spec_from_file_location" in src


def test_frontmatter_parses_a_right_agent_file(common):
    text = "---\nname: x\ndescription: \"See the map\"\ntools: Read, Grep\nmodel: sonnet\n---\n\n# Role\nbody\n"
    fm, body = common.parse_frontmatter(text)
    assert fm == {"name": "x", "description": "See the map", "tools": "Read, Grep", "model": "sonnet"}
    assert body.lstrip().startswith("# Role")


def test_frontmatter_parses_every_shipped_agent(common):
    files = sorted((PLUGIN / "agents").glob("*.md"))
    assert len(files) == 9
    for f in files:
        fm, body = common.parse_frontmatter(f.read_text())
        assert fm["name"] == f.stem
        assert body.strip()


@pytest.mark.parametrize(
    "text",
    [
        "",
        "\n",
        "no frontmatter here\n",
        "---\nname: x\n",  # never closed
        "---\n---\n",  # empty
        "\n---\nname: x\n---\nbody\n",  # not first
        "---\nname: x\nname: y\n---\nbody\n",  # duplicate key
        "---\nthis is not a pair\n---\nbody\n",
        "---\nname: x\n  - nested\n---\nbody\n",
        "---\n: novalue\n---\nbody\n",
    ],
)
def test_frontmatter_rejects_bad_input(common, text):
    with pytest.raises(common.SupespecError):
        common.parse_frontmatter(text)


def test_frontmatter_strips_matching_quotes_only(common):
    fm, _ = common.parse_frontmatter("---\na: \"x\"\nb: 'y'\nc: \"z'\n---\nbody")
    assert fm == {"a": "x", "b": "y", "c": "\"z'"}


def test_split_list_splits_tool_lists(common):
    assert common.split_list("Read, Grep,Glob") == ["Read", "Grep", "Glob"]
    assert common.split_list("") == []


def test_plugin_root_is_the_plugin_directory(common):
    assert Path(common.plugin_root()).resolve() == PLUGIN.resolve()


def test_merged_map_comes_from_resolve_route_map(common):
    m = common.load_merged_map()
    assert m["schema"] == 2
    assert "supespec:executor-sonnet" in m["agents"]
    assert m["limits"]["max_parallel"] == 5
    out = subprocess.run(["bash", str(RESOLVER), "map"], capture_output=True, text=True, check=True).stdout
    assert m == json.loads(out)


def test_merged_map_reflects_a_project_override_without_a_second_merge(common, tmp_path):
    repo = tmp_path / "proj"
    (repo / ".supespec").mkdir(parents=True)
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    (repo / ".supespec" / "routing-map.json").write_text(json.dumps({"schema": 2, "limits": {"max_parallel": 3}}))
    m = common.load_merged_map(cwd=repo)
    assert m["limits"] == {"max_parallel": 3, "wait_cap_seconds": 170}


def _route_effort(tmp_path, *args):
    out = subprocess.run(["bash", str(RESOLVER), *args], capture_output=True, text=True, cwd=tmp_path, check=True)
    return out.stdout.strip()


@pytest.mark.parametrize("boundary", ["gate", "security", "irreversible"])
@pytest.mark.parametrize("tier", ["T1", "T2", "T3", "T4"])
@pytest.mark.parametrize("extra", [[], ["--consumers", "3"], ["--kind", "research"], ["--kind", "diagnosis"]])
def test_every_risk_class_review_resolves_to_high(tmp_path, tier, boundary, extra):
    line = _route_effort(tmp_path, tier, "review", "--boundary", boundary, *extra)
    assert line == "supespec:reviewer-sonnet model=sonnet effort=high"


@pytest.mark.parametrize("tier", ["T1", "T2", "T3", "T4"])
def test_the_ordinary_review_stays_medium(tmp_path, tier):
    assert _route_effort(tmp_path, tier, "review") == "supespec:reviewer-sonnet model=sonnet effort=medium"


_HIGH_RESEARCH = ["T4", "review", "--boundary", "security", "--kind", "research"]


@pytest.mark.parametrize(
    "args, tail",
    [
        (_HIGH_RESEARCH, " kind=research reason=none (research above low effort)"),
        ([*_HIGH_RESEARCH, "--reason", "two\nvendors \"disagree\" 'here'\x1b"],
         ' kind=research reason="twovendors disagree here"'),
        ([*_HIGH_RESEARCH, "--reason"], " kind=research reason=none (research above low effort)"),
        (["T4", "start", "--kind", "research", "--reason", "x"], " effort=low source=default kind=research"),
        (["T4", "start", "--kind", "diagnosis", "--reason", "x"], " kind=diagnosis"),
        (["T4", "start", "--reason", "x"], " source=default"),
    ],
)
def test_research_above_low_effort_logs_its_reason(tmp_path, args, tail):
    run = subprocess.run(["bash", str(RESOLVER), *args], capture_output=True, text=True, cwd=tmp_path, timeout=30)
    assert run.returncode == 0, run.stderr
    assert run.stderr.rstrip("\n").endswith(tail), run.stderr
    bare = [a for i, a in enumerate(args) if a != "--reason" and (i == 0 or args[i - 1] != "--reason")]
    assert run.stdout.strip() == _route_effort(tmp_path, *bare)


def _resolve_run(cwd, *args):
    return subprocess.run(["bash", str(RESOLVER), *args], capture_output=True, text=True, cwd=cwd, timeout=30)


def test_table_lists_every_seat_once_sorted_then_the_limits(tmp_path):
    run = _resolve_run(tmp_path, "table")
    assert run.returncode == 0, run.stderr
    lines = run.stdout.splitlines()
    rows, limits = lines[:-1], lines[-1]
    assert limits == "max_parallel=5 wait_cap_seconds=170"
    assert rows == sorted(rows)
    m = json.loads(_resolve_run(tmp_path, "map").stdout)
    want = {(t, s) for section in ("tiers", "kinds") for t, row in m[section].items() for s in row}
    want.add(("flow", "plan-check"))
    got = [tuple(r.split()[:2]) for r in rows]
    assert len(got) == len(set(got)) and set(got) == want
    assert "T2 review supespec:reviewer-sonnet model=sonnet effort=medium" in rows
    assert "T4 review_risk supespec:reviewer-sonnet model=sonnet effort=high" in rows
    assert not [r for r in rows if "failed" in r]


@pytest.mark.parametrize("tier", ["T1", "T2", "T3", "T4"])
def test_the_removed_failed_review_seat_names_the_protocol(tmp_path, tier):
    run = _resolve_run(tmp_path, tier, "failed-review")
    assert run.returncode == 2 and run.stdout == ""
    assert "reference/review-protocol.md" in run.stderr


def test_an_override_with_failed_review_is_ignored_with_a_note(tmp_path):
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True)
    (tmp_path / ".supespec").mkdir()
    seat = {"agent": "supespec:reviewer-sonnet", "model": "sonnet", "effort": "max"}
    (tmp_path / ".supespec" / "routing-map.json").write_text(json.dumps({"schema": 2, "tiers": {"T2": {"failed_review": seat}}}))
    run = _resolve_run(tmp_path, "T2", "review")
    assert run.returncode == 0, run.stderr
    assert run.stdout.strip() == "supespec:reviewer-sonnet model=sonnet effort=medium"
    assert "NOTE:" in run.stderr and "failed_review" in run.stderr
    assert "failed_review" not in _resolve_run(tmp_path, "map").stdout


def test_helper_holds_no_second_merge_implementation():
    src = COMMON.read_text()
    assert "default-map" not in src and "routing-map.json" not in src


def _fake_resolver(tmp_path: Path, body: str) -> Path:
    p = tmp_path / "fake-resolve"
    p.write_text("#!/usr/bin/env bash\n" + body + "\n")
    p.chmod(0o755)
    return p


@pytest.mark.parametrize(
    "body",
    [
        "exit 2",
        "echo 'oops' >&2; exit 2",
        "exit 0",  # empty output
        "echo 'not json'",
        "echo '[1,2]'",  # not an object
        "echo '{\"schema\": 1}'",  # wrong schema
        "echo '{}'",
        "echo '{\"schema\": 2}'; exit 3",  # good body, failing exit
    ],
)
def test_merged_map_fails_closed_on_a_bad_resolver(common, tmp_path, body):
    with pytest.raises(common.SupespecError):
        common.load_merged_map(resolver=_fake_resolver(tmp_path, body))


def test_merged_map_fails_when_the_resolver_is_missing(common, tmp_path):
    with pytest.raises(common.SupespecError):
        common.load_merged_map(resolver=tmp_path / "does-not-exist")


# --- P5 report contract rules (design B3) --------------------------------------
#
# The rules that need the brief take it with `--handoff FILE`; the reply-cap and
# rulings-line rules take the agent's chat reply with `--reply FILE`. Fixtures live
# under tests/fixtures/validate-report/. A fixture is copied to the path its last
# `Report:` line names (under tmp_path) and `@NAME@` tokens are filled in.

FIXTURES = ROOT / "tests" / "fixtures" / "validate-report"


def stage(dest_root: Path, fixture: str, **subs) -> Path:
    text = (FIXTURES / fixture).read_text()
    for key, val in subs.items():
        text = text.replace(f"@{key}@", val)
    rel = [ln for ln in text.splitlines() if ln.startswith("Report: ")][-1][len("Report: "):].strip()
    dest = dest_root / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(text)
    return dest


def stage_plain(dest_root: Path, fixture: str, **subs) -> Path:
    """Stage a file that has no `Report:` line (a handoff or a reply) under its fixture path."""
    text = (FIXTURES / fixture).read_text()
    for key, val in subs.items():
        text = text.replace(f"@{key}@", val)
    dest = dest_root / "staged" / fixture
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(text)
    return dest


def contract_check(tmp_path: Path, report: str, handoff: str | None = None, reply: str | None = None, **subs):
    p = stage(tmp_path, report, **subs)
    flags = []
    if handoff:
        flags += ["--handoff", stage_plain(tmp_path, handoff)]
    if reply:
        flags += ["--reply", stage_plain(tmp_path, reply)]
    return run(p, *flags)


# red run -----------------------------------------------------------------------


def test_red_run_required_when_tdd(tmp_path):
    handoff = "red-run/handoff.md"
    assert_fails(contract_check(tmp_path, "red-run/fail-missing-impl.md", handoff), "red-run")
    assert_fails(contract_check(tmp_path, "red-run/fail-nocount-impl.md", handoff), "red-run")
    assert_passes(contract_check(tmp_path, "red-run/pass-impl.md", handoff))
    # TDD: no does not need a Red run
    no_tdd = stage_plain(tmp_path, handoff)
    no_tdd.write_text(no_tdd.read_text().replace("TDD: yes", "TDD: no"))
    p = stage(tmp_path, "red-run/fail-missing-impl.md")
    assert_passes(run(p, "--handoff", no_tdd))


@pytest.mark.parametrize("status", ["NEEDS_CONTEXT", "BLOCKED"])
@pytest.mark.parametrize("red_line", [None, "Red run: n/a"])
def test_a_refusal_needs_no_red_run_even_when_the_handoff_says_tdd_yes(tmp_path, status, red_line):
    p = stage(tmp_path, "red-run/fail-missing-impl.md")
    text = p.read_text().replace("Status: DONE", f"Status: {status}", 1)
    text = text.replace("## Concerns\nNone.", "## Concerns\nThe brief makes this seat a test seat; no failing test was written, so there is no Red run.", 1)
    if red_line:
        text = text.replace("Commit: abc1234\n", f"Commit: abc1234\n{red_line}\n", 1)
    p.write_text(text)
    assert_passes(run(p, "--handoff", stage_plain(tmp_path, "red-run/handoff.md")))


@pytest.mark.parametrize("status", ["DONE", "DONE_WITH_CONCERNS"])
def test_a_finished_report_still_needs_its_red_run_under_tdd_yes(tmp_path, status):
    p = stage(tmp_path, "red-run/fail-missing-impl.md")
    text = p.read_text().replace("Status: DONE", f"Status: {status}", 1)
    if status == "DONE_WITH_CONCERNS":  # give it the concern it needs, so only the Red run can fail it
        text = text.replace("## Concerns\nNone.", "## Concerns\nOne ruling is open.", 1)
    p.write_text(text)
    r = run(p, "--handoff", stage_plain(tmp_path, "red-run/handoff.md"))
    assert r.returncode == 1 and "FAIL red-run:" in r.stderr, r.stderr  # the check's own line, not the red-run/ fixture directory in a path


RED_FX = FIXTURES / "red-run" / "pytest"
RED_BASE = (RED_FX / "assert-logs-error.txt").read_text().rstrip("\n")  # the output pass-impl.md carries


def red_fx(name: str) -> str:
    return (RED_FX / f"{name}.txt").read_text().rstrip("\n")


def red_run_report(tmp_path: Path, out: str) -> Path:
    """The red-run `pass-impl.md` report with its Red run command's Evidence output replaced by `out`."""
    p = stage(tmp_path, "red-run/pass-impl.md")
    p.write_text(p.read_text().replace(RED_BASE, out))
    return p


def red_run_result(tmp_path: Path, out: str):
    return run(red_run_report(tmp_path, out), "--handoff", stage_plain(tmp_path, "red-run/handoff.md"))


def sub_once(out: str, old: str, new: str) -> str:
    assert old in out, old
    return out.replace(old, new, 1)


def sub_summary(out: str, old: str, new: str) -> str:
    """Replace `old` only on the FAILED summary line (the traceback above it names the same class)."""
    head, sep, tail = out.rpartition("short test summary info")
    assert old in tail, old
    return head + sep + tail.replace(old, new, 1)


ACCEPTED = ["assert-logs-error", "assert-diff-nameerror", "did-not-raise", "stub-notimplemented", "value-error", "assert-mixed"]


@pytest.mark.parametrize("name", ACCEPTED)
def test_red_run_real_assertion_or_stub_failures_are_accepted(tmp_path, name):
    assert_passes(red_run_result(tmp_path, red_fx(name)))


def test_the_accepted_fixtures_really_carry_the_text_that_broke_the_old_classifier():
    assert "ERROR could not reach cache" in red_fx("assert-logs-error") and "ERROR    svc:a.py" in red_fx("assert-logs-error")
    assert "E           NameError: boom" in red_fx("assert-diff-nameerror")
    assert "Failed: DID NOT RAISE AttributeError" in red_fx("did-not-raise")
    assert "NotImplementedError" in red_fx("stub-notimplemented")


LOAD_ERROR_FIXTURES = [
    "import-error-in-test",
    "name-error",
    "attribute-error",
    "collection-error",
    "collection-error-rfe-ra",
    "import-error-tb-no",
    "setup-error",
    "assert-and-import-error",
    "unbound-local-error",
    "collection-syntax-error",
    "collection-indentation-error",
    "collection-tab-error",
]


@pytest.mark.parametrize("name", LOAD_ERROR_FIXTURES)
def test_red_run_real_load_errors_are_rejected(tmp_path, name):
    r = red_run_result(tmp_path, red_fx(name))
    assert_fails(r, "red-run")
    assert "load or collection error" in r.stderr, r.stderr


def test_the_tb_no_import_error_shows_only_the_summary_line():
    out = red_fx("import-error-tb-no")
    assert "E   " not in out and "FAILED" in out and "ImportError" in out


# each load-error alternative on its own, derived from a real accepted run
def with_summary_line(line: str) -> str:
    return sub_once(red_fx("assert-logs-error"), "1 failed in", f"{line}\n1 failed in")


@pytest.mark.parametrize(
    "out",
    [
        with_summary_line("ERROR t_assert.py::test_other - ValueError: setup"),
        with_summary_line("ERROR t_other.py"),
        sub_once(red_fx("assert-logs-error"), "1 failed in", "1 failed, 1 error in"),
        sub_once(red_fx("assert-logs-error"), "1 failed in", "1 failed, 2 errors in"),
        sub_once(red_fx("assert-logs-error"), "1 failed in", "!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!\n1 failed in"),
        sub_once(red_fx("assert-logs-error"), "1 failed in", "!!!!!!!!!! Interrupted: 3 errors during collection !!!!!!!!!!\n1 failed in"),
        sub_summary(red_fx("import-error-in-test"), "ImportError: cannot", "ModuleNotFoundError: No module"),
        sub_summary(red_fx("import-error-in-test"), "ImportError: cannot", "pkg.mod.ImportError: cannot"),
        sub_summary(red_fx("name-error"), "NameError: name", "NameError(name"),
        sub_summary(red_fx("attribute-error"), "AttributeError: module", "AttributeError"),
        sub_summary(red_fx("attribute-error"), "AttributeError: module", "AttributeError: raises(x) module"),
        sub_summary(red_fx("attribute-error"), "AttributeError: module", "SyntaxError: invalid syntax"),
        sub_summary(red_fx("attribute-error"), "AttributeError: module", "IndentationError: expected an indented block"),
        sub_summary(red_fx("attribute-error"), "AttributeError: module", "TabError: inconsistent use of tabs"),
        sub_summary(red_fx("attribute-error"), "AttributeError: module", "UnboundLocalError: cannot access local"),
    ],
)
def test_each_load_error_alternative_alone_is_rejected(tmp_path, out):
    r = red_run_result(tmp_path, out)
    assert_fails(r, "red-run")
    assert "load or collection error" in r.stderr, r.stderr


def test_an_error_class_outside_the_summary_never_decides(tmp_path):
    # a traceback and captured stdout full of load-error text around a genuine assertion summary
    noisy = sub_once(
        red_fx("assert-logs-error"),
        "=========================== short test summary info",
        "E   ImportError: x\nModuleNotFoundError: y\nERROR collecting t.py\n1 error during collection\n"
        "=========================== short test summary info",
    )
    assert_passes(red_run_result(tmp_path, noisy))


def test_a_summary_header_echoed_in_captured_output_is_not_the_summary(tmp_path):
    fake = "=========================== short test summary info ============================\nERROR t_fake.py::test_x"
    out = sub_once(red_fx("assert-logs-error"), "----------------------------- Captured stdout call", fake + "\n----------------------------- Captured stdout call")
    assert_passes(red_run_result(tmp_path, out))


@pytest.mark.parametrize("name", ["no-summary", "no-counts"])
def test_red_run_missing_summary_or_counts_is_rejected_with_the_message(tmp_path, name):
    r = red_run_result(tmp_path, red_fx(name))
    assert_fails(r, "red-run")
    assert "red run needs pytest -rfE -vv -o addopts=\"\" summary and counts line" in r.stderr, r.stderr


def test_red_run_with_no_evidence_block_for_its_command_is_rejected_with_the_message(tmp_path):
    p = red_run_report(tmp_path, red_fx("assert-logs-error"))
    p.write_text(p.read_text().replace("$ python3 -m pytest tests/test_x.py -q -rfE\n", "$ python3 -m pytest tests/other.py -q -rfE\n"))
    r = run(p, "--handoff", stage_plain(tmp_path, "red-run/handoff.md"))
    assert_fails(r, "red-run")
    assert "red run needs pytest -rfE -vv -o addopts=\"\" summary and counts line" in r.stderr, r.stderr


def test_red_run_with_zero_failed_in_the_counts_line_is_rejected(tmp_path):
    out = red_fx("no-failures-skipped")
    assert "short test summary info" in out and "1 passed, 1 skipped" in out
    r = red_run_result(tmp_path, out)
    assert_fails(r, "red-run")
    assert "0 failed" in r.stderr, r.stderr
    # the counts line wins over a FAILED summary line the line above it
    forged = sub_once(red_fx("assert-logs-error"), "1 failed in", "1 passed in")
    assert_fails(red_run_result(tmp_path / "f", forged), "red-run")


def test_red_run_short_form_failed_lines_are_unverifiable(tmp_path):
    r = red_run_result(tmp_path, red_fx("short-form"))
    assert_fails(r, "red-run")
    assert "rerun with -rfE -vv -o addopts=\"\"" in r.stderr, r.stderr


def test_a_short_form_failed_line_among_valid_ones_is_unverifiable(tmp_path):
    out = sub_once(red_fx("assert-mixed"), "1 failed, 1 passed in", "FAILED t_mixed.py::test_b\n1 failed, 1 passed in")
    r = red_run_result(tmp_path, out)
    assert_fails(r, "red-run")
    assert "rerun with -rfE -vv -o addopts=\"\"" in r.stderr, r.stderr


def test_red_run_failed_count_without_failed_summary_lines_is_unverifiable(tmp_path):
    no_failed_lines = "\n".join(ln for ln in red_fx("assert-logs-error").split("\n") if not ln.startswith("FAILED "))
    r = red_run_result(tmp_path, no_failed_lines)
    assert_fails(r, "red-run")
    assert "rerun with -rfE -vv -o addopts=\"\"" in r.stderr, r.stderr


@pytest.mark.parametrize(
    "reason",
    ["AssertionError: assert None == 3", "assert 1 == 2", "Failed: DID NOT RAISE AttributeError", "ValueError: bad", "KeyError", "mod.Custom(x)"],
)
def test_each_valid_failure_reason_form_is_accepted(tmp_path, reason):
    out = sub_once(red_fx("assert-logs-error"), "AssertionError: assert None == 3", reason)
    assert_passes(red_run_result(tmp_path, out))


# language-neutral red run: go, cargo, jest, vitest, bats, and a project `[red_run] pattern` ----------------
# go and cargo fixtures are real output of `go test` (go 1.26) and `cargo test` (cargo 1.97) on toy projects, paths
# rewritten to /work/toy. jest, vitest and bats are not installed here: their fixtures are DOCUMENTED output (the
# reporter formats in each tool's docs), not captured runs. A real capture replaces them when one is at hand.
# go/cannot-find-package.txt is likewise documented text (the GOPATH-era message), not a capture.

RUNNER_CMD = {
    "go": "go test ./...",
    "cargo": "cargo test",
    "jest": "npx jest",
    "vitest": "npx vitest run",
    "bats": "bats test/",
}
DOCUMENTED_FIXTURES = ("jest", "vitest", "bats")


def runner_fx(runner: str, name: str) -> str:
    return (FIXTURES / "red-run" / runner / f"{name}.txt").read_text().rstrip("\n")


def runner_run(tmp_path: Path, runner: str, out: str, env=None):
    p = red_run_report(tmp_path, out)
    p.write_text(p.read_text().replace("python3 -m pytest tests/test_x.py -q -rfE", RUNNER_CMD[runner]))
    return run(p, "--handoff", stage_plain(tmp_path, "red-run/handoff.md"), env=env)


RUNNER_ACCEPTED = [
    ("go", "assert-fail"), ("go", "assert-fail-verbose"), ("go", "panic-stub"),
    ("cargo", "assert-fail"), ("cargo", "todo-stub"),
    ("jest", "assert-fail"), ("vitest", "assert-fail"),
    ("bats", "assert-fail"), ("bats", "assert-fail-pretty"),
]
RUNNER_REFUSED = [
    ("go", "build-fail"), ("go", "syntax-error"), ("go", "setup-failed"), ("go", "assert-and-build-fail"),
    ("cargo", "build-fail"),
    ("jest", "suite-failed-to-run"), ("jest", "unexpected-token"), ("jest", "assert-and-suite-failed-to-run"), ("jest", "reference-error"),
    ("vitest", "failed-to-load"), ("vitest", "assert-and-failed-to-load"), ("vitest", "type-error-not-a-function"),
    ("bats", "command-not-found"), ("bats", "setup-failed"), ("bats", "syntax-error"), ("bats", "assert-and-command-not-found"),
    # one marker each, beside a genuine assertion failure: no second marker hides a dropped one
    ("go", "cannot-find-package"), ("vitest", "failed-suites-only"), ("vitest", "bracket-fail-only"),
    ("vitest", "failed-to-resolve-only"), ("bats", "status-127-only"), ("bats", "setup-function-only"),
]


@pytest.mark.parametrize("runner,name", RUNNER_ACCEPTED)
def test_each_runner_profile_accepts_an_assertion_failure(tmp_path, runner, name):
    assert_passes(runner_run(tmp_path, runner, runner_fx(runner, name)))


@pytest.mark.parametrize("runner,name", RUNNER_REFUSED)
def test_each_runner_profile_refuses_a_build_compile_or_suite_that_failed_to_run(tmp_path, runner, name):
    r = runner_run(tmp_path, runner, runner_fx(runner, name))
    assert_fails(r, "red-run")
    assert "build or load error" in r.stderr, r.stderr


def test_the_captured_go_and_cargo_fixtures_carry_the_real_text_the_profiles_read():
    assert "--- FAIL: TestAdd" in runner_fx("go", "assert-fail") and "[build failed]" in runner_fx("go", "build-fail")
    assert "[setup failed]" in runner_fx("go", "setup-failed") and "[build failed]" in runner_fx("go", "assert-and-build-fail")
    assert "--- FAIL: TestAdd" in runner_fx("go", "assert-and-build-fail")  # the assertion failure must not hide the build failure
    assert "test result: FAILED. 0 passed; 1 failed" in runner_fx("cargo", "assert-fail")
    assert "error[E0425]" in runner_fx("cargo", "build-fail") and "test result" not in runner_fx("cargo", "build-fail")


@pytest.mark.parametrize("runner", ["go", "cargo", "jest", "vitest", "bats"])
def test_a_green_run_of_each_runner_is_not_a_red_run(tmp_path, runner):
    green = {
        "go": "ok  \texample.com/toy\t0.002s",
        "cargo": "running 1 test\ntest tests::adds ... ok\n\ntest result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s",
        "jest": "Test Suites: 1 passed, 1 total\nTests:       1 passed, 1 total\nSnapshots:   0 total",
        "vitest": " Test Files  1 passed (1)\n      Tests  1 passed (1)",
        "bats": "1..1\nok 1 adds",
    }[runner]
    r = runner_run(tmp_path, runner, green)
    assert_fails(r, "red-run")
    assert "not a red run" in r.stderr, r.stderr


def red_config(tmp_path: Path, body: str) -> dict:
    cfg = tmp_path / "orchkit.toml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(body)
    return dict(os.environ, ORCHKIT_CONFIG=str(cfg))


CUSTOM_OUT = "running suite\n[FAIL] test_lookup: expected 3, got nil\n1 failure, 0 errors"


def test_a_custom_runner_output_is_refused_without_a_red_run_pattern(tmp_path):
    r = runner_run(tmp_path, "go", CUSTOM_OUT, env=red_config(tmp_path, ""))
    assert_fails(r, "red-run")
    assert "red run needs pytest" in r.stderr, r.stderr


def test_a_project_red_run_pattern_accepts_a_custom_runners_output(tmp_path):
    env = red_config(tmp_path, '[red_run]\npattern = "^\\\\[FAIL\\\\] "\n')
    assert_passes(runner_run(tmp_path, "go", CUSTOM_OUT, env=env))
    other = red_config(tmp_path / "o", '[red_run]\npattern = "^NOT PRESENT"\n')
    r = runner_run(tmp_path / "o", "go", CUSTOM_OUT, env=other)
    assert_fails(r, "red-run")
    assert "red_run.pattern" in r.stderr, r.stderr  # the refusal names the key that did not match


def test_a_red_run_pattern_never_lets_a_built_in_profile_load_error_through(tmp_path):
    env = red_config(tmp_path, '[red_run]\npattern = "FAIL"\n')
    r = runner_run(tmp_path, "go", runner_fx("go", "build-fail"), env=env)
    assert_fails(r, "red-run")
    assert "build or load error" in r.stderr, r.stderr
    r = runner_run(tmp_path / "py", "go", red_fx("import-error-in-test"), env=env)
    assert_fails(r, "red-run")


def test_a_bad_red_run_pattern_is_a_config_error_that_names_the_key(tmp_path):
    env = red_config(tmp_path, '[red_run]\npattern = "(unclosed"\n')
    r = runner_run(tmp_path, "go", CUSTOM_OUT, env=env)
    assert r.returncode == 2, (r.returncode, r.stdout, r.stderr)
    assert "orchkit config" in r.stderr and "red_run.pattern" in r.stderr, r.stderr


def test_a_bad_red_run_pattern_is_never_read_when_a_built_in_profile_reads_the_output(tmp_path):
    env = red_config(tmp_path, '[red_run]\npattern = "(unclosed"\n')
    assert_passes(runner_run(tmp_path, "go", runner_fx("go", "assert-fail"), env=env))
    py = red_run_report(tmp_path / "py", red_fx("assert-logs-error"))
    assert_passes(run(py, "--handoff", stage_plain(tmp_path / "py", "red-run/handoff.md"), env=env))


# a pattern never accepts a load, build or setup error (these outputs carry no profile signature line) ---------

NO_SIGNATURE_LOAD_ERRORS = {
    "pytest-collection-no-header": ("go", "ERROR collecting tests/test_y.py\nImportError: cannot import name 'x'\n1 error in 0.10s"),
    "pytest-collection-and-failed": ("go", "tests/test_y.py::test_a FAILED\nERROR collecting tests/test_y.py - ImportError\n1 failed, 1 error in 0.10s"),
    "cargo-no-manifest": ("cargo", "error: could not find `Cargo.toml` in `/work` or any parent directory"),
    "jest-config": ("jest", "● Validation Error:\n\n  Module ts-jest in the transform option was not found.\n\nError: Cannot find module 'ts-jest'"),
    "vitest-no-counts": ("vitest", 'Error: Failed to resolve import "./x" from "src/a.test.ts". Does the file exist?'),
    "bats-no-plan": ("bats", "bats: /work/test/a.bats does not exist\nError: failed"),
    "go-no-module": ("go", "go: go.mod file not found in current directory or any parent directory; see 'go help modules'"),
    # one marker each, with no second marker beside it: deleting that alternative of custom_load_marker lets the line through
    "pytest-interrupted-only": ("go", "!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!"),
    "js-reason-only": ("go", "TypeError: sum is not a function"),
    "vitest-bracket-fail-only": ("go", "FAIL  src/a.test.ts [ src/a.test.ts ]"),
    "bats-does-not-exist-only": ("go", "bats: test/a.bats does not exist"),
}
LOOSE_PATTERNS = ["FAIL|[Ff]ail|[Ee]rror", "(?i)error", ".", "^(FAILED|ERROR) "]


@pytest.mark.parametrize("pattern", LOOSE_PATTERNS)
@pytest.mark.parametrize("name", sorted(NO_SIGNATURE_LOAD_ERRORS))
def test_a_loose_red_run_pattern_never_accepts_a_load_build_or_setup_error(tmp_path, pattern, name):
    runner, out = NO_SIGNATURE_LOAD_ERRORS[name]
    env = red_config(tmp_path, f"[red_run]\npattern = '{pattern}'\n")
    r = runner_run(tmp_path, runner, out, env=env)
    assert_fails(r, "red-run")
    assert "build or load error" in r.stderr, r.stderr


def test_the_shipped_example_patterns_do_not_accept_a_pytest_collection_error(tmp_path):
    import re
    import tomllib

    sample = tomllib.loads((PLUGIN / "reference" / "orchkit-config.example.toml").read_text())["red_run"]["pattern"]
    shipped = re.search(r"^# pattern = '([^']*)'", (PLUGIN / "config.toml").read_text(), re.MULTILINE).group(1)
    assert sample == shipped and "ERROR" not in sample
    runner, out = NO_SIGNATURE_LOAD_ERRORS["pytest-collection-no-header"]
    assert_fails(runner_run(tmp_path, runner, out, env=red_config(tmp_path, f"[red_run]\npattern = '{sample}'\n")), "red-run")
    # the sample still accepts the custom runner it is written for
    assert_passes(runner_run(tmp_path / "ok", "go", "running suite\n[FAIL] test_lookup: expected 3, got nil\n1 failure", env=red_config(tmp_path / "ok", f"[red_run]\npattern = '{sample}'\n")))


# a Red run that names several commands is judged command by command ---------------------------------------


def multi_run(tmp_path: Path, cmds_outs, env=None):
    """The red-run `pass-impl.md` report with one Red run line naming every command, and one Evidence block each."""
    p = red_run_report(tmp_path, "X")
    t = p.read_text().replace("`python3 -m pytest tests/test_x.py -q -rfE`", ", ".join(f"`{c}`" for c, _ in cmds_outs))
    blocks = "".join(f"```\n$ {c}\n{o}\n```\n" for c, o in cmds_outs)
    start = t.index("```\n$ python3 -m pytest tests/test_x.py")
    end = t.index("```\n$ python3 -m pytest tests/ -q")
    p.write_text(t[:start] + blocks + t[end:])
    return run(p, "--handoff", stage_plain(tmp_path, "red-run/handoff.md"), env=env)


MULTI_CASES = {
    "cargo-assert+go-build": [("cargo test", "cargo", "assert-fail"), ("go test ./...", "go", "build-fail")],
    "go-build+cargo-assert": [("go test ./...", "go", "build-fail"), ("cargo test", "cargo", "assert-fail")],
    "jest-load+cargo-assert": [("npx jest", "jest", "suite-failed-to-run"), ("cargo test", "cargo", "assert-fail")],
    "go-assert+cargo-build": [("go test ./...", "go", "assert-fail"), ("cargo test", "cargo", "build-fail")],
}


@pytest.mark.parametrize("name", sorted(MULTI_CASES))
def test_one_commands_build_error_is_refused_even_when_another_command_shows_an_assertion_failure(tmp_path, name):
    r = multi_run(tmp_path, [(cmd, runner_fx(runner, fx)) for cmd, runner, fx in MULTI_CASES[name]])
    assert_fails(r, "red-run")
    assert "build or load error" in r.stderr, r.stderr


def test_a_pytest_collection_error_in_one_of_two_pytest_commands_is_refused(tmp_path):
    r = multi_run(tmp_path, [("python3 -m pytest a", red_fx("import-error-in-test")), ("python3 -m pytest b", red_fx("assert-logs-error"))])
    assert_fails(r, "red-run")
    assert "load or collection error" in r.stderr, r.stderr


def test_two_commands_that_each_show_an_assertion_failure_are_accepted(tmp_path):
    assert_passes(multi_run(tmp_path, [("cargo test", runner_fx("cargo", "assert-fail")), ("go test ./...", runner_fx("go", "assert-fail"))]))


# the pattern is read from the main worktree, never the judged one ------------------------------------------


def linked_worktree(tmp_path: Path, judged_toml: str | None, main_toml: str | None):
    main = tmp_path / "main"
    main.mkdir()
    git(main, "init", "-q")
    (main / "a.txt").write_text("a\n")
    if main_toml is not None:
        (main / ".supespec").mkdir()
        (main / ".supespec" / "orchkit.toml").write_text(main_toml)
    git(main, "add", "-A")
    git(main, "commit", "-q", "-m", "base")
    wt = tmp_path / "judged"
    git(main, "worktree", "add", "-q", "-b", "task", str(wt))
    if judged_toml is not None:
        (wt / ".supespec").mkdir(exist_ok=True)
        (wt / ".supespec" / "orchkit.toml").write_text(judged_toml)
        git(wt, "add", "-A")
        git(wt, "commit", "-q", "-m", "executor config")
    return main, wt


def red_run_in_repo(tmp_path: Path, repo: Path, out: str):
    env = {k: v for k, v in os.environ.items() if k != "ORCHKIT_CONFIG"}
    p = red_run_report(tmp_path / "rep", out)
    p.write_text(p.read_text().replace("python3 -m pytest tests/test_x.py -q -rfE", RUNNER_CMD["go"]))
    return run(p, "--repo", repo, "--handoff", stage_plain(tmp_path / "rep", "red-run/handoff.md"), env=env, cwd=tmp_path)


def test_a_pattern_committed_only_in_the_judged_worktree_is_ignored(tmp_path):
    _main, wt = linked_worktree(tmp_path, judged_toml='[red_run]\npattern = "."\n', main_toml=None)
    r = red_run_in_repo(tmp_path, wt, "any custom runner output at all")
    assert "FAIL red-run:" in r.stderr and "red run needs pytest" in r.stderr, r.stderr


def test_a_pattern_in_the_main_worktree_is_read_when_the_judged_worktree_has_none(tmp_path):
    _main, wt = linked_worktree(tmp_path, judged_toml=None, main_toml='[red_run]\npattern = "^\\\\[FAIL\\\\] "\n')
    r = red_run_in_repo(tmp_path, wt, "[FAIL] test_lookup: expected 3, got nil")
    assert "FAIL red-run:" not in r.stderr, r.stderr


def test_the_main_worktrees_pattern_wins_over_the_judged_worktrees(tmp_path):
    _main, wt = linked_worktree(tmp_path, judged_toml='[red_run]\npattern = "."\n', main_toml='[red_run]\npattern = "^NEVER"\n')
    r = red_run_in_repo(tmp_path, wt, "anything")
    assert "FAIL red-run:" in r.stderr and "red_run.pattern" in r.stderr, r.stderr


IMPORTER_FORMS = {
    "go": r"""grep -rn '/<dir>"'""",  # a Go import names the package directory, not the file stem (branch review F5)
    "rust": r"""grep -rnE '\b(use|mod) [^;]*\b<stem>\b'""",
    "js": r'''grep -rnE "(from|import|require)[ (]*['\"][^'\"]*/<stem>(\.[jt]sx?)?['\"]"''',
}
IMPORTER_CASES = [
    ("go", 'import "example.com/toy/mailer"', True), ("go", '\t"example.com/toy/sub/mailer"', True),
    ("go", 'import "example.com/toy/mailer_two"', False),
    ("rust", "mod mailer;", True), ("rust", "use crate::mailer::send;", True), ("rust", "use crate::{a, mailer};", True),
    ("rust", "use crate::mailer_two::x;", False), ("rust", "mod mailer_two;", False),
    ("js", "import { x } from './mailer';", True), ("js", 'const x = require("../lib/mailer");', True),
    ("js", "import('./mailer.js')", True), ("js", "import './mailer'", True), ("js", "export * from '../mailer.ts'", True),
    ("js", "import { x } from './mailer_two';", False), ("js", "import x from 'mailer'", False),
    ("js", "import x from './mailer.css'", False),
]


@pytest.mark.parametrize("lang,line,hit", IMPORTER_CASES)
def test_the_go_rust_and_js_importer_greps_find_each_import_form(tmp_path, lang, line, hit):
    f = tmp_path / "t.txt"
    f.write_text(line + "\n")
    cmd = IMPORTER_FORMS[lang].replace("<stem>", "mailer").replace("<dir>", "mailer").replace("grep -rn", "grep -n")
    r = subprocess.run(["bash", "-c", f"{cmd} {f}"], capture_output=True, text=True)
    assert (r.returncode == 0) is hit, (lang, line, r.stdout, r.stderr)


def test_rule_18_and_the_red_run_docs_carry_the_language_forms():
    rules = " ".join((PLUGIN / "reference" / "planning-rules.md").read_text().split())
    rule18 = rules.split(" 18. ")[1].split(" 19. ")[0]
    for form in IMPORTER_FORMS.values():
        assert form in rule18, form
    seat = " ".join((PLUGIN / "reference" / "test-seat.md").read_text().split())
    for needle in ("`go test`", "`cargo test`", "jest", "vitest", "bats", "`[red_run] pattern`", "[build failed]", "Test suite failed to run"):
        assert needle in seat, needle
    for rel in ("reference/handoff-contract.md", "templates/report-implement.md"):
        assert "cargo" in " ".join((PLUGIN / rel).read_text().split()), rel


# pre-existing failures -----------------------------------------------------------


def test_pre_existing_failures_need_base_evidence(tmp_path):
    assert_fails(contract_check(tmp_path, "pre-existing/fail-impl.md"), "pre-existing-evidence")
    assert_passes(contract_check(tmp_path, "pre-existing/pass-impl.md"))


# scope extension and locked tests (need a real diff) -------------------------------


def contract_repo(tmp_path: Path, name: str = "crepo") -> Path:
    r = tmp_path / name
    r.mkdir()
    git(r, "init", "-q")
    for rel, body in {
        "src/a.py": "a = 1\n",
        "tests/test_locked.py": "def test_l():\n    assert 1\n",
        "tests/test_other.py": "def test_o():\n    assert 1\n",
    }.items():
        (r / rel).parent.mkdir(parents=True, exist_ok=True)
        (r / rel).write_text(body)
    git(r, "add", "-A")
    git(r, "commit", "-q", "-m", "base")
    return r


def short(repo: Path, ref: str = "HEAD") -> str:
    return git(repo, "rev-parse", "--short=10", ref).strip()


def repo_check(repo: Path, report: str, handoff: str, base: str, single: bool = False, edit=None):
    head = short(repo)
    p = stage(repo, report, BASE=base, HEAD=head, LOG=real_log(repo))
    if single:  # `Commit:` names one sha, not a range
        p.write_text(p.read_text().replace(f"{base}..{head}", head))
    h = stage_plain(repo / ".scratch", handoff)
    if edit is not None:  # rewrite the staged brief: edit(text, base) -> text
        h.write_text(edit(h.read_text(), base))
    return run(p, "--repo", repo, "--handoff", h)


def commit_change(repo: Path, change):
    base = short(repo)
    change(repo)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "work")
    return base


def edit_a_and_add_extra(r: Path):
    (r / "src/a.py").write_text("a = 2\n")
    (r / "src/extra.py").write_text("b = 1\n")


def test_scope_extension_undeclared_file_fails(tmp_path):
    r = contract_repo(tmp_path)
    base = commit_change(r, edit_a_and_add_extra)
    assert_fails(repo_check(r, "scope/fail-impl.md", "scope/handoff.md", base), "scope-extension")
    assert_passes(repo_check(r, "scope/pass-impl.md", "scope/handoff.md", base))
    assert_fails(repo_check(r, "scope/fail-impl.md", "scope/handoff.md", base, single=True), "scope-extension")
    assert_passes(repo_check(r, "scope/pass-impl.md", "scope/handoff.md", base, single=True))


def lock_modify(r: Path):
    (r / "src/a.py").write_text("a = 2\n")
    (r / "tests/test_locked.py").write_text("def test_l():\n    assert 2\n")


def lock_rename(r: Path):
    (r / "src/a.py").write_text("a = 2\n")
    git(r, "mv", "tests/test_locked.py", "tests/test_renamed.py")


def lock_delete(r: Path):
    (r / "src/a.py").write_text("a = 2\n")
    git(r, "rm", "-q", "tests/test_locked.py")


@pytest.mark.parametrize("change", [lock_modify, lock_rename, lock_delete], ids=["modify", "rename", "delete"])
def test_locked_tests_touched_fails(tmp_path, change):
    r = contract_repo(tmp_path)
    base = commit_change(r, change)
    assert_fails(repo_check(r, "locked/fail-impl.md", "locked/handoff.md", base), "locked-tests")
    # the passing case: only the unlocked file changes
    ok = contract_repo(tmp_path, "okrepo")
    ok_base = commit_change(ok, lambda repo: (repo / "src/a.py").write_text("a = 2\n"))
    assert_passes(repo_check(ok, "locked/pass-impl.md", "locked/handoff.md", ok_base))


# gate ----------------------------------------------------------------------------


def test_gate_deferred_needs_command(tmp_path):
    assert_fails(contract_check(tmp_path, "gate/fail-nocmd-impl.md"), "gate-field")
    assert_passes(contract_check(tmp_path, "gate/pass-impl.md"))


def test_bare_not_run_to_completion_fails(tmp_path):
    assert_fails(contract_check(tmp_path, "gate/fail-bare-impl.md"), "gate-field")
    # the same words are fine once the Gate line defers with a command
    assert_passes(contract_check(tmp_path, "gate/pass-impl.md"))


# attacks cover the brief ------------------------------------------------------------


def test_attacks_cover_every_item(tmp_path):
    handoff = "attacks/handoff.md"
    assert_fails(contract_check(tmp_path, "attacks/fail-review.md", handoff), "attack-coverage")
    assert_passes(contract_check(tmp_path, "attacks/pass-review.md", handoff))
    # dropping only the Review Focus attempt is enough to fail
    p = stage(tmp_path, "attacks/pass-review.md")
    text = p.read_text()
    text = "\n".join(ln for ln in text.split("\n") if not ln.startswith("| A3 |")).replace("attacks=3", "attacks=2")
    p.write_text(text)
    assert_fails(run(p, "--handoff", stage_plain(tmp_path, handoff)), "attack-coverage")


# reply cap and rulings line ----------------------------------------------------------


def reply_check(tmp_path: Path, reply_text: str, report: str = "reply/impl.md"):
    p = stage(tmp_path, report)
    rp = tmp_path / "reply.txt"
    rp.write_text(reply_text)
    return run(p, "--reply", rp)


def test_reply_cap_lines_and_chars(tmp_path):
    assert_passes(contract_check(tmp_path, "reply/impl.md", reply="reply/pass-reply.txt"))
    assert_fails(contract_check(tmp_path, "reply/impl.md", reply="reply/fail-reply.txt"), "reply-cap")
    twelve = "\n".join(f"line {i}" for i in range(12)) + "\n"
    assert_passes(reply_check(tmp_path, twelve))
    assert_fails(reply_check(tmp_path, twelve + "line 12\n"), "reply-cap")
    assert_passes(reply_check(tmp_path, "x" * 1200 + "\n"))
    assert_fails(reply_check(tmp_path, "x" * 1201 + "\n"), "reply-cap")
    # the Rulings needed line is never counted, in lines or in characters
    rulings = "Rulings needed: " + "r" * 600 + "\n"
    assert_passes(reply_check(tmp_path, twelve + rulings))
    assert_passes(reply_check(tmp_path, "x" * 1200 + "\n" + rulings))
    assert_fails(reply_check(tmp_path, twelve + "line 12\n" + rulings), "reply-cap")


def test_rulings_line_matches_report(tmp_path):
    assert_passes(contract_check(tmp_path, "rulings/impl.md", reply="rulings/pass-reply.txt"))
    assert_fails(contract_check(tmp_path, "rulings/impl.md", reply="rulings/fail-reply.txt"), "rulings-line")
    partial = stage_plain(tmp_path, "rulings/pass-reply.txt")
    partial.write_text(partial.read_text().replace("; drop the old alias", ""))
    p = stage(tmp_path, "rulings/impl.md")
    assert_fails(run(p, "--reply", partial), "rulings-line")


# --- review round: option injection, template fill-in, load errors, mutants ------------


def test_commit_option_injection_creates_no_file(tmp_path):
    r = contract_repo(tmp_path)
    base = commit_change(r, lambda repo: (repo / "src/a.py").write_text("a = 2\n"))
    victim = tmp_path / "victim.txt"
    for evil in (f"--output={victim}", f"{base}..--output={victim}", "-p", f"{short(r)} --output={victim}"):
        p = stage(r, "scope/pass-impl.md", BASE=base, HEAD=short(r), LOG=real_log(r))
        p.write_text(p.read_text().replace(f"{base}..{short(r)}", evil))
        h = stage_plain(r / ".scratch", "scope/handoff.md")
        res = run(p, "--repo", r, "--handoff", h)
        assert_fails(res, "required-headings")
        assert not victim.exists(), evil


TEMPLATES_FILL = PLUGIN / "templates"


def fill(template: str, lines: dict, evidence: str | None = None) -> str:
    """Fill a shipped template as laid out: replace each placeholder line, keep every blank line.

    `lines` maps a line prefix to its new line (None deletes it); every key must match one line."""
    out, used, in_ev = [], set(), False
    for ln in (TEMPLATES_FILL / template).read_text().split("\n"):
        if in_ev:
            if not ln.startswith("Report: "):
                continue
            in_ev = False
            out.append("")
        if evidence is not None and ln.startswith("## Evidence"):
            out += [ln, evidence]
            in_ev = True
            continue
        key = next((k for k in lines if ln.startswith(k)), None)
        if key is None:
            out.append(ln)
            continue
        used.add(key)
        if lines[key] is not None:
            out.append(lines[key])
    assert used == set(lines), f"template lines not found: {set(lines) - used}"
    return "\n".join(out)


def evidence_text(log: str, extra: str = "") -> str:
    git_pair = f"```\n$ git status --short\n(no output)\n$ git log --oneline -3\n{log}\n```"
    return git_pair + "\n```\n$ python3 -m pytest tests/ -q\n12 passed\n```\n" + extra + git_pair


def handoff_lines(worktree: str, **over) -> dict:
    d = {
        "Handoff:": "Handoff: P5 template fill",
        "Objective:": "Objective: change src/a.py",
        "Source:": "Source: docs/superpowers/specs/2026-11-17-supespec-0-6-0-design.md B3",
        "Worktree path:": f"Worktree path: {worktree}",
        "Report path:": "Report path: .scratch/p5/tpl-impl.md",
        "Project rules:": "Project rules: .supespec/project-rules.md",
        "Constraints:": "Constraints: no network\n  scratch via mktemp\n  timeout on gates",
        "TDD:": "TDD: yes",
        "Test-first:": "Test-first: yes",
        "Tests:": "Tests: locked tests/test_locked.py",
        "Mode:": None,
        "Cause:": None,
        "Base:": None,
        "Rulings:": None,
        "**Attack list:**": None,
        "- <review briefs only": None,
        "<A plan task": None,
        "Tier:": "Tier: T2 build — fixture",
        "Check command:": "Check command: `$ python3 -m pytest tests/ -q`",
        "- Create:": None,
        "- Modify:": "- Modify: `src/a.py`",
        "- Consumes:": "- Consumes: None.",
        "- Produces:": "- Produces: None.",
        "- [ ] **Step 1": "- [ ] **Step 1: Write the failing test and run it to see it fail**",
        "- [ ] **Step 2": "- [ ] **Step 2: Implement**",
    }
    d.update(over)
    return d


def test_filled_handoff_template_validates(tmp_path):
    for name, over in {
        "plain": {},
        "root-cause": {"Mode:": "Mode: root-cause", "Cause:": "Cause: the resolver reads the wrong key; `$ grep -n key r.py` prints line 3"},
        "minimal": {"Constraints:": None, "Tests:": None},
    }.items():
        p = tmp_path / name / "handoff-fill.md"
        p.parent.mkdir()
        p.write_text(fill("task-handoff.md", handoff_lines("/tmp/work", **over)))
        r = run(p, "--kind", "handoff")
        assert r.returncode == 0, (name, r.stderr)


RED_BLOCK = "```\n$ python3 -m pytest tests/test_x.py -q -rfE\n" + RED_BASE + "\n```\n"


def impl_lines(base: str, head: str, **over) -> dict:
    d = {
        "Status:": "Status: DONE_WITH_CONCERNS",
        "Handoff:": "Handoff: P5 template fill",
        "Source:": "Source: docs/superpowers/specs/2026-11-17-supespec-0-6-0-design.md B3",
        "Commit:": f"Commit: {base}..{head}",
        "Red run:": "Red run: `python3 -m pytest tests/test_x.py -q -rfE`; 2 failed; AssertionError: expected 3",
        "Pre-existing failures:": "Pre-existing failures: None.",
        "Scope extension:": "Scope extension: None.",
        "Gate:": "Gate: passed `python3 -m pytest tests/ -q`",
        "Rulings needed:": "Rulings needed: None.",
        "<at most 5 lines": "Built it.",
        "- `<repo-relative path>`": "- `src/a.py`",
        "<None., or one line per concern": "One concern.",
        "Report: ": "Report: .scratch/p5/tpl-impl.md",
    }
    d.update(over)
    return d


def test_filled_implement_template_has_every_check_active(tmp_path):
    r = contract_repo(tmp_path)

    def work(repo):
        (repo / "src/a.py").write_text("a = 2\n")
        (repo / "src/extra.py").write_text("b = 1\n")

    base = commit_change(r, work)
    head = short(r)
    log = real_log(r)
    h = r / ".scratch" / "p5" / "handoff-fill.md"
    h.parent.mkdir(parents=True)
    h.write_text(fill("task-handoff.md", handoff_lines(str(r))))

    def validate_fill(**over):
        ev = over.pop("evidence", evidence_text(log, RED_BLOCK))
        p = r / ".scratch" / "p5" / "tpl-impl.md"
        p.write_text(fill("report-implement.md", impl_lines(base, head, **over), evidence=ev))
        return run(p, "--repo", r, "--handoff", h)

    # the extra file is undeclared: with the contract lines below the blank line, this still fails
    assert_fails(validate_fill(), "scope-extension")
    ok = {"Scope extension:": "Scope extension: `src/extra.py`, a helper"}
    assert_passes(validate_fill(**ok))
    assert_fails(validate_fill(**ok, **{"Red run:": "Red run: n/a"}), "red-run")
    assert_fails(validate_fill(**ok, **{"Pre-existing failures:": "Pre-existing failures: `tests/old.py::test_x` fails"}), "pre-existing-evidence")
    assert_fails(validate_fill(**ok, **{"Gate:": "Gate: deferred-to-controller"}), "gate-field")
    base_run = "```\n$ cd /tmp/base-checkout && python3 -m pytest tests/old.py -q\nFAILED tests/old.py::test_x\n```\n"
    assert_passes(
        validate_fill(
            evidence=evidence_text(log, RED_BLOCK + base_run),
            **ok,
            **{"Pre-existing failures:": "Pre-existing failures: `tests/old.py::test_x` fails"},
        )
    )


def filled_review(rulings: str) -> str:
    lines = {
        "Status:": "Status: DONE",
        "Verdict:": "Verdict: approve",
        "Counts:": "Counts: blocking=0 minor=0 attacks=1",
        "Reviewed:": "Reviewed: abc1234 against the fixture spec",
        "<Zero findings": None,
        "| F1 |": "None.",
        "<At least one row": None,
        "| A1 |": "| A1 | an empty input is rejected | `$ python3 src/a.py /dev/null` | held |",
        "Mutants:": "Mutants: n/a",
        "Rulings needed:": f"Rulings needed: {rulings}",
        "Report: ": "Report: .scratch/p5/tpl-review.md",
    }
    return fill("report-review.md", lines, evidence=evidence_text("abc1234 add the fixture feature"))


def test_filled_review_template_validates_and_rulings_apply(tmp_path):
    p = tmp_path / ".scratch" / "p5" / "tpl-review.md"
    p.parent.mkdir(parents=True)
    p.write_text(filled_review("None."))
    assert_passes(run(p))
    p.write_text(filled_review("use the legacy flag; drop the alias"))
    no_line = tmp_path / "reply-none.txt"
    no_line.write_text("Status: DONE\nReport: .scratch/p5/tpl-review.md\n")
    assert_fails(run(p, "--reply", no_line), "rulings-line")
    with_line = tmp_path / "reply-line.txt"
    with_line.write_text("Status: DONE\nRulings needed: use the legacy flag; drop the alias\n")
    assert_passes(run(p, "--reply", with_line))


# red run: load errors in any case or spelling, and the command and count predicates ------------


RED_PASS = "Red run: `python3 -m pytest tests/test_x.py -q -rfE`; 2 failed; AssertionError: expected 3, got None"


@pytest.mark.parametrize(
    "new",
    [
        "Red run: `python3 -m pytest tests/test_x.py -q -rfE`; AssertionError: expected 3",  # a command, no count
        "Red run: 2 failed; AssertionError: expected 3",  # a count, no command
        "Red run: `python3 -m pytest tests/test_x.py -q -rfE`; 0 failed; AssertionError: expected 3",  # a zero count
    ],
)
def test_red_run_needs_command_and_a_nonzero_count(tmp_path, new):
    p = stage(tmp_path, "red-run/pass-impl.md")
    p.write_text(p.read_text().replace(RED_PASS, new))
    assert_fails(run(p, "--handoff", stage_plain(tmp_path, "red-run/handoff.md")), "red-run")


@pytest.mark.parametrize("tdd", ["TDD: YES", "tdd: yes", "- TDD: yes", "**TDD:** yes"])
def test_tdd_line_forms_all_switch_the_red_run_rule_on(tmp_path, tdd):
    h = stage_plain(tmp_path, "red-run/handoff.md")
    h.write_text(h.read_text().replace("TDD: yes", tdd))
    p = stage(tmp_path, "red-run/fail-missing-impl.md")
    assert_fails(run(p, "--handoff", h), "red-run")


def test_attack_list_item_missing_alone_fails(tmp_path):
    # drop an Attack list item's row while the Review Focus row stays
    p = stage(tmp_path, "attacks/pass-review.md")
    text = "\n".join(ln for ln in p.read_text().split("\n") if not ln.startswith("| A1 |")).replace("attacks=3", "attacks=2")
    p.write_text(text)
    r = run(p, "--handoff", stage_plain(tmp_path, "attacks/handoff.md"))
    assert_fails(r, "attack-coverage")
    assert "an empty input is rejected" in r.stderr


def test_attack_row_may_name_a_focus_by_its_label(tmp_path):
    h = stage_plain(tmp_path, "attacks/handoff.md")
    h.write_text(h.read_text().replace("Unreadable record on resume: a corrupted record must never read as no record", "Unreadable record on resume: a corrupted record must never read as no record, and then a very long tail of words follows it here"))
    p = stage(tmp_path, "attacks/pass-review.md")
    assert_passes(run(p, "--handoff", h))


def test_attack_command_cell_must_be_a_command(tmp_path):
    p = stage(tmp_path, "attacks/pass-review.md")
    p.write_text(p.read_text().replace("`$ python3 src/a.py /dev/null` | held, exit 1", "n/a | held, exit 1"))
    assert_fails(run(p), "attack-table-nonempty")


# further guards: each one kills a mutant of the rules above ------------------------------------


def test_commit_none_reads_files_touched(tmp_path):
    r = contract_repo(tmp_path)
    p = stage(r, "scope/fail-impl.md", BASE="x", HEAD="y", LOG=real_log(r))
    p.write_text(p.read_text().replace("Commit: x..y", "Commit: none"))
    h = stage_plain(r / ".scratch", "scope/handoff.md")
    assert_fails(run(p, "--repo", r, "--handoff", h), "scope-extension")  # src/extra.py is in Files touched
    q = stage(r, "scope/pass-impl.md", BASE="x", HEAD="y", LOG=real_log(r))
    q.write_text(q.read_text().replace("Commit: x..y", "Commit: none"))
    assert_passes(run(q, "--repo", r, "--handoff", h))


def test_gate_status_must_be_exact(tmp_path):
    p = stage(tmp_path, "gate/pass-impl.md")
    p.write_text(p.read_text().replace("Gate: deferred-to-controller `timeout", "Gate: deferred `timeout"))
    assert_fails(run(p), "gate-field")
    q = stage(tmp_path, "gate/pass-impl.md")
    q.write_text(q.read_text().replace("Gate: deferred-to-controller `timeout 590 python3 -m pytest tests/ -q`", "Gate: deferred-to-controller n/a"))
    assert_fails(run(q), "gate-field")


def test_reply_cap_counts_characters_normalises_crlf_and_exempts_one_rulings_line(tmp_path):
    assert_passes(reply_check(tmp_path, "é" * 1200 + "\n"))  # characters, not bytes
    assert_fails(reply_check(tmp_path, "é" * 1201 + "\n"), "reply-cap")
    twelve_crlf = "\r\n".join(f"line {i}" for i in range(12)) + "\r\n"
    assert_passes(reply_check(tmp_path, twelve_crlf))
    twelve = "\n".join(f"line {i}" for i in range(12)) + "\n"
    assert_fails(reply_check(tmp_path, twelve + "Rulings needed: a\nRulings needed: b\n"), "reply-cap")


def test_ruling_match_is_whole_words(tmp_path):
    p = stage(tmp_path, "rulings/impl.md")
    p.write_text(p.read_text().replace("keep the legacy flag; drop the old alias", "keep"))
    rp = tmp_path / "r.txt"
    rp.write_text("Status: DONE\nRulings needed: keepsake\n")
    assert_fails(run(p, "--reply", rp), "rulings-line")


def test_empty_handoff_is_an_environment_error(tmp_path):
    p = stage(tmp_path, "gate/pass-impl.md")
    h = tmp_path / "empty.md"
    h.write_text("")
    assert run(p, "--handoff", h).returncode == 2


# --- final-review fix wave: guards that were missing or fail-open ------------------------------------


def lock_other(r: Path):
    (r / "src/a.py").write_text("a = 2\n")
    (r / "tests/test_other.py").write_text("def test_o():\n    assert 2\n")


WRAPPED_LOCK = "Tests: locked tests/test_locked.py\n  tests/test_other.py"


def test_locked_list_continuation_line_is_locked(tmp_path):
    r = contract_repo(tmp_path)
    base = commit_change(r, lock_other)
    one_line = lambda t, b: t.replace("Tests: locked tests/test_locked.py", "Tests: locked tests/test_locked.py tests/test_other.py")
    wrapped = lambda t, b: t.replace("Tests: locked tests/test_locked.py", WRAPPED_LOCK)
    assert_fails(repo_check(r, "locked/pass-impl.md", "locked/handoff.md", base, edit=one_line), "locked-tests")  # the control
    assert_fails(repo_check(r, "locked/pass-impl.md", "locked/handoff.md", base, edit=wrapped), "locked-tests")
    # a handoff wrapped this way is still a valid handoff
    h = stage_plain(r / ".scratch", "locked/handoff.md")
    h.write_text(wrapped(h.read_text(), base))
    assert_passes(run(h))


@pytest.mark.parametrize(
    "line",
    [
        "- **Tests:** locked `tests/test_locked.py`",
        "**Tests:** locked tests/test_locked.py",
        "* Tests: locked tests/test_locked.py",
        "- Tests: locked tests/test_locked.py",
    ],
)
def test_locked_list_in_sdd_bullet_forms(tmp_path, line):
    r = contract_repo(tmp_path)
    base = commit_change(r, lock_modify)
    sdd = lambda t, b: t.replace("Tests: locked tests/test_locked.py", line)
    assert_fails(repo_check(r, "locked/pass-impl.md", "locked/handoff.md", base, edit=sdd), "locked-tests")


def lock_wip_then_final(r: Path):
    (r / "tests/test_locked.py").write_text("def test_l():\n    assert 2\n")
    git(r, "add", "-A")
    git(r, "commit", "-q", "-m", "WIP checkpoint")
    (r / "src/a.py").write_text("a = 2\n")


def test_locked_guard_reads_the_handoff_base_for_a_single_sha_commit(tmp_path):
    r = contract_repo(tmp_path)
    base = commit_change(r, lock_wip_then_final)
    with_base = lambda t, b: t.replace("Tests: locked", f"Base: {b}\nTests: locked")
    # a report that names only the final sha cannot hide the checkpoint commit that edited a locked test
    assert_fails(repo_check(r, "locked/pass-impl.md", "locked/handoff.md", base, single=True, edit=with_base), "locked-tests")
    # the handoff stays valid with its Base line
    h = stage_plain(r / ".scratch", "locked/handoff.md")
    h.write_text(with_base(h.read_text(), base))
    assert_passes(run(h))
    # without a Base the single sha is all the validator can see
    assert_passes(repo_check(r, "locked/pass-impl.md", "locked/handoff.md", base, single=True))


def edit_a_and_two_extras(r: Path):
    (r / "src/a.py").write_text("a = 2\n")
    (r / "src/extra.py").write_text("b = 1\n")
    (r / "src/other.py").write_text("c = 1\n")


@pytest.mark.parametrize("single", [False, True])
def test_scope_extension_names_only_the_files_it_declares(tmp_path, single):
    r = contract_repo(tmp_path)
    base = commit_change(r, edit_a_and_two_extras)  # the report declares src/extra.py only
    res = repo_check(r, "scope/pass-impl.md", "scope/handoff.md", base, single=single)
    assert_fails(res, "scope-extension")
    assert "'src/other.py'" in res.stderr and "'src/extra.py'" not in res.stderr


@pytest.mark.parametrize("single", [False, True])
def test_locked_rename_is_seen_in_both_commit_forms(tmp_path, single):
    r = contract_repo(tmp_path)
    base = commit_change(r, lock_rename)
    assert_fails(repo_check(r, "locked/fail-impl.md", "locked/handoff.md", base, single=single), "locked-tests")


def test_files_list_survives_a_wrapped_bullet(tmp_path):
    r = contract_repo(tmp_path)
    base = commit_change(r, edit_a_and_add_extra)
    wrapped = lambda t, b: t.replace("- Modify: `src/a.py:10-30`", "- Modify: `src/a.py:10-30` and a long reason that\n  wraps onto a second line\n- Create: `src/extra.py`")
    assert_passes(repo_check(r, "scope/fail-impl.md", "scope/handoff.md", base, edit=wrapped))


PRE = "pre-existing/pass-impl.md"
PRE_LINE = "Pre-existing failures: `tests/test_old.py::test_legacy` fails on BASE too"


def test_pre_existing_listed_id_must_appear_in_the_base_output(tmp_path):
    p = stage(tmp_path, PRE)
    p.write_text(p.read_text().replace(PRE_LINE, "Pre-existing failures: `tests/test_old.py::test_other` fails on BASE too"))
    r = run(p)
    assert_fails(r, "pre-existing-evidence")
    assert "does not appear in the output of the BASE run" in r.stderr


def test_pre_existing_prose_without_an_id_still_needs_a_base_run(tmp_path):
    p = stage(tmp_path, "pre-existing/fail-impl.md")
    p.write_text(p.read_text().replace("`tests/test_old.py::test_legacy` fails, not caused by this task", "a legacy test fails, not caused by this task"))
    r = run(p)
    assert_fails(r, "pre-existing-evidence")
    assert "no BASE run" in r.stderr


def attacks_handoff(tmp_path: Path, edit):
    h = stage_plain(tmp_path, "attacks/handoff.md")
    h.write_text(edit(h.read_text()))
    return h


def drop_row(tmp_path: Path, row: str) -> Path:
    p = stage(tmp_path, "attacks/pass-review.md")
    p.write_text("\n".join(ln for ln in p.read_text().split("\n") if not ln.startswith(f"| {row} |")).replace("attacks=3", "attacks=2"))
    return p


@pytest.mark.parametrize("label", ["**Attacks:**", "Attacks:", "## Attacks", "**Attacks to run:**", "**Attack list**:", "Attack list:"])
def test_attack_list_label_variants_are_all_read(tmp_path, label):
    h = attacks_handoff(tmp_path, lambda t: t.replace("**Attack list:**", label))
    assert_fails(run(drop_row(tmp_path, "A1"), "--handoff", h), "attack-coverage")
    assert_passes(run(stage(tmp_path, "attacks/pass-review.md"), "--handoff", h))


def test_loose_attack_list_checks_every_item(tmp_path):
    loose = lambda t: t.replace("- an empty input is rejected\n- a rename", "- an empty input is rejected\n\n- a rename")
    h = attacks_handoff(tmp_path, loose)
    assert_fails(run(drop_row(tmp_path, "A2"), "--handoff", h), "attack-coverage")
    h3 = attacks_handoff(tmp_path, lambda t: loose(t).replace("- an empty input", "1. an empty input").replace("- a rename", "2. a rename"))
    assert_fails(run(drop_row(tmp_path, "A2"), "--handoff", h3), "attack-coverage")
    assert_passes(run(stage(tmp_path, "attacks/pass-review.md"), "--handoff", h3))


def test_loose_review_focus_list_checks_every_item(tmp_path):
    h = attacks_handoff(tmp_path, lambda t: t.rstrip("\n") + "\n\n- a second focus item nobody logged\n")
    assert_fails(run(stage(tmp_path, "attacks/pass-review.md"), "--handoff", h), "attack-coverage")


def test_nested_sub_bullets_belong_to_their_item(tmp_path):
    nested = lambda t: t.replace("- an empty input is rejected", "- an empty input is rejected\n  - with a zero-byte file\n  - and a directory\n    - or a socket")
    h = attacks_handoff(tmp_path, nested)
    assert_passes(run(stage(tmp_path, "attacks/pass-review.md"), "--handoff", h))


SDD_REVIEWER_PROMPT = """You are reviewing one task's implementation: first whether it matches its
requirements, then whether it is well-built. This is a task-scoped gate,
not a merge review.

## What Was Requested

Read the task brief: .superpowers/sdd/task-3-brief.md

## What the Implementer Claims They Built

Read the implementer's report: .scratch/task-3/implement.md

## Diff Under Review

**Base:** abc1234
**Head:** def5678
**Diff file:** .scratch/task-3/diff.txt

## Do Not Trust the Report

Treat the implementer's report as unverified claims about the code.

## Report path

tests/fixtures/validate-report/attacks/pass-review.md
"""


def test_sdd_reviewer_prompt_without_an_attack_list_needs_only_logged_attacks(tmp_path):
    h = tmp_path / "sdd-reviewer-prompt.md"
    h.write_text(SDD_REVIEWER_PROMPT)
    assert_passes(run(stage(tmp_path, "attacks/pass-review.md"), "--handoff", h))  # never fails for the missing label
    # the reviewer's own attacks are still required: a review that logs none fails
    p = stage(tmp_path / "none", "attacks/pass-review.md")
    text = "\n".join(ln for ln in p.read_text().split("\n") if not ln.startswith("| A")).replace("attacks=3", "attacks=0")
    p.write_text(text)
    assert_fails(run(p, "--handoff", h), "attack")


def test_brief_without_a_label_keeps_review_focus_lines_checked(tmp_path):
    h = tmp_path / "sdd-reviewer-prompt.md"
    h.write_text(SDD_REVIEWER_PROMPT + "\n## Review Focus\n\n- a focus item nobody logged\n")
    assert_fails(run(stage(tmp_path, "attacks/pass-review.md"), "--handoff", h), "attack-coverage")


def test_task_handoff_review_brief_without_a_label_needs_only_logged_attacks(tmp_path):
    bare = lambda t: t.replace("**Attack list:**\n- an empty input is rejected\n- a rename of a locked path counts as touched\n", "").replace("## Review Focus\n\n- Unreadable record on resume: a corrupted record must never read as no record\n", "")
    h = attacks_handoff(tmp_path, bare)
    assert "Attack list" not in h.read_text() and "Review Focus" not in h.read_text()
    assert_passes(run(stage(tmp_path, "attacks/pass-review.md"), "--handoff", h))


@pytest.mark.parametrize("agent", ["executor-haiku", "executor-sonnet", "reviewer-sonnet"])
def test_agent_body_maps_the_sdd_report_path_onto_the_template(agent):
    body = (PLUGIN / "agents" / f"{agent}.md").read_text()
    assert "replaces the template and validate-report" not in body
    assert "run validate-report with `--handoff <prompt>`" in body


def test_handoff_template_and_contract_name_the_attack_list_and_base_fields():
    template = (TEMPLATES / "task-handoff.md").read_text()
    assert "**Attack list:**" in template and "Base: " in template
    assert "`Attack list:` block" in (PLUGIN / "reference" / "review-protocol.md").read_text()
    assert "`Base:" in (PLUGIN / "reference" / "handoff-contract.md").read_text()


def test_locked_path_in_a_root_commit_is_seen(tmp_path):
    r = contract_repo(tmp_path, "rootrepo")  # one commit: the base is the root commit itself
    res = repo_check(r, "locked/fail-impl.md", "locked/handoff.md", "0000000", single=True)
    assert_fails(res, "locked-tests")


def lock_wip_then_range_after_it(r: Path):
    lock_wip_then_final(r)


def test_base_applies_to_a_range_commit_that_starts_after_the_checkpoint(tmp_path):
    r = contract_repo(tmp_path)
    base = commit_change(r, lock_wip_then_final)
    wip = git(r, "rev-parse", "--short=10", "HEAD~1").strip()
    with_base = lambda t, b: t.replace("Tests: locked", f"Base: {b}\nTests: locked")
    head = short(r)
    p = stage(r, "locked/pass-impl.md", BASE=wip, HEAD=head, LOG=real_log(r))  # Commit: wip..head skips the WIP edit
    h = stage_plain(r / ".scratch", "locked/handoff.md")
    h.write_text(with_base(h.read_text(), base))
    assert_fails(run(p, "--repo", r, "--handoff", h), "locked-tests")
    h.write_text(stage_plain(r / ".scratch" / "x", "locked/handoff.md").read_text())
    assert_passes(run(p, "--repo", r, "--handoff", h))  # no Base: the range is all the validator sees


# two seats on one branch: Base is the end of the last validated round (operator ruling 2026-11-19) --------------


def seat_commit(r: Path, rel: str, body: str) -> str:
    (r / rel).write_text(body)
    git(r, "add", rel)
    git(r, "commit", "-q", "-m", f"edit {rel}")
    return short(r)


def seat_check(r: Path, seat: str, base: str, start: str, end: str):
    """Validate one seat's report for the round `start..end`, under a brief whose Base is `base`."""
    h = stage_plain(r / ".scratch", "locked/handoff.md")
    text = h.read_text()
    if seat == "test":  # the test seat's Files are the test file; nothing is locked yet
        text = text.replace("- Modify: `src/a.py`", "- Modify: `tests/test_locked.py`").replace("Tests: locked tests/test_locked.py\n", "")
    h.write_text(text.replace("TDD: no\n", f"TDD: no\nBase: {base}\n"))
    p = stage(r, "locked/pass-impl.md", BASE=start, HEAD=end, LOG=real_log(r))
    p.write_text(p.read_text().replace("- `src/a.py`", "- `tests/test_locked.py`" if seat == "test" else "- `src/a.py`"))
    return run(p, "--repo", r, "--handoff", h)


def test_two_seats_pass_across_a_fix_round_when_each_rounds_base_is_its_start_sha(tmp_path):
    r = contract_repo(tmp_path)
    c0 = short(r)
    t1 = seat_commit(r, "tests/test_locked.py", "def test_l():\n    assert 2\n")
    b1 = seat_commit(r, "src/a.py", "a = 2\n")
    t2 = seat_commit(r, "tests/test_locked.py", "def test_l():\n    assert 3\n")  # the test seat's fix round, after the build seat
    b2 = seat_commit(r, "src/a.py", "a = 3\n")  # the build seat's rerun against the fixed test
    assert_passes(seat_check(r, "test", c0, c0, t1))
    assert_passes(seat_check(r, "build", t1, t1, b1))
    assert_passes(seat_check(r, "test", b1, b1, t2))
    assert_passes(seat_check(r, "build", t2, t2, b2))


def test_a_stale_base_makes_each_seat_see_the_other_seats_commits(tmp_path):
    r = contract_repo(tmp_path)
    c0 = short(r)
    t1 = seat_commit(r, "tests/test_locked.py", "def test_l():\n    assert 2\n")
    b1 = seat_commit(r, "src/a.py", "a = 2\n")
    t2 = seat_commit(r, "tests/test_locked.py", "def test_l():\n    assert 3\n")
    b2 = seat_commit(r, "src/a.py", "a = 3\n")
    stale_test = seat_check(r, "test", c0, b1, t2)  # the pilot's T3: Base is still the branch start
    assert_fails(stale_test, "scope-extension")
    assert "src/a.py" in stale_test.stderr
    assert_fails(seat_check(r, "build", c0, t2, b2), "locked-tests")  # the build seat would "touch" the test seat's locked file


def test_base_is_the_end_of_the_last_validated_round_in_the_contract_template_and_routing_text():
    contract = " ".join((PLUGIN / "reference" / "handoff-contract.md").read_text().split())
    template = " ".join((TEMPLATES / "task-handoff.md").read_text().split())
    routing = " ".join((PLUGIN / "reference" / "executor-routing.md").read_text().split())
    assert "end sha of the last validated report's `Commit:` range" in contract
    for name, text in (("template", template), ("routing", routing)):
        assert "end of the last validated round" in text, name
    for name, text in (("contract", contract), ("template", template), ("routing", routing)):
        assert "HEAD when" not in text, name  # the 0.6.1 first draft: a round's start hid its predecessor's unvalidated commits
    assert "only when a round's report validates" in contract and "turn limit" in contract and "Commit: none" in contract
    assert "orchestrator fills" in contract.lower() and "`Base`" in contract


def test_a_round_that_ends_with_no_valid_report_is_still_diffed_by_the_next_validated_round(tmp_path):
    r = contract_repo(tmp_path)
    t1 = seat_commit(r, "tests/test_locked.py", "def test_l():\n    assert 2\n")  # test seat, validated
    w = seat_commit(r, "tests/test_locked.py", "def test_l():\n    assert True\n")  # build round 1: a WIP checkpoint weakens the lock, then the seat dies
    b2 = seat_commit(r, "src/a.py", "a = 2\n")  # build round 2, re-dispatched
    # the rule: Base is where the last VALIDATED round ended (t1), so the checkpoint is in this diff
    assert_fails(seat_check(r, "build", t1, w, b2), "locked-tests")
    # a Base advanced past the unvalidated round (HEAD at round 2's start) hides it: the 0.6.1 first draft
    assert_passes(seat_check(r, "build", w, w, b2))


def test_a_commit_none_round_after_a_checkpoint_does_not_advance_base(tmp_path):
    r = contract_repo(tmp_path)
    t1 = seat_commit(r, "tests/test_locked.py", "def test_l():\n    assert 2\n")
    w = seat_commit(r, "tests/test_locked.py", "def test_l():\n    assert True\n")  # the round reported `Commit: none` (Files touched only)
    nxt = seat_commit(r, "src/a.py", "a = 2\n")
    assert_fails(seat_check(r, "build", t1, w, nxt), "locked-tests")  # next Base = t1, the last validated end




def test_report_committed_inside_the_task_diff_is_in_scope(tmp_path):
    r = contract_repo(tmp_path)
    p = stage(r, "locked/pass-impl.md", BASE="x", HEAD="y", LOG="z")
    rel = p.relative_to(r).as_posix()
    base = short(r)
    (r / "src/a.py").write_text("a = 2\n")
    git(r, "add", "src/a.py")
    git(r, "add", "-f", rel)
    git(r, "commit", "-q", "-m", "work and report")
    p = stage(r, "locked/pass-impl.md", BASE=base, HEAD=short(r), LOG=real_log(r))  # the report names its own commit
    git(r, "update-index", "--assume-unchanged", rel)  # so the committed placeholder copy does not show in `git status`
    h = stage_plain(r / ".scratch", "locked/handoff.md")
    assert_passes(run(p, "--repo", r, "--handoff", h))


@pytest.mark.parametrize("bad", ["main~3", "HEAD", "xyz", "abc12"])
def test_a_base_that_is_not_a_sha_is_rejected(tmp_path, bad):
    h = stage_plain(tmp_path, "locked/handoff.md")
    h.write_text(h.read_text().replace("Tests: locked", f"Base: {bad}\nTests: locked"))
    r = run(h)
    assert_fails(r, "handoff")
    assert "Base" in r.stderr
    # as a --handoff brief too: a Base line that does not parse fails instead of falling back silently
    rep = stage(tmp_path, "locked/pass-impl.md", BASE="abc1234", HEAD="abc1234", LOG="x")
    r2 = run(rep, "--handoff", h)
    assert "Base" in r2.stderr and r2.returncode in (1, 2)


def test_none_enumerated_review_with_no_brief_attack_list_fails_attack_coverage(tmp_path):
    h = tmp_path / "sdd-reviewer-prompt.md"
    h.write_text(SDD_REVIEWER_PROMPT)
    p = stage(tmp_path, "attacks/pass-review.md")
    text = p.read_text()
    a, b = text.index("## Attacks"), text.index("Mutants:")
    p.write_text((text[:a] + "## Attacks\nAttacks: none enumerated\n\n" + text[b:]).replace("attacks=3", "attacks=0"))
    assert_passes(run(p))  # valid on its own
    assert_fails(run(p, "--handoff", h), "attack-coverage")


TRUNCATED_NEEDLE = "red run summary truncated: rerun with -rfE -vv -o addopts=\"\""
TRUNCATED_FIXTURES = ["trunc-assert-longname", "trunc-import-error", "trunc-name-error", "trunc-attribute-error"]


@pytest.mark.parametrize("name", TRUNCATED_FIXTURES)
def test_a_truncated_summary_line_is_unverifiable_never_red_or_load_error(tmp_path, name):
    # real pytest 9.1.1 output at COLUMNS=80 with `-q -rfE`: the reason is cut to `...` or dropped
    r = run_red_fixture(tmp_path, name)
    assert_fails(r, "red-run")
    assert TRUNCATED_NEEDLE in r.stderr, r.stderr
    assert "it shows a load or collection error" not in r.stderr, r.stderr


def run_red_fixture(tmp_path, name):
    return red_run_result(tmp_path, red_fx(name))


def test_truncated_fixtures_really_are_truncated_at_80_columns():
    assert red_fx("trunc-import-error").count(" - Impor...") == 1
    assert red_fx("trunc-assert-longname").split("short test summary info")[1].count(" - ") == 0


def test_vv_run_of_a_long_name_assertion_is_a_red_run(tmp_path):
    assert_passes(run_red_fixture(tmp_path, "vv-assert-longname"))


@pytest.mark.parametrize("name", ["vv-import-error", "vv-name-error", "vv-attribute-error"])
def test_vv_runs_of_long_name_load_errors_are_load_errors(tmp_path, name):
    r = run_red_fixture(tmp_path, name)
    assert_fails(r, "red-run")
    assert "it shows a load or collection error" in r.stderr and TRUNCATED_NEEDLE not in r.stderr, r.stderr


def test_a_bare_ellipsis_reason_is_truncated(tmp_path):
    out = sub_summary(red_fx("attribute-error"), "AttributeError: module 'src.a' has no attribute...", "...")
    r = red_run_result(tmp_path, out)
    assert_fails(r, "red-run")
    assert TRUNCATED_NEEDLE in r.stderr


def test_the_evidence_rule_names_rfe_vv_in_every_place_that_states_it():
    # the executor bodies moved the sentence to reference/test-seat.md and keep a pointer to it
    for rel in ("reference/test-seat.md", "reference/handoff-contract.md", "templates/report-implement.md"):
        text = " ".join((PLUGIN / rel).read_text().split())
        assert '-rfE -vv -o addopts=""' in text, rel
    for rel in ("agents/executor-sonnet.md", "agents/executor-opus.md"):
        assert "${CLAUDE_PLUGIN_ROOT}/reference/test-seat.md" in (PLUGIN / rel).read_text(), rel


FULL_FLAGS_CMD = 'python3 -m pytest tests/test_x.py -rfE -vv -o addopts=""'


def red_run_with_command(tmp_path, out, cmd):
    p = red_run_report(tmp_path, out)
    p.write_text(p.read_text().replace("python3 -m pytest tests/test_x.py -q -rfE", cmd))
    return run(p, "--handoff", stage_plain(tmp_path, "red-run/handoff.md"))


def test_a_genuine_ellipsis_message_is_red_when_the_command_carries_the_proven_flags(tmp_path):
    assert_passes(red_run_with_command(tmp_path, red_fx("genuine-ellipsis"), FULL_FLAGS_CMD))


@pytest.mark.parametrize(
    "cmd",
    [
        "python3 -m pytest tests/test_x.py -q -rfE",
        "python3 -m pytest tests/test_x.py -rfE -vv",
        "python3 -m pytest tests/test_x.py -vv -o addopts=\"\"",
        "python3 -m pytest tests/test_x.py -rfE -o addopts=\"\"",
    ],
)
def test_the_same_message_without_all_the_proven_flags_is_truncated(tmp_path, cmd):
    r = red_run_with_command(tmp_path, red_fx("genuine-ellipsis"), cmd)
    assert_fails(r, "red-run")
    assert TRUNCATED_NEEDLE in r.stderr, r.stderr


def test_ini_addopts_q_defeats_vv_but_the_addopts_override_restores_full_reasons(tmp_path):
    # real pytest 9.1.1, pytest.ini `addopts = -ra -q`, COLUMNS=80
    r = red_run_with_command(tmp_path, red_fx("addopts-q-no-override"), "python3 -m pytest tests/test_x.py -rfE -vv")
    assert_fails(r, "red-run")
    assert TRUNCATED_NEEDLE in r.stderr, r.stderr
    assert_passes(red_run_with_command(tmp_path / "ok", red_fx("addopts-q-override"), FULL_FLAGS_CMD))


@pytest.mark.parametrize("name", ["trunc-import-error", "trunc-name-error", "trunc-attribute-error"])
def test_with_the_flags_a_cut_exception_name_is_still_never_accepted(tmp_path, name):
    # the flags make a `...` genuine message text, but a cut-off exception name is not a message
    r = red_run_with_command(tmp_path, red_fx(name), FULL_FLAGS_CMD)
    assert_fails(r, "red-run")
    assert TRUNCATED_NEEDLE in r.stderr, r.stderr


# --- parallel waves: only the seat's own commits count (Commit trailer) --------------


def tagged_commit(r: Path, files: dict, trailer: str | None, msg: str = "work"):
    for rel, body in files.items():
        (r / rel).parent.mkdir(parents=True, exist_ok=True)
        (r / rel).write_text(body)
    git(r, "add", "-A")
    args = ["commit", "-q", "-m", msg]
    if trailer is not None:
        args += ["-m", trailer]
    git(r, *args)


def trailer_handoff(r: Path, base: str, trailer: bool | str = True, locked: str | None = None, files: str | None = None) -> Path:
    h = stage_plain(r / ".scratch", "scope/handoff.md")
    line = "Commit trailer: Task: T1\n" if trailer is True else (trailer + "\n" if trailer else "")
    extra = f"Base: {base}\n" + line + (f"Tests: locked {locked}\n" if locked else "")
    text = h.read_text().replace("TDD: no\n", "TDD: no\n" + extra)
    if files:
        text = text.replace("- Modify: `src/a.py:10-30`\n", "- Modify: `src/a.py:10-30`\n" + files + "\n")
    h.write_text(text)
    return h


def stage_report(r: Path, base: str) -> Path:
    return stage(r, "scope/pass-impl.md", BASE=base, HEAD=short(r), LOG=real_log(r))


def wave_repo(tmp_path: Path, sibling_trailer: str | None, sibling_file: str = "other/sib.py"):
    """base, a sibling seat's commit, then this seat's own `Task: T1` commit; returns (repo, base)."""
    r = contract_repo(tmp_path)
    base = short(r)
    tagged_commit(r, {sibling_file: "s = 1\n"}, sibling_trailer, "sibling work")
    tagged_commit(r, {"src/a.py": "a = 2\n"}, "Task: T1")
    return r, base


def test_scope_ignores_sibling_task_commits(tmp_path):
    r, base = wave_repo(tmp_path, "Task: T2")
    res = run(stage_report(r, base), "--repo", r, "--handoff", trailer_handoff(r, base))
    assert_passes(res)
    assert "scope-extension" not in res.stderr
    # the same range without a `Commit trailer:` line keeps the whole-range diff
    assert_fails(run(stage_report(r, base), "--repo", r, "--handoff", trailer_handoff(r, base, trailer=False)), "scope-extension")


def test_scope_counts_untagged_commits(tmp_path):
    r, base = wave_repo(tmp_path, None)
    res = run(stage_report(r, base), "--repo", r, "--handoff", trailer_handoff(r, base))
    assert_fails(res, "scope-extension")
    assert "other/sib.py" in res.stderr


@pytest.mark.parametrize(
    "trailer",
    ["Task:", "Task: T2\nTask: T3", "Task: two words", "Task: ???", "Task: T1,T2"],
    ids=["empty", "two-lines", "spaces", "punctuation", "comma-list"],
)
def test_scope_counts_malformed_trailer(tmp_path, trailer):
    r, base = wave_repo(tmp_path, trailer)
    res = run(stage_report(r, base), "--repo", r, "--handoff", trailer_handoff(r, base))
    assert_fails(res, "scope-extension")
    assert "other/sib.py" in res.stderr


def test_scope_merge_commit_in_range_keeps_whole_diff(tmp_path):
    r = contract_repo(tmp_path)
    base = short(r)
    git(r, "switch", "-q", "-c", "side")
    tagged_commit(r, {"other/sib.py": "s = 1\n"}, "Task: T2", "sibling work")
    git(r, "switch", "-q", "-")
    tagged_commit(r, {"src/a.py": "a = 2\n"}, "Task: T1")
    git(r, "merge", "-q", "--no-ff", "side", "-m", "merge the sibling")
    res = run(stage_report(r, base), "--repo", r, "--handoff", trailer_handoff(r, base))
    assert_fails(res, "scope-extension")
    assert "other/sib.py" in res.stderr


def test_locked_test_edit_by_own_commit_still_fails(tmp_path):
    r = contract_repo(tmp_path)
    base = short(r)
    tagged_commit(r, {"src/a.py": "a = 2\n", "tests/test_locked.py": "def test_l():\n    assert 2\n"}, "Task: T1")
    h = trailer_handoff(r, base, locked="tests/test_locked.py")
    assert_fails(run(stage_report(r, base), "--repo", r, "--handoff", h), "locked-tests")


def test_controller_commit_is_excluded(tmp_path):
    r = contract_repo(tmp_path)
    base = short(r)
    tagged_commit(r, {".superpowers/sdd/flow.md": "phase: build\n"}, "Task: controller", "flow record")
    tagged_commit(r, {"src/a.py": "a = 2\n"}, "Task: T1")
    res = run(stage_report(r, base), "--repo", r, "--handoff", trailer_handoff(r, base))
    assert_passes(res)


def test_repo_state_rerun_tolerates_later_sibling_commits(tmp_path):
    r = contract_repo(tmp_path)
    base = short(r)
    tagged_commit(r, {"src/a.py": "a = 2\n"}, "Task: T1")
    p = stage_report(r, base)
    tagged_commit(r, {"other/sib.py": "s = 1\n"}, "Task: T2", "sibling work")
    (r / "other" / "dirty.txt").write_text("wip\n")
    res = run(p, "--repo", r, "--handoff", trailer_handoff(r, base))
    assert_passes(res)
    assert "repo-state-rerun" not in res.stderr
    # an old brief (no `Commit trailer:` line) keeps the exact re-run
    assert_fails(run(p, "--repo", r, "--handoff", trailer_handoff(r, base, trailer=False)), "repo-state-rerun")


def test_repo_state_rerun_still_catches_own_drift(tmp_path):
    r = contract_repo(tmp_path)
    base = short(r)
    tagged_commit(r, {"src/a.py": "a = 2\n"}, "Task: T1")
    p = stage_report(r, base)
    (r / "src" / "a.py").write_text("a = 3\n")
    assert_fails(run(p, "--repo", r, "--handoff", trailer_handoff(r, base)), "repo-state-rerun")


def test_repo_state_rerun_rejects_a_log_that_is_not_an_ancestor(tmp_path):
    r = contract_repo(tmp_path)
    base = short(r)
    tagged_commit(r, {"src/a.py": "a = 2\n"}, "Task: T1")
    p = stage_report(r, base)
    p.write_text(p.read_text().replace(real_log(r).split()[0], "deadbee"))
    assert_fails(run(p, "--repo", r, "--handoff", trailer_handoff(r, base)), "repo-state-rerun")


def test_scope_excludes_a_well_formed_but_different_id(tmp_path):
    r, base = wave_repo(tmp_path, "Task: T2.b-1_x")
    assert_passes(run(stage_report(r, base), "--repo", r, "--handoff", trailer_handoff(r, base)))


def test_trailer_with_the_template_text_after_it_still_excludes_siblings(tmp_path):
    # the line the template tells the author to write: `Task: <id>; every commit, ... ends with this line`
    r, base = wave_repo(tmp_path, "Task: T2")
    line = "Commit trailer: Task: T1; every commit, checkpoints included, ends with this line"
    assert_passes(run(stage_report(r, base), "--repo", r, "--handoff", trailer_handoff(r, base, trailer=line)))


def own_commit_repo(tmp_path: Path):
    r = contract_repo(tmp_path)
    base = short(r)
    tagged_commit(r, {"src/a.py": "a = 2\n"}, "Task: T1")
    return r, base


def swap_log(p: Path, log: str):
    p.write_text(p.read_text().replace(real_log(p.parents[2]), log))


def swap_last_status(p: Path, status: str):
    marker = "$ git status --short\n(no output)\n"
    head, _, tail = p.read_text().rpartition(marker)
    p.write_text(head + "$ git status --short\n" + status + "\n" + tail)


def swap_first_status(p: Path, status: str):
    marker = "$ git status --short\n(no output)\n"
    p.write_text(p.read_text().replace(marker, "$ git status --short\n" + status + "\n", 1))


def test_repo_state_rerun_rejects_a_first_sha_on_another_branch(tmp_path):
    r, base = own_commit_repo(tmp_path)
    git(r, "switch", "-q", "-c", "side", base)
    tagged_commit(r, {"other/sib.py": "s = 1\n"}, "Task: T2", "side work")
    side_log = real_log(r)
    git(r, "switch", "-q", "-")
    p = stage_report(r, base)
    swap_log(p, side_log)  # a real commit, but not an ancestor of HEAD
    assert_fails(run(p, "--repo", r, "--handoff", trailer_handoff(r, base)), "repo-state-rerun")


def test_repo_state_rerun_rejects_invented_log_lines_after_a_real_first_sha(tmp_path):
    r, base = own_commit_repo(tmp_path)
    p = stage_report(r, base)
    head = real_log(r).split("\n")[0]
    swap_log(p, head + "\ndeadbee invented one\ncafef00 invented two")
    assert_fails(run(p, "--repo", r, "--handoff", trailer_handoff(r, base)), "repo-state-rerun")


def test_repo_state_rerun_ignores_a_sibling_path_in_the_last_status_block(tmp_path):
    r, base = own_commit_repo(tmp_path)
    p = stage_report(r, base)
    swap_last_status(p, "?? other/x.txt")  # a sibling's file, since committed away or removed
    swap_first_status(p, "?? other/x.txt")
    res = run(p, "--repo", r, "--handoff", trailer_handoff(r, base))
    assert_passes(res)


def test_repo_state_rerun_catches_an_untracked_new_directory_of_own_files(tmp_path):
    r, base = own_commit_repo(tmp_path)
    p = stage_report(r, base)
    (r / "src" / "newdir").mkdir()
    (r / "src" / "newdir" / "x.py").write_text("x = 1\n")
    h = trailer_handoff(r, base, files="- Create: `src/newdir/x.py`")
    assert_fails(run(p, "--repo", r, "--handoff", h), "repo-state-rerun")


def test_repo_state_rerun_catches_a_rename_out_of_an_own_path(tmp_path):
    r, base = own_commit_repo(tmp_path)
    p = stage_report(r, base)
    git(r, "mv", "src/a.py", "src/moved_elsewhere.py")
    assert_fails(run(p, "--repo", r, "--handoff", trailer_handoff(r, base)), "repo-state-rerun")


def test_repo_state_rerun_catches_a_tracked_report_edited_afterwards(tmp_path):
    r, base = own_commit_repo(tmp_path)
    p = stage_report(r, base)
    git(r, "add", str(p.relative_to(r)))
    git(r, "commit", "-q", "-m", "report", "-m", "Task: T1", "--", str(p.relative_to(r)))
    h = trailer_handoff(r, base)
    assert_passes(run(p, "--repo", r, "--handoff", h))
    p.write_text(p.read_text() + "\n")
    assert_fails(run(p, "--repo", r, "--handoff", h), "repo-state-rerun")


def test_git_state_equal_ignores_a_sibling_path_with_a_trailer(tmp_path):
    r, base = own_commit_repo(tmp_path)
    p = stage_report(r, base)
    swap_first_status(p, "?? other/dirty.txt")  # a sibling's file, gone again by the last block
    assert_passes(run(p, "--repo", r, "--handoff", trailer_handoff(r, base)))
    # no `Commit trailer:` line: the old exact comparison stays
    assert_fails(run(p, "--repo", r, "--handoff", trailer_handoff(r, base, trailer=False)), "git-state-equal")


def test_git_state_equal_still_catches_an_own_path_change_with_a_trailer(tmp_path):
    r, base = own_commit_repo(tmp_path)
    p = stage_report(r, base)
    swap_first_status(p, " M src/a.py")
    assert_fails(run(p, "--repo", r, "--handoff", trailer_handoff(r, base)), "git-state-equal")


# --- outside-root paths (T11) --------------------------------------------------


def with_line(p: Path, before: str, line: str):
    text = p.read_text()
    assert before in text
    p.write_text(text.replace(before, line + "\n\n" + before, 1))


def outside_config(tmp_path: Path, globs) -> dict:
    cfg = tmp_path / "orchkit.toml"
    cfg.write_text("[paths]\nallow_outside = [" + ", ".join(f'"{g}"' for g in globs) + "]\n")
    return dict(os.environ, ORCHKIT_CONFIG=str(cfg))


def test_outside_root_report_path_fails(repo, tmp_path):
    p = repo_review(repo)
    out = tmp_path / "elsewhere" / "fixture-r.md"
    out.parent.mkdir()
    out.write_text(p.read_text().replace("Report: reviews/fixture-r.md", f"Report: {out}"))
    r = run(out, "--repo", repo)
    assert_fails(r, "outside-root")


def test_outside_root_worktree_path_fails(repo, tmp_path):
    p = repo_review(repo)
    with_line(p, "## Attacks", f"Worktree path: {tmp_path / 'elsewhere'}")
    assert_fails(run(p, "--repo", repo), "outside-root")


def test_outside_root_work_from_dotdot_fails(repo):
    p = repo_review(repo)
    with_line(p, "## Attacks", "Work from: ../elsewhere")
    assert_fails(run(p, "--repo", repo), "outside-root")


def test_outside_root_absolute_files_touched_path_fails(repo, tmp_path):
    p = repo_review(repo)
    with_line(p, "## Attacks", f"## Files touched\n- `{tmp_path / 'elsewhere' / 'f.txt'}`")
    assert_fails(run(p, "--repo", repo), "outside-root")


def test_inside_root_paths_pass(repo):
    p = repo_review(repo)
    with_line(p, "## Attacks", f"Worktree path: {repo}\nWork from: .")
    r = run(p, "--repo", repo)
    assert "outside-root" not in r.stderr
    assert_passes(r)


def test_outside_root_path_allowed_by_config_passes(repo, tmp_path):
    p = repo_review(repo)
    ok = tmp_path / "allowed" / "wt"
    with_line(p, "## Attacks", f"Worktree path: {ok}")
    env = outside_config(tmp_path, [str(tmp_path / "allowed") + "/*"])
    r = run(p, "--repo", repo, env=env)
    assert_passes(r)
    # control: the same path with no config is refused, and a path the glob does not cover is refused
    assert_fails(run(p, "--repo", repo), "outside-root")
    with_line(p, "## Attacks", f"Work from: {tmp_path / 'other'}")
    assert_fails(run(p, "--repo", repo, env=env), "outside-root")


def test_outside_root_is_skipped_without_repo(tmp_path):
    t = build("review")
    t = t.replace("## Attacks", "Worktree path: /nowhere/at/all\n\n## Attacks", 1)
    assert "outside-root" not in check(tmp_path, t).stderr


# --- fix round 1: the glob sees only the realpath, and each guarded predicate has a killer -------------------


def work_from(p: Path, value) -> None:
    with_line(p, "## Attacks", f"Work from: {value}")


def test_outside_root_glob_does_not_match_a_dotdot_raw_value(repo, tmp_path):
    (tmp_path / "allowed").mkdir()
    (tmp_path / "secret").mkdir()
    p = repo_review(repo)
    work_from(p, f"{tmp_path}/allowed/../secret")  # the raw text sits under the glob; the realpath is <tmp>/secret
    env = outside_config(tmp_path, [str(tmp_path / "allowed") + "/*"])
    assert_fails(run(p, "--repo", repo, env=env), "outside-root")


def test_outside_root_glob_does_not_follow_a_symlink_out_of_the_allowed_dir(repo, tmp_path):
    (tmp_path / "allowed").mkdir()
    (tmp_path / "secret").mkdir()
    (tmp_path / "allowed" / "sneaky").symlink_to(tmp_path / "secret")
    p = repo_review(repo)
    work_from(p, tmp_path / "allowed" / "sneaky")
    env = outside_config(tmp_path, [str(tmp_path / "allowed") + "/*"])
    assert_fails(run(p, "--repo", repo, env=env), "outside-root")


def test_outside_root_relative_glob_does_not_approve_a_relative_escape(repo, tmp_path):
    p = repo_review(repo)
    work_from(p, "../../../../../../etc")
    env = outside_config(tmp_path, ["../*"])
    assert_fails(run(p, "--repo", repo, env=env), "outside-root")


def test_repo_rerun_ignores_own_report_for_diagnose(repo):
    def write():
        p = repo / "reviews" / "fixture-d.md"
        p.parent.mkdir(exist_ok=True)
        text = diagnose_ok("reviews/fixture-d.md").replace(LOG, real_log(repo))
        p.write_text(text)
        return p

    write()
    git(repo, "add", "reviews/fixture-d.md")
    git(repo, "commit", "-q", "-m", "add report")
    p = write()
    assert " M reviews/fixture-d.md" in git(repo, "status", "--short")
    r = run(p, "--repo", repo)
    assert_passes(r)
    assert "repo-state-rerun" not in r.stderr


def test_git_state_equal_ignores_own_report_in_the_first_block_only(tmp_path):
    t = build("review")
    i = t.index("(no output)")
    t = t[:i] + " M specs/x/reviews/fixture-one.md" + t[i + len("(no output)") :]
    assert_passes(check(tmp_path, t))


def test_git_state_equal_stays_strict_for_a_near_miss_of_the_report_path(tmp_path):
    t = build("review")
    i = t.rindex("(no output)")
    t = t[:i] + " M specs/x/reviews/fixture-one.md.bak" + t[i + len("(no output)") :]
    assert_fails(check(tmp_path, t), "git-state-equal")


def test_outside_root_sibling_directory_sharing_the_repo_prefix_fails(repo, tmp_path):
    (tmp_path / "repo-evil").mkdir()
    p = repo_review(repo)
    work_from(p, tmp_path / "repo-evil")
    assert_fails(run(p, "--repo", repo), "outside-root")


def test_outside_root_symlink_out_of_the_repo_fails_for_work_from(repo, tmp_path):
    (tmp_path / "away").mkdir()
    (repo / "link").symlink_to(tmp_path / "away")
    p = repo_review(repo)
    work_from(p, "link")
    assert_fails(run(p, "--repo", repo), "outside-root")


def test_outside_root_symlink_out_of_the_repo_fails_for_absolute_files_touched(repo, tmp_path):
    (tmp_path / "away").mkdir()
    (repo / "link").symlink_to(tmp_path / "away")
    p = repo_review(repo)
    with_line(p, "## Attacks", f"## Files touched\n- `{repo / 'link' / 'f.txt'}`")
    assert_fails(run(p, "--repo", repo), "outside-root")


def test_outside_root_symlink_out_of_the_repo_fails_for_the_report_path(repo, tmp_path):
    away = tmp_path / "away"
    away.mkdir()
    (repo / "viaLink").symlink_to(away)
    p = repo_review(repo)
    moved = away / "fixture-r.md"
    moved.write_text(p.read_text().replace("Report: reviews/fixture-r.md", "Report: viaLink/fixture-r.md"))
    assert_fails(run(repo / "viaLink" / "fixture-r.md", "--repo", repo), "outside-root")


def test_a_broken_config_with_an_outside_path_exits_2_and_without_one_passes(repo, tmp_path):
    cfg = tmp_path / "broken.toml"
    cfg.write_text("[paths\nallow_outside = \n")
    env = dict(os.environ, ORCHKIT_CONFIG=str(cfg))
    p = repo_review(repo)
    assert_passes(run(p, "--repo", repo, env=env))  # nothing outside: the config is never read
    work_from(p, tmp_path / "away")
    r = run(p, "--repo", repo, env=env)
    assert r.returncode == 2, (r.returncode, r.stdout, r.stderr)
    assert "orchkit config" in r.stderr


def test_an_allowed_absolute_report_path_passes(repo, tmp_path):
    p = repo_review(repo)
    out = tmp_path / "allowed" / "fixture-r.md"
    out.parent.mkdir()
    out.write_text(p.read_text().replace("Report: reviews/fixture-r.md", f"Report: {out}"))
    p.unlink()  # the report lives only outside the repo
    env = outside_config(tmp_path, [str(tmp_path / "allowed") + "/*"])
    r = run(out, "--repo", repo, env=env)
    assert_passes(r)
    assert_fails(run(out, "--repo", repo), "outside-root")  # control: no config, refused


def test_outside_root_tilde_work_from_is_expanded_and_fails(repo):
    p = repo_review(repo)
    work_from(p, "~/some-dir-t11")
    assert_fails(run(p, "--repo", repo), "outside-root")


# revert-proof fix reports (review B1) -----------------------------------------------------------

REVERT_CMD = "python3 -m pytest tests/test_fix.py -q -rfE"
REVERT_LINE = f"Revert check: `{REVERT_CMD}`; reverted 1 failed, AssertionError: assert None == 3; restored 0 failed"
REVERT_PASS_OUT = "12 passed in 0.03s"


def revert_handoff(tmp_path: Path, objective: str = "Fix findings of the review of the fixture feature", files=("src/a.py",)) -> Path:
    p = stage_plain(tmp_path, "red-run/handoff.md")
    text = p.read_text().replace("Objective: build the fixture feature test-first", f"Objective: {objective}", 1)
    text = text.replace("- Modify: `src/a.py`", "\n".join(f"- Modify: `{f}`" for f in files), 1)
    p.write_text(text)
    return p


def revert_report(tmp_path: Path, line: str | None = REVERT_LINE, revert_out: str | None = RED_BASE, restored_out: str | None = REVERT_PASS_OUT, status: str = "DONE") -> Path:
    """The red-run `pass-impl.md` report with a `Revert check:` line and a reverted and a restored run of REVERT_CMD."""
    p = stage(tmp_path, "red-run/pass-impl.md")
    text = p.read_text().replace("Status: DONE", f"Status: {status}", 1)
    if line is not None:
        text = text.replace("Pre-existing failures:", f"{line}\nPre-existing failures:", 1)
    extra = ""
    if revert_out is not None:
        extra += f"```\n$ {REVERT_CMD}\n{revert_out}\n```\n"
    if restored_out is not None:
        extra += f"```\n$ {REVERT_CMD}\n{restored_out}\n```\n"
    head, sep, tail = text.rpartition("```\n$ git status --short")
    p.write_text(head + extra + sep + tail)
    return p


def revert_result(tmp_path: Path, handoff: Path | None = None, **kw):
    p = revert_report(tmp_path, **kw)
    return run(p, "--handoff", handoff or revert_handoff(tmp_path))


def test_a_fix_report_with_a_revert_and_a_restored_run_passes(tmp_path):
    assert_passes(revert_result(tmp_path))


def test_a_fix_report_without_the_revert_check_field_fails(tmp_path):
    assert_fails(revert_result(tmp_path, line=None, revert_out=None, restored_out=None), "revert-check")


@pytest.mark.parametrize("name", ["import-error-in-test", "collection-error", "name-error", "attribute-error", "setup-error"])
def test_a_revert_run_that_is_a_load_or_collection_error_is_refused(tmp_path, name):
    assert_fails(revert_result(tmp_path, revert_out=red_fx(name)), "revert-check")


def test_a_revert_run_that_passes_is_refused(tmp_path):
    assert_fails(revert_result(tmp_path, revert_out=REVERT_PASS_OUT), "revert-check")


def test_a_restored_run_that_still_fails_is_refused(tmp_path):
    assert_fails(revert_result(tmp_path, restored_out=RED_BASE), "revert-check")


def test_a_restored_run_before_the_revert_run_is_refused(tmp_path):
    assert_fails(revert_result(tmp_path, revert_out=REVERT_PASS_OUT, restored_out=RED_BASE), "revert-check")


def test_a_revert_check_with_no_restored_run_is_refused(tmp_path):
    assert_fails(revert_result(tmp_path, restored_out=None), "revert-check")


def test_a_revert_check_naming_no_command_is_refused(tmp_path):
    assert_fails(revert_result(tmp_path, line="Revert check: reverted 1 failed; restored 0 failed"), "revert-check")


def test_a_revert_check_whose_command_has_no_evidence_is_refused(tmp_path):
    assert_fails(revert_result(tmp_path, line="Revert check: `python3 -m pytest tests/test_other.py -q`; reverted 1 failed; restored 0 failed"), "revert-check")


DOCS_NA = "Revert check: n/a the fix changes docs only, no test can fail"


def test_a_docs_only_fix_may_write_revert_check_na_with_a_reason(tmp_path):
    h = revert_handoff(tmp_path, files=("docs/guide.md", "plugins/supespec/reference/rule.md"))
    assert_passes(revert_result(tmp_path, handoff=h, line=DOCS_NA, revert_out=None, restored_out=None))


def test_revert_check_na_needs_a_reason(tmp_path):
    h = revert_handoff(tmp_path, files=("docs/guide.md",))
    assert_fails(revert_result(tmp_path, handoff=h, line="Revert check: n/a", revert_out=None, restored_out=None), "revert-check")


@pytest.mark.parametrize("files", [("docs/guide.md", "src/a.py"), ("src/a.py",), ("docs",), ()])
def test_revert_check_na_is_refused_when_the_files_are_not_all_docs(tmp_path, files):
    h = revert_handoff(tmp_path, files=files)
    assert_fails(revert_result(tmp_path, handoff=h, line=DOCS_NA, revert_out=None, restored_out=None), "revert-check")


def test_a_non_fix_report_needs_no_revert_check(tmp_path):
    h = revert_handoff(tmp_path, objective="build the fixture feature test-first")
    assert_passes(revert_result(tmp_path, handoff=h, line=None, revert_out=None, restored_out=None))
    assert_passes(revert_result(tmp_path, handoff=h, line=None, revert_out=RED_BASE, restored_out=RED_BASE))  # and a bad pair is not read


@pytest.mark.parametrize("status", ["BLOCKED", "NEEDS_CONTEXT"])
def test_a_refused_fix_report_needs_no_revert_check(tmp_path, status):
    p = revert_report(tmp_path, line=None, revert_out=None, restored_out=None, status=status)
    p.write_text(p.read_text().replace("## Concerns\nNone.", "## Concerns\nThe fix cannot be reverted here.", 1))
    assert_passes(run(p, "--handoff", revert_handoff(tmp_path)))


@pytest.mark.parametrize("objective", ["Fix findings", "Fix findings from review 3", "fix findings of Task 4",
                                       "Fix finding F1 of the review"])
def test_the_fix_marker_is_an_objective_starting_fix_findings(tmp_path, objective):
    assert_fails(revert_result(tmp_path, handoff=revert_handoff(tmp_path, objective=objective), line=None, revert_out=None, restored_out=None), "revert-check")


@pytest.mark.parametrize("objective", ["Add a fix for findings", "Fixing the findings", "Fix the parser",
                                       "Fix finding files recursively"])
def test_an_objective_not_starting_fix_findings_is_no_fix_round(tmp_path, objective):
    assert_passes(revert_result(tmp_path, handoff=revert_handoff(tmp_path, objective=objective), line=None, revert_out=None, restored_out=None))


# a TDD fix round runs one command red (fix reverted) and green (restored): each run is judged on its own output ----------


def same_command_report(tmp_path: Path, revert_out: str = RED_BASE, restored_out: str = REVERT_PASS_OUT) -> Path:
    """A fix report whose Red run and Revert check name one command, run once reverted and once restored."""
    p = revert_report(tmp_path, revert_out=revert_out, restored_out=restored_out)
    old = "Red run: `python3 -m pytest tests/test_x.py -q -rfE`"
    assert old in p.read_text()
    p.write_text(p.read_text().replace(old, f"Red run: `{REVERT_CMD}`", 1))
    return p


def test_a_tdd_fix_round_may_use_one_command_for_the_red_run_and_the_revert_check(tmp_path):
    assert_passes(run(same_command_report(tmp_path), "--handoff", revert_handoff(tmp_path)))


@pytest.mark.parametrize("name", ["import-error-in-test", "collection-error", "name-error"])
def test_a_same_command_revert_run_that_is_a_load_error_is_still_refused(tmp_path, name):
    r = run(same_command_report(tmp_path, revert_out=red_fx(name)), "--handoff", revert_handoff(tmp_path))
    assert_fails(r, "red-run")
    assert "FAIL revert-check" in r.stderr


def test_a_same_command_restored_run_that_still_fails_is_still_refused(tmp_path):
    assert_fails(run(same_command_report(tmp_path, restored_out=RED_BASE), "--handoff", revert_handoff(tmp_path)), "revert-check")


def test_a_red_run_command_with_a_load_error_run_and_a_green_run_is_refused(tmp_path):
    p = red_run_report(tmp_path, red_fx("import-error-in-test"))
    p.write_text(p.read_text().replace("```\n$ python3 -m pytest tests/ -q\n12 passed\n```", "```\n$ python3 -m pytest tests/test_x.py -q -rfE\n12 passed in 0.03s\n```", 1))
    assert_fails(run(p, "--handoff", stage_plain(tmp_path, "red-run/handoff.md")), "red-run")


def test_a_red_run_command_whose_only_runs_are_green_is_refused(tmp_path):
    assert_fails(red_run_result(tmp_path, REVERT_PASS_OUT), "red-run")


# the restored run needs at least one passed test ---------------------------------------------------------------------


@pytest.mark.parametrize("out", ["0 passed in 0.01s", "no tests ran in 0.01s"])
def test_a_restored_run_with_no_passing_test_is_refused(tmp_path, out):
    assert_fails(revert_result(tmp_path, restored_out=out), "revert-check")


# a runner that gives no counts: the same command run green is no red run and shows no failure (fix wave F1, F2) -------------

GO_GREEN_NO_V = "ok  \texample.com/toy\t0.004s"
PATTERN_CMD = "make check"
PATTERN_CFG = '[red_run]\npattern = "^\\\\[FAIL\\\\] "\n'
PATTERN_RED = "running suite\n[FAIL] test_lookup: expected 3, got nil\n1 failure"
PATTERN_GREEN = "running suite\n[PASS] test_lookup\n0 failures"
LOAD_ERR = "running suite\nModuleNotFoundError: No module named 'foo'"


def rerun_report(tmp_path: Path, cmd: str, red: str, green: str) -> Path:
    """A TDD report whose Red run command runs red and then green (the normal record), in the runner `cmd` names."""
    p = red_run_report(tmp_path, red)
    text = p.read_text().replace("python3 -m pytest tests/test_x.py -q -rfE", cmd)
    head, sep, tail = text.rpartition("```\n$ git status --short")
    p.write_text(head + f"```\n$ {cmd}\n{green}\n```\n" + sep + tail)
    return p


def rerun_result(tmp_path: Path, cmd: str, red: str, green: str, env=None):
    return run(rerun_report(tmp_path, cmd, red, green), "--handoff", stage_plain(tmp_path, "red-run/handoff.md"), env=env)


def pattern_env(tmp_path: Path, body: str = PATTERN_CFG) -> dict:
    return red_config(tmp_path / "cfg", body)


def test_a_go_red_run_then_the_same_command_green_without_v_passes(tmp_path):
    assert_passes(rerun_result(tmp_path, "go test ./...", runner_fx("go", "assert-fail"), GO_GREEN_NO_V))


def test_a_pattern_red_run_then_the_same_command_green_passes(tmp_path):
    assert_passes(rerun_result(tmp_path, PATTERN_CMD, PATTERN_RED, PATTERN_GREEN, env=pattern_env(tmp_path)))


@pytest.mark.parametrize("green", ["FAIL\texample.com/toy [build failed]", "ok  \texample.com/a\t0.1s\nFAIL\texample.com/b\t0.2s", "?   \texample.com/toy\t[no test files]"])
def test_a_go_rerun_that_is_not_a_clean_ok_run_is_still_refused(tmp_path, green):
    assert_fails(rerun_result(tmp_path, "go test ./...", runner_fx("go", "assert-fail"), green), "red-run")


def test_a_pattern_rerun_with_a_load_error_is_still_refused(tmp_path):
    assert_fails(rerun_result(tmp_path, PATTERN_CMD, PATTERN_RED, LOAD_ERR, env=pattern_env(tmp_path)), "red-run")


def test_a_pattern_command_with_no_red_run_at_all_is_still_refused(tmp_path):
    assert_fails(rerun_result(tmp_path, PATTERN_CMD, PATTERN_GREEN, PATTERN_GREEN, env=pattern_env(tmp_path)), "red-run")


def test_unreadable_output_is_never_green_without_a_pattern(tmp_path):
    assert_fails(rerun_result(tmp_path, PATTERN_CMD, PATTERN_RED, PATTERN_GREEN, env=pattern_env(tmp_path, "")), "red-run")


def fix_round(tmp_path: Path, cmd: str, revert_out: str, restored_out: str, env=None):
    p = revert_report(tmp_path, line=f"Revert check: `{cmd}`; reverted 1 failure; restored 0 failures", revert_out=revert_out, restored_out=restored_out)
    p.write_text(p.read_text().replace(REVERT_CMD, cmd))
    return run(p, "--handoff", revert_handoff(tmp_path), env=env)


def test_a_go_fix_round_without_v_passes(tmp_path):
    assert_passes(fix_round(tmp_path, "go test ./...", runner_fx("go", "assert-fail"), GO_GREEN_NO_V))


def test_a_pattern_fix_round_passes(tmp_path):
    assert_passes(fix_round(tmp_path, PATTERN_CMD, PATTERN_RED, PATTERN_GREEN, env=pattern_env(tmp_path)))


def test_a_go_fix_round_whose_restored_run_still_fails_is_refused(tmp_path):
    assert_fails(fix_round(tmp_path, "go test ./...", runner_fx("go", "assert-fail"), runner_fx("go", "assert-fail")), "revert-check")


def test_a_go_fix_round_whose_restored_run_shows_a_failed_package_is_refused(tmp_path):
    assert_fails(fix_round(tmp_path, "go test ./...", runner_fx("go", "assert-fail"), "ok  \texample.com/a\t0.1s\nFAIL\texample.com/b\t0.2s"), "revert-check")


def test_a_pattern_fix_round_whose_restored_run_still_matches_is_refused(tmp_path):
    assert_fails(fix_round(tmp_path, PATTERN_CMD, PATTERN_RED, PATTERN_RED, env=pattern_env(tmp_path)), "revert-check")


def test_a_pattern_fix_round_whose_restored_run_has_a_load_error_is_refused(tmp_path):
    assert_fails(fix_round(tmp_path, PATTERN_CMD, PATTERN_RED, LOAD_ERR, env=pattern_env(tmp_path)), "revert-check")


# --- --send: one command validates the report and writes the reply (operator, 2026-12-22) -----


def test_send_prints_the_reply_for_a_valid_report(tmp_path):
    r = check(tmp_path, build("review"), "--send")
    assert r.returncode == 0, r.stderr
    path = place(tmp_path, build("review"))
    lines = r.stdout.splitlines()
    assert lines[0] == path.read_text().splitlines()[0] and lines[0].startswith("Status: ")
    assert lines[1].startswith("Report: ") and len(lines) == 2


def test_send_carries_notes_and_holds_them_to_the_reply_cap(tmp_path):
    r = check(tmp_path, build("review"), "--send", "--note", "also: a second defect", "--note", "and a third")
    assert r.stdout.splitlines()[2:] == ["also: a second defect", "and a third"], r.stderr
    over = check(tmp_path, build("review"), "--send", "--note", "x" * 1200)
    assert_fails(over, "reply-cap")
    assert over.stdout == ""


def test_send_prints_no_reply_for_an_invalid_report(tmp_path):
    r = check(tmp_path, "Status: DONE\n", "--send")
    assert r.returncode == 1 and r.stdout == ""


def test_send_adds_the_reports_rulings_line(tmp_path):
    text = mutate(build("review"), "\nReport: ", "\nRulings needed: keep the cap at 12\n\nReport: ")
    r = check(tmp_path, text, "--send")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[-1] == "Rulings needed: keep the cap at 12"


def test_send_of_a_task_handoff_replies_done_with_its_path(tmp_path):
    r = check(tmp_path, build("handoff"), "--send")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[0] == "Status: DONE" and r.stdout.splitlines()[1].startswith("Report: ")


def test_send_and_reply_together_are_a_usage_error(tmp_path):
    reply = tmp_path / "reply.txt"
    reply.write_text("Status: DONE\n")
    assert check(tmp_path, build("review"), "--send", "--reply", str(reply)).returncode == 2
