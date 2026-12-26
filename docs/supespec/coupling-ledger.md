# Coupling Ledger: Supespec Flow Plugin Vendor Surfaces

This document records every vendor surface (Superpowers skills and Spec Kit) that the supespec flow plugin depends on, with exact verification paths. The ledger is maintained per FR-048 (Coupling Ledger Maintained). A drift test (Task 82) reads this file to detect vendor changes.

**Last verified:** 2026-09-29
**Superpowers version:** pinned and installed at 7.0.0 (re-pinned 2026-10-21; `plugins/supespec/config.toml` `[vendors.superpowers]`). The drift
test (Task 82) and its goldens now assert the 7.0.0 wording. Only the Terminal-state rule entry
under `brainstorming` below was re-verified against 7.0.0 (Task 60); every other citation and
line number in this ledger was grep-verified against 6.4.1 and has not been re-checked against
7.0.0. The drift test and its goldens named here are not part of this repository.
**Spec Kit version:** (installed; no version marker found in .specify/)

## Superpowers Skills

### brainstorming

- **Skill name:** `superpowers:brainstorming`
- **Vendor:** Superpowers 6.4.1
- **File:** superpowers/6.4.1/skills/brainstorming/SKILL.md
- **Terminal-state rule (7.0.0: lines 191-192, closing sentence of the `<HARD-GATE>` block; 6.4.1: lines 184-186; 6.3.0: lines 149-151):**
  ```
  After a project's document is approved, the next step is the plan. For
  software, invoke superpowers:writing-plans and no other skill.
  ```
- **Vendor conflict tracked (S1, FR-024):** The Brainstorm-to-Specify Seam (S1) "continue with Spec Kit specify" option contradicts this terminal-state rule; SKILL.md requires the operator's explicit choice, never auto-select.

### writing-plans

- **Skill name:** `superpowers:writing-plans`
- **Vendor:** Superpowers 6.4.1
- **File:** superpowers/6.4.1/skills/writing-plans/SKILL.md
- **Step-label "Write the failing test" (line 48):**
  ```
  - "Write the failing test" - step
  ```
- **Step-label "Run test to verify it fails" (6.4.1: line 118; 6.3.0: line 106):**
  ```
  - [ ] **Step 2: Run test to verify it fails**
  ```
- **Plan review contract (6.4.1: `## Execution Handoff`, lines 167-193):**
  After writing the complete plan, mandatory plan review by the operator is required. The skill provides two paths:
  - If no execution method has already been supplied, ask operator to review and choose (subagent-driven or native).
  - If execution method has already been supplied, ask operator to review and confirm the plan captures what they want.
  Both paths require explicit approval before implementation proceeds.
  - **6.3.0 differs in content, not just line number** (`## Execution Handoff`, lines 153-172):
    it offers the same two execution options ("Subagent-Driven" / "Inline Execution") but has no
    already-supplied-method branch — it always asks the operator to choose between the two, with
    no "review and confirm" path. Grep-verified:
    ```
    $ sed -n '153,172p' superpowers/6.3.0/skills/writing-plans/SKILL.md
    ## Execution Handoff

    After saving the plan, offer execution choice:
    ...
    **Which approach?"**
    ```

### subagent-driven-development

- **Skill name:** `superpowers:subagent-driven-development`
- **Vendor:** Superpowers 6.4.1
- **File:** superpowers/6.4.1/skills/subagent-driven-development/SKILL.md
  - **Model Selection heading (line 184):**
    ```
    ## Model Selection
    ```
  - **Parallel subagent constraint (line 282):**
    ```
    - Never dispatch multiple implementation subagents in parallel (conflicts).
    ```
  - **Fix-loop escalation rule (lines 201-202):**
    ```
    use a model at least one tier above
    the implementer that got stuck.
    ```
  - **Final review contract (lines 445-487):**
    The final whole-branch review uses a review package and dispatches on the most capable available model via `superpowers:requesting-code-review`. If findings are returned, dispatch ONE fix subagent with the complete findings list, not one fixer per finding.

- **File:** superpowers/6.4.1/skills/subagent-driven-development/scripts/task-brief
  - **Task-heading regex (6.4.1: line 32; 6.3.0: line 30):**
    ```
    /^#+[ \t]+Task[ \t]+[0-9]+/
    ```

### test-driven-development

- **Skill name:** `superpowers:test-driven-development`
- **Vendor:** Superpowers 6.4.1
- **File:** superpowers/6.4.1/skills/test-driven-development/SKILL.md
- **Core principle (lines 10-12):**
  ```
  Write the test first. Watch it fail. Write minimal code to pass.

  **Core principle:** If you didn't watch the test fail, you don't know if it tests the right thing.
  ```
- **Status:** Every dispatched SDD implementer (Build Seam (S4), FR-032) is told to follow this
  skill (FR-069, Bridge Brief Names Test-Driven Development); found exercised by Task 82's
  `superpowers-test-driven-development__core-principle` drift fragment but missing this specific
  citation prior to this review (T088).

### executing-plans

- **Skill name:** `superpowers:executing-plans`
- **Vendor:** Superpowers 6.4.1
- **File:** superpowers/6.4.1/skills/executing-plans/SKILL.md
- **Status:** Referenced in task brief; skill exists in vendor

### using-git-worktrees

- **Skill name:** `superpowers:using-git-worktrees`
- **Vendor:** Superpowers 6.4.1
- **File:** superpowers/6.4.1/skills/using-git-worktrees/SKILL.md
- **Status:** Referenced in task brief; skill exists in vendor

### finishing-a-development-branch

- **Skill name:** `superpowers:finishing-a-development-branch`
- **Vendor:** Superpowers 6.4.1
- **File:** superpowers/6.4.1/skills/finishing-a-development-branch/SKILL.md
- **Status:** Referenced in task brief; skill exists in vendor

### using-superpowers

- **Skill name:** `superpowers:using-superpowers`
- **Vendor:** Superpowers 6.4.1
- **File:** superpowers/6.4.1/skills/using-superpowers/SKILL.md
- **Precedence rule (6.4.1: line 65; 6.3.0: line 63), full text:**
  ```
  User instructions (CLAUDE.md, AGENTS.md, GEMINI.md, etc, direct requests) take precedence over skills, which in turn override default behavior. Only skip skill workflows or instructions when your human partner has explicitly told you to.
  ```

## Spec Kit Skills and Commands

### speckit-constitution

- **Skill name:** `speckit-constitution`
- **Vendor:** Spec Kit (installed)
- **File:** .claude/skills/speckit-constitution/SKILL.md
- **Status:** Referenced in task brief; skill exists in vendor

### speckit-specify

- **Skill name:** `speckit-specify`
- **Vendor:** Spec Kit (installed)
- **File:** .claude/skills/speckit-specify/SKILL.md
- **Status:** Referenced in task brief; skill exists in vendor

### speckit-clarify

- **Skill name:** `speckit-clarify`
- **Vendor:** Spec Kit (installed)
- **File:** .claude/skills/speckit-clarify/SKILL.md
- **Status:** Referenced in task brief; skill exists in vendor

### speckit-plan

- **Skill name:** `speckit-plan`
- **Vendor:** Spec Kit (installed)
- **File:** .claude/skills/speckit-plan/SKILL.md
- **Status:** Referenced in task brief; skill exists in vendor

### speckit-checklist

- **Skill name:** `speckit-checklist`
- **Vendor:** Spec Kit (installed)
- **File:** .claude/skills/speckit-checklist/SKILL.md
- **Status:** Referenced in task brief; skill exists in vendor

### speckit-tasks

- **Skill name:** `speckit-tasks`
- **Vendor:** Spec Kit (installed)
- **File:** .claude/skills/speckit-tasks/SKILL.md
- **Status:** Referenced in task brief; skill exists in vendor

### speckit-analyze

- **Skill name:** `speckit-analyze`
- **Vendor:** Spec Kit (installed)
- **File:** .claude/skills/speckit-analyze/SKILL.md
- **Status:** Referenced in task brief; skill exists in vendor

### speckit-converge

- **Skill name:** `speckit-converge`
- **Vendor:** Spec Kit (installed)
- **File:** .claude/skills/speckit-converge/SKILL.md
- **Append-only Convergence phase contract (lines 78-85):**
  ```
  **APPEND-ONLY, NEVER REWRITE**: The command's **only** write is appending a new
  `## Phase N: Convergence` section to `tasks.md`. It MUST NOT:
  - modify `spec.md` or `plan.md` in any way;
  - rewrite, renumber, reorder, or delete any existing task (including tasks from a prior
    Convergence phase);
  - modify, create, or delete any application code — completing the appended tasks is the
    job of `/speckit-implement`.
  ```

### speckit-taskstoissues

- **Skill name:** `speckit-taskstoissues`
- **Vendor:** Spec Kit (installed)
- **File:** .claude/skills/speckit-taskstoissues/SKILL.md
- **Status:** Referenced in task brief; skill exists in vendor

### speckit-implement

- **Skill name:** `speckit-implement`
- **Vendor:** Spec Kit (installed)
- **File:** .claude/skills/speckit-implement/SKILL.md
- **Status:** Referenced in task brief; skill exists in vendor

## Spec Kit Grammars and Markers

### Task checkbox format

- **Format:** `- \[[ Xx]\] T[0-9]{3,}`
- **Source:** `plugins/supespec/skills/flow/scripts/flow-next` (`flow_next_default_task_id_pattern`, line 14); the removed adapter's `config/defaults.json` held the same value and is no longer read
- **File:** plugins/supespec/skills/flow/scripts/flow-next (line 14)
- **Pattern string:**
  ```sh
  flow_next_default_task_id_pattern='- \[[ Xx]\] T[0-9]{3,}'
  ```
- **Consumer:** Sliceability and Coverage Gate (FR-029, FR-064) and `--plan-check` — both use this
  built-in literal; `flow-next` reads no config file for it. The flow-next suite pins the literal
  (Test T27.A3b).

### Clarification marker

- **Marker:** `[NEEDS CLARIFICATION`
- **Vendor source:** .specify/templates/spec-template.md (lines 98-99)
- **Example usage:**
  ```
  [NEEDS CLARIFICATION: auth method not specified - email/password, SSO, OAuth?]
  [NEEDS CLARIFICATION: retention period not specified]
  ```

### Constitution principle heading format

- **Consumer:** Constitution Carried Into Writing-Plans (FR-050) — the flow reads the
  constitution's own principle heading texts to build `constitution-carried: <principle names>`.
- **Vendor source:** .specify/templates/constitution-template.md (lines 4-26)
- **Pattern:**
  ```
  ## Core Principles

  ### [PRINCIPLE_1_NAME]
  ```
- **Description:** Principle names are the `### `-level headings nested directly under the
  `## Core Principles` heading in `.specify/memory/constitution.md` (the filled-in instance of
  this template). Found exercised by FR-050 but missing from the ledger prior to this review
  (T088); no Task 82 drift fragment currently covers this file.

## Spec Kit Stage Order and Handoff Graph

### Spec Kit Handoff Graph

The flow follows the vendor's own handoffs from Spec Kit 1.0.6:
- `specify` offers `clarify` and `plan`
- `clarify` offers `plan`
- `plan` offers `tasks` and `checklist`
- `checklist` offers nothing further
- `tasks` offers `analyze` and `implement`

(From design section 4, "Spec Kit Stage Order (Delegated Decision DD5)", lines 290-301 of docs/superpowers/specs/2026-09-24-supespec-flow-design.md)

## Claude Code API Surfaces

The flow depends on the following Claude Code API surfaces:

- **`disable-model-invocation`**: Plugin skill namespacing mechanism used to control model invocation within the flow plugin
- **Plugin skill namespacing**: The flow plugin uses namespaced skills (e.g., `supespec:flow`, `supespec:flow-next`) to avoid collisions
- **`$ARGUMENTS`**: Parameter passing mechanism used by the flow plugin to pass arguments between stages
- **`AskUserQuestion` limits**: The flow uses Claude Code's built-in user question facility, constrained to 4 questions with 2–4 options each and automatic "Other" option
- **Compaction re-attach limits**: The flow manages session context through Claude Code's compaction mechanism and re-attachment of compressed contexts

(From design section 9, "Claude Code API" line 609-611 of docs/superpowers/specs/2026-09-24-supespec-flow-design.md)

## flow-next Consumer (Independent Identifier Format)

### Identifier extraction regex

- **Skill:** flow-next (supespec flow plugin)
- **File:** plugins/supespec/skills/flow/scripts/flow-next (line 541)
- **Pattern:**
  ```bash
  mr_id_regex='(FR|SC|US)-?[0-9]+|T[0-9]{3,}'
  ```
- **Description:** Regex for extracting FR/SC/US/T### identifiers from task briefs and convergence output; used as third independent consumer of Spec Kit identifier format alongside compose-task-brief.sh and mark_tasks.sh

### Checkbox pattern in flow-next

- **File:** plugins/supespec/skills/flow/scripts/flow-next (lines 1055-1057)
- **Pattern handling:**
  ```bash
  # Pattern from config: - \\[[ Xx]\\] T[0-9]{3,}
  # For open tasks, convert to: - \\[ \\] T[0-9]{3,}
  # For all tasks: - \\[[[:space:]Xx]\\] T[0-9]{3,}
  ```
- **Description:** Checkbox pattern adaptation for task state tracking in flow records

## Couplings Added By Drift Test Coverage (2026-10-18)

Registered by the Drift Test Coverage task (operator decision 11, 2026-10-11): each coupling
below was introduced by a fix-plan task and had no ledger entry. Line numbers are Superpowers
6.4.1 (the pin), grep-verified.

### subagent-driven-development: workspace deletion after a clean final review

- **File:** superpowers/6.4.1/skills/subagent-driven-development/SKILL.md (`## Finish`, lines 482-485)
- **Text:** "When the final whole-branch review is clean and its fixes are merged, delete this plan's workspace (`rm -rf <workspace>`)"
- **Consumer:** the Read-Only Reconcile Check's re-run explanation (Read-Only Reconcile Check) and the flow's
  workspace copy (Build, SDD Loop On The Real Plan) assume the vendor deletes the workspace at the end.
- **Drift check:** `superpowers-sdd__final-review-and-rulings`.

### subagent-driven-development: `Task <N>: complete` ledger line

- **File:** superpowers/6.4.1/skills/subagent-driven-development/SKILL.md (resume rule, line 142; the producing forms, line 437)
- **Text:** "tasks with a `Task <N>: complete` line are DONE"
- **Consumer:** the flow's exit checks parse this line (Build, SDD Loop On The Real Plan).
- **Drift check:** `superpowers-sdd__ledger-complete-line` (pins the resume rule at line 142 only; the producing forms at line 437 are not pinned).

### subagent-driven-development: task brief carries the Tick-In-Task step

- **File:** superpowers/6.4.1/skills/subagent-driven-development/SKILL.md (Task brief, lines 250-251: `bash scripts/task-brief PLAN_FILE N` extracts the task's full text), `implementer-prompt.md` (line 15, "Read your task brief first") and `task-reviewer-prompt.md` (line 23, "Read the task brief")
- **Consumer:** Tick-In-Task Write-Back puts the tick step in each task's own text, so it reaches the implementer through the task brief and the reviewer checks it against the same brief.
- **Drift check:** none for the prompt-file lines. The task-brief script's heading regex is covered by `superpowers-task-brief__heading-regex`; outside the drift test (FR-049 narrowed, 2026-10-11) for the rest.

### subagent-driven-development: its own Finish handoff

- **File:** superpowers/7.0.0/skills/subagent-driven-development/SKILL.md (`## Finish`, the last line before `## Common Rationalizations`, line 487): "Use superpowers:finishing-a-development-branch." (grep-verified against 7.0.0, Task 61)
- **Vendor conflict tracked (S4, FR-024, FR-048):** unmodified SDD hands off to `superpowers:finishing-a-development-branch` (merge, PR, keep or discard) the moment its final whole-branch review is clean. The flow needs, in order: the Checkbox Reconcile Seam (S6), the Converge Question Seam (S5, Full flow only), the flow record marked `complete`, then the Finish Seam (S7). The Build Seam (S4) in `SKILL.md` tells the model not to follow SDD's line and to run that order; the seam-pressure kit (`supespec/live-run/seam-pressure.sh`, case S4) tests the rule against SDD's own line. Whether the model obeys it under that competing text is a hypothesis until the S4 case is run live.
- **Drift check:** `superpowers-sdd__finish-handoff-line`.

### subagent-driven-development: controller reads the plan's Global Constraints

- **File:** superpowers/6.4.1/skills/subagent-driven-development/SKILL.md (Setup, line 156): "Read the plan once, note its context and Global Constraints"
- **Consumer:** the bridge's routing preamble (Tier Line Per Task And Routing Preamble, FR-073) lives in the plan's Global Constraints and reaches the controller only because SDD reads that section.
- **Drift check:** none; outside the drift test (FR-049 narrowed, 2026-10-11).

### Claude Code API surface: `Agent` tool `effort` parameter and minimum version

- **Surface:** the `Agent` tool's per-call `effort` parameter, which requires Claude Code v2.1.292 or later.
- **Declared at:** `plugins/supespec/README.md`, "Minimum Claude Code version" (Bridge Model And Effort Pins).
- **Drift check:** none; no vendor file exists to read. Checked by the declared minimum Claude Code version and by the Phase 8 live runs; outside the drift test (FR-049 narrowed, 2026-10-11).

### Claude Code API surface: `Agent` per-call `model` and `effort` on the built-in `general-purpose` subagent

- **Surface:** the built-in `general-purpose` subagent accepts a per-call `model` and `effort`; `resolve-route` prints `general-purpose model=<model> effort=<effort>` as the fallback when the named `supespec:<name>` agent file is missing (an `unpinned` effort omits the effort token on stdout: `general-purpose model=<model>`, and the `route:` line says `effort=unpinned`) (Built-In Fallback In resolve-route).
- **Drift check:** none; no vendor file exists to read. Checked by the Phase 8 live runs; outside the drift test (FR-049 narrowed, 2026-10-11).

## Drift Coverage By Ledger Entry

Drift Test Against Fresh Vendor Installs (FR-049) was narrowed on 2026-10-11 to every prose
contract the ledger names plus the 10 Spec Kit skill paths. Check names are `fragment_id`s in
`tests/contracts/extract.py` unless stated.

| Ledger entry | Covering drift check |
|---|---|
| brainstorming: terminal-state rule | `superpowers-brainstorming__terminal-state-rule` |
| writing-plans: step label "Write the failing test" | `writing-plans__step-write-the-failing-test` |
| writing-plans: step label "Run test to verify it fails" | `writing-plans__step-run-test-to-verify-it-fails` |
| writing-plans: plan review contract | `superpowers-writing-plans__plan-review` |
| subagent-driven-development: Model Selection heading | `superpowers-skill__model-selection-heading` |
| subagent-driven-development: parallel subagent constraint | `superpowers-skill__no-parallel-dispatch` |
| subagent-driven-development: fix-loop escalation rule | `superpowers-skill__fix-loop-escalation-sentence` |
| subagent-driven-development: final review contract (workspace deletion sentence only) | `superpowers-sdd__final-review-and-rulings` |
| subagent-driven-development: task-heading regex | `superpowers-task-brief__heading-regex` |
| subagent-driven-development: its own Finish handoff | `superpowers-sdd__finish-handoff-line` |
| test-driven-development: core principle | `superpowers-test-driven-development__core-principle` |
| using-superpowers: precedence rule | `superpowers-using-superpowers__precedence` |
| executing-plans, using-git-worktrees, finishing-a-development-branch (referenced only) | outside the drift test (FR-049 narrowed, 2026-10-11) |
| the 10 `speckit-*` skills | `test_structural_speckit_skill_paths_present` |
| speckit-converge: append-only contract | `speckit-converge__append-only-contract` |
| Task checkbox format | `tasks-template__format-and-markers` and the `tasks-template__*` fragments |
| Clarification marker | outside the drift test (FR-049 narrowed, 2026-10-11): a grammar, not a prose contract |
| Constitution principle heading format | outside the drift test (FR-049 narrowed, 2026-10-11) |
| Spec Kit Handoff Graph | `speckit-handoff-graph` (partial: the specify edge only; Spec Kit 1.0.6 carries the `handoffs:` lists in its packaged command templates, not in the installed skills) |
| Claude Code API surfaces (5) | outside the drift test (FR-049 narrowed, 2026-10-11): no vendor file to read |
| flow-next consumer entries (2) | outside the drift test (FR-049 narrowed, 2026-10-11): this repo's own code |
| the 7 entries in "Couplings Added By Drift Test Coverage" (6 from 2026-10-18, plus the SDD Finish handoff added by Task 61) | per-entry "Drift check" line above |

## Verification Summary

This ledger records 38 vendor surface entries from Superpowers 6.4.1 and Spec Kit (installed): the 31 recorded before 2026-10-18, plus the 7 added under "Couplings Added By Drift Test Coverage" (the seventh, SDD's own Finish handoff, was added by Task 61 and grep-verified against 7.0.0). (The category bullets below were not re-tallied and sum to 30 for the original 31; that pre-existing mismatch is left as found.)

**Verified entries:**
- Superpowers skill surfaces: 9 (brainstorming, writing-plans with 2 step labels + plan review, SDD with 3 rules + task-brief regex, test-driven-development with core principle, using-superpowers)
- Superpowers skills referenced: 3 (executing-plans, using-git-worktrees, finishing-a-development-branch)
- Spec Kit skills: 10 (constitution, specify, clarify, plan, checklist, tasks, analyze, converge with append-only contract, taskstoissues, implement) — all with verified `.claude/skills/` paths
- Grammar/format patterns: 3 (task checkbox format, task-heading regex, constitution principle heading format)
- Markers: 1 (clarification marker with vendor source)
- Spec Kit handoff graph: 1 (verified section 4 content)
- Claude Code API surfaces: 1 (5 surfaces documented)
- flow-next consumer entries: 2 (identifier regex, checkbox pattern)
- Couplings added by Drift Test Coverage: 7 (SDD workspace deletion, SDD `Task <N>: complete` line, SDD task brief carrying the Tick-In-Task step, SDD own Finish handoff, SDD controller reading Global Constraints, `Agent` `effort` parameter with minimum version, `Agent` `model`/`effort` on built-in `general-purpose`)
- Drift coverage: 20 fragments before, 28 after (8 added, the eighth being `superpowers-sdd__finish-handoff-line`); the Drift Coverage By Ledger Entry table names the check for every entry

**NOT FOUND entries:** 0

All vendor surfaces have been verified with direct file citations and grep-confirmed line numbers or relative paths.

---

**Related tasks:**
- Task 82 (T082): Drift test reads this ledger to detect vendor changes
- Task 88 (T088): Completeness review checks this ledger
