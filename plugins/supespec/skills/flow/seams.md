# Flow Seams Read At The Event

On demand: `SKILL.md` points here. Read the section when its event happens (a converge or go-back, a build's end, a CRITICAL analyze finding, a stop), not before.

Contents: Converge Question Seam (S5) — Full Flow Only; Converge As Operator-Chosen Go-Back Outside Full Flow; Converge As Post-Build Go-Back Alternative; Checkbox Reconcile Seam (S6) — Tasks.md Updated After Build; Build Path Stage Name; Go-Back Mechanics; CRITICAL Analyze Finding Gate; Vendor Conflict Stated: SDD's Own Finish Handoff; Constitution Carried Into Writing-Plans; Error Handling.

## Converge Question Seam (S5) — Full Flow Only (FR-033)

Full flow only, after SDD's final review, do not ask (`reference/autonomy.md`, "Run to validated"): run `speckit-converge` once and say so. No new task: go on to finish. New tasks from converge re-enter the Bridge Seam for new unchecked IDs only, then build, reconcile and finish; list what a second converge would be for, without running it. First remove `plan-accepted` from the `bridge` row Note before re-bridging.

## Converge As Operator-Chosen Go-Back Outside Full Flow (FR-059)

Outside Full flow — once Spec Kit Plan Only's build is complete — offer `speckit-converge` as a go-back tool under the same condition/mechanism as
Converge As Post-Build Go-Back Alternative (FR-058), per Go-Back Mechanics,
distinct from the Full-only Converge Question Seam (S5). First remove `plan-accepted` from the `bridge` row Note before re-bridging.

## Converge As Post-Build Go-Back Alternative (FR-058)

Once Spec to Build's build is complete, offer `speckit-converge` to append a new phase without renumbering existing `T###` IDs; only the new phase re-runs the Bridge Seam, per Go-Back
Mechanics. Never offered while a build is in progress. First remove `plan-accepted` from the `bridge` row Note before re-bridging.

## Checkbox Reconcile Seam (S6) — Tasks.md Updated After Build (FR-034)

Run the reconcile-check only when the record's `feature_dir` is not `pending`; else (Superpowers Only, or the Full flow's writing-plans path) skip it without asking and without annotating the `build` row. After every such build and after each converge round, including when SDD stopped early, run `flow-next <feature-dir> <flow-record-file> --reconcile-check`, show its line verbatim; write and commit nothing to `tasks.md` or the plan; no answer to it marks a task complete. Open tasks: first the check prints `NEXT bridge` with an `open-tasks` token: take the `re-run the open tasks` route once; it asks only if tasks remain. Answers: `re-run the open tasks` re-enters the Bridge Seam for the still-unchecked IDs only, then the Build Seam, reconcile, and this question again (the route Converge uses, never the Go-back Type C resume); `leave open with reason` records the reason in the `reconcile` row `Note` and goes on to finish; `stop` marks the `reconcile` row `stopped`. Beyond-flips and late-commit questions (the latter when the plan was first committed after a tasks.md checkbox-tick commit; the first time a `late-plan-baseline` NEXT skips the comparison instead): `re-bridge` re-enters the Bridge Seam, `proceed with reason` records it in the `reconcile` row `Note`, `stop` marks the row `stopped`. An open-task question ending in `THEN append` gets it on the `reconcile` row Note. Skip after `implement`, recording `auto: /speckit-implement marks its own checkboxes`. First remove `plan-accepted` from the `bridge` row Note before any re-entry of the Bridge Seam.

## Build Path Stage Name (FR-071)

`executing-plans` joins `build`/`implement` in the Stage Catalogue as a chosen build path (see `record.md`). Record the row under whichever chosen; a go-back renames the existing row, keeping its Note.

## Go-Back Mechanics (FR-061, FR-062, FR-063)

Every go-back stores a diff baseline, commits the stage output before measuring, and surfaces
every re-run recommendation as a question (accept, drop with reason, or name another target) —
see `record.md`; a `go-back-rerun-set` NEXT is the accepted default.

## CRITICAL Analyze Finding Gate (FR-016)

On a CRITICAL `speckit-analyze` finding, run `flow-next <feature-dir> <flow-record-file> --auto-decision critical-analyze analyze "fix (re-run the owning stage) once" "<finding id and file>"`. On `NEXT`: apply Go-Back Type A once, then commit the owning stage's output before analyze runs again, so the fix is diffable. If the fix is still uncommitted when `critical-analyze` is called again, or in place of the `NEXT analyze` that follows the owning stage's re-run, `ASK commit the fix first | commit the owning stage's output, then run analyze again | stop?` comes first: commit it, then run analyze again. If a CRITICAL remains, its `ASK` follows: fix it another way, proceed (recorded with reason), or stop. Never continue past a CRITICAL unasked.

## Vendor Conflict Stated: SDD's Own Finish Handoff (FR-032, FR-048)

Unmodified SDD ends its Finish section with the line "Use superpowers:finishing-a-development-branch." That contradicts this flow's order after SDD's final whole-branch review. When SDD reaches its Finish section, do not follow that line. Run S6, then S5 (Full flow only), then mark the flow record `complete`, then S7; the Finish Seam (S7) is the only place this flow invokes `superpowers:finishing-a-development-branch`.

## Constitution Carried Into Writing-Plans (FR-050)

Whenever any path reaches `writing-plans` and `.specify/memory/constitution.md` is filled in
(no Spec Kit skill invoked), carry its `## Core Principles` `###` headings, joined with `, `,
into Global Constraints. Record `constitution-carried: <principle names>` in the
`writing-plans` row's Note, joined with `; ` to any existing Note; when filled in but no
principles are found, record `constitution-carried: none found`. Name the carry in the next
operator message. When the file is still an unfilled template, record `constitution-carried: not filled` instead.

## Error Handling (FR-020, FR-042, FR-043)

### Missing Vendor Skill at Stage (FR-042)

If a vendor skill required for the stage being reached is not found, stop, report the exact
missing skill name, and never substitute another skill or proceed automatically.

### SDD Stop Condition (FR-043)

When SDD reports a stop condition using its own native handling, record the stage's `Status:
stopped` in the flow record (`record.md`).
Wait for the operator to decide whether to resume SDD or abandon the build stage.

### Operator Stop (FR-020)

At any point the operator can say `stop`. The flow record stays `active` so the run can be
resumed, unless the operator explicitly requests `abandoned`.
