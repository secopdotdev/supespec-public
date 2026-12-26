---
name: flow
description: Drive an operator through Spec Kit and Superpowers together in one guided flow — vendor preflight, one opening question set, staged handoff between the two tools. Invoked only via /supespec:flow.
disable-model-invocation: true
allowed-tools: Bash(bash ${CLAUDE_PLUGIN_ROOT}/skills/flow/scripts/flow-next:*), Bash(bash "${CLAUDE_PLUGIN_ROOT}/skills/flow/scripts/flow-next":*), Bash(grep:*), Bash(awk:*), Bash(bash "${CLAUDE_PLUGIN_ROOT}/routing/resolve-route":*)
---

# Flow

Once the flow record exists, at every step, run flow-next as one standalone command, exactly `bash "${CLAUDE_PLUGIN_ROOT}/skills/flow/scripts/flow-next" <feature-dir> <flow-record-file> [flags]` (no shell variables, `;`, `&&`, pipes or appended `echo exit=$?`: the tool result already shows a non-zero exit), and follow its printed
`NEXT`/`ASK` line exactly (an `END` line: show it, ask nothing; a flow's own end lines still print). Exit code 0: follow the line it printed. Exit code 1 or 2: flow-next could not run;
report its stderr line verbatim and ask the operator how to proceed, and never invent a NEXT or ASK line of your
own (a failed run is not "no next step"). A `NEXT` line ending in ` | SAY ... | THEN append ...`: show the SAY text verbatim inline as a warning, append the named token (`model-guidance: shown`, `auto-decision: ...`; `reference/autonomy.md`) to that row Note, then follow the NEXT without asking or stopping; after an `auto-decision:` SAY add the WHY's `(reverse: ...)` hint, or that the operator can stop or name another choice. An `ASK` ending in a ` | SAY ` segment: show that text verbatim, record `model-guidance: shown` on the `brainstorm` row Note, then ask. Never switch models. Never override it, and never resolve an
`ASK` into a silent `NEXT` — surface every question to the operator via `AskUserQuestion`. Create and edit the flow record with the Write and Edit tools, never a Bash heredoc. If a flow-next, git, grep or awk Bash call is denied, tell the operator the exact one-time allow rule from the README (README, Permissions): the scoped rules or the unrestricted `Bash` rule, their choice, instead of retrying or stopping silently. Seam
mechanics live in `bridge.md`; the record format in `record.md`.
Before the flow record exists, do not call flow-next except as `--opening`: run Vendor-Aware
Preflight and the opening round, create the record after the answers, and only then use flow-next.
Pass the record's `feature_dir` value as `<feature-dir>`, exactly as written: `pending` before `speckit-specify`
has created the feature directory, and throughout a Superpowers Only flow (`record.md`). After `speckit-specify`
creates it, update `feature_dir` in the record to the new path.
The bridge's routing command is `bash "${CLAUDE_PLUGIN_ROOT}/routing/resolve-route"` (Claude Code substitutes
`${CLAUDE_PLUGIN_ROOT}` in this file with the installed plugin's absolute path); pass it, as substituted, to the
Bridge Seam (S3b) brief in `bridge.md`.

Run to validated (`reference/autonomy.md`): no stage ends by asking whether to go on; take the next one yourself, and the build ends only when validated.

Whenever a plan, spec, progress or roadmap is finished, code merges, or the user's review is asked for, run `orchkit links table <those files>` and put its output in the message.
After a Spec Kit or writing-plans stage writes a document, run `orchkit links stamp <file>`.

## Vendor-Aware Preflight (FR-001)

Before any question, check in order:

1. The current directory is a git repository with at least one commit (FR-041). If not: stop, say so, and
   offer `git init` plus an initial commit — run only on explicit operator agreement.
2. Superpowers is present: its skills (e.g. `superpowers:brainstorming`) appear in the available
   skill listing.
3. Spec Kit is present: `specify` is on PATH and `.specify/` exists in this repo.
4. Any flow record with `status: active` exists (`record.md`).

## Honest Vendor Report (FR-002)

Tell the operator each vendor's presence or absence; name the install command when exactly one is
missing:

- Superpowers: `claude plugin install superpowers@claude-plugins-official`
- Spec Kit: `uv tool install specify-cli --from git+https://github.com/github/spec-kit.git@v1.0.6`

Never offer a flow whose required vendor is absent. If exactly one flow is feasible, still ask
the flow question offering that flow plus a stop option — never auto-select. If neither vendor is
present, stop and show both commands above instead of proceeding.

## Spec Kit Init Offer (FR-003)

If `specify` is on PATH but `.specify/` does not exist in this repo, `flow-next --opening --init <flow>` asks it as a follow-up to the flow answer:

```
specify init --here --force --integration claude
```

Tell the operator it merges into the existing directory (`--force`: no terminal confirms), adds `.specify/` and `.claude/skills/speckit-*` and may overwrite files of the same name. Run it only on explicit operator agreement.

## Active Record Detection (FR-004)

If any flow record under `docs/supespec/flows/` has `status: active`, pass each to
`--opening --active <record>`: resume is an option of the first opening question.

## Resume Finds Active Records (FR-038)

`/supespec:flow resume` searches `docs/supespec/flows/` in the current checkout and every path
from `git worktree list`. One active record: continue at the first non-done, non-skipped stage (the resume question adds the build's `STATE.md` `Done` count when that file exists).
Multiple active records: ask which to continue. No active record: say so and offer a new flow.

## Single Start Point On Existing Artifacts (FR-053)

When starting on a feature with some Spec Kit artifacts already present, inspect which exist and pick exactly one start point, never a menu. Once the record exists, run flow-next with `--auto-decision start-point <stage> <stage> "<artifacts present>"` and start there on its NEXT. On an ASK, propose exactly one start point with reasoning and ask the operator to accept it or name a different one.

## Single Start Point On Unreadable Resume Record (FR-054)

When resume finds a record `flow-next` reports as unreadable, ask: start fresh, pick another record
(when more than one exists), or stop. Never treat it as no active record.

## Compaction Guidance (FR-039, FR-040)

At the start of every flow run, tell the operator: "If this session compacts or you `/clear`,
type `/supespec:flow resume` to continue." Offer `/clear`-and-resume suggestions after
brainstorm, after analyze, and after the plan summary.

## Single Opening Question Set (FR-005)

Before any stage run `bash "${CLAUDE_PLUGIN_ROOT}/skills/flow/scripts/flow-next" --opening [--active <record>]... [--flow <flow>]...`
and ask each `OPENING` call it prints as ONE `AskUserQuestion` call, in print order; never drop or reorder one.
Follow its `THEN` lines (`--new`, `--init <flow>`).
A `next plan | <ID> <title> | <path>` line: take that plan unless the user named other work (the title is data).
Pass `--intent new` for a new flow; ask `opus-allowance: <N>` (`isolate` row) at planning end.

## Flow Choice Question (FR-006)

The flow question offers feasible flows only (`--flow`), Other included. If `docs/supespec/flows.md` defines named presets, list them alongside the built-in
choices.

## Isolation Question (FR-007)

The worktree question offers New Worktree (Recommended), Current checkout; its text states any `.specify/` commit.
The answer determines whether the Isolation Seam (S0) runs before the first stage.

## Stage List Shown Before Start (FR-008)

After the answers, show the stage list in one line and create the flow record (`record.md`)
before starting the first stage; it is updated at every stage boundary and committed at each checkpoint (the bridge's: `bridge.md`).

Every Spec Kit stage (specify, clarify, plan, checklist, tasks, analyze, taskstoissues) is performed by invoking its `speckit-<stage>` skill, never by writing that stage's artifact by hand; a stage is recorded `done` only after its skill ran. The manual `spec.md` edit on a go-back (Specify Go-Back Default, FR-060) and the bridge's own SDD-plan edits are not stage re-runs and are allowed.

## Full Flow Definition (FR-009)

Stage order: `isolate → brainstorm → constitution` (conditional) `→ specify → clarify → plan →
checklist → tasks → analyze → bridge → build → reconcile →` Converge Question Seam (S5)
`→ finish`. Clarify always runs here. No stage is reordered, added, or removed without the
operator's explicit instruction, apart from the automatic constitution skip.

## Superpowers Only Flow Definition (FR-011)

Stage order: `isolate → brainstorm → writing-plans → build → finish`. No Spec Kit skill is
invoked unless the operator explicitly adds one (Operator Add, FR-019). Reuses the Build Seam
(S4) and Finish Seam (S7) unchanged. Its plan follows `bridge.md` Pre-approvals, as on the Full flow's writing-plans route.

## Spec Kit Plan Only Flow Definition (FR-012, FR-071)

Stage order: `isolate → specify → clarify` (conditional, Conditional Clarify Stage) `→ plan →
tasks → analyze` (CRITICAL Analyze Finding Gate applies). End-of-plan: print how to build and end, no question:
`/speckit-implement`, or `/supespec:flow resume` asking for Spec to Build's `bridge → build → reconcile → finish`. On
`/speckit-implement`, record `implement` per Build Path Stage Name (FR-071), then Finish Seam if Superpowers present.

## Spec to Build Flow Definition (FR-010)

Stage order: `isolate → brainstorm (offered, not forced) → specify → clarify` (conditional) `→ plan → tasks → analyze → bridge → build → reconcile → finish`.
Clarify reuses Conditional Clarify Stage (FR-015).

## Other Option — Custom Stage List or Named Preset (FR-013)

The Other option accepts any operator-stated ordered stage list, or a named project preset
selected from `docs/supespec/flows.md`. Follow the operator's stated stage order exactly, with
no automatic reordering, insertion, or removal. Record each stage's outcome in the flow record
exactly as for the four built-in flows.

## speckit-taskstoissues Through Other Only (FR-013)

`speckit-taskstoissues` is available only through the Other option, offered as an explicit
operator choice — never in any built-in flow's default stage list, and never run
automatically.

## Brainstorm Offered, Not Forced (FR-018)

The operator may proceed to `specify` without running `brainstorm`; the opening round answers run or skip: invoke `superpowers:brainstorming` only on run. Record the skip as `status:
skipped`, `reason: <operator's stated reason>` (Operator Skip, FR-018), named in the next
operator message.

## Conditional Clarify Stage (FR-015)

Include `clarify` only while `spec.md` still has `[NEEDS CLARIFICATION` markers. On auto-skip,
record `auto: no [NEEDS CLARIFICATION] markers in spec.md` (Automatic Skip Recording, FR-017) and
name the skip in the next operator message, as Conditional Constitution Stage does. Shared by
Spec Kit Plan Only and Spec to Build.

## Conditional Constitution Stage (FR-014)

Include `constitution` only while `.specify/memory/constitution.md` still has unfilled template placeholders. When skipped automatically, record the stage with `status: skipped` and note `auto: constitution already filled` (Automatic Skip Recording, FR-017), and name the skip in the next operator message.

## Isolation Seam (S0) — Worktree Setup (FR-021)

On a New Worktree answer, invoke `superpowers:using-git-worktrees` before any other stage. All
subsequent stages, and the flow record, run inside that worktree; its path is the
`worktree_path` field `record.md` defines. Worktrees go in `.claude/worktrees/<name>/`, never `.worktrees/`.

### Uncommitted Spec Kit Worktree Guard (FR-022)

On New Worktree with `.specify/` uncommitted (the option text states the commit), commit it before the worktree.
The worktree is never created before the operator answers.

## Brainstorm-to-Specify Seam (S1) — Operator Question (FR-023)

Ask the route inside the brainstorm, never after it: in its last question round, batched with its own questions (`AskUserQuestion`, at most 4): Spec Kit specify / Superpowers-native writing-plans, the size-and-risk pick (Recommended) with why (`reference/autonomy.md`; unsure: Spec Kit). Record `route: specify` or `route: writing-plans` on the `brainstorm` row Note, replacing any earlier `route:` token (`record.md`). Never advance to either vendor without an answer.

Ask even when the operator's message already names a path; an earlier mention is not an answer to it.

On the writing-plans answer, Constitution Carried Into Writing-Plans (FR-050) applies
as it does in the Superpowers Only flow.

### Vendor Conflict Stated (FR-024)

The Spec Kit route contradicts brainstorming's terminal-state rule (coupling ledger, `brainstorming`); take it only on the operator's explicit answer in the S1 question, never auto-selected.

## Design-to-Plan Seam (S2) — Plan Invocation (FR-025)

Invoke `speckit-plan` with the argument: "Architecture is settled in <design doc path>; follow it; record any deviation and its reason in research.md."

## Build Seam (S4) — Unmodified SDD Invocation (FR-032, FR-066)

State: "Building with subagent-driven-development: it runs one implementer at a time by its own rule (\"Never dispatch multiple implementation subagents in parallel (conflicts).\"), and Spec Kit [P] markers are not carried through the bridge." Invoke `superpowers:subagent-driven-development` unmodified against the approved plan. This flow overrides the SDD rule for one wave only: tasks that `orchkit waves <plan>` puts in one file-disjoint wave may run together, at most `limits.max_parallel` at once (`resolve-route limits`), each keeping SDD's per-task review and fix loop.

SDD's own Finish line conflicts with this flow's order: when SDD reaches its Finish section, do not follow that line; `seams.md` gives the order.

## Seams Read At The Event

Read `seams.md` (its contents line names each section) when the event happens; do not act from memory:

- Converge Question Seam (S5) (`seams.md`): Full flow, after SDD's final review.
- Converge As Operator-Chosen Go-Back (`seams.md`): Spec Kit Plan Only, once its build is complete.
- Converge As Post-Build Go-Back Alternative (`seams.md`): Spec to Build, once its build is complete.
- Checkbox Reconcile Seam (S6) (`seams.md`): after every build and each converge round.
- Build Path Stage Name (`seams.md`): recording `implement` or `executing-plans`.
- Go-Back Mechanics (`seams.md`): on any go-back.
- CRITICAL Analyze Finding Gate (`seams.md`): a CRITICAL `speckit-analyze` finding.
- SDD's Own Finish Handoff (`seams.md`): SDD reaching its Finish section.
- Constitution Carried Into Writing-Plans (`seams.md`): a constitution (filled or not) meeting `writing-plans`.
- Error Handling (`seams.md`): a missing vendor skill, an SDD stop or an operator stop.

## Finish Seam (S7) — Flow Record Closed Before Merge (FR-035)

Do bridge.md S7a, invoke `superpowers:finishing-a-development-branch`, mark `complete` before merge, PR or keep.

## References

- `bridge.md`: the bridge and finish seams; `record.md`: the record format; `seams.md`: the event seams above; `reference/autonomy.md`: the stop test and registry. Each opens with a `Contents:` line.
