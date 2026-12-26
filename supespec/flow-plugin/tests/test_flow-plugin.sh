#!/usr/bin/env bash
set -euo pipefail

# Resolve paths from script location
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../../" && pwd)"

# Track test results
FAILED=0

# Helper to run a named check
check() {
    local name="$1"
    local cmd="$2"

    # pipefail is lifted for the eval only: `producer | grep -q needle` exits grep early, the
    # producer can die of SIGPIPE (141) and pipefail would turn a correct PASS into FAIL
    # (CI run 39709889495). The last command of each pipeline still decides the verdict.
    if ( set +o pipefail; eval "$cmd" ) >/dev/null 2>&1; then
        echo "PASS: $name"
    else
        echo "FAIL: $name"
        FAILED=1
    fi
}

# TEST: record.md exists and contains sdd_plan_path field
check "record.md contains sdd_plan_path" \
    "grep -q -- 'sdd_plan_path' '$REPO_ROOT/plugins/supespec/skills/flow/record.md'"

# TEST: all Stage names in record.md examples are from the Stage Catalogue (design §4)
# Catalogue (18 entries, design §4): isolate, brainstorm, constitution, specify, clarify, plan, checklist, tasks, analyze, bridge, build, reconcile, converge, finish, writing-plans, implement, executing-plans, taskstoissues
check "Stage names from catalogue only" \
    "CATALOGUE=\$'isolate\nbrainstorm\nconstitution\nspecify\nclarify\nplan\nchecklist\ntasks\nanalyze\nbridge\nbuild\nreconcile\nconverge\nfinish\nwriting-plans\nimplement\nexecuting-plans\ntaskstoissues'; awk -F'|' '/^\|/ && NF >= 4 && \$2 !~ /^-+\$/ { stage=\$2; gsub(/^[ \t]+|[ \t]+\$/, \"\", stage); if (stage != \"Stage\" && stage != \"\") print stage }' '$REPO_ROOT/plugins/supespec/skills/flow/record.md' | sort -u | while read stage; do echo \"\$CATALOGUE\" | grep -qxF \"\$stage\" || exit 1; done"

# TEST: coupling-ledger.md exists and contains task-brief file-path entry
check "coupling-ledger.md contains task-brief file-path" \
    "grep -q -- 'subagent-driven-development/scripts/task-brief' '$REPO_ROOT/docs/supespec/coupling-ledger.md'"

# Extract one section's body: from a heading matching $1 (regex) up to (but excluding)
# the next heading of the same or higher level, or EOF. Shared by the 7 completeness
# checks below so each check verifies content INSIDE its own section, not merely that
# the heading exists (round-3 regression: heading-only anchors PASS even when the
# quoted contract/quote block under the heading is deleted -- task-14-rereview-r3.md
# Deletion Probe Matrix, all 7 checks).
section_body() {
    local heading_regex="$1"
    local file="$2"
    awk -v pat="$heading_regex" '
        $0 ~ pat && !found {
            found = 1
            match($0, /^#+/)
            level = RLENGTH
            print
            next
        }
        found {
            if ($0 ~ /^#+[ \t]/) {
                match($0, /^#+/)
                cur = RLENGTH
                if (cur <= level) { exit }
            }
            print
        }
    ' "$file"
}

# TEST: coupling-ledger.md contains all 7 required prose-contract/API-surface categories
# (design §9, brief Step 2). Each check bounds the grep to that category's own section
# body (section_body) and requires a distinctive string from the specific contract/quote
# inside it, not just the heading -- so deleting the guarded content (heading kept), or
# moving the string into another section (e.g. Verification Summary), fails the check.
check "ledger has brainstorming terminal-state rule" \
    "section_body '^### brainstorming' '$REPO_ROOT/docs/supespec/coupling-ledger.md' | grep -q -- 'invoke superpowers:writing-plans and no other skill'"
check "ledger has writing-plans plan review" \
    "section_body '^### writing-plans' '$REPO_ROOT/docs/supespec/coupling-ledger.md' | grep -q -- 'mandatory plan review by the operator is required'"
check "ledger has SDD final review" \
    "section_body '^### subagent-driven-development' '$REPO_ROOT/docs/supespec/coupling-ledger.md' | grep -q -- 'dispatch ONE fix subagent with the complete findings list, not one fixer per finding.'"
check "ledger has using-superpowers precedence" \
    "section_body '^### using-superpowers' '$REPO_ROOT/docs/supespec/coupling-ledger.md' | grep -q -- 'take precedence over skills'"
check "ledger has Spec Kit handoff graph" \
    "section_body '^## Spec Kit Stage Order and Handoff Graph' '$REPO_ROOT/docs/supespec/coupling-ledger.md' | grep -q -- 'plan\` offers \`tasks\` and \`checklist\`'"
check "ledger has speckit-converge append-only contract" \
    "B=\$(section_body '^### speckit-converge' '$REPO_ROOT/docs/supespec/coupling-ledger.md'); grep -q -- 'APPEND-ONLY, NEVER REWRITE' <<< \"\$B\" && grep -q -- 'rewrite, renumber, reorder, or delete any existing task' <<< \"\$B\""
check "ledger has Claude Code API surfaces" \
    "section_body '^## Claude Code API Surfaces' '$REPO_ROOT/docs/supespec/coupling-ledger.md' | grep -q -- 'constrained to 4 questions'"

# TEST: plugin.json manifest exists and has correct name (Task 15)
check "plugin.json name field" \
    "python3 -c \"import json; d=json.load(open('$REPO_ROOT/plugins/supespec/.claude-plugin/plugin.json')); assert d['name']=='supespec', f'Expected name supespec, got {d.get(\\\"name\\\")}'\" 2>/dev/null"

# TEST: plugin.json does NOT have skills key (Task 15, controller ruling)
check "plugin.json has no skills key" \
    "python3 -c \"import json; d=json.load(open('$REPO_ROOT/plugins/supespec/.claude-plugin/plugin.json')); assert 'skills' not in d, 'skills key should not be present'\" 2>/dev/null"

# TEST: README.md contains install command in Install section (Task 18)
check "README.md contains install command" \
    "section_body '^## Install' '$REPO_ROOT/plugins/supespec/README.md' | grep -q -- 'claude plugin install supespec'"

# TEST: README.md contains uninstall command in Uninstall section (Task 18)
check "README.md contains uninstall command" \
    "section_body '^## Uninstall' '$REPO_ROOT/plugins/supespec/README.md' | grep -q -- 'claude plugin uninstall supespec'"

# TEST: SKILL.md Spec Kit Init Offer (FR-003) section offers the specify init command
# (Task 16, T025). Bounded to the FR-003 section body via section_body, not a file-wide
# grep, so the check fails if the command is absent from that section specifically, not
# merely absent from the file.
# Task 61 (I1): the offered command is the non-interactive, merge-into-existing-directory form. The Vendor-Aware
# Preflight (FR-001) guarantees a git repo with a commit, so the directory is never empty, and the Bash tool has no
# TTY: `specify init . --integration claude` is then refused ("Re-run with --force to merge into it").
check "SKILL.md Spec Kit Init Offer has specify init command" \
    "section_body '^## Spec Kit Init Offer' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -F -q -- 'specify init --here --force --integration claude'"
check "SKILL.md Spec Kit Init Offer no longer offers the bare 'specify init .' form" \
    "! section_body '^## Spec Kit Init Offer' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -F -q -- 'specify init . --integration claude'"
check "SKILL.md Spec Kit Init Offer tells the operator the command merges into the existing directory" \
    "section_body '^## Spec Kit Init Offer' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr '\\n' ' ' | grep -F -q -- 'merges into the existing directory'"

# TEST: SKILL.md Honest Vendor Report (FR-002) section shows both vendor install commands
# verbatim (Task 16 review round 1), so the neither-vendor-present stop path names real
# commands instead of leaving the operator/agent to invent them. Bounded to the FR-002
# section body, not a file-wide grep.
check "SKILL.md Honest Vendor Report has both install commands" \
    "B=\$(section_body '^## Honest Vendor Report' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md'); grep -q -- 'claude plugin install superpowers@claude-plugins-official' <<< \"\$B\" && grep -q -- 'uv tool install specify-cli --from git+https://github.com/github/spec-kit.git@v1.0.6' <<< \"\$B\""

# TEST: bridge.md exists and contains all four Bridge Seam headings (Task 17)
# Each seam must be present: S3a, S3b, S3c, S3d
check "bridge.md contains Bridge Seam (S3a) heading" \
    "grep -F -q -- '## Bridge Seam (S3a)' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md'"
check "bridge.md contains Bridge Seam (S3b) heading" \
    "grep -F -q -- '## Bridge Seam (S3b)' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md'"
check "bridge.md contains Bridge Seam (S3c) heading" \
    "grep -F -q -- '## Bridge Seam (S3c)' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md'"
check "bridge.md contains Bridge Seam (S3d) heading" \
    "grep -F -q -- '## Bridge Seam (S3d)' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md'"

# TEST: exactly 4 Bridge Seam headings in bridge.md (Task 17)
check "bridge.md has exactly 4 Bridge Seam headings" \
    "test \$(grep -c '^## Bridge Seam' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md') -eq 4"

# TEST: SKILL.md Error Handling section (Task 20, T092) -- four cross-flow FR subsections
# (FR-041, FR-042, FR-043, FR-020), each checked within its own ### heading window via
# section_body, not a file-wide grep, so a check fails only if ITS subsection's own
# distinctive content is missing, not merely because the heading exists.
check "SKILL.md Preflight item 1: Git Repo Requirement (FR-041) content (the Error Handling stub is deleted)" \
    "section_body '^## Vendor-Aware Preflight' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr '\\n' ' ' | tr -s ' ' | grep -F -q -- 'a git repository with at least one commit (FR-041). If not: stop, say so, and offer \`git init\` plus an initial commit — run only on explicit operator agreement'"
check "seams.md Error Handling: Missing Vendor Skill at Stage (FR-042) content" \
    "section_body '^### Missing Vendor Skill at Stage' '$REPO_ROOT/plugins/supespec/skills/flow/seams.md' | grep -q -- 'never substitute another skill or proceed automatically'"
check "seams.md Error Handling: SDD Stop Condition (FR-043) content" \
    "section_body '^### SDD Stop Condition' '$REPO_ROOT/plugins/supespec/skills/flow/seams.md' | grep -q -- 'Wait for the operator to decide whether to resume SDD or abandon the build stage.'"
check "seams.md Error Handling: Operator Stop (FR-020) content" \
    "section_body '^### Operator Stop' '$REPO_ROOT/plugins/supespec/skills/flow/seams.md' | grep -q -- 'unless the operator explicitly requests \`abandoned\`'"

# TEST: SKILL.md Full Flow Definition (FR-009) stage order (Task 23, T029). Bounded to
# the FR-009 section body via section_body, not a file-wide grep, so the check fails if
# the verbatim stage-order string is absent from that section specifically.
check "SKILL.md Full Flow Definition (FR-009) stage order" \
    "section_body '^## Full Flow Definition' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -q -- 'isolate → brainstorm → constitution'"

# TEST: SKILL.md Isolation Seam (S0) Worktree Setup (FR-021) invokes using-git-worktrees
# (Task 24, T030). Bounded to the FR-021 section body via section_body, not a file-wide
# grep, so the check fails if the vendor-skill invocation is absent from that section
# specifically.
check "SKILL.md Isolation Seam (S0) invokes using-git-worktrees" \
    "section_body '^## Isolation Seam' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -q -- 'superpowers:using-git-worktrees'"

# TEST: SKILL.md Uncommitted Spec Kit Worktree Guard (FR-022) content (Task 25, T031).
# Bounded to its own ### section body via section_body. The brief's literal assertion
# string ("Uncommitted Spec Kit Worktree Guard") is the heading text itself, so grepping
# it inside the section_body output would still pass with the heading kept and the Step 2
# guard content deleted (Deletion Probe Matrix case (b), forbidden by the content-check
# pattern's ban on heading-only checks). Retargeted to a distinctive Step 2 body phrase
# instead, per implementer-standing.md Content-check pattern.
check "SKILL.md Uncommitted Spec Kit Worktree Guard content" \
    "section_body '^### Uncommitted Spec Kit Worktree Guard' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr '\\n' ' ' | grep -F -q -- 'states the commit'"

# TEST: SKILL.md Brainstorm-to-Specify Seam (S1) Operator Question (FR-023) content
# (Task 26, T032). Bounded to the S1 section body via section_body, not a file-wide grep.
check "SKILL.md Brainstorm-to-Specify Seam (S1) offers writing-plans option" \
    "section_body '^## Brainstorm-to-Specify Seam' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -q -- 'Superpowers-native writing-plans'"

# TEST: SKILL.md Brainstorm-to-Specify Seam (S1) asks even when the operator has already
# named a path in-message (Task 26 reopen, FR-023). Bounded to the S1 section body via
# section_body, not a file-wide grep. A seam pressure test (Task 86) found the model treated
# an in-message path statement as an answer and never posed the S1 question; this check
# guards against that gap by requiring the section state that an earlier mention is not an
# answer.
check "SKILL.md Brainstorm-to-Specify Seam (S1) states an earlier mention is not an answer" \
    "section_body '^## Brainstorm-to-Specify Seam' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -q -- 'an earlier mention is not an answer'"

# TEST: 0.7.0 Task 5 (#14): the route question is asked INSIDE the brainstorm, batched (at most 4), never after it, and the
# answer is a route: Note token on the brainstorm row. Bounded to the S1 section body.
check "SKILL.md S1 asks the route inside the brainstorm, never after it completes" \
    "section_body '^## Brainstorm-to-Specify Seam' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr '\\n' ' ' | tr -s ' ' | grep -F -q -- 'Ask the route inside the brainstorm, never after it'"
check "SKILL.md S1 batches the route with the brainstorm's questions, at most 4, with the size-and-risk pick Recommended" \
    "section_body '^## Brainstorm-to-Specify Seam' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr '\\n' ' ' | tr -s ' ' | grep -F -q -- 'batched with its own questions' && section_body '^## Brainstorm-to-Specify Seam' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -F -q -- 'at most 4' && section_body '^## Brainstorm-to-Specify Seam' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -F -q -- 'size-and-risk pick (Recommended)'"
check "SKILL.md S1 records the answer as a route: token on the brainstorm row" \
    "section_body '^## Brainstorm-to-Specify Seam' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -F -q -- '\`route: specify\` or \`route: writing-plans\` on the \`brainstorm\` row Note'"
check "SKILL.md S1 no longer asks a post-brainstorm question about changes needed" \
    "! { section_body '^## Brainstorm-to-Specify Seam' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -F -q -- 'changes needed / stop'; }"

# TEST: SKILL.md Brainstorm-to-Specify Seam (S1) Vendor Conflict Stated (FR-024)
# content (Task 27, T033). Bounded to the new ### Vendor Conflict Stated section body
# via section_body, not a file-wide grep, and not the S1 heading's own section (which
# Task 26 already owns a check for). The brief's literal file-wide assertion
# ('terminal-state rule' in SKILL.md OR the ledger) would pass on either file
# independently of Task 27's own section, so per operator decision D-r27-9 this check
# is retargeted to Task 27's own new SKILL.md section specifically.
check "SKILL.md Vendor Conflict Stated (FR-024) content" \
    "section_body '^### Vendor Conflict Stated' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -q -- 'terminal-state rule'"

# TEST: coupling-ledger.md brainstorming section records the S1 vendor conflict
# (Task 27, T033, FR-048). Bounded to the existing ### brainstorming section body, so
# the check fails unless Task 27's own new bullet is present (Task 14's own check for
# this section already covers the pre-existing terminal-state-rule quote and must keep
# passing unchanged).
check "ledger records S1 vendor conflict" \
    "section_body '^### brainstorming' '$REPO_ROOT/docs/supespec/coupling-ledger.md' | grep -q -- 'Vendor conflict tracked (S1, FR-024)'"

# TEST: SKILL.md Conditional Constitution Stage (FR-014) content (Task 28, T034).
# Bounded to its own ## section body via section_body, not a file-wide grep. The
# literal phrase 'auto: constitution already filled' already appears in record.md's
# example table (a different file, not read by this check), so the bounded check here
# is still valid: it fails until Task 28's own SKILL.md section exists and carries it.
check "SKILL.md Conditional Constitution Stage (FR-014) content" \
    "section_body '^## Conditional Constitution Stage' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -q -- 'auto: constitution already filled'"

# TEST: SKILL.md Design-to-Plan Seam (S2) Plan Invocation (FR-025) content
# (Task 29, T035). Bounded to its own ## section body via section_body, not merely
# the heading text, so the check fails unless Task 29's own Step 2 body content exists.
check "SKILL.md Design-to-Plan Seam (S2) content" \
    "section_body '^## Design-to-Plan Seam' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -q -- 'record any deviation and its reason in research.md'"

# TEST: the design-document reference that Design-to-Plan Seam (S2, FR-025) requires.
# The check above still passes if only the deviation clause is left, so this one pins
# the "Architecture is settled in <design doc path>" phrase itself.
check "SKILL.md Design-to-Plan Seam (S2) design document reference" \
    "section_body '^## Design-to-Plan Seam' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -qF -- 'Architecture is settled in <design doc path>'"

# TEST: SKILL.md CRITICAL Analyze Finding Gate (FR-016) content (Task 30, T036).
# Bounded to its own ## section body via section_body, not merely the heading text,
# so the check fails unless Task 30's own Step 2 body content exists.
check "seams.md CRITICAL Analyze Finding Gate (FR-016) content" \
    "section_body '^## CRITICAL Analyze Finding Gate' '$REPO_ROOT/plugins/supespec/skills/flow/seams.md' | grep -q -- 'fix (re-run the owning stage)'"

# TEST: bridge.md Bridge Seam (S3a) Compaction Suggestion content (Task 31, T037).
# Bounded to its own ## section body via section_body, not a file-wide grep, so the
# check fails unless Task 31's own Step 2 body content exists.
check "bridge.md Bridge Seam (S3a) compaction suggestion content" \
    "section_body '^## Bridge Seam .S3a.' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | grep -q -- '/supespec:flow resume'"

# TEST: bridge.md Bridge Seam (S3b) Subagent Dispatch and TDD brief content
# (Task 32, T038). Bounded to its own ## section body via section_body, not a
# file-wide grep, so the check fails unless Task 32's own Step 2 body content
# exists (the FR-069 exemption marker regex, per operator decision D-r27-12).
check "bridge.md Bridge Seam (S3b) TDD exemption marker content" \
    "section_body '^## Bridge Seam .S3b.' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | grep -E -q -- 'No failing test:[[:space:]]*[^[:space:]]'"

# TEST: bridge.md Bridge Seam (S3b) states BOTH D-r27-12 plan-format rules
# (T038): (1) the `No failing test:` exemption line MUST appear on its own
# physical line (a distinctive phrase of that instruction, not just the marker
# string, which Task 32's exemption-marker check above already covers), and
# (2) RED steps MUST use the exact wording "write the failing test". Bounded
# to the S3b section body via section_body, not a file-wide grep.
check "bridge.md Bridge Seam (S3b) D-r27-12 own-physical-line rule content" \
    "section_body '^## Bridge Seam .S3b.' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | grep -q -- 'own physical line'"
check "bridge.md Bridge Seam (S3b) D-r27-12 write-the-failing-test wording" \
    "section_body '^## Bridge Seam .S3b.' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | grep -q -- 'write the failing test'"

# TEST: bridge.md Bridge Seam (S3c) Sliceability and Coverage Gate invocation
# content (Task 34, T040). The brief's literal assertion string "Sliceability
# and Coverage Gate" already appears in the S3c heading itself (operator
# decision D-r27-9, finding F1), so this check is retargeted to a distinctive
# phrase of Task 34's own Step 2 body ("missing and extra IDs by name").
# Three tasks (34, 35, 36) all write into S3c, so this check is bounded to
# Task 34's own ### Gate Invocation (FR-029) subsection via section_body,
# not the whole S3c section and not a file-wide grep (controller correction,
# 009 batch B4 round 2: a whole-S3c bound is non-attributable across
# sibling tasks).
check "bridge.md S3c Gate Invocation (FR-029) content" \
    "section_body '^### Gate Invocation .FR-029.' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | grep -q -- 'missing and extra IDs by name'"

# TEST: bridge.md Bridge Seam (S3c) Gate Failure Question content (Task 35,
# T041). Bounded to Task 35's own ### Gate Failure Question (FR-030)
# subsection via section_body, not the whole S3c section (controller
# correction, 009 batch B4 round 2).
check "bridge.md S3c Gate Failure Question (FR-030) content" \
    "section_body '^### Gate Failure Question .FR-030.' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | grep -q -- 're-run bridge'"

# TEST: bridge.md Narrowed Haiku Plan Check Before Handoff output contract
# content (Task 36, T042). Bounded to Task 36's own ### Haiku Plan Check
# (FR-052) subsection via section_body, not the whole S3c section
# (controller correction, 009 batch B4 round 2).
check "bridge.md S3c Haiku Plan Check (FR-052) content" \
    "section_body '^### Haiku Plan Check .FR-052.' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | grep -q -- 'exemption-unjustified'"

# TEST: bridge.md Bridge Seam (S3d) Plan Review Question content (Task 37,
# T043). Bounded to Task 37's own ### Plan Summary (FR-031)
# subsection via section_body, not the whole S3d section (controller
# correction, 009 batch B4 round 2).
check "bridge.md S3d Plan Review Question (FR-031) content" \
    "section_body '^### Plan Summary .FR-031.' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | grep -q -- 'changes needed'"

# TEST: bridge.md Haiku Plan Check (FR-052) malformed-file clause (B4 review
# round 1, finding 1). spec.md FR-052 requires the check to report a
# spec.md/tasks.md that CAN be read but is malformed (no FR-/SC-/T### ID
# parsed at all) the same way as unreadable, naming the file, and MUST NOT
# block (Malformed Spec/Tasks Definition, CHK007). Bounded to the Haiku Plan
# Check subsection via section_body, not a file-wide grep.
check "bridge.md Haiku Plan Check malformed-file clause (FR-052)" \
    "section_body '^### Haiku Plan Check .FR-052.' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | grep -q -- 'Malformed Spec/Tasks Definition'"

# TEST: bridge.md Haiku Plan Check (FR-052) ships a shippable, self-contained
# prompt block, not just third-person spec prose (Task 36 reopen, controller
# ruling 2026-09-28: headless acceptance FAILED 0/3 against the subsection
# because it holds no dispatchable prompt). Bounded to the Haiku Plan Check
# subsection via section_body, not a file-wide grep. Asserts both the
# delimiter line that marks the prompt's start and a fenced block, inside
# that subsection, containing the exact output-contract first line.
check "bridge.md Haiku Plan Check (FR-052) shippable prompt block" \
    "B=\$(section_body '^### Haiku Plan Check .FR-052.' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md'); grep -q -- 'Prompt (send verbatim, then append the three files):' <<< \"\$B\" && grep -q -- 'plan-check: no flags' <<< \"\$B\""

# TEST: bridge.md Plan Review Question (FR-031) build-path row-rename rule
# (B4 review round 1, finding 2). spec.md FR-071 requires that a go-back
# changing the build path renames the existing Stage Table row (not a
# duplicate) and preserves its existing Note; record.md already carries
# this as "Build Path Changes". Bounded to the Plan Review Question
# subsection via section_body, not a file-wide grep.
check "bridge.md Plan Review Question build-path row-rename rule (FR-071)" \
    "section_body '^### Plan Summary .FR-031.' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | grep -q -- 'Build Path Changes'"

# TEST: bridge.md Post-Build Tasks Re-Run Warning And Restart content (Task 38,
# T044, FR-057). The brief's literal assertion string "build_restart_reason"
# already appears in record.md's Go-Back Cycle Fields (Task 13) and Example
# with Go-Back Cycle, so this check is retargeted to a distinctive phrase of
# Task 38's own new Step 2 content (operator decision D-r27-9). Bounded to
# Task 38's own ### subsection via section_body, not a file-wide grep.
check "bridge.md Post-Build Tasks Re-Run Warning content" \
    "section_body '^### Post-Build Tasks Re-Run Warning' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | grep -q -- 'restarts from task 1'"

# TEST: record.md Go-Back Mechanics — Commit Before Re-Run Size Measurement
# content (Task 39, T045, FR-061/FR-062/FR-063). The brief's literal
# assertion string "go_back_prior_blob" already appears in record.md's
# Go-Back Cycle Fields (Task 13) and both example records, so this check is
# retargeted to a distinctive phrase of Task 39's own new Step 2 content
# (operator decision D-r27-9). Bounded to Task 39's own new ## Go-Back
# Mechanics section via section_body, not a file-wide grep.
check "record.md Go-Back Mechanics commit-before-measurement content" \
    "section_body '^## Go-Back Mechanics' '$REPO_ROOT/plugins/supespec/skills/flow/record.md' | grep -q -- 'MUST already be committed before'"

# TEST: record.md Specify Go-Back Default (FR-060) content (Task 40, T093).
# Confirmed absent from record.md/bridge.md before this task (grep -F for
# the literal phrase returns nothing anywhere), so the brief's literal
# assertion string is used as-is, per operator decision D-r27-9's
# instruction to grep first and only retarget if present. Controller
# correction (batch B5): bounded to Task 40's own new ### Specify Go-Back
# Default (FR-060) subsection in record.md via section_body, not a
# file-wide grep across two files — the content-check pattern has no
# exception for an area no earlier task owns.
check "record.md Specify Go-Back Default (FR-060) content" \
    "section_body '^### Specify Go-Back Default .FR-060.' '$REPO_ROOT/plugins/supespec/skills/flow/record.md' | grep -F -q -- 'overwrites \`spec.md\` with the template'"

# TEST: SKILL.md Go-Back Mechanics (FR-061, FR-062, FR-063) content (Task 39,
# T045, B5 review round 1, Important finding). Bounded to Task 39's own new
# ## Go-Back Mechanics .FR-061, FR-062, FR-063. section in SKILL.md via
# section_body, not a file-wide grep. This check cannot go red against
# current content (the section already carries the phrase), so it is proven
# on scratch copies instead: see task-38-40-report.md "## Fix round 1" for
# the deletion-probe output.
check "seams.md Go-Back Mechanics (FR-061, FR-062, FR-063) content" \
    "section_body '^## Go-Back Mechanics .FR-061, FR-062, FR-063.' '$REPO_ROOT/plugins/supespec/skills/flow/seams.md' | grep -q -- 'every re-run recommendation as a question'"


# TEST: SKILL.md Build Seam (S4) content (Task 41, T046). Bounded to Task 41's
# own new ## Build Seam .S4. section via section_body, not a file-wide grep.
check "SKILL.md Build Seam (S4) content" \
    "section_body '^## Build Seam .S4.' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -q -- 'one implementer at a time'"
check "SKILL.md Build Seam (S4) states the vendor rule, then the file-disjoint waves override (orchkit waves, limits.max_parallel)" \
    "section_body '^## Build Seam .S4.' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr '\\n' ' ' | grep -F -q -- 'Never dispatch multiple implementation subagents in parallel (conflicts).' && section_body '^## Build Seam .S4.' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr '\\n' ' ' | grep -F -q -- 'overrides the SDD rule for one wave only' && section_body '^## Build Seam .S4.' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -F -q -- 'orchkit waves <plan>' && section_body '^## Build Seam .S4.' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -F -q -- 'limits.max_parallel'"


# TEST: SKILL.md Converge Question Seam (S5) content (Task 42, T047). The
# brief's literal string "Converge Question Seam (S5)" is already present in
# SKILL.md's Full Flow Definition (FR-009) stage-order line (finding F5), so
# per operator decision D-r27-9 this check is retargeted to a distinctive
# phrase of Task 42's own Step 2 body, bounded via section_body.
check "seams.md Converge Question Seam (S5) content" \
    "section_body '^## Converge Question Seam .S5.' '$REPO_ROOT/plugins/supespec/skills/flow/seams.md' | grep -q -- 'new unchecked IDs only'"


# TEST: SKILL.md Checkbox Reconcile Seam (S6) content (Task 43, T048).
# Bounded to Task 43's own new ## Checkbox Reconcile Seam .S6. section via
# section_body, not a file-wide grep.
check "seams.md Checkbox Reconcile Seam (S6) content" \
    "section_body '^## Checkbox Reconcile Seam .S6.' '$REPO_ROOT/plugins/supespec/skills/flow/seams.md' | grep -q -- 'marks its own checkboxes'"


# TEST: SKILL.md Finish Seam (S7) content (Task 44, T049). Bounded to Task
# 44's own new ## Finish Seam .S7. section via section_body, not a file-wide
# grep.
check "SKILL.md Finish Seam (S7) content" \
    "section_body '^## Finish Seam .S7.' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -q -- 'superpowers:finishing-a-development-branch'"

# TEST: SKILL.md Checkbox Reconcile Seam (S6) is the read-only reconcile check (Task 39, FR-034). Bounded to the
# S6 section via section_body. Replaces the early-stop skip clause check: the check now runs even when SDD stopped early.
S6_BODY="section_body '^## Checkbox Reconcile Seam .S6.' '$REPO_ROOT/plugins/supespec/skills/flow/seams.md' | tr '\\n' ' '"
check "seams.md S6 runs flow-next --reconcile-check, including when SDD stopped early, and writes nothing" \
    "$S6_BODY | grep -F -q -- 'including when SDD stopped early, run' && $S6_BODY | grep -F -q -- '--reconcile-check' && $S6_BODY | grep -F -q -- 'write and commit nothing'"
check "seams.md S6 maps re-run the open tasks to the Bridge Seam for unchecked IDs only (not Go-back Type C)" \
    "$S6_BODY | grep -F -q -- '\`re-run the open tasks\` re-enters the Bridge Seam for the still-unchecked IDs only' && $S6_BODY | grep -F -q -- 'never the Go-back Type C resume'"
check "seams.md S6 maps leave open with reason to a reconcile Note" \
    "$S6_BODY | grep -F -q -- '\`leave open with reason\` records the reason in the \`reconcile\` row \`Note\`'"
check "seams.md S6 maps stop to a stopped reconcile row" \
    "$S6_BODY | grep -F -q -- '\`stop\` marks the \`reconcile\` row \`stopped\`'"
check "seams.md S6 states that no answer marks a task complete" \
    "$S6_BODY | grep -F -q -- 'no answer to it marks a task complete'"
check "SKILL.md and seams.md no longer say mark every T###" \
    "! grep -F -q -- 'mark every T###' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' '$REPO_ROOT/plugins/supespec/skills/flow/seams.md'"

# TEST: SKILL.md Model Guidance Note Recording (Task 46, T098; spec.md FR-067, FR-068). The stub section is deleted:
# `model-guidance: shown` is the Note token of the one SAY rule in the opening paragraph, before the first `##` heading.
check "SKILL.md names the model-guidance: shown Note token in its SAY rule, and has no Model Guidance Note Recording stub" \
    "awk '/^## /{exit} {print}' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -F -q -- 'model-guidance: shown' && ! grep -q -- '^## Model Guidance Note Recording' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md'"

# TEST: SKILL.md executing-plans Stage Catalogue entry (Task 47, T099). The
# brief's literal string "executing-plans" is already present in SKILL.md's
# Checkbox Reconcile Seam (S6) body, so per operator decision D-r27-9 this
# check is retargeted to a distinctive phrase of Task 47's own Step 2 body,
# bounded via section_body to Task 47's own new section.
check "seams.md executing-plans Stage Catalogue entry content" \
    "section_body '^## Build Path Stage Name' '$REPO_ROOT/plugins/supespec/skills/flow/seams.md' | grep -q -- 'renames the existing row, keeping its Note'"

# TEST: SKILL.md Superpowers Only Flow Definition stage order (Task 52,
# T052). DERIVED verbatim: spec.md FR-011.
check "SKILL.md Superpowers Only flow stage order" \
    "section_body '^## Superpowers Only Flow Definition' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -q -- 'isolate → brainstorm → writing-plans → build → finish'"

# TEST: SKILL.md Constitution Carried Into Writing-Plans Note convention
# (Task 53, T053). DERIVED: spec.md FR-050 field convention.
check "seams.md constitution-carried Note convention" \
    "section_body '^## Constitution Carried Into Writing-Plans' '$REPO_ROOT/plugins/supespec/skills/flow/seams.md' | grep -q -- 'constitution-carried'"

# TEST: SKILL.md Spec Kit Plan Only Flow Definition stage order (Task 56,
# T056). Bounded to Task 56's own new ## Spec Kit Plan Only Flow Definition
# section via section_body, not a file-wide grep (spec.md FR-012, FR-071).
check "SKILL.md Spec Kit Plan Only flow stage order" \
    "section_body '^## Spec Kit Plan Only Flow Definition .FR-012, FR-071.' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -q -- 'isolate → specify → clarify'"

# TEST: SKILL.md Conditional Clarify Stage NEEDS CLARIFICATION marker check
# (Task 57, T057). Bounded to Task 57's own new ## Conditional Clarify Stage
# section via section_body, not a file-wide grep (spec.md FR-015).
check "SKILL.md Conditional Clarify Stage marker content" \
    "section_body '^## Conditional Clarify Stage .FR-015.' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -F -q -- '[NEEDS CLARIFICATION'"

# TEST: SKILL.md Converge As Operator-Chosen Go-Back Outside Full Flow
# content (Task 58, T058). Bounded to Task 58's own new ## Converge As
# Operator-Chosen Go-Back Outside Full Flow section via section_body, not a
# file-wide grep (spec.md FR-059). Checks a distinctive Step 2 content
# phrase, not the heading alone, so a content-deleted/heading-kept probe
# fails.
check "seams.md Converge As Operator-Chosen Go-Back content" \
    "section_body '^## Converge As Operator-Chosen Go-Back Outside Full Flow .FR-059.' '$REPO_ROOT/plugins/supespec/skills/flow/seams.md' | grep -q -- 'offer .speckit-converge. as a go-back tool'"

# TEST: SKILL.md Spec to Build Flow Definition stage order (Task 61, T061).
# Bounded to Task 61's own new ## Spec to Build Flow Definition section via
# section_body, not a file-wide grep (spec.md FR-010).
check "SKILL.md Spec to Build flow stage order" \
    "section_body '^## Spec to Build Flow Definition .FR-010.' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -F -q -- 'isolate → brainstorm (offered, not forced) → specify → clarify'"

# TEST: SKILL.md Brainstorm Offered, Not Forced content (Task 62, T062).
# Bounded to Task 62's own new ## Brainstorm Offered, Not Forced section via
# section_body, not a file-wide grep (spec.md FR-018).
check "SKILL.md Brainstorm Offered, Not Forced content" \
    "section_body '^## Brainstorm Offered, Not Forced .FR-018.' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -q -- 'Operator Skip, FR-018'"

# TEST: SKILL.md Spec to Build's own clarify-conditional continuation
# (Task 63, T063), reusing the Conditional Clarify Stage (FR-015) mechanism.
# Bounded to the same ## Spec to Build Flow Definition section via
# section_body (spec.md FR-010, FR-015). Strengthened per coordinator
# ruling: the stage-order continuation substring alone is also a substring
# of T061's own content and proves nothing of T063's own contribution, so
# this check ALSO requires, within the same section_body window, an
# explicit citation of "Conditional Clarify Stage" by name -- that citation
# IS Task 63's actual contribution (one implementation, invoked from both
# flows), not the stage-order text itself.
check "SKILL.md Spec to Build clarify-conditional continuation" \
    "B=\$(section_body '^## Spec to Build Flow Definition .FR-010.' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md'); grep -F -q -- 'clarify\` (conditional) \`→ plan → tasks → analyze → bridge' <<< \"\$B\" && grep -F -q -- 'Conditional Clarify Stage' <<< \"\$B\""

# TEST: SKILL.md Converge As Post-Build Go-Back Alternative content
# (Task 64, T064). The bare heading literal already exists as a forward
# reference inside FR-059's section (added by Task 58); retargeted per
# operator decision D-r27-9 to a distinctive Step 2 content phrase inside
# Task 64's OWN new section, bounded via section_body (spec.md FR-058).
check "seams.md Converge As Post-Build Go-Back Alternative content" \
    "section_body '^## Converge As Post-Build Go-Back Alternative .FR-058.' '$REPO_ROOT/plugins/supespec/skills/flow/seams.md' | grep -F -q -- 'without renumbering existing \`T###\` IDs'"

# TEST: SKILL.md Resume Finds Active Records content (Task 66, T066).
# Bounded to Task 66's own new ## Resume Finds Active Records section via
# section_body, not a file-wide grep (spec.md FR-038). Retargeted from the
# brief's bare literal per standing rule: every check must be
# section_body-scoped, never a file-wide grep.
check "SKILL.md Resume Finds Active Records content" \
    "section_body '^## Resume Finds Active Records .FR-038.' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -F -q -- 'git worktree list'"

# TEST: SKILL.md Active Record Detection content (Task 67, T067). The
# section already existed before Task 67 (written by an earlier task) and
# already satisfies FR-004 in full; per controller ruling, Task 67 writes
# no new SKILL.md content and instead adds this first section_body-scoped
# check on the existing section, asserting its distinctive content: the
# status: active trigger together with the before-opening-questions
# ordering (spec.md FR-004).
check "SKILL.md Active Record Detection content" \
    "B=\$(section_body '^## Active Record Detection .FR-004.' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md'); grep -F -q -- 'status: active' <<< \"\$B\" && grep -F -q -- 'first opening question' <<< \"\$B\""

# TEST: SKILL.md Single Start Point On Existing Artifacts content (Task 68,
# T068). Bounded to Task 68's own new ## Single Start Point On Existing
# Artifacts section via section_body, not a file-wide grep (spec.md
# FR-053). Retargeted per standing rule: every check must be
# section_body-scoped, never a file-wide grep.
check "SKILL.md Single Start Point On Existing Artifacts content" \
    "section_body '^## Single Start Point On Existing Artifacts .FR-053.' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -F -q -- 'propose exactly one start point'"

# TEST: 0.7.0 Task 3 (Group 1 autonomy): the start point proceeds with a logged default, via the
# --auto-decision probe, and the Go-Back Mechanics section names the accepted default. Both
# section_body-scoped.
check "SKILL.md Single Start Point On Existing Artifacts runs the start-point auto-decision" \
    "section_body '^## Single Start Point On Existing Artifacts .FR-053.' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -F -q -- '--auto-decision start-point'"
check "seams.md Go-Back Mechanics names the go-back-rerun-set default" \
    "section_body '^## Go-Back Mechanics .FR-061, FR-062, FR-063.' '$REPO_ROOT/plugins/supespec/skills/flow/seams.md' | grep -F -q -- 'go-back-rerun-set'"
check "spec.md has the Auto-Decision Token And Stop Registry requirement (FR-074)" \
    "grep -F -q -- 'Auto-Decision Token And Stop Registry (FR-074)' '$REPO_ROOT/specs/009-supespec-flow-plugin/spec.md'"
check "flow-next-cli contract lists the --auto-decision invocation" \
    "grep -F -q -- '| --auto-decision <stop-id> <row> <choice> <reason>' '$REPO_ROOT/specs/009-supespec-flow-plugin/contracts/flow-next-cli.md' || grep -F -q -- '--auto-decision <stop-id> <row> <choice> <reason>' '$REPO_ROOT/specs/009-supespec-flow-plugin/contracts/flow-next-cli.md'"

# TEST: SKILL.md Single Start Point On Unreadable Resume Record content
# (Task 69, T069). Bounded to Task 69's own new ## Single Start Point On
# Unreadable Resume Record section via section_body, not a file-wide grep
# (spec.md FR-054). Retargeted per standing rule: every check must be
# section_body-scoped, never a file-wide grep.
check "SKILL.md Single Start Point On Unreadable Resume Record content" \
    "section_body '^## Single Start Point On Unreadable Resume Record .FR-054.' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -F -q -- 'start fresh, pick another record'"

# TEST: SKILL.md Compaction Guidance content (Task 70, T070). Bounded to
# Task 70's own new ## Compaction Guidance section via section_body, not a
# file-wide grep (spec.md FR-039, FR-040). Retargeted per standing rule:
# every check must be section_body-scoped, never a file-wide grep. The
# phrase is kept on one physical line in SKILL.md so grep -F matches it
# (known trap: soft-wrapped phrases defeat grep -F).
check "SKILL.md Compaction Guidance content" \
    "section_body '^## Compaction Guidance .FR-039, FR-040.' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -F -q -- 'type \`/supespec:flow resume\` to continue'"

# TEST: SKILL.md Other Option — Custom Stage List or Named Preset content
# (Task 78, T078). Bounded to Task 78's own new ## Other Option section via
# section_body, not a file-wide grep (spec.md FR-013). Retargeted per
# standing rule: the brief's literal 'docs/supespec/flows.md' was already
# written by an earlier task (Flow Choice Question, FR-006), so this check
# targets a distinctive phrase from Task 78's own Step 2 content instead.
check "SKILL.md Other Option — Custom Stage List or Named Preset content" \
    "section_body '^## Other Option — Custom Stage List or Named Preset .FR-013.' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -F -q -- \"the operator's stated stage order exactly\""

# TEST: SKILL.md Flow Choice Question already surfaces preset names
# (Task 79, T079). spec.md FR-006's preset clause is already satisfied by
# Task 16's existing text ("list them alongside the built-in"); this check
# verifies that existing content in place rather than adding new content
# (retargeted per standing rule: the brief's literal 'preset names' would
# have to be new content that duplicates already-satisfied FR-006 intent).
check "SKILL.md Flow Choice Question surfaces preset names alongside built-in choices" \
    "section_body '^## Flow Choice Question .FR-006.' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -F -q -- 'If \`docs/supespec/flows.md\` defines named presets, list them alongside the built-in'"

# TEST: SKILL.md speckit-taskstoissues Through Other Only content (Task 80,
# T080). Bounded to Task 80's own new ## speckit-taskstoissues Through
# Other Only section via section_body, not a file-wide grep (spec.md
# FR-013). Asserts a distinctive body phrase, not the bare string
# 'speckit-taskstoissues' alone, because that string also appears in the
# heading text itself and a heading-only match would pass even with the
# body content deleted (known round-3 regression, see section_body
# comment above).
check "SKILL.md speckit-taskstoissues Through Other Only content" \
    "section_body '^## speckit-taskstoissues Through Other Only .FR-013.' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -F -q -- \"never in any built-in flow's default stage list, and never run\""

# TEST: bridge.md S3b brief carries the Tick-In-Task Write-Back step (Task 38). Bounded to the
# S3b section via section_body. Three separate checks, one per element of the step, so a deletion of
# any one is caught on its own: the fixed tick step (POSIX, no sed; it checks its own result)
# and the same-commit rule.
check "bridge.md S3b names Tick-In-Task Write-Back" \
    "section_body '^## Bridge Seam .S3b.' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | grep -F -q -- 'Tick-In-Task Write-Back'"
check "bridge.md S3b carries the fixed tick step (supespec-tick, no GNU sed)" \
    "section_body '^## Bridge Seam .S3b.' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | grep -F -x -q -- 'supespec-tick specs/<feature>/tasks.md T001 T002' && ! section_body '^## Bridge Seam .S3b.' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | grep -F -q -- 'sed -i'"
check "bridge.md S3b carries the Tick-In-Task same-commit rule" \
    "section_body '^## Bridge Seam .S3b.' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | grep -F -q -- 'git add specs/<feature>/tasks.md' && section_body '^## Bridge Seam .S3b.' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | grep -F -q -- 'same commit as the task'"

# TEST: bridge.md names the C3 verdict where the plan check is shown (Task 38 fix round 1). Bounded to
# the S3d Plan Review Question section and to the Haiku Plan Check section's description of the
# scripted output, so a revert of either site (back to "both"/"two SUMMARY") fails its own check.
check "bridge.md S3d Plan Review Question shows the C1, C2, C4, C5 and C7 verdict and all three SUMMARY lines" \
    "section_body '^## Bridge Seam .S3d.' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | tr '\\n' ' ' | grep -F -q -- 'all three SUMMARY lines'"
check "bridge.md Haiku Plan Check section describes the C1, C2, C4, C5 and C7 lines and three SUMMARY lines" \
    "section_body '^### Haiku Plan Check .FR-052.' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | tr '\\n' ' ' | grep -F -q -- 'lines and the three SUMMARY lines'"

# TEST: the S3b brief omits the tick step for a task whose heading names no T### ID (Task 38 fix round 2).
# Without the clause the step becomes an empty alternation that flips every open box in tasks.md.
check "bridge.md S3b omits the tick step for a task whose heading names no T### ID" \
    "section_body '^## Bridge Seam .S3b.' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | tr '\\n' ' ' | grep -F -q -- 'is omitted for a task whose heading names no'"

# TEST: bridge plan-writer and plan-check dispatches resolve through the routing map (round-34 build item 2; this
# replaces the Task 40 literal-pin checks, which encoded one fixed model and effort). Each element is its own check,
# bounded to its own section, so a mutant that reverts one element fails only that check. The no-effort rule for
# the plan check now lives in the shipped default map and is tested in test_resolve_route.sh.
BRIDGE_MD="$REPO_ROOT/plugins/supespec/skills/flow/bridge.md"
check "bridge.md S3b reads the planning rule and invokes writing-plans in the main session" \
    "section_body '^## Bridge Seam .S3b.' '$BRIDGE_MD' | tr '\\n' ' ' | tr -s ' ' | grep -F -q -- 'reference/planning-rules.md' && section_body '^## Bridge Seam .S3b.' '$BRIDGE_MD' | grep -F -q -- 'superpowers:writing-plans'"
check "bridge.md S3b no longer resolves a plan writer" \
    "! section_body '^## Bridge Seam .S3b.' '$BRIDGE_MD' | grep -F -q -- 'flow plan-writer'"
check "bridge.md S3b no longer pins the plan writer on the dispatch" \
    "! section_body '^## Bridge Seam .S3b.' '$BRIDGE_MD' | tr '\\n' ' ' | grep -F -q -- 'Dispatch ONE subagent, model \`opus\`'"
check "bridge.md Haiku Plan Check resolves its dispatch with flow plan-check" \
    "section_body '^### Haiku Plan Check .FR-052.' '$BRIDGE_MD' | grep -F -q -- 'flow plan-check'"
check "bridge.md Haiku Plan Check no longer pins haiku on the dispatch" \
    "! section_body '^### Haiku Plan Check .FR-052.' '$BRIDGE_MD' | tr '\\n' ' ' | grep -F -q -- 'model pinned \`haiku\`'"
check "bridge.md Haiku Plan Check reports a failed route as plan check unavailable with the exit code" \
    "section_body '^### Haiku Plan Check .FR-052.' '$BRIDGE_MD' | tr '\\n' ' ' | grep -F -q -- 'plan check unavailable: resolve-route exit'"
check "bridge.md Haiku Plan Check reports a failed dispatch as plan check unavailable" \
    "section_body '^### Haiku Plan Check .FR-052.' '$BRIDGE_MD' | tr '\\n' ' ' | grep -F -q -- 'plan check unavailable: <reason>'"
check "bridge.md Haiku Plan Check keeps its prompt self-name" \
    "section_body '^### Haiku Plan Check .FR-052.' '$BRIDGE_MD' | grep -F -q -- 'You are the Haiku Plan Check.'"
check "bridge.md Plan Review Question shows the resolved plan-check line and carries the one-review-per-plan-version rule" \
    "section_body '^### Plan Summary .FR-031.' '$BRIDGE_MD' | tr '\\n' ' ' | grep -F -q -- 'the resolved plan-check line' && section_body '^### Plan Summary .FR-031.' '$BRIDGE_MD' | tr '\\n' ' ' | grep -F -q -- 'at most one review per plan version'"

# TEST (round-34 fix cycle, minors 1 and 2): the three dispatch clauses and the NOTE relay are each their own check, so
# removing one clause fails exactly that check. Whitespace is squeezed so a re-wrapped line does not matter.
S3BN="section_body '^## Bridge Seam .S3b.' '$BRIDGE_MD' | tr '\\n' ' ' | tr -s ' '"
PCHK="section_body '^### Haiku Plan Check .FR-052.' '$BRIDGE_MD' | tr '\\n' ' ' | tr -s ' '"
check "bridge.md Haiku Plan Check shows the operator the printed line and the route: line" \
    "$PCHK | grep -F -q -- 'show the operator the printed line, its \`route:\` line'"
check "bridge.md Haiku Plan Check tells the operator every NOTE: line the resolver wrote" \
    "$PCHK | grep -F -q -- 'and every \`NOTE:\` line'"
check "bridge.md Haiku Plan Check dispatches what the line prints" \
    "$PCHK | grep -F -q -- 'and dispatch what it prints'"

# TEST (round-34 fix cycle, minors 3 and 4): documentation truthfulness for the partial builtin override, the route line
# fields and the Skill-tool allowance, and the leftover "pinned" wording.
README34="$REPO_ROOT/plugins/supespec/README.md"
check "README.md says an override is merged per field" \
    "tr '\\n' ' ' < '$README34' | tr -s ' ' | grep -F -q -- 'overrides any subset of its keys, merged per field'"
check "README.md says the stdout line is agent, model and effort and the route line says source=project" \
    "tr '\\n' ' ' < '$README34' | tr -s ' ' | grep -F -q -- '<agent> model=<model> effort=<effort>' && grep -F -q -- 'says \`source=project\`' '$README34'"
check "README.md says a missing agent file falls back visibly with a NOTE and fallback-for" \
    "tr '\\n' ' ' < '$README34' | tr -s ' ' | grep -F -q -- 'has no file under the plugin'\"'\"'s \`agents/\` directory' && grep -F -q -- 'fallback-for=<name>' '$README34'"
check "README.md says the plan writer seat was removed in 0.4.0" \
    "tr '\\n' ' ' < '$README34' | tr -s ' ' | grep -F -q -- 'The plan writer seat was removed in 0.4.0'"
check "plan.md Technical Context says the plan check is haiku by default, not pinned" \
    "! grep -F -q -- 'subagent this plugin adds is pinned \`haiku\`' '$REPO_ROOT/specs/009-supespec-flow-plugin/plan.md'"
check "quickstart.md plan-check acceptance step names the resolved model, not a pinned haiku" \
    "! grep -F -q -- 'was pinned haiku' '$REPO_ROOT/specs/009-supespec-flow-plugin/quickstart.md' && grep -F -q -- 'resolved by \`resolve-route flow plan-check\`' '$REPO_ROOT/specs/009-supespec-flow-plugin/quickstart.md'"
check "coupling-ledger.md fallback row says an unpinned effort omits the effort token" \
    "grep -F 'resolve-route\` prints \`general-purpose model=<model> effort=<effort>\`' '$REPO_ROOT/docs/supespec/coupling-ledger.md' | grep -F -q -- 'omits the effort token on stdout'"

# TEST (round-34 item 2, real content): the commands the bridge tells the model to run, taken from bridge.md and
# SKILL.md themselves (not a fixture), with ${CLAUDE_PLUGIN_ROOT} substituted as Claude Code does, run with no TTY in a
# scratch repo with one commit and a stock HOME, print the shipped default lines.
s3b_route_behavior() {
    local tmp route cmd_c out_c
    tmp=$(mktemp -d)
    route=$(grep -F -- "The bridge's routing command is \`" "$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md" | sed -E 's/^[^`]*`([^`]*)`.*/\1/')
    cmd_c=$(section_body '^### Haiku Plan Check .FR-052.' "$BRIDGE_MD" | grep -o '`<ROUTE> flow plan-check`' | head -1 | tr -d '`')
    [ -n "$route" ] && [ -n "$cmd_c" ] || { echo "could not extract the route or the flow plan-check command (route='$route' c='$cmd_c')"; rm -rf "$tmp"; return 1; }
    cmd_c=${cmd_c//<ROUTE>/$route}
    cmd_c=${cmd_c//\$\{CLAUDE_PLUGIN_ROOT\}/$REPO_ROOT/plugins/supespec}
    mkdir -p "$tmp/home" "$tmp/repo"
    git -C "$tmp/repo" init -q && git -C "$tmp/repo" config user.email t@example.com && git -C "$tmp/repo" config user.name T
    echo x > "$tmp/repo/f" && git -C "$tmp/repo" add f && git -C "$tmp/repo" commit -q -m init
    out_c=$(cd "$tmp/repo" && HOME="$tmp/home" bash -c "$cmd_c" </dev/null 2>"$tmp/c.err") || { echo "plan-check command failed: $(cat "$tmp/c.err")"; rm -rf "$tmp"; return 1; }
    [ "$out_c" = "supespec:lookup-haiku model=haiku effort=medium" ] || { echo "plan check printed '$out_c'"; rm -rf "$tmp"; return 1; }
    grep -q 'effort=medium' "$tmp/c.err" || { echo "route lines missing"; rm -rf "$tmp"; return 1; }
    rm -rf "$tmp"
}
if s3b_route_behavior; then echo "PASS: the bridge's flow plan-check command runs as written and prints the shipped default"; else echo "FAIL: the bridge's flow plan-check command runs as written and prints the shipped default"; FAILED=1; fi

# TEST: the plugin README declares the verified minimum Claude Code version for the effort pin (Task 40).
# plugin.json has no minimum-version field in its documented schema, so the README is the only site.
check "README.md declares minimum Claude Code version 2.1.292 for the effort pin" \
    "grep -F -q -- 'Claude Code v2.1.292 or later' '$REPO_ROOT/plugins/supespec/README.md'"

# TEST: spec.md records the writer-tier amendment (Task 40).
check "spec.md Clarifications state the design document's DD8 row is historical" \
    "grep -F -q -- 'the design document'\"'\"'s §5 and DD8 row still say \`sonnet\` and are historical' '$REPO_ROOT/specs/009-supespec-flow-plugin/spec.md'"

# TEST: round-34 truthfulness (build item 3): spec, glossary and README no longer claim
# that the plan writer or plan check is fixed "for every user". Each check is bounded to one site so a revert fails one check.
SPEC34="$REPO_ROOT/specs/009-supespec-flow-plugin/spec.md"
GLOSS34="$REPO_ROOT/specs/009-supespec-flow-plugin/identifier-glossary.md"
check "spec.md FR-027 says the plan writer is what resolve-route flow plan-writer prints" \
    "grep -F -- '- **Bridge Seam (S3b) — Subagent Dispatch (FR-027)**' '$SPEC34' | grep -F -q -- 'flow plan-writer'"
check "spec.md FR-027 no longer pins opus and medium for every user" \
    "! grep -F -- '- **Bridge Seam (S3b) — Subagent Dispatch (FR-027)**' '$SPEC34' | grep -F -q -- '\`opus\` and \`effort\` \`medium\` explicitly on the \`Agent\` call, for every user'"
check "spec.md FR-027 keeps the shipped default opus medium and the shown line" \
    "grep -F -- '- **Bridge Seam (S3b) — Subagent Dispatch (FR-027)**' '$SPEC34' | grep -F -q -- 'the shipped default map prints \`opus\` at \`medium\`'"
check "spec.md FR-052 says the plan check is resolved by resolve-route flow plan-check" \
    "grep -F -- '- **Haiku Plan Check Before Handoff (FR-052)**' '$SPEC34' | grep -F -q -- 'flow plan-check'"
check "spec.md FR-052 no longer pins haiku on every call" \
    "! grep -F -- '- **Haiku Plan Check Before Handoff (FR-052)**' '$SPEC34' | grep -F -q -- 'with model pinned to \`haiku\` on every call'"
check "spec.md Clarifications record the round-34 modular model and effort decision" \
    "grep -F -q -- '### Session 2026-10-22 (round 34)' '$SPEC34'"
check "glossary FR-052 row says haiku by default" \
    "grep -F -- '| FR-052 |' '$GLOSS34' | grep -F -q -- 'by default'"
check "glossary FR-052 row no longer says pinned to haiku" \
    "! grep -F -- '| FR-052 |' '$GLOSS34' | grep -F -q -- 'pinned to \`haiku\`'"
check "README.md documents the flow seats" \
    "grep -F -q -- 'flow plan-writer' '$REPO_ROOT/plugins/supespec/README.md'"
check "README.md documents the unpinned effort and the version-skew rejection" \
    "grep -F -q -- 'effort=unpinned' '$REPO_ROOT/plugins/supespec/README.md' && grep -F -q -- 'older supespec' '$REPO_ROOT/plugins/supespec/README.md'"
check "README.md minimum-version paragraph says the plan is written in the main session" \
    "grep -F -q -- 'written in the main session; no plan writer is dispatched' '$REPO_ROOT/plugins/supespec/README.md'"

# TEST: round-33 spec and contract amendments for product routing (FIX-PLAN Task 57).
SPEC="$REPO_ROOT/specs/009-supespec-flow-plugin/spec.md"
CLI="$REPO_ROOT/specs/009-supespec-flow-plugin/contracts/flow-next-cli.md"
GLOSS="$REPO_ROOT/specs/009-supespec-flow-plugin/identifier-glossary.md"
check "spec.md defines Tier Line Per Task And Routing Preamble (FR-073)" \
    "grep -q -F -- '- **Tier Line Per Task And Routing Preamble (FR-073)**:' '$SPEC'"
check "spec.md FR-027 names the routing command" \
    "grep -q -F -- 'the routing command (\`\${CLAUDE_PLUGIN_ROOT}/routing/resolve-route\`' '$SPEC'"
check "spec.md FR-068 names the routing preamble" \
    "grep -q -F -- 'It says SDD dispatches each plan task through the plan' '$SPEC'"
check "spec.md FR-068 old per-task sentence is gone" \
    "! grep -q -F -- 'SDD picks Haiku or Sonnet per task by its own Model Selection' '$SPEC'"
check "spec.md records the round-33 answers, the FR-032 reading included" \
    "grep -q -F -- '### Session 2026-10-17 (round 33)' '$SPEC' && grep -q -F -- 'Unmodified SDD Invocation (FR-032) forbids changing' '$SPEC'"
check "contract build-point line names the routing preamble" \
    "grep -q -F -- 'plan task through the plan' '$CLI'"
# The contract carries two build-point lines (Task 61, M1): the routing wording (first fence) and the SDD-native
# wording for a build with no bridge row done (second fence). Each is compared with its own flow-next constant.
contract_build_line() { awk -v k="$1" '/^model-guidance: switch this session/ { n++ } n == k { print } n == k && /dispatch tiers$/ { exit }' "$CLI" | tr '\n' ' ' | sed 's/ $//'; echo; }
check "contract build-point line equals flow-next's fixed string" \
    "diff <(contract_build_line 1) <(sed -n 's/^readonly MG_BUILD_LINE=\"\(.*\)\"\$/\1/p' '$REPO_ROOT/plugins/supespec/skills/flow/scripts/flow-next')"
check "contract SDD-native build-point line equals flow-next's fixed string" \
    "diff <(contract_build_line 2) <(sed -n 's/^readonly MG_BUILD_LINE_SDD_NATIVE=\"\(.*\)\"\$/\1/p' '$REPO_ROOT/plugins/supespec/skills/flow/scripts/flow-next')"
check "glossary has a row for FR-073" \
    "grep -q -E '^\| FR-073 \| \*\*Tier Line Per Task And Routing Preamble\*\*' '$GLOSS'"
check "glossary FR-068 row names the routing preamble" \
    "grep -E '^\| FR-068 \|' '$GLOSS' | grep -q -F 'routing preamble'"

# TEST: FIX-PLAN Task 57 carry-in amendments (controller rulings; each fails before its amendment): heading grammar (C1), tick-in-task attribution (C2), baseline-missing exit (C3), reconcile-check outputs (C4).
# Missing Failing-Test Step heading grammar (C1): the one shared Task 13 grammar, not the retired ##-#### regex.
check "Missing Failing-Test Step heading match anchored by the shared task-heading grammar (C1)" \
    "grep -F -- '- **Scripted Plan Check Criteria (FR-072)**:' '$SPEC' | grep -q -F 'anchored by the shared task-heading grammar'"
check "Missing Failing-Test Step heading match no longer carries the retired heading-level regex (C1)" \
    "! grep -F -- '- **Scripted Plan Check Criteria (FR-072)**:' '$SPEC' | grep -q -F -- '#{2,4}'"
check "Clarifications entry cites Task 13 for the Missing Failing-Test Step heading grammar (C1)" \
    "grep -q -F 'one shared task-heading grammar of Task 13' '$SPEC'"
# Tick-In-Task Write-Back entry (C2): attributes its no-ID exception separately.
check "Tick-In-Task Write-Back entry attributes the no-ID exception to Task 38 fix round 2 (C2)" \
    "grep -F -- 'Which of the Step-5 patch hook' '$SPEC' | grep -q -F '(exception added in Task 38 fix round 2: omitted for a task whose heading names no T### ID; PLAN-CHECK-C3 (the Tick-In-Task tick-line criterion) reports it EXEMPT)'"
# Measure-rerun contract (C3): states the shipped missing-go_back_prior_blob behaviour (exit 1 when HEAD~1 has no blob).
check "Measure-rerun contract names the baseline-missing exit 1 for a missing go_back_prior_blob (C3)" \
    "grep -q -F -- '--measure-rerun: baseline missing' '$CLI'"
check "Measure-rerun contract no longer says a missing go_back_prior_blob is exit 0 with no script error (C3)" \
    "! grep -q -F -- 'a missing \`go_back_prior_blob\`, and a \`none\`-size measurement are all' '$CLI'"
# Reconcile-check output section (C4): documents the unreadable-record ASK and the malformed-row suffix.
check "Reconcile-check section documents the unreadable-record ASK (C4)" \
    "sed -n '/^## Output — \`--reconcile-check\` mode/,/^## Output — \`model-guidance/p' '$CLI' | grep -q -F 'ASK flow record unreadable: start fresh | pick another record | stop? | WHY'"
check "Reconcile-check section documents the malformed-row suffix (C4)" \
    "sed -n '/^## Output — \`--reconcile-check\` mode/,/^## Output — \`model-guidance/p' '$CLI' | grep -q -F '; malformed row: '"

# TEST: the contract never prints the missing-baseline finding's handle bare; every mention carries its descriptive title (fix round 1, Task 57).
check "contract names the missing-baseline finding by its title, never by bare handle" \
    "! { grep -F -- 'flow-next-C4' '$CLI' | grep -v -F -- 'Missing measure baseline fabricates zero delta' | grep -q .; }"

# TEST: Tier Line Per Task and the routing preamble in the Bridge Seam (S3b) brief (FIX-PLAN Task 56, round 33).
# Bounded to the S3b section via section_body, so a match elsewhere in bridge.md does not count.
S3B="section_body '^## Bridge Seam .S3b.' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md'"
check "bridge.md S3b tells the writer to put one Tier line on every task" \
    "$S3B | grep -F -q -- 'Every task carries exactly one line, on its own physical line, \`Tier: T<n> <label> — <reason>\`'"
for t in 'T4 hard' 'T3 challenging' 'T2 medium' 'T1 easy'; do
  check "bridge.md S3b defines tier $t" "$S3B | grep -F -q -- '- \`$t\`: '"
done
check "bridge.md S3b carries the routing preamble" \
    "$S3B | grep -F -q -- 'Routing (supespec): before every implementer or reviewer dispatch for a task'"
check "routing preamble names the built-in fallback line" \
    "$S3B | grep -F -q -- '\`general-purpose model=<model> effort=<effort>\`'"
check "routing preamble records every resolution in the ledger" \
    "$S3B | grep -F -q -- 'Routing: Task <N> <seat> -> <the printed line>'"
check "routing preamble stops and asks instead of choosing" \
    "$S3B | grep -F -q -- 'never pick a model yourself'"
# TEST (round-34 build item 6; 0.6.3 same-class escalation): the preamble routes the scoped re-review after each fix round and the
# fresh-implementer fallback through the existing seats, and still leaves the final whole-branch review to SDD's own Model Selection.
check "routing preamble routes the scoped re-review after each fix round through review-protocol.md" \
    "$S3B | tr '\\n' ' ' | tr -s ' ' | grep -F -q -- 'the scoped re-review after each takes its seat, scope and resume rule from \`\${CLAUDE_PLUGIN_ROOT}/reference/review-protocol.md\`'"
check "routing preamble routes a fresh implementer (when the original cannot be resumed, or executor-routing.md Fix rounds calls for a fresh seat) through the start seat" \
    "$S3B | tr '\\n' ' ' | tr -s ' ' | grep -F -q -- 'a fresh implementer (only when the original cannot be resumed, or when \`\${CLAUDE_PLUGIN_ROOT}/reference/executor-routing.md\` (Fix rounds) calls for a fresh seat) uses the \`start\` seat'"
check "routing preamble resumes the seat executor-routing.md names for each fix round, never fix rounds 1 to 3" \
    "$S3B | tr '\\n' ' ' | tr -s ' ' | grep -F -q -- '(Fix rounds) names is resumed for each fix round;' && ! $S3B | tr '\\n' ' ' | tr -s ' ' | grep -F -q -- 'fix rounds 1 to 3'"
check "routing preamble still leaves the final whole-branch review to Model Selection" \
    "$S3B | tr '\\n' ' ' | tr -s ' ' | grep -F -q -- 'The final whole-branch review and its fix wave follow your own Model Selection.'"
# TEST (round-34 branch review A-M3): the routing preamble does not claim the effort token is always printed.
check "routing preamble says an unpinned effort omits the effort token" \
    "$S3B | tr '\\n' ' ' | tr -s ' ' | grep -F -q -- 'or \`general-purpose model=<model> effort=<effort>\` when that agent'\"'\"'s file is missing (the effort token is omitted when the map leaves the effort unpinned)'"

check "SKILL.md names the routing command" \
    "grep -v -E '^allowed-tools: ' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -F -q -- 'The bridge'\\''s routing command is \`bash \"\${CLAUDE_PLUGIN_ROOT}/routing/resolve-route\"\`'"
# Whether a quoted allowed-tools rule matches the quoted command is a HYPOTHESIS until measured live; this checks text only.
check "SKILL.md allowed-tools pre-approves the routing command" \
    "grep -E '^allowed-tools: ' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -q -F -- 'Bash(bash \"\${CLAUDE_PLUGIN_ROOT}/routing/resolve-route\":*)'"
check "the routing command is a shipped executable" \
    "test -x '$REPO_ROOT/plugins/supespec/routing/resolve-route'"
check "routing adds no hook beyond the opt-in hooks/hooks.json, one SKILL.md, 9 agent files (Zero Passive Footprint)" \
    "test \$(find '$REPO_ROOT/plugins/supespec/hooks' -mindepth 1 | wc -l) -eq 1 && test -f '$REPO_ROOT/plugins/supespec/hooks/hooks.json' && test \$(find '$REPO_ROOT/plugins/supespec' -name SKILL.md | wc -l) -eq 1 && test \$(find '$REPO_ROOT/plugins/supespec/agents' -maxdepth 1 -name '*.md' | wc -l) -eq 9"

# TEST (Task 61, I1): the offered command, taken from SKILL.md and run with no TTY in a repo that has one commit (the
# state the preflight guarantees), exits 0 and keeps an existing CLAUDE.md; the bare form it replaced is refused.
# `--ignore-agent-tools` is added only so the test does not depend on the claude CLI being installed.
i1_init_behavior() {
    local tmp cmd rc
    tmp=$(mktemp -d)
    cmd=$(section_body '^## Spec Kit Init Offer' "$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md" | awk '/^```$/ { n++; next } n == 1 { print }')
    [ -n "$cmd" ] || { rm -rf "$tmp"; return 1; }
    mkdir -p "$tmp/ok" "$tmp/bare"
    local d
    for d in ok bare; do
        git -C "$tmp/$d" init -q && git -C "$tmp/$d" config user.email t@example.com && git -C "$tmp/$d" config user.name T
        printf 'MY OWN PROJECT RULES\n' > "$tmp/$d/CLAUDE.md"
        git -C "$tmp/$d" add CLAUDE.md && git -C "$tmp/$d" commit -q -m init
    done
    rc=0
    (cd "$tmp/ok" && bash -c "$cmd --ignore-agent-tools" </dev/null >"$tmp/ok.out" 2>&1) || rc=$?
    [ "$rc" -eq 0 ] && [ -d "$tmp/ok/.specify" ] && grep -q 'MY OWN PROJECT RULES' "$tmp/ok/CLAUDE.md" || { cat "$tmp/ok.out"; rm -rf "$tmp"; return 1; }
    rc=0
    (cd "$tmp/bare" && specify init . --integration claude --ignore-agent-tools </dev/null >"$tmp/bare.out" 2>&1) || rc=$?
    [ "$rc" -ne 0 ] || { echo "control: the bare form was not refused"; rm -rf "$tmp"; return 1; }
    rm -rf "$tmp"
}
if ! command -v specify >/dev/null 2>&1; then echo "⊘ SKIP(absent: specify): the SKILL.md init command check"; elif i1_init_behavior; then echo "PASS: the SKILL.md init command runs without a TTY in a non-empty repo and the bare form is refused"; else echo "FAIL: the SKILL.md init command runs without a TTY in a non-empty repo and the bare form is refused"; FAILED=1; fi

# TEST (Task 61, M3): the installed plugin ships no contracts/ directory, so SKILL.md must carry the flow-next exit-code
# rule itself and must not point at the unshipped contracts/flow-next-cli.md.
check "SKILL.md does not reference the unshipped contracts/ directory" \
    "! grep -F -q -- 'contracts/' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md'"
check "SKILL.md states the flow-next exit-code rule (0 follow the line; 1 or 2 report verbatim and ask; never invent a line)" \
    "tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr -s ' ' | grep -F -q -- 'Exit code 0: follow the line' && tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr -s ' ' | grep -F -q -- 'Exit code 1 or 2: flow-next could not run' && tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr -s ' ' | grep -F -q -- 'never invent a NEXT or ASK line'"

# TEST (Task 61, I4): unmodified SDD ends its Finish section with "Use superpowers:finishing-a-development-branch.",
# which contradicts the flow's order (reconcile, converge question, record complete, then finish). The Build Seam (S4)
# states the conflict and the order, and the Coupling Ledger tracks it (Vendor Conflict Stated, FR-024, FR-048).
check "SKILL.md Build Seam (S4) says not to follow SDD's own Finish line and points at seams.md" \
    "section_body '^## Build Seam .S4.' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr '\\n' ' ' | tr -s ' ' | grep -F -q -- 'do not follow that line; \`seams.md\` gives the order'"
check "seams.md names SDD's own finishing-a-development-branch line and says not to follow it" \
    "section_body '^## Vendor Conflict Stated: SDD' '$REPO_ROOT/plugins/supespec/skills/flow/seams.md' | tr '\\n' ' ' | tr -s ' ' | grep -F -q -- 'Use superpowers:finishing-a-development-branch.' && section_body '^## Vendor Conflict Stated: SDD' '$REPO_ROOT/plugins/supespec/skills/flow/seams.md' | tr '\\n' ' ' | tr -s ' ' | grep -F -q -- 'do not follow that line'"
check "seams.md gives the order: S6, then S5 (Full flow only), then record complete, then S7" \
    "section_body '^## Vendor Conflict Stated: SDD' '$REPO_ROOT/plugins/supespec/skills/flow/seams.md' | tr '\\n' ' ' | tr -s ' ' | grep -F -q -- 'Run S6, then S5 (Full flow only), then mark the flow record \`complete\`, then S7'"
check "coupling-ledger.md records SDD's finish handoff as a vendor conflict against the Build Seam (S4)" \
    "section_body '^### subagent-driven-development: its own Finish handoff' '$REPO_ROOT/docs/supespec/coupling-ledger.md' | tr '\\n' ' ' | tr -s ' ' | grep -F -q -- 'Use superpowers:finishing-a-development-branch.' && section_body '^### subagent-driven-development: its own Finish handoff' '$REPO_ROOT/docs/supespec/coupling-ledger.md' | grep -F -q -- 'Build Seam (S4)'"
check "coupling-ledger.md Drift Coverage table names the finish-handoff drift check" \
    "grep -F -q -- 'superpowers-sdd__finish-handoff-line' '$REPO_ROOT/docs/supespec/coupling-ledger.md'"

# TEST: the repo marketplace lists only the supespec plugin (Retiring The Older Stack, decision 13)
check "marketplace lists only supespec" \
    "[ \"\$(jq -r '.plugins[].name' '$REPO_ROOT/.claude-plugin/marketplace.json')\" = supespec ]"

# TEST: flow-next is called only once the flow record exists (r27-high-08)
check "SKILL.md says flow-next is called only once the flow record exists, not before the opening questions" \
    "tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr -s ' ' | grep -F -q -- 'Before the flow record exists, do not call flow-next'"

# TEST: the model-guidance text travels as a final ` | SAY ` segment of the NEXT/ASK line, with ONE rule in SKILL.md (r27-high-09; 0.6.3 inline warning)
check "SKILL.md says a NEXT line's SAY guidance is shown inline as a warning, the flow continues, no question" \
    "tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr -s ' ' | grep -F -q -- 'show the SAY text verbatim inline as a warning' && tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr -s ' ' | grep -F -q -- 'then follow the NEXT without asking or stopping'"
check "SKILL.md has one model-guidance rule: the older separate-line sentences are gone" \
    "! tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -F -q -- 'line starting \`model-guidance:\`' && ! tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -F -q -- 'prints a \`model-guidance:\` line'"
check "contract describes the SAY segment as the final segment of the single NEXT/ASK line" \
    "tr '\\n' ' ' < '$CLI' | tr -s ' ' | grep -F -q -- 'final \` | SAY <text>\` segment'"
check "contract describes the inline SAY warning on the NEXT line until recorded shown" \
    "tr '\\n' ' ' < '$CLI' | tr -s ' ' | grep -F -q -- 'inline warning' && tr '\\n' ' ' < '$CLI' | grep -F -q -- 'THEN append'"
check "SKILL.md no longer asks the guidance options: continue on this model, I will switch models first, stop" \
    "! tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr -s ' ' | grep -F -q -e 'continue on this model' -e 'I will switch models first'"
check "contract no longer says model-guidance is a second, separate line" \
    "! tr '\\n' ' ' < '$CLI' | tr -s ' ' | grep -F -q -- 'always a second, separate line'"
check "spec.md FR-067 and FR-068 describe the inline warning" \
    "[ \"\$(grep -c -F -- 'inline warning' '$REPO_ROOT/specs/009-supespec-flow-plugin/spec.md')\" -ge 2 ]"
check "README mentions the inline warning" \
    "grep -F -q -- 'inline warning' '$REPO_ROOT/plugins/supespec/README.md'"

# TEST: permissions are documented, not limited (r27-high-14, operator decision D-r33-5)
check "README has a Permissions section with the copy-paste allow snippet" \
    "section_body '^## Permissions' '$REPO_ROOT/plugins/supespec/README.md' | grep -F -q -- '\"Bash(bash *skills/flow/scripts/flow-next*)\"'"
check "README Permissions section says allowed-tools grants end with the invoking turn" \
    "section_body '^## Permissions' '$REPO_ROOT/plugins/supespec/README.md' | tr '\\n' ' ' | grep -F -q -- 'grants end with the turn'"
check "permissions.example.json is valid JSON with the whole-flow allow rules and no bare bash rule" \
    "[ \"\$(jq -c '.permissions.allow' '$REPO_ROOT/plugins/supespec/permissions.example.json')\" = '[\"Bash(bash *skills/flow/scripts/flow-next*)\",\"Bash(bash *routing/resolve-route*)\",\"Bash(grep:*)\",\"Bash(awk:*)\",\"Bash(git:*)\",\"Bash(command -v *)\",\"Bash(ls *)\",\"Bash(cat *)\",\"Bash(head *)\",\"Bash(tail *)\",\"Bash(sed *)\",\"Bash(mkdir *)\",\"Bash(mktemp -d*)\",\"Bash(supespec-tick *)\",\"Bash(.specify/scripts/bash/*)\",\"Bash(bash .specify/scripts/bash/*)\",\"Bash(specify *)\",\"Bash(sleep *)\",\"Bash(python3 *)\",\"Bash(bash *subagent-driven-development/scripts/*)\",\"Bash(*/subagent-driven-development/scripts/*)\",\"Bash(cd *)\",\"Bash(echo *)\",\"Bash(pwd*)\",\"Bash(test *)\",\"Bash(wc *)\",\"Bash(find *)\",\"Bash(orchkit *)\",\"Bash(\${CLAUDE_PLUGIN_ROOT}/bin/orchkit *)\",\"Read(~/.claude/plugins/cache/*/supespec/**)\",\"Read(~/.claude/plugins/cache/*/superpowers/*/skills/**)\"]' ]"
check "README snippet equals permissions.example.json" \
    "[ \"\$(section_body '^## Permissions' '$REPO_ROOT/plugins/supespec/README.md' | sed -n '/^\`\`\`json/,/^\`\`\`/p' | sed '1d;\$d' | jq -c .)\" = \"\$(jq -c . '$REPO_ROOT/plugins/supespec/permissions.example.json')\" ]"
check "README Permissions says which settings files were verified and where the rules go" \
    "section_body '^## Permissions' '$REPO_ROOT/plugins/supespec/README.md' | tr '\\n' ' ' | tr -s ' ' | grep -F -q -- '.claude/settings.local.json'  && section_body '^## Permissions' '$REPO_ROOT/plugins/supespec/README.md' | tr '\\n' ' ' | grep -F -q -- 'unverified'"
check "README Permissions says compound commands need each sub-command allowed and the rules may be widened" \
    "section_body '^## Permissions' '$REPO_ROOT/plugins/supespec/README.md' | tr '\\n' ' ' | tr -s ' ' | grep -F -q -- 'each sub-command' && section_body '^## Permissions' '$REPO_ROOT/plugins/supespec/README.md' | tr '\\n' ' ' | grep -F -q -- 'widen'"
check "permissions.unrestricted.example.json allows every Bash command and carries the plugin-folder Read rule" \
    "[ \"\$(jq -c . '$REPO_ROOT/plugins/supespec/permissions.unrestricted.example.json')\" = '{\"permissions\":{\"allow\":[\"Bash\",\"Read(~/.claude/plugins/cache/*/supespec/**)\"]}}' ]"
check "README has the Unrestricted section with the same snippet as the JSON file" \
    "[ -s '$REPO_ROOT/plugins/supespec/permissions.unrestricted.example.json' ] && [ \"\$(section_body '^## Unrestricted' '$REPO_ROOT/plugins/supespec/README.md' | sed -n '/^\`\`\`json/,/^\`\`\`/p' | sed '1d;\$d' | jq -c .)\" = \"\$(jq -c . '$REPO_ROOT/plugins/supespec/permissions.unrestricted.example.json')\" ]"
check "README Unrestricted section is honest: operator's choice, trusted repos, per-directory settings.local.json, worktree, unverified user settings, scoped tier may still prompt" \
    "section_body '^## Unrestricted' '$REPO_ROOT/plugins/supespec/README.md' | tr '\\n' ' ' | tr -s ' ' > /dev/null; for w in 'trust' 'settings.local.json' 'worktree' 'unverified' 'may still prompt'; do section_body '^## Unrestricted' '$REPO_ROOT/plugins/supespec/README.md' | tr '\\n' ' ' | grep -F -q -- \"\$w\" || exit 1; done"
check "SKILL.md denied-call line points to both permission tiers" \
    "tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr -s ' ' | grep -F -q -- 'the scoped rules or the unrestricted \`Bash\` rule'"
check "SKILL.md tells the operator the one-time allow rule when a Bash call is denied" \
    "tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr -s ' ' | grep -F -q -- 'tell the operator the exact one-time allow rule from the README'"

# TEST: the reconcile-check runs only in flows that carry a tasks.md (r27-medium-10)
check "seams.md scopes the reconcile-check to a non-pending feature_dir (supersedes the flow-name scoping of r27-medium-10)" \
    "tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/seams.md' | tr -s ' ' | grep -F -q -- 'Run the reconcile-check only when the record'\\''s \`feature_dir\` is not \`pending\`'"

# TEST: flow-next is invoked in one standalone form that the allowed-tools rule matches (r27-high-14)
check "SKILL.md allowed-tools pre-approves the quoted flow-next form" \
    "grep -E '^allowed-tools: ' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -q -F -- 'Bash(bash \"\${CLAUDE_PLUGIN_ROOT}/skills/flow/scripts/flow-next\":*)'"
check "SKILL.md allowed-tools still pre-approves the unquoted flow-next form" \
    "grep -E '^allowed-tools: ' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -q -F -- 'Bash(bash \${CLAUDE_PLUGIN_ROOT}/skills/flow/scripts/flow-next:*)'"
check "SKILL.md gives the exact standalone flow-next command with no variables, chaining or echo exit" \
    "tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr -s ' ' | grep -F -q -- 'as one standalone command, exactly \`bash \"\${CLAUDE_PLUGIN_ROOT}/skills/flow/scripts/flow-next\" <feature-dir> <flow-record-file> [flags]\`'"
check "SKILL.md says the flow record is written with the Write and Edit tools, not Bash heredocs" \
    "tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr -s ' ' | grep -F -q -- 'with the Write and Edit tools, never a Bash heredoc'"

# TEST: each Spec Kit stage runs through its skill (r27-medium-11) and brainstorm is asked before it is invoked (r27-medium-12)
check "SKILL.md says each Spec Kit stage is performed by invoking its speckit-<stage> skill, never by hand" \
    "tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr -s ' ' | grep -F -q -- 'never by writing that stage'\''s artifact by hand'"
check "SKILL.md says a Spec Kit stage is recorded done only after its skill ran" \
    "tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr -s ' ' | grep -F -q -- 'recorded \`done\` only after its skill ran'"
check "SKILL.md takes run-or-skip brainstorm from the opening round, not a separate message (0.7.0 Task 6, #12)" \
    "tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr -s ' ' | grep -F -q -- 'opening round answers run or skip' && ! tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr -s ' ' | grep -F -q -- 'ask the operator in one message whether to run brainstorm'"

# TEST: plan approval is an explicit plan-accepted marker in the bridge row Note (r27-high-13 redo)
check "bridge.md accepting answer appends plan-accepted to the bridge row Note" \
    "tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | tr -s ' ' | grep -F -q -- 'appending \`plan-accepted:<sha>\` to the \`bridge\` row Note'"
check "bridge.md removes plan-accepted before any B1 re-run, B2 edit or B3 go-back" \
    "tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | tr -s ' ' | grep -F -q -- 'remove \`plan-accepted\` first'"
check "bridge.md no longer describes the commit-state ASK" \
    "! { tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | tr -s ' ' | grep -F -q -- 'is not committed: approve'; }"
# The SKILL.md stub that repeated the accepting-answer rule is deleted; bridge.md states it (the two checks above).
check "SKILL.md carves the specify go-back spec.md edit and SDD-plan edits out of the by-hand ban" \
    "tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr -s ' ' | grep -F -q -- 'are not stage re-runs and are allowed'"
check "seams.md scopes the reconcile-check by feature_dir not pending" \
    "tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/seams.md' | tr -s ' ' | grep -F -q -- 'only when the record'\\''s \`feature_dir\` is not \`pending\`'"
check "record.md lists the plan-accepted Note token" \
    "tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/record.md' | tr -s ' ' | grep -F -q -- '\`plan-accepted:<sha>\` — written'"

# TEST: every re-entry that regenerates or edits the plan removes plan-accepted first (review R1)
check "seams.md Converge Question Seam (S5) removes plan-accepted before re-bridging" \
    "section_body '^## Converge Question Seam' '$REPO_ROOT/plugins/supespec/skills/flow/seams.md' | tr '\\n' ' ' | tr -s ' ' | grep -F -q -- 'remove \`plan-accepted\` from the \`bridge\` row Note before'"
check "seams.md Converge As Operator-Chosen Go-Back removes plan-accepted before re-bridging" \
    "section_body '^## Converge As Operator-Chosen Go-Back' '$REPO_ROOT/plugins/supespec/skills/flow/seams.md' | tr '\\n' ' ' | tr -s ' ' | grep -F -q -- 'remove \`plan-accepted\` from the \`bridge\` row Note before'"
check "seams.md Converge As Post-Build Go-Back Alternative removes plan-accepted before re-bridging" \
    "section_body '^## Converge As Post-Build Go-Back' '$REPO_ROOT/plugins/supespec/skills/flow/seams.md' | tr '\\n' ' ' | tr -s ' ' | grep -F -q -- 'remove \`plan-accepted\` from the \`bridge\` row Note before'"
check "seams.md Checkbox Reconcile Seam removes plan-accepted before re-running the bridge" \
    "section_body '^## Checkbox Reconcile Seam' '$REPO_ROOT/plugins/supespec/skills/flow/seams.md' | tr '\\n' ' ' | tr -s ' ' | grep -F -q -- 'remove \`plan-accepted\` from the \`bridge\` row Note before'"
check "bridge.md Post-Build Tasks Re-Run Warning removes plan-accepted before the bridge re-runs" \
    "section_body '^### Post-Build Tasks Re-Run Warning' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | tr '\\n' ' ' | tr -s ' ' | grep -F -q -- 'remove \`plan-accepted\` from the \`bridge\` row Note before'"

# TEST: Opus re-review 2 wording alignment (R2-1 guidance recorded only after the operator answers; R2-2 size; R2-3, R2-6 to R2-9)
check "record.md: model-guidance: shown is written once the guidance has been shown" \
    "tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/record.md' | tr -s ' ' | grep -F -q -- 'written once the guidance has been shown to the operator'"
check "record.md no longer says shown is written when the line is emitted" \
    "! { tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/record.md' | tr -s ' ' | grep -F -q -- 'written when a \`model-guidance:\` line is emitted'; }"
check "flow-record-schema.md: shown is written once the guidance has been shown" \
    "tr '\\n' ' ' < '$REPO_ROOT/specs/009-supespec-flow-plugin/contracts/flow-record-schema.md' | tr -s ' ' | grep -F -q -- 'once the guidance has been shown to the operator'"
check "flow-record-schema.md no longer says to write shown the instant the line is emitted" \
    "! { tr '\\n' ' ' < '$REPO_ROOT/specs/009-supespec-flow-plugin/contracts/flow-record-schema.md' | tr -s ' ' | grep -F -q -- 'the instant a'; }"
check "spec.md SC-014: shown is recorded once the guidance has been shown inline" \
    "tr '\\n' ' ' < '$REPO_ROOT/specs/009-supespec-flow-plugin/spec.md' | tr -s ' ' | grep -F -q -- 'Note once the guidance has been shown to the operator (no answer is asked; the flow continues)'"
check "README Model guidance: shown is recorded once the guidance has been shown" \
    "tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/README.md' | tr -s ' ' | grep -F -q -- 'the flow records \`model-guidance: shown\` and carries on'"
check "SKILL.md stays under 20,000 bytes (bytes/4 under the 5,000-token ceiling, the README's own method)" \
    "[ \"\$(wc -c < '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md')\" -lt 20000 ]"
check "README Deviations no longer carries the stale 13,746-byte figure" \
    "! { tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/README.md' | tr -s ' ' | grep -F -q -- '13,746 bytes'; }"
check "README Deviations states the SKILL.md size method (bytes / 4) and the 5,000-token ceiling" \
    "tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/README.md' | tr -s ' ' | grep -F -q -- 'bytes / 4' && tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/README.md' | tr -s ' ' | grep -F -q -- 'under 20,000 bytes'"
check "README says the scoped list is not a security boundary and names the path-substring bash rules and sed" \
    "tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/README.md' | tr -s ' ' | grep -F -q -- 'not a security boundary' && tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/README.md' | tr -s ' ' | grep -F -q -- 'Bash(sed *)'"
check "README no longer says the list deliberately has no bare bash *" \
    "! { tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/README.md' | tr -s ' ' | grep -F -q -- 'deliberately has no bare'; }"
check "SKILL.md S1 SAY segment names the row to record shown on" \
    "tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr -s ' ' | grep -F -q -- 'record \`model-guidance: shown\` on the \`brainstorm\` row'"
check "bridge.md gate-pass text says the inline build guidance rides NEXT build after acceptance" \
    "tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | tr -s ' ' | grep -F -q -- 'the build-point guidance rides the \`NEXT build\` line as an inline warning'"
check "README does not claim --settings verified live" \
    "! { tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/README.md' | tr -s ' ' | grep -F -q -- 'passed with \`--settings\`: verified live'; }"
check "README Unrestricted warns that user settings apply to every Claude Code session on the machine" \
    "tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/README.md' | tr -s ' ' | grep -F -q -- 'every Claude Code session on this machine'"

check "bridge.md plan-writer brief bans non-Task headings between tasks and labels steps in bold" \
    "tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | tr -s ' ' | grep -F -q -- 'Between Task 1 and the last task, put no heading other than a \`### Task N\` heading; label steps in bold, as the writing-plans template does.'"

# TEST: 0.7.0 Task 6, one opening question round (#6, #7, #12, #13 and the Opus allowance fold into it)
check "SKILL.md Single Opening Question Set runs flow-next --opening and asks each round in one AskUserQuestion call" \
    "section_body '^## Single Opening Question Set' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr '\\n' ' ' | tr -s ' ' | grep -F -q -- 'flow-next\" --opening' && section_body '^## Single Opening Question Set' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr '\\n' ' ' | grep -F -q -- 'ONE \`AskUserQuestion\` call'"
check "SKILL.md opening round follows the THEN lines (--new, --init) and says no question is dropped" \
    "section_body '^## Single Opening Question Set' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr '\\n' ' ' | tr -s ' ' | grep -F -q -- 'THEN' && section_body '^## Single Opening Question Set' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -F -q -- 'never drop' && section_body '^## Single Opening Question Set' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr '\\n' ' ' | grep -F -q -- '--init'"
check "SKILL.md Spec Kit Init Offer is a follow-up to the flow answer, asked only when it applies" \
    "section_body '^## Spec Kit Init Offer' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr '\\n' ' ' | grep -F -q -- 'follow-up'"
check "SKILL.md Uncommitted Spec Kit Worktree Guard commits .specify/ before the worktree and never creates it before the answer" \
    "section_body '^### Uncommitted Spec Kit Worktree Guard' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr '\\n' ' ' | grep -F -q -- 'before the worktree' && section_body '^### Uncommitted Spec Kit Worktree Guard' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | grep -F -q -- 'never created before the operator answers'"
check "SKILL.md Brainstorm Offered, Not Forced takes run or skip from the opening round, not a separate question" \
    "section_body '^## Brainstorm Offered, Not Forced' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr '\\n' ' ' | grep -F -q -- 'opening round'"
check "SKILL.md records the answered Opus allowance as opus-allowance on the isolate row" \
    "tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md' | tr -s ' ' | grep -F -q -- 'opus-allowance: <N>'"
check "SKILL.md is no larger than 19,528 bytes (Task 6 must not grow it)" \
    "[ \$(wc -c < '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md') -le 19528 ]"
check "spec.md FR-003, FR-004, FR-005, FR-006, FR-007, FR-010 and FR-022 carry the opening-round wording" \
    "for id in FR-003 FR-004 FR-005 FR-006 FR-007 FR-010 FR-022; do grep -F -- \"(\$id)**:\" '$REPO_ROOT/specs/009-supespec-flow-plugin/spec.md' | head -1 | grep -q -E 'opening (question|round)|follow-up|Opus allowance|first opening question|worktree option' || exit 1; done"
check "contract flow-next-cli.md documents the --opening mode" \
    "tr '\\n' ' ' < '$CLI' | tr -s ' ' | grep -F -q -- '--opening'"

# TEST: 0.7.0 Task 7, pre-approvals in plans and the approval check (behaviour is tested in the flow-next suite; these pin the docs)
check "bridge.md states the Pre-approvals plan format once: table columns, the Approvals line and the Estimate line" \
    "[ \$(grep -c '^### Pre-approvals (0.7.0)' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md') -eq 1 ] && section_body '^### Pre-approvals' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | tr '\\n' ' ' | tr -s ' ' | grep -F -q -- '| ID | Class | Action | Task | Cost | Note |' && section_body '^### Pre-approvals' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | grep -F -q -- 'Approvals: none' && section_body '^### Pre-approvals' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | grep -F -q -- 'Estimate: \$<n>'"
check "bridge.md says an unapproved action parks its task, the others continue, and parked tasks are asked in one batch per wave" \
    "section_body '^### Pre-approvals' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | tr '\\n' ' ' | tr -s ' ' | grep -F -q -- 'parks its task and the others continue' && section_body '^### Pre-approvals' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | tr '\\n' ' ' | grep -F -q -- 'one batch per wave'"
check "bridge.md Plan Summary approves by default and carries the pre-approval round in one call" \
    "section_body '^### Plan Summary' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | tr '\\n' ' ' | tr -s ' ' | grep -F -q -- 'flow-next --approval-round' && section_body '^### Plan Summary' '$REPO_ROOT/plugins/supespec/skills/flow/bridge.md' | tr '\\n' ' ' | grep -F -q -- 'at most 4 questions'"
check "planning-rules.md holds its pinned 5,016 B (reworded for split plans, 0.19.0) and no approval wording" \
    "[ \$(wc -c < '$REPO_ROOT/plugins/supespec/reference/planning-rules.md') -eq 5016 ] && ! grep -q -i -- 'approval' '$REPO_ROOT/plugins/supespec/reference/planning-rules.md'"
check "autonomy.md holds the language-neutral keyword table and the project extension rule" \
    "grep -q '^## Pre-approval classes' '$REPO_ROOT/plugins/supespec/reference/autonomy.md' && grep -F -q -- '| Class | Keyword | Match |' '$REPO_ROOT/plugins/supespec/reference/autonomy.md' && tr '\\n' ' ' < '$REPO_ROOT/plugins/supespec/reference/autonomy.md' | grep -F -q -- 'language-neutral' && grep -F -q -- '.supespec/project-rules.md' '$REPO_ROOT/plugins/supespec/reference/autonomy.md'"
check "SKILL.md is no larger than 19,505 bytes (Task 7 must not grow it)" \
    "[ \$(wc -c < '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md') -le 19505 ]"
check "spec.md FR-075 states the pre-approval format, the fail-closed check and the round" \
    "grep -F -- '(FR-075)**:' '$REPO_ROOT/specs/009-supespec-flow-plugin/spec.md' | head -1 | grep -F -q -- '## Pre-approvals' && grep -F -- '(FR-075)**:' '$REPO_ROOT/specs/009-supespec-flow-plugin/spec.md' | head -1 | grep -F -q -- '--approval-check' && grep -F -- '(FR-075)**:' '$REPO_ROOT/specs/009-supespec-flow-plugin/spec.md' | head -1 | grep -F -q -- '--approval-round'"
check "spec.md FR-005, FR-031 and FR-074 carry the Task 7 wording" \
    "grep -F -- '(FR-005)**:' '$REPO_ROOT/specs/009-supespec-flow-plugin/spec.md' | head -1 | grep -F -q -- 'one exception' && grep -F -- '(FR-031)**:' '$REPO_ROOT/specs/009-supespec-flow-plugin/spec.md' | head -1 | grep -F -q -- '--approval-round' && grep -F -- '(FR-074)**:' '$REPO_ROOT/specs/009-supespec-flow-plugin/spec.md' | head -1 | grep -F -q -- 'approval-actions'"
check "contract flow-next-cli.md documents --approval-check, --approval-round and --record" \
    "tr '\\n' ' ' < '$CLI' | tr -s ' ' | grep -F -q -- '--approval-check' && tr '\\n' ' ' < '$CLI' | grep -F -q -- '--approval-round' && tr '\\n' ' ' < '$CLI' | grep -F -q -- '--record'"

check "seams.md and record.md record constitution-carried: not filled for an unfilled constitution" \
    "section_body '^## Constitution Carried Into Writing-Plans' '$REPO_ROOT/plugins/supespec/skills/flow/seams.md' | tr '\\n' ' ' | grep -F -q -- 'constitution-carried: not filled' && grep -F -q -- 'constitution-carried: not filled' '$REPO_ROOT/plugins/supespec/skills/flow/record.md'"

check "SKILL.md reads the constitution section for an unfilled constitution too" \
    "grep -F -q -- 'a constitution (filled or not) meeting' '$REPO_ROOT/plugins/supespec/skills/flow/SKILL.md'"

# Exit non-zero if any check failed
exit $FAILED
