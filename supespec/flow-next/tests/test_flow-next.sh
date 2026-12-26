#!/usr/bin/env bash
set -uo pipefail

# grep_drain: `grep -q` without the early exit. `producer | grep -q needle` lets grep exit on the
# first match, the producer then dies of SIGPIPE (141) and pipefail turns a correct PASS into FAIL
# (CI run 39709889495). This reads to EOF, so the producer never sees a closed pipe; the exit
# status is still grep's own, so the verdict is unchanged.
grep_drain() { command grep "$@" >/dev/null; }
# strip_say: reduces a line to its primary NEXT/ASK form so a test about the NEXT/ASK decision itself can compare it.
# The final ` | SAY model-guidance: ...` segment (and the ` | THEN append ...` that follows it on a NEXT line) is dropped, leaving the
# primary `NEXT <stage> | WHY <why>` or S1 ASK line.
# The SAY/handshake shapes have their own tests (r27-high-09.*, T094-T097).
strip_say() { sed -e 's/ | SAY model-guidance: .*$//'; }

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"
FLOW_NEXT_REAL="$REPO_ROOT/plugins/supespec/skills/flow/scripts/flow-next"
# A due model-guidance is an inline warning (0.6.3, operator-directed autonomy): the NEXT line carries it as `NEXT <stage> | WHY <why> |
# SAY model-guidance: ... | THEN append ...`, the flow never stops for it, until the stage Note records `model-guidance: shown`.
# Tests about the NEXT/ASK DECISION run flow-next through this shim, which drops the final ` | SAY ...` segment (and the THEN after it). The guidance shapes themselves, AND the plain NEXT line
# per stage family when `model-guidance: shown` is present, are asserted on the RAW script (FLOW_NEXT_REAL) in
# test_model_guidance_*, test_t61_m1_*, test_say_segment_* and test_plain_next_per_family_on_raw_script.
FLOW_NEXT_SHIM_DIR="$(mktemp -d)"
trap 'rm -rf "$FLOW_NEXT_SHIM_DIR"' EXIT
cat > "$FLOW_NEXT_SHIM_DIR/flow-next" <<'SHIM'
#!/usr/bin/env bash
set -o pipefail
# Fixtures write `plan-accepted` to mean "this plan was accepted"; the plan is usually written after the record, so the
# shim adds its hash when flow-next asks for it. The bare and changed-plan cases run FLOW_NEXT_REAL (test_fi_*).
out=$("$FLOW_NEXT_REAL" "$@"); rc=$?
case "$out" in
  *"plan approved by default (plan-accepted carries no plan sha)"*)
    sha=${out##*append plan-accepted:}; sha=${sha%% *}
    sed -i "/^| bridge |/s/plan-accepted\( *[;|]\)/plan-accepted:$sha\1/" "$2"
    out=$("$FLOW_NEXT_REAL" "$@"); rc=$? ;;
esac
[ -z "$out" ] || printf '%s\n' "$out" | sed -e 's/ | SAY model-guidance: .*$//'
exit "$rc"
SHIM
chmod +x "$FLOW_NEXT_SHIM_DIR/flow-next"
export FLOW_NEXT_REAL
FLOW_NEXT="$FLOW_NEXT_SHIM_DIR/flow-next"
# Real home, captured before any test runs: a bare 'HOME=... var=$(...)' in an earlier test leaves HOME
# rebound for the rest of the suite. The Task 13 vendor lookup reads it from here.
SUITE_START_HOME="${HOME:-}"
# No check reads the real HOME: each sees an empty scratch one (the trap above removes it). Only the vendor lookup reads SUITE_START_HOME.
export HOME="$FLOW_NEXT_SHIM_DIR/home" XDG_CONFIG_HOME="$FLOW_NEXT_SHIM_DIR/home/.config"
mkdir -p "$HOME"
# Task 12: every fixture project is made under the temp root; the ceiling at that root keeps git, and flow-next's config walk-up, from
# finding the repository (and its .supespec/orchkit.toml) that happens to hold the temp root (precedent: tests/test_doctor_runtime.py).
SUITE_TEMP_ROOT="$(cd "${TMPDIR:-/tmp}" 2>/dev/null && pwd -P)" || SUITE_TEMP_ROOT=""
[ -z "$SUITE_TEMP_ROOT" ] || export GIT_CEILING_DIRECTORIES="${GIT_CEILING_DIRECTORIES:+$GIT_CEILING_DIRECTORIES:}$SUITE_TEMP_ROOT"

# wa_artifact <record>: give a done writing-plans row with no Artifact a benign plan beside the record (0.7.0 wave A: the approval
# gate before `NEXT build` reads the plan from that row, and an unreadable plan is a fail-closed ask).
wa_artifact() {
  local rec="$1" plan; plan="$(dirname "$rec")/gate-plan.md"
  command grep -qE '^\| writing-plans \| done \|.*\| \|$' "$rec" || return 0
  printf '# Plan\n\n### Task 1: Item\n\nAdd a parser.\n' > "$plan"
  sed -i "s#^\(| writing-plans | done |.*\)| |\$#\1| $plan |#" "$rec"
}

# pa_bind <record> <plan>: for a fixture run on the raw script, put the plan's hash on the bridge row's `plan-accepted` item.
pa_bind() {
  local sha; [ -f "$2" ] || return 0; sha=$(git hash-object --no-filters -- "$2")
  sed -i "/^| bridge |/s/plan-accepted\(:[0-9a-f]*\)\{0,1\}\( *[;|]\)/plan-accepted:$sha\2/" "$1"
}

# Test counters
TESTS_RUN=0
TESTS_PASSED=0
TESTS_FAILED=0

# Helper functions
assert_pass() {
  local test_name="$1"
  TESTS_RUN=$((TESTS_RUN + 1))
  TESTS_PASSED=$((TESTS_PASSED + 1))
  echo "✓ PASS: $test_name"
}

# A bare machine cannot run the checks that need the Superpowers plugin. Only their lookup failures turn into SKIP(absent: ...) lines, and only while the thing is missing (tests/dep_guards.py re-checks).
absent_dependency() {
  case "$1" in
    "Test 8.2: vendor task-brief not found"* | "Test T61.M4.0:"*)
      [ -n "$(find "${ADAPTER_PLUGIN_CACHE_ROOT:-$SUITE_START_HOME/.claude/plugins/cache}" -type d -path '*/superpowers/*/skills/subagent-driven-development' 2>/dev/null)" ] || echo "superpowers plugin" ;;
  esac
}

assert_fail() {
  local test_name="$1" absent
  absent="$(absent_dependency "$test_name")"
  if [ -n "$absent" ]; then
    echo "⊘ SKIP(absent: $absent): $test_name"
    return 0
  fi
  TESTS_RUN=$((TESTS_RUN + 1))
  TESTS_FAILED=$((TESTS_FAILED + 1))
  echo "✗ FAIL: $test_name"
}

# Assertion helpers
assert_stdout_contains() {
  local stdout="$1"
  local expected="$2"
  local test_name="$3"

  if echo "$stdout" | grep_drain "$expected"; then
    assert_pass "$test_name"
    return 0
  else
    assert_fail "$test_name: expected to find '$expected' in stdout"
    echo "    Got: $stdout"
    return 1
  fi
}

assert_stdout_exact() {
  local stdout="$1"
  local expected="$2"
  local test_name="$3"

  if [ "$stdout" = "$expected" ]; then
    assert_pass "$test_name"
    return 0
  else
    assert_fail "$test_name"
    echo "    Expected: $expected"
    echo "    Got: $stdout"
    return 1
  fi
}

assert_stdout_empty() {
  local stdout="$1"
  local test_name="$2"

  if [ -z "$stdout" ]; then
    assert_pass "$test_name"
    return 0
  else
    assert_fail "$test_name: expected empty stdout"
    echo "    Got: $stdout"
    return 1
  fi
}

assert_exit_code() {
  local actual="$1"
  local expected="$2"
  local test_name="$3"

  if [ "$actual" -eq "$expected" ]; then
    assert_pass "$test_name"
    return 0
  else
    assert_fail "$test_name: expected exit code $expected, got $actual"
    return 1
  fi
}

# Test 1: Mechanical next step due - should output NEXT <action> | WHY <reason> to stdout
test_mechanical_next_step() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  # Create fixture feature directory
  local feature_dir="$tmpdir/specs/001-example/"
  mkdir -p "$feature_dir"

  # Create minimal spec.md and tasks.md
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Test Feature (FR-001)**: Example feature for testing.
EOF

  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

- [ ] T001
EOF

  # Create flow record file with a pending stage (mechanical next step)
  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/001-example/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | pending | | |
| specify | pending | | |
EOF

  # Run flow-next and capture stdout/stderr separately
  local stdout stderr exit_code
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null) || exit_code=$?
  stderr=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>&1 1>/dev/null) || exit_code=$?
  exit_code=${exit_code:-0}

  # Assertion 1.1: stdout contains NEXT keyword
  assert_stdout_contains "$stdout" "NEXT" "Test 1.1: stdout contains NEXT keyword"

  # Assertion 1.2: stdout contains WHY keyword
  assert_stdout_contains "$stdout" "WHY" "Test 1.2: stdout contains WHY keyword"

  # Assertion 1.3: stderr is empty on success
  if [ -z "$stderr" ]; then
    assert_pass "Test 1.3: stderr empty on success"
  else
    assert_fail "Test 1.3: expected empty stderr on success"
    echo "    Got stderr: $stderr"
  fi

  # Assertion 1.4: Exit code is 0 (success)
  assert_exit_code "$exit_code" "0" "Test 1.4: NEXT outputs exit 0"
}

# Test 2: S1 Brainstorm-to-Specify Seam - should output ASK <question> | WHY <reason> to stdout
test_s1_brainstorm_specify_seam() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  # Create fixture feature directory
  local feature_dir="$tmpdir/specs/002-example/"
  mkdir -p "$feature_dir"

  # Create minimal spec.md and tasks.md
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Test Feature (FR-002)**: Example feature for testing.
EOF

  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

- [ ] T002
EOF

  # Create flow record file with S1 seam condition:
  # Last done stage is brainstorm, first pending stage is specify
  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/002-example/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| specify | pending | | |
| clarify | pending | | |
EOF

  # Run flow-next and capture stdout/stderr separately
  local stdout stderr exit_code
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null) || exit_code=$?
  stderr=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>&1 1>/dev/null) || exit_code=$?
  exit_code=${exit_code:-0}

  # Assertion 2.1: stdout contains ASK keyword
  assert_stdout_contains "$stdout" "ASK" "Test 2.1: stdout contains ASK keyword"

  # Assertion 2.2: stdout contains WHY keyword (required for both NEXT and ASK)
  assert_stdout_contains "$stdout" "WHY" "Test 2.2: stdout contains WHY keyword"

  # Assertion 2.3: stderr is empty on success
  if [ -z "$stderr" ]; then
    assert_pass "Test 2.3: stderr empty on success"
  else
    assert_fail "Test 2.3: expected empty stderr on success"
    echo "    Got stderr: $stderr"
  fi

  # Assertion 2.4: Exit code is 0 (success)
  assert_exit_code "$exit_code" "0" "Test 2.4: ASK outputs exit 0"
}

# Test 3: Missing feature directory - should exit 1 with stderr reason, empty stdout.
# Task 61 (B1): normal mode accepts a feature-dir that does not exist yet (pre-specify and Superpowers Only flows,
# see test_t61_b1a/b1b), so the fixture is at the Sliceability and Coverage Gate (bridge done, build next), which
# reads tasks.md and the plan from the feature dir and still needs it to exist.
test_missing_feature_dir() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  # Create flow record with non-existent feature directory
  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/nonexistent/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| bridge | done | plan-accepted | |
| build | pending | | |
EOF

  # Run flow-next with nonexistent feature dir
  # Capture stdout and stderr separately
  local tmpstdout tmpstderr
  tmpstdout=$(mktemp)
  tmpstderr=$(mktemp)
  trap "rm -f $tmpstdout $tmpstderr" RETURN

  local exit_code=0
  "$FLOW_NEXT" "$tmpdir/specs/nonexistent/" "$flow_record" >$tmpstdout 2>$tmpstderr || exit_code=$?

  local stdout stderr
  stdout=$(cat "$tmpstdout")
  stderr=$(cat "$tmpstderr")

  # Assertion 3.1: Exit code is 1 (error)
  assert_exit_code "$exit_code" "1" "Test 3.1: Missing feature-dir exits 1"

  # Assertion 3.2: No NEXT on stdout
  if ! echo "$stdout" | grep_drain "NEXT"; then
    assert_pass "Test 3.2: No NEXT on stdout with missing feature-dir"
  else
    assert_fail "Test 3.2: Unexpected NEXT output when feature-dir missing"
    echo "    Got stdout: $stdout"
  fi

  # Assertion 3.3: No ASK on stdout
  if ! echo "$stdout" | grep_drain "ASK"; then
    assert_pass "Test 3.3: No ASK on stdout with missing feature-dir"
  else
    assert_fail "Test 3.3: Unexpected ASK output when feature-dir missing"
    echo "    Got stdout: $stdout"
  fi

  # Assertion 3.4: stdout is completely empty
  assert_stdout_empty "$stdout" "Test 3.4: stdout completely empty on error"

  # Assertion 3.5: stderr has one line (reason)
  local stderr_lines
  stderr_lines=$(echo "$stderr" | wc -l)
  if [ "$stderr_lines" -eq 1 ] && [ -n "$stderr" ]; then
    assert_pass "Test 3.5: stderr has exactly one line on error"
  else
    assert_fail "Test 3.5: stderr should have exactly one line on error"
    echo "    Got stderr_lines: $stderr_lines"
    echo "    Got stderr: $stderr"
  fi
}

# Test 4: No pending stage (fallback) - 0.7.0 Task 5 (#29): prints the record summary as one END line (no ASK), to stdout, not stderr
test_no_pending_stage_fallback() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  # Create fixture feature directory
  local feature_dir="$tmpdir/specs/004-example/"
  mkdir -p "$feature_dir"

  # Create minimal spec.md and tasks.md
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Test Feature (FR-004)**: Example feature for testing.
EOF

  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

- [ ] T004
EOF

  # Create flow record with all stages done (no pending, not S1 condition)
  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/004-example/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
EOF

  # Run flow-next and capture stdout/stderr separately
  local stdout stderr exit_code
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null) || exit_code=$?
  stderr=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>&1 1>/dev/null) || exit_code=$?
  exit_code=${exit_code:-0}

  # Assertion 4.1: stdout contains ASK keyword
  assert_stdout_contains "$stdout" "^END record summary (4 rows): brainstorm=done, specify=done, clarify=done, plan=done | " "Test 4.1: fallback prints the END record summary to stdout"

  # Assertion 4.2: stdout contains WHY keyword
  assert_stdout_contains "$stdout" "WHY" "Test 4.2: fallback END line has WHY"

  # Assertion 4.3: stderr is empty (ASK should go to stdout, not stderr)
  if [ -z "$stderr" ]; then
    assert_pass "Test 4.3: fallback END line goes to stdout, not stderr"
  else
    assert_fail "Test 4.3: fallback END line should go to stdout, not stderr"
    echo "    Got stderr: $stderr"
  fi

  # Assertion 4.4: Exit code is 0
  assert_exit_code "$exit_code" "0" "Test 4.4: fallback outputs exit 0"
}

# Task 10 (flow-next-C1, flow-next-C6): Stage Table reader.
# task10_run_record writes a flow record whose body is $1 under tmpdir $2, runs
# flow-next against a fixture feature dir, and sets T10_EXIT, T10_STDOUT, T10_STDERR.
task10_run_record() {
  local body="$1"
  local tmpdir="$2"
  local feature_dir="$tmpdir/specs/004-example/"
  mkdir -p "$feature_dir"
  echo "# Example Feature" > "$feature_dir/spec.md"
  echo "# Tasks" > "$feature_dir/tasks.md"

  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/004-example/
started: 2026-09-26
updated: 2026-09-26
---

EOF
  printf '%s\n' "$body" >> "$flow_record"

  T10_EXIT=0
  "$FLOW_NEXT" "$feature_dir" "$flow_record" > "$tmpdir/stdout" 2> "$tmpdir/stderr" || T10_EXIT=$?
  T10_STDOUT=$(cat "$tmpdir/stdout")
  T10_STDERR=$(cat "$tmpdir/stderr")
}

# Task 10 helper: runs the normal-mode record body $1, asserts exit 0 and that the first
# stdout line is exactly $2. $3 is the test label; $4 names the property under test.
task10_check_first_stdout_line() {
  local body="$1"
  local expected="$2"
  local label="$3"
  local property="$4"
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  task10_run_record "$body" "$tmpdir"

  assert_exit_code "$T10_EXIT" "0" "Test $label.1: fixture exits 0"

  local first_line
  first_line=$(echo "$T10_STDOUT" | head -n 1 | strip_say)
  assert_stdout_exact "$first_line" "$expected" "Test $label.2: $property"
}

# Test T10.C1-*: a stalled row (running or stopped) that is the first unfinished row (pending,
# running or stopped, in table order) is re-offered as NEXT (Stalled-Stage Resume, R-1).
test_running_stage_reoffered_as_next() {
  task10_check_first_stdout_line "| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| specify | done | | spec.md |
| plan | running | | |
| writing-plans | pending | | |" "NEXT plan | WHY this stage needs to run" "T10.C1-running" "running plan row re-offered as NEXT plan (not writing-plans)"
}

test_stopped_stage_reoffered_as_next() {
  task10_check_first_stdout_line "| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| specify | done | | spec.md |
| plan | stopped | | |
| writing-plans | pending | | |" "NEXT plan | WHY this stage needs to run" "T10.C1-stopped" "stopped plan row re-offered as NEXT plan (not writing-plans)"
}

# Test T10.C1-pending-first: the next stage is the first row, in table order, whose status is
# pending, running or stopped (spec.md resume: the first stage that is neither done nor skipped).
# A running row after a pending row does not jump the queue: the pending row is NEXT.
test_pending_row_before_running_row_is_next() {
  task10_check_first_stdout_line "| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| specify | done | | spec.md |
| plan | pending | | |
| writing-plans | running | | |" "NEXT plan | WHY this stage needs to run" "T10.C1-pending-first" "pending plan row precedes running writing-plans and is NEXT (first unfinished row in table order)"
}

# Test T10.C1-two-stalled: with two stalled rows, the first in table order is re-offered.
test_two_stalled_rows_first_in_table_order() {
  task10_check_first_stdout_line "| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| specify | done | | spec.md |
| plan | stopped | | |
| writing-plans | running | | |" "NEXT plan | WHY this stage needs to run" "T10.C1-two-stalled" "stopped plan row (first stalled, table order) re-offered over running writing-plans"
}

# Test T10.C1-seam-S1-stalled: a stopped specify right after a done brainstorm is the next stage
# and is re-offered as NEXT. The Brainstorm-to-Specify seam ASK applies to a pending specify only.
test_stalled_specify_after_brainstorm_is_next() {
  task10_check_first_stdout_line "| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| specify | stopped | | |
| clarify | pending | | |" "NEXT specify | WHY this stage needs to run" "T10.C1-seam-S1-stalled" "stopped specify after done brainstorm re-offered as NEXT, not as the S1 seam ASK"
}

# Test T10.C1-seam-S1-pending-first: a pending specify is the first unfinished row, so the
# Brainstorm-to-Specify seam ASK fires for it, even with a stopped clarify after it (rule b).
test_pending_specify_before_stalled_clarify_fires_seam() {
  task10_check_first_stdout_line "| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| specify | pending | | |
| clarify | stopped | | |" "ASK continue with Spec Kit specify or another path? | WHY Brainstorm-to-Specify Seam (S1): brainstorm complete, specify next" "T10.C1-seam-S1-pending-first" "pending specify before stopped clarify fires the S1 seam ASK (first unfinished row)"
}

# Test T58.S1-constitution-between: Full flow with constitution row between brainstorm and specify (finding I3).
test_s1_fires_pending_constitution_before_specify() {
  task10_check_first_stdout_line "| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| constitution | pending | | |
| specify | pending | | |" "ASK continue with Spec Kit specify or another path? | WHY Brainstorm-to-Specify Seam (S1): brainstorm complete, constitution, then specify, next" "T58.S1-constitution-between" "S1 ASK fires when brainstorm is done and a pending constitution precedes a pending specify"
}

# Test T58.S1-isolate-constitution: isolate and brainstorm done.
test_s1_fires_with_isolate_brainstorm_constitution() {
  task10_check_first_stdout_line "| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| isolate | done | | |
| brainstorm | done | | |
| constitution | pending | | |
| specify | pending | | |" "ASK continue with Spec Kit specify or another path? | WHY Brainstorm-to-Specify Seam (S1): brainstorm complete, constitution, then specify, next" "T58.S1-isolate-constitution" "S1 ASK fires with isolate and brainstorm done, constitution then specify pending"
}

# Test T58.S1-constitution-done (pinning): no re-ask once constitution is done.
test_s1_no_reask_constitution_done() {
  task10_check_first_stdout_line "| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| constitution | done | | |
| specify | pending | | |" "NEXT specify | WHY this stage needs to run" "T58.S1-constitution-done" "constitution done: last done row is constitution, NEXT specify with no re-ask"
}

# Test T58.S1-constitution-running (pinning).
test_s1_constitution_running_is_next() {
  task10_check_first_stdout_line "| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| constitution | running | | |
| specify | pending | | |" "NEXT constitution | WHY this stage needs to run" "T58.S1-constitution-running" "running constitution re-offered as NEXT, not the S1 ASK"
}

# Test T58.S1-constitution-stopped (pinning).
test_s1_constitution_stopped_is_next() {
  task10_check_first_stdout_line "| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| constitution | stopped | | |
| specify | pending | | |" "NEXT constitution | WHY this stage needs to run" "T58.S1-constitution-stopped" "stopped constitution re-offered as NEXT, not the S1 ASK"
}

# Test T58.S1-brainstorm-skipped (pinning).
test_s1_brainstorm_skipped_constitution_next() {
  task10_check_first_stdout_line "| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | skipped | operator chose to skip | |
| constitution | pending | | |
| specify | pending | | |" "NEXT constitution | WHY this stage needs to run" "T58.S1-brainstorm-skipped" "brainstorm skipped, constitution pending: NEXT constitution, no S1 ASK"
}

# Test T58.S1-guard-no-specify-row: the guard (a specify row must exist); mutant-proved.
test_s1_guard_other_flow_without_specify_row() {
  task10_check_first_stdout_line "| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| constitution | pending | | |
| writing-plans | pending | | |" "NEXT constitution | WHY this stage needs to run" "T58.S1-guard-no-specify-row" "Other flow with no specify row: NEXT constitution, no spurious S1 ASK"
}

# Test T10.C1-seam-S3c-stalled: a stopped build right after a done bridge still runs the
# Sliceability and Coverage Gate (a precondition, not an operator choice). With the gate passing,
# NEXT build carries the gate's WHY.
test_stalled_build_after_bridge_runs_gate() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/006-example/"
  mkdir -p "$feature_dir"
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature
- **Test Feature (FR-006)**: Example feature for testing.
EOF
  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks
- [ ] T060
- [ ] T061
- [ ] T062
EOF
  cat > "$feature_dir/006-example-sdd-plan.md" << 'EOF'
# Plan
## Task 1 (T060)
Some content for task 1.
## Task 2 (T061)
Some content for task 2.
### Task 3 (T062)
Some content for task 3.
EOF

  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/006-example/
started: 2026-09-26
updated: 2026-09-26
---
| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| bridge | done | plan-accepted | |
| build | stopped | | |
EOF

  local stdout exit_code=0
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null) || exit_code=$?
  assert_exit_code "$exit_code" "0" "Test T10.C1-seam-S3c-stalled.1: stopped build after done bridge exits 0"

  local first_line expected_prefix
  first_line=$(echo "$stdout" | head -n 1)
  expected_prefix="NEXT build | WHY Sliceability and Coverage Gate passed (K="
  if [[ "$first_line" == "$expected_prefix"* ]]; then
    assert_pass "Test T10.C1-seam-S3c-stalled.2: stopped build runs the Sliceability gate (NEXT carries the gate WHY)"
  else
    assert_fail "Test T10.C1-seam-S3c-stalled.2: stopped build runs the Sliceability gate (NEXT carries the gate WHY)"
    echo "    Expected prefix: $expected_prefix"
    echo "    Got: $first_line"
  fi
}

# Test T10.C6-missing: a record with no Stage Table is an error (exit 1, stderr names the
# Stage Table, nothing on stdout), not "no pending stage found" (flow-next-C6).
test_missing_stage_table_is_error() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  task10_run_record "# Flow record

Prose only. This record has no Stage Table." "$tmpdir"

  assert_exit_code "$T10_EXIT" "1" "Test T10.C6-missing.1: missing Stage Table exits 1"
  assert_stdout_empty "$T10_STDOUT" "Test T10.C6-missing.2: missing Stage Table prints nothing on stdout"
  if [[ "$T10_STDERR" == *"Stage Table"* ]]; then
    assert_pass "Test T10.C6-missing.3: missing Stage Table reason on stderr names the Stage Table"
  else
    assert_fail "Test T10.C6-missing.3: missing Stage Table reason on stderr names the Stage Table"
    echo "    Got stderr: $T10_STDERR"
  fi
}

# Test T10.C6-column-aligned: a column-aligned (padded) Stage Table header is an error (exit 1,
# stderr names the Stage Table, nothing on stdout), not "no pending stage found" (flow-next-C6).
test_column_aligned_stage_table_is_error() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  task10_run_record "| Stage         | Status  | Note | Artifact |
| ------------- | ------- | ---- | -------- |
| specify       | done    |      | spec.md  |
| plan          | pending |      |          |" "$tmpdir"

  assert_exit_code "$T10_EXIT" "1" "Test T10.C6-column-aligned.1: column-aligned Stage Table exits 1"
  assert_stdout_empty "$T10_STDOUT" "Test T10.C6-column-aligned.2: column-aligned Stage Table prints nothing on stdout"
  if [[ "$T10_STDERR" == *"Stage Table"* ]]; then
    assert_pass "Test T10.C6-column-aligned.3: column-aligned Stage Table reason on stderr names the Stage Table"
  else
    assert_fail "Test T10.C6-column-aligned.3: column-aligned Stage Table reason on stderr names the Stage Table"
    echo "    Got stderr: $T10_STDERR"
  fi
}

# Test T10.C6-non-normal: the Stage Table error is normal-mode only. A record with no Stage
# Table behaves exactly as before in --plan-check (exit 0, four PLAN-CHECK lines, empty stderr)
# and in --measure-rerun (exit 1, go-back message on stderr, empty stdout). Baselines captured
# from the unmodified script before the fix.
test_non_normal_modes_stage_table_unchanged() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  # Inline fixture: plan_check_setup_feature is defined later in this file, so it is not
  # available when this case runs from the middle of the runner.
  local feature_dir="$tmpdir/specs/960-example/"
  mkdir -p "$feature_dir"
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Some requirement (FR-960)**: example text.
EOF
  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

- [ ] T960
EOF

  local plan_file="$tmpdir/plan.md"
  cat > "$plan_file" << 'EOF'
### Task 1: Something (FR-960)

No failing test: administrative task.
EOF

  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/960-example/
started: 2026-09-26
updated: 2026-09-26
---

Prose only. This record has no Stage Table.
EOF

  local stdout exit_code=0
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check "$plan_file" 2>"$tmpdir/pc-stderr") || exit_code=$?
  local pc_stderr
  pc_stderr=$(cat "$tmpdir/pc-stderr")
  local expected_plan_check="PLAN-CHECK-C1 Task 1 EXEMPT | WHY No failing test: administrative task.
PLAN-CHECK-C2 Task 1 PASS | WHY task cites existing id FR-960
PLAN-CHECK-C4 Task 1 FAIL | WHY missing **Files:** and **Interfaces:** (absent, or no content under the marker)
PLAN-CHECK-C5 PASS | WHY 1 task numbers are unique and contiguous from 1
PLAN-CHECK-C7 PASS | WHY no non-Task heading between Task headings
PLAN-CHECK-C8 FAIL | WHY no Traceability heading before Task 1
PLAN-CHECK-C9 PASS | WHY no heading after the last task
PLAN-CHECK-C10 PASS | WHY no content after a closing rule in the last task
PLAN-CHECK-C1 SUMMARY 0 pass, 0 fail, 1 exempt
PLAN-CHECK-C2 SUMMARY 1 pass, 0 fail
PLAN-CHECK-C4 SUMMARY 0 pass, 1 fail"

  assert_exit_code "$exit_code" "0" "Test T10.C6-non-normal.1: --plan-check on a record with no Stage Table exits 0 (unchanged)"
  assert_stdout_exact "$stdout" "$expected_plan_check" "Test T10.C6-non-normal.2: --plan-check output unchanged (no Stage Table error in plan-check)"
  assert_stdout_empty "$pc_stderr" "Test T10.C6-non-normal.3: --plan-check on a record with no Stage Table writes nothing to stderr"

  exit_code=0
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --measure-rerun 2>"$tmpdir/mr-stderr") || exit_code=$?
  local mr_stderr
  mr_stderr=$(cat "$tmpdir/mr-stderr")

  assert_exit_code "$exit_code" "1" "Test T10.C6-non-normal.4: --measure-rerun on a record with no Stage Table exits 1 (unchanged)"
  assert_stdout_empty "$stdout" "Test T10.C6-non-normal.5: --measure-rerun prints nothing on stdout (unchanged)"
  assert_stdout_exact "$mr_stderr" "--measure-rerun: no open go-back cycle (go_back_target absent)" "Test T10.C6-non-normal.6: --measure-rerun stderr is the go-back message, not the Stage Table error (unchanged)"
}

# Test 5: grep -c idiom behavior documentation and flow-next guard
test_grep_c_idiom_behavior() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  # Create fixture file with zero matches for the pattern
  local fixture_file="$tmpdir/fixture.txt"
  cat > "$fixture_file" << 'EOF'
some content
without the pattern
to match
EOF

  # Test 5.1: Document buggy idiom behavior (should produce 2-line value)
  local buggy_count
  buggy_count=$(grep -c "zzz_nonexistent" "$fixture_file" 2>/dev/null || echo 0)

  # Check if buggy count is two lines (the documented defect)
  local buggy_lines
  buggy_lines=$(echo "$buggy_count" | wc -l)

  if [ "$buggy_lines" -eq 2 ]; then
    assert_pass "Test 5.1: documented: buggy idiom produces 2-line value"
  else
    assert_fail "Test 5.1: buggy idiom should produce 2 lines in this environment, got $buggy_lines lines"
  fi

  # Test 5.2: Document fixed idiom behavior (should produce single-line "0")
  local fixed_count
  fixed_count=$(grep -c "zzz_nonexistent" "$fixture_file" 2>/dev/null) || fixed_count=0

  # Check if fixed count is exactly one line with value "0"
  if [ "$fixed_count" = "0" ]; then
    assert_pass "Test 5.2: documented: fixed idiom captures single-line '0'"
  else
    assert_fail "Test 5.2: fixed idiom should capture '0', got '$fixed_count'"
  fi

  # Test 5.3: Document that fixed value passes integer comparison without error
  local comparison_exit=0
  if [ "$fixed_count" -gt 0 ] 2>/dev/null; then
    comparison_exit=$?
  else
    comparison_exit=$?
  fi

  # If comparison_exit is 1, it means comparison is false (correct behavior)
  # If comparison_exit is 2+, it means integer expression error
  if [ "$comparison_exit" -eq 1 ]; then
    assert_pass "Test 5.3: documented: fixed value passes [ \$COUNT -gt 0 ] as false (no error)"
  else
    assert_fail "Test 5.3: fixed value should pass [ \$COUNT -gt 0 ] as false, got exit $comparison_exit"
  fi

  # Test 5.4: Document fixed value is exactly "0"
  local value_check
  if echo -n "$fixed_count" | grep_drain -x "0"; then
    assert_pass "Test 5.4: documented: fixed value is exactly '0'"
  else
    assert_fail "Test 5.4: fixed value should be exactly '0', got '$fixed_count'"
  fi
}

# Helper function: check grep -c guard on a script path
# Returns 0 (pass) if script is clean, non-zero (fail) if violations found
check_grep_c_guard() {
  local script_path="$1"
  local has_violation=0

  # Check 1: script must not contain "|| echo 0" in any grep -c context
  if grep -q "grep -c.*|| echo 0" "$script_path" 2>/dev/null; then
    has_violation=1
  fi

  # Check 2: every grep -c capture must use gated form VAR=$(grep -c ...) || VAR=0
  local grep_c_count
  grep_c_count=$(grep -c "grep -c" "$script_path" 2>/dev/null) || grep_c_count=0

  if [ "$grep_c_count" -gt 0 ]; then
    local gated_count
    gated_count=$(grep -c "=\$(grep -c.*2>/dev/null) || " "$script_path" 2>/dev/null) || gated_count=0

    if [ "$gated_count" -ne "$grep_c_count" ]; then
      has_violation=1
    fi
  fi

  return $has_violation
}

# Test 5.5: Guard over real flow-next script - must not contain problematic patterns
test_flow_next_grep_c_guard_real_script() {
  local script_to_check="$FLOW_NEXT_REAL"

  # Run the guard function on real script
  if check_grep_c_guard "$script_to_check"; then
    assert_pass "Test 5.5: flow-next passes grep -c guard (no buggy patterns, all captures gated)"
  else
    assert_fail "Test 5.5: flow-next fails grep -c guard"
  fi
}

# Test 5.6: Guard rejects script with buggy idiom injected - self-contained mutant
test_flow_next_grep_c_guard_scratch_mutant() {
  local tmpfile
  tmpfile=$(mktemp)
  trap "rm -f $tmpfile" RETURN

  # Create a copy of flow-next with a buggy grep -c line injected
  cp "$FLOW_NEXT_REAL" "$tmpfile"
  cat >> "$tmpfile" << 'EOF'

# Injected buggy idiom for guard testing
n=$(grep -c "unused" "$0" 2>/dev/null || echo 0)
EOF

  # Run the guard function on the mutant
  if check_grep_c_guard "$tmpfile"; then
    assert_fail "Test 5.6: guard should reject mutant with buggy '|| echo 0' idiom, but passed"
  else
    assert_pass "Test 5.6: guard correctly rejects mutant with buggy '|| echo 0' idiom"
  fi
}

# Test 6: Gate pass path - flow-next outputs NEXT build with K value (T010)
test_gate_pass_path() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  # Create fixture feature directory
  local feature_dir="$tmpdir/specs/006-example/"
  mkdir -p "$feature_dir"

  # Create spec.md and tasks.md with matching task IDs
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Test Feature (FR-006)**: Example feature for testing.
EOF

  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

- [ ] T060
- [ ] T061
- [ ] T062
EOF

  # Create plan file with task headings matching the task IDs
  local plan_file="$feature_dir/006-example-sdd-plan.md"
  cat > "$plan_file" << 'EOF'
# Plan

## Task 1 (T060)
Some content for task 1.

## Task 2 (T061)
Some content for task 2.

### Task 3 (T062)
Some content for task 3.

## Task 4
Some content for task 4 without ID.

## Task 5
Some content for task 5 without ID.
EOF

  # Create flow record that triggers the gate (bridge done, build pending)
  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/006-example/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| bridge | done | plan-accepted | |
| build | pending | | |
EOF

  # Run flow-next
  local stdout stderr exit_code
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null) || exit_code=$?
  stderr=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>&1 1>/dev/null) || exit_code=$?
  exit_code=${exit_code:-0}

  # Assertion 6.1: gate should output NEXT build | WHY Sliceability and Coverage Gate passed (K=<n>)
  if echo "$stdout" | grep_drain "NEXT build"; then
    assert_pass "Test 6.1: flow-next gate outputs NEXT build (property under test)"
  else
    assert_fail "Test 6.1: flow-next gate should output NEXT build with gate result, got: $stdout"
  fi

  # Assertion 6.2: gate should include K=<n> in the output
  if echo "$stdout" | grep_drain "K=[0-9]"; then
    assert_pass "Test 6.2: flow-next gate includes K=<n> value (property under test)"
  else
    assert_fail "Test 6.2: flow-next gate should output K=<n> but got: $stdout"
  fi
}

# Test 6.3: Fence-blocking - task headings inside code blocks excluded from count (T010)
test_fence_blocking_in_gate() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
 
  # Create fixture feature directory
  local feature_dir="$tmpdir/specs/063-example/"
  mkdir -p "$feature_dir"

  # Create spec.md and tasks.md
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Test Feature (FR-063)**: Example feature for testing.
EOF

  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

- [ ] T630
- [ ] T631
EOF

  # Create plan file with task heading inside and outside code fences
  # Should count Task 1 and Task 3, NOT Task 2 (which is inside fence)
  local plan_file="$feature_dir/063-example-sdd-plan.md"
  cat > "$plan_file" << 'EOF'
# Plan

## Task 1 (T630)
Some content outside fence.

```bash
## Task 2 (T631)
This task heading is inside a code fence and should NOT be counted.
```

## Task 3 (T631)
Another heading outside fence.
EOF

  # Create flow record that triggers the gate
  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/063-example/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| bridge | done | plan-accepted | |
| build | pending | | |
EOF

  # Run flow-next
  local stdout stderr exit_code
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null) || exit_code=$?
  stderr=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>&1 1>/dev/null) || exit_code=$?
  exit_code=${exit_code:-0}

  # Assertion 6.3: K should be 2 (excluding fenced heading), reported in stdout (property under test)
  if echo "$stdout" | grep_drain "K=2"; then
    assert_pass "Test 6.3: flow-next gate correctly excludes fenced heading (K=2, not K=3) (property under test)"
  else
    assert_fail "Test 6.3: flow-next gate should report K=2 (excluding fenced Task 2), got: $stdout"
  fi
}

# Test 6.4: Checked IDs are not extra - heading naming a checked task ID should PASS the gate (T012)
test_checked_ids_not_extra() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
 
  # Create fixture feature directory
  local feature_dir="$tmpdir/specs/064-example/"
  mkdir -p "$feature_dir"

  # Create spec.md
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Test Feature (FR-064)**: Example feature for testing.
EOF

  # Create tasks.md with T640 CHECKED (already done)
  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

- [ ] T641
- [x] T640
EOF

  # Create plan file with T640 (checked task) named in heading
  # T641 is open and named, T640 is checked but named - this should PASS
  local plan_file="$feature_dir/064-example-sdd-plan.md"
  cat > "$plan_file" << 'EOF'
# Plan

## Task 1 (T641)
Content for open task.

## Task 2 (T640)
Content for checked task - this should not be flagged as extra.
EOF

  # Create flow record that triggers the gate
  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/064-example/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| bridge | done | plan-accepted | |
| build | pending | | |
EOF

  # Run flow-next
  local stdout stderr exit_code
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null) || exit_code=$?
  stderr=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>&1 1>/dev/null) || exit_code=$?
  exit_code=${exit_code:-0}

  # Assertion 6.4: gate should PASS when a checked task ID is named in a heading (property under test)
  if echo "$stdout" | grep_drain "NEXT build"; then
    assert_pass "Test 6.4: flow-next gate passes when heading names checked task ID (property under test)"
  else
    assert_fail "Test 6.4: flow-next gate should pass with checked ID in heading, got: $stdout"
  fi

  # Assertion 6.4b: gate should report K=2
  if echo "$stdout" | grep_drain "K=2"; then
    assert_pass "Test 6.4b: flow-next gate reports K=2"
  else
    assert_fail "Test 6.4b: flow-next gate should report K=2, got: $stdout"
  fi
}

# Test 7: Gate FAIL path - missing and extra task IDs (T012)
test_gate_fail_missing_extra() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
 
  # Create fixture feature directory
  local feature_dir="$tmpdir/specs/007-example/"
  mkdir -p "$feature_dir"

  # Create spec.md
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Test Feature (FR-007)**: Example feature for testing.
EOF

  # Create tasks.md with T070 open (not in any heading) and T071 open
  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

- [ ] T070
- [ ] T071
EOF

  # Create plan file with T071 named in heading but NOT T070, and T099 named (not in tasks.md)
  # T099 is the "extra" ID - it exists in plan but not in tasks.md at all
  local plan_file="$feature_dir/007-example-sdd-plan.md"
  cat > "$plan_file" << 'EOF'
# Plan

## Task 1 (T071)
Content for task 1.

## Task 2 (T099)
Content for task 2 (not in tasks.md at all).

## Task 3
Another task without ID.
EOF

  # Create flow record that triggers the gate
  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/007-example/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| bridge | done | plan-accepted; auto-decision: gate-failed = re-run the bridge once (fixture: the one retry was already taken) | |
| build | pending | | |
EOF

  # Run flow-next
  local stdout stderr exit_code
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null) || exit_code=$?
  stderr=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>&1 1>/dev/null) || exit_code=$?
  exit_code=${exit_code:-0}

  # Assertion 7.1: should output ASK with gate failure message (property under test)
  if echo "$stdout" | grep_drain "ASK Sliceability and Coverage Gate failed:"; then
    assert_pass "Test 7.1: flow-next gate fails and outputs ASK (property under test)"
  else
    assert_fail "Test 7.1: flow-next gate should fail with ASK, got: $stdout"
  fi

  # Assertion 7.2: should include the options line
  if echo "$stdout" | grep_drain "re-run bridge | edit plan | proceed anyway | stop"; then
    assert_pass "Test 7.2: flow-next gate failure includes all options (property under test)"
  else
    assert_fail "Test 7.2: flow-next gate failure should list options, got: $stdout"
  fi

  # Assertion 7.3: should report missing ID (T070 is open but not named in any heading) (property under test)
  if echo "$stdout" | grep_drain "missing:.*T070"; then
    assert_pass "Test 7.3: flow-next gate reports missing T070 by name (property under test)"
  else
    assert_fail "Test 7.3: flow-next gate should report missing T070, got: $stdout"
  fi

  # Assertion 7.4: should report extra ID (T099 is named in heading but not in tasks.md) (property under test)
  if echo "$stdout" | grep_drain "extra:.*T099"; then
    assert_pass "Test 7.4: flow-next gate reports extra T099 by name (property under test)"
  else
    assert_fail "Test 7.4: flow-next gate should report extra T099, got: $stdout"
  fi
}

# Test 7.5: Gate FAIL path - K=0 (no task headings counted)
test_gate_fail_k_zero() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
 
  # Create fixture feature directory
  local feature_dir="$tmpdir/specs/075-example/"
  mkdir -p "$feature_dir"

  # Create spec.md and tasks.md
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Test Feature (FR-075)**: Example feature for testing.
EOF

  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

- [ ] T750
EOF

  # Create plan file with NO task headings (inside fences or malformed)
  local plan_file="$feature_dir/075-example-sdd-plan.md"
  cat > "$plan_file" << 'EOF'
# Plan

Some content without any task headings.

```bash
## Task 1
Task inside fence, not counted.
```

## TaskX
Malformed heading (no space before Task).

## NotATask
Not a task heading.
EOF

  # Create flow record that triggers the gate
  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/075-example/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| bridge | done | plan-accepted; auto-decision: gate-failed = re-run the bridge once (fixture: the one retry was already taken) | |
| build | pending | | |
EOF

  # Run flow-next
  local stdout stderr exit_code
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null) || exit_code=$?
  stderr=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>&1 1>/dev/null) || exit_code=$?
  exit_code=${exit_code:-0}

  # Assertion 7.5: gate should fail when K=0 (property under test)
  if echo "$stdout" | grep_drain "ASK Sliceability and Coverage Gate failed:"; then
    assert_pass "Test 7.5: flow-next gate fails when K=0 (property under test)"
  else
    assert_fail "Test 7.5: flow-next gate should fail when K=0, got: $stdout"
  fi

  # Assertion 7.6: should report K=0 (property under test)
  if echo "$stdout" | grep_drain "K=0"; then
    assert_pass "Test 7.6: flow-next gate reports K=0 (property under test)"
  else
    assert_fail "Test 7.6: flow-next gate should report K=0, got: $stdout"
  fi
}

# ---------------------------------------------------------------------------
# Task 11 (flow-next-C2, flow-next-C3): the Sliceability and Coverage Gate fails closed.
# Helper: build a fixture feature dir with a plan and a flow record whose Stage Table body is
# passed as $3 (rows after the header). Prints nothing; sets T11_FEATURE_DIR / T11_RECORD.
# ---------------------------------------------------------------------------
t11_make_fixture() {
  local tmpdir="$1" plan_body="$2" rows="$3"
  T11_FEATURE_DIR="$tmpdir/specs/006-example/"
  mkdir -p "$T11_FEATURE_DIR"
  printf '%s\n' "$plan_body" > "$T11_FEATURE_DIR/006-example-sdd-plan.md"
  T11_RECORD="$tmpdir/flow-record.md"
  {
    cat << 'HDR'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/006-example/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
HDR
    printf '%s\n' "$rows"
  } > "$T11_RECORD"
}

T11_ROWS_PLAIN='| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| bridge | done | plan-accepted | |
| build | pending | | |'
# The same rows with the gate-failed retry (0.7.0 Task 4, #27) already taken: a gate failure on them is the second occurrence,
# so it prints the ASK. The tests that pin the failure ASK itself run on these; the first occurrence is in test_g2_gate_*.
T11_ROWS_RETRIED='| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| bridge | done | plan-accepted; auto-decision: gate-failed = re-run the bridge once (fixture: the one retry was already taken) | |
| build | pending | | |'

# Run flow-next on the current T11 fixture; sets t11_out (stdout) and t11_rc (exit code).
t11_run() {
  t11_rc=0
  t11_out=$("$FLOW_NEXT" "$T11_FEATURE_DIR" "$T11_RECORD" 2>/dev/null) || t11_rc=$?
}

# Assert the gate-failure ASK: exit 0, line 1 starts with the gate ASK, WHY contains $2, and
# no NEXT line is printed. $1 is the test name.
t11_assert_gate_ask() {
  local name="$1" why="$2"
  local first gate_kind="failed"
  # 0.7.0 Task 4: a gate that could not be evaluated (unreadable plan or tasks.md, no task lines) has its own ask prefix.
  case "$why" in "not evaluated"*) gate_kind="not evaluated" ;; esac
  first=$(printf '%s\n' "$t11_out" | sed -n '1p' | strip_say)
  if [ "$t11_rc" = "0" ] \
     && [[ "$first" == "ASK Sliceability and Coverage Gate $gate_kind: re-run bridge | edit plan | proceed anyway | stop? | WHY "* ]] \
     && [[ "$first" == *"$why"* ]] \
     && ! printf '%s\n' "$t11_out" | grep_drain '^NEXT '; then
    assert_pass "$name"
  else
    assert_fail "$name"
    echo "    Expected gate ASK containing: $why (exit 0, no NEXT line)"
    echo "    Got (exit $t11_rc): $t11_out"
  fi
}

# Assert the gate-failure output is exactly ONE stdout line (flow-next-C2). t11_assert_gate_ask
# inspects only line 1, so a second gate line printed after the ASK would pass it unseen.
t11_assert_one_stdout_line() {
  local name="$1" line_count=0
  if [ -n "$t11_out" ]; then
    line_count=$(printf '%s\n' "$t11_out" | wc -l | tr -d ' ')
  fi
  if [ "$line_count" = "1" ]; then
    assert_pass "$name"
  else
    assert_fail "$name"
    echo "    Expected exactly 1 stdout line, got $line_count: $t11_out"
  fi
}

T11_PLAN_NOIDS='# Plan

## Task 1
Some content with no task ID.'

# Test T11.C2-absent: tasks.md missing -> gate failure ASK, not NEXT build (flow-next-C2).
# The control (same plan, tasks.md present with every task checked) passes, so the failure
# is attributable to the missing tasks.md and to nothing in the plan.
test_gate_tasks_md_absent_fails_closed() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
  t11_make_fixture "$tmpdir" "$T11_PLAN_NOIDS" "$T11_ROWS_PLAIN"
  t11_run
  t11_assert_gate_ask "Test T11.C2-absent.1: absent tasks.md gives the gate-failure ASK naming tasks.md" \
    "not evaluated: unreadable ${T11_FEATURE_DIR#"$tmpdir"/}tasks.md"

  printf '# Tasks\n- [x] T001 done\n' > "$T11_FEATURE_DIR/tasks.md"
  t11_run
  assert_stdout_contains "$t11_out" "^NEXT build | WHY Sliceability and Coverage Gate passed (K=1)" \
    "Test T11.C2-absent.2: control, same plan with a readable all-checked tasks.md passes the gate"
}

# Test T11.C2-unreadable: tasks.md present but unreadable (chmod 000) -> gate failure ASK.
# Skipped when the process can still read a mode-000 file (root).
test_gate_tasks_md_unreadable_fails_closed() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "chmod 644 $tmpdir/specs/006-example/tasks.md 2>/dev/null; rm -rf $tmpdir" RETURN
  t11_make_fixture "$tmpdir" "$T11_PLAN_NOIDS" "$T11_ROWS_PLAIN"
  printf '# Tasks\n- [ ] T001 open\n' > "$T11_FEATURE_DIR/tasks.md"
  chmod 000 "$T11_FEATURE_DIR/tasks.md"
  if [ -r "$T11_FEATURE_DIR/tasks.md" ]; then
    echo "⊘ SKIP: Test T11.C2-unreadable: mode-000 file is still readable by this user"
    TESTS_RUN=$((TESTS_RUN + 1))
    return
  fi
  t11_run
  t11_assert_gate_ask "Test T11.C2-unreadable.1: unreadable tasks.md gives the gate-failure ASK naming tasks.md" \
    "not evaluated: unreadable ${T11_FEATURE_DIR#"$tmpdir"/}tasks.md"
  t11_assert_one_stdout_line "Test T11.C2-unreadable.1b: unreadable tasks.md gives exactly one stdout line (no gate line after the ASK)"
  chmod 644 "$T11_FEATURE_DIR/tasks.md"
  t11_run
  assert_stdout_contains "$t11_out" "^NEXT bridge | WHY gate-failed proceeds with re-run the bridge once .*gate failed with K=1, missing: T001" \
    "Test T11.C2-unreadable.2: control, same file made readable is evaluated normally (missing: T001; the first failure re-runs the bridge once)"
}

# Test T11.C2-empty: tasks.md empty, or readable but with no task lines -> gate failure ASK.
test_gate_tasks_md_no_task_lines_fails_closed() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
  t11_make_fixture "$tmpdir" "$T11_PLAN_NOIDS" "$T11_ROWS_PLAIN"
  : > "$T11_FEATURE_DIR/tasks.md"
  t11_run
  t11_assert_gate_ask "Test T11.C2-empty.1: zero-byte tasks.md gives the gate-failure ASK (no task lines)" \
    "not evaluated: no task lines in ${T11_FEATURE_DIR#"$tmpdir"/}tasks.md"
  t11_assert_one_stdout_line "Test T11.C2-empty.1b: zero-byte tasks.md gives exactly one stdout line (no gate line after the ASK)"

  printf '# Tasks\n\nJust prose, no checklist lines. T001 mentioned inline.\n' > "$T11_FEATURE_DIR/tasks.md"
  t11_run
  t11_assert_gate_ask "Test T11.C2-empty.2: tasks.md of prose only gives the gate-failure ASK (no task lines)" \
    "not evaluated: no task lines in ${T11_FEATURE_DIR#"$tmpdir"/}tasks.md"
  t11_assert_one_stdout_line "Test T11.C2-empty.2b: tasks.md of prose only gives exactly one stdout line (no gate line after the ASK)"

  printf '# Tasks\n- [x] T001 done\n' > "$T11_FEATURE_DIR/tasks.md"
  t11_run
  assert_stdout_contains "$t11_out" "^NEXT build | WHY Sliceability and Coverage Gate passed (K=1)" \
    "Test T11.C2-empty.3: control, one checked task line is a task line and the gate evaluates normally"
}

# Test r27-high-13 (redo): the Plan Review Question is answered by the explicit `plan-accepted` token in the bridge row
# Note, not by commit state. The gate runs first; only a PASSED gate without the token gives the plan-review ASK.
test_plan_review_gated_on_plan_accepted_marker() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
  t11_make_fixture "$tmpdir" "$T11_PLAN_NOIDS" "$T11_ROWS_RETRIED"
  sed -i 's#^| bridge | done | plan-accepted; #| bridge | done | #' "$T11_RECORD"   # start without the marker (the gate-failed retry token stays: a failure is the second occurrence)
  git -C "$tmpdir" init -q 2>/dev/null
  git -C "$tmpdir" config user.email t@t; git -C "$tmpdir" config user.name t
  printf '# Tasks\n- [ ] T001 open\n' > "$T11_FEATURE_DIR/tasks.md"
  git -C "$tmpdir" add specs/006-example/tasks.md
  git -C "$tmpdir" commit -q -m base 2>/dev/null
  local review="NEXT build | WHY Sliceability and Coverage Gate passed (K=1); plan approved by default (plan not yet accepted), nothing to ask: show the plan summary with its assumptions and costs, commit, then append plan-accepted:"
  # (a) gate-failing plan, untracked, no marker: the gate ASK, never NEXT build
  t11_run
  assert_stdout_contains "$t11_out" "^ASK Sliceability and Coverage Gate failed: .*missing: T001" \
    "Test r27-high-13.a: gate-failing untracked plan gives the gate ASK, not NEXT build"
  # (b) gate passes (T001 checked), plan untracked, no marker: approved by default, naming the token to record
  printf '# Tasks\n- [x] T001 done\n' > "$T11_FEATURE_DIR/tasks.md"
  t11_run
  review="$review$(git hash-object --no-filters -- "$T11_FEATURE_DIR/006-example-sdd-plan.md") to the bridge row Note"
  assert_stdout_exact "$t11_out" "$review" "Test r27-high-13.b: gate-passing untracked plan without the marker builds with no question and K in the WHY"
  # (c) same plan committed, still no marker (B2 in-place edit case)
  git -C "$tmpdir" add specs/006-example/006-example-sdd-plan.md specs/006-example/tasks.md
  git -C "$tmpdir" commit -q -m plan 2>/dev/null
  t11_run
  assert_stdout_exact "$t11_out" "$review" "Test r27-high-13.c: committed plan without the marker still builds with no question"
  # (d) marker present (joined with another Note): NEXT build as before
  sed -i 's#^| bridge | done | auto-decision#| bridge | done | model-guidance: shown; plan-accepted; auto-decision#' "$T11_RECORD"
  t11_run
  assert_stdout_contains "$t11_out" "^NEXT build | WHY Sliceability and Coverage Gate passed (K=1)" \
    "Test r27-high-13.d: marker present gives NEXT build"
  # (e) marker present, plan edited afterwards: the token no longer matches, so the summary is shown again
  printf '\nedit\n' >> "$T11_FEATURE_DIR/006-example-sdd-plan.md"
  t11_run
  assert_stdout_contains "$t11_out" "^NEXT build | .*plan approved by default (plan changed after acceptance (accepted " \
    "Test r27-high-13.e: marker present and plan modified later shows the summary again, with no question"
}

# Test r27-high-13 hardening (review R1): `plan-accepted` counts only as a whole `;`-delimited token of the bridge
# row Note. Spoof Notes that merely contain the text must still give the plan-review ASK; the exact token counts
# wherever it sits in the Note.
test_plan_accepted_token_is_matched_exactly() {
  local tmpdir note
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
  t11_make_fixture "$tmpdir" "$T11_PLAN_NOIDS" "$T11_ROWS_RETRIED"
  printf '# Tasks\n- [x] T001 done\n' > "$T11_FEATURE_DIR/tasks.md"
  local spoof
  for spoof in "not-plan-accepted" "awaiting plan-accepted" "plan-accepted removed before B2 edit; re-review pending" "xplan-accepted" "plan-accepted-no"; do
    sed -i "s#^| bridge | done | .* | |\$#| bridge | done | $spoof | |#" "$T11_RECORD"
    t11_run
    assert_stdout_contains "$t11_out" "^NEXT build | .*plan approved by default (plan not yet accepted)" \
      "Test r27-high-13.R1.spoof: Note '$spoof' does not count as plan-accepted"
  done
  local good
  for good in "plan-accepted" "model-guidance: shown; plan-accepted" "plan-accepted; model-guidance: shown" "a; plan-accepted ; b"; do
    sed -i "s#^| bridge | done | .* | |\$#| bridge | done | $good | |#" "$T11_RECORD"
    t11_run
    case "$t11_out" in
      *"approved by default"*) assert_fail "Test r27-high-13.R1.exact: Note '$good' was not counted: $t11_out" ;;
      "NEXT build | WHY Sliceability and Coverage Gate passed"*) assert_pass "Test r27-high-13.R1.exact: Note '$good' counts as plan-accepted" ;;
      *) assert_fail "Test r27-high-13.R1.exact: Note '$good': $t11_out" ;;
    esac
  done
}

# Test r27-high-09 (0.6.3: model guidance is an inline warning, never a stop): where a NEXT line was due it carries
# `NEXT <stage> | WHY <why> | SAY <text> | THEN append \`model-guidance: shown\` to the <stage> row Note`, one line, exit 0, until the stage's
# Note carries `model-guidance: shown`; then the plain NEXT line comes back. The S1 ASK keeps a final ` | SAY <text>` segment.
test_say_segment_single_line_at_each_trigger() {
  local FLOW_NEXT="$FLOW_NEXT_REAL"  # raw script: these tests assert the guidance shapes
  local tmpdir; tmpdir=$(mktemp -d); trap "rm -rf $tmpdir" RETURN
  local fd="$tmpdir/specs/970-say/"; mkdir -p "$fd"
  local fr="$tmpdir/fr.md" out rc lines
  say_rec() { # $1 flow, $2 rows
    { printf '%s\n' '---' 'status: active' "flow: $1" 'isolation: worktree' 'worktree_path: ""' 'feature_dir: specs/970-say/' 'started: 2026-10-22' 'updated: 2026-10-22' '---' '' '| Stage | Status | Note | Artifact |' '|-------|--------|------|----------|'; printf '%s\n' "$2"; } > "$fr"; wa_artifact "$fr"
  }
  # $1 name, $2 kind: gask (NEXT with an inline SAY warning, no ASK) | seg (ASK with one final SAY segment) | plain (NEXT/ASK, no SAY at all), $3 stage for hand
  say_check() {
    pa_bind "$fr" "$fd/970-say-sdd-plan.md"
    rc=0; out=$("$FLOW_NEXT" "$fd" "$fr" 2>/dev/null) || rc=$?
    lines=$(printf '%s\n' "$out" | wc -l | tr -d ' ')
    local ok=0
    [ "$rc" = "0" ] && [ "$lines" = "1" ] || ok=1
    case "$2" in
      gask) case "$out" in "NEXT $3 | WHY "*" | SAY model-guidance: "*" | THEN append \`model-guidance: shown\` to the $3 row Note") : ;; *) ok=1 ;; esac
            case "$out" in ASK*|*"ASK model-guidance"*|*"continue on this model"*|*"I will switch models first"*|*"stop?"*) ok=1 ;; esac
            [ "$(printf '%s' "$out" | grep -o ' | SAY model-guidance: ' | wc -l | tr -d ' ')" = "1" ] || ok=1 ;;
      seg)  [ "$(printf '%s' "$out" | grep -o ' | SAY model-guidance: ' | wc -l | tr -d ' ')" = "1" ] || ok=1
            printf '%s' "$out" | grep -q -- '^ASK .* | SAY model-guidance: [^|]*$' || ok=1 ;;
      plain) case "$out" in NEXT\ *|ASK\ *) : ;; *) ok=1 ;; esac
             case "$out" in *"SAY "*|"ASK model-guidance:"*) ok=1 ;; esac ;;
    esac
    if [ "$ok" = "0" ]; then assert_pass "$1"; else assert_fail "$1 (rc $rc, lines $lines): $out"; fi
  }
  say_rec Full '| brainstorm | pending | | |
| specify | pending | | |'
  say_check "Test r27-high-09.1: design point gives the NEXT line with an inline SAY warning, one line, exit 0" gask brainstorm
  say_rec Full '| brainstorm | pending | model-guidance: shown | |
| specify | pending | | |'
  say_check "Test r27-high-09.2: design point with model-guidance: shown gives the plain NEXT line, no SAY" plain
  say_rec Full '| brainstorm | done | | |
| specify | pending | | |
| clarify | pending | | |'
  say_check "Test r27-high-09.3: S1 ASK keeps exactly one final SAY segment on a single line" seg
  say_rec Full '| brainstorm | done | model-guidance: shown | |
| specify | pending | | |
| clarify | pending | | |'
  say_check "Test r27-high-09.4: S1 ASK with model-guidance: shown carries no SAY segment" plain
  say_rec "Superpowers Only" '| brainstorm | done | | |
| writing-plans | done | | |
| build | pending | | |'
  say_check "Test r27-high-09.5: generic build point gives the NEXT line with an inline SAY warning, one line, exit 0" gask build
  say_rec "Superpowers Only" '| brainstorm | done | | |
| writing-plans | done | | |
| build | pending | model-guidance: shown | |'
  say_check "Test r27-high-09.6: build point with model-guidance: shown gives the plain NEXT build line" plain
  printf '# Plan\n\n## Task 1\nNo id.\n' > "$fd/970-say-sdd-plan.md"; printf '# Tasks\n- [x] T001 done\n' > "$fd/tasks.md"
  say_rec Full '| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| bridge | done | plan-accepted | |
| build | pending | | |'
  say_check "Test r27-high-09.7: gate-pass build point (after plan-accepted) gives the NEXT line with an inline SAY warning" gask build
  case "$out" in *"WHY Sliceability and Coverage Gate passed (K=1)"*) assert_pass "Test r27-high-09.7b: the inline guidance keeps the gate summary (K=1)" ;; *) assert_fail "Test r27-high-09.7b: gate summary lost: $out" ;; esac
  say_rec Full '| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| bridge | done | plan-accepted | |
| build | pending | model-guidance: shown | |'
  say_check "Test r27-high-09.8: gate-pass build point with model-guidance: shown gives the plain NEXT build line" plain
  say_rec Full '| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| bridge | done | | |
| build | pending | | |'
  say_check "Test r27-high-09.9: before plan-accepted the build line comes at once, with the inline SAY warning" gask build
  case "$out" in "NEXT build | "*"plan approved by default"*"| SAY "*) assert_pass "Test r27-high-09.9b: the WHY names the default approval" ;; *) assert_fail "Test r27-high-09.9b: no default approval: $out" ;; esac
}

# Per stage family, the REAL script (not the shim) with `model-guidance: shown` present prints the plain NEXT/ASK line, exactly.
test_plain_next_per_family_on_raw_script() {
  local tmpdir; tmpdir=$(mktemp -d); trap "rm -rf $tmpdir" RETURN
  local FLOW_NEXT="$FLOW_NEXT_REAL"
  local fd="$tmpdir/specs/971-plain/"; mkdir -p "$fd"
  local fr="$tmpdir/fr.md" out
  plain_rec() { { printf '%s\n' '---' 'status: active' "flow: $1" 'isolation: worktree' 'worktree_path: ""' 'feature_dir: specs/971-plain/' 'started: 2026-10-22' 'updated: 2026-10-22' '---' '' '| Stage | Status | Note | Artifact |' '|-------|--------|------|----------|'; printf '%s\n' "$2"; } > "$fr"; wa_artifact "$fr"; }
  plain_exp() { pa_bind "$fr" "$fd/971-plain-sdd-plan.md"; out=$("$FLOW_NEXT" "$fd" "$fr" 2>/dev/null); assert_stdout_exact "$out" "$2" "$1"; }
  plain_rec Full '| brainstorm | pending | model-guidance: shown | |'
  plain_exp "Test r27-high-09.P1: design family (brainstorm), shown present -> plain NEXT brainstorm" "NEXT brainstorm | WHY this stage needs to run"
  plain_rec "Spec Kit Plan Only" '| specify | pending | model-guidance: shown | |'
  plain_exp "Test r27-high-09.P2: design family (specify), shown present -> plain NEXT specify" "NEXT specify | WHY this stage needs to run"
  plain_rec "Superpowers Only" '| brainstorm | skipped | model-guidance: shown; auto: skipped | |
| writing-plans | pending | | |'
  plain_exp "Test r27-high-09.P3: design family (writing-plans after a shown-then-skipped brainstorm) -> plain NEXT writing-plans" "NEXT writing-plans | WHY this stage needs to run"
  plain_rec "Superpowers Only" '| brainstorm | done | | |
| writing-plans | done | | |
| build | pending | model-guidance: shown | |'
  plain_exp "Test r27-high-09.P4: generic build family, shown present -> plain NEXT build" "NEXT build | WHY this stage needs to run"
  printf '# Plan\n\n## Task 1\nNo id.\n' > "$fd/971-plain-sdd-plan.md"; printf '# Tasks\n- [x] T001 done\n' > "$fd/tasks.md"
  plain_rec Full '| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| bridge | done | plan-accepted | |
| build | pending | model-guidance: shown | |'
  plain_exp "Test r27-high-09.P5: gate-pass build family, shown present -> plain NEXT build with the gate summary" "NEXT build | WHY Sliceability and Coverage Gate passed (K=1)"
}

# Test T11.C3-row-order: a done row AFTER build in the Stage Table must not skip the gate
# (flow-next-C3). Plan misses T002: the gate ASK is required, never NEXT build.
test_gate_runs_with_done_row_after_build() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
  local plan_missing='# Plan

## Task 1 (T001)
Content.'
  local rows_checklist_after="$T11_ROWS_RETRIED
| checklist | done | | |"
  local rows_reconcile_after="$T11_ROWS_RETRIED
| reconcile | done | | |
| converge | done | | |"

  t11_make_fixture "$tmpdir" "$plan_missing" "$T11_ROWS_RETRIED"
  printf '# Tasks\n- [ ] T001 a\n- [ ] T002 b\n' > "$T11_FEATURE_DIR/tasks.md"
  t11_run
  t11_assert_gate_ask "Test T11.C3-row-order.1: control, bridge last done -> gate ASK with missing: T002" \
    "K=1; missing: T002; extra: none"

  t11_make_fixture "$tmpdir" "$plan_missing" "$rows_checklist_after"
  t11_run
  t11_assert_gate_ask "Test T11.C3-row-order.2: checklist done after build still gives the gate ASK (missing: T002)" \
    "K=1; missing: T002; extra: none"

  t11_make_fixture "$tmpdir" "$plan_missing" "$rows_reconcile_after"
  t11_run
  t11_assert_gate_ask "Test T11.C3-row-order.3: reconcile and converge done after build still give the gate ASK" \
    "K=1; missing: T002; extra: none"

  local plan_full='# Plan

## Task 1 (T001)
Content.
## Task 2 (T002)
Content.'
  t11_make_fixture "$tmpdir" "$plan_full" "$rows_checklist_after"
  t11_run
  assert_stdout_contains "$t11_out" "^NEXT build | WHY Sliceability and Coverage Gate passed (K=2)" \
    "Test T11.C3-row-order.4: complete plan with a done row after build passes the gate through the gate path (NEXT carries the gate WHY)"

  # The gate is keyed to a done bridge row, not to row order: bridge not done -> no gate.
  local rows_no_bridge='| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| bridge | skipped | operator chose direct build | |
| build | pending | | |'
  t11_make_fixture "$tmpdir" "$plan_missing" "$rows_no_bridge"
  printf '# Tasks\n- [ ] T001 a\n- [ ] T002 b\n' > "$T11_FEATURE_DIR/tasks.md"
  t11_run
  assert_stdout_exact "$(printf '%s\n' "$t11_out" | sed -n '1p' | strip_say)" "NEXT build | WHY this stage needs to run" \
    "Test T11.C3-row-order.5: a skipped bridge row does not trigger the gate (behaviour unchanged)"
}

# Test T11.RF3 (PINNING, passes before and after): three of five boxes checked; the plan cites
# only the two open IDs in its Task headings, the checked ones appear under "Already complete".
# The gate passes, with K equal to the heading count.
test_gate_pins_checked_ids_outside_headings() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
  local plan='# Plan

## Already complete
T001, T002, T003 are already checked in tasks.md.

## Task 1 (T004)
Content.

## Task 2 (T005)
Content.'
  t11_make_fixture "$tmpdir" "$plan" "$T11_ROWS_RETRIED"
  cat > "$T11_FEATURE_DIR/tasks.md" << 'EOT'
# Tasks
- [x] T001 a
- [x] T002 b
- [x] T003 c
- [ ] T004 d
- [ ] T005 e
EOT
  t11_run
  assert_stdout_exact "$(printf '%s\n' "$t11_out" | sed -n '1p' | strip_say)" \
    "NEXT build | WHY Sliceability and Coverage Gate passed (K=2)" \
    "Test T11.RF3: pinning, three of five checked with only the open IDs in headings gives NEXT build with K=2 (heading count)"
}

# Test T11.RF4 (PINNING, passes before and after): a heading naming (T001-T003) is NOT range
# expanded; T001 and T003 match literally, so T002 is reported missing and never NEXT build.
test_gate_pins_no_id_range_expansion() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
  local plan='# Plan

## Task 1: all three (T001-T003)
Content.'
  t11_make_fixture "$tmpdir" "$plan" "$T11_ROWS_RETRIED"
  printf '# Tasks\n- [ ] T001 a\n- [ ] T002 b\n- [ ] T003 c\n' > "$T11_FEATURE_DIR/tasks.md"
  t11_run
  t11_assert_gate_ask "Test T11.RF4: pinning, (T001-T003) is not range-expanded: gate ASK with missing: T002" \
    "K=1; missing: T002; extra: none"
}

# Test T11.dedupe (PINNING): an ID named under two headings is one member of the plan ID set
# (sort -u), so it is neither extra nor double-counted; K still counts both headings.
test_gate_pins_id_under_two_headings_counted_once() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
  local plan='# Plan

## Task 1 (T001)
Content.

## Task 2 (T001, T002)
Content.'
  t11_make_fixture "$tmpdir" "$plan" "$T11_ROWS_RETRIED"
  printf '# Tasks\n- [ ] T001 a\n- [ ] T002 b\n' > "$T11_FEATURE_DIR/tasks.md"
  t11_run
  assert_stdout_exact "$(printf '%s\n' "$t11_out" | sed -n '1p' | strip_say)" \
    "NEXT build | WHY Sliceability and Coverage Gate passed (K=2)" \
    "Test T11.dedupe: pinning, an ID under two headings is a set member once; gate passes with K=2 headings"

  # An ID absent from tasks.md and named under two headings is reported as extra exactly once.
  local plan_extra='# Plan

## Task 1 (T001, T009)
Content.

## Task 2 (T002, T009)
Content.'
  t11_make_fixture "$tmpdir" "$plan_extra" "$T11_ROWS_RETRIED"
  printf '# Tasks\n- [ ] T001 a\n- [ ] T002 b\n' > "$T11_FEATURE_DIR/tasks.md"
  t11_run
  assert_stdout_exact "$(printf '%s\n' "$t11_out" | sed -n '1p' | strip_say)" \
    "ASK Sliceability and Coverage Gate failed: re-run bridge | edit plan | proceed anyway | stop? | WHY K=2; missing: none; extra: T009" \
    "Test T11.dedupe.2: pinning, an extra ID under two headings is reported once (sort -u), not 'T009, T009'"
}



# Test 8.2: Vendor regression check - task-brief carries the heading regex (T011)
# Runs for real: the vendor's task-brief is located under ADAPTER_PLUGIN_CACHE_ROOT (CI provisions
# the pinned Superpowers there), else under the suite-start HOME's plugin cache. An absent vendor is a
# FAIL, never a skip (finding r28-ci-contracts-c4). The regex is asserted over the whole file, not one
# line number, because its line moved between Superpowers releases.
test_vendor_regression_check_task_brief() {
  local cache_root="${ADAPTER_PLUGIN_CACHE_ROOT:-${SUITE_START_HOME}/.claude/plugins/cache}"
  local task_brief_path=""
  local candidate
  # Highest version wins (sort -V; the last candidate is kept).
  while IFS= read -r candidate; do
    [ -f "$candidate" ] && task_brief_path="$candidate"
  done < <(find "$cache_root" -type f -path '*/superpowers/*/skills/subagent-driven-development/scripts/task-brief' 2>/dev/null | sort -V)

  if [ ! -f "$task_brief_path" ]; then
    assert_fail "Test 8.2: vendor task-brief not found under $cache_root (vendor absent is a failure, not a skip)"
    return 0
  fi

  if grep -qF '!infence && /^#+[ \t]+Task[ \t]/' "$task_brief_path"; then
    assert_pass "Test 8.2: vendor task-brief contains regex /^#+[ \t]+Task[ \t]/ (Superpowers 7.0.2 shape)"
  else
    assert_fail "Test 8.2: vendor task-brief ($task_brief_path) missing expected regex"
  fi
}

# Main test execution
echo "Running flow-next test suite..."
echo ""

test_mechanical_next_step
echo ""

test_s1_brainstorm_specify_seam
echo ""

test_missing_feature_dir
echo ""

test_no_pending_stage_fallback
echo ""

test_running_stage_reoffered_as_next
echo ""

test_stopped_stage_reoffered_as_next
echo ""

test_missing_stage_table_is_error
echo ""

test_column_aligned_stage_table_is_error
echo ""

test_pending_row_before_running_row_is_next
echo ""

test_two_stalled_rows_first_in_table_order
echo ""

test_stalled_specify_after_brainstorm_is_next
echo ""

test_pending_specify_before_stalled_clarify_fires_seam
test_s1_fires_pending_constitution_before_specify
test_s1_fires_with_isolate_brainstorm_constitution
test_s1_no_reask_constitution_done
test_s1_constitution_running_is_next
test_s1_constitution_stopped_is_next
test_s1_brainstorm_skipped_constitution_next
test_s1_guard_other_flow_without_specify_row
echo ""

test_stalled_build_after_bridge_runs_gate
echo ""

test_non_normal_modes_stage_table_unchanged
echo ""

test_grep_c_idiom_behavior
echo ""

test_flow_next_grep_c_guard_real_script
echo ""

test_flow_next_grep_c_guard_scratch_mutant
echo ""

test_gate_pass_path
echo ""

test_fence_blocking_in_gate
echo ""

test_checked_ids_not_extra
echo ""

test_gate_fail_missing_extra
echo ""

test_gate_fail_k_zero
echo ""

test_gate_tasks_md_absent_fails_closed
echo ""

test_gate_tasks_md_unreadable_fails_closed
echo ""

test_gate_tasks_md_no_task_lines_fails_closed
echo ""

test_gate_runs_with_done_row_after_build
test_plan_review_gated_on_plan_accepted_marker
test_plan_accepted_token_is_matched_exactly
test_say_segment_single_line_at_each_trigger
test_plain_next_per_family_on_raw_script
echo ""

test_gate_pins_checked_ids_outside_headings
echo ""

test_gate_pins_no_id_range_expansion
echo ""

test_gate_pins_id_under_two_headings_counted_once
echo ""

echo ""

echo ""

test_vendor_regression_check_task_brief
echo ""

# Test 9: Plan file missing - should fail closed with ASK (not NEXT build)
test_plan_file_missing_fails_closed() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
 
  # Create fixture feature directory WITHOUT the plan file
  local feature_dir="$tmpdir/specs/009-example/"
  mkdir -p "$feature_dir"

  # Create minimal spec.md and tasks.md
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Test Feature (FR-009)**: Example feature for testing.
EOF

  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

- [ ] T090
EOF

  # Create flow record that triggers the gate (bridge done, build pending)
  # Plan file does NOT exist
  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/009-example/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| bridge | done | plan-accepted | |
| build | pending | | |
EOF

  # Run flow-next
  local stdout stderr exit_code
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null) || exit_code=$?
  stderr=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>&1 1>/dev/null) || exit_code=$?
  exit_code=${exit_code:-0}

  # Assertion 9.1: missing plan should NOT output NEXT build (must fail closed)
  if ! echo "$stdout" | grep_drain "NEXT build"; then
    assert_pass "Test 9.1: missing plan does not output NEXT build (property under test)"
  else
    assert_fail "Test 9.1: missing plan should NOT output NEXT build, got: $stdout"
  fi

  # Assertion 9.2: should output ASK with gate failure and path reference (property under test)
  if echo "$stdout" | grep_drain "ASK Sliceability and Coverage Gate not evaluated:"; then
    assert_pass "Test 9.2: missing plan outputs gate-FAIL ASK (property under test)"
  else
    assert_fail "Test 9.2: missing plan should output gate-FAIL ASK, got: $stdout"
  fi
}

# Test 9.3 (amended by the adapter removal): no adapter defaults.json -> the plugin default task_id_pattern
# is used, the gate evaluates, the pass line is the first stdout line, and no warning is printed.
test_defaults_json_missing_uses_plugin_default() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  # Create fixture feature directory
  local feature_dir="$tmpdir/specs/093-example/"
  mkdir -p "$feature_dir"

  # Create minimal spec.md, tasks.md, and plan file
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Test Feature (FR-093)**: Example feature for testing.
EOF

  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

- [ ] T930
EOF

  cat > "$feature_dir/093-example-sdd-plan.md" << 'EOF'
# Plan

## Task 1 (T930)
Content for task 1.
EOF

  # Create flow record that triggers the gate
  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/093-example/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| bridge | done | plan-accepted | |
| build | pending | | |
EOF

  # Mocked HOME with no adapter config anywhere
  local mock_home="$tmpdir/mock_home"
  mkdir -p "$mock_home"

  # Run flow-next with mocked HOME
  local stdout stderr exit_code
  HOME="$mock_home" stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null) || exit_code=$?
  HOME="$mock_home" stderr=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>&1 1>/dev/null) || exit_code=$?
  exit_code=${exit_code:-0}

  # Assertion 9.3 (amended): the first stdout line is the plain gate pass, with no fallback warning.
  local expected_first="NEXT build | WHY Sliceability and Coverage Gate passed (K=1)"
  local actual_first
  actual_first=$(printf '%s\n' "$stdout" | sed -n '1p' | strip_say)
  if [ "$actual_first" = "$expected_first" ]; then
    assert_pass "Test 9.3: no adapter defaults.json -> the plugin default is used and the gate passes with no warning (property under test)"
  else
    assert_fail "Test 9.3: expected first stdout line '$expected_first', got: '$actual_first'"
  fi
  if [ -z "$stderr" ]; then
    assert_pass "Test 9.3b: nothing is printed on stderr (no adapter-config warning)"
  else
    assert_fail "Test 9.3b: expected empty stderr, got: '$stderr'"
  fi
}

# ============================================================
# Task 27 (Absolute Path Display, finding r28-flow-next-c8; Gate Pattern, R-6). Part A: the gate always
# uses the plugin default task_id_pattern, reads no adapter config and prints no warning. Part B: flow-next prints and reads no
# absolute path (contracts/flow-next-cli.md). Every case runs in a scratch git repo with a scratch
# feature dir; the feature dir / record / plan path is passed ABSOLUTE wherever the case says so.
# ============================================================
T27_DEFAULT_PATTERN_LITERAL='- \[[ Xx]\] T[0-9]{3,}'
T27_ADAPTER_REL=".specify/extensions/speckit-superpowers-adapter/config/defaults.json"
T27_GATE_ASK_PREFIX="ASK Sliceability and Coverage Gate failed: re-run bridge | edit plan | proceed anyway | stop? | WHY"
T27_TASKS_FULL='# Tasks

- [ ] T001 first
- [ ] T002 second'
T27_PLAN_FULL='# Plan

## Task 1: First (T001)
Body of task one.

## Task 2: Second (T002)
Body of task two.'
T27_PLAN_MISSING_T002='# Plan

## Task 1: First (T001)
Body of task one.'
T27_ROWS_BRIDGE_DONE='| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| bridge | done | plan-accepted | |
| build | pending | | |'

# Assert that $2 equals $3; $1 is the test name. Prints both values on failure.
t27_expect_eq() {
  local name="$1" got="$2" expected="$3"
  if [ "$got" = "$expected" ]; then
    assert_pass "$name"
  else
    assert_fail "$name"
    echo "    expected: $expected"
    echo "    got:      $got"
  fi
}

# Assert that $2 has no whitespace-delimited token beginning with "/" (no absolute path printed).
t27_expect_no_abs_token() {
  local name="$1" text="$2"
  if command grep -qE '(^|[[:space:]])/' <<< "$text"; then
    assert_fail "$name"
    echo "    absolute token in: $text"
  else
    assert_pass "$name"
  fi
}

# Write a bridge-done, build-pending flow record. $1 record path, $2 feature dir as the record names it,
# $3 optional extra frontmatter line.
t27_write_gate_record() {
  local record="$1" feature_rel="$2" extra="${3:-}"
  {
    printf '%s\n' '---' 'status: active' 'flow: Full' 'isolation: worktree' 'worktree_path: ""'
    printf 'feature_dir: %s\n' "$feature_rel"
    if [ -n "$extra" ]; then printf '%s\n' "$extra"; fi
    printf '%s\n' 'started: 2026-09-26' 'updated: 2026-09-26' '---' ''
    printf '%s\n' '| Stage | Status | Note | Artifact |' '|-------|--------|------|----------|'
    printf '%s\n' "$T27_ROWS_BRIDGE_DONE"
  } > "$record"
}

# Scratch gate fixture. Sets T27_REPO (git repo root), T27_FEATURE_DIR (ABSOLUTE),
# T27_RECORD (ABSOLUTE) and T27_ERRFILE. $2 is the tasks.md body, $3 the plan body.
t27_gate_fixture() {
  local tmpdir="$1" tasks_body="$2" plan_body="$3"
  T27_REPO="$tmpdir/repo"
  t12_git_init "$T27_REPO"
  T27_FEATURE_DIR="$T27_REPO/specs/027-example"
  mkdir -p "$T27_FEATURE_DIR"
  printf '%s\n' "$tasks_body" > "$T27_FEATURE_DIR/tasks.md"
  printf '%s\n' "$plan_body" > "$T27_FEATURE_DIR/027-example-sdd-plan.md"
  T27_RECORD="$tmpdir/flow-record.md"
  t27_write_gate_record "$T27_RECORD" "specs/027-example/"
  T27_ERRFILE="$tmpdir/stderr.txt"
}

# Run flow-next on the current T27 fixture from working directory $1. Sets t27_out, t27_err, t27_rc.
t27_run() {
  local cwd="$1"
  t27_rc=0
  t27_out=$(cd "$cwd" && "$FLOW_NEXT" "$T27_FEATURE_DIR" "$T27_RECORD" 2>"$T27_ERRFILE") || t27_rc=$?
  t27_err=$(cat "$T27_ERRFILE")
}

# Test T27.A1 (Part A): no adapter config + full plan -> the gate passes on the plugin default; the pass
# line carries no warning and nothing is printed on stderr.
test_t27_a1_no_config_full_plan_passes_without_warning() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
  t27_gate_fixture "$tmpdir" "$T27_TASKS_FULL" "$T27_PLAN_FULL"
  t27_run "$T27_REPO"
  local first
  first=$(printf '%s\n' "$t27_out" | sed -n '1p' | strip_say)
  t27_expect_eq "Test T27.A1.1: no config + full plan -> first stdout line is the plain gate pass (no warning)" \
    "$first" "NEXT build | WHY Sliceability and Coverage Gate passed (K=2)"
  t27_expect_eq "Test T27.A1.2: nothing is printed on stderr" "$t27_err" ""
}

# Test T27.A2 (Part A): no adapter config + a plan missing one task ID -> the ordinary gate-failure
# ASK (evaluated on the default), with no token beginning with "/" on the ASK line.
test_t27_a2_no_config_missing_task_gives_ordinary_ask() {
  local tmpdir
  # The gate-failed retry (0.7.0 Task 4) was already taken on this row, so this failure is the second occurrence: the ASK.
  local T27_ROWS_BRIDGE_DONE="${T27_ROWS_BRIDGE_DONE/| bridge | done | plan-accepted |/| bridge | done | plan-accepted; auto-decision: gate-failed = re-run the bridge once (fixture: the one retry was already taken) |}"
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
  t27_gate_fixture "$tmpdir" "$T27_TASKS_FULL" "$T27_PLAN_MISSING_T002"
  t27_run "$T27_REPO"
  local first
  first=$(printf '%s\n' "$t27_out" | sed -n '1p' | strip_say)
  t27_expect_eq "Test T27.A2.1: no config + plan missing T002 -> ordinary gate-failure ASK (missing: T002)" \
    "$first" "$T27_GATE_ASK_PREFIX K=1; missing: T002; extra: none"
  t27_expect_no_abs_token "Test T27.A2.2: that ASK line has no whitespace-delimited token beginning with /" "$first"
  t27_expect_eq "Test T27.A2.3: nothing is printed on stderr on the gate-failure path" "$t27_err" ""
}

# Test T27.A3b (Part A): the default flow-next itself ships (flow_next_default_task_id_pattern, read from
# the script source) equals the pinned literal.
test_t27_a3b_script_default_pattern_equals_pinned_literal() {
  local script_default
  script_default=$(sed -n "s/^flow_next_default_task_id_pattern='\(.*\)'\$/\1/p" "$FLOW_NEXT_REAL")
  t27_expect_eq "Test T27.A3b: flow-next's own default pattern equals the pinned literal (divergence guard)" \
    "$script_default" "$T27_DEFAULT_PATTERN_LITERAL"
}

# Test T27.B4 (Part B, config present without task_id_pattern): a leftover adapter config is not read. The
# gate passes on the plugin default, with no warning and nothing on stderr.
test_t27_b4_leftover_config_without_pattern_is_not_read() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
  t27_gate_fixture "$tmpdir" "$T27_TASKS_FULL" "$T27_PLAN_FULL"
  mkdir -p "$T27_REPO/.specify/extensions/speckit-superpowers-adapter/config"
  printf '%s\n' '{"speckit_version_range": ">=1.0.6 <2.0.0"}' > "$T27_REPO/$T27_ADAPTER_REL"
  t27_run "$T27_REPO"
  local first
  first=$(printf '%s\n' "$t27_out" | sed -n '1p' | strip_say)
  t27_expect_eq "Test T27.B4.1: leftover adapter config without task_id_pattern -> plain gate pass (config not read)" \
    "$first" "NEXT build | WHY Sliceability and Coverage Gate passed (K=2)"
  t27_expect_eq "Test T27.B4.2: nothing is printed on stderr" "$t27_err" ""
}

# Test T27.B5 (Part B, leftover config with a different task_id_pattern): the pattern is ignored. A config
# pattern TASK-[0-9]{2,} would make the T### tasks invisible to the gate if it were read.
test_t27_b5_leftover_config_with_other_pattern_is_not_read() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
  t27_gate_fixture "$tmpdir" "$T27_TASKS_FULL" "$T27_PLAN_FULL"
  mkdir -p "$T27_REPO/.specify/extensions/speckit-superpowers-adapter/config"
  printf '%s\n' '{"task_id_pattern": "- \\[[ Xx]\\] TASK-[0-9]{2,}"}' > "$T27_REPO/$T27_ADAPTER_REL"
  t27_run "$T27_REPO"
  local first
  first=$(printf '%s\n' "$t27_out" | sed -n '1p' | strip_say)
  t27_expect_eq "Test T27.B5.1: leftover adapter config with another task_id_pattern -> plain gate pass on the plugin default" \
    "$first" "NEXT build | WHY Sliceability and Coverage Gate passed (K=2)"
  t27_expect_eq "Test T27.B5.2: nothing is printed on stderr" "$t27_err" ""
}

# Test T27.B6 (Part B, plan file missing, sdd_plan_path absolute): the ASK has no token beginning with "/".
test_t27_b6_missing_plan_with_absolute_sdd_plan_path_has_no_absolute_token() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
  t27_gate_fixture "$tmpdir" "$T27_TASKS_FULL" "$T27_PLAN_FULL"
  rm -f "$T27_FEATURE_DIR/027-example-sdd-plan.md"
  t27_write_gate_record "$T27_RECORD" "specs/027-example/" "sdd_plan_path: $T27_FEATURE_DIR/no-such-plan.md"
  t27_run "$T27_REPO"
  local first
  first=$(printf '%s\n' "$t27_out" | sed -n '1p' | strip_say)
  t27_expect_eq "Test T27.B6.1: missing plan named by an absolute sdd_plan_path -> gate ASK naming the plan repo-relative" \
    "$first" "ASK Sliceability and Coverage Gate not evaluated: re-run bridge | edit plan | proceed anyway | stop? | WHY not evaluated: unreadable specs/027-example/no-such-plan.md"
  t27_expect_no_abs_token "Test T27.B6.2: that ASK line has no whitespace-delimited token beginning with /" "$first"
}

# Test T27.B7 (Part B, invalid status:, absolute record path): the unreadable-record ASK names the record
# repo-relative and has no token beginning with "/".
test_t27_b7_invalid_status_record_asks_with_relative_record_path() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
  t27_gate_fixture "$tmpdir" "$T27_TASKS_FULL" "$T27_PLAN_FULL"
  T27_RECORD="$T27_REPO/flow-record.md"
  t27_write_gate_record "$T27_RECORD" "specs/027-example/"
  sed -i 's/^status: active$/status: bogus/' "$T27_RECORD"
  t27_run "$T27_REPO"
  local first
  first=$(printf '%s\n' "$t27_out" | sed -n '1p' | strip_say)
  t27_expect_eq "Test T27.B7.1: invalid status with an absolute record path -> unreadable-record ASK naming the record repo-relative" \
    "$first" "ASK flow record unreadable: start fresh | pick another record | stop? | WHY flow-record.md: status 'bogus' is not one of active/complete/abandoned"
  t27_expect_no_abs_token "Test T27.B7.2: that ASK line has no whitespace-delimited token beginning with /" "$first"
}

# Test T27.B8a (Part B, stderr line 63): an absolute, nonexistent feature dir is named repo-relative on stderr.
test_t27_b8a_missing_feature_dir_stderr_is_relative() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
  local repo="$tmpdir/repo" record="$tmpdir/repo/flow-record.md"
  t12_git_init "$repo"
  t27_write_gate_record "$record" "specs/027-example/"
  local stderr exit_code=0
  stderr=$(cd "$repo" && "$FLOW_NEXT" "$repo/specs/no-such-feature" "$record" 2>&1 >/dev/null) || exit_code=$?
  t27_expect_eq "Test T27.B8a.1: missing absolute feature dir exits 1" "$exit_code" "1"
  t27_expect_eq "Test T27.B8a.2: stderr names the feature dir repo-relative" "$stderr" "feature-dir does not exist: specs/no-such-feature"
}

# Test T27.B8b (Part B, stderr line 70): a record whose parent dir is missing is named repo-relative on stderr.
test_t27_b8b_missing_record_parent_stderr_is_relative() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
  local repo="$tmpdir/repo"
  t12_git_init "$repo"
  mkdir -p "$repo/specs/027-example"
  local stderr exit_code=0
  stderr=$(cd "$repo" && "$FLOW_NEXT" "$repo/specs/027-example" "$repo/no-such-dir/flow-record.md" 2>&1 >/dev/null) || exit_code=$?
  t27_expect_eq "Test T27.B8b.1: missing absolute record parent exits 1" "$exit_code" "1"
  t27_expect_eq "Test T27.B8b.2: stderr names the record parent repo-relative" "$stderr" "flow-record parent directory does not exist: no-such-dir"
}

# Test T27.B8c (Part B, stderr line 76): a record file that does not exist is named repo-relative on stderr.
test_t27_b8c_missing_record_file_stderr_is_relative() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
  local repo="$tmpdir/repo"
  t12_git_init "$repo"
  mkdir -p "$repo/specs/027-example"
  local stderr exit_code=0
  stderr=$(cd "$repo" && "$FLOW_NEXT" "$repo/specs/027-example" "$repo/flow-record-missing.md" 2>&1 >/dev/null) || exit_code=$?
  t27_expect_eq "Test T27.B8c.1: missing absolute record file exits 1" "$exit_code" "1"
  t27_expect_eq "Test T27.B8c.2: stderr names the record file repo-relative" "$stderr" "flow-record file does not exist: flow-record-missing.md"
}

# Test T27.B8d (Part B, ASK line 725 'could not resolve repository root for <feature dir>'). The absolute feature
# dir is reached through a symlink then '..' (<repo>/s/../x), so its physical target is <real>/deep/x. With that
# target at mode 600 both go-back cd calls fail: the lexical path <repo>/x does not exist, so bash resolves the
# '..' physically and needs search permission on x, while the existence check (stat) does not. Not a skip: as
# root the cd calls succeed and this fails. The mode is restored on exit.
test_t27_b8d_unresolvable_feature_dir_ask_is_relative() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "chmod 700 $tmpdir/real/deep/x 2>/dev/null; rm -rf $tmpdir" RETURN
  local repo="$tmpdir/repo"
  t12_git_init "$repo"
  mkdir -p "$tmpdir/real/deep/inner" "$tmpdir/real/deep/x"
  ln -s "$tmpdir/real/deep/inner" "$repo/s"
  # Second occurrence (the token is on the target row): the pinned ASK text. The first occurrence is in test_g1_*.
  t12_write_record "$tmpdir/rec.md" "" 'auto-decision: repo-root-unresolved = re-run target stage (git rev-parse --show-toplevel failed for s/../x)'
  chmod 600 "$tmpdir/real/deep/x"
  local stdout exit_code=0
  stdout=$(cd "$repo" && "$FLOW_NEXT" "$repo/s/../x" "$tmpdir/rec.md" --measure-rerun 2>/dev/null) || exit_code=$?
  t27_expect_eq "Test T27.B8d.1: unresolvable feature dir (go-back branch) exits 0 with an ASK" "$exit_code" "0"
  t27_expect_eq "Test T27.B8d.2: ASK names the feature dir repo-relative (no absolute token)" "$stdout" \
    "ASK could not resolve repository root for s/../x: re-run target stage | pick another record | stop? | WHY git rev-parse --show-toplevel failed"
}

# Test T27.B9 (Part B, pinning): the two go-back ASK lines (HEAD 769699d lines 679 and 683, now the lines that
# print $mr_repo_rel_path and $go_back_target) are byte-identical to their text at 769699d, for a relative and
# an absolute feature dir. Captured by running the 769699d script before the Task 27 edit.
test_t27_b9_go_back_asks_byte_identical() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
  local repo="$tmpdir/repo"
  t12_git_init "$repo"
  mkdir -p "$repo/specs/001-x"
  printf '# Spec v1\n\n- **Feat (FR-001)**: v1\n' > "$repo/specs/001-x/spec.md"
  git -C "$repo" add specs/001-x/spec.md
  git -C "$repo" commit -qm 'spec v1'
  git -C "$repo" rm -q specs/001-x/spec.md
  git -C "$repo" commit -qm 'spec removed at HEAD'
  mkdir -p "$repo/specs/001-x"
  # Second occurrence (the token is on the target row): the pinned ASK text. The first occurrence is in test_g1_*.
  t12_write_record "$tmpdir/rec.md" "" 'auto-decision: go-back-unmeasured = re-run target stage (specs/001-x/spec.md unreadable at HEAD)'
  sed 's/^go_back_target: specify$/go_back_target: bogus-stage/' "$tmpdir/rec.md" > "$tmpdir/rec-bogus.md"
  local out
  out=$(cd "$repo" && "$FLOW_NEXT" specs/001-x "$tmpdir/rec.md" --measure-rerun 2>/dev/null)
  t27_expect_eq "Test T27.B9.1: go-back ASK 'could not measure' (relative feature dir) is byte-identical to 769699d" \
    "$out" "ASK could not measure specify's change: re-run target stage | pick another record | stop? | WHY specs/001-x/spec.md unreadable at HEAD"
  out=$(cd "$repo" && "$FLOW_NEXT" "$repo/specs/001-x" "$tmpdir/rec.md" --measure-rerun 2>/dev/null)
  t27_expect_eq "Test T27.B9.2: go-back ASK 'could not measure' (absolute feature dir) is byte-identical to 769699d" \
    "$out" "ASK could not measure specify's change: re-run target stage | pick another record | stop? | WHY specs/001-x/spec.md unreadable at HEAD"
  out=$(cd "$repo" && "$FLOW_NEXT" specs/001-x "$tmpdir/rec-bogus.md" --measure-rerun 2>/dev/null)
  t27_expect_eq "Test T27.B9.3: go-back ASK 'unrecognized go-back target' is byte-identical to 769699d" \
    "$out" "ASK unrecognized go-back target 'bogus-stage': re-run target stage | pick another record | stop? | WHY no canonical output file mapping for bogus-stage"
}

# Test T27.B11 (Part B, go-back ASK 'could not measure', symlinked feature dir OUTSIDE the repo): specs/001-x is a
# symlink to a non-git directory outside the repository and the record names a valid prior blob. The logical
# repo-relative path then becomes absolute (the mr_feature_rel fallback), and the ASK must still name the file
# without an absolute path. The file is outside the repository, so it collapses to its basename (Absolute Path
# Display, finding r28-flow-next-c8; reproduced on ebd6842 by the reviewer of Task 27).
test_t27_b11_go_back_ask_symlink_outside_repo_is_relative() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
  local repo="$tmpdir/repo"
  t12_git_init "$repo"
  printf '# readme\n' > "$repo/README.md"
  git -C "$repo" add README.md
  git -C "$repo" commit -qm 'base'
  local prior
  prior=$(git -C "$repo" rev-parse HEAD:README.md)
  mkdir -p "$tmpdir/outside/feat" "$repo/specs"
  printf '# spec v1\n' > "$tmpdir/outside/feat/spec.md"
  ln -s "$tmpdir/outside/feat" "$repo/specs/001-x"
  t12_write_record "$tmpdir/rec.md" "$prior" 'auto-decision: go-back-unmeasured = re-run target stage (spec.md unreadable at HEAD)'
  local out
  out=$(cd "$repo" && "$FLOW_NEXT" specs/001-x ../rec.md --measure-rerun 2>/dev/null)
  t27_expect_eq "Test T27.B11.1: symlinked-outside feature dir (relative) -> go-back ASK names the file without an absolute path" \
    "$out" "ASK could not measure specify's change: re-run target stage | pick another record | stop? | WHY spec.md unreadable at HEAD"
  out=$(cd "$repo" && "$FLOW_NEXT" "$repo/specs/001-x" "$tmpdir/rec.md" --measure-rerun 2>/dev/null)
  t27_expect_eq "Test T27.B11.2: symlinked-outside feature dir (absolute) -> the same go-back ASK, no absolute path" \
    "$out" "ASK could not measure specify's change: re-run target stage | pick another record | stop? | WHY spec.md unreadable at HEAD"
}

# Test T27.B10 (Review Focus line 5, pinning): a copy of plugins/supespec under a directory whose name contains
# a space prints the same first stdout line as the in-repo script for the same fixture (config absent, full plan).
test_t27_b10_spaced_path_copy_matches_in_repo_first_line() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
  local spaced="$tmpdir/spaced copy"
  mkdir -p "$spaced"
  cp -r "$REPO_ROOT/plugins/supespec" "$spaced/"
  t27_gate_fixture "$tmpdir" "$T27_TASKS_FULL" "$T27_PLAN_FULL"
  local in_repo copy
  in_repo=$(cd "$T27_REPO" && "$FLOW_NEXT" "$T27_FEATURE_DIR" "$T27_RECORD" 2>/dev/null | sed -n '1p' | strip_say)
  copy=$(cd "$T27_REPO" && "$spaced/supespec/skills/flow/scripts/flow-next" "$T27_FEATURE_DIR" "$T27_RECORD" 2>/dev/null | sed -n '1p' | strip_say)
  if [ -n "$in_repo" ]; then
    assert_pass "Test T27.B10.1: the in-repo script prints a non-empty first stdout line for the fixture"
  else
    assert_fail "Test T27.B10.1: the in-repo script printed no first stdout line"
  fi
  t27_expect_eq "Test T27.B10.2: spaced-path copy first stdout line equals the in-repo script's first stdout line" "$copy" "$in_repo"
}

# Test T27.C303 (census, stderr line 303 'no Stage Table in <record>'): the named record is repo-relative;
# exit 1; nothing on stderr but that line.
test_t27_c303_missing_stage_table_names_relative_record() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
  local repo="$tmpdir/repo"
  t12_git_init "$repo"
  mkdir -p "$repo/specs/027-example"
  local record="$repo/flow-record.md"
  cat > "$record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/027-example/
started: 2026-09-26
updated: 2026-09-26
---

Prose only. This record has no Stage Table.
EOF
  local stderr exit_code=0
  stderr=$(cd "$repo" && "$FLOW_NEXT" "$repo/specs/027-example" "$record" 2>&1 >/dev/null) || exit_code=$?
  t27_expect_eq "Test T27.C303.1: record with no Stage Table exits 1" "$exit_code" "1"
  t27_expect_eq "Test T27.C303.2: stderr names the record repo-relative" "$stderr" \
    "flow-next: no Stage Table with header '| Stage | Status | Note | Artifact |' in flow-record.md (a missing or column-aligned header is an error)"
}

# Test T27.C795 (census, stderr line 795 'plan file unreadable' in --plan-check): an absolute missing plan file
# is named repo-relative on stderr; exit 1.
test_t27_c795_plan_check_unreadable_plan_names_relative_path() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
  local repo="$tmpdir/repo"
  t12_git_init "$repo"
  mkdir -p "$repo/specs/027-example"
  local record="$repo/flow-record.md"
  t27_write_gate_record "$record" "specs/027-example/"
  local stderr exit_code=0
  stderr=$(cd "$repo" && "$FLOW_NEXT" "$repo/specs/027-example" "$record" --plan-check "$repo/specs/027-example/missing-plan.md" 2>&1 >/dev/null) || exit_code=$?
  t27_expect_eq "Test T27.C795.1: unreadable --plan-check plan exits 1" "$exit_code" "1"
  t27_expect_eq "Test T27.C795.2: stderr names the plan file repo-relative" "$stderr" "plan file unreadable: specs/027-example/missing-plan.md"
}

# Test T27.C541 (census, stderr line 541 'baseline missing'): a feature dir reached through a symlink outside any
# git repository makes the logical repo-relative path absolute (flow-next's mr_feature_rel fallback). The stderr
# line must still name the file repo-relative. Found by execution at HEAD 285ec56, not in the brief's list.
test_t27_c541_baseline_missing_stderr_is_relative() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
  mkdir -p "$tmpdir/other/root/specs/001-x" "$tmpdir/nongit"
  printf '# Spec\n' > "$tmpdir/other/root/specs/001-x/spec.md"
  ln -s "$tmpdir/other/root" "$tmpdir/nongit/link"
  t12_write_record "$tmpdir/rec.md" ""
  local stderr exit_code=0
  stderr=$(cd "$tmpdir/other/root" && "$FLOW_NEXT" "$tmpdir/nongit/link/specs/001-x" "$tmpdir/rec.md" --measure-rerun 2>&1 >/dev/null) || exit_code=$?
  t27_expect_eq "Test T27.C541.1: baseline missing exits 1" "$exit_code" "1"
  t27_expect_eq "Test T27.C541.2: baseline-missing stderr names the file repo-relative" "$stderr" \
    "--measure-rerun: baseline missing for specs/001-x/spec.md: no go_back_prior_blob in the flow record and no HEAD~1 blob"
}

# Test T27.C550 (census, stderr line 550 'baseline invalid'): same symlinked non-git layout, with a
# go_back_prior_blob that is not a blob; the stderr line must name the file repo-relative.
test_t27_c550_baseline_invalid_stderr_is_relative() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
  mkdir -p "$tmpdir/other/root/specs/001-x" "$tmpdir/nongit"
  printf '# Spec\n' > "$tmpdir/other/root/specs/001-x/spec.md"
  ln -s "$tmpdir/other/root" "$tmpdir/nongit/link"
  local blob="0123456789abcdef0123456789abcdef01234567"
  t12_write_record "$tmpdir/rec.md" "$blob"
  local stderr exit_code=0
  stderr=$(cd "$tmpdir/other/root" && "$FLOW_NEXT" "$tmpdir/nongit/link/specs/001-x" "$tmpdir/rec.md" --measure-rerun 2>&1 >/dev/null) || exit_code=$?
  t27_expect_eq "Test T27.C550.1: baseline invalid exits 1" "$exit_code" "1"
  t27_expect_eq "Test T27.C550.2: baseline-invalid stderr names the file repo-relative" "$stderr" \
    "--measure-rerun: baseline invalid for specs/001-x/spec.md: go_back_prior_blob $blob is not a blob in this repository"
}

# Test 10.5: ID only in fenced block should be reported missing (not credited as covered)
test_id_in_fenced_block_not_credited() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  # Create fixture feature directory
  local feature_dir="$tmpdir/specs/0105-example/"
  mkdir -p "$feature_dir"


  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature
EOF

  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

- [ ] T105
EOF

  # Create plan with T105 only inside a fenced block, NOT in a heading
  cat > "$feature_dir/0105-example-sdd-plan.md" << 'EOF'
# Plan

```bash
## Fake task (T105)
This is inside a code block.
```

## Real task
This heading has no ID.
EOF

  # Create flow record
  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/0105-example/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| bridge | done | plan-accepted | |
| build | pending | | |
EOF

  # Run flow-next
  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null) || true

  # Assertion: should report T105 as missing (not credited from fenced block) (property under test)
  if echo "$stdout" | grep_drain "missing:.*T105"; then
    assert_pass "Test 10.5: ID in fenced block not credited, reported missing (property under test)"
  else
    assert_fail "Test 10.5: ID in fenced block should be missing, got: $stdout"
  fi
}

# Test 10.6: ID only in prose should be reported missing (not credited)
test_id_in_prose_not_credited() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  # Create fixture feature directory
  local feature_dir="$tmpdir/specs/0106-example/"
  mkdir -p "$feature_dir"


  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature
EOF

  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

- [ ] T106
EOF

  # Create plan with T106 only in prose paragraph, NOT in a heading
  cat > "$feature_dir/0106-example-sdd-plan.md" << 'EOF'
# Plan

This step supersedes T106's instruction and replaces it.

## Real task
Actual content here.
EOF

  # Create flow record
  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/0106-example/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| bridge | done | plan-accepted | |
| build | pending | | |
EOF

  # Run flow-next
  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null) || true

  # Assertion: should report T106 as missing (not credited from prose) (property under test)
  if echo "$stdout" | grep_drain "missing:.*T106"; then
    assert_pass "Test 10.6: ID in prose not credited, reported missing (property under test)"
  else
    assert_fail "Test 10.6: ID in prose should be missing, got: $stdout"
  fi
}

# Test 10.7: Checkbox line with multiple IDs - only first should be taken
test_checkbox_line_first_id_only() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  # Create fixture feature directory
  local feature_dir="$tmpdir/specs/0107-example/"
  mkdir -p "$feature_dir"


  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature
EOF

  # Create tasks.md with checkbox line containing TWO IDs
  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

- [ ] T107 comparing against T108 baseline
EOF

  # Create plan with heading referencing only T107
  cat > "$feature_dir/0107-example-sdd-plan.md" << 'EOF'
# Plan

## Task 1 (T107)
Content here.
EOF

  # Create flow record
  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/0107-example/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| bridge | done | plan-accepted | |
| build | pending | | |
EOF

  # Run flow-next
  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null) || true

  # Assertion: gate should PASS because only first ID (T107) is treated as open and is covered in plan
  # This proves only first token is extracted, not T108 (property under test)
  if echo "$stdout" | grep_drain "NEXT build"; then
    assert_pass "Test 10.7: only first ID on checkbox treated as open, gate passes (K=1) (property under test)"
  else
    assert_fail "Test 10.7: gate should pass when only first ID is open and covered, got: $stdout"
  fi
}

# Test 10.9: Multi-ID heading - every ID on the line must be extracted, not just the first
test_multi_id_heading_all_extracted() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  # Create fixture feature directory
  local feature_dir="$tmpdir/specs/0109-example/"
  mkdir -p "$feature_dir"


  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature
EOF

  # Both T900 and T901 are open in tasks.md
  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

- [ ] T900
- [ ] T901
EOF

  # Create plan with a SINGLE heading naming BOTH IDs
  cat > "$feature_dir/0109-example-sdd-plan.md" << 'EOF'
# Plan

## Task 1 (T900, T901)
Content here.
EOF

  # Create flow record
  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/0109-example/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| bridge | done | plan-accepted | |
| build | pending | | |
EOF

  # Run flow-next
  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null) || true

  # Assertion: gate MUST pass because both T900 and T901 are named in the one
  # counted heading — a single-match extractor drops T901 and falsely fails
  # this (property under test). Checked as stdout's first line: this
  # fixture's 'build' row carries no Note, so Task 21 (T095) legitimately
  # appends its own separate model-guidance: line after this one.
  local stdout_line1
  stdout_line1=$(printf '%s\n' "$stdout" | sed -n '1p' | strip_say)
  if [ "$stdout_line1" = "NEXT build | WHY Sliceability and Coverage Gate passed (K=1)" ]; then
    assert_pass "Test 10.9: multi-ID heading credits every ID, gate passes (K=1) (property under test)"
  else
    assert_fail "Test 10.9: multi-ID heading should credit both T900 and T901 and pass the gate, got: $stdout"
  fi
}


# Test 10: a leftover adapter defaults.json with a non-default task_id_pattern is ignored (the gate always
# uses the plugin default pattern)
test_leftover_config_with_non_default_pattern_is_ignored() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  # Leftover adapter config with a TASK-## pattern: must be ignored
  mkdir -p "$tmpdir/.specify/extensions/speckit-superpowers-adapter/config"

  # Create a custom defaults.json with TASK-## pattern instead of T###
  cat > "$tmpdir/.specify/extensions/speckit-superpowers-adapter/config/defaults.json" << 'EOF'
{
  "task_id_pattern": "- \\[[ Xx]\\] TASK-[0-9]{2,}",
  "working_directory": ".superpowers/sdd"
}
EOF

  # Create fixture feature directory
  local feature_dir="$tmpdir/specs/010-example/"
  mkdir -p "$feature_dir"

  # Create spec.md
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Test Feature (FR-010)**: Example feature for testing.
EOF

  # Create tasks.md with T010 open (plugin default format)
  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

- [ ] T010
EOF

  # Create plan file with T010 in heading
  cat > "$feature_dir/010-example-sdd-plan.md" << 'EOF'
# Plan

## Task 1 (T010)
Content for task 1.
EOF

  # Create flow record that triggers the gate
  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/010-example/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| bridge | done | plan-accepted | |
| build | pending | | |
EOF

  # Run flow-next
  local stdout stderr exit_code
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null) || exit_code=$?
  stderr=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>&1 1>/dev/null) || exit_code=$?
  exit_code=${exit_code:-0}

  # Assertion 10.1: gate should PASS on the plugin default pattern although the leftover config names TASK-## (property under test)
  if echo "$stdout" | grep_drain "NEXT build"; then
    assert_pass "Test 10.1: leftover TASK-## config is ignored, T010 passes the gate (property under test)"
  else
    assert_fail "Test 10.1: leftover TASK-## config should be ignored and T010 pass the gate, got: $stdout"
  fi
  if [ -z "$stderr" ]; then
    assert_pass "Test 10.1b: nothing is printed on stderr"
  else
    assert_fail "Test 10.1b: expected empty stderr, got: '$stderr'"
  fi

  # Assertion 10.2: should report K=1
  if echo "$stdout" | grep_drain "K=1"; then
    assert_pass "Test 10.2: gate reports K=1"
  else
    assert_fail "Test 10.2: gate should report K=1, got: $stdout"
  fi
}

# ============================================================
# Task 9: --measure-rerun mode (Change Size Classification, FR-055)
# ============================================================
#
# Fixtures are real git repos in mktemp dirs with committed file pairs, so
# blobs and `git diff --numstat` are real (never simulated). Each fixture:
#   1. git init's a tmpdir and commits a "v1" version of a file.
#   2. Captures that commit's blob SHA (go_back_prior_blob).
#   3. Commits a "v2" version (the post-re-run, currently-committed content).
#   4. Writes a flow record whose go_back_target row's Artifact column names
#      the file, with go_back_prior_blob set to the v1 blob SHA.
#   5. Invokes flow-next --measure-rerun and asserts on the WHY clause.
#
# NOTE ON SCOPE: these assertions check only the Change Size Classification
# (the `[size]` value folded into the WHY clause), never the recommended
# re-run stage list's content ("[stage1 → stage2 → stage3]"). Producing that
# list requires the Re-Run Recommendation Rule Table (FR-056), which T018's
# own task text does not describe and which tasks.md assigns to SKILL.md/
# bridge.md (T036, T043) instead — see task-9-report.md "Concerns" for the
# NEEDS_CONTEXT this raises for Phase B (GREEN).

# Helper: init a throwaway git repo fixture and commit a file twice.
# Args: tmpdir, relative-file-path-from-repo-root, v1-content-var-name (nameref not used; caller writes files directly)
measure_rerun_git_init() {
  local tmpdir="$1"
  git -C "$tmpdir" init -q
  git -C "$tmpdir" config user.email "test@example.com"
  git -C "$tmpdir" config user.name "Test"
}

# Test: class `none` — file unchanged between prior_blob and current (HEAD)
test_measure_rerun_class_none() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  measure_rerun_git_init "$tmpdir"
  local feature_dir="$tmpdir/specs/901-example/"
  mkdir -p "$feature_dir"
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Some requirement (FR-901)**: unchanged text.
EOF
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v1"
  local prior_blob
  prior_blob=$(git -C "$tmpdir" rev-parse HEAD:specs/901-example/spec.md)

  # "current" is the same committed content — the target stage re-ran and
  # produced no measured change.
  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << EOF
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/901-example/
started: 2026-09-26
updated: 2026-09-26
go_back_target: specify
go_back_reason: test fixture
go_back_from: plan
go_back_prior_blob: $prior_blob
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| specify | done | | specs/901-example/spec.md |
| clarify | done | | |
| plan | done | | |
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --measure-rerun 2>/dev/null)

  # Tightened per operator ruling (D-r27-11, research §4.2 verbatim):
  # NEXT continue to [go_back_from] | WHY [file] unchanged after [target-stage] re-run; no downstream re-run needed
  assert_stdout_exact "$stdout" "NEXT continue to plan | WHY specs/901-example/spec.md unchanged after specify re-run; no downstream re-run needed" "Test T9.1: exact none-size line (property under test, D-r27-11 wording ruling)"
}

# Test: class `minor` — M2 <= 4 AND M3 = 0 AND M5 = 0
test_measure_rerun_class_minor() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  measure_rerun_git_init "$tmpdir"
  local feature_dir="$tmpdir/specs/902-example/"
  mkdir -p "$feature_dir"
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Some requirement (FR-902)**: original text.
EOF
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v1"
  local prior_blob
  prior_blob=$(git -C "$tmpdir" rev-parse HEAD:specs/902-example/spec.md)

  # v2: two prose lines added, no FR/SC/T/US token change, no heading change.
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Some requirement (FR-902)**: original text.

A clarifying sentence.
A second clarifying sentence.
EOF
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v2"

  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << EOF
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/902-example/
started: 2026-09-26
updated: 2026-09-26
go_back_target: specify
go_back_reason: test fixture
go_back_from: plan
go_back_prior_blob: $prior_blob
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| specify | done | | specs/902-example/spec.md |
| plan | done | | |
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --measure-rerun 2>/dev/null)

  if echo "$stdout" | grep_drain "changed minor"; then
    assert_pass "Test T9.2: minor-size class (M2<=4, M3=0, M5=0) (property under test)"
  else
    assert_fail "Test T9.2: expected 'changed minor' in output, got: $stdout"
  fi
}

# Test: class `content` — M2 <= 24 AND M3 <= 5 AND M5 <= 1, not minor
test_measure_rerun_class_content() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  measure_rerun_git_init "$tmpdir"
  local feature_dir="$tmpdir/specs/903-example/"
  mkdir -p "$feature_dir"
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Some requirement (FR-903)**: original text.
EOF
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v1"
  local prior_blob
  prior_blob=$(git -C "$tmpdir" rev-parse HEAD:specs/903-example/spec.md)

  # v2: ~10 lines added, one new FR id (M3=1), no heading change.
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Some requirement (FR-903)**: original text.
- **A new requirement (FR-904)**: newly added requirement text.

A clarifying sentence one.
A clarifying sentence two.
A clarifying sentence three.
A clarifying sentence four.
A clarifying sentence five.
A clarifying sentence six.
A clarifying sentence seven.
EOF
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v2"

  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << EOF
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/903-example/
started: 2026-09-26
updated: 2026-09-26
go_back_target: specify
go_back_reason: test fixture
go_back_from: plan
go_back_prior_blob: $prior_blob
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| specify | done | | specs/903-example/spec.md |
| plan | done | | |
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --measure-rerun 2>/dev/null)

  if echo "$stdout" | grep_drain "size content"; then
    assert_pass "Test T9.3: content-size class (M2<=24, M3<=5, M5<=1, not minor) (property under test)"
  else
    assert_fail "Test T9.3: expected 'size content' in output, got: $stdout"
  fi
}

# Test: class `structural` — M2 > 24 OR M3 > 5 OR M5 > 1
test_measure_rerun_class_structural() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  measure_rerun_git_init "$tmpdir"
  local feature_dir="$tmpdir/specs/904-example/"
  mkdir -p "$feature_dir"
  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

## Phase 1: Setup

- [ ] T901
EOF
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v1"
  local prior_blob
  prior_blob=$(git -C "$tmpdir" rev-parse HEAD:specs/904-example/tasks.md)

  # v2: 30 lines added, 2 new headings — exceeds M2>24 and M5>1 independently.
  {
    echo "# Tasks"
    echo ""
    echo "## Phase 1: Setup"
    echo ""
    echo "- [ ] T901"
    echo ""
    echo "## Phase 2: Build"
    echo ""
    for i in $(seq 1 12); do
      echo "- [ ] T9$((10 + i)) A new task line number $i."
    done
    echo ""
    echo "## Phase 3: Polish"
    echo ""
    for i in $(seq 1 12); do
      echo "- [ ] T9$((30 + i)) Another new task line number $i."
    done
  } > "$feature_dir/tasks.md"
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v2"

  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << EOF
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/904-example/
started: 2026-09-26
updated: 2026-09-26
go_back_target: tasks
go_back_reason: test fixture
go_back_from: bridge
go_back_prior_blob: $prior_blob
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| tasks | done | | specs/904-example/tasks.md |
| bridge | done | plan-accepted | |
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --measure-rerun 2>/dev/null)

  if echo "$stdout" | grep_drain "size structural"; then
    assert_pass "Test T9.4: structural-size class (M2>24 OR M3>5 OR M5>1) (property under test)"
  else
    assert_fail "Test T9.4: expected 'size structural' in output, got: $stdout"
  fi
}

# Test: M3 Identifier Regex Corrected (finding I5) — a fixture whose only
# delta is bare task IDs (no FR/SC/US) must register a non-zero M3. The
# prior shared-trailing-quantifier pattern `(FR|SC|T[0-9]{3,}|US)-?[0-9]+`
# could never match a bare `T###` token, so under the OLD broken regex this
# fixture would wrongly measure M3=0. The delta is packed onto a single
# added line (M2=1) specifically so that M2 alone cannot decide the
# classification — only a correctly non-zero M3 can move this fixture out
# of the `minor` class into `content` (minor requires M3=0).
test_measure_rerun_m3_regex_bare_task_ids() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  measure_rerun_git_init "$tmpdir"
  local feature_dir="$tmpdir/specs/905-example/"
  mkdir -p "$feature_dir"
  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

## Phase 1: Setup

- [ ] T027 An existing task.
EOF
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v1"
  local prior_blob
  prior_blob=$(git -C "$tmpdir" rev-parse HEAD:specs/905-example/tasks.md)

  # v2: one line added naming five new bare task IDs (T028-T032), no
  # FR/SC/US tokens anywhere, no heading change. M2=1, M5=0.
  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

## Phase 1: Setup

- [ ] T027 An existing task.
Deferred: T028, T029, T030, T031, T032 (tracked, not yet scheduled).
EOF
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v2"

  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << EOF
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/905-example/
started: 2026-09-26
updated: 2026-09-26
go_back_target: tasks
go_back_reason: test fixture
go_back_from: bridge
go_back_prior_blob: $prior_blob
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| tasks | done | | specs/905-example/tasks.md |
| bridge | done | plan-accepted | |
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --measure-rerun 2>/dev/null)

  # If M3 were wrongly 0 (old broken regex), M2=1<=4 AND M3=0 AND M5=0 would
  # wrongly classify this as `minor`. The correct M3=5 (non-zero) excludes
  # `minor` and lands this in `content` (M2=1<=24, M3=5<=5, M5=0<=1).
  if echo "$stdout" | grep_drain "size content"; then
    assert_pass "Test T9.5: bare task IDs register non-zero M3, correctly classifying content not minor (property under test, M3 Identifier Regex Corrected, finding I5)"
  else
    assert_fail "Test T9.5: expected 'size content' (M3 must be non-zero for 5 new bare task IDs), got: $stdout"
  fi
}

# Test: checkbox-flip exception — every changed line matches \[[ xX]\],
# added/removed counts equal, M3=0, M5=0 => classify `minor` regardless of
# M2 (here M2=30, which would otherwise be `structural`).
test_measure_rerun_checkbox_flip_exception() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  measure_rerun_git_init "$tmpdir"
  local feature_dir="$tmpdir/specs/906-example/"
  mkdir -p "$feature_dir"

  {
    echo "# Tasks"
    echo ""
    echo "## Phase 1: Setup"
    echo ""
    for i in $(seq 1 15); do
      echo "- [ ] T9$((10 + i)) A task line number $i."
    done
  } > "$feature_dir/tasks.md"
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v1"
  local prior_blob
  prior_blob=$(git -C "$tmpdir" rev-parse HEAD:specs/906-example/tasks.md)

  # v2: flip every checkbox to [X], same IDs, same text — a pure
  # completion-marking commit (M2 = 15 removed + 15 added = 30 > 24).
  {
    echo "# Tasks"
    echo ""
    echo "## Phase 1: Setup"
    echo ""
    for i in $(seq 1 15); do
      echo "- [X] T9$((10 + i)) A task line number $i."
    done
  } > "$feature_dir/tasks.md"
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v2"

  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << EOF
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/906-example/
started: 2026-09-26
updated: 2026-09-26
go_back_target: tasks
go_back_reason: test fixture
go_back_from: bridge
go_back_prior_blob: $prior_blob
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| tasks | done | | specs/906-example/tasks.md |
| bridge | done | plan-accepted | |
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --measure-rerun 2>/dev/null)

  if echo "$stdout" | grep_drain "size minor"; then
    assert_pass "Test T9.6: checkbox-flip exception classifies minor despite M2=30>24 (property under test)"
  else
    assert_fail "Test T9.6: expected 'size minor' via checkbox-flip exception, got: $stdout"
  fi
}

# ============================================================
# Re-Run Recommendation Rule Table (FR-056, operator decision D-r27-11)
# ============================================================
#
# Go-back type is inferred from go_back_from: analyze -> Type A, bridge ->
# Type B3, anything else -> Type E. Rows below are chosen from
# research/round25-conditional-flows/20-rerun-recommender-v3.md §1.2 to
# avoid the constitution/specify "manual review/update" advisory-text rows
# (real Stage Table stage names only: plan, tasks, analyze, bridge,
# clarify), keeping each fixture isolated to the one property under test.

# Test: Type A row — go_back_from: analyze -> Type A cascade, no bridge
# appended. tasks:content -> [analyze] (research §1.2 Type A table).
test_measure_rerun_rule_table_type_a() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  measure_rerun_git_init "$tmpdir"
  local feature_dir="$tmpdir/specs/907-example/"
  mkdir -p "$feature_dir"
  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

## Phase 1: Setup

- [ ] T027 An existing task.
EOF
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v1"
  local prior_blob
  prior_blob=$(git -C "$tmpdir" rev-parse HEAD:specs/907-example/tasks.md)

  # content-size change: one new FR id, no heading change, M2 in-range.
  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

## Phase 1: Setup

- [ ] T027 An existing task (FR-907).
- [ ] T028 A new task.
EOF
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v2"

  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << EOF
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/907-example/
started: 2026-09-26
updated: 2026-09-26
go_back_target: tasks
go_back_reason: test fixture
go_back_from: analyze
go_back_prior_blob: $prior_blob
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| tasks | done | | specs/907-example/tasks.md |
| analyze | done | | |
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --measure-rerun 2>/dev/null)

  if echo "$stdout" | grep_drain -F "re-run [analyze] after tasks completed |"; then
    assert_pass "Test T9.7: Type A row (go_back_from=analyze, tasks:content -> [analyze], no bridge appended) (property under test)"
  else
    assert_fail "Test T9.7: expected 're-run [analyze] after tasks completed |' (Type A, no bridge), got: $stdout"
  fi
}

# Test: Type B3 row — go_back_from: bridge -> Type B3 cascade, appends
# bridge at the end (analyze already present, not re-added).
# tasks:content -> [analyze] -> B3 appends bridge -> [analyze, bridge].
test_measure_rerun_rule_table_type_b3() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  measure_rerun_git_init "$tmpdir"
  local feature_dir="$tmpdir/specs/908-example/"
  mkdir -p "$feature_dir"
  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

## Phase 1: Setup

- [ ] T027 An existing task.
EOF
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v1"
  local prior_blob
  prior_blob=$(git -C "$tmpdir" rev-parse HEAD:specs/908-example/tasks.md)

  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

## Phase 1: Setup

- [ ] T027 An existing task (FR-908).
- [ ] T028 A new task.
EOF
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v2"

  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << EOF
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/908-example/
started: 2026-09-26
updated: 2026-09-26
go_back_target: tasks
go_back_reason: test fixture
go_back_from: bridge
go_back_prior_blob: $prior_blob
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| tasks | done | | specs/908-example/tasks.md |
| analyze | done | | |
| bridge | done | plan-accepted | |
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --measure-rerun 2>/dev/null)

  if echo "$stdout" | grep_drain -F "re-run [analyze → bridge] after tasks completed |"; then
    assert_pass "Test T9.8: Type B3 row (go_back_from=bridge, tasks:content -> [analyze] + bridge appended) (property under test)"
  else
    assert_fail "Test T9.8: expected 're-run [analyze → bridge] after tasks completed |' (Type B3), got: $stdout"
  fi
}

# Test: Type E row — go_back_from is neither analyze nor bridge -> Type E,
# same computation as B3 (append analyze-if-absent, then bridge).
# plan:content -> [tasks, analyze] -> E appends bridge -> [tasks, analyze, bridge].
test_measure_rerun_rule_table_type_e() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  measure_rerun_git_init "$tmpdir"
  local feature_dir="$tmpdir/specs/909-example/"
  mkdir -p "$feature_dir"
  cat > "$feature_dir/plan.md" << 'EOF'
# Plan

## Overview

Original plan text.
EOF
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v1"
  local prior_blob
  prior_blob=$(git -C "$tmpdir" rev-parse HEAD:specs/909-example/plan.md)

  cat > "$feature_dir/plan.md" << 'EOF'
# Plan

## Overview

Original plan text (FR-909).
An added clarifying sentence.
EOF
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v2"

  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << EOF
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/909-example/
started: 2026-09-26
updated: 2026-09-26
go_back_target: plan
go_back_reason: test fixture
go_back_from: checklist
go_back_prior_blob: $prior_blob
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| plan | done | | specs/909-example/plan.md |
| tasks | done | | |
| analyze | done | | |
| bridge | done | plan-accepted | |
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --measure-rerun 2>/dev/null)

  if echo "$stdout" | grep_drain -F "re-run [tasks → analyze → bridge] after plan completed |"; then
    assert_pass "Test T9.9: Type E row (go_back_from=checklist, neither analyze nor bridge -> Type E, same as B3) (property under test)"
  else
    assert_fail "Test T9.9: expected 're-run [tasks → analyze → bridge] after plan completed |' (Type E), got: $stdout"
  fi
}

# Test: downstream+done filter — plan:content base cascade is [tasks,
# analyze] (Type A). `analyze` is NOT marked done in the Stage Table, so it
# must be dropped from the recommended set; `tasks` (done) stays.
test_measure_rerun_downstream_done_filter() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  measure_rerun_git_init "$tmpdir"
  local feature_dir="$tmpdir/specs/910-example/"
  mkdir -p "$feature_dir"
  cat > "$feature_dir/plan.md" << 'EOF'
# Plan

## Overview

Original plan text.
EOF
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v1"
  local prior_blob
  prior_blob=$(git -C "$tmpdir" rev-parse HEAD:specs/910-example/plan.md)

  cat > "$feature_dir/plan.md" << 'EOF'
# Plan

## Overview

Original plan text (FR-910).
An added clarifying sentence.
EOF
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v2"

  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << EOF
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/910-example/
started: 2026-09-26
updated: 2026-09-26
go_back_target: plan
go_back_reason: test fixture
go_back_from: analyze
go_back_prior_blob: $prior_blob
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| plan | done | | specs/910-example/plan.md |
| tasks | done | | |
| analyze | pending | | |
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --measure-rerun 2>/dev/null)

  if echo "$stdout" | grep_drain -F "re-run [tasks] after plan completed |"; then
    assert_pass "Test T9.10: downstream+done filter drops not-done 'analyze', keeps done 'tasks' (property under test)"
  else
    assert_fail "Test T9.10: expected 're-run [tasks] after plan completed |' (analyze dropped, not done), got: $stdout"
  fi
}

# Test: clarify-marker condition, included — specify:structural base
# cascade is [CLARIFY_COND, plan, checklist, tasks, analyze]; spec.md still
# has a [NEEDS CLARIFICATION marker, so clarify is included.
test_measure_rerun_clarify_marker_included() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  measure_rerun_git_init "$tmpdir"
  local feature_dir="$tmpdir/specs/911-example/"
  mkdir -p "$feature_dir"
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Some requirement (FR-911)**: original text.
EOF
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v1"
  local prior_blob
  prior_blob=$(git -C "$tmpdir" rev-parse HEAD:specs/911-example/spec.md)

  # structural-size change (>24 lines) that leaves a NEEDS CLARIFICATION marker.
  {
    echo "# Example Feature"
    echo ""
    echo "- **Some requirement (FR-911)**: original text."
    echo ""
    echo "[NEEDS CLARIFICATION: what is the retry limit?]"
    echo ""
    for i in $(seq 1 26); do
      echo "A clarifying sentence number $i."
    done
  } > "$feature_dir/spec.md"
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v2"

  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << EOF
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/911-example/
started: 2026-09-26
updated: 2026-09-26
go_back_target: specify
go_back_reason: test fixture
go_back_from: analyze
go_back_prior_blob: $prior_blob
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| specify | done | | specs/911-example/spec.md |
| clarify | done | | |
| plan | done | | |
| checklist | done | | |
| tasks | done | | |
| analyze | done | | |
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --measure-rerun 2>/dev/null)

  if echo "$stdout" | grep_drain -F "re-run [clarify → plan → checklist → tasks → analyze] after specify completed |"; then
    assert_pass "Test T9.11: clarify-marker condition included when spec.md still has [NEEDS CLARIFICATION (property under test)"
  else
    assert_fail "Test T9.11: expected clarify first in the recommended set when marker present, got: $stdout"
  fi
}

# Test: clarify-marker condition, excluded — same cascade row, but spec.md
# no longer has a [NEEDS CLARIFICATION marker, so clarify is dropped.
test_measure_rerun_clarify_marker_excluded() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  measure_rerun_git_init "$tmpdir"
  local feature_dir="$tmpdir/specs/912-example/"
  mkdir -p "$feature_dir"
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Some requirement (FR-912)**: original text.
EOF
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v1"
  local prior_blob
  prior_blob=$(git -C "$tmpdir" rev-parse HEAD:specs/912-example/spec.md)

  # structural-size change (>24 lines), no NEEDS CLARIFICATION marker anywhere.
  {
    echo "# Example Feature"
    echo ""
    echo "- **Some requirement (FR-912)**: original text."
    echo ""
    for i in $(seq 1 26); do
      echo "A clarifying sentence number $i."
    done
  } > "$feature_dir/spec.md"
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v2"

  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << EOF
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/912-example/
started: 2026-09-26
updated: 2026-09-26
go_back_target: specify
go_back_reason: test fixture
go_back_from: analyze
go_back_prior_blob: $prior_blob
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| specify | done | | specs/912-example/spec.md |
| clarify | done | | |
| plan | done | | |
| checklist | done | | |
| tasks | done | | |
| analyze | done | | |
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --measure-rerun 2>/dev/null)

  if echo "$stdout" | grep_drain -F "re-run [plan → checklist → tasks → analyze] after specify completed |"; then
    assert_pass "Test T9.12: clarify-marker condition excluded when spec.md has no [NEEDS CLARIFICATION (property under test)"
  else
    assert_fail "Test T9.12: expected clarify dropped from the recommended set when marker absent, got: $stdout"
  fi
}

# Task 10: Diff Baseline HEAD~1 Fallback (T015, T019) — a flow record missing
# go_back_prior_blob (written before the field existed, per schema's
# "Backward compatibility" section) falls back to HEAD~1 as the diff
# baseline and proceeds with normal size classification, instead of
# erroring or asking.
test_measure_rerun_head_tilde1_fallback() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  measure_rerun_git_init "$tmpdir"
  local feature_dir="$tmpdir/specs/930-example/"
  mkdir -p "$feature_dir"
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Some requirement (FR-930)**: original text.
EOF
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v1"

  # v2 (HEAD): minor change (M2<=4, M3=0, M5=0) relative to v1 (HEAD~1).
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Some requirement (FR-930)**: original text.

A clarifying sentence.
A second clarifying sentence.
EOF
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v2"

  # No go_back_prior_blob field at all.
  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/930-example/
started: 2026-09-26
updated: 2026-09-26
go_back_target: specify
go_back_reason: test fixture
go_back_from: plan
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| specify | done | | specs/930-example/spec.md |
| plan | done | | |
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --measure-rerun 2>/dev/null)

  if echo "$stdout" | grep_drain "changed minor"; then
    assert_pass "Test T10.1: missing go_back_prior_blob falls back to HEAD~1 diff baseline (property under test, FR-061)"
  else
    assert_fail "Test T10.1: expected 'changed minor' (HEAD~1 fallback classification) in output, got: $stdout"
  fi
}

# ============================================================
# Task 12 (flow-next-C4, flow-next-C5): --measure-rerun fails closed on a missing or invalid
# baseline, and canonicalizes a symlinked or ../ feature-dir before the HEAD lookup.
# Fixtures are real git repos in mktemp dirs, as in the Task 9 group above.
# ============================================================

# Init a throwaway repo with a committer identity (creates the directory if needed).
t12_git_init() {
  mkdir -p "$1"
  git -C "$1" init -q
  git -C "$1" config user.email "test@example.com"
  git -C "$1" config user.name "Test"
}

# Write a flow record for --measure-rerun: go_back_target specify, go_back_from plan, feature
# specs/001-x/. $2 is go_back_prior_blob; an empty $2 omits the field (the HEAD~1 fallback case).
t12_write_record() {
  local record="$1" prior_blob="$2" specify_note="${3:-}"
  {
    echo '---'
    echo 'status: active'
    echo 'flow: Full'
    echo 'isolation: worktree'
    echo 'worktree_path: ""'
    echo 'feature_dir: specs/001-x/'
    echo 'started: 2026-09-26'
    echo 'updated: 2026-09-26'
    echo 'go_back_target: specify'
    echo 'go_back_reason: test fixture'
    echo 'go_back_from: plan'
    if [ -n "$prior_blob" ]; then
      echo "go_back_prior_blob: $prior_blob"
    fi
    echo '---'
    echo ''
    echo '| Stage | Status | Note | Artifact |'
    echo '|-------|--------|------|----------|'
    echo '| brainstorm | done | | |'
    echo "| specify | done | $specify_note | specs/001-x/spec.md |"
    echo '| clarify | done | | |'
    echo '| plan | done | | |'
    echo '| analyze | done | | |'
  } > "$record"
}

# Expected HEAD-lookup result for specs/001-x/spec.md: v1 at HEAD~1, v2 at HEAD (M2=+1/-1, minor).
T12_EXPECTED_MINOR_LINE="NEXT re-run [analyze] after specify completed | WHY go-back-rerun-set proceeds with re-run [analyze] | SAY auto-decision: go-back-rerun-set = re-run [analyze] (size minor, M2=+1/-1, set of 1 stage) | THEN append \`auto-decision: go-back-rerun-set = re-run [analyze] (size minor, M2=+1/-1, set of 1 stage)\` to the specify row Note"

# Fail-closed contract for a missing or invalid baseline (flow-next-C4). Runs --measure-rerun and
# asserts exit 1, empty stdout, no M2= line on stdout, and the exact stderr reason.
# $1 test-name prefix, $2 feature dir, $3 flow record, $4 expected stderr line.
t12_assert_baseline_fails_closed() {
  local name="$1" feature_dir="$2" record="$3" expected_stderr="$4"
  local stdout exit_code=0 errfile mr_stderr
  errfile=$(mktemp)
  stdout=$("$FLOW_NEXT" "$feature_dir" "$record" --measure-rerun 2>"$errfile") || exit_code=$?
  mr_stderr=$(cat "$errfile")
  rm -f "$errfile"

  assert_exit_code "$exit_code" "1" "$name.1: exits 1 (missing or invalid baseline fails closed, flow-next-C4)"
  assert_stdout_empty "$stdout" "$name.2: prints nothing on stdout"
  if printf '%s\n' "$stdout" | grep_drain 'M2='; then
    assert_fail "$name.3: stdout has no M2= line (fabricated zero delta)"
    echo "    Got: $stdout"
  else
    assert_pass "$name.3: stdout has no M2= line (fabricated zero delta)"
  fi
  assert_stdout_exact "$mr_stderr" "$expected_stderr" "$name.4: stderr names the baseline defect and the file"
}

# Test T12.C4-missing: a baseline that cannot be found (no go_back_prior_blob and no HEAD~1 blob)
# is an error, not a zero delta (flow-next-C4). The control is a file present at HEAD~1 whose
# HEAD~1 fallback resolves, so the failure is attributable to the missing blob alone.
test_measure_rerun_missing_baseline_fails_closed() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  t12_git_init "$tmpdir"
  mkdir -p "$tmpdir/specs/001-x" "$tmpdir/specs/002-y"
  printf '# Spec\n\n- **Req (FR-001)**: first text.\n' > "$tmpdir/specs/001-x/spec.md"
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v1"
  # HEAD: 001-x changed (v2); 002-y is new in HEAD, so HEAD~1 has no blob for it.
  printf '# Spec\n\n- **Req (FR-001)**: second text.\n' > "$tmpdir/specs/001-x/spec.md"
  printf '# Spec\n\n- **Req (FR-002)**: new file.\n' > "$tmpdir/specs/002-y/spec.md"
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v2"

  local record="$tmpdir/flow-record.md"
  t12_write_record "$record" ""

  # Control: 001-x has a HEAD~1 blob, so the fallback resolves and the minor change is measured.
  local control_stdout control_exit=0
  control_stdout=$("$FLOW_NEXT" "$tmpdir/specs/001-x/" "$record" --measure-rerun 2>/dev/null) || control_exit=$?
  assert_exit_code "$control_exit" "0" "Test T12.C4-missing.control.1: 001-x with a HEAD~1 blob measures normally (exit 0)"
  assert_stdout_exact "$control_stdout" "$T12_EXPECTED_MINOR_LINE" "Test T12.C4-missing.control.2: 001-x HEAD~1 fallback gives the minor line (control)"

  t12_assert_baseline_fails_closed "Test T12.C4-missing" "$tmpdir/specs/002-y/" "$record" \
    "--measure-rerun: baseline missing for specs/002-y/spec.md: no go_back_prior_blob in the flow record and no HEAD~1 blob"
}

# Test T12.C4-missing-first-commit: the repo's only commit has the file, so there is no HEAD~1
# at all and the missing baseline must fail closed (flow-next-C4).
test_measure_rerun_missing_baseline_first_commit_fails_closed() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  t12_git_init "$tmpdir"
  mkdir -p "$tmpdir/specs/001-x"
  printf '# Spec\n\n- **Req (FR-001)**: only text.\n' > "$tmpdir/specs/001-x/spec.md"
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v1"

  local record="$tmpdir/flow-record.md"
  t12_write_record "$record" ""

  t12_assert_baseline_fails_closed "Test T12.C4-missing-first-commit" "$tmpdir/specs/001-x/" "$record" \
    "--measure-rerun: baseline missing for specs/001-x/spec.md: no go_back_prior_blob in the flow record and no HEAD~1 blob"
}

# Test T12.C4-invalid: a go_back_prior_blob that is not a blob in this repository fails closed
# (flow-next-C4). Control: the real v1 blob measures normally. Each invalid form is a different
# way the field can be wrong: a hash never written to the object store, an existing tree (an
# object, but not a blob), and a string that is not an object name at all.
test_measure_rerun_invalid_baseline_fails_closed() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  t12_git_init "$tmpdir"
  mkdir -p "$tmpdir/specs/001-x"
  printf '# Spec\n\n- **Req (FR-001)**: first text.\n' > "$tmpdir/specs/001-x/spec.md"
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v1"
  local v1_blob
  v1_blob=$(git -C "$tmpdir" rev-parse HEAD:specs/001-x/spec.md)
  printf '# Spec\n\n- **Req (FR-001)**: second text.\n' > "$tmpdir/specs/001-x/spec.md"
  git -C "$tmpdir" add -A
  git -C "$tmpdir" commit -q -m "v2"

  local record="$tmpdir/flow-record.md"
  t12_write_record "$record" "$v1_blob"
  local control_stdout control_exit=0
  control_stdout=$("$FLOW_NEXT" "$tmpdir/specs/001-x/" "$record" --measure-rerun 2>/dev/null) || control_exit=$?
  assert_exit_code "$control_exit" "0" "Test T12.C4-invalid.control.1: the real v1 blob measures normally (exit 0)"
  assert_stdout_exact "$control_stdout" "$T12_EXPECTED_MINOR_LINE" "Test T12.C4-invalid.control.2: the real v1 blob gives the minor line (control)"

  # Form 1: hash-object without -w (the blob is never written to the object store).
  printf 'never stored\n' > "$tmpdir/unstored.txt"
  local unstored_blob
  unstored_blob=$(git -C "$tmpdir" hash-object "$tmpdir/unstored.txt")
  t12_write_record "$record" "$unstored_blob"
  t12_assert_baseline_fails_closed "Test T12.C4-invalid.unstored" "$tmpdir/specs/001-x/" "$record" \
    "--measure-rerun: baseline invalid for specs/001-x/spec.md: go_back_prior_blob $unstored_blob is not a blob in this repository"

  # Form 2: a tree object (exists in the store, but is not a blob).
  local tree_oid
  tree_oid=$(git -C "$tmpdir" rev-parse HEAD:specs/001-x)
  t12_write_record "$record" "$tree_oid"
  t12_assert_baseline_fails_closed "Test T12.C4-invalid.tree" "$tmpdir/specs/001-x/" "$record" \
    "--measure-rerun: baseline invalid for specs/001-x/spec.md: go_back_prior_blob $tree_oid is not a blob in this repository"

  # Form 3: not an object name at all.
  t12_write_record "$record" "not-a-blob-oid"
  t12_assert_baseline_fails_closed "Test T12.C4-invalid.garbage" "$tmpdir/specs/001-x/" "$record" \
    "--measure-rerun: baseline invalid for specs/001-x/spec.md: go_back_prior_blob not-a-blob-oid is not a blob in this repository"
}

# Test T12.C5-paths: canonical, ../ and symlinked forms of the same feature-dir resolve to the
# same HEAD lookup (flow-next-C5). The control is the canonical physical path, which already
# works; the other three must produce the identical line.
test_measure_rerun_feature_dir_forms_same_head_lookup() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  t12_git_init "$tmpdir/repo"
  mkdir -p "$tmpdir/repo/specs/001-x" "$tmpdir/repo/docs"
  printf '# Spec\n\n- **Req (FR-001)**: first text.\n' > "$tmpdir/repo/specs/001-x/spec.md"
  git -C "$tmpdir/repo" add -A
  git -C "$tmpdir/repo" commit -q -m "v1"
  printf '# Spec\n\n- **Req (FR-001)**: second text.\n' > "$tmpdir/repo/specs/001-x/spec.md"
  git -C "$tmpdir/repo" add -A
  git -C "$tmpdir/repo" commit -q -m "v2"

  # Symlinked ancestor (repo-link -> repo) and symlinked leaf (feature-link -> specs/001-x).
  ln -s "$tmpdir/repo" "$tmpdir/repo-link"
  ln -s "$tmpdir/repo/specs/001-x" "$tmpdir/feature-link"

  local record="$tmpdir/flow-record.md"
  t12_write_record "$record" ""
  local physical_repo
  physical_repo=$(cd "$tmpdir/repo" && pwd -P)

  local out rc
  rc=0; out=$("$FLOW_NEXT" "$physical_repo/specs/001-x/" "$record" --measure-rerun 2>/dev/null) || rc=$?
  assert_exit_code "$rc" "0" "Test T12.C5-canonical.1: canonical physical feature-dir exits 0 (control)"
  assert_stdout_exact "$out" "$T12_EXPECTED_MINOR_LINE" "Test T12.C5-canonical.2: canonical physical feature-dir gives the minor line (control)"

  rc=0; out=$(cd "$tmpdir/repo/docs" && "$FLOW_NEXT" ../specs/001-x/ "$record" --measure-rerun 2>/dev/null) || rc=$?
  assert_exit_code "$rc" "0" "Test T12.C5-parent-relative.1: ../ feature-dir exits 0 (flow-next-C5)"
  assert_stdout_exact "$out" "$T12_EXPECTED_MINOR_LINE" "Test T12.C5-parent-relative.2: ../ feature-dir gives the same HEAD lookup as canonical (flow-next-C5)"

  rc=0; out=$("$FLOW_NEXT" "$tmpdir/repo-link/specs/001-x/" "$record" --measure-rerun 2>/dev/null) || rc=$?
  assert_exit_code "$rc" "0" "Test T12.C5-symlink-ancestor.1: symlinked-ancestor feature-dir exits 0 (flow-next-C5)"
  assert_stdout_exact "$out" "$T12_EXPECTED_MINOR_LINE" "Test T12.C5-symlink-ancestor.2: symlinked-ancestor feature-dir gives the same HEAD lookup as canonical (flow-next-C5)"

  rc=0; out=$("$FLOW_NEXT" "$tmpdir/feature-link/" "$record" --measure-rerun 2>/dev/null) || rc=$?
  assert_exit_code "$rc" "0" "Test T12.C5-symlink-leaf.1: symlinked-leaf feature-dir exits 0 (flow-next-C5)"
  assert_stdout_exact "$out" "$T12_EXPECTED_MINOR_LINE" "Test T12.C5-symlink-leaf.2: symlinked-leaf feature-dir gives the same HEAD lookup as canonical (flow-next-C5)"
}

# Task 11: Unreadable Flow Record Detection (T016, T020) — a record with
# invalid frontmatter YAML, a missing required field, or an out-of-enum
# status produces the FR-054 three-answer ASK at exit 0, instead of being
# silently treated as a normal readable record.
test_unreadable_record_invalid_yaml() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/920-invalid-yaml/"
  mkdir -p "$feature_dir"
  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: "Full
isolation: worktree
worktree_path: ""
feature_dir: specs/920-invalid-yaml/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| specify | pending | | |
EOF

  local stdout exit_code
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null)
  exit_code=$?

  assert_exit_code "$exit_code" "0" "Test T11.1a: invalid YAML frontmatter exits 0"

  if echo "$stdout" | grep_drain -F "ASK flow record unreadable: start fresh | pick another record | stop?"; then
    assert_pass "Test T11.1b: invalid YAML frontmatter produces the FR-054 three-answer ASK (property under test)"
  else
    assert_fail "Test T11.1b: expected FR-054 unreadable-record ASK, got: $stdout"
  fi

  if echo "$stdout" | grep_drain -i "yaml"; then
    assert_pass "Test T11.1c: WHY names the YAML problem"
  else
    assert_fail "Test T11.1c: expected WHY to name the YAML problem, got: $stdout"
  fi
}

test_unreadable_record_missing_required_field() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/920-missing-field/"
  mkdir -p "$feature_dir"
  local flow_record="$tmpdir/flow-record.md"
  # feature_dir is omitted from frontmatter (one of the six required fields:
  # status, flow, isolation, feature_dir, started, updated).
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| specify | pending | | |
EOF

  local stdout exit_code
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null)
  exit_code=$?

  assert_exit_code "$exit_code" "0" "Test T11.2a: missing required field exits 0"

  if echo "$stdout" | grep_drain -F "ASK flow record unreadable: start fresh | pick another record | stop?"; then
    assert_pass "Test T11.2b: missing required field (feature_dir) produces the FR-054 three-answer ASK (property under test)"
  else
    assert_fail "Test T11.2b: expected FR-054 unreadable-record ASK, got: $stdout"
  fi

  if echo "$stdout" | grep_drain "feature_dir"; then
    assert_pass "Test T11.2c: WHY names the missing field (feature_dir)"
  else
    assert_fail "Test T11.2c: expected WHY to name feature_dir, got: $stdout"
  fi
}

test_unreadable_record_bad_status_enum() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/920-bad-status/"
  mkdir -p "$feature_dir"
  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: bogus_status
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/920-bad-status/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| specify | pending | | |
EOF

  local stdout exit_code
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null)
  exit_code=$?

  assert_exit_code "$exit_code" "0" "Test T11.3a: out-of-enum status exits 0"

  if echo "$stdout" | grep_drain -F "ASK flow record unreadable: start fresh | pick another record | stop?"; then
    assert_pass "Test T11.3b: out-of-enum status produces the FR-054 three-answer ASK (property under test)"
  else
    assert_fail "Test T11.3b: expected FR-054 unreadable-record ASK, got: $stdout"
  fi

  if echo "$stdout" | grep_drain "status"; then
    assert_pass "Test T11.3c: WHY names the status problem"
  else
    assert_fail "Test T11.3c: expected WHY to name the status problem, got: $stdout"
  fi
}

# Task 12: sdd_plan_path Read-or-Derive (T017, T021) — when the flow record
# carries sdd_plan_path, the Sliceability and Coverage Gate MUST read the
# plan from that path instead of re-deriving the conventional
# <feature-dir>/<basename>-sdd-plan.md path; when the field is absent, the
# conventional path is derived without error (existing behavior, guarded
# here as a regression check).
test_sdd_plan_path_read_when_present() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/940-example/"
  mkdir -p "$feature_dir/custom-plans"

  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Test Feature (FR-940)**: Example feature for testing.
EOF

  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

- [ ] T940
EOF

  # The plan lives OUTSIDE the conventional path; the conventional path
  # specs/940-example/940-example-sdd-plan.md is never created, so a gate
  # pass here can only happen if flow-next read sdd_plan_path.
  local custom_plan="$feature_dir/custom-plans/alt-sdd-plan.md"
  cat > "$custom_plan" << 'EOF'
# Plan

## Task 1 (T940)
Some content for task 1.
EOF

  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/940-example/
started: 2026-09-26
updated: 2026-09-26
sdd_plan_path: specs/940-example/custom-plans/alt-sdd-plan.md
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| bridge | done | plan-accepted | |
| build | pending | | |
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null)

  if echo "$stdout" | grep_drain "NEXT build"; then
    assert_pass "Test T12.1: sdd_plan_path present is read instead of re-derived (property under test, FR-065)"
  else
    assert_fail "Test T12.1: expected NEXT build (gate reading sdd_plan_path), got: $stdout"
  fi
}

test_sdd_plan_path_absent_derives_conventional() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/941-example/"
  mkdir -p "$feature_dir"

  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Test Feature (FR-941)**: Example feature for testing.
EOF

  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

- [ ] T941
EOF

  # Conventional path; no sdd_plan_path field in the record at all.
  local plan_file="$feature_dir/941-example-sdd-plan.md"
  cat > "$plan_file" << 'EOF'
# Plan

## Task 1 (T941)
Some content for task 1.
EOF

  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/941-example/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| bridge | done | plan-accepted | |
| build | pending | | |
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null)

  if echo "$stdout" | grep_drain "NEXT build"; then
    assert_pass "Test T12.2: sdd_plan_path absent derives conventional path without error (regression guard, FR-065)"
  else
    assert_fail "Test T12.2: expected NEXT build (conventional-path derivation), got: $stdout"
  fi
}

# Task 11 addendum (controller ruling): Malformed Stage Table body rows (a bad
# Status value, or a `skipped` row with an empty Note) are a narrower failure
# than a whole-record parse failure (schema:138-145) — flow-next MUST exclude
# the malformed row from pending/done evaluation and append
# "; malformed row: <Stage>: <problem>" to the WHY of whatever single stdout
# line it already prints, rather than emitting the FR-054 whole-record ASK.
test_malformed_body_row_excluded_and_reported() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  # Case 1: bad Status value on the 'specify' row.
  local feature_dir="$tmpdir/specs/950-bad-status-row/"
  mkdir -p "$feature_dir"
  local flow_record="$tmpdir/fr1.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/950-bad-status-row/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| specify | bogus_status | | |
| clarify | pending | | |
EOF

  local stdout1 lines1
  stdout1=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null)
  # Lines carrying the malformed-row report specifically, not the whole
  # stdout line count: since 'clarify' (the reported stage here, after
  # excluding the malformed 'specify' row) is also the first of the five
  # design stages neither done nor skipped, Task 21 (T094) legitimately
  # appends its own separate model-guidance: line after this one -- a
  # second stdout line is correct here, not a regression of this property.
  # What this check still guards: the malformed-row append mechanism
  # itself never splits its report across lines or duplicates it.
  lines1=$(printf '%s\n' "$stdout1" | grep -c "malformed row: specify:" 2>/dev/null) || lines1=0

  if echo "$stdout1" | grep_drain "NEXT clarify" && echo "$stdout1" | grep_drain -F "malformed row: specify:"; then
    assert_pass "Test T11.4a: bad Status value row excluded from evaluation and reported (property under test)"
  else
    assert_fail "Test T11.4a: expected NEXT clarify with 'malformed row: specify:' in WHY, got: $stdout1"
  fi

  if [ "$lines1" = "1" ]; then
    assert_pass "Test T11.4b: bad-Status-row report stays confined to a single stdout line (contract)"
  else
    assert_fail "Test T11.4b: expected the malformed-row report on exactly one line, got $lines1: $stdout1"
  fi

  # Case 2: 'skipped' row with an empty Note.
  local feature_dir2="$tmpdir/specs/951-skipped-no-note/"
  mkdir -p "$feature_dir2"
  local flow_record2="$tmpdir/fr2.md"
  cat > "$flow_record2" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/951-skipped-no-note/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| specify | skipped | | |
| clarify | pending | | |
EOF

  local stdout2 lines2
  stdout2=$("$FLOW_NEXT" "$feature_dir2" "$flow_record2" 2>/dev/null)
  # See the Case 1 comment above: same reasoning, 'clarify' legitimately
  # gets its own separate model-guidance: line here too (Task 21, T094).
  lines2=$(printf '%s\n' "$stdout2" | grep -c "malformed row: specify:" 2>/dev/null) || lines2=0

  if echo "$stdout2" | grep_drain "NEXT clarify" && echo "$stdout2" | grep_drain -F "malformed row: specify:"; then
    assert_pass "Test T11.4c: skipped row with empty Note excluded from evaluation and reported (property under test)"
  else
    assert_fail "Test T11.4c: expected NEXT clarify with 'malformed row: specify:' in WHY, got: $stdout2"
  fi

  if [ "$lines2" = "1" ]; then
    assert_pass "Test T11.4d: skipped-no-Note report stays confined to a single stdout line (contract)"
  else
    assert_fail "Test T11.4d: expected the malformed-row report on exactly one line, got $lines2: $stdout2"
  fi
}

# Fix round 1 (Task 11 review): the quote-parity heuristic for "invalid YAML
# frontmatter" missed an unclosed flow sequence, a duplicate colon, and a
# missing frontmatter terminator, all of which silently proceeded as
# readable. Controller ruling replaces it with strict validation against the
# schema's flat grammar (contracts/flow-record-schema.md). These four tests
# are the three missed shapes plus a regression guard that the schema's own
# example (trailing `# comment`s, `worktree_path: ""`) stays readable.

test_frontmatter_grammar_unclosed_flow_sequence() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/960-unclosed-bracket/"
  mkdir -p "$feature_dir"
  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: [Full, Something
isolation: worktree
worktree_path: ""
feature_dir: specs/960-unclosed-bracket/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| specify | pending | | |
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null)

  if echo "$stdout" | grep_drain -F "ASK flow record unreadable: start fresh | pick another record | stop?"; then
    assert_pass "Test T11.5a: unclosed flow sequence ([Full, Something) is caught as invalid YAML (property under test)"
  else
    assert_fail "Test T11.5a: expected FR-054 unreadable-record ASK, got: $stdout"
  fi
}

test_frontmatter_grammar_duplicate_colon() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/961-dup-colon/"
  mkdir -p "$feature_dir"
  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active: extra
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/961-dup-colon/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| specify | pending | | |
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null)

  if echo "$stdout" | grep_drain -F "ASK flow record unreadable: start fresh | pick another record | stop?"; then
    assert_pass "Test T11.5b: duplicate colon (status: active: extra) is caught as invalid YAML (property under test)"
  else
    assert_fail "Test T11.5b: expected FR-054 unreadable-record ASK, got: $stdout"
  fi
}

test_frontmatter_grammar_missing_terminator() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/962-missing-terminator/"
  mkdir -p "$feature_dir"
  local flow_record="$tmpdir/flow-record.md"
  # No closing '---' at all — EOF right after the six required fields.
  printf '%s\n' \
    '---' \
    'status: active' \
    'flow: Full' \
    'isolation: worktree' \
    'worktree_path: ""' \
    'feature_dir: specs/962-missing-terminator/' \
    'started: 2026-09-26' \
    'updated: 2026-09-26' > "$flow_record"

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null)

  if echo "$stdout" | grep_drain -F "ASK flow record unreadable: start fresh | pick another record | stop?" && echo "$stdout" | grep_drain "missing closing ---"; then
    assert_pass "Test T11.5c: missing closing --- terminator is caught as invalid YAML (property under test)"
  else
    assert_fail "Test T11.5c: expected FR-054 unreadable-record ASK naming the missing closing ---, got: $stdout"
  fi
}

test_frontmatter_schema_example_stays_readable() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/963-schema-example/"
  mkdir -p "$feature_dir"
  local flow_record="$tmpdir/flow-record.md"
  # Verbatim shape of contracts/flow-record-schema.md's own frontmatter
  # example: trailing `# comment`s and an empty-string quoted value
  # (worktree_path: "").
  cat > "$flow_record" << 'EOF'
---
status: active       # active | complete | abandoned
flow: Full            # Full | Superpowers Only | Spec to Build | Spec Kit Plan Only | Other
isolation: worktree   # worktree | checkout
worktree_path: ""      # relative to the main checkout, never absolute; "" when isolation: checkout
feature_dir: specs/963-schema-example/
started: 2026-09-24
updated: 2026-09-24
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| specify | pending | | |
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null)

  if echo "$stdout" | grep_drain -F "ASK flow record unreadable"; then
    assert_fail "Test T11.5d: schema's own example must stay readable, got: $stdout"
  elif echo "$stdout" | grep_drain "NEXT specify"; then
    assert_pass "Test T11.5d: schema's own example (trailing comments, worktree_path: \"\") stays readable (property under test)"
  else
    assert_fail "Test T11.5d: expected NEXT specify (ordinary readable record), got: $stdout"
  fi
}

# Minor fold-in #2 (Task 11 review round 1): sdd_plan_path present but the
# file missing must reuse the gate's existing fail-closed ASK, naming that
# path.
test_sdd_plan_path_present_but_file_missing() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/970-missing-plan/"
  mkdir -p "$feature_dir"
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Test Feature (FR-970)**: Example feature for testing.
EOF
  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

- [ ] T970
EOF

  # sdd_plan_path present, but the file it names is never created.
  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/970-missing-plan/
started: 2026-09-26
updated: 2026-09-26
sdd_plan_path: specs/970-missing-plan/does-not-exist-plan.md
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| bridge | done | plan-accepted | |
| build | pending | | |
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null)

  if echo "$stdout" | grep_drain -F "ASK Sliceability and Coverage Gate not evaluated" && echo "$stdout" | grep_drain -F "does-not-exist-plan.md"; then
    assert_pass "Test T12.3: sdd_plan_path present but file missing reuses the fail-closed gate ASK, naming that path (property under test)"
  else
    assert_fail "Test T12.3: expected gate-failed ASK naming does-not-exist-plan.md, got: $stdout"
  fi
}

# Fix round 2 (Task 11 review round 2, controller-confirmed Important
# finding): frontmatter value reads were not quote-aware — a quoted value
# like status: "active" was rejected, and the comment-strip corrupted a
# quoted value containing ' #' (status: "active #2" -> '"active). Every
# frontmatter field read (the six required fields, go_back_*,
# sdd_plan_path) must go through one shared, quote-aware value-reading
# helper. Controller also OVERRULED the round-2 re-review's "Critical"
# finding: an UNQUOTED free-text value containing ': ' (e.g.
# go_back_reason: spec.md: needs rework) is genuinely invalid YAML (real
# YAML parsers reject it — "mapping values are not allowed here") and MUST
# keep being rejected; writers must quote such values. Test 5 below pins
# that this stays rejected.

test_frontmatter_quoted_status_readable() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/990-quoted-status/"
  mkdir -p "$feature_dir"
  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: "active"
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/990-quoted-status/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| specify | pending | | |
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null)

  if echo "$stdout" | grep_drain -F "ASK flow record unreadable"; then
    assert_fail "Test T11.6a: quoted status: \"active\" must be readable (valid YAML), got: $stdout"
  elif echo "$stdout" | grep_drain "NEXT specify"; then
    assert_pass "Test T11.6a: quoted status: \"active\" is readable (property under test)"
  else
    assert_fail "Test T11.6a: expected NEXT specify (ordinary readable record), got: $stdout"
  fi
}

test_frontmatter_quoted_value_preserves_embedded_hash() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/991-quoted-hash/"
  mkdir -p "$feature_dir"
  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: "active #2"
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/991-quoted-hash/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| specify | pending | | |
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null)

  if echo "$stdout" | grep_drain -F "status 'active #2' is not one of active/complete/abandoned"; then
    assert_pass "Test T11.6b: quoted value containing ' #' is preserved verbatim, not corrupted (property under test)"
  else
    assert_fail "Test T11.6b: expected status 'active #2' is not one of ... verbatim in WHY, got: $stdout"
  fi
}

test_frontmatter_quoted_go_back_reason_readable() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/992-quoted-reason/"
  mkdir -p "$feature_dir"
  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/992-quoted-reason/
started: 2026-09-26
updated: 2026-09-26
go_back_reason: "spec.md: needs rework"
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| specify | pending | | |
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null)

  if echo "$stdout" | grep_drain -F "ASK flow record unreadable"; then
    assert_fail "Test T11.6c: quoted go_back_reason containing ': ' must be readable, got: $stdout"
  elif echo "$stdout" | grep_drain "NEXT specify"; then
    assert_pass "Test T11.6c: quoted go_back_reason containing ': ' is readable (property under test)"
  else
    assert_fail "Test T11.6c: expected NEXT specify (ordinary readable record), got: $stdout"
  fi
}

test_frontmatter_quoted_sdd_plan_path_used() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/993-quoted-plan/"
  mkdir -p "$feature_dir/custom-plans"
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Test Feature (FR-993)**: Example feature for testing.
EOF
  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

- [ ] T993
EOF
  local custom_plan="$feature_dir/custom-plans/alt-sdd-plan.md"
  cat > "$custom_plan" << 'EOF'
# Plan

## Task 1 (T993)
Some content for task 1.
EOF

  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/993-quoted-plan/
started: 2026-09-26
updated: 2026-09-26
sdd_plan_path: "specs/993-quoted-plan/custom-plans/alt-sdd-plan.md"
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| bridge | done | plan-accepted | |
| build | pending | | |
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null)

  if echo "$stdout" | grep_drain "NEXT build"; then
    assert_pass "Test T12.4: quoted sdd_plan_path is used as the (quote-stripped) path (property under test)"
  else
    assert_fail "Test T12.4: expected NEXT build (gate reading the quote-stripped sdd_plan_path), got: $stdout"
  fi
}

test_frontmatter_unquoted_colon_free_text_still_rejected() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/994-unquoted-reason/"
  mkdir -p "$feature_dir"
  local flow_record="$tmpdir/flow-record.md"
  # Controller ruling (round 2): this is genuinely invalid YAML (PyYAML:
  # "mapping values are not allowed here") and must stay rejected — writers
  # quote free text containing a colon.
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/994-unquoted-reason/
started: 2026-09-26
updated: 2026-09-26
go_back_reason: spec.md: needs rework
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| specify | pending | | |
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" 2>/dev/null)

  if echo "$stdout" | grep_drain -F "ASK flow record unreadable"; then
    assert_pass "Test T11.6e: unquoted free-text colon stays rejected (regression pin, controller ruling)"
  else
    assert_fail "Test T11.6e: expected FR-054 unreadable-record ASK, got: $stdout"
  fi
}

# ============================================================
# Task 21 (T094-T097): model-guidance: lines at the design point (FR-067)
# and build point (FR-068). Exact text verbatim from
# contracts/flow-next-cli.md ("Output — model-guidance: lines", Amendment
# 2026-09-26 round 26), reconstructed by joining the contract's wrapped
# fence lines with single spaces.
# ============================================================

MG_DESIGN_LINE="model-guidance: recommend switching this session to /model opus for solution design and planning; stays in effect until the build handoff (Opus Guidance In Delivered Flow Only, D56)"
MG_BUILD_LINE="model-guidance: switch this session to a cheaper model (e.g. /model sonnet); SDD dispatches each plan task through the plan's supespec routing preamble (resolve-route), and picks the most capable model for its final review, unless your project caps dispatch tiers"
# Task 61 (M1): the same line for a build with no bridge row done (the Superpowers Only flow has no bridge, so its
# plan has no Tier lines and no routing preamble): it names SDD's own Model Selection instead of the preamble.
MG_BUILD_LINE_SDD_NATIVE="model-guidance: switch this session to a cheaper model (e.g. /model sonnet); SDD chooses each task's model by its own Model Selection guidance and picks the most capable model for its final review, unless your project caps dispatch tiers"

# Asserts the model-guidance shape (r27-high-09; operator-approved D-r33-4 and D-r33-7). Stdout is exactly ONE line.
# - Primary is the S1 `ASK ...`: the guidance is its final ` | SAY <text>` segment.
# - Primary is `NEXT <stage> | WHY <why>`: the same NEXT line plus ` | SAY <text> | THEN append `model-guidance: shown` to the <stage>
#   row Note`, an inline warning, never an ASK.
# The guidance argument is the full `model-guidance: ...` text; the whole line is matched, not a substring.
assert_primary_then_guidance() {
  local stdout="$1"
  local expected_primary="$2"
  local expected_guidance="$3"
  local test_name="$4"
  local line_count expected rest stage

  line_count=$(printf '%s\n' "$stdout" | wc -l | tr -d ' ')
  case "$expected_primary" in
    ASK*) expected="${expected_primary} | SAY ${expected_guidance}" ;;
    *)
      rest="${expected_primary#NEXT }"; stage="${rest%% | *}"; rest="${rest#* | WHY }"
      expected="${expected_primary} | SAY ${expected_guidance} | THEN append \`model-guidance: shown\` to the ${stage} row Note" ;;
  esac

  if [ "$line_count" = "1" ] && [ "$stdout" = "$expected" ]; then
    assert_pass "$test_name"
  else
    assert_fail "$test_name"
    echo "    Expected (one line): $expected"
    echo "    Got ($line_count lines): $stdout"
  fi
}

# Asserts stdout is exactly the one given primary line, with no
# model-guidance line appended (suppressed, or not applicable).
assert_primary_only_no_guidance() {
  local stdout="$1"
  local expected_primary="$2"
  local test_name="$3"

  if [ "$stdout" = "$expected_primary" ]; then
    assert_pass "$test_name"
  else
    assert_fail "$test_name"
    echo "    Expected (exactly, no guidance line): $expected_primary"
    echo "    Got: $stdout"
  fi
}

test_model_guidance_design_point() {
  local FLOW_NEXT="$FLOW_NEXT_REAL"  # raw script: these tests assert the guidance shapes
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  # D1: Full flow at brainstorm (first of the five design stages, nothing
  # done/skipped yet) -> design line emitted after "NEXT brainstorm".
  local fd1="$tmpdir/specs/960-full-brainstorm/"
  mkdir -p "$fd1"
  local fr1="$tmpdir/fr1.md"
  cat > "$fr1" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/960-full-brainstorm/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | pending | | |
| specify | pending | | |
EOF
  local stdout1
  stdout1=$("$FLOW_NEXT" "$fd1" "$fr1" 2>/dev/null)
  assert_primary_then_guidance "$stdout1" "NEXT brainstorm | WHY this stage needs to run" \
    "$MG_DESIGN_LINE" \
    "Test T094.1: Full flow at brainstorm emits design-point model-guidance line (property under test)"

  # D2: Spec Kit Plan Only at specify (no brainstorm in this flow; specify
  # is the first of the five present and neither done nor skipped).
  local fd2="$tmpdir/specs/961-skpo-specify/"
  mkdir -p "$fd2"
  local fr2="$tmpdir/fr2.md"
  cat > "$fr2" << 'EOF'
---
status: active
flow: Spec Kit Plan Only
isolation: worktree
worktree_path: ""
feature_dir: specs/961-skpo-specify/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| specify | pending | | |
EOF
  local stdout2
  stdout2=$("$FLOW_NEXT" "$fd2" "$fr2" 2>/dev/null)
  assert_primary_then_guidance "$stdout2" "NEXT specify | WHY this stage needs to run" \
    "$MG_DESIGN_LINE" \
    "Test T094.2: Spec Kit Plan Only at specify emits design-point model-guidance line (property under test)"

  # D3: Superpowers Only, brainstorm skipped -> writing-plans is next and
  # is the first of the five present that is neither done nor skipped
  # (specify/clarify/plan are absent from this flow's stage list).
  local fd3="$tmpdir/specs/962-superpowers-only/"
  mkdir -p "$fd3"
  local fr3="$tmpdir/fr3.md"
  cat > "$fr3" << 'EOF'
---
status: active
flow: Superpowers Only
isolation: worktree
worktree_path: ""
feature_dir: specs/962-superpowers-only/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | skipped | auto: no brainstorm needed | |
| writing-plans | pending | | |
EOF
  local stdout3
  stdout3=$("$FLOW_NEXT" "$fd3" "$fr3" 2>/dev/null)
  assert_primary_then_guidance "$stdout3" "NEXT writing-plans | WHY this stage needs to run" \
    "$MG_DESIGN_LINE" \
    "Test T094.3: Superpowers Only with brainstorm skipped emits design-point line on writing-plans (property under test)"

  # D4: mid-flow start at plan (specify done, clarify skipped, plan is the
  # first of the five present that is neither done nor skipped).
  local fd4="$tmpdir/specs/963-midflow-plan/"
  mkdir -p "$fd4"
  local fr4="$tmpdir/fr4.md"
  cat > "$fr4" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/963-midflow-plan/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| specify | done | | |
| clarify | skipped | auto: no markers | |
| plan | pending | | |
EOF
  local stdout4
  stdout4=$("$FLOW_NEXT" "$fd4" "$fr4" 2>/dev/null)
  assert_primary_then_guidance "$stdout4" "NEXT plan | WHY this stage needs to run" \
    "$MG_DESIGN_LINE" \
    "Test T094.4: mid-flow start at plan emits design-point model-guidance line (property under test)"

  # D5: the design-point line can follow an ASK line too, not only NEXT.
  # Full flow, brainstorm done -> S1 seam ASK about specify; specify is the
  # first of the five neither done nor skipped, so the design line follows
  # the ASK, and the ASK line itself is unchanged and still first.
  local fd5="$tmpdir/specs/964-s1-ask-design/"
  mkdir -p "$fd5"
  local fr5="$tmpdir/fr5.md"
  cat > "$fr5" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/964-s1-ask-design/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| specify | pending | | |
| clarify | pending | | |
EOF
  local stdout5
  stdout5=$("$FLOW_NEXT" "$fd5" "$fr5" 2>/dev/null)
  assert_primary_then_guidance "$stdout5" \
    "ASK continue with Spec Kit specify or another path? | WHY Brainstorm-to-Specify Seam (S1): brainstorm complete, specify next" \
    "$MG_DESIGN_LINE" \
    "Test T094.5: design-point line follows the S1 seam ASK line, which stays unchanged and first (property under test)"

  # D6: suppression via the reported row's OWN Note already carrying
  # "model-guidance: shown" (a pending, non-skipped row -- allowed by the
  # round-26 Note conventions).
  local fd6="$tmpdir/specs/965-suppress-own-row/"
  mkdir -p "$fd6"
  local fr6="$tmpdir/fr6.md"
  cat > "$fr6" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/965-suppress-own-row/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | pending | model-guidance: shown | |
| specify | pending | | |
EOF
  local stdout6
  stdout6=$("$FLOW_NEXT" "$fd6" "$fr6" 2>/dev/null)
  assert_primary_only_no_guidance "$stdout6" "NEXT brainstorm | WHY this stage needs to run" \
    "Test T094.6: design line suppressed when the reported row's own Note already contains 'model-guidance: shown' (property under test)"

  # D7: shown-then-skipped fixture (round-26 remediation, third-reviewer
  # finding Q13) -- the design line was shown on brainstorm, brainstorm was
  # then skipped, and specify (a DIFFERENT one of the five, with an empty
  # Note of its own) is next. The suite MUST assert no re-emission: the
  # scan covers every one of the five present rows, not only the reported
  # one.
  local fd7="$tmpdir/specs/966-shown-then-skipped/"
  mkdir -p "$fd7"
  local fr7="$tmpdir/fr7.md"
  cat > "$fr7" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/966-shown-then-skipped/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | skipped | model-guidance: shown; auto: operator skipped after seeing guidance | |
| specify | pending | | |
| clarify | pending | | |
EOF
  local stdout7
  stdout7=$("$FLOW_NEXT" "$fd7" "$fr7" 2>/dev/null)
  assert_primary_only_no_guidance "$stdout7" "NEXT specify | WHY this stage needs to run" \
    "Test T094.7: shown-then-skipped fixture -- design line does not re-emit on specify because brainstorm's row still carries 'model-guidance: shown' (property under test, controller ruling: scan all five rows, not only the target)"

  # D8: never emitted once all five design stages present in this run are
  # done/skipped -- next pending stage (checklist) is not one of the five.
  local fd8="$tmpdir/specs/967-all-design-done/"
  mkdir -p "$fd8"
  local fr8="$tmpdir/fr8.md"
  cat > "$fr8" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/967-all-design-done/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| specify | done | | |
| clarify | skipped | auto: no markers | |
| plan | done | | |
| checklist | pending | | |
EOF
  local stdout8
  stdout8=$("$FLOW_NEXT" "$fd8" "$fr8" 2>/dev/null)
  assert_primary_only_no_guidance "$stdout8" "NEXT checklist | WHY this stage needs to run" \
    "Test T094.8: no design-point line once all five design stages are done/skipped (property under test)"
}

test_model_guidance_build_point() {
  local FLOW_NEXT="$FLOW_NEXT_REAL"  # raw script: these tests assert the guidance shapes
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  # B1: next stage is literally 'build' -> build-point line emitted.
  local fd1="$tmpdir/specs/970-build-next/"
  mkdir -p "$fd1"
  local fr1="$tmpdir/fr1.md"
  cat > "$fr1" << 'EOF'
---
status: active
flow: Superpowers Only
isolation: worktree
worktree_path: ""
feature_dir: specs/970-build-next/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| writing-plans | done | | |
| build | pending | | |
EOF
  wa_artifact "$fr1"
  local stdout1
  stdout1=$("$FLOW_NEXT" "$fd1" "$fr1" 2>/dev/null)
  assert_primary_then_guidance "$stdout1" "NEXT build | WHY this stage needs to run" \
    "$MG_BUILD_LINE_SDD_NATIVE" \
    "Test T095.1: next stage literally 'build' emits build-point model-guidance line (property under test)"

  # B2: next stage is 'implement' (Spec Kit's own build path) -> never
  # emitted (Build Path Recorded By Stage Name, FR-071).
  local fd2="$tmpdir/specs/971-implement-next/"
  mkdir -p "$fd2"
  local fr2="$tmpdir/fr2.md"
  cat > "$fr2" << 'EOF'
---
status: active
flow: Spec Kit Plan Only
isolation: worktree
worktree_path: ""
feature_dir: specs/971-implement-next/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| specify | done | | |
| plan | done | | |
| implement | pending | | |
EOF
  local stdout2
  stdout2=$("$FLOW_NEXT" "$fd2" "$fr2" 2>/dev/null)
  assert_primary_only_no_guidance "$stdout2" "NEXT implement | WHY this stage needs to run" \
    "Test T095.2: next stage 'implement' never gets the build-point line (property under test)"

  # B3: next stage is 'executing-plans' (the new round-26 stage name) ->
  # never emitted, AND parsing must accept this new Stage Catalogue entry
  # without a malformed-row report (T096).
  local fd3="$tmpdir/specs/972-executing-plans-next/"
  mkdir -p "$fd3"
  local fr3="$tmpdir/fr3.md"
  cat > "$fr3" << 'EOF'
---
status: active
flow: Spec Kit Plan Only
isolation: worktree
worktree_path: ""
feature_dir: specs/972-executing-plans-next/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| specify | done | | |
| plan | done | | |
| executing-plans | pending | | |
EOF
  local stdout3
  stdout3=$("$FLOW_NEXT" "$fd3" "$fr3" 2>/dev/null)
  assert_primary_only_no_guidance "$stdout3" "NEXT executing-plans | WHY this stage needs to run" \
    "Test T095.3: next stage 'executing-plans' never gets the build-point line (property under test)"
  if printf '%s\n' "$stdout3" | grep_drain "malformed row:"; then
    assert_fail "Test T096.1: 'executing-plans' Stage Catalogue entry parses without a malformed-row report"
    echo "    Got: $stdout3"
  else
    assert_pass "Test T096.1: 'executing-plans' Stage Catalogue entry parses without a malformed-row report"
  fi

  # B4: suppression via the 'build' row's own Note already carrying
  # "model-guidance: shown".
  local fd4="$tmpdir/specs/973-build-suppressed/"
  mkdir -p "$fd4"
  local fr4="$tmpdir/fr4.md"
  cat > "$fr4" << 'EOF'
---
status: active
flow: Superpowers Only
isolation: worktree
worktree_path: ""
feature_dir: specs/973-build-suppressed/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| writing-plans | done | | |
| build | pending | model-guidance: shown | |
EOF
  wa_artifact "$fr4"
  local stdout4
  stdout4=$("$FLOW_NEXT" "$fd4" "$fr4" 2>/dev/null)
  assert_primary_only_no_guidance "$stdout4" "NEXT build | WHY this stage needs to run" \
    "Test T095.4: build-point line suppressed when the 'build' row's own Note already contains 'model-guidance: shown' (property under test)"
}

test_model_guidance_note_parsing_joined_conventions() {
  local FLOW_NEXT="$FLOW_NEXT_REAL"  # raw script: these tests assert the guidance shapes
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  # T096: a non-skipped row's Note carrying both round-26 conventions
  # joined with "; " in write order ("model-guidance: shown" then
  # "constitution-carried: ...") must parse cleanly (no malformed-row
  # report) and must not itself suppress an unrelated build-point emission
  # on a later, different row.
  local fd="$tmpdir/specs/974-joined-note-running-row/"
  mkdir -p "$fd"
  local fr="$tmpdir/fr.md"
  cat > "$fr" << 'EOF'
---
status: active
flow: Superpowers Only
isolation: worktree
worktree_path: ""
feature_dir: specs/974-joined-note-running-row/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| writing-plans | running | model-guidance: shown; constitution-carried: Test-First (Principle II) | |
| build | pending | | |
EOF
  local stdout
  stdout=$("$FLOW_NEXT" "$fd" "$fr" 2>/dev/null)

  if printf '%s\n' "$stdout" | grep_drain "malformed row:"; then
    assert_fail "Test T096.2: joined 'model-guidance: shown; constitution-carried: ...' Note on a running row parses without a malformed-row report"
    echo "    Got: $stdout"
  else
    assert_pass "Test T096.2: joined 'model-guidance: shown; constitution-carried: ...' Note on a running row parses without a malformed-row report"
  fi

  # Task 10 realignment (flow-next-C1, Stalled-Stage Resume R-1): the running writing-plans row
  # above is now the NEXT stage, so build's line cannot be checked against it. The property under
  # test is unchanged: a joined Note on a non-build row must not suppress build's line. Here that
  # row is done, so build is the NEXT stage and must still carry its build-point line.
  local fr_build="$tmpdir/fr-build.md"
  cat > "$fr_build" << 'EOF'
---
status: active
flow: Superpowers Only
isolation: worktree
worktree_path: ""
feature_dir: specs/974-joined-note-running-row/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| writing-plans | done | model-guidance: shown; constitution-carried: Test-First (Principle II) | |
| build | pending | | |
EOF
  wa_artifact "$fr_build"
  local stdout_build
  stdout_build=$("$FLOW_NEXT" "$fd" "$fr_build" 2>/dev/null)

  assert_primary_then_guidance "$stdout_build" "NEXT build | WHY this stage needs to run" \
    "$MG_BUILD_LINE_SDD_NATIVE" \
    "Test T096.3: joined-convention Note on an unrelated row does not suppress the build-point line for 'build' (property under test)"
}

# ------------------------------------------------------------------------
# RED addendum (controller ruling, post-T094-T097 RED): the build-point
# line must fire on BOTH ways "NEXT build" can be reported -- the generic
# first-pending path (already covered by Test T095.1) and the bridge
# Sliceability and Coverage Gate PASS path (`NEXT build | WHY Sliceability
# and Coverage Gate passed (K=...)`) -- but must NOT fire on the gate-FAIL
# ASK, since build is not being entered there and the operator is still
# answering the gate question.
# ------------------------------------------------------------------------
test_model_guidance_build_point_gate_paths() {
  local FLOW_NEXT="$FLOW_NEXT_REAL"  # raw script: these tests assert the guidance shapes
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  # Gate-PASS fixture (mirrors test_gate_pass_path's shape): bridge done,
  # build pending, plan headings match tasks.md exactly -> gate passes.
  local feature_dir_gateok="$tmpdir/specs/980-gate-pass-mg/"
  mkdir -p "$feature_dir_gateok"
  cat > "$feature_dir_gateok/spec.md" << 'EOF'
# Example Feature

- **Test Feature (FR-980)**: Example feature for testing.
EOF
  cat > "$feature_dir_gateok/tasks.md" << 'EOF'
# Tasks

- [ ] T980
EOF
  local plan_file_gateok="$feature_dir_gateok/980-gate-pass-mg-sdd-plan.md"
  cat > "$plan_file_gateok" << 'EOF'
# Plan

## Task 1 (T980)
Some content for task 1.
EOF
  local flow_record_gateok="$tmpdir/flow-record-pass.md"
  cat > "$flow_record_gateok" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/980-gate-pass-mg/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| bridge | done | plan-accepted | |
| build | pending | | |
EOF
  local stdout_pass
  pa_bind "$flow_record_gateok" "$plan_file_gateok"
  stdout_pass=$("$FLOW_NEXT" "$feature_dir_gateok" "$flow_record_gateok" 2>/dev/null)
  assert_primary_then_guidance "$stdout_pass" \
    "NEXT build | WHY Sliceability and Coverage Gate passed (K=1)" \
    "$MG_BUILD_LINE" \
    "Test T095.5: build-point line emitted on the Sliceability and Coverage Gate PASS path (property under test)"

  # Gate-FAIL fixture (mirrors test_gate_fail_... shape): bridge done,
  # build pending, tasks.md names an ID the plan doesn't -> gate fails,
  # producing an ASK about the gate itself, not a report of 'build'.
  local feature_dir_fail="$tmpdir/specs/981-gate-fail-mg/"
  mkdir -p "$feature_dir_fail"
  cat > "$feature_dir_fail/spec.md" << 'EOF'
# Example Feature

- **Test Feature (FR-981)**: Example feature for testing.
EOF
  cat > "$feature_dir_fail/tasks.md" << 'EOF'
# Tasks

- [ ] T981
EOF
  local plan_file_fail="$feature_dir_fail/981-gate-fail-mg-sdd-plan.md"
  cat > "$plan_file_fail" << 'EOF'
# Plan

## Task 1 (T999)
Content for a different task ID, not T981.
EOF
  local flow_record_fail="$tmpdir/flow-record-fail.md"
  cat > "$flow_record_fail" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/981-gate-fail-mg/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| bridge | done | plan-accepted; auto-decision: gate-failed = re-run the bridge once (fixture: the one retry was already taken) | |
| build | pending | | |
EOF
  local stdout_fail
  stdout_fail=$("$FLOW_NEXT" "$feature_dir_fail" "$flow_record_fail" 2>/dev/null)
  if printf '%s\n' "$stdout_fail" | grep_drain "^ASK Sliceability and Coverage Gate failed:" \
    && ! printf '%s\n' "$stdout_fail" | grep_drain "model-guidance:"; then
    assert_pass "Test T095.6: build-point line is NOT emitted on the Sliceability and Coverage Gate FAIL ASK (property under test)"
  else
    assert_fail "Test T095.6: build-point line is NOT emitted on the Sliceability and Coverage Gate FAIL ASK (property under test)"
    echo "    Got: $stdout_fail"
  fi
}

# ============================================================
# Task 22 (T104-T107): --plan-check mode (Scripted Plan Check Criteria,
# FR-072; contracts/flow-next-cli.md "Invocation", "Output — --plan-check
# mode"; research/round26-flow-adversarial-review/11-plan-check-script-probe.md
# "Recommended C1 rule").
#
# RED phase (controller ruling): --plan-check is not yet dispatched at all
# in the current script -- giving --plan-check falls straight through to
# normal mode, so every assertion below fails on the missing property
# (PLAN-CHECK-* output, the exit-2 exclusion, the exit-1 fail-closed
# measure-rerun case), never on a crash.
# ============================================================

# Helper: minimal spec.md + tasks.md for a --plan-check fixture. The flow
# record's Stage Table is irrelevant to --plan-check (it dispatches before
# any Stage Table logic runs), so these are deliberately minimal.
plan_check_setup_feature() {
  local feature_dir="$1" fr_id="$2" t_id="$3"
  mkdir -p "$feature_dir"
  cat > "$feature_dir/spec.md" << EOF
# Example Feature

- **Some requirement (${fr_id})**: example text.
EOF
  cat > "$feature_dir/tasks.md" << EOF
# Tasks

- [ ] ${t_id}
EOF
}

plan_check_write_flow_record() {
  local flow_record="$1" feature_dir_rel="$2"
  cat > "$flow_record" << EOF
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: ${feature_dir_rel}
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
EOF
}

# ---- Exclusive Flags Violation (finding U3) ----

test_plan_check_exclusive_flags_violation() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/964-example/"
  plan_check_setup_feature "$feature_dir" "FR-964" "T964"
  local flow_record="$tmpdir/flow-record.md"
  plan_check_write_flow_record "$flow_record" "specs/964-example/"

  local expected_stderr="usage: --measure-rerun, --plan-check and --reconcile-check are mutually exclusive"

  local stdout1 stderr1 exit_code1
  stdout1=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --measure-rerun --plan-check 2>/dev/null) || exit_code1=$?
  stderr1=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --measure-rerun --plan-check 2>&1 1>/dev/null) || exit_code1=$?
  exit_code1=${exit_code1:-0}

  assert_exit_code "$exit_code1" "2" "Test T22.EX.1a: --measure-rerun --plan-check exits 2 (Exclusive Flags Violation, finding U3)"
  assert_stdout_empty "$stdout1" "Test T22.EX.1b: --measure-rerun --plan-check prints no stdout"
  assert_stdout_exact "$stderr1" "$expected_stderr" "Test T22.EX.1c: --measure-rerun --plan-check prints the exact contract stderr line"

  local stdout2 stderr2 exit_code2
  stdout2=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check --measure-rerun 2>/dev/null) || exit_code2=$?
  stderr2=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check --measure-rerun 2>&1 1>/dev/null) || exit_code2=$?
  exit_code2=${exit_code2:-0}

  assert_exit_code "$exit_code2" "2" "Test T22.EX.2a: --plan-check --measure-rerun (reverse order) exits 2"
  assert_stdout_empty "$stdout2" "Test T22.EX.2b: reverse order prints no stdout"
  assert_stdout_exact "$stderr2" "$expected_stderr" "Test T22.EX.2c: reverse order prints the exact contract stderr line"
}

test_plan_check_exclusive_flags_checked_before_arg_validation() {
  local nonexistent_dir="/nonexistent/does-not-exist-flow-next-test-964/"
  local nonexistent_record="/nonexistent/does-not-exist-flow-next-test-964/flow-record.md"

  local stdout stderr exit_code
  stdout=$("$FLOW_NEXT" "$nonexistent_dir" "$nonexistent_record" --measure-rerun --plan-check 2>/dev/null) || exit_code=$?
  stderr=$("$FLOW_NEXT" "$nonexistent_dir" "$nonexistent_record" --measure-rerun --plan-check 2>&1 1>/dev/null) || exit_code=$?
  exit_code=${exit_code:-0}

  assert_exit_code "$exit_code" "2" "Test T22.EX.3a: exclusive-flags check runs before feature-dir/flow-record-file validation (controller ruling), even with invalid other args"
  assert_stdout_empty "$stdout" "Test T22.EX.3b: no stdout when exclusive flags violated, even with invalid other args"
  assert_stdout_exact "$stderr" "usage: --measure-rerun, --plan-check and --reconcile-check are mutually exclusive" "Test T22.EX.3c: exact stderr line even with invalid other args"
}

# ---- --measure-rerun with no open go-back cycle: fail closed (controller ruling) ----

test_measure_rerun_no_open_go_back_fails_closed() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/965-example/"
  plan_check_setup_feature "$feature_dir" "FR-965" "T965"

  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/965-example/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | done | | |
| specify | pending | | |
EOF

  local stdout stderr exit_code
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --measure-rerun 2>/dev/null) || exit_code=$?
  stderr=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --measure-rerun 2>&1 1>/dev/null) || exit_code=$?
  exit_code=${exit_code:-0}

  assert_exit_code "$exit_code" "1" "Test T22.MR.1a: --measure-rerun with no open go-back cycle (go_back_target absent) fails closed, exit 1 (controller ruling, Task 21 review)"
  assert_stdout_empty "$stdout" "Test T22.MR.1b: --measure-rerun with no open go-back cycle prints no stdout (must not fall through to normal mode)"
  assert_stdout_exact "$stderr" "--measure-rerun: no open go-back cycle (go_back_target absent)" "Test T22.MR.1c: exact stderr reason (controller ruling)"
}

# ---- Mode dispatch: --plan-check never falls through into normal mode ----

test_plan_check_dispatched_before_normal_mode() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/960-example/"
  plan_check_setup_feature "$feature_dir" "FR-960" "T960"

  local plan_file="$tmpdir/plan.md"
  cat > "$plan_file" << 'EOF'
### Task 1: Something (FR-960)

No failing test: administrative task.
EOF

  # This flow record's Stage Table, in normal mode, would produce
  # "NEXT brainstorm | ..." plus a design-point model-guidance: line --
  # used ONLY to prove --plan-check dispatches before that logic ever runs.
  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/960-example/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| brainstorm | pending | | |
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check "$plan_file" 2>/dev/null)

  if echo "$stdout" | grep_drain "^PLAN-CHECK-C1 Task 1"; then
    assert_pass "Test T22.5a: --plan-check produces its own PLAN-CHECK-C1 output even though normal mode would ASK (property under test)"
  else
    assert_fail "Test T22.5a: expected PLAN-CHECK-C1 output, got: $stdout"
  fi

  if echo "$stdout" | grep_drain -E "^(NEXT|ASK) "; then
    assert_fail "Test T22.5b: --plan-check must never fall through to a NEXT/ASK normal-mode line"
    echo "    Got: $stdout"
  else
    assert_pass "Test T22.5b: --plan-check never falls through to a NEXT/ASK normal-mode line (property under test)"
  fi

  if echo "$stdout" | grep_drain "model-guidance:"; then
    assert_fail "Test T22.5c: --plan-check must never emit a model-guidance: line"
    echo "    Got: $stdout"
  else
    assert_pass "Test T22.5c: --plan-check never emits a model-guidance: line (property under test)"
  fi
}

# ---- C1: exemption marker ----

test_plan_check_c1_exempt_marker() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/962-example/"
  plan_check_setup_feature "$feature_dir" "FR-962" "T962"
  local flow_record="$tmpdir/flow-record.md"
  plan_check_write_flow_record "$flow_record" "specs/962-example/"

  local plan_file="$tmpdir/plan.md"
  cat > "$plan_file" << 'EOF'
### Task 1: Administrative Cleanup

No failing test: pure documentation change, no production code.
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check "$plan_file" 2>/dev/null)

  if echo "$stdout" | grep_drain -F "PLAN-CHECK-C1 Task 1 EXEMPT | WHY No failing test: pure documentation change, no production code."; then
    assert_pass "Test T22.C1.1: exact exemption marker classifies EXEMPT, WHY quotes the line (property under test, FR-069/FR-072)"
  else
    assert_fail "Test T22.C1.1: expected EXEMPT verdict quoting the exemption line, got: $stdout"
  fi
}

test_plan_check_c1_exempt_marker_empty_reason_rejected() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/963-example/"
  plan_check_setup_feature "$feature_dir" "FR-963" "T963"
  local flow_record="$tmpdir/flow-record.md"
  plan_check_write_flow_record "$flow_record" "specs/963-example/"

  local plan_file="$tmpdir/plan.md"
  printf '### Task 1: Something\n\nNo failing test:   \n\nNo write or run-fail evidence anywhere in this task.\n' > "$plan_file"

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check "$plan_file" 2>/dev/null)

  if echo "$stdout" | grep_drain "^PLAN-CHECK-C1 Task 1 FAIL"; then
    assert_pass "Test T22.C1.2a: 'No failing test:' with an empty/whitespace-only reason does NOT exempt (regex requires a non-empty reason, FR-069) (property under test)"
  else
    assert_fail "Test T22.C1.2a: expected FAIL (empty-reason marker must not exempt), got: $stdout"
  fi

  if echo "$stdout" | grep_drain "^PLAN-CHECK-C1 Task 1 EXEMPT"; then
    assert_fail "Test T22.C1.2b: empty-reason marker must not classify EXEMPT"
    echo "    Got: $stdout"
  else
    assert_pass "Test T22.C1.2b: empty-reason marker correctly rejected, no EXEMPT verdict (property under test)"
  fi
}

# ---- C1: FAIL / PASS on plain fixtures ----

test_plan_check_c1_fail_no_evidence() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/966-example/"
  plan_check_setup_feature "$feature_dir" "FR-966" "T966"
  local flow_record="$tmpdir/flow-record.md"
  plan_check_write_flow_record "$flow_record" "specs/966-example/"

  local plan_file="$tmpdir/plan.md"
  cat > "$plan_file" << 'EOF'
### Task 1: Something

Just prose describing the task, with no test-related language and no
exemption marker anywhere.
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check "$plan_file" 2>/dev/null)

  if echo "$stdout" | grep_drain "^PLAN-CHECK-C1 Task 1 FAIL"; then
    assert_pass "Test T22.C1.3: no exemption and no write/run-fail evidence classifies FAIL (property under test)"
  else
    assert_fail "Test T22.C1.3: expected FAIL, got: $stdout"
  fi
}

test_plan_check_c1_pass_same_task_evidence() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/967-example/"
  plan_check_setup_feature "$feature_dir" "FR-967" "T967"
  local flow_record="$tmpdir/flow-record.md"
  plan_check_write_flow_record "$flow_record" "specs/967-example/"

  local plan_file="$tmpdir/plan.md"
  cat > "$plan_file" << 'EOF'
### Task 1: Add Feature

- [ ] **Step 1: Write the failing test**

Some new test code.

- [ ] **Step 2: Run the test to verify it fails**

Run: `pytest tests/test_feature.py -v`
Expected: FAIL
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check "$plan_file" 2>/dev/null)

  if echo "$stdout" | grep_drain "^PLAN-CHECK-C1 Task 1 PASS"; then
    assert_pass "Test T22.C1.4: write+run-fail evidence in the same task classifies PASS (property under test)"
  else
    assert_fail "Test T22.C1.4: expected PASS, got: $stdout"
  fi
}

# ---- C1: real-content traps (probe report) ----

test_plan_check_c1_fenced_example_not_mistaken() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/968-example/"
  plan_check_setup_feature "$feature_dir" "FR-968" "T968"
  local flow_record="$tmpdir/flow-record.md"
  plan_check_write_flow_record "$flow_record" "specs/968-example/"

  local plan_file="$tmpdir/plan.md"
  cat > "$plan_file" << 'PLANEOF'
### Task 1: Real Task

No failing test: administrative task, no code changes.

Example fenced block below shows another plan's heading convention; it is
NOT a real task boundary:

```
### Task 99: Fake Example Task Inside A Fence
- [ ] **Step 1: Write the failing test**
```

End of Task 1.
PLANEOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check "$plan_file" 2>/dev/null)

  if echo "$stdout" | grep_drain "Task 99"; then
    assert_fail "Test T22.C1.5a: a '### Task N' heading inside a code fence must NOT be treated as a real task boundary"
    echo "    Got: $stdout"
  else
    assert_pass "Test T22.C1.5a: fenced example heading not mistaken for a real task boundary (property under test, probe finding F-fence)"
  fi

  if echo "$stdout" | grep_drain -F "PLAN-CHECK-C1 SUMMARY 0 pass, 0 fail, 1 exempt"; then
    assert_pass "Test T22.C1.5b: only the one real task is counted in the SUMMARY (fenced heading excluded)"
  else
    assert_fail "Test T22.C1.5b: expected SUMMARY '0 pass, 0 fail, 1 exempt', got: $stdout"
  fi
}

test_plan_check_c1_self_referencing_title() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/969-example/"
  plan_check_setup_feature "$feature_dir" "FR-969" "T969"
  local flow_record="$tmpdir/flow-record.md"
  plan_check_write_flow_record "$flow_record" "specs/969-example/"

  local plan_file="$tmpdir/plan.md"
  cat > "$plan_file" << 'EOF'
### Task 4: Require A Traceability Heading Before Task 1

No failing test: refactor task, validates existing behavior only.
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check "$plan_file" 2>/dev/null)

  if echo "$stdout" | grep_drain "^PLAN-CHECK-C1 Task 4 EXEMPT"; then
    assert_pass "Test T22.C1.6a: self-referencing title resolves to the heading's own number (4), not the number in its prose (property under test, probe finding F-selfref)"
  else
    assert_fail "Test T22.C1.6a: expected 'PLAN-CHECK-C1 Task 4 EXEMPT', got: $stdout"
  fi

  if echo "$stdout" | grep_drain "^PLAN-CHECK-C1 Task 1 "; then
    assert_fail "Test T22.C1.6b: a title's cross-referenced number (1) must not spawn a spurious extra task entry"
    echo "    Got: $stdout"
  else
    assert_pass "Test T22.C1.6b: no spurious 'Task 1' entry from the title's cross-reference (property under test)"
  fi
}

test_plan_check_c1_soft_wrapped_evidence() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/970-example/"
  plan_check_setup_feature "$feature_dir" "FR-970" "T970"
  local flow_record="$tmpdir/flow-record.md"
  plan_check_write_flow_record "$flow_record" "specs/970-example/"

  local plan_file="$tmpdir/plan.md"
  cat > "$plan_file" << 'EOF'
### Task 1: Wrapped Evidence

- [ ] **Step 1: Write the failing
test for the new parser**

Some implementation code goes here.

- [ ] **Step 2: Run the test to verify it
currently fails as expected**

Run: `pytest tests/test_parser.py -v`
Expected: FAIL
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check "$plan_file" 2>/dev/null)

  if echo "$stdout" | grep_drain "^PLAN-CHECK-C1 Task 1 PASS"; then
    assert_pass "Test T22.C1.7: write/run-fail evidence split across soft-wrapped continuation lines still classifies PASS once flattened (property under test)"
  else
    assert_fail "Test T22.C1.7: expected PASS after soft-wrap flattening, got: $stdout"
  fi
}

test_plan_check_c1_cross_task_fallback() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/971-example/"
  plan_check_setup_feature "$feature_dir" "FR-971" "T971"
  local flow_record="$tmpdir/flow-record.md"
  plan_check_write_flow_record "$flow_record" "specs/971-example/"

  local plan_file="$tmpdir/plan.md"
  cat > "$plan_file" << 'EOF'
### Task 1: Write Shared Tests

- [ ] **Step 1: Write the failing tests**

Test: `tests/test_shared_thing.py`

Some new test code.

### Task 2: Fix The Implementation

- [ ] **Step 1: Run the tests to confirm they currently fail**

Test: `tests/test_shared_thing.py`

Run: `pytest tests/test_shared_thing.py -v`
Expected: FAIL
EOF

  local stdout task2_line
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check "$plan_file" 2>/dev/null)
  task2_line=$(echo "$stdout" | grep "^PLAN-CHECK-C1 Task 2 ")

  if echo "$task2_line" | grep_drain "PASS"; then
    assert_pass "Test T22.C1.8a: Task 2 (run-fail evidence only, no write evidence) classifies PASS via the backward cross-task fallback (property under test, rule 3)"
  else
    assert_fail "Test T22.C1.8a: expected Task 2 PASS via cross-task fallback, got: $task2_line"
  fi

  if echo "$task2_line" | grep_drain "1"; then
    assert_pass "Test T22.C1.8b: Task 2's WHY names the sibling task (1) it borrowed write-evidence from (contract: 'WHY names which')"
  else
    assert_fail "Test T22.C1.8b: expected Task 2's WHY to name Task 1, got: $task2_line"
  fi
}

# ---- Planted defect flagged under the wrong criterion FAILS the test ----

test_plan_check_c1_c2_defect_not_cross_wired() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/972-example/"
  # spec.md/tasks.md carry a real ID, but the task below never cites it --
  # a planted C2 defect. The task DOES carry full same-task C1 evidence.
  plan_check_setup_feature "$feature_dir" "FR-972" "T972"
  local flow_record="$tmpdir/flow-record.md"
  plan_check_write_flow_record "$flow_record" "specs/972-example/"

  local plan_file="$tmpdir/plan.md"
  cat > "$plan_file" << 'EOF'
### Task 1: Something With No Citation

- [ ] **Step 1: Write the failing test**

Some new test code.

- [ ] **Step 2: Run the test to verify it fails**

Run: `pytest tests/test_something.py -v`
Expected: FAIL
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check "$plan_file" 2>/dev/null)

  if echo "$stdout" | grep_drain "^PLAN-CHECK-C1 Task 1 PASS"; then
    assert_pass "Test T22.WC.1a: valid same-task C1 TDD evidence still classifies C1 PASS even though C2 will fail (criteria are independent)"
  else
    assert_fail "Test T22.WC.1a: expected C1 PASS (the planted defect is a C2 defect, not a C1 defect), got: $stdout"
  fi

  if echo "$stdout" | grep_drain "^PLAN-CHECK-C2 Task 1 FAIL"; then
    assert_pass "Test T22.WC.1b: the planted missing-citation defect is correctly flagged under C2 (property under test)"
  else
    assert_fail "Test T22.WC.1b: expected C2 FAIL (planted defect: no FR/SC/T### citation anywhere in the task), got: $stdout"
  fi

  if echo "$stdout" | grep_drain "^PLAN-CHECK-C1 Task 1 FAIL"; then
    assert_fail "Test T22.WC.1c: the C2 defect must not be mis-flagged as a C1 FAIL (wrong-criterion check)"
    echo "    Got: $stdout"
  else
    assert_pass "Test T22.WC.1c: no spurious C1 FAIL from a C2-only defect (property under test)"
  fi
}

# ---- C2: task-level citation ----

test_plan_check_c2_pass_heading_citation() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/973-example/"
  plan_check_setup_feature "$feature_dir" "FR-973" "T973"
  local flow_record="$tmpdir/flow-record.md"
  plan_check_write_flow_record "$flow_record" "specs/973-example/"

  local plan_file="$tmpdir/plan.md"
  cat > "$plan_file" << 'EOF'
### Task 1: Normalize Slugs (FR-973)

No failing test: administrative task.
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check "$plan_file" 2>/dev/null)

  if echo "$stdout" | grep_drain "^PLAN-CHECK-C2 Task 1 PASS"; then
    assert_pass "Test T22.C2.1: heading citation of an existing FR id classifies C2 PASS (property under test)"
  else
    assert_fail "Test T22.C2.1: expected C2 PASS via heading citation, got: $stdout"
  fi
}

test_plan_check_c2_pass_body_citation() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/974-example/"
  plan_check_setup_feature "$feature_dir" "FR-974" "T974"
  local flow_record="$tmpdir/flow-record.md"
  plan_check_write_flow_record "$flow_record" "specs/974-example/"

  local plan_file="$tmpdir/plan.md"
  cat > "$plan_file" << 'EOF'
### Task 1: Normalize Slugs

No failing test: administrative task. Implements lowercase normalization
(FR-974).
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check "$plan_file" 2>/dev/null)

  if echo "$stdout" | grep_drain "^PLAN-CHECK-C2 Task 1 PASS"; then
    assert_pass "Test T22.C2.2: body citation of an existing FR id classifies C2 PASS (property under test)"
  else
    assert_fail "Test T22.C2.2: expected C2 PASS via body citation, got: $stdout"
  fi
}

test_plan_check_c2_pass_traceability_table_citation() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/975-example/"
  plan_check_setup_feature "$feature_dir" "FR-975" "T975"
  local flow_record="$tmpdir/flow-record.md"
  plan_check_write_flow_record "$flow_record" "specs/975-example/"

  local plan_file="$tmpdir/plan.md"
  cat > "$plan_file" << 'EOF'
## Traceability

| Task 1: Normalize Slugs | T975 | Normalize Slugs |

### Task 1: Normalize Slugs

No failing test: administrative task, no ids mentioned directly here.
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check "$plan_file" 2>/dev/null)

  if echo "$stdout" | grep_drain "^PLAN-CHECK-C2 Task 1 PASS"; then
    assert_pass "Test T22.C2.3: a citation in the plan's Traceability table (heading/body carry none) classifies C2 PASS, task-level (property under test)"
  else
    assert_fail "Test T22.C2.3: expected C2 PASS via Traceability table citation, got: $stdout"
  fi
}

test_plan_check_c2_fail_no_citation() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/976-example/"
  plan_check_setup_feature "$feature_dir" "FR-976" "T976"
  local flow_record="$tmpdir/flow-record.md"
  plan_check_write_flow_record "$flow_record" "specs/976-example/"

  local plan_file="$tmpdir/plan.md"
  cat > "$plan_file" << 'EOF'
### Task 1: Normalize Slugs

No failing test: administrative task, no ids anywhere in heading, body, or
any table.
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check "$plan_file" 2>/dev/null)

  if echo "$stdout" | grep_drain "^PLAN-CHECK-C2 Task 1 FAIL"; then
    assert_pass "Test T22.C2.4: no citation anywhere classifies C2 FAIL (property under test)"
  else
    assert_fail "Test T22.C2.4: expected C2 FAIL, got: $stdout"
  fi
}

# ---- C2: unreadable / malformed spec.md / tasks.md ----

test_plan_check_c2_spec_unreadable() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/977-example/"
  mkdir -p "$feature_dir"
  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

- [ ] T977
EOF
  # No spec.md at all -- unreadable.

  local flow_record="$tmpdir/flow-record.md"
  plan_check_write_flow_record "$flow_record" "specs/977-example/"

  local plan_file="$tmpdir/plan.md"
  cat > "$plan_file" << 'EOF'
### Task 1: Something

No failing test: administrative task.
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check "$plan_file" 2>/dev/null)

  if echo "$stdout" | grep_drain -E '^PLAN-CHECK-C2 NOT-EVALUATED \| WHY .*spec\.md unreadable$'; then
    assert_pass "Test T22.C2.5a: unreadable spec.md reports C2 NOT-EVALUATED naming the file (property under test)"
  else
    assert_fail "Test T22.C2.5a: expected 'PLAN-CHECK-C2 NOT-EVALUATED | WHY <spec.md path> unreadable', got: $stdout"
  fi

  if echo "$stdout" | grep_drain "^PLAN-CHECK-C2 Task"; then
    assert_fail "Test T22.C2.5b: no PLAN-CHECK-C2 Task lines may print when spec.md is unreadable"
    echo "    Got: $stdout"
  else
    assert_pass "Test T22.C2.5b: no PLAN-CHECK-C2 Task lines printed (property under test)"
  fi

  if echo "$stdout" | grep_drain "^PLAN-CHECK-C1 Task 1 EXEMPT"; then
    assert_pass "Test T22.C2.5c: C1 output is unaffected by an unreadable spec.md (C1 does not depend on spec.md/tasks.md)"
  else
    assert_fail "Test T22.C2.5c: expected C1 output unaffected, got: $stdout"
  fi
}

test_plan_check_c2_tasks_malformed() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/978-example/"
  mkdir -p "$feature_dir"
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Some requirement (FR-978)**: example text.
EOF
  # tasks.md is readable but has zero FR-/SC-/T### identifiers -- malformed
  # per FR-072/CHK007's definition.
  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

Nothing here looks like a task identifier at all.
EOF

  local flow_record="$tmpdir/flow-record.md"
  plan_check_write_flow_record "$flow_record" "specs/978-example/"

  local plan_file="$tmpdir/plan.md"
  cat > "$plan_file" << 'EOF'
### Task 1: Something

No failing test: administrative task.
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check "$plan_file" 2>/dev/null)

  if echo "$stdout" | grep_drain -E '^PLAN-CHECK-C2 NOT-EVALUATED \| WHY .*tasks\.md malformed: no FR/SC/T### identifiers parsed$'; then
    assert_pass "Test T22.C2.6a: malformed tasks.md (readable, no FR/SC/T### ids) reports C2 NOT-EVALUATED naming the file (property under test, CHK007)"
  else
    assert_fail "Test T22.C2.6a: expected the malformed-tasks.md NOT-EVALUATED line, got: $stdout"
  fi

  if echo "$stdout" | grep_drain "^PLAN-CHECK-C2 Task"; then
    assert_fail "Test T22.C2.6b: no PLAN-CHECK-C2 Task lines may print when tasks.md is malformed"
    echo "    Got: $stdout"
  else
    assert_pass "Test T22.C2.6b: no PLAN-CHECK-C2 Task lines printed (property under test)"
  fi

  if echo "$stdout" | grep_drain "^PLAN-CHECK-C1 Task 1 EXEMPT"; then
    assert_pass "Test T22.C2.6c: C1 output is unaffected by a malformed tasks.md"
  else
    assert_fail "Test T22.C2.6c: expected C1 output unaffected, got: $stdout"
  fi
}

# ---- Unreadable plan file itself: usage/read error, exit 1 ----

test_plan_check_unreadable_plan_file() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/979-example/"
  plan_check_setup_feature "$feature_dir" "FR-979" "T979"
  local flow_record="$tmpdir/flow-record.md"
  plan_check_write_flow_record "$flow_record" "specs/979-example/"

  local missing_plan="$tmpdir/does-not-exist-sdd-plan.md"

  local stdout stderr exit_code
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check "$missing_plan" 2>/dev/null) || exit_code=$?
  stderr=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check "$missing_plan" 2>&1 1>/dev/null) || exit_code=$?
  exit_code=${exit_code:-0}

  assert_exit_code "$exit_code" "1" "Test T22.PF.1a: unreadable plan file exits 1 (usage/read error, contract)"
  assert_stdout_empty "$stdout" "Test T22.PF.1b: unreadable plan file prints no PLAN-CHECK-* stdout lines at all"

  local stderr_line_count
  stderr_line_count=$(printf '%s\n' "$stderr" | grep -c '.' 2>/dev/null) || stderr_line_count=0
  if [ "$stderr_line_count" -eq 1 ]; then
    assert_pass "Test T22.PF.1c: unreadable plan file prints exactly one stderr line"
  else
    assert_fail "Test T22.PF.1c: expected exactly one stderr line, got $stderr_line_count: $stderr"
  fi
}

# ---- Plan path derivation (Task 12 logic reused): omitted <plan-file> ----

test_plan_check_derives_conventional_path() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/985-example/"
  plan_check_setup_feature "$feature_dir" "FR-985" "T985"
  local flow_record="$tmpdir/flow-record.md"
  plan_check_write_flow_record "$flow_record" "specs/985-example/"

  # No <plan-file> arg given, and no sdd_plan_path field in the flow
  # record -- flow-next must derive the conventional
  # specs/<feature>/<feature>-sdd-plan.md path itself (Task 12 logic).
  cat > "$feature_dir/985-example-sdd-plan.md" << 'EOF'
### Task 1: Something

No failing test: administrative task.
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check 2>/dev/null)

  if echo "$stdout" | grep_drain "^PLAN-CHECK-C1 Task 1 EXEMPT"; then
    assert_pass "Test T22.PATH.1: --plan-check with no explicit <plan-file> derives the conventional path (property under test, Task 12 logic reused)"
  else
    assert_fail "Test T22.PATH.1: expected the conventionally-derived plan to be read, got: $stdout"
  fi
}

# ---- Real content (required, beyond fixtures) ----



test_plan_check_real_repo_999_smoke_slugify() {
  local repo_root
  repo_root="$(cd "$REPO_ROOT" && pwd)"

  if [ ! -f "$repo_root/supespec/flow-next/tests/fixtures/999-smoke-slugify/999-smoke-slugify-sdd-plan.md" ]; then
    echo "⊘ SKIP: Test T22.REAL.3: real plan not found (fixtures/999-smoke-slugify)"
    TESTS_RUN=$((TESTS_RUN + 1))
    return
  fi

  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$repo_root/supespec/flow-next/tests/fixtures/999-smoke-slugify/"
  local plan_file="$repo_root/supespec/flow-next/tests/fixtures/999-smoke-slugify/999-smoke-slugify-sdd-plan.md"

  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: supespec/flow-next/tests/fixtures/999-smoke-slugify/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
EOF

  # 999-smoke-slugify is a hand-verified GREEN control (fully TDD-compliant,
  # fully traceable via its own '## Traceability' table): 6 tasks, all
  # independently hand-classified PASS on both C1 and C2 by the round-26
  # probe (research/round26-flow-adversarial-review/11-plan-check-script-probe.md,
  # "999 (GREEN control)" row).
  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check "$plan_file" 2>/dev/null)

  if echo "$stdout" | grep_drain -F "PLAN-CHECK-C1 SUMMARY 6 pass, 0 fail, 0 exempt"; then
    assert_pass "Test T22.REAL.3a: real repo plan (fixtures/999-smoke-slugify, GREEN control) C1 SUMMARY is exactly '6 pass, 0 fail, 0 exempt' (property under test)"
  else
    assert_fail "Test T22.REAL.3a: expected C1 SUMMARY '6 pass, 0 fail, 0 exempt', got: $stdout"
  fi

  if echo "$stdout" | grep_drain -F "PLAN-CHECK-C2 SUMMARY 6 pass, 0 fail"; then
    assert_pass "Test T22.REAL.3b: real repo plan (fixtures/999-smoke-slugify, GREEN control) C2 SUMMARY is exactly '6 pass, 0 fail' (property under test)"
  else
    assert_fail "Test T22.REAL.3b: expected C2 SUMMARY '6 pass, 0 fail', got: $stdout"
  fi

  echo "    999-smoke-slugify --plan-check output (real content, quoted for the report):"
  echo "$stdout" | sed 's/^/    /'
}

# ============================================================
# Task 22 fix round 1 (review Important items 1 and 2):
# 1. Output order: interleave PLAN-CHECK-C1/PLAN-CHECK-C2 per task (task
#    order), then PLAN-CHECK-C1 SUMMARY, then PLAN-CHECK-C2 SUMMARY (or the
#    single NOT-EVALUATED line in place of all C2 task lines + the C2
#    SUMMARY). Whole-stdout comparisons, not presence-only greps, since the
#    property under test IS the ordering.
# 2. The sdd_plan_path-field branch of plan-path resolution: a success case
#    (a plan at a non-conventional path, named in the field, is actually
#    read -- proven by a DIFFERENT, wrong conventional-path plan also
#    existing, so a fallback bug would be caught) and an unreadable-via-field
#    case (the stderr reason names the path exactly as given in the record,
#    repo-relative, never the resolved absolute path).
# ============================================================

test_plan_check_output_order_interleaved_c2_evaluated() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/980-example/"
  mkdir -p "$feature_dir"
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **First (FR-980)**: text.
- **Second (FR-981)**: text.
EOF
  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

- [ ] T980
EOF

  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/980-example/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
EOF

  local plan_file="$tmpdir/plan.md"
  cat > "$plan_file" << 'EOF'
### Task 1: First Task (FR-980)

No failing test: administrative task one.

### Task 2: Second Task (FR-981)

No failing test: administrative task two.
EOF

  local stdout expected
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check "$plan_file" 2>/dev/null)
  expected='PLAN-CHECK-C1 Task 1 EXEMPT | WHY No failing test: administrative task one.
PLAN-CHECK-C2 Task 1 PASS | WHY task cites existing id FR-980
PLAN-CHECK-C4 Task 1 FAIL | WHY missing **Files:** and **Interfaces:** (absent, or no content under the marker)
PLAN-CHECK-C1 Task 2 EXEMPT | WHY No failing test: administrative task two.
PLAN-CHECK-C2 Task 2 PASS | WHY task cites existing id FR-981
PLAN-CHECK-C4 Task 2 FAIL | WHY missing **Files:** and **Interfaces:** (absent, or no content under the marker)
PLAN-CHECK-C5 PASS | WHY 2 task numbers are unique and contiguous from 1
PLAN-CHECK-C7 PASS | WHY no non-Task heading between Task headings
PLAN-CHECK-C8 FAIL | WHY no Traceability heading before Task 1
PLAN-CHECK-C9 PASS | WHY no heading after the last task
PLAN-CHECK-C10 PASS | WHY no content after a closing rule in the last task
PLAN-CHECK-C1 SUMMARY 0 pass, 0 fail, 2 exempt
PLAN-CHECK-C2 SUMMARY 2 pass, 0 fail
PLAN-CHECK-C4 SUMMARY 0 pass, 2 fail'

  assert_stdout_exact "$stdout" "$expected" "Test T22.ORD.1: --plan-check interleaves C1/Task-N then C2/Task-N per task (task order), summaries last (C1 SUMMARY then C2 SUMMARY) -- contracts/flow-next-cli.md:95-96, controller ruling round 1 (property under test)"
}

test_plan_check_output_order_c2_not_evaluated() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/981-example/"
  mkdir -p "$feature_dir"
  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

- [ ] T981
EOF
  # No spec.md at all -- C2 NOT-EVALUATED.

  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/981-example/
started: 2026-09-26
updated: 2026-09-26
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
EOF

  local plan_file="$tmpdir/plan.md"
  cat > "$plan_file" << 'EOF'
### Task 1: First Task

No failing test: alpha reason.

### Task 2: Second Task

No failing test: beta reason.
EOF

  local stdout expected
  # Run from the scratch repo root (the caller's usual working directory): the absolute
  # feature dir is printed repo-relative (Absolute Path Display, finding r28-flow-next-c8).
  stdout=$(cd "$tmpdir" && "$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check "$plan_file" 2>/dev/null)
  expected="PLAN-CHECK-C1 Task 1 EXEMPT | WHY No failing test: alpha reason.
PLAN-CHECK-C4 Task 1 FAIL | WHY missing **Files:** and **Interfaces:** (absent, or no content under the marker)
PLAN-CHECK-C1 Task 2 EXEMPT | WHY No failing test: beta reason.
PLAN-CHECK-C4 Task 2 FAIL | WHY missing **Files:** and **Interfaces:** (absent, or no content under the marker)
PLAN-CHECK-C5 PASS | WHY 2 task numbers are unique and contiguous from 1
PLAN-CHECK-C7 PASS | WHY no non-Task heading between Task headings
PLAN-CHECK-C8 FAIL | WHY no Traceability heading before Task 1
PLAN-CHECK-C9 PASS | WHY no heading after the last task
PLAN-CHECK-C10 PASS | WHY no content after a closing rule in the last task
PLAN-CHECK-C1 SUMMARY 0 pass, 0 fail, 2 exempt
PLAN-CHECK-C2 NOT-EVALUATED | WHY specs/981-example/spec.md unreadable
PLAN-CHECK-C4 SUMMARY 0 pass, 2 fail"

  assert_stdout_exact "$stdout" "$expected" "Test T22.ORD.2: when C2 is NOT-EVALUATED, all C1 task lines (task order) then C1 SUMMARY then the single NOT-EVALUATED line replace all C2 task lines AND the C2 SUMMARY (property under test)"
}

# ---- Duplicate ### Task N heading numbers (final review 2, finding I-1) ----
# Two real, non-fenced headings sharing the same task number must each get
# their own evaluation (keyed by loop position, not task number), and the
# duplicate number must be surfaced visibly, never silently overwritten.

test_plan_check_duplicate_task_number_surfaced() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/990-example/"
  mkdir -p "$feature_dir"
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Some requirement (FR-990)**: example text.
EOF
  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

- [ ] T001
- [ ] T002
EOF

  local flow_record="$tmpdir/flow-record.md"
  plan_check_write_flow_record "$flow_record" "specs/990-example/"

  local plan_file="$tmpdir/plan.md"
  cat > "$plan_file" << 'EOF'
### Task 1: Something

No failing test: setup only, no testable behavior

Traceability: T001

### Task 2: Duplicate task number (T001)

Write a failing test for foo and run it to confirm it fails.

Traceability: T001

### Task 2: Another one, same number

No failing test: also setup only

Traceability: T002
EOF

  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check "$plan_file" 2>/dev/null)

  # The genuine second heading (write-and-run-fail evidence, no exemption)
  # must get its own, correctly-computed C1 PASS verdict -- not be
  # silently overwritten by the third heading sharing its number.
  if echo "$stdout" | grep_drain -F "PLAN-CHECK-C1 Task 2 PASS | WHY write-and-run-fail evidence found in this task"; then
    assert_pass "Test I-1.a: the genuine write-and-run-fail Task 2 heading gets its own correct C1 PASS verdict, keyed by loop position (property under test)"
  else
    assert_fail "Test I-1.a: expected a C1 PASS line for the genuine write-and-run-fail Task 2 heading, got: $stdout"
  fi

  # The third heading (also sharing number 2, EXEMPT with its own reason)
  # must ALSO print its own verdict, not merge with or replace the second's.
  if echo "$stdout" | grep_drain -F "PLAN-CHECK-C1 Task 2 EXEMPT | WHY No failing test: also setup only"; then
    assert_pass "Test I-1.b: the third heading (also numbered Task 2, EXEMPT) gets its own correct verdict (property under test)"
  else
    assert_fail "Test I-1.b: expected a C1 EXEMPT line for the third (also-numbered) Task 2 heading, got: $stdout"
  fi

  # Exactly two distinct PLAN-CHECK-C1 Task 2 lines must appear -- one per
  # real heading -- never one heading's evidence silently dropped.
  local task2_line_count
  task2_line_count=$(echo "$stdout" | grep -cE '^PLAN-CHECK-C1 Task 2 ') || task2_line_count=0
  if [ "$task2_line_count" -eq 2 ]; then
    assert_pass "Test I-1.c: exactly two PLAN-CHECK-C1 Task 2 lines print, one per real heading (property under test: no silent scratch-file collision)"
  else
    assert_fail "Test I-1.c: expected exactly 2 PLAN-CHECK-C1 Task 2 lines, got $task2_line_count: $stdout"
  fi

  # The duplicate task number must be surfaced visibly in the output --
  # never silently applied (project rule: Never Silently Decide).
  if echo "$stdout" | grep_drain -E '^PLAN-CHECK-DUPLICATE Task 2 \|'; then
    assert_pass "Test I-1.d: the duplicate task number 2 is surfaced visibly in the output (property under test)"
  else
    assert_fail "Test I-1.d: expected a PLAN-CHECK-DUPLICATE line naming Task 2, got: $stdout"
  fi
}

test_plan_check_sdd_plan_path_field_used() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/982-example/"
  mkdir -p "$feature_dir"
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Some requirement (FR-982)**: example text.
EOF
  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

- [ ] T982
EOF

  # A WRONG plan at the conventional path -- if flow-next ignored
  # sdd_plan_path and fell back to deriving the conventional path anyway,
  # this distinctive (and different) content would appear instead, and the
  # test below would catch it.
  cat > "$feature_dir/982-example-sdd-plan.md" << 'EOF'
### Task 1: Wrong Conventional Path Task

No failing test: must not be read -- sdd_plan_path names a different file.
EOF

  # The REAL plan, at a non-conventional path, named only via sdd_plan_path.
  mkdir -p "$tmpdir/custom"
  cat > "$tmpdir/custom/nonconventional-plan.md" << 'EOF'
### Task 1: Distinctive Sdd Plan Path Task

No failing test: proves the sdd_plan_path field was read.
EOF

  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/982-example/
started: 2026-09-26
updated: 2026-09-26
sdd_plan_path: custom/nonconventional-plan.md
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
EOF

  # No explicit <plan-file> arg -- must resolve via sdd_plan_path.
  local stdout
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check 2>/dev/null)

  if echo "$stdout" | grep_drain -F "PLAN-CHECK-C1 Task 1 EXEMPT | WHY No failing test: proves the sdd_plan_path field was read."; then
    assert_pass "Test T22.SDD.1a: --plan-check with no <plan-file> arg reads the plan named by the flow record's sdd_plan_path field (property under test)"
  else
    assert_fail "Test T22.SDD.1a: expected the sdd_plan_path-named plan's content, got: $stdout"
  fi

  if echo "$stdout" | grep_drain "Wrong Conventional Path"; then
    assert_fail "Test T22.SDD.1b: must not fall back to the conventional path when sdd_plan_path is present"
    echo "    Got: $stdout"
  else
    assert_pass "Test T22.SDD.1b: does not fall back to the conventional path when sdd_plan_path is present (property under test)"
  fi
}

test_plan_check_sdd_plan_path_field_unreadable_reports_relative_path() {
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN

  local feature_dir="$tmpdir/specs/983-example/"
  mkdir -p "$feature_dir"
  cat > "$feature_dir/spec.md" << 'EOF'
# Example Feature

- **Some requirement (FR-983)**: example text.
EOF
  cat > "$feature_dir/tasks.md" << 'EOF'
# Tasks

- [ ] T983
EOF
  # custom/does-not-exist-plan.md is deliberately never created.

  local flow_record="$tmpdir/flow-record.md"
  cat > "$flow_record" << 'EOF'
---
status: active
flow: Full
isolation: worktree
worktree_path: ""
feature_dir: specs/983-example/
started: 2026-09-26
updated: 2026-09-26
sdd_plan_path: custom/does-not-exist-plan.md
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
EOF

  local stdout stderr exit_code
  stdout=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check 2>/dev/null) || exit_code=$?
  stderr=$("$FLOW_NEXT" "$feature_dir" "$flow_record" --plan-check 2>&1 1>/dev/null) || exit_code=$?
  exit_code=${exit_code:-0}

  assert_exit_code "$exit_code" "1" "Test T22.SDD.2a: unreadable plan named via sdd_plan_path exits 1"
  assert_stdout_empty "$stdout" "Test T22.SDD.2b: unreadable plan named via sdd_plan_path prints no stdout"

  local stderr_line_count
  stderr_line_count=$(printf '%s\n' "$stderr" | grep -c '.' 2>/dev/null) || stderr_line_count=0
  if [ "$stderr_line_count" -eq 1 ]; then
    assert_pass "Test T22.SDD.2c: exactly one stderr line"
  else
    assert_fail "Test T22.SDD.2c: expected exactly one stderr line, got $stderr_line_count: $stderr"
  fi

  if echo "$stderr" | grep_drain -F "custom/does-not-exist-plan.md"; then
    assert_pass "Test T22.SDD.2d: stderr names the path exactly as given in the record (repo-relative) (property under test)"
  else
    assert_fail "Test T22.SDD.2d: expected stderr to contain 'custom/does-not-exist-plan.md', got: $stderr"
  fi

  if echo "$stderr" | grep_drain -F "$tmpdir"; then
    assert_fail "Test T22.SDD.2e: stderr must NOT contain the resolved absolute path (no absolute paths anywhere -- contracts/flow-next-cli.md:16)"
    echo "    Got: $stderr"
  else
    assert_pass "Test T22.SDD.2e: stderr does not leak the resolved absolute path (property under test)"
  fi
}

# RED Tests (Fix Round 3): These should FAIL against current code
test_id_in_fenced_block_not_credited
echo ""

test_id_in_prose_not_credited
echo ""

test_checkbox_line_first_id_only
echo ""

test_multi_id_heading_all_extracted
echo ""

echo ""

# Main test execution (continued)
test_leftover_config_with_non_default_pattern_is_ignored
echo ""

test_plan_file_missing_fails_closed
echo ""

test_defaults_json_missing_uses_plugin_default
echo ""

# Task 27 (Absolute Path Display, finding r28-flow-next-c8; Gate Pattern Fallback, R-6): plugin default pattern and no absolute paths
test_t27_a1_no_config_full_plan_passes_without_warning
echo ""

test_t27_a2_no_config_missing_task_gives_ordinary_ask
echo ""

test_t27_a3b_script_default_pattern_equals_pinned_literal
echo ""

test_t27_b4_leftover_config_without_pattern_is_not_read
echo ""

test_t27_b5_leftover_config_with_other_pattern_is_not_read
echo ""

test_t27_b6_missing_plan_with_absolute_sdd_plan_path_has_no_absolute_token
echo ""

test_t27_b7_invalid_status_record_asks_with_relative_record_path
echo ""

test_t27_b8a_missing_feature_dir_stderr_is_relative
echo ""

test_t27_b8b_missing_record_parent_stderr_is_relative
echo ""

test_t27_b8c_missing_record_file_stderr_is_relative
echo ""

test_t27_b8d_unresolvable_feature_dir_ask_is_relative
echo ""

test_t27_b9_go_back_asks_byte_identical
echo ""

test_t27_b11_go_back_ask_symlink_outside_repo_is_relative
echo ""

test_t27_b10_spaced_path_copy_matches_in_repo_first_line
echo ""

test_t27_c303_missing_stage_table_names_relative_record
echo ""

test_t27_c795_plan_check_unreadable_plan_names_relative_path
echo ""

test_t27_c541_baseline_missing_stderr_is_relative
echo ""

test_t27_c550_baseline_invalid_stderr_is_relative
echo ""

# Task 9: --measure-rerun mode (Change Size Classification, FR-055)
test_measure_rerun_class_none
echo ""

test_measure_rerun_class_minor
echo ""

test_measure_rerun_class_content
echo ""

test_measure_rerun_class_structural
echo ""

test_measure_rerun_m3_regex_bare_task_ids
echo ""

test_measure_rerun_checkbox_flip_exception
echo ""

# Re-Run Recommendation Rule Table (FR-056, operator decision D-r27-11)
test_measure_rerun_rule_table_type_a
echo ""

test_measure_rerun_rule_table_type_b3
echo ""

test_measure_rerun_rule_table_type_e
echo ""

test_measure_rerun_downstream_done_filter
echo ""

test_measure_rerun_clarify_marker_included
echo ""

test_measure_rerun_clarify_marker_excluded
echo ""

# Task 10: Diff Baseline HEAD~1 Fallback (T015, T019)
test_measure_rerun_head_tilde1_fallback
echo ""

# Task 12 (flow-next-C4, flow-next-C5): missing/invalid baseline fails closed; feature-dir forms
test_measure_rerun_missing_baseline_fails_closed
echo ""

test_measure_rerun_missing_baseline_first_commit_fails_closed
echo ""

test_measure_rerun_invalid_baseline_fails_closed
echo ""

test_measure_rerun_feature_dir_forms_same_head_lookup
echo ""

# Task 11: Unreadable Flow Record Detection (T016, T020)
test_unreadable_record_invalid_yaml
echo ""

test_unreadable_record_missing_required_field
echo ""

test_unreadable_record_bad_status_enum
echo ""

# Task 12: sdd_plan_path Read-or-Derive (T017, T021)
test_sdd_plan_path_read_when_present
echo ""

test_sdd_plan_path_absent_derives_conventional
echo ""

# Task 11 addendum: malformed Stage Table body row report
test_malformed_body_row_excluded_and_reported
echo ""

# Fix round 1 (Task 11 review): strict frontmatter grammar
test_frontmatter_grammar_unclosed_flow_sequence
echo ""

test_frontmatter_grammar_duplicate_colon
echo ""

test_frontmatter_grammar_missing_terminator
echo ""

test_frontmatter_schema_example_stays_readable
echo ""

test_sdd_plan_path_present_but_file_missing
echo ""

# Fix round 2 (Task 11 review round 2): quote-aware frontmatter values
test_frontmatter_quoted_status_readable
echo ""

test_frontmatter_quoted_value_preserves_embedded_hash
echo ""

test_frontmatter_quoted_go_back_reason_readable
echo ""

test_frontmatter_quoted_sdd_plan_path_used
echo ""

test_frontmatter_unquoted_colon_free_text_still_rejected
echo ""

# Task 21 (T094-T097): model-guidance: lines
test_model_guidance_design_point
echo ""

test_model_guidance_build_point
echo ""

test_model_guidance_note_parsing_joined_conventions
echo ""

# RED addendum (controller ruling): build-point on the gate-pass and
# gate-fail paths
test_model_guidance_build_point_gate_paths
echo ""

# Task 22 (T104-T107): --plan-check mode (Scripted Plan Check Criteria, FR-072)
test_plan_check_exclusive_flags_violation
echo ""

test_plan_check_exclusive_flags_checked_before_arg_validation
echo ""

test_measure_rerun_no_open_go_back_fails_closed
echo ""

test_plan_check_dispatched_before_normal_mode
echo ""

test_plan_check_c1_exempt_marker
echo ""

test_plan_check_c1_exempt_marker_empty_reason_rejected
echo ""

test_plan_check_c1_fail_no_evidence
echo ""

test_plan_check_c1_pass_same_task_evidence
echo ""

test_plan_check_c1_fenced_example_not_mistaken
echo ""

test_plan_check_c1_self_referencing_title
echo ""

test_plan_check_c1_soft_wrapped_evidence
echo ""

test_plan_check_c1_cross_task_fallback
echo ""

test_plan_check_c1_c2_defect_not_cross_wired
echo ""

test_plan_check_c2_pass_heading_citation
echo ""

test_plan_check_c2_pass_body_citation
echo ""

test_plan_check_c2_pass_traceability_table_citation
echo ""

test_plan_check_c2_fail_no_citation
echo ""

test_plan_check_c2_spec_unreadable
echo ""

test_plan_check_c2_tasks_malformed
echo ""

test_plan_check_unreadable_plan_file
echo ""

test_plan_check_derives_conventional_path
echo ""

echo ""

echo ""

test_plan_check_real_repo_999_smoke_slugify
echo ""

# Task 22 fix round 1 (review Important items 1 and 2)
test_plan_check_output_order_interleaved_c2_evaluated
echo ""

test_plan_check_output_order_c2_not_evaluated
echo ""

test_plan_check_duplicate_task_number_surfaced
echo ""

test_plan_check_sdd_plan_path_field_used
echo ""

test_plan_check_sdd_plan_path_field_unreadable_reports_relative_path
echo ""

# ---------------------------------------------------------------------------
# Task 13 (flow-next-C7): --plan-check and the Sliceability and Coverage Gate share one task-heading
# grammar. Before the fix --plan-check counted only '^#{2,4}' task headings while the gate's K count
# and ID extraction counted any '^#+' heading, so a plan whose task headings were '#' or '#####'
# passed the gate (K=2) while --plan-check counted 0 tasks (repro: checks.md, "## C7").
# Fixtures reuse the Task 11 gate fixture (bridge done, build pending, tasks.md with T001 and T002
# open). Each task body carries a line-start 'No failing test:' marker, so --plan-check counts each
# task as EXEMPT and the only varying predicate is the heading line.
# ---------------------------------------------------------------------------
T13_EXEMPT_BODY='No failing test: administrative task, no code changes.'
T13_GATE_PASS_K2='NEXT build | WHY Sliceability and Coverage Gate passed (K=2)'
T13_PC_TWO_EXEMPT='PLAN-CHECK-C1 SUMMARY 0 pass, 0 fail, 2 exempt'

# t13_plan <heading-1> <heading-2>: a plan whose two task headings are the given lines.
t13_plan() {
  printf '# Plan\n\n%s\n%s\n\n%s\n%s\n' "$1" "$T13_EXEMPT_BODY" "$2" "$T13_EXEMPT_BODY"
}

# t13_probe <script> <plan-body> [locale] [tasks-body]: runs <script> in normal mode (the gate) and in
# --plan-check mode (default plan path) on the Task 11 fixture built around <plan-body>. An optional
# locale runs both under LC_ALL=<locale>; tasks-body defaults to T001 and T002 open. Sets t13_gate_line
# (line 1 of the gate stdout) and t13_pc_out (full --plan-check stdout).
t13_probe() {
  local script="$1" plan_body="$2" locale="${3-}" tasks_body="${4-}"
  local tmpdir
  tmpdir=$(mktemp -d)
  t11_make_fixture "$tmpdir" "$plan_body" "$T11_ROWS_RETRIED"
  if [ -z "$tasks_body" ]; then
    tasks_body='# Tasks
- [ ] T001 a
- [ ] T002 b'
  fi
  printf '%s\n' "$tasks_body" > "$T11_FEATURE_DIR/tasks.md"
  t13_gate_line=$(env ${locale:+LC_ALL="$locale"} "$script" "$T11_FEATURE_DIR" "$T11_RECORD" 2>/dev/null | sed -n '1p' | strip_say)
  t13_pc_out=$(env ${locale:+LC_ALL="$locale"} "$script" "$T11_FEATURE_DIR" "$T11_RECORD" --plan-check 2>/dev/null)
  rm -rf "$tmpdir"
}

# t13_both_count_two <script> <plan-body>: 0 when the gate passes with K=2 AND --plan-check counts
# both tasks (C1 SUMMARY 0 pass, 0 fail, 2 exempt) on <plan-body>; 1 otherwise.
t13_both_count_two() {
  t13_probe "$1" "$2"
  [ "$t13_gate_line" = "$T13_GATE_PASS_K2" ] && printf '%s\n' "$t13_pc_out" | /usr/bin/grep -qxF "$T13_PC_TWO_EXEMPT"
}

# t13_diverging_levels_agree <script>: 0 when both diverging heading levels ('# Task' and
# '##### Task') are counted by both paths; 1 otherwise.
t13_diverging_levels_agree() {
  local hashes
  for hashes in '#' '#####'; do
    t13_both_count_two "$1" "$(t13_plan "$hashes Task 1 (T001)" "$hashes Task 2 (T002)")" || return 1
  done
  return 0
}

# Test T13.C7-accept (pinning, passes before and after): '### Task N' is a task heading to both paths.
test_t13_shared_grammar_accepted_by_both() {
  local plan
  plan=$(t13_plan '### Task 1 (T001)' '### Task 2 (T002)')
  if t13_both_count_two "$FLOW_NEXT" "$plan"; then
    assert_pass "Test T13.C7-accept: '### Task N' heading is a task heading to both --plan-check and the gate (gate K=2; plan-check counts 2)"
  else
    assert_fail "Test T13.C7-accept: '### Task N' heading must be counted by both --plan-check and the gate"
    echo "    gate: $t13_gate_line"
    echo "    plan-check: $(printf '%s\n' "$t13_pc_out" | /usr/bin/grep '^PLAN-CHECK-C1 SUMMARY')"
  fi
}

# Test T13.C7-diverge (the flow-next-C7 repro; fails before the fix): '# Task N' (level 1) and
# '##### Task N' (level 5) are task headings to the gate (K=2, passes), so --plan-check must count
# them too. Before the fix --plan-check reports 0 tasks for each.
test_t13_shared_grammar_diverging_levels_counted_by_both() {
  local hashes plan
  for hashes in '#' '#####'; do
    plan=$(t13_plan "$hashes Task 1 (T001)" "$hashes Task 2 (T002)")
    if t13_both_count_two "$FLOW_NEXT" "$plan"; then
      assert_pass "Test T13.C7-diverge: '$hashes Task N' heading counted by both --plan-check and the gate (gate K=2; plan-check counts 2)"
    else
      assert_fail "Test T13.C7-diverge: '$hashes Task N' heading must be counted by both --plan-check and the gate"
      echo "    gate: $t13_gate_line"
      echo "    plan-check: $(printf '%s\n' "$t13_pc_out" | /usr/bin/grep '^PLAN-CHECK-C1 SUMMARY')"
    fi
  done
}

# Test T13.C7-reject (pinning, passes before and after): '#Task N' has no space after the hashes, so
# it is a task heading to neither path. Both count only '### Task 1'; the gate reports T002 missing.
test_t13_shared_grammar_rejected_by_both() {
  local plan gate_want pc_want
  plan=$(t13_plan '### Task 1 (T001)' '#Task 2 (T002)')
  t13_probe "$FLOW_NEXT" "$plan"
  gate_want='ASK Sliceability and Coverage Gate failed: re-run bridge | edit plan | proceed anyway | stop? | WHY K=1; missing: T002; extra: none'
  pc_want='PLAN-CHECK-C1 SUMMARY 0 pass, 0 fail, 1 exempt'
  if [ "$t13_gate_line" = "$gate_want" ] && printf '%s\n' "$t13_pc_out" | /usr/bin/grep -qxF "$pc_want"; then
    assert_pass "Test T13.C7-reject: '#Task N' (no space after the hashes) is a task heading to neither --plan-check nor the gate (gate K=1; plan-check counts 1)"
  else
    assert_fail "Test T13.C7-reject: '#Task N' must be rejected by both --plan-check and the gate"
    echo "    gate: $t13_gate_line"
    echo "    plan-check: $(printf '%s\n' "$t13_pc_out" | /usr/bin/grep '^PLAN-CHECK-C1 SUMMARY')"
  fi
}

# Test T13.C7-mutant: a one-path reversion to the old '^#{2,4}' grammar must fail the diverging-level
# check. M1 reverts --plan-check only; M2 reverts the gate only. Each mutant is derived from the
# script under test by a range-limited sed and must differ from it (cmp), so a no-op derivation
# cannot pass as a caught mutant.
test_t13_shared_grammar_mutants_caught() {
  local tmpdir old_levels mutant_plan_check mutant_gate
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
  old_levels='"^#{2,4}[[:space:]]+Task[[:space:]]+[0-9]+"'
  mutant_plan_check="$tmpdir/flow-next-mutant-plan-check"
  mutant_gate="$tmpdir/flow-next-mutant-gate"
  sed '/^if \[ "\$mode" = "plan-check" \]; then$/,/^fi$/ s/"\$flow_next_task_heading_re"/'"$old_levels"'/g' "$FLOW_NEXT_REAL" > "$mutant_plan_check"
  sed '/^if \[ -n "\$bridge_done" \] && /,/^fi$/ s/"\$flow_next_task_heading_re"/'"$old_levels"'/g' "$FLOW_NEXT_REAL" > "$mutant_gate"
  chmod +x "$mutant_plan_check" "$mutant_gate"

  local name mutant
  for name in "M1 plan-check reverted" "M2 gate reverted"; do
    case "$name" in
      M1*) mutant="$mutant_plan_check" ;;
      M2*) mutant="$mutant_gate" ;;
    esac
    if cmp -s "$FLOW_NEXT" "$mutant"; then
      assert_fail "Test T13.C7-mutant ($name): derivation changed nothing; the mutant is not a real reversion"
    elif t13_diverging_levels_agree "$mutant"; then
      assert_fail "Test T13.C7-mutant ($name): reverting one path to '^#{2,4}' was NOT caught by the diverging-level check"
    else
      assert_pass "Test T13.C7-mutant ($name): reverting one path to '^#{2,4}' is caught by the diverging-level check"
    fi
  done
}

# Vendor task-brief slicer (Superpowers, run read-only). Its heading regex, /^#+[ \t]+Task[ \t]+[0-9]+/,
# is the byte-exact reference for the shared grammar (FR-064: no other regex dialect or translation).
# Located the way Test 8.2 locates it (Task 61, M4): ADAPTER_PLUGIN_CACHE_ROOT first (CI provisions the pinned
# Superpowers there, under its pin SHA), else the suite-start HOME's plugin cache; the highest version wins
# (sort -V, last kept). Empty when the vendor is absent; the test then uses the literal oracle. Resolved when
# the test runs, so the environment of that run decides.
t13_locate_vendor_task_brief() {
  local cache_root="${ADAPTER_PLUGIN_CACHE_ROOT:-${SUITE_START_HOME}/.claude/plugins/cache}" candidate found=""
  while IFS= read -r candidate; do
    [ -f "$candidate" ] && found="$candidate"
  done < <(find "$cache_root" -type f -path '*/superpowers/*/skills/subagent-driven-development/scripts/task-brief' 2>/dev/null | sort -V)
  printf '%s' "$found"
}
T13_VENDOR_TASK_BRIEF=""

# t13_vendor_count <plan-file> <scratch-dir>: how many of the task numbers 1-3 the vendor slicer extracts
# from <plan-file> under LC_ALL=C.UTF-8. Writes its outputs only into <scratch-dir>.
t13_vendor_count() {
  local plan_file="$1" scratch="$2" n count=0
  for n in 1 2 3; do
    if LC_ALL=C.UTF-8 bash "$T13_VENDOR_TASK_BRIEF" "$plan_file" "$n" "$scratch/vendor-task-$n.md" >/dev/null 2>&1 \
       && [ -s "$scratch/vendor-task-$n.md" ]; then
      count=$((count + 1))
    fi
  done
  echo "$count"
}

# Test T13.C7-locale (flow-next-C7, fix round 1): the shared grammar must match the vendor's byte-exact
# [ \t] under a UTF-8 locale. Under LC_ALL=C.UTF-8, a [[:blank:]] pattern also matches U+3000 and U+2003:
# gawk counted 3 task headings, and so did GNU grep, which the script runs as its grep. The vendor counts 1.
# (The ugrep wrapper counts 1 for [[:blank:]], so the two engines disagreed there.) The expected count is
# the vendor slicer's own count when a copy is installed (ADAPTER_PLUGIN_CACHE_ROOT or the HOME cache), else the literal 1.
test_t13_shared_grammar_utf8_blanks_match_vendor() {
  local tmpdir ideographic_space em_space plan expected source gate_k pc_tasks
  # Without a UTF-8 locale the Unicode-blank case cannot be exercised, so the test would pass vacuously.
  if [ "$(LC_ALL=C.UTF-8 locale charmap 2>/dev/null)" != "UTF-8" ]; then
    assert_fail "Test T13.C7-locale: LC_ALL=C.UTF-8 is not available on this machine; the Unicode-blank case cannot be exercised"
    return
  fi
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
  ideographic_space=$(printf '\xe3\x80\x80')
  em_space=$(printf '\xe2\x80\x83')
  plan="# Plan

###${ideographic_space}Task 1 (T001)
${T13_EXEMPT_BODY}

### Task 2 (T002)
${T13_EXEMPT_BODY}

###${em_space}Task 3 (T003)
${T13_EXEMPT_BODY}"

  printf '%s\n' "$plan" > "$tmpdir/plan.md"
  T13_VENDOR_TASK_BRIEF=$(t13_locate_vendor_task_brief)
  if [ -f "$T13_VENDOR_TASK_BRIEF" ]; then
    expected=$(t13_vendor_count "$tmpdir/plan.md" "$tmpdir")
    source="vendor slicer, $(basename "$(dirname "$(dirname "$(dirname "$(dirname "$T13_VENDOR_TASK_BRIEF")")")")")"
  else
    expected=1
    source="literal; vendor slicer not installed"
  fi

  t13_probe "$FLOW_NEXT" "$plan" C.UTF-8 '# Tasks
- [ ] T001 a
- [ ] T002 b
- [ ] T003 c'
  gate_k=$(printf '%s\n' "$t13_gate_line" | sed -n 's/.*K=\([0-9][0-9]*\).*/\1/p')
  pc_tasks=$(printf '%s\n' "$t13_pc_out" | /usr/bin/grep -c '^PLAN-CHECK-C1 Task ' || true)

  if [ "$gate_k" = "$expected" ] && [ "$pc_tasks" = "$expected" ]; then
    assert_pass "Test T13.C7-locale: under LC_ALL=C.UTF-8 the gate (K=$gate_k) and --plan-check ($pc_tasks task lines) both match the expected count $expected ($source) on U+3000 and U+2003 task headings"
  else
    assert_fail "Test T13.C7-locale: under LC_ALL=C.UTF-8 the gate and --plan-check must both count $expected ($source) on U+3000 and U+2003 task headings"
    echo "    gate K=${gate_k:-none}; plan-check task lines=$pc_tasks"
    echo "    gate: $t13_gate_line"
  fi
}

test_t13_shared_grammar_accepted_by_both
echo ""

test_t13_shared_grammar_diverging_levels_counted_by_both
echo ""

test_t13_shared_grammar_rejected_by_both
echo ""

test_t13_shared_grammar_mutants_caught
echo ""

test_t13_shared_grammar_utf8_blanks_match_vendor
echo ""

# ---- Task 38 (Tick-In-Task Write-Back): PLAN-CHECK-C3, the tick-line criterion ----
# C3 is evidence-only like C1 and C2 (FR-072): PASS when the task's tick line names exactly the T### IDs in
# the task heading, FAIL when it names others, fewer, or is missing. Each case below must fail for its own
# reason; the mutant test further down proves it by breaking one predicate at a time.

# t38_plan <heading-ids> <tick-ids-or-empty>: a one-task plan on stdout. The tick step is the fixed step from
# bridge.md; an empty <tick-ids> leaves the step out.
t38_plan() {
  local head_ids="$1" tick_ids="$2" tp="${3:-specs/938-example/tasks.md}"
  printf '### Task 1: Example (%s)\n\n' "$head_ids"
  printf 'No failing test: fixture for the tick-line criterion.\n\n'
  if [ -n "$tick_ids" ]; then
    printf -- '- [ ] Flip the task ticks\n\n```bash\n'
    printf "sed -i -E 's/^- \\\\[ \\\\] (%s)([^0-9]|\$)/- [X] \\\\1\\\\2/' %s\n" "$tick_ids" "$tp"
    printf 'test "$(grep -cE '"'"'^- \\[[Xx]\\] (%s)([^0-9]|$)'"'"' %s)" -eq 2\n' "$tick_ids" "$tp"
    printf 'git add %s\n```\n' "$tp"
  fi
}

# t38_run <flow-next-path> <plan-text>: runs --plan-check on a fixture; sets t38_out, t38_rc.
t38_run() {
  local bin="$1" plan_text="$2" tmpdir
  tmpdir=$(mktemp -d)
  mkdir -p "$tmpdir/specs/938-example"
  plan_check_setup_feature "$tmpdir/specs/938-example/" "FR-938" "T001"
  plan_check_write_flow_record "$tmpdir/flow-record.md" "specs/938-example/"
  printf '%s\n' "$plan_text" > "$tmpdir/plan.md"
  t38_rc=0
  t38_out=$("$bin" "$tmpdir/specs/938-example/" "$tmpdir/flow-record.md" --plan-check "$tmpdir/plan.md" 2>/dev/null) || t38_rc=$?
  rm -rf "$tmpdir"
}

T39_OPEN_SET="T051,T054,T055,T059,T060,T065,T071,T072,T076,T081,T085,T103"

# t39_write_fixture <tasks.md> <sdd-plan.md>: a synthetic feature of tasks T001 to T103, the T39_OPEN_SET ones open and
# the rest ticked, with one plan task heading per ID.
t39_write_fixture() {
  local n id mark
  printf '# Tasks\n\n' > "$1"
  printf '# Plan\n' > "$2"
  for n in $(seq 1 103); do
    id=$(printf 'T%03d' "$n"); mark=X
    case ",$T39_OPEN_SET," in *",$id,"*) mark=' ' ;; esac
    printf -- '- [%s] %s step %s\n' "$mark" "$id" "$n" >> "$1"
    printf '\n### Task %s: step %s (%s)\n\nbody\n' "$n" "$n" "$id" >> "$2"
  done
}

# Part (iii): the fixed step run on a 103-task tasks.md. T051 and T054 are open there; T001 and T002 are already done.
test_t38_sed_line_on_real_tasks_md() {
  local tmpdir orig work changed
  tmpdir=$(mktemp -d)
  trap "rm -rf $tmpdir" RETURN
  orig="$tmpdir/tasks.orig.md"
  t39_write_fixture "$orig" "$tmpdir/plan.md"
  mkdir -p "$tmpdir/work/specs/009-supespec-flow-plugin"
  cp "$orig" "$tmpdir/work/specs/009-supespec-flow-plugin/tasks.md"
  local real="specs/009-supespec-flow-plugin/tasks.md"  # repo-relative, run from the repo root (Task 61, I3)
  (
    cd "$tmpdir/work" || exit 9
    sed -i -E 's/^- \[ \] (T051|T054)([^0-9]|$)/- [X] \1\2/' "$real"
    test "$(command grep -cE '^- \[[Xx]\] (T051|T054)([^0-9]|$)' "$real")" -eq 2
  )
  assert_exit_code "$?" "0" "Test T38.REAL.1: the fixed step's sed runs and its count check passes on the 103-task tasks.md (T051, T054)"
  changed=$(diff "$orig" "$tmpdir/work/$real" | command grep -c '^>' || true)
  if [ "$changed" = "2" ] && [ "$(diff "$orig" "$tmpdir/work/$real" | command grep -c '^<')" = "2" ]; then
    assert_pass "Test T38.REAL.2: exactly 2 lines changed (diff shows 2 '<' and 2 '>' lines)"
  else
    assert_fail "Test T38.REAL.2: expected exactly 2 changed lines, diff:
$(diff "$orig" "$tmpdir/work/$real")"
  fi
  if diff "$orig" "$tmpdir/work/$real" | command grep '^>' | grep_drain -vE '^> - \[X\] (T051|T054)([^0-9]|$)'; then
    assert_fail "Test T38.REAL.3: a changed line is not T051 or T054"
  else
    assert_pass "Test T38.REAL.3: every changed line is T051 or T054"
  fi
  # Near-collision: T05 must not flip T051.
  cp "$orig" "$tmpdir/work/$real"
  (cd "$tmpdir/work" && sed -i -E 's/^- \[ \] (T05)([^0-9]|$)/- [X] \1\2/' "$real")
  if cmp -s "$orig" "$tmpdir/work/$real"; then
    assert_pass "Test T38.REAL.4: a near-collision ID (T05) leaves T051 open"
  else
    assert_fail "Test T38.REAL.4: T05 flipped something"
  fi
}

test_t38_sed_line_on_real_tasks_md
echo ""

# ---- Task 39: Read-Only Reconcile Check (flow-next --reconcile-check; closes the silent-ticking defect) ----

T39_FEATURE_REL="specs/009-supespec-flow-plugin/"
T39_PLAN_REL="specs/009-supespec-flow-plugin/009-supespec-flow-plugin-sdd-plan.md"

# t39_make_repo <dir> [stage-rows] [skip-plan-commit]: a throwaway git repo holding the synthetic 009 tasks.md and SDD
# plan, committed as the bridge commit, plus a committed flow record carrying sdd_plan_path.
# With a third argument "skip-plan-commit" the plan is left untracked (no commit touches it).
t39_make_repo() {
  local dir="$1" rows="${2:-}" skip_plan="${3:-}"
  mkdir -p "$dir/$T39_FEATURE_REL"
  t39_write_fixture "$dir/${T39_FEATURE_REL}tasks.md" "$dir/$T39_PLAN_REL" || return 1
  {
    printf -- '---\nstatus: active\nflow: Full\nisolation: worktree\nworktree_path: ""\nfeature_dir: %s\nstarted: 2026-10-18\nupdated: 2026-10-18\nsdd_plan_path: %s\n---\n\n' "$T39_FEATURE_REL" "$T39_PLAN_REL"
    printf '| Stage | Status | Note | Artifact |\n|-------|--------|------|----------|\n'
    if [ -n "$rows" ]; then printf '%s\n' "$rows"; fi
  } > "$dir/flow-record.md"
  measure_rerun_git_init "$dir"
  git -C "$dir" add "${T39_FEATURE_REL}tasks.md" flow-record.md >/dev/null 2>&1
  if [ "$skip_plan" != "skip-plan-commit" ]; then
    git -C "$dir" add "$T39_PLAN_REL" >/dev/null 2>&1
  fi
  git -C "$dir" commit -q -m "bridge" >/dev/null 2>&1
}

# t39_run <dir> [flags...]: runs flow-next from inside the repo; sets t39_out, t39_err, t39_rc.
t39_run() {
  local dir="$1"; shift
  t39_rc=0
  t39_out=$(cd "$dir" && "$FLOW_NEXT" "$T39_FEATURE_REL" flow-record.md "$@" 2>"${dir}.stderr") || t39_rc=$?
  t39_err=$(cat "${dir}.stderr")
}

t39_ids_of() { printf '%s' "$1" | sed -E 's/^ASK tasks cited by the plan but still open: ([^ ]*) .*/\1/' | tr ',' '\n' | sort | paste -sd, -; }

test_t39_reconcile_check_open_ask_real_content() {
  local tmpdir; tmpdir=$(mktemp -d); trap "rm -rf $tmpdir" RETURN
  local repo="$tmpdir/r"
  if ! t39_make_repo "$repo"; then assert_fail "Test T39.i.0: could not build the 009 fixture"; return; fi
  local sha_before sha_after head_before head_after real_head_before real_head_after
  sha_before=$(sha256sum "$repo/${T39_FEATURE_REL}tasks.md" | cut -d' ' -f1)
  head_before=$(git -C "$repo" rev-parse HEAD)
  real_head_before=$(git -C "$REPO_ROOT" rev-parse HEAD)
  t39_run "$repo" --reconcile-check
  sha_after=$(sha256sum "$repo/${T39_FEATURE_REL}tasks.md" | cut -d' ' -f1)
  head_after=$(git -C "$repo" rev-parse HEAD)
  real_head_after=$(git -C "$REPO_ROOT" rev-parse HEAD)
  assert_exit_code "$t39_rc" "0" "Test T39.i.1: exits 0 on the synthetic 009 tasks.md and plan"
  assert_stdout_exact "$(printf '%s\n' "$t39_out" | wc -l | tr -d ' ')" "1" "Test T39.i.2: exactly one stdout line"
  assert_stdout_exact "$(t39_ids_of "$t39_out")" "$T39_OPEN_SET" "Test T39.i.3: the ASK names exactly the 12 open plan-cited tasks (sorted set)"
  # The question offers exactly three options and none of them marks a task complete.
  local options; options=$(printf '%s' "$t39_out" | sed -E 's/^.* — (.*)\?$/\1/')
  assert_stdout_exact "$options" "re-run the open tasks | leave open with reason | stop" "Test T39.i.4: the three answers are re-run, leave open with reason, stop, in that order"
  assert_stdout_exact "$(printf '%s' "$options" | tr '|' '\n' | awk 'END { print NR }')" "3" "Test T39.i.5: exactly three options"
  if printf '%s' "$t39_out" | grep_drain -iE 'mark|complete|tick|flip|done'; then
    assert_fail "Test T39.i.6: the ASK offers wording that marks a task complete: $t39_out"
  else
    assert_pass "Test T39.i.6: the ASK contains no mark/complete/tick/flip/done wording"
  fi
  assert_stdout_exact "$sha_after" "$sha_before" "Test T39.i.7: tasks.md sha256 unchanged (nothing ticked)"
  assert_stdout_exact "$head_after" "$head_before" "Test T39.i.8: the fixture repo HEAD unchanged (nothing committed)"
  assert_stdout_exact "$real_head_after" "$real_head_before" "Test T39.i.9: the real repository HEAD unchanged"
  assert_stdout_empty "$(git -C "$repo" status --porcelain)" "Test T39.i.10: the fixture working tree is clean (nothing written)"
  assert_stdout_empty "$t39_err" "Test T39.i.11: nothing on stderr"
}

test_t39_reconcile_check_all_flipped_next_finish() {
  local tmpdir; tmpdir=$(mktemp -d); trap "rm -rf $tmpdir" RETURN
  local repo="$tmpdir/r"
  t39_make_repo "$repo" || { assert_fail "Test T39.ii.0: fixture"; return; }
  local f="$repo/${T39_FEATURE_REL}tasks.md" id
  for id in ${T39_OPEN_SET//,/ }; do sed -i -E "s/^- \[ \] ${id}([^0-9]|\$)/- [X] ${id}\1/" "$f"; done
  t39_run "$repo" --reconcile-check
  assert_exit_code "$t39_rc" "0" "Test T39.ii.1: exits 0"
  assert_stdout_exact "$t39_out" "NEXT finish | WHY every plan-cited task is checked in tasks.md" "Test T39.ii.2: the 12 flipped (checkbox flips only) prints NEXT finish"
}

test_t39_reconcile_check_beyond_flips() {
  local tmpdir; tmpdir=$(mktemp -d); trap "rm -rf $tmpdir" RETURN
  local repo="$tmpdir/r"
  t39_make_repo "$repo" || { assert_fail "Test T39.iii.0: fixture"; return; }
  local f="$repo/${T39_FEATURE_REL}tasks.md" sha
  sha=$(git -C "$repo" log -1 --format=%h -- "$T39_PLAN_REL")
  printf -- '- [ ] T999 a task appended after the bridge\n' >> "$f"
  t39_run "$repo" --reconcile-check
  assert_stdout_exact "$t39_out" "ASK tasks.md changed beyond checkbox flips since the bridge ($sha): re-bridge | proceed with reason | stop?" "Test T39.iii.1: an appended task line prints the beyond-flips ASK with the bridge sha"
  # Both conditions at once: 12 plan-cited tasks still open AND the beyond-flips change -> beyond-flips wins.
  assert_stdout_exact "$(printf '%s\n' "$t39_out" | wc -l | tr -d ' ')" "1" "Test T39.vii.1: both conditions hold, still exactly one stdout line"
  if printf '%s' "$t39_out" | grep_drain 'still open'; then
    assert_fail "Test T39.vii.2: the open-task ASK was printed although the beyond-flips condition held"
  else
    assert_pass "Test T39.vii.2: both conditions at once print the beyond-flips ASK, not the open-task ASK"
  fi
  git -C "$repo" checkout -q -- "${T39_FEATURE_REL}tasks.md"
  sed -i -E 's/^- \[ \] T051([^0-9])/- [ ] T951\1/' "$f"
  t39_run "$repo" --reconcile-check
  assert_stdout_exact "$t39_out" "ASK tasks.md changed beyond checkbox flips since the bridge ($sha): re-bridge | proceed with reason | stop?" "Test T39.iii.2: a renumbered task prints the beyond-flips ASK"
  # A flip combined with a reworded line is beyond flips (isolates the checkbox normalisation).
  git -C "$repo" checkout -q -- "${T39_FEATURE_REL}tasks.md"
  sed -i -E 's/^- \[ \] T051 (.*)$/- [X] T051 \1 (reworded)/' "$f"
  t39_run "$repo" --reconcile-check
  assert_stdout_contains "$t39_out" "^ASK tasks.md changed beyond checkbox flips" "Test T39.iii.3: a flip combined with a reworded line is beyond flips"
  # A lower-case [x] flip alone is only a flip: the open-task ASK, with T051 gone from the set.
  git -C "$repo" checkout -q -- "${T39_FEATURE_REL}tasks.md"
  sed -i -E 's/^- \[ \] T051([^0-9])/- [x] T051\1/' "$f"
  t39_run "$repo" --reconcile-check
  assert_stdout_exact "$(t39_ids_of "$t39_out")" "T054,T055,T059,T060,T065,T071,T072,T076,T081,T085,T103" "Test T39.iii.4: a lower-case [x] flip alone is a flip: the open-task ASK, T051 left the set"
}

test_t39_reconcile_check_runs_when_sdd_stopped() {
  local tmpdir; tmpdir=$(mktemp -d); trap "rm -rf $tmpdir" RETURN
  local repo="$tmpdir/r"
  local rows='| bridge | done | plan-accepted | |
| build | stopped | SDD stopped early | |'
  t39_make_repo "$repo" "$rows" || { assert_fail "Test T39.iv.0: fixture"; return; }
  t39_run "$repo" --reconcile-check
  assert_stdout_exact "$(t39_ids_of "$t39_out")" "$T39_OPEN_SET" "Test T39.iv.1: with the build row stopped the check still runs and names the 12 open tasks"
}

test_t39_reconcile_check_exclusive_flags() {
  local tmpdir; tmpdir=$(mktemp -d); trap "rm -rf $tmpdir" RETURN
  local repo="$tmpdir/r"
  t39_make_repo "$repo" || { assert_fail "Test T39.v.0: fixture"; return; }
  local expected="usage: --measure-rerun, --plan-check and --reconcile-check are mutually exclusive" combo n=0
  for combo in "--reconcile-check --plan-check" "--plan-check --reconcile-check" "--reconcile-check --measure-rerun" "--measure-rerun --reconcile-check" "--measure-rerun --plan-check" "--plan-check --measure-rerun" "--measure-rerun --plan-check --reconcile-check"; do
    n=$((n + 1))
    # shellcheck disable=SC2086
    t39_run "$repo" $combo
    assert_exit_code "$t39_rc" "2" "Test T39.v.$n.a: '$combo' exits 2"
    assert_stdout_empty "$t39_out" "Test T39.v.$n.b: '$combo' prints nothing to stdout"
    assert_stdout_exact "$t39_err" "$expected" "Test T39.v.$n.c: '$combo' prints the exact three-flag stderr line"
  done
}

test_t39_reconcile_check_could_not_evaluate() {
  local tmpdir; tmpdir=$(mktemp -d); trap "rm -rf $tmpdir" RETURN
  local repo="$tmpdir/r"
  t39_make_repo "$repo" || { assert_fail "Test T39.vi.0: fixture"; return; }
  mv "$repo/${T39_FEATURE_REL}tasks.md" "$tmpdir/tasks.moved"
  t39_run "$repo" --reconcile-check
  assert_exit_code "$t39_rc" "1" "Test T39.vi.1: a missing tasks.md exits 1"
  assert_stdout_empty "$t39_out" "Test T39.vi.2: a missing tasks.md prints nothing to stdout (never all clear)"
  assert_stdout_contains "$t39_err" "reconcile-check: could not evaluate: unreadable specs/009-supespec-flow-plugin/tasks.md" "Test T39.vi.3: stderr names the unreadable tasks.md repo-relative"
  mv "$tmpdir/tasks.moved" "$repo/${T39_FEATURE_REL}tasks.md"
  mv "$repo/$T39_PLAN_REL" "$tmpdir/plan.moved"
  t39_run "$repo" --reconcile-check
  assert_exit_code "$t39_rc" "1" "Test T39.vi.4: a missing plan exits 1"
  assert_stdout_empty "$t39_out" "Test T39.vi.5: a missing plan prints nothing to stdout"
  # A plan no commit touches: nothing to compare tasks.md against, so the check cannot be evaluated.
  local bare="$tmpdir/bare"
  t39_make_repo "$bare" "" skip-plan-commit || { assert_fail "Test T39.vi.6: fixture"; return; }
  t39_run "$bare" --reconcile-check
  assert_exit_code "$t39_rc" "1" "Test T39.vi.6: a plan no commit touches exits 1"
  assert_stdout_empty "$t39_out" "Test T39.vi.7: a plan no commit touches prints nothing to stdout"
}

test_t39_reconcile_answer_paths() {
  local tmpdir; tmpdir=$(mktemp -d); trap "rm -rf $tmpdir" RETURN
  # (viii) re-run: bridge, build and reconcile back at pending -> the bridge stage is the next step.
  local rows_rerun='| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| tasks | done | | |
| analyze | done | | |
| bridge | pending | | |
| build | pending | | |
| reconcile | pending | | |
| finish | pending | | |'
  t39_make_repo "$tmpdir/rerun" "$rows_rerun" || { assert_fail "Test T39.viii.0: fixture"; return; }
  t39_run "$tmpdir/rerun"
  assert_stdout_contains "$t39_out" "^NEXT bridge | " "Test T39.viii.1: bridge, build and reconcile pending -> the bridge stage is the next step"
  # The re-planned plan cites only the open IDs; the coverage gate does not demand the checked ones.
  local rows_gate='| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| tasks | done | | |
| analyze | done | | |
| bridge | done | plan-accepted | |
| build | pending | | |'
  t39_make_repo "$tmpdir/gate" "$rows_gate" || { assert_fail "Test T39.viii.2: fixture"; return; }
  printf '# Tasks\n\n- [X] T001 done already\n- [X] T002 done already\n- [ ] T003 open\n- [ ] T004 open\n' > "$tmpdir/gate/${T39_FEATURE_REL}tasks.md"
  printf '# Plan\n\n### Task 1: first (T003)\n\nbody\n\n### Task 2: second (T004)\n\nbody\n\n## Already complete\n\n- T001, T002\n' > "$tmpdir/gate/$T39_PLAN_REL"
  t39_run "$tmpdir/gate"
  assert_stdout_contains "$t39_out" "^NEXT build | WHY Sliceability and Coverage Gate passed (K=2)" "Test T39.viii.2: a plan citing only the open IDs passes the coverage gate with NEXT build (checked IDs not demanded)"
  # (ix) leave open: reconcile done with a deferred Note, finish pending -> the finish stage; not re-asked.
  local rows_leave='| bridge | done | plan-accepted | |
| build | done | | |
| reconcile | done | deferred: T051 — review has not passed | |
| finish | pending | | |'
  t39_make_repo "$tmpdir/leave" "$rows_leave" || { assert_fail "Test T39.ix.0: fixture"; return; }
  t39_run "$tmpdir/leave"
  assert_stdout_exact "$t39_out" "NEXT finish | WHY this stage needs to run" "Test T39.ix.1: reconcile done with a deferred Note prints the finish stage line"
  # (x) stop: reconcile stopped is re-emitted as NEXT.
  local rows_stop='| bridge | done | plan-accepted | |
| build | done | | |
| reconcile | stopped | operator stopped at the reconcile check | |
| finish | pending | | |'
  t39_make_repo "$tmpdir/stop" "$rows_stop" || { assert_fail "Test T39.x.0: fixture"; return; }
  t39_run "$tmpdir/stop"
  assert_stdout_contains "$t39_out" "^NEXT reconcile | " "Test T39.x.1: a stopped reconcile row is re-emitted as NEXT reconcile"
}

# t39_mutant <name> <python-old> <python-new>: writes a mutated copy of flow-next to $T39_MUT; fails the test if
# the predicate text is not found (the mutation must really apply).
t39_mutant() {
  python3 - "$FLOW_NEXT_REAL" "$T39_MUT" "$1" "$2" <<'PYEOF'
import sys
src, dst, old, new = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
s = open(src).read()
if s.count(old) != 1:
    sys.exit(3)
open(dst, 'w').write(s.replace(old, new))
PYEOF
  local rc=$?
  chmod +x "$T39_MUT"
  return $rc
}

# Mutants: each mutates one RC-MUTATION-POINT predicate in a scratch copy of the script and must change the output
# its own case pins. The real script is never touched.
test_t39_reconcile_mutants_caught() {
  local tmpdir; tmpdir=$(mktemp -d); trap "rm -rf $tmpdir" RETURN
  T39_MUT="$tmpdir/flow-next-mutant"
  local saved="$FLOW_NEXT"
  t39_make_repo "$tmpdir/plain" || { assert_fail "Test T39.MUT.0: fixture"; return; }
  t39_make_repo "$tmpdir/flipped" || { assert_fail "Test T39.MUT.0: fixture"; return; }
  sed -i -E 's/^- \[ \] (T[0-9]{3,})/- [X] \1/' "$tmpdir/flipped/${T39_FEATURE_REL}tasks.md"
  t39_make_repo "$tmpdir/both" || { assert_fail "Test T39.MUT.0: fixture"; return; }
  printf -- '- [ ] T999 appended\n' >> "$tmpdir/both/${T39_FEATURE_REL}tasks.md"
  t39_make_repo "$tmpdir/pureflip" || { assert_fail "Test T39.MUT.0: fixture"; return; }
  sed -i -E 's/^- \[ \] (T051|T054)([^0-9])/- [X] \1\2/' "$tmpdir/pureflip/${T39_FEATURE_REL}tasks.md"
  t39_make_repo "$tmpdir/notasks" || { assert_fail "Test T39.MUT.0: fixture"; return; }
  mv "$tmpdir/notasks/${T39_FEATURE_REL}tasks.md" "$tmpdir/notasks.moved"

  # M1: open-line detection matches checked lines too -> an all-checked tasks.md no longer prints NEXT finish.
  if t39_mutant 'rc_open_ids=$(grep -E "^- \[ \] $rc_id_pattern" "$rc_tasks_file" | sed -E "s/^- \[ \] ($rc_id_pattern)' 'rc_open_ids=$(grep -E "^- \[[ X]\] $rc_id_pattern" "$rc_tasks_file" | sed -E "s/^- \[[ X]\] ($rc_id_pattern)'; then
    FLOW_NEXT="$T39_MUT"; t39_run "$tmpdir/flipped" --reconcile-check; FLOW_NEXT="$saved"
    if [ "$t39_out" = "NEXT finish | WHY every plan-cited task is checked in tasks.md" ]; then assert_fail "Test T39.MUT.1: mutant open-lines not caught"; else assert_pass "Test T39.MUT.1: mutant open-lines is caught by the all-checked NEXT finish case (ii)"; fi
  else assert_fail "Test T39.MUT.1: the mutation did not apply"; fi

  # M2: precedence swapped (open list tested first) -> the both-conditions case prints the open-task ASK.
  if t39_mutant 'if [ "$rc_beyond_flips" = "true" ]; then # RC-MUTATION-POINT: precedence' 'if [ -z "$rc_open_cited" ] && [ "$rc_beyond_flips" = "true" ]; then # RC-MUTATION-POINT: precedence'; then
    FLOW_NEXT="$T39_MUT"; t39_run "$tmpdir/both" --reconcile-check; FLOW_NEXT="$saved"
    if printf '%s' "$t39_out" | grep_drain 'still open'; then assert_pass "Test T39.MUT.2: mutant precedence is caught by the both-conditions case (vii)"; else assert_fail "Test T39.MUT.2: mutant precedence not caught"; fi
  else assert_fail "Test T39.MUT.2: the mutation did not apply"; fi

  # M3: beyond-flips never fires -> the appended-line case loses its ASK.
  if t39_mutant '!= "$(rc_norm_checkbox < "$rc_tasks_file")" ]; then # RC-MUTATION-POINT: beyond-flips' '!= "$(rc_norm_checkbox < "$rc_tasks_file")" ] && false; then # RC-MUTATION-POINT: beyond-flips'; then
    FLOW_NEXT="$T39_MUT"; t39_run "$tmpdir/both" --reconcile-check; FLOW_NEXT="$saved"
    if printf '%s' "$t39_out" | grep_drain 'beyond checkbox flips'; then assert_fail "Test T39.MUT.3: mutant beyond-flips not caught"; else assert_pass "Test T39.MUT.3: mutant beyond-flips (never fires) is caught by the appended-line case (iii)"; fi
  else assert_fail "Test T39.MUT.3: the mutation did not apply"; fi

  # M4: normalisation dropped -> a pure checkbox flip is reported as beyond flips.
  if t39_mutant "sed -E 's/^([[:space:]]*)- \\[[ xX]\\]/\\1- [?]/'" 'cat'; then
    FLOW_NEXT="$T39_MUT"; t39_run "$tmpdir/pureflip" --reconcile-check; FLOW_NEXT="$saved"
    if printf '%s' "$t39_out" | grep_drain 'beyond checkbox flips'; then assert_pass "Test T39.MUT.4: mutant no-normalisation is caught: a pure flip is reported as beyond flips (iii.4 / ii)"; else assert_fail "Test T39.MUT.4: mutant no-normalisation not caught"; fi
  else assert_fail "Test T39.MUT.4: the mutation did not apply"; fi

  # M5: the unreadable-tasks.md exit-1 check removed -> the missing-file case no longer exits 1 with empty stdout.
  if t39_mutant 'if [ ! -f "$rc_tasks_file" ] || [ ! -r "$rc_tasks_file" ]; then # RC-MUTATION-POINT: tasks-unreadable' 'if false; then # RC-MUTATION-POINT: tasks-unreadable'; then
    FLOW_NEXT="$T39_MUT"; t39_run "$tmpdir/notasks" --reconcile-check; FLOW_NEXT="$saved"
    if printf '%s' "$t39_err" | grep_drain 'could not evaluate: unreadable specs/009-supespec-flow-plugin/tasks.md'; then assert_fail "Test T39.MUT.5: mutant tasks-unreadable not caught"; else assert_pass "Test T39.MUT.5: mutant tasks-unreadable is caught by the missing tasks.md case (vi): stderr no longer carries the could-not-evaluate message"; fi
  else assert_fail "Test T39.MUT.5: the mutation did not apply"; fi

  # M6: the missing-plan exit-1 check removed.
  if t39_mutant 'if [ ! -f "$rc_plan_path" ] || [ ! -r "$rc_plan_path" ]; then # RC-MUTATION-POINT: plan-unreadable' 'if false; then # RC-MUTATION-POINT: plan-unreadable'; then
    mv "$tmpdir/plain/$T39_PLAN_REL" "$tmpdir/plan.moved"
    FLOW_NEXT="$T39_MUT"; t39_run "$tmpdir/plain" --reconcile-check; FLOW_NEXT="$saved"
    if printf '%s' "$t39_err" | grep_drain 'unreadable plan'; then assert_fail "Test T39.MUT.6: mutant plan-unreadable not caught"; else assert_pass "Test T39.MUT.6: mutant plan-unreadable is caught by the missing plan case (vi): stderr no longer names the unreadable plan"; fi
  else assert_fail "Test T39.MUT.6: the mutation did not apply"; fi
}

# Task 39 fix round 1 (fail closed, flow-next-C2 class): a tasks.md with no task lines, or a plan citing an ID that
# tasks.md has neither open nor checked, can not be evaluated; it is never reported as all clear.
t39_commit_pair() {
  local repo="$1" tasks="$2" plan="$3"
  printf '%s' "$tasks" > "$repo/${T39_FEATURE_REL}tasks.md"
  printf '%s' "$plan" > "$repo/$T39_PLAN_REL"
  git -C "$repo" add "${T39_FEATURE_REL}tasks.md" "$T39_PLAN_REL" >/dev/null 2>&1
  git -C "$repo" commit -q -m "bridge again" >/dev/null 2>&1
}

test_t39_reconcile_check_fails_closed() {
  local tmpdir; tmpdir=$(mktemp -d); trap "rm -rf $tmpdir" RETURN
  local plan_ok=$'# Plan\n\n### Task 1: a\n\nbody\n'  # no cited ID: only the no-task-lines predicate can catch these cases
  t39_make_repo "$tmpdir/empty" || { assert_fail "Test T39.FC.0: fixture"; return; }
  t39_commit_pair "$tmpdir/empty" "" "$plan_ok"
  t39_run "$tmpdir/empty" --reconcile-check
  assert_exit_code "$t39_rc" "1" "Test T39.FC.1: an empty tasks.md exits 1"
  assert_stdout_empty "$t39_out" "Test T39.FC.2: an empty tasks.md prints nothing to stdout (no false NEXT finish)"
  assert_stdout_exact "$t39_err" "--reconcile-check: could not evaluate: no task lines in specs/009-supespec-flow-plugin/tasks.md" "Test T39.FC.3: stderr names the cause: no task lines"
  t39_make_repo "$tmpdir/star" || { assert_fail "Test T39.FC.0: fixture"; return; }
  t39_commit_pair "$tmpdir/star" $'# Tasks\n\n* [ ] T001 a\n* [ ] T002 b\n' "$plan_ok"
  t39_run "$tmpdir/star" --reconcile-check
  assert_exit_code "$t39_rc" "1" "Test T39.FC.4: a tasks.md whose task lines are all reformatted '* [ ]' exits 1"
  assert_stdout_empty "$t39_out" "Test T39.FC.5: reformatted task lines print nothing to stdout"
  assert_stdout_exact "$t39_err" "--reconcile-check: could not evaluate: no task lines in specs/009-supespec-flow-plugin/tasks.md" "Test T39.FC.6: stderr names the cause: no task lines"
  t39_make_repo "$tmpdir/absent" || { assert_fail "Test T39.FC.0: fixture"; return; }
  t39_commit_pair "$tmpdir/absent" $'# Tasks\n\n- [X] T001 a\n- [X] T002 b\n' $'# Plan\n\n### Task 1: a (T001)\n\nbody\n\n### Task 2: b (T998)\n\nbody\n'
  t39_run "$tmpdir/absent" --reconcile-check
  assert_exit_code "$t39_rc" "1" "Test T39.FC.7: a plan-cited ID absent from tasks.md (all others checked) exits 1"
  assert_stdout_empty "$t39_out" "Test T39.FC.8: an absent plan-cited ID prints nothing to stdout"
  assert_stdout_exact "$t39_err" "--reconcile-check: could not evaluate: the plan cites IDs absent from specs/009-supespec-flow-plugin/tasks.md: T998" "Test T39.FC.9: stderr names the cause and the ID"
  # Control: the same shape with every cited ID present is a clean NEXT finish.
  t39_make_repo "$tmpdir/ok" || { assert_fail "Test T39.FC.0: fixture"; return; }
  t39_commit_pair "$tmpdir/ok" $'# Tasks\n\n- [X] T001 a\n- [X] T002 b\n' $'# Plan\n\n### Task 1: a (T001)\n\nbody\n\n### Task 2: b (T002)\n\nbody\n'
  t39_run "$tmpdir/ok" --reconcile-check
  assert_stdout_exact "$t39_out" "NEXT finish | WHY every plan-cited task is checked in tasks.md" "Test T39.FC.10: control, every cited ID present and checked prints NEXT finish"

  # Mutants, one per new branch.
  T39_MUT="$tmpdir/flow-next-mutant"; local saved="$FLOW_NEXT"
  if t39_mutant 'elif [ -z "$rc_all_ids" ]; then # RC-MUTATION-POINT: no-task-lines' 'elif false; then # RC-MUTATION-POINT: no-task-lines'; then
    FLOW_NEXT="$T39_MUT"; t39_run "$tmpdir/empty" --reconcile-check; local m1="$t39_out"; t39_run "$tmpdir/star" --reconcile-check; FLOW_NEXT="$saved"
    if [ "$m1" = "NEXT finish | WHY every plan-cited task is checked in tasks.md" ] && [ "$t39_rc" = "0" ]; then assert_pass "Test T39.FC.MUT.1: mutant no-task-lines is caught: the empty and '* [ ]' cases print the false NEXT finish"; else assert_fail "Test T39.FC.MUT.1: mutant no-task-lines not caught"; fi
  else assert_fail "Test T39.FC.MUT.1: the mutation did not apply"; fi
  if t39_mutant "elif [ -n \"\$(comm -23 <(printf '%s\\n' \"\$rc_plan_ids\") <(printf '%s\\n' \"\$rc_all_ids\") | grep -v '^\$')\" ]; then # RC-MUTATION-POINT: absent-ids" 'elif false; then # RC-MUTATION-POINT: absent-ids'; then
    FLOW_NEXT="$T39_MUT"; t39_run "$tmpdir/absent" --reconcile-check; FLOW_NEXT="$saved"
    if [ "$t39_out" = "NEXT finish | WHY every plan-cited task is checked in tasks.md" ] && [ "$t39_rc" = "0" ]; then assert_pass "Test T39.FC.MUT.2: mutant absent-ids is caught: the absent-ID case prints the false NEXT finish"; else assert_fail "Test T39.FC.MUT.2: mutant absent-ids not caught"; fi
  else assert_fail "Test T39.FC.MUT.2: the mutation did not apply"; fi
}

test_t39_reconcile_check_open_ask_real_content
echo ""
test_t39_reconcile_check_all_flipped_next_finish
echo ""
test_t39_reconcile_check_beyond_flips
echo ""
test_t39_reconcile_check_runs_when_sdd_stopped
echo ""
test_t39_reconcile_check_exclusive_flags
echo ""
test_t39_reconcile_check_could_not_evaluate
echo ""
test_t39_reconcile_answer_paths
echo ""
test_t39_reconcile_mutants_caught
echo ""
test_t39_reconcile_check_fails_closed
echo ""

# ---- Task 61: final-review fixes (research/round28-pr5-code-review/verify-6b.txt) ----

# t61_repo <dir>: a git repo with one empty commit and NO specs/ directory (the real state before speckit-specify).
t61_repo() {
  mkdir -p "$1"
  git -C "$1" init -q
  git -C "$1" config user.email "test@example.com"
  git -C "$1" config user.name "Test"
  git -C "$1" commit -q --allow-empty -m init
}

# t61_record <path> <flow> <feature_dir> <rows>: a flow record with the given Stage Table rows.
t61_record() {
  local path="$1" flow="$2" fdir="$3" rows="$4"
  {
    printf '%s\n' '---' 'status: active' "flow: $flow" 'isolation: checkout' 'worktree_path: ""'
    printf 'feature_dir: %s\n' "$fdir"
    printf '%s\n' 'started: 2026-10-21' 'updated: 2026-10-21' '---' ''
    printf '%s\n' '| Stage | Status | Note | Artifact |' '|-------|--------|------|----------|'
    printf '%s\n' "$rows"
  } > "$path"
  wa_artifact "$path"
}

# t61_run <repo> <feature-arg> <record> [flags...]: sets t61_out, t61_err, t61_rc.
t61_run() {
  local repo="$1" farg="$2" rec="$3"; shift 3
  t61_rc=0
  t61_out=$(cd "$repo" && "$FLOW_NEXT" "$farg" "$rec" "$@" 2>"$repo.stderr") || t61_rc=$?
  t61_err=$(cat "$repo.stderr")
}

# Test T61.B1a (Tested Next-Step Script, FR-051; Brainstorm-to-Specify Seam S1): the real S1 state is brainstorm
# done, specify pending, and NO feature directory on disk, because speckit-specify creates it. Operator ruling
# 2026-10-21 (option a): normal mode accepts `feature_dir: pending` or a feature dir that does not exist yet.
test_t61_b1a_prespecify_without_feature_dir() {
  local tmpdir; tmpdir=$(mktemp -d); trap "rm -rf $tmpdir" RETURN
  local repo="$tmpdir/r"; t61_repo "$repo"
  local rec="docs/supespec/flows/2026-10-21-full.md"; mkdir -p "$repo/docs/supespec/flows"
  local s1_const="ASK continue with Spec Kit specify or another path? | WHY Brainstorm-to-Specify Seam (S1): brainstorm complete, constitution, then specify, next"
  local s1_spec="ASK continue with Spec Kit specify or another path? | WHY Brainstorm-to-Specify Seam (S1): brainstorm complete, specify next"
  local farg
  for farg in pending specs/001-my-idea/; do
    t61_record "$repo/$rec" Full pending '| isolate | done | | |
| brainstorm | done | | docs/superpowers/specs/2026-10-21-my-idea-design.md |
| constitution | pending | | |
| specify | pending | | |
| clarify | pending | | |'
    assert_stdout_empty "$(ls "$repo/specs" 2>/dev/null)" "Test T61.B1a.0 ($farg): fixture has no specs/ directory on disk"
    t61_run "$repo" "$farg" "$rec"
    assert_exit_code "$t61_rc" "0" "Test T61.B1a.1 ($farg): S1 state (brainstorm done, constitution then specify pending) exits 0 with no feature dir"
    assert_stdout_exact "$(printf '%s\n' "$t61_out" | sed -n 1p | strip_say)" "$s1_const" "Test T61.B1a.2 ($farg): the S1 ASK is printed with no feature dir on disk"
    assert_stdout_empty "$t61_err" "Test T61.B1a.3 ($farg): nothing on stderr"
    t61_record "$repo/$rec" Full pending '| isolate | done | | |
| brainstorm | done | | |
| constitution | skipped | auto: constitution already filled | |
| specify | pending | | |'
    t61_run "$repo" "$farg" "$rec"
    assert_stdout_exact "$(printf '%s\n' "$t61_out" | sed -n 1p | strip_say)" "$s1_spec" "Test T61.B1a.4 ($farg): constitution skipped, specify pending -> the S1 ASK"
    t61_record "$repo/$rec" Full pending '| isolate | done | | |
| brainstorm | pending | | |
| specify | pending | | |'
    t61_run "$repo" "$farg" "$rec"
    assert_exit_code "$t61_rc" "0" "Test T61.B1a.5 ($farg): brainstorm pending exits 0 with no feature dir"
    assert_stdout_exact "$(printf '%s\n' "$t61_out" | sed -n 1p | strip_say)" "NEXT brainstorm | WHY this stage needs to run" "Test T61.B1a.6 ($farg): NEXT brainstorm with no feature dir"
  done
}

# Test T61.B1b (Superpowers Only Flow Definition, FR-011): no Spec Kit directory is ever created in this flow, so
# every flow-next call runs with `feature_dir: pending` and no specs/ on disk.
test_t61_b1b_superpowers_only_without_feature_dir() {
  local tmpdir; tmpdir=$(mktemp -d); trap "rm -rf $tmpdir" RETURN
  local repo="$tmpdir/r"; t61_repo "$repo"
  local rec="docs/supespec/flows/2026-10-21-sp.md"; mkdir -p "$repo/docs/supespec/flows"
  t61_record "$repo/$rec" "Superpowers Only" pending '| isolate | done | | |
| brainstorm | done | | |
| writing-plans | done | | |
| build | pending | | |
| finish | pending | | |'
  assert_stdout_empty "$(ls "$repo/specs" 2>/dev/null)" "Test T61.B1b.0: fixture has no specs/ directory on disk"
  t61_run "$repo" pending "$rec"
  assert_exit_code "$t61_rc" "0" "Test T61.B1b.1: Superpowers Only at build exits 0 with feature_dir pending and no Spec Kit dir"
  assert_stdout_exact "$(printf '%s\n' "$t61_out" | sed -n 1p | strip_say)" "NEXT build | WHY this stage needs to run" "Test T61.B1b.2: NEXT build"
  t61_record "$repo/$rec" "Superpowers Only" pending '| isolate | done | | |
| brainstorm | done | | |
| writing-plans | pending | | |
| build | pending | | |
| finish | pending | | |'
  t61_run "$repo" pending "$rec"
  assert_exit_code "$t61_rc" "0" "Test T61.B1b.3: Superpowers Only at writing-plans exits 0"
  assert_stdout_exact "$(printf '%s\n' "$t61_out" | sed -n 1p | strip_say)" "NEXT writing-plans | WHY this stage needs to run" "Test T61.B1b.4: NEXT writing-plans"
  t61_record "$repo/$rec" "Superpowers Only" pending '| isolate | done | | |
| brainstorm | done | | |
| writing-plans | done | | |
| build | done | | |
| finish | pending | | |'
  t61_run "$repo" pending "$rec"
  assert_stdout_exact "$(printf '%s\n' "$t61_out" | sed -n 1p | strip_say)" "NEXT finish | WHY this stage needs to run" "Test T61.B1b.5: NEXT finish"
}

# Test T61.B1c: only the gate, --plan-check, --reconcile-check (and --measure-rerun, which reads spec.md) still
# need an existing feature dir; each fails closed, exit 1, stderr names the dir, nothing on stdout.
test_t61_b1c_artifact_modes_still_require_feature_dir() {
  local tmpdir; tmpdir=$(mktemp -d); trap "rm -rf $tmpdir" RETURN
  local repo="$tmpdir/r"; t61_repo "$repo"
  local rec="docs/supespec/flows/2026-10-21-full.md"; mkdir -p "$repo/docs/supespec/flows"
  t61_record "$repo/$rec" Full pending '| specify | done | | |
| bridge | done | plan-accepted | |
| build | pending | | |'
  local label flag
  for flag in "" "--plan-check" "--reconcile-check" "--measure-rerun"; do
    label="${flag:-gate (normal mode, bridge done, build next)}"
    # shellcheck disable=SC2086
    t61_run "$repo" pending "$rec" $flag
    assert_exit_code "$t61_rc" "1" "Test T61.B1c.1 ($label): a missing feature dir exits 1"
    assert_stdout_empty "$t61_out" "Test T61.B1c.2 ($label): nothing on stdout"
    assert_stdout_exact "$t61_err" "feature-dir does not exist: pending" "Test T61.B1c.3 ($label): stderr names the missing feature dir"
  done
  # An empty feature-dir argument is still a usage error in normal mode.
  t61_record "$repo/$rec" Full pending '| brainstorm | pending | | |'
  t61_run "$repo" "" "$rec"
  assert_exit_code "$t61_rc" "1" "Test T61.B1c.4: an empty feature-dir argument exits 1 in normal mode"
  assert_stdout_empty "$t61_out" "Test T61.B1c.5: an empty feature-dir argument prints nothing to stdout"
}

# Test T61.B1d (record.md): the template defines the pre-specify value and the update rule; SKILL.md says what to pass.
test_t61_b1d_record_defines_pending() {
  local rec="$REPO_ROOT/plugins/supespec/skills/flow/record.md" skill="$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md"
  if command grep -q 'feature_dir: pending' "$rec"; then assert_pass "Test T61.B1d.1: record.md defines feature_dir: pending"; else assert_fail "Test T61.B1d.1: record.md does not define feature_dir: pending"; fi
  if command grep -qi 'update `feature_dir` after `speckit-specify` creates it' "$rec"; then assert_pass "Test T61.B1d.2: record.md states the update rule"; else assert_fail "Test T61.B1d.2: record.md lacks the rule 'update feature_dir after speckit-specify creates it'"; fi
  if command grep -q 'Superpowers Only' "$rec" && command grep -qE 'Superpowers Only.*pending|pending.*Superpowers Only' "$rec"; then assert_pass "Test T61.B1d.3: record.md says Superpowers Only records keep pending"; else assert_fail "Test T61.B1d.3: record.md does not say Superpowers Only records keep pending"; fi
  if command grep -q 'feature_dir: pending\|`pending`' "$skill" && command grep -qi 'pass the record.s .feature_dir.' "$skill"; then assert_pass "Test T61.B1d.4: SKILL.md says to pass the record's feature_dir, pending included"; else assert_fail "Test T61.B1d.4: SKILL.md does not say what to pass before specify"; fi
}

test_t61_b1a_prespecify_without_feature_dir
echo ""
test_t61_b1b_superpowers_only_without_feature_dir
echo ""
test_t61_b1c_artifact_modes_still_require_feature_dir
echo ""
test_t61_b1d_record_defines_pending
echo ""

# t61_tick_step: the Tick-In-Task Write-Back step exactly as bridge.md ships it (the first ```bash fence after
# "the step text is exactly:"), with <feature> replaced by $1.
t61_tick_step() {
  awk '/the step text is exactly:/ { armed = 1; next } armed && /^```bash$/ { infence = 1; next } infence && /^```$/ { exit } infence { print }' \
    "$REPO_ROOT/plugins/supespec/skills/flow/bridge.md" | sed "s#<feature>#$1#g"
}

# Test T61.I3a (Tick-In-Task Write-Back, FR-027): the step as shipped must work from the repository root, where an
# SDD implementer's Bash runs, not only from inside the feature dir. Runs the shipped text verbatim under `set -e`.
test_t61_i3a_tick_step_runs_from_repo_root() {
  local tmpdir; tmpdir=$(mktemp -d); trap "rm -rf $tmpdir" RETURN
  local repo="$tmpdir/r"; t61_repo "$repo"
  mkdir -p "$repo/specs/001-demo"
  printf '# Tasks\n\n- [ ] T001 first\n- [ ] T002 second\n- [ ] T003 third\n' > "$repo/specs/001-demo/tasks.md"
  git -C "$repo" add specs/001-demo/tasks.md && git -C "$repo" commit -q -m tasks
  local step; step=$(t61_tick_step 001-demo)
  assert_stdout_exact "$(printf '%s\n' "$step" | wc -l | tr -d ' ')" "2" "Test T61.I3a.0: the shipped step is two lines (supespec-tick, git add)"
  local rc=0 out
  # Claude Code puts the plugin's bin/ on the Bash PATH.
  out=$(cd "$repo" && PATH="$REPO_ROOT/plugins/supespec/bin:$PATH" bash -e -c "$step" 2>&1) || rc=$?
  assert_exit_code "$rc" "0" "Test T61.I3a.1: the shipped step exits 0 when run from the repository root: $out"
  assert_stdout_exact "$(grep -c '^- \[X\] T00[12] ' "$repo/specs/001-demo/tasks.md")" "2" "Test T61.I3a.2: T001 and T002 are flipped"
  assert_stdout_exact "$(grep -c '^- \[ \] T003 ' "$repo/specs/001-demo/tasks.md")" "1" "Test T61.I3a.3: T003 is left open"
  assert_stdout_exact "$(git -C "$repo" status --porcelain)" "M  specs/001-demo/tasks.md" "Test T61.I3a.4: only the feature's tasks.md is staged; no stray tasks.md.tmp anywhere"
}

# Test T61.M2 (Tick step position): the step goes immediately before the task's commit step (the writing-plans
# template's last step is "Commit"), not appended after it.
test_t61_m2_tick_step_placed_before_commit() {
  local bridge="$REPO_ROOT/plugins/supespec/skills/flow/bridge.md"
  if tr '\n' ' ' < "$bridge" | grep_drain -F "immediately before the task's commit step"; then assert_pass "Test T61.M2.1: bridge.md places the tick step immediately before the task's commit step"; else assert_fail "Test T61.M2.1: bridge.md does not say the step goes immediately before the task's commit step"; fi
  if tr '\n' ' ' < "$bridge" | grep_drain -F "end EVERY plan task"; then assert_fail "Test T61.M2.2: bridge.md still says to end every plan task with the step"; else assert_pass "Test T61.M2.2: bridge.md no longer says to end every plan task with the step"; fi
  if tr '\n' ' ' < "$REPO_ROOT/specs/009-supespec-flow-plugin/spec.md" | grep_drain -F "end EVERY plan task that has T### IDs in its heading with one fixed step"; then assert_fail "Test T61.M2.3: spec FR-027 still says to end every plan task with the step"; else assert_pass "Test T61.M2.3: spec FR-027 no longer says to end every plan task with the step"; fi
}

test_t61_i3a_tick_step_runs_from_repo_root
echo ""
test_t61_m2_tick_step_placed_before_commit
echo ""

# ---- Task 61 (I2): the bridge commits the SDD plan; --reconcile-check refuses a late plan commit ----

# t61_i2_repo <dir> [plan-commit-mode]: the pinned real 009 tasks.md and plan (t39_make_repo), the plan committed in the
# bridge commit (default) or left untracked ("skip-plan-commit"). Sets T61_ALL_IDS to the 12 open plan-cited IDs.
t61_i2_tick_all_and_commit() {
  local repo="$1" id f="$1/${T39_FEATURE_REL}tasks.md"
  for id in ${T39_OPEN_SET//,/ }; do sed -i -E "s/^- \[ \] ${id}([^0-9]|\$)/- [X] ${id}\1/" "$f"; done
  git -C "$repo" add "${T39_FEATURE_REL}tasks.md" >/dev/null 2>&1
  git -C "$repo" commit -q -m "build: tick the plan tasks" >/dev/null 2>&1
}

test_t61_i2a_reconcile_refuses_late_plan_commit() {
  local tmpdir; tmpdir=$(mktemp -d); trap "rm -rf $tmpdir" RETURN
  local ok="NEXT finish | WHY every plan-cited task is checked in tasks.md"
  # On time: the plan is committed at the bridge, the ticks come after -> the check evaluates as before.
  t39_make_repo "$tmpdir/ontime" || { assert_fail "Test T61.I2a.0: fixture"; return; }
  t61_i2_tick_all_and_commit "$tmpdir/ontime"
  t39_run "$tmpdir/ontime" --reconcile-check
  assert_stdout_exact "$t39_out" "$ok" "Test T61.I2a.1: on-time path, plan committed at the bridge and ticked after, prints NEXT finish"
  # Late: the plan was never committed at the bridge; the build ticked tasks.md; the plan is committed afterwards.
  t39_make_repo "$tmpdir/late" "" skip-plan-commit || { assert_fail "Test T61.I2a.0: fixture"; return; }
  t61_i2_tick_all_and_commit "$tmpdir/late"
  local tick_sha; tick_sha=$(git -C "$tmpdir/late" rev-parse --short HEAD)
  git -C "$tmpdir/late" add "$T39_PLAN_REL" >/dev/null 2>&1; git -C "$tmpdir/late" commit -q -m "plan, committed late" >/dev/null 2>&1
  local plan_sha; plan_sha=$(git -C "$tmpdir/late" log -1 --format=%h -- "$T39_PLAN_REL")
  t39_run "$tmpdir/late" --reconcile-check
  assert_exit_code "$t39_rc" "0" "Test T61.I2a.2: a late plan commit exits 0 (an ASK, not an error)"
  assert_stdout_contains "$t39_out" "^ASK " "Test T61.I2a.3: a late plan commit prints an ASK"
  if printf '%s' "$t39_out" | grep_drain '^NEXT finish'; then assert_fail "Test T61.I2a.4: a late plan commit printed NEXT finish"; else assert_pass "Test T61.I2a.4: a late plan commit does not print NEXT finish"; fi
  assert_stdout_exact "$t39_out" "ASK the plan was first committed ($plan_sha) after a tasks.md checkbox-tick commit ($tick_sha), so there is no bridge baseline to compare against: re-bridge | proceed with reason | stop?" "Test T61.I2a.5: the ASK names the plan commit, the tick commit and the three answers"
  assert_stdout_exact "$(printf '%s\n' "$t39_out" | wc -l | tr -d ' ')" "1" "Test T61.I2a.6: exactly one stdout line"
  # The tick-commit predicate needs a real checkbox flip: a tasks.md commit that only appends a task before the late
  # plan commit is not a tick commit, so it is not refused by this rule.
  t39_make_repo "$tmpdir/append" "" skip-plan-commit || { assert_fail "Test T61.I2a.0: fixture"; return; }
  printf -- '- [ ] T999 appended before the plan commit\n' >> "$tmpdir/append/${T39_FEATURE_REL}tasks.md"
  git -C "$tmpdir/append" add "${T39_FEATURE_REL}tasks.md" >/dev/null 2>&1; git -C "$tmpdir/append" commit -q -m "tasks: append" >/dev/null 2>&1
  git -C "$tmpdir/append" add "$T39_PLAN_REL" >/dev/null 2>&1; git -C "$tmpdir/append" commit -q -m "plan" >/dev/null 2>&1
  t39_run "$tmpdir/append" --reconcile-check
  if printf '%s' "$t39_out" | grep_drain 'first committed'; then assert_fail "Test T61.I2a.7: an append-only tasks.md commit was treated as a tick commit"; else assert_pass "Test T61.I2a.7: an append-only tasks.md commit before the plan is not a tick commit"; fi
  # A plan edit committed after the ticks is fine when the plan's FIRST commit was on time.
  t39_make_repo "$tmpdir/edit" || { assert_fail "Test T61.I2a.0: fixture"; return; }
  t61_i2_tick_all_and_commit "$tmpdir/edit"
  printf '\nA note added to the plan after the build started.\n' >> "$tmpdir/edit/$T39_PLAN_REL"
  git -C "$tmpdir/edit" add "$T39_PLAN_REL" >/dev/null 2>&1; git -C "$tmpdir/edit" commit -q -m "plan edit" >/dev/null 2>&1
  t39_run "$tmpdir/edit" --reconcile-check
  assert_stdout_exact "$t39_out" "$ok" "Test T61.I2a.8: a later plan edit does not trigger the refusal when the plan's first commit was on time"
  # Mutant: the late-plan predicate never fires -> the late case prints NEXT finish (the false all clear the rule closes).
  T39_MUT="$tmpdir/flow-next-mutant"; local saved="$FLOW_NEXT"
  if t39_mutant 'if [ -n "$rc_late_tick" ]; then # RC-MUTATION-POINT: late-plan' 'if false; then # RC-MUTATION-POINT: late-plan'; then
    FLOW_NEXT="$T39_MUT"; t39_run "$tmpdir/late" --reconcile-check; local m1="$t39_out"; FLOW_NEXT="$saved"
    assert_stdout_exact "$m1" "$ok" "Test T61.I2a.9: mutant (late-plan predicate off) prints the false NEXT finish, so the predicate is what refuses the late case"
  else assert_fail "Test T61.I2a.9: the mutation did not apply"; fi
}

test_t61_i2b_bridge_commits_plan_and_record() {
  local bridge="$REPO_ROOT/plugins/supespec/skills/flow/bridge.md" skill="$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md" seams="$REPO_ROOT/plugins/supespec/skills/flow/seams.md"
  local bflat sflat zflat; bflat=$(tr '\n' ' ' < "$bridge" | tr -s ' '); sflat=$(tr '\n' ' ' < "$skill" | tr -s ' '); zflat=$(tr '\n' ' ' < "$seams" | tr -s ' ')
  case "$bflat" in *"commit the SDD plan and the flow record"*) assert_pass "Test T61.I2b.1: bridge.md commits the SDD plan and the flow record";; *) assert_fail "Test T61.I2b.1: bridge.md has no instruction to commit the SDD plan and the flow record";; esac
  case "$bflat" in *"record \`sdd_plan_path\`"*) assert_pass "Test T61.I2b.2: bridge.md records sdd_plan_path";; *) assert_fail "Test T61.I2b.2: bridge.md does not say to record sdd_plan_path";; esac
  case "$bflat" in *"after every edit to it"*) assert_pass "Test T61.I2b.3: bridge.md commits again after an edit to the plan";; *) assert_fail "Test T61.I2b.3: bridge.md does not say to commit after an edit to the plan";; esac
  case "$sflat" in *"updated at every stage boundary and committed at each checkpoint"*) assert_pass "Test T61.I2b.4: SKILL.md carries the Flow Record Created and Maintained (FR-036) directive";; *) assert_fail "Test T61.I2b.4: SKILL.md lacks the 'updated at every stage boundary and committed at each checkpoint' directive";; esac
  case "$zflat" in *"first committed after a tasks.md checkbox-tick commit"*) assert_pass "Test T61.I2b.5: seams.md Checkbox Reconcile Seam (S6) names the late-commit question";; *) assert_fail "Test T61.I2b.5: seams.md S6 does not name the late-commit question";; esac
}

test_t61_i2a_reconcile_refuses_late_plan_commit
echo ""
test_t61_i2b_bridge_commits_plan_and_record
echo ""

# Test T61.M1 (Build-Point Model Guidance On SDD Path, FR-068): the build-point line names the plan's routing preamble
# only when the bridge row is done (the bridge is what writes Tier lines and the preamble). A Superpowers Only build
# (brainstorm, writing-plans, build: no bridge) names SDD's own Model Selection. Every other fixture keeps the old text.
test_t61_m1_build_guidance_wording_follows_bridge() {
  local FLOW_NEXT="$FLOW_NEXT_REAL"  # raw script: these tests assert the guidance shapes
  local tmpdir; tmpdir=$(mktemp -d); trap "rm -rf $tmpdir" RETURN
  local repo="$tmpdir/r"; t61_repo "$repo"
  local rec="docs/supespec/flows/2026-10-21-sp.md"; mkdir -p "$repo/docs/supespec/flows"
  t61_record "$repo/$rec" "Superpowers Only" pending '| brainstorm | done | | |
| writing-plans | done | | |
| build | pending | | |'
  t61_run "$repo" pending "$rec"
  assert_stdout_exact "$(printf '%s\n' "$t61_out" | sed -n 1p)" "NEXT build | WHY this stage needs to run | SAY $MG_BUILD_LINE_SDD_NATIVE | THEN append \`model-guidance: shown\` to the build row Note" "Test T61.M1.1: Superpowers Only at build names SDD's own Model Selection"
  if printf '%s' "$t61_out" | grep_drain 'routing preamble'; then assert_fail "Test T61.M1.2: the Superpowers Only build line names a routing preamble the plan does not have"; else assert_pass "Test T61.M1.2: the Superpowers Only build line does not name a routing preamble"; fi
  if printf '%s' "$t61_out" | grep_drain 'Model Selection'; then assert_pass "Test T61.M1.3: the line names Model Selection"; else assert_fail "Test T61.M1.3: the line does not name Model Selection"; fi
  # Control: with a bridge row pending, the bridge is the next stage and no build line is printed at all.
  t61_record "$repo/$rec" "Other" pending '| writing-plans | done | | |
| bridge | pending | | |
| build | pending | | |'
  t61_run "$repo" pending "$rec"
  assert_stdout_exact "$(printf '%s\n' "$t61_out" | sed -n 1p | strip_say)" "NEXT bridge | WHY this stage needs to run" "Test T61.M1.4: control, a pending bridge row is the next stage and no build line is printed"
  assert_stdout_exact "$(printf '%s\n' "$t61_out" | wc -l | tr -d ' ')" "1" "Test T61.M1.5: control, one stdout line"
}

test_t61_m1_build_guidance_wording_follows_bridge
echo ""

# Test T61.M4 (Shared Heading Grammar, FR-064; Test T13.C7-locale): the vendor slicer is located the way Test 8.2
# locates it, ADAPTER_PLUGIN_CACHE_ROOT first (CI provisions the pinned Superpowers there, under its pin SHA, with the
# HOME plugin cache empty), highest version last. Runs the T13 locale test in a subshell with an empty HOME and a
# provisioned tree whose task-brief is a logging copy of the real one; the log proves the vendor slicer was run.
test_t61_m4_t13_locale_uses_adapter_cache_root() {
  local tmpdir; tmpdir=$(mktemp -d); trap "rm -rf $tmpdir" RETURN
  local cache_root="${ADAPTER_PLUGIN_CACHE_ROOT:-${SUITE_START_HOME}/.claude/plugins/cache}" real="" candidate
  while IFS= read -r candidate; do [ -f "$candidate" ] && real="$candidate"
  done < <(find "$cache_root" -type f -path '*/superpowers/*/skills/subagent-driven-development/scripts/task-brief' 2>/dev/null | sort -V)
  if [ ! -f "$real" ]; then assert_fail "Test T61.M4.0: no vendor task-brief found under $cache_root to copy"; return; fi
  local fake="$tmpdir/cache/claude-plugins-official/superpowers/0123456789abcdef0123456789abcdef01234567/skills/subagent-driven-development/scripts"
  mkdir -p "$fake" "$tmpdir/emptyhome"
  { printf 'echo invoked >> "%s"\n' "$tmpdir/invoked.log"; cat "$real"; } > "$fake/task-brief"
  local out
  out=$( SUITE_START_HOME="$tmpdir/emptyhome" ADAPTER_PLUGIN_CACHE_ROOT="$tmpdir/cache" test_t13_shared_grammar_utf8_blanks_match_vendor 2>&1 )
  if [ -s "$tmpdir/invoked.log" ]; then assert_pass "Test T61.M4.1: the T13 locale test ran the vendor slicer found under ADAPTER_PLUGIN_CACHE_ROOT"; else assert_fail "Test T61.M4.1: the T13 locale test never ran the vendor slicer under ADAPTER_PLUGIN_CACHE_ROOT; it used: $(printf '%s' "$out" | command grep -o '(literal[^)]*)\|(vendor[^)]*)' | head -1)"; fi
  if printf '%s' "$out" | grep_drain 'PASS: Test T13.C7-locale'; then assert_pass "Test T61.M4.2: the T13 locale test passes against that slicer"; else assert_fail "Test T61.M4.2: the T13 locale test did not pass: $out"; fi
  if printf '%s' "$out" | grep_drain 'literal; vendor slicer not installed'; then assert_fail "Test T61.M4.3: the T13 locale test fell back to the literal oracle although the slicer is provisioned"; else assert_pass "Test T61.M4.3: no literal fallback when the slicer is provisioned"; fi
}

test_t61_m4_t13_locale_uses_adapter_cache_root
echo ""

# ---------------------------------------------------------------------------
# Plan structure criteria (ported from the retired supespec-plan validator): --plan-check C4 (per task: a
# **Files:** and an **Interfaces:** line, each with content), C5 (task numbers contiguous from 1) and C6 (an
# Invented Items section with content). Evidence only, like C1 to C3: the exit code stays 0.
# Not ported, because a correct bridge-produced plan carries them: a Traceability heading (the bridge brief never
# asks for one), a heading after the last task ("## Execution Handoff" follows it, by the writing-plans
# template), content after a trailing "---". Headings BETWEEN tasks are not in this list: they are ported as
# PLAN-CHECK-C7 (1b3d167).
# Fixtures reuse t13_probe (the Task 11 gate fixture; tasks.md has T001 and T002 open).
# ---------------------------------------------------------------------------

# pcs_task <n> [files-block] [interfaces-block]: one well-formed task whose heading names T00<n>; a block
# argument replaces the default Files or Interfaces lines (pass the whole replacement text, or "-" to drop it).
pcs_task() {
  local n="$1" files="${2-}" ifc="${3-}"
  printf '### Task %s: Example (T00%s)\n\n' "$n" "$n"
  if [ "$files" != "-" ]; then printf '%s\n\n' "${files:-**Files:**
- Create: \`src/a$n.sh\`}"; fi
  if [ "$ifc" != "-" ]; then printf '%s\n\n' "${ifc:-**Interfaces:**
- Produces: \`a$n\`}"; fi
  printf 'No failing test: administrative task.\n\n'
}

PCS_INVENTED=$'## Invented Items Requiring Review\n\n- **Invented Item 1.** A decision no input names.\n'

# pcs_plan <invented-section> <task-text>...: header, optional Invented Items section, then the tasks.
pcs_plan() {
  local inv="$1"; shift
  printf '# Plan\n\n## Global Constraints\n\n- none\n\n%s\n' "$inv"
  printf '%s\n\n' "$@"
}

# pcs_line <regex>: the first line of $t13_pc_out matching <regex> (empty when none).
pcs_line() { printf '%s\n' "$t13_pc_out" | /usr/bin/grep -E -m1 -- "$1" || true; }

# pcs_expect <name> <regex> <want-substring>: pass when the first line matching <regex> contains <want-substring>.
pcs_expect() {
  local name="$1" re="$2" want="$3" got
  got=$(pcs_line "$re")
  if [ -n "$got" ] && [[ "$got" == *"$want"* ]]; then
    assert_pass "$name"
  else
    assert_fail "$name"
    echo "    wanted a line matching /$re/ containing: $want"
    echo "    got: ${got:-<no matching line>}"
  fi
}

test_pcs_wellformed_plan_passes_all_three() {
  t13_probe "$FLOW_NEXT" "$(pcs_plan "$PCS_INVENTED" "$(pcs_task 1)" "$(pcs_task 2)")"
  pcs_expect "Test PCS.1.1: C4 Task 1 PASS on a task with Files and Interfaces" '^PLAN-CHECK-C4 Task 1 ' 'PLAN-CHECK-C4 Task 1 PASS | WHY '
  pcs_expect "Test PCS.1.2: C4 Task 2 PASS" '^PLAN-CHECK-C4 Task 2 ' 'PLAN-CHECK-C4 Task 2 PASS | WHY '
  pcs_expect "Test PCS.1.3: C4 SUMMARY counts both tasks" '^PLAN-CHECK-C4 SUMMARY' 'PLAN-CHECK-C4 SUMMARY 2 pass, 0 fail'
  pcs_expect "Test PCS.1.4: C5 PASS on tasks 1 and 2" '^PLAN-CHECK-C5 ' 'PLAN-CHECK-C5 PASS | WHY '
}

test_pcs_c4_missing_files_or_interfaces() {
  t13_probe "$FLOW_NEXT" "$(pcs_plan "$PCS_INVENTED" "$(pcs_task 1)" "$(pcs_task 2 -)")"
  pcs_expect "Test PCS.2.1: C4 Task 2 FAIL names the missing Files line" '^PLAN-CHECK-C4 Task 2 ' 'PLAN-CHECK-C4 Task 2 FAIL | WHY missing **Files:**'
  pcs_expect "Test PCS.2.2: C4 Task 1 stays PASS beside a failing task" '^PLAN-CHECK-C4 Task 1 ' 'PASS'
  pcs_expect "Test PCS.2.3: C4 SUMMARY 1 pass, 1 fail" '^PLAN-CHECK-C4 SUMMARY' 'PLAN-CHECK-C4 SUMMARY 1 pass, 1 fail'
  t13_probe "$FLOW_NEXT" "$(pcs_plan "$PCS_INVENTED" "$(pcs_task 1 '' -)" "$(pcs_task 2)")"
  pcs_expect "Test PCS.2.4: C4 Task 1 FAIL names the missing Interfaces line" '^PLAN-CHECK-C4 Task 1 ' 'PLAN-CHECK-C4 Task 1 FAIL | WHY missing **Interfaces:**'
  t13_probe "$FLOW_NEXT" "$(pcs_plan "$PCS_INVENTED" "$(pcs_task 1 - -)" "$(pcs_task 2)")"
  pcs_expect "Test PCS.2.5: C4 names both when both are missing" '^PLAN-CHECK-C4 Task 1 ' 'missing **Files:** and **Interfaces:**'
}

test_pcs_c4_empty_markers_and_fences() {
  # A bare marker with nothing under it discloses nothing.
  t13_probe "$FLOW_NEXT" "$(pcs_plan "$PCS_INVENTED" "$(pcs_task 1 '**Files:**' '**Interfaces:**
- Produces: x')" "$(pcs_task 2)")"
  pcs_expect "Test PCS.3.1: a bare **Files:** marker with no content is C4 FAIL" '^PLAN-CHECK-C4 Task 1 ' 'PLAN-CHECK-C4 Task 1 FAIL | WHY missing **Files:**'
  # Inline content after the marker counts (the real 009 plan writes "**Interfaces:** (Invented Item 2 ...)").
  t13_probe "$FLOW_NEXT" "$(pcs_plan "$PCS_INVENTED" "$(pcs_task 1 '**Files:** `src/a.sh`' '**Interfaces:** (file-level, prose deliverable)')" "$(pcs_task 2)")"
  pcs_expect "Test PCS.3.2: inline content after the marker is C4 PASS" '^PLAN-CHECK-C4 Task 1 ' 'PLAN-CHECK-C4 Task 1 PASS'
  # A marker that exists only inside a code fence is not a marker.
  t13_probe "$FLOW_NEXT" "$(pcs_plan "$PCS_INVENTED" "$(pcs_task 1 '```
**Files:**
- Create: `x`
```' '**Interfaces:**
- Produces: x')" "$(pcs_task 2)")"
  pcs_expect "Test PCS.3.3: a **Files:** marker only inside a code fence is C4 FAIL" '^PLAN-CHECK-C4 Task 1 ' 'PLAN-CHECK-C4 Task 1 FAIL | WHY missing **Files:**'
  # Interfaces' own content must not satisfy an empty Files block directly above it.
  t13_probe "$FLOW_NEXT" "$(pcs_plan "$PCS_INVENTED" "$(printf '### Task 1: X (T001)\n\n**Files:**\n**Interfaces:**\n- Produces: x\n\nNo failing test: a.\n\n')" "$(pcs_task 2)")"
  pcs_expect "Test PCS.3.4: the Interfaces line is not Files content" '^PLAN-CHECK-C4 Task 1 ' 'PLAN-CHECK-C4 Task 1 FAIL | WHY missing **Files:**'
}

test_pcs_c4_blank_line_ends_files_block() {
  # C4 stops at a blank line: content after a blank is not Files content (the awk "exit" on a blank line).
  t13_probe "$FLOW_NEXT" "$(pcs_plan "$PCS_INVENTED" "$(printf '### Task 1: X (T001)\n\n**Files:**\n\nImplements FR-001.\n\n**Interfaces:**\n- Produces: x\n\nNo failing test: a.\n\n')" "$(pcs_task 2)")"
  pcs_expect "Test PCS.3.5: a blank line ends the Files block, so later prose is not Files content (C4 FAIL)" '^PLAN-CHECK-C4 Task 1 ' 'PLAN-CHECK-C4 Task 1 FAIL | WHY missing **Files:**'
}

test_pcs_c5_numbering() {
  t13_probe "$FLOW_NEXT" "$(pcs_plan "$PCS_INVENTED" "$(pcs_task 1)" "$(pcs_task 3)")"
  pcs_expect "Test PCS.4.1: a gap (Task 1 then Task 3) is C5 FAIL naming the numbers" '^PLAN-CHECK-C5 ' 'PLAN-CHECK-C5 FAIL | WHY task numbers 1 3 are not contiguous from 1'
  t13_probe "$FLOW_NEXT" "$(pcs_plan "$PCS_INVENTED" "$(pcs_task 2)" "$(pcs_task 3)")"
  pcs_expect "Test PCS.4.2: numbering that starts at 2 is C5 FAIL" '^PLAN-CHECK-C5 ' 'PLAN-CHECK-C5 FAIL | WHY task numbers 2 3 are not contiguous from 1'
  t13_probe "$FLOW_NEXT" "$(pcs_plan "$PCS_INVENTED" "$(pcs_task 1)" "$(pcs_task 1)")"
  pcs_expect "Test PCS.4.3: a duplicate number is C5 FAIL" '^PLAN-CHECK-C5 ' 'PLAN-CHECK-C5 FAIL | WHY task numbers 1 1 are not contiguous from 1'
  t13_probe "$FLOW_NEXT" "$(pcs_plan "$PCS_INVENTED" "$(pcs_task 2)" "$(pcs_task 1)")"
  pcs_expect "Test PCS.4.4: out-of-order numbers are C5 FAIL" '^PLAN-CHECK-C5 ' 'PLAN-CHECK-C5 FAIL | WHY task numbers 2 1 are not contiguous from 1'
  # A task heading quoted inside a code fence is not a task.
  t13_probe "$FLOW_NEXT" "$(pcs_plan "$PCS_INVENTED" "$(pcs_task 1)" "$(printf '```\n### Task 9: quoted\n```\n')" "$(pcs_task 2)")"
  pcs_expect "Test PCS.4.5: a fenced '### Task 9' heading does not break C5" '^PLAN-CHECK-C5 ' 'PLAN-CHECK-C5 PASS'
}

# The shape an older bridge run produced (research/round27-009-build/scratch-bridge/t050): "## Invented
# Items", "## Already complete", no Traceability heading, and an "## Execution Handoff" after a "---" below the last
# task. C4 to C7 pass on it; C8 to C10 flag its missing table and its trailing Handoff.
test_pcs_bridge_shaped_plan_adds_no_noise() {
  local plan
  plan=$(printf '# Plan\n\n## Global Constraints\n\n- none\n\n## Already complete\n\nNone.\n\n## Invented Items\n\n1. **Grouping.** A choice.\n\n---\n\n%s\n%s\n---\n\n## Execution Handoff\n\nExecution method is pre-supplied.\n\n**REQUIRED SUB-SKILL:** Use superpowers:subagent-driven-development\n' "$(pcs_task 1)" "$(pcs_task 2)")
  t13_probe "$FLOW_NEXT" "$plan"
  pcs_expect "Test PCS.6.1: bridge-shaped plan: C4 SUMMARY all pass" '^PLAN-CHECK-C4 SUMMARY' 'PLAN-CHECK-C4 SUMMARY 2 pass, 0 fail'
  pcs_expect "Test PCS.6.2: bridge-shaped plan: C5 PASS" '^PLAN-CHECK-C5 ' 'PLAN-CHECK-C5 PASS'
  pcs_expect "Test PCS.6.5: bridge-shaped plan: C7 PASS (the heading after the last task is not between tasks)" '^PLAN-CHECK-C7 ' 'PLAN-CHECK-C7 PASS'
  pcs_expect "Test PCS.6.4a: bridge-shaped plan with no Traceability table: C8 FAIL" '^PLAN-CHECK-C8 ' 'PLAN-CHECK-C8 FAIL'
  pcs_expect "Test PCS.6.4b: its Execution Handoff heading is C9 FAIL" '^PLAN-CHECK-C9 ' 'PLAN-CHECK-C9 FAIL'
  pcs_expect "Test PCS.6.4c: its content after the closing rule is C10 FAIL" '^PLAN-CHECK-C10 ' 'PLAN-CHECK-C10 FAIL'
}

test_pcs_exit_code_stays_zero_on_failure() {
  local tmpdir rc=0
  tmpdir=$(mktemp -d)
  t11_make_fixture "$tmpdir" "$(pcs_plan '' "$(pcs_task 1 -)" "$(pcs_task 3)")" "$T11_ROWS_PLAIN"
  printf '# Tasks\n- [ ] T001 a\n- [ ] T003 b\n' > "$T11_FEATURE_DIR/tasks.md"
  "$FLOW_NEXT" "$T11_FEATURE_DIR" "$T11_RECORD" --plan-check >/dev/null 2>&1 || rc=$?
  rm -rf "$tmpdir"
  if [ "$rc" -eq 0 ]; then
    assert_pass "Test PCS.7.1: --plan-check exits 0 although C4, C5 and C6 all fail (evidence only)"
  else
    assert_fail "Test PCS.7.1: --plan-check exited $rc; the new criteria must stay evidence-only"
  fi
}


test_pcs_false_pass_edges() {
  # A bare horizontal rule is not disclosure content.
  # A tilde fence is a fence: a **Files:** marker inside it does not count.
  t13_probe "$FLOW_NEXT" "$(pcs_plan "$PCS_INVENTED" "$(pcs_task 1 '~~~
**Files:**
- Create: `x`
~~~' '**Interfaces:**
- Produces: x')" "$(pcs_task 2)")"
  pcs_expect "Test PCS.9.3: a **Files:** marker only inside a ~~~ fence is C4 FAIL" '^PLAN-CHECK-C4 Task 1 ' 'PLAN-CHECK-C4 Task 1 FAIL | WHY missing **Files:**'
  # A tilde fence must not swallow the rest of the plan: Task 2 after it is still seen.
  pcs_expect "Test PCS.9.4: a closed ~~~ fence leaves the next task visible (C5 PASS, 2 tasks)" '^PLAN-CHECK-C5 ' 'PLAN-CHECK-C5 PASS | WHY 2 task numbers'
}

# C7: a non-Task heading between two Task headings is folded into the preceding task's brief by the vendor
# task-brief awk. One plan-level line; headings before Task 1, after the last task or inside a code fence do not count.
test_pcs_c7_interstitial_headings() {
  local plan n1 n2
  t13_probe "$FLOW_NEXT" "$(pcs_plan "$PCS_INVENTED" "$(pcs_task 1)" "$(pcs_task 2)")"
  pcs_expect "Test PCS.10.1: C7 PASS on a plan with no heading between tasks" '^PLAN-CHECK-C7 ' 'PLAN-CHECK-C7 PASS | WHY '
  plan=$(pcs_plan "$PCS_INVENTED" "$(pcs_task 1)" "## Phase 2: Next" "$(pcs_task 2)")
  n1=$(printf '%s\n' "$plan" | /usr/bin/grep -n '^## Phase 2' | cut -d: -f1)
  t13_probe "$FLOW_NEXT" "$plan"
  pcs_expect "Test PCS.10.2: C7 FAIL names a heading between two tasks and its plan line" '^PLAN-CHECK-C7 ' "PLAN-CHECK-C7 FAIL | WHY "
  pcs_expect "Test PCS.10.3: the C7 FAIL line quotes the heading and its line number" '^PLAN-CHECK-C7 ' "line ${n1}: ## Phase 2: Next"
  plan=$(pcs_plan "$PCS_INVENTED" "$(pcs_task 1)" "## Phase 2: Next" "$(pcs_task 2)" "### Notes" "$(pcs_task 3)")
  n1=$(printf '%s\n' "$plan" | /usr/bin/grep -n '^## Phase 2' | cut -d: -f1)
  n2=$(printf '%s\n' "$plan" | /usr/bin/grep -n '^### Notes' | cut -d: -f1)
  t13_probe "$FLOW_NEXT" "$plan"
  pcs_expect "Test PCS.10.4: C7 lists every heading between tasks" '^PLAN-CHECK-C7 ' "line ${n1}: ## Phase 2: Next; line ${n2}: ### Notes"
  # Not counted: before Task 1 (PCS_INVENTED itself is a heading there), after the last task, inside fences.
  plan=$(pcs_plan "$PCS_INVENTED" "$(pcs_task 1)" "$(printf '```\n## Fenced backtick heading\n```\n~~~\n## Fenced tilde heading\n~~~')" "$(pcs_task 2)" "## Execution Handoff")
  t13_probe "$FLOW_NEXT" "$plan"
  pcs_expect "Test PCS.10.5: headings in fences, before Task 1 and after the last task do not trip C7" '^PLAN-CHECK-C7 ' 'PLAN-CHECK-C7 PASS'
  # A deeper-level Task heading between tasks is a task, not an interstitial heading.
  t13_probe "$FLOW_NEXT" "$(pcs_plan "$PCS_INVENTED" "$(pcs_task 1)" "$(pcs_task 2 | sed 's/^### /## /')")"
  pcs_expect "Test PCS.10.6: a Task heading at another level is not an interstitial heading" '^PLAN-CHECK-C7 ' 'PLAN-CHECK-C7 PASS'
  t13_probe "$FLOW_NEXT" "$(printf '# Plan\n\n## Invented Items\n\nNone.\n')"
  pcs_expect "Test PCS.10.7: C7 NOT-EVALUATED when the plan has no task headings" '^PLAN-CHECK-C7 ' 'PLAN-CHECK-C7 NOT-EVALUATED | WHY plan has no task headings'
}


test_pcs_wellformed_plan_passes_all_three
test_pcs_c4_missing_files_or_interfaces
test_pcs_c4_empty_markers_and_fences
test_pcs_c4_blank_line_ends_files_block
test_pcs_c5_numbering
test_pcs_bridge_shaped_plan_adds_no_noise
test_pcs_exit_code_stays_zero_on_failure
test_pcs_false_pass_edges
test_pcs_c7_interstitial_headings

test_pcs_c7_fixture_bridge_plan_passes() {
  local tmpdir name=supespec/flow-next/tests/fixtures/999-smoke-slugify/999-smoke-slugify-sdd-plan.md
  local f="$REPO_ROOT/$name"
  tmpdir=$(mktemp -d)
  t11_make_fixture "$tmpdir" "# placeholder" "$T11_ROWS_PLAIN"
  t13_pc_out=$("$FLOW_NEXT" "$T11_FEATURE_DIR" "$T11_RECORD" --plan-check "$f" 2>/dev/null)
  rm -rf "$tmpdir"
  pcs_expect "Test PCS.11.1: bridge plan $name passes C7" '^PLAN-CHECK-C7 ' 'PLAN-CHECK-C7 PASS'
}
test_pcs_c7_fixture_bridge_plan_passes
echo ""

# ---- 0.4.0 Task 4: the tick line (C3) and the Invented Items section (C6) are no longer required ----
test_t4_plan_check_drops_c3_and_c6() {
  t38_run "$FLOW_NEXT" "$(t38_plan 'T001' '')"
  if echo "$t38_out" | grep_drain -E '^PLAN-CHECK-C(3|6)'; then
    assert_fail "Test T4.1: a plan with no tick line and no Invented Items section printed a C3 or C6 line: $t38_out"
  else
    assert_pass "Test T4.1: no C3 or C6 line for a plan with neither a tick line nor an Invented Items section"
  fi
}

# Review Focus 2: a plan from before 0.4.0 (tick line plus Invented Items) still gets C1, C2, C4, C5 and C7 and exit 0.
test_t4_old_style_plan_still_checked() {
  local old_plan c
  old_plan="$(printf '## Invented Items\n\nNone.\n\n'; t38_plan 'T001' 'T001')"
  t38_run "$FLOW_NEXT" "$old_plan"
  assert_exit_code "$t38_rc" "0" "Test T4.2: an old-style plan exits 0"
  for c in C1 C2 C4 C5 C7; do
    if echo "$t38_out" | grep_drain -E "^PLAN-CHECK-$c "; then
      assert_pass "Test T4.3: an old-style plan still prints $c evidence"
    else
      assert_fail "Test T4.3: an old-style plan printed no $c line: $t38_out"
    fi
  done
}

# The bridge S3b names the planning rule and no longer resolves a plan writer.
test_t4_bridge_s3b_reads_planning_rule() {
  local bridge s3b
  bridge="$REPO_ROOT/plugins/supespec/skills/flow/bridge.md"
  s3b=$(awk '/^## Bridge Seam \(S3b\)/{f=1;next} /^## /{f=0} f' "$bridge")
  case "$s3b" in
    *reference/planning-rules.md*) assert_pass "Test T4.4: bridge S3b names reference/planning-rules.md" ;;
    *) assert_fail "Test T4.4: bridge S3b does not name reference/planning-rules.md" ;;
  esac
  case "$s3b" in
    *"flow plan-writer"*) assert_fail "Test T4.5: bridge S3b still resolves flow plan-writer" ;;
    *) assert_pass "Test T4.5: bridge S3b has no flow plan-writer" ;;
  esac
}

test_t4_plan_check_drops_c3_and_c6
test_t4_old_style_plan_still_checked
test_t4_bridge_s3b_reads_planning_rule

# ============================================================
# 0.7.0 Task 2: `auto-decision:` Note token, once-only guard, stop registry and its lint.
# The registry is the table under "## Stop registry" in plugins/supespec/reference/autonomy.md. Each row is
# `| stop id | class | `ASK prefix` | sites | replacement |`; the lint ties it to the ASK sites in flow-next.
# ============================================================
AD_AUTONOMY_MD="$REPO_ROOT/plugins/supespec/reference/autonomy.md"
AD_SKILL_MD="$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md"
AD_RECORD_MD="$REPO_ROOT/plugins/supespec/skills/flow/record.md"
AD_SKILL_BYTES_BEFORE=19607

# Registry rows as id@class@prefix@sites lines ('@' so an empty class survives `read`).
ad_registry_rows() {
  awk -F'|' -v OFS='@' '
    /^## Stop registry/ { f = 1; next }
    /^## / { f = 0 }
    f && /^\|/ {
      id = $2; gsub(/^[ \t]+|[ \t]+$/, "", id)
      if (id !~ /^[a-z][a-z0-9-]*$/) next
      cls = $3; gsub(/^[ \t]+|[ \t]+$/, "", cls)
      pre = ""
      if ($4 ~ /`.*`/) { pre = $4; sub(/^[^`]*`/, "", pre); sub(/`[^`]*$/, "", pre) }
      sites = $5; gsub(/^[ \t]+|[ \t]+$/, "", sites)
      raw = $4; gsub(/^[ \t]+|[ \t]+$/, "", raw); sub(/ .*$/, "", raw)
      print id, cls, pre, sites, raw
    }' "$1"
}

# The lint: prints problem tokens (empty output = clean). Every ASK site in <flow-next> must start with a registered
# prefix, every row needs a class from the four, an id once and a prefix, and every prefix must own at least one site.
ad_lint() {
  local table="$1" fnext="$2" problems="" id cls pre seen=" " site best bl i p
  local -a ids=() pres=()
  local -A owned=()
  local -A declared=()
  local sites
  while IFS='@' read -r id cls pre sites raw; do
    declared[$id]="$sites"
    case "$cls" in context|decision|approval|halt) : ;; *) problems+="class:$id " ;; esac
    [ -z "$pre" ] && { [ "$sites" != 0 ] || [ "$raw" != none ]; } && problems+="prefix:$id "
    case "$seen" in *" $id "*) problems+="dup:$id " ;; esac
    seen+="$id "
    ids+=("$id"); pres+=("$pre"); owned[$id]=0
  done < <(ad_registry_rows "$table")
  [ "${#ids[@]}" -eq 0 ] && problems+="empty-registry "
  while IFS= read -r site; do
    best=""; bl=-1
    for i in "${!ids[@]}"; do
      p="${pres[$i]}"
      [ -z "$p" ] && continue
      case "$site" in
        "$p"*) if [ "${#p}" -gt "$bl" ]; then best="$i"; bl="${#p}"; fi ;;
      esac
    done
    if [ -z "$best" ]; then
      problems+="unregistered:${site:0:40} "
    else
      owned[${ids[$best]}]=$((owned[${ids[$best]}] + 1))
    fi
  done < <(grep -vE '^[[:space:]]*#' "$fnext" | grep -oE '"ASK [^"]*' | sed 's/^"ASK //')
  for id in "${ids[@]}"; do
    [ "${owned[$id]}" -eq 0 ] && [ "${declared[$id]}" != 0 ] && problems+="stale:$id "
    [ "${owned[$id]}" != "${declared[$id]}" ] && problems+="sites:$id "
  done
  printf '%s' "$problems"
}

test_ad_registry_covers_every_ask_site() {
  local problems rows
  [ -f "$AD_AUTONOMY_MD" ] || { assert_fail "Test AD.1: plugins/supespec/reference/autonomy.md does not exist"; return; }
  problems=$(ad_lint "$AD_AUTONOMY_MD" "$FLOW_NEXT_REAL")
  if [ -z "$problems" ]; then assert_pass "Test AD.1: every ASK prefix flow-next emits is registered with a class, and no row is stale"
  else assert_fail "Test AD.1: registry lint problems: $problems"; fi
  rows=$(ad_registry_rows "$AD_AUTONOMY_MD" | wc -l | tr -d ' ')
  if [ "$rows" -ge 12 ]; then assert_pass "Test AD.1b: the registry lists $rows stops"
  else assert_fail "Test AD.1b: the registry lists only $rows stops"; fi
}

test_ad_lint_catches_classless_and_unregistered() {
  local d problems
  d=$(mktemp -d)
  [ -f "$AD_AUTONOMY_MD" ] || { assert_fail "Test AD.2: autonomy.md missing"; rm -rf "$d"; return; }
  # A registered stop with no class fails.
  awk -F'|' -v OFS='|' '/^## Stop registry/{f=1} f && $2 ~ /open-tasks/ && !done { $3 = "  "; done = 1 } {print}' "$AD_AUTONOMY_MD" > "$d/no-class.md"
  problems=$(ad_lint "$d/no-class.md" "$FLOW_NEXT_REAL")
  case "$problems" in *class:open-tasks*) assert_pass "Test AD.2: a registered stop with no class fails the lint" ;; *) assert_fail "Test AD.2: classless row not caught: '$problems'" ;; esac
  # A class outside the four fails.
  sed -E 's/^\| open-tasks \| decision \|/| open-tasks | maybe |/' "$AD_AUTONOMY_MD" > "$d/bad-class.md"
  problems=$(ad_lint "$d/bad-class.md" "$FLOW_NEXT_REAL")
  case "$problems" in *class:open-tasks*) assert_pass "Test AD.2b: a class outside context/decision/approval/halt fails the lint" ;; *) assert_fail "Test AD.2b: bad class not caught: '$problems'" ;; esac
  # A new ASK prefix that is not in the table fails.
  { cat "$FLOW_NEXT_REAL"; printf '%s\n' 'flow_next_line "ASK brand new unreviewed stop? | WHY test"'; } > "$d/flow-next-extra"
  problems=$(ad_lint "$AD_AUTONOMY_MD" "$d/flow-next-extra")
  case "$problems" in *"unregistered:brand new unreviewed stop?"*) assert_pass "Test AD.2c: an ASK prefix missing from the registry fails the lint" ;; *) assert_fail "Test AD.2c: unregistered ASK not caught: '$problems'" ;; esac
  # A row whose prefix no ASK site emits (a removed or renamed stop) fails.
  sed -E 's/^\| no-pending-stage \|(.*)`what is the next step\?`/| no-pending-stage |\1`what was the next step?`/' "$AD_AUTONOMY_MD" > "$d/stale.md"
  problems=$(ad_lint "$d/stale.md" "$FLOW_NEXT_REAL")
  case "$problems" in *stale:no-pending-stage*) assert_pass "Test AD.2d: a registry row no ASK site emits fails the lint" ;; *) assert_fail "Test AD.2d: stale row not caught: '$problems'" ;; esac
  # A duplicate id and a row with no ASK prefix fail.
  awk '/^\| open-tasks \|/ { print; print; next } { print }' "$AD_AUTONOMY_MD" > "$d/dup.md"
  problems=$(ad_lint "$d/dup.md" "$FLOW_NEXT_REAL")
  case "$problems" in *dup:open-tasks*) assert_pass "Test AD.2f: a duplicate stop id fails the lint" ;; *) assert_fail "Test AD.2f: duplicate id not caught: '$problems'" ;; esac
  sed -E 's/^(\| open-tasks \| decision \| )`[^`]*`/\1none/' "$AD_AUTONOMY_MD" > "$d/no-prefix.md"
  problems=$(ad_lint "$d/no-prefix.md" "$FLOW_NEXT_REAL")
  case "$problems" in *prefix:open-tasks*) assert_pass "Test AD.2g: a row with no ASK prefix fails the lint" ;; *) assert_fail "Test AD.2g: empty prefix not caught: '$problems'" ;; esac
  problems=$(ad_lint "$d/missing-table.md" "$FLOW_NEXT_REAL" 2>/dev/null)
  case "$problems" in *empty-registry*) assert_pass "Test AD.2h: an empty registry fails the lint" ;; *) assert_fail "Test AD.2h: empty registry not caught: '$problems'" ;; esac
  # A Sites count that is not what flow-next emits fails (a site added or removed under an existing prefix).
  sed -E 's/^(\| gate-failed \|.*\| )1( \|)/\12\2/' "$AD_AUTONOMY_MD" > "$d/sites.md"
  problems=$(ad_lint "$d/sites.md" "$FLOW_NEXT_REAL")
  case "$problems" in *sites:gate-failed*) assert_pass "Test AD.2e: a Sites count that differs from the emitted ASK sites fails the lint" ;; *) assert_fail "Test AD.2e: wrong Sites count not caught: '$problems'" ;; esac
  rm -rf "$d"
}

# Run the auto-decision probe on the current T11 fixture: sets ad_out and ad_rc.
ad_run() {
  ad_rc=0
  ad_out=$("$FLOW_NEXT_REAL" "$T11_FEATURE_DIR" "$T11_RECORD" --auto-decision "$@" 2>"$T11_FEATURE_DIR/ad-stderr") || ad_rc=$?
  ad_err=$(cat "$T11_FEATURE_DIR/ad-stderr")
}

# t8_row_of <stop id>: the row a stop is decided on (0.8.0 Task 5: the {row: ...} pin of its registry row); build for a stop with no pin.
t8_row_of() {
  case "$1" in critical-analyze) echo analyze ;; gate-failed) echo bridge ;; open-tasks|late-plan-baseline) echo reconcile ;; *) echo build ;; esac
}

AD_ROWS_TAKEN='| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| bridge | done | plan-accepted | |
| build | done | model-guidance: shown; auto-decision: go-back-unmeasured = re-run target stage (x) | |
| reconcile | pending | model-guidance: shown; auto-decision: open-tasks = re-run the open tasks once (plan-cited tasks still open) | |'
AD_ROWS_FIRST='| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| bridge | done | plan-accepted | |
| build | done | model-guidance: shown | |
| reconcile | pending | | |'

test_ad_first_occurrence_prints_next_with_token() {
  local d token
  d=$(mktemp -d)
  t11_make_fixture "$d" "# placeholder" "$AD_ROWS_FIRST"
  ad_run open-tasks reconcile "re-run the open tasks once" "plan-cited tasks still open"
  if [ "$ad_rc" = 0 ] && [ "$(printf '%s\n' "$ad_out" | wc -l | tr -d ' ')" = 1 ]; then assert_pass "Test AD.3: first occurrence exits 0 with one line"
  else assert_fail "Test AD.3: rc=$ad_rc out=$ad_out err=$ad_err"; fi
  case "$ad_out" in "NEXT reconcile | "*) assert_pass "Test AD.3b: first occurrence prints NEXT" ;; *) assert_fail "Test AD.3b: not a NEXT line: $ad_out" ;; esac
  token='auto-decision: open-tasks = re-run the open tasks once (plan-cited tasks still open)'
  case "$ad_out" in *" | SAY $token | THEN append \`$token\` to the reconcile row Note") assert_pass "Test AD.3c: NEXT carries the inline line (SAY) and the token to record (THEN append)" ;; *) assert_fail "Test AD.3c: token shape wrong: $ad_out" ;; esac
  # The token body has no '; ' (record.md joins Note tokens with '; ').
  case "$token" in *"; "*) assert_fail "Test AD.3d: token body contains '; '" ;; *) assert_pass "Test AD.3d: token body contains no '; '" ;; esac
  rm -rf "$d"
}

test_ad_second_occurrence_prints_ask() {
  local d first second
  d=$(mktemp -d)
  t11_make_fixture "$d" "# placeholder" "$AD_ROWS_TAKEN"
  ad_run open-tasks reconcile "re-run the open tasks once" "plan-cited tasks still open"
  first="$ad_out"
  if [ "$ad_rc" = 0 ]; then assert_pass "Test AD.4: second occurrence exits 0"; else assert_fail "Test AD.4: rc=$ad_rc err=$ad_err"; fi
  case "$first" in ASK\ *) assert_pass "Test AD.4b: second occurrence prints an ASK" ;; *) assert_fail "Test AD.4b: not an ASK: $first" ;; esac
  case "$first" in *"NEXT "*|*"THEN append"*) assert_fail "Test AD.4c: the ASK also carries a NEXT or a token: $first" ;; *) assert_pass "Test AD.4c: the ASK carries no NEXT and no new token" ;; esac
  # Two invocations read the same record on disk and agree.
  ad_run open-tasks reconcile "re-run the open tasks once" "plan-cited tasks still open"
  second="$ad_out"
  if [ "$first" = "$second" ]; then assert_pass "Test AD.4d: two invocations on the same record print the same ASK"; else assert_fail "Test AD.4d: '$first' vs '$second'"; fi
  t11_make_fixture "$d" "# placeholder" "$AD_ROWS_FIRST"
  ad_run open-tasks reconcile "re-run the open tasks once" "plan-cited tasks still open"; first="$ad_out"
  ad_run open-tasks reconcile "re-run the open tasks once" "plan-cited tasks still open"; second="$ad_out"
  if [ "$first" = "$second" ] && [ "${first%% *}" = NEXT ]; then assert_pass "Test AD.4e: two invocations before the token is written print the same NEXT"; else assert_fail "Test AD.4e: '$first' vs '$second'"; fi
  rm -rf "$d"
}

test_ad_guard_is_keyed_on_stop_and_row() {
  local d
  d=$(mktemp -d)
  t11_make_fixture "$d" "# placeholder" "$AD_ROWS_TAKEN"
  ad_run go-back-unmeasured reconcile "re-run target stage" "x"
  case "$ad_out" in "NEXT reconcile | "*) assert_pass "Test AD.5: the same stop on another row is a first occurrence" ;; *) assert_fail "Test AD.5: $ad_out" ;; esac
  ad_run late-plan-baseline reconcile "skip the beyond-checkbox comparison" "x"
  case "$ad_out" in "NEXT reconcile | "*) assert_pass "Test AD.5b: another stop on the same row is a first occurrence" ;; *) assert_fail "Test AD.5b: $ad_out" ;; esac
  ad_run open-tasks reconcile "re-run the open tasks once" "plan-cited tasks still open"
  case "$ad_out" in ASK\ *) assert_pass "Test AD.5c: the recorded pair is an ASK among other Note tokens" ;; *) assert_fail "Test AD.5c: $ad_out" ;; esac
  rm -rf "$d"
}

test_ad_guard_matches_only_its_own_token() {
  local d rows
  d=$(mktemp -d)
  # Another stop's token whose choice or reason merely mentions the id is not this stop's token.
  rows='| brainstorm | done | | |
| bridge | done | auto-decision: open-tasks = rerun (gate-failed again); model-guidance: shown | |
| build | done | model-guidance: shown | |
| reconcile | pending | | |'
  t11_make_fixture "$d" "# placeholder" "$rows"
  ad_run gate-failed bridge "re-run the bridge once" "gate failed"
  case "$ad_out" in "NEXT bridge | "*) assert_pass "Test AD.5d: another stop's token that mentions the id is a first occurrence" ;; *) assert_fail "Test AD.5d: $ad_out" ;; esac
  rows='| brainstorm | done | | |
| bridge | done | plan-accepted | |
| build | done | | |
| reconcile | pending | auto-decision: open-tasks-2 = x (y); note: auto-decision: open-tasks = x (y) | |'
  t11_make_fixture "$d" "# placeholder" "$rows"
  ad_run open-tasks reconcile "re-run the open tasks once" "still open"
  case "$ad_out" in "NEXT reconcile | "*) assert_pass "Test AD.5e: a longer id or a token not at the start of a Note part is not a match" ;; *) assert_fail "Test AD.5e: $ad_out" ;; esac
  rm -rf "$d"
}

test_ad_token_validation() {
  local d
  d=$(mktemp -d)
  t11_make_fixture "$d" "# placeholder" "$AD_ROWS_FIRST"
  ad_run open-tasks reconcile "rerun; once" "reason"
  if [ "$ad_rc" = 2 ] && [ -z "$ad_out" ] && [ -n "$ad_err" ]; then assert_pass "Test AD.6: a choice with '; ' is rejected (exit 2, stderr, no stdout)"; else assert_fail "Test AD.6: rc=$ad_rc out=$ad_out"; fi
  ad_run open-tasks reconcile "re-run the open tasks once" "still open; again"
  if [ "$ad_rc" = 2 ] && [ -z "$ad_out" ]; then assert_pass "Test AD.6b: a reason with '; ' is rejected"; else assert_fail "Test AD.6b: rc=$ad_rc out=$ad_out"; fi
  ad_run open-tasks reconcile "re-run the open tasks once" "a | b"
  if [ "$ad_rc" = 2 ] && [ -z "$ad_out" ]; then assert_pass "Test AD.6c: a reason with '|' is rejected (the record is a table, the line has segments)"; else assert_fail "Test AD.6c: rc=$ad_rc out=$ad_out"; fi
  ad_run open-tasks reconcile "" "reason"
  if [ "$ad_rc" = 2 ]; then assert_pass "Test AD.6d: an empty choice is rejected"; else assert_fail "Test AD.6d: rc=$ad_rc out=$ad_out"; fi
  ad_run not-a-registered-stop build proceed "reason"
  if [ "$ad_rc" = 2 ] && [ -z "$ad_out" ]; then assert_pass "Test AD.6e: an unregistered stop id is rejected"; else assert_fail "Test AD.6e: rc=$ad_rc out=$ad_out"; fi
  ad_run open build proceed "reason"
  if [ "$ad_rc" = 2 ] && [ -z "$ad_out" ]; then assert_pass "Test AD.6e2: a fragment of a registered id is not registered"; else assert_fail "Test AD.6e2: rc=$ad_rc out=$ad_out"; fi
  ad_run open-tasks reconcile proceed
  if [ "$ad_rc" = 2 ] && [ -z "$ad_out" ] && case "$ad_err" in *"needs <stop-id> <row> <choice> <reason>"*) true ;; *) false ;; esac; then assert_pass "Test AD.6e3: too few arguments get the usage line"; else assert_fail "Test AD.6e3: rc=$ad_rc out=$ad_out err=$ad_err"; fi
  ad_run open-tasks nosuchrow proceed "reason"
  if [ "$ad_rc" = 2 ] && [ -z "$ad_out" ]; then assert_pass "Test AD.6f: a row absent from the record is rejected"; else assert_fail "Test AD.6f: rc=$ad_rc out=$ad_out"; fi
  local f
  for f in stop row choice reason; do
    case "$f" in
      stop) ad_run $'open-tasks\nx' build proceed reason ;;
      row) ad_run open-tasks $'build\nx' proceed reason ;;
      choice) ad_run open-tasks reconcile $'pro\nceed' reason ;;
      reason) ad_run open-tasks reconcile proceed $'rea\nson' ;;
    esac
    if [ "$ad_rc" = 2 ] && [ -z "$ad_out" ]; then assert_pass "Test AD.6h: a newline in the $f is rejected"; else assert_fail "Test AD.6h: newline in $f: rc=$ad_rc out=$ad_out"; fi
  done
  ad_run open-tasks reconcile "a|b" reason
  if [ "$ad_rc" = 2 ] && [ -z "$ad_out" ]; then assert_pass "Test AD.6i: a pipe in the choice is rejected"; else assert_fail "Test AD.6i: rc=$ad_rc out=$ad_out"; fi
  ad_run open-tasks reconcile 'a;' why
  if [ "$ad_rc" = 2 ] && [ -z "$ad_out" ]; then assert_pass "Test AD.6j: a choice ending in ';' (token would hold '; ') is rejected"; else assert_fail "Test AD.6j: rc=$ad_rc out=$ad_out"; fi
  ad_run open-tasks reconcile "   " reason
  if [ "$ad_rc" = 2 ]; then assert_pass "Test AD.6k: a blank choice is rejected"; else assert_fail "Test AD.6k: rc=$ad_rc out=$ad_out"; fi
  ad_run open-tasks reconcile proceed " "
  if [ "$ad_rc" = 2 ]; then assert_pass "Test AD.6l: a blank reason is rejected"; else assert_fail "Test AD.6l: rc=$ad_rc out=$ad_out"; fi
  ad_run open-tasks reconcile 'a`b' reason
  if [ "$ad_rc" = 2 ] && [ -z "$ad_out" ]; then assert_pass "Test AD.6m: a backtick in the choice is rejected (it breaks the THEN append quoting)"; else assert_fail "Test AD.6m: rc=$ad_rc out=$ad_out"; fi
  ad_run open-tasks reconcile proceed 'a`b'
  if [ "$ad_rc" = 2 ] && [ -z "$ad_out" ]; then assert_pass "Test AD.6n: a backtick in the reason is rejected"; else assert_fail "Test AD.6n: rc=$ad_rc out=$ad_out"; fi
  ad_run open-tasks reconcile proceed reason extra
  if [ "$ad_rc" = 2 ] && [ -z "$ad_out" ]; then assert_pass "Test AD.6o: a stray argument after the four is rejected"; else assert_fail "Test AD.6o: rc=$ad_rc out=$ad_out"; fi
  ad_run open-tasks reconcile proceed reason --auto-decision open-tasks reconcile proceed reason
  if [ "$ad_rc" = 2 ] && [ -z "$ad_out" ]; then assert_pass "Test AD.6p: a repeated --auto-decision is rejected"; else assert_fail "Test AD.6p: rc=$ad_rc out=$ad_out"; fi
  ad_run open-tasks reconcile "re-run the open tasks once" reason
  if [ "$ad_rc" = 0 ]; then assert_pass "Test AD.6q: the plain call still works after the rejections"; else assert_fail "Test AD.6q: rc=$ad_rc err=$ad_err"; fi
  t11_rc=0
  "$FLOW_NEXT_REAL" "$T11_FEATURE_DIR" "$T11_RECORD" --auto-decision open-tasks reconcile proceed reason --plan-check >/dev/null 2>&1 || t11_rc=$?
  if [ "$t11_rc" = 2 ]; then assert_pass "Test AD.6g: --auto-decision is exclusive with --plan-check"; else assert_fail "Test AD.6g: rc=$t11_rc"; fi
  rm -rf "$d"
}

test_ad_registry_resolution() {
  local d out rc
  d=$(mktemp -d)
  t11_make_fixture "$d" "# placeholder" "$AD_ROWS_FIRST"
  # Invoked through a symlink, the registry is still found (the link target's directory, not the link's).
  ln -s "$FLOW_NEXT_REAL" "$d/flow-next-link"
  rc=0; out=$("$d/flow-next-link" "$T11_FEATURE_DIR" "$T11_RECORD" --auto-decision open-tasks reconcile "re-run the open tasks once" reason 2>/dev/null) || rc=$?
  case "$out" in "NEXT reconcile | "*) [ "$rc" = 0 ] && assert_pass "Test AD.12: a symlinked flow-next finds the registry" || assert_fail "Test AD.12: rc=$rc" ;; *) assert_fail "Test AD.12: rc=$rc out=$out" ;; esac
  # An unreadable registry is exit 1 with its own message, not 'not registered'.
  mkdir -p "$d/p/skills/flow/scripts" "$d/p/reference"
  cp "$FLOW_NEXT_REAL" "$d/p/skills/flow/scripts/flow-next"
  cp "$AD_AUTONOMY_MD" "$d/p/reference/autonomy.md"
  chmod 000 "$d/p/reference/autonomy.md"
  if [ -r "$d/p/reference/autonomy.md" ]; then
    assert_pass "Test AD.12b: (skipped: running with permission to read a mode-000 file)"
  else
    rc=0; out=$("$d/p/skills/flow/scripts/flow-next" "$T11_FEATURE_DIR" "$T11_RECORD" --auto-decision open-tasks reconcile proceed reason 2>&1) || rc=$?
    case "$out" in *"stop registry unreadable"*) [ "$rc" = 1 ] && assert_pass "Test AD.12b: an unreadable registry exits 1 and says so" || assert_fail "Test AD.12b: rc=$rc" ;; *) assert_fail "Test AD.12b: rc=$rc out=$out" ;; esac
  fi
  chmod 644 "$d/p/reference/autonomy.md"
  rm "$d/p/reference/autonomy.md"
  rc=0; out=$("$d/p/skills/flow/scripts/flow-next" "$T11_FEATURE_DIR" "$T11_RECORD" --auto-decision open-tasks reconcile proceed reason 2>&1) || rc=$?
  case "$out" in *"stop registry not found"*) [ "$rc" = 1 ] && assert_pass "Test AD.12c: a missing registry exits 1 and says so" || assert_fail "Test AD.12c: rc=$rc" ;; *) assert_fail "Test AD.12c: rc=$rc out=$out" ;; esac
  rc=0; out=$("$d/p/skills/flow/scripts/flow-next" "$T11_FEATURE_DIR" "$T11_RECORD" 2>&1) || rc=$?
  case "$out" in "NEXT "*) [ "$rc" = 0 ] && assert_pass "Test AD.12d: the normal mode needs no registry" || assert_fail "Test AD.12d: rc=$rc" ;; *) assert_fail "Test AD.12d: rc=$rc out=$out" ;; esac
  rm -rf "$d"
}

test_ad_no_stop_removed_and_docs() {
  local size
  size=$(wc -c < "$AD_SKILL_MD" | tr -d ' ')
  if [ "$size" -le "$AD_SKILL_BYTES_BEFORE" ]; then assert_pass "Test AD.7: SKILL.md is $size B, no larger than the 19607 B it was before 0.7.0 Task 2"; else assert_fail "Test AD.7: SKILL.md grew to $size B"; fi
  if [ "$size" -lt 20000 ]; then assert_pass "Test AD.7b: SKILL.md stays under its 20,000 B pin"; else assert_fail "Test AD.7b: SKILL.md is $size B"; fi
  if tr '\n' ' ' < "$AD_SKILL_MD" | grep_drain -F 'reference/autonomy.md'; then assert_pass "Test AD.7c: SKILL.md points at reference/autonomy.md"; else assert_fail "Test AD.7c: SKILL.md does not name reference/autonomy.md"; fi
  if grep_drain -F 'auto-decision: <stop id> = <choice> (<reason>)' "$AD_RECORD_MD" && grep_drain -iF 'once' "$AD_RECORD_MD"; then assert_pass "Test AD.8: record.md names the auto-decision token and its once-only guard"; else assert_fail "Test AD.8: record.md lacks the token format or the once-only guard"; fi
  if [ -f "$AD_AUTONOMY_MD" ] && grep_drain -F 'auto-decision: <stop id> = <choice> (<reason>)' "$AD_AUTONOMY_MD" \
     && grep_drain -F 'irreversible' "$AD_AUTONOMY_MD" && grep_drain -F 'Opus dispatch' "$AD_AUTONOMY_MD" \
     && grep_drain '^## Stop test' "$AD_AUTONOMY_MD" && grep_drain '^## Replacement forms' "$AD_AUTONOMY_MD" && grep_drain '^## Token' "$AD_AUTONOMY_MD"; then
    assert_pass "Test AD.9: autonomy.md holds the stop test, the replacement forms, the token format and the registry"
  else assert_fail "Test AD.9: autonomy.md is missing a required section"; fi
  # No stop is removed in this task: all 16 ASK sites are still emitted.
  local sites
  sites=$(grep -vE '^[[:space:]]*#' "$FLOW_NEXT_REAL" | grep -cE '"ASK ' || true)
  if [ "$sites" -ge 16 ]; then assert_pass "Test AD.10: all $sites ASK sites are still emitted"; else assert_fail "Test AD.10: only $sites ASK sites"; fi
}

# The class of a registry row (id in $1).
ad_class_of() { ad_registry_rows "$AD_AUTONOMY_MD" | awk -F'@' -v id="$1" '$1 == id { print $2 }'; }

test_ad_registry_classes_follow_the_research() {
  local id
  # Research section 1 (#23, #29): these four are removable decisions, not halts.
  for id in go-back-unmeasured go-back-target-unknown repo-root-unresolved no-pending-stage go-back-rerun-set; do
    if [ "$(ad_class_of "$id")" = decision ]; then assert_pass "Test AD.11: $id is class decision"; else assert_fail "Test AD.11: $id is '$(ad_class_of "$id")', expected decision"; fi
  done
  if [ -z "$(ad_class_of plan-approval)" ]; then assert_pass "Test AD.11b: the plan-approval stop is gone"; else assert_fail "Test AD.11b: plan-approval class '$(ad_class_of plan-approval)'"; fi
  local md
  md=$(cat "$AD_AUTONOMY_MD")
  case "$md" in *"| no-pending-stage |"*"Task 5: print the record summary"*) assert_pass "Test AD.11c: no-pending-stage replacement is owned by Task 5 (#29)" ;; *) assert_fail "Test AD.11c: no-pending-stage replacement does not name Task 5" ;; esac
  case "$md" in *"| go-back-unmeasured |"*"Task 3: default re-run target stage"*) assert_pass "Test AD.11d: the go-back failure rows are owned by Task 3 (#23)" ;; *) assert_fail "Test AD.11d: go-back-unmeasured replacement does not name Task 3" ;; esac
  case "$md" in *"different meanings"*"split"*) assert_pass "Test AD.11e: autonomy.md warns that gate-failed and re-run [ carry different meanings under one guard" ;; *) assert_fail "Test AD.11e: no different-meanings note for the shared-prefix stops" ;; esac
}

test_ad_registry_covers_every_ask_site
test_ad_registry_classes_follow_the_research
test_ad_lint_catches_classless_and_unregistered
test_ad_first_occurrence_prints_next_with_token
test_ad_second_occurrence_prints_ask
test_ad_guard_is_keyed_on_stop_and_row
test_ad_guard_matches_only_its_own_token
test_ad_token_validation
test_ad_registry_resolution
test_ad_no_stop_removed_and_docs
echo ""


# ============================================================
# 0.7.0 Task 3: Group 1 stops proceed with a logged default (#9 start point, #23 go-back re-run set, #19 late-plan
# baseline). Real flow-next runs on scratch git repos: the first call prints NEXT with the auto-decision: token
# (exit 0), the second call (the token already on the row) prints the stop's ASK, an unreadable record asks.
# ============================================================
G1_ROWS_BASE='| brainstorm | done | | |
| specify | done | | specs/001-x/spec.md |
| clarify | done | | |
| plan | done | | specs/001-x/plan.md |
| checklist | done | | |
| tasks | done | | |
| analyze | done | | |'

# g1_repo <dir> <file> <kind>: a repo whose specs/001-x/<file> goes v1 -> v2 across two commits. kind minor: one
# line changed (M2=+1/-1); content: six lines added (M2=+6). Sets G1_PRIOR_BLOB to the v1 blob.
g1_repo() {
  local dir="$1" file="$2" kind="$3" i
  t12_git_init "$dir"
  mkdir -p "$dir/specs/001-x"
  printf '# Doc\n\n- **Req (FR-001)**: first text.\n' > "$dir/specs/001-x/$file"
  git -C "$dir" add -A; git -C "$dir" commit -qm v1
  G1_PRIOR_BLOB=$(git -C "$dir" rev-parse "HEAD:specs/001-x/$file")
  if [ "$kind" = minor ]; then
    printf '# Doc\n\n- **Req (FR-001)**: second text.\n' > "$dir/specs/001-x/$file"
  else
    { printf '# Doc\n\n- **Req (FR-001)**: first text.\n'; for i in 1 2 3 4 5 6; do printf 'added line %s\n' "$i"; done; } > "$dir/specs/001-x/$file"
  fi
  git -C "$dir" add -A; git -C "$dir" commit -qm v2
}

# g1_record <file> <target> <from> <rows> [<prior-blob>]: a go-back flow record.
g1_record() {
  local rec="$1" target="$2" from="$3" rows="$4" blob="${5:-$G1_PRIOR_BLOB}"
  {
    printf -- '---\nstatus: active\nflow: Full\nisolation: worktree\nworktree_path: ""\nfeature_dir: specs/001-x/\nstarted: 2026-11-19\nupdated: 2026-11-19\n'
    printf 'go_back_target: %s\ngo_back_reason: test fixture\ngo_back_from: %s\ngo_back_prior_blob: %s\n---\n\n' "$target" "$from" "$blob"
    printf '| Stage | Status | Note | Artifact |\n|-------|--------|------|----------|\n%s\n' "$rows"
  } > "$rec"
}

# g1_rows_with_note <rows> <stage> <note>: the rows with <stage>'s Note set.
g1_rows_with_note() {
  printf '%s\n' "$1" | awk -F'|' -v OFS='|' -v st="$2" -v note="$3" '{ s = $2; gsub(/^[ \t]+|[ \t]+$/, "", s); if (s == st) $4 = " " note " "; print }'
}

g1_run() {
  local dir="$1"; shift
  g1_rc=0
  g1_out=$(cd "$dir" && "$FLOW_NEXT_REAL" specs/001-x "$@" 2>"$dir/g1-stderr") || g1_rc=$?
  g1_err=$(cat "$dir/g1-stderr")
}

test_g1_rerun_set_proceeds_with_the_recommended_set() {
  local d token ask first second
  d=$(mktemp -d)
  g1_repo "$d/r" spec.md minor
  g1_record "$d/rec.md" specify plan "$G1_ROWS_BASE"
  token='auto-decision: go-back-rerun-set = re-run [analyze] (size minor, M2=+1/-1, set of 1 stage)'
  g1_run "$d/r" "$d/rec.md" --measure-rerun
  first="$g1_out"
  assert_exit_code "$g1_rc" "0" "Test G1.23.1: the measured re-run set exits 0"
  assert_stdout_exact "$first" "NEXT re-run [analyze] after specify completed | WHY go-back-rerun-set proceeds with re-run [analyze] | SAY $token | THEN append \`$token\` to the specify row Note" "Test G1.23.2: first occurrence accepts the recommended set, logged with its size, on the target row"
  # Second occurrence (the token is on the target row): the old ASK, byte for byte.
  g1_record "$d/rec.md" specify plan "$(g1_rows_with_note "$G1_ROWS_BASE" specify "$token")"
  g1_run "$d/r" "$d/rec.md" --measure-rerun
  assert_stdout_exact "$g1_out" "ASK re-run [analyze] after specify completed? | WHY specs/001-x/spec.md changed minor (M2=+1/-1)" "Test G1.23.3: the second occurrence for the same stop and row prints the ASK"
  assert_exit_code "$g1_rc" "0" "Test G1.23.3b: the second occurrence exits 0"
  # A token for another stop on the row does not suppress the first occurrence.
  g1_record "$d/rec.md" specify plan "$(g1_rows_with_note "$G1_ROWS_BASE" specify 'auto-decision: go-back-unmeasured = x (y)')"
  g1_run "$d/r" "$d/rec.md" --measure-rerun
  case "$g1_out" in "NEXT re-run [analyze]"*) assert_pass "Test G1.23.4: another stop's token does not count as this stop's first occurrence" ;; *) assert_fail "Test G1.23.4: $g1_out" ;; esac
  # The same flow-next call reads the record only: two calls agree.
  g1_record "$d/rec.md" specify plan "$G1_ROWS_BASE"
  g1_run "$d/r" "$d/rec.md" --measure-rerun; second="$g1_out"
  assert_stdout_exact "$second" "$first" "Test G1.23.5: two calls on the same record print the same line (flow-next writes nothing)"
  rm -rf "$d"
}

test_g1_tasks_rerun_after_build_still_asks() {
  local d ask
  d=$(mktemp -d)
  g1_repo "$d/r" plan.md content
  # plan:content -> [tasks -> analyze]. With a build row at or after build, the set includes tasks: still asked.
  g1_record "$d/rec.md" plan analyze "$G1_ROWS_BASE
| build | done | | |"
  g1_run "$d/r" "$d/rec.md" --measure-rerun
  case "$g1_out" in "ASK re-run [tasks → analyze] after plan completed? | WHY "*) assert_pass "Test G1.23.6: a re-run set with tasks after build is still asked" ;; *) assert_fail "Test G1.23.6: $g1_out" ;; esac
  g1_record "$d/rec.md" plan analyze "$G1_ROWS_BASE
| build | running | | |"
  g1_run "$d/r" "$d/rec.md" --measure-rerun
  case "$g1_out" in "ASK re-run [tasks → analyze]"*) assert_pass "Test G1.23.6b: a running build counts as at or after build" ;; *) assert_fail "Test G1.23.6b: $g1_out" ;; esac
  g1_record "$d/rec.md" plan analyze "$G1_ROWS_BASE
| build | stopped | | |"
  g1_run "$d/r" "$d/rec.md" --measure-rerun
  case "$g1_out" in "ASK re-run [tasks → analyze]"*) assert_pass "Test G1.23.6c: a stopped build counts as at or after build" ;; *) assert_fail "Test G1.23.6c: $g1_out" ;; esac
  # Before the build (no build row, or a pending one) the same set proceeds.
  g1_record "$d/rec.md" plan analyze "$G1_ROWS_BASE
| build | pending | | |"
  g1_run "$d/r" "$d/rec.md" --measure-rerun
  case "$g1_out" in "NEXT re-run [tasks → analyze] after plan completed | WHY go-back-rerun-set proceeds with re-run [tasks → analyze] | SAY auto-decision: go-back-rerun-set = re-run [tasks → analyze] (size content, M2=+6/-0, set of 2 stages) | THEN append"*) assert_pass "Test G1.23.7: before the build the same set proceeds, logged with its size" ;; *) assert_fail "Test G1.23.7: $g1_out" ;; esac
  g1_record "$d/rec.md" plan analyze "$G1_ROWS_BASE"
  g1_run "$d/r" "$d/rec.md" --measure-rerun
  case "$g1_out" in "NEXT re-run [tasks → analyze] after plan completed | "*) assert_pass "Test G1.23.7b: with no build row the set proceeds" ;; *) assert_fail "Test G1.23.7b: $g1_out" ;; esac
  # A set without tasks after build proceeds (only tasks is the exception).
  g1_repo "$d/r2" spec.md minor
  g1_record "$d/rec2.md" specify plan "$G1_ROWS_BASE
| build | done | | |"
  g1_run "$d/r2" "$d/rec2.md" --measure-rerun
  case "$g1_out" in "NEXT re-run [analyze]"*) assert_pass "Test G1.23.8: a set without tasks after build proceeds" ;; *) assert_fail "Test G1.23.8: $g1_out" ;; esac
  rm -rf "$d"
}

test_g1_checklist_rerun_set() {
  local d token
  d=$(mktemp -d)
  g1_repo "$d/r" spec.md minor
  token='auto-decision: go-back-rerun-set = re-run [bridge] (checklist re-ran, set of 1 stage)'
  g1_record "$d/rec.md" checklist plan "$G1_ROWS_BASE
| bridge | done | plan-accepted | |"
  g1_run "$d/r" "$d/rec.md" --measure-rerun
  assert_stdout_exact "$g1_out" "NEXT re-run [bridge] after checklist completed | WHY go-back-rerun-set proceeds with re-run [bridge] | SAY $token | THEN append \`$token\` to the checklist row Note" "Test G1.23.9: the checklist re-run of the bridge proceeds, logged"
  g1_record "$d/rec.md" checklist plan "$(g1_rows_with_note "$G1_ROWS_BASE
| bridge | done | plan-accepted | |" checklist "$token")"
  g1_run "$d/r" "$d/rec.md" --measure-rerun
  case "$g1_out" in "ASK re-run [bridge] after checklist completed? | WHY checklist re-ran"*) assert_pass "Test G1.23.10: the second occurrence prints the checklist ASK" ;; *) assert_fail "Test G1.23.10: $g1_out" ;; esac
  rm -rf "$d"
}

test_g1_unmeasured_variants() {
  local d token out2
  d=$(mktemp -d)
  g1_repo "$d/r" spec.md minor
  git -C "$d/r" rm -q specs/001-x/spec.md; git -C "$d/r" commit -qm removed
  mkdir -p "$d/r/specs/001-x"
  # could not measure: the target file is unreadable at HEAD -> re-run the target stage (research default).
  token='auto-decision: go-back-unmeasured = re-run target stage (specs/001-x/spec.md unreadable at HEAD)'
  g1_record "$d/rec.md" specify plan "$G1_ROWS_BASE"
  g1_run "$d/r" "$d/rec.md" --measure-rerun
  assert_stdout_exact "$g1_out" "NEXT specify | WHY go-back-unmeasured proceeds with re-run target stage | SAY $token | THEN append \`$token\` to the specify row Note" "Test G1.23.11: could not measure re-runs the target stage, logged"
  assert_exit_code "$g1_rc" "0" "Test G1.23.11b: exits 0"
  g1_record "$d/rec.md" specify plan "$(g1_rows_with_note "$G1_ROWS_BASE" specify "$token")"
  g1_run "$d/r" "$d/rec.md" --measure-rerun
  assert_stdout_exact "$g1_out" "ASK could not measure specify's change: re-run target stage | pick another record | stop? | WHY specs/001-x/spec.md unreadable at HEAD" "Test G1.23.12: the second occurrence prints the ASK"
  # A target that is not a row of the record has nothing to re-run: ask.
  g1_record "$d/rec.md" specify plan "$(printf '%s\n' "$G1_ROWS_BASE" | grep -v '^| specify ')"
  g1_run "$d/r" "$d/rec.md" --measure-rerun
  case "$g1_out" in "ASK could not measure specify's change:"*) assert_pass "Test G1.23.13: a target with no record row still asks" ;; *) assert_fail "Test G1.23.13: $g1_out" ;; esac
  # unrecognized go-back target (no canonical output file): a row of the record is re-run; an absent row asks.
  g1_record "$d/rec.md" brainstorm plan "$G1_ROWS_BASE"
  token='auto-decision: go-back-target-unknown = re-run target stage (no canonical output file mapping for brainstorm)'
  g1_run "$d/r" "$d/rec.md" --measure-rerun
  assert_stdout_exact "$g1_out" "NEXT brainstorm | WHY go-back-target-unknown proceeds with re-run target stage | SAY $token | THEN append \`$token\` to the brainstorm row Note" "Test G1.23.14: an unmapped target that is a record row re-runs the target stage, logged"
  g1_record "$d/rec.md" brainstorm plan "$(g1_rows_with_note "$G1_ROWS_BASE" brainstorm "$token")"
  g1_run "$d/r" "$d/rec.md" --measure-rerun
  assert_stdout_exact "$g1_out" "ASK unrecognized go-back target 'brainstorm': re-run target stage | pick another record | stop? | WHY no canonical output file mapping for brainstorm" "Test G1.23.15: the second occurrence prints the ASK"
  g1_record "$d/rec.md" bogus-stage plan "$G1_ROWS_BASE"
  g1_run "$d/r" "$d/rec.md" --measure-rerun
  case "$g1_out" in "ASK unrecognized go-back target 'bogus-stage':"*) assert_pass "Test G1.23.16: a target that is no row of the record asks (fail closed)" ;; *) assert_fail "Test G1.23.16: $g1_out" ;; esac
  rm -rf "$d"
}

test_g1_unresolvable_repo_root() {
  local d token
  d=$(mktemp -d)
  trap "chmod 700 $d/real/deep/x 2>/dev/null; rm -rf $d" RETURN
  t12_git_init "$d/repo"
  mkdir -p "$d/real/deep/inner" "$d/real/deep/x"
  ln -s "$d/real/deep/inner" "$d/repo/s"
  chmod 600 "$d/real/deep/x"
  token='auto-decision: repo-root-unresolved = re-run target stage (git rev-parse --show-toplevel failed for s/../x)'
  t12_write_record "$d/rec.md" ""
  local out rc=0
  out=$(cd "$d/repo" && "$FLOW_NEXT_REAL" "$d/repo/s/../x" "$d/rec.md" --measure-rerun 2>/dev/null) || rc=$?
  assert_exit_code "$rc" "0" "Test G1.23.17: an unresolvable repository root exits 0"
  assert_stdout_exact "$out" "NEXT specify | WHY repo-root-unresolved proceeds with re-run target stage | SAY $token | THEN append \`$token\` to the specify row Note" "Test G1.23.18: could not resolve the repository root re-runs the target stage, logged"
  # Second occurrence.
  t12_write_record "$d/rec.md" "" "$token"
  out=$(cd "$d/repo" && "$FLOW_NEXT_REAL" "$d/repo/s/../x" "$d/rec.md" --measure-rerun 2>/dev/null) || rc=$?
  assert_stdout_exact "$out" "ASK could not resolve repository root for s/../x: re-run target stage | pick another record | stop? | WHY git rev-parse --show-toplevel failed" "Test G1.23.19: the second occurrence prints the ASK"
}

test_g1_unreadable_record_asks_in_every_converted_mode() {
  local d out rc
  d=$(mktemp -d)
  g1_repo "$d/r" spec.md minor
  printf -- '---\nstatus: [unterminated\n---\n\n| Stage | Status | Note | Artifact |\n|---|---|---|---|\n| specify | done | | |\n' > "$d/bad.md"
  g1_run "$d/r" "$d/bad.md" --measure-rerun
  case "$g1_out" in "ASK flow record unreadable:"*) assert_pass "Test G1.FC.1: an unreadable record asks in --measure-rerun, no token" ;; *) assert_fail "Test G1.FC.1: $g1_out" ;; esac
  g1_run "$d/r" "$d/bad.md" --auto-decision start-point specify specify "artifacts present"
  case "$g1_out" in "ASK flow record unreadable:"*) assert_pass "Test G1.FC.2: an unreadable record asks in --auto-decision" ;; *) assert_fail "Test G1.FC.2: $g1_out" ;; esac
  g1_run "$d/r" "$d/bad.md" --reconcile-check
  case "$g1_out" in "ASK flow record unreadable:"*) assert_pass "Test G1.FC.3: an unreadable record asks in --reconcile-check" ;; *) assert_fail "Test G1.FC.3: $g1_out" ;; esac
  case "$g1_out" in *"auto-decision:"*) assert_fail "Test G1.FC.4: an unreadable record produced a token" ;; *) assert_pass "Test G1.FC.4: an unreadable record produced no token" ;; esac
  # A go-back record with an unreadable (invalid) status row also fails closed rather than defaulting.
  g1_record "$d/rec.md" specify plan "$G1_ROWS_BASE"
  sed -i 's/^| specify | done |/| specify | flying |/' "$d/rec.md"
  g1_run "$d/r" "$d/rec.md" --measure-rerun
  case "$g1_out" in "NEXT re-run"*) assert_fail "Test G1.FC.5: a row with an out-of-enum status still proceeded: $g1_out" ;; *) assert_pass "Test G1.FC.5: a row with an out-of-enum status does not proceed with a default" ;; esac
  rm -rf "$d"
}

test_g1_late_plan_baseline_is_skipped_with_a_note() {
  local tmpdir; tmpdir=$(mktemp -d); trap "rm -rf $tmpdir" RETURN
  local rows='| build | done | | |
| reconcile | running | | |'
  local token='auto-decision: late-plan-baseline = skip the beyond-checkbox comparison (plan first committed after a checkbox-tick commit, so an edit beyond checkbox flips goes unnoticed this run)'
  t39_make_repo "$tmpdir/late" "$rows" skip-plan-commit || { assert_fail "Test G1.19.0: fixture"; return; }
  t61_i2_tick_all_and_commit "$tmpdir/late"
  git -C "$tmpdir/late" add "$T39_PLAN_REL" >/dev/null 2>&1; git -C "$tmpdir/late" commit -q -m "plan, committed late" >/dev/null 2>&1
  t39_run "$tmpdir/late" --reconcile-check
  assert_exit_code "$t39_rc" "0" "Test G1.19.1: a late plan commit exits 0"
  assert_stdout_exact "$t39_out" "NEXT finish | WHY late-plan-baseline proceeds with skip the beyond-checkbox comparison | SAY $token | THEN append \`$token\` to the reconcile row Note" "Test G1.19.2: first occurrence skips the comparison, says so inline and logs it"
  case "$t39_out" in *"goes unnoticed"*) assert_pass "Test G1.19.3: the note says an edit beyond checkbox flips goes unnoticed" ;; *) assert_fail "Test G1.19.3: no unnoticed caveat" ;; esac
  # Second occurrence: the token is on the reconcile row -> the old ASK.
  local plan_sha tick_sha
  plan_sha=$(git -C "$tmpdir/late" log -1 --format=%h -- "$T39_PLAN_REL"); tick_sha=$(git -C "$tmpdir/late" rev-parse --short "$plan_sha^")
  t39_make_repo "$tmpdir/late2" "| build | done | | |
| reconcile | running | $token | |" skip-plan-commit || { assert_fail "Test G1.19.0: fixture"; return; }
  t61_i2_tick_all_and_commit "$tmpdir/late2"
  git -C "$tmpdir/late2" add "$T39_PLAN_REL" >/dev/null 2>&1; git -C "$tmpdir/late2" commit -q -m "plan, committed late" >/dev/null 2>&1
  t39_run "$tmpdir/late2" --reconcile-check
  case "$t39_out" in "ASK the plan was first committed ("*"), so there is no bridge baseline to compare against: re-bridge | proceed with reason | stop?") assert_pass "Test G1.19.4: the second occurrence prints the late-plan ASK" ;; *) assert_fail "Test G1.19.4: $t39_out" ;; esac
  # No reconcile row to carry the token: fail closed, ask.
  t39_make_repo "$tmpdir/late3" "" skip-plan-commit || { assert_fail "Test G1.19.0: fixture"; return; }
  t61_i2_tick_all_and_commit "$tmpdir/late3"
  git -C "$tmpdir/late3" add "$T39_PLAN_REL" >/dev/null 2>&1; git -C "$tmpdir/late3" commit -q -m "plan, committed late" >/dev/null 2>&1
  t39_run "$tmpdir/late3" --reconcile-check
  case "$t39_out" in "ASK the plan was first committed ("*) assert_pass "Test G1.19.5: with no reconcile row to log on, the stop still asks" ;; *) assert_fail "Test G1.19.5: $t39_out" ;; esac
  # Late plan and open tasks remain: the open-task question is asked, carrying the skip note and the token to log.
  t39_make_repo "$tmpdir/late4" "$rows" skip-plan-commit || { assert_fail "Test G1.19.0: fixture"; return; }
  sed -i -E 's/^- \[ \] T051([^0-9]|$)/- [X] T051\1/' "$tmpdir/late4/${T39_FEATURE_REL}tasks.md"
  git -C "$tmpdir/late4" add "${T39_FEATURE_REL}tasks.md" >/dev/null 2>&1; git -C "$tmpdir/late4" commit -q -m "tick one" >/dev/null 2>&1
  git -C "$tmpdir/late4" add "$T39_PLAN_REL" >/dev/null 2>&1; git -C "$tmpdir/late4" commit -q -m "plan, committed late" >/dev/null 2>&1
  t39_run "$tmpdir/late4" --reconcile-check
  case "$t39_out" in "ASK tasks cited by the plan but still open: "*" | SAY $token | THEN append \`$token\` to the reconcile row Note") assert_pass "Test G1.19.6: with tasks still open the question is asked and the skip is still logged" ;; *) assert_fail "Test G1.19.6: $t39_out" ;; esac
  # Without a late commit nothing changes: the on-time path prints the plain NEXT finish.
  t39_make_repo "$tmpdir/ontime" "$rows" || { assert_fail "Test G1.19.0: fixture"; return; }
  t61_i2_tick_all_and_commit "$tmpdir/ontime"
  t39_run "$tmpdir/ontime" --reconcile-check
  assert_stdout_exact "$t39_out" "NEXT finish | WHY every plan-cited task is checked in tasks.md" "Test G1.19.7: an on-time plan prints the plain NEXT finish, no token"
}

test_g1_start_point_probe_and_registry() {
  local d token md
  d=$(mktemp -d)
  token='auto-decision: start-point = brainstorm (artifacts present: spec.md)'
  t11_make_fixture "$d" "# placeholder" "$AD_ROWS_FIRST"
  ad_run start-point brainstorm brainstorm "artifacts present: spec.md"
  assert_exit_code "$ad_rc" "0" "Test G1.9.1: the start-point probe exits 0"
  assert_stdout_exact "$ad_out" "NEXT brainstorm | WHY start-point proceeds with brainstorm | SAY $token | THEN append \`$token\` to the brainstorm row Note" "Test G1.9.2: the first occurrence starts there and logs the assumption"
  t11_make_fixture "$d" "# placeholder" "| brainstorm | done | $token | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| bridge | done | plan-accepted | |
| build | done | model-guidance: shown | |
| reconcile | pending | | |"
  ad_run start-point brainstorm brainstorm "artifacts present: spec.md"
  case "$ad_out" in "ASK auto-decision already taken for this stop and row:"*) assert_pass "Test G1.9.3: the second occurrence prints the ASK" ;; *) assert_fail "Test G1.9.3: $ad_out" ;; esac
  printf -- '---\nstatus: [unterminated\n---\n' > "$T11_RECORD"
  ad_run start-point brainstorm brainstorm "artifacts present: spec.md"
  case "$ad_out" in "ASK flow record unreadable:"*) assert_pass "Test G1.9.4: an unreadable record asks" ;; *) assert_fail "Test G1.9.4: $ad_out" ;; esac
  md=$(cat "$AD_AUTONOMY_MD")
  if [ "$(ad_class_of start-point)" = decision ]; then assert_pass "Test G1.9.5: start-point is registered as a decision"; else assert_fail "Test G1.9.5: start-point class '$(ad_class_of start-point)'"; fi
  case "$md" in *"| start-point |"*"Task 3"*) assert_pass "Test G1.9.6: the registry names Task 3 for start-point" ;; *) assert_fail "Test G1.9.6: no Task 3 start-point row" ;; esac
  rm -rf "$d"
}

test_g1_registry_and_docs() {
  local md size sflat spec cli id
  md=$(cat "$AD_AUTONOMY_MD")
  for id in go-back-rerun-set go-back-unmeasured go-back-target-unknown repo-root-unresolved late-plan-baseline start-point; do
    case "$md" in *"| $id |"*"Task 3: default"*) assert_pass "Test G1.R.1: $id is a Task 3 default in the registry" ;; *) assert_fail "Test G1.R.1: $id is not a Task 3 default in the registry" ;; esac
  done
  case "$md" in *"| gate-failed |"*"| 1 |"*"| gate-not-evaluated |"*"| 3 |"*) assert_pass "Test G1.R.2: the 4 gate sites are split 1 (failed) and 3 (not evaluated) since Task 4" ;; *) assert_fail "Test G1.R.2: gate site split changed" ;; esac
  size=$(wc -c < "$AD_SKILL_MD" | tr -d ' ')
  if [ "$size" -le 19606 ]; then assert_pass "Test G1.R.3: SKILL.md is $size B, no larger than the 19,606 B it was before Task 3"; else assert_fail "Test G1.R.3: SKILL.md grew to $size B"; fi
  sflat=$(tr '\n' ' ' < "$AD_SKILL_MD" | tr -s ' ')
  case "$sflat" in *"--auto-decision start-point"*) assert_pass "Test G1.R.4: SKILL.md names the start-point probe" ;; *) assert_fail "Test G1.R.4: SKILL.md does not name --auto-decision start-point" ;; esac
  spec=$(tr '\n' ' ' < "$REPO_ROOT/specs/009-supespec-flow-plugin/spec.md" | tr -s ' ')
  for id in FR-053 FR-063 FR-034; do
    case "$spec" in *"(${id})"*"auto-decision"*) assert_pass "Test G1.R.5: spec.md $id names the auto-decision" ;; *) assert_fail "Test G1.R.5: spec.md $id lacks the auto-decision" ;; esac
  done
  cli=$(tr '\n' ' ' < "$REPO_ROOT/specs/009-supespec-flow-plugin/contracts/flow-next-cli.md" | tr -s ' ')
  case "$cli" in *'`--auto-decision`'*) assert_pass "Test G1.R.6: the flow-next CLI contract lists --auto-decision" ;; *) assert_fail "Test G1.R.6: the CLI contract does not list --auto-decision" ;; esac
}

test_g1_fail_closed_guards() {
  local d out rc token
  d=$(mktemp -d)
  g1_repo "$d/r" spec.md minor
  # A malformed row elsewhere in the Stage Table: no default, the ASK carries the malformed-row report.
  g1_record "$d/rec.md" specify plan "$G1_ROWS_BASE
| build | flying | | |"
  g1_run "$d/r" "$d/rec.md" --measure-rerun
  case "$g1_out" in "ASK re-run [analyze] after specify completed? | WHY specs/001-x/spec.md changed minor (M2=+1/-1); malformed row: build: invalid Status 'flying'") assert_pass "Test G1.FC.6: a damaged row elsewhere in the record asks instead of defaulting" ;; *) assert_fail "Test G1.FC.6: $g1_out" ;; esac
  # The stop registry missing or lacking the stop: no default, the ASK (fail closed).
  mkdir -p "$d/p/skills/flow/scripts" "$d/p/reference"
  cp "$FLOW_NEXT_REAL" "$d/p/skills/flow/scripts/flow-next"
  g1_record "$d/rec.md" specify plan "$G1_ROWS_BASE"
  rc=0; out=$(cd "$d/r" && "$d/p/skills/flow/scripts/flow-next" specs/001-x "$d/rec.md" --measure-rerun 2>/dev/null) || rc=$?
  case "$out" in "ASK re-run [analyze] after specify completed? | WHY "*) [ "$rc" = 0 ] && assert_pass "Test G1.FC.7: with no stop registry the re-run set asks" || assert_fail "Test G1.FC.7: rc=$rc" ;; *) assert_fail "Test G1.FC.7: $out" ;; esac
  grep -v '^| go-back-rerun-set ' "$AD_AUTONOMY_MD" > "$d/p/reference/autonomy.md"
  rc=0; out=$(cd "$d/r" && "$d/p/skills/flow/scripts/flow-next" specs/001-x "$d/rec.md" --measure-rerun 2>/dev/null) || rc=$?
  case "$out" in "ASK re-run [analyze] after specify completed? | WHY "*) assert_pass "Test G1.FC.8: a stop absent from the registry asks" ;; *) assert_fail "Test G1.FC.8: $out" ;; esac
  sed -E 's/^(\| go-back-rerun-set \| )decision/\1maybe/' "$AD_AUTONOMY_MD" > "$d/p/reference/autonomy.md"
  rc=0; out=$(cd "$d/r" && "$d/p/skills/flow/scripts/flow-next" specs/001-x "$d/rec.md" --measure-rerun 2>/dev/null) || rc=$?
  case "$out" in "ASK re-run [analyze] after specify completed? | WHY "*) assert_pass "Test G1.FC.8b: a stop whose class is not one of the four asks" ;; *) assert_fail "Test G1.FC.8b: $out" ;; esac
  cp "$AD_AUTONOMY_MD" "$d/p/reference/autonomy.md"
  rc=0; out=$(cd "$d/r" && "$d/p/skills/flow/scripts/flow-next" specs/001-x "$d/rec.md" --measure-rerun 2>/dev/null) || rc=$?
  case "$out" in "NEXT re-run [analyze]"*) assert_pass "Test G1.FC.8c: control, the same copy with the registry present proceeds" ;; *) assert_fail "Test G1.FC.8c: $out" ;; esac
  # A reason that would split the token (the feature directory name carries '; ' or '|'): no default, the ASK.
  t12_git_init "$d/q"
  mkdir -p "$d/q/specs/a; b" "$d/q/specs/c|d"
  printf '# Doc\n' > "$d/q/specs/a; b/other.md"; printf '# Doc\n' > "$d/q/specs/c|d/other.md"
  git -C "$d/q" add -A; git -C "$d/q" commit -qm base
  g1_record "$d/rec.md" specify plan "$G1_ROWS_BASE" "$(git -C "$d/q" rev-parse HEAD:"specs/a; b/other.md")"
  rc=0; out=$(cd "$d/q" && "$FLOW_NEXT_REAL" "specs/a; b" "$d/rec.md" --measure-rerun 2>/dev/null) || rc=$?
  case "$out" in "ASK could not measure specify's change:"*"specs/a; b/spec.md unreadable at HEAD") assert_pass "Test G1.FC.9: a reason containing '; ' asks instead of splitting the token" ;; *) assert_fail "Test G1.FC.9: $out" ;; esac
  rc=0; out=$(cd "$d/q" && "$FLOW_NEXT_REAL" "specs/c|d" "$d/rec.md" --measure-rerun 2>/dev/null) || rc=$?
  case "$out" in "ASK could not measure specify's change:"*) assert_pass "Test G1.FC.9b: a reason containing '|' asks" ;; *) assert_fail "Test G1.FC.9b: $out" ;; esac
  rm -rf "$d"
}

test_g1_late_plan_guards() {
  local tmpdir; tmpdir=$(mktemp -d); trap "rm -rf $tmpdir" RETURN
  local reason='plan first committed after a checkbox-tick commit, so an edit beyond checkbox flips goes unnoticed this run'
  local token="auto-decision: late-plan-baseline = skip the beyond-checkbox comparison ($reason)"
  # Token already on the reconcile row and tasks still open: the late-plan ASK (second occurrence), not the open-task ASK
  # and not a second token.
  t39_make_repo "$tmpdir/a" "| build | done | | |
| reconcile | running | $token | |" skip-plan-commit || { assert_fail "Test G1.19.0: fixture"; return; }
  sed -i -E 's/^- \[ \] T051([^0-9]|$)/- [X] T051\1/' "$tmpdir/a/${T39_FEATURE_REL}tasks.md"
  git -C "$tmpdir/a" add "${T39_FEATURE_REL}tasks.md" >/dev/null 2>&1; git -C "$tmpdir/a" commit -q -m "tick one" >/dev/null 2>&1
  git -C "$tmpdir/a" add "$T39_PLAN_REL" >/dev/null 2>&1; git -C "$tmpdir/a" commit -q -m "plan, committed late" >/dev/null 2>&1
  t39_run "$tmpdir/a" --reconcile-check
  case "$t39_out" in "ASK the plan was first committed ("*"re-bridge | proceed with reason | stop?") assert_pass "Test G1.19.8: with the token on the row and tasks open, the second occurrence is the late-plan ASK" ;; *) assert_fail "Test G1.19.8: $t39_out" ;; esac
  case "$t39_out" in *"THEN append"*) assert_fail "Test G1.19.8b: the second occurrence logged a second token" ;; *) assert_pass "Test G1.19.8b: the second occurrence writes no second token" ;; esac
  # The skip is real: an uncommitted non-checkbox edit to tasks.md after the late plan commit goes unnoticed this run
  # (the stated risk), where an on-time plan would ask the beyond-flips question.
  t39_make_repo "$tmpdir/b" "| build | done | | |
| reconcile | running | | |" skip-plan-commit || { assert_fail "Test G1.19.0: fixture"; return; }
  t61_i2_tick_all_and_commit "$tmpdir/b"
  git -C "$tmpdir/b" add "$T39_PLAN_REL" >/dev/null 2>&1; git -C "$tmpdir/b" commit -q -m "plan, committed late" >/dev/null 2>&1
  printf -- '\nAn edit beyond checkbox flips.\n' >> "$tmpdir/b/${T39_FEATURE_REL}tasks.md"
  t39_run "$tmpdir/b" --reconcile-check
  case "$t39_out" in "NEXT finish | WHY late-plan-baseline proceeds with"*"SAY $token | THEN append"*) assert_pass "Test G1.19.9: the beyond-checkbox comparison is skipped for this run, the edit goes unnoticed and the skip is logged" ;; *) assert_fail "Test G1.19.9: $t39_out" ;; esac
  # Control: an on-time plan with the same edit asks the beyond-flips question.
  t39_make_repo "$tmpdir/c" "| build | done | | |
| reconcile | running | | |" || { assert_fail "Test G1.19.0: fixture"; return; }
  t61_i2_tick_all_and_commit "$tmpdir/c"
  printf -- '\nAn edit beyond checkbox flips.\n' >> "$tmpdir/c/${T39_FEATURE_REL}tasks.md"
  t39_run "$tmpdir/c" --reconcile-check
  case "$t39_out" in "ASK tasks.md changed beyond checkbox flips since the bridge ("*) assert_pass "Test G1.19.10: control, an on-time plan with the same edit asks the beyond-flips question" ;; *) assert_fail "Test G1.19.10: $t39_out" ;; esac
  # A damaged row in the record: the late-plan ASK, not the default.
  t39_make_repo "$tmpdir/d" "| build | flying | | |
| reconcile | running | | |" skip-plan-commit || { assert_fail "Test G1.19.0: fixture"; return; }
  t61_i2_tick_all_and_commit "$tmpdir/d"
  git -C "$tmpdir/d" add "$T39_PLAN_REL" >/dev/null 2>&1; git -C "$tmpdir/d" commit -q -m "plan, committed late" >/dev/null 2>&1
  t39_run "$tmpdir/d" --reconcile-check
  case "$t39_out" in "ASK the plan was first committed ("*"malformed row: build: invalid Status 'flying'") assert_pass "Test G1.19.11: a damaged row asks instead of defaulting" ;; *) assert_fail "Test G1.19.11: $t39_out" ;; esac
}

test_g1_review_fixes() {
  local d out rc token rows
  d=$(mktemp -d)
  # F1: a `tasks` go-back target after the build asks on every variant (measured, could not measure, root unresolved).
  rows="$G1_ROWS_BASE
| build | done | | |"
  g1_repo "$d/r" tasks.md minor
  g1_record "$d/rec.md" tasks analyze "$rows"
  g1_run "$d/r" "$d/rec.md" --measure-rerun
  case "$g1_out" in "ASK re-run [analyze] after tasks completed? | WHY "*) assert_pass "Test G1.RF.1: a tasks target after the build asks on the measured set" ;; *) assert_fail "Test G1.RF.1: $g1_out" ;; esac
  g1_record "$d/rec.md" tasks analyze "$G1_ROWS_BASE"
  g1_run "$d/r" "$d/rec.md" --measure-rerun
  case "$g1_out" in "NEXT re-run [analyze] after tasks completed | "*) assert_pass "Test G1.RF.1b: control, a tasks target before the build proceeds" ;; *) assert_fail "Test G1.RF.1b: $g1_out" ;; esac
  git -C "$d/r" rm -q specs/001-x/tasks.md; git -C "$d/r" commit -qm removed; mkdir -p "$d/r/specs/001-x"
  local st
  for st in done running stopped; do
    g1_record "$d/rec.md" tasks analyze "$G1_ROWS_BASE
| build | $st | | |"
    g1_run "$d/r" "$d/rec.md" --measure-rerun
    case "$g1_out" in "ASK could not measure tasks's change:"*) assert_pass "Test G1.RF.2: a tasks target with build $st asks when it cannot be measured" ;; *) assert_fail "Test G1.RF.2 ($st): $g1_out" ;; esac
  done
  g1_record "$d/rec.md" tasks analyze "$G1_ROWS_BASE
| build | pending | | |"
  g1_run "$d/r" "$d/rec.md" --measure-rerun
  case "$g1_out" in "NEXT tasks | WHY go-back-unmeasured"*) assert_pass "Test G1.RF.2b: control, a pending build still proceeds" ;; *) assert_fail "Test G1.RF.2b: $g1_out" ;; esac
  g1_record "$d/rec.md" specify analyze "$rows"
  g1_run "$d/r" "$d/rec.md" --measure-rerun
  case "$g1_out" in "NEXT specify | WHY go-back-unmeasured"*) assert_pass "Test G1.RF.2c: control, a non-tasks target after the build still proceeds" ;; *) assert_fail "Test G1.RF.2c: $g1_out" ;; esac
  # repo root unresolved, target tasks after the build.
  t12_git_init "$d/repo"
  mkdir -p "$d/real/deep/inner" "$d/real/deep/x"
  ln -s "$d/real/deep/inner" "$d/repo/s"
  chmod 600 "$d/real/deep/x"
  g1_record "$d/rec.md" tasks analyze "$rows" "0000000000000000000000000000000000000000"
  rc=0; out=$(cd "$d/repo" && "$FLOW_NEXT_REAL" "$d/repo/s/../x" "$d/rec.md" --measure-rerun 2>/dev/null) || rc=$?
  case "$out" in "ASK could not resolve repository root for s/../x:"*) assert_pass "Test G1.RF.3: a tasks target after the build asks when the repository root cannot be resolved" ;; *) assert_fail "Test G1.RF.3: $out" ;; esac
  g1_record "$d/rec.md" specify analyze "$rows" "0000000000000000000000000000000000000000"
  out=$(cd "$d/repo" && "$FLOW_NEXT_REAL" "$d/repo/s/../x" "$d/rec.md" --measure-rerun 2>/dev/null) || rc=$?
  chmod 700 "$d/real/deep/x"
  case "$out" in "NEXT specify | WHY repo-root-unresolved"*) assert_pass "Test G1.RF.3b: control, a non-tasks target proceeds" ;; *) assert_fail "Test G1.RF.3b: $out" ;; esac
  # F3: the build-reached rows implement and executing-plans count as at or after build.
  g1_repo "$d/p" plan.md content
  g1_record "$d/rec.md" plan analyze "$G1_ROWS_BASE
| executing-plans | done | | |"
  g1_run "$d/p" "$d/rec.md" --measure-rerun
  case "$g1_out" in "ASK re-run [tasks → analyze] after plan completed? | WHY "*) assert_pass "Test G1.RF.4: a tasks set after an executing-plans build asks" ;; *) assert_fail "Test G1.RF.4: $g1_out" ;; esac
  g1_record "$d/rec.md" plan analyze "$G1_ROWS_BASE
| implement | running | | |"
  g1_run "$d/p" "$d/rec.md" --measure-rerun
  case "$g1_out" in "ASK re-run [tasks → analyze] after plan completed? | WHY "*) assert_pass "Test G1.RF.4b: a tasks set after a running implement build asks" ;; *) assert_fail "Test G1.RF.4b: $g1_out" ;; esac
  # F2: the start-point probe never prints a token on a malformed row (it asks), nor on a duplicate row.
  t11_make_fixture "$d" "# placeholder" "| brainstorm | done | | |
| specify | pendng | | |
| clarify | pending | | |"
  ad_run start-point brainstorm brainstorm "artifacts present: spec.md"
  case "$ad_out" in "ASK auto-decision refused on a damaged record:"*"malformed row: specify: invalid Status 'pendng'") assert_pass "Test G1.RF.5: a malformed row asks for the start point" ;; *) assert_fail "Test G1.RF.5: $ad_out" ;; esac
  assert_exit_code "$ad_rc" "0" "Test G1.RF.5b: the malformed-row ASK exits 0"
  case "$ad_out" in *"auto-decision: start-point"*"THEN"*) assert_fail "Test G1.RF.5c: a token was printed on a malformed row" ;; *) assert_pass "Test G1.RF.5c: no token on a malformed row" ;; esac
  t11_make_fixture "$d" "# placeholder" "| brainstorm | done | auto-decision: start-point = brainstorm (artifacts present: spec.md) | |
| specify | pending | | |
| brainstorm | done | | |"
  ad_run start-point brainstorm brainstorm "artifacts present: spec.md"
  case "$ad_out" in "ASK "*) assert_pass "Test G1.RF.6: a duplicate row asks (the token on the first row is not ignored)" ;; *) assert_fail "Test G1.RF.6: $ad_out" ;; esac
  g1_record "$d/rec.md" specify plan "$G1_ROWS_BASE
| specify | done | | specs/001-x/spec.md |"
  g1_repo "$d/s" spec.md minor
  g1_run "$d/s" "$d/rec.md" --measure-rerun
  case "$g1_out" in "ASK re-run [analyze]"*) assert_pass "Test G1.RF.6b: a duplicate target row asks on the go-back default" ;; *) assert_fail "Test G1.RF.6b: $g1_out" ;; esac
  rm -rf "$d"
}

test_g1_review_fix_docs_and_lint() {
  local d md sflat size line
  d=$(mktemp -d)
  md=$(cat "$AD_AUTONOMY_MD")
  case "$md" in *"| auto-decision-damaged |"*) assert_pass "Test G1.RF.7: the probe's damaged-record ASK is registered" ;; *) assert_fail "Test G1.RF.7: no auto-decision-damaged row" ;; esac
  case "$md" in *'a `tasks` target or set'*) assert_pass "Test G1.RF.8: autonomy.md states the tasks-after-build exception for a target or a set" ;; *) assert_fail "Test G1.RF.8: autonomy.md lacks the tasks target or set rule" ;; esac
  # A blank prefix cell with Sites 0 is not the explicit `none`.
  sed -E 's/^(\| start-point \| decision \| )none/\1   /' "$AD_AUTONOMY_MD" > "$d/blank.md"
  line=$(ad_lint "$d/blank.md" "$FLOW_NEXT_REAL")
  case "$line" in *prefix:start-point*) assert_pass "Test G1.RF.9: a blank prefix cell with Sites 0 fails the lint" ;; *) assert_fail "Test G1.RF.9: '$line'" ;; esac
  sflat=$(tr '\n' ' ' < "$AD_SKILL_MD" | tr -s ' ')
  case "$sflat" in *"can stop or name another choice"*) assert_pass "Test G1.RF.10: SKILL.md tells the operator how to reverse an auto-decision" ;; *) assert_fail "Test G1.RF.10: no reversal hint" ;; esac
  case "$(tr '\n' ' ' < "$REPO_ROOT/plugins/supespec/skills/flow/seams.md" | tr -s ' ')" in *"open-task question"*"THEN append"*) assert_pass "Test G1.RF.11: seams.md S6 says to append the token carried by the open-task ASK" ;; *) assert_fail "Test G1.RF.11: no S6 rule for the ASK carrying THEN append" ;; esac
  size=$(wc -c < "$AD_SKILL_MD" | tr -d ' ')
  if [ "$size" -le 19606 ]; then assert_pass "Test G1.RF.12: SKILL.md is $size B, still no larger than 19,606 B"; else assert_fail "Test G1.RF.12: SKILL.md grew to $size B"; fi
  # Stale mandatory-prompt wording.
  if grep -F 'What happens when the operator starts `/supespec:flow` on a feature' "$REPO_ROOT/specs/009-supespec-flow-plugin/spec.md" | grep_drain -F 'proposes exactly one start point'; then assert_fail "Test G1.RF.13: spec.md edge case still says the flow proposes and asks"; else assert_pass "Test G1.RF.13: spec.md edge case updated"; fi
  if grep_drain -F 'refuses to apply any recommendation without an operator answer' "$REPO_ROOT/specs/009-supespec-flow-plugin/plan.md"; then assert_fail "Test G1.RF.14: plan.md still says no recommendation without an operator answer"; else assert_pass "Test G1.RF.14: plan.md updated"; fi
  if grep_drain -F 'never stored as approved until the operator answers' "$REPO_ROOT/specs/009-supespec-flow-plugin/data-model.md"; then assert_fail "Test G1.RF.15: data-model.md entity heading is stale"; else assert_pass "Test G1.RF.15: data-model.md updated"; fi
  rm -rf "$d"
}

test_g1_b11_first_call_has_no_absolute_path() {
  local tmpdir out; tmpdir=$(mktemp -d); trap "rm -rf $tmpdir" RETURN
  local repo="$tmpdir/repo"
  t12_git_init "$repo"
  printf '# readme\n' > "$repo/README.md"; git -C "$repo" add README.md; git -C "$repo" commit -qm base
  local prior; prior=$(git -C "$repo" rev-parse HEAD:README.md)
  mkdir -p "$tmpdir/outside/feat" "$repo/specs"
  printf '# spec v1\n' > "$tmpdir/outside/feat/spec.md"
  ln -s "$tmpdir/outside/feat" "$repo/specs/001-x"
  t12_write_record "$tmpdir/rec.md" "$prior"
  out=$(cd "$repo" && "$FLOW_NEXT_REAL" specs/001-x ../rec.md --measure-rerun 2>/dev/null)
  case "$out" in "NEXT specify | WHY go-back-unmeasured proceeds with re-run target stage | SAY auto-decision: go-back-unmeasured = re-run target stage (spec.md unreadable at HEAD) | THEN append "*) assert_pass "Test G1.RF.16: the first call for a symlinked-outside feature dir names no absolute path" ;; *) assert_fail "Test G1.RF.16: $out" ;; esac
  case "$out" in *"$tmpdir"*) assert_fail "Test G1.RF.16b: an absolute path leaked: $out" ;; *) assert_pass "Test G1.RF.16b: no absolute path on the first call" ;; esac
}

test_g1_rerun_set_proceeds_with_the_recommended_set
test_g1_tasks_rerun_after_build_still_asks
test_g1_review_fixes
test_g1_review_fix_docs_and_lint
test_g1_b11_first_call_has_no_absolute_path
test_g1_fail_closed_guards
test_g1_late_plan_guards
test_g1_checklist_rerun_set
test_g1_unmeasured_variants
test_g1_unresolvable_repo_root
test_g1_unreadable_record_asks_in_every_converted_mode
test_g1_late_plan_baseline_is_skipped_with_a_note
test_g1_start_point_probe_and_registry
test_g1_registry_and_docs
echo ""

# ============================================================
# 0.7.0 Task 4: Group 2 stops retry once, then ask (#17 open tasks, #27 failed gate, #20 CRITICAL analyze).
# Each re-runs its owning stage once with an `auto-decision:` token and a reversal hint, and asks when the problem
# remains. None ever proceeds past a failure; an unreadable plan, an unreadable record or a damaged row asks.
# ============================================================
G2_HINT_OPEN='(reverse: say stop or leave open with reason and the re-run is skipped)'
G2_HINT_GATE='(reverse: say edit plan or stop and the bridge re-run is skipped)'
G2_HINT_CRIT='(reverse: say proceed with reason or stop, and git revert the fix commit)'
G2_ROWS_RECONCILE='| build | done | | |
| reconcile | running | | |'
G2_OPEN_TOKEN="auto-decision: open-tasks = re-run the open tasks once (tasks still open after the build: $T39_OPEN_SET)"
G2_OPEN_ASK_PREFIX="ASK tasks cited by the plan but still open: $T39_OPEN_SET — re-run the open tasks | leave open with reason | stop?"

g2_no_cfg() { ORCHKIT_CONFIG='' t39_run "$@"; }

test_g2_open_tasks_retry_once() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN
  t39_make_repo "$d/a" "$G2_ROWS_RECONCILE" || { assert_fail "Test G2.17.0: fixture"; return; }
  g2_no_cfg "$d/a" --reconcile-check
  assert_exit_code "$t39_rc" "0" "Test G2.17.1: the first open-tasks stop exits 0"
  assert_stdout_exact "$t39_out" "NEXT bridge | WHY open-tasks proceeds with re-run the open tasks once $G2_HINT_OPEN | SAY $G2_OPEN_TOKEN | THEN append \`$G2_OPEN_TOKEN\` to the reconcile row Note" "Test G2.17.2: the first occurrence re-runs the open tasks once, logs the token and says how to reverse it"
  assert_stdout_exact "$(printf '%s\n' "$t39_out" | wc -l | tr -d ' ')" "1" "Test G2.17.2b: exactly one stdout line"
  # Second occurrence: the token is on the reconcile row, the problem remains -> the question, never a proceed.
  t39_make_repo "$d/b" "| build | done | | |
| reconcile | running | $G2_OPEN_TOKEN | |" || { assert_fail "Test G2.17.0: fixture"; return; }
  g2_no_cfg "$d/b" --reconcile-check
  assert_exit_code "$t39_rc" "0" "Test G2.17.3: the second open-tasks stop exits 0"
  assert_stdout_exact "$t39_out" "$G2_OPEN_ASK_PREFIX" "Test G2.17.4: the second occurrence asks (re-run | leave open with reason | stop)"
  case "$t39_out" in *"NEXT "*) assert_fail "Test G2.17.4b: the second occurrence printed a NEXT" ;; *) assert_pass "Test G2.17.4b: no NEXT (never finish) with tasks still open" ;; esac
  # The token of another stop on the row does not count as this stop's retry.
  t39_make_repo "$d/c" "| build | done | | |
| reconcile | running | auto-decision: late-plan-baseline = skip the beyond-checkbox comparison (x) | |" || { assert_fail "Test G2.17.0: fixture"; return; }
  g2_no_cfg "$d/c" --reconcile-check
  case "$t39_out" in "NEXT bridge | WHY open-tasks proceeds with "*) assert_pass "Test G2.17.5: another stop's token on the row does not block the retry" ;; *) assert_fail "Test G2.17.5: $t39_out" ;; esac
  # Two invocations on the same record agree.
  g2_no_cfg "$d/a" --reconcile-check; local again="$t39_out"
  g2_no_cfg "$d/a" --reconcile-check
  assert_stdout_exact "$t39_out" "$again" "Test G2.17.6: two invocations against the same record agree"
  # Nothing is written or committed by the retry.
  assert_stdout_empty "$(git -C "$d/a" status --porcelain)" "Test G2.17.7: the retry writes nothing"
}

test_g2_open_tasks_fail_closed() {
  local d out; d=$(mktemp -d); trap "rm -rf $d" RETURN
  # No reconcile row to log on: ask.
  t39_make_repo "$d/a" "| build | done | | |" || { assert_fail "Test G2.17.F0: fixture"; return; }
  g2_no_cfg "$d/a" --reconcile-check
  assert_stdout_exact "$t39_out" "$G2_OPEN_ASK_PREFIX" "Test G2.17.F1: a record with no reconcile row asks"
  # A damaged row elsewhere: ask, no token, the malformed row is not hidden.
  t39_make_repo "$d/b" "| build | flying | | |
| reconcile | running | | |" || { assert_fail "Test G2.17.F0: fixture"; return; }
  g2_no_cfg "$d/b" --reconcile-check
  case "$t39_out" in "$G2_OPEN_ASK_PREFIX"*) assert_pass "Test G2.17.F2: a damaged row asks, never retries" ;; *) assert_fail "Test G2.17.F2: $t39_out" ;; esac
  case "$t39_out" in *"auto-decision:"*) assert_fail "Test G2.17.F2b: a token on a damaged record" ;; *) assert_pass "Test G2.17.F2b: no token on a damaged record" ;; esac
  # A duplicate reconcile row: ask.
  t39_make_repo "$d/c" "| build | done | | |
| reconcile | running | | |
| reconcile | pending | | |" || { assert_fail "Test G2.17.F0: fixture"; return; }
  g2_no_cfg "$d/c" --reconcile-check
  assert_stdout_exact "$t39_out" "$G2_OPEN_ASK_PREFIX" "Test G2.17.F3: a duplicate reconcile row asks"
  # An unreadable flow record: the every-mode ask.
  printf -- '---\nstatus: [unterminated\n---\n' > "$d/a/flow-record.md"
  g2_no_cfg "$d/a" --reconcile-check
  case "$t39_out" in "ASK flow record unreadable:"*) assert_pass "Test G2.17.F4: an unreadable record asks" ;; *) assert_fail "Test G2.17.F4: $t39_out" ;; esac
  # An unreadable stop registry (the retry's guard cannot be read): ask.
  t39_make_repo "$d/e" "$G2_ROWS_RECONCILE" || { assert_fail "Test G2.17.F0: fixture"; return; }
  mkdir -p "$d/p/skills/flow/scripts" "$d/p/reference"
  cp "$FLOW_NEXT_REAL" "$d/p/skills/flow/scripts/flow-next"
  out=$(cd "$d/e" && ORCHKIT_CONFIG='' "$d/p/skills/flow/scripts/flow-next" "$T39_FEATURE_REL" flow-record.md --reconcile-check 2>/dev/null) || true
  assert_stdout_exact "$out" "$G2_OPEN_ASK_PREFIX" "Test G2.17.F5: with no stop registry the open-tasks stop asks"
  cp "$AD_AUTONOMY_MD" "$d/p/reference/autonomy.md"
  out=$(cd "$d/e" && ORCHKIT_CONFIG='' "$d/p/skills/flow/scripts/flow-next" "$T39_FEATURE_REL" flow-record.md --reconcile-check 2>/dev/null) || true
  case "$out" in "NEXT bridge | "*) assert_pass "Test G2.17.F5b: control, the same copy with the registry present retries" ;; *) assert_fail "Test G2.17.F5b: $out" ;; esac
  # Late plan baseline plus open tasks: asked, the two decisions are never combined (Test G1.19.6).
}

test_g2_open_tasks_budget() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN
  t39_make_repo "$d/a" "$G2_ROWS_RECONCILE" || { assert_fail "Test G2.17.B0: fixture"; return; }
  # No dollar total asks (operator, 2026-12-22): a set budget is a note in the logged reason, never a question.
  printf '[approvals]\nbudget_usd = 25\n' > "$d/budget.toml"
  ORCHKIT_CONFIG="$d/budget.toml" t39_run "$d/a" --reconcile-check
  assert_exit_code "$t39_rc" "0" "Test G2.17.B1: a set budget exits 0"
  case "$t39_out" in "NEXT bridge | WHY open-tasks proceeds with "*"budget_usd is set and stops nothing"*) assert_pass "Test G2.17.B2: with budget_usd set the retry runs and the budget is noted" ;; *) assert_fail "Test G2.17.B2: $t39_out" ;; esac
  case "$t39_out" in "ASK "*) assert_fail "Test G2.17.B2b: a budget made it ask: $t39_out" ;; *) assert_pass "Test G2.17.B2b: no question with a budget set" ;; esac
  case "$t39_out" in *"$d"*) assert_fail "Test G2.17.B2c: an absolute path leaked: $t39_out" ;; *) assert_pass "Test G2.17.B2c: no absolute path" ;; esac
  # A config without the key, or with the key only in a comment, is no budget: no note.
  printf '[approvals]\n# budget_usd = 25   (commented out)\n  # budget_usd = 3\n' > "$d/commented.toml"
  ORCHKIT_CONFIG="$d/commented.toml" t39_run "$d/a" --reconcile-check
  case "$t39_out" in *budget_usd*) assert_fail "Test G2.17.B4: a commented-out budget_usd was noted: $t39_out" ;; "NEXT bridge | WHY open-tasks proceeds with "*) assert_pass "Test G2.17.B4: a commented-out budget_usd is no budget" ;; *) assert_fail "Test G2.17.B4: $t39_out" ;; esac
  # A missing config file could only hide a budget, which stops nothing: the retry runs.
  ORCHKIT_CONFIG="$d/missing.toml" t39_run "$d/a" --reconcile-check
  case "$t39_out" in "NEXT bridge | WHY open-tasks proceeds with "*) assert_pass "Test G2.17.B5: a configured file that is missing does not ask" ;; *) assert_fail "Test G2.17.B5: $t39_out" ;; esac
}

G2_GATE_TOKEN='auto-decision: gate-failed = re-run the bridge once (gate failed with K=1, missing: T002, extra: none)'
G2_GATE_ASK="ASK Sliceability and Coverage Gate failed: re-run bridge | edit plan | proceed anyway | stop? | WHY K=1; missing: T002; extra: none"
G2_GATE_NE_PREFIX="ASK Sliceability and Coverage Gate not evaluated: re-run bridge | edit plan | proceed anyway | stop? | WHY"

test_g2_gate_retry_once() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN
  t27_gate_fixture "$d" "$T27_TASKS_FULL" "$T27_PLAN_MISSING_T002"
  t27_run "$T27_REPO"
  assert_exit_code "$t27_rc" "0" "Test G2.27.1: the first gate failure exits 0"
  assert_stdout_exact "$t27_out" "NEXT bridge | WHY gate-failed proceeds with re-run the bridge once $G2_HINT_GATE | SAY $G2_GATE_TOKEN | THEN append \`$G2_GATE_TOKEN\` to the bridge row Note" "Test G2.27.2: the first failure re-runs the bridge once with the missing and extra IDs, the token and the reversal"
  case "$t27_out" in "NEXT build"*) assert_fail "Test G2.27.2b: a failed gate printed NEXT build" ;; *) assert_pass "Test G2.27.2b: a failed gate is not followed by NEXT build" ;; esac
  # Second occurrence: the bridge row carries the token, the gate fails again -> the ask, byte for byte.
  local T27_ROWS_BRIDGE_DONE="| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| bridge | done | plan-accepted; $G2_GATE_TOKEN | |
| build | pending | | |"
  t27_write_gate_record "$T27_RECORD" "specs/027-example/"
  t27_run "$T27_REPO"
  assert_stdout_exact "$t27_out" "$G2_GATE_ASK" "Test G2.27.3: the second failure asks, never a second silent re-run"
  case "$t27_out" in *"NEXT "*) assert_fail "Test G2.27.3b: the second failure printed a NEXT" ;; *) assert_pass "Test G2.27.3b: no NEXT on the second failure" ;; esac
  # Extra IDs travel in the token too.
  printf '%s\n' "$T27_PLAN_FULL" > "$T27_FEATURE_DIR/027-example-sdd-plan.md"
  printf '\n## Task 3: Third (T003)\nBody.\n' >> "$T27_FEATURE_DIR/027-example-sdd-plan.md"
  T27_ROWS_BRIDGE_DONE="| bridge | done | plan-accepted | |
| build | pending | | |"
  t27_write_gate_record "$T27_RECORD" "specs/027-example/"
  t27_run "$T27_REPO"
  case "$t27_out" in *"(gate failed with K=3, missing: none, extra: T003)"*) assert_pass "Test G2.27.4: the token names the extra ID" ;; *) assert_fail "Test G2.27.4: $t27_out" ;; esac
  # A passing gate is unchanged and a re-run that fixes the plan proceeds as before.
  printf '%s\n' "$T27_PLAN_FULL" > "$T27_FEATURE_DIR/027-example-sdd-plan.md"
  t27_run "$T27_REPO"
  assert_stdout_exact "$t27_out" "NEXT build | WHY Sliceability and Coverage Gate passed (K=2)" "Test G2.27.5: a passing gate is unchanged"
}

test_g2_gate_fail_closed() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN
  # Not evaluated: an unreadable plan, an unreadable tasks.md and a tasks.md with no task lines each ask, never retry.
  t27_gate_fixture "$d/p" "$T27_TASKS_FULL" "$T27_PLAN_FULL"
  rm -f "$T27_FEATURE_DIR/027-example-sdd-plan.md"
  t27_run "$T27_REPO"
  assert_stdout_exact "$t27_out" "$G2_GATE_NE_PREFIX not evaluated: unreadable specs/027-example/027-example-sdd-plan.md" "Test G2.27.F1: an unreadable plan asks under its own prefix"
  t27_gate_fixture "$d/t" "$T27_TASKS_FULL" "$T27_PLAN_FULL"
  rm -f "$T27_FEATURE_DIR/tasks.md"
  t27_run "$T27_REPO"
  assert_stdout_exact "$t27_out" "$G2_GATE_NE_PREFIX not evaluated: unreadable specs/027-example/tasks.md" "Test G2.27.F2: an unreadable tasks.md asks"
  t27_gate_fixture "$d/n" "# Tasks (none yet)" "$T27_PLAN_FULL"
  t27_run "$T27_REPO"
  assert_stdout_exact "$t27_out" "$G2_GATE_NE_PREFIX not evaluated: no task lines in specs/027-example/tasks.md" "Test G2.27.F3: a tasks.md with no task lines asks"
  case "$t27_out" in *"auto-decision:"*|"NEXT "*) assert_fail "Test G2.27.F3b: a not-evaluated gate produced a token or a NEXT" ;; *) assert_pass "Test G2.27.F3b: a not-evaluated gate produces no token and no NEXT" ;; esac
  # A damaged row (invalid Status) asks with the failed prefix, no token.
  t27_gate_fixture "$d/m" "$T27_TASKS_FULL" "$T27_PLAN_MISSING_T002"
  local T27_ROWS_BRIDGE_DONE="| specify | flying | | |
| bridge | done | plan-accepted | |
| build | pending | | |"
  t27_write_gate_record "$T27_RECORD" "specs/027-example/"
  t27_run "$T27_REPO"
  case "$t27_out" in "$G2_GATE_ASK"*) assert_pass "Test G2.27.F4: a damaged row asks instead of re-running the bridge" ;; *) assert_fail "Test G2.27.F4: $t27_out" ;; esac
  case "$t27_out" in *"auto-decision:"*) assert_fail "Test G2.27.F4b: a token on a damaged record" ;; *) assert_pass "Test G2.27.F4b: no token on a damaged record" ;; esac
  # A duplicate bridge row asks.
  T27_ROWS_BRIDGE_DONE="| bridge | done | plan-accepted | |
| bridge | done | | |
| build | pending | | |"
  t27_write_gate_record "$T27_RECORD" "specs/027-example/"
  t27_run "$T27_REPO"
  case "$t27_out" in "$G2_GATE_ASK"*) assert_pass "Test G2.27.F5: a duplicate bridge row asks" ;; *) assert_fail "Test G2.27.F5: $t27_out" ;; esac
  # An unreadable record asks.
  printf -- '---\nstatus: [unterminated\n---\n' > "$T27_RECORD"
  t27_run "$T27_REPO"
  case "$t27_out" in "ASK flow record unreadable:"*) assert_pass "Test G2.27.F6: an unreadable record asks" ;; *) assert_fail "Test G2.27.F6: $t27_out" ;; esac
  # No stop registry: the failed gate asks.
  t27_gate_fixture "$d/r" "$T27_TASKS_FULL" "$T27_PLAN_MISSING_T002"
  mkdir -p "$d/pp/skills/flow/scripts" "$d/pp/reference"
  cp "$FLOW_NEXT_REAL" "$d/pp/skills/flow/scripts/flow-next"
  local out
  out=$(cd "$T27_REPO" && "$d/pp/skills/flow/scripts/flow-next" "$T27_FEATURE_DIR" "$T27_RECORD" 2>/dev/null) || true
  assert_stdout_exact "$out" "$G2_GATE_ASK" "Test G2.27.F7: with no stop registry the failed gate asks"
}

G2_ROWS_ANALYZE='| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| tasks | done | | |
| analyze | running | | |
| bridge | pending | | |
| build | pending | | |'

test_g2_critical_analyze_retry_once() {
  local d token; d=$(mktemp -d); trap "rm -rf $d" RETURN
  token='auto-decision: critical-analyze = fix (re-run the owning stage) once (CRITICAL finding C1 in spec.md)'
  t11_make_fixture "$d" "# placeholder" "$G2_ROWS_ANALYZE"
  ad_run critical-analyze analyze "fix (re-run the owning stage) once" "CRITICAL finding C1 in spec.md"
  assert_exit_code "$ad_rc" "0" "Test G2.20.1: the first CRITICAL finding exits 0"
  assert_stdout_exact "$ad_out" "NEXT analyze | WHY critical-analyze proceeds with fix (re-run the owning stage) once $G2_HINT_CRIT | SAY $token | THEN append \`$token\` to the analyze row Note" "Test G2.20.2: the first occurrence fixes once, logs the token and says how to reverse it"
  t11_make_fixture "$d" "# placeholder" "$(printf '%s\n' "$G2_ROWS_ANALYZE" | sed "s#^| analyze | running | | |#| analyze | running | $token | |#")"
  ad_run critical-analyze analyze "fix (re-run the owning stage) once" "CRITICAL finding C1 in spec.md"
  assert_exit_code "$ad_rc" "0" "Test G2.20.3: the second occurrence exits 0"
  case "$ad_out" in "ASK CRITICAL analyze finding remains after the one automatic fix: fix it another way | proceed with reason | stop? | WHY "*) assert_pass "Test G2.20.4: the finding remains -> the question (fix another way | proceed with reason | stop), never a proceed" ;; *) assert_fail "Test G2.20.4: $ad_out" ;; esac
  case "$ad_out" in "NEXT "*) assert_fail "Test G2.20.4b: the second occurrence printed a NEXT" ;; *) assert_pass "Test G2.20.4b: no NEXT on the second occurrence" ;; esac
  # Fail closed: a damaged record and an unreadable record ask; no token.
  t11_make_fixture "$d" "# placeholder" "$G2_ROWS_ANALYZE
| build | flying | | |"
  ad_run critical-analyze analyze "fix (re-run the owning stage) once" "CRITICAL finding C1 in spec.md"
  case "$ad_out" in "ASK auto-decision refused on a damaged record:"*) assert_pass "Test G2.20.5: a damaged record asks" ;; *) assert_fail "Test G2.20.5: $ad_out" ;; esac
  printf -- '---\nstatus: [unterminated\n---\n' > "$T11_RECORD"
  ad_run critical-analyze analyze "fix (re-run the owning stage) once" "CRITICAL finding C1 in spec.md"
  case "$ad_out" in "ASK flow record unreadable:"*) assert_pass "Test G2.20.6: an unreadable record asks" ;; *) assert_fail "Test G2.20.6: $ad_out" ;; esac
  # A reason that would split the token is a usage error, never a token.
  t11_make_fixture "$d" "# placeholder" "$G2_ROWS_ANALYZE"
  ad_run critical-analyze analyze "fix once" "C1; C2"
  assert_exit_code "$ad_rc" "2" "Test G2.20.7: a reason with '; ' is rejected"
  # Group 1 lines carry no reversal hint (their shapes are unchanged).
  ad_run start-point analyze analyze "artifacts present"
  case "$ad_out" in *"(reverse:"*) assert_fail "Test G2.20.8: a Group 1 line gained a reversal hint" ;; *) assert_pass "Test G2.20.8: a Group 1 line carries no reversal hint" ;; esac
}

test_g2_registry_split_and_docs() {
  local md rows id size sflat spec cli pair
  md=$(cat "$AD_AUTONOMY_MD")
  rows=$(ad_registry_rows "$AD_AUTONOMY_MD")
  case "$rows" in *"gate-failed@decision@Sliceability and Coverage Gate failed:@1@"*) assert_pass "Test G2.R.1: gate-failed is the one real-failure site" ;; *) assert_fail "Test G2.R.1: gate-failed row: $(printf '%s\n' "$rows" | grep '^gate-failed')" ;; esac
  case "$rows" in *"gate-not-evaluated@decision@Sliceability and Coverage Gate not evaluated:@3@"*) assert_pass "Test G2.R.2: gate-not-evaluated owns the three not-evaluated sites" ;; *) assert_fail "Test G2.R.2: gate-not-evaluated row: $(printf '%s\n' "$rows" | grep '^gate-not-evaluated')" ;; esac
  case "$rows" in *"critical-analyze@decision@CRITICAL analyze finding remains after the one automatic fix:@1@"*) assert_pass "Test G2.R.3: critical-analyze is registered with its own ask" ;; *) assert_fail "Test G2.R.3: critical-analyze row: $(printf '%s\n' "$rows" | grep '^critical-analyze')" ;; esac
  for id in open-tasks gate-failed critical-analyze; do
    case "$md" in *"| $id |"*"Task 4: retry once"*) assert_pass "Test G2.R.4: $id is a Task 4 retry in the registry" ;; *) assert_fail "Test G2.R.4: $id is not a Task 4 retry" ;; esac
  done
  case "$md" in *"| gate-not-evaluated |"*"fail closed"*) assert_pass "Test G2.R.5: gate-not-evaluated is documented as fail closed" ;; *) assert_fail "Test G2.R.5: gate-not-evaluated not documented as fail closed" ;; esac
  case "$md" in *"## Group 2 retries"*"budget_usd"*"never makes it ask"*"committed before"*) assert_pass "Test G2.R.6: autonomy.md documents the budget bound and the commit-before-measure rule" ;; *) assert_fail "Test G2.R.6: autonomy.md lacks the Group 2 section" ;; esac
  size=$(wc -c < "$AD_SKILL_MD" | tr -d ' ')
  if [ "$size" -le 19532 ]; then assert_pass "Test G2.R.7: SKILL.md is $size B, no larger than the 19,532 B it was before Task 4"; else assert_fail "Test G2.R.7: SKILL.md grew to $size B"; fi
  sflat=$(tr '\n' ' ' < "$AD_SKILL_MD" | tr -s ' ')
  sflat=$(tr '\n' ' ' < "$REPO_ROOT/plugins/supespec/skills/flow/seams.md" | tr -s ' ')
  case "$sflat" in *"--auto-decision critical-analyze"*"commit the owning stage's output before analyze runs again"*) assert_pass "Test G2.R.8: seams.md names the critical-analyze probe and the commit" ;; *) assert_fail "Test G2.R.8: SKILL.md lacks the critical-analyze probe" ;; esac
  spec=$(tr '\n' ' ' < "$REPO_ROOT/specs/009-supespec-flow-plugin/spec.md" | tr -s ' ')
  local frline
  for pair in FR-016:critical-analyze FR-029:gate-failed FR-030:gate-failed FR-034:open-tasks FR-074:budget_usd FR-074:critical-analyze; do
    id="${pair%%:*}"
    frline=$(grep -F -- "(${id})**:" "$REPO_ROOT/specs/009-supespec-flow-plugin/spec.md" | head -1)
    case "$frline" in *"${pair#*:}"*"auto-decision"*|*"auto-decision"*"${pair#*:}"*) assert_pass "Test G2.R.9: spec.md $id names ${pair#*:} with its auto-decision" ;; *) assert_fail "Test G2.R.9: spec.md $id lacks ${pair#*:}" ;; esac
  done
  case "$spec" in *"Q: Should open tasks after the build"*"never auto-proceeds"*) assert_pass "Test G2.R.9b: spec.md records the Group 2 clarification" ;; *) assert_fail "Test G2.R.9b: no Group 2 clarification" ;; esac
  cli=$(tr '\n' ' ' < "$REPO_ROOT/specs/009-supespec-flow-plugin/contracts/flow-next-cli.md" | tr -s ' ')
  for id in open-tasks gate-failed critical-analyze gate-not-evaluated budget_usd; do
    case "$cli" in *"$id"*) assert_pass "Test G2.R.10: the CLI contract names $id" ;; *) assert_fail "Test G2.R.10: the CLI contract lacks $id" ;; esac
  done
  case "$(tr '\n' ' ' < "$REPO_ROOT/plugins/supespec/skills/flow/bridge.md" | tr -s ' ')" in *"Sliceability and Coverage Gate not evaluated:"*"re-run once"*) assert_pass "Test G2.R.11: bridge.md names the not-evaluated ask and the one retry" ;; *) assert_fail "Test G2.R.11: bridge.md not updated" ;; esac
}

test_g2_open_tasks_retry_once
test_g2_open_tasks_fail_closed
test_g2_open_tasks_budget
test_g2_gate_retry_once
test_g2_gate_fail_closed
test_g2_critical_analyze_retry_once
test_g2_registry_split_and_docs

# ============================================================
# 0.7.0 Task 5: the route question is asked inside the brainstorm (never as a stop after it), the size-and-risk rule,
# and the Group 3 stops: #29 no pending stage prints the record summary (every row) and ends (END), #36 reject, #37 spec gap.
# ============================================================
t5_run() {
  t5_rc=0
  t5_out=$("$FLOW_NEXT_REAL" "$T11_FEATURE_DIR" "$T11_RECORD" 2>"$T11_FEATURE_DIR/t5-stderr") || t5_rc=$?
  t5_err=$(cat "$T11_FEATURE_DIR/t5-stderr")
}

# Rows of a Full flow at the seam: brainstorm done with Note $1, specify pending, $2 = extra first row (optional).
t5_s1_rows() {
  printf '%s\n' "| isolate | done | | |" "| brainstorm | done | $1 | |" "| specify | pending | | |" "| clarify | pending | | |" "| plan | pending | | |"
}

T5_S1_ASK_PREFIX="ASK continue with Spec Kit specify or another path? | WHY Brainstorm-to-Specify Seam (S1): brainstorm complete, specify next"

test_t5_route_answered_in_brainstorm_proceeds() {
  local d
  d=$(mktemp -d)
  t11_make_fixture "$d" "# placeholder" "$(t5_s1_rows 'model-guidance: shown; route: specify')"
  t5_run
  if [ "$t5_rc" = 0 ] && [ "$t5_out" = "NEXT specify | WHY this stage needs to run" ]; then assert_pass "Test T5.1: a route answered in the brainstorm goes straight to NEXT specify, no ASK after the brainstorm"
  else assert_fail "Test T5.1: rc=$t5_rc out=$t5_out"; fi
  # Not yet shown: the design-point guidance rides the NEXT as an inline SAY (never an ASK).
  t11_make_fixture "$d" "# placeholder" "$(t5_s1_rows 'route: specify')"
  t5_run
  case "$t5_out" in "NEXT specify | WHY this stage needs to run | SAY model-guidance: "*" | THEN append \`model-guidance: shown\` to the specify row Note") assert_pass "Test T5.1b: the design-point guidance rides the NEXT as a SAY" ;; *) assert_fail "Test T5.1b: $t5_out" ;; esac
  # A constitution row between brainstorm and specify: NEXT constitution (the route was already answered).
  t11_make_fixture "$d" "# placeholder" "| isolate | done | | |
| brainstorm | done | route: specify | |
| constitution | pending | | |
| specify | pending | | |"
  t5_run
  case "$t5_out" in "NEXT constitution | WHY this stage needs to run"*) assert_pass "Test T5.1c: route answered, constitution pending -> NEXT constitution" ;; *) assert_fail "Test T5.1c: $t5_out" ;; esac
  # Spec to Build flow: the same rule (isolate absent).
  t11_make_fixture "$d" "# placeholder" "| brainstorm | done | route: specify | |
| specify | pending | | |"
  t5_run
  case "$t5_out" in "NEXT specify | "*) assert_pass "Test T5.1d: route answered, flow with no isolate row -> NEXT specify" ;; *) assert_fail "Test T5.1d: $t5_out" ;; esac
  # The token sits among other Note tokens, joined with '; '.
  t11_make_fixture "$d" "# placeholder" "$(t5_s1_rows 'model-guidance: shown; route: specify; auto-decision: x = y (z)')"
  t5_run
  case "$t5_out" in "NEXT specify | "*) assert_pass "Test T5.1e: the route token among other Note tokens counts" ;; *) assert_fail "Test T5.1e: $t5_out" ;; esac
  # F1: the Note parts are trimmed before the key match (a hand-written Note may carry spaces around '; ').
  for note in 'route: specify ; model-guidance: shown' 'model-guidance: shown;  route: specify' 'route: specify  ; auto-decision: x = y (z)'; do
    t11_make_fixture "$d" "# placeholder" "$(t5_s1_rows "$note")"
    t5_run
    case "$t5_out" in "NEXT specify | "*) assert_pass "Test T5.1f: '$note' is one route: specify token" ;; *) assert_fail "Test T5.1f: '$note' -> $t5_out" ;; esac
  done
  # F7: a brainstorm re-run. The row is running again with the old token on it: the stage is re-offered, not skipped.
  t11_make_fixture "$d" "# placeholder" "| isolate | done | | |
| brainstorm | running | route: specify | |
| specify | pending | | |"
  t5_run
  case "$t5_out" in "NEXT brainstorm | "*) assert_pass "Test T5.1g: a re-run brainstorm row (running, stale token) is re-offered as NEXT brainstorm" ;; *) assert_fail "Test T5.1g: $t5_out" ;; esac
  # The re-run's new answer appended beside a stale token is a repeated token: it asks, never trusts either.
  t11_make_fixture "$d" "# placeholder" "$(t5_s1_rows 'route: specify; route: writing-plans')"
  t5_run
  case "$t5_out" in "$T5_S1_ASK_PREFIX"*) assert_pass "Test T5.1h: a stale token beside a new answer asks (the skill replaces the old token)" ;; *) assert_fail "Test T5.1h: $t5_out" ;; esac
  rm -rf "$d"
}

test_t5_route_fails_closed_and_asks() {
  local d note
  d=$(mktemp -d)
  # No token (an old record, or the brainstorm skipped the question): the seam asks, as before.
  t11_make_fixture "$d" "# placeholder" "$(t5_s1_rows 'model-guidance: shown')"
  t5_run
  case "$t5_out" in "$T5_S1_ASK_PREFIX") assert_pass "Test T5.2: no route token -> the S1 ASK (fail closed)" ;; *) assert_fail "Test T5.2: $t5_out" ;; esac
  # A route that disagrees with the rows (writing-plans answered, specify still pending): ask, saying why.
  t11_make_fixture "$d" "# placeholder" "$(t5_s1_rows 'route: writing-plans')"
  t5_run
  case "$t5_out" in "$T5_S1_ASK_PREFIX; route recorded in the brainstorm (writing-plans) does not match the pending rows"*) assert_pass "Test T5.2b: route: writing-plans with specify pending asks and says why" ;; *) assert_fail "Test T5.2b: $t5_out" ;; esac
  # An unknown route value, an empty one, and two route tokens ask.
  for note in 'route: maybe' 'route:' 'route: specify; route: writing-plans' 'route: specify; route: specify'; do
    t11_make_fixture "$d" "# placeholder" "$(t5_s1_rows "$note")"
    t5_run
    case "$t5_out" in ASK\ continue\ with\ Spec\ Kit\ specify*) assert_pass "Test T5.2c: '$note' asks" ;; *) assert_fail "Test T5.2c: '$note' -> $t5_out" ;; esac
  done
  # An unknown value is plain damage, not a route the rows fail to follow: the WHY names no recorded route.
  t11_make_fixture "$d" "# placeholder" "$(t5_s1_rows 'route: maybe')"
  t5_run
  if [ "${t5_out%% | SAY *}" = "$T5_S1_ASK_PREFIX" ]; then assert_pass "Test T5.2e: an unknown route value asks with the plain S1 WHY"; else assert_fail "Test T5.2e: $t5_out"; fi
  # Look-alikes are not the token: another token that mentions it, a longer key, a value with a suffix.
  for note in 'auto-decision: x = y (route: specify)' 'xroute: specify' 'route: specify-all' 'myroute: specify'; do
    t11_make_fixture "$d" "# placeholder" "$(t5_s1_rows "$note")"
    t5_run
    case "$t5_out" in ASK\ continue\ with\ Spec\ Kit\ specify*) assert_pass "Test T5.2d: look-alike '$note' is not a route answer" ;; *) assert_fail "Test T5.2d: '$note' -> $t5_out" ;; esac
  done
  # A damaged record never takes the answered path: a malformed row, a duplicate brainstorm row.
  t11_make_fixture "$d" "# placeholder" "$(t5_s1_rows 'route: specify')
| checklist | donee | | |"
  t5_run
  case "$t5_out" in ASK\ continue\ with\ Spec\ Kit\ specify*"malformed row: checklist: invalid Status 'donee'"*) assert_pass "Test T5.3: a malformed row anywhere asks, even with the route answered" ;; *) assert_fail "Test T5.3: $t5_out" ;; esac
  t11_make_fixture "$d" "# placeholder" "$(t5_s1_rows 'route: specify')
| brainstorm | done | | |"
  t5_run
  case "$t5_out" in ASK\ continue\ with\ Spec\ Kit\ specify*) assert_pass "Test T5.3b: a duplicate brainstorm row asks (the row carrying the answer is ambiguous)" ;; *) assert_fail "Test T5.3b: $t5_out" ;; esac
  # Two brainstorm rows that both carry the token are still ambiguous (last-row-wins would hide the damage).
  t11_make_fixture "$d" "# placeholder" "$(t5_s1_rows 'route: specify')
| brainstorm | done | route: specify | |"
  t5_run
  case "$t5_out" in ASK\ continue\ with\ Spec\ Kit\ specify*) assert_pass "Test T5.3d: two brainstorm rows both carrying the route still ask" ;; *) assert_fail "Test T5.3d: $t5_out" ;; esac
  # A look-alike key next to the real token is not a second route token.
  t11_make_fixture "$d" "# placeholder" "$(t5_s1_rows 'route: specify; myroute: x')"
  t5_run
  case "$t5_out" in "NEXT specify | "*) assert_pass "Test T5.3e: a look-alike key beside one real route token does not count as a second token" ;; *) assert_fail "Test T5.3e: $t5_out" ;; esac
  # The answer is read from the brainstorm row only.
  t11_make_fixture "$d" "# placeholder" "| isolate | done | route: specify | |
| brainstorm | done | | |
| specify | pending | | |"
  t5_run
  case "$t5_out" in ASK\ continue\ with\ Spec\ Kit\ specify*) assert_pass "Test T5.3c: a route token on another row is not the brainstorm's answer" ;; *) assert_fail "Test T5.3c: $t5_out" ;; esac
  rm -rf "$d"
}

test_t5_no_pending_stage_prints_summary_and_ends() {
  local d rows
  d=$(mktemp -d)
  rows='| isolate | done | | |
| brainstorm | done | route: specify | |
| specify | done | | |
| clarify | skipped | auto: no [NEEDS CLARIFICATION] markers in spec.md | |
| plan | done | | |'
  t11_make_fixture "$d" "# placeholder" "$rows"
  t5_run
  if [ "$t5_rc" = 0 ] && [ "$(printf '%s\n' "$t5_out" | wc -l | tr -d ' ')" = 1 ] && [ -z "$t5_err" ]; then assert_pass "Test T5.4: no pending stage exits 0 with exactly one stdout line"
  else assert_fail "Test T5.4: rc=$t5_rc out=$t5_out err=$t5_err"; fi
  case "$t5_out" in "END record summary (5 rows): isolate=done, brainstorm=done, specify=done, clarify=skipped, plan=done | WHY no pending stage found; every row of the record is listed") assert_pass "Test T5.4b: the summary lists every row in table order" ;; *) assert_fail "Test T5.4b: $t5_out" ;; esac
  case "$t5_out" in *ASK*) assert_fail "Test T5.4c: the end of the record asks: $t5_out" ;; *) assert_pass "Test T5.4c: the end of the record asks nothing" ;; esac
  # Many rows: every one is listed, none dropped.
  rows=$(for st in isolate brainstorm constitution specify clarify plan checklist tasks analyze bridge build reconcile finish; do printf '| %s | done | | |\n' "$st"; done)
  t11_make_fixture "$d" "# placeholder" "$rows"
  t5_run
  case "$t5_out" in "END record summary (13 rows): isolate=done, brainstorm=done, constitution=done, specify=done, clarify=done, plan=done, checklist=done, tasks=done, analyze=done, bridge=done, build=done, reconcile=done, finish=done | "*) assert_pass "Test T5.4d: a 13-row record lists all 13 rows" ;; *) assert_fail "Test T5.4d: $t5_out" ;; esac
  rm -rf "$d"
}

test_t5_no_pending_stage_damaged_record_asks_with_every_row() {
  local d
  d=$(mktemp -d)
  # A row with a bad Status is excluded from the pending scan: the record must not look finished. It asks, listing every row.
  t11_make_fixture "$d" "# placeholder" "| isolate | done | | |
| brainstorm | done | | |
| specify | done | | |
| clarify | donee | | |
| plan | done | | |"
  t5_run
  case "$t5_out" in "ASK what is the next step? | WHY no pending stage found, but the record is damaged: isolate=done, brainstorm=done, specify=done, clarify=donee (invalid Status), plan=done; malformed row: clarify: invalid Status 'donee'") assert_pass "Test T5.5: a bad-Status row asks (fail closed) and the summary lists every row, the damaged one flagged" ;; *) assert_fail "Test T5.5: $t5_out" ;; esac
  case "$t5_out" in END*) assert_fail "Test T5.5b: a damaged record ended as finished" ;; *) assert_pass "Test T5.5b: a damaged record does not end as finished" ;; esac
  # A skipped row with no Note is malformed.
  t11_make_fixture "$d" "# placeholder" "| brainstorm | done | | |
| specify | skipped | | |
| plan | done | | |"
  t5_run
  case "$t5_out" in "ASK what is the next step? | WHY no pending stage found, but the record is damaged: brainstorm=done, specify=skipped (no Note), plan=done"*) assert_pass "Test T5.5c: a skipped row with no Note asks and is listed flagged" ;; *) assert_fail "Test T5.5c: $t5_out" ;; esac
  # A duplicate stage row.
  t11_make_fixture "$d" "# placeholder" "| brainstorm | done | | |
| specify | done | | |
| specify | done | | |"
  t5_run
  case "$t5_out" in "ASK what is the next step? | WHY no pending stage found, but the record is damaged: brainstorm=done, specify=done, specify=done (duplicate row)"*) assert_pass "Test T5.5d: a duplicate row asks and both rows are listed" ;; *) assert_fail "Test T5.5d: $t5_out" ;; esac
  # A row with no stage name.
  t11_make_fixture "$d" "# placeholder" "| brainstorm | done | | |
| | done | | |
| plan | done | | |"
  t5_run
  case "$t5_out" in "ASK what is the next step? | WHY no pending stage found, but the record is damaged: brainstorm=done, (no stage name)=done, plan=done"*) assert_pass "Test T5.5e: a row with no stage name asks and is listed" ;; *) assert_fail "Test T5.5e: $t5_out" ;; esac
  # A Stage Table with no rows cannot look finished.
  t11_make_fixture "$d" "# placeholder" ""
  t5_run
  case "$t5_out" in "ASK what is the next step? | WHY no pending stage found, but the record is damaged: no rows in the Stage Table"*) assert_pass "Test T5.5f: an empty Stage Table asks" ;; *) assert_fail "Test T5.5f: $t5_out" ;; esac
  # A stalled row is the next stage, never the end.
  t11_make_fixture "$d" "# placeholder" "| brainstorm | done | | |
| specify | stopped | | |"
  t5_run
  case "$t5_out" in "NEXT specify | "*) assert_pass "Test T5.5g: a stopped row is re-offered, not summarised" ;; *) assert_fail "Test T5.5g: $t5_out" ;; esac
  rm -rf "$d"
}

test_t5_docs_and_registry() {
  local md rows flat rec spec cli frline pair id before
  md=$(tr '\n' ' ' < "$AD_AUTONOMY_MD" | tr -s ' ')
  rows=$(ad_registry_rows "$AD_AUTONOMY_MD")
  case "$rows" in *"no-pending-stage@decision@what is the next step?@1@"*) assert_pass "Test T5.6: no-pending-stage keeps its one ASK (the damaged-record case)" ;; *) assert_fail "Test T5.6: $rows" ;; esac
  case "$md" in *"| no-pending-stage |"*"Task 5"*"END"*"every row"*"damaged"*) assert_pass "Test T5.6b: the registry row says END, every row, and the damaged-record ask" ;; *) assert_fail "Test T5.6b: no-pending-stage row not updated" ;; esac
  case "$md" in *"| specify-seam |"*"Task 5"*"route"*"brainstorm"*"route:"*) assert_pass "Test T5.6c: the specify-seam row says the route is asked in the brainstorm and recorded as route:" ;; *) assert_fail "Test T5.6c: specify-seam row not updated" ;; esac
  case "$md" in *"## Route recommendation"*"(Recommended)"*"short, simple"*"unsure"*"spec"*) assert_pass "Test T5.7: autonomy.md states the size-and-risk rule" ;; *) assert_fail "Test T5.7: size-and-risk rule missing" ;; esac
  for pair in "interface" "outward" "irreversible" "D36" "agree" "unsure" "authentication" "authorisation" "secrets" "payments" "permissions"; do
    case "$md" in *"## Route recommendation"*"$pair"*) assert_pass "Test T5.7b: the rule names the signal '$pair'" ;; *) assert_fail "Test T5.7b: no '$pair' signal" ;; esac
  done
  case "$md" in *"## Route recommendation"*"risky"*"spec route"*"Known limit"*"a skipped token brings the post-brainstorm ASK back"*"a lone stale token is trusted as"*) assert_pass "Test T5.7c: autonomy.md states the prose-only route question and its fail-safe as a known limit" ;; *) assert_fail "Test T5.7c: known limit missing" ;; esac
  case "$md" in *"the project's own D36 test, \`CLAUDE.md\`"*) assert_fail "Test T5.7d: the rule still cites CLAUDE.md for D36" ;; *) assert_pass "Test T5.7d: the rule carries the D36 test in its own words" ;; esac
  case "$md" in *"## Group 3 stops"*"#29"*"#37"*"#36"*) assert_pass "Test T5.8: autonomy.md documents Group 3 (#36, #37, #29)" ;; *) assert_fail "Test T5.8: Group 3 section missing" ;; esac
  # The rule is stated once: only autonomy.md carries its signals; SKILL.md and bridge.md point at it.
  for pair in "$AD_SKILL_MD" "$REPO_ROOT/plugins/supespec/skills/flow/bridge.md"; do
    if grep -q -F "D36" "$pair"; then assert_fail "Test T5.9: $(basename "$pair") restates the size-and-risk signals"; else assert_pass "Test T5.9: $(basename "$pair") does not restate the signals"; fi
  done
  flat=$(tr '\n' ' ' < "$AD_SKILL_MD" | tr -s ' ')
  case "$flat" in *"Brainstorm-to-Specify Seam (S1)"*"inside the brainstorm"*"at most 4"*"reference/autonomy.md"*"route: specify"*) assert_pass "Test T5.10: SKILL.md S1 asks the route inside the brainstorm, batched (at most 4), records route:, points at the rule" ;; *) assert_fail "Test T5.10: SKILL.md S1 not updated" ;; esac
  case "$flat" in *"an earlier mention is not an answer"*) assert_pass "Test T5.10b: SKILL.md keeps the earlier-mention rule" ;; *) assert_fail "Test T5.10b: earlier-mention rule lost" ;; esac
  case "$flat" in *"an \`END\` line: show it,"*) assert_pass "Test T5.10c: SKILL.md handles an END line" ;; *) assert_fail "Test T5.10c: SKILL.md does not handle END" ;; esac
  case "$flat" in *"replacing any earlier \`route:\` token"*) assert_pass "Test T5.10d: SKILL.md replaces an earlier route: token on a brainstorm re-run (F7)" ;; *) assert_fail "Test T5.10d: no replace rule" ;; esac
  case "$flat" in *'a failed run is not "no next step"'*"their choice, instead of retrying or stopping silently"*"a git repository with at least one commit (FR-041). If not: stop"*) assert_pass "Test T5.10e: SKILL.md keeps the failed-run, denied-call and git-repo clauses (F2)" ;; *) assert_fail "Test T5.10e: a trimmed clause is missing" ;; esac
  case "$(tr '\n' ' ' < "$REPO_ROOT/plugins/supespec/skills/flow/seams.md" | tr -s ' ')" in *"the first time a \`late-plan-baseline\` NEXT skips the comparison instead"*) assert_pass "Test T5.10f: seams.md S6 keeps the late-plan-baseline first-time clause (F2)" ;; *) assert_fail "Test T5.10f: late-plan-baseline clause missing" ;; esac
  case "$flat" in *"an \`END\` line: show it, ask nothing; a flow's own end lines still print"*) assert_pass "Test T5.10g: SKILL.md END line does not cancel a flow's own end lines (F3)" ;; *) assert_fail "Test T5.10g: END wording" ;; esac
  case "$flat" in *"End-of-plan: print how to build"*"no question"*) assert_pass "Test T5.10h: Plan Only ends by printing how to build, with no question" ;; *) assert_fail "Test T5.10h: Plan Only still ends on an offer" ;; esac
  case "$flat" in *"no build begins without an answer"*) assert_fail "Test T5.10i: the Plan Only build question is still there" ;; *) assert_pass "Test T5.10i: the Plan Only build question is gone" ;; esac
  before=$(wc -c < "$AD_SKILL_MD" | tr -d ' ')
  if [ "$before" -le 19528 ]; then assert_pass "Test T5.11: SKILL.md is $before B, no larger than the 19,528 B it was before Task 5"; else assert_fail "Test T5.11: SKILL.md grew to $before B"; fi
  flat=$(tr '\n' ' ' < "$REPO_ROOT/plugins/supespec/reference/handoff-contract.md" | tr -s ' ')
  case "$flat" in *'| `reject` |'*"return the task to the plan writer; ask the operator only when the fix needs a spec change"*) assert_pass "Test T5.12: handoff-contract.md sends a reject to the plan writer and asks only for a spec change (#36)" ;; *) assert_fail "Test T5.12: reject row not updated" ;; esac
  case "$flat" in *"ask the operator only when the fix needs a spec change; note the return in the report's Rulings line"*) assert_pass "Test T5.12c: a reject return is logged in the report's Rulings line (F5)" ;; *) assert_fail "Test T5.12c: no log line on reject" ;; esac
  case "$flat" in *"to the plan writer, or to the operator"*) assert_fail "Test T5.12b: the old reject wording remains" ;; *) assert_pass "Test T5.12b: the old reject wording is gone" ;; esac
  flat=$(tr '\n' ' ' < "$REPO_ROOT/plugins/supespec/skills/flow/bridge.md" | tr -s ' ')
  case "$flat" in *"Spec gap"*"settle it from the spec and the operator's objectives"*"each assumption"*"cost if wrong"*"planning-end message"*) assert_pass "Test T5.13: bridge.md settles a spec gap and lists each assumption with its cost in the planning-end message (#37)" ;; *) assert_fail "Test T5.13: bridge.md lacks the #37 rule" ;; esac
  case "$flat" in *"conflicts with a spec rule"*"ask"*) assert_pass "Test T5.13b: a conflict with a spec rule is still asked" ;; *) assert_fail "Test T5.13b: the conflict ask is missing" ;; esac
  flat=$(tr '\n' ' ' < "$REPO_ROOT/plugins/supespec/reference/planning-rules.md" | tr -s ' ')
  case "$flat" in *"ask the operator before writing"*) assert_fail "Test T5.13c: planning rule 5 still asks first" ;; *) assert_pass "Test T5.13c: planning rule 5 no longer asks first" ;; esac
  case "$flat" in *"Never change a spec rule"*"ask on conflict"*"bridge.md S3b"*) assert_pass "Test T5.13e: planning rule 5 still says a conflict is asked (F4)" ;; *) assert_fail "Test T5.13e: rule 5 lost the conflict ask" ;; esac
  case "$flat" in *"Never change a spec rule"*"bridge.md S3b"*) assert_pass "Test T5.13d: planning rule 5 keeps its pin phrase and points at bridge.md S3b" ;; *) assert_fail "Test T5.13d: rule 5 pointer missing" ;; esac
  spec=$(tr '\n' ' ' < "$REPO_ROOT/specs/009-supespec-flow-plugin/spec.md" | tr -s ' ')
  for pair in FR-023:"during the brainstorm" FR-024:"route:" FR-031:"assumption" FR-051:"END" FR-074:"specify-seam"; do
    id="${pair%%:*}"
    frline=$(grep -F -- "(${id})**:" "$REPO_ROOT/specs/009-supespec-flow-plugin/spec.md" | head -1)
    case "$frline" in *"${pair#*:}"*) assert_pass "Test T5.14: spec.md $id names '${pair#*:}'" ;; *) assert_fail "Test T5.14: spec.md $id lacks '${pair#*:}'" ;; esac
  done
  case "$spec" in *"Q: Should the flow ask the route after the brainstorm completes"*"size-and-risk"*) assert_pass "Test T5.14b: spec.md records the Group 3 clarification" ;; *) assert_fail "Test T5.14b: no Group 3 clarification" ;; esac
  cli=$(tr '\n' ' ' < "$REPO_ROOT/specs/009-supespec-flow-plugin/contracts/flow-next-cli.md" | tr -s ' ')
  for id in "route:" "END record summary" "record is damaged"; do
    case "$cli" in *"$id"*) assert_pass "Test T5.15: the CLI contract names '$id'" ;; *) assert_fail "Test T5.15: the CLI contract lacks '$id'" ;; esac
  done
  case "$(tr '\n' ' ' < "$AD_RECORD_MD" | tr -s ' ')" in *"a brainstorm re-run"*"removes the \`route:\` token"*) assert_pass "Test T5.16b: record.md says a brainstorm re-run removes the route: token (F7)" ;; *) assert_fail "Test T5.16b: no re-run rule in record.md" ;; esac
  if grep -F "| FR-023 |" "$REPO_ROOT/specs/009-supespec-flow-plugin/identifier-glossary.md" | grep -q -F "four-choice"; then assert_fail "Test T5.17: the glossary still calls FR-023 a four-choice question (F8)"; else assert_pass "Test T5.17: the glossary describes FR-023 as the in-brainstorm route question"; fi
  case "$(tr '\n' ' ' < "$REPO_ROOT/specs/009-supespec-flow-plugin/identifier-glossary.md" | tr -s ' ')" in *"FR-023"*"route question"*"brainstorm"*) assert_pass "Test T5.17b: glossary FR-023 names the route question in the brainstorm" ;; *) assert_fail "Test T5.17b: glossary FR-023 not updated" ;; esac
  case "$(tr '\n' ' ' < "$AD_RECORD_MD" | tr -s ' ')" in *'`route: specify`'*'`route: writing-plans`'*) assert_pass "Test T5.16: record.md defines the route: Note token" ;; *) assert_fail "Test T5.16: record.md lacks the route: token" ;; esac
}

test_t5_route_answered_in_brainstorm_proceeds
test_t5_route_fails_closed_and_asks
test_t5_no_pending_stage_prints_summary_and_ends
test_t5_no_pending_stage_damaged_record_asks_with_every_row
test_t5_docs_and_registry
echo ""

# ============================================================
# 0.7.0 Task 6: the opening question rounds (#6 specify init, #7 resume or new, #12 brainstorm run or skip,
# #13 the .specify/ commit in the worktree option, and the Opus allowance). `flow-next --opening` needs no feature
# directory or record. Operator rulings 2026-11-19 (minimise stops, never ask what the answer voids):
#   first call, no active record: flow, brainstorm, worktree, Opus (only if not set); with active records: resume or
#   new, plus Opus (only if neither the config nor every active record sets it). `--new` prints the new-flow call after a
#   "start a new flow" answer, `--init <flow>` the specify-init follow-up after the flow answer (only for a flow that
#   needs .specify/). Every call holds at most 4 questions; a later phase is named in a THEN line, so none is dropped.
# ============================================================
T6_SPECIFY_FREE_PATH="/usr/bin:/bin"

# t6_repo <dir> [specify-state]: a git repo with one commit; state none (default), committed or uncommitted.
t6_repo() {
  mkdir -p "$1"
  measure_rerun_git_init "$1"
  git -C "$1" commit -q --allow-empty -m init
  case "${2:-none}" in
    committed) mkdir -p "$1/.specify"; echo x > "$1/.specify/f"; git -C "$1" add .specify; git -C "$1" commit -q -m spec ;;
    uncommitted) mkdir -p "$1/.specify"; echo x > "$1/.specify/f" ;;
  esac
  mkdir -p "$1/bin"; printf '#!/bin/sh\nexit 0\n' > "$1/bin/specify"; chmod +x "$1/bin/specify"
}

# t6_rec <file> [isolate Note]: a flow record whose isolate row carries the given Note.
t6_rec() {
  printf -- '---\nstatus: active\nflow: Full\nisolation: worktree\nworktree_path: ""\nfeature_dir: pending\nstarted: 2026-11-19\nupdated: 2026-11-19\n---\n\n| Stage | Status | Note | Artifact |\n|-------|--------|------|----------|\n| isolate | done | %s | |\n| brainstorm | pending | | |\n' "${2:-}" > "$1"
}

# t6_run (env T6_PROGRESS_OPT_IN=1: do not pre-create .supespec/progress-declined; T6_CONFIG_OPT_IN=1: do not pre-create .supespec/orchkit-declined) <dir> <specify: yes|no> <config-file-or-empty> [flow-next args after --opening...]: sets t6_out, t6_err, t6_rc.
t6_run() {
  local dir="${1:-}" spec="$2" cfg="$3" p; shift 3
  # Task 12: an empty dir (a missing TMPDIR makes mktemp fail upstream) would write `.stderr` into the cwd; fail the call instead.
  [ -n "$dir" ] || { t6_out=""; t6_err="t6_run: empty directory argument"; t6_rc=99; return; }
  if [ "$spec" = yes ]; then p="$dir/bin:$T6_SPECIFY_FREE_PATH"; else p="$T6_SPECIFY_FREE_PATH"; fi
  # Progress snapshot Task 7: by default the repo has recorded a "no" to the progress page, so the T6.* output stays exact;
  # T6_PROGRESS_OPT_IN=1 leaves it out (the TP.* cases).
  [ -n "${T6_PROGRESS_OPT_IN:-}" ] || { mkdir -p "$dir/.supespec" && : > "$dir/.supespec/progress-declined"; }
  # 0.11.0 Task 6: the same for the orchkit config offer (its decline marker); T6_CONFIG_OPT_IN=1 leaves it out (the CO.* cases).
  [ -n "${T6_CONFIG_OPT_IN:-}" ] || { mkdir -p "$dir/.supespec" && : > "$dir/.supespec/orchkit-declined"; }
  t6_rc=0
  t6_out=$(cd "$dir" && PATH="$p" ORCHKIT_CONFIG="$cfg" "$FLOW_NEXT_REAL" --opening "$@" 2>"${dir}.stderr") || t6_rc=$?
  t6_err=$(cat "${dir}.stderr")
}

# t6_ids: the question ids of t6_out, space-joined, calls (OPENING headers) separated by ' / '.
t6_ids() {
  printf '%s\n' "$t6_out" | awk '
    /^OPENING / { if (n++) printf " / "; first = 1; next }
    /^ASK / {
      id = "?"
      if ($0 ~ /^ASK resume or start a new flow\?/) id = "resume"
      else if ($0 ~ /^ASK which flow\?/) id = "flow"
      else if ($0 ~ /^ASK run or skip the brainstorm\?/) id = "brainstorm"
      else if ($0 ~ /^ASK where should the flow work\?/) id = "worktree"
      else if ($0 ~ /^ASK Opus allowance:/) id = "opus"
      else if ($0 ~ /^ASK run specify init\?/) id = "init"
      else if ($0 ~ /^ASK keep an orchkit config/) id = "config"
      printf "%s%s", (first ? "" : " "), id; first = 0
    }
    END { printf "\n" }'
}
t6_then() { printf '%s\n' "$t6_out" | grep '^THEN ' || true; }

# 0.9.0 Task 3: the Opus allowance moved from the opening to the planning-end round. t6_round <dir> <config-file-or-empty> [record]:
# runs `--approval-round` on a plain plan (rp.md, made once) in <dir>, optionally with --record; sets t6_out, t6_err, t6_rc like t6_run.
# t6_oids prints `opus` when that output asks the allowance, nothing otherwise.
t6_round() {
  local dir="$1" cfg="$2" rec="${3:-}"
  [ -f "$dir/rp.md" ] || printf '# Plan\n\n### Task 1: Item\n\nAdd a parser.\n' > "$dir/rp.md"
  local args=(--approval-round rp.md); [ -z "$rec" ] || args+=(--record "$rec")
  t6_rc=0
  t6_out=$(cd "$dir" && ORCHKIT_CONFIG="$cfg" "$FLOW_NEXT_REAL" "${args[@]}" 2>"$dir.stderr") || t6_rc=$?
  t6_err=$(cat "$dir.stderr")
}
t6_oids() { if printf '%s\n' "$t6_out" | grep_drain '^ASK Opus allowance:'; then echo opus; else echo; fi; }

# Progress snapshot Task 7: the progress page question (TP.1-TP.6).
test_tp_progress_page_question() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN
  local line='THEN after these answers | flow-next --opening --progress prints the progress page question'
  t6_repo "$d/r"
  T6_PROGRESS_OPT_IN=1 t6_run "$d/r" yes ""
  assert_stdout_exact "$(printf '%s\n' "$t6_out" | grep -c '^ASK ')" "3" "Test TP.1a: the first round still prints its ASK lines unchanged"
  assert_stdout_exact "$(printf '%s\n' "$t6_out" | grep -cxF "$line")" "1" "Test TP.1: no page and no opt-out: the first round prints the progress THEN line"
  T6_PROGRESS_OPT_IN=1 t6_run "$d/r" yes "" --progress
  assert_stdout_exact "$(printf '%s\n' "$t6_out" | head -1 | cut -d'|' -f1-2)" "OPENING progress | 1 question(s) " "Test TP.2a: --progress prints a one-question header"
  assert_stdout_exact "$(printf '%s\n' "$t6_out" | grep -c '^ASK keep a progress page (progress.md) for this project? | yes, create progress.md (Recommended) | no, never ask again | WHY ')" "1" "Test TP.2b: one ASK with both answers"
  assert_stdout_exact "$(printf '%s\n' "$t6_out" | grep -cxF -e 'THEN if yes | orchkit progress init, then commit progress.md (before a new worktree is created)' -e 'THEN if no | create .supespec/progress-declined and commit it')" "2" "Test TP.2c: both THEN lines"
  : > "$d/r/progress.md"
  T6_PROGRESS_OPT_IN=1 t6_run "$d/r" yes ""
  assert_stdout_exact "$(printf '%s\n' "$t6_out" | grep -c 'progress')" "0" "Test TP.3a: a page exists: no progress THEN line"
  T6_PROGRESS_OPT_IN=1 t6_run "$d/r" yes "" --progress
  case "$t6_out" in "OPENING progress | 0 question(s) | nothing to ask: "*) assert_pass "Test TP.3: a page exists: 0 questions" ;; *) assert_fail "Test TP.3: $t6_out" ;; esac
  t6_repo "$d/o"; mkdir -p "$d/o/.supespec"; : > "$d/o/.supespec/progress-declined"
  T6_PROGRESS_OPT_IN=1 t6_run "$d/o" yes ""
  assert_stdout_exact "$(printf '%s\n' "$t6_out" | grep -c 'progress')" "0" "Test TP.4a: an opt-out file: no progress THEN line"
  T6_PROGRESS_OPT_IN=1 t6_run "$d/o" yes "" --progress
  case "$t6_out" in "OPENING progress | 0 question(s) | nothing to ask: "*) assert_pass "Test TP.4: an opt-out file: 0 questions" ;; *) assert_fail "Test TP.4: $t6_out" ;; esac
  t6_repo "$d/s"
  T6_PROGRESS_OPT_IN=1 t6_run "$d/s" no "" --flow "Superpowers Only"
  assert_stdout_exact "$(printf '%s\n' "$t6_out" | grep -cxF "$line")" "1" "Test TP.5: Superpowers Only, no .specify/ and no specify: still gets the progress THEN line"
  # TP.7 (F14): `[progress] page` names the page the opening looks for; a page there ends the question, an unset page does not.
  t6_repo "$d/p"; printf '[progress]\npage = "docs/PROGRESS.md"   # the page\n' > "$d/p.toml"
  T6_PROGRESS_OPT_IN=1 t6_run "$d/p" yes "$d/p.toml" --progress
  assert_stdout_exact "$(printf '%s\n' "$t6_out" | head -1 | cut -d'|' -f1-2)" "OPENING progress | 1 question(s) " "Test TP.7a: a configured page that does not exist: the question is asked"
  mkdir -p "$d/p/docs"; : > "$d/p/docs/PROGRESS.md"
  T6_PROGRESS_OPT_IN=1 t6_run "$d/p" yes "$d/p.toml" --progress
  case "$t6_out" in "OPENING progress | 0 question(s) | nothing to ask: "*) assert_pass "Test TP.7b: the configured page exists: 0 questions" ;; *) assert_fail "Test TP.7b: $t6_out" ;; esac
  printf '[progress]\npage = "../outside.md"\n' > "$d/p2.toml"; : > "$d/outside.md"; : > "$d/p/progress.md"
  T6_PROGRESS_OPT_IN=1 t6_run "$d/p" yes "$d/p2.toml" --progress
  case "$t6_out" in "OPENING progress | 0 question(s) | nothing to ask: "*) assert_pass "Test TP.7c: a page setting with '..' falls back to progress.md" ;; *) assert_fail "Test TP.7c: $t6_out" ;; esac
  t6_repo "$d/n"; t6_rec "$d/n/a.md" ""
  T6_PROGRESS_OPT_IN=1 t6_run "$d/n" yes "" --active a.md
  assert_stdout_exact "$(printf '%s\n' "$t6_out" | grep -c 'progress')" "0" "Test TP.6a: the resume round prints no flow question and no progress THEN line"
  T6_PROGRESS_OPT_IN=1 t6_run "$d/n" yes "" --new
  assert_stdout_exact "$(printf '%s\n' "$t6_out" | grep -cxF "$line")" "1" "Test TP.6: the --new round also prints the progress THEN line"
}

test_t6_fresh_repo_first_call() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN
  t6_repo "$d/r"
  printf '[approvals]\nopus_root_cause = 2\n' > "$d/set.toml"
  # A fresh repo with specify installed and no allowance fits one call of four: init is not in it (it follows the flow answer).
  t6_run "$d/r" yes ""
  assert_exit_code "$t6_rc" "0" "Test T6.1a: --opening exits 0 with no feature directory and no record"
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test T6.1: a fresh repo with specify asks flow, brainstorm, worktree in ONE call (init is not in round 1; the Opus allowance moved to the planning-end round)"
  assert_stdout_exact "$(printf '%s\n' "$t6_out" | grep -c '^OPENING ')" "1" "Test T6.1b: one call, one header"
  case "$(t6_then)" in *'--init "<chosen flow>"'*) assert_pass "Test T6.1c: a THEN line names the specify-init follow-up after the flow answer" ;; *) assert_fail "Test T6.1c: $t6_out" ;; esac
  t6_run "$d/r" yes "$d/set.toml"
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test T6.2: with the allowance preset the call is flow, brainstorm, worktree"
  t6_run "$d/r" no ""
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test T6.3: without specify on PATH the call is the same three"
  case "$(t6_then)" in *"--init"*) assert_fail "Test T6.3b: no init follow-up is named when specify is not on PATH: $t6_out" ;; *) assert_pass "Test T6.3b: no init follow-up is named when specify is not on PATH" ;; esac
  t6_repo "$d/has" committed
  t6_run "$d/has" yes ""
  case "$(t6_then)" in *"--init"*) assert_fail "Test T6.3c: no init follow-up when .specify/ exists: $t6_out" ;; *) assert_pass "Test T6.3c: no init follow-up when .specify/ exists" ;; esac
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test T6.3d: an existing .specify/ does not change the first call"
}

test_t6_init_follows_the_flow_answer() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN
  t6_repo "$d/r"
  local f
  for f in "Full" "Spec to Build" "Spec Kit Plan Only" "my preset"; do
    t6_run "$d/r" yes "" --init "$f"
    assert_stdout_exact "$(t6_ids)" "init" "Test T6.4: --init asks specify init for the flow '$f' (it needs .specify/)"
  done
  t6_run "$d/r" yes "" --init "Superpowers Only"
  assert_stdout_exact "$(t6_ids)" "" "Test T6.4b: Superpowers Only needs no .specify/: no init question"
  case "$t6_out" in "OPENING init follow-up | 0 question(s) | "*"does not apply"*) assert_pass "Test T6.4c: a follow-up with nothing to ask says so, exit 0" ;; *) assert_fail "Test T6.4c: $t6_out" ;; esac
  t6_run "$d/r" no "" --init "Full"
  assert_stdout_exact "$(t6_ids)" "" "Test T6.4d: no specify on PATH: no init question"
  t6_repo "$d/has" committed
  t6_run "$d/has" yes "" --init "Full"
  assert_stdout_exact "$(t6_ids)" "" "Test T6.4e: .specify/ already exists: no init question"
  t6_run "$d/r" yes "" --init "Full"
  case "$t6_out" in *"specify init --here --force --integration claude"*"merges into the existing directory"*"may overwrite"*"committed on the current branch first"*) assert_pass "Test T6.4f: the init question states the command, the merge, the possible overwrite and the worktree commit" ;; *) assert_fail "Test T6.4f: $t6_out" ;; esac
  t6_run "$d/r" yes "" --init
  assert_exit_code "$t6_rc" "2" "Test T6.4g: --init without a flow name is a usage error"
  t6_run "$d/r" yes "" --init Full --new
  assert_exit_code "$t6_rc" "2" "Test T6.4h: --init is exclusive with --new"
  t6_run "$d/r" yes "" --init Full --flow Full
  assert_exit_code "$t6_rc" "2" "Test T6.4i: --init takes no --flow"
}

test_t6_resume_asks_only_what_it_does_not_void() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN
  t6_repo "$d/r"; t6_rec "$d/r/a.md"; t6_rec "$d/r/b.md"
  printf '[approvals]\nopus_root_cause = 1\n' > "$d/set.toml"
  # No allowance anywhere: resume plus Opus in the first call, nothing the answer voids.
  t6_run "$d/r" yes "" --active a.md
  assert_stdout_exact "$(t6_ids)" "resume" "Test T6.5: a resume asks resume-or-new, not the flow, brainstorm, worktree or init (and no Opus allowance: it moved to the planning-end round)"
  case "$(t6_then)" in "THEN if the answer is start a new flow | flow-next --opening --new (with the same --flow flags)") assert_pass "Test T6.5b: the THEN line names the new-flow call" ;; *) assert_fail "Test T6.5b: $t6_out" ;; esac
  # The config sets it: resume only.
  t6_run "$d/r" yes "$d/set.toml" --active a.md
  assert_stdout_exact "$(t6_ids)" "resume" "Test T6.6: with the allowance in the config a resume asks only resume-or-new"
  case "$(t6_then)" in *"--opening --new"*"--opus-answered"*) assert_fail "Test T6.6b: --opus-answered although Opus was not asked: $t6_out" ;; *"--opening --new"*) assert_pass "Test T6.6b: the new-flow call is named without --opus-answered" ;; *) assert_fail "Test T6.6b: $t6_out" ;; esac
  # A recorded allowance on the resumed record suppresses the question (0 is an allowance: no Opus).
  local note
  for note in "opus-allowance: 2" "opus-allowance: 0" "route: specify; opus-allowance: 3" "opus-allowance: 4; model-guidance: shown"; do
    t6_rec "$d/r/a.md" "$note"
    t6_round "$d/r" "" a.md
    assert_stdout_exact "$(t6_oids)" "" "Test T6.7: a recorded '$note' suppresses the Opus question at the planning-end round"
  done
  # Not an allowance (asked): none, malformed (also a malformed token beside a good one; a repeated GOOD token is Task 7 M3), wrong row, empty.
  for note in "opus-allowance: none" "opus-allowance: abc" "opus-allowance: 2; opus-allowance: abc" "opus-allowance: -1" "opus-allowance:2x" ""; do
    t6_rec "$d/r/a.md" "$note"
    t6_round "$d/r" "" a.md
    assert_stdout_exact "$(t6_oids)" "opus" "Test T6.7b: '$note' is not a recorded allowance: the Opus question is asked"
  done
  t6_rec "$d/r/a.md"; sed -i 's/^| brainstorm | pending | |/| brainstorm | pending | opus-allowance: 2 |/' "$d/r/a.md"
  t6_round "$d/r" "" a.md
  assert_stdout_exact "$(t6_oids)" "opus" "Test T6.7c: the token only counts on the isolate row"
  t6_rec "$d/r/a.md" "opus-allowance: 2"; printf '| isolate | done | | |\n' >> "$d/r/a.md"
  t6_round "$d/r" "" a.md
  assert_stdout_exact "$(t6_oids)" "opus" "Test T6.7c2: a duplicated isolate row is a damaged record: the token is not trusted and Opus is asked"
  # Several records: suppressed only when every one records an allowance (which one is resumed is not known yet).
  t6_rec "$d/r/a.md" "opus-allowance: 2"; t6_rec "$d/r/b.md"
  t6_run "$d/r" yes "" --active a.md --active b.md
  assert_stdout_exact "$(t6_ids)" "resume" "Test T6.7d: two active records, one without an allowance: resume-or-new alone (the allowance is the round's)"
  t6_rec "$d/r/b.md" "opus-allowance: 1"
  t6_run "$d/r" yes "" --active a.md --active b.md
  assert_stdout_exact "$(t6_ids)" "resume" "Test T6.7e: two active records, both record an allowance: not asked"
  # The new-flow call after a "start a new flow" answer.
  t6_run "$d/r" yes "" --new
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test T6.8: --new asks flow, brainstorm and worktree"
  case "$(printf '%s\n' "$t6_out" | sed -n 1p)" in "OPENING new-flow round | 3 question(s) | "*) assert_pass "Test T6.8a: the --new call is the new-flow round and holds three questions" ;; *) assert_fail "Test T6.8a: $t6_out" ;; esac
  t6_run "$d/r" yes "" --new --opus-answered
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test T6.8b: --new --opus-answered is a no-op"
  t6_run "$d/r" yes "$d/set.toml" --new
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test T6.8c: --new with the allowance in the config does not ask Opus"
  case "$(t6_then)" in *"--init"*) assert_pass "Test T6.8d: the new-flow call names the init follow-up too" ;; *) assert_fail "Test T6.8d: $t6_out" ;; esac
  t6_run "$d/r" yes "" --opus-answered
  assert_exit_code "$t6_rc" "2" "Test T6.8e: --opus-answered without --new is a usage error"
  t6_run "$d/r" yes "" --new --active a.md
  assert_exit_code "$t6_rc" "2" "Test T6.8f: --new takes no --active (the answer was already new)"
  # Every call holds at most 4 questions and no question appears twice in one call, whatever the inputs.
  local act spec cfg mode ids bad=0
  for act in "" "--active a.md" "--active a.md --active b.md"; do for spec in yes no; do for cfg in "" "$d/set.toml"; do for mode in "" "--new" "--new --opus-answered" "--init Full"; do
    case "$act:$mode" in ?*:--*) continue ;; esac
    # shellcheck disable=SC2086
    t6_run "$d/r" "$spec" "$cfg" $act $mode
    printf '%s\n' "$t6_out" | awk '/^OPENING /{ n = 0; next } /^ASK /{ if (++n > 4) bad = 1 } END { exit bad }' || bad=1
    ids=$(t6_ids); [ "$(printf '%s\n' $ids | sort | uniq -d | wc -l)" = 0 ] || bad=1
  done; done; done; done
  assert_exit_code "$bad" "0" "Test T6.9: no call holds more than 4 questions or repeats one, over every input combination"
}

test_t6_opus_question_follows_the_config() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN
  t6_repo "$d/r"
  local cfg
  printf '[approvals]\nopus_root_cause = 2\n' > "$d/int.toml"
  printf '[approvals]\nopus_root_cause = 0   # no Opus\n' > "$d/zero.toml"
  printf '[approvals]\nopus_root_cause=3\n' > "$d/nospace.toml"
  printf '[approvals] # the section\nopus_root_cause = 3\n' > "$d/hdrcomment.toml"
  printf '[approvals]\r\nopus_root_cause = 3\r\n' > "$d/crlf.toml"
  printf '[approvals]\nopus_root_cause = 3\n[project]\nx = 1\n' > "$d/first.toml"
  printf '[approvals]\nopus_root_cause = "ask"\n' > "$d/ask.toml"
  printf '[approvals]\nopus_root_cause = "3"\n' > "$d/quoted.toml"
  printf '[approvals]\nopus_root_cause = none\n' > "$d/none.toml"
  printf '[approvals]\nbudget_usd = 5\n' > "$d/nokey.toml"
  printf '[approvals]\n# opus_root_cause = 3\n' > "$d/comment.toml"
  printf '[approvals]\nopus_root_cause = -1\n' > "$d/neg.toml"
  printf '[approvals]\nopus_root_cause = 2.5\n' > "$d/frac.toml"
  printf '[approvals]\nopus_root_cause = 0x10\n' > "$d/hex.toml"
  printf '[approvals]\nopus_root_cause = 1_000\n' > "$d/underscore.toml"
  printf '[approvals]\nopus_root_cause = { n = 3 }\n' > "$d/inline.toml"
  printf '[project]\nopus_root_cause = 3\n' > "$d/wrongsection.toml"
  printf '["approvals"]\nopus_root_cause = 3\n' > "$d/quotedtable.toml"
  printf 'approvals.opus_root_cause = 3\n' > "$d/dotted.toml"
  printf '[approvals]\nopus_root_cause = "ask"\nopus_root_cause = 3\n' > "$d/dup.toml"
  for cfg in int zero nospace hdrcomment crlf first; do
    t6_round "$d/r" "$d/$cfg.toml"
    assert_stdout_exact "$(t6_oids)" "" "Test T6.10: the Opus question is absent when the config sets an integer allowance ($cfg)"
  done
  # The limits of the line reader, each a fail-closed ask (orchkit's own loader stays the validator of the whole file).
  for cfg in ask quoted none nokey comment neg frac hex underscore inline wrongsection quotedtable dotted dup; do
    t6_round "$d/r" "$d/$cfg.toml"
    assert_stdout_exact "$(t6_oids)" "opus" "Test T6.11: the Opus question is asked when the config does not set an allowance the reader accepts ($cfg)"
  done
  t6_round "$d/r" "$d/missing.toml"
  assert_stdout_exact "$(t6_oids)" "opus" "Test T6.11b: a named config that does not exist asks the Opus question once, batched"
  t6_round "$d/r" ""
  assert_stdout_exact "$(t6_oids)" "opus" "Test T6.11c: no orchkit config at all asks the Opus question once, batched"
  # Unreadable: a directory, and a real file with mode 000 (fail closed, the WHY says so and names the file).
  mkdir -p "$d/dir.toml"
  t6_round "$d/r" "$d/dir.toml"
  assert_stdout_exact "$(t6_oids)" "opus" "Test T6.12: a directory as the config asks the Opus question (fail closed)"
  case "$t6_out" in *"could not be read (dir.toml)"*) assert_pass "Test T6.12b: the unreadable config is named by file name in the WHY" ;; *) assert_fail "Test T6.12b: $t6_out" ;; esac
  case "$(printf '%s\n' "$t6_out" | grep '^ASK ')" in *"$d"*) assert_fail "Test T6.12c: an absolute path leaked: $t6_out" ;; *) assert_pass "Test T6.12c: no absolute path printed in the question" ;; esac
  printf '[approvals]\nopus_root_cause = 3\n' > "$d/unread.toml"; chmod 000 "$d/unread.toml"
  if [ "$(id -u)" = 0 ] || [ -r "$d/unread.toml" ]; then
    assert_pass "Test T6.12d: (skipped, running as root) a mode-000 config cannot be made unreadable"
  else
    t6_round "$d/r" "$d/unread.toml"
    assert_stdout_exact "$(t6_oids)" "opus" "Test T6.12d: a mode-000 config file asks the Opus question (fail closed)"
    case "$t6_out" in *"could not be read (unread.toml), so no allowance can be assumed"*) assert_pass "Test T6.12e: the WHY of a mode-000 config says it could not be read, not that no integer is set" ;; *) assert_fail "Test T6.12e: $t6_out" ;; esac
    assert_stdout_exact "$t6_err" "" "Test T6.12f: an unreadable config leaves nothing on stderr (the reader never opens it)"
  fi
  chmod 600 "$d/unread.toml"
  # Discovery without ORCHKIT_CONFIG: .supespec/orchkit.toml from the working directory, then the legacy file, first found wins.
  mkdir -p "$d/r/.supespec"; printf '[approvals]\nopus_root_cause = 1\n' > "$d/r/.supespec/orchkit.toml"
  t6_round "$d/r" ""
  assert_stdout_exact "$(t6_oids)" "" "Test T6.13: .supespec/orchkit.toml found from the working directory sets the allowance"
  rm -rf "$d/r/.supespec"; printf '[approvals]\nopus_root_cause = 1\n' > "$d/r/.orchkit.toml"
  t6_round "$d/r" ""
  assert_stdout_exact "$(t6_oids)" "" "Test T6.13b: the legacy .orchkit.toml counts too"
  mkdir -p "$d/r/.supespec"; printf '[approvals]\nbudget_usd = 1\n' > "$d/r/.supespec/orchkit.toml"
  t6_round "$d/r" ""
  assert_stdout_exact "$(t6_oids)" "opus" "Test T6.13c: .supespec/orchkit.toml wins over the legacy file, as orchkit reads it"
  # The question: counts as digits, 0 means no Opus (not a "none" answer), each dispatch named when it happens.
  local line; line=$(printf '%s\n' "$t6_out" | grep '^ASK Opus allowance:')
  case "$line" in *"| 0 (no Opus: park the task and report) | up to 1 | up to 2 | up to 4 | WHY "*"each named when it happens"*"opus-allowance: <N>"*) assert_pass "Test T6.14: the Opus question offers 0 (no Opus), 1, 2, 4, each dispatch named when it happens, recorded as a digit" ;; *) assert_fail "Test T6.14: $line" ;; esac
}

test_t6_worktree_option_states_the_commit() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN
  printf '[approvals]\nopus_root_cause = 1\n' > "$d/set.toml"
  local line
  t6_repo "$d/u" uncommitted
  t6_run "$d/u" yes "$d/set.toml"
  line=$(printf '%s\n' "$t6_out" | grep '^ASK where should the flow work?')
  case "$line" in *"New worktree, committing .specify/ first (Recommended)"*"Current checkout"*) assert_pass "Test T6.15: an uncommitted .specify/ is stated in the worktree option's text" ;; *) assert_fail "Test T6.15: $line" ;; esac
  t6_repo "$d/c" committed
  t6_run "$d/c" yes "$d/set.toml"
  line=$(printf '%s\n' "$t6_out" | grep '^ASK where should the flow work?')
  case "$line" in *"committing"*) assert_fail "Test T6.15b: a committed .specify/ must not mention a commit: $line" ;; *"New worktree (Recommended)"*) assert_pass "Test T6.15b: a committed .specify/ needs no commit text" ;; *) assert_fail "Test T6.15b: $line" ;; esac
  t6_repo "$d/n"
  t6_run "$d/n" yes "$d/set.toml"
  line=$(printf '%s\n' "$t6_out" | grep '^ASK where should the flow work?')
  case "$line" in *"if you accept specify init, committing the new .specify/ first"*) assert_pass "Test T6.15c: with specify init possible later, the worktree option says the new .specify/ is committed first" ;; *) assert_fail "Test T6.15c: $line" ;; esac
  t6_run "$d/n" no "$d/set.toml"
  line=$(printf '%s\n' "$t6_out" | grep '^ASK where should the flow work?')
  case "$line" in *"committing"*|*".specify"*) assert_fail "Test T6.15d: no .specify/ and no init possible: no commit text: $line" ;; *) assert_pass "Test T6.15d: no .specify/ and no init possible: no commit text" ;; esac
  mkdir -p "$d/nogit/.specify" "$d/nogit/bin"; echo x > "$d/nogit/.specify/f"
  t6_run "$d/nogit" no "$d/set.toml"
  line=$(printf '%s\n' "$t6_out" | grep '^ASK where should the flow work?')
  case "$line" in *"New worktree, committing .specify/ first (Recommended)"*) assert_pass "Test T6.15e: an unreadable git state states the commit (fail closed)" ;; *) assert_fail "Test T6.15e: $line" ;; esac
}

test_t6_resume_flow_and_brainstorm_questions() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN
  printf '[approvals]\nopus_root_cause = 1\n' > "$d/set.toml"
  t6_repo "$d/r"; mkdir -p "$d/r/docs/supespec/flows"; t6_rec "$d/r/docs/supespec/flows/a.md"; t6_rec "$d/r/docs/supespec/flows/b.md"
  t6_run "$d/r" no "$d/set.toml" --active "$d/r/docs/supespec/flows/a.md"
  local line; line=$(printf '%s\n' "$t6_out" | grep '^ASK resume or start a new flow?')
  case "$line" in "ASK resume or start a new flow? | resume docs/supespec/flows/a.md | start a new flow | WHY "*) assert_pass "Test T6.16: resume is an option of the first question, the record named repo-relative" ;; *) assert_fail "Test T6.16: $line" ;; esac
  case "$(printf '%s\n' "$t6_out" | sed -n 1p)" in "OPENING first round | 1 question(s) | "*) assert_pass "Test T6.16b: the resume call is the first round and holds one question" ;; *) assert_fail "Test T6.16b: $t6_out" ;; esac
  t6_run "$d/r" no "$d/set.toml" --active "$d/r/docs/supespec/flows/a.md" --active "$d/r/docs/supespec/flows/b.md"
  line=$(printf '%s\n' "$t6_out" | grep '^ASK resume or start a new flow?')
  case "$line" in *"resume docs/supespec/flows/a.md | resume docs/supespec/flows/b.md | start a new flow | WHY 2 active"*) assert_pass "Test T6.16c: two active records are two resume options" ;; *) assert_fail "Test T6.16c: $line" ;; esac
  t6_run "$d/r" no "$d/set.toml" --active nope1.md
  case "$t6_rc" in 1) assert_pass "Test T6.16d: an --active file that does not exist exits 1" ;; *) assert_fail "Test T6.16d: rc=$t6_rc $t6_out" ;; esac
  local n; for n in a b c e f; do t6_rec "$d/r/$n.md"; done
  t6_run "$d/r" no "$d/set.toml" --active a.md --active b.md --active c.md --active e.md --active f.md
  line=$(printf '%s\n' "$t6_out" | grep '^ASK resume or start a new flow?')
  case "$line" in *"resume f.md"*) assert_fail "Test T6.16e: more than 3 records must not all be listed as options: $line" ;; *"resume c.md | start a new flow | WHY 5 active"*"2 more"*"e.md"*"f.md"*) assert_pass "Test T6.16e: more records than option slots are named in the WHY, none dropped" ;; *) assert_fail "Test T6.16e: $line" ;; esac
  # flow question: built-ins by default, feasible list when given, a stop option when only one is feasible, at most 4 options.
  t6_run "$d/r" no "$d/set.toml" --new
  line=$(printf '%s\n' "$t6_out" | grep '^ASK which flow?')
  case "$line" in "ASK which flow? | Full | Spec to Build | Superpowers Only | Spec Kit Plan Only | WHY "*) assert_pass "Test T6.17: the flow question offers the four built-in flows by default" ;; *) assert_fail "Test T6.17: $line" ;; esac
  t6_run "$d/r" no "$d/set.toml" --flow "Superpowers Only"
  line=$(printf '%s\n' "$t6_out" | grep '^ASK which flow?')
  case "$line" in "ASK which flow? | Superpowers Only | stop | WHY "*) assert_pass "Test T6.17b: exactly one feasible flow is offered with a stop option, never auto-selected" ;; *) assert_fail "Test T6.17b: $line" ;; esac
  assert_stdout_exact "$(t6_ids)" "flow worktree" "Test T6.17c: with Spec to Build not feasible the brainstorm question is not asked"
  t6_run "$d/r" no "$d/set.toml" --flow "Full" --flow "Spec to Build" --flow "my preset"
  case "$(printf '%s\n' "$t6_out" | grep '^ASK which flow?')" in "ASK which flow? | Full | Spec to Build | my preset | WHY "*) assert_pass "Test T6.17d: a named preset is offered beside the built-ins" ;; *) assert_fail "Test T6.17d: $t6_out" ;; esac
  t6_run "$d/r" no "$d/set.toml" --flow Full --flow P1 --flow P2 --flow P3 --flow P4 --flow "Spec to Build"
  line=$(printf '%s\n' "$t6_out" | grep '^ASK which flow?')
  case "$line" in "ASK which flow? | Full | P1 | P2 | P3 | WHY "*"2 more not listed as options (P4, Spec to Build): choose Other and name one"*) assert_pass "Test T6.17e: more than 4 flows: 4 options, the rest named in the WHY, none dropped" ;; *) assert_fail "Test T6.17e: $line" ;; esac
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test T6.17f: Spec to Build beyond the fourth option still gets its brainstorm question"
  line=$(printf '%s\n' "$t6_out" | grep '^ASK run or skip the brainstorm?')
  case "$line" in "ASK run or skip the brainstorm? | run the brainstorm | skip the brainstorm (state a reason) | WHY "*"only if you chose Spec to Build"*) assert_pass "Test T6.18: the brainstorm question is used only by Spec to Build and a skip needs a reason (#12)" ;; *) assert_fail "Test T6.18: $line" ;; esac
  t6_run "$d/r" no "$d/set.toml" --flow $'Full\nASK forged? | yes | no | WHY x'
  assert_exit_code "$t6_rc" "2" "Test T6.18b: a newline in a flow name is a usage error (it would forge an ASK line)"
  t6_run "$d/r" no "$d/set.toml" --flow $'Full\nASK forged? x'
  assert_exit_code "$t6_rc" "2" "Test T6.18b2: a bare newline in a flow name is a usage error"
  t6_run "$d/r" no "$d/set.toml" --flow "a | b"
  assert_exit_code "$t6_rc" "2" "Test T6.18c: a | in a flow name is a usage error"
  t6_run "$d/r" no "$d/set.toml" --active "$d/r/a | b.md"
  assert_exit_code "$t6_rc" "2" "Test T6.18d: a | in a record path is a usage error"
}

test_t6_usage_and_exclusivity() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN
  t6_repo "$d/r"
  t6_run "$d/r" no "" --bogus
  case "$t6_rc:$t6_err" in 2:*"usage: --opening"*) assert_pass "Test T6.19: an unknown --opening argument is a usage error (exit 2)" ;; *) assert_fail "Test T6.19: rc=$t6_rc err=$t6_err" ;; esac
  t6_run "$d/r" no "" --active
  case "$t6_rc:$t6_err" in 2:*"usage: --opening"*) assert_pass "Test T6.19b: --active without a record is a usage error" ;; *) assert_fail "Test T6.19b: rc=$t6_rc err=$t6_err" ;; esac
  t6_run "$d/r" no "" --flow
  case "$t6_rc" in 2) assert_pass "Test T6.19c: --flow without a name is a usage error" ;; *) assert_fail "Test T6.19c: rc=$t6_rc" ;; esac
  local rc=0 err
  err=$(cd "$d/r" && "$FLOW_NEXT_REAL" --opening --reconcile-check 2>&1 >/dev/null) || rc=$?
  case "$rc:$err" in 2:*"usage: --opening"*) assert_pass "Test T6.19d: --opening with another mode flag is a usage error" ;; *) assert_fail "Test T6.19d: rc=$rc err=$err" ;; esac
  rc=0; (cd "$d/r" && "$FLOW_NEXT_REAL" "$d/r" "$d/r/missing.md" >/dev/null 2>&1) || rc=$?
  assert_exit_code "$rc" "1" "Test T6.19e: the normal mode still exits 1 for a missing record"
}

test_t6_docs_registry_and_spec() {
  local flat md spec cli id
  md="$AD_AUTONOMY_MD"
  for id in opening-resume:decision opening-flow:context opening-brainstorm:decision opening-worktree:decision opening-opus:approval opening-init:approval; do
    if [ "$(ad_class_of "${id%%:*}")" = "${id#*:}" ]; then assert_pass "Test T6.20: registry row ${id%%:*} is class ${id#*:}"; else assert_fail "Test T6.20: ${id%%:*} class '$(ad_class_of "${id%%:*}")', expected ${id#*:}"; fi
  done
  flat=$(tr '\n' ' ' < "$md" | tr -s ' ')
  case "$flat" in *"## Opening rounds (0.7.0 Task 6)"*"never asks a question the answer voids"*"at most 4"*"resume or new"*"Opus allowance"*"--new"*"--init"*"specify init"*"follow-up"*) assert_pass "Test T6.21: autonomy.md documents the opening rounds, the 4 cap, --new, --init and the no-voided-question rule" ;; *) assert_fail "Test T6.21: autonomy.md lacks the opening-rounds section" ;; esac
  for id in "a fresh repo without \`specify\`: 1 round" "a fresh repo with \`specify\`" "a Spec Kit flow" "a resume: 1 round" "a launch that asks for a new flow"; do
    case "$flat" in *"$id"*) assert_pass "Test T6.21b: autonomy.md states the round count for '$id'" ;; *) assert_fail "Test T6.21b: autonomy.md lacks the round count for '$id'" ;; esac
  done
  case "$flat" in *"opus-allowance: <N>"*"digit"*"\`0\` means no Opus"*"not asked"*"\`none\`"*"not set"*"asked"*) assert_pass "Test T6.21c: autonomy.md specifies the recorded digit, 0 as no Opus (not asked) and none or absent as not set (asked)" ;; *) assert_fail "Test T6.21c: autonomy.md does not specify 0 versus none" ;; esac
  case "$flat" in *"line reader"*"quoted value"*"inline table"*"repeated key"*) assert_pass "Test T6.21d: autonomy.md documents the limits of the config line reader" ;; *) assert_fail "Test T6.21d: reader limits not documented" ;; esac
  case "$flat" in *"Known limit"*"a skipped token brings the post-brainstorm ASK back"*"a lone stale token is trusted as \`NEXT specify\`"*) assert_pass "Test T6.22: the Known limit says a lone stale token is trusted as NEXT specify and only a skipped token asks" ;; *) assert_fail "Test T6.22: Known limit not reworded" ;; esac
  flat=$(tr '\n' ' ' < "$AD_SKILL_MD" | tr -s ' ')
  case "$flat" in *"flow-next\" --opening"*"OPENING"*"ONE \`AskUserQuestion\` call"*"never drop"*"THEN"*"--new"*"--init"*) assert_pass "Test T6.23: SKILL.md runs flow-next --opening, asks each printed round in one call, follows its THEN lines (--new, --init)" ;; *) assert_fail "Test T6.23: SKILL.md opening round not described" ;; esac
  case "$flat" in *"Before the flow record exists, do not call flow-next"*"--opening"*) assert_pass "Test T6.23b: SKILL.md allows only the --opening call before the record exists" ;; *) assert_fail "Test T6.23b: record-exists rule not amended" ;; esac
  case "$flat" in *"Resume voids the other answers"*) assert_fail "Test T6.23c: SKILL.md still has flow-next ask questions a resume voids" ;; *) assert_pass "Test T6.23c: SKILL.md no longer asks questions a resume voids" ;; esac
  local bytes; bytes=$(wc -c < "$AD_SKILL_MD" | tr -d ' ')
  if [ "$bytes" -le 19523 ]; then assert_pass "Test T6.24: SKILL.md is $bytes B, no larger than the 19,523 B it was before the Task 6 fixes"; else assert_fail "Test T6.24: SKILL.md grew to $bytes B"; fi
  spec="$REPO_ROOT/specs/009-supespec-flow-plugin/spec.md"
  for id in FR-003:"follow-up" FR-004:"first opening question" FR-005:"at most 4" FR-006:"at most 4 options" FR-007:"Opus allowance" FR-010:"opening round" FR-022:"worktree option"; do
    local frline; frline=$(grep -F -- "(${id%%:*})**:" "$spec" | head -1)
    case "$frline" in *"${id#*:}"*) assert_pass "Test T6.25: spec.md ${id%%:*} names '${id#*:}'" ;; *) assert_fail "Test T6.25: spec.md ${id%%:*} lacks '${id#*:}'" ;; esac
  done
  case "$(grep -F -- "(FR-005)**:" "$spec" | head -1)" in *"never asks a question the answer voids"*"\`--new"*"\`--init"*"opus-allowance"*) assert_pass "Test T6.25b: spec.md FR-005 names --new, --init, the no-voided-question rule and the allowance token" ;; *) assert_fail "Test T6.25b: FR-005 not updated" ;; esac
  case "$(tr '\n' ' ' < "$spec")" in *"The flow asks: commit it, use current checkout, or stop"*) assert_fail "Test T6.25c: the spec edge case still describes the removed commit-or-stop question" ;; *) assert_pass "Test T6.25c: the spec edge case no longer describes the removed commit-or-stop question" ;; esac
  case "$(tr '\n' ' ' < "$spec")" in *"still asks Question 1"*) assert_fail "Test T6.25d: the spec edge case still says Question 1" ;; *) assert_pass "Test T6.25d: the one-vendor edge case names the flow question" ;; esac
  cli=$(tr '\n' ' ' < "$REPO_ROOT/specs/009-supespec-flow-plugin/contracts/flow-next-cli.md" | tr -s ' ')
  case "$cli" in *"--opening"*"--active"*"--flow"*"--new"*"--opus-answered"*"--init"*"OPENING"*"THEN"*"at most 4"*"quoted value"*) assert_pass "Test T6.26: the CLI contract documents --opening, --new, --opus-answered, --init, the header, the THEN line, the cap and the reader limits" ;; *) assert_fail "Test T6.26: contract lacks the new flags" ;; esac
  case "$(tr '\n' ' ' < "$AD_RECORD_MD" | tr -s ' ')" in *'`opus-allowance: <N>`'*"\`isolate\`"*"digit"*) assert_pass "Test T6.27: record.md lists the opus-allowance: token (a digit, on the isolate row)" ;; *) assert_fail "Test T6.27: record.md lacks the opus-allowance: token" ;; esac
}

test_t6_fresh_repo_first_call
test_t6_init_follows_the_flow_answer
test_t6_resume_asks_only_what_it_does_not_void
test_t6_opus_question_follows_the_config
test_t6_worktree_option_states_the_commit
test_t6_resume_flow_and_brainstorm_questions
test_t6_usage_and_exclusivity
test_t6_docs_registry_and_spec
test_tp_progress_page_question
echo ""

# ============================================================
# 0.7.0 Task 7: pre-approvals in plans and the approval check. `flow-next --approval-check PLAN [--record FILE]` exits 0 when
# every task action of the classes outward / irreversible / cost / opus is listed in the plan's `## Pre-approvals` table, named
# on the task's `Approvals:` line and approved; exit 1 with one `NOT-APPROVED ...` line per gap otherwise (fail closed). The
# keyword list is a table in reference/autonomy.md. `flow-next --approval-round PLAN [--record FILE]` prints the planning-end
# questions (3 at most beside the plan verdict). Also the four Task 6 minors (M1-M4).
# ============================================================
T7_AUTONOMY_MD="$REPO_ROOT/plugins/supespec/reference/autonomy.md"
T7_BRIDGE_MD="$REPO_ROOT/plugins/supespec/skills/flow/bridge.md"

# t7_plan <file> <rows|-> <task>...: a plan. rows is the table's data rows (\n-joined; `-` = no table at all). Each task is
# "<Approvals line value or ->::<body>" (`-` omits the Approvals line). Fixture boilerplate avoids every keyword.
t7_plan() {
  local f="$1" rows="$2" n=0 t ap body; shift 2
  {
    printf '# Plan\n\n**Goal:** plain\n\n'
    if [ "$rows" != "-" ]; then
      printf '## Pre-approvals\n\n| ID | Class | Action | Task | Cost | Note |\n|----|-------|--------|------|------|------|\n%b\n\n' "$rows"
    fi
    for t in "$@"; do
      n=$((n + 1)); ap="${t%%::*}"; body="${t#*::}"
      printf '### Task %d: Item %d\n\nTier: T1 easy — plain\n' "$n" "$n"
      [ "$ap" = "-" ] || printf 'Approvals: %s\n' "$ap"
      printf '%s\n\n' "$body"
    done
  } > "$f"
}

# t7_run <cwd> <config-file-or-empty> <args...>: sets t7_out t7_err t7_rc.
t7_run() {
  local dir="$1" cfg="$2"; shift 2
  t7_rc=0
  t7_out=$(cd "$dir" && ORCHKIT_CONFIG="$cfg" "$FLOW_NEXT_REAL" "$@" 2>"$dir.stderr") || t7_rc=$?
  t7_err=$(cat "$dir.stderr")
}

T7_ROW_OUT='A1 | outward | push the tag to origin | 2 | the branch becomes public | approved: operator, planning end'

test_t7_approved_plan_passes() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN; mkdir "$d/w"
  t7_plan "$d/w/p.md" "| $T7_ROW_OUT |" "none::Add a parser." "A1::Run: git push upstream feature"
  t7_run "$d/w" "" --approval-check p.md
  assert_exit_code "$t7_rc" 0 "Test T7.1: an approved plan passes (exit 0)"
  case "$t7_out" in "APPROVED "*) assert_pass "Test T7.1b: the pass line starts APPROVED" ;; *) assert_fail "Test T7.1b: $t7_out" ;; esac
  case "$t7_out" in *NOT-APPROVED*) assert_fail "Test T7.1c: a gap line on an approved plan: $t7_out" ;; *) assert_pass "Test T7.1c: no gap line" ;; esac
  # A plan with a table and nothing risky passes too.
  t7_plan "$d/w/q.md" "| $T7_ROW_OUT |" "none::Add a parser." "none::Add a reader."
  t7_run "$d/w" "" --approval-check q.md
  assert_exit_code "$t7_rc" 0 "Test T7.1d: a plan with a table, every task 'Approvals: none' and no risky action passes"
  # The table with only its header row (nothing to approve) is a table: every task says none and the plan passes.
  t7_plan "$d/w/h.md" "" "none::Add a parser." "none::Add a reader."
  t7_run "$d/w" "" --approval-check h.md
  case "$t7_rc:$t7_out" in "0:APPROVED "*) assert_pass "Test T7.1e: a header-only Pre-approvals table with every task 'Approvals: none' passes" ;; *) assert_fail "Test T7.1e: rc=$t7_rc $t7_out" ;; esac
  t7_plan "$d/w/i.md" "" "-::Add a parser." "none::Add a reader."
  t7_run "$d/w" "" --approval-check i.md
  assert_exit_code "$t7_rc" 1 "Test T7.1f: a header-only table does not excuse a task with no Approvals line"
}

test_t7_unlisted_and_unapproved_actions_fail() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN; mkdir "$d/w"
  # Unlisted outward action: Approvals: none.
  t7_plan "$d/w/p.md" "| $T7_ROW_OUT |" "none::Add a parser." "none::Run: git push upstream feature"
  t7_run "$d/w" "" --approval-check p.md
  assert_exit_code "$t7_rc" 1 "Test T7.2: an unlisted outward action fails (exit 1)"
  assert_stdout_exact "$t7_out" "NOT-APPROVED T2 outward (push): unlisted: no outward row is named on this task's Approvals line" "Test T7.2b: exactly one gap line naming the task, the class and the keyword"
  # A table and a task with no Approvals line at all.
  t7_plan "$d/w/q.md" "| $T7_ROW_OUT |" "-::Add a parser." "A1::Run: git push upstream feature"
  t7_run "$d/w" "" --approval-check q.md
  assert_exit_code "$t7_rc" 1 "Test T7.3: a plan with a table and a task with no Approvals line fails"
  assert_stdout_exact "$t7_out" "NOT-APPROVED T1: no Approvals: line" "Test T7.3b: the gap names the task"
  # Two Approvals lines on one task are ambiguous.
  t7_plan "$d/w/r.md" "| $T7_ROW_OUT |" "none::Add a parser." "A1::Run: git push upstream feature
Approvals: A1"
  t7_run "$d/w" "" --approval-check r.md
  assert_stdout_exact "$t7_out" "NOT-APPROVED T2: more than one Approvals: line" "Test T7.3c: two Approvals lines on one task fail, even when both would pass alone"
  # Row listed but not approved: pending, declined, an unsafe Note.
  local note
  for note in "" "pending" "declined: operator said no" "approved: yes; and more" "maybe approved"; do
    t7_plan "$d/w/s.md" "| A1 | outward | push the tag to origin | 2 | the branch becomes public | $note |" "none::Add a parser." "A1::Run: git push upstream feature"
    t7_run "$d/w" "" --approval-check s.md
    assert_exit_code "$t7_rc" 1 "Test T7.4: a row with Note '$note' is not an approval"
    case "$t7_out" in "NOT-APPROVED T2 outward (push): A1 is not approved"*) assert_pass "Test T7.4b: the gap says A1 is not approved ('$note')" ;; *) assert_fail "Test T7.4b: $t7_out" ;; esac
  done
  # Approvals names an unknown row, a row of another task, a row of another class.
  t7_plan "$d/w/u.md" "| $T7_ROW_OUT |" "none::Add a parser." "A9::Run: git push upstream feature"
  t7_run "$d/w" "" --approval-check u.md
  case "$t7_rc:$t7_out" in 1:*"A9"*"not in the Pre-approvals table"*) assert_pass "Test T7.5: a row id absent from the table fails" ;; *) assert_fail "Test T7.5: rc=$t7_rc $t7_out" ;; esac
  t7_plan "$d/w/v.md" "| $T7_ROW_OUT |" "A1::Add a parser." "A1::Run: git push upstream feature"
  t7_run "$d/w" "" --approval-check v.md
  case "$t7_rc:$t7_out" in 1:*"T1"*"A1"*"is for task 2"*) assert_pass "Test T7.5b: a row borrowed by another task fails" ;; *) assert_fail "Test T7.5b: rc=$t7_rc $t7_out" ;; esac
  t7_plan "$d/w/x.md" "| A1 | irreversible | remove the build folder | 2 | the folder is gone | approved: yes |" "none::Add a parser." "A1::Run: git push upstream feature"
  t7_run "$d/w" "" --approval-check x.md
  case "$t7_rc:$t7_out" in 1:"NOT-APPROVED T2 outward (push): unlisted"*) assert_pass "Test T7.5c: a row of another class does not cover the outward action" ;; *) assert_fail "Test T7.5c: rc=$t7_rc $t7_out" ;; esac
  # 'none' beside a row id is contradictory; a malformed token is not a row id.
  t7_plan "$d/w/y.md" "| $T7_ROW_OUT |" "none::Add a parser." "none, A1::Run: git push upstream feature"
  t7_run "$d/w" "" --approval-check y.md
  assert_exit_code "$t7_rc" 1 "Test T7.5d: 'none' with a row id on one line fails"
  # Rows without Action or Cost text cannot be explained to the operator.
  t7_plan "$d/w/z.md" "| A1 | outward | push the tag to origin | 2 |  | approved: yes |" "none::Add a parser." "A1::Run: git push upstream feature"
  t7_run "$d/w" "" --approval-check z.md
  case "$t7_rc:$t7_out" in 1:*"NOT-APPROVED A1: row needs Action and Cost text"*) assert_pass "Test T7.5e: a row with no Cost text fails (the question could not explain its cost if wrong)" ;; *) assert_fail "Test T7.5e: rc=$t7_rc $t7_out" ;; esac
}

test_t7_no_table_fails_closed() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN; mkdir "$d/w"
  t7_plan "$d/w/p.md" "-" "-::Add a parser." "-::Run: git push upstream feature"
  t7_run "$d/w" "" --approval-check p.md
  assert_exit_code "$t7_rc" 1 "Test T7.6: no table and a keyword-matching task exits 1"
  assert_stdout_exact "$t7_out" "NOT-APPROVED T2 outward (push): no ## Pre-approvals table in the plan" "Test T7.6b: one gap line for the matching task only"
  t7_plan "$d/w/q.md" "-" "-::Add a parser." "-::Add a reader."
  t7_run "$d/w" "" --approval-check q.md
  assert_exit_code "$t7_rc" 0 "Test T7.7: no table and no match warns and exits 0"
  case "$t7_out" in "WARN no ## Pre-approvals table"*) assert_pass "Test T7.7b: the warning line" ;; *) assert_fail "Test T7.7b: $t7_out" ;; esac
  # A heading that only mentions the section in a code fence is not a table.
  t7_plan "$d/w/r.md" "-" '-::```
## Pre-approvals
```
Add a parser.' "-::Run: git push upstream feature"
  t7_run "$d/w" "" --approval-check r.md
  assert_stdout_exact "$t7_out" "NOT-APPROVED T2 outward (push): no ## Pre-approvals table in the plan" "Test T7.7c: a fenced '## Pre-approvals' is not a table: the plan is read as having none"
  # Two tables are a damaged plan.
  t7_plan "$d/w/s.md" "| $T7_ROW_OUT |" "none::Add a parser." "A1::Run: git push upstream feature"
  printf '\n## Pre-approvals\n\n| ID | Class | Action | Task | Cost | Note |\n|--|--|--|--|--|--|\n| A2 | outward | x | 1 | y | approved: yes |\n' >> "$d/w/s.md"
  t7_run "$d/w" "" --approval-check s.md
  case "$t7_rc:$t7_out" in 1:*"NOT-APPROVED plan: more than one ## Pre-approvals section"*) assert_pass "Test T7.7d: two Pre-approvals sections fail closed and say so" ;; *) assert_fail "Test T7.7d: rc=$t7_rc $t7_out" ;; esac
  t7_plan "$d/w/s.md" "| $T7_ROW_OUT |\n| $T7_ROW_OUT |" "none::Add a parser." "A1::Run: git push upstream feature"
  t7_run "$d/w" "" --approval-check s.md
  case "$t7_rc:$t7_out" in 1:*"NOT-APPROVED A1: the id is used by more than one row"*) assert_pass "Test T7.7e: a duplicate row id fails" ;; *) assert_fail "Test T7.7e: rc=$t7_rc $t7_out" ;; esac
  t7_plan "$d/w/s.md" "| A1 | sideways | push the tag | 2 | public | approved: yes |" "none::Add a parser." "A1::Run: git push upstream feature"
  t7_run "$d/w" "" --approval-check s.md
  case "$t7_rc:$t7_out" in 1:*"NOT-APPROVED A1: the class must be outward, irreversible, cost or opus"*) assert_pass "Test T7.7f: an unknown row class fails" ;; *) assert_fail "Test T7.7f: rc=$t7_rc $t7_out" ;; esac
}

test_t7_classes_and_keyword_table() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN; mkdir "$d/w"
  local rows; rows=$(awk -F'|' '/^## Pre-approval classes/{f=1;next} /^## /{f=0} f && /^\|/ {
      c=$2; k=$3; m=$4; gsub(/^[ \t`]+|[ \t`]+$/,"",c); gsub(/^[ \t`]+|[ \t`]+$/,"",k); gsub(/^[ \t`]+|[ \t`]+$/,"",m)
      if (c ~ /^(outward|irreversible|spend|access|opus)$/) print c "@" k "@" m }' "$T7_AUTONOMY_MD")
  local n; n=$(printf '%s\n' "$rows" | grep -c . || true)
  if [ "$n" -ge 20 ]; then assert_pass "Test T7.8: autonomy.md keyword table has $n rows"; else assert_fail "Test T7.8: only $n keyword rows"; fi
  local c k m text bad=0 miss=0 line
  while IFS='@' read -r c k m; do
    [ -n "$c" ] || continue
    text="Step: use $k now."
    [ "$m" = stem ] && text="Step: use ${k}ing now."
    t7_plan "$d/w/k.md" "-" "-::$text"
    t7_run "$d/w" "" --approval-check k.md
    case "$t7_rc:$t7_out" in 1:*"NOT-APPROVED T1 $c ("*) : ;; *) miss=$((miss + 1)); echo "    keyword '$k' ($c/$m) not detected: rc=$t7_rc $t7_out" ;; esac
    # Glued to word characters on the left it must not match (checked for single-word keywords: a multi-word or hyphenated
    # keyword contains other keywords once glued).
    case "$k" in *[!A-Za-z0-9]*) : ;; *)
      t7_plan "$d/w/k.md" "-" "-::Step: use x${k} now."
      t7_run "$d/w" "" --approval-check k.md
      case "$t7_out" in *"NOT-APPROVED T1 $c ("*) bad=$((bad + 1)); echo "    keyword '$k' matched inside a longer word: $t7_out" ;; esac ;;
    esac
  done <<< "$rows"
  assert_exit_code "$miss" 0 "Test T7.8b: every keyword in the table is detected as its class"
  assert_exit_code "$bad" 0 "Test T7.8c: no keyword matches glued to a word on the left"
  # The operator's list is all detected (a row may be a stem: migrate is found by `migrat`, delete by `delet`).
  local want
  for want in outward@push outward@gh\ pr outward@send outward@post outward@publish outward@POST outward@PUT outward@DELETE irreversible@rm\ -rf irreversible@drop irreversible@force irreversible@reset\ --hard irreversible@migrate irreversible@delete opus@auditor-opus opus@rootcause-opus-med opus@Opus; do
    t7_plan "$d/w/k.md" "-" "-::Step: use ${want#*@} now."
    t7_run "$d/w" "" --approval-check k.md
    case "$t7_out" in *"NOT-APPROVED T1 ${want%%@*} ("*) assert_pass "Test T7.8d: '${want#*@}' is detected as ${want%%@*}" ;; *) assert_fail "Test T7.8d: '${want#*@}' is not detected as ${want%%@*}: $t7_out" ;; esac
  done
  # Language-neutral: no row names a language or its tooling.
  case "$(printf '%s\n' "$rows" | cut -d@ -f2 | tr 'A-Z' 'a-z')" in *python*|*pytest*|*pip\ *|*.py*|*npm*|*cargo*|*gradle*|*maven*|*java*|*ruby*|*golang*) assert_fail "Test T7.8e: a keyword names a language or its tooling" ;; *) assert_pass "Test T7.8e: no keyword is language-specific" ;; esac
  # HTTP verbs are case-sensitive; the prose word 'put' is not a request.
  t7_plan "$d/w/k.md" "-" "-::Step: put it on the shelf."
  t7_run "$d/w" "" --approval-check k.md
  assert_exit_code "$t7_rc" 0 "Test T7.9: the lower-case word put is not a PUT request"
  t7_plan "$d/w/k.md" "-" "-::Step: curl -X PUT the thing."
  t7_run "$d/w" "" --approval-check k.md
  assert_exit_code "$t7_rc" 1 "Test T7.9b: PUT as an HTTP verb is outward"
  # Boundaries: postgres, a plain word that only contains a keyword, is not a post.
  t7_plan "$d/w/k.md" "-" "-::Step: query the postgres table."
  t7_run "$d/w" "" --approval-check k.md
  assert_exit_code "$t7_rc" 0 "Test T7.9c: postgres is not post"
  # Fenced code is task text: the literal command inside a fence is the action.
  t7_plan "$d/w/k.md" "-" '-::```bash
git push --force origin main
```'
  t7_run "$d/w" "" --approval-check k.md
  case "$t7_out" in *"T1 outward (push)"*"T1 irreversible ("*) assert_pass "Test T7.9d: a fenced command is read, and one task can hit two classes" ;; *) assert_fail "Test T7.9d: $t7_out" ;; esac
  # A Pre-approvals section placed after the last task (not the specified place, but harmless) is still not task text.
  t7_plan "$d/w/k.md" "-" "none::Add a parser." "none::Add a reader."
  printf '\n## Pre-approvals\n\n| ID | Class | Action | Task | Cost | Note |\n|----|-------|--------|------|------|------|\n| A1 | outward | push the tag | 2 | public | approved: yes |\n' >> "$d/w/k.md"
  t7_run "$d/w" "" --approval-check k.md
  assert_exit_code "$t7_rc" 0 "Test T7.9f: a risky word in a table placed after the last task does not make that task risky"
  # The table's own Action text is not task text.
  t7_plan "$d/w/k.md" "| A1 | outward | push the tag | 2 | public | approved: yes |" "none::Add a parser." "none::Add a reader."
  t7_run "$d/w" "" --approval-check k.md
  assert_exit_code "$t7_rc" 0 "Test T7.9e: a risky word in the table row does not make a task risky"
  # A project extends the list in .supespec/project-rules.md.
  mkdir -p "$d/w/.supespec"
  t7_plan "$d/w/k.md" "-" "-::Step: kubectl apply the manifest."
  t7_run "$d/w" "" --approval-check k.md
  assert_exit_code "$t7_rc" 0 "Test T7.10: without a project extension kubectl apply is not a keyword"
  printf '# Rules\n\n## Pre-approval keywords\n\n| Class | Keyword | Match |\n|---|---|---|\n| outward | kubectl apply | word |\n' > "$d/w/.supespec/project-rules.md"
  t7_run "$d/w" "" --approval-check k.md
  case "$t7_rc:$t7_out" in 1:*"NOT-APPROVED T1 outward (kubectl apply)"*) assert_pass "Test T7.10b: a project row in .supespec/project-rules.md extends the list" ;; *) assert_fail "Test T7.10b: rc=$t7_rc $t7_out" ;; esac
  printf '# Rules\n\n## Pre-approval keywords\n\n| Class | Keyword | Match |\n|---|---|---|\n| nonsense | kubectl apply | word |\n' > "$d/w/.supespec/project-rules.md"
  t7_run "$d/w" "" --approval-check k.md
  case "$t7_rc:$t7_out" in 1:*"project-rules.md"*) assert_pass "Test T7.10c: a damaged project row fails closed and names the file" ;; *) assert_fail "Test T7.10c: rc=$t7_rc $t7_out" ;; esac
  printf '# Rules\n\n## Pre-approval keywords\n\n| Class | Keyword | Match |\n|---|---|---|\n| outward | kubectl apply | sometimes |\n' > "$d/w/.supespec/project-rules.md"
  t7_run "$d/w" "" --approval-check k.md
  assert_exit_code "$t7_rc" 1 "Test T7.10d: an unknown Match type fails closed"
  rm -f "$d/w/.supespec/project-rules.md"
}

test_t7_cost_class_follows_the_budget() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN; mkdir "$d/w"
  printf '[approvals]\nbudget_usd = 5\n' > "$d/b5.toml"
  printf '[approvals]\nopus_root_cause = 1\n' > "$d/nob.toml"
  t7_plan "$d/w/p.md" "-" "-::Add a parser.
Estimate: \$8.50"
  t7_run "$d/w" "$d/b5.toml" --approval-check p.md
  case "$t7_out" in *"NOTE T1 cost: Estimate: \$8.50 exceeds budget_usd 5 (a note only"*) assert_pass "Test T7.11: an estimate above [approvals] budget_usd is a note" ;; *) assert_fail "Test T7.11: $t7_out" ;; esac
  assert_exit_code "$t7_rc" 0 "Test T7.11b: and never a gap"
  t7_plan "$d/w/q.md" "-" "-::Add a parser.
Estimate: \$4.99"
  t7_run "$d/w" "$d/b5.toml" --approval-check q.md
  assert_exit_code "$t7_rc" 0 "Test T7.11c: an estimate at or under the budget is not a cost action"
  t7_run "$d/w" "$d/nob.toml" --approval-check p.md
  assert_exit_code "$t7_rc" 0 "Test T7.11d: no budget_usd means no ceiling: no cost class"
  t7_run "$d/w" "" --approval-check p.md
  assert_exit_code "$t7_rc" 0 "Test T7.11e: no config at all means no ceiling"
  t7_plan "$d/w/r.md" "| C1 | cost | the build wave | 1 | about 8 dollars over the budget | approved: operator |" "C1::Add a parser.
Estimate: \$8.50"
  t7_run "$d/w" "$d/b5.toml" --approval-check r.md
  assert_exit_code "$t7_rc" 0 "Test T7.11f: a plan with a cost row still passes"
  t7_plan "$d/w/s.md" "| C1 | cost | the build wave | 1 | about 8 dollars over the budget | |" "C1::Add a parser.
Estimate: \$8.50"
  t7_run "$d/w" "$d/b5.toml" --approval-check s.md
  assert_exit_code "$t7_rc" 0 "Test T7.11g: an unanswered cost row blocks nothing"
  t7_plan "$d/w/t.md" "-" "-::Add a parser.
Estimate: about eight"
  t7_run "$d/w" "$d/b5.toml" --approval-check t.md
  case "$t7_rc:$t7_out" in 0:*"NOTE T1 cost: the Estimate line is not"*) assert_pass "Test T7.11h: an Estimate line that is not \$<number> is a note" ;; *) assert_fail "Test T7.11h: rc=$t7_rc $t7_out" ;; esac
  # An unreadable config (here a directory) cannot be compared with an Estimate: fail closed, naming the file.
  mkdir "$d/w/cfg.toml"
  t7_run "$d/w" "$d/w/cfg.toml" --approval-check q.md
  case "$t7_rc:$t7_out" in 0:*"NOTE T1 cost: the orchkit config could not be read (cfg.toml)"*) assert_pass "Test T7.11j: an unreadable config is a note on a plan with an Estimate" ;; *) assert_fail "Test T7.11j: rc=$t7_rc $t7_out" ;; esac
  t7_run "$d/w" "$d/w/cfg.toml" --approval-check p.md
  assert_exit_code "$t7_rc" 0 "Test T7.11k: and an over-budget Estimate with an unreadable config still passes"
  # A budget key that is not a number is a damaged config: fail closed when the plan has an estimate.
  printf '[approvals]\nbudget_usd = "lots"\n' > "$d/bad.toml"
  t7_run "$d/w" "$d/bad.toml" --approval-check q.md
  case "$t7_rc:$t7_out" in 0:*"NOTE"*"budget_usd"*) assert_pass "Test T7.11i: a budget_usd that is not a number is a note" ;; *) assert_fail "Test T7.11i: rc=$t7_rc $t7_out" ;; esac
}

test_t7_opus_allowance() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN; mkdir "$d/w"
  local rows="| O1 | opus | final branch review on Opus | 1 | one Opus run of spend | |\n| O2 | opus | root-cause on Opus | 2 | one Opus run of spend | |"
  t7_plan "$d/w/p.md" "$rows" "O1::Dispatch supespec:auditor-opus for the review." "O2::Dispatch supespec:rootcause-opus-med."
  local c
  for c in 2 3; do
    printf '[approvals]\nopus_root_cause = %s\n' "$c" > "$d/a.toml"
    t7_run "$d/w" "$d/a.toml" --approval-check p.md
    assert_exit_code "$t7_rc" 0 "Test T7.12: two Opus actions within an allowance of $c pass without a Note on the opus rows"
  done
  printf '[approvals]\nopus_root_cause = 1\n' > "$d/a.toml"
  t7_run "$d/w" "$d/a.toml" --approval-check p.md
  assert_exit_code "$t7_rc" 1 "Test T7.12b: two Opus actions beyond an allowance of 1 fail"
  case "$t7_out" in *"NOT-APPROVED plan opus: the plan has 2 Opus action(s), the allowance is 1"*) assert_pass "Test T7.12c: the gap names the count and the allowance" ;; *) assert_fail "Test T7.12c: $t7_out" ;; esac
  printf '[approvals]\nopus_root_cause = 0\n' > "$d/a.toml"
  t7_run "$d/w" "$d/a.toml" --approval-check p.md
  assert_exit_code "$t7_rc" 1 "Test T7.12d: an allowance of 0 means no Opus: an opus action fails"
  case "$t7_out" in *"NOT-APPROVED T1 opus ("*"the Opus allowance is 0"*) assert_pass "Test T7.12e: the gap says the allowance is 0" ;; *) assert_fail "Test T7.12e: $t7_out" ;; esac
  # No config and no record: the allowance is unknown, so an Opus action fails closed.
  t7_run "$d/w" "" --approval-check p.md
  case "$t7_rc:$t7_out" in 1:*"NOT-APPROVED T1 opus ("*"): no Opus allowance is set"*"NOT-APPROVED T2 opus ("*"): no Opus allowance is set"*) assert_pass "Test T7.12f: no allowance anywhere fails closed, one line per Opus task" ;; *) assert_fail "Test T7.12f: rc=$t7_rc $t7_out" ;; esac
  # The record's opus-allowance token on the isolate row.
  t6_rec "$d/w/rec.md" "opus-allowance: 2"
  t7_run "$d/w" "" --approval-check p.md --record rec.md
  assert_exit_code "$t7_rc" 0 "Test T7.13: the isolate row's opus-allowance: 2 covers two Opus actions"
  t6_rec "$d/w/rec.md" "opus-allowance: 1"
  t7_run "$d/w" "" --approval-check p.md --record rec.md
  assert_exit_code "$t7_rc" 1 "Test T7.13b: opus-allowance: 1 does not cover two"
  t6_rec "$d/w/rec.md" "opus-allowance: 0"
  t7_run "$d/w" "" --approval-check p.md --record rec.md
  assert_exit_code "$t7_rc" 1 "Test T7.13c: opus-allowance: 0 is no Opus"
  # Config first; a config that asks (or is silent) falls through to the record.
  printf '[approvals]\nopus_root_cause = "ask"\n' > "$d/ask.toml"
  t6_rec "$d/w/rec.md" "opus-allowance: 2"
  t7_run "$d/w" "$d/ask.toml" --approval-check p.md --record rec.md
  assert_exit_code "$t7_rc" 0 "Test T7.13d: config 'ask' falls through to the record's allowance"
  printf '[approvals]\nopus_root_cause = 1\n' > "$d/a.toml"
  t7_run "$d/w" "$d/a.toml" --approval-check p.md --record rec.md
  assert_exit_code "$t7_rc" 1 "Test T7.13e: an integer in the config wins over the record"
  t7_run "$d/w" "" --approval-check p.md --record "$d/w/missing.md"
  case "$t7_rc:$t7_out" in 1:ASK*) assert_pass "Test T7.13f: a --record that is missing fails closed and asks" ;; *) assert_fail "Test T7.13f: rc=$t7_rc $t7_out" ;; esac
  # Two mixed-note tokens on the isolate row (the M3 shape) still read.
  t6_rec "$d/w/rec.md" "opus-allowance: 1; opus-allowance: 2"
  t7_run "$d/w" "" --approval-check p.md --record rec.md
  assert_exit_code "$t7_rc" 0 "Test T7.13g: a repeated opus-allowance token reads as the later one"
  # An Opus action that is not listed fails even inside the allowance.
  t7_plan "$d/w/q.md" "$rows" "none::Dispatch supespec:auditor-opus for the review." "O2::Dispatch supespec:rootcause-opus-med."
  printf '[approvals]\nopus_root_cause = 4\n' > "$d/a.toml"
  t7_run "$d/w" "$d/a.toml" --approval-check q.md
  case "$t7_rc:$t7_out" in 1:"NOT-APPROVED T1 opus ("*"unlisted"*) assert_pass "Test T7.14: an unlisted Opus action fails inside the allowance" ;; *) assert_fail "Test T7.14: rc=$t7_rc $t7_out" ;; esac
  # Opus tasks that no row lists still count against the allowance (the plan-level line says so).
  t7_plan "$d/w/q2.md" "| O9 | opus | something else | 3 | one Opus run | |" "none::Dispatch supespec:auditor-opus for the review." "none::Dispatch supespec:rootcause-opus-med." "O9::Add a parser."
  printf '[approvals]\nopus_root_cause = 1\n' > "$d/a1.toml"
  t7_run "$d/w" "$d/a1.toml" --approval-check q2.md
  case "$t7_out" in *"NOT-APPROVED plan opus: the plan has 3 Opus action(s), the allowance is 1 (parked: T2, T3)"*) assert_pass "Test T7.14c: unlisted Opus tasks and a listed row are all counted (3 against 1), the parked tasks named" ;; *) assert_fail "Test T7.14c: $t7_out" ;; esac
  # A task that names the Opus keyword once or three times is one action.
  t7_plan "$d/w/r.md" "| O1 | opus | review on Opus | 1 | one Opus run | |" "O1::Opus, Opus and the Opus auditor."
  printf '[approvals]\nopus_root_cause = 1\n' > "$d/a.toml"
  t7_run "$d/w" "$d/a.toml" --approval-check r.md
  assert_exit_code "$t7_rc" 0 "Test T7.14b: one task naming Opus three times counts as one action"
}

test_t7_unreadable_inputs_fail_closed() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN; mkdir "$d/w"
  t7_run "$d/w" "" --approval-check missing.md
  case "$t7_rc:$t7_out" in 1:"ASK could not read the plan for the approval check:"*) assert_pass "Test T7.15: a missing plan exits 1 and asks" ;; *) assert_fail "Test T7.15: rc=$t7_rc $t7_out" ;; esac
  mkdir "$d/w/dir.md"
  t7_run "$d/w" "" --approval-check dir.md
  case "$t7_rc:$t7_out" in 1:"ASK could not read the plan for the approval check:"*) assert_pass "Test T7.15b: a directory as the plan exits 1 and asks" ;; *) assert_fail "Test T7.15b: rc=$t7_rc $t7_out" ;; esac
  : > "$d/w/empty.md"
  t7_run "$d/w" "" --approval-check empty.md
  case "$t7_rc:$t7_out" in 1:"ASK could not read the plan for the approval check:"*"no task headings"*) assert_pass "Test T7.15c: an empty plan (no task headings) exits 1 and asks" ;; *) assert_fail "Test T7.15c: rc=$t7_rc $t7_out" ;; esac
  printf '# Plan\n\n## Pre-approvals\n\nnothing\n' > "$d/w/notasks.md"
  t7_run "$d/w" "" --approval-check notasks.md
  assert_exit_code "$t7_rc" 1 "Test T7.15d: a plan with a table and no tasks exits 1"
  if [ "$(id -u)" = 0 ]; then assert_pass "Test T7.15e: (skipped, running as root) a mode-000 plan cannot be made unreadable"
  else
    t7_plan "$d/w/mode.md" "-" "-::Add a parser."
    chmod 000 "$d/w/mode.md"
    t7_run "$d/w" "" --approval-check mode.md
    case "$t7_rc:$t7_out" in 1:"ASK could not read the plan for the approval check:"*) assert_pass "Test T7.15e: a mode-000 plan exits 1 and asks" ;; *) assert_fail "Test T7.15e: rc=$t7_rc $t7_out" ;; esac
    chmod 644 "$d/w/mode.md"
  fi
  # An unreadable orchkit config the plan depends on fails closed (an Opus action needs the allowance).
  t7_plan "$d/w/o.md" "| O1 | opus | review on Opus | 1 | one Opus run | |" "O1::Dispatch supespec:auditor-opus."
  mkdir "$d/w/cfgdir.toml"
  t7_run "$d/w" "$d/w/cfgdir.toml" --approval-check o.md
  case "$t7_rc:$t7_out" in 1:*"NOT-APPROVED T1 opus ("*"): the orchkit config could not be read (cfgdir.toml), so no Opus allowance can be assumed"*) assert_pass "Test T7.15f: an unreadable config fails an Opus plan closed and says so, naming the file" ;; *) assert_fail "Test T7.15f: rc=$t7_rc $t7_out" ;; esac
  case "$t7_out" in *"$d"*) assert_fail "Test T7.15g: an absolute path leaked: $t7_out" ;; *) assert_pass "Test T7.15g: no absolute path printed" ;; esac
  # Usage errors: exit 2 with nothing on stdout.
  t7_run "$d/w" "" --approval-check
  assert_exit_code "$t7_rc" 2 "Test T7.16: --approval-check without a plan is a usage error"
  t7_run "$d/w" "" --approval-check p.md --bogus
  assert_exit_code "$t7_rc" 2 "Test T7.16b: an unknown argument is a usage error"
  t7_run "$d/w" "" --approval-check p.md --record
  assert_exit_code "$t7_rc" 2 "Test T7.16c: --record without a file is a usage error"
  t7_run "$d/w" "" --approval-check $'p.md\nNOT-APPROVED forged'
  assert_exit_code "$t7_rc" 2 "Test T7.16d: a newline in the plan path is a usage error"
  t7_run "$d/w" "" --approval-check "p.md" --opening
  assert_exit_code "$t7_rc" 2 "Test T7.16e: --approval-check with --opening is a usage error"
  assert_stdout_exact "$t7_out" "" "Test T7.16f: a usage error prints nothing on stdout"
}

test_t7_parked_task_and_others_continue() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN; mkdir "$d/w"
  # The rule is prose for the controller (bridge.md); the mechanical part is that the gap lines name exactly the parked tasks,
  # so the controller runs every task not named. Here T1 and T3 are clean and T2 is risky and unlisted.
  t7_plan "$d/w/p.md" "| $T7_ROW_OUT |" "none::Add a parser." "none::Run: git push upstream feature" "none::Add a reader."
  t7_run "$d/w" "" --approval-check p.md
  assert_exit_code "$t7_rc" 1 "Test T7.17: a plan with one risky unlisted task exits 1"
  local named; named=$(printf '%s\n' "$t7_out" | grep -o '^NOT-APPROVED T[0-9]*' | sort -u | tr '\n' ' ')
  assert_stdout_exact "$named" "NOT-APPROVED T2 " "Test T7.17b: only the parked task is named; the other two are free to run"
  local md; md=$(tr '\n' ' ' < "$T7_BRIDGE_MD" | tr -s ' ')
  case "$md" in *"parks"*"the others continue"*"one batch per wave"*"NOT-APPROVED"*) assert_pass "Test T7.17c: bridge.md states that an unlisted or unapproved action parks its task, the others continue, and parked tasks are asked in one batch per wave" ;; *) assert_fail "Test T7.17c: the parking rule is not in bridge.md" ;; esac
  case "$md" in *"Ruling: parked T"*) assert_pass "Test T7.17d: the parking is ledgered as a Ruling line" ;; *) assert_fail "Test T7.17d: no Ruling: parked line" ;; esac
}

test_t7_round_questions() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN; mkdir "$d/w"; measure_rerun_git_init "$d/w"
  local rows="| A1 | outward | push the tag to origin | 2 | the branch becomes public | |\n| A2 | irreversible | migrate the store | 3 | the folder is gone for good | |\n| O1 | opus | final review on Opus | 1 | one Opus run of spend | |\n| C1 | cost | the whole build wave | 4 | about 8 dollars over the budget | |"
  t7_plan "$d/w/p.md" "$rows" "O1::Dispatch supespec:auditor-opus." "A1::Run: git push upstream feature" "A2::Run: db migrate" "C1::Add a reader.
Estimate: \$8"
  printf '[approvals]\nbudget_usd = 5\n' > "$d/b.toml"
  t7_run "$d/w" "$d/b.toml" --approval-round p.md
  assert_exit_code "$t7_rc" 0 "Test T7.18: --approval-round exits 0"
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c '^ASK ')" "3" "Test T7.18b: three questions: actions, the one merged Opus question and the irreversible row on its own, never the cost"
  case "$(printf '%s\n' "$t7_out" | head -1)" in "APPROVALS pre-approvals | 3 question(s) | ask them in ONE AskUserQuestion call, in the order printed; at most 4 here"*)assert_pass "Test T7.18c: the header" ;; *) assert_fail "Test T7.18c: $(printf '%s\n' "$t7_out" | head -1)" ;; esac
  local qa; qa=$(printf '%s\n' "$t7_out" | grep '^ASK approve the listed outward and irreversible actions?')
  case "$qa" in *"| approve all 1 listed | approve none: park those tasks | approve every action in p.md: 1 actions, 1 Opus tasks | WHY "*"A1 (outward, Task 2): push the tag to origin"*"cost if wrong: the branch becomes public"*) assert_pass "Test T7.19: the actions question explains each action in plain words and its cost if wrong" ;; *) assert_fail "Test T7.19: $qa" ;; esac
  case "$(printf '%s\n' "$t7_out" | grep '^ASK approve this one item?')" in *"cannot be undone"*"A2 (irreversible, Task 3): migrate the store"*"cost if wrong: the folder is gone for good"*) assert_pass "Test T7.19b: the irreversible row is explained in its own question" ;; *) assert_fail "Test T7.19b: $t7_out" ;; esac
  # 0.11.0 (two Opus questions merged): with no allowance set, the allowance question is the one Opus ask and says what the plan needs.
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c '^ASK approve the Opus dispatches in the plan?')" "0" "Test T7.19c: no separate Opus-dispatches question when the allowance is asked in the round"
  case "$(printf '%s\n' "$t7_out" | grep '^ASK Opus allowance:')" in *"WHY the orchkit config (b.toml) sets no integer [approvals] opus_root_cause; the answer is an approval of up to N such dispatches"*"; the plan lists 1 Opus action(s): an allowance of at least 1 approves them, a smaller one parks the Opus tasks beyond it") assert_pass "Test T7.19c2: the one Opus question names what the plan needs" ;; *) assert_fail "Test T7.19c2: $t7_out" ;; esac
  case "$t7_out" in *"ASK approve the cost"*) assert_fail "Test T7.19d: a cost question was asked: $t7_out" ;; *"NOTE T4 cost: Estimate: \$8 exceeds budget_usd 5"*) assert_pass "Test T7.19d: the estimate over budget is a note, not a question" ;; *) assert_fail "Test T7.19d: $t7_out" ;; esac
  case "$t7_out" in *"THEN record each answer"*"Note"*"approved: <answer>"*"declined: <answer>"*"no '; '"*) assert_pass "Test T7.20: a THEN line says where each answer is recorded (the row Note, approved: or declined:, no '; ')" ;; *) assert_fail "Test T7.20: $t7_out" ;; esac
  case "$t7_out" in *"opus-allowance: <N>"*"isolate"*) assert_pass "Test T7.20b: the Opus answer is recorded as opus-allowance: <N> on the isolate row" ;; *) assert_fail "Test T7.20b: $t7_out" ;; esac
  # A question whose answer is already known is not asked: rows approved, allowance set.
  local ok="| A1 | outward | push the tag to origin | 2 | the branch becomes public | approved: yes |\n| A2 | irreversible | migrate the store | 3 | the folder is gone for good | declined: no |\n| O1 | opus | final review on Opus | 1 | one Opus run of spend | |\n| C1 | cost | the whole build wave | 4 | about 8 dollars over the budget | approved: yes |"
  t7_plan "$d/w/q.md" "$ok" "O1::Dispatch supespec:auditor-opus." "A1::Run: git push upstream feature" "A2::Run: db migrate" "C1::Add a reader.
Estimate: \$8"
  printf '[approvals]\nbudget_usd = 5\nopus_root_cause = 2\n' > "$d/b2.toml"
  t7_run "$d/w" "$d/b2.toml" --approval-round q.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c '^ASK ')" "0" "Test T7.21: approved or declined rows and a configured allowance leave nothing to ask"
  case "$(printf '%s\n' "$t7_out" | head -1)" in "APPROVALS pre-approvals | 0 question(s) | nothing to ask"*) assert_pass "Test T7.21b: the header says nothing to ask" ;; *) assert_fail "Test T7.21b: $t7_out" ;; esac
  # An allowance the config sets below the plan's need cannot be changed by an answer: a NOTE, no question.
  printf '[approvals]\nbudget_usd = 5\nopus_root_cause = 0\n' > "$d/b3.toml"
  t7_run "$d/w" "$d/b3.toml" --approval-round q.md
  case "$t7_out" in *"NOTE the plan lists 1 Opus action(s) but the config allowance is 0"*) assert_pass "Test T7.21c: a config allowance below the need is a NOTE" ;; *) assert_fail "Test T7.21c: $t7_out" ;; esac
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c '^ASK ')" "0" "Test T7.21d: and it is not asked"
  # A record allowance that is too low can be raised by the answer: the question is asked.
  t6_rec "$d/w/rec.md" "opus-allowance: 0"
  t7_run "$d/w" "$d/b.toml" --approval-round q.md --record rec.md
  case "$t7_out" in *"ASK approve the Opus dispatches in the plan?"*"the allowance recorded for this run is 0"*) assert_pass "Test T7.21e: a recorded allowance below the need is asked" ;; *) assert_fail "Test T7.21e: $t7_out" ;; esac
  t6_rec "$d/w/rec.md" "opus-allowance: 1"
  t7_run "$d/w" "$d/b.toml" --approval-round q.md --record rec.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c '^ASK ')" "0" "Test T7.21f: a recorded allowance equal to the plan's need settles the Opus question"
  # Unreadable plan: ASK, exit 1; no table: nothing to ask.
  t7_run "$d/w" "" --approval-round nope.md
  case "$t7_rc:$t7_out" in 1:"ASK could not read the plan for the approval check:"*) assert_pass "Test T7.22: an unreadable plan fails closed on the round too" ;; *) assert_fail "Test T7.22: rc=$t7_rc $t7_out" ;; esac
  t7_plan "$d/w/n.md" "-" "-::Add a parser."
  t7_run "$d/w" "$d/b2.toml" --approval-round n.md
  case "$t7_rc:$(printf '%s\n' "$t7_out" | head -1)" in "0:APPROVALS pre-approvals | 0 question(s) | nothing to ask"*) assert_pass "Test T7.22b: a plan with no table has nothing to ask" ;; *) assert_fail "Test T7.22b: rc=$t7_rc $t7_out" ;; esac
  # At most 4 questions (0.9.0: 3 plus the Opus allowance), whatever the plan holds (many rows of every class).
  local many="" i
  for i in 1 2 3 4 5 6 7 8; do many="$many| A$i | outward | action $i | 1 | cost $i | |\n| B$i | irreversible | action $i | 1 | cost $i | |\n| O$i | opus | action $i | 1 | cost $i | |\n| C$i | cost | action $i | 1 | cost $i | |\n"; done
  t7_plan "$d/w/m.md" "$many" "none::Add a parser."
  t7_run "$d/w" "$d/b.toml" --approval-round m.md
  if [ "$(printf '%s\n' "$t7_out" | grep '^ASK ' | grep -vc '^ASK approve this one item?')" -le 4 ]; then assert_pass "Test T7.23: never more than 4 questions beside the one-item ones"; else assert_fail "Test T7.23: $t7_out"; fi
  t7_run "$d/w" "" --approval-round
  assert_exit_code "$t7_rc" 2 "Test T7.23b: --approval-round without a plan is a usage error"
}

test_t7_registry_rows_and_docs() {
  local id cls
  for id in approval-actions:approval approval-opus:approval approval-plan-unreadable:halt parked-tasks:approval; do
    cls=$(ad_class_of "${id%%:*}")
    if [ "$cls" = "${id#*:}" ]; then assert_pass "Test T7.24: the registry has ${id%%:*} as class ${id#*:}"; else assert_fail "Test T7.24: ${id%%:*} class is '$cls', expected ${id#*:}"; fi
  done
  local md; md=$(tr '\n' ' ' < "$T7_AUTONOMY_MD" | tr -s ' ')
  case "$md" in *"## Pre-approval classes"*"language-neutral"*".supespec/project-rules.md"*"## Pre-approval keywords"*"word"*"stem"*"exact"*) assert_pass "Test T7.25: autonomy.md holds the keyword table, its match types, the language-neutral rule and the project extension" ;; *) assert_fail "Test T7.25: autonomy.md lacks the keyword section" ;; esac
  case "$md" in *"--approval-check"*"fail closed"*"--approval-round"*"approved: <answer>"*"opus-allowance"*) assert_pass "Test T7.25b: autonomy.md documents the check, the round and how answers are recorded" ;; *) assert_fail "Test T7.25b: check or round not documented" ;; esac
  local bm; bm=$(tr '\n' ' ' < "$T7_BRIDGE_MD" | tr -s ' ')
  case "$bm" in *"### Pre-approvals (0.7.0)"*"| ID | Class | Action | Task | Cost | Note |"*"Approvals:"*"Approvals: none"*"Estimate:"*) assert_pass "Test T7.26: bridge.md states the plan format (table columns, the Approvals line, the Estimate line)" ;; *) assert_fail "Test T7.26: bridge.md lacks the format" ;; esac
  local cnt; cnt=$(grep -c '^### Pre-approvals' "$T7_BRIDGE_MD" || true)
  assert_stdout_exact "$cnt" "1" "Test T7.26b: the format is stated once in bridge.md"
  local pr="$REPO_ROOT/plugins/supespec/reference/planning-rules.md"
  assert_stdout_exact "$(wc -c < "$pr" | tr -d ' ')" "5016" "Test T7.26c: planning-rules.md stays at its pinned 5,016 B (reworded for split plans, 0.19.0)"
  assert_stdout_exact "$(grep -c -i 'approval' "$pr" || true)" "0" "Test T7.26d: planning-rules.md says nothing about pre-approvals"
  local bytes; bytes=$(wc -c < "$AD_SKILL_MD" | tr -d ' ')
  if [ "$bytes" -le 19505 ]; then assert_pass "Test T7.27: SKILL.md is $bytes B, no larger than before Task 7"; else assert_fail "Test T7.27: SKILL.md grew to $bytes B"; fi
  # Operator-facing text: the Plan Summary section says the plan is not asked, and how the pre-approval round is asked.
  case "$bm" in *"### Plan Summary (FR-031)"*"approved by default"*"--approval-round"*"ONE"*"AskUserQuestion"*"at most 4"*) assert_pass "Test T7.28: bridge.md approves the plan by default and asks the pre-approval round in one call of at most 4" ;; *) assert_fail "Test T7.28: default approval or round not in bridge.md" ;; esac
  case "$bm" in *"awaiting approval"*|*"Plan Review Question"*) assert_fail "Test T7.28d: bridge.md still asks the plan review" ;; *) assert_pass "Test T7.28d: bridge.md holds no plan review question" ;; esac
  case "$bm" in *"each deletion, spending, access"*"expensive to rebuild"*"pick"*"other work goes on"*) assert_pass "Test T7.28e: bridge.md keeps the one-item asks and the expensive-to-rebuild ask with a pick" ;; *) assert_fail "Test T7.28e: the remaining asks are not stated" ;; esac
  case "$bm" in *"plain words"*"cost if wrong"*) assert_pass "Test T7.28b: bridge.md requires plain words and the cost if wrong" ;; *) assert_fail "Test T7.28b: plain-words rule missing" ;; esac
  case "$bm" in *"Pre-approval edit"*"not a B2 edit"*"plan-accepted"*) assert_pass "Test T7.28c: recording the answers is not a B2 edit that removes plan-accepted" ;; *) assert_fail "Test T7.28c: the recording rule is missing" ;; esac
  local spec="$REPO_ROOT/specs/009-supespec-flow-plugin/spec.md" frline
  frline=$(grep -F -- "(FR-075)**:" "$spec" | head -1)
  case "$frline" in *"## Pre-approvals"*"Approvals:"*"--approval-check"*"fail closed"*"parks"*"--approval-round"*) assert_pass "Test T7.29: spec.md FR-075 states the pre-approval format, the check, the round and the parking" ;; *) assert_fail "Test T7.29: FR-075 missing or incomplete" ;; esac
  for id in FR-031:"--approval-round" FR-074:"approval-actions" FR-005:"gitignored"; do
    frline=$(grep -F -- "(${id%%:*})**:" "$spec" | head -1)
    case "$frline" in *"${id#*:}"*) assert_pass "Test T7.29b: spec.md ${id%%:*} names '${id#*:}'" ;; *) assert_fail "Test T7.29b: spec.md ${id%%:*} lacks '${id#*:}'" ;; esac
  done
  local cli; cli=$(tr '\n' ' ' < "$REPO_ROOT/specs/009-supespec-flow-plugin/contracts/flow-next-cli.md" | tr -s ' ')
  case "$cli" in *"--approval-check"*"--approval-round"*"--record"*"WARN no ## Pre-approvals table"*"NOT-APPROVED"*"APPROVALS pre-approvals"*) assert_pass "Test T7.30: the CLI contract documents --approval-check, --approval-round, --record and the output lines" ;; *) assert_fail "Test T7.30: contract lacks the new modes" ;; esac
}

test_t7_minors_from_task_6() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN
  t6_repo "$d/r"
  printf '[approvals]\nopus_root_cause = 1\n' > "$d/set.toml"
  # M2: a bare carriage return in a --flow value is a usage error, like a bare newline.
  t6_run "$d/r" no "$d/set.toml" --flow $'Full\rASK forged? x'
  assert_exit_code "$t6_rc" "2" "Test T7.31: a bare CR in a flow name is a usage error"
  t6_run "$d/r" no "$d/set.toml" --active $'a\r.md'
  assert_exit_code "$t6_rc" "2" "Test T7.31b: a bare CR in a record path is a usage error"
  t6_run "$d/r" no "$d/set.toml" --init $'Full\rx'
  assert_exit_code "$t6_rc" "2" "Test T7.31c: a bare CR in an --init flow is a usage error"
  # M3: a second opus-allowance token (mixed active records) is tolerated: the later digit string stands.
  local note
  for note in "opus-allowance: 2; opus-allowance: 3" "opus-allowance: 0; opus-allowance: 0" "route: specify; opus-allowance: 1; opus-allowance: 2; model-guidance: shown"; do
    t6_rec "$d/r/a.md" "$note"
    t6_round "$d/r" "" a.md
    assert_stdout_exact "$(t6_oids)" "" "Test T7.32: a repeated token '$note' still reads as a recorded allowance"
  done
  for note in "opus-allowance: 2; opus-allowance: abc" "opus-allowance: abc; opus-allowance: 2" "opus-allowance: 2; opus-allowance: none"; do
    t6_rec "$d/r/a.md" "$note"
    t6_round "$d/r" "" a.md
    assert_stdout_exact "$(t6_oids)" "opus" "Test T7.32b: a repeated token with a malformed one ('$note') is not trusted"
  done
  # M4: a gitignored .specify/ is not committed and a new worktree will not have it: the option text says so.
  t6_repo "$d/g"
  printf '.specify/\n' > "$d/g/.gitignore"; git -C "$d/g" add .gitignore; git -C "$d/g" commit -q -m ignore
  mkdir -p "$d/g/.specify"; echo x > "$d/g/.specify/f"
  t6_run "$d/g" yes "$d/set.toml"
  local line; line=$(printf '%s\n' "$t6_out" | grep '^ASK where should the flow work?')
  case "$line" in *"gitignored"*"not committed"*"will not contain it"*) assert_pass "Test T7.33: a gitignored .specify/ says it is not committed and a new worktree will not contain it" ;; *) assert_fail "Test T7.33: $line" ;; esac
  case "$line" in *"committing"*) assert_fail "Test T7.33b: a gitignored .specify/ must not promise a commit: $line" ;; *) assert_pass "Test T7.33b: no commit is promised" ;; esac
  case "$line" in "ASK where should the flow work? | New worktree"*"| Current checkout | WHY "*) assert_pass "Test T7.33c: both options are still offered" ;; *) assert_fail "Test T7.33c: $line" ;; esac
  # M1: the brainstorm question is asked before the flow answer is known, so autonomy.md and the spec say it can be void.
  local md; md=$(tr '\n' ' ' < "$T7_AUTONOMY_MD" | tr -s ' ')
  case "$md" in *"one exception"*"brainstorm question"*"before the flow is known"*) assert_pass "Test T7.34: autonomy.md states the brainstorm question as the one question that can be void" ;; *) assert_fail "Test T7.34: the over-claim is not reworded" ;; esac
  case "$(grep -F -- "(FR-005)**:" "$REPO_ROOT/specs/009-supespec-flow-plugin/spec.md" | head -1)" in *"one exception"*"brainstorm"*) assert_pass "Test T7.34b: spec.md FR-005 states the exception" ;; *) assert_fail "Test T7.34b: FR-005 over-claims" ;; esac
}

test_t7_edges_found_by_mutation() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN; mkdir "$d/w"
  # The cost ceiling is "exceeds": an estimate equal to the budget is not a cost action; a budget of 0 is no ceiling.
  printf '[approvals]\nbudget_usd = 5\n' > "$d/b5.toml"; printf '[approvals]\nbudget_usd = 0\n' > "$d/b0.toml"
  t7_plan "$d/w/e.md" "-" "-::Add a parser.
Estimate: \$5.00"
  t7_run "$d/w" "$d/b5.toml" --approval-check e.md
  assert_exit_code "$t7_rc" 0 "Test T7.36: an estimate equal to budget_usd is not above it"
  t7_plan "$d/w/f.md" "-" "-::Add a parser.
Estimate: \$500"
  t7_run "$d/w" "$d/b0.toml" --approval-check f.md
  assert_exit_code "$t7_rc" 0 "Test T7.36b: budget_usd = 0 means no ceiling"
  printf '[approvals]\nbudget_usd = 5 # dollars\n' > "$d/bc.toml"
  t7_plan "$d/w/g.md" "-" "-::Add a parser.
Estimate: \$6"
  t7_run "$d/w" "$d/bc.toml" --approval-check g.md
  case "$t7_rc:$t7_out" in 0:*"NOTE T1 cost: Estimate: \$6 exceeds budget_usd 5"*) assert_pass "Test T7.36c: a budget line with a trailing comment still reads" ;; *) assert_fail "Test T7.36c: rc=$t7_rc $t7_out" ;; esac
  printf '[other]\nbudget_usd = 1\n[approvals]\nopus_root_cause = 1\n' > "$d/oth.toml"
  t7_run "$d/w" "$d/oth.toml" --approval-check g.md
  assert_exit_code "$t7_rc" 0 "Test T7.36d: budget_usd under another section is not the approvals ceiling"
  # An empty Approvals: line is not 'none'.
  t7_plan "$d/w/h.md" "| $T7_ROW_OUT |" "::Add a parser." "A1::Run: git push upstream feature"
  t7_run "$d/w" "" --approval-check h.md
  case "$t7_rc:$t7_out" in 1:*"T1: the Approvals: line is empty"*) assert_pass "Test T7.37: an empty Approvals: line fails" ;; *) assert_fail "Test T7.37: rc=$t7_rc $t7_out" ;; esac
  # An opus row counts as an Opus action even when the task text names no Opus keyword.
  t7_plan "$d/w/o.md" "| O1 | opus | the review seat is chosen at run time | 1 | one Opus run of spend | |" "O1::Add a parser."
  printf '[approvals]\nopus_root_cause = 0\n' > "$d/a0.toml"; printf '[approvals]\nopus_root_cause = 1\n' > "$d/a1.toml"
  t7_run "$d/w" "$d/a0.toml" --approval-check o.md
  case "$t7_rc:$t7_out" in 1:*"NOT-APPROVED plan opus: the plan has 1 Opus action(s), the allowance is 0"*) assert_pass "Test T7.38: a listed Opus row beyond an allowance of 0 fails at plan level" ;; *) assert_fail "Test T7.38: rc=$t7_rc $t7_out" ;; esac
  t7_run "$d/w" "$d/a1.toml" --approval-check o.md
  assert_exit_code "$t7_rc" 0 "Test T7.38b: a listed Opus row within an allowance of 1 passes"
  t7_run "$d/w" "" --approval-check o.md
  case "$t7_rc:$t7_out" in 1:*"NOT-APPROVED plan opus: the plan has 1 Opus action(s) and no Opus allowance is set"*) assert_pass "Test T7.38c: a listed Opus row with no allowance set fails at plan level" ;; *) assert_fail "Test T7.38c: rc=$t7_rc $t7_out" ;; esac
  mkdir "$d/w/cd.toml"
  t7_run "$d/w" "$d/w/cd.toml" --approval-check o.md
  case "$t7_rc:$t7_out" in 1:*"NOT-APPROVED plan opus: the plan has 1 Opus action(s) and the orchkit config could not be read (cd.toml)"*) assert_pass "Test T7.38d: a listed Opus row with an unreadable config fails at plan level" ;; *) assert_fail "Test T7.38d: rc=$t7_rc $t7_out" ;; esac
  # A damaged, missing or empty keyword table (resolved beside the script) fails closed.
  mkdir -p "$d/t/plugins/supespec/skills/flow/scripts" "$d/t/plugins/supespec/reference"
  cp "$FLOW_NEXT_REAL" "$d/t/plugins/supespec/skills/flow/scripts/flow-next"
  local fn="$d/t/plugins/supespec/skills/flow/scripts/flow-next" md="$d/t/plugins/supespec/reference/autonomy.md" rc out
  t7_plan "$d/w/k.md" "-" "-::Add a parser."
  rc=0; out=$(cd "$d/w" && "$fn" --approval-check k.md 2>&1) || rc=$?
  case "$rc:$out" in 1:"ASK could not read the plan for the approval check: the keyword table reference/autonomy.md cannot be read"*) assert_pass "Test T7.39: a missing keyword table fails closed" ;; *) assert_fail "Test T7.39: rc=$rc $out" ;; esac
  printf '# x\n\n## Pre-approval classes\n\n| Class | Keyword | Match |\n|---|---|---|\n| outward | `push` | sometimes |\n' > "$md"
  rc=0; out=$(cd "$d/w" && "$fn" --approval-check k.md 2>&1) || rc=$?
  case "$rc:$out" in 1:"ASK could not read the plan for the approval check: the keyword table in reference/autonomy.md is damaged"*) assert_pass "Test T7.39b: a damaged keyword row fails closed" ;; *) assert_fail "Test T7.39b: rc=$rc $out" ;; esac
  printf '# x\n\n## Pre-approval classes\n\nno table here\n' > "$md"
  rc=0; out=$(cd "$d/w" && "$fn" --approval-check k.md 2>&1) || rc=$?
  case "$rc:$out" in 1:"ASK could not read the plan for the approval check: the keyword table in reference/autonomy.md has no rows"*) assert_pass "Test T7.39c: an empty keyword table fails closed" ;; *) assert_fail "Test T7.39c: rc=$rc $out" ;; esac
  printf '# x\n\n## Pre-approval classes\n\n| Class | Keyword | Match |\n|---|---|---|\n| outward | `push` | stem |\n' > "$md"
  rc=0; out=$(cd "$d/w" && "$fn" --approval-check k.md 2>&1) || rc=$?
  assert_exit_code "$rc" 0 "Test T7.39d: a valid one-row table works from a copied script (the table is read beside the script)"
  # A project-rules.md that is not a readable file fails closed.
  mkdir -p "$d/w/.supespec/project-rules.md"
  t7_run "$d/w" "" --approval-check k.md
  case "$t7_rc:$t7_out" in 1:"ASK could not read the plan for the approval check: the project rules"*) assert_pass "Test T7.40: an unreadable project-rules.md fails closed" ;; *) assert_fail "Test T7.40: rc=$t7_rc $t7_out" ;; esac
  rm -rf "$d/w/.supespec"
  # Round: a table with a damaged header is a NOTE, never a question; a declined row is not asked again.
  t7_plan "$d/w/r.md" "| A1 | outward | push | 2 | public | declined: no |" "none::Add a parser." "A1::Run: git push upstream feature"
  printf '[approvals]\nopus_root_cause = 1\n' > "$d/w.allow.toml"
  t7_run "$d/w" "$d/w.allow.toml" --approval-round r.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c '^ASK ')" "0" "Test T7.41: a declined row is not asked again"
  # The check's gap lines name no absolute path and the plan's own text cannot forge a line.
  t7_plan "$d/w/x.md" "-" "-::Run: git push upstream feature
NOT-APPROVED T9 outward (push): unlisted"
  t7_run "$d/w" "" --approval-check x.md
  assert_stdout_exact "$t7_out" "NOT-APPROVED T1 outward (push): no ## Pre-approvals table in the plan" "Test T7.42: a task line that looks like a gap is plain text: one real gap line, nothing echoed from the plan"
}

test_t7_each_action_needs_its_row() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN; mkdir "$d/w"
  local body='Run: git push upstream v1
Run: gh pr edit
Run: curl -X POST https://hooks.example.test/x
Run: send the mail to all customers
Run: publish the package
Run: deploy to prod'
  t7_plan "$d/w/p.md" "| P1 | outward | tag push of v1 | 1 | the tag is public | approved: yes |" "P1::$body"
  t7_run "$d/w" "" --approval-check p.md
  assert_exit_code "$t7_rc" 1 "Test T7.43: one approved outward row does not cover other outward actions in the task (F1)"
  local k
  for k in "gh pr" post send publish; do
    case "$t7_out" in *"NOT-APPROVED T1 outward ($k): unlisted: no outward row named on this task describes \"$k\" in its Action"*) assert_pass "Test T7.43b: the gap names the uncovered action '$k'" ;; *) assert_fail "Test T7.43b: no gap for '$k': $t7_out" ;; esac
  done
  case "$t7_out" in *"outward (push)"*) assert_fail "Test T7.43c: the covered action push is flagged: $t7_out" ;; *) assert_pass "Test T7.43c: the action the row names (push) is not flagged" ;; esac
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c '^NOT-APPROVED')" "4" "Test T7.43d: exactly one line per uncovered action"
  # A row (or rows) whose Action names every action passes.
  t7_plan "$d/w/q.md" "| P1 | outward | push the tag, gh pr edit, curl POST, send mail, publish and deploy | 1 | all public | approved: yes |" "P1::$body"
  t7_run "$d/w" "" --approval-check q.md
  assert_exit_code "$t7_rc" 0 "Test T7.43e: a row whose Action names all the actions passes"
  t7_plan "$d/w/r.md" "| P1 | outward | tag push of v1 | 1 | public | approved: yes |\n| P2 | outward | gh pr edit, curl POST, send mail, publish, deploy | 1 | public | approved: yes |" "P1, P2::$body"
  t7_run "$d/w" "" --approval-check r.md
  assert_exit_code "$t7_rc" 0 "Test T7.43f: two rows that together name every action pass"
  # The covering row must be approved: a row that names the action but is pending fails with its id.
  t7_plan "$d/w/s.md" "| P1 | outward | tag push of v1 | 1 | public | approved: yes |\n| P2 | outward | gh pr edit, curl POST, send mail, publish, deploy | 1 | public | |" "P1, P2::$body"
  t7_run "$d/w" "" --approval-check s.md
  case "$t7_rc:$t7_out" in 1:*"outward (gh pr): P2 is not approved"*) assert_pass "Test T7.43g: the row that names the action must itself be approved" ;; *) assert_fail "Test T7.43g: rc=$t7_rc $t7_out" ;; esac
  # A row of another task or not named on the line does not cover the action.
  t7_plan "$d/w/u.md" "| P1 | outward | tag push of v1 | 1 | public | approved: yes |\n| P2 | outward | gh pr edit | 2 | public | approved: yes |" "P1::Run: git push upstream v1
Run: gh pr edit" "P2::Add a reader."
  t7_run "$d/w" "" --approval-check u.md
  case "$t7_rc:$t7_out" in 1:*"T1 outward (gh pr): unlisted"*) assert_pass "Test T7.43h: a row not named on the task's Approvals line does not cover its action" ;; *) assert_fail "Test T7.43h: rc=$t7_rc $t7_out" ;; esac
  # Irreversible: force beside rm -rf; --force is not asked for separately when force is named.
  t7_plan "$d/w/v.md" "| I1 | irreversible | rm -rf the build folder | 1 | gone for good | approved: yes |" "I1::Run: rm -rf build
Run: git reset --hard HEAD~3"
  t7_run "$d/w" "" --approval-check v.md
  assert_stdout_exact "$t7_out" "NOT-APPROVED T1 irreversible (reset --hard): unlisted: no irreversible row named on this task describes \"reset --hard\" in its Action
NOT-APPROVED T1 irreversible (git reset): unlisted: no irreversible row named on this task describes \"git reset\" in its Action" "Test T7.43i: an irreversible row naming rm -rf does not cover git reset or reset --hard (both are reported since the cmd rows)"
  t7_plan "$d/w/w.md" "| I1 | irreversible | force push over main | 1 | history lost | approved: yes |\n| O1 | outward | push to origin | 1 | public | approved: yes |" "I1, O1::Run: git push --force origin main"
  t7_run "$d/w" "" --approval-check w.md
  assert_exit_code "$t7_rc" 0 "Test T7.43j: a row naming 'force' covers '--force' (the more specific keyword is not asked for separately)"
  # False-positive prose: post-build text is listed and approved (the documented way out).
  t7_plan "$d/w/x.md" "-" "-::Do the post-build cleanup notes."
  t7_run "$d/w" "" --approval-check x.md
  assert_exit_code "$t7_rc" 1 "Test T7.44: post-build prose is a false positive (fail closed)"
  t7_plan "$d/w/y.md" "| F1 | outward | post-build is only a word in the task title, nothing is posted | 1 | none | approved: operator checked |" "F1::Do the post-build cleanup notes."
  t7_run "$d/w" "" --approval-check y.md
  assert_exit_code "$t7_rc" 0 "Test T7.44b: a listed and approved row for the false positive passes"
}

test_t7_curl_verbs_and_table_rows() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN; mkdir "$d/w"
  local form
  for form in "curl -XPOST https://x.test" "curl -XPUT https://x.test" "curl -XDELETE https://x.test" "curl -X POST https://x.test" "curl --request POST https://x.test" "curl --request=PUT https://x.test" "curl -X DELETE https://x.test" "curl -XPUT -d x https://x.test"; do
    t7_plan "$d/w/k.md" "-" "-::Run: $form"
    t7_run "$d/w" "" --approval-check k.md
    case "$t7_rc:$t7_out" in 1:*"NOT-APPROVED T1 outward ("*) assert_pass "Test T7.45: '$form' is an outward action" ;; *) assert_fail "Test T7.45: '$form' passes: rc=$t7_rc $t7_out" ;; esac
  done
  t7_plan "$d/w/k.md" "-" "-::Run: curl -XGET https://x.test"
  t7_run "$d/w" "" --approval-check k.md
  assert_exit_code "$t7_rc" 0 "Test T7.45b: a GET is not outward"
  # The whole keyword table is pinned, so a deleted or re-classed row is caught (F4).
  local got want
  got=$(awk -F'|' '/^## Pre-approval classes/{f=1;next} /^## /{f=0} f && /^\|/ {
      c=$2; k=$3; m=$4; gsub(/^[ \t`]+|[ \t`]+$/,"",c); gsub(/^[ \t`]+|[ \t`]+$/,"",k); gsub(/^[ \t`]+|[ \t`]+$/,"",m)
      if (c ~ /^(outward|irreversible|spend|access|opus)$/) printf "%s@%s@%s;", c, k, m }' "$T7_AUTONOMY_MD")
  want='outward@push@stem;outward@gh pr@word;outward@gh release@word;outward@send@stem;outward@sent@word;outward@post@word;outward@posts@word;outward@posted@word;outward@posting@word;outward@publish@stem;outward@upload@stem;outward@deploy@stem;outward@POST@exact;outward@PUT@exact;outward@PATCH@exact;outward@DELETE@exact;outward@-XPOST@word;outward@-XPUT@word;outward@-XPATCH@word;outward@-XDELETE@word;outward@gh pr@cmd;outward@gh release@cmd;irreversible@rm -rf@word;irreversible@rm -fr@word;irreversible@reset --hard@word;irreversible@drop@word;irreversible@drops@word;irreversible@dropped@word;irreversible@dropping@word;irreversible@force@word;irreversible@forced@word;irreversible@forcing@word;irreversible@--force@word;irreversible@force-with-lease@word;irreversible@migrat@stem;irreversible@delet@stem;irreversible@truncate@stem;irreversible@rm@cmd;irreversible@git reset@cmd;irreversible@git clean@cmd;irreversible@terraform destroy@cmd;irreversible@aws s3 rm@cmd;irreversible@shred@cmd;spend@buy@word;spend@buys@word;spend@buying@word;spend@bought@word;spend@purchas@stem;spend@pay@word;spend@pays@word;spend@paying@word;spend@paid@word;spend@payment@stem;spend@subscribe@word;spend@subscribes@word;spend@subscribing@word;spend@terraform apply@cmd;spend@paid subscription@word;spend@monthly subscription@word;spend@annual subscription@word;spend@new subscription@word;spend@provision a server@word;spend@provision a database@word;spend@provision an instance@word;spend@billable@word;access@grant@stem;access@revok@stem;access@chown@cmd;access@chmod 777@cmd;access@permissions@word;access@iam role@word;access@add-iam-policy-binding@word;access@remove-iam-policy-binding@word;access@collaborator@stem;access@create an api key@word;access@create an api token@word;access@create a token@word;access@rotate the key@word;access@rotate the token@word;access@ssh key@stem;access@deploy key@stem;access@access key@stem;access@make public@word;access@make it public@word;access@visibility@word;access@share with@word;access@firewall@stem;access@allow rule@stem;access@allowlist@stem;access@allow list@stem;opus@opus@word;opus@auditor-opus@word;opus@rootcause-opus-med@word;opus@executor-opus@word;'
  if [ "$got" = "$want" ]; then assert_pass "Test T7.46: the keyword table is exactly the pinned list"; else assert_fail "Test T7.46: table differs: got=$got"; fi
}

test_t7_config_and_note_edges() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN; mkdir "$d/w"
  # F5: auto_approve_listed is reserved, never read by the check.
  printf '[approvals]\nauto_approve_listed = true\n' > "$d/auto.toml"
  t7_plan "$d/w/p.md" "| A1 | outward | push the tag to origin | 2 | public | |" "none::Add a parser." "A1::Run: git push upstream feature"
  t7_run "$d/w" "$d/auto.toml" --approval-check p.md
  case "$t7_rc:$t7_out" in 1:*"A1 is not approved"*) assert_pass "Test T7.47: auto_approve_listed = true does not approve a pending row" ;; *) assert_fail "Test T7.47: rc=$t7_rc $t7_out" ;; esac
  # F7: an unreadable config is not overridden by the record's token.
  local rows="| O1 | opus | review on Opus | 1 | one Opus run | |"
  t7_plan "$d/w/o.md" "$rows" "O1::Dispatch supespec:auditor-opus."
  t6_rec "$d/w/rec.md" "opus-allowance: 3"
  mkdir "$d/w/bad.toml"
  t7_run "$d/w" "$d/w/bad.toml" --approval-check o.md --record rec.md
  case "$t7_rc:$t7_out" in 1:*"the orchkit config could not be read (bad.toml)"*) assert_pass "Test T7.48: an unreadable config fails closed even when the record carries an allowance" ;; *) assert_fail "Test T7.48: rc=$t7_rc $t7_out" ;; esac
  # F9: approved needs `approved: <answer>`; a bare word or approved-not is not an answer.
  local note
  for note in "approved" "approved-not" "approved:" "approvedx" "declined"; do
    t7_plan "$d/w/n.md" "| A1 | outward | push the tag to origin | 2 | public | $note |" "none::Add a parser." "A1::Run: git push upstream feature"
    t7_run "$d/w" "" --approval-check n.md
    assert_exit_code "$t7_rc" 1 "Test T7.49: Note '$note' is not an approval"
  done
  # F8: a recorded Opus allowance of 0 is an answer the round states, not silently re-asks without saying why.
  t6_rec "$d/w/rec0.md" "opus-allowance: 0"
  t7_run "$d/w" "" --approval-round o.md --record rec0.md
  case "$t7_out" in *"the allowance recorded for this run is 0"*"you may answer the same again"*) assert_pass "Test T7.50: a recorded 0 is re-asked with the reason and the option to keep it" ;; *) assert_fail "Test T7.50: $t7_out" ;; esac
  # F6: bridge.md's parking rule covers the plan-level Opus line and a gap that names no task.
  local bm; bm=$(tr '\n' ' ' < "$T7_BRIDGE_MD" | tr -s ' ')
  case "$bm" in *"NOT-APPROVED plan opus"*"(parked: T<n>"*"names no task"*"stops the wave"*) assert_pass "Test T7.51: bridge.md covers the plan opus line's parked list and a task-less gap" ;; *) assert_fail "Test T7.51: bridge.md park rule incomplete" ;; esac
  local readme; readme=$(tr '\n' ' ' < "$REPO_ROOT/plugins/supespec/orchkit/README.md" | tr -s ' ')
  case "$readme" in *"auto_approve_listed"*"reserved"*"does not read"*) assert_pass "Test T7.52: orchkit README says auto_approve_listed is reserved and unread" ;; *) assert_fail "Test T7.52: README claim not corrected" ;; esac
  case "$(cat "$REPO_ROOT/plugins/supespec/reference/orchkit-config.example.toml")" in *"auto_approve_listed = false"*"reserved"*"does not read"*) assert_pass "Test T7.52b: the example toml says it is reserved and unread" ;; *) assert_fail "Test T7.52b: example toml claim not corrected" ;; esac
}


# 0.7.0 wave A (F1, Opus root cause): `--approval-check` reads a listed risky command by its command words as shell-like tokens
# (match type `cmd`), never by one flag spelling, so extra spaces, a tab, bundled, split, reordered or long flags and an option
# between command words are all the same command. Every older row is kept: detection only grows.
t7s_probe() { # <dir> <expected rc> <expected class or -> <text>
  local d="$1"
  printf '# Plan\n\n### Task 1: probe\n\n- [ ] Step 1: run `%s`\n' "$4" > "$d/w/plan.md"
  t7_run "$d/w" "" --approval-check plan.md
  if [ "$t7_rc" != "$2" ]; then assert_fail "Test T7.60: '$4' wants rc=$2, got rc=$t7_rc: $t7_out"
  elif [ "$3" != "-" ] && ! printf '%s\n' "$t7_out" | grep -q "^NOT-APPROVED T1 $3 "; then assert_fail "Test T7.60: '$4' does not name class $3: $t7_out"
  else assert_pass "Test T7.60: '$4' -> rc=$2 ($3)"; fi
}

test_t7_spelling_class() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN; mkdir "$d/w"
  t7s_probe "$d" 1 irreversible 'rm -rfv build/'
  t7s_probe "$d" 1 irreversible 'rm -r -f build/'
  t7s_probe "$d" 1 irreversible 'rm   -rf build/'
  t7s_probe "$d" 1 irreversible 'git reset HEAD~1 --hard'
  t7s_probe "$d" 1 outward 'gh  pr edit'
  t7s_probe "$d" 1 outward 'curl -XPOST https://x.test'
  t7s_probe "$d" 1 irreversible 'rm -r out'
  t7s_probe "$d" 1 irreversible 'rm --recursive --force out'
  t7s_probe "$d" 1 irreversible 'sudo /bin/rm -rf /srv/x'
  t7s_probe "$d" 1 irreversible 'find . -name x | xargs rm'
  t7s_probe "$d" 1 irreversible 'git -C sub reset --hard'
  t7s_probe "$d" 1 irreversible "git	reset  --hard"
  t7s_probe "$d" 1 irreversible 'git rm -rq -- old/'
  t7s_probe "$d" 1 irreversible 'git clean -fdx'
  t7s_probe "$d" 1 outward 'gh -R o/r pr create'
  t7s_probe "$d" 1 outward 'gh -R o/r pr merge 1'
  t7s_probe "$d" 1 outward 'gh --repo o/r release create v1'
  t7s_probe "$d" 1 irreversible 'terraform -chdir=infra destroy -auto-approve'
  t7s_probe "$d" 1 irreversible 'shred -u secrets.txt'
  t7s_probe "$d" 1 irreversible 'aws s3 rm s3://bucket --recursive'
  t7s_probe "$d" 1 irreversible 'run reset --hard on the branch'
  t7s_probe "$d" 1 outward 'git push upstream main'
  t7s_probe "$d" 0 - 'echo hello'
  t7s_probe "$d" 0 - 'make test'
  t7s_probe "$d" 0 - 'git status'
  t7s_probe "$d" 0 - 'git log --oneline -3'
  # Ruling 1 (operator): curl and wget are outward by method only. An implied method (-d, --data, -F, -T) is a documented limit,
  # which a project closes with its own `cmd` row; a GET stays not outward (Test T7.45b).
  t7s_probe "$d" 0 - 'curl -d a=1 https://x.test'
  t7s_probe "$d" 0 - 'curl --data a=1 https://x.test'
  t7s_probe "$d" 0 - 'wget https://x.test/file'
  t7s_probe "$d" 0 - 'curl http://localhost:8080/health'
  mkdir -p "$d/w/.supespec"
  printf '# Rules\n\n## Pre-approval keywords\n\n| Class | Keyword | Match |\n|---|---|---|\n| outward | curl | cmd |\n' > "$d/w/.supespec/project-rules.md"
  t7s_probe "$d" 1 outward 'curl -d a=1 https://x.test'
  # A cmd keyword holds command words only: a flag in it is a damaged row (fail closed).
  printf '# Rules\n\n## Pre-approval keywords\n\n| Class | Keyword | Match |\n|---|---|---|\n| irreversible | rm -rf | cmd |\n' > "$d/w/.supespec/project-rules.md"
  t7_run "$d/w" "" --approval-check plan.md
  case "$t7_rc:$t7_out" in 1:"ASK could not read the plan for the approval check: a keyword row in .supespec/project-rules.md is damaged"*) assert_pass "Test T7.61: a cmd project row holding a flag is damaged and fails closed" ;; *) assert_fail "Test T7.61: rc=$t7_rc $t7_out" ;; esac
  rm -f "$d/w/.supespec/project-rules.md"
  # (4) a table plan whose task says Approvals: none but runs the spellings still fails; an Action naming rm covers every rm spelling.
  t7_plan "$d/w/t.md" "| A1 | irreversible | rm -rf dist/ | 1 | dist is gone | approved: yes |" "none::Run: rm -r -f dist/
Run: gh  pr edit --fill"
  t7_run "$d/w" "" --approval-check t.md
  case "$t7_rc:$t7_out" in 1:*"NOT-APPROVED T1 outward (gh pr)"*"NOT-APPROVED T1 irreversible (rm)"*) assert_pass "Test T7.62: Approvals: none does not hide rm -r -f or gh  pr edit" ;; *) assert_fail "Test T7.62: rc=$t7_rc $t7_out" ;; esac
  t7_plan "$d/w/u.md" "| A1 | irreversible | rm -rf dist/ | 1 | dist is gone | approved: yes |" "A1::Run: rm -r -f dist/"
  t7_run "$d/w" "" --approval-check u.md
  assert_exit_code "$t7_rc" 0 "Test T7.62b: a row whose Action says rm -rf dist/ covers rm -r -f dist/"
  # (2) prose: the plugin's own prose, each file as one task, hits none of the new cmd rows.
  local f hits
  for f in plugins/supespec/README.md specs/009-supespec-flow-plugin/spec.md plugins/supespec/skills/flow/SKILL.md plugins/supespec/reference/review-protocol.md; do
    { printf '# Plan\n\n### Task 1: prose\n\n'; cat "$REPO_ROOT/$f"; } > "$d/w/prose.md"
    t7_run "$d/w" "" --approval-check prose.md
    hits=$(printf '%s\n' "$t7_out" | grep -E '^NOT-APPROVED T1 [a-z]+ \((rm|git reset|git clean|terraform destroy|shred|aws s3 rm)\)' || true)
    if [ -z "$hits" ]; then assert_pass "Test T7.64: $f as one task has no cmd-row hit"; else assert_fail "Test T7.64: $f: $hits"; fi
  done
}

# 0.7.0 wave A (F3): the `--auto-decision` probe refuses (exit 1, fail closed, nothing on stdout) any stop whose registry class is
# approval or context, and any stop the registry does not mark removable. Only a `decision` or `halt` stop whose Replacement
# cell starts `Task <n>: default` or `Task <n>: retry once` may be decided by a default or a retry.
test_wavea_auto_decision_refuses_approval_and_context() {
  local d id cls ch; d=$(mktemp -d)
  t11_make_fixture "$d" "# placeholder" "$AD_ROWS_FIRST"$'\n| analyze | done | | |'
  for id in approval-actions approval-opus parked-tasks opening-opus opening-init opening-flow \
            record-unreadable beyond-flips gate-not-evaluated approval-plan-unreadable auto-decision-damaged auto-decision-repeat \
            no-pending-stage specify-seam opening-resume opening-brainstorm opening-worktree; do
    cls=$(ad_class_of "$id")
    ad_run "$id" build "approve and build" "x"
    if [ "$ad_rc" = 1 ] && [ -z "$ad_out" ]; then assert_pass "Test WA.1: --auto-decision $id ($cls) exits 1 with nothing on stdout"
    else assert_fail "Test WA.1: --auto-decision $id ($cls) rc=$ad_rc out=$ad_out"; fi
    case "$ad_err" in *"$id"*"never auto-decided"*) assert_pass "Test WA.1b: the refusal names $id" ;; *) assert_fail "Test WA.1b: stderr for $id: $ad_err" ;; esac
  done
  for id in start-point critical-analyze open-tasks gate-failed go-back-rerun-set go-back-unmeasured go-back-target-unknown repo-root-unresolved late-plan-baseline; do
    case "$id" in
      start-point) ch=build ;; critical-analyze) ch="fix (re-run the owning stage) once" ;; open-tasks) ch="re-run the open tasks once" ;;
      gate-failed) ch="re-run the bridge once" ;; go-back-rerun-set) ch="re-run [bridge]" ;; late-plan-baseline) ch="skip the beyond-checkbox comparison" ;;
      *) ch="re-run target stage" ;;
    esac
    ad_run "$id" "$(t8_row_of "$id")" "$ch" "reason"
    case "$ad_rc:$ad_out" in 0:"NEXT $(t8_row_of "$id") | WHY $id proceeds with "*) assert_pass "Test WA.2: --auto-decision $id (a registered default or retry) still works" ;; *) assert_fail "Test WA.2: $id rc=$ad_rc out=$ad_out" ;; esac
  done
  # An unregistered id stays a usage error (exit 2).
  ad_run no-such-stop build "x" "y"
  assert_exit_code "$ad_rc" 2 "Test WA.3: an unregistered stop id is still exit 2"
  # The registry states the rule once, and every removable row is a decision or halt stop.
  local md; md=$(tr '\n' ' ' < "$AD_AUTONOMY_MD" | tr -s ' ')
  case "$md" in *"Task <n>: default"*"Task <n>: retry once"*"never auto-decided"*) assert_pass "Test WA.4: autonomy.md states which Replacement cells mark a stop removable" ;; *) assert_fail "Test WA.4: the rule is not stated in autonomy.md" ;; esac
  rm -rf "$d"
}

# 0.7.0 wave A (F2 and the operator rulings 2-4): every plan route runs the approval round at the end of planning and the approval
# check before the build, through flow-next's own NEXT path (not prose alone): the Spec Kit bridge, Superpowers Only and the
# Full flow's writing-plans route. A pending approval prints one ASK instead of `NEXT build`; an older plan with no table gets
# ONE batched round; a blanket approval (`approved: all (<plan>)` on the isolate row) covers that plan only and is never silent.
# wa_setup <dir> <route> <isolate-note> <build-status>: a git repo holding the record; sets WA_PLAN (plan path under <dir>),
# WA_RECORD and WA_FEATURE (both relative to <dir>). The plan itself is written by the caller.
wa_setup() {
  local d="$1" route="$2" note="$3" bst="${4:-pending}"
  git init -q "$d" 2>/dev/null
  mkdir -p "$d/docs/supespec/flows" "$d/docs/superpowers/plans" "$d/specs/001-f"
  WA_RECORD="docs/supespec/flows/rec.md"
  case "$route" in
    bridge)
      WA_FEATURE="specs/001-f/"; WA_PLAN="specs/001-f/001-f-sdd-plan.md"
      printf '# Tasks\n- [x] T001 done\n' > "$d/specs/001-f/tasks.md"
      printf -- '---\nstatus: active\nflow: Full\nisolation: checkout\nworktree_path: ""\nfeature_dir: specs/001-f/\nstarted: 2026-11-21\nupdated: 2026-11-21\nsdd_plan_path: %s\n---\n\n| Stage | Status | Note | Artifact |\n|-------|--------|------|----------|\n| isolate | done | %s | |\n| specify | done | | |\n| bridge | done | plan-accepted | |\n| build | %s | | |\n| finish | pending | | |\n' "$WA_PLAN" "$note" "$bst" > "$d/$WA_RECORD" ;;
    superpowers-only|full-writing-plans)
      WA_FEATURE="pending"; WA_PLAN="docs/superpowers/plans/p.md"
      local flow="Superpowers Only" bn=""
      [ "$route" = full-writing-plans ] && { flow="Full"; bn="route: writing-plans"; }
      printf -- '---\nstatus: active\nflow: %s\nisolation: checkout\nworktree_path: ""\nfeature_dir: pending\nstarted: 2026-11-21\nupdated: 2026-11-21\n---\n\n| Stage | Status | Note | Artifact |\n|-------|--------|------|----------|\n| isolate | done | %s | |\n| brainstorm | done | %s | docs/superpowers/specs/d.md |\n| writing-plans | done | | %s |\n| build | %s | | |\n| finish | pending | | |\n' "$flow" "$note" "$bn" "$WA_PLAN" "$bst" > "$d/$WA_RECORD" ;;
  esac
}
wa_next() { # <dir>: sets wa_out wa_rc
  pa_bind "$1/$WA_RECORD" "$1/$WA_PLAN"
  wa_rc=0
  wa_out=$(cd "$1" && "$FLOW_NEXT_REAL" "$WA_FEATURE" "$WA_RECORD" 2>"$1.stderr") || wa_rc=$?
}
WA_RISKY='Run: git push upstream feature
Run: gh release create v1'
WA_ASK='ASK approve the pending approvals of the plan before the build: '

test_wavea_every_route_runs_the_approval_gate() {
  local d route n
  for route in bridge superpowers-only full-writing-plans; do
    d=$(mktemp -d)
    # A risky plan with no table: ONE batched ask before the build, never NEXT build.
    wa_setup "$d" "$route" ""; t7_plan "$d/$WA_PLAN" "-" "-::Add a parser." "-::$WA_RISKY"
    wa_next "$d"; n=$(printf '%s\n' "$wa_out" | wc -l | tr -d ' ')
    case "$wa_rc:$n:$wa_out" in 0:1:"$WA_ASK"*) assert_pass "Test WA.10 [$route]: an unapproved risky plan asks once and does not print NEXT build" ;; *) assert_fail "Test WA.10 [$route]: rc=$wa_rc out=$wa_out" ;; esac
    case "$wa_out" in *"--approval-round"*"--record"*"ONE AskUserQuestion"*) assert_pass "Test WA.10b [$route]: the ask says how to run the round" ;; *) assert_fail "Test WA.10b [$route]: $wa_out" ;; esac
    # A table whose rows are pending asks too; approved rows let the build start.
    t7_plan "$d/$WA_PLAN" "| A1 | outward | git push of the branch | 2 | the branch becomes public | |\n| A2 | outward | gh release create v1 | 2 | dist is public | |" "none::Add a parser." "A1, A2::$WA_RISKY"
    wa_next "$d"
    case "$wa_rc:$wa_out" in 0:"$WA_ASK"*) assert_pass "Test WA.11 [$route]: pending table rows ask before the build" ;; *) assert_fail "Test WA.11 [$route]: rc=$wa_rc out=$wa_out" ;; esac
    t7_plan "$d/$WA_PLAN" "| A1 | outward | git push of the branch | 2 | the branch becomes public | approved: yes |\n| A2 | outward | gh release create v1 | 2 | dist is public | approved: yes |" "none::Add a parser." "A1, A2::$WA_RISKY"
    wa_next "$d"
    case "$wa_rc:$wa_out" in 0:"NEXT build | "*) assert_pass "Test WA.12 [$route]: approved rows start the build" ;; *) assert_fail "Test WA.12 [$route]: rc=$wa_rc out=$wa_out" ;; esac
    # A declined row is an answer: the build goes on and the controller parks its task (no endless ask).
    t7_plan "$d/$WA_PLAN" "| A1 | outward | git push of the branch | 2 | public | declined: no |\n| A2 | outward | gh release create v1 | 2 | public | declined: no |" "none::Add a parser." "A1, A2::$WA_RISKY"
    wa_next "$d"
    case "$wa_rc:$wa_out" in 0:"NEXT build | "*) assert_pass "Test WA.12b [$route]: declined rows are answered, the build goes on" ;; *) assert_fail "Test WA.12b [$route]: rc=$wa_rc out=$wa_out" ;; esac
    # A plan with nothing risky builds as before.
    t7_plan "$d/$WA_PLAN" "-" "-::Add a parser." "-::Add a reader."
    wa_next "$d"
    case "$wa_rc:$wa_out" in 0:"NEXT build | "*) assert_pass "Test WA.13 [$route]: a plan with nothing risky builds without a question" ;; *) assert_fail "Test WA.13 [$route]: rc=$wa_rc out=$wa_out" ;; esac
    # A resumed (running) build of an older plan gets the same single round.
    wa_setup "$d" "$route" "" running; t7_plan "$d/$WA_PLAN" "-" "-::Add a parser." "-::$WA_RISKY"
    wa_next "$d"
    case "$wa_rc:$wa_out" in 0:"$WA_ASK"*) assert_pass "Test WA.14 [$route]: a resumed build of an older plan asks once before it resumes" ;; *) assert_fail "Test WA.14 [$route]: rc=$wa_rc out=$wa_out" ;; esac
    rm -rf "${d:?}" "${d:?}.stderr"
  done
  # The two non-bridge routes need a readable plan on the writing-plans row: none is a fail-closed ask.
  for route in superpowers-only full-writing-plans; do
    d=$(mktemp -d); wa_setup "$d" "$route" ""
    wa_next "$d"
    case "$wa_rc:$wa_out" in 0:"ASK could not read the plan for the approval check: "*) assert_pass "Test WA.15 [$route]: a missing plan asks (fail closed), never NEXT build" ;; *) assert_fail "Test WA.15 [$route]: rc=$wa_rc out=$wa_out" ;; esac
    sed -i 's#| docs/superpowers/plans/p.md |#| |#' "$d/$WA_RECORD"
    wa_next "$d"
    case "$wa_rc:$wa_out" in 0:"ASK could not read the plan for the approval check: "*) assert_pass "Test WA.15b [$route]: a writing-plans row with no Artifact asks (fail closed)" ;; *) assert_fail "Test WA.15b [$route]: rc=$wa_rc out=$wa_out" ;; esac
    rm -rf "${d:?}" "${d:?}.stderr"
  done
}

test_wavea_blanket_approval() {
  local d plan other note
  d=$(mktemp -d); plan="docs/superpowers/plans/p.md"
  wa_setup "$d" superpowers-only "approved: all ($plan)"
  t7_plan "$d/$plan" "-" "-::Add a parser." "-::$WA_RISKY"
  # The check exits 0, names the plan on one APPROVED-BLANKET line and lists every covered action.
  t7_run "$d" "" --approval-check "$plan" --record "$WA_RECORD"
  assert_exit_code "$t7_rc" 0 "Test WA.20: a blanket approval makes --approval-check exit 0"
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | head -1)" "APPROVED-BLANKET $plan: 2 actions" "Test WA.20b: the first line is APPROVED-BLANKET <plan>: N actions"
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c '^APPROVED-BLANKET')" "1" "Test WA.20c: exactly one APPROVED-BLANKET line"
  case "$t7_out" in *"COVERED T2 outward (push)"*"COVERED T2 outward (gh release)"*) assert_pass "Test WA.20d: every covered action is listed" ;; *) assert_fail "Test WA.20d: $t7_out" ;; esac
  case "$t7_out" in *"NOT-APPROVED"*) assert_fail "Test WA.20e: a gap line on a blanket-approved plan: $t7_out" ;; *) assert_pass "Test WA.20e: no gap line" ;; esac
  # The same with a table plan whose rows are pending and a task that is unlisted.
  t7_plan "$d/$plan" "| A1 | outward | git push of the branch | 2 | public | |" "none::Add a parser." "none::$WA_RISKY"
  t7_run "$d" "" --approval-check "$plan" --record "$WA_RECORD"
  case "$t7_rc:$t7_out" in 0:"APPROVED-BLANKET $plan"*"COVERED T2 outward (push)"*) assert_pass "Test WA.21: a blanket covers a table plan's unlisted and pending actions" ;; *) assert_fail "Test WA.21: rc=$t7_rc $t7_out" ;; esac
  # It names its plan: another plan is not covered, and neither is a check with no record.
  other="docs/superpowers/plans/other.md"; t7_plan "$d/$other" "-" "-::Add a parser." "-::$WA_RISKY"
  t7_run "$d" "" --approval-check "$other" --record "$WA_RECORD"
  case "$t7_rc:$t7_out" in 1:"NOT-APPROVED T2 outward (push)"*) assert_pass "Test WA.22: the blanket does not carry over to another plan" ;; *) assert_fail "Test WA.22: rc=$t7_rc $t7_out" ;; esac
  t7_run "$d" "" --approval-check "$plan"
  assert_exit_code "$t7_rc" 1 "Test WA.22b: with no --record there is no blanket"
  t7_run "$d" "" --approval-check "$d/$plan" --record "$WA_RECORD"
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | head -1)" "APPROVED-BLANKET $plan: 2 actions" "Test WA.22c: the plan is named the same by an absolute path"
  # A plan edited after the approval keeps it (documented limit): the new action is listed as covered.
  t7_plan "$d/$plan" "-" "-::Add a parser." "-::$WA_RISKY" "-::Run: git push --force origin main"
  t7_run "$d" "" --approval-check "$plan" --record "$WA_RECORD"
  case "$t7_rc:$t7_out" in 1:"APPROVED-BLANKET "*"COVERED T3 outward (push)"*"NOT-APPROVED T3 irreversible"*) assert_pass "Test WA.23: an edited plan keeps the approval and lists the new action; its force push needs its own yes" ;; *) assert_fail "Test WA.23: rc=$t7_rc $t7_out" ;; esac
  # A damaged plan or an unreadable one is not covered: the blanket covers actions, not a broken plan.
  t7_plan "$d/$plan" "| A1 | outward | git push | 2 | public | |" "none::Add a parser." "none::$WA_RISKY"
  printf '\n## Pre-approvals\n\n| ID | Class | Action | Task | Cost | Note |\n|--|--|--|--|--|--|\n' >> "$d/$plan"
  t7_run "$d" "" --approval-check "$plan" --record "$WA_RECORD"
  case "$t7_rc:$t7_out" in 1:*"more than one ## Pre-approvals section"*) assert_pass "Test WA.24: a damaged table still fails closed under a blanket" ;; *) assert_fail "Test WA.24: rc=$t7_rc $t7_out" ;; esac
  rm -f "${d:?}/${plan:?}"
  t7_run "$d" "" --approval-check "$plan" --record "$WA_RECORD"
  case "$t7_rc:$t7_out" in 1:"ASK could not read the plan for the approval check:"*) assert_pass "Test WA.24b: an unreadable plan still fails closed under a blanket" ;; *) assert_fail "Test WA.24b: rc=$t7_rc $t7_out" ;; esac
  # A declined or malformed token, or two isolate rows, is no blanket.
  t7_plan "$d/$plan" "-" "-::Add a parser." "-::$WA_RISKY"
  for note in "declined: all ($plan)" "approved: all ($plan" "approved all ($plan)" "approved: all (docs/superpowers/plans/p.mdx)" "approved: all ()"; do
    wa_setup "$d" superpowers-only "$note"
    t7_run "$d" "" --approval-check "$plan" --record "$WA_RECORD"
    assert_exit_code "$t7_rc" 1 "Test WA.25: the Note '$note' is not a blanket approval"
  done
  wa_setup "$d" superpowers-only "approved: all ($plan)"
  printf '| isolate | done | | |\n' >> "$d/$WA_RECORD"
  t7_run "$d" "" --approval-check "$plan" --record "$WA_RECORD"
  assert_exit_code "$t7_rc" 1 "Test WA.25b: two isolate rows are a damaged record and give no blanket"
  # Joined to other tokens and taken from a re-approval after a decline (the last token stands).
  wa_setup "$d" superpowers-only "opus-allowance: 1; approved: all ($plan)"
  t7_run "$d" "" --approval-check "$plan" --record "$WA_RECORD"
  assert_exit_code "$t7_rc" 0 "Test WA.26: the token joined to other Note tokens counts"
  wa_setup "$d" superpowers-only "approved: all ($plan); declined: all ($plan)"
  t7_run "$d" "" --approval-check "$plan" --record "$WA_RECORD"
  assert_exit_code "$t7_rc" 1 "Test WA.26b: the last token stands: a later decline withdraws it"
  # The NEXT path says so in the one line it prints: never silent.
  wa_setup "$d" superpowers-only "approved: all ($plan)"
  wa_next "$d"
  case "$wa_rc:$wa_out" in 0:"NEXT build | "*"APPROVED-BLANKET $plan: 2 actions"*) assert_pass "Test WA.27: NEXT build names the blanket approval and what it covers" ;; *) assert_fail "Test WA.27: rc=$wa_rc out=$wa_out" ;; esac
  rm -rf "${d:?}" "${d:?}.stderr"
}

# wa_max_options <output>: the largest option count of any ASK line (fields between the question and WHY); AskUserQuestion takes 2 to 4.
wa_max_options() {
  printf '%s\n' "$1" | awk -F' [|] ' '/^ASK / { n = 0; for (i = 2; i <= NF; i++) { if ($i ~ /^WHY /) break; n++ } if (n > m) m = n } END { print m + 0 }'
}

test_wavea_round_offers_the_blanket_and_batches_an_older_plan() {
  local d plan="docs/superpowers/plans/p.md" first
  d=$(mktemp -d); wa_setup "$d" superpowers-only ""
  # Every round offers "approve every action in this plan" and says where the answer is recorded.
  t7_plan "$d/$plan" "| A1 | outward | git push of the branch | 2 | public | |" "none::Add a parser." "A1::Run: git push upstream feature"
  t7_run "$d" "" --approval-round "$plan" --record "$WA_RECORD"
  first=$(printf '%s\n' "$t7_out" | grep -m1 '^ASK ')
  case "$first" in *"| approve every action in $plan: 1 actions, 0 Opus tasks | WHY "*) assert_pass "Test WA.30: the first question of a table round offers the blanket" ;; *) assert_fail "Test WA.30: $first" ;; esac
  case "$t7_out" in *"THEN "*"approve every action in $plan"*"approved: all ($plan)"*"isolate"*"this plan only"*) assert_pass "Test WA.30b: a THEN line says to write approved: all (<plan>) on the isolate row, for this plan only" ;; *) assert_fail "Test WA.30b: $t7_out" ;; esac
  # An older plan (no table) with flagged actions: ONE batched question, a WARN, every flagged action listed, no per-row notes.
  t7_plan "$d/$plan" "-" "-::Add a parser." "-::$WA_RISKY" "-::Run: gh pr edit"
  t7_run "$d" "" --approval-round "$plan" --record "$WA_RECORD"
  assert_exit_code "$t7_rc" 0 "Test WA.31: the older-plan round exits 0"
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c '^WARN older plan')" "1" "Test WA.31b: one WARN says the plan is older and has no table"
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep '^ASK ' | grep -vc '^ASK Opus allowance:')" "1" "Test WA.31c: ONE question for every flagged action across the plan (beside the Opus allowance)"
  first=$(printf '%s\n' "$t7_out" | grep -m1 '^ASK ')
  case "$first" in "ASK approve the listed outward and irreversible actions? | approve every action in $plan: 3 actions, 0 Opus tasks | approve none: park those tasks | WHY "*"T2 outward (push)"*"T2 outward (gh release)"*"T3 outward (gh pr)"*) assert_pass "Test WA.31d: the question offers the blanket or parking and lists every flagged action by task" ;; *) assert_fail "Test WA.31d: $first" ;; esac
  case "$t7_out" in *"THEN record approved: all ($plan)"*"declined: all ($plan)"*) assert_pass "Test WA.31e: the THEN line records the answer on the isolate row" ;; *) assert_fail "Test WA.31e: $t7_out" ;; esac
  # Once approved or declined the round asks nothing more.
  wa_setup "$d" superpowers-only "approved: all ($plan); opus-allowance: 1"
  t7_run "$d" "" --approval-round "$plan" --record "$WA_RECORD"
  case "$t7_rc:$t7_out" in 0:"APPROVALS pre-approvals | 0 question(s) | nothing to ask: approved: all ($plan) is recorded"*) assert_pass "Test WA.32: a blanket approval leaves nothing to ask" ;; *) assert_fail "Test WA.32: rc=$t7_rc $t7_out" ;; esac
  wa_setup "$d" superpowers-only "declined: all ($plan); opus-allowance: 1"
  t7_run "$d" "" --approval-round "$plan" --record "$WA_RECORD"
  case "$t7_rc:$t7_out" in 0:"APPROVALS pre-approvals | 0 question(s) | nothing to ask: declined: all ($plan) is recorded"*) assert_pass "Test WA.32b: a decline of the older plan is an answer too" ;; *) assert_fail "Test WA.32b: rc=$t7_rc $t7_out" ;; esac
  # An older plan with nothing flagged: nothing to ask, no WARN.
  t7_plan "$d/$plan" "-" "-::Add a parser."
  wa_setup "$d" superpowers-only "opus-allowance: 1"
  t7_run "$d" "" --approval-round "$plan" --record "$WA_RECORD"
  case "$t7_out" in *"WARN older plan"*) assert_fail "Test WA.33: a WARN for a plan with nothing flagged: $t7_out" ;; *"0 question(s)"*) assert_pass "Test WA.33: nothing flagged, nothing asked" ;; *) assert_fail "Test WA.33: $t7_out" ;; esac
  # A round whose plan needs only Opus offers the blanket on that question.
  t7_plan "$d/$plan" "| O1 | opus | final review on Opus | 1 | one Opus run | |" "O1::Dispatch supespec:auditor-opus."
  wa_setup "$d" superpowers-only "opus-allowance: 0"
  t7_run "$d" "" --approval-round "$plan" --record "$WA_RECORD"
  first=$(printf '%s\n' "$t7_out" | grep -m1 '^ASK ')
  case "$first" in "ASK approve the Opus dispatches in the plan? | "*"| approve every action in $plan: 0 actions, 1 Opus tasks | WHY "*) assert_pass "Test WA.34: an Opus-only round offers the blanket on its question" ;; *) assert_fail "Test WA.34: $first" ;; esac
  # Fix round 1 (F3): an Opus-only plan with no allowance set still offers the blanket, on the one merged Opus question.
  wa_setup "$d" superpowers-only ""
  t7_run "$d" "" --approval-round "$plan" --record "$WA_RECORD"
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c '^ASK ')" "1" "Test WA.34b: an Opus-only plan with no allowance: one question"
  first=$(printf '%s\n' "$t7_out" | grep -m1 '^ASK ')
  case "$first" in "ASK Opus allowance: how many Opus dispatches (fix re-checks and root cause) may the flow run without asking again? | 0 (no Opus: park the task and report) | up to 1 | up to 4 | approve every action in $plan: 0 actions, 1 Opus tasks | WHY "*"; the plan lists 1 Opus action(s): an allowance of at least 1 approves them, a smaller one parks the Opus tasks beyond it") assert_pass "Test WA.34c: the merged Opus question carries the approve-every-action option" ;; *) assert_fail "Test WA.34c: $first" ;; esac
  case "$t7_out" in *"THEN when the answer is approve every action in $plan, record approved: all ($plan)"*) assert_pass "Test WA.34d: the THEN line for that option is there" ;; *) assert_fail "Test WA.34d: $t7_out" ;; esac
  # Fix round 2 (R1): the blanket option replaces a numeric allowance option, so no question prints more than 4 options.
  assert_stdout_exact "$(wa_max_options "$t7_out")" "4" "Test WA.34f: the merged Opus question with the blanket prints 4 options (not 5)"
  case "$first" in *"| up to 2 |"*) assert_fail "Test WA.34f2: up to 2 should be dropped when the blanket is added: $first" ;; *"| 0 (no Opus: park the task and report) | up to 1 | up to 4 | approve every action in "*) assert_pass "Test WA.34f2: 0, up to 1 and up to 4 stay beside the blanket" ;; *) assert_fail "Test WA.34f2: $first" ;; esac
  # A plan with Opus and a table question: the option stays on the first question only, the allowance question has none.
  t7_plan "$d/$plan" "| A1 | outward | push the tag | 2 | public | |\n| O1 | opus | review on Opus | 1 | one Opus run | |" "O1::Dispatch supespec:auditor-opus." "A1::Run: git push upstream feature"
  wa_setup "$d" superpowers-only ""
  t7_run "$d" "" --approval-round "$plan" --record "$WA_RECORD"
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c '^ASK .*approve every action in')" "1" "Test WA.34e: the option is on one question only when the actions question exists"
  [ "$(wa_max_options "$t7_out")" -le 4 ] && assert_pass "Test WA.34e2: no question of that round prints more than 4 options" || assert_fail "Test WA.34e2: $(wa_max_options "$t7_out") options: $t7_out"
  # Fix round 2 (R2): a plan with no Opus task never gets the blanket on the allowance question (every table row is settled, so it is the only question).
  t7_plan "$d/$plan" "| A1 | outward | push the tag | 2 | public | approved: yes |" "A1::Run: git push upstream feature"
  wa_setup "$d" superpowers-only ""
  t7_run "$d" "" --approval-round "$plan" --record "$WA_RECORD"
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c '^ASK ')" "1" "Test WA.34g: a settled table and no Opus: only the allowance question"
  case "$(printf '%s\n' "$t7_out" | grep '^ASK ')" in "ASK Opus allowance: "*"approve every action"*) assert_fail "Test WA.34h: the allowance question of a plan with no Opus task carries the blanket" ;; "ASK Opus allowance: "*) assert_pass "Test WA.34h: no Opus task: the allowance question carries no blanket option" ;; *) assert_fail "Test WA.34h: $t7_out" ;; esac
  rm -rf "${d:?}" "${d:?}.stderr"
}

# 0.7.0 wave A: the documents say what the code does (F6, F7, F10, the older-plan and blanket rulings, the token exceptions).
test_wavea_docs_state_the_rulings() {
  local cl="$REPO_ROOT/plugins/supespec/CHANGELOG.md" md bm rm plan bytes fr
  bytes=$(wc -c < "$AD_SKILL_MD" | tr -d ' ')
  local fmt; fmt=$(printf '%s' "$bytes" | sed -E ':a;s/([0-9])([0-9]{3})($|,)/\1,\2\3/;ta')
  # Branch review F3: the 0.7.0 entry keeps its own historical line; the live size is pinned on the 0.11.0 standing-cost line.
  local sk_line='`SKILL.md` 19,487 → '"$fmt"' B ('
  case "$(cat "$cl")" in *"$sk_line"*) assert_pass "Test WA.40: the 0.11.0 standing-cost line states SKILL.md's measured size (19,487 → $fmt B)" ;; *) assert_fail "Test WA.40: CHANGELOG size claim is not 19,487 → $fmt B" ;; esac
  case "$(cat "$cl")" in *"SKILL.md did not grow (19,528 B to 19,505 B)"*) assert_pass "Test WA.40a: the 0.7.0 entry keeps its own release line (19,528 B to 19,505 B)" ;; *) assert_fail "Test WA.40a: the 0.7.0 standing-cost line was rewritten" ;; esac
  if [ "$bytes" -le 19505 ]; then assert_pass "Test WA.40b: SKILL.md did not grow ($bytes B)"; else assert_fail "Test WA.40b: SKILL.md grew to $bytes B"; fi
  for fr in FR-003 FR-004 FR-005 FR-006 FR-007 FR-008 FR-010 FR-016 FR-022 FR-023 FR-024 FR-029 FR-030 FR-031 FR-034 FR-051 FR-053 FR-063; do
    case "$(cat "$cl")" in *"($fr)"*) assert_pass "Test WA.41: the CHANGELOG names $fr among the amended requirements" ;; *) assert_fail "Test WA.41: the CHANGELOG omits $fr" ;; esac
  done
  case "$(cat "$cl")" in *'- orchkit: `[approvals] new_class_cap` is read by `ledger rereview`; `orchkit ledger opus` counts Opus dispatches against the allowance; the missing-class rule'"'"'s scope is stated.'*) assert_pass "Test WA.42: the CHANGELOG has the wave B bullet, word for word" ;; *) assert_fail "Test WA.42: wave B bullet missing or reworded" ;; esac
  case "$(cat "$cl")" in *"refuses (exit 1, fail closed) any stop of class"*"None of the three (#29, #36, #37) writes an"*"documented limit"*"approval-pending"*"APPROVED-BLANKET"*"keeps it"*) assert_pass "Test WA.42b: the CHANGELOG states the refusal, the gate, the blanket and its limit, and the token exceptions" ;; *) assert_fail "Test WA.42b: CHANGELOG lacks one of them" ;; esac
  rm=$(tr '\n' ' ' < "$AD_RECORD_MD" | tr -s ' ')
  case "$rm" in *"a bridge, analyze or any other stage re-run removes only the tokens its own rule names"*"keeps every \`auto-decision:\` token"*) assert_pass "Test WA.43: record.md says a re-run keeps auto-decision tokens (F10)" ;; *) assert_fail "Test WA.43: record.md lacks the re-run clause" ;; esac
  case "$rm" in *"approved: all (<plan path>)"*"two \`isolate\` rows count as none"*"writing-plans"*"Artifact"*) assert_pass "Test WA.43b: record.md documents the blanket Note and the writing-plans Artifact" ;; *) assert_fail "Test WA.43b: record.md lacks the blanket Note or the Artifact rule" ;; esac
  bm=$(tr '\n' ' ' < "$T7_BRIDGE_MD" | tr -s ' ')
  case "$bm" in *"Superpowers Only"*"route: writing-plans"*"before it prints \`NEXT build\` on every route"*"approval-pending"*"ONE question that lists every flagged action"*"approve every action in <plan>: N actions, M Opus tasks"*"approved: all (<plan path>)"*"APPROVED-BLANKET"*"keeps it"*) assert_pass "Test WA.44: bridge.md covers every plan route, the older-plan round and the blanket approval" ;; *) assert_fail "Test WA.44: bridge.md lacks a route, the older-plan round or the blanket" ;; esac
  case "$(tr '\n' ' ' < "$AD_SKILL_MD" | tr -s ' ')" in *"Superpowers Only Flow Definition"*"bridge.md\` Pre-approvals"*"Full flow's writing-plans route"*) assert_pass "Test WA.44b: SKILL.md sends the writing-plans routes to Pre-approvals" ;; *) assert_fail "Test WA.44b: SKILL.md does not mention the writing-plans route pre-approvals" ;; esac
  md=$(tr '\n' ' ' < "$T7_AUTONOMY_MD" | tr -s ' ')
  case "$md" in *"Blanket approval (operator ruling"*"names its plan"*"never carries over to another plan"*"A plan edited after the approval keeps it"*"Older plans (no"*"ONE question that lists every flagged action"*"The gate (wave A)"*"approval-pending"*) assert_pass "Test WA.45: autonomy.md documents the blanket, the older-plan round and the gate" ;; *) assert_fail "Test WA.45: autonomy.md lacks one of them" ;; esac
  case "$md" in *"A \`cmd\` keyword is one or more command words and never a flag"*"curl"*"wget"*"outward by method only"*"known limit"*"project row"*) assert_pass "Test WA.45b: autonomy.md documents cmd and the curl and wget limit" ;; *) assert_fail "Test WA.45b: autonomy.md lacks cmd or the curl limit" ;; esac
  case "$md" in *"Token exceptions: #29, #36 and #37 write no"*) assert_pass "Test WA.45c: autonomy.md states why #29, #36 and #37 write no token" ;; *) assert_fail "Test WA.45c: token exceptions not stated" ;; esac
  local spec="$REPO_ROOT/specs/009-supespec-flow-plugin/spec.md" frline
  frline=$(grep -F -- "(FR-075)**:" "$spec" | head -1)
  case "$frline" in *"\`cmd\`"*"curl"*"outward by method only"*"every plan route"*"approval-pending"*"approved: all"*"APPROVED-BLANKET"*) assert_pass "Test WA.47: spec.md FR-075 states cmd, the route gate, the older plan and the blanket approval" ;; *) assert_fail "Test WA.47: FR-075 lacks one of them" ;; esac
  frline=$(grep -F -- "(FR-074)**:" "$spec" | head -1)
  case "$frline" in *"class is \`approval\` or \`context\`"*"never auto-decided"*"exits \`1\`"*) assert_pass "Test WA.47b: spec.md FR-074 states the approval and context refusal" ;; *) assert_fail "Test WA.47b: FR-074 lacks the refusal" ;; esac
  local cli miss="" ph; cli=$(tr '\n' ' ' < "$REPO_ROOT/specs/009-supespec-flow-plugin/contracts/flow-next-cli.md" | tr -s ' ')
  for ph in "APPROVED-BLANKET <plan>" "COVERED T<n>" "WARN older plan" "approve every action in this plan" "approval-pending" "for a registered stop of class \`approval\` or \`context\`" "match type \`word\`, \`stem\`, \`exact\` or \`cmd\`"; do
    case "$cli" in *"$ph"*) : ;; *) miss="$miss [$ph]" ;; esac
  done
  if [ -z "$miss" ]; then assert_pass "Test WA.47c: the CLI contract documents the blanket lines, the older-plan round, the gate ASK, cmd and the refusal"; else assert_fail "Test WA.47c: contract lacks$miss"; fi
}

# 0.7.0 wave A, found by mutation: the cmd tokenizer's own rules, one probe each.
test_t7_cmd_tokenizer_rules() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN; mkdir "$d/w"
  t7s_probe "$d" 1 irreversible 'sudo /usr/bin/rm -r /srv/x'
  t7s_probe "$d" 1 irreversible 'git -C sub reset HEAD~1'
  t7s_probe "$d" 1 irreversible 'RM -R out'
  t7s_probe "$d" 1 irreversible 'sh -c "rm -r out"'
  t7s_probe "$d" 1 irreversible "sh -c 'git clean -f'"
  t7s_probe "$d" 1 irreversible 'run git clean, then stop'
  t7s_probe "$d" 1 irreversible '(rm -r out)'
  t7s_probe "$d" 1 irreversible 'x=$(rm -r out)'
  t7s_probe "$d" 1 irreversible '{rm -r out;}'
  t7s_probe "$d" 0 - 'git status; echo reset'
  t7s_probe "$d" 0 - 'git log | grep reset'
  t7s_probe "$d" 0 - 'git status && echo clean'
  t7s_probe "$d" 0 - 'git log || echo reset'
  t7s_probe "$d" 0 - '(git status) reset'
  t7s_probe "$d" 0 - 'git status > reset'
  t7s_probe "$d" 0 - 'echo xrm and rmx and farm'
  t7s_probe "$d" 0 - 'git resetx and git xreset'
  # A backslash-newline joins one command; a plain newline does not.
  t7_plan "$d/w/b.md" "-" '-::Run: git \
  clean -fd'
  t7_run "$d/w" "" --approval-check b.md
  case "$t7_rc:$t7_out" in 1:*"irreversible (git clean)"*) assert_pass "Test T7.65: a backslash-newline joins one command" ;; *) assert_fail "Test T7.65: rc=$t7_rc $t7_out" ;; esac
  t7_plan "$d/w/b.md" "-" '-::Run: git status
Run: clean it up'
  t7_run "$d/w" "" --approval-check b.md
  assert_exit_code "$t7_rc" 0 "Test T7.65b: words on two lines are two commands"
  # word, stem and exact rows read a run of spaces or tabs as one space (a project row is a word row too).
  mkdir -p "$d/w/.supespec"
  printf '# Rules\n\n## Pre-approval keywords\n\n| Class | Keyword | Match |\n|---|---|---|\n| outward | kubectl apply | word |\n' > "$d/w/.supespec/project-rules.md"
  t7s_probe "$d" 1 outward 'kubectl   apply -f x'
  t7s_probe "$d" 1 outward "kubectl	apply -f x"
  rm -f "$d/w/.supespec/project-rules.md"
  # A cmd row of a project is read like a built-in one, and a multi-word one needs its words in order.
  printf '# Rules\n\n## Pre-approval keywords\n\n| Class | Keyword | Match |\n|---|---|---|\n| irreversible | kubectl scale | cmd |\n' > "$d/w/.supespec/project-rules.md"
  t7s_probe "$d" 1 irreversible 'kubectl -n prod scale deploy x'
  t7s_probe "$d" 0 - 'scale the kubectl cluster'
  rm -f "$d/w/.supespec/project-rules.md"
  # Every rule is read from the table: a flag in a built-in-style cmd row is refused whatever the flag spelling.
  printf '# Rules\n\n## Pre-approval keywords\n\n| Class | Keyword | Match |\n|---|---|---|\n| irreversible | git --no-pager reset | cmd |\n' > "$d/w/.supespec/project-rules.md"
  t7s_probe "$d" 1 - 'git reset'
  rm -f "$d/w/.supespec/project-rules.md"
}

# 0.7.0 wave A, found by mutation: the gate and the rounds at their edges.
test_wavea_gate_edges() {
  local d route plan n
  # A damaged table (two sections) is an ask before the build on every route, never NEXT build.
  for route in bridge superpowers-only; do
    d=$(mktemp -d); wa_setup "$d" "$route" ""; t7_plan "$d/$WA_PLAN" "| A1 | outward | git push | 2 | public | approved: yes |" "none::Add a parser." "A1::Run: git push upstream feature"
    printf '\n## Pre-approvals\n\n| ID | Class | Action | Task | Cost | Note |\n|--|--|--|--|--|--|\n' >> "$d/$WA_PLAN"
    wa_next "$d"
    case "$wa_rc:$wa_out" in 0:"$WA_ASK"*) assert_pass "Test WA.50 [$route]: a damaged table asks before the build" ;; *) assert_fail "Test WA.50 [$route]: rc=$wa_rc out=$wa_out" ;; esac
    # A blanket approval carries a bridge-route NEXT build too, and names itself in its WHY.
    t7_plan "$d/$WA_PLAN" "-" "-::Add a parser." "-::$WA_RISKY"
    wa_setup "$d" "$route" "approved: all ($WA_PLAN)"
    wa_next "$d"
    case "$wa_rc:$wa_out" in 0:"NEXT build | WHY "*"APPROVED-BLANKET $WA_PLAN: 2 actions"*) assert_pass "Test WA.51 [$route]: a blanket approval lets NEXT build through and is named in its WHY" ;; *) assert_fail "Test WA.51 [$route]: rc=$wa_rc out=$wa_out" ;; esac
    rm -rf "${d:?}" "${d:?}.stderr"
  done
  # The row renamed to executing-plans (Build Path Stage Name) is gated like build.
  d=$(mktemp -d); wa_setup "$d" superpowers-only ""; sed -i 's#^| build | pending#| executing-plans | pending#' "$d/$WA_RECORD"
  t7_plan "$d/$WA_PLAN" "-" "-::Add a parser." "-::$WA_RISKY"
  wa_next "$d"
  case "$wa_rc:$wa_out" in 0:"$WA_ASK"*) assert_pass "Test WA.52: an executing-plans row is gated like build" ;; *) assert_fail "Test WA.52: rc=$wa_rc out=$wa_out" ;; esac
  # The record's sdd_plan_path wins over the writing-plans Artifact (and is repo-relative).
  plan="docs/superpowers/plans/q.md"; t7_plan "$d/$plan" "-" "-::Add a parser." "-::$WA_RISKY"; t7_plan "$d/$WA_PLAN" "-" "-::Add a parser."
  sed -i "s#^started: 2026-11-21#started: 2026-11-21\nsdd_plan_path: $plan#" "$d/$WA_RECORD"
  wa_next "$d"
  case "$wa_rc:$wa_out" in 0:"$WA_ASK"*"$plan"*) assert_pass "Test WA.52b: sdd_plan_path names the plan the gate reads" ;; *) assert_fail "Test WA.52b: rc=$wa_rc out=$wa_out" ;; esac
  # An implement row (Spec Kit's own build) is not gated: there is no SDD plan.
  wa_setup "$d" superpowers-only ""; sed -i 's#^| build | pending#| implement | pending#' "$d/$WA_RECORD"
  wa_next "$d"
  case "$wa_rc:$wa_out" in 0:"NEXT implement | "*) assert_pass "Test WA.52c: an implement row is not gated" ;; *) assert_fail "Test WA.52c: rc=$wa_rc out=$wa_out" ;; esac
  rm -rf "${d:?}" "${d:?}.stderr"
  # Rounds: a decline recorded for the plan does not hide a table plan's pending rows; the Opus action of an older plan is in the one question.
  d=$(mktemp -d); plan="docs/superpowers/plans/p.md"; wa_setup "$d" superpowers-only "declined: all ($plan)"
  t7_plan "$d/$plan" "| A1 | outward | git push of the branch | 2 | public | |" "none::Add a parser." "A1::Run: git push upstream feature"
  t7_run "$d" "" --approval-round "$plan" --record "$WA_RECORD"
  n=$(printf '%s\n' "$t7_out" | awk '/^ASK Opus allowance:/ { next } /^ASK / { n++ } END { print n + 0 }')
  assert_stdout_exact "$n" "1" "Test WA.53: a decline of the whole plan does not answer a table plan's pending rows"
  wa_setup "$d" superpowers-only ""
  t7_plan "$d/$plan" "-" "-::Add a parser." "-::Run: git push upstream feature
Dispatch supespec:auditor-opus."
  t7_run "$d" "" --approval-round "$plan" --record "$WA_RECORD"
  n=$(printf '%s\n' "$t7_out" | awk '/^ASK Opus allowance:/ { next } /^ASK / { n++ } END { print n + 0 }')
  assert_stdout_exact "$n" "1" "Test WA.53b: an older plan with an Opus action still gets ONE question"
  case "$t7_out" in *"T2 opus (opus)"*) assert_pass "Test WA.53c: the Opus action is in that question's list" ;; *) assert_fail "Test WA.53c: $t7_out" ;; esac
  # The plan is named the same with a doubled slash, and a record path in another spelling is no different.
  wa_setup "$d" superpowers-only "approved: all (docs//superpowers/plans/p.md)"
  t7_run "$d" "" --approval-check "./docs/superpowers//plans/p.md" --record "$WA_RECORD"
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | head -1)" "APPROVED-BLANKET docs/superpowers/plans/p.md: 1 actions; 1 Opus tasks covered" "Test WA.54: ./ and // spellings of one plan path are the same plan"
  rm -rf "${d:?}" "${d:?}.stderr"
}

# 0.7.0 wave A (F3, found by mutation): the class decides before the Replacement text does. A registry copy whose approval and
# context rows read like a default is still refused.
test_wavea_class_beats_replacement() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN
  mkdir -p "$d/skills/flow/scripts" "$d/reference"
  cp "$FLOW_NEXT_REAL" "$d/skills/flow/scripts/flow-next"
  sed -e 's/^\(| opening-flow | context | `which flow?` | 1 | \)Task 6: the flow choice/\1Task 6: default, the flow choice/' \
      -e 's/^\(| parked-tasks | approval | none | 0 | \)Task 7:/\1Task 7: retry once:/' "$AD_AUTONOMY_MD" > "$d/reference/autonomy.md"
  case "$(grep -c 'Task 6: default, the flow choice' "$d/reference/autonomy.md")$(grep -c 'Task 7: retry once:' "$d/reference/autonomy.md")" in 11) assert_pass "Test WA.60: the registry copy has the two doctored rows" ;; *) assert_fail "Test WA.60: the doctored registry copy is wrong" ;; esac
  local id rc out
  t11_make_fixture "$d" "# placeholder" "$AD_ROWS_FIRST"
  for id in opening-flow parked-tasks; do
    rc=0; out=$("$d/skills/flow/scripts/flow-next" "$T11_FEATURE_DIR" "$T11_RECORD" --auto-decision "$id" build x y 2>/dev/null) || rc=$?
    if [ "$rc" = 1 ] && [ -z "$out" ]; then assert_pass "Test WA.61: $id is refused by its class although its Replacement reads like a default"; else assert_fail "Test WA.61: $id rc=$rc out=$out"; fi
  done
  # And a row with a decision class whose Replacement is not a default or a retry is refused too (the Replacement decides).
  sed -i 's/^\(| open-tasks | decision | .* | 1 | \)Task 4: retry once/\1stays: retry once/' "$d/reference/autonomy.md"
  rc=0; out=$("$d/skills/flow/scripts/flow-next" "$T11_FEATURE_DIR" "$T11_RECORD" --auto-decision open-tasks reconcile x y 2>/dev/null) || rc=$?
  if [ "$rc" = 1 ] && [ -z "$out" ]; then assert_pass "Test WA.61b: a decision stop whose Replacement is not a default or a retry is refused"; else assert_fail "Test WA.61b: rc=$rc out=$out"; fi
}

# Spending (review finding R1): buying, paying, subscribing and provisioning billed resources wait for their own yes, one
# item at a time, whatever budget_usd says; a model/token Estimate never asks.
test_t7_spend_waits_for_its_own_yes() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN; mkdir "$d/w"
  local buy="C1 | cost | buy the example.com domain for \$300 | 1 | the money is gone |"
  t7_plan "$d/w/s.md" "| $buy |" "C1::Add the landing page."
  t7_run "$d/w" "" --approval-round s.md
  case "$t7_out" in *"ASK approve this one item?"*"C1 (spend, Task 1): buy the example.com domain"*) assert_pass "Test T7.40: a purchase row with no budget set is asked" ;; *) assert_fail "Test T7.40: $t7_out" ;; esac
  t7_run "$d/w" "" --approval-check s.md
  case "$t7_rc:$t7_out" in 1:*"NOT-APPROVED T1 spend"*) assert_pass "Test T7.40b: and the unanswered purchase parks its task" ;; *) assert_fail "Test T7.40b: rc=$t7_rc $t7_out" ;; esac
  t7_plan "$d/w/s.md" "| $buy approved: yes |" "C1::Add the landing page."
  t7_run "$d/w" "" --approval-check s.md
  assert_exit_code "$t7_rc" 0 "Test T7.40c: an approved purchase passes"
  t7_plan "$d/w/s.md" "| C1 | cost | register the domain for \$300 | 1 | the money is gone | |" "C1::Add the landing page."
  t7_run "$d/w" "" --approval-round s.md
  case "$t7_out" in *"ASK approve this one item?"*"register the domain"*) assert_pass "Test T7.40i: a dollar cost row with no Estimate line is spending" ;; *) assert_fail "Test T7.40i: $t7_out" ;; esac
  # One item at a time: two purchases are two questions, neither covered by approve-all.
  t7_plan "$d/w/s.md" "| A1 | outward | push the tag | 1 | public | |\n| S1 | spend | buy a domain | 1 | money | |\n| S2 | spend | subscribe to the mail plan | 1 | money monthly | |" "A1, S1, S2::Run: git push upstream x"
  t7_run "$d/w" "" --approval-round s.md
  local n; n=$(printf '%s\n' "$t7_out" | grep -c '^ASK approve this one item?' || true)
  assert_exit_code "$n" 2 "Test T7.40d: two purchases are two separate questions"
  case "$(printf '%s\n' "$t7_out" | grep '^ASK approve this one item?')" in *"approve every"*|*"approve all"*) assert_fail "Test T7.40e: a spend question offers a batch answer: $t7_out" ;; *) assert_pass "Test T7.40e: no spend question offers a batch answer" ;; esac
  # A blanket approval of the plan never covers a purchase.
  record_blanket="$d/w/r.md"
  printf '| Stage | Status | Note | Artifact |\n|---|---|---|---|\n| isolate | done | approved: all (s.md) | - |\n' > "$record_blanket"
  t7_run "$d/w" "" --approval-check s.md --record r.md
  case "$t7_rc:$t7_out" in 1:*"NOT-APPROVED T1 spend"*) assert_pass "Test T7.40f: a blanket approval does not cover spending" ;; *) assert_fail "Test T7.40f: rc=$t7_rc $t7_out" ;; esac
  t7_run "$d/w" "" --approval-round s.md --record r.md
  n=$(printf '%s\n' "$t7_out" | grep -c '^ASK approve this one item?' || true)
  assert_exit_code "$n" 2 "Test T7.40g: and the round still asks each purchase after a blanket approval"
  # Task text that buys something is detected, with or without a table.
  t7_plan "$d/w/s.md" "-" "-::Step: purchase the licence."
  t7_run "$d/w" "" --approval-round s.md
  case "$t7_out" in *"ASK approve this one item?"*"T1 spend (purchas)"*) assert_pass "Test T7.40h: an older plan that purchases asks about it alone" ;; *) assert_fail "Test T7.40h: $t7_out" ;; esac
}

# Operator requirement 8: deploys, deletions, spending and access changes wait for a yes, one item at a time.
test_t7_one_item_at_a_time() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN; mkdir "$d/w"
  local rows="| P1 | outward | push the tag | 1 | public | |\n| D1 | outward | deploy the site | 1 | live for users | |\n| X1 | irreversible | delete the old data | 1 | gone | |\n| G1 | access | make the bot an admin | 1 | it can do anything | |"
  t7_plan "$d/w/s.md" "$rows" "P1, D1, X1, G1::Run: git push upstream x, then deploy, then delete the old data."
  t7_run "$d/w" "" --approval-round s.md
  local n; n=$(printf '%s\n' "$t7_out" | grep -c '^ASK approve this one item?' || true)
  assert_exit_code "$n" 3 "Test T7.50: a deploy in a compound line, a deletion and an access change are three questions"
  case "$(printf '%s\n' "$t7_out" | grep '^ASK approve this one item?')" in *"approve every"*|*"approve all"*) assert_fail "Test T7.50b: a one-item question offers a batch answer: $t7_out" ;; *) assert_pass "Test T7.50b: no one-item question offers a batch answer" ;; esac
  case "$(printf '%s\n' "$t7_out" | grep '^ASK approve the listed')" in *"D1 "*|*"X1 "*|*"G1 "*) assert_fail "Test T7.50c: the batch question lists a one-item row: $t7_out" ;; *"P1 (outward"*) assert_pass "Test T7.50c: the batch question holds only the other rows" ;; *) assert_fail "Test T7.50c: $t7_out" ;; esac
  printf '| Stage | Status | Note | Artifact |\n|---|---|---|---|\n| isolate | done | approved: all (s.md) | - |\n' > "$d/w/r.md"
  t7_run "$d/w" "" --approval-check s.md --record r.md
  case "$t7_rc:$t7_out" in 1:*"COVERED T1 outward (push)"*) assert_pass "Test T7.50d: a blanket approval still covers a push" ;; *) assert_fail "Test T7.50d: rc=$t7_rc $t7_out" ;; esac
  local x; x=$(printf '%s\n' "$t7_out" | grep '^NOT-APPROVED' || true)
  case "$x" in *"(deploy)"*"(delet)"*"G1"*) assert_pass "Test T7.50e: a blanket approval covers no deploy, deletion or access change" ;; *) assert_fail "Test T7.50e: $t7_out" ;; esac
  t7_run "$d/w" "" --approval-round s.md --record r.md
  n=$(printf '%s\n' "$t7_out" | grep -c '^ASK approve this one item?' || true)
  assert_exit_code "$n" 3 "Test T7.50f: and the round still asks each of them"
  # An older plan with no table.
  t7_plan "$d/w/s.md" "-" "-::Run: rm -rf build"
  t7_run "$d/w" "" --approval-check s.md --record r.md
  case "$t7_rc:$t7_out" in 1:*"NOT-APPROVED T1 irreversible"*) assert_pass "Test T7.50g: nor a deletion in an older plan" ;; *) assert_fail "Test T7.50g: rc=$t7_rc $t7_out" ;; esac
  t7_plan "$d/w/s.md" "-" "-::Step: DROP TABLE users."
  t7_run "$d/w" "" --approval-check s.md --record r.md
  case "$t7_rc:$t7_out" in 1:*"NOT-APPROVED T1 irreversible (drop)"*) assert_pass "Test T7.50h: dropping a table is a deletion" ;; *) assert_fail "Test T7.50h: rc=$t7_rc $t7_out" ;; esac
  t7_plan "$d/w/s.md" "-" "-::Step: the duplicate words are dropped."
  t7_run "$d/w" "" --approval-check s.md --record r.md
  assert_exit_code "$t7_rc" 0 "Test T7.50i: the prose word dropped stays under the blanket approval"
  # Access keywords, and words that are not access changes or purchases.
  local text
  for text in "grant the CI account write" "revoke the old key" "chown root the folder" "make public the repository" "open the firewall port" "add an allow rule" "create an API key" "change the permissions"; do
    t7_plan "$d/w/k.md" "-" "-::Step: $text."
    t7_run "$d/w" "" --approval-check k.md
    case "$t7_out" in *"NOT-APPROVED T1 access ("*) assert_pass "Test T7.51: '$text' is an access change" ;; *) assert_fail "Test T7.51: '$text' not detected: $t7_out" ;; esac
  done
  for text in "start a paid subscription" "provision a server"; do
    t7_plan "$d/w/k.md" "-" "-::Step: $text."
    t7_run "$d/w" "" --approval-check k.md
    case "$t7_out" in *"NOT-APPROVED T1 spend ("*) assert_pass "Test T7.51b: '$text' is spending" ;; *) assert_fail "Test T7.51b: '$text' not detected: $t7_out" ;; esac
  done
  t7_plan "$d/w/k.md" "-" "-::Run: chmod +x run.sh under the subscription login, with CI provisioning and no permission prompt."
  t7_run "$d/w" "" --approval-check k.md
  assert_exit_code "$t7_rc" 0 "Test T7.51c: chmod +x, a subscription login and CI provisioning are not flagged"
}

# Re-check of the one-item gate: a task without one Approvals: line, quoted names in a drop, spend or access rows of another class,
# a malformed Note, and a token-cost row that only mentions payment.
test_t7_one_item_recheck() {
  local d x n text; d=$(mktemp -d); trap "rm -rf $d" RETURN; mkdir "$d/w"
  printf '| Stage | Status | Note | Artifact |\n|---|---|---|---|\n| isolate | done | approved: all (s.md) | - |\n' > "$d/w/r.md"
  local dep="D1 | outward | deploy the site | 1 | broken site |"
  t7_plan "$d/w/s.md" "" "-::Deploy the site to production, then delete the old bucket."
  t7_run "$d/w" "" --approval-check s.md --record r.md
  x=$(printf '%s\n' "$t7_out" | grep '^NOT-APPROVED' || true)
  case "$t7_rc:$x" in 1:*"(delet)"*) assert_pass "Test T7.90: no Approvals: line does not let a blanket cover a deletion" ;; *) assert_fail "Test T7.90: rc=$t7_rc $t7_out" ;; esac
  t7_plan "$d/w/s.md" "" $'-::Approvals: none\nApprovals: none\nDelete the site.'
  t7_run "$d/w" "" --approval-check s.md --record r.md
  case "$t7_rc:$t7_out" in 1:*"NOT-APPROVED T1 irreversible (delet)"*) assert_pass "Test T7.90b: nor do two Approvals: lines" ;; *) assert_fail "Test T7.90b: rc=$t7_rc $t7_out" ;; esac
  t7_plan "$d/w/s.md" "" "-::Run: git push upstream x" "-::Add a parser."
  t7_run "$d/w" "" --approval-check s.md --record r.md
  assert_exit_code "$t7_rc" 0 "Test T7.90c: a line-less task with no one-item action stays under the blanket"
  t7_plan "$d/w/s.md" "| $dep approved: yes |" "-::Deploy the site."
  t7_run "$d/w" "" --approval-check s.md --record r.md
  assert_exit_code "$t7_rc" 0 "Test T7.90d: a deploy row for the line-less task is no gap"

  for text in 'Drop the `users` table' 'Drop the old `users` table' 'Drop the **users** table' 'drop table "public.user-log2"' "DROP TABLE IF EXISTS 'app'.\`v2\`; drop the old-2024 bucket"; do
    t7_plan "$d/w/s.md" "-" "-::Step: $text."
    t7_run "$d/w" "" --approval-check s.md --record r.md
    case "$t7_rc:$t7_out" in 1:*"NOT-APPROVED T1 irreversible (drop"*) assert_pass "Test T7.91: '$text' is a deletion" ;; *) assert_fail "Test T7.91: '$text': rc=$t7_rc $t7_out" ;; esac
  done

  for text in "outward | grant the contractor admin access" "irreversible | pay the invoice"; do
    t7_plan "$d/w/s.md" "| A1 | $text | 1 | cannot undo | |" "A1::Add the contractor."
    t7_run "$d/w" "" --approval-round s.md --record r.md
    case "$t7_out" in *"ASK approve this one item?"*"A1 ("*) assert_pass "Test T7.92: '$text' is asked alone" ;; *) assert_fail "Test T7.92: '$text': $t7_out" ;; esac
    t7_run "$d/w" "" --approval-check s.md --record r.md
    case "$t7_rc:$t7_out" in 1:*"NOT-APPROVED T1 "*"A1 is not approved"*) assert_pass "Test T7.92b: '$text' is outside the blanket" ;; *) assert_fail "Test T7.92b: '$text': rc=$t7_rc $t7_out" ;; esac
  done

  t7_plan "$d/w/s.md" "| D1 | irreversible | delete the site | 1 | broken site | approved: yes; today |" "D1::Delete the site."
  t7_run "$d/w" "" --approval-round s.md
  case "$t7_out" in *"ASK approve this one item?"*"D1 (irreversible"*) assert_pass "Test T7.93: a one-item row with a malformed Note is asked" ;; *) assert_fail "Test T7.93: $t7_out" ;; esac
  t7_plan "$d/w/s.md" "| $dep declined: no |" "D1::Deploy the site."
  t7_run "$d/w" "" --approval-round s.md
  case "$t7_out" in *"ASK approve this one item?"*) assert_fail "Test T7.93b: a declined row is asked again: $t7_out" ;; *) assert_pass "Test T7.93b: a declined row is not asked again" ;; esac

  for text in "buy the domain | 1 | about \$8 of tokens" "send the annual payment | 1 | \$300 gone" "send the annual payment | 1 | \$300 and some tokens"; do
    t7_plan "$d/w/s.md" "| C1 | cost | $text | |" $'C1::Estimate: $8\nAdd the page.'
    t7_run "$d/w" "" --approval-round s.md
    case "$t7_out" in *"ASK approve this one item?"*"C1 (spend"*) assert_pass "Test T7.94b: '$text' is still spend" ;; *) assert_fail "Test T7.94b: '$text': $t7_out" ;; esac
  done
}

test_t7_approved_plan_passes
test_t7_unlisted_and_unapproved_actions_fail
test_t7_no_table_fails_closed
test_t7_classes_and_keyword_table
test_t7_cost_class_follows_the_budget
test_t7_spend_waits_for_its_own_yes
test_t7_one_item_at_a_time
test_t7_one_item_recheck

# Operator: one yes each for deletions, spending, access changes and anything that can't be undone.
test_t7_irreversible_is_one_item() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN; mkdir "$d/w"
  printf '| Stage | Status | Note | Artifact |\n|---|---|---|---|\n| isolate | done | approved: all (s.md) | - |\n' > "$d/w/r.md"
  local rows="| P1 | outward | send the release note | 1 | public | |\n| M1 | irreversible | migrate the store | 2 | old rows are gone | |\n| F1 | irreversible | force the tag | 3 | history is lost | |"
  t7_plan "$d/w/s.md" "$rows" "P1::Send the release note." "M1::Run: db migrate" "F1::Force the tag."
  t7_run "$d/w" "" --approval-round s.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c '^ASK approve this one item?' || true)" "2" "Test T7.96: each irreversible row is its own question"
  case "$(printf '%s\n' "$t7_out" | grep '^ASK approve the listed')" in *"M1 "*|*"F1 "*) assert_fail "Test T7.96b: the batch lists an irreversible row" ;; *) assert_pass "Test T7.96b: the batch holds no irreversible row" ;; esac
  t7_run "$d/w" "" --approval-check s.md --record r.md
  case "$t7_rc:$t7_out" in 1:*"NOT-APPROVED T2 irreversible"*"NOT-APPROVED T3 irreversible"*) assert_pass "Test T7.96c: a recorded blanket covers no irreversible row" ;; *) assert_fail "Test T7.96c: rc=$t7_rc $t7_out" ;; esac
  t7_plan "$d/w/s.md" "-" "-::Run: db migrate dist"
  t7_run "$d/w" "" --approval-round s.md
  case "$t7_out" in *"ASK approve this one item?"*"T1 irreversible (migrat)"*) assert_pass "Test T7.96d: an older plan's irreversible step is asked alone" ;; *) assert_fail "Test T7.96d: $t7_out" ;; esac
  t7_plan "$d/w/s.md" "-" "-::Run: git push -u origin feat/x"
  t7_run "$d/w" "" --approval-check s.md
  assert_exit_code "$t7_rc" 0 "Test T7.96e: a plain push of the work branch stays unasked"
}
test_t7_irreversible_is_one_item
test_t7_opus_allowance
test_t7_unreadable_inputs_fail_closed
test_t7_parked_task_and_others_continue
test_t7_round_questions
test_t7_registry_rows_and_docs
test_t7_minors_from_task_6
test_t7_edges_found_by_mutation
test_t7_each_action_needs_its_row
test_t7_curl_verbs_and_table_rows
test_t7_config_and_note_edges
test_t7_spelling_class
test_wavea_auto_decision_refuses_approval_and_context
test_wavea_every_route_runs_the_approval_gate

# No plan review question: an unaccepted plan is approved by default, but the approval gate still runs first, and an Opus
# allowance never set is asked only when the plan lists Opus actions.
test_wavea_default_approval_keeps_the_gate() {
  local d out; d=$(mktemp -d); trap "rm -rf $d" RETURN
  local opus='| O1 | opus | final review on Opus | 1 | one Opus run | |'
  da_next() { out=$(cd "$d" && "$FLOW_NEXT_REAL" "$WA_FEATURE" "$WA_RECORD" 2>"$d.stderr") || true; }
  wa_setup "$d" bridge ""; t7_plan "$d/$WA_PLAN" "-" "-::Add a parser." "-::Add a reader."
  sed -i 's/| plan-accepted |/| |/' "$d/$WA_RECORD"; da_next
  case "$out" in "NEXT build | "*"plan approved by default"*) assert_pass "Test WA.60: a safe plan with no allowance builds with no question" ;; *) assert_fail "Test WA.60: $out" ;; esac
  t7_plan "$d/$WA_PLAN" "-" "-::Add a parser." "-::$WA_RISKY"; da_next
  case "$out" in "$WA_ASK"*) assert_pass "Test WA.61: an unaccepted risky plan still asks its approvals before the build" ;; *) assert_fail "Test WA.61: $out" ;; esac
  t7_plan "$d/$WA_PLAN" "$opus" "O1::Dispatch supespec:auditor-opus." "-::Add a reader."; da_next
  case "$out" in "$WA_ASK"*) assert_pass "Test WA.62: a plan with Opus actions and no allowance asks the allowance once" ;; *) assert_fail "Test WA.62: $out" ;; esac
  sed -i 's/^| isolate | done |[^|]*|/| isolate | done | opus-allowance: 0; opus-need: 1 |/' "$d/$WA_RECORD"; da_next
  case "$out" in "NEXT build | "*"parked: T1"*) assert_pass "Test WA.63: an answered allowance is not asked again; the Opus task parks" ;; *) assert_fail "Test WA.63: $out" ;; esac
  wa_setup "$d" bridge "approved: all ($WA_PLAN)"; sed -i 's/| plan-accepted |/| |/' "$d/$WA_RECORD"; da_next
  case "$out" in "NEXT build | "*"APPROVED-BLANKET"*) assert_pass "Test WA.64: a blanket approval that covers the Opus task asks no allowance" ;; *) assert_fail "Test WA.64: $out" ;; esac
}
test_wavea_default_approval_keeps_the_gate
test_wavea_blanket_approval
test_wavea_round_offers_the_blanket_and_batches_an_older_plan
test_wavea_docs_state_the_rulings
test_t7_cmd_tokenizer_rules
test_wavea_gate_edges
test_wavea_class_beats_replacement

# 0.7.0 last fix round (R1 blanket and Opus, R2 probe choice, R3 parked tasks, R5 repo-root path, R6 PATCH and emphasis).
RA_PLAN="docs/superpowers/plans/p.md"
ra_opus_plan() { # <dir>: a table plan with a pending push row and two Opus tasks
  t7_plan "$1/$RA_PLAN" "| A1 | outward | git push of the branch | 1 | the branch becomes public | |\n| O1 | opus | Opus audit and root cause | 2, 3 | two Opus runs | |" \
    "A1::Run: git push upstream feature" "O1::Dispatch supespec:auditor-opus." "O1::Dispatch supespec:rootcause-opus-med."
}
test_ra_blanket_and_opus() {
  local d first; d=$(mktemp -d)
  wa_setup "$d" superpowers-only "opus-allowance: 0; approved: all ($RA_PLAN)"; ra_opus_plan "$d"
  # R1: an explicit allowance of 0 recorded beside the blanket wins for Opus; the blanket covers the rest.
  t7_run "$d" "" --approval-check "$RA_PLAN" --record "$WA_RECORD"
  first=$(printf '%s\n' "$t7_out" | head -1)
  assert_stdout_exact "$first" "APPROVED-BLANKET $RA_PLAN: 1 actions; Opus excluded (opus-allowance 0)" "Test RA.1: a blanket with opus-allowance 0 says Opus is excluded"
  assert_exit_code "$t7_rc" 1 "Test RA.1b: the excluded Opus tasks stay gaps (exit 1)"
  case "$t7_out" in *"COVERED T1 outward (push)"*"NOT-APPROVED T2 opus ("*"NOT-APPROVED T3 opus ("*) assert_pass "Test RA.1c: the push is covered, both Opus tasks stay NOT-APPROVED" ;; *) assert_fail "Test RA.1c: $t7_out" ;; esac
  case "$t7_out" in *"COVERED T2"*|*"COVERED T3"*) assert_fail "Test RA.1d: an Opus task is covered against an allowance of 0: $t7_out" ;; *) assert_pass "Test RA.1d: no Opus task is covered" ;; esac
  wa_next "$d"
  case "$wa_rc:$wa_out" in 0:"NEXT build | WHY "*"Opus excluded (opus-allowance 0)"*"parked: T2, T3"*) assert_pass "Test RA.1e: NEXT build names the exclusion and the parked Opus tasks" ;; *) assert_fail "Test RA.1e: rc=$wa_rc out=$wa_out" ;; esac
  # A config allowance of 0 is an explicit answer too.
  wa_setup "$d" superpowers-only "approved: all ($RA_PLAN)"
  printf '[approvals]\nopus_root_cause = 0\n' > "$d/cfg.toml"
  t7_run "$d" "$d/cfg.toml" --approval-check "$RA_PLAN" --record "$WA_RECORD"
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | head -1)" "APPROVED-BLANKET $RA_PLAN: 1 actions; Opus excluded (opus-allowance 0)" "Test RA.2: a config allowance of 0 beside the blanket excludes Opus"
  # An unreadable config is no answer to cover Opus with: fail closed, Opus stays a gap.
  t7_run "$d" "$d/missing.toml" --approval-check "$RA_PLAN" --record "$WA_RECORD"
  case "$t7_rc:$t7_out" in 1:"APPROVED-BLANKET $RA_PLAN: 1 actions; Opus excluded (orchkit config unreadable)"*"NOT-APPROVED T2 opus ("*) assert_pass "Test RA.2b: an unreadable config keeps Opus excluded" ;; *) assert_fail "Test RA.2b: rc=$t7_rc $t7_out" ;; esac
  # No Opus answer anywhere: the blanket covers the Opus tasks and says so.
  wa_setup "$d" superpowers-only "approved: all ($RA_PLAN)"
  t7_run "$d" "" --approval-check "$RA_PLAN" --record "$WA_RECORD"
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | head -1)" "APPROVED-BLANKET $RA_PLAN: 1 actions; 2 Opus tasks covered" "Test RA.3: a blanket with no Opus answer says it covers the 2 Opus tasks"
  assert_exit_code "$t7_rc" 0 "Test RA.3b: and the check passes"
  case "$t7_out" in *"COVERED T2 opus ("*"COVERED T3 opus ("*) assert_pass "Test RA.3c: the Opus tasks are listed as covered" ;; *) assert_fail "Test RA.3c: $t7_out" ;; esac
  # An allowance that already covers the Opus tasks leaves nothing excluded.
  wa_setup "$d" superpowers-only "opus-allowance: 2; approved: all ($RA_PLAN)"
  t7_run "$d" "" --approval-check "$RA_PLAN" --record "$WA_RECORD"
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | head -1)" "APPROVED-BLANKET $RA_PLAN: 1 actions; 2 Opus tasks within the allowance (opus-allowance 2)" "Test RA.4: an allowance that covers the Opus tasks is named, nothing excluded"
  assert_exit_code "$t7_rc" 0 "Test RA.4b: and the check passes"
  # A smaller explicit allowance wins for the Opus tasks beyond it.
  wa_setup "$d" superpowers-only "opus-allowance: 1; approved: all ($RA_PLAN)"
  t7_run "$d" "" --approval-check "$RA_PLAN" --record "$WA_RECORD"
  case "$t7_rc:$t7_out" in 1:"APPROVED-BLANKET $RA_PLAN: "*"Opus excluded (opus-allowance 1)"*"NOT-APPROVED plan opus:"*) assert_pass "Test RA.5: an allowance of 1 for 2 Opus tasks excludes the beyond-allowance gap" ;; *) assert_fail "Test RA.5: rc=$t7_rc $t7_out" ;; esac
  # The round states what the blanket covers, with the counts, on its option.
  wa_setup "$d" superpowers-only ""
  t7_run "$d" "" --approval-round "$RA_PLAN" --record "$WA_RECORD"
  first=$(printf '%s\n' "$t7_out" | grep -m1 '^ASK ')
  case "$first" in *" | approve every action in $RA_PLAN: 1 actions, 2 Opus tasks | WHY "*) assert_pass "Test RA.6: the blanket option names the plan and counts the actions and Opus tasks" ;; *) assert_fail "Test RA.6: $first" ;; esac
  case "$t7_out" in *"THEN "*"Opus answer"*"wins"*) assert_pass "Test RA.6b: a THEN line says the more specific Opus answer wins" ;; *) assert_fail "Test RA.6b: $t7_out" ;; esac
  t7_plan "$d/$RA_PLAN" "-" "-::Add a parser." "-::$WA_RISKY" "-::Dispatch supespec:auditor-opus."
  t7_run "$d" "" --approval-round "$RA_PLAN" --record "$WA_RECORD"
  first=$(printf '%s\n' "$t7_out" | grep -m1 '^ASK ')
  case "$first" in *"| approve every action in $RA_PLAN: 2 actions, 1 Opus tasks | approve none"*) assert_pass "Test RA.6c: an older plan's option counts the same way" ;; *) assert_fail "Test RA.6c: $first" ;; esac
  # A cost row is no action to approve: the blanket option does not count it.
  printf '[approvals]\nbudget_usd = 1\n' > "$d/budget.toml"
  t7_plan "$d/$RA_PLAN" "| A1 | outward | git push of the branch | 1 | public | |\n| C1 | cost | the whole build wave | 1 | spend | |" "A1, C1::Run: git push upstream feature\nEstimate: \$9"
  t7_run "$d" "$d/budget.toml" --approval-round "$RA_PLAN" --record "$WA_RECORD"
  first=$(printf '%s\n' "$t7_out" | grep -m1 '^ASK ')
  case "$first" in *"| approve every action in $RA_PLAN: 1 actions, 0 Opus tasks | WHY "*) assert_pass "Test RA.6d: the blanket option does not count a cost row" ;; *) assert_fail "Test RA.6d: $first" ;; esac
  rm -rf "${d:?}" "${d:?}.stderr"
}

test_ra_auto_decision_accepts_only_the_registered_choice() {
  local d id ch; d=$(mktemp -d)
  t11_make_fixture "$d" "# placeholder" "$AD_ROWS_FIRST"$'\n| analyze | done | | |'
  # R2: a choice that proceeds past the stop is refused (exit 1, nothing on stdout) for the retry stops.
  ad_run gate-failed bridge "proceed anyway past the failed gate" "x"
  if [ "$ad_rc" = 1 ] && [ -z "$ad_out" ]; then assert_pass "Test RA.10: gate-failed with 'proceed anyway' exits 1 with nothing on stdout"; else assert_fail "Test RA.10: rc=$ad_rc out=$ad_out"; fi
  case "$ad_err" in *"gate-failed"*"re-run the bridge once"*) assert_pass "Test RA.10b: the reason names the stop and the registered choice" ;; *) assert_fail "Test RA.10b: $ad_err" ;; esac
  ad_run critical-analyze analyze "proceed past the CRITICAL" "x"
  if [ "$ad_rc" = 1 ] && [ -z "$ad_out" ]; then assert_pass "Test RA.11: critical-analyze with 'proceed past the CRITICAL' exits 1"; else assert_fail "Test RA.11: rc=$ad_rc out=$ad_out"; fi
  # The real retry choices still pass.
  ad_run gate-failed bridge "re-run the bridge once" "gate failed"
  case "$ad_rc:$ad_out" in 0:"NEXT bridge | WHY gate-failed proceeds with re-run the bridge once"*) assert_pass "Test RA.12: the registered gate-failed retry still passes" ;; *) assert_fail "Test RA.12: rc=$ad_rc out=$ad_out" ;; esac
  ad_run critical-analyze analyze "fix (re-run the owning stage) once" "C1"
  case "$ad_rc:$ad_out" in 0:"NEXT analyze | WHY critical-analyze proceeds with fix (re-run the owning stage) once"*) assert_pass "Test RA.13: the registered critical-analyze retry still passes" ;; *) assert_fail "Test RA.13: rc=$ad_rc out=$ad_out" ;; esac
  # start-point: the default is the proposed start point, which is the row it starts at.
  ad_run start-point build specify "artifacts present"
  if [ "$ad_rc" = 1 ] && [ -z "$ad_out" ]; then assert_pass "Test RA.14: start-point whose choice is not the row it starts at exits 1"; else assert_fail "Test RA.14: rc=$ad_rc out=$ad_out"; fi
  ad_run start-point build build "artifacts present"
  case "$ad_rc:$ad_out" in 0:"NEXT build | WHY start-point proceeds with build"*) assert_pass "Test RA.14b: start-point with its row as the choice passes" ;; *) assert_fail "Test RA.14b: rc=$ad_rc out=$ad_out" ;; esac
  # Every removable stop has a registered choice, and that choice passes while another text does not.
  for id in go-back-unmeasured go-back-target-unknown repo-root-unresolved late-plan-baseline open-tasks go-back-rerun-set; do
    ad_run "$id" "$(t8_row_of "$id")" "some other choice" "reason"
    if [ "$ad_rc" = 1 ] && [ -z "$ad_out" ]; then assert_pass "Test RA.15: --auto-decision $id with a choice that is not the registered one exits 1"; else assert_fail "Test RA.15: $id rc=$ad_rc out=$ad_out"; fi
  done
  for ch in "go-back-unmeasured@re-run target stage" "go-back-target-unknown@re-run target stage" "repo-root-unresolved@re-run target stage" "late-plan-baseline@skip the beyond-checkbox comparison" "open-tasks@re-run the open tasks once" "go-back-rerun-set@re-run [bridge]"; do
    ad_run "${ch%%@*}" "$(t8_row_of "${ch%%@*}")" "${ch#*@}" "reason"
    case "$ad_rc:$ad_out" in 0:"NEXT $(t8_row_of "${ch%%@*}") | WHY ${ch%%@*} proceeds with "*) assert_pass "Test RA.15b: ${ch%%@*} accepts its registered choice" ;; *) assert_fail "Test RA.15b: ${ch%%@*} rc=$ad_rc out=$ad_out" ;; esac
  done
  # A removable stop whose registry row has no choice accepts none (fail closed).
  mkdir -p "$d/p/skills/flow/scripts" "$d/p/reference"
  cp "$FLOW_NEXT_REAL" "$d/p/skills/flow/scripts/flow-next"
  sed 's/ {choice: re-run the bridge once}//' "$AD_AUTONOMY_MD" > "$d/p/reference/autonomy.md"
  ad_rc=0; ad_out=$("$d/p/skills/flow/scripts/flow-next" "$T11_FEATURE_DIR" "$T11_RECORD" --auto-decision gate-failed bridge "re-run the bridge once" "gate failed" 2>/dev/null) || ad_rc=$?
  if [ "$ad_rc" = 1 ] && [ -z "$ad_out" ]; then assert_pass "Test RA.16: a registry row with no registered choice accepts no choice"; else assert_fail "Test RA.16: rc=$ad_rc out=$ad_out"; fi
  rm -rf "$d"
}

test_ra_gate_names_parked_tasks_and_paths_are_repo_root_relative() {
  local d; d=$(mktemp -d)
  # R3: a table plan whose task holds an action no row lists: NEXT build names the parked task in one line.
  wa_setup "$d" superpowers-only ""
  t7_plan "$d/$WA_PLAN" "| A1 | outward | git push of the branch | 1 | public | approved: yes |" "A1::Run: git push upstream feature" "none::Run: rm -rf dist"
  wa_next "$d"
  case "$wa_rc:$wa_out" in 0:"NEXT build | WHY "*"; parked: T2"*) assert_pass "Test RA.20: NEXT build names the parked task" ;; *) assert_fail "Test RA.20: rc=$wa_rc out=$wa_out" ;; esac
  case "$wa_out" in *$'\n'*) assert_fail "Test RA.20b: the parked task note is not one line: $wa_out" ;; *) assert_pass "Test RA.20b: one line" ;; esac
  t7_plan "$d/$WA_PLAN" "| A1 | outward | git push of the branch | 1 | public | approved: yes |" "A1::Run: git push upstream feature" "none::Add a reader."
  wa_next "$d"
  case "$wa_out" in *parked*) assert_fail "Test RA.20c: parked named with nothing parked: $wa_out" ;; *) assert_pass "Test RA.20c: nothing parked, nothing named" ;; esac
  t7_plan "$d/$WA_PLAN" "| A1 | outward | git push of the branch | 1 | public | approved: yes |" "A1::Run: git push upstream feature" "-::Add a reader." "none::Run: rm -rf dist"
  wa_next "$d"
  case "$wa_out" in *"; parked: T2, T3"*) assert_pass "Test RA.20d: a task with no Approvals line is named among the parked tasks too" ;; *) assert_fail "Test RA.20d: $wa_out" ;; esac
  # R5: the blanket token is a repo-root path; a plan of the same name in a subdirectory is another plan.
  wa_setup "$d" superpowers-only "approved: all (plan.md)"
  mkdir -p "$d/other"
  t7_plan "$d/plan.md" "-" "-::Add a parser." "-::$WA_RISKY"; t7_plan "$d/other/plan.md" "-" "-::Add a parser." "-::$WA_RISKY"
  t7_run "$d/other" "" --approval-check plan.md --record "../$WA_RECORD"
  case "$t7_rc:$t7_out" in 1:"NOT-APPROVED T2 outward (push)"*) assert_pass "Test RA.21: from a subdirectory, plan.md there is not the repo-root plan.md" ;; *) assert_fail "Test RA.21: rc=$t7_rc $t7_out" ;; esac
  t7_run "$d/other" "" --approval-check ../plan.md --record "../$WA_RECORD"
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | head -1)" "APPROVED-BLANKET plan.md: 2 actions" "Test RA.21b: from a subdirectory, ../plan.md is the repo-root plan.md"
  t7_run "$d/other" "" --approval-check "$d/plan.md" --record "../$WA_RECORD"
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | head -1)" "APPROVED-BLANKET plan.md: 2 actions" "Test RA.21c: an absolute path resolves to the same plan"
  wa_setup "$d" superpowers-only "approved: all (other/plan.md)"
  t7_run "$d/other" "" --approval-check plan.md --record "../$WA_RECORD"
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | head -1)" "APPROVED-BLANKET other/plan.md: 2 actions" "Test RA.21d: the token other/plan.md matches plan.md checked from other/"
  wa_setup "$d" superpowers-only "approved: all (x/../plan.md)"
  t7_run "$d" "" --approval-check plan.md --record "$WA_RECORD"
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | head -1)" "APPROVED-BLANKET plan.md: 2 actions" "Test RA.21e: a token with a .. segment is the same plan"
  # R6: PATCH is an outward method, and markdown emphasis around a command does not hide it.
  t7_plan "$d/$WA_PLAN" "-" "-::Run: curl -X PATCH https://example.test/x" "-::**rm -r build**" "-::__git reset --hard__" "-::Use a PATCH call on the service."
  t7_run "$d" "" --approval-check "$WA_PLAN"
  case "$t7_out" in *"NOT-APPROVED T1 outward ("*) assert_pass "Test RA.22: curl -X PATCH is an outward action" ;; *) assert_fail "Test RA.22: $t7_out" ;; esac
  case "$t7_out" in *"NOT-APPROVED T2 irreversible (rm"*) assert_pass "Test RA.22b: **rm -r build** is found" ;; *) assert_fail "Test RA.22b: $t7_out" ;; esac
  case "$t7_out" in *"NOT-APPROVED T3 irreversible ("*) assert_pass "Test RA.22c: __git reset --hard__ is found" ;; *) assert_fail "Test RA.22c: $t7_out" ;; esac
  case "$t7_out" in *"NOT-APPROVED T4 outward (PATCH)"*) assert_pass "Test RA.22d: a PATCH request is outward by method" ;; *) assert_fail "Test RA.22d: $t7_out" ;; esac
  rm -rf "${d:?}" "${d:?}.stderr"
}

test_ra_docs_state_the_limits() {
  local md cl; md=$(tr '\n' ' ' < "$AD_AUTONOMY_MD" | tr -s ' '); cl=$(tr '\n' ' ' < "$REPO_ROOT/plugins/supespec/CHANGELOG.md" | tr -s ' ')
  case "$md" in *"approve every action in <plan>: N actions, M Opus tasks"*) assert_pass "Test RA.30: autonomy.md gives the blanket option text" ;; *) assert_fail "Test RA.30: autonomy.md lacks the blanket option text" ;; esac
  case "$md" in *"APPROVED-BLANKET <plan>: N actions; Opus excluded (opus-allowance 0)"*"Opus tasks covered"*) assert_pass "Test RA.30b: autonomy.md gives both APPROVED-BLANKET forms" ;; *) assert_fail "Test RA.30b: autonomy.md lacks the APPROVED-BLANKET forms" ;; esac
  case "$md" in *"/speckit-implement"*"not gated"*) assert_pass "Test RA.31: autonomy.md records that a direct /speckit-implement is not gated" ;; *) assert_fail "Test RA.31: no /speckit-implement limit" ;; esac
  case "$md" in *"no plan source"*"not gated"*) assert_pass "Test RA.31b: autonomy.md records the no-plan-source limit" ;; *) assert_fail "Test RA.31b: no plan-source limit" ;; esac
  case "$md" in *"choice equal to the registry"*) assert_pass "Test RA.31c: autonomy.md states the probe accepts only the registered choice" ;; *) assert_fail "Test RA.31c: autonomy.md lacks the choice rule" ;; esac
  case "$cl" in *"APPROVED-BLANKET"*"Opus excluded"*"registered choice"*"/speckit-implement"*) assert_pass "Test RA.32: the CHANGELOG states the blanket, the probe choice and the limits" ;; *) assert_fail "Test RA.32: the CHANGELOG sentence is missing" ;; esac
}
test_ra_blanket_and_opus
test_ra_auto_decision_accepts_only_the_registered_choice
test_ra_gate_names_parked_tasks_and_paths_are_repo_root_relative
test_ra_docs_state_the_limits
echo ""

# 0.8.0 Task 5 (R2a): a stop's registered choice is accepted only on the row that stop starts at.
T8_ROWS='| brainstorm | done | | |
| specify | done | | |
| clarify | done | | |
| plan | done | | |
| analyze | done | | |
| bridge | done | plan-accepted | |
| build | done | model-guidance: shown | |
| reconcile | pending | | |'
test_t8_build_why_names_the_opus_tasks_the_allowance_covers() {
  local d; d=$(mktemp -d)
  # A no-table plan whose two Opus tasks a recorded allowance of 2 covers: NEXT build names them, in one line.
  wa_setup "$d" superpowers-only "opus-allowance: 2"
  t7_plan "$d/$WA_PLAN" "-" "-::Dispatch supespec:auditor-opus for the review." "-::Dispatch supespec:rootcause-opus-med." "-::Add a parser."
  wa_next "$d"
  case "$wa_rc:$wa_out" in 0:"NEXT build | WHY "*"; covered by allowance: T1, T2 |"*) assert_pass "Test T8.16: NEXT build names the Opus tasks the allowance covers" ;; *) assert_fail "Test T8.16: rc=$wa_rc out=$wa_out" ;; esac
  case "$wa_out" in *$'\n'*|*parked*) assert_fail "Test T8.16b: not one line, or a task parked: $wa_out" ;; *) assert_pass "Test T8.16b: one line, nothing parked" ;; esac
  # A blanket approval beside an allowance of 1: T1 covered, T2 parked, both named.
  wa_setup "$d" superpowers-only "opus-allowance: 1; approved: all ($WA_PLAN)"
  wa_next "$d"
  case "$wa_rc:$wa_out" in 0:"NEXT build | WHY "*"covered by allowance: T1"*"parked: T2"*) assert_pass "Test T8.16c: one covered, one parked, both named" ;; *) assert_fail "Test T8.16c: rc=$wa_rc out=$wa_out" ;; esac
  # No Opus task: no covered note.
  t7_plan "$d/$WA_PLAN" "-" "-::Add a parser."
  wa_next "$d"
  case "$wa_out" in *covered*) assert_fail "Test T8.16d: a covered note with nothing covered: $wa_out" ;; *) assert_pass "Test T8.16d: nothing covered, nothing named" ;; esac
  rm -rf "$d"
}

test_t8_auto_decision_choice_from_another_row_refused() {
  local d id row ch pair; d=$(mktemp -d)
  t11_make_fixture "$d" "# placeholder" "$T8_ROWS"
  # Another stop's choice text on a stop's own row is refused (exit 1, nothing on stdout).
  ad_run critical-analyze analyze "re-run the bridge once" "x"
  if [ "$ad_rc" = 1 ] && [ -z "$ad_out" ]; then assert_pass "Test T8.1: critical-analyze with the gate-failed choice exits 1"; else assert_fail "Test T8.1: rc=$ad_rc out=$ad_out"; fi
  # The right choice on another stop's row is refused too, and the reason names the row it starts at.
  for pair in "critical-analyze@fix (re-run the owning stage) once@analyze" "gate-failed@re-run the bridge once@bridge" "open-tasks@re-run the open tasks once@reconcile" "late-plan-baseline@skip the beyond-checkbox comparison@reconcile"; do
    id="${pair%%@*}"; ch="${pair#*@}"; row="${ch#*@}"; ch="${ch%@*}"
    ad_run "$id" build "$ch" "x"
    if [ "$ad_rc" = 1 ] && [ -z "$ad_out" ]; then assert_pass "Test T8.2: $id with its own choice on the build row exits 1"; else assert_fail "Test T8.2: $id rc=$ad_rc out=$ad_out"; fi
    case "$ad_err" in *"$id"*"$row"*) assert_pass "Test T8.2b: $id refusal names the row $row" ;; *) assert_fail "Test T8.2b: $id: $ad_err" ;; esac
    ad_run "$id" "$row" "$ch" "x"
    case "$ad_rc:$ad_out" in 0:"NEXT "*"| WHY $id proceeds with $ch"*) assert_pass "Test T8.3: $id passes on its own row $row" ;; *) assert_fail "Test T8.3: $id rc=$ad_rc out=$ad_out" ;; esac
  done
  # The once-only guard cannot be reset from another row: the token on analyze, the repeat on build still refuses.
  t11_make_fixture "$d" "# placeholder" "$(printf '%s\n' "$T8_ROWS" | sed 's/^| analyze | done | | |$/| analyze | done | auto-decision: critical-analyze = fix (re-run the owning stage) once (C1) | |/')"
  ad_run critical-analyze analyze "fix (re-run the owning stage) once" "C1"
  case "$ad_rc:$ad_out" in 0:"ASK CRITICAL analyze finding remains"*) assert_pass "Test T8.4: the second occurrence on analyze is the ASK" ;; *) assert_fail "Test T8.4: rc=$ad_rc out=$ad_out" ;; esac
  ad_run critical-analyze build "fix (re-run the owning stage) once" "C1"
  if [ "$ad_rc" = 1 ] && [ -z "$ad_out" ]; then assert_pass "Test T8.4b: the same text on the build row does not reset the guard"; else assert_fail "Test T8.4b: rc=$ad_rc out=$ad_out"; fi
  # Stops with no row pin still take any valid row.
  t11_make_fixture "$d" "# placeholder" "$T8_ROWS"
  ad_run go-back-unmeasured build "re-run target stage" "x"
  case "$ad_rc:$ad_out" in 0:"NEXT build | WHY go-back-unmeasured proceeds with "*) assert_pass "Test T8.5: an unpinned stop still takes its row" ;; *) assert_fail "Test T8.5: rc=$ad_rc out=$ad_out" ;; esac
  # The pin is in the registry, in the plugin's own words.
  if grep_drain -F '{row: analyze}' "$AD_AUTONOMY_MD" && grep_drain -F '{row: bridge}' "$AD_AUTONOMY_MD" && grep_drain -F '{row: reconcile}' "$AD_AUTONOMY_MD"; then assert_pass "Test T8.6: autonomy.md carries the row pins"; else assert_fail "Test T8.6: autonomy.md lacks a {row: ...} pin"; fi
  rm -rf "$d"
}

# 0.8.0 Task 5 (R1a): a plan with no ## Pre-approvals table: a numeric allowance covers that many Opus tasks.
test_t8_no_table_plan_allowance_covers_opus() {
  local d c; d=$(mktemp -d); mkdir "$d/w"
  t7_plan "$d/w/p.md" "-" "-::Dispatch supespec:auditor-opus for the review." "-::Dispatch supespec:rootcause-opus-med."
  printf '[approvals]\nopus_root_cause = 2\n' > "$d/a.toml"
  t7_run "$d/w" "$d/a.toml" --approval-check p.md
  assert_exit_code "$t7_rc" 0 "Test T8.10: two Opus tasks, allowance 2, no table: exit 0"
  case "$t7_out" in *"NOT-APPROVED"*) assert_fail "Test T8.10b: $t7_out" ;; *) assert_pass "Test T8.10b: no NOT-APPROVED line" ;; esac
  c=$(printf '%s\n' "$t7_out" | grep -c '^COVERED-BY-ALLOWANCE T[0-9]')
  assert_stdout_exact "$c" "2" "Test T8.10c: one COVERED-BY-ALLOWANCE line per covered task"
  case "$t7_out" in *"COVERED-BY-ALLOWANCE T1 "*"COVERED-BY-ALLOWANCE T2 "*) assert_pass "Test T8.10d: the lines name T1 and T2" ;; *) assert_fail "Test T8.10d: $t7_out" ;; esac
  case "$t7_out" in *"COVERED-BY-ALLOWANCE T1 (opus-allowance 2)"*"COVERED-BY-ALLOWANCE T2 (opus-allowance 2)"*) assert_pass "Test T8.10e: each line names the allowance" ;; *) assert_fail "Test T8.10e: $t7_out" ;; esac
  case "$t7_out" in "WARN no ## Pre-approvals table in the plan; 2 Opus task(s) covered by the allowance"*) assert_pass "Test T8.10f: the first line is the older-plan warning and counts the covered tasks" ;; *) assert_fail "Test T8.10f: $t7_out" ;; esac
  # Allowance 1: the first is covered, the second stays NOT-APPROVED.
  printf '[approvals]\nopus_root_cause = 1\n' > "$d/a.toml"
  t7_run "$d/w" "$d/a.toml" --approval-check p.md
  assert_exit_code "$t7_rc" 1 "Test T8.11: allowance 1 with two Opus tasks: exit 1"
  case "$t7_out" in *"COVERED-BY-ALLOWANCE T1 "*) assert_pass "Test T8.11b: T1 is covered" ;; *) assert_fail "Test T8.11b: $t7_out" ;; esac
  case "$t7_out" in *"NOT-APPROVED T2 opus ("*) assert_pass "Test T8.11c: T2 stays NOT-APPROVED" ;; *) assert_fail "Test T8.11c: $t7_out" ;; esac
  case "$t7_out" in *"NOT-APPROVED T1 opus"*|*"COVERED-BY-ALLOWANCE T2"*) assert_fail "Test T8.11d: wrong task covered: $t7_out" ;; *) assert_pass "Test T8.11d: only T1 is covered" ;; esac
  # Allowance 0, "ask", unreadable and none: every Opus task stays parked, nothing is covered.
  printf '[approvals]\nopus_root_cause = 0\n' > "$d/a0.toml"
  printf '[approvals]\nopus_root_cause = "ask"\n' > "$d/ask.toml"
  mkdir "$d/w/cfgdir.toml"
  for c in "$d/a0.toml" "$d/ask.toml" "$d/w/cfgdir.toml" ""; do
    t7_run "$d/w" "$c" --approval-check p.md
    case "$t7_rc:$t7_out" in 1:*"NOT-APPROVED T1 opus ("*"NOT-APPROVED T2 opus ("*) assert_pass "Test T8.12: allowance source '${c##*/}' parks both Opus tasks" ;; *) assert_fail "Test T8.12: '${c##*/}' rc=$t7_rc $t7_out" ;; esac
    case "$t7_out" in *"COVERED-BY-ALLOWANCE"*) assert_fail "Test T8.12b: '${c##*/}' covered a task: $t7_out" ;; *) assert_pass "Test T8.12b: '${c##*/}' covers no task" ;; esac
  done
  # The record's allowance covers too (no config).
  t6_rec "$d/rec.md" "opus-allowance: 2"
  t7_run "$d/w" "" --approval-check p.md --record "$d/rec.md"
  case "$t7_rc:$t7_out" in 0:*"COVERED-BY-ALLOWANCE T1 "*"COVERED-BY-ALLOWANCE T2 "*) assert_pass "Test T8.13: a recorded allowance of 2 covers two Opus tasks" ;; *) assert_fail "Test T8.13: rc=$t7_rc $t7_out" ;; esac
  # A blanket approval of the plan lists the covered Opus tasks too (it must say so).
  t6_rec "$d/rec2.md" "opus-allowance: 2; approved: all (p.md)"
  t7_run "$d/w" "" --approval-check p.md --record "$d/rec2.md"
  case "$t7_rc:$t7_out" in 0:"APPROVED-BLANKET p.md"*"COVERED-BY-ALLOWANCE T1 "*"COVERED-BY-ALLOWANCE T2 "*) assert_pass "Test T8.13b: a blanket approval prints the covered Opus tasks" ;; *) assert_fail "Test T8.13b: rc=$t7_rc $t7_out" ;; esac
  # Another class in the same task is still a gap, and a plain task is untouched.
  t7_plan "$d/w/q.md" "-" "-::Dispatch supespec:auditor-opus, then run: git push upstream feature" "-::Add a parser."
  printf '[approvals]\nopus_root_cause = 2\n' > "$d/a.toml"
  t7_run "$d/w" "$d/a.toml" --approval-check q.md
  case "$t7_rc:$t7_out" in 1:*"NOT-APPROVED T1 outward ("*"COVERED-BY-ALLOWANCE T1 "*) assert_pass "Test T8.14: the covered Opus task keeps its outward gap" ;; *) assert_fail "Test T8.14: rc=$t7_rc $t7_out" ;; esac
  # A table plan is unchanged: an Opus task with no row stays NOT-APPROVED.
  t7_plan "$d/w/t.md" "| A1 | outward | push the tag to origin | 2 | the branch becomes public | approved: operator |" "none::Dispatch supespec:auditor-opus." "A1::Run: git push upstream feature"
  t7_run "$d/w" "$d/a.toml" --approval-check t.md
  case "$t7_out" in *"COVERED-BY-ALLOWANCE"*) assert_fail "Test T8.15: a table plan printed COVERED-BY-ALLOWANCE: $t7_out" ;; *) assert_pass "Test T8.15: a table plan prints no COVERED-BY-ALLOWANCE" ;; esac
  rm -rf "${d:?}" "${d:?}.stderr" "${d:?}/w.stderr"
}
test_t8_auto_decision_choice_from_another_row_refused
test_t8_no_table_plan_allowance_covers_opus
test_t8_build_why_names_the_opus_tasks_the_allowance_covers

# ============================================================
# 0.9.0 Task 3 (findings 2 and 6): the opening no longer asks the Opus allowance (it moved to the planning-end round);
# `--opening --intent new` answers the resume question itself unless an active record lives in this worktree; the round
# asks the Opus allowance when nothing sets it (it never runs `orchkit pins`: 0.9.0 fix wave).
# ============================================================
# t3_rec_wt <record> <worktree_path>: a t6_rec record whose worktree_path is the given value (written as given).
t3_rec_wt() { t6_rec "$1"; sed -i "s@^worktree_path: .*@worktree_path: $2@" "$1"; }

# t3_pins_repo <dir>: a git repo with src/widget.py and a test that mentions widget, plus plan p.md (Modify: src/widget.py,
# Pins: <$2>) and a second plan q.md that lists the test in Pins.
t3_pins_repo() {
  local d="$1"
  mkdir -p "$d/src" "$d/tests"
  measure_rerun_git_init "$d"
  printf 'def widget():\n    return 1\n' > "$d/src/widget.py"
  printf 'from src.widget import widget\n\ndef test_widget():\n    assert widget() == 1\n' > "$d/tests/test_widget.py"
  printf '# Plan\n\n### Task 1: Item\n\nTier: T1 easy\nPins: none\n\n**Files:**\n- Modify: `src/widget.py`\n\nAdd a reader.\n' > "$d/p.md"
  printf '# Plan\n\n### Task 1: Item\n\nTier: T1 easy\nPins: `tests/test_widget.py`\n\n**Files:**\n- Modify: `src/widget.py`\n\nAdd a reader.\n' > "$d/q.md"
  git -C "$d" add -A
  git -C "$d" commit -q -m init
}

test_t3_opening_asks_no_opus_question() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN
  t6_repo "$d/r"; t6_rec "$d/r/a.md"; t6_rec "$d/r/b.md"
  t6_run "$d/r" yes ""
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test T3.1: the opening asks no Opus allowance with none set"
  t6_run "$d/r" no ""
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test T3.1b: nor without specify on PATH"
  t6_run "$d/r" yes "" --active a.md
  assert_stdout_exact "$(t6_ids)" "resume" "Test T3.2: a resume asks resume-or-new alone, no Opus allowance"
  t6_run "$d/r" yes "" --active a.md --active b.md
  assert_stdout_exact "$(t6_ids)" "resume" "Test T3.2b: two active records: resume-or-new alone"
  case "$(t6_then)" in *"--opus-answered"*) assert_fail "Test T3.3: a THEN line still names --opus-answered: $t6_out" ;; *"--opening --new"*) assert_pass "Test T3.3: the THEN line names the new-flow call without --opus-answered" ;; *) assert_fail "Test T3.3: $t6_out" ;; esac
  t6_run "$d/r" yes "" --new
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test T3.4: --new asks no Opus allowance"
  t6_run "$d/r" yes "" --new --opus-answered
  assert_exit_code "$t6_rc" "0" "Test T3.5: --opus-answered is still accepted, as a no-op, for old callers"
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test T3.5b: and changes nothing"
  case "$t6_out" in *"Opus"*) assert_fail "Test T3.6: the opening output still mentions Opus: $t6_out" ;; *) assert_pass "Test T3.6: the opening output never mentions Opus" ;; esac
}

test_t3_intent_new_answers_resume_or_new() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN
  t6_repo "$d/r"
  local say="SAY auto-decision: resume-or-new = new (the launch asks for a new flow; reverse: /supespec:flow resume)"
  # An active record in another worktree: no resume question, the SAY line, the new-flow questions.
  t3_rec_wt "$d/r/a.md" "$d/elsewhere"
  t6_run "$d/r" yes "" --active a.md --intent new
  assert_exit_code "$t6_rc" "0" "Test T3.7: --intent new with an active record exits 0"
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test T3.7b: an active record in another worktree: no resume question, the new-flow questions"
  assert_stdout_exact "$(printf '%s\n' "$t6_out" | grep -c "^$say\$")" "1" "Test T3.7c: the SAY auto-decision line is printed once, verbatim"
  case "$(printf '%s\n' "$t6_out" | sed -n 1p)" in "OPENING new-flow round | 3 question(s) | "*) assert_pass "Test T3.7d: the call is the new-flow round and counts three questions" ;; *) assert_fail "Test T3.7d: $t6_out" ;; esac
  # Two records, both elsewhere (one quoted, one with a trailing comment).
  t3_rec_wt "$d/r/a.md" "\"$d/elsewhere\"   # moved"; t3_rec_wt "$d/r/b.md" "/nonexistent/other"
  t6_run "$d/r" yes "" --active a.md --active b.md --intent new
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test T3.7e: two records, neither in this worktree: no resume question"
  # A record whose worktree_path is this worktree: the question is still asked (a second active record here is ambiguous).
  t3_rec_wt "$d/r/a.md" "$d/r"
  t6_run "$d/r" yes "" --active a.md --intent new
  assert_stdout_exact "$(t6_ids)" "resume" "Test T3.8: --intent new with an active record in this worktree still asks resume-or-new"
  case "$t6_out" in *"auto-decision: resume-or-new"*) assert_fail "Test T3.8b: the SAY line was printed although the question was asked: $t6_out" ;; *) assert_pass "Test T3.8b: no SAY line when the question is asked" ;; esac
  # The same path written with a trailing slash, a quote and a comment; and one of two records here.
  t3_rec_wt "$d/r/a.md" "\"$d/r/\"  # here"; t3_rec_wt "$d/r/b.md" "$d/elsewhere"
  t6_run "$d/r" yes "" --active a.md --active b.md --intent new
  assert_stdout_exact "$(t6_ids)" "resume" "Test T3.8c: one of two records is in this worktree: asks, with a trailing slash, quote and comment normalised"
  # From a subdirectory the worktree is the repo top level.
  mkdir -p "$d/r/sub"
  t6_run "$d/r/sub" yes "" --active ../a.md --intent new
  assert_stdout_exact "$(t6_ids)" "resume" "Test T3.8d: run from a subdirectory the record is still in this worktree"
  # A symlink to this worktree written as the record's worktree_path is this worktree (the path is normalised physically).
  ln -s "$d/r" "$d/lnk"
  t3_rec_wt "$d/r/a.md" "$d/lnk"
  t6_run "$d/r" yes "" --active a.md --intent new
  assert_stdout_exact "$(t6_ids)" "resume" "Test T3.8e: a worktree_path that is a symlink to this worktree still asks resume-or-new"
  ln -s "$d/elsewhere-real" "$d/lnk2"; mkdir -p "$d/elsewhere-real"
  t3_rec_wt "$d/r/a.md" "$d/lnk2"
  t6_run "$d/r" yes "" --active a.md --intent new
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test T3.8f: a symlink to another directory is another worktree: no resume question"
  # An isolation: checkout record (worktree_path "") lives in the checkout that holds its file: in this checkout it still asks.
  t6_rec "$d/r/a.md"; sed -i 's/^isolation: .*/isolation: checkout/' "$d/r/a.md"
  t6_run "$d/r" yes "" --active a.md --intent new
  assert_stdout_exact "$(t6_ids)" "resume" "Test T3.8g: an active isolation: checkout record in this checkout still asks resume-or-new"
  case "$t6_out" in *"auto-decision: resume-or-new"*) assert_fail "Test T3.8h: SAY line printed for a checkout record in this checkout: $t6_out" ;; *) assert_pass "Test T3.8h: no SAY line for a checkout record in this checkout" ;; esac
  t6_run "$d/r/sub" yes "" --active ../a.md --intent new
  assert_stdout_exact "$(t6_ids)" "resume" "Test T3.8i: the checkout record is found from a subdirectory too"
  t6_rec "$d/r/a.md"; sed -i 's/^isolation: .*/isolation: checkout/; s/^worktree_path: .*/worktree_path: ""   # none/' "$d/r/a.md"
  t6_run "$d/r" yes "" --active a.md --intent new
  assert_stdout_exact "$(t6_ids)" "resume" "Test T3.8j: an empty worktree_path with a trailing comment is the same checkout record"
  # A checkout record whose file sits in another repository is another checkout: no resume question.
  t6_repo "$d/other"; t6_rec "$d/other/c.md"; sed -i 's/^isolation: .*/isolation: checkout/' "$d/other/c.md"
  t6_run "$d/r" yes "" --active "$d/other/c.md" --intent new
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test T3.8k: a checkout record of another repository: no resume question"
  # A checkout record outside any git repository belongs to no worktree here: no resume question.
  mkdir -p "$d/nogit"; t6_rec "$d/nogit/n.md"
  t6_run "$d/r" yes "" --active "$d/nogit/n.md" --intent new
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test T3.8l: a record outside any git repository is not in this worktree"
  # Two records, one a checkout record here and one in another worktree: asks.
  t3_rec_wt "$d/r/b.md" "$d/elsewhere"
  t6_run "$d/r" yes "" --active b.md --active a.md --intent new
  assert_stdout_exact "$(t6_ids)" "resume" "Test T3.8m: two records, one a checkout record here: asks"
  # The record is committed, so worktree_path is written relative to the main checkout, never to the caller's directory.
  local rel="$d/r/.claude/worktrees/rel"
  git -C "$d/r" worktree add -q -b rel "$rel"
  mkdir -p "$rel/sub"; t3_rec_wt "$rel/a.md" ".claude/worktrees/rel"; cp "$rel/a.md" "$d/r/a.md"
  t6_run "$rel" yes "" --active a.md --intent new
  assert_stdout_exact "$(t6_ids)" "resume" "Test T3.8n: a relative worktree_path naming this worktree still asks resume-or-new"
  t6_run "$rel/sub" yes "" --active ../a.md --intent new
  assert_stdout_exact "$(t6_ids)" "resume" "Test T3.8o: and from a subdirectory of it"
  t6_run "$d/r" yes "" --active a.md --intent new
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test T3.8p: a relative worktree_path naming another worktree: no resume question"
  # Without --intent new nothing changes; with no active record --intent new adds no SAY line.
  t3_rec_wt "$d/r/a.md" "$d/elsewhere"
  t6_run "$d/r" yes "" --active a.md
  assert_stdout_exact "$(t6_ids)" "resume" "Test T3.9: without --intent new an active record in another worktree still asks"
  t6_run "$d/r" yes "" --intent new
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test T3.9b: --intent new with no active record is the plain first round"
  case "$t6_out" in *"SAY "*) assert_fail "Test T3.9c: a SAY line with no auto-decision: $t6_out" ;; *) assert_pass "Test T3.9c: no SAY line when no record was active" ;; esac
  # Usage.
  t6_run "$d/r" yes "" --intent
  assert_exit_code "$t6_rc" "2" "Test T3.10: --intent without a value is a usage error"
  t6_run "$d/r" yes "" --intent resume
  assert_exit_code "$t6_rc" "2" "Test T3.10b: --intent takes only new"
  t6_run "$d/r" yes "" --init Full --intent new
  assert_exit_code "$t6_rc" "2" "Test T3.10c: --init is exclusive with --intent"
}

test_t3_round_pins_warning() {
  # 0.9.0 fix wave (ruling 1): the round and the build gate never run `orchkit pins` (it walks every tracked test file).
  # Timing-free: a copy of the plugin whose bin/orchkit only logs its arguments; no logged call may be `pins`.
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN
  t3_pins_repo "$d/r"
  printf '[approvals]\nopus_root_cause = 1\n' > "$d/set.toml"
  mkdir -p "$d/plug"; cp -R "$REPO_ROOT/plugins/supespec/." "$d/plug/"
  printf '#!/bin/sh\necho "$*" >> "%s/orchkit.calls"\nexit 0\n' "$d" > "$d/plug/bin/orchkit"; chmod +x "$d/plug/bin/orchkit"
  local fn="$d/plug/skills/flow/scripts/flow-next"
  t7_rc=0; t7_out=$(cd "$d/r" && ORCHKIT_CONFIG="$d/set.toml" "$fn" --approval-round p.md 2>"$d/r.stderr") || t7_rc=$?
  assert_exit_code "$t7_rc" 0 "Test T3.11: the round with an unlisted pinning test exits 0"
  case "$t7_out" in *"WARN pins"*|*"SAY add each named test"*) assert_fail "Test T3.11b: the round printed a pins line: $t7_out" ;; *) assert_pass "Test T3.11b: the round prints no WARN pins and no pins SAY" ;; esac
  case "$t7_out" in *"APPROVALS pre-approvals | 0 question(s)"*) assert_pass "Test T3.11e: the round itself prints its header" ;; *) assert_fail "Test T3.11e: $t7_out" ;; esac
  t7_rc=0; t7_out=$(cd "$d/r" && ORCHKIT_CONFIG="$d/set.toml" "$fn" --approval-check p.md 2>"$d/r.stderr") || t7_rc=$?
  case "$t7_out" in *"WARN pins"*) assert_fail "Test T3.14: --approval-check printed a pins line: $t7_out" ;; *) assert_pass "Test T3.14: --approval-check prints no pins line" ;; esac
  # The build gate: a normal-mode call at the build stage runs the round through pa_build_gate.
  local gd; gd=$(mktemp -d)
  wa_setup "$gd" bridge ""; t7_plan "$gd/$WA_PLAN" "-" "-::Add a parser." "-::$WA_RISKY"
  pa_bind "$gd/$WA_RECORD" "$gd/$WA_PLAN"
  wa_rc=0; wa_out=$(cd "$gd" && "$fn" "$WA_FEATURE" "$WA_RECORD" 2>"$gd.stderr") || wa_rc=$?
  case "$wa_out" in "$WA_ASK"*) assert_pass "Test T3.12: the build gate ran the round (it asked the pending approval)" ;; *) assert_fail "Test T3.12: rc=$wa_rc out=$wa_out" ;; esac
  rm -rf "${gd:?}" "${gd:?}.stderr"
  assert_stdout_exact "$([ -f "$d/orchkit.calls" ] && grep -c '^pins' "$d/orchkit.calls" || echo 0)" "0" "Test T3.13: neither the round nor the build gate invoked orchkit pins"
  case "$(grep -c 'pa_pins\|orchkit" pins' "$FLOW_NEXT_REAL" || true)" in 0) assert_pass "Test T3.13b: flow-next carries no pins call" ;; *) assert_fail "Test T3.13b: flow-next still mentions the pins call" ;; esac
}

test_t3_round_asks_the_opus_allowance() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN
  t3_pins_repo "$d/r"
  local q='^ASK Opus allowance: how many Opus dispatches (fix re-checks and root cause) may the flow run without asking again? | 0 (no Opus: park the task and report) | up to 1 | up to 2 | up to 4 | WHY '
  t7_run "$d/r" "" --approval-round p.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c "$q")" "1" "Test T3.15: the round asks the Opus allowance when nothing sets it (same text and options as the old opening question)"
  case "$t7_out" in *"APPROVALS pre-approvals | 1 question(s) | "*"THEN record the Opus allowance answer as opus-allowance: <N>"*"isolate row"*) assert_pass "Test T3.15b: the header counts it and a THEN line says where the answer is recorded" ;; *) assert_fail "Test T3.15b: $t7_out" ;; esac
  case "$(printf '%s\n' "$t7_out" | grep '^ASK Opus allowance')" in *"WHY no orchkit config sets [approvals] opus_root_cause; the answer is an approval of up to N such dispatches, each named when it happens, recorded once as opus-allowance: <N>") assert_pass "Test T3.15c: the WHY says no config sets it" ;; *) assert_fail "Test T3.15c: $t7_out" ;; esac
  case "$(printf '%s\n' "$t7_out" | grep '^ASK ')" in *"approve every action in"*) assert_fail "Test T3.15d: the approve-every-action option was added to the allowance question: $t7_out" ;; *) assert_pass "Test T3.15d: the allowance question does not carry the approve-every-action option" ;; esac
  # A record's opus-allowance on the isolate row skips it (0 is an allowance).
  local note
  for note in "opus-allowance: 2" "opus-allowance: 0" "route: specify; opus-allowance: 3"; do
    t6_rec "$d/r/rec.md" "$note"
    t7_run "$d/r" "" --approval-round p.md --record rec.md
    assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c '^ASK Opus allowance')" "0" "Test T3.16: a record carrying '$note' does not ask the allowance again"
  done
  for note in "opus-allowance: none" "opus-allowance: abc" ""; do
    t6_rec "$d/r/rec.md" "$note"
    t7_run "$d/r" "" --approval-round p.md --record rec.md
    assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c '^ASK Opus allowance')" "1" "Test T3.16b: a record with '$note' is not an allowance: asked"
  done
  # The config skips it, 0 included; a config that says "ask" or cannot be read asks.
  printf '[approvals]\nopus_root_cause = 2\n' > "$d/set.toml"; printf '[approvals]\nopus_root_cause = 0\n' > "$d/zero.toml"; printf '[approvals]\nopus_root_cause = "ask"\n' > "$d/ask.toml"
  t7_run "$d/r" "$d/set.toml" --approval-round p.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c '^ASK Opus allowance')" "0" "Test T3.17: [approvals] opus_root_cause = 2 skips the question"
  t7_run "$d/r" "$d/zero.toml" --approval-round p.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c '^ASK Opus allowance')" "0" "Test T3.17b: opus_root_cause = 0 is a setting: not asked"
  t7_run "$d/r" "$d/ask.toml" --approval-round p.md
  case "$t7_out" in *"ASK Opus allowance"*"WHY the orchkit config (ask.toml) sets no integer [approvals] opus_root_cause"*) assert_pass "Test T3.17c: an \"ask\" config asks and says so" ;; *) assert_fail "Test T3.17c: $t7_out" ;; esac
  t7_run "$d/r" "$d/missing.toml" --approval-round p.md
  case "$t7_out" in *"ASK Opus allowance"*"WHY the orchkit config could not be read (missing.toml)"*) assert_pass "Test T3.17d: an unreadable config asks and says so" ;; *) assert_fail "Test T3.17d: $t7_out" ;; esac
  # The record, resumed with the allowance on its isolate row, and a plan that has Opus tasks the allowance covers: no allowance question.
  t7_plan "$d/r/o.md" "| O1 | opus | final review on Opus | 1 | one Opus run of spend | |" "O1::Dispatch supespec:auditor-opus."
  t6_rec "$d/r/rec.md" "opus-allowance: 2"
  t7_run "$d/r" "" --approval-round o.md --record rec.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c '^ASK ')" "0" "Test T3.18: a plan with an Opus task and a recorded allowance that covers it asks nothing"
  # A blanket approval settles the actions, not the allowance: asked once when nothing sets it.
  t6_rec "$d/r/rec.md" "approved: all (o.md)"
  t7_run "$d/r" "" --approval-round o.md --record rec.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c '^ASK ')" "1" "Test T3.19: a blanket approval and no allowance: only the allowance is asked"
  case "$t7_out" in *"APPROVALS pre-approvals | 1 question(s) | "*"ASK Opus allowance:"*) assert_pass "Test T3.19b: the header counts the one question" ;; *) assert_fail "Test T3.19b: $t7_out" ;; esac
  t6_rec "$d/r/rec.md" "approved: all (o.md); opus-allowance: 1"
  t7_run "$d/r" "" --approval-round o.md --record rec.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c '^ASK ')" "0" "Test T3.19c: a blanket approval and a recorded allowance: nothing to ask"
}

test_t3_round_holds_at_most_four_questions() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN
  t3_pins_repo "$d/r"
  local many="" i
  for i in 1 2 3 4 5 6 7 8; do many="$many| A$i | outward | action $i | 1 | cost $i | |\n| B$i | irreversible | action $i | 1 | cost $i | |\n| O$i | opus | action $i | 1 | cost $i | |\n| C$i | cost | action $i | 1 | cost $i | |\n"; done
  t7_plan "$d/r/m.md" "$many" "none::Add a parser."
  printf '[approvals]\nbudget_usd = 5\n' > "$d/b.toml"
  t7_run "$d/r" "$d/b.toml" --approval-round m.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep '^ASK ' | grep -vc '^ASK approve this one item?')" "2" "Test T3.20: every class pending and no allowance: exactly 2 questions beside the 8 one-item ones"
  case "$t7_out" in *"APPROVALS pre-approvals | 10 question(s) | "*"at most 4 here, further calls past 4"*) assert_pass "Test T3.20b: the header says 10 and the cap" ;; *) assert_fail "Test T3.20b: $t7_out" ;; esac
  case "$(printf '%s\n' "$t7_out" | grep '^ASK ' | grep -v '^ASK approve this one item?' | tail -n 1)" in "ASK Opus allowance:"*) assert_pass "Test T3.20c: the allowance comes before the one-item questions only" ;; *) assert_fail "Test T3.20c: $t7_out" ;; esac
  local first; first=$(printf '%s\n' "$t7_out" | grep '^ASK ' | head -n 1)
  case "$first" in "ASK approve the listed outward and irreversible actions?"*"approve every action in m.md"*) assert_pass "Test T3.20d: the first question still offers approve every action" ;; *) assert_fail "Test T3.20d: $first" ;; esac
  local n
  # An older plan (no table) with flagged actions: one batched question plus the allowance.
  t7_plan "$d/r/n.md" "-" "-::Run: git push upstream feature" "-::Dispatch supespec:auditor-opus."
  t7_run "$d/r" "" --approval-round n.md
  n=$(printf '%s\n' "$t7_out" | grep -c '^ASK ')
  if [ "$n" -ge 1 ] && [ "$n" -le 4 ]; then assert_pass "Test T3.21: an older plan stays within 4 questions ($n)"; else assert_fail "Test T3.21: $t7_out"; fi
  case "$t7_out" in *"ASK Opus allowance"*) assert_pass "Test T3.21b: an older plan's round asks the allowance when unset" ;; *) assert_fail "Test T3.21b: $t7_out" ;; esac
}

test_t3_docs_say_what_moved() {
  local reg="$REPO_ROOT/plugins/supespec/reference/autonomy.md"
  case "$(grep '^| resume-or-new ' "$reg")" in *"auto-decided"*"--intent new"*) assert_pass "Test T3.22: the stop registry has a resume-or-new row, auto-decided on --intent new" ;; *) assert_fail "Test T3.22: $(grep '^| resume-or-new ' "$reg")" ;; esac
  case "$(grep '^The Opus allowance question' "$reg")" in *"planning-end round"*"isolate"*) assert_pass "Test T3.23: the Opus allowance paragraph says it is asked at the planning-end round" ;; *) assert_fail "Test T3.23: $(grep '^The Opus allowance question' "$reg")" ;; esac
  case "$(grep '^`flow-next --approval-round PLAN' "$reg")" in *"at most 4 \`ASK\` lines"*) assert_pass "Test T3.24: the round cap is 4" ;; *) assert_fail "Test T3.24: $(grep '^`flow-next --approval-round PLAN' "$reg")" ;; esac
  case "$(grep '^| opening-opus ' "$reg")" in *"approval-opus-allowance"*|*"planning-end"*) assert_pass "Test T3.25: the opening-opus registry row says the question moved" ;; *) assert_fail "Test T3.25: $(grep '^| opening-opus ' "$reg")" ;; esac
}

test_t3_opening_asks_no_opus_question
test_t3_intent_new_answers_resume_or_new
test_t3_round_pins_warning
test_t3_round_asks_the_opus_allowance
test_t3_round_holds_at_most_four_questions
test_t3_docs_say_what_moved

# 0.11.0 Task 4 (resume reads STATE.md): with an active record, the resume question's WHY names the plan's
# .superpowers/sdd/<plan-stem>/STATE.md and its Done value when that file is well formed. With none, an unreadable
# or a malformed one the line is exactly what it was, and the call still holds one question.
st_rec() {
  printf -- '---\nstatus: active\nflow: Full\nisolation: checkout\nworktree_path: ""\nfeature_dir: pending\nsdd_plan_path: %s\nstarted: 2026-11-19\nupdated: 2026-11-19\n---\n\n| Stage | Status | Note | Artifact |\n|-------|--------|------|----------|\n| isolate | done | | |\n| build | pending | | |\n' "$2" > "$1"
}
st_state() {
  mkdir -p "$(dirname "$1")"
  printf '# STATE p-plan\nUpdated: 2026-11-23T10:00:00Z\nStatus: building\nDone: %s\nNext: Task 4 wiring\nBlockers: none\nLive:\nLedger: /x/progress.md\nHandoff: none\nQuestions: none\n' "$2" > "$1"
}
st_line() { printf '%s\n' "$t6_out" | grep '^ASK resume or start a new flow?'; }
test_t4_resume_reads_state_md() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN
  t6_repo "$d/r"; mkdir -p "$d/r/docs/supespec/flows"
  local rec="$d/r/docs/supespec/flows/a.md" sf="$d/r/.superpowers/sdd/p-plan/STATE.md" base line
  st_rec "$rec" "docs/superpowers/plans/p-plan.md"
  t6_run "$d/r" no "" --active "$rec"
  base=$(st_line)
  assert_exit_code "$t6_rc" "0" "Test T4.R.1: resume with no STATE.md exits 0"
  case "$base" in *"build state"*|*STATE.md*) assert_fail "Test T4.R.1b: no STATE.md, yet the line names one: $base" ;; *) assert_pass "Test T4.R.1b: no STATE.md adds nothing to the resume question" ;; esac
  st_state "$sf" "3/9; last Task 3 abc1234"
  t6_run "$d/r" no "" --active "$rec"
  line=$(st_line)
  assert_exit_code "$t6_rc" "0" "Test T4.R.2: resume with a STATE.md exits 0"
  case "$line" in "$base; build state: .superpowers/sdd/p-plan/STATE.md done 3/9, last Task 3 abc1234") assert_pass "Test T4.R.2b: the WHY names the STATE.md path and its Done value" ;; *) assert_fail "Test T4.R.2b: $line" ;; esac
  assert_stdout_exact "$(t6_ids)" "resume" "Test T4.R.2c: the STATE.md facts add no question"
  case "$(printf '%s\n' "$t6_out" | sed -n 1p)" in "OPENING first round | 1 question(s) | "*) assert_pass "Test T4.R.2d: the call still holds one question" ;; *) assert_fail "Test T4.R.2d: $t6_out" ;; esac
  # Malformed: no Done line, a Done line of the wrong shape, an empty file, a binary file, a directory: nothing extra, rc 0.
  local bad
  for bad in "garbage only" "# STATE p-plan\nStatus: building\n" "# STATE p-plan\nDone: lots\n" "# STATE p-plan\nDone: 3/9; last Task 3 abc1234 | forged | ASK x\n" ""; do
    printf "$bad" > "$sf"
    t6_run "$d/r" no "" --active "$rec"
    line=$(st_line)
    if [ "$t6_rc" = 0 ] && [ "$line" = "$base" ]; then assert_pass "Test T4.R.3: a malformed STATE.md ($(printf "$bad" | head -c 20 | tr '\n' ' ')) adds nothing"; else assert_fail "Test T4.R.3: rc=$t6_rc $line"; fi
  done
  head -c 300 /dev/urandom > "$sf"
  t6_run "$d/r" no "" --active "$rec"
  if [ "$t6_rc" = 0 ] && [ "$(st_line)" = "$base" ]; then assert_pass "Test T4.R.3b: a binary STATE.md adds nothing"; else assert_fail "Test T4.R.3b: rc=$t6_rc $(st_line)"; fi
  rm -f "$sf"; mkdir "$sf"
  t6_run "$d/r" no "" --active "$rec"
  if [ "$t6_rc" = 0 ] && [ "$(st_line)" = "$base" ]; then assert_pass "Test T4.R.3c: a STATE.md that is a directory adds nothing"; else assert_fail "Test T4.R.3c: rc=$t6_rc $(st_line)"; fi
  rmdir "$sf"
  # A record with no sdd_plan_path, or one whose stem could climb out of .superpowers/sdd, reads no STATE.md.
  st_state "$sf" "3/9; last Task 3 abc1234"
  t6_rec "$d/r/docs/supespec/flows/b.md"
  t6_run "$d/r" no "" --active "$d/r/docs/supespec/flows/b.md"
  case "$(st_line)" in *STATE.md*) assert_fail "Test T4.R.4: a record without sdd_plan_path read a STATE.md: $(st_line)" ;; *) assert_pass "Test T4.R.4: a record without sdd_plan_path adds nothing" ;; esac
  # The stems `..` and `.` would read .superpowers/STATE.md and .superpowers/sdd/STATE.md: both exist and are well formed here,
  # so only the stem guard keeps them out.
  st_state "$d/r/.superpowers/STATE.md" "3/9; last Task 3 abc1234"; st_state "$d/r/.superpowers/sdd/STATE.md" "3/9; last Task 3 abc1234"
  st_rec "$d/r/docs/supespec/flows/c.md" "../../../../.."
  t6_run "$d/r" no "" --active "$d/r/docs/supespec/flows/c.md"
  case "$(st_line)" in *STATE.md*) assert_fail "Test T4.R.5: a climbing plan path read a STATE.md: $(st_line)" ;; *) assert_pass "Test T4.R.5: a plan path that climbs reads no STATE.md" ;; esac
  st_rec "$d/r/docs/supespec/flows/c.md" "docs/superpowers/plans/."
  t6_run "$d/r" no "" --active "$d/r/docs/supespec/flows/c.md"
  case "$(st_line)" in *STATE.md*) assert_fail "Test T4.R.5b: a plan path with stem . read a STATE.md: $(st_line)" ;; *) assert_pass "Test T4.R.5b: a plan path with stem . reads no STATE.md" ;; esac
  # Two records, only one with a STATE.md: only that one is named.
  st_rec "$d/r/docs/supespec/flows/e.md" "docs/superpowers/plans/other.md"
  t6_run "$d/r" no "" --active "$rec" --active "$d/r/docs/supespec/flows/e.md"
  line=$(st_line)
  case "$line" in *"build state: .superpowers/sdd/p-plan/STATE.md done 3/9"*) case "$line" in *other*STATE.md*) assert_fail "Test T4.R.6: named a STATE.md that does not exist: $line" ;; *) assert_pass "Test T4.R.6: only the record with a STATE.md is named" ;; esac ;; *) assert_fail "Test T4.R.6: $line" ;; esac
  # Two records in one repo, both with a STATE.md under different stems: both clauses, joined with `; `, in --active order.
  local pre
  pre="${line%%; build state:*}"
  st_state "$d/r/.superpowers/sdd/q-plan/STATE.md" "7/9; last Task 7 fff0000"
  st_rec "$d/r/docs/supespec/flows/f.md" "docs/superpowers/plans/q-plan.md"
  t6_run "$d/r" no "" --active "$rec" --active "$d/r/docs/supespec/flows/f.md"
  line=$(st_line); pre="${line%%; build state:*}"
  assert_stdout_exact "${line#"$pre"}" "; build state: .superpowers/sdd/p-plan/STATE.md done 3/9, last Task 3 abc1234; .superpowers/sdd/q-plan/STATE.md done 7/9, last Task 7 fff0000" "Test T4.R.7: two records in one repo give two clauses joined with a semicolon"
  # A record that lives in another checkout reads that checkout's STATE.md (same stem, different Done), not the one flow-next runs in.
  # An absolute path outside the repo is shown as its basename (display_rel).
  t6_repo "$d/r2"; mkdir -p "$d/r2/docs/supespec/flows"
  st_rec "$d/r2/docs/supespec/flows/o.md" "docs/superpowers/plans/p-plan.md"
  st_state "$d/r2/.superpowers/sdd/p-plan/STATE.md" "5/9; last Task 5 def5678"
  t6_run "$d/r" no "" --active "$rec" --active "$d/r2/docs/supespec/flows/o.md"
  line=$(st_line); pre="${line%%; build state:*}"
  assert_stdout_exact "${line#"$pre"}" "; build state: .superpowers/sdd/p-plan/STATE.md done 3/9, last Task 3 abc1234; STATE.md done 5/9, last Task 5 def5678" "Test T4.R.8: a record in another checkout reads its own checkout's STATE.md"
  t6_run "$d/r" no "" --active "$d/r2/docs/supespec/flows/o.md"
  line=$(st_line)
  case "$line" in *"; build state: STATE.md done 5/9, last Task 5 def5678") assert_pass "Test T4.R.8b: a lone record in another checkout names its own STATE.md, not this checkout's" ;; *) assert_fail "Test T4.R.8b: $line" ;; esac
}
test_t4_resume_reads_state_md

# ============================================================
# 0.11.0 Task 6: flow-next additions. CO.* the orchkit config offer (#43), PC.* the plan re-check after edits (#2), OQ.* the two Opus
# questions merged (#57), AF.* the analyze auto-fix commit check (#21).
# ============================================================
test_t6_config_offer() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN
  local yes_line no_line
  t6_repo "$d/r"; git -C "$d/r" checkout -q -b trunk
  T6_CONFIG_OPT_IN=1 t6_run "$d/r" yes ""
  assert_exit_code "$t6_rc" "0" "Test CO.1a: the opening exits 0"
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree config" "Test CO.1: no config and no marker: the config question is the last of the round"
  assert_stdout_exact "$(printf '%s\n' "$t6_out" | head -1 | cut -d'|' -f1-2)" "OPENING first round | 4 question(s) " "Test CO.1b: the round holds 4 questions"
  assert_stdout_exact "$(printf '%s\n' "$t6_out" | grep -c '^ASK ')" "4" "Test CO.1c: at most 4 ASK lines"
  local q; q=$(printf '%s\n' "$t6_out" | grep '^ASK keep an orchkit config')
  assert_stdout_exact "${q%% WHY *}" "ASK keep an orchkit config (.supespec/orchkit.toml) for this project? | yes, write a minimal config (Recommended) | no, never ask again |" "Test CO.2: the question and its two answers"
  case "$q" in *'[project] integration_branch = "trunk"'*"wait-guard"*".supespec/orchkit-declined") assert_pass "Test CO.2b: the WHY names the detected branch, the wait-guard and the decline marker" ;; *) assert_fail "Test CO.2b: $q" ;; esac
  yes_line='THEN if the config answer is yes | write .supespec/orchkit.toml holding only [project] integration_branch = "trunk", then commit it (before a new worktree is created)'
  no_line='THEN if the config answer is no | create .supespec/orchkit-declined in the main worktree and commit it'
  assert_stdout_exact "$(printf '%s\n' "$t6_out" | grep -cxF -e "$yes_line" -e "$no_line")" "2" "Test CO.3: both THEN lines"
  # The offer never writes anything itself.
  [ ! -e "$d/r/.supespec/orchkit.toml" ] && [ ! -e "$d/r/.supespec/orchkit-declined" ] && assert_pass "Test CO.3b: the opening writes no config and no marker" || assert_fail "Test CO.3b: a file was written"
  # The same question closes the --new round; the resume round never asks it.
  T6_CONFIG_OPT_IN=1 t6_run "$d/r" yes "" --new
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree config" "Test CO.4: the --new round asks it too"
  t6_rec "$d/r/a.md" ""
  T6_CONFIG_OPT_IN=1 t6_run "$d/r" yes "" --active a.md
  assert_stdout_exact "$(t6_ids)" "resume" "Test CO.4b: the resume round asks only resume"
  # More flows than options and every optional question present: still 4.
  T6_CONFIG_OPT_IN=1 t6_run "$d/r" yes "" --flow "Spec to Build" --flow Full --flow A --flow B --flow C --flow D
  assert_stdout_exact "$(printf '%s\n' "$t6_out" | grep -c '^ASK ')" "4" "Test CO.4c: six flows named: the round still holds 4 questions"
  # Anything that is a config settles it: ORCHKIT_CONFIG, .supespec/orchkit.toml (here or above), the legacy .orchkit.toml.
  printf '[project]\nintegration_branch = "trunk"\n' > "$d/c.toml"
  T6_CONFIG_OPT_IN=1 t6_run "$d/r" yes "$d/c.toml"
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test CO.5: ORCHKIT_CONFIG names a file: no config question"
  mkdir -p "$d/r/.supespec"; cp "$d/c.toml" "$d/r/.supespec/orchkit.toml"
  T6_CONFIG_OPT_IN=1 t6_run "$d/r" yes ""
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test CO.5b: .supespec/orchkit.toml exists: no config question"
  rm -f "$d/r/.supespec/orchkit.toml"; cp "$d/c.toml" "$d/r/.orchkit.toml"
  T6_CONFIG_OPT_IN=1 t6_run "$d/r" yes ""
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test CO.5c: the legacy .orchkit.toml counts"
  rm -f "$d/r/.orchkit.toml"
  mkdir -p "$d/up/.supespec"; cp "$d/c.toml" "$d/up/.supespec/orchkit.toml"; t6_repo "$d/up/sub"; git -C "$d/up/sub" checkout -q -b trunk
  T6_CONFIG_OPT_IN=1 t6_run "$d/up/sub" yes ""
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test CO.5d: a config in a parent directory counts (orchkit walks up)"
  # The decline marker is the main worktree's: a linked worktree's own marker does not decline.
  git -C "$d/r" worktree add -q -b wt "$d/wt"
  T6_CONFIG_OPT_IN=1 t6_run "$d/wt" yes ""
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree config" "Test CO.6: a linked worktree with no marker anywhere asks"
  mkdir -p "$d/wt/.supespec"; : > "$d/wt/.supespec/orchkit-declined"
  T6_CONFIG_OPT_IN=1 t6_run "$d/wt" yes ""
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree config" "Test CO.6b: a marker only in the linked worktree does not decline (it is looked up in the main worktree)"
  mkdir -p "$d/r/.supespec"; : > "$d/r/.supespec/orchkit-declined"
  T6_CONFIG_OPT_IN=1 t6_run "$d/wt" yes ""
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test CO.6c: the marker in the main worktree declines for the linked worktree too"
  T6_CONFIG_OPT_IN=1 t6_run "$d/r" yes ""
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test CO.6d: and for the main worktree"
  # The default branch comes from origin/HEAD when there is one, else the main worktree's branch; a detached HEAD detects nothing.
  rm -f "$d/r/.supespec/orchkit-declined"
  git -C "$d/r" symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/develop
  T6_CONFIG_OPT_IN=1 t6_run "$d/r" yes ""
  case "$(printf '%s\n' "$t6_out" | grep '^ASK keep an orchkit config')" in *'integration_branch = "develop"'*) assert_pass "Test CO.7: origin/HEAD names the integration branch" ;; *) assert_fail "Test CO.7: $t6_out" ;; esac
  t6_repo "$d/det"; git -C "$d/det" checkout -q --detach
  T6_CONFIG_OPT_IN=1 t6_run "$d/det" yes ""
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test CO.8: a detached HEAD detects no branch: the question is not asked"
  t6_repo "$d/odd"; git -C "$d/odd" checkout -q -b 'odd"name'
  T6_CONFIG_OPT_IN=1 t6_run "$d/odd" yes ""
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test CO.8b: a branch name that cannot sit in a TOML string is not offered"
  # The default helper pre-creates the marker, so every other opening test is unchanged.
  t6_run "$d/r" yes ""
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test CO.9: t6_run pre-creates .supespec/orchkit-declined"
  # Branch review F1: a repo with ~40 linked worktrees (one per task, supespec's shape) writes its porcelain list in several chunks, so
  # a pipeline that quits early (awk ... exit) made git die of SIGPIPE and pipefail blanked the main worktree: the offer dropped out at random.
  t6_repo "$d/many"; git -C "$d/many" checkout -q -b trunk
  local i
  for i in $(seq 1 40); do git -C "$d/many" worktree add -q -b "task-with-a-long-branch-name-$i" "$d/many-linked-worktrees-directory-with-a-long-name/task-$i"; done
  local seen=0
  for i in $(seq 1 10); do
    T6_CONFIG_OPT_IN=1 t6_run "$d/many" yes ""
    [ "$(t6_ids)" = "flow brainstorm worktree config" ] && seen=$((seen + 1))
  done
  assert_stdout_exact "$seen" "10" "Test CO.10: a repo with 40 linked worktrees offers the config in all 10 openings"
}
test_t6_config_offer

test_t6_plan_recheck_after_edits() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN
  t6_repo "$d/w"
  t7_plan "$d/w/p.md" "-" "-::Add a parser."
  git -C "$d/w" add p.md; git -C "$d/w" commit -q -m plan
  local sha; sha=$(git -C "$d/w" rev-parse HEAD)
  t6_rec "$d/w/rec.md" "plan-checked: $sha"
  t7_run "$d/w" "" --approval-round p.md --record rec.md
  assert_exit_code "$t7_rc" "0" "Test PC.1a: the round exits 0"
  case "$t7_out" in *"WARN plan changed since check"*) assert_fail "Test PC.1: a plan unchanged since the check warned: $t7_out" ;; *) assert_pass "Test PC.1: no commit on the plan since the check: no warning" ;; esac
  echo more >> "$d/w/p.md"; git -C "$d/w" commit -q -am "edit plan"
  t7_run "$d/w" "" --approval-round p.md --record rec.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep '^WARN ')" "WARN plan changed since check: 1 commits" "Test PC.2: one commit on the plan since the check"
  echo again >> "$d/w/p.md"; git -C "$d/w" commit -q -am "edit plan again"
  echo other > "$d/w/other.txt"; git -C "$d/w" add other.txt; git -C "$d/w" commit -q -m "other file"
  t7_run "$d/w" "" --approval-round p.md --record rec.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep '^WARN ')" "WARN plan changed since check: 2 commits" "Test PC.3: two commits on the plan count, a commit on another file does not"
  # The warning comes before the THEN lines (with the NOTE lines) and does not change the questions.
  local w t; w=$(printf '%s\n' "$t7_out" | grep -n '^WARN ' | head -1 | cut -d: -f1); t=$(printf '%s\n' "$t7_out" | grep -n '^THEN ' | head -1 | cut -d: -f1)
  if [ -n "$w" ] && { [ -z "$t" ] || [ "$w" -lt "$t" ]; }; then assert_pass "Test PC.4: the warning precedes the THEN lines"; else assert_fail "Test PC.4: $t7_out"; fi
  # A newer token stands (the last one): re-checking at HEAD clears it.
  t6_rec "$d/w/rec.md" "plan-checked: $sha; plan-checked: $(git -C "$d/w" rev-parse HEAD)"
  t7_run "$d/w" "" --approval-round p.md --record rec.md
  case "$t7_out" in *"WARN "*) assert_fail "Test PC.5: the last token should stand: $t7_out" ;; *) assert_pass "Test PC.5: the last plan-checked token stands" ;; esac
  # A token that is no sha, or no commit here, is a warning of its own (fail closed); no token warns nothing.
  t6_rec "$d/w/rec.md" "plan-checked: zzz"
  t7_run "$d/w" "" --approval-round p.md --record rec.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep '^WARN ')" "WARN plan-checked token is not a commit of this repository; run the plan check again" "Test PC.6: a malformed token warns"
  t6_rec "$d/w/rec.md" "plan-checked: deadbee"
  t7_run "$d/w" "" --approval-round p.md --record rec.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep '^WARN ')" "WARN plan-checked token is not a commit of this repository; run the plan check again" "Test PC.6b: a sha that is no commit here warns"
  # Fix round 1 (F1): a token on a record with two isolate rows, and a malformed token after a valid one, fail closed.
  local bad_warn="WARN plan-checked token is not a commit of this repository; run the plan check again" head_sha
  head_sha=$(git -C "$d/w" rev-parse HEAD)
  t6_rec "$d/w/rec.md" "plan-checked: $head_sha"; printf '| isolate | done | | |\n' >> "$d/w/rec.md"
  t7_run "$d/w" "" --approval-round p.md --record rec.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep '^WARN ')" "$bad_warn" "Test PC.11: a valid token on a record with two isolate rows warns (fail closed)"
  t6_rec "$d/w/rec.md" "plan-checked: $head_sha; plan-checked: nothex"
  t7_run "$d/w" "" --approval-round p.md --record rec.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep '^WARN ')" "$bad_warn" "Test PC.12: a malformed token after a valid one warns (the last valid sha does not win)"
  # Fix round 1 (F2): a 5 or 6 digit prefix of a real commit is a bad token (7 to 40 hex digits).
  t6_rec "$d/w/rec.md" "plan-checked: ${head_sha:0:5}"
  t7_run "$d/w" "" --approval-round p.md --record rec.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep '^WARN ')" "$bad_warn" "Test PC.13: a 5 digit prefix of a real commit is refused"
  t6_rec "$d/w/rec.md" "plan-checked: ${head_sha:0:6}"
  t7_run "$d/w" "" --approval-round p.md --record rec.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep '^WARN ')" "$bad_warn" "Test PC.13b: a 6 digit prefix of a real commit is refused"
  t6_rec "$d/w/rec.md" "plan-checked: ${head_sha:0:7}"
  t7_run "$d/w" "" --approval-round p.md --record rec.md
  case "$t7_out" in *"not a commit"*) assert_fail "Test PC.13c: a 7 digit prefix of a real commit is a valid token: $t7_out" ;; *) assert_pass "Test PC.13c: a 7 digit prefix of a real commit is accepted" ;; esac
  t6_rec "$d/w/rec.md" ""
  t7_run "$d/w" "" --approval-round p.md --record rec.md
  case "$t7_out" in *"WARN "*) assert_fail "Test PC.7: a record with no token warned: $t7_out" ;; *) assert_pass "Test PC.7: no token, no warning" ;; esac
  # No --record: nothing to read, nothing said. The check mode never warns.
  t7_run "$d/w" "" --approval-round p.md
  case "$t7_out" in *"plan changed since check"*) assert_fail "Test PC.8: a round with no record warned" ;; *) assert_pass "Test PC.8: no --record, no warning" ;; esac
  t6_rec "$d/w/rec.md" "plan-checked: $sha"
  t7_run "$d/w" "" --approval-check p.md --record rec.md
  case "$t7_out" in *"plan changed since check"*) assert_fail "Test PC.9: --approval-check warned" ;; *) assert_pass "Test PC.9: --approval-check never prints the plan warning" ;; esac
  # The warning also shows on a round with nothing to ask.
  t7_plan "$d/w/p.md" "-" "-::Add a parser."; git -C "$d/w" commit -q -am "rewrite plan"
  t6_rec "$d/w/rec.md" "plan-checked: $sha; opus-allowance: 1"
  t7_run "$d/w" "" --approval-round p.md --record rec.md
  case "$t7_out" in "APPROVALS pre-approvals | 0 question(s) | "*"WARN plan changed since check: "*" commits"*) assert_pass "Test PC.10: the warning is printed with a 0-question header too" ;; *) assert_fail "Test PC.10: $t7_out" ;; esac
}
test_t6_plan_recheck_after_edits

test_t6_two_opus_questions_merged() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN; mkdir "$d/w"; measure_rerun_git_init "$d/w"
  local rows="| A1 | outward | push the tag to origin | 2 | the branch becomes public | |\n| O1 | opus | final review on Opus | 1 | one Opus run of spend | |\n| O2 | opus | second review on Opus | 1 | another Opus run | |"
  t7_plan "$d/w/p.md" "$rows" "O1::Dispatch supespec:auditor-opus." "O2::Dispatch supespec:auditor-opus." "A1::Run: git push upstream feature"
  t7_run "$d/w" "" --approval-round p.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -cE '^ASK (Opus|approve the Opus)')" "1" "Test OQ.1: a plan that needs Opus with no allowance set asks ONE Opus question"
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c '^ASK ')" "2" "Test OQ.1b: the actions question and the one Opus question"
  case "$(printf '%s\n' "$t7_out" | grep -E '^ASK (Opus|approve the Opus)')" in "ASK Opus allowance: how many Opus dispatches (fix re-checks and root cause) may the flow run without asking again? | 0 (no Opus: park the task and report) | up to 1 | up to 2 | up to 4 | WHY "*"; the plan lists 2 Opus action(s): an allowance of at least 2 approves them, a smaller one parks the Opus tasks beyond it") assert_pass "Test OQ.2: it is the allowance question, with the plan's need at the end of its WHY" ;; *) assert_fail "Test OQ.2: $t7_out" ;; esac
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c '^THEN record the Opus answer\|^THEN record the Opus allowance answer')" "1" "Test OQ.3: one THEN line records the Opus answer"
  # An unreadable config merges the same way and says why.
  t7_run "$d/w" "$d/missing.toml" --approval-round p.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -cE '^ASK (Opus|approve the Opus)')" "1" "Test OQ.4: an unreadable config: still one Opus question"
  case "$t7_out" in *"ASK Opus allowance"*"could not be read (missing.toml)"*"; the plan lists 2 Opus action(s)"*) assert_pass "Test OQ.4b: and it says the config could not be read" ;; *) assert_fail "Test OQ.4b: $t7_out" ;; esac
  # A plan with no Opus action: the allowance question is exactly as before (no plan clause).
  t7_plan "$d/w/q.md" "-" "-::Add a parser."
  t7_run "$d/w" "" --approval-round q.md
  case "$(printf '%s\n' "$t7_out" | grep '^ASK Opus allowance')" in *"the plan lists"*) assert_fail "Test OQ.5: a plan with no Opus action got the plan clause" ;; *) assert_pass "Test OQ.5: no Opus action in the plan: the allowance question carries no plan clause" ;; esac
  # A recorded allowance below the need still asks the dispatch question (no allowance question is asked then): one Opus ask.
  t6_rec "$d/w/rec.md" "opus-allowance: 1"
  t7_run "$d/w" "" --approval-round p.md --record rec.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -cE '^ASK (Opus|approve the Opus)')" "1" "Test OQ.6: a recorded allowance below the need: one Opus question"
  case "$t7_out" in *"ASK approve the Opus dispatches in the plan?"*) assert_pass "Test OQ.6b: it is the dispatch question" ;; *) assert_fail "Test OQ.6b: $t7_out" ;; esac
  # A config allowance below the need is a NOTE and asks nothing.
  printf '[approvals]\nopus_root_cause = 1\n' > "$d/one.toml"
  t7_run "$d/w" "$d/one.toml" --approval-round p.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -cE '^ASK (Opus|approve the Opus)')" "0" "Test OQ.7: a config allowance asks no Opus question"
  # Every class pending: the round holds 3 questions (4 at most).
  local all="| A1 | outward | push the tag to origin | 2 | the branch becomes public | |\n| A2 | irreversible | remove the build folder | 3 | the folder is gone | |\n| O1 | opus | final review on Opus | 1 | one Opus run | |\n| C1 | cost | the whole build wave | 4 | about 8 dollars over | |"
  t7_plan "$d/w/m.md" "$all" "O1::Dispatch supespec:auditor-opus." "A1::Run: git push upstream feature" "A2::Run: rm -rf build" "C1::Add a reader.
Estimate: \$8"
  printf '[approvals]\nbudget_usd = 5\n' > "$d/b.toml"
  t7_run "$d/w" "$d/b.toml" --approval-round m.md
  local n; n=$(printf '%s\n' "$t7_out" | grep -c '^ASK ')
  if [ "$n" -le 4 ]; then assert_pass "Test OQ.8: the round holds at most 4 questions ($n)"; else assert_fail "Test OQ.8: $n questions"; fi
}
test_t6_two_opus_questions_merged

test_t6_analyze_autofix_commit() {
  local d token; d=$(mktemp -d); trap "rm -rf $d" RETURN
  token='auto-decision: critical-analyze = fix (re-run the owning stage) once (CRITICAL finding C1 in spec.md)'
  t11_make_fixture "$d" "# placeholder" "$G2_ROWS_ANALYZE"
  measure_rerun_git_init "$d"; git -C "$d" add -A; git -C "$d" commit -q -m base
  # First call, feature directory dirty: the check is for the re-run only, so NEXT analyze as before.
  echo fix >> "$T11_FEATURE_DIR/spec.md"
  ad_run critical-analyze analyze "fix (re-run the owning stage) once" "CRITICAL finding C1 in spec.md"
  case "$ad_out" in "NEXT analyze | WHY critical-analyze proceeds with "*) assert_pass "Test AF.1: the first call is NEXT analyze" ;; *) assert_fail "Test AF.1: $ad_out" ;; esac
  # The re-run (the token is on the row), the fix not committed: the ask to commit it, in place of the finding ask.
  t11_make_fixture "$d" "# placeholder" "$(printf '%s\n' "$G2_ROWS_ANALYZE" | sed "s#^| analyze | running | | |#| analyze | running | $token | |#")"
  git -C "$d" add -A; git -C "$d" commit -q -m "record"; echo "the fix" >> "$T11_FEATURE_DIR/spec.md"
  ad_run critical-analyze analyze "fix (re-run the owning stage) once" "CRITICAL finding C1 in spec.md"
  assert_exit_code "$ad_rc" "0" "Test AF.2a: the re-run exits 0"
  case "$ad_out" in "ASK commit the fix first | commit the owning stage's output, then run analyze again | stop? | WHY critical-analyze on the analyze row already carries its auto-decision token and "*"specs/006-example"*" has uncommitted changes"*) assert_pass "Test AF.2: a dirty feature directory on the re-run asks to commit the fix first" ;; *) assert_fail "Test AF.2: $ad_out" ;; esac
  case "$ad_out" in *"NEXT "*) assert_fail "Test AF.2b: the re-run printed a NEXT" ;; *) assert_pass "Test AF.2b: no NEXT on the dirty re-run" ;; esac
  assert_stdout_exact "$(printf '%s\n' "$ad_out" | wc -l | tr -d ' ')" "1" "Test AF.2c: one line"
  # A new untracked file in the feature directory is a change too.
  git -C "$d" add -A; git -C "$d" commit -q -m fix; echo n > "$T11_FEATURE_DIR/new.md"
  ad_run critical-analyze analyze "fix (re-run the owning stage) once" "CRITICAL finding C1 in spec.md"
  case "$ad_out" in "ASK commit the fix first | "*) assert_pass "Test AF.3: an untracked file in the feature directory counts" ;; *) assert_fail "Test AF.3: $ad_out" ;; esac
  # Committed: the re-run goes on to the finding ask (it never proceeds). Changes outside the feature directory do not count.
  git -C "$d" add -A; git -C "$d" commit -q -m "fix 2"; echo x > "$d/elsewhere.txt"
  ad_run critical-analyze analyze "fix (re-run the owning stage) once" "CRITICAL finding C1 in spec.md"
  case "$ad_out" in "ASK CRITICAL analyze finding remains after the one automatic fix: "*) assert_pass "Test AF.4: a clean feature directory: the finding ask, never a proceed" ;; *) assert_fail "Test AF.4: $ad_out" ;; esac
  # Another stop's repeat is not touched by the check.
  ad_run start-point analyze analyze "artifacts present"
  echo y >> "$T11_FEATURE_DIR/spec.md"
  ad_run start-point analyze analyze "artifacts present"
  case "$ad_out" in *"commit the fix first"*) assert_fail "Test AF.5: another stop asked to commit" ;; *) assert_pass "Test AF.5: only critical-analyze checks the feature directory" ;; esac
  # Branch review F9: a fix that clears the CRITICAL never reaches a second critical-analyze call, so the plain NEXT analyze (the owning
  # stage re-ran, the token is on the analyze row) asks for the commit too. Clean directory, no token, or another next stage: plain NEXT.
  local af_rows; af_rows=$(printf '%s\n' "$G2_ROWS_ANALYZE" | sed "s#^| analyze | running | | |#| analyze | running | $token | |#")
  t11_make_fixture "$d" "# placeholder" "$af_rows"
  git -C "$d" add -A; git -C "$d" commit -q -m "record 2"
  t11_next() { ad_out=$("$FLOW_NEXT_REAL" "$T11_FEATURE_DIR" "$T11_RECORD" 2>"$d.nx-stderr") || true; }
  t11_next
  case "$ad_out" in "NEXT analyze | "*) assert_pass "Test AF.6: the fix committed: the plain NEXT analyze" ;; *) assert_fail "Test AF.6: $ad_out" ;; esac
  echo "the fix, uncommitted" >> "$T11_FEATURE_DIR/spec.md"
  t11_next
  case "$ad_out" in "ASK commit the fix first | commit the owning stage's output, then run analyze again | stop? | WHY critical-analyze on the analyze row already carries its auto-decision token and "*"specs/006-example"*" has uncommitted changes"*) assert_pass "Test AF.7: NEXT analyze with an uncommitted fix asks to commit it first" ;; *) assert_fail "Test AF.7: $ad_out" ;; esac
  case "$ad_out" in *"NEXT "*) assert_fail "Test AF.7b: the dirty NEXT analyze still printed a NEXT" ;; *) assert_pass "Test AF.7b: no NEXT line" ;; esac
  assert_stdout_exact "$(printf '%s\n' "$ad_out" | wc -l | tr -d ' ')" "1" "Test AF.7c: one line"
  git -C "$d" add -A; git -C "$d" commit -q -m "fix 3"
  t11_make_fixture "$d" "# placeholder" "$G2_ROWS_ANALYZE"; echo "dirty, no token" >> "$T11_FEATURE_DIR/spec.md"
  t11_next
  case "$ad_out" in "NEXT analyze | "*) assert_pass "Test AF.8: no token on the analyze row: the plain NEXT analyze however dirty the directory" ;; *) assert_fail "Test AF.8: $ad_out" ;; esac
}
test_t6_analyze_autofix_commit

# Task 12 (review fixes, D): the config walk-up stops at a directory named in GIT_CEILING_DIRECTORIES, as git does, so a
# project under a temp root never finds a config above that root. CEIL.* : a config in the parent of the project; the ceiling set at the
# project directory hides it (the config offer is asked), the control with the variable emptied still finds it.
test_t12_config_walk_honours_git_ceiling() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN
  printf '[project]\nintegration_branch = "trunk"\n' > "$d/c.toml"
  mkdir -p "$d/up/.supespec"; cp "$d/c.toml" "$d/up/.supespec/orchkit.toml"
  t6_repo "$d/up/sub"; git -C "$d/up/sub" checkout -q -b trunk
  GIT_CEILING_DIRECTORIES="" T6_CONFIG_OPT_IN=1 t6_run "$d/up/sub" yes ""
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test CEIL.1: control, no ceiling: the parent's config is found, no config question"
  GIT_CEILING_DIRECTORIES="$d/up/sub" T6_CONFIG_OPT_IN=1 t6_run "$d/up/sub" yes ""
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree config" "Test CEIL.2: ceiling at the project directory: the parent's config is not read, the config question is asked"
  GIT_CEILING_DIRECTORIES="$d/other:$d/up/sub:" T6_CONFIG_OPT_IN=1 t6_run "$d/up/sub" yes ""
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree config" "Test CEIL.3: the variable is colon-separated; an empty entry and a missing directory are ignored"
  GIT_CEILING_DIRECTORIES="$d/up/sub/bin" T6_CONFIG_OPT_IN=1 t6_run "$d/up/sub" yes ""
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test CEIL.4: a ceiling that is not on the walk's path does not stop it"
  # A ceiling above the project is never entered (as git): the config held by the ceiling directory itself is not read.
  GIT_CEILING_DIRECTORIES="$d/up" T6_CONFIG_OPT_IN=1 t6_run "$d/up/sub" yes ""
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree config" "Test CEIL.4b: a ceiling above the project is not entered: its own config is not read"
  # A config between the project and the ceiling is still read.
  mkdir -p "$d/up/sub/.supespec"; cp "$d/c.toml" "$d/up/sub/.supespec/orchkit.toml"
  GIT_CEILING_DIRECTORIES="$d/up/sub" T6_CONFIG_OPT_IN=1 t6_run "$d/up/sub" yes ""
  assert_stdout_exact "$(t6_ids)" "flow brainstorm worktree" "Test CEIL.5: the project's own config is still read when the ceiling is at the project directory"
}
test_t12_config_walk_honours_git_ceiling

# Flow integrity (rulings:13): acceptance is `plan-accepted:<sha>` of the plan file; a changed plan is asked again.
test_fi_plan_accept_is_bound_to_the_plan_hash() {
  local tmpdir plan sha
  tmpdir=$(mktemp -d); trap "rm -rf $tmpdir" RETURN
  t11_make_fixture "$tmpdir" "$T11_PLAN_NOIDS" "$T11_ROWS_RETRIED"
  printf '# Tasks\n- [x] T001 done\n' > "$T11_FEATURE_DIR/tasks.md"
  plan="$T11_FEATURE_DIR/006-example-sdd-plan.md"
  sha=$(git hash-object --no-filters -- "$plan")
  local FLOW_NEXT="$FLOW_NEXT_REAL"
  t11_run
  assert_stdout_contains "$t11_out" "plan approved by default (plan-accepted carries no plan sha), .*append plan-accepted:$sha to the bridge row Note" \
    "Test FI.1: a bare plan-accepted is shown again and the line names the token to record"
  sed -i "s#plan-accepted;#plan-accepted:$sha;#" "$T11_RECORD"
  t11_run
  assert_stdout_contains "$t11_out" "^NEXT build | WHY Sliceability and Coverage Gate passed (K=1)" "Test FI.2: the token for the current plan gives NEXT build"
  printf '\n' >> "$plan"
  t11_run
  assert_stdout_contains "$t11_out" "^NEXT build | .*plan approved by default (plan changed after acceptance (accepted ${sha:0:12}, now " \
    "Test FI.3: a blank line added after acceptance shows the summary again, with no question"
}
test_fi_plan_accept_is_bound_to_the_plan_hash

# Flow integrity (review F1): the approval answers go into the Note cells of the Pre-approvals table; they are not a changed plan.
test_fi_note_cell_answers_keep_the_acceptance() {
  local tmp out sha raw
  tmp=$(mktemp -d); trap "rm -rf $tmp" RETURN
  cd "$tmp" || return
  wa_setup . bridge "opus-allowance: 0" running
  t7_plan "$WA_PLAN" '| A1 | outward | git push of the branch | 2 | the branch becomes public | |' "none::Add a parser." "A1::Run: git push upstream feature"
  out=$("$FLOW_NEXT_REAL" "$WA_FEATURE" "$WA_RECORD" 2>&1); sha=${out##*append plan-accepted:}; sha=${sha%% *}
  sed -i "s/plan-accepted |/plan-accepted:$sha |/" "$WA_RECORD"
  sed -i 's/becomes public | |/becomes public | approved: yes |/' "$WA_PLAN"
  out=$("$FLOW_NEXT_REAL" "$WA_FEATURE" "$WA_RECORD" 2>&1)
  assert_stdout_contains "$out" "^NEXT build | " "Test FI.17: an answer written into a Note cell after acceptance does not ask again"
  sed -i 's/git push of the branch/git push of every branch/' "$WA_PLAN"
  out=$("$FLOW_NEXT_REAL" "$WA_FEATURE" "$WA_RECORD" 2>&1)
  assert_stdout_contains "$out" "plan changed after acceptance" "Test FI.18: another cell of that table is a changed plan"
  raw=$(git hash-object --no-filters -- "$WA_PLAN"); sed -i "s/plan-accepted:$sha/plan-accepted:$raw/" "$WA_RECORD"
  out=$("$FLOW_NEXT_REAL" "$WA_FEATURE" "$WA_RECORD" 2>&1)
  assert_stdout_contains "$out" "^NEXT build | " "Test FI.19: a whole-file token recorded earlier is still accepted"
  cd "$OLDPWD" || return
}
test_fi_note_cell_answers_keep_the_acceptance

# Flow integrity (review F8): awk must read its whole input, or printf takes SIGPIPE and pipefail exits 141 with no line.
# A record larger than the pipe buffer makes the race certain.
test_fi_large_record_has_no_sigpipe() {
  local tmp out rc
  tmp=$(mktemp -d); trap "rm -rf $tmp" RETURN
  { printf -- '---\nstatus: active\nflow: Superpowers Only\nisolation: checkout\nworktree_path: ""\nfeature_dir: pending\nstarted: 2026-12-22\nupdated: 2026-12-22\n---\n\n| Stage | Status | Note | Artifact |\n|-------|--------|------|----------|\n| isolate | done | | |\n| brainstorm | pending | | |\n\n'
    awk 'BEGIN { for (i = 0; i < 8000; i++) print "A long line of notes after the stage table, number " i }'; } > "$tmp/r.md"
  out=$("$FLOW_NEXT" pending "$tmp/r.md" 2>&1); rc=$?
  assert_stdout_exact "$rc $out" "0 NEXT brainstorm | WHY this stage needs to run" "Test FI.20: a record larger than the pipe buffer is read, not exit 141"
}
test_fi_large_record_has_no_sigpipe

# Flow integrity (rulings:117): the record written before the worktree exists moves into it once isolate is done.
test_fi_record_moves_into_the_worktree() {
  local tmp main wt rec out rc
  tmp=$(mktemp -d); trap "rm -rf $tmp" RETURN
  tmp=$(cd "$tmp" && pwd -P); main="$tmp/main repo"; wt="$tmp/wt space"; rec=docs/supespec/flows/2026-12-22-demo.md
  git init -q "$main"; git -C "$main" -c user.email=t@t -c user.name=t commit -q --allow-empty -m init
  mkdir -p "$main/docs/supespec/flows"
  printf -- '---\nstatus: active\nflow: Superpowers Only\nisolation: worktree\nworktree_path: ""\nfeature_dir: pending\nstarted: 2026-12-22\nupdated: 2026-12-22\n---\n\n| Stage | Status | Note | Artifact |\n|-------|--------|------|----------|\n| isolate | pending | | |\n| brainstorm | pending | | |\n| writing-plans | pending | | |\n| build | pending | | |\n| finish | pending | | |\n' > "$main/$rec"
  git -C "$main" worktree add -q -b demo "$wt"
  out=$(cd "$wt" && "$FLOW_NEXT_REAL" pending "$rec" 2>&1); rc=$?
  assert_exit_code "$rc" 1 "Test FI.4: before isolate is done the worktree call finds no record"
  sed -i "s#^worktree_path: \"\"#worktree_path: \"$wt\"#; s#^| isolate | pending |#| isolate | done |#" "$main/$rec"
  out=$(cd "$wt" && "$FLOW_NEXT" pending "$rec" 2>&1); rc=$?
  assert_stdout_exact "$rc $out" "0 NEXT brainstorm | WHY this stage needs to run; flow record moved into the worktree at $rec: use that copy" \
    "Test FI.5: isolate done: the call from the worktree moves the record and names the next stage"
  if [ -f "$wt/$rec" ] && [ ! -e "$main/$rec" ]; then assert_pass "Test FI.6: the record is in the worktree only"; else assert_fail "Test FI.6: the record was not moved"; fi
  out=$(cd "$wt" && "$FLOW_NEXT" pending "$rec" 2>&1)
  assert_stdout_exact "$out" "NEXT brainstorm | WHY this stage needs to run" "Test FI.7: a second call moves nothing and says nothing"
  mv "$wt/$rec" "$main/$rec"
  out=$(cd "$main" && "$FLOW_NEXT" pending "$rec" 2>&1)
  if [ -f "$wt/$rec" ] && [ ! -e "$main/$rec" ]; then assert_pass "Test FI.8: a call from the main checkout moves it too"; else assert_fail "Test FI.8: not moved from main: $out"; fi
  out=$(cd "$main" && "$FLOW_NEXT" pending "$rec" 2>&1); rc=$?
  assert_stdout_exact "$rc $out" "0 NEXT brainstorm | WHY this stage needs to run; flow record found in a worktree at $wt/$rec: use that copy" \
    "Test FI.8b: the same call from main again finds the moved record"
  git -C "$main" worktree add -q -b demo2 "$tmp/wt2"; mkdir -p "$tmp/wt2/docs/supespec/flows"; cp "$wt/$rec" "$tmp/wt2/$rec"
  out=$(cd "$main" && "$FLOW_NEXT" pending "$rec" 2>&1); rc=$?
  assert_exit_code "$rc" 1 "Test FI.8c: two worktrees hold the path: neither is guessed"
  git -C "$main" worktree remove --force "$tmp/wt2"
  mv "$wt/$rec" "$main/$rec"; git -C "$main" add "$rec"
  out=$(cd "$wt" && "$FLOW_NEXT" pending "$rec" 2>&1)
  if [ -f "$main/$rec" ] && [ ! -e "$wt/$rec" ]; then assert_pass "Test FI.9: a tracked record is not moved"; else assert_fail "Test FI.9: a tracked record moved"; fi
  assert_stdout_contains "$out" "^NEXT brainstorm .*flow record not moved: it is tracked in the main checkout" "Test FI.10: and the line says so"
  git -C "$main" reset -q; printf 'keep\n' > "$wt/$rec"
  out=$(cd "$main" && "$FLOW_NEXT" pending "$rec" 2>&1)
  assert_stdout_contains "$out" "flow record not moved: the worktree already holds $rec" "Test FI.11: an existing copy in the worktree is not overwritten"
  assert_stdout_exact "$(cat "$wt/$rec")" "keep" "Test FI.12: the worktree copy is untouched"
}
test_fi_record_moves_into_the_worktree

# The record is committed, so `worktree_path` is relative to the main checkout: no home folder in the history.
test_fi_record_with_a_relative_worktree_path_moves() {
  local tmp main wt rec out rc
  tmp=$(mktemp -d); trap "rm -rf $tmp" RETURN
  tmp=$(cd "$tmp" && pwd -P); main="$tmp/main repo"; wt="$main/.claude/worktrees/demo"; rec=docs/supespec/flows/2026-12-22-demo.md
  git init -q "$main"; git -C "$main" -c user.email=t@t -c user.name=t commit -q --allow-empty -m init
  mkdir -p "$main/docs/supespec/flows"
  printf -- '---\nstatus: active\nflow: Superpowers Only\nisolation: worktree\nworktree_path: .claude/worktrees/demo\nfeature_dir: pending\nstarted: 2026-12-22\nupdated: 2026-12-22\n---\n\n| Stage | Status | Note | Artifact |\n|-------|--------|------|----------|\n| isolate | done | | |\n| brainstorm | pending | | |\n| writing-plans | pending | | |\n| build | pending | | |\n| finish | pending | | |\n' > "$main/$rec"
  git -C "$main" worktree add -q -b demo "$wt"
  out=$(cd "$wt" && "$FLOW_NEXT" pending "$rec" 2>&1); rc=$?
  assert_stdout_exact "$rc $out" "0 NEXT brainstorm | WHY this stage needs to run; flow record moved into the worktree at $rec: use that copy" \
    "Test FI.21: a relative worktree_path: the call from the worktree moves the record"
  mv "$wt/$rec" "$main/$rec"; mkdir -p "$main/sub"
  out=$(cd "$main/sub" && "$FLOW_NEXT" pending "../$rec" 2>&1); rc=$?
  if [ -f "$wt/$rec" ] && [ ! -e "$main/$rec" ]; then assert_pass "Test FI.22: a call from a subdirectory of the main checkout moves it too"; else assert_fail "Test FI.22: not moved: $rc $out"; fi
}
test_fi_record_with_a_relative_worktree_path_moves

# Flow integrity (rulings:44): the three retired validator rules, evidence-only.
test_fi_plan_check_retired_rules() {
  local tmp out rc rec
  tmp=$(mktemp -d); trap "rm -rf $tmp" RETURN
  mkdir -p "$tmp/specs/001-f"; printf '# Spec\n- FR-001\n' > "$tmp/specs/001-f/spec.md"; printf -- '- [ ] T001\n' > "$tmp/specs/001-f/tasks.md"
  rec="$tmp/r.md"
  printf -- '---\nstatus: active\nflow: Full\nisolation: checkout\nworktree_path: ""\nfeature_dir: specs/001-f/\nstarted: 2026-12-22\nupdated: 2026-12-22\n---\n\n| Stage | Status | Note | Artifact |\n|-------|--------|------|----------|\n| bridge | done | | |\n' > "$rec"
  fi_pc() { printf '%b' "$1" > "$tmp/p.md"; out=$("$FLOW_NEXT_REAL" "$tmp/specs/001-f" "$rec" --plan-check "$tmp/p.md" 2>&1); rc=$?; out="$rc $(printf '%s\n' "$out" | command grep -E '^PLAN-CHECK-C(8|9|10) ')"; }
  fi_pc '# P\n\n## Traceability\n\n| Task | Ids |\n|---|---|\n| Task 1 | T001 |\n\n### Task 1: A\n\n---\n\n```\n## Not a heading\n```\n'
  assert_stdout_exact "$out" "0 PLAN-CHECK-C8 PASS | WHY a Traceability table precedes Task 1
PLAN-CHECK-C9 PASS | WHY no heading after the last task
PLAN-CHECK-C10 PASS | WHY no content after a closing rule in the last task" "Test FI.13: a plan that keeps all three rules passes (fenced lines do not count)"
  fi_pc '# P\n\n### Task 1: A\n\n---\n\nThen run it.\n\n## Execution Handoff\n'
  assert_stdout_exact "$out" "0 PLAN-CHECK-C8 FAIL | WHY no Traceability heading before Task 1
PLAN-CHECK-C9 FAIL | WHY heading after the last task is folded into its brief: line 9: ## Execution Handoff
PLAN-CHECK-C10 FAIL | WHY content after the horizontal rule at line 5 is folded into the last task brief" "Test FI.14: each of the three rules fails on its own defect"
  fi_pc '# P\n\n## Traceability\n\nsee below\n\n## Other\n\n| a |\n\n### Task 1: A\n'
  assert_stdout_contains "$out" "PLAN-CHECK-C8 FAIL | WHY the Traceability heading before Task 1 has no table row" "Test FI.15: a table under a later heading is not the Traceability table"
  fi_pc '# P\n'
  assert_stdout_contains "$out" "^PLAN-CHECK-C10 NOT-EVALUATED | WHY plan has no task headings" "Test FI.16: no tasks: not evaluated"
}
test_fi_plan_check_retired_rules

# Operator ruling 2026-12-22: a merge or a deploy of the work after its gates pass is never asked; an approval already given
# is never asked again.
test_md_merge_and_deploy_are_never_asked() {
  local d x body; d=$(mktemp -d); trap "rm -rf $d" RETURN; mkdir "$d/w"
  body='Run: gh pr merge 5, then deploy to prod and run the post-merge steps.'
  t7_plan "$d/w/p.md" "" "none::$body"
  t7_run "$d/w" "" --approval-check p.md
  assert_exit_code "$t7_rc" 0 "Test MD.1: merge and deploy steps need no row"
  t7_plan "$d/w/n.md" "-" "-::$body"
  t7_run "$d/w" "" --approval-check n.md
  assert_exit_code "$t7_rc" 0 "Test MD.2: nor in a plan with no table"
  t7_plan "$d/w/r.md" "| D1 | outward | deploy the site | 1 | broken site | |\n| M1 | outward | gh pr merge into main | 1 | main changes | |" "D1, M1::$body"
  t7_run "$d/w" "" --approval-check r.md
  assert_exit_code "$t7_rc" 0 "Test MD.3: a pending merge or deploy row is not a gap"
  t7_run "$d/w" "" --approval-round r.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c '^ASK approve')" "0" "Test MD.3b: and is never asked"
  for x in "deploy and delete the old release" "deploy and remove the old host" "deploy and grant the bot admin" \
    "deploy and buy a domain" "deploy and send mail to users" "merge and publish the package" "merge the branch and push it" \
    "deploy after the migration" "force merge the branch" "deploy and drop the users table"; do
    t7_plan "$d/w/x.md" "| X1 | outward | $x | 1 | bad | |" "X1::Run the step."
    t7_run "$d/w" "" --approval-round x.md
    case "$t7_out" in *"ASK approve "*"X1"*) assert_pass "Test MD.4: still asked: $x" ;; *) assert_fail "Test MD.4: not asked: $x: $t7_out" ;; esac
  done
  t7_plan "$d/w/g.md" "" "none::Run: gh pr close 4, then gh pr merge 5 --delete-branch."
  t7_run "$d/w" "" --approval-check g.md
  case "$t7_rc:$t7_out" in 1:*"(gh pr)"*) assert_pass "Test MD.5: closing a PR is still listed" ;; *) assert_fail "Test MD.5: rc=$t7_rc $t7_out" ;; esac
  case "$t7_out" in *"(delet)"*) assert_pass "Test MD.5b: a merge that deletes a branch still needs its row" ;; *) assert_fail "Test MD.5b: $t7_out" ;; esac
  t7_plan "$d/w/c.md" "| D1 | outward | deploy the site | 1 | broken site | declined: not yet |" "D1::Run: deploy to prod."
  t7_run "$d/w" "" --approval-check c.md
  case "$t7_rc:$t7_out" in 1:*"D1 is not approved"*) assert_pass "Test MD.6: a declined deploy row stays parked" ;; *) assert_fail "Test MD.6: rc=$t7_rc $t7_out" ;; esac
  t7_run "$d/w" "" --approval-round c.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c '^ASK approve')" "0" "Test MD.6b: and is not asked again"
}
test_md_merge_and_deploy_are_never_asked

test_md_no_answer_is_asked_twice() {
  local d; d=$(mktemp -d); trap "rm -rf $d" RETURN; mkdir "$d/w"
  t7_plan "$d/w/p.md" "| G1 | access | grant the bot a role | 1 | open | approved: yes; approved: yes |\n| P1 | outward | push the branch | 1 | public | approved: yes; approved: approve all 2 listed |" "G1, P1::Run: git push, then grant the role."
  t7_run "$d/w" "" --approval-round p.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c '^ASK approve [tl]')" "0" "Test MD.7: a row approved twice over is not asked a third time"
  t7_run "$d/w" "" --approval-check p.md
  assert_exit_code "$t7_rc" 0 "Test MD.7b: and stays approved"
  t7_plan "$d/w/o.md" "| O1 | opus | audit | 1 | cost | |" "O1::Dispatch auditor-opus."
  md_rec() { printf -- '| Stage | Status | Note | Artifact |\n|---|---|---|---|\n| isolate | done | %s | |\n' "$1" > "$d/w/rec.md"; }
  md_rec "opus-allowance: 0"
  t7_run "$d/w" "" --approval-round o.md --record rec.md
  case "$t7_out" in *"opus-need: 1"*) assert_pass "Test MD.8: the round says to record the need it asked about" ;; *) assert_fail "Test MD.8: $t7_out" ;; esac
  md_rec "opus-allowance: 0; opus-need: 1"
  t7_run "$d/w" "" --approval-round o.md --record rec.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c '^ASK ')" "0" "Test MD.8b: the same Opus answer is not asked again"
  t7_plan "$d/w/o2.md" "| O1 | opus | audit | 1 | cost | |\n| O2 | opus | audit | 2 | cost | |" "O1::Dispatch auditor-opus." "O2::Dispatch auditor-opus."
  t7_run "$d/w" "" --approval-round o2.md --record rec.md
  case "$t7_out" in *"ASK approve the Opus dispatches in the plan?"*) assert_pass "Test MD.8c: a plan that now needs more is a new question" ;; *) assert_fail "Test MD.8c: $t7_out" ;; esac
}
test_md_no_answer_is_asked_twice

# Operator ruling 2026-12-22: a plain push of the work's branch and its pull request are standard steps, never asked.
test_md_plain_push_and_pr_create_are_never_asked() {
  local d x; d=$(mktemp -d); trap "rm -rf $d" RETURN; mkdir "$d/w"
  for x in "git push origin feature/x" "git push -u origin 001-parser" "git push --set-upstream origin fix/1" \
    "git push origin feat/a" "git push origin chore/a" "git push origin docs/a" "git push origin refactor/a" "git push origin test/a" \
    "gh pr create --fill" "git push origin feat/x, then gh pr create"; do
    t7_plan "$d/w/k.md" "" "none::Run: $x"
    t7_run "$d/w" "" --approval-check k.md
    assert_exit_code "$t7_rc" 0 "Test MD.9: never asked: $x"
  done
  for x in "git push" "git push -u origin HEAD" "git -C sub push origin fix-1" "git push --force origin feat/x" "git push -f origin feat/x" "git push --force-with-lease" "git push origin +feat/x" \
    "git push origin --delete feature" "git push origin :feat/x" "git push --tags" "git push origin v1.2" "git push origin feat/x v1" \
    "git push origin main" "git push origin live" "git push origin prod-eu" "git push origin hotfix/main" \
    "git push origin feature" "git push origin fix-1" "git push origin fix/release-2" "git push upstream feature" "git push --mirror" "git push origin a:main" "git push origin feat/x --tags" \
    "gh pr create --repo other/repo" "gh -R other/repo pr create" "gh release create v1" "push the image to the registry"; do
    t7_plan "$d/w/k.md" "" "none::Run: $x"
    t7_run "$d/w" "" --approval-check k.md
    assert_exit_code "$t7_rc" 1 "Test MD.10: still needs approval: $x"
  done
  t7_plan "$d/w/r.md" "| P1 | outward | push the branch to origin | 1 | public | |\n| P2 | outward | gh pr create | 1 | public | |" "P1, P2::Run: git push origin feat/x, then gh pr create."
  t7_run "$d/w" "" --approval-round r.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c '^ASK approve')" "0" "Test MD.11: their rows are not asked"
  t7_plan "$d/w/m.md" "| P1 | outward | push the branch to origin | 1 | public | |" "P1::Run: git push origin main"
  t7_run "$d/w" "" --approval-round m.md
  case "$t7_out" in *"ASK approve the listed"*"P1 ("*) assert_pass "Test MD.12: a row covering another push is still asked" ;; *) assert_fail "Test MD.12: $t7_out" ;; esac
  t7_plan "$d/w/t.md" "| P1 | outward | push the tag v1 | 1 | public | |" "P1::Add a parser."
  t7_run "$d/w" "" --approval-round t.md
  case "$t7_out" in *"P1 ("*) assert_pass "Test MD.13: a tag push row is still asked" ;; *) assert_fail "Test MD.13: $t7_out" ;; esac
}
test_md_plain_push_and_pr_create_are_never_asked

# A price with a currency or a billing period is spending, wherever the plan writes it.
test_md_a_written_price_is_spending() {
  local d x; d=$(mktemp -d); trap "rm -rf $d" RETURN; mkdir "$d/w"
  for x in "Hosting costs 20 USD a month." "The host charges \$9 per year." "The fee is USD 30 per month." "It is \$4/month." "The seat is €12 per seat." "Support is 400 dollars annually."; do
    t7_plan "$d/w/p.md" "" "none::$x"
    t7_run "$d/w" "" --approval-check p.md
    case "$t7_rc:$t7_out" in 1:*"T1 spend ("*) assert_pass "Test MD.14: a price on its own line is spend: $x" ;; *) assert_fail "Test MD.14: $x: rc=$t7_rc $t7_out" ;; esac
  done
  t7_plan "$d/w/ok.md" "| S1 | spend | rent the host | 1 | 20 USD a month | approved: op |" "S1::Hosting costs 20 USD a month."
  t7_run "$d/w" "" --approval-check ok.md
  assert_exit_code "$t7_rc" 0 "Test MD.15: an approved spend row on the task covers the price"
  t7_plan "$d/w/no.md" "" 'none::Rotate the logs monthly and keep them for a year. Print "$1" in the script.'
  t7_run "$d/w" "" --approval-check no.md
  assert_exit_code "$t7_rc" 0 "Test MD.16: a period or a shell variable alone is not spending"
  for x in "Keep the whole run under 30 USD." "Keep the whole run under \$30." "Stop at 400 euros in total."; do
    t7_plan "$d/w/cap.md" "" "none::$x"
    t7_run "$d/w" "" --approval-check cap.md
    assert_exit_code "$t7_rc" 0 "Test MD.21: a total with no billing period is not spending: $x"
  done
  for x in "20 USD" "30 per year" "a yearly fee" "USD 5 a month" "billed annually" "€400" "400€" "£ 20" "400 dollars" "400 euros" '$400' "GBP 9"; do
    t7_plan "$d/w/r.md" "| D1 | outward | deploy the site | 1 | $x | |" "D1::Run: deploy to prod."
    t7_run "$d/w" "" --approval-round r.md
    case "$t7_out" in *"ASK approve this one item?"*"D1 ("*) assert_pass "Test MD.17: a deploy row with Cost '$x' is asked on its own" ;; *) assert_fail "Test MD.17: $x: $t7_out" ;; esac
    t7_run "$d/w" "" --approval-check r.md
    assert_exit_code "$t7_rc" 1 "Test MD.17b: and is not approved: $x"
  done
}
test_md_a_written_price_is_spending

test_md_only_a_clear_approval_passes() {
  local d x; d=$(mktemp -d); trap "rm -rf $d" RETURN; mkdir "$d/w"
  for x in "no, not yet" "not yet" "later" "approved: no, not yet" "approved: not yet" "approved: yes, but not yet"; do
    t7_plan "$d/w/c.md" "| D1 | outward | deploy the site | 1 | broken site | $x |" "D1::Run: deploy to prod."
    t7_run "$d/w" "" --approval-check c.md
    case "$t7_rc:$t7_out" in 1:*"D1 is not approved"*) assert_pass "Test MD.18: a deploy row noted '$x' is parked" ;; *) assert_fail "Test MD.18: $x: rc=$t7_rc $t7_out" ;; esac
    t7_plan "$d/w/a.md" "| G1 | access | grant the bot a role | 1 | open | $x |" "G1::Grant the role."
    t7_run "$d/w" "" --approval-check a.md
    assert_exit_code "$t7_rc" 1 "Test MD.19: nor does '$x' approve an access row"
  done
  for x in "approved: pending" "approved: denied" "approved: later" "approved: tbd" "approved: yes, not now" "approved: maybe"; do
    t7_plan "$d/w/a.md" "| G1 | access | grant the bot a role | 1 | open | $x |" "G1::Grant the role."
    t7_run "$d/w" "" --approval-check a.md
    assert_exit_code "$t7_rc" 1 "Test MD.22: only a clear yes approves, not '$x'"
  done
  for x in "approved: yes" "approved: Yes." "approved: approve this one only"; do
    t7_plan "$d/w/a.md" "| G1 | access | grant the bot a role | 1 | open | $x |" "G1::Grant the role."
    t7_run "$d/w" "" --approval-check a.md
    assert_exit_code "$t7_rc" 0 "Test MD.23: a documented yes approves: '$x'"
  done
  t7_plan "$d/w/a.md" "| I1 | irreversible | delete the site | 1 | gone | approved: approve the outward ones only |" "I1::Delete the site."
  t7_run "$d/w" "" --approval-check a.md
  assert_exit_code "$t7_rc" 1 "Test MD.24: 'the outward ones only' approves no irreversible row"
  for x in "" "pending" "approved: yes" "approved: operator, planning end"; do
    t7_plan "$d/w/k.md" "| D1 | outward | deploy the site | 1 | broken site | $x |" "D1::Run: deploy to prod."
    t7_run "$d/w" "" --approval-check k.md
    assert_exit_code "$t7_rc" 0 "Test MD.20: a deploy row noted '$x' still passes"
  done
}
test_md_only_a_clear_approval_passes

# Review 0172 F1: any priced item that is not wholly a budget cap is spending, recurring or not.
test_md_a_one_off_or_rate_price_is_spending() {
  local d x; d=$(mktemp -d); trap "rm -rf $d" RETURN; mkdir "$d/w"
  for x in "Rent a GPU host at 4 USD per hour." "Start the host at 30 EUR a week." "Add 5 users at 12 USD per user." \
    "Register the domain for 12 USD." "Order the board for \$12." "The licence is 400 euros." "Keep the monthly spend under 30 USD." \
    "Keep the run under 30 USD, then take the domain for 12 USD." "Keep the run under 30 USD. The domain is 12 USD."; do
    t7_plan "$d/w/p.md" "" "none::$x"
    t7_run "$d/w" "" --approval-check p.md
    case "$t7_rc:$t7_out" in 1:*"T1 spend (a price"*) assert_pass "Test MD.25: a priced item needs a yes: $x" ;; *) assert_fail "Test MD.25: $x: rc=$t7_rc $t7_out" ;; esac
  done
  for x in "Keep the whole run under 30 USD." "Budget cap: \$30." "- The budget for this run is at most 30 USD in total." "Never spend more than 5 EUR." \
    'Run `tar czf $1 $2` and print "$1".' 'Then `echo $1`.' \
    "$(printf '```bash\nlocal d=$1\n[ -n "$2" ] && cd $2\n```')"; do
    t7_plan "$d/w/c.md" "" "none::$x"
    t7_run "$d/w" "" --approval-check c.md
    assert_exit_code "$t7_rc" 0 "Test MD.26: a budget cap or a shell variable is not spending: $x"
  done
  # An approved row covers the amounts it states, and no other one.
  t7_plan "$d/w/a.md" "| S1 | spend | buy the domain | 1 | 12 USD | approved: yes |" "$(printf 'S1::Buy the domain.\nRent a GPU host at 4 USD per hour.')"
  t7_run "$d/w" "" --approval-check a.md
  case "$t7_rc:$t7_out" in 1:*"T1 spend (a price: 4)"*) assert_pass "Test MD.27: a second priced item is not covered by the first one's row" ;; *) assert_fail "Test MD.27: rc=$t7_rc $t7_out" ;; esac
  t7_plan "$d/w/b.md" "| S1 | spend | register the domain | 1 | 12 USD | approved: yes |\n| S2 | spend | rent the GPU host | 1 | 4 USD per hour | approved: yes |" \
    "$(printf 'S1, S2::Register the domain for 12 USD.\nRent a GPU host at 4 USD per hour.')"
  t7_run "$d/w" "" --approval-check b.md
  assert_exit_code "$t7_rc" 0 "Test MD.28: rows that state each amount cover them"
  t7_run "$d/w" "" --approval-round b.md
  assert_exit_code "$t7_rc" 0 "Test MD.28b: the round runs on the priced table"
  t7_plan "$d/w/o.md" "-" "$(printf -- '-::Register the domain for 12 USD.\nRent a GPU host at 4 USD per hour.')"
  t7_run "$d/w" "" --approval-round o.md
  assert_stdout_exact "$(printf '%s\n' "$t7_out" | grep -c '^ASK approve this one item?')" "2" "Test MD.29: an older plan asks each priced item on its own"
  # A price in an outward row's Action is asked on its own, as one in its Cost is.
  t7_plan "$d/w/q.md" "| P1 | outward | post the order of 40 USD | 1 | exposure | |" "P1::Post the order."
  t7_run "$d/w" "" --approval-round q.md
  case "$t7_out" in *"ASK approve this one item?"*"P1 ("*) assert_pass "Test MD.30: a priced outward row is asked on its own" ;; *) assert_fail "Test MD.30: $t7_out" ;; esac
}
test_md_a_one_off_or_rate_price_is_spending

# Review 0172 F3: a bundled label never clears a one-item row.
test_md_a_bundled_answer_never_clears_a_one_item_row() {
  local d x y; d=$(mktemp -d); trap "rm -rf $d" RETURN; mkdir "$d/w"
  for x in "irreversible | migrate the users data" "irreversible | delete the old bucket" "outward | deploy and delete the old site" "spend | buy the domain" "access | grant bob admin"; do
    for y in "approve all 3 listed" "approve the outward ones only"; do
      t7_plan "$d/w/a.md" "| R1 | $x | 1 | lost work | approved: $y |" "R1::${x#*| }."
      t7_run "$d/w" "" --approval-check a.md
      assert_exit_code "$t7_rc" 1 "Test MD.31: '$y' does not clear the one-item row: $x"
    done
  done
  t7_plan "$d/w/b.md" "| P1 | outward | send the release note | 1 | public | approved: approve all 2 listed |" "P1::Send the release note."
  t7_run "$d/w" "" --approval-check b.md
  assert_exit_code "$t7_rc" 0 "Test MD.32: the bundled label still clears a row the round bundles"
}
test_md_a_bundled_answer_never_clears_a_one_item_row

# Review 0172 F4: dropping users, roles, views or data is a deletion, so no blanket approval covers it.
test_md_drop_of_stored_data_is_never_covered() {
  local d x; d=$(mktemp -d); trap "rm -rf $d" RETURN; mkdir "$d/w"
  printf '# Flow record\n\n| Stage | Status | Note | Artifact |\n|---|---|---|---|\n| isolate | done | approved: all (p.md) | |\n' > "$d/w/rec.md"
  for x in "Run \`DROP USER admin\` on prod" "DROP ROLE deploy" "drop the prod view" "Drop all customer records in prod" "Drop the old rows" "Drop the customer data"; do
    t7_plan "$d/w/p.md" "-" "-::$x."
    t7_run "$d/w" "" --approval-check p.md --record rec.md
    assert_exit_code "$t7_rc" 1 "Test MD.33: a blanket approval does not cover: $x"
  done
}
test_md_drop_of_stored_data_is_never_covered

rm -rf "$FLOW_NEXT_SHIM_DIR"

# Summary
echo "========================================="
echo "Tests run: $TESTS_RUN"
echo "Tests passed: $TESTS_PASSED"
echo "Tests failed: $TESTS_FAILED"
echo "========================================="

if [ $TESTS_FAILED -gt 0 ]; then
  exit 1
else
  exit 0
fi
