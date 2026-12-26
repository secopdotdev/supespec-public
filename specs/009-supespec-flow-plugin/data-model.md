# Phase 1 Data Model: supespec Flow Plugin

No database, no ORM, no JSON state file. The only persistent state is the **Flow Record**, a
single Markdown file per flow run, plus the pre-existing Spec Kit artifact files it references by
path. This document names the entities `flow-next` and the flow skill read and write, their
fields, and the validation/state-transition rules already fixed by the spec and design — it does
not re-derive anything design §6/§14.5 already specify; it cites them.

## Entity: Flow Record

**File**: `docs/supespec/flows/<YYYY-MM-DD>-<slug>.md` (design §6, Record Location and Schema).
One file per flow run; git-committed at every checkpoint (Flow Record Created and Maintained,
FR-036).

### Frontmatter fields (base schema, design §6)

| Field | Type | Values / format | Notes |
|---|---|---|---|
| `status` | enum | `active` \| `complete` \| `abandoned` | Drives Resume (design §6, Resume): only `active` records are candidates. |
| `flow` | string | `Full` \| `Superpowers Only` \| `Spec to Build` \| `Spec Kit Plan Only` \| `Other` (custom) | Fixed at flow start; not mutated mid-run. |
| `isolation` | enum | `worktree` \| `checkout` | Set at flow start (Worktree Isolation Recommended, DD4). |
| `worktree_path` | string | path relative to the main checkout, or `""` | Never absolute: the record is committed. `flow-next` resolves a relative value against the main checkout and still reads an absolute one. |
| `feature_dir` | string | `specs/NNN-feature-slug/` | Spec Kit feature directory this run targets. |
| `started` | date | `YYYY-MM-DD` | Immutable once set. |
| `updated` | date | `YYYY-MM-DD` | Bumped at every checkpoint write. |

### Frontmatter field added once the Bridge Seam first produces its plan (design §14.4.3)

| Field | Type | Values / format | Set by | Read by (resume behaviour) |
|---|---|---|---|---|
| `sdd_plan_path` | string | `specs/<feature>/<feature>-sdd-plan.md` (repo-relative, never absolute) | The Bridge Seam (S3), the first time it produces the SDD plan for this flow run (Bridge Plan Path Persisted For Resume, FR-065) | `flow-next` and the skill read this field, when present, instead of re-deriving the path from `feature_dir` — including on resume mid-go-back. Absent before the bridge has run, or on an old-schema record from before this field existed; in that case `flow-next` derives the conventional path exactly as it does today and the field is written the next time the bridge produces the plan. Not an error either way. |

Neither `spec.md` (FR-065) nor design §14.4.3 names this frontmatter key — both describe only the
behavior ("the flow record MUST store that path"). `sdd_plan_path` is this contract's own name
choice, matching the schema's existing `snake_case` path-field convention (`feature_dir`,
`worktree_path`); confirmed by the operator on 2026-09-26 (spec.md Clarifications, Session
2026-09-26 (round 26)) as the settled field name.
See `contracts/flow-record-schema.md` for the full field contract.

### Frontmatter fields added by Amendment 2026-09-26 (design §14.5, go-back cycle)

Present only while a go-back cycle is open; cleared once the approved re-run set completes cleanly
without triggering a new go-back.

| Field | Type | Values / format | Set by | Cleared by |
|---|---|---|---|---|
| `go_back_target` | string | a stage name from the Stage Catalogue (design §4) | Go-back start (Type A/B3/E) | Re-run set completion |
| `go_back_reason` | string | free text | Go-back start | Re-run set completion |
| `go_back_from` | string | a stage name | Go-back start | Re-run set completion, or immediately reused as the resume point when `go_back_rerun_approved: none` (Every Re-Run Recommendation Is A Question, FR-063) |
| `go_back_prior_blob` | string | git blob SHA (`git ls-tree <sha> -- <file>`) | Go-back start (Diff Baseline Stored At Go-Back, FR-061) | Re-run set completion |
| `go_back_size` | enum | `none` \| `minor` \| `content` \| `structural` | `flow-next --measure-rerun` (Change Size Classification, FR-055) | Re-run set completion |
| `go_back_rerun_approved` | string or `none` | ordered stage list, or the literal `none` | Operator answer to the `ASK re-run [...]` question (FR-063) | Re-run set completion |
| `build_restart_reason` | string | free text noting the `tasks` re-run | Only when the O4 post-build tasks-re-run warning (FR-057) is accepted | Re-run set completion |

**Validation rule**: a record missing `go_back_prior_blob` (written before this field existed)
falls back to `HEAD~1` as the diff baseline (FR-061) — this is a read-time fallback in `flow-next`,
not a write-time default; a record is never back-filled with a synthetic blob SHA.

**Parse-failure state**: a record `flow-next`/the skill cannot parse (malformed frontmatter,
missing required field) is never silently treated as "no active record" — Single Start Point On
Unreadable Resume Record (FR-054) requires an explicit `ASK`. This is a state the schema does not
prevent (frontmatter is user-editable Markdown); it is a runtime condition Contracts/flow-next-cli.md
names explicitly.

### Body: Stage Table

One row per stage in the current flow's Stage Catalogue (design §4).

| Column | Values | Notes |
|---|---|---|
| Stage | a name from the Stage Catalogue | Fixed set per flow type; not freeform. Extended by Amendment 2026-09-26 round 26 with a new `executing-plans` entry (Build Path Recorded By Stage Name, FR-071; see below). |
| Status | `pending` \| `running` \| `done` \| `skipped` \| `stopped` | State machine below. |
| Note | free text | Required (non-empty) when Status is `skipped` — see Automatic Skip Recording (FR-017) and the `operator-dropped: "<reason>"` convention (design §14.4.6). |
| Artifact | file path, or empty | The stage's canonical output file, when it has one (e.g. `spec.md`, `plan.md`). |

**Note conventions for non-skipped rows (Amendment 2026-09-26 round 26; design §15.2, §15.5)**: a
`done` or `running` row's Note is not required to stay empty — two round-26 conventions write into
it even when the row is not `skipped`:

- `model-guidance: shown` — written into the row `flow-next` just emitted a `model-guidance:` line
  for (Design-Point Model Guidance, FR-067; Build-Point Model Guidance On SDD Path, FR-068), so a
  later run's suppression check (`contracts/flow-next-cli.md`) finds it and does not repeat the
  line.
- `constitution-carried: <principle names>` — written into the `writing-plans` row when
  Constitution Carried Into Writing-Plans (FR-050) applies, naming the principles carried, joined
  with `, `, mirroring the disclosure Conditional Constitution Stage (FR-014) already gives its own
  skip; or `constitution-carried: none found` when the constitution is filled in but names no
  principles (round-26 remediation, CHK008).

When a row would carry more than one Note convention defined anywhere in this schema (an
automatic-skip or operator-dropped reason, `model-guidance: shown`, `constitution-carried: ...`),
the notes are joined with `; ` in the order they were written — e.g. a Superpowers Only
`writing-plans` row carrying both round-26 notes reads
`model-guidance: shown; constitution-carried: I. Intent Is Authority` (design §15.2: "the notes are
joined with `; ` in the order they were written"). This is a Note-content convention only; it does
not change the schema's column set, and the pre-existing non-empty-on-`skipped` requirement above is
unchanged.

**Build path recorded by stage name (Build Path Recorded By Stage Name, FR-071; design §15.2, §15.9)**:
the Stage Table row for the build step is named `build` when the operator approved building with SDD
at the Bridge Seam (S3d) — Plan Review Question With Invented Items (FR-031) — or at Spec Kit Plan
Only's own end-of-plan question (Spec Kit Plan Only Flow Definition, FR-012; round-26 remediation,
third-reviewer finding Q12), `implement` when the operator chose `/speckit-implement` instead at
either question, or `executing-plans` when the operator chose that path at the Plan Review Question.
`executing-plans` is a new Stage Catalogue entry this amendment adds (design §4's catalogue,
extended by round 26) alongside the pre-existing `build`. No new frontmatter field carries this
choice — `flow-next` and the skill read it from the Stage Table's own Stage column, exactly as they
read every other stage name. A go-back that changes the build path MUST rename the existing row
rather than add a new one, keeping its existing `Note` unchanged (round-26 remediation, CHK003); see
`contracts/flow-record-schema.md` and `contracts/flow-next-cli.md` for the read/write contract.

**Stage status state machine** (per stage row, informal — no single global state machine governs
the whole record, each row transitions independently subject to flow-order preconditions the Stage
Catalogue/Flow Definitions, design §4, already fix):

```
pending --(flow reaches this stage)--> running --(stage completes)--> done
pending --(auto-skip condition, or operator says skip)--> skipped
done --(go-back re-run selects this stage)--> running --> done   (re-entrant)
```

`stopped` is a terminal status for the *record*, not a per-stage transition target in the normal
case — it marks the stage active when the operator chose "stop" (e.g. at the CRITICAL Analyze
Finding Gate, FR-016). A `skipped` row added by a dropped re-run recommendation (FR-063) carries
`Note: operator-dropped: "<reason>"`, distinguishing it from an automatic skip's `Note: auto:
<condition>` (design §4, Conditional Stages) — same status value, different Note convention, both
already fixed by existing FRs; this document does not add a new status value for it.

## Entity: Change Size Classification (measurement, not a stored entity)

Computed by `flow-next --measure-rerun`, not persisted as its own record — only its result
(`go_back_size`) is written back to the Flow Record. Inputs and thresholds are fixed by Change
Size Classification (FR-055) and design §14.4.1; restated here only as the measurement's own
input/output shape, since Phase 1 data-model documents what a component reads and writes:

| Measure | Input | Computation |
|---|---|---|
| M2 | two committed file versions | `git diff --numstat <prior_blob> <current_blob> -- <file>` → lines added + removed |
| M3 | two committed file versions | `grep -oE '(FR|SC|US)-?[0-9]+|T[0-9]{3,}' <file>` on each version via `git show <sha>:<file>`, sorted-unique, `comm -13`/`comm -23` style set delta (M3 Identifier Regex Corrected, finding I5 — the prior pattern's shared trailing `-?[0-9]+` clause could never match a bare `T###` task ID; `research/round26-flow-adversarial-review/14-m3-regex-fix.md`) |
| M5 | two committed file versions | `grep -E '^#{1,6} '` heading-set delta |

Output: one of `none` / `minor` / `content` / `structural`, per the threshold table in Change Size
Classification (FR-055) and the checkbox-flip exception. This document adds no new thresholds.

## Entity: Re-Run Recommendation (ephemeral — an `ASK` line, or a logged `auto-decision: go-back-rerun-set` default; never applied silently)

Not a file or field on its own; the *result* of an accepted recommendation is what populates
`go_back_rerun_approved` above. Shape, per Every Re-Run Recommendation Is A Question (FR-063) and
design §14.4.6:

- **Input**: go-back type (A/B/E), target stage, `go_back_size`.
- **Lookup**: the Re-Run Recommendation Rule Table (FR-056), full table at
  `research/round25-conditional-flows/20-rerun-recommender-v3.md` §1.2.
- **Output shown to the operator**: an ordered stage list (or empty), always as a question with
  three answer shapes — accept, drop stages (each recorded with a reason), or name a different
  starting stage. Never applied without one of those three answers.

## Relationships

```
Flow Record (1) ---- targets ----> (1) Spec Kit feature_dir
Flow Record (1) ---- has many ----> Stage Table rows (1 per Stage Catalogue entry for this flow type)
Flow Record (1) ---- optionally has ----> one sdd_plan_path (set once the Bridge Seam first produces the SDD plan)
Flow Record (1) ---- optionally has ----> one open go-back cycle (7 frontmatter fields, §14.5)
go-back cycle (1) ---- produces ----> Change Size Classification (1 result, written to go_back_size)
Change Size Classification (1) ---- feeds ----> Re-Run Recommendation Rule Table lookup ----> Re-Run Recommendation (ephemeral, shown as ASK)
Re-Run Recommendation, once answered ----> updates ----> go_back_rerun_approved + Stage Table (skipped rows for drops)
```

No entity in this feature has a create/update/delete API beyond "the flow skill and `flow-next`
read and rewrite this one Markdown file" — see `contracts/flow-record-schema.md` for the file-level
contract and `contracts/flow-next-cli.md` for the script's own I/O contract.
