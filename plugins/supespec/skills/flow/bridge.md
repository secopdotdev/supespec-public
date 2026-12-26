Contents: Bridge Seam (S3a) — Compaction Suggestion; Bridge Seam (S3b) — Main-Session Plan Writing; Bridge Seam (S3c) — Sliceability and Coverage Gate; Bridge Seam (S3d) — Plan Summary; Finish Seam (S7a) — Progress Step.

## Bridge Seam (S3a) — Compaction Suggestion

Before starting the bridge, offer `/clear` then `/supespec:flow resume` as an option to clear
context. This is optional, not required: proceed straight into the bridge if the operator declines
or does not respond to the offer. (spec.md FR-026; tasks.md T037)

## Bridge Seam (S3b) — Main-Session Plan Writing

The main session writes the plan itself; no plan writer is resolved or dispatched. First read
`${CLAUDE_PLUGIN_ROOT}/reference/planning-rules.md`, then invoke `superpowers:writing-plans` in the main session with
these settled inputs:

- Approved spec (`spec.md`, cited, not re-derived)
- Design documents (`plan.md` plus `research.md`, `data-model.md`, `quickstart.md`, `contracts/`
  where present, and the design doc if any)
- Decomposition scaffold (`tasks.md` — every plan task heading lists explicitly, with no ID
  ranges, the T### IDs it covers; every unchecked T### is covered; already-checked IDs listed
  once under "Already complete")
- Global Constraints (the constitution's principles, when the constitution is filled in)
- Save path (the plan's recorded path, else the one `orchkit new plan <feature>` prints)
- Execution method, pre-supplied as `subagent-driven-development`

On a bridge re-run for operator changes (S3d), the operator's change notes are one more
settled input alongside the six above.

A plan file holds 15 tasks and 40 KB at most. A feature that needs more is written as parts: `<name>.md`,
`<name>-part2.md`, `<name>-part3.md`, each a complete plan file that numbers its tasks from 1. The coverage gate and
`--reconcile-check` read them as one text; `--plan-check`, the build's approval gate and the `plan-accepted` hash
cover every part. The gate names a part whose approval round is still to run.

When the page is split (`progress.md` has the plan index; a legacy page skips this), register the plan by its task titles
before writing any detail, so nobody writes or reviews a task that is then cut:

1. `orchkit progress add --title <title> --requirement "<words the user typed>" --task "<title> :: <done when>"...`. Text a
   Claude session wrote (a spec, an order, a review finding) goes in `--proposal`, also when the user approved it; quote
   the approval in its own `--requirement`. `add` names the file after the title, so a part's title ends in `part2`,
   `part3` (no space). Parts add `--requirement-id R<n>a`, `R<n>b`, ..., `R<n>` being the next free
   plan number.
2. `orchkit progress scope <plan ID>`: give what it prints to one new `supespec:reviewer-sonnet`, and record the answer with
   the command it names. Never answer it yourself.
3. Write the details of the tasks that stay into the file `add` made. A task set aside keeps its number, its heading and
   its `Not built` line: never detail or dispatch it, and count a `PLAN-CHECK` FAIL on it as a pass.

A file that is already written takes `orchkit progress add --plan <path> --requirement "..."`, then step 2. A re-run keeps
the header, requirement and task table, updates its rows, and repeats step 2 when a task is new or renamed.

The main session does not wait for review and does not begin execution. It reports the plan path and the task
count (spec.md FR-027; tasks.md T038).

Spec gap (0.7.0, stop #37): where the spec is silent, do not ask first: settle it from the spec and the operator's objectives, and keep a list of each assumption with its cost if wrong. The list goes in the planning-end message, the Plan Summary below (S3d), which is shown, not asked. A gap that conflicts with a spec rule, or whose readings differ in user-visible outcome, is still asked before writing; the plan never changes a spec rule, and an assumption is never filed as an "open decision". The task's `reject` verdict follows `reference/handoff-contract.md`.

Between Task 1 and the last task, put no heading other than a `### Task N` heading; label steps in bold, as the writing-plans template does.
Put a `## Traceability` heading before Task 1 with a table mapping each task to the `FR-`, `SC-` or `T###` ids it covers, and end the plan with the last task: no heading after it, and nothing after a closing `---`.

Author every task per `superpowers:test-driven-development`:
a step to write the failing test and run it to confirm it fails MUST precede the task's first
implementation step, or the task MUST carry the exact line `No failing test: <reason>` — matching
`^No failing test:[[:space:]]*[^[:space:]]` (literal, case-sensitive, non-empty reason) — anywhere
in the task. The `No failing test: <reason>` line MUST appear on its own physical line — a line
starting with `No failing test:`, not folded inside a bullet or bold text — so that both the
Scripted Plan Check Criteria (FR-072, C1) and the Haiku Plan Check (FR-052) can recognize it. This
is the same rule Task 22 (T107)'s scripted check and Task 36 (T042)'s Haiku check both apply
(spec.md FR-027, FR-069; tasks.md T038).

Put one fixed step, the Tick-In-Task Write-Back step, in EVERY plan task that has
`T###` IDs in its heading, immediately before the task's commit step (the writing-plans template ends each task with a
"Commit" step; the tick step goes just before it, never after it, so `tasks.md` is in the task's own commit). The step is
omitted for a task whose heading names no `T###` ID: there is nothing to tick. The step flips that task's own `T###`
IDs (the ones in its heading) in `tasks.md`, checks the result, and puts `tasks.md` in the same commit as the task's
code. It names `tasks.md` by its repo-relative path, `specs/<feature>/tasks.md` (write the feature directory's name out
in place of `<feature>`), in both lines, because an SDD implementer's Bash runs from the repository root, not from the
feature directory. For a task whose heading names `T001, T002` the step text is exactly:

```bash
supespec-tick specs/<feature>/tasks.md T001 T002
git add specs/<feature>/tasks.md
```

The `git add` runs immediately before the task's commit step, so `tasks.md` lands in the same commit as the
task's code. `supespec-tick` is in the plugin's `bin/`, which Claude Code puts on the Bash `PATH`. It uses POSIX tools
only, so it runs with GNU or BSD (macOS) `sed` alike, and it holds no command substitution, which would prompt
whatever the allow list says. It exits 1 and changes nothing unless every named ID is on exactly one task line, and
exits 2 when given no ID. SDD's implementer runs
the step because it is part of the task text that SDD's own `scripts/task-brief` extracts; SDD's
task reviewer checks it in the review package. No scripted check requires the tick line since 0.4.0 (the former
criterion C3 was removed; a plan that carries it stays valid). This replaces the Step-5 hook and the
Checkbox Ticker on the live build path (spec.md FR-027, FR-072; Clarifications, Session 2026-10-10).

Put one more fixed step, the State Write-Back step, in EVERY plan task of any plan SDD builds (the bridge plan, Superpowers
Only, the `writing-plans` route), after the task's commit step. Write the plan
stem, `<n>` and `<total>` out in full (the plan file's name without `.md`, the task's number, the plan's task count):

```bash
orchkit state set .superpowers/sdd/<plan-stem>/STATE.md --done <n>/<total> --last "Task <n> $(git rev-parse --short HEAD)" --next "<next task heading or none>"
```

The step is display-only: a failure is reported, never fatal, and the task is done without it.

**Split page** (`progress.md` holds one row per plan, `${CLAUDE_PLUGIN_ROOT}/orchkit/README.md` "Progress: the split layout"; a legacy page skips this):

- At build start: `orchkit progress doing <plan ID>`; read only what it prints.
- Take each task from `orchkit progress next <plan ID>`: it offers no Later task while a Core task is unfinished.
- A subagent's brief carries `orchkit progress show <task ID>` output, never the whole plan.
- After a task's checks pass: `orchkit progress done <ID> --proof "<sha>; <check>"`, committed with the work; then `orchkit state set <STATE.md> --next "<ID>: <first action>"`, so STATE.md names plan and task.
- A question for the user: `orchkit progress wait <ID> --question "<question>" --pick "<pick>" --reason <sign-in|password|payment|signature|physical|approval> --tried "<what you tried>"`, then the next task. Without one of these reasons, do the step yourself or hand it to a session that can.

The routing command named in `SKILL.md` is `bash "${CLAUDE_PLUGIN_ROOT}/routing/resolve-route"` (Claude Code has
already substituted the installed plugin's absolute path there). Two more things hold for the plan (Tier Line Per Task):

1. Every task carries exactly one line, on its own physical line, `Tier: T<n> <label> — <reason>`. The tier is the
   first match from the top of this list; an unclear task takes the higher tier:
   - `T4 hard`: the task's title or goal names a safety boundary (fail-closed, atomic write, lock or concurrency,
     confinement, deny-list, escape, CSP, leak, auth).
   - `T3 challenging`: the task block is 250 or more lines, or defines 10 or more test functions, or 2 or more later
     tasks consume its output, or it is fix work whose cause is known and that touches 2 or more sites, or it asks for a choice between named
     designs.
   - `T2 medium`: the task names its exact files, behaviour and test cases in prose but does not contain the code.
   - `T1 easy`: the task contains the complete code or the literal commands, and the work is transcription, a
     single-site mechanical fix, a known-cause fix at a single site, or batched same-shape edits. T1 and T2 both start on
     `executor-sonnet` medium: code work is never on Haiku. Which executor seat a task gets, `executor-haiku` for exact-text
     work included, is decided by `${CLAUDE_PLUGIN_ROOT}/reference/executor-routing.md`, never by the tier alone.
2. The plan's Global Constraints carry one line pointing at the "Routing (supespec)" paragraph below, not a copy of it.
   The paragraph is this section's text, with `<ROUTE>` the routing command above (keep its double quotes, so a path
   with a space still works):

Routing (supespec): before every implementer or reviewer dispatch for a task, run `<ROUTE> <tier> <seat>` with the
task's `Tier:` value (T1, T2, T3 or T4) and the seat: `start` (the first implementer; its seat is chosen from
`${CLAUDE_PLUGIN_ROOT}/reference/executor-routing.md` by the task's traits, first match wins, never by the tier alone: for a Sonnet row run
`<ROUTE> T4 start` (high) or `<ROUTE> T3 start` (medium), and name a Haiku or Opus seat by hand), `review` (the per-task
reviewer; a task that is risky by `${CLAUDE_PLUGIN_ROOT}/reference/review-protocol.md` (Definitions) adds `--boundary security`, `gate` for a gate or validator task, `irreversible` for irreversible work), `root-cause` (the Opus medium root-cause step), `round4` (the executor that builds the root-cause fix
handoff; that rebuild is re-checked on the `root-cause` seat). The seat that `${CLAUDE_PLUGIN_ROOT}/reference/executor-routing.md` (Fix rounds) names is resumed for each fix round;
the scoped re-review after each takes its seat, scope and resume rule from `${CLAUDE_PLUGIN_ROOT}/reference/review-protocol.md`, and a fresh implementer
(only when the original cannot be resumed, or when `${CLAUDE_PLUGIN_ROOT}/reference/executor-routing.md` (Fix rounds) calls for a fresh seat) uses the `start` seat, chosen from the same list. What a finding that still fails after the fix triggers is `${CLAUDE_PLUGIN_ROOT}/reference/review-protocol.md` (Failed fixes). This overrides SDD's built-in fix loop: no SDD fix round beyond the protocol's;
the `root-cause` seat writes a fix Task Handoff for an executor (the `round4`
seat). The command prints one line,
`<agent> model=<model> effort=<effort>`: a `supespec:<name>` agent, or `general-purpose model=<model> effort=<effort>`
when that agent's file is missing (the effort token is omitted when the map leaves the effort unpinned).
Dispatch that `subagent_type` and pass the printed `model`, and the printed `effort` only when the line names one. Append to the ledger
`Routing: Task <N> <seat> -> <the printed line> (<the route: line it wrote to stderr>)`. A seat named by hand has no printed line: write the list's own
`<agent> model=<model> effort=<effort>` and record it as `Routing: Task <N> start (by hand, executor-routing.md row <n>) -> agent-<id> supespec:executor-haiku model=haiku effort=medium` (the Opus test seat:
`Routing: Task <N> test (by hand, executor-routing.md row <n>) -> agent-<id> supespec:executor-opus model=opus effort=high`), the `agent-<id> <route line>` shape that `orchkit ledger routes` and `doctor audit-dispatch --routes-file` read. If the command is missing
or exits non-zero, stop and ask the operator; never pick a model yourself. The final whole-branch review and its
fix wave follow your own Model Selection. When it runs, what it covers and which seat takes the first review are `review-protocol.md`'s Per merge batch rule, which overrides SDD there: one for the merge batch, not one per piece of work. With an Opus allowance of 0, no SDD Model Selection step picks Opus: take the seat from `orchkit ledger first-review <base>..<head>`, adding `--allowance 0` when the 0 is the flow record's `opus-allowance:` token, and `--risky` when the batch holds a plan with a risky task (that first review and its re-check then run at high). After the fix wave lands, one scoped re-review follows (`review-protocol.md`: its scope and reviewer). `orchkit ledger summary --ledger <ledger>` prints one line per task and the totals, and `orchkit ledger rulings --ledger <ledger>` every `Ruling:` line. At the finish, before the PR body, run `orchkit spend <session transcript>` and put the per-model totals in it. Record each fix round, re-review, merge or ready as a ledger line with one `orchkit ledger note` call in a Bash call you already make (the merge, the `orchkit wait`), not as a separate turn; `--timeline <timeline.tsv> --seat <seat> --agent <id>` appends its timeline row in the same call. Order: write the `fix-round` line before the fix dispatch or in a later Bash call joined with `;`, never after `&&` on a command that can fail (a timed-out `orchkit wait` exits 124); write `re-review`, `merged` and `ready` after their result, joined with `&&` to the command that produced it.
A notification that a child is waiting on its own background work is not its report; act only on the report.

Controller checkpoints (`${CLAUDE_PLUGIN_ROOT}/orchkit/README.md` lists every verb; with no orchkit config they are advised, not required): run `orchkit sweep` at every wave boundary (exit 0: end the turn with no report; exit 1: act on the printed lines; exit 2: fix or report the broken check), hold `orchkit merge-lock acquire --owner <task>` while merging and `release` it after, run `orchkit post-merge --branch <branch> --plan <plan>` after each merge (it ends with the clean-up), and `orchkit cleanup` for a merged branch's worktree and scratch. The full suite runs in a landing worktree under `orchkit merge-lock acquire --owner landing`, never the main checkout, and the integration branch does not move until the suite ends. Never give a test run a total time limit: a slow one must still end with its own result, so stop it only when it makes no progress (`orchkit suite` and `orchkit slot run --timeout` do that). Wrap another long background job in `timeout N`; a subagent runs commands in the foreground and returns a job over 10 minutes to the controller. At the end of the build, add a `Waiting on you` row to `progress.md` for each report's `Rulings needed:` line, with its `Reason:` and `Tried:` (split page: `progress wait`).

Config offer: the last question of the flow's opening round is `ASK keep an orchkit config (.supespec/orchkit.toml) for this project? | yes, write a minimal config (Recommended) | no, never ask again`, asked only where no config and no `.supespec/orchkit-declined` exist; a yes also turns on the opt-in Bash wait-guard. Its answers are the two lines `flow-next` prints: `THEN if the config answer is yes | write .supespec/orchkit.toml holding only [project] integration_branch = "<b>", then commit it (before a new worktree is created)` and `THEN if the config answer is no | create .supespec/orchkit-declined in the main worktree and commit it`.

Measured orchestration lessons (dispatch, tests, memory, subagent context): `${CLAUDE_PLUGIN_ROOT}/reference/orchestration-lessons.md`, read on demand.

### Pre-approvals (0.7.0)

Operator ruling 2026-11-19: prefer pre-approval to stopping during the build. A plan with outward-facing, irreversible, spending, access-changing or Opus actions seeks their approval while it is planned, before execution. A merge or a deploy of the work after its gates pass, a `git push [-u] origin <branch>` of the work's branch and its `gh pr create`, written on their own, are none of these: it gets no row, needs no blanket and is never asked (plugin default, `reference/autonomy.md`, "Merge and deploy"), and an answer already recorded is never asked again, in a re-run, a resume or a parked-tasks batch. The format lives here, not in `planning-rules.md`. The plan carries:

1. A `## Pre-approvals` section before Task 1, always written: a table with one row per action the tasks will take, or the header row alone when nothing needs approval.

   | ID | Class | Action | Task | Cost | Note |

   `ID` is a plain id (A1, A2, ...). `Class` is `outward` (a push, a PR, a message, a POST/PUT/DELETE request), `irreversible` (a delete, a force operation, a migration, `rm -rf`), `spend` (real money: buying, paying, subscribing, provisioning billed resources; one row per purchase, stating each amount), `access` (granting or revoking permissions, roles, keys or tokens, sharing or visibility, firewall or allow rules), `cost` (a task whose model or token estimate exceeds `[approvals] budget_usd`; a note only, never asked; never use it for a purchase) or `opus` (an Opus dispatch known at plan time). `Action` says what happens and `Cost` says the cost if wrong, both in plain words, because the operator is asked about each. `Task` is the task number. `Note` stays empty until the operator answers, then holds `approved: <answer>` or `declined: <answer>` with no `; ` and no `|`; an approving `<answer>` is `yes` or the chosen option's label, with nothing added. The keyword list that decides which task text is a risky action is in `${CLAUDE_PLUGIN_ROOT}/reference/autonomy.md` ("Pre-approval classes"); a project extends it in `.supespec/project-rules.md`. List every action a task's text names that the list matches.
2. One line per task, on its own physical line: `Approvals: A1, A2` (the rows its actions need) or `Approvals: none`. A task expected to cost more than `budget_usd` also carries one line `Estimate: $<n>` (USD); the check prints it as a `NOTE`, and no dollar total asks or parks a task.

Every route that writes a plan follows this, not only the bridge: the Spec Kit bridge (S3b, S3d), Superpowers Only, and the Full flow's `route: writing-plans` path. On the two `writing-plans` routes the plan writer writes the same section and lines, and at the plan's end the controller runs `flow-next --approval-round <plan> --record <record>` and asks its questions in one `AskUserQuestion` call (no plan verdict beside them there), recording the answers as below. Record the plan's repository path as the Artifact of the `writing-plans` row (and as `sdd_plan_path` when the record has it): `flow-next` reads the plan from there. `flow-next` itself runs the round and the check before it prints `NEXT build` on every route: a pending question, a damaged table or an unreadable plan prints one `ASK approve the pending approvals of the plan before the build:` (stop `approval-pending`) instead, and you run the round it names. A plan older than 0.7.0 (no `## Pre-approvals` table) is not failed: the round warns once and asks ONE question that lists every flagged action of the whole plan, before the build starts or resumes, never one question per wave.

Before a blocking question in the build, dispatch every ready task that does not depend on the answer and start pending gates in the background, then ask; a parked task waits for its answer. Run coupled seats one after the other, never in parallel: when one seat creates a name the other's files must call, the second starts after the first's commit. Before the round in S3d, the plan writer may run `orchkit pins <plan>` and add the tests that pin the change, judging the rest, and never re-runs the round for it. Every commit carries a `Task: <task id>` trailer: the controller's commits carry `Task: controller`, and every brief carries a `Commit trailer:` line naming the task's; `orchkit sweep` reports a commit with none. The controller's own scratch (PR bodies, review packages, reply drafts) goes under `.scratch/<task>/` in the project root, made with `mktemp -d`, never `/tmp`.

Every round offers "approve every action in <plan>: N actions, M Opus tasks" (it says what it covers, the Opus tasks and the risky actions, never a deletion, spending, an access change or anything that cannot be undone: each waits for its own yes, one item at a time, so give each its own row and ask each `ASK approve this one item?` on its own (further calls past 4), in the parked-tasks batch too; the first question of a table round, the one question of an older plan's round, and the parked-tasks batch below). When it is taken, write `approved: all (<plan path>)` in the Note of the `isolate` row of the flow record (joined to its other tokens with `; `), and write `declined: all (<plan path>)` for an older plan's "approve none"; the last token for a plan stands. After that `--approval-check` prints `APPROVED-BLANKET <plan>: N actions; ...` and one `COVERED` line per action it covers, so the approval is never silent; show those lines inline. An Opus answer given in the same round (an allowance, 0 or "allow none" included) is the more specific one and wins for the Opus tasks: the line then says `Opus excluded (opus-allowance 0)`, those tasks stay `NOT-APPROVED` and are parked, and the blanket covers the rest; no second question. Otherwise it says `M Opus tasks covered`. It names its plan and covers no other; a plan edited after the approval keeps it (a limit: re-run the round if the edit adds actions you did not mean to approve); it covers actions, not a damaged table or an unreadable plan.

`flow-next --approval-check <plan> --record <record>` is the mechanical check (exit 0, or exit 1 with one `NOT-APPROVED T<n> ...` line per gap); it fails closed. At execution an unlisted or unapproved action parks its task and the others continue: run the check before each wave, do not dispatch a task a `NOT-APPROVED T<n>` line names or a task in the parked list of a `NOT-APPROVED plan opus` line (`(parked: T<n>, ...)`: Opus actions beyond the allowance), run every other task; a gap line that names no task (a row, `plan` or a damaged table) stops the wave and asks, because the plan itself is wrong; ledger `Ruling: parked T<n>, <class> action not approved` for each parked task and show it inline. Ask the parked tasks in one batch per wave, at the end of the wave (stop `parked-tasks`: approve, decline, approve every action in this plan, or stop), never one question per task. The parking and the batch are this prose rule for the controller; the check's output is the mechanical part, because its `NOT-APPROVED` lines name exactly the tasks to park.

## Bridge Seam (S3c) — Sliceability and Coverage Gate

### Gate Invocation (FR-029)

After the main session has written the plan (S3b), invoke `flow-next`'s Sliceability and Coverage Gate
primitive — never recompute K or coverage in the skill itself:

```
bash ${CLAUDE_PLUGIN_ROOT}/skills/flow/scripts/flow-next <feature-dir> <record>
```

`flow-next` verifies two things: (a) Superpowers can find at least one sliceable task in the plan,
using the same rule it uses when handing each task to a builder; (b) every Spec Kit task still
marked open in `tasks.md` is named in the title of one of those tasks. On pass, it prints
`NEXT build | WHY Sliceability and Coverage Gate passed (K=<n>)`; show the Plan
Summary (S3d); the build-point guidance rides the `NEXT build` line as an inline warning. On failure, it prints
`ASK Sliceability and Coverage Gate failed: re-run bridge | edit plan | proceed anyway | stop? | WHY K=<n>; missing: <IDs or none>; extra: <IDs or none>`;
surface this ASK verbatim in spirit, reporting the missing and extra IDs by name exactly as
`flow-next` reports them (spec.md FR-029; tasks.md T040). SDD MUST NOT be invoked until the gate
passes or the operator answers the Gate Failure Question below. A gate that could not run (unreadable plan,
unreadable `tasks.md`, no task lines) prints the same question under `ASK Sliceability and Coverage Gate not evaluated: ...`
and is always asked, never retried.
When the gate passes and the `bridge` row Note lacks `plan-accepted:<sha>` for the plan as it is now (none, a bare token, or a
plan changed since), the `WHY` of `NEXT build` says `plan approved by default` and names the token to append (S3d).

### Gate Failure Question (FR-030)

On gate failure the first time (0.7.0, stop `gate-failed`), `flow-next` prints `NEXT bridge` with the token
`auto-decision: gate-failed = re-run the bridge once (gate failed with K=<n>, missing: <IDs or none>, extra: <IDs or none>)`:
show the SAY line, append the token to the `bridge` row Note, remove `plan-accepted` from it, and re-run the bridge once, giving the
bridge brief the missing and extra IDs by name; the gate then runs again. It is a re-run once, never a pass. If the gate fails again for that row (the
token is on the row), a damaged record or an unreadable stop registry, ask the operator: re-run bridge, edit plan,
proceed anyway (recorded with reason), or stop (spec.md FR-030; tasks.md T041).

### Scripted Plan Check Criteria (FR-072)

`flow-next <feature-dir> <record> --plan-check [<plan-file>]` prints evidence, never a verdict that blocks (it always
exits 0). Per task: `PLAN-CHECK-C1` (write-and-run-fail evidence), `PLAN-CHECK-C2` (cites an existing `FR-`/`SC-`/`T###`
id), and `PLAN-CHECK-C4` (a `**Files:**` line and an `**Interfaces:**` line, each with
content under the marker; the `writing-plans` task template requires both). Once per plan: `PLAN-CHECK-C5` (task numbers
unique and contiguous from 1, so SDD can address Task 1 to Task K) and `PLAN-CHECK-C7` (no heading that is not a Task heading sits between two Task headings: the vendor `task-brief` awk resets
only on the next Task heading, so such a heading and what follows it is folded into the preceding task's brief; headings
before Task 1, after the last task and inside code fences are not counted, and a FAIL line lists each offending heading
with its plan line). The former `PLAN-CHECK-C3` (tick line) and `PLAN-CHECK-C6` (Invented Items section) were removed in 0.4.0; a plan from before
that carries them stays valid, and no check reads them. C4, C5 and C7 carry over the structural checks of the retired `supespec-plan` validator that the other
criteria did not make. The retired validator's other three rules are `PLAN-CHECK-C8` (a `## Traceability` heading with a table
before Task 1), `PLAN-CHECK-C9` (no heading after the last task) and `PLAN-CHECK-C10` (no content after a `---` that
follows the last Task heading).

### Haiku Plan Check (FR-052)

After the Sliceability and Coverage Gate passes and after the Scripted Plan Check Criteria
(`flow-next <feature-dir> <record> --plan-check [<plan-file>]`, which prints the
`PLAN-CHECK-C1`, `C2`, `C4`, `C5` and `C7` lines and the three SUMMARY lines) runs, resolve the check
with `<ROUTE> flow plan-check`, show the operator the printed line, its `route:` line and every `NOTE:` line, and dispatch what it prints
(the shipped default is `supespec:lookup-haiku` on `haiku` at `medium`). This check runs
on every bridge completion, unconditionally. Its prompt ships inline here; the agent it runs on is the one the route
prints. The plugin ships three hooks (the orchkit Bash wait-guard and the SessionStart resume line, inert without `.supespec/orchkit.toml`, and the watcher hook, inert for a session no job has registered) and one skill, plus 9 agent descriptions listed in every session. A failed, timed-out or
off-contract dispatch is reported in the Plan Summary as `plan check unavailable: <reason>`,
never omitted, and never blocks. A route command that is missing or exits non-zero is reported the same way as
`plan check unavailable: resolve-route exit <n>: <its stderr line>`, and never blocks.

When the plan passes both checks (no flagged task in the scripted summary and `plan-check: no flags` from this check), write `plan-checked: <sha>` in the Note of the `isolate` row (`record.md`), `<sha>` being `git rev-parse HEAD` once the plan is committed unchanged: at the check when it already is, else right after the commit that accepts it. A later commit that edits the plan makes `flow-next --approval-round` print `WARN plan changed since check: <k> commits`; run the checks again, then write the token again. A `WARN plan-checked token is not a commit of this repository; run the plan check again` means the token is damaged: run the checks again.

Give the subagent: the produced plan, `spec.md`, and `tasks.md`. It MUST read `spec.md` and
`tasks.md` as well as the plan and judge the one thing the scripted C1/C2 checks cannot make:
whether each task's `No failing test: <reason>` line's stated reason is actually justified,
given the task's own content and the spec.md/tasks.md context. It never approves, edits, or blocks the
plan — evidence only. If `spec.md` or `tasks.md` cannot be read, it reports that without blocking,
naming the unreadable file. A `spec.md` or `tasks.md` that CAN be read but is malformed — defined
identically to the Scripted Plan Check Criteria's definition: no `FR-`, `SC-`, or `T###`
identifier can be parsed from it at all — MUST be reported by the check the same way, naming that
file, and MUST NOT block (Malformed Spec/Tasks Definition, finding CHK007) (spec.md FR-052).

Prompt (send verbatim, then append the three files):

```
You are the Haiku Plan Check. You are being dispatched, unconditionally, after an SDD plan has
passed the mechanical Sliceability and Coverage Gate and the Scripted Plan Check Criteria. You are
NOT being asked to do any other task, and you must not ask what to do: the plan, spec.md, and
tasks.md follow this prompt, and your job is to read them and emit a verdict.

Judge exactly one thing:

For each task in the plan carrying a line matching `No failing test: <reason>`: given that
    task's own content and the spec.md/tasks.md context, is the stated reason actually justified
    (the task truly has no testable behavior), or is it unjustified (a failing test was in fact
    possible and the exemption is being used to skip one)?

If spec.md or tasks.md cannot be read, report that without blocking, naming the unreadable file.
If spec.md or tasks.md CAN be read but is malformed — no `FR-`, `SC-`, or `T###` identifier can be
parsed from it at all — report it the same way, naming that file, and do not block.

You never approve, edit, or block the plan. You produce evidence only.

Output ONLY the following lines, nothing else — no preamble, no questions, no explanation:

First line, exactly one of:
plan-check: no flags
plan-check: N flags

Then, only if N > 0, one line per flagged item, each exactly one of:
Task N | exemption-unjustified | "<quoted reason>"

Then one line per unreadable or malformed file:
unreadable: <file>
```

The plan, `spec.md`, and `tasks.md` follow the prompt above, each appended in full when the flow
dispatches the subagent.

Its output contract, copied verbatim from spec.md FR-052:

```
plan-check: no flags
```
or
```
plan-check: N flags
Task N | exemption-unjustified | "<quoted reason>"
unreadable: <file>
```

(first line `plan-check: no flags` or `plan-check: N flags`; then one line per flagged item,
`Task N | exemption-unjustified | "<quoted reason>"`; then one line per unreadable or malformed
file, `unreadable: <file>`.) (spec.md FR-052; tasks.md T042)

## Bridge Seam (S3d) — Plan Summary

### Plan Summary (FR-031)

Show the operator: the plan path, task count K, coverage status, the Spec gap assumptions with their costs if wrong (S3b), the Scripted Plan Check
Criteria's verdict (`PLAN-CHECK-C1`, `C2`, `C4`, `C5` and `C7`: all three SUMMARY lines, the C5 and C7 lines, plus any flagged tasks), the
resolved plan-check line (what ran), and the Haiku Plan Check verdict with its flags and listed exemptions.

Review rule (planning rule 13): at most one review per plan version; run the Scripted Plan Check Criteria first. A round
with no plan-only blocker (wrong design, scope or operator decision) ends the loop; anything else is a build fix carried
in the task brief. A fix round may not add a task, step or test without naming the objective or defect that needs it.

The plan is approved by default: show the summary and start the build, with no question about the plan (operator: no stage
ends by asking whether to go on). The summary ends by saying the operator can interrupt to change the plan, build another way or stop.

Stream warning: when the plan has a subagent run a stream, say so in this message: its cache is re-written after every 5-minute idle (measured: $3.25 of a $6.31 run). Plan separate main sessions instead (`${CLAUDE_PLUGIN_ROOT}/reference/orchestrator-trial.md`).

What is still asked: each deletion, spending, access change and anything that cannot be undone (every `irreversible` row) on
its own, the other outward Pre-approvals rows (one question), and an Opus allowance never set, once, only if Opus would be used. `flow-next` prints `ASK approve the pending approvals of the plan before the build:` for these. Then
run `flow-next --approval-round <plan> --record <record>`: it prints the `ASK` lines (the listed outward and irreversible actions,
each one-item action on its own, and the Opus allowance, each only when something is pending; an estimate over budget is a `NOTE`).
The Opus question is one question, `ASK Opus allowance: how many Opus dispatches (fix re-checks and root cause) may the flow run without asking again?`; when the plan lists Opus actions its WHY adds `the plan lists <n> Opus action(s): an allowance of at least <n> approves them, a smaller one parks the Opus tasks beyond it`, and `ASK approve the Opus dispatches in the plan?` is printed only when a recorded allowance is below the plan's need. Ask them in ONE `AskUserQuestion` call, at most 4 questions (further calls past 4). Explain each action in plain words and its cost if wrong (the row's `Action` and `Cost` cells; the check requires both). Record the answers in the Note cell of each row as `approved: <answer>` or `declined: <answer>`, and the Opus answer as `opus-allowance: <N>` on the `isolate` row. The Pre-approval edit that records them is part of the accepting commit, not a B2 edit, so it does not remove `plan-accepted`; a declined row parks its tasks. The first question also offers "approve every action in <plan>: N actions, M Opus tasks" (the blanket approval above). Then run `flow-next --approval-check` again: its gap lines are the tasks to park.

An open choice that would be expensive to rebuild later is still asked, with your pick as the recommended option, while other work
goes on: dispatch every task that does not depend on it, then ask. A cheaper choice is settled and listed with the assumptions.

When the operator says "changes needed", ask where the change goes if they did not say:

- **B1** — re-run the bridge with the operator's notes
- **B2** — edit the SDD plan file in place (the bridge's own plan at `sdd_plan_path`, never Spec Kit's
  `plan.md`); this re-runs the Sliceability and Coverage Gate and shows the Plan Summary again, but
  MUST NOT re-run the bridge itself (which would overwrite the manual edit)
- **B3** — go back to a Spec Kit stage the operator names, then re-run the bridge after it; when
  the named stage is `specify`, apply `record.md`'s Specify Go-Back Default (FR-060) — manual
  `spec.md` edit by default, a fresh `/speckit-specify` re-run only as a warned alternative

For B1 and B3, which stages re-run afterward follows the Re-Run Recommendation Rule Table
(`flow-next --measure-rerun`) and is surfaced per Every Re-Run Recommendation Is A Question — as a
question, or as the logged `go-back-rerun-set` default (`record.md`), never applied silently. After B1/B2/B3, re-run the Sliceability and Coverage Gate and
show the Plan Summary again. An operator change round makes a new plan version, so it gets its own one review.

The acceptance is recorded by appending `plan-accepted:<sha>` to the `bridge` row Note (joined with `; ` to any existing Note) and
committing the plan and the flow record together, before SDD begins. `<sha>` is the token a `flow-next` line names; Note-cell
answers in the plan's `## Pre-approvals` table do not change it. Any B1 re-run, B2 in-place edit or B3 go-back must remove
`plan-accepted` first, so the summary is shown again; `flow-next` only reads the token.

When the operator names another way to build, record the build path in the flow record's stage table by stage name
(this task owns the write at this seam, round-26 remediation, third-reviewer finding Q8):

- The default (SDD) keeps the `build` stage.
- Another way, choosing `/speckit-implement`, replaces `build` with `implement`.
- Another way, choosing `executing-plans`, replaces `build` with `executing-plans`.

Any go-back at this seam that changes the build path follows `record.md`'s own "Build Path Changes"
rule: rename the existing Stage Table row rather than add a new one, and keep that row's existing
Note unchanged (spec.md FR-071).

Stage names come only from the Stage Catalogue: isolate, brainstorm, constitution, specify,
clarify, plan, checklist, tasks, analyze, bridge, build, reconcile, converge, finish,
writing-plans, implement, executing-plans, taskstoissues (spec.md FR-031, FR-071; tasks.md T043).

### Plan And Flow Record Committed At The Bridge (Flow Record Created and Maintained, FR-036)

Neither `writing-plans` nor SDD commits the SDD plan, and SDD commits only implementer work, so the flow commits it.
When S3b returns, record `sdd_plan_path` in the flow record (repo-relative, `record.md`; the first part when there are
several). Then commit the SDD plan and the flow record together, every part included (`git add <plan files> <flow-record-file>`,
then commit) at two points: when the plan is accepted
(by default, or a build another way that uses the plan, `executing-plans`), and after every edit to it (B2: commit right after the edit, before the Sliceability and
Coverage Gate re-runs). The accepting commit also covers a plan that came from a B1 or B3 re-run. No build starts
before the plan is committed: the Checkbox Reconcile Seam (S6) uses the last commit that touches the plan as the bridge
baseline for `tasks.md`, and `flow-next --reconcile-check` refuses with a question when the plan's first commit comes
after a `tasks.md` checkbox-tick commit, because `tasks.md` would then be compared with itself. Before the build starts, run `mkdir -p .superpowers/sdd/<plan-stem>`, then `orchkit state init .superpowers/sdd/<plan-stem> --plan <plan file path> --ledger .superpowers/sdd/<plan-stem>/progress.md`.

### Post-Build Tasks Re-Run Warning

When the current flow position is at or after `build` and a recommended re-run set (per
`record.md`'s Go-Back Mechanics) includes `tasks`, show this warning before the cascade runs: all
`T###` IDs will be regenerated, the SDD plan and `progress.md` will reference stale IDs, `bridge`
must re-run afterward, and the build restarts from task 1 with no prior completed tasks carried
forward. Ask the operator to accept this cascade, including the restart, or name a different
target. On acceptance, record `build_restart_reason` in the flow record (spec.md FR-057). Before `bridge` re-runs, remove `plan-accepted` from the `bridge` row Note before regenerating the plan.

The ledger is current at every wave boundary, so an automatic compaction loses nothing; the Sonnet orchestrator trial and its main-agent-only rule are in the reference the stream warning names (on demand).

## Finish Seam (S7a) — Progress Step

At the Finish Seam, in the work's branch, first run the `state init` line of S3d when this worktree has no
`.superpowers/sdd/<plan-stem>/STATE.md` (a flow without the bridge never ran it), then `orchkit progress refresh --finishing`, then `orchkit progress check`. Fix
what `check` reports there, and commit `progress.md` with the work. Before the merge (split page too), fix every `orchkit layout check` problem. In an opted-out project both `progress` commands print their one
`opted out` line, which is the visible skip. On a split page, `refresh --finishing` writes only the rulings file; skip that check, and after merge, deploy and the live check below, run `orchkit progress land <plan ID> --merge <sha> --proof "<check>" --push` (each part's plan ID), then `orchkit progress check`. The `complete` that `SKILL.md`'s Finish Seam line marks is the flow record's
`status`. The controller commits the `-rulings.md` file (the rulings and deferred findings) that `refresh --finishing` names on its `rulings:` line in the finish commit.

Merge and deploy (plugin default, `reference/autonomy.md`): once the gates pass (tests and reviews green), merge the
work and deploy it at once. Do not put the finishing skill's merge-or-PR question to the operator and do not wait for a yes; say
what was merged and deployed. Discarding work is a deletion and still needs one yes.

Then validate (`reference/autonomy.md`, "Run to validated"): run a check on the live result (the merged branch when there is nothing to deploy), and once it passes write `validated.md` (a `Command:` line, then `Output:` and what it printed) in the watched run's workspace, else in `.superpowers/sdd/<plan-stem>/`. Show both in the final message.
