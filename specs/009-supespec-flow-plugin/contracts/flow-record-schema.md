# Contract: Flow Record file schema

**File**: `docs/supespec/flows/<YYYY-MM-DD>-<slug>.md` (design §6). This is the plugin's only
persistent state and, since the flow record is "user data [that] persists after plugin uninstall"
(design §6), it is also the contract other tooling (a future dashboard, a manual operator edit, a
different tool reading the same convention) can depend on. Fields not listed here are not part of
the contract and MUST NOT be relied on by `flow-next` or the skill.

This contract is the file-level counterpart to `data-model.md`'s Flow Record entity — that
document explains the fields' meaning and lifecycle; this one is what a consumer parses.

## Frontmatter (YAML)

Required on every record:

```yaml
status: active       # active | complete | abandoned
flow: Full            # Full | Superpowers Only | Spec to Build | Spec Kit Plan Only | Other
isolation: worktree   # worktree | checkout
worktree_path: ""      # relative to the main checkout, never absolute; "" when isolation: checkout
feature_dir: specs/NNN-feature-slug/   # or `pending` until speckit-specify creates the directory; a Superpowers Only record keeps `pending` throughout
started: 2026-09-24
updated: 2026-09-24
```

Present only during an open go-back cycle (design §14.5); absent otherwise — a consumer MUST NOT
assume these keys exist:

```yaml
go_back_target: <stage-name>
go_back_reason: <free text>
go_back_from: <stage-name>
go_back_prior_blob: <git blob SHA>
go_back_size: none | minor | content | structural
go_back_rerun_approved: none | <ordered stage list>
build_restart_reason: <free text>   # only when O4 (FR-057) was accepted
```

Present once the Bridge Seam (S3) first produces the SDD plan; absent before that point (design
§14.4.3, "Bridge plan path persistence"; Bridge Plan Path Persisted For Resume, FR-065):

```yaml
sdd_plan_path: specs/<feature>/<feature>-sdd-plan.md
```

**Field name note**: neither `spec.md` (FR-065) nor design §14.4.3 names a frontmatter key for this
path — both say only "the flow record MUST store that path" / "the flow record stores the bridge's
output path." `sdd_plan_path` is chosen here for this contract, matching this schema's existing
`snake_case` path-field convention (`feature_dir`, `worktree_path`); confirmed by the operator on
2026-09-26 (spec.md Clarifications, Session 2026-09-26 (round 26)) as the settled field name.

- **Type**: string, a repo-relative path (never absolute, consistent with every other path field in
  this schema).
- **Written**: once, the first time the Bridge Seam (S3) produces the SDD plan for this flow run
  (design §14.4.3). Not rewritten on a later bridge re-run that regenerates the same file at the
  same path; a bridge re-run that ever produced a *different* path (not currently a defined
  behavior — the naming convention is fixed to `<feature>-sdd-plan.md`) would need to overwrite it,
  but this contract does not currently define such a case.
- **Resume behaviour**: `flow-next` and the skill MUST read `sdd_plan_path` from the record, when
  present, instead of re-deriving `specs/<feature>/<feature>-sdd-plan.md` from `feature_dir` — this
  is the entire point of FR-065 ("does not have to re-derive it"), including mid-go-back resume. A
  record with no `sdd_plan_path` (bridge has not yet run, or an old-schema record from before this
  field existed) is not an error: `flow-next` derives the conventional path
  (`specs/<feature_dir-basename>/<feature_dir-basename>-sdd-plan.md`) exactly as it does today, and
  the flow writes `sdd_plan_path` back the next time the bridge produces the plan.

**Backward compatibility**: a record written before `go_back_prior_blob` existed has none of the
seven fields above. `flow-next` MUST treat their total absence as "no open go-back cycle" (not an
error) in normal mode, and MUST use the `HEAD~1` fallback (FR-061) specifically for
`go_back_prior_blob` if a go-back is later opened against an old-schema record that somehow has
some but not all of the seven fields (a state that should not occur if the fields are always
written together, but the parser must not crash on it — it falls back per-field, not
all-or-nothing).

## Body

A Markdown table, one row per stage:

```markdown
| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| specify | done | | spec.md |
| clarify | skipped | auto: no [NEEDS CLARIFICATION] markers | |
| plan | running | | |
```

- `Status` MUST be one of `pending`, `running`, `done`, `skipped`, `stopped` — any other value is a
  parse failure (see below), not a silently-accepted new status.
- `Note` MUST be non-empty when `Status` is `skipped` (Automatic Skip Recording, FR-017), using one
  of two prefixes: `auto: <condition>` for an automatically-skipped conditional stage, or
  `operator-dropped: "<reason>"` for a stage the operator dropped from a re-run recommendation
  (design §14.4.6). No third prefix is defined by this contract; a consumer encountering an
  unrecognized prefix should treat the row as skipped with an unstructured reason, not fail. **This
  rule is unchanged by Amendment 2026-09-26 round 26** — the two conventions below apply only to
  what a `Note` may ALSO carry; they do not add a third `skipped`-row prefix and do not relax the
  non-empty-on-`skipped` requirement.
- `Note` on a row whose `Status` is NOT `skipped` (e.g. `done`, `running`) MAY carry either or both
  of two round-26 conventions (design §15.2, §15.5), written by the flow, read back by `flow-next`:
  - `model-guidance: shown` — a consumer MUST write this into a row only once the guidance has been shown to the operator
    (the inline SAY on the NEXT line emitted for it, or the S1 ASK's SAY text), never at emission (Design-Point Model Guidance, FR-067; Build-Point
    Model Guidance On SDD Path, FR-068), and `flow-next` MUST treat its presence in that row's
    `Note` as "already shown," suppressing a repeat emission for that row on every later run.
  - `constitution-carried: <principle names>` — a consumer MUST write this into the `writing-plans`
    row when Constitution Carried Into Writing-Plans (FR-050) applies, naming the
    principles carried into that plan's Global Constraints, joined with `, `; or
    `constitution-carried: none found` when the constitution is filled in but names no principles
    (round-26 remediation, CHK008); or `constitution-carried: not filled` when the constitution is still an
    unfilled template.
  - When a row carries more than one `Note` convention from anywhere in this contract (a skip
    prefix, `model-guidance: shown`, `constitution-carried: ...`), they MUST be joined with `; ` in
    the order they were written. A reader MUST NOT assume a fixed convention order — only write
    order, which the writer controls.
- `Artifact` is empty for stages with no canonical output file (e.g. `checklist`).
- `Stage` values are drawn from the Stage Catalogue (design §4), extended by Amendment 2026-09-26
  round 26 with one new entry, `executing-plans` (Build Path Recorded By Stage Name, FR-071),
  alongside the pre-existing `build` and `implement` build-path names. Which of `build` /
  `implement` / `executing-plans` appears in a given run's Stage Table records which build path the
  operator chose — at the Plan Review Question (FR-031) on the Full, Spec to Build, or
  bridge-continuation paths, or at Spec Kit Plan Only's own end-of-plan question (Spec Kit Plan Only
  Flow Definition, FR-012) when the operator chooses `/speckit-implement` directly there (round-26
  remediation, third-reviewer finding Q12); no separate frontmatter field records this choice, and a
  consumer MUST NOT look for one. A go-back that changes the build path (e.g. from `build` to
  `implement`) MUST rename the existing row rather than add a new one, and MUST keep that row's
  existing `Note` unchanged (round-26 remediation, CHK003) — including any `model-guidance: shown`
  it already carries.

## Parse-failure contract

A record is **unreadable** (triggers Single Start Point On Unreadable Resume Record, FR-054, via
the `ASK` shape in `flow-next-cli.md`) when any of:

- The frontmatter is not valid YAML.
- A required frontmatter field (`status`, `flow`, `isolation`, `feature_dir`, `started`, `updated`)
  is missing.
- `status` is present but not one of `active` / `complete` / `abandoned`.

An unreadable record is never silently treated as "no active record" — this is the fail-closed
behavior Principle VIII requires and FR-054 states explicitly.

**Malformed body rows** (bad `Status` value, missing required `Note` on a `skipped` row) are a
narrower failure than a whole-record parse failure: `flow-next` MUST report the specific malformed
row rather than discarding the whole record as unreadable, since the frontmatter (which
`--measure-rerun` and resume both key off first) may still be perfectly readable. This distinction
is not in design §6/§14.5 explicitly; it is this contract's own scoping decision, made so a single
bad row does not force the heavier "unreadable record" `ASK` (start fresh / pick another / stop)
when a narrower "this row looks wrong, continuing with the rest" report would do. Flagged here so a
reviewer can confirm or override it.

## Compatibility guarantee

Adding a new optional frontmatter field or a new `Note` prefix is a backward-compatible schema
change (existing records remain readable; a reader ignoring an unknown field is not itself a
failure). Removing a required field, changing a field's accepted value set, or changing the Stage
Table's column set is a breaking schema change and requires the same treatment the Constitution's
Constraints section gives an intent/evidence hash-format change: not reversible without a
migration, requires operator approval before it ships.
