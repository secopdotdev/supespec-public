# Implementation Plan: supespec Flow Plugin

[//]: # (orchkit:begin links)

| Document | For | Status | Last change | Links |
|---|---|---|---|---|
| Implementation Plan: supespec Flow Plugin `specs/009-supespec-flow-plugin/plan.md` | Branch: 009-supespec-flow-plugin \| Date: 2026-09-26 \| Spec: specs/009-supespec-flow-plugin/spec.md | - | 2026-11-20 | [file](plan.md) |

[//]: # (orchkit:end links)

**Branch**: `009-supespec-flow-plugin` | **Date**: 2026-09-26 | **Spec**: `specs/009-supespec-flow-plugin/spec.md`

**Input**: Feature specification from `specs/009-supespec-flow-plugin/spec.md`

**Note**: This template is filled in by the `/speckit-plan` command; its definition describes the execution workflow.

## Summary

Ship one Claude Code plugin, `supespec`, with one operator-invoked skill (`flow`) that drives an
operator through Spec Kit and Superpowers' `subagent-driven-development` in concert, without
modifying either vendor.

**Amendment 2026-09-26 round 26** (design §15) adds seven round-26 requirements this plan now also
implements: Sequential Build Statement At Build Seam (FR-066) states, operator-facing only, that SDD
runs one implementer at a time and that Spec Kit `[P]` markers are not carried through the bridge —
no parallel build option is offered (Parallel Run Dropped From 009, D60). Design-Point Model
Guidance (FR-067) and Build-Point Model Guidance On SDD Path (FR-068) have `flow-next` itself (never
skill prose) append a `model-guidance:` line recommending `/model opus` once, at the first
solution-design stage a run executes, and a cheaper-model line once, at the Build Seam on the SDD
path only, each recorded as shown in its stage row's `Note` so a stateless script can suppress the
repeat (Model Guidance At Two Seams, D58; research.md §6/R-b, §7/R-c). Bridge Brief Names
Test-Driven Development (FR-069) has the Bridge Seam brief tell `writing-plans` to author every task
per `superpowers:test-driven-development`, and the amendment's plan check gains judged criteria for
it (TDD Plan-Time Check, D59; design §15.3-§15.4) — plan-time, prose-tier assurance only, no new
build-time gate. Haiku Plan Check Headless Acceptance (FR-070) proves the check's own prompt runs
headless without stalling on a permission prompt (Research §5/R-a, proven by execution). Build Path
Recorded By Stage Name (FR-071) records the plan-review build choice as the stage name itself
(`build` / `implement` / `executing-plans`), adding no new frontmatter field. **Round-26 remediation
addition** (design §15.9, Scripted Plan Check Criteria, D61): Scripted Plan Check Criteria (FR-072)
moves C1 (missing failing-test step) and C2 (untraceable task) into a deterministic `flow-next`
plan-check mode, run after the Sliceability and Coverage Gate (FR-029) and before the narrowed
Haiku Plan Check Before Handoff (FR-052), which now judges only whether each `No failing test:`
reason and each Invented Item is justified — the same every-run dispatch (D52), a smaller judgment
surface.

The skill is markdown-only except for one tested script, `flow-next`
(Tested Next-Step Script Shipped And Tested (FR-051)), which reads the flow record and the
current feature's Spec Kit files and prints the next action or an operator question with its
reason; the skill invokes it at every step and never overrides what it prints. Every seam where
the flow could otherwise decide silently — the plan review question, a CRITICAL analyze finding,
a go-back's downstream re-run recommendation — is instead surfaced as an explicit
`AskUserQuestion` (Every Re-Run Recommendation Is A Question (FR-063)), consistent with this
project's Never Silently Decide rule. `flow-next --measure-rerun` (Change Size Classification
(FR-055)) measures the size of a go-back's target-stage change with three git-based probes (M2
line-delta, M3 identifier-set delta, M5 heading-set delta) and looks the result up in the Re-Run
Recommendation Rule Table (FR-056) to propose, never apply, a downstream re-run set. A Haiku Plan
Check (Haiku Plan Check Before Handoff (FR-052)) and a Single Start Point proposal (Single Start
Point On Existing Artifacts (FR-053); Single Start Point On Unreadable Resume Record (FR-054))
round out the amendment this plan implements. The approved design is
`docs/superpowers/specs/2026-09-24-supespec-flow-design.md`, binding at §3 (plugin layout), §6
(flow record schema), §14 (Amendment 2026-09-26, which this feature's FR-051 through FR-065 and
SC-009 through SC-013 implement), and §15 (Amendment 2026-09-26 round 26, which this feature's
FR-066 through FR-072 and SC-014 through SC-017 implement, including the round-26 remediation's
§15.9, Scripted Plan Check Criteria, D61).

## Technical Context

**Language/Version**: Bash (POSIX-leaning, run under the `bash` the host CLI's `Bash` tool
invokes) for `flow-next`; everything else is Markdown (SKILL.md, bridge.md, record.md) interpreted
by the Claude Code agent loop, not executed as a program. No other language is introduced.

**Primary Dependencies**: Claude Code's plugin/skill runtime (marketplace entry, `--plugin-dir`
for local testing); Superpowers 6.4.1 (`subagent-driven-development`, its `scripts/task-brief`
regex per Sliceability Check Uses Vendor Regex Byte-For-Byte (FR-064)); Spec Kit 1.0.6 (its own
slash-command skills, `check-prerequisites.sh`). Both are read-only dependencies — this plugin
vendors nothing and edits neither (design §3; Assumptions, spec.md).

**Storage**: Markdown files only. The flow record is one file per flow run at
`docs/supespec/flows/<YYYY-MM-DD>-<slug>.md` (design §6), git-committed at every checkpoint
(Flow Record Created and Maintained, FR-036; Commit Before Re-Run Size Measurement, FR-062). No
database, no JSON state file, no hidden cache.

**Testing**: This repo's existing bash-suite-under-pytest convention
(`tests/test_bash_suites.py`, decided in Research §2) — not a new test framework. `flow-next`'s own
suite is a plain bash assertion script in the style of
`supespec/git-validate/test-validate-branch.sh`, discovered by one of `test_bash_suites.py`'s
existing `SUITE_GLOBS` patterns so it runs under `pytest tests/` with no CI workflow edit.
**Amendment 2026-09-26 round 26 addition**: Haiku Plan Check Headless Acceptance (FR-070) is a
separate, non-bash-suite acceptance script (round-26 remediation: run 3 times, not once) —
`claude -p --model haiku --tools "" --output-format json` against a fixture plan/spec/tasks document
fully inlined on stdin, proven non-stalling by execution in
`research/round26-flow-adversarial-review/06-headless-plan-check-probe.md` (Research §5/R-a). This
is a model call (nondeterministic, subscription cost per design §15.4, §15.9), so it is explicitly
excluded from the pytest/bash suite; its verbatim output from all 3 runs is saved as evidence for
operator review at Verify — not re-run by CI. **Round-26 remediation addition**: Scripted Plan Check
Criteria (FR-072)'s C1/C2 checks ARE part of the ordinary pytest/bash suite (`flow-next`'s own
suite), since they are deterministic and cost no model call (Scripted Plan Check Decides
Deterministically, SC-017).

**Target Platform**: Claude Code CLI, any host OS bash runs on (Linux/macOS/WSL — this repo's own
dev environment is WSL2). `flow-next` uses only POSIX-portable `git`, `grep`, `awk`, `comm`,
`git diff --numstat`, `git ls-tree` — no GNU-only flags beyond what the existing prototype already
used (research/round25-conditional-flows/08-prototype-flow-next.md).

**Project Type**: Single plugin (CLI/skill), matching this repo's existing `plugins/supespec-plan/`
shape. Not a web app, not a library with a public API in the traditional sense — its "contracts"
are `flow-next`'s CLI I/O and the flow record's file schema (see `contracts/`).

**Performance Goals**: `flow-next` completes in the tens of milliseconds (the throwaway prototype
measured ~27 ms per call, research/round25-conditional-flows/08-prototype-flow-next.md §4); this
is negligible against the seconds-to-minutes cost of the surrounding agent turns it gates, so no
numeric budget is set as a contract — a regression would show up as a human-noticeable pause, not
a missed SLA.

**Constraints**: SKILL.md ≤ 2,500 tokens, hard ceiling well under 5,000 (design §3, §7); no hooks
or MCP servers in the plugin, and (Supespec Agent Bundle, Routing Switch) 11 shipped `supespec:<name>` agent definitions (Tested Next-Step Script (D51) narrows the
prior "zero code" rule to allow exactly this one script and nothing else); every dispatched
subagent this plugin adds is on `haiku` by default (`supespec:lookup-haiku`; Haiku Plan Check Before Handoff, FR-052; D54); no
absolute paths anywhere in the plugin (design §3).

**Scale/Scope**: Single-operator, single-flow-at-a-time usage (concurrent flows are out of scope
per spec.md Non-Goals). Design §9's Coupling Ledger — plus its §15.6 Amendment 2026-09-26 round 26
additions and the two skill names (`speckit-constitution`, `superpowers:executing-plans`) T023 adds
per `/speckit-analyze` finding I1 — names every vendor coupling surface the drift test (FR-... /
T7) must detect a break in; not restated here as a single count, since the ledger's own categories
(skill names, paths, grammars, prose contracts, Claude Code API surfaces) were never enumerated at
one consistent granularity, so no fixed number survives a recount without inventing precision the
ledger doesn't have (`/speckit-analyze` finding I3). §15.6 gains three more round-26-remediation
surfaces (design §15.9, `research/round26-flow-adversarial-review/11-plan-check-script-probe.md`):
SDD's fix-loop-escalation sentence ("a model at least one tier above the implementer that got
stuck," `subagent-driven-development/SKILL.md:201-202`), writing-plans' TDD step phrasing
("Write the failing test" / "Run test to verify it fails," `writing-plans/SKILL.md:110,118`) that
Scripted Plan Check Criteria (FR-072)'s C1 recognizes, and `flow-next`'s own FR/SC/T### ID-extraction
regexes and citation-field vocabulary, now a third independent consumer of Spec Kit's identifier
format alongside `compose-task-brief.sh` and `mark_tasks.sh`. One script (~330-line prototype
baseline, research/round25-conditional-flows/08-prototype-flow-next.md §1) plus three markdown
files.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | Status | Basis |
|---|---|---|
| I. Intent Is Authority | PASS | The flow never redefines operator intent; every seam decision (plan review, go-back) is an explicit `AskUserQuestion` the operator answers, and a re-run recommendation is answered or accepted as a logged, reversible default (FR-031, FR-063, FR-074). Spec Assumptions §"Constitution compliance" already ties this to Principle I. |
| II. Machines Enforce; Agents Advise | PASS | `flow-next` is a deterministic script, not prose, and is the sole authority for "what's next" at each step (FR-051); the skill is required to follow its output without overriding it. |
| III. Evidence Before Progress | PASS | Change Size Classification (FR-055) and the Sliceability and Coverage Gate (FR-029) are both computed fresh from committed git blobs (Commit Before Re-Run Size Measurement, FR-062; Diff Baseline Stored At Go-Back, FR-061) — never from narration or a stale artifact. |
| IV. Cheapest Sufficient Capability | PASS with operator-ruled exception | Haiku Plan Check Before Handoff (FR-052) pins `haiku` by default for every dispatch this plugin adds. The Bridge Seam (S3b) plan writer is the one exception: the operator ruled "Writer: Opus medium, shipped" (Plan Writer Tier And Pinned Effort Values, 2026-10-10, `research/round28-pr5-code-review/OPERATOR-RULINGS-2026-10-10.md`), so it is dispatched on `opus` at `medium` effort by default (a project routing map may change it), a stronger tier than Haiku and Sonnet Only (D54) allows; it was `sonnet` before. |
| V. Escalate Diagnostically | PASS (scope-limited) | This plugin introduces no retry-with-stronger-model loop of its own; escalation-on-failure (e.g. SDD's fix-loop) remains inside `subagent-driven-development`, unmodified and out of this feature's scope. |
| VI. Independent Review (NON-NEGOTIABLE) | PASS | The Haiku Plan Check is evidence shown at the plan review question, not a review verdict and not self-approval (FR-052 explicitly: "it MUST NOT itself approve, edit, or block the plan"); actual independent implementer/reviewer separation continues inside SDD, which this plugin dispatches into unchanged. |
| VII. Narrow Context | PASS | SKILL.md is capped at 2,500 tokens; seam-specific detail lives in `bridge.md`/`record.md`, loaded only when that seam is reached (design §3, §7). |
| VIII. Fail Closed | PASS | Single Start Point On Unreadable Resume Record (FR-054) refuses to treat an unparseable record as "no active record"; Every Re-Run Recommendation Is A Question (FR-063) refuses to apply any recommendation silently (the operator answers, or `flow-next` accepts the recommended set as a logged `auto-decision:` default, FR-074, never on a damaged record) — both fail closed rather than silently proceeding. |
| IX. External Evaluation | N/A, correctly scoped | This plugin does not certify its own routing/plan-check quality: Haiku Plan Check Verdict Always Shown (SC-010) is explicit that it "measures only that the check ran ... not the check's judgment quality." No self-report is substituted for external evaluation because none is claimed. |
| Constraints (build-from-existing-OSS) | PASS | The plugin wraps Spec Kit and Superpowers as-is (read-only dependency) and adds one thin script plus markdown, per Thin Concert Layer Preferred (D37) — no vendored fork, no bespoke reimplementation of vendor logic beyond the one byte-for-byte-cited regex (FR-064). |

No unjustified violation. See Complexity Tracking for the one deliberate, already-operator-approved
deviation this plan carries forward (D51).

**Amendment 2026-09-26 round 26 re-evaluation** (re-read `.specify/memory/constitution.md` in full
for this amendment): no principle changes status from the table above; two rows gain round-26 basis,
stated explicitly rather than left implicit:

- **IV. Cheapest Sufficient Capability** — still PASS for this round-26 addition, with the one
  operator-ruled exception recorded in the table above (the Bridge Seam (S3b) plan writer, `opus` at
  `medium` effort, Plan Writer Tier And Pinned Effort Values, 2026-10-10). Haiku Plan Check Headless Acceptance
  (FR-070)'s Build task dispatches `claude -p --model haiku` (Research §5/R-a) — the same `haiku`
  tier Haiku Plan Check Before Handoff (FR-052) already uses, within Haiku and Sonnet Only (D54), not
  a new or stronger tier. Design-Point Model Guidance (FR-067)'s `/model opus` recommendation targets
  the *operator's own session*, never a dispatch this plugin makes itself (design §15.2: "these are
  recommendations the operator acts on; the flow never changes the model itself") — Opus Guidance In
  Delivered Flow Only (D56) is explicit that this repo's own dispatch stays under D54 regardless of
  what the delivered flow recommends a downstream operator do.
- **VI. Independent Review (NON-NEGOTIABLE)** — still PASS. TDD Plan-Time Check (D59) adds
  prose-tier, plan-time assurance only (Bridge Brief Names Test-Driven Development, FR-069; the
  Haiku Plan Check's added C1 criterion, design §15.3-§15.4): it is evidence shown at the plan
  review question, explicitly "never a block" (design §15.3), so it neither substitutes for nor
  weakens the implementer/reviewer isolation SDD itself provides once building starts.

No new Constitution Check violation is introduced by this amendment; Complexity Tracking is
unchanged below — the round-26 additions are Markdown brief/prompt content, one more assertion set
in `flow-next`'s already-approved single script, and one Build-phase acceptance task, not a second
shipped script or a further deviation from the design's original "zero code" rule.

## Project Structure

### Documentation (this feature)

```text
specs/009-supespec-flow-plugin/
├── plan.md              # This file (/speckit-plan command output)
├── research.md          # Phase 0 output (/speckit-plan command)
├── data-model.md         # Phase 1 output (/speckit-plan command)
├── quickstart.md        # Phase 1 output (/speckit-plan command)
├── contracts/           # Phase 1 output (/speckit-plan command)
│   ├── flow-next-cli.md      # flow-next's argv/stdout/exit-code contract
│   └── flow-record-schema.md # docs/supespec/flows/*.md frontmatter + body contract
├── identifier-glossary.md
└── tasks.md             # Phase 2 output (/speckit-tasks command — NOT created by /speckit-plan)
```

### Source Code (repository root)

```text
# Option 1: Single project — the delivered artifact IS the plugin plus its own tests.

plugins/supespec/
├── .claude-plugin/plugin.json
├── skills/flow/
│   ├── SKILL.md               # core: preflight, opening screen, stage lists, seam rules, resume
│   ├── bridge.md               # Bridge Seam (S3) brief, gate commands, plan-review question,
│   │                            #   Haiku Plan Check prompt (FR-052)
│   ├── record.md               # flow record template and update rules (incl. go-back fields, §14.5)
│   └── scripts/
│       └── flow-next            # the one tested script (FR-051); normal mode + --measure-rerun
└── README.md

supespec/flow-next/
└── tests/
    └── test_flow-next.sh        # bash assertion suite, discovered by tests/test_bash_suites.py's
                                  #   existing `supespec/*/tests/test_*.sh` glob (Research §2) —
                                  #   no test-infra file needs editing to wire this in

.claude-plugin/marketplace.json  # existing file; gets a new `supespec` entry (design §3)
```

**Structure Decision**: Single project. The plugin's own runtime files live under
`plugins/supespec/` exactly as design §3 specifies — no additional files beyond the five it lists,
preserving Zero Passive Footprint. `flow-next`'s test suite is placed *outside* the plugin
directory, at `supespec/flow-next/tests/test_flow-next.sh`, so it (a) matches an existing
`SUITE_GLOBS` pattern in `tests/test_bash_suites.py` with no test-infrastructure edit, and (b)
does not add a file to the shipped plugin tree the design doesn't already enumerate. The test
suite invokes the plugin's `flow-next` by its repo-relative path
(`plugins/supespec/skills/flow/scripts/flow-next`), resolved at runtime from the repo root the
same way `supespec/git-validate/test-validate-branch.sh` resolves its own validator (no absolute
path in the test script).

**Amendment 2026-09-26 round 26 additions to structure**, stated so nothing round-26 adds is left
un-located:

- **`bridge.md`** (already listed above) gains, in place, the Haiku Plan Check's output-contract
  prompt text for its two narrowed judgments — whether a `No failing test:` reason and an Invented
  Item are each justified (Haiku Plan Check Before Handoff, FR-052, as narrowed by the round-26
  remediation) — and the Bridge Seam brief's added instruction to author every task per
  `superpowers:test-driven-development` (Bridge Brief Names Test-Driven Development, FR-069) — no
  new file, this amendment only adds content to the file design §3 already lists. **Round-26
  remediation**: C1 (missing failing-test step) and C2 (untraceable task) move out of `bridge.md`'s
  Haiku prompt into a deterministic plan-check mode inside `flow-next` itself (Scripted Plan Check
  Criteria, FR-072; design §15.9) — no new shipped file, since `flow-next` is already one of the
  five plugin files this section enumerates.
- **Haiku Plan Check Headless Acceptance (FR-070)'s fixture and its evidence** live outside
  `plugins/supespec/` entirely, matching design §3's rule that the shipped plugin tree adds no files
  beyond its own enumerated five: the fixture plan/spec/tasks content is Build-task input (not a
  shipped plugin file), and its evidence is the verbatim `claude -p` output saved under
  `research/round26-flow-adversarial-review/` (this amendment's own research/evidence tree,
  `06-headless-plan-check-probe.md` already proves the invocation shape; the Build task's own run
  against the fixture — round-26 remediation: one justified and one unjustified `No failing test:`
  reason, one grounded and one ungrounded Invented Item, run 3 times — is a separate, later artifact
  in the same tree, not inside `plugins/supespec/`). Scripted Plan Check Criteria (FR-072)'s own
  bash-suite fixtures (the probe's real-content traps) live inside `flow-next`'s existing test suite
  (`supespec/flow-next/tests/test_flow-next.sh`), not under `research/`, since they are ordinary
  deterministic bash-suite fixtures, not model-call evidence.
- **`docs/supespec/coupling-ledger.md`** (created by Build task T023, not part of this feature's own
  documentation tree above) gains the five Coupling Ledger Additions (design §15.6): the skill name
  `superpowers:test-driven-development`; SDD `SKILL.md`'s `## Model Selection` heading plus its
  verbatim "Never dispatch multiple implementation subagents in parallel (conflicts)." line; SDD
  `SKILL.md`'s verbatim fix-loop-escalation sentence, "use a model at least one tier above the
  implementer that got stuck" (round-26 remediation); writing-plans' TDD step phrasing, "Write the
  failing test" / "Run test to verify it fails" (round-26 remediation); and `flow-next`'s own
  FR/SC/T### ID-extraction regexes and citation-field vocabulary as a third independent consumer of
  Spec Kit's identifier format (round-26 remediation) — all confirmed present in the installed
  Superpowers 6.4.1 by research.md §8, or, for the last item, newly introduced by this plan itself.

## Complexity Tracking

> **Fill ONLY if Constitution Check has violations that must be justified**

| Violation | Why Needed | Simpler Alternative Rejected Because |
|---|---|---|
| One shipped, tested shell script (`flow-next`) inside a plugin whose design's original rule was "zero shipped code" | Encodes ~30 mechanical, git/file-based conditions (preflight checks, sliceability/coverage gates, the M2/M3/M5 size-classification measures) that must be exact and regression-tested; a prose/inline-markdown version carries the identical 13 vendor-coupling surfaces with none of the testability (research/round25-conditional-flows/08-prototype-flow-next.md §7: "the script option and the inline option have equal vendor coupling ... The script is easier to test in isolation"). Already an explicit, approved operator decision (Tested Next-Step Script, D51), not a new deviation this plan is introducing. | Inline markdown conditions inside SKILL.md: rejected by the operator (D51) specifically because it is unverifiable in CI — no test suite can assert against prose the model re-interprets each run, only against a script with a fixed exit contract. |
