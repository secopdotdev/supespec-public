# Flow Record Template

This is the template for flow records created at `docs/supespec/flows/<YYYY-MM-DD>-<slug>.md`.

With `isolation: worktree` the record starts in the main checkout; once `isolate` is `done`, `flow-next` moves it (if untracked) into the worktree and its WHY says so: use that copy.

Contents: Frontmatter; Stage Table; Go-Back Mechanics; Example Record; Example with Go-Back Cycle.

## Frontmatter

### Required on every record

```yaml
status: active           # active | complete | abandoned
flow: Full              # Full | Superpowers Only | Spec to Build | Spec Kit Plan Only | Other
isolation: worktree     # worktree | checkout
worktree_path: ""       # relative to the main checkout, never absolute; "" when isolation: checkout
feature_dir: specs/NNN-feature-slug/   # or `pending` until speckit-specify has created the directory
started: 2026-09-24
updated: 2026-09-24
```

The record is committed, so it holds no absolute path. `worktree_path` is the worktree relative to the main checkout
(the first entry of `git worktree list`), for example `.claude/worktrees/<name>`; `flow-next` resolves it from there.

### `feature_dir: pending` (before specify, and throughout Superpowers Only)

`pending` is the pre-specify value of `feature_dir`. `speckit-specify` creates the feature directory, so
until it has run (the isolate, brainstorm and constitution stages, and the Brainstorm-to-Specify Seam (S1)
state "brainstorm done, specify pending") no Spec Kit directory exists. Write `feature_dir: pending` when the
record is created in that state, and pass `pending` to `flow-next` as its `<feature-dir>`. The rule:
update `feature_dir` after `speckit-specify` creates it, to the new `specs/NNN-feature-slug/` path, in the same step
that marks `specify` done. A Superpowers Only record never creates a Spec Kit directory, so it keeps
`feature_dir: pending` throughout. `flow-next` in normal mode accepts `pending` (or any path that does not
exist yet); the Sliceability and Coverage Gate, `--plan-check`, `--reconcile-check` and `--measure-rerun`
read `spec.md`, `tasks.md` or the plan from the directory and exit 1 if it does not exist.

### Optional: Bridge Plan Path Persisted For Resume

Present once the Bridge Seam (S3) first produces the SDD plan; written once, repo-relative, never absolute:

```yaml
sdd_plan_path: docs/superpowers/plans/YYYY-MM-DD-<feature>.md
```

### Optional: Go-Back Cycle Fields

Present only during an open go-back cycle; all seven fields written together:

```yaml
go_back_target: <stage-name>
go_back_reason: "free text, quoted if contains ': ' or ' #'"
go_back_from: <stage-name>
go_back_prior_blob: <git blob SHA>
go_back_size: none | minor | content | structural
go_back_rerun_approved: none | <ordered stage list>
build_restart_reason: "free text, quoted if contains ': ' or ' #'"
```

**Quoting rule**: `go_back_reason`, `build_restart_reason`, and any frontmatter value containing `: ` or ` #` MUST be double-quoted. Example: `go_back_reason: "spec.md: needs rework"`.

## Stage Table

One row per stage in the flow's Stage Catalogue. Columns: `Stage`, `Status`, `Note`, `Artifact`.

```markdown
| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| specify | done | | spec.md |
| clarify | skipped | auto: no [NEEDS CLARIFICATION] markers | |
| plan | running | | |
```

### Status values

MUST be one of: `pending`, `running`, `done`, `skipped`, `stopped`.

### Note conventions

- **Skipped rows** (`Status: skipped`): `Note` MUST be non-empty using one prefix:
  - `auto: <condition>` — automatically-skipped conditional stage
  - `operator-dropped: "<reason>"` — operator dropped from re-run recommendation
  - `reason: <operator's stated reason>` — operator skip (Operator Skip, FR-018), e.g. skipping
    `brainstorm` and proceeding straight to `specify`

- **Non-skipped rows** (`Status: done`, `running`, etc.): `Note` may carry (in write order):
  - `model-guidance: shown` — written once the guidance has been shown to the operator (the inline SAY on the NEXT line, or the S1 ASK's SAY text), never at emission (FR-067, FR-068)
  - `route: specify` or `route: writing-plans` — the operator's answer to the route question, asked inside the brainstorm (0.7.0, `reference/autonomy.md`), written once on the `brainstorm` row (a brainstorm re-run removes the `route:` token first, and the new answer is written; on `route: writing-plans` the pending Spec Kit rows are replaced by the Superpowers Only rows); `flow-next` skips the Brainstorm-to-Specify ASK only for one `route: specify` token (a missing, repeated or unknown token asks)
  - `plan-accepted:<sha>` — written on the `bridge` row when the SDD plan is accepted, by default or by the operator (`<sha>`: the token `flow-next` names); removed before any plan re-run, edit or go-back; `flow-next` says the plan is approved by default, and names the token, unless it matches the plan file
  - `constitution-carried: <principle names>` — joined with `, `; or `constitution-carried: none found`; `constitution-carried: not filled` for an unfilled template
  - `auto-decision: <stop id> = <choice> (<reason>)` — a decision the flow took itself instead of asking, on the row it belongs to; the body contains no `; ` or `|`. Written once per (stop id, row): `flow-next` reads the row Note, prints NEXT with the token the first time and the stop's ASK the second time (`reference/autonomy.md` holds the stop registry)
  - `approved: all (<plan path>)` or `declined: all (<plan path>)` — a blanket answer to a pre-approval round for ONE plan (0.7.0, `reference/autonomy.md`), written on the `isolate` row; `flow-next --approval-check` reads it (the last token for the plan stands; two `isolate` rows count as none). A plan re-run does not remove it
  - `opus-need: <M>` — the Opus need the allowance answer was asked for (`flow-next --approval-round` prints it in a `THEN` line); written on the `isolate` row, the largest stands; the same need is not asked again;
  - `opus-allowance: <N>` — the operator's answer to the opening Opus allowance question (0.7.0, `reference/autonomy.md`), written once on the `isolate` row as the digit (`0` means no Opus is allowed); never written when the orchkit config sets `[approvals] opus_root_cause`. A resumed record that carries it is not asked again; a malformed token anywhere counts as absent, and a second digit token (written when several active records were each asked) is read, the last one standing
  - `plan-checked: <sha>` — written on the `isolate` row when the plan check passes (0.11.0; `<sha>` is the commit the plan was checked at, 7 to 40 hex digits); `flow-next --approval-round --record` counts the commits that touched the plan since it and prints `WARN plan changed since check: <k> commits` when `k` is above 0 (`reference/autonomy.md`). The last token stands; a plan re-run does not remove it, and a record without it warns nothing

- **Re-runs keep decisions**: a bridge, analyze or any other stage re-run removes only the tokens its own rule names (`plan-accepted`, `route:`) and keeps every `auto-decision:` token, so the once-only guard of `gate-failed` and `critical-analyze` is not reset and the retry cannot loop.

- **Multiple conventions**: join with `; ` in write order.

Example (two non-skip conventions): `model-guidance: shown; constitution-carried: I. Intent Is Authority`

### Stage names

Drawn from Stage Catalogue (design §4): `isolate`, `brainstorm`, `constitution`, `specify`, `clarify`, `plan`, `checklist`, `tasks`, `analyze`, `bridge`, `build`, `reconcile`, `converge`, `finish`, `writing-plans`, `implement`, `executing-plans`, `taskstoissues`. Amendment 2026-09-26 adds `executing-plans` to record which build path was chosen.

### Build Path Changes

When a go-back changes the build path (e.g., from `build` to `implement`), rename the existing row in the Stage Table rather than add a new one, and keep that row's existing `Note` unchanged (FR-071).

## Go-Back Mechanics

The mechanics below apply to every go-back cascade — Type A (CRITICAL Analyze Finding Gate),
Type B3 (plan changes needed, go back to a Spec Kit stage), and Type E
(operator-initiated go-back at any other stage).

### Diff Baseline Stored At Go-Back

When a go-back starts, store the target file's current git blob SHA in the flow record as
`go_back_prior_blob`. `flow-next --measure-rerun` diffs against this stored blob; for a record
written before this field existed, it falls back to `HEAD~1` (spec.md FR-061).

### Commit Before Re-Run Size Measurement

The stage's output MUST already be committed before `flow-next --measure-rerun` measures the
diff on it — this is in addition to the general per-checkpoint commit Flow Record Created and
Maintained already requires (spec.md FR-062).

### Every Re-Run Recommendation Is A Question

Every re-run recommendation from `flow-next --measure-rerun` is shown to the operator as a
question offering: accept the recommended set, drop stages from it (recorded with the operator's
stated reason, using the `operator-dropped` Note prefix above), or name a different starting
stage. If the operator drops every recommended stage, record `go_back_rerun_approved: none` and
continue from `go_back_from`; the same continue-from-`go_back_from` behavior applies when the
measured size is `none`. If a later stage in an already-approved set completes and the remaining
recommendation changes, show a new question rather than silently reducing the approved set. No
re-run recommendation is applied silently (spec.md FR-063): either the operator answers, or `flow-next`
accepts the recommended set as a logged default, once per go-back target row. That default is a `NEXT`
with an `auto-decision: go-back-rerun-set = re-run [<set>] (size <size>, ..., set of <n> stage(s))` token
(`reference/autonomy.md`): show its SAY line inline, append the token to the target row Note, record
`go_back_rerun_approved` as for an accepted answer, then run the set. A set that includes `tasks` once
the build has started is still asked. When the set cannot be measured (the target file is unreadable at
HEAD, the target has no canonical output file, or the repository root cannot be resolved) and the target
is a row of the record, `flow-next` prints a `go-back-unmeasured`, `go-back-target-unknown` or
`repo-root-unresolved` NEXT that re-runs the target stage, logged the same way. The second occurrence for
the same target row, a damaged record, or a target with no row prints the ASK: ask as before.

### Specify Go-Back Default (FR-060)

The default, non-destructive go-back target for a spec change is a manual edit of `spec.md`. A
fresh `/speckit-specify` re-run is offered only as an explicit alternative, never the default, and
is preceded by a warning that it overwrites `spec.md` with the template and loses all prior
content, including clarification answers. If the operator confirms the destructive re-run, the
resulting cascade matches the same size class a manual `spec.md` edit would produce (spec.md
FR-060).

### Artifact column

Empty for stages with no canonical output file (e.g. `checklist`). The `writing-plans` row holds the plan's repository path: `flow-next` reads the plan from it before `NEXT build` when the record has no `sdd_plan_path` (an empty Artifact there is a fail-closed ask).

## Example Record

```yaml
---
status: active
flow: Full
isolation: worktree
worktree_path: .claude/worktrees/supespec-flow-plugin
feature_dir: specs/009-supespec-flow-plugin/
started: 2026-09-24
updated: 2026-09-28
sdd_plan_path: docs/superpowers/plans/2026-09-24-supespec-flow-plugin.md
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| constitution | skipped | auto: constitution already filled | |
| specify | done | | specs/009-supespec-flow-plugin/spec.md |
| clarify | done | | |
| plan | done | model-guidance: shown | docs/superpowers/plans/2026-09-24-supespec-flow-plugin.md |
| writing-plans | done | model-guidance: shown; constitution-carried: I. Intent Is Authority | |
| build | pending | | |
| checklist | pending | | |
```

## Example with Go-Back Cycle

```yaml
---
status: active
flow: Full
isolation: worktree
worktree_path: .claude/worktrees/supespec-flow-plugin
feature_dir: specs/009-supespec-flow-plugin/
started: 2026-09-24
updated: 2026-09-28
sdd_plan_path: docs/superpowers/plans/2026-09-24-supespec-flow-plugin.md
go_back_target: plan
go_back_reason: "spec.md: needs deeper analysis on routing classifier"
go_back_from: build
go_back_prior_blob: abc123def456
go_back_size: content
go_back_rerun_approved: plan, writing-plans, build
build_restart_reason: "tasks re-run after recovery"
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| specify | done | | specs/009-supespec-flow-plugin/spec.md |
| clarify | done | | |
| plan | running | | docs/superpowers/plans/2026-09-24-supespec-flow-plugin.md |
| writing-plans | pending | | |
| build | pending | | |
| checklist | pending | | |
```
