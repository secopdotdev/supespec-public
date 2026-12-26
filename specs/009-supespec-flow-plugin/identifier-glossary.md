# Identifier Glossary — supespec flow plugin (`specs/009-supespec-flow-plugin/`)

This is the canonical name registry for the `009-supespec-flow-plugin` feature. Per this project's naming doctrine, every identifier used in this feature's spec, plan, tasks, and related documents must be referred to by its descriptive name, citing the bare identifier parenthetically for traceability only — e.g. "Two-Command Install and Clean Uninstall (SC-001)", never the bare identifier alone.

## User Stories (spec.md, User Scenarios & Testing)

| Identifier | Descriptive name | Defined in |
|---|---|---|
| US1 | **Full Flow for a New Concept** — the primary P1 case: brainstorm → Spec Kit → bridge → SDD | spec.md §User Scenarios |
| US2 | **Superpowers Only for a Small Project** — small projects that do not need a formal spec | spec.md §User Scenarios |
| US3 | **Spec Kit Plan Only for a Complex Small Project** — full Spec Kit plan with deferred build choice | spec.md §User Scenarios |
| US4 | **Spec to Build for a Shaped Idea** — idea already shaped; brainstorm optional, Spec Kit → SDD | spec.md §User Scenarios |
| US5 | **Resume After /clear or Compaction** — flow survives session loss and restarts from the last incomplete stage | spec.md §User Scenarios |
| US6 | **Install, Uninstall, and Vendor Independence** — two-command install, one-command uninstall, no vendor side-effects | spec.md §User Scenarios |
| US7 | **Custom and Preset Flows** — Other option with custom stage lists and project presets | spec.md §User Scenarios |

## Functional Requirements (spec.md, Requirements)

| Identifier | Descriptive name | Defined in |
|---|---|---|
| FR-001 | **Vendor-Aware Preflight** — four-check preflight before any opening question | spec.md §FR-001 |
| FR-002 | **Honest Vendor Report** — absent vendors suppress flows; single-feasible-flow case still asks | spec.md §FR-002 |
| FR-003 | **Spec Kit Init Offer** — offer `specify init` when specify on PATH but `.specify/` missing | spec.md §FR-003 |
| FR-004 | **Active Record Detection** — offer resume as an option of the first opening question when an active record exists | spec.md §FR-004 |
| FR-005 | **Single Opening Question Set** — the opening calls (at most 4 questions each, never a question the answer voids: resume or new first, init after the flow answer) before any stage | spec.md §FR-005 |
| FR-006 | **Flow Choice Question** — the flow question with all feasible flow options and any named presets | spec.md §FR-006 |
| FR-007 | **Isolation Question** — the worktree question: New Worktree (Recommended, stating any `.specify/` commit) or Current checkout, then the Opus allowance | spec.md §FR-007 |
| FR-008 | **Stage List Shown Before Start** — stage list displayed and flow record created before first stage | spec.md §FR-008 |
| FR-009 | **Full Flow Definition** — canonical stage order for the Full flow | spec.md §FR-009 |
| FR-010 | **Spec to Build Flow Definition** — canonical stage order for Spec to Build | spec.md §FR-010 |
| FR-011 | **Superpowers Only Flow Definition** — canonical stage order for Superpowers Only | spec.md §FR-011 |
| FR-012 | **Spec Kit Plan Only Flow Definition** — canonical stage order for Spec Kit Plan Only with end-of-plan question | spec.md §FR-012 |
| FR-013 | **Other and Preset Flows** — custom stage lists and project presets via Other | spec.md §FR-013 |
| FR-014 | **Conditional Constitution Stage** — constitution skipped and recorded when already filled | spec.md §FR-014 |
| FR-015 | **Conditional Clarify Stage** — clarify skipped and recorded when no [NEEDS CLARIFICATION] markers | spec.md §FR-015 |
| FR-016 | **CRITICAL Analyze Finding Gate** — CRITICAL finding stops flow and asks before continuing | spec.md §FR-016 |
| FR-017 | **Automatic Skip Recording** — every automatic skip recorded with `auto:` reason and reported | spec.md §FR-017 |
| FR-018 | **Operator Skip** — operator may skip any stage; recorded with stated reason | spec.md §FR-018 |
| FR-019 | **Operator Add** — operator may add any stage; recorded and run | spec.md §FR-019 |
| FR-020 | **Operator Stop** — operator may stop at any time; record stays active for resume | spec.md §FR-020 |
| FR-021 | **Isolation Seam (S0) — Worktree Setup** — New Worktree answer triggers using-git-worktrees before all else | spec.md §FR-021 |
| FR-022 | **Uncommitted Spec Kit Worktree Guard** — ask before creating worktree if .specify/ is uncommitted | spec.md §FR-022 |
| FR-023 | **Brainstorm-to-Specify Seam (S1) — Operator Question** — route question (Spec Kit specify or writing-plans) asked inside the brainstorm, never after it | spec.md §FR-023 |
| FR-024 | **Brainstorm-to-Specify Seam (S1) — Vendor Conflict Stated** — terminal-state override only on explicit operator choice; tracked in coupling ledger | spec.md §FR-024 |
| FR-025 | **Design-to-Plan Seam (S2) — Plan Invocation** — pass settled design doc reference when invoking speckit-plan | spec.md §FR-025 |
| FR-026 | **Bridge Seam (S3a) — Compaction Suggestion** — optional /clear-and-resume suggestion before bridge | spec.md §FR-026 |
| FR-027 | **Bridge Seam (S3b) — Subagent Dispatch** — one subagent invokes writing-plans with settled inputs; returns without executing | spec.md §FR-027 |
| FR-028 | **Bridge Seam (S3b) — Invented Items List** — all non-grounded decisions appear under "Invented Items" heading | spec.md §FR-028 |
| FR-029 | **Bridge Seam (S3c) — Sliceability and Coverage Gate** — K≥1 and all unchecked T### covered before SDD starts | spec.md §FR-029 |
| FR-030 | **Bridge Seam (S3c) — Gate Failure Question** — four-choice question on gate failure | spec.md §FR-030 |
| FR-031 | **Bridge Seam (S3d) — Plan Review Question With Invented Items** — shows path, K, coverage, and Invented Items verbatim | spec.md §FR-031 |
| FR-032 | **Build Seam (S4) — Unmodified SDD Invocation** — SDD invoked unchanged; no wrapping | spec.md §FR-032 |
| FR-033 | **Converge Question Seam (S5) — Full Flow Only** — operator question after SDD in Full; loops on appended tasks but never automatically | spec.md §FR-033 |
| FR-034 | **Checkbox Reconcile Seam (S6) — Tasks.md Updated After Build** — reconcile task checkboxes and commit before finishing | spec.md §FR-034 |
| FR-035 | **Finish Seam (S7) — Flow Record Closed Before Merge** — finishing-a-development-branch invoked; record marked complete before merge | spec.md §FR-035 |
| FR-036 | **Flow Record Created and Maintained** — record created after answers, before first stage; updated and committed at every boundary | spec.md §FR-036 |
| FR-037 | **Stage Table Completeness** — every skip and every operator action recorded; no silent transition | spec.md §FR-037 |
| FR-038 | **Resume Finds Active Records** — searches current checkout and all worktrees; one/multiple/none cases handled distinctly | spec.md §FR-038 |
| FR-039 | **Compaction Guidance at Flow Start** — operator told at start to type `/supespec:flow resume` if session compacts | spec.md §FR-039 |
| FR-040 | **Compaction Suggestion at Long Stages** — optional /clear-and-resume suggestions after brainstorm, analyze, and plan review | spec.md §FR-040 |
| FR-041 | **Git Repo Requirement** — not-a-repo stops flow; git init offered only on agreement | spec.md §FR-041 |
| FR-042 | **Missing Vendor Skill at Stage** — stops and reports exact skill name; never substitutes | spec.md §FR-042 |
| FR-043 | **SDD Stop Condition** — records stopped stage; waits for operator | spec.md §FR-043 |
| FR-044 | **Two-Command Install** — install with exactly two commands; vendors unchanged | spec.md §FR-044 |
| FR-045 | **One-Command Uninstall** — uninstall with exactly one command; vendors restored to pre-install state | spec.md §FR-045 |
| FR-046 | **No Vendor File Modification or Duplication** — no vendor file touched at any point | spec.md §FR-046 |
| FR-047 | **Zero Passive Footprint** — no hooks; one skill and 11 agent descriptions listed; stock vendors unchanged when not invoked | spec.md §FR-047 |
| FR-048 | **Coupling Ledger Maintained** — all coupled vendor surfaces recorded | spec.md §FR-048 |
| FR-049 | **Drift Test Against Fresh Vendor Installs** — proven on nothing/wrong/right; scheduled CI run | spec.md §FR-049 |
| FR-050 | **Constitution Carried Into Writing-Plans** — a filled-in Spec Kit constitution feeds writing-plans' Global Constraints on any path that reaches writing-plans (the Superpowers Only flow, or the S1 "Superpowers-native writing-plans" answer in any flow); read only; the carry is recorded in the writing-plans row's Note and named to the operator (added after independent review; placed after FR-011; disclosure added round 26, design §15.5; renamed and extended to every path per `/speckit-analyze` finding U2) | spec.md §FR-050 |
| FR-051 | **Tested Next-Step Script Shipped And Tested** — plugin ships `flow-next`, a tested script the skill runs and follows at each step (D51) | spec.md §FR-051 |
| FR-052 | **Haiku Plan Check Before Handoff** — general-purpose subagent on `haiku` by default (resolved from the routing map, no effort named) checks the plan after the Sliceability and Coverage Gate and the Scripted Plan Check Criteria, and before the plan review question, judging only whether each `No failing test:` reason and each Invented Item is justified (D52; C1/C2 added round 26 design §15.4, narrowed to these two judgments by round-26 remediation, D61, design §15.9, after C1/C2 moved to FR-072) | spec.md §FR-052 |
| FR-053 | **Single Start Point On Existing Artifacts** — flow proposes exactly one start point when Spec Kit artifacts already exist (D53) | spec.md §FR-053 |
| FR-054 | **Single Start Point On Unreadable Resume Record** — resume asks start fresh / pick another record / stop when a record can't be parsed (D53) | spec.md §FR-054 |
| FR-055 | **Change Size Classification** — `none`/`minor`/`content`/`structural` thresholds on M2/M3/M5, plus the checkbox-flip exception (D55, Q3) | spec.md §FR-055 |
| FR-056 | **Re-Run Recommendation Rule Table** — go-back-target × size-class lookup for Types A, B, and E, citing design §14.4.3 (D55) | spec.md §FR-056 |
| FR-057 | **Post-Build Tasks Re-Run Warning And Restart** — O4: full restart from task 1 warned and confirmed before a post-build tasks re-run (D55, Q7) | spec.md §FR-057 |
| FR-058 | **Converge As Post-Build Go-Back Alternative** — O5: converge appends a new phase instead of a tasks re-run, only once the current tasks.md is fully implemented (D55) | spec.md §FR-058 |
| FR-059 | **Converge As Operator-Chosen Go-Back Outside Full Flow** — converge available as a go-back tool in Spec to Build and Spec Kit Plan Only, distinct from the Full-only Converge Question Seam (S5) (D55, Q8) | spec.md §FR-059 |
| FR-060 | **Specify Go-Back Defaults To Manual Edit** — manual spec.md edit is the default; destructive specify re-run is an explicit, warned alternative (D55, Q6) | spec.md §FR-060 |
| FR-061 | **Diff Baseline Stored At Go-Back** — `go_back_prior_blob` stored at go-back start; HEAD~1 fallback for older records (D55, Q2) | spec.md §FR-061 |
| FR-062 | **Commit Before Re-Run Size Measurement** — a stage's output is committed before flow-next measures its diff (D55, Q4) | spec.md §FR-062 |
| FR-063 | **Every Re-Run Recommendation Is A Question** — accept/drop/rename choice on every recommendation; every drop recorded with reason; never applied silently (D55) | spec.md §FR-063 |
| FR-064 | **Sliceability Check Uses Vendor Regex Byte-For-Byte** — the gate always counts task headings with the vendor's exact regex or its own script, including after every re-run cascade | spec.md §FR-064 |
| FR-065 | **Bridge Plan Path Persisted For Resume** — the flow record stores the SDD plan path once the bridge first produces it | spec.md §FR-065 |
| FR-066 | **Sequential Build Statement At Build Seam** — flow states SDD runs one implementer at a time and that Spec Kit `[P]` markers aren't carried through the bridge, before invoking SDD; no parallel option offered (D60) | spec.md §FR-066 |
| FR-067 | **Design-Point Model Guidance** — `flow-next` recommends `/model opus` once, at the first solution-design stage this run executes, until the build handoff; recorded in the stage row's Note; suppression checks every design-stage row, not only the reported one, so a shown-then-skipped stage does not re-trigger it (D58; suppression fix, round-26 remediation, third-reviewer finding Q13) | spec.md §FR-067 |
| FR-068 | **Build-Point Model Guidance On SDD Path** — `flow-next` recommends switching to a cheaper model at the Build Seam on the SDD path only, naming the plan's routing preamble for per-task seats (Tier Line Per Task And Routing Preamble, FR-073) and SDD's most capable model for its final review (D58; amended round 33) | spec.md §FR-068 |
| FR-069 | **Bridge Brief Names Test-Driven Development** — the Bridge Seam brief tells writing-plans to author every task per `superpowers:test-driven-development`, with a named one-line exemption for untestable tasks (D59) | spec.md §FR-069 |
| FR-070 | **Haiku Plan Check Headless Acceptance** — a script runs the narrowed Haiku Plan Check 3 times against a fixture with one justified and one unjustified `No failing test:` reason and one grounded and one ungrounded Invented Item, headless with `claude -p --model haiku --tools ""`, and saves the verbatim output as evidence; not part of the pytest/bash suite (D61 narrowing, design §15.9) | spec.md §FR-070 |
| FR-071 | **Build Path Recorded By Stage Name** — the build choice is recorded as stage `build` (SDD), `implement` (/speckit-implement) or new stage `executing-plans`; no new field; flow-next reads it from stage names; recorded at the Plan Review Question (FR-031) or at Spec Kit Plan Only's own end-of-plan question (FR-012); a go-back that changes the path renames the row and keeps its Note (round-26 remediation, third-reviewer findings Q3, Q12) | spec.md §FR-071 |
| FR-072 | **Scripted Plan Check Criteria** — `flow-next` gains a deterministic plan-check mode deciding C1 (missing failing-test step, wide task-body rule) and C2 (untraceable task, task-level citation) as evidence-only, never-blocking verdicts, run after the Sliceability and Coverage Gate and before the Haiku Plan Check (D61, round-26 remediation; design §15.9) | spec.md §FR-072 |
| FR-073 | **Tier Line Per Task And Routing Preamble** — the Bridge Seam (S3b) brief has `writing-plans` put one `Tier:` line on every plan task and a routing preamble in the plan's Global Constraints, so SDD's controller resolves each per-task seat with the plugin's `resolve-route` (a named agent, or a model-pinned built-in when it is not installed) and records each resolution (round 33, operator 2026-10-17) | spec.md §FR-073 |

## Success Criteria (spec.md, Success Criteria)

| Identifier | Descriptive name | Defined in |
|---|---|---|
| SC-001 | **Two-Command Install and Clean Uninstall** — hashes identical before, after install, after uninstall | spec.md §SC-001 |
| SC-002 | **Zero Passive Footprint** — no hooks, one skill and 11 agent descriptions listed, stock vendor behaviour unchanged | spec.md §SC-002 |
| SC-003 | **Bridge Slices and Covers on Two Real Features** — task-brief exit 0 for all N; all unchecked IDs cited | spec.md §SC-003 |
| SC-004 | **Every Seam Passes a Live Pressure Test** — S1, S5, S6 pass writing-skills-style tests; S1 override verified | spec.md §SC-004 |
| SC-005 | **Drift Test Proven on Nothing, Wrong, and Right** — fails on mutated vendor; passes on stock; scheduled CI | spec.md §SC-005 |
| SC-006 | **Independent Whole-Diff Review Before Done** — independent reviewer reviews the complete diff | spec.md §SC-006 |
| SC-007 | **End-to-End Full Flow on a Real Feature** — one real feature through Full in a throwaway repo | spec.md §SC-007 |
| SC-008 | **Compaction Does Not Break the Flow** — seam question appears after forced /compact and resume | spec.md §SC-008 |
| SC-009 | **Tested Next-Step Script Passes Its Own Suite** — flow-next's CI suite passes for both normal and `--measure-rerun` modes, on stock and edge-case inputs | spec.md §SC-009 |
| SC-010 | **Haiku Plan Check Verdict Always Shown** — verdict runs and appears at the plan review 100% of the time; scoped to surfacing, not judgment quality | spec.md §SC-010 |
| SC-011 | **Single Start Point Always Proposed** — exactly one start point proposed on existing-artifact starts and unreadable-record resumes, never a menu | spec.md §SC-011 |
| SC-012 | **Every Re-Run Recommendation Surfaced And Every Drop Recorded** — 100% of recommendations shown as a question; 100% of drops recorded with reason | spec.md §SC-012 |
| SC-013 | **Re-Run Size Classification Matches Worked Examples** — measured size class and recommended set match the three documented worked examples in R25-20 §6 | spec.md §SC-013 |
| SC-014 | **Model Guidance Emitted Exactly Where Specified** — the design-point and build-point `model-guidance:` lines each appear exactly where specified and are recorded as shown in the stage row's Note | spec.md §SC-014 |
| SC-015 | **Planted Plan Defects All Flagged** — across all 3 runs of the narrowed headless acceptance, each run flags exactly the unjustified `No failing test:` reason and the ungrounded Invented Item, each under the correct category, and each run's verbatim output is saved as evidence (narrowed by D61, round-26 remediation) | spec.md §SC-015 |
| SC-016 | **Constitution Carry Always Disclosed** — every run that reaches writing-plans with a filled-in constitution, whichever flow or path, records `constitution-carried:` and names the carry in the flow's next message | spec.md §SC-016 |
| SC-017 | **Scripted Plan Check Decides Deterministically** — 100% of the plan-check bash tests (FR-072) pass, including the probe's real-content traps and a real repo plan | spec.md §SC-017 |

## Design Identifiers (from findings/operator-flow-architecture/identifier-glossary.md and docs/superpowers/specs/2026-09-24-supespec-flow-design.md)

| Identifier | Descriptive name | Defined in |
|---|---|---|
| S0 | **Isolation Seam** — worktree setup before all stages when New Worktree is chosen | flow design §5 |
| S1 | **Brainstorm-to-Specify Seam** — handoff from brainstorming to speckit-specify; overrides terminal-state rule on operator's explicit choice | flow design §5 |
| S2 | **Design-to-Plan Seam** — handoff from speckit-plan with settled design reference | flow design §5 |
| S3 | **Bridge Seam** — writing-plans subagent over Spec Kit artifacts; gate; plan-review question | flow design §5 |
| S4 | **Build Seam** — unmodified SDD invocation on the bridge plan | flow design §5 |
| S5 | **Converge Question Seam** — operator question after SDD in Full flow; optional converge loop | flow design §5 |
| S6 | **Checkbox Reconcile Seam** — reconcile task checkboxes after every build or converge round | flow design §5 |
| S7 | **Finish Seam** — finishing-a-development-branch invocation; flow record closed | flow design §5 |
| DD1 | **Claude Code Host Only** — plugin targets Claude Code only; other hosts out of scope | flow design §11 |
| DD2 | **Publish From This Repo's Marketplace** — install from this repo's catalog; visibility at Ship | flow design §11 |
| DD3 | **Flow Record In docs/supespec/flows** — run records versioned under docs/supespec/flows/ | flow design §11 |
| DD4 | **Worktree Isolation Recommended** — New Worktree is the recommended default | flow design §11 |
| DD5 | **Checklist Before Tasks** — checklist after plan and before tasks, so gaps fixed before tasks generated | flow design §11 |
| DD6 | **Vendor Changes In Scope Retired For This Deliverable** — R1 supersedes D29 for this plugin | flow design §11 |
| DD7 | **Existing Stack Is Evidence Not Baseline** — adapter/writeback are evidence; retirement is a separate decision | flow design §11 |
| DD8 | **Bridge Runs In A Dispatched Subagent** — writing-plans dispatched as subagent with explicit model `opus` at `medium` effort (was `sonnet`; Plan Writer Tier row) | flow design §11 |
| DD9 | **Compaction Hook Only If The Compaction Test Fails** — SessionStart hook added only if T5 fails | flow design §11 |
| DD10 | **Converge Offered Only In Full** — Converge Question Seam (S5) in Full flow only | flow design §11 |
| DD11 | **Conditional Clarify In Lean Flows** — clarify in Spec to Build and Spec Kit Plan Only only while markers remain | flow design §11 |
| D51 | **Tested Next-Step Script** — operator decision, 2026-09-24: ship `flow-next`, reversing the design's original zero-code rule for this one script | flow design §14.1; `findings/operator-flow-architecture/high-18-operator-decisions-conditional-flows.md` |
| D52 | **Haiku Plan Check by General-Purpose Dispatch** — operator decision, 2026-09-24: haiku-pinned general-purpose subagent checks the plan before every handoff to SDD | flow design §14.2; `findings/operator-flow-architecture/high-18-operator-decisions-conditional-flows.md` |
| D53 | **Propose One Start Point** — operator decision, 2026-09-24: flow proposes a single start point, both for a mid-flow start on existing artifacts and for resume from an unreadable record | flow design §14.3; `findings/operator-flow-architecture/high-18-operator-decisions-conditional-flows.md` |
| D54 | **Haiku and Sonnet Only** — operator decision, 2026-09-24: every dispatched agent runs on Haiku or Sonnet; does not change D52 (already haiku) or DD8 (sonnet, already allowed) | `findings/operator-flow-architecture/high-19-operator-decision-haiku-sonnet-only.md` |
| D55 | **Re-Run Recommender Approved** — operator decision, 2026-09-26: accepted the recommended answer to all seven open questions on rule v3 (size classes, diff baseline, checkbox-flip, commit discipline, specify default, post-build restart, converge scope) | flow design §14.4; `findings/operator-flow-architecture/high-20-operator-decision-rerun-recommender.md` |
| D56 | **Opus Guidance In Delivered Flow Only** — operator decision, 2026-09-26: the delivered plugin may recommend Opus at solution design and the final whole-branch review; this repo's own dispatch stays under D54; carried by Sequential Build Statement At Build Seam (FR-066), Design-Point Model Guidance (FR-067), Build-Point Model Guidance On SDD Path (FR-068), and design §15 | `findings/operator-flow-architecture/high-21-operator-decision-opus-delivered-flow-only.md` |
| D57 | **Split Landing: Fix 009, Parallel Later** — operator decision, 2026-09-26: cheap round-26 fixes amend 009 before Build; real parallel execution becomes its own concept after a spike | flow design §15; `findings/operator-flow-architecture/high-28-operator-decisions-improvement-design.md` |
| D58 | **Model Guidance At Two Seams** — operator decision, 2026-09-26: flow suggests `/model opus` before solution design and a cheaper model at build handoff; recorded in the stage row's Note | flow design §15.2; `findings/operator-flow-architecture/high-28-operator-decisions-improvement-design.md` |
| D59 | **TDD Plan-Time Check** — operator decision, 2026-09-26: bridge brief names test-driven-development; Haiku Plan Check flags tasks with no failing-test step; evidence only, no build-time gate | flow design §15.3; `findings/operator-flow-architecture/high-28-operator-decisions-improvement-design.md` |
| D60 | **Parallel Run Dropped From 009** — operator decision, 2026-09-26: narrows D57 — no `dispatching-parallel-agents` option and no parallel-note in 009; only the Build Seam sequential sentence (FR-066) and the §12 follow-up remain | flow design §15.1; `findings/operator-flow-architecture/high-29-operator-clarifications-round26.md` |
| D61 | **Scripted Plan Check Criteria** — operator decision, 2026-09-26 (round 26 remediation), after the round-26 adversarial review's final ruling and a real-content probe: `flow-next` gains a deterministic plan-check mode for C1 and C2 (Scripted Plan Check Criteria, FR-072); the Haiku Plan Check (FR-052) narrows to judging only whether each `No failing test:` reason and each Invented Item is justified; C2 is decided at the task level, not the step level, per the probe's measured evidence | flow design §15.9; `findings/operator-flow-architecture/high-30-operator-decisions-final-remediation.md`; `research/round26-flow-adversarial-review/11-plan-check-script-probe.md` |
| D62 | **Opus Dispatch By Operator Approval** — operator decision, 2026-09-29: `require_explicit_model.py` hook unregistered; prose-only rule — no silent Opus dispatch, operator approval required first; supersedes the hook enforcement of D12/D15/D54 | project `CLAUDE.md` § Dispatch tier |
| Size classes | **`none` / `minor` / `content` / `structural`** — the four change-size classes flow-next assigns to a re-run target's diff, with the checkbox-flip exception forcing `minor` | flow design §14.4.1 |
| Go-back Type A | **CRITICAL Analyze Finding Gate go-back** — operator names the owning stage to fix a CRITICAL analyze finding | flow design §14.4.3 |
| Go-back Type B (B1/B2/B3) | **Plan Review "Changes Needed" go-back** — B1 re-run bridge with notes, B2 edit the SDD plan in place (no bridge re-run), B3 go back to a named Spec Kit stage (bridge appended) | flow design §14.4.3 |
| Go-back Type C | **SDD stop/resume** — not a go-back; resume continues build from the first incomplete task | flow design §14.4.3 |
| Go-back Type D | **Converge Question forward branch** — not a go-back; Full-flow-only scheduled converge question after SDD's final review | flow design §14.4.3 |
| Go-back Type E | **Operator-initiated go-back at any other stage** — same cascade rule as A/B3, using the named target and its measured size | flow design §14.4.3 |
| O4 | **Post-build tasks re-run warning** — full T### regeneration and mandatory build restart from task 1 when a post-build cascade includes `tasks` | flow design §14.4.4 |
| O5 | **Converge as the post-build alternative** — append-only convergence phase in place of a tasks re-run, available only once the current tasks.md is fully implemented | flow design §14.4.4 |
| H1 | **Surfaced Invented Items** — Invented Items shown in plan-review question; marked inline where used | flow design §10 |
| H2 | **Preserved Task Granularity** — bridge keeps tasks.md decomposition unless several IDs must land in one commit | flow design §10 |
| T1 | **Install and Uninstall** — install/uninstall in isolated HOME; vendor file hashes; two host behaviour checks | flow design §10 |
| T2 | **Not Invoked** — plugin installed but flow skill absent; no hooks; stock vendor flows unchanged | flow design §10 |
| T3 | **Bridge Acceptance** — SDD task-brief slices all headings; every unchecked T### cited; on features 005 and 007 | flow design §10 |
| T4 | **Seam Pressure Tests** — writing-skills-style tests for S1, S5, S6; S1 override; stock brainstorming regression | flow design §10 |
| T5 | **Compaction Test** — force /compact mid-flow; verify next seam question still appears | flow design §10 |
| T6 | **End-to-End** — one real feature through Full, Superpowers Only, and Spec Kit Plan Only | flow design §10 |
| T7 | **Drift Test Proven on Nothing/Wrong/Right** — fails on mutated vendor copy; passes on stock; all three cases | flow design §10 |

## Requirements Identifiers (INTENT.md)

| Identifier | Descriptive name | Defined in |
|---|---|---|
| R1 | **Unmodified Vendors** — vendors must work unmodified after install | INTENT.md |
| R2 | **Standalone Use** — bridge installs and runs without requiring the rest of this repo's stack | INTENT.md |
| R3 | **Three Use Cases** — full lifecycle, SDD-only small project, Spec Kit plan only | INTENT.md |
| R4 | **Optional Flow Skill** — an optional operator-invoked skill that drives the whole flow | INTENT.md |
| R5 | **Thin and High Quality** — thinner surface than the adapter, at least equal measured quality | INTENT.md |

## Fix-Plan Identifiers (research/round28-pr5-code-review/FIX-PLAN.md)

Hyphenated `R-n` (operator rulings) and `A-n` (operator approvals) below are distinct from the
unhyphenated `R1`-`R5` Requirements Identifiers above and from the unhyphenated `A1`-`A14` attack
rows in `FIX-PLAN-attacks.md`. Amended 2026-10-10.

### Operator rulings and approvals

| Identifier | Descriptive name | Defined in |
|---|---|---|
| R-1 | **Stalled-Stage Resume Semantics** — for a `running`/`stopped` stage, re-emit as NEXT or report and exit without advancing; blocks Task 10 | FIX-PLAN.md §Operator rulings and approvals |
| R-2 | **Unreviewed-Component Reviewer Tier** — Opus with per-dispatch approval, or `review-sonnet-high`, for the 2 never-reviewed components; blocks Task 24 | FIX-PLAN.md §Operator rulings and approvals |
| R-3 | **Install Script Patch Target Returns To Operator** — conditional: only if Task 2 shows a project-local copy is not loadable; blocks Task 16 | FIX-PLAN.md §Operator rulings and approvals |
| R-4 | **Superpowers Pin Value** — which Superpowers version and SHA `supespec/config.toml` holds (CI pin lags installed 6.4.1) | FIX-PLAN.md; FIX-PLAN-attacks.md A4 |
| R-5 | **Step-5 Hook On Live Path** — whether `install-step5-hook.sh` (and, per review round 1, the brief composer and `mark_tasks.sh`) is on the 009 live-run path, given the staged-copy decision (D-e) vs. the INTENT non-goal on copying vendor files | FIX-PLAN.md; FIX-PLAN-attacks.md A5 |
| R-6 | **Gate Pattern Fallback** — plugin-shipped default `task_id_pattern` vs. documenting the adapter extension as a third install prerequisite; selects the branch of Task 27 | FIX-PLAN.md; FIX-PLAN-attacks.md A6 |
| R-7 | **Live-Run Load Mode** — `--plugin-dir plugins/supespec` (orchestrator recommendation for the first run) vs. marketplace install | FIX-PLAN.md; FIX-PLAN-attacks.md A8 |
| A-1 | **Opus Approval, Concurrency Review** — per-dispatch approval for `review-opus-high` on the `mark_tasks.sh` locking review (Task 17) | FIX-PLAN.md; FIX-PLAN-attacks.md A1, A9 |
| A-2 | **Opus Approval, Whole-Branch Review** — per-dispatch approval for the final `review-opus-xhigh` review over `git diff 33def6c..HEAD` | FIX-PLAN.md; FIX-PLAN-attacks.md A1, A2 |
| A-3 | **Approval To Write Under `~/.claude`** — approval for the marketplace install and uninstall hash test (Task 35) | FIX-PLAN.md; FIX-PLAN-attacks.md A8 |
| A-4 | **Second-Run Driver** — who drives the second independent live run (Task 34): a second fresh operator-started session, or operator opt-in for `orchestrate-sonnet-med` (MR-O1), which is expected to return BLOCKED because the flow skill is not model-invocable (renamed from Orchestrator Opt-In, review round 1) | FIX-PLAN.md |
| D-a, D-b, D-c, D-d, D-e, D-f | **Config Location, Mismatch, CI Pins, Branch Policy, Install Script Patch Target, Task-Marking Lock** — operator rulings already made, recorded in HANDOFF.md §8 | HANDOFF.md §8 |

### Findings and tasks added by the amendment

| Identifier | Descriptive name | Defined in |
|---|---|---|
| flow-next-C8 | **Gate ASK Absolute Path** — five `flow-next` ASK lines (262, 1064, 1073, 1080, 1096) print absolute paths, contradicting the "no absolute paths" contract | FIX-PLAN.md Task 26; readiness audit §4 point (b) |
| Task 0 | **GitHub Actions Billing** — operator action so CI runs at all; exit check is a non-empty `steps` list on a run for the pushed head | FIX-PLAN.md |
| Task 3.n | **Confirmed LOW Follow-Up Tasks** — numbering rule for LOW findings confirmed by Task 3 (`3.1`, `3.2`, ...) | FIX-PLAN.md Task 3 |
| Task 26 | **Gate ASK Absolute Path (flow-next-C8)** | FIX-PLAN.md |
| Task 27 | **Gate Pattern Fallback** — conditional on R-6; branch (a) default pattern, branch (b) documented prerequisite | FIX-PLAN.md |
| Task 28 | **Pre-Commit All Files In A Clean Clone** | FIX-PLAN.md |
| Task 29 | **Live-Run Harness** — `supespec/live-run/make-scratch-repo.sh` | FIX-PLAN.md Phase 8 |
| Task 30 | **Spec Kit Stages On A Throwaway Feature** | FIX-PLAN.md Phase 8 |
| Task 31 | **Bridge On The Real Generated Plan** | FIX-PLAN.md Phase 8 |
| Task 32 | **Build, SDD Loop On The Real Plan** | FIX-PLAN.md Phase 8 |
| Task 33 | **Reconcile, Finish And Independent Diff Review In The Scratch Repo** (the Stage Catalogue has no `verify` stage) | FIX-PLAN.md Phase 8 |
| Task 34 | **Second Feature, Second Independent Run** — a `wordcount` CLI driven by a fresh orchestrating agent | FIX-PLAN.md Phase 8 |
| Task 35 | **Install And Uninstall Hash Test** — quickstart Scenario 2, conditional on A-3 | FIX-PLAN.md Phase 8 |
| Task 36 | **Drift Test Against Fresh Installs** — local nothing/wrong/right proof; not folded into Task 22 | FIX-PLAN.md Phase 7 |
| Go/no-go gate | **Live-Run Go/No-Go Gate** — checklist ticked before Task 29 starts | FIX-PLAN.md Phase 8 |

### Attack-record dispositions (FIX-PLAN-attacks.md)

| Identifier | Descriptive name | Defined in |
|---|---|---|
| A1 | **Executor Tier Contradiction** | FIX-PLAN-attacks.md |
| A2 | **Wrong Diff Base** | FIX-PLAN-attacks.md |
| A3 | **CI Unverifiable Until Billing** | FIX-PLAN-attacks.md |
| A4 | **Buried Pin Decision** | FIX-PLAN-attacks.md |
| A5 | **Patch Target vs Intent Non-Goal** | FIX-PLAN-attacks.md |
| A6 | **Gate Needs Adapter Extension In Target Repo** | FIX-PLAN-attacks.md |
| A7 | **Gate ASK Absolute Path** | FIX-PLAN-attacks.md |
| A8 | **Flow Plugin Not Installed; Install Mode Contradiction** | FIX-PLAN-attacks.md |
| A9 | **Unspecified Concurrency Test** | FIX-PLAN-attacks.md |
| A10 | **Pre-Commit All-Files Never Run** | FIX-PLAN-attacks.md |
| A11 | **Live Run Has No Tasks** | FIX-PLAN-attacks.md |
| A12 | **Task Numbering Collision** | FIX-PLAN-attacks.md |
| A13 | **Validator Tier Unnamed** | FIX-PLAN-attacks.md |
| A14 | **Second Findings Tree** (withdrawn) | FIX-PLAN-attacks.md |

### Added by review round 1 (2026-10-10)

| Identifier | Descriptive name | Defined in |
|---|---|---|
| R-8 | **Index-Absent Behaviour** — what the finder does when the plugin index (`installed_plugins.json`) is absent or holds no applicable record. RULED 2026-10-10: "Fail with a clear error" (fail closed, naming the index path; see OPERATOR-RULINGS-2026-10-10.md). Narrowed in review round 2 (was Active Install Selection Rule): which record is active and where the index lives under `ADAPTER_PLUGIN_CACHE_ROOT` are stated facts in Task 7 per the binding tiebreak `FIX-PLAN-review-3-tiebreak.md`; blocks Tasks 7, 8, 36 | FIX-PLAN.md; FIX-PLAN-review-3-tiebreak.md Q1(c) |
| R-9 | **Adapter Config Source In Target Repos** — what the adapter and the config reader do in a repo with no `supespec/config.toml`. RULED 2026-10-10: "Ship inside the plugin" (the vendor-version config ships inside the plugin and is found through the plugin root; the adapter extension falls back to its own `config/defaults.json` with a visible warning when the plugin is absent; see OPERATOR-RULINGS-2026-10-10.md). Options considered: (a) fall back to the adapter's `defaults.json` with a warning, (b) adapter keeps its own config, (c) an install step writes the file, (d) skip the version gate with a warning (option (d) restored in review round 2); blocked Tasks 6, 7, 27(b), 29 `--with-adapter` | FIX-PLAN.md; FIX-PLAN-review-3-tiebreak.md Q2 |
| R-10 | **Test 8.2 Disposition** — fix or remove the always-skipping `test_flow-next.sh` Test 8.2; blocks the Test 8.2 part of Task 20 | FIX-PLAN.md; FIX-PLAN-review-1.md A-15 |
| R-11 | **Bridge Dispatch Tier In Live Run** — run the shipped bridge as written (`general-purpose`, model `sonnet` / `haiku`) or substitute `plan-sonnet-high` (MR-P1); blocks Task 31's executor. Historical description of the earlier ruling: the Plan Writer Tier row supersedes it in part (the writer is now `opus` at `medium` effort) | FIX-PLAN.md; FIX-PLAN-review-1.md A-06 |
| Task 37 | **INTENT Criteria 2 And 4 Re-Check** — Not Invoked (zero passive footprint) and seam pressure tests re-run at current HEAD | FIX-PLAN.md Phase 8 |
| Phase 8 closing review | **Scoped Closing Review After Phase 8** — `review-sonnet-high` over the diff since the Verify whole-branch review | FIX-PLAN.md Phase 8 |
| R1:A-01 .. R1:A-20, R1:W-01 .. R1:W-17 | **Plan Review 1 findings and withdrawn attacks** — prefixed `R1:` to distinguish from approvals `A-1`..`A-4` and attack rows `A1`..`A14`; named one by one in the dispositions file | FIX-PLAN-review-1.md; FIX-PLAN-review-dispositions.md |
| R2:B-1, R2:B-2, R2:S-1 .. R2:S-11, R2:N-1, R2:W-1 .. R2:W-9 | **Plan Review 2 findings and withdrawn attacks** — prefixed `R2:`; named one by one in the dispositions file | FIX-PLAN-review-2.md; FIX-PLAN-review-dispositions.md |
| DISP-E1 | **HANDOFF Path Ambiguity** — the plan said `HANDOFF.md` while the repo root holds a superseded file of that name; the live file is `research/round28-pr5-code-review/HANDOFF.md` | FIX-PLAN-review-dispositions.md |

### Added by review round 2 (2026-10-10)

| Identifier | Descriptive name | Defined in |
|---|---|---|
| R3:Q1, R3:Q2 | **Binding Tiebreak Rulings** — the Opus tiebreak's rulings on active-install resolution (Q1: BLOCKING, parts (a) and (b) author-mechanical, part (c) operator ruling R-8) and adapter config source (Q2: SHOULD-FIX, script-relative lookup author-mechanical, ruling R-9) | FIX-PLAN-review-3-tiebreak.md |
| R4:B-1, R4:S-1 .. R4:S-13, R4:N-1 .. R4:N-8 | **Opus Re-Review Findings (round 1 result)** — prefixed `R4:`; named one by one in the dispositions file, section Round 2 | FIX-PLAN-review-4-opus-rereview.md; FIX-PLAN-review-dispositions.md |
| Task 7 stated facts | **Active-Install Stated Facts** — cache root, index location, safety clauses, exact-match active-record rule (a hypothesis with a pre-step), script-relative config lookup | FIX-PLAN.md Task 7 |
| `.live-run-state-pointer` | **Run-State Pointer File** — one-line file in the scratch repo root (excluded via `.git/info/exclude`) holding the absolute path of `00-run-state.md`, so a session rooted at the scratch repo can find it after `/clear` | FIX-PLAN.md Phase 8 intro |

### Added by operator rulings (2026-10-10)

R-1 through R-11 and A-1 through A-4 above are now answered; the answers are recorded in
`research/round28-pr5-code-review/OPERATOR-RULINGS-2026-10-10.md`.

| Identifier | Descriptive name | Defined in |
|---|---|---|
| — | **Tick-In-Task Write-Back** — every plan task ends with one fixed step that flips that task's own task IDs in `tasks.md` and commits it with the task's code; run by SDD's own implementer | OPERATOR-RULINGS-2026-10-10.md (Older Tools On The Live Path, R-5); progress-tracking-research/report.md section 1 |
| — | **Read-Only Reconcile Check** — the flow's end-of-build reconcile step no longer writes; it lists unfinished plan-cited tasks and any non-checkbox change to `tasks.md` since the bridge commit, and asks the operator about each | OPERATOR-RULINGS-2026-10-10.md (R-5); progress-tracking-research/report.md section 1 |
| — | **Ship Agent Definitions With The Plugin** — operator ruling "Do not ship (Recommended)": no agent definitions or routing table in the plugin | OPERATOR-RULINGS-2026-10-10.md; routing-integration-research/report.md |
| — | **Pin Effort Per Dispatch** — operator ruling: the bridge pins reasoning effort on each subagent dispatch and declares the minimum Claude Code version that supports it | OPERATOR-RULINGS-2026-10-10.md; routing-integration-research/report.md |
| — | **Plugin-Shipped Vendor Config** — the vendor-version config ships inside the plugin and is found through the plugin root; amends Config Location and Format (D-a); the adapter extension falls back to its own `config/defaults.json` with a visible warning when the plugin is absent | OPERATOR-RULINGS-2026-10-10.md (Adapter Config Source In Target Repos, R-9) |
| — | **Dispatch Routing Rule 2026-10-10** — every implementation task: Sonnet-medium executor (`exec-sonnet-med`) then Opus-low review (`review-opus-low`) before the next task; diagnosis and research-only tasks keep their own agents; the two Opus high-tier reviews run after all fixes have landed and passed their individual reviews | OPERATOR-RULINGS-2026-10-10.md (Dispatch Routing Rule 2026-10-10; Opus Approvals, A-1 and A-2) |
| — | **Operator-Approved Residual Flip** — the question of who ticks a task box after the read-only end-of-build check lists a still-open task and the operator says it is complete; ruled: no after-the-fact flip by anyone (derived reading, to be confirmed by the plan reviewer) | OPERATOR-RULINGS-2026-10-10.md (entry 19) |
| — | **Reconcile Check Home** — where the read-only reconcile check lives; ruled "New script mode": a new `flow-next --reconcile-check` mode, with an amendment to `contracts/flow-next-cli.md` | OPERATOR-RULINGS-2026-10-10.md (entry 20) |
| — | **Adapter Plugin Detection** — how the adapter finds the plugin's shipped config; ruled "Look up the plugin index": the plugin-index record for `supespec@supespec`, same exact-match rule as the Superpowers lookup | OPERATOR-RULINGS-2026-10-10.md (entry 21) |
| — | **Pinned Effort Values** — the reasoning-effort value the bridge pins on each subagent dispatch; plan writer at medium, Haiku plan check with no effort pin (a probe confirms) | OPERATOR-RULINGS-2026-10-10.md (entries 15 and 22) |
| — | **Plan Writer Tier** — the model the bridge's plan-writer subagent runs on; ruled "Writer: Opus medium, shipped" (changed from Sonnet, for all users; supersedes in part the Bridge Dispatch Tier In Live Run ruling) | OPERATOR-RULINGS-2026-10-10.md (entry 22) |
| — | **Live Build Agent Selection** — which models the live run's build stage (SDD inside the scratch repo) uses; ruled "Run it as the flow invokes it": the flow and Superpowers choose, the run records actual models, Task 32 does not force repository routing | OPERATOR-RULINGS-2026-10-10.md (entry 23) |
| — | **Complete Uninstall** — ruled "Fix Uninstall to completely remove": the uninstall removes plugin, marketplace registration and cache copy, and the test proves the home files match the before-snapshot | OPERATOR-RULINGS-2026-10-10.md (entry 24) |
| — | **Existing Marketplace Registration Collision** — the operator's real home already registers a `supespec` marketplace (source: the main checkout, supplying `supespec-plan@supespec`), colliding with this worktree's marketplace name; ruled "Remove it completely. It is superseded by this plugin version" (plan consequence: removal is the first step of Task 35, before-state saved first; `plugins/supespec-plan/` and retirement of the older stack not covered) | OPERATOR-RULINGS-2026-10-10.md (entry 25) |
| — | **Cache Copy After Uninstall** — Claude Code clears an uninstalled plugin's cache folder itself after 7 days; ruled "Accept it, report it": expected residue, listed in the evidence; refines Complete Uninstall | OPERATOR-RULINGS-2026-10-10.md (entry 26) |
| — | **Re-Run Option At The End-Of-Build Check** — the read-only check's question offers three answers: re-run the open tasks through the build stage, leave them open with a reason, or stop; ruled "Add re-run option"; completes the answer set of Operator-Approved Residual Flip | OPERATOR-RULINGS-2026-10-10.md (entry 27) |
