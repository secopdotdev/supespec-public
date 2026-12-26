# Contract: `flow-next` CLI

**Location**: `plugins/supespec/skills/flow/scripts/flow-next` (Tested Next-Step Script Shipped
And Tested, FR-051). This is the plugin's one shipped script and the sole authority the flow
skill consults for "what happens next" — the skill invokes it at every step and MUST NOT override
or second-guess what it prints (design §14.1).

## Invocation

```
flow-next <feature-dir> <flow-record-file> [--measure-rerun | --plan-check [<plan-file>] | --reconcile-check | --auto-decision <stop-id> <row> <choice> <reason>]
flow-next --opening [--active <record-file>]... [--flow <name>]... [--new [--opus-answered]]
flow-next --opening --init <flow>
flow-next --approval-check <plan-file> [--record <record-file>]
flow-next --approval-round <plan-file> [--record <record-file>]
```

`--opening` is a separate invocation (0.7.0 Task 6): it is the first argument, takes no `<feature-dir>` or `<flow-record-file>` (no flow record exists yet) and is dispatched before every positional check. See "Output — `--opening` mode".

`--approval-check` and `--approval-round` are separate invocations too (0.7.0 Task 7, FR-075): the first argument, no `<feature-dir>` or `<flow-record-file>`, dispatched before every positional check. See "Output — `--approval-check` and `--approval-round` modes".

| Argument | Required | Meaning |
|---|---|---|
| `feature-dir` | yes | Repo-relative path to the Spec Kit feature directory, e.g. `specs/009-supespec-flow-plugin/` (matches the Flow Record's `feature_dir` field), or `pending` (the record's pre-specify value; a Superpowers Only record keeps it throughout). In normal mode the directory need not exist yet: every stage before `speckit-specify` creates it, and every Superpowers Only stage, runs without one (Pre-Specify Feature Dir, operator ruling 2026-10-21). The Sliceability and Coverage Gate, `--plan-check`, `--reconcile-check` and `--measure-rerun` read `spec.md`, `tasks.md` or the plan from it and exit `1` (`feature-dir does not exist: <path>`) when it does not exist. An empty argument exits `1` in every mode. |
| `flow-record-file` | yes | Repo-relative path to the Flow Record Markdown file, e.g. `docs/supespec/flows/2026-09-26-example.md`. |
| `--measure-rerun` | no | Switches to the go-back size-classification mode (Change Size Classification, FR-055; design §14.4.1–14.4.3). Absent = normal forward-step mode (design §14.1). |
| `--plan-check [<plan-file>]` | no | Switches to the Scripted Plan Check Criteria mode (FR-072; design §15.9; round-26 remediation). Mutually exclusive with `--measure-rerun` and `--reconcile-check`. `<plan-file>` is optional: when given, it is checked directly; when omitted, `flow-next` reads it from the flow record's `sdd_plan_path` field when present, or derives the conventional `specs/<feature>/<feature>-sdd-plan.md` path (Bridge Plan Path Persisted For Resume, FR-065), exactly as the normal-mode Sliceability and Coverage Gate lookup does. `spec.md` and `tasks.md` are always read from `<feature-dir>/spec.md` and `<feature-dir>/tasks.md`. |
| `--reconcile-check` | no | Switches to the read-only Checkbox Reconcile Seam (S6) check (FR-034; `progress-tracking-research/report.md` section 1, attack A2). Mutually exclusive with `--measure-rerun` and `--plan-check`. It reads the plan path exactly as `--plan-check` does without a `<plan-file>` (the flow record's `sdd_plan_path`, else the conventional `specs/<feature>/<feature>-sdd-plan.md`) and `tasks.md` from `<feature-dir>/tasks.md`. It writes nothing and commits nothing. |
| `--auto-decision <stop-id> <row> <choice> <reason>` | no | Switches to the Auto-Decision probe (Auto-Decision Token And Stop Registry, FR-074): four positional values after the flag. Exclusive with the other modes (exit `2`). See "Output — `--auto-decision` mode". |

| `--opening` | no | First argument of the opening-round invocations (see above). Followed by any of: `--active <record-file>` (an active flow record found by the preflight; each must exist and be readable, else exit `1`), `--flow <name>` (a feasible flow, in the order to offer; default `Full`, `Spec to Build`, `Superpowers Only`, `Spec Kit Plan Only`), `--new` (the operator answered "start a new flow"; exclusive with `--active`) and `--opus-answered` (only with `--new`: the first call already asked the Opus question), or alone with `--init <flow>` (the flow the operator chose; exclusive with every other flag). A value that is empty, starts `--`, or contains `|` or a newline, any other argument, a flag with no value, or an exclusive combination is a usage error (exit `2`, `usage: --opening ...` on stderr, nothing on stdout). |

**Exclusive Flags Violation (finding U3)**: giving any two of `--measure-rerun`, `--plan-check` and
`--reconcile-check` in the same invocation is a usage error, not a silent pick of one mode. `flow-next`
MUST exit `2` (the previously-reserved code — see Exit codes below) with exactly one line on stderr,
`usage: --measure-rerun, --plan-check and --reconcile-check are mutually exclusive`, and MUST print
nothing to stdout. This is distinct from the exit-`1` "could not evaluate at all" usage errors (missing
`feature-dir`, etc.) precisely so a caller can tell "gave contradictory flags" apart from "gave an unusable
argument" — the purpose `2` was reserved for.

No other flags. No absolute path is printed: every path `flow-next` prints (in an `ASK` or `NEXT`
`WHY`, or on stderr) is repo-relative. An absolute path given as an argument is accepted, not rejected,
and displayed repo-relative (Absolute Path Display, finding r28-flow-next-c8): the repository root is
stripped first when the gate has resolved it, then the working directory; a path still absolute after
both collapses to its basename. This keeps the plugin's own
"no absolute paths anywhere" rule (design §3).

## Output — normal mode (no `--measure-rerun`)

Exactly one line to stdout, one of three shapes:

```
NEXT <action> | WHY <reason>
ASK <question> | WHY <reason>
END record summary (<n> rows): <stage>=<status>, ... | WHY <reason>
```

- `END` (0.7.0 Task 5, #29, stop `no-pending-stage`) is printed only when no row is unfinished and the record is clean: it lists EVERY row of the Stage Table, in table order, as `<stage>=<status>`. The skill shows it verbatim and ends; it asks nothing. A flow's own end offers (Spec Kit Plan Only's end-of-plan choice, the Converge question) belong to the skill and are unchanged. When the record is damaged (a row with a bad Status, a skipped row with no Note, a duplicate stage row, a row with no stage name, or no rows) it prints `ASK what is the next step? | WHY no pending stage found, but the record is damaged: <every row, each damaged row flagged>` instead, so a damaged record cannot look finished.

- `NEXT` lines name a mechanical, unambiguous next step (e.g. a stage whose precondition file is
  absent, so it must run; an auto-skip condition met). The skill executes exactly what `NEXT`
  names.
- The next stage is the first row, in Stage Table order, whose `Status` is `pending`, `running` or
  `stopped` (the first stage that is neither `done` nor `skipped`, per the spec's resume rule). A
  `running` or `stopped` row is re-offered as `NEXT` (Stalled-Stage Resume, R-1) when it is that
  first unfinished row; a stalled row that comes after a `pending` row does not jump the queue.
  The Brainstorm-to-Specify seam (S1) `ASK` is emitted only when the next stage is a `pending`
  `specify`, or a `pending` `constitution` followed by a `specify` row, with brainstorm the last done row,
  and the `brainstorm` row does not carry one valid `route: specify` Note token (0.7.0 Task 5, #14: the route
  question is asked inside the brainstorm and the answer is that token; with it the call prints the generic `NEXT`, so
  nothing is asked after the brainstorm completes). The `ASK` is the fail-closed fallback for an absent, repeated or unknown
  `route:` token, a malformed row anywhere, a duplicated `brainstorm` row, or a `route: writing-plans` the pending rows do
  not follow (its WHY then adds `route recorded in the brainstorm (writing-plans) does not match the pending rows`);
  a stopped `specify` is re-offered as `NEXT`. The Bridge seam (S3c) runs the
  Sliceability and Coverage Gate whenever the next stage is `build`, pending or stopped: the gate
  is a precondition, not an operator choice, so its result (`NEXT` when it passes, `ASK` when it
  fails) is what a stopped `build` emits. Since 0.7.0 a failure with K, missing or extra IDs prints, the first time for the
  `bridge` row, `NEXT bridge | WHY gate-failed proceeds with re-run the bridge once (reverse: ...) | SAY <token> | THEN append <token> to the bridge row Note`
  (stop `gate-failed`, "Group 2 retries" below) and the `ASK Sliceability and Coverage Gate failed: ...` the second time; a gate that could
  not be evaluated (unreadable plan, unreadable `tasks.md`, no task lines) prints `ASK Sliceability and Coverage Gate not evaluated: re-run bridge | edit plan | proceed anyway | stop? | WHY not evaluated: <reason>`
  (stop `gate-not-evaluated`) and is always asked. No path prints `NEXT build` after a failed gate.
  When the gate passes but the `bridge` row `Note` lacks `plan-accepted:<sha>` (the `git hash-object` blob hash of the plan with the Note cells of its `## Pre-approvals` table blanked, so an approval answer written there does not ask again; a whole-file hash recorded earlier is accepted too), the line is instead
  `ASK SDD plan <path> awaiting approval: approve and build with SDD | changes needed | build another way | stop? | WHY <reason>; Sliceability and Coverage Gate passed (K=<n>); on approval append plan-accepted:<sha> to the bridge row Note`, `<reason>` being `plan review not yet answered`, `plan-accepted carries no plan sha` or `plan changed after acceptance (accepted <12>, now <12>)`. A normal-mode call also moves an untracked record from the main checkout into `worktree_path` once `isolate` is `done` (`isolation: worktree`); a later call from the main checkout with the same relative path reads the record from the one `git worktree list` checkout that holds it (none or several: exit 1); and its WHY says so.
  Before every `NEXT build` (or `NEXT executing-plans`) on any plan route (the Spec Kit bridge, Superpowers Only, the Full flow's writing-plans
  route), wave A of 0.7.0 runs the planning-end round and the check on the plan (the record's `sdd_plan_path`, else the Artifact of the
  `writing-plans` row): a pending approval question, a damaged table or an unreadable plan prints, instead, one
  `ASK approve the pending approvals of the plan before the build: <plan> | run the approval round now | stop? | WHY ...` (stop `approval-pending`, class approval)
  or the check's own `ASK could not read the plan for the approval check: ...`; otherwise `NEXT build` is printed, its WHY ending
  `; APPROVED-BLANKET <plan> covers <n> flagged action(s)` when a blanket approval is what let it through.
- `ASK` lines name a question the flow must put to the operator via `AskUserQuestion` (or a plain
  markdown question if that tool is unavailable in a plugin skill — see Research §1 for the
  related, still-open host-behavior question, and design §12). The skill MUST surface the question
  verbatim in spirit (wording may adapt to `AskUserQuestion`'s option format) and MUST NOT resolve
  it itself. This is the mechanism behind Every Re-Run Recommendation Is A Question (FR-063) and
  every other seam question this plugin surfaces.
- `WHY <reason>` is always present — a `NEXT` or `ASK` line with no reason is a contract violation
  the test suite must catch.

Exit code `0` for both `NEXT` and `ASK` (both are successful evaluations, not errors). Exit code
`1` for an internal error (e.g. `feature-dir` does not exist in a mode or at the gate that needs it, `flow-record-file` given but the
path's parent directory does not exist) — the skill must treat a nonzero exit as "flow-next could
not run," not as "no next step," and must not fabricate a `NEXT`/`ASK` line of its own.

## Output — `--auto-decision` mode (Auto-Decision Token And Stop Registry, FR-074)

`flow-next <feature-dir> <flow-record-file> --auto-decision <stop-id> <row> <choice> <reason>`. Exactly one stdout line, exit `0`. The mode is read-only. `<stop-id>` must be a stop registered with a class in `plugins/supespec/reference/autonomy.md`, `<row>` a row of the flow record's Stage Table; `<choice>` and `<reason>` must be non-blank. The token body `auto-decision: <stop-id> = <choice> (<reason>)` contains no `; `, `|`, backtick or newline. One of:

```
NEXT <target> | WHY <stop-id> proceeds with <choice> | SAY auto-decision: <stop-id> = <choice> (<reason>) | THEN append `auto-decision: <stop-id> = <choice> (<reason>)` to the <row> row Note
ASK auto-decision already taken for this stop and row: apply the choice again | change the choice | stop? | WHY <stop-id> on the <row> row already carries its auto-decision token
```

The `NEXT` is the first occurrence for the pair (stop id, row): the skill shows the SAY text inline, appends the token to that row's `Note`, and follows the `NEXT` without asking. Once the token is on the row, the same call prints the `ASK` (the once-only guard; the state is the flow record on disk, so two invocations agree). An unreadable flow record prints the every-mode `ASK flow record unreadable: ...`; a malformed or duplicate row prints `ASK auto-decision refused on a damaged record: propose the choice and ask | change the choice | stop? | WHY <stop-id> on the <row> row: the record has a malformed or duplicate row` (exit `0`, never a token). A blank value, a token body with a forbidden character, an unregistered stop id or a row absent from the record exits `2` with one stderr line and nothing on stdout; an unreadable or missing registry exits `1`.

The same guard drives the Group 1 conversions of existing modes, through the one function `flow_next_default_or_ask` (it calls `flow_next_auto_decision`): in the cases below the first occurrence prints a `NEXT` with the `SAY` and `THEN append` segments in place of the `ASK`, and the `ASK` text is unchanged for the second occurrence; a damaged record or Stage Table row (malformed or duplicate), an unregistered stop, a row to log on that is absent, or an unsafe body prints the `ASK` (fail closed).

| Stop id | Mode | Row | First occurrence |
|---|---|---|---|
| `start-point` | `--auto-decision` (skill-side, no `ASK` of its own) | the start stage's row | `NEXT <start stage>` |
| `go-back-rerun-set` | `--measure-rerun`, the checklist case and the measured set | the go-back target's row | `NEXT re-run [<set>] after <target> completed`; not for a `tasks` target or a set including `tasks` when a `build`, `implement` or `executing-plans` row is `running`, `done` or `stopped` (still the `ASK`, FR-057) |
| `go-back-unmeasured`, `go-back-target-unknown`, `repo-root-unresolved` | `--measure-rerun` | the go-back target's row (a target that is no row asks) | `NEXT <target>`: re-run the target stage; a `tasks` target after the build asks (FR-057) |
| `late-plan-baseline` | `--reconcile-check` | the `reconcile` row (absent: asks) | `NEXT finish`, or the open-task `ASK` carrying the same `SAY` and `THEN append` segments; the beyond-checkbox comparison is skipped for this run and an edit beyond checkbox flips goes unnoticed in this one case |

### Group 2 retries (0.7.0 Task 4: retry once, then ask)

Three stops re-run their owning stage once, then ask; none proceeds past a failure. The first occurrence for the pair (stop id, row) prints a `NEXT` with the `SAY` and `THEN append` segments and, in the `WHY`, ` (reverse: <how to undo it>)` after the choice (only these three stops carry the hint; a Group 1 line keeps its shape); the second, a damaged or unreadable record, a row to log on that is absent, an unreadable stop registry or an unsafe body prints the `ASK` (fail closed).

| Stop id | Mode | Row | First occurrence | Asks when |
|---|---|---|---|---|
| `open-tasks` (#17) | `--reconcile-check` | `reconcile` | `NEXT bridge` (re-run the open tasks once through the Bridge Seam) | tasks remain after the re-run (the token is on the row), a budget is set, the record is damaged, the `reconcile` row is absent, or a late plan baseline is being skipped in the same run |
| `gate-failed` (#27) | normal mode, the Sliceability and Coverage Gate | `bridge` | `NEXT bridge` (re-run the bridge once with the missing and extra IDs) | the gate fails again (the token is on the row), the record is damaged or the registry is unreadable |
| `critical-analyze` (#20) | `--auto-decision` (skill-side) | `analyze` | `NEXT analyze` (apply Go-Back Type A once; commit the owning stage's output before analyze runs again) | the finding remains: `ASK CRITICAL analyze finding remains after the one automatic fix: fix it another way \| proceed with reason \| stop? \| WHY ...`; when `git status --porcelain -- <feature-dir>` is non-empty on that second call the fix is uncommitted, and `ASK commit the fix first \| commit the owning stage's output, then run analyze again \| stop? \| WHY ...` (`critical-analyze-commit`) is printed in its place (0.11.0) |

`gate-not-evaluated` is not a retry: it is the split-off stop id for the three not-evaluated sites of the gate and always asks. A stop id guards one meaning per `ASK` prefix (`gate-failed` and `gate-not-evaluated` were one id with four sites before 0.7.0 Task 4).

**Budget (`open-tasks`).** The re-run is one more build round of spend, bounded by `[approvals] budget_usd` in the orchkit config (`.supespec/orchkit.toml`, the legacy `.orchkit.toml`, or the file `ORCHKIT_CONFIG` names; searched from the working directory and the feature directory upward, the first file found per start). `flow-next` cannot know the spend: the flow record carries no cost, and the supervisor's `--max-budget-usd` cap is enforced by `claude`. So it asks, with a `WHY` saying so, when any non-comment line of the config mentions `budget_usd`, and also when the config file exists but cannot be read (`WHY the orchkit config could not be read (<file>), so a budget_usd cannot be ruled out`). With no config or no budget key there is no cap and the re-run goes ahead.

## Output — `--opening` mode (Single Opening Question Set, FR-005; 0.7.0 Task 6)

Read-only; exit `0`. Operator ruling 2026-11-19: a call never asks a question its own answer voids. The orchkit config is read by the same lookup as the budget check (`ORCHKIT_CONFIG`, else `.supespec/orchkit.toml`, else the legacy `.orchkit.toml`, walking up from the working directory). stdout is one header, that call's `ASK` lines and any `THEN` lines:

```
OPENING <first round|new-flow round|init follow-up> | <k> question(s) | ask them in ONE AskUserQuestion call, in the order printed; never drop or reorder one
ASK <question> | <option> | <option> | ... | WHY <reason>
THEN <condition> | <the flow-next call to make next>
```

A call holds at most 4 `ASK` lines (priority order below); the later calls are named by `THEN` lines, so no question is dropped.

- **First call, no `--active`** (`first round`): `ASK which flow?` (`opening-flow`: the `--flow` names, at most 4 listed as options with the rest named in the WHY, none dropped; a `stop` option is added when exactly one flow is given, never auto-selected); `ASK run or skip the brainstorm?` (`opening-brainstorm`, #12, used only by Spec to Build, printed only when `Spec to Build` is among the flows); `ASK where should the flow work?` (`opening-worktree`, #13: `New worktree (Recommended)` and `Current checkout`; the commit is part of the option's own text: `New worktree, committing .specify/ first (Recommended)` when `.specify/` has uncommitted changes or `git status` cannot be read, `New worktree (if you accept specify init, committing the new .specify/ first) (Recommended)` when `specify` is on PATH and `.specify/` is absent, no commit text otherwise); `ASK Opus allowance: ...` (`opening-opus`, class approval). When `specify` is on PATH and `.specify/` is absent a `THEN after the flow answer | flow-next --opening --init "<chosen flow>" ...` line follows. 0.11.0: a last `ASK keep an orchkit config (.supespec/orchkit.toml) for this project? | yes, write a minimal config (Recommended) | no, never ask again | WHY ...` (`opening-config`, class decision, the config offer) is printed in this round and in the `--new` round, so a round holds at most 4 `ASK` lines; it is printed only when no orchkit config is found (the lookup above), the main worktree (the first entry of `git worktree list`) has no `.supespec/orchkit-declined`, and an integration branch is detected (`origin/HEAD`, else the main worktree's current branch). The WHY says a yes writes only `[project] integration_branch = "<detected>"` (never the example config) and also turns on the opt-in Bash wait-guard (it runs only where `.supespec/orchkit.toml` exists), and that a no records `.supespec/orchkit-declined`. It is followed by `THEN if the config answer is yes | write .supespec/orchkit.toml holding only [project] integration_branch = "<detected>", then commit it (before a new worktree is created)` and `THEN if the config answer is no | create .supespec/orchkit-declined in the main worktree and commit it`.
- **First call with `--active`**: `ASK resume or start a new flow?` (`opening-resume`, #7: one `resume <record>` option per record, the first 3 repo-relative with the rest named in the WHY, then `start a new flow`) and, when nothing sets it, the Opus allowance. The flow, brainstorm and worktree questions are not asked. A `THEN if the answer is start a new flow | flow-next --opening --new [--opus-answered] ...` line follows (`--opus-answered` only when the Opus question is in this call). When a record's plan has a well formed `.superpowers/sdd/<plan-stem>/STATE.md` (`<plan-stem>` is the `sdd_plan_path` file name without `.md`; the file `orchkit state set --done` writes), the resume question's WHY ends `; build state: <STATE.md path> done <n>/<m>, last <task> <sha>`, one such clause per record; with no such file, an unreadable one or a malformed `Done:` line it adds nothing, and the question is unchanged.
- **`--new`** (`new-flow round`): the flow, brainstorm and worktree questions as above, then the Opus allowance unless the config sets it or `--opus-answered` is given; then the `--init` `THEN` line when it applies.
- **`--init <flow>`** (`init follow-up`): `ASK run specify init? ...` (`opening-init`, #6, class approval) only when `<flow>` needs `.specify/` (every flow but `Superpowers Only`), `specify` is on PATH and `.specify/` does not exist. Otherwise the header says `0 question(s)` and why. The question names the command, the merge, the possible overwrite and that a new worktree commits the new `.specify/` first.
- **`--progress`** (`progress`): `ASK keep a progress page (progress.md) for this project? ...` (`opening-progress`, class decision) with the answers `yes, create progress.md (Recommended)` and `no, never ask again`, then `THEN if yes | orchkit progress init, then commit progress.md (before a new worktree is created)` and `THEN if no | create .supespec/progress-declined and commit it`. It takes no other flag. When the page (`[progress] page`, default `progress.md`, read from the orchkit config) or `.supespec/progress-declined` exists the header says `0 question(s)` and why. The flow round (the first round, and the `--new` round) adds `THEN after these answers | flow-next --opening --progress ...` only when the question applies; its ASK lines are unchanged.
- **The Opus question** (`ASK Opus allowance: ...`) is printed only when nothing sets the allowance: an integer `[approvals] opus_root_cause` in the config, or (with `--active`) a recorded `opus-allowance: <N>` on the `isolate` row of every active record. `0` is a setting (no Opus) and is not asked; `none`, `"ask"`, a missing or unreadable config (the WHY names the file by file name and says it could not be read) or a record without a valid digit asks. Options `0 (no Opus: park the task and report)`, `up to 1`, `up to 2`, `up to 4`; the answer is recorded by the skill as `opus-allowance: <N>` (the digit).
- **Config reader limits.** `flow-next` reads the config with a line reader, not a TOML parser (orchkit's own loader validates the whole file): it counts one bare `opus_root_cause = <digits>` line under a bare `[approvals]` header, a trailing comment and CRLF allowed. A quoted value, an inline table, a hex or underscore integer, a dotted key, a quoted table name, a repeated key and a commented-out key count as not set and ask (fail closed).
- Plan pre-approvals are not in the opening; they are asked at the end of planning.
- The question lines are registered in `plugins/supespec/reference/autonomy.md` (`opening-*`) and covered by its lint.

## Output — `--approval-check` and `--approval-round` modes (Pre-Approvals In Plans And The Approval Check, FR-075; 0.7.0 Task 7)

Both read the plan only (and, with `--record <record-file>`, the `isolate` row's `opus-allowance:` token); both are read-only. Arguments: one plan path (no newline, carriage return or `|`), optionally `--record <file>`; anything else is a usage error (exit `2`, one `usage:` line on stderr, nothing on stdout). The orchkit config is read by the same lookup as the opening round (`ORCHKIT_CONFIG`, else `.supespec/orchkit.toml`, else the legacy `.orchkit.toml`, walking up from the working directory and the plan's directory); `[approvals] opus_root_cause` (one bare integer line) is the Opus allowance and `[approvals] budget_usd` (one bare number line) the cost ceiling (absent or `0`: no ceiling). The keyword table is read from `plugins/supespec/reference/autonomy.md` ("Pre-approval classes") plus the rows under `## Pre-approval keywords` in `.supespec/project-rules.md` of the repository root.

**`--approval-check`** prints one of:

```
APPROVED <n> task(s) checked, <m> action(s) of the pre-approval classes covered        (exit 0)
WARN no ## Pre-approvals table in the plan; no task matches the keyword list (an older plan: nothing to approve)        (exit 0)
APPROVED-BLANKET <plan>        (exit 0; with --record, when the isolate row's Note holds `approved: all (<plan>)`: one COVERED line per action gap follows)
COVERED T<n> <class> (<keyword>): <reason>        (an action the blanket approval covers)
NOT-APPROVED T<n> <class> (<keyword>): <reason>        (one per gap, exit 1)
NOT-APPROVED T<n>: <reason>        (a task-level defect: no or more than one Approvals: line, an unknown row, a row of another task, an Estimate that is not $<number>)
NOT-APPROVED plan opus: the plan has <n> Opus action(s), the allowance is <m> (parked: T<n>, ...)        (exit 1)
NOT-APPROVED <row id>: <reason>        (a row defect: no Action or Cost text, a duplicate id, an unknown class)
ASK could not read the plan for the approval check: <what> | fix it and run the check again | stop? | WHY fail closed: ...        (exit 1)
```

Each task a `NOT-APPROVED T<n>` line names is parked by the controller and the others continue. Rules: a task's whole block is read (a command in a code fence is an action) except the `## Pre-approvals` section, the `Approvals:` line and the `Estimate:` line. With a table: every task needs exactly one `Approvals:` line, a matched class needs a row of that class named on it whose `Task` cell lists the task, and an `outward`, `irreversible` or `cost` row must be approved (Note starts `approved: ` plus the answer, no `; `); for `outward` and `irreversible` every detected action (each distinct keyword; a keyword containing another detected one is not asked for separately) must be described by the `Action` cell of an approved named row of that class, else `NOT-APPROVED T<n> <class> (<keyword>): unlisted: no <class> row named on this task describes "<keyword>" in its Action`; an `opus` row is satisfied by the allowance (neither a config integer nor a record token: no allowance is set and an Opus action fails; `0` fails every Opus action) and the Opus actions (each task counted once) must not exceed it. Without a table: any task that matches the list is a gap, and only a plan with no match warns. A keyword row has a match type `word`, `stem`, `exact` or `cmd` (command words matched as shell-like tokens, in order, never a flag, so bundled, split, reordered or long flags and extra spaces are the one command; a `cmd` row holding a flag is damaged). A blanket approval (`approved: all (<plan>)` on the one `isolate` row; the last token for the plan stands, `declined: all (<plan>)` withdraws it) turns every action gap into a `COVERED` line and exits 0, for that plan only; a damaged table, an unreadable plan, a missing `isolate` row or two of them give no blanket. A plan with no task headings, a missing, unreadable or non-file plan, record, keyword table or project-rules file, a damaged keyword row, or two `## Pre-approvals` sections prints the `ASK` (registered as `approval-plan-unreadable`, class halt) and exits `1`. An unreadable or non-numeric config is read only when the plan needs it (an Opus action, an `Estimate:` line) and fails closed then.

**`--approval-round`** prints the planning-end questions, exit `0` (or the same `ASK`, exit `1`):

```
APPROVALS pre-approvals | <k> question(s) | ask them in ONE AskUserQuestion call together with the plan verdict (the ASK SDD plan line), in the order printed; at most 4 here, so ask the plan verdict in its own call when that makes more than 4
ASK approve the listed outward and irreversible actions? | approve all <n> listed | approve the outward ones only | approve none: park those tasks | WHY <class meanings>; the listed actions are: <id> (<class>, Task <t>): <Action> -- cost if wrong: <Cost> ; ...
ASK approve the Opus dispatches in the plan? | allow <n> Opus dispatch(es) | allow none: park every Opus task | WHY <the cost if wrong>; the plan needs <n> Opus action(s) and the allowance is not set
ASK approve the cost the plan expects? | approve | park those tasks | WHY the plan has work estimated above the budget; budget_usd is <b>; the listed costs are: ...
WARN older plan: no ## Pre-approvals table; <n> action(s) match the keyword list, so one batched question asks for all of them before the build        (a plan with no table and flagged actions)
WARN plan changed since check: <k> commits        (with --record: the record's isolate row has `plan-checked: <sha>` and <k> > 0 commits touched the plan since it; printed among the NOTE lines, before the THEN lines)
ASK approve the listed outward and irreversible actions? | approve every action in this plan | approve none: park those tasks | WHY <older plan>; the listed actions are: T<n> <class> (<keyword>) ; ...        (the ONE question of that older plan: no per-row Note; the answer is approved: all (<plan>) or declined: all (<plan>) on the isolate row)
NOTE <a config allowance below the plan's need, or a table problem>
THEN record each answer in the Note cell of its row in the plan as approved: <answer> or declined: <answer> (no '; ' and no '|'); ...
THEN record the Opus answer as opus-allowance: <N> in the Note of the isolate row of the flow record (not in the plan)
```

Every round offers `approve every action in this plan` as the last option before `WHY` of its first question (a `THEN` line records `approved: all (<plan>)` on the `isolate` row, for that plan only); a recorded blanket approval (or the decline of an older plan) leaves `0 question(s) | nothing to ask`. At most 3 `ASK` lines; a question is printed only when something is pending: a row whose Note already starts `approved` or `declined` is not asked again, the Opus question only when the plan needs Opus and no config integer settles the allowance (not set, unreadable, or a recorded allowance below the need; a config allowance below the need is a `NOTE`, never a question). With nothing to ask the header says `0 question(s) | nothing to ask: ...`. The lines are registered as `approval-actions`, `approval-opus` and `approval-cost` (class approval). 0.11.0 (two Opus questions merged): when the `Opus allowance:` question is in the round (nothing sets the allowance) and the plan needs Opus, `ASK approve the Opus dispatches in the plan?` is not printed; the allowance question's WHY ends `; the plan lists <n> Opus action(s): an allowance of at least <n> approves them, a smaller one parks the Opus tasks beyond it`; when it is the only question of the round (an Opus-only plan) it also carries the option `approve every action in <plan>: 0 actions, <n> Opus tasks` just before `WHY` and drops `up to 2` (the options are `0 (no Opus: park the task and report)`, `up to 1`, `up to 4`, the blanket: 4 at most), so the blanket is still offered. The plan re-check warning needs `--record`; a `plan-checked:` token that is not 7 to 40 hex digits, or a sha that is no commit of the repository, prints `WARN plan-checked token is not a commit of this repository; run the plan check again` instead; no token warns nothing.

## Output — `--measure-rerun` mode

Same two-line-shape contract (`NEXT`/`ASK` + `WHY`), extended with the size classification and
recommended set:

```
ASK re-run [stage1 → stage2 → stage3] after [target-stage] completed? | WHY [file] changed [size]
```

(design §14.4.6, exact template; since 0.7.0 the first occurrence per go-back target row is the `NEXT` default described in "Output — `--auto-decision` mode" and this `ASK` is the second occurrence, or the one a `tasks` re-run after the build keeps). `[size]` is one of `none` / `minor` / `content` / `structural`
(Change Size Classification, FR-055). When `[size]` is `none`, the line instead reports no
recommended re-run and that the flow continues from `go_back_from` — this is still an `ASK`-shaped
non-decision only in the sense that FR-063 requires it be shown, not silently applied; per FR-063
itself, a `none`-size result is the one case that proceeds without a further operator answer
because there is nothing to recommend.

**Unreadable record / missing `go_back_prior_blob`**: on a record `flow-next` cannot parse, output
is an `ASK` line covering the three answers Single Start Point On Unreadable Resume Record (FR-054)
requires (start fresh / pick another record / stop) — `flow-next` does not exit nonzero for this
case, because an unreadable record is itself a defined, expected input this contract must handle,
not an internal script error. On a record missing `go_back_prior_blob` (written before the field
existed), `flow-next` falls back to `HEAD~1` as the diff baseline (FR-061) and proceeds normally —
no `ASK` is generated for this fallback alone. When `HEAD~1` has no blob at that path either,
`--measure-rerun` fails closed instead: exit `1` with the stderr line `--measure-rerun: baseline missing for <path>: no go_back_prior_blob in the flow record and no HEAD~1 blob` and nothing on stdout (finding: Missing measure baseline fabricates zero delta, r28-flow-next-c4).

**SDD plan path (`sdd_plan_path`)**: for the Sliceability and Coverage Gate (FR-029) and any
`--measure-rerun` cascade that ends by re-running it, `flow-next` MUST read the SDD plan's path from
the flow record's `sdd_plan_path` field when present, rather than re-deriving
`specs/<feature>/<feature>-sdd-plan.md` from `feature-dir` (Bridge Plan Path Persisted For Resume,
FR-065; `contracts/flow-record-schema.md`). When `sdd_plan_path` is absent (bridge has not produced
a plan yet, or an old-schema record predates this field), `flow-next` derives the conventional path
itself — this is not an error and generates no `ASK`. This lookup applies on every invocation,
including a fresh (non-resumed) run right after the bridge first writes the field.

**Gate task-line pattern**: the Sliceability and Coverage Gate always uses the plugin's built-in `task_id_pattern`, `- \[[ Xx]\] T[0-9]{3,}` (`flow_next_default_task_id_pattern`). No config file is read and no warning is printed.

## Output — `--plan-check` mode (Scripted Plan Check Criteria, FR-072; round-26 remediation)

Evidence-only: this mode never blocks and never exits nonzero for a flagged task — a nonzero exit
is reserved for a genuine usage/read error (see Exit codes below). Output is one line per task per
criterion, to stdout, in task-number order, then the plan-level lines (C5, C6, C7, C8, C9, C10), then one summary line each for C1, C2, C3 and C4 (C3 is Tick-In-Task Write-Back, C4 to C7 are plan-structure criteria; all below):

```
PLAN-CHECK-C1 Task <N> <PASS|FAIL|EXEMPT> | WHY <reason>
PLAN-CHECK-C2 Task <N> <PASS|FAIL> | WHY <reason>
PLAN-CHECK-C3 Task <N> <PASS|FAIL|EXEMPT> | WHY <reason>
PLAN-CHECK-C4 Task <N> <PASS|FAIL> | WHY <reason>
PLAN-CHECK-C5 <PASS|FAIL|NOT-EVALUATED> | WHY <reason>
PLAN-CHECK-C6 <PASS|FAIL> | WHY <reason>
PLAN-CHECK-C7 <PASS|FAIL|NOT-EVALUATED> | WHY <reason>
PLAN-CHECK-C8 <PASS|FAIL|NOT-EVALUATED> | WHY <reason>
PLAN-CHECK-C9 <PASS|FAIL|NOT-EVALUATED> | WHY <reason>
PLAN-CHECK-C10 <PASS|FAIL|NOT-EVALUATED> | WHY <reason>
PLAN-CHECK-C1 SUMMARY <K> pass, <M> fail, <E> exempt
PLAN-CHECK-C2 SUMMARY <K> pass, <M> fail
PLAN-CHECK-C3 SUMMARY <K> pass, <M> fail, <E> exempt
PLAN-CHECK-C4 SUMMARY <K> pass, <M> fail
```

Per task the lines come in C1, C2, C3, C4 order; then any `PLAN-CHECK-DUPLICATE` lines, then the C5, C6 and C7
lines (one each, plan-level, no summary); the summaries come last, C1 then C2 (or the single C2
`NOT-EVALUATED` line) then C3 then C4.

- `PLAN-CHECK-C1 Task <N> EXEMPT` — the task carries a line matching
  `^No failing test:[[:space:]]*[^[:space:]]` (Bridge Brief Names Test-Driven Development, FR-069);
  `WHY` quotes that line.
- `PLAN-CHECK-C1 Task <N> PASS` — write-and-run-fail evidence found in the task itself, or via the
  backward cross-task fallback (Scripted Plan Check Criteria, FR-072); `WHY` names which.
- `PLAN-CHECK-C1 Task <N> FAIL` — neither an exemption nor write-and-run-fail evidence found; `WHY`
  states what was missing.
- `PLAN-CHECK-C2 Task <N> PASS` — the task's heading, body, or the plan's traceability table cites
  at least one FR/SC/T### ID that exists in `spec.md` or `tasks.md`; `WHY` names the id.
- `PLAN-CHECK-C2 Task <N> FAIL` — no such citation found; `WHY` lists any IDs seen that did not
  resolve, or states none were seen.

- `PLAN-CHECK-C3 Task <N> PASS` — Tick-In-Task Write-Back: the task's tick line (the first
  `sed -E 's/^- \[ \] (T###|T###)` substitution in the task block, FR-027) names exactly the T### IDs in
  the task's heading, and the step's three lines (the `sed` line, the count check and `git add`) each name the
  feature's own `tasks.md` by its repo-relative path (`specs/<feature>/tasks.md`, i.e. the feature dir's path from
  the repository root plus `tasks.md`); `WHY` lists the IDs.
- `PLAN-CHECK-C3 Task <N> EXEMPT` — the task's heading names no T### ID (an invented task), so the fixed
  step cannot be written for it; `WHY heading names no T### ids; nothing to tick`. Not counted as pass or fail.
- `PLAN-CHECK-C3 Task <N> FAIL` — the tick line names others or fewer IDs than the heading (`WHY` lists
  those only in the tick line and those only in the heading), the task has no tick line, or the IDs are right
  but any of the three lines names another `tasks.md` path (a bare `tasks.md` included; `WHY tick step names
  <paths> instead of <expected>`). Task
  headings are recognised with the same shared task-heading grammar as C1 and C2. C3 does not depend
  on `spec.md`/`tasks.md`, so it is evaluated even when C2 is `NOT-EVALUATED`, and it is evidence only:
  a C3 `FAIL` never changes the exit code or any C1/C2 line.

- `PLAN-CHECK-C4 Task <N> PASS` — the task block carries a `**Files:**` line and an `**Interfaces:**` line, each with
  content (text after the marker on the same line, or a non-blank line directly under it that is neither a heading
  nor the other marker); the superpowers `writing-plans` task template requires both. Markers inside a ``` or ~~~
  code fence do not count.
- `PLAN-CHECK-C4 Task <N> FAIL` — either is absent or empty; `WHY missing <**Files:**|**Interfaces:**|**Files:** and **Interfaces:**>`.
- `PLAN-CHECK-C5 PASS` — the task numbers, in plan order, are unique and run 1, 2, ... K; `WHY` gives K.
  `PLAN-CHECK-C5 FAIL` — they do not (a gap, a duplicate, out of order, or not starting at 1); `WHY` lists the numbers
  seen and those expected. `PLAN-CHECK-C5 NOT-EVALUATED` — the plan has no task headings.
- `PLAN-CHECK-C6 PASS` — an "Invented Items" heading (any level; the long form "Invented Items Requiring Review"
  matches) is followed, before the next heading, by a line with content once HTML comments, one list marker and
  horizontal rules are discounted (`None.` counts). `PLAN-CHECK-C6 FAIL` — no such heading outside a code fence, or the
  section is empty; `WHY` gives the plan line for an empty section. The bridge brief tells the writer to keep the
  heading, with `None.`, when nothing was invented.
- `PLAN-CHECK-C7 PASS` — no heading that is not a Task heading (shared task-heading grammar) sits between the first and
  the last Task heading. `PLAN-CHECK-C7 FAIL` — one or more do; `WHY` lists each as `line <N>: <heading>`, joined by `; `.
  The vendor `task-brief` awk resets only on the next Task heading, so such a heading is folded into the preceding task's
  brief. Headings before the first task, after the last task and inside ``` or ~~~ fences are not counted.
  `PLAN-CHECK-C7 NOT-EVALUATED` — the plan has no task headings.
- `PLAN-CHECK-C8`: a `Traceability` heading with a table before Task 1. `PLAN-CHECK-C9`: no heading after the last task.
  `PLAN-CHECK-C10`: no content after a `---` that follows the last Task heading. Fenced lines do not count; all three are
  evidence only.
- C4 to C7 are evidence only, like C1 to C3 (exit `0`), do not depend on `spec.md`/`tasks.md`, and are
  evaluated even when C2 is `NOT-EVALUATED`. They carry over the structural checks of the retired `supespec-plan`
  validator; its Traceability and trailing-heading/content rules are not carried over (see bridge.md,
  Scripted Plan Check Criteria).

**Unreadable `spec.md`/`tasks.md`**: if either file cannot be read, C2 is not evaluated for any
task. `flow-next` prints one line, `PLAN-CHECK-C2 NOT-EVALUATED | WHY <file> unreadable`, naming the
specific file, and prints no `PLAN-CHECK-C2 Task` lines. This does not block and is not an error
(exit `0`). C1 is unaffected, since it does not depend on `spec.md`/`tasks.md`.

**Malformed `spec.md`/`tasks.md`** (Malformed Spec/Tasks Definition, finding CHK007): a file that
CAN be read but is malformed — defined as: no `FR-`, `SC-`, or `T###` identifier can be parsed from
it at all — is treated the same as unreadable for C2 purposes. `flow-next` prints
`PLAN-CHECK-C2 NOT-EVALUATED | WHY <file> malformed: no FR/SC/T### identifiers parsed`, naming the
specific file, and prints no `PLAN-CHECK-C2 Task` lines. This does not block and is not an error
(exit `0`). C1 is unaffected, since it does not depend on `spec.md`/`tasks.md`.

**Unreadable plan file**: this IS a usage/read error — same as a missing `feature-dir` in normal
mode — and exits `1` with a one-line stderr reason, printing no `PLAN-CHECK-*` lines at all.

## Output — `--reconcile-check` mode (Read-Only Reconcile Check, FR-034)

Exactly one stdout line, exit `0`. The mode is read-only: it writes nothing and commits nothing (Operator-Approved
Residual Flip, derived reading: tasks are checked off when SDD's per-task review passes, so nobody flips a box
afterwards; a plan-cited task still open when this check runs is a task whose review has not passed; the
check's question offers no answer that marks a task complete). One of:

```
NEXT bridge | WHY open-tasks proceeds with re-run the open tasks once (reverse: ...) | SAY <token> | THEN append <token> to the reconcile row Note
ASK tasks cited by the plan but still open: T..,T.. — re-run the open tasks | leave open with reason | stop?
ASK the plan was first committed (<sha>) after a tasks.md checkbox-tick commit (<sha>), so there is no bridge baseline to compare against: re-bridge | proceed with reason | stop?
ASK tasks.md changed beyond checkbox flips since the bridge (<sha>): re-bridge | proceed with reason | stop?
NEXT finish | WHY every plan-cited task is checked in tasks.md
```

- The open-task `ASK` is printed when any task ID in the plan's task headings (the gate's fence-aware heading
  regex, the shared task-heading grammar) is still `- [ ]` in `tasks.md`. The IDs are listed comma-separated
  with no spaces; the contract does not fix their order.
- The late-commit `ASK` (Plan Committed Before The Build, Task 61) is printed first, before either question
  below, when the plan's FIRST commit comes after a `tasks.md` checkbox-tick commit: a commit that checked
  (`- [X]`/`- [x]`) a task ID the same file had open (`- [ ]`) in that commit's parent, and that is an ancestor of
  the plan's first commit. The plan was then committed late, so the bridge commit is not a baseline and
  `tasks.md` would be compared with itself; the check never reports that as all clear. The first `<sha>` is the
  plan's first commit, the second the most recent such tick commit before it. The bridge stage commits the plan
  and the flow record when the plan is accepted and after any edit to it (`bridge.md`), so this ASK is the
  backstop for a plan that was not committed at the bridge. A tick in the same commit as the plan's first commit,
  or a `tasks.md` commit that only adds or rewords lines, is not a tick commit before it.
- The beyond-flips `ASK` is printed when `tasks.md` differs from its blob at the bridge commit (the last
  commit touching the plan path) by more than checkbox flips: `- [ ]`, `- [X]` and `- [x]` are normalised to
  `- [?]` before comparing, the same flip exception Change Size Classification (FR-055) uses. The comparison
  is over the whole file: trailing blank lines are ignored and a moved task line counts as a change.
  `<sha>` is the short bridge commit.
- Since 0.7.0 the open-task `ASK` is the second occurrence (Group 2 retries above): the first time, with no budget set, the `reconcile` row present and the record undamaged, the check prints the `NEXT bridge` line instead, with the `auto-decision: open-tasks = re-run the open tasks once (tasks still open after the build: T..,T..)` token. With a budget set or the config unreadable the `ASK` carries a `WHY` naming it. It never prints `NEXT finish` while a plan-cited task is open.
- Since 0.7.0 the late-commit `ASK` is the second occurrence: the first time (the `reconcile` row exists and does not yet carry the token) the check skips the beyond-flips comparison and prints `NEXT finish | WHY late-plan-baseline proceeds with skip the beyond-checkbox comparison | SAY <token> | THEN append <token> to the reconcile row Note` (or the open-task `ASK` with the same `SAY` and `THEN append` segments), exit `0`.
- Otherwise `NEXT finish | WHY every plan-cited task is checked in tasks.md`.
- An unreadable flow record is the fourth possible output: the every-mode check (Unreadable Flow Record
  Detection, FR-054) runs before this mode's comparison and prints, in place of the question above,
  `ASK flow record unreadable: start fresh | pick another record | stop? | WHY <record>: <reason>`, exit `0`.
- A malformed Stage Table row appends `; malformed row: <stage>: <reason>` to the WHY of whichever of these
  lines is printed.
- When both conditions hold, the beyond-flips `ASK` is printed (a stale plan makes the open list
  untrustworthy); still exactly one stdout line.
- An unreadable or missing `tasks.md` or plan, or a plan with no commit touching it (no bridge commit to
  compare against), exits `1` with one stderr line and nothing on stdout: the check could not evaluate, and
  that is never reported as all clear. Two more cases exit `1` the same way (fail closed, as the
  Sliceability and Coverage Gate does), evaluated only when the beyond-flips condition does not hold (a
  changed `tasks.md` already asks a question): `tasks.md` with no `- [ ]`/`- [X]`/`- [x]` task lines (stderr
  `--reconcile-check: could not evaluate: no task lines in <tasks.md>`), and a plan heading citing an ID that
  appears in `tasks.md` neither open nor checked (stderr `... the plan cites IDs absent from <tasks.md>: T..`).
  Paths in these messages are repo-relative.

The open-task question has exactly three answers (Re-Run Option At The End-Of-Build Check):
"re-run the open tasks" (the flow re-enters the Bridge Seam for the still-unchecked IDs only, then the Build
Seam, reconcile, and this question again: the route converge already uses; the bridge scaffold lists only
unchecked IDs and puts checked ones under "Already complete", so only the open tasks are re-planned and
re-built. It is NOT the Go-back Type C resume: SDD deletes its workspace and ledger when its final review is
clean, so a resume without the ledger would re-dispatch the whole plan. How the second plan is saved follows
Bridge Plan Path Persisted For Resume, FR-065, and is not changed here; rows are recorded exactly as the
converge re-entry records them); "leave open with reason" (the reason is recorded in the `reconcile` row
`Note`, under the existing Note conventions); and "stop" (Operator Stop: the `reconcile` row is `stopped`).
There is no answer that marks a task complete. The beyond-flips question's answers are "re-bridge",
"proceed with reason" and "stop?".

## Output — `model-guidance:` lines (Amendment 2026-09-26 round 26)

In addition to the one `NEXT`/`ASK` line above, `flow-next` MAY carry the guidance text, prefixed
`model-guidance:`. On the S1 `ASK` line it is the final ` | SAY <text>` segment. Where a `NEXT` line is due it is an **inline warning**
on that line (operator-directed autonomy amendment 2026-11-19, superseding the guidance ASK of D-r33-7: guidance never stops the flow):
`NEXT <stage> | WHY <why> | SAY <text> | THEN append `model-guidance: shown` to the <stage> row Note`, exit 0, until the
stage's Note carries `model-guidance: shown`; the next call prints the plain `NEXT`/`ASK` line. The `WHY` carries what the replaced
`NEXT` line carried (including the gate summary). Stdout is a single line either way. Order at the
build point: plan-review `ASK`, then (after `plan-accepted`) `NEXT build` carrying the build-point inline warning. The guidance is emitted at exactly two points (Model Guidance At Two Seams, D58; Design-Point Model
Guidance, FR-067; Build-Point Model Guidance On SDD Path, FR-068). Exact text, fixed by this
contract per design §15.2's delegation ("Exact line text is fixed in
`specs/009-supespec-flow-plugin/contracts/flow-next-cli.md` at plan time") — **flagged for
operator/reviewer confirmation**, since the wording itself (unlike the prefix and the content
requirements it must cover) is this contract's own choice, not a string the spec or design
dictates verbatim. *(Resolved: the operator confirmed both lines below, with the build line shortened.)*

Each `model-guidance:` text is emitted inside **one physical line** with no embedded newline. The
blocks below wrap only for readability. The emitted string is the block's lines joined with a single
space, and tests compare against that joined string.

**Design point** — emitted when the stage `flow-next` is about to report as `NEXT`/`ASK` is the
first of `brainstorm`, `specify`, `clarify`, `plan`, `writing-plans` that is neither `done` nor
`skipped` in the flow record (research.md §6/R-b):

```
model-guidance: recommend switching this session to /model opus for solution design and planning;
stays in effect until the build handoff (Opus Guidance In Delivered Flow Only, D56)
```

**Build point** — emitted when the stage `flow-next` is about to report as `NEXT`/`ASK` is the
stage literally named `build` (Build Path Recorded By Stage Name, FR-071; research.md §7/R-c —
never `implement`, never `executing-plans`):

```
model-guidance: switch this session to a cheaper model (e.g. /model sonnet); SDD dispatches each
plan task through the plan's supespec routing preamble (resolve-route), and picks the most capable
model for its final review, unless your project caps dispatch tiers
```

The routing wording above is true only when the bridge has written the plan's routing preamble (Tier Line Per
Task And Routing Preamble, FR-073), so it is printed only when the `bridge` row is `done` (which includes the
Sliceability and Coverage Gate pass line). For a `build` with no bridge row done, such as the Superpowers Only
flow (brainstorm, writing-plans, build: its plan has no Tier lines and no preamble), the line instead names SDD's own
Model Selection (Task 61, finding M1; spec.md FR-068):

```
model-guidance: switch this session to a cheaper model (e.g. /model sonnet); SDD chooses each task's
model by its own Model Selection guidance and picks the most capable model for its final review,
unless your project caps dispatch tiers
```

Both lines were confirmed by the operator on 2026-09-26, and the build line was first shortened at
the operator's choice ("Shorter build line"; spec.md Clarifications, Session 2026-09-26 (round 26)),
then its escalation clause was corrected from "the most capable model" to "one tier higher" after
`/speckit-analyze` finding I2 (One Tier Up (Recommended); spec.md Clarifications, Session 2026-09-26
(round 26)).

**Suppression**: before emitting the build-point line, `flow-next` MUST check whether the `build`
row's `Note` already contains the substring `model-guidance: shown` (`contracts/flow-record-schema.md`);
if present, that line is suppressed for this invocation. Before emitting the design-point line,
`flow-next` MUST check EVERY row among `brainstorm`/`specify`/`clarify`/`plan`/`writing-plans`
present in this run's Stage Table, not only the row it is about to report — if ANY of those rows'
Notes already contains `model-guidance: shown`, the design-point line is suppressed for this
invocation, even when the row it is about to report is a different one of the five (round-26
remediation, third-reviewer finding Q13: a per-row-only check lets the line re-fire on the next
design stage after an earlier one is shown-then-skipped). The skill, not `flow-next`, is responsible
for writing `model-guidance: shown` into the reported row's `Note` immediately after showing the
line to the operator (joined with `; ` to any existing Note content, per `flow-record-schema.md`) —
`flow-next` only reads Notes to decide whether to emit, it does not write them.

**Never emitted**: on the `implement` or `executing-plans` build-path stage names (Clarifications,
Session 2026-09-26 round 26, "SDD path only"), and never more than once per stage row regardless of
how many times `flow-next` is invoked while that row's status has not advanced (research.md §6/R-b).
Both design-point and build-point lines can appear in the same run (once each, at their respective
points) but never twice each.

**Relationship to the primary `NEXT`/`ASK` line**: on the S1 `ASK` the guidance is a final ` | SAY <text>` segment (after any
`; malformed row:` suffix); where a `NEXT` is due it is that `NEXT` plus the inline warning above, only while the Note
lacks `model-guidance: shown`. Stdout is still exactly one line.

## Exit codes (summary)

| Code | Meaning |
|---|---|
| `0` | A `NEXT`, `ASK` or `END` line was printed to stdout — the normal success path for both an unambiguous next step and a question the operator must answer. |
| `1` | `flow-next` could not evaluate at all (bad arguments, an `--active` record of `--opening` that does not exist or is unreadable, `feature-dir` missing, `flow-record-file`'s parent directory missing; in normal mode, a flow record with no Stage Table header `| Stage | Status | Note | Artifact |`, whether the Stage Table is missing or its header is column-aligned). Stderr carries a one-line reason and stdout is empty; such a record is never reported as "no pending stage". `--plan-check`, `--measure-rerun` and `--reconcile-check` keep their own exit behaviour. `--auto-decision` exits `1` with a stderr refusal, and nothing on stdout, for a registered stop of class `approval` or `context` or one the registry does not mark removable. `--approval-check` and `--approval-round` exit `1` with the `ASK could not read the plan for the approval check:` line when an input cannot be read, and `--approval-check` exits `1` with one `NOT-APPROVED` line per gap (a gap is the normal fail-closed result, not a script error: the caller parks the tasks named). The skill must stop and report this to the operator rather than guessing. |
| `2` | Any two of `--measure-rerun`, `--plan-check`, `--reconcile-check` and `--auto-decision` given together, or an invalid `--auto-decision` value (blank, forbidden character, unregistered stop id, row absent from the record) (Exclusive Flags Violation, finding U3), or an `--opening` usage error (an unknown argument, a flag with no value, a bare carriage return in a value), or an `--approval-check` or `--approval-round` usage error (no plan, an unknown argument, a plan path with a newline, carriage return or `|`): a one-line usage error on stderr, no stdout output. Kept clear of `1` (the "could not evaluate at all" usage errors) so a caller can distinguish "contradictory flags" from every other usage error without a breaking change to the existing `0`/`1` contract. |

An unreadable flow record and a `none`-size measurement are **exit `0`** with an appropriate
`ASK`/`NEXT` line — neither is a script error; they are inputs this contract defines behavior for.
A missing `go_back_prior_blob` is **exit `0`** when `HEAD~1` carries the blob (the fallback above)
and **exit `1`** with the stderr line `--measure-rerun: baseline missing` when it does not. In `--plan-check` mode (round-26 remediation), every
flagged task, an unreadable `spec.md`/`tasks.md` (C2 not evaluated), and a clean plan are all
**exit `0`** for the same reason — evidence-only, never a gate (Scripted Plan Check Criteria,
FR-072); only an unreadable plan file itself is exit `1`.

## Testing contract (ties to Research §2)

`flow-next`'s own test suite (`supespec/flow-next/tests/test_flow-next.sh`) MUST assert, at
minimum, one case per row in this contract: both output shapes (`NEXT`/`ASK`) in normal mode, the
`--measure-rerun` size-classification output for each of the four size classes plus the
checkbox-flip exception, the unreadable-record `ASK`, the missing-`go_back_prior_blob` fallback,
and exit code `1` on a missing `feature-dir`. This is the same edge-case list Success Criteria
(SC-009) already names (checkbox-flip commit, size=none, all-stages-dropped, missing
`go_back_prior_blob`).

**Amendment 2026-09-26 round 26 additions (design §15.7; Model Guidance Emitted Exactly Where
Specified, SC-014)**: the suite MUST also assert: the design-point `model-guidance:` line appears
exactly once per run, at the first solution-design stage this run executes, and never again once
that stage's row `Note` contains `model-guidance: shown`, and never after that stage is `done`; the
build-point `model-guidance:` line appears when and only when the next stage is named `build`, and
never when it is named `implement` or `executing-plans`; both lines' exact text matches the strings
fixed above, verbatim. A **shown-then-skipped fixture** (round-26 remediation, third-reviewer finding
Q13): the design-point line is shown on `brainstorm`, `brainstorm` is then skipped, the next design
stage is `specify` — the suite MUST assert the line does NOT re-emit on `specify`, because
`brainstorm`'s row still carries `model-guidance: shown` (SC-014).

**Round-26 remediation additions (design §15.9; Scripted Plan Check Decides Deterministically,
SC-017)**: the suite MUST also assert the `--plan-check` mode's C1 and C2 output, including the
probe's real-content traps: a fenced example task heading (not mistaken for a real task boundary), a
heading that cross-references another task's number in its own title (not mistaken for that task's
own number), soft-wrapped continuation lines (joined before matching), a cross-task TDD split (the
backward same-`Test:`-path fallback), the exact `No failing test: <reason>` exemption marker, and a
planted defect flagged under the wrong criterion (C1 flagged as C2 or vice versa), which MUST fail
the test — plus one real repo plan run end to end.
