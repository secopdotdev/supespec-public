# Changelog

Entries are the development history. Paths under `docs/`, `research/` and `specs/` that they cite are design notes of the
private development repository and are not part of this one.

## 0.37.1 — 2026-12-25

- `orchkit progress done` and `wait` on a page that is not split say so first and name the hand edit. `done <plan ID>` gives the whole `land` command, `wait <plan ID>` says to wait on a task, and a plan already landed says there is nothing to tick.
- The tick that leaves every task of an R plan finished, and a repeated tick in such a plan, name the `land` command that closes it.

## 0.37.0 — 2026-12-25

- New project pages. `roadmap.md` in the project root, beside `progress.md`, replaces `docs/overview.md`: one screen for people with decisions open, what is building and stages. `progress.md` holds one row per plan in build order with Needs, Touches, State and Done. Older layouts keep reading and keep their layout.
- New states `land`, `yours`, `later` and `superseded`; `next`, `check`, `land` and the foreman understand them.
- New: `orchkit progress sync` keeps the shared pages the same in the main folder, live worktrees and the default branch by documents-only commits, and `--check` refuses a branch that changed another plan's pages.
- `progress sync` runs no repo hook, leaves a worktree with uncommitted pages alone, copies and pushes nothing while the record and origin are diverged, does not push past a `pre-push` hook, and `--check` refuses an older page put back.
- `progress split --fix` moves an older page without cut names or lost picks, and accepts a plan map and `--names`.
- `progress sync` leaves a page alone when git cannot read it, instead of treating it as removed.
- On the new pages task notes are headed by task ID with a short Task cell, the roadmap gives each plan its own row and waits, `progress.md` counts Built beside Done, and a moved page carries no move leftovers.

## 0.36.0 — 2026-12-25

- New: `orchkit links table|stamp|check` links project documents: the file on disk, VS Code, and docport by DNS name and by LAN address. `table` prints a row per document, `stamp` keeps that row in the file (one line in `CLAUDE.md`/`AGENTS.md`), a stamped row has no file: link, because docport refuses a page that holds one; `check` loads each docport page, compares its bytes with the file and confirms the DNS name still asks for sign-in. Settings and link forms: `reference/doc-links.md`.
- The plan, design, handoff and acceptance templates carry the links block and `orchkit new` fills it. The flow skill shares the table when a plan, spec, progress or roadmap is finished, code merges or a review is asked for.

## 0.35.0 — 2026-12-25

- The foreman starts a plan fresh only when it is ready: it has Touches, and each open task without `(Later)` has a `Check:` line (a command in backticks, or `look:`). A project whose plans lack them gets ready jobs instead of plan sessions until they are filled in. A plan already begun is restarted or continued as before. `next --plan` still lists the others, marked `not ready: <what is missing>`.
- New: with fewer than three ready plans, the foreman starts one job per project (`templates/ready.md`) that fills in the next ones; the same tasks are never given to a second job.
- New: `orchkit progress fill <plan ID> --touches <paths> --sections FILE [--push]` writes a plan's `### Task N` sections and its Touches, and never the task table.
- A progress page with a `**Parked` line in its header offers nothing to `next --plan` or the foreman; both print the line.

## 0.34.0 — 2026-12-25

- New: a project standard. `orchkit/layout.toml` is the one table of where each kind of project file lives and what it is called.
- New: `orchkit new <type> <topic>` creates a document from its template where the table puts it. Skills and job templates use it instead of naming a folder.
- New: `orchkit layout check` lists files out of place or misnamed (also a sweep check), and the flow and job templates run it before a merge. `orchkit layout migrate` moves an existing project, history and links kept (a dry run unless `--apply`); `orchkit layout map` prints the table as TSV.
- A migration leaves in place every folder that code reads as data, never rewrites a one-word folder name outside Markdown, and says when it could not restore the tree. A bare folder word, or a variable or pattern below a folder that files leave, holds nothing but is listed under "check by hand". A current place that code reads goes to `keep` file by file, so files added later are still checked. On a migration branch `progress check` compares each plan by its ID.
- A plan's rulings file is the one `progress refresh --finishing` names; an existing file beside the plan stays in use.
- Worktrees go in `.claude/worktrees/<name>/`, never `.worktrees/`.

## 0.33.0 — 2026-12-25

- No polling. Every agent body says it the same way: run a long command as one foreground call within `wait_cap_seconds`; if Claude Code moves it to the background, end the turn and let the completion notice wake you; for CI or a running process block with `gh pr checks --watch`, `gh run watch` or `orchkit wait-pid`; never sleep-and-check. The keep-waiting steps and the detached-start form are gone from the agent bodies.
- Bash wait guard: text only, it refuses the same commands as before. Its refusals, note and docstring no longer tell anyone to wait in steps, detach and wait, or wrap a loop in `timeout`; they name the blocking form for the main session and for a subagent.

## 0.32.0 — 2026-12-25

- `progress split` no longer loses an open box without a word: a `- [ ]` line that would be kept only in the archive exits 1, names its section and count, and writes nothing.
- New: `progress split --section "Title=open|waiting"` (repeatable) makes the unticked boxes under that heading tasks; ticked ones stay in the archive.
- New: `orchkit progress split --fix` keeps a State cell's leading word when more words follow it (waiting words wait on the user; open words, and `done`, are open, never done), carries the whole cell in `Done when`, and lists every line no rule covers as a leftover (`--leftovers PATH`).
- `progress split` marks three kinds of row, with and without `--fix`, keeps their words and counts each rule in the report: parked, deferred and out-of-scope rows end with `(Later)`; `kind: user` rows are `waiting you`; `unproven` and `merged` rows stay open and start with `Check live: `. A ticked item of a waiting section is no longer written as done.
- A plan with no Core task at all (every task `(Later)`, as a split `Deferred` section makes) is never offered by `next --plan` or started afresh by the foreman (0.29.0's rule), and `next <plan>` refuses it while another plan has an unfinished Core task. A set-aside row that other unfinished work needs keeps `(Later)`, in a plan of its own, and the report names both lines; `--fix` refuses the write until the need is dropped or the row unparked, as it does for a need on a dropped row (without `--fix` that one is an `unmatched:` line). If that plan of its own closes a cycle between plans and a need would be cut, the split writes nothing, with or without `--fix`.
- New: when work needs or waits on a parked plan (only `(Later)` tasks left) that no session holds, `check` warns (`parked-need`) and the foreman prints one `HELD` line. A parked plan no longer keeps the foreman from starting `S`.
- A `Needs` cell finds a row whose ID is written in bold or as code, so `next` holds the task back.
- A page that is split already is `nothing to do` (exit 0, was exit 1). Refusals are grouped by reason with their line numbers, and long report lists are printed together.
- New: `orchkit progress unnamed` (read-only) lists open PRs, unmerged local and `origin` branches, handoffs with `status: open`, and tasks a merged commit names that are still open. It ticks nothing; `done` and `land` stay the only verbs that do. Exit 0 nothing, 1 listed, 2 a source not read. Each source prints 20 lines; `--all` prints every one.
- Without a packet table, `progress split` cuts plans by what can start (ready work by heading, live checks, waves by depth of needs, work for the user, Later), so no need between plans is cut and no task is offered before its need. Done rows are in plans of their own that go straight to the finished-plans page, so `land` never meets a row without proof.
- A need whose name holds `and`, `+` or `&` is found, in any letter case. With `--fix`, a need of an unfinished row that names no row (or a leftover), itself or a cycle is listed and refuses the write until the cell is corrected.
- `kind: user` is read from a `Kind` column, and from a mark in brackets or on its own line, no longer from prose.
- New: `--section "Title=archive"` leaves a waiting, carry-over, deferred or steps section in the archive and makes one task to compare it with the plans. A ticked `Deferred` item stays in the archive. A ticked box that says work is left (`Left:`, `not yet`, `still`) is printed with its text.
- `next --plan` that offers nothing counts what is still open (waits on you, held as Later, held by another session, can never start, waits for other work) and says `nothing open` only when no task is open or waiting.
- `--section "Title=archive"` also names the section's lines of plain text and lists them in its compare task, even when the section has no items.

## 0.31.0 — 2026-12-25

- A `[[project]]` table in `~/.config/supespec/projects.toml` may give `name = "<category>/<project>"` instead of `path`; it is looked up in `~/.claude/doctrine/dev-layout.tsv` and means `$HOME/dev/<category>/<project>`, so a moved project needs only the map changed. `path` entries work as before.

## 0.30.0 — 2026-12-24

- `orchkit progress check` fails on a claimed branch when a commit names a task that is still open (`task-not-ticked`); `(part of X.n)` in the subject says the task goes on. The job templates run the check before landing.
- Landing runs the project's `[post_merge] steps` (`orchkit post-merge --apply`), after fast-forwarding the main checkout. The foreman starts no new plan in a project whose steps are empty or clean-up only, and says `SKIPPED <project> no landing steps in .supespec/orchkit.toml` once.

## 0.29.0 — 2026-12-24

- `orchkit progress next --plan` and the foreman offer only a plan with a task to start: open, or `waiting <ID>` with that ID done, not `(Later)`, its needs met. A row that says `waiting <ID>` is offered once the ID is done. The foreman still starts a finished plan that was not landed, and still continues a half-done one.
- A plan with tasks left that can never start (a need on a dropped task, a need cycle) gets a `never-starts` warning from `check` and one HELD line from the foreman.
- `orchkit progress land` sets `status: done` in the landed plan's open handoffs, in the same commit, and names open handoffs that mention the plan but were not closed. An uncommitted edit in such a handoff makes `land` refuse.
- An index row with an unknown ID is skipped with one warning instead of stopping verbs on other plans; the overview lists it and `check` still fails on it.
- The agents' safety block follows Super-doctrine: subagents never push, open a PR, merge or deploy. Unattended sessions follow Super-doctrine's `CLAUDE.md`: only for their job's plan, gates passed. One session runs one plan; the named-block case is gone.

## 0.28.1 — 2026-12-24

- The Bash wait guard no longer advises a foreground timeout above the wait limits: 170000 ms for a subagent (was 600000, also the value it would set), 240000 ms for the main session. A longer run goes to the background in the main session; a subagent detaches it and waits in steps.

## 0.28.0 — 2026-12-24

- `orchkit progress wait --question` needs `--reason` (sign-in, password, payment, signature, physical or approval) and `--tried`; `check` lists older waits without them.
- A task whose cell ends `(Later)` cannot be started, shown or ticked while its plan has an open Core task, unless a Core task needs or waits on it; take each task from `orchkit progress next <plan ID>`. `add` refuses a new plan with no Core task, and a move that would free a Later task.
- A small, easily undone change gets its tests and one ordinary review. Gate, security, irreversible and risky-plan reviews are unchanged.
- "Fix finding F<n>" handoffs need the revert proof; a top-level `reviews/` rulings file is not a plan.

## 0.27.0 — 2026-12-24

- Agents carry Super-doctrine's safety block word for word, plus one line: a denied permission is also reported.
- The review protocol follows `~/.claude/doctrine/review-protocol.md` where it exists, for the points it names; the plugin keeps a short default.
- The test suite runs Super-doctrine's contract check when it is installed.

## 0.26.0 — 2026-12-24

- Phone and terminal sessions count at the start gate. The foreman continues a phone session's plan when it dies or hits a usage limit, only in its own linked worktree on that plan's branch, and not after 24 hours.
- `orchkit super timer --remote-control` prints a user service that keeps `claude remote-control` running.

## 0.25.0 — 2026-12-24

- The foreman runs two plans per project when their paths don't overlap, lands finished plans under the merge lock (in batches), and starts one triage session for a held plan.
- `orchkit progress order` reorders plans; `orchkit progress add --from` moves tasks into a new plan.

## 0.24.1 — 2026-12-24

- `progress split` crashed with `IndexError` on a page whose needs form a cycle.
- A process reaped while being checked raised `ProcessLookupError` on Python 3.12, and a stall stop could signal a child before its shell, which then ended 0.
- Test fakes no longer race the clock (the GitHub test run failed on them).

## 0.24.0 — 2026-12-24

- Scope check on a split page: `orchkit progress scope <plan ID>` gives a fresh reader only the user's typed words and the task titles, and records which tasks the words need. The others are dropped in the plan with the reason. `doing` and `next <plan ID>` refuse a plan, or a task added later, that has not passed it. The small-changes plan and older plans are not checked.
- `scope --record` refuses an answer that sets aside more than half of a plan without `--anyway`, because a user request left out of the U lines looks the same.
- `orchkit progress add` marks the user's words (`--requirement`, `U1`) apart from Claude's (`--proposal`, `P1`); it used to sign both as the user's. It refuses a ready-made task table whose requirement has no `U` line.
- The flow registers a plan by its task titles and checks them before it writes the details.
## 0.23.1 — 2026-12-24

- `progress split` damaged proofs of finished tasks: it cut the first date out of the proof, trimmed closing brackets and could take a done date from a file name. Proof and reason are now carried verbatim, and the split refuses on any mismatch. A repo split with 0.20.0-0.23.0 should be checked against its old page and split again.
- `progress split` accepts a State cell only when the whole cell is a stated form (see the orchkit README); any other cell, done or date wording anywhere in the waiting, carry-over, deferred and steps sections, a table with no State column whose heading or label is not wholly a stated form, and a proof that only the archive would keep refuse, all lines named at once. A row with no one date of its own is dated the day of the split and named in a `note:`.

## 0.23.0 — 2026-12-24

- The foreman: a script that picks the next plan across the projects you list and starts one visible Claude session for it (`orchkit super timer --foreman` prints its units; nothing is installed or enabled by the plugin). It holds at usage limits, never uses paid extra usage and starts nothing while you hold a plan.
- `orchkit super admit` records a session started outside the supervisor at the start gate.

## 0.22.0 — 2026-12-23

- `orchkit suite` can run the whole run on a test VM (`[suite] remote_host`), with a local fallback.
- One routing table: `resolve-route table` prints it; the unused failed-review seat is gone.
- The one branch review per merge and its re-check never count against the Opus allowance and never ask.
- Stop-and-ask text and the old config file name corrected.

## 0.21.0 — 2026-12-23

- The plan-limit hold uses the newest dated usage reading, never the highest; a reading counts only once its session's cost has risen.
- Claims: a pushed branch named with a plan ID counts; a takeover names the dead claim and its handoff; `orchkit progress overlap --json` reports path overlap with live claims; `check` compares ticks with merged commits (warning); `add` refuses a title like an existing plan unless `--new`.
- `orchkit` warns on stderr when it is older than the installed version.

## 0.20.0 — 2026-12-23

- `orchkit progress split` turns an old single-page `progress.md` into the split layout: index, one file per plan, and the old page kept whole as `docs/progress-archive.md`. A dry run writes nothing and prints before and after counts. Every table row and list item that is not moved is listed by name, a row it cannot read refuses the split, and a failed or killed write leaves the tree as before or refuses the next run.

## 0.19.0 — 2026-12-23

- The flow uses the split page: the bridge writes its plan in `docs/superpowers/plans/` and registers it, build and finish tick through `orchkit progress`, and the flow opening names the next plan. The approval gate, acceptance hash and plan check cover every part of a split plan.
- Gate, security, irreversible and risky-plan reviews run at high effort, also with no Opus allowance. Ordinary reviews stay at medium.
- Watcher counts and questions use plan files. No resume line where the start brief is installed. `progress init --project` writes a new project's page.
- Plan folders are also read from the installed doc map. Wait cap 170 s. Research above low effort logs a reason line.

## 0.18.0 — 2026-12-23

- Split progress page: `progress.md` holds one row per unfinished plan, each plan file holds its requirement and task table, finished plans move to `docs/progress-done.md`, and `docs/overview.md` is generated for people. `orchkit progress init` now starts this layout; an existing single page keeps its old behaviour. See "Progress: the split layout" in `orchkit/README.md`.
- New `orchkit progress` verbs for a split page: `next`, `show`, `doing`, `claims`, `used`, `done`, `wait`, `add`, `land`, `overview`. A claim stops two sessions taking one plan. The writers that change the index commit on the integration branch under the merge lock and push only with `--push`, never with force.
- On a split page `refresh` only recounts and rebuilds the overview, from the integration branch, and `check` judges the tables, sizes, ticks, header lines and what a plan branch edited.
- New `[progress]` settings: `plan_dir`, `done_page`, `overview`.

## 0.17.5 — 2026-12-23

- No total time limit on a test run. `orchkit suite`, `orchkit slot run --timeout`, the plugin's bash-suite runner and the agent texts stop a run only when it has no new output and uses no CPU, so a slow run ends with its own result (new `orchkit/stall.py`; the `[suite]` timeouts now set that window). The other side of this: a run that hangs while it keeps printing, or keeps using 2% of a core or more, never ends on its own, and a `slot run` holds its slot until it is stopped by hand.
- `orchkit post-merge`: a `cmd` step that outlasts the command's budget keeps running and `--resume` reports its result. It was killed and started over on every resume, so it never finished.
- With an Opus allowance of 0 the branch review takes the Sonnet review seat; `orchkit ledger first-review` reads the allowance (`--allowance N`).
- An amount of two or more digits inside braces (`{"budget": "$500"}`) now asks for spending approval; it was read as a shell variable.

## 0.17.4 — 2026-12-23

- The watcher tick writes `gate.json` only when it changed.
- The bridge plan's tick step is `supespec-tick <tasks.md> T###...` (new, in `bin/`): POSIX tools only, so it runs without GNU `sed`, and it checks its own result without a command substitution. `permissions.example.json` allows it; a settings file copied from an older version needs `Bash(supespec-tick *)` added.
- `permissions.example.json` also allows `mktemp -d`, which the executor agents are told to run.
- A price in a quoted string literal of test code, or of a test fixture file, no longer asks for spending approval. Prose, comments, shell blocks, other code and the spend keywords ask as before.

## 0.17.3 — 2026-12-23

- The bridge plan's tick step edits `tasks.md` with `sed -i -E` instead of a redirect and `mv`, which `permissions.example.json` does not allow. It needs GNU `sed`; BSD `sed` (macOS) fails on it.
- `permissions.example.json` also allows `bash .specify/scripts/bash/*`, the form the flow runs.

## 0.17.2 — 2026-12-22

- No plan review question: the plan is approved by default and the build starts, with its assumptions and costs shown; `flow-next` prints `NEXT build` with `plan approved by default` and the `plan-accepted:<sha>` token to record, and the `plan-approval` stop is gone. Deletions, spending, access changes and every `irreversible` row are asked one each and no "approve all" or blanket approval covers them, and an Opus allowance never set holds the build only when the plan would use Opus. Spec Kit Plan Only ends by printing how to build.
- Run to validated (operator request): no stage ends by asking whether to go on (the Full flow runs converge once instead of asking); a build ends only when a check on the live result is recorded in `validated.md` (`Command:`, `Output:`).
- Watcher: a run that reported without `validated.md`, or with a handoff report, is `incomplete` and continued within the restart limits; a `BLOCKED` or `NEEDS_CONTEXT` report is `blocked`, not `done`.
- An amount (`$`, `€`, `£`, USD, EUR, GBP, dollars, euros) in an outward or irreversible row's Action or Cost is asked as spend. In task text every amount is spend, recurring or one-off, unless its sentence wholly states a budget cap; each needs a spend row that states it.
- A bundled answer (`approve all N listed`) never clears a one-item row, and dropping users, roles, views, records, rows or data needs its own yes.
- A watched run is told that anything that cannot be undone (a force-push, a migration) waits for a yes.
- `super launch` refuses while an earlier process of the name is alive; a reported session that outlives SIGTERM is signalled again and pushed.
- A documents-only batch excludes `claude.*`, `agents.*` and files under `output-styles`, `rules`, `tests` or `fixtures`; an executor's detached command removes its old exit file first.
- Only a clear yes in an `approved:` Note passes: `yes` or the approving option's label.
- A plain push is unasked only for a work branch; any other branch name is asked.
- Watcher: a BLOCKED push shows the refusal, not the systemd-run warning; a failing watch loop pushes one line.
- `super stop` records a dead resumable run with no usable pid as stopped.
- `permissions.example.json` allows reading the Superpowers skill files; the README lists all three hooks.
- The Haiku agents set `autoCompactWindow: 100000`, so they always compact at 100K. Claude Code 2.1.296 or later is now required.
- Watcher: before a crashed run is resumed, `~/.claude/tools/wake_price.py` (when present) prices the reload; a cold session at or over `resume_reload_usd` ($0.50) with a usable handoff takes the one fresh start instead.
- The executor agents no longer run gates in the foreground under `timeout 580`: a long command is started detached and watched in waits under the cap, one per message.
- One Opus first review per merge batch, not per piece of work; a batch that only changes documents goes to the Sonnet reviewer at medium effort (`orchkit ledger first-review`). `orchkit ledger reviews` counts findings per first review.
- The Sonnet `review`, `review_consumers3` and research review seats, and the `reviewer-sonnet` agent file, move from high to medium effort (operator order). Gate, risk and failed-review seats, `round4` and every other seat are unchanged. `doctor` map-policy now requires these efforts, so a project map that sets a moved seat back to high is refused.
- `validate-report --send` composes, checks and prints the agent's reply; agents no longer write a reply draft file.

## 0.17.1 — 2026-12-22

- A merge, a deploy, `git push [-u] origin <branch>` of the work's branch and its pull request are never asked and need no approval row (operator ruling), when the row or line consists only of such steps; anything more is asked as before. Deletions, spending and access changes still need one yes each. Force-push, remote deletions and other pushes (a bare `git push` included) are still asked.
- An approval or Opus answer already given is not asked again.
- `flow-next`: unknown flags exit 2; four-digit task IDs work under mawk; a plan's unterminated last line is read; go-back fields come from frontmatter only and a missing `go_back_from` names the next stage; removed `--` lines count; separator rows and later tables are not stages.
- The 95% plan-limit hold now reads the meter file Super-doctrine writes (`five_hour`, `seven_day` at the top level); it never fired before.
- `<workspace>/runs/<name>-<n>.cmd` now holds the full tmux command, the `env -u` wrapper included.
- Docs and the supervision prompt: `super stop` only reports unless `--apply` or `[safety.apply] super_stop`.
- Repo tools (not shipped): the consistency guard checks prefixed paths and every checkout a dispatch names; `mark_tasks` exits 3 when ambiguous and follows symlinks; the converge snapshot goes to the tasks file's repo.

## 0.17.0 — 2026-12-22

The watcher (operator requirements 2026-12-22).

- Watched runs are interactive Remote Control sessions in tmux windows, behind one start gate (8 sessions, 8 GB free) with a queue, crash and no-progress holds and a plan-limit hold.
- New: `orchkit super tick`, `pause-all`, `resume-all`, `timer`. Supervised runs no longer get a dollar or turn cap.
- Hooks for watched runs: refuse the 4th identical failing command; one note at $15 without progress, park that job $15 later.
- Cost per job across session ids from claude-meter readings; questions go to progress.md instead of stopping the run.
- `[approvals] budget_usd` is a note only: neither the reconcile re-run nor the approval check asks or blocks on it, and the `approval-cost` question is gone.
- Pre-approvals: spending, deploys, deletions and access changes are asked one item at a time and are never covered by "approve all" or a blanket approval.
- Every limit is a suggestion in `orchkit/templates/limits.toml`, overridden by `~/.config/supespec/limits.toml`.
## 0.16.10 — 2026-12-22

- Docs: security-review duty, manual-only routing flags, the untested implement option, restart after install, and the `wait-pid`, `suite` and `spend` verbs.
- Added a root README and MIT LICENSE; the marketplace version now matches the plugin. Fixed the hook-count text and warned against registering the wait guard twice.

## 0.16.9 — 2026-12-22

- `flow-next` reads a flow record over 64 KiB through here-strings, finishing the 0.16.8 exit-141 fix.
- An indented `make: ***` line in green output no longer makes `run_is_green` report a red run.
- Tests: the suite runs on the test VM and on xdist workers; bash suites have a timeout; a live watcher does not fail tests; flow-next tests use a scratch HOME.

## 0.16.8 — 2026-12-22

- Plan acceptance is bound to the plan's hash (`plan-accepted:<sha>`); a changed plan is reviewed again, and existing bare tokens are asked once more. Approval answers written into Pre-approvals Note cells do not change the hash.
- `flow-next` moves the flow record into the worktree once isolate is done; a repeated call from the main checkout finds it there.
- An unfilled constitution is recorded as `constitution-carried: not filled`.
- `--plan-check` adds C8 (Traceability table), C9 (no heading after the last task) and C10 (no content after a closing rule).
- `flow-next` no longer exits 141 at random: two `awk` readers consume their whole input.

## 0.16.7 — 2026-12-22

- `orchkit progress check` rule 14, `one-progress-page`: fails on a second git-tracked file named like the page (`templates/`, `.superpowers/`, `sdd/`, `docs/research/*/ledgers/` and the new `[progress] other_pages` globs excepted).
- The progress page is defined as the one unified, sequenced log to 100%; the template has a hand-written "Sequence to 100%" section.

## 0.16.6 — 2026-12-22

- `validate-branch` refuses a bad name on a branch with no commit and `NNN-` with no name; a flag with no value errors instead of hanging.
- The artifact-consistency gate warns, not blocks, when the feature directory does not exist; its warnings no longer return `permissionDecision: allow`.
- `orchkit cleanup` and `post-merge` refuse an empty `--key` or `--plan`.
- `orchkit post-merge` reports a step cut off by the command budget as PENDING, not FAIL.
- `scripts/t-changed` also selects importers of a changed test and test_statefile.py.
- The gateway start script no longer treats a non-2xx listener as a running gateway.

## 0.16.5 — 2026-12-22

- Follow-up reviews (operator, 2026-12-22, reversing the 2026-12-20 rule): `auditor-opus` re-checks fixes for blocking and Important findings, once per fix round, and after 2 failed fixes; `reviewer-sonnet` re-checks minor ones. An Opus re-check counts against the run's Opus allowance.
- `orchkit super stop`: stopping a run whose process is already gone now records `stopped` (with `--apply`), so the watcher no longer restarts it. Test: `test_stopping_a_dead_run_sticks_so_the_next_tick_restarts_nothing`.

## 0.16.4 — 2026-12-22

Small fixes from the 2026-12-22 code review.

- `orchkit suite`: a command that sets `-rf` no longer hides a new erroring test; `-rfE` is added to the first run and to each re-run. Test: `test_a_command_with_rf_still_lists_and_classifies_erroring_tests`.
- `orchkit suite`: node ids are read only from pytest's short test summary (from its first header), so a failing test that logs at ERROR level is classified, not `BROKEN`, and a summary header repeated inside a failure message no longer hides a new failure. Tests: `test_a_failing_test_that_logs_at_error_level_is_classified_not_broken`, `test_a_summary_header_inside_a_failure_message_does_not_drop_earlier_nodes`.
- `orchkit suite`: a base re-run that exits 0 is `NEW`, even if it prints a `FAILED` line for the node. Test: `test_a_base_run_that_passes_but_prints_a_summary_is_new_not_pre_existing`.
- `orchkit super watch`: the `limited until` wait has its own `BLOCKED` key, so a later real refusal of the same run is still pushed. Test: `test_the_limited_wait_does_not_use_up_the_push_for_a_later_real_refusal`.
- `orchkit cleanup`: a worktree with an edit to a skip-worktree or assume-unchanged file is kept. Tests: `test_an_edit_git_status_is_told_to_ignore_still_blocks`, `test_a_skip_worktree_file_that_is_absent_as_in_a_sparse_checkout_does_not_block`.
- Wait-guard: its 0.6 s parse budget counts CPU time, so a loaded host no longer makes it allow a command it should refuse. Test: `test_wall_time_lost_to_a_loaded_host_does_not_spend_the_budget`.

## 0.16.3 — 2026-12-22

Subagent waits stay inside the 5-minute prompt cache (token audit 2026-12-22, operator-approved).

- The eight waiting agent bodies no longer end their turn as soon as the harness backgrounds a command. They watch its output with foreground waits under `wait_cap_seconds` for up to 30 minutes, and only then end the turn. Ending it at once let the subagent cache expire, so each wake re-wrote the whole context. Test: `test_a_waiting_body_keeps_its_cache_warm_before_it_ends_its_turn`.
- Wait-guard: the rule 1 remedy names 170 seconds instead of 270, below the point where the harness backgrounds a subagent's command. In the main session, rules 1 and 4 also point to one background wait. What the hook refuses is unchanged. Test: `test_only_the_main_session_is_told_to_wait_once_in_the_background`.

## 0.16.2 — 2026-12-20

Continuity follow-ups from the 0.16.0 whole-branch review (operator-approved 2026-12-20).

- The orchestrator brief now tells the orchestrator to write questions to `QUESTIONS.md` and set `Questions: QUESTIONS.md` in STATE.md while it waits (`Questions: none` once answered), so a QUESTION push can fire in a real run. Test: `test_brief_tells_the_orchestrator_to_set_the_questions_line_to_a_workspace_file`.
- The STATE.md `Live:` block lists a `stopping` run that still has a live process. Test: `test_live_lists_a_stopping_run_with_a_live_pid_and_not_a_stopped_one`.
- The watcher turns control characters (C0, DEL, C1) in question text into spaces before it builds the push line; the first line of a question file is now split on `\n` only. Test: `test_control_characters_in_the_question_never_reach_the_push_line`.
- Docs: `super stop` again on a `stopping` run finishes it only while the process is alive; a dead one exits 1 and `super status` or the next watcher tick records `stopped`. No behaviour change.

## 0.16.1 — 2026-12-20

- The whole-branch scoped re-review runs on the `review` seat (Sonnet high), fresh, given the findings file and the fix diff; it is never an Opus dispatch and spends none of the Opus allowance (operator, 2026-12-20). `reference/review-protocol.md` states it once; `CLAUDE.md` points to it. Test: `test_branch_re_review_runs_on_the_sonnet_review_seat_not_opus`.

## 0.16.0 — 2026-12-19

Long-build continuity with a push to the operator, and the ruled-block digest lock. Plan: `docs/superpowers/plans/2026-12-19-continuity-push-and-digest-lock.md`.

- New SessionStart hook line (`resume|compact`), gated by `.supespec/orchkit.toml`: names the active `STATE.md`; prints nothing elsewhere. Tests: `tests/orchkit/test_resume_line_hook.py`.
- Supervised `claude -p` runs get `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0` (an operator value wins) and `--settings {"crossSessionInbound":"accept"}`; `--remote-control` on a `-p` launch is refused with a plain message. The resume prompt now lists unfinished subagents first and reads `ANSWERS.md` and `progress.md`.
- New `orchkit super watch <name>` (zero-token event loop: resumes a dead run, one line per `DEAD`, `BLOCKED`, `QUESTION`, `DONE`, `STALE` event) and `orchkit super supervise <name>` (starts the small Sonnet Remote Control session in tmux that pushes each line). New config key `watch.stale_minutes` (default 45).
- New digest lock in `tests/test_agent_framework.py`: 10 operator-ruled prose blocks. A changed ruled block, a missing or duplicate prefix, a prefix that does not open its paragraph, and a row without a bumped date and note, fail the test; who approves a bump is not enforced.
- `super stop` now marks a run `stopping` first so the watcher cannot resume it, and the watcher reads question text from the file the `STATE.md` `Questions:` line names.
- Not verified here: a phone receiving the push, a real tmux server, and a 10-minute-plus subagent surviving the `0` ceiling (argv, environment and event lines are tested; vendor behavior is not).

## 0.15.2 — 2026-12-19

- Fixed: `resolve-route` no longer aborts with `HOME` unset; it skips the global agents lookup. Tests: `tests/test_unset_env_guards.py`.
- New `reference/supespec.env.example` lists all 32 environment variables, each with a comment above it, safe to source with `set -a`. Lint: `tests/test_env_example.py`.
- A probe shows that `CLAUDE_CODE_EFFORT_LEVEL=auto` drops pinned efforts, so the override warning stays.

## 0.15.1 — 2026-12-19

Release-only bump so installed copies receive the flow-next fix from PR #47 (`0bbdb60`).

- `skills/flow/scripts/flow-next`: `ad_config_walk` no longer aborts with `GIT_CEILING_DIRECTORIES: unbound variable` under `set -u` when the variable is unset; an unset ceiling is read as empty, as git reads it. Test: `test_flow_next_config_walk_runs_with_ceiling_unset` in `tests/test_bash_suites.py`.

## 0.15.0 — 2026-12-19

Review follow-ups from 0.14.0. Behaviour changes are measured by the tests named; no saving is claimed.

- `scripts/t-changed`: a change to `runner_profiles.py` also selects its three consumer test files; files loaded without being named by a test (`supespec_common.py`, `orchkit/__main__.py`, `reference/`, templates, hooks, example config) fall back to the full suite; `--base` without a value exits 64; a deleted or renamed source falls back to the full suite; docs-only changes select only tests that name the path. Each rule has a mutation test.
- Version guard: the version must be strictly greater than `origin/main`'s (numeric compare), and a missing `origin/main` fails when `CI` is set.
- `run_is_green`: `make: *** No rule to make target ... Stop.` and an indented `make: *** [t] Error 1` are no longer green; a go `panic:` line is red only with a `goroutine N [` or `--- FAIL` line.
- Carry-over and orchkit minors: a rulings file is never read as a plan; Carry-over columns are read by header name; an identical rulings file reports "already current"; `slot status` honours `mem_floor_gb`; the planning clause names "progress page" (`planning-rules.md` 5019 B against its 5020 cap).
- Evidence: `docs/research/auto-mode-additionalcontext-recheck/2026-12-19-auto-mode-additionalcontext-recheck.md` (one Haiku run: the init event shows `permissionMode: auto` and the hook's `additionalContext` marker reached the dispatched subagent). Triage, objectives draft and continuity summary: `docs/research/backlog-triage-proposal/2026-12-19-backlog-triage-proposal.md`.
- Not done, waiting on the operator: the digest lock (no ruled-block list or bump rule exists to check against).

## 0.14.0 — 2026-12-19

Completion release. Every figure below is measured or marked unverified.

- `run_is_green` no longer calls a run green when a jest or vitest suite failed to load, a pattern runner printed `make: *** ... Error N`, or a go run printed `ok` plus `panic:` without a `FAIL` line.
- Carry-over harvest and `carry_covers` match on task and finding, so two tasks with the same finding text keep two rows. Rows without a `(T<n>)` tag still cover any task.
- `wait-pid` README row states that the default 160 s cap is longer than the Bash tool's 120 s default; the cap is unchanged.
- New test `tests/test_plugin_version_bump.py` fails when plugin files change without a `plugin.json` version bump (the 0.13.1 cause).
- New `scripts/t-changed` runs only the tests that mention the changed files, and falls back to the full suite for anything it cannot map (`--dry-run` shows the choice).
- The rule-5 Bash-note costs about 24 tokens per timeout-less subagent Bash call (185 characters; one sample per arm), so it stays as is. A PreToolUse `additionalContext` marker reached a dispatched subagent in a `claude -p --permission-mode auto` run; that auto mode was active in that run is not confirmed. Evidence: `docs/research/rule5-note-cost-and-visibility/2026-12-19-rule5-note-cost-and-visibility.md`.

## 0.13.1 — 2026-12-19

Release-only bump so installed copies receive two plugin changes that landed on main after 0.13.0 without a version bump (PR #41, `13017ec`): `plugins/supespec/config.toml` and `plugins/supespec/skills/flow/scripts/flow-next`. No new behaviour beyond those two files.

## 0.13.0 — 2026-11-25

Review fixes: orchkit slot, cleanup, wait and suite additions, a subagent Bash guard rule, a reading of every runner in the Red run and Revert check, rulings and Carry-over carried by `progress refresh --finishing`, and the baseline-test fixes. Every saving or benefit named here is a hypothesis, not a measured figure, except the byte figures, which were measured against main's tip 5120a38 (`git show 5120a38:<path> | wc -c` against `wc -c <path>`).

### Probe outcome

- Task 1's auto-mode probe (`docs/superpowers/plans/reviews/2026-11-25-review-fixes-c1-probe.md`) was `Outcome: denied`: auto mode refuses a call whose input a hook changed. The subagent Bash guard therefore ships warn-only: a missing `timeout` gets a note, never a supplied timeout. Whether a subagent in auto mode sees the note (`additionalContext`) is unverified.

### Orchkit

- New `orchkit slot status [NAME]`: live claims, `MemTotal`, headroom, reserved and unreserved use, GB free to admit (read-only).
- `slot acquire --gb N` and `slot run --gb N` refuse a request that can never fit (N above `MemTotal` minus headroom) at once with exit 1 and `can never fit` on stderr; an unreadable memory figure prints a NOTE and proceeds.
- New `orchkit cleanup --all-merged [--apply]`: removes every merged worktree whose tip reached its remote, skips a locked one, lists each kept one with its reason.
- New `orchkit wait-pid PID [--timeout S]`: blocks until the process is gone; exit 0 gone, 124 timeout, 64 bad argument; capped at the budget.
- `suite`: a run that cannot be read (broken, timed out, killed by a signal) prints its passed and failed counts and its first error block, read by the shared runner profiles (else `[red_run] pattern`, else a bounded tail). Solo and base re-runs stay pytest-only.
- `progress refresh --finishing` writes the plan's rulings file and harvests deferred findings into Carry-over rows; `progress check` gains rule 13 `deferrals-have-carry-rows` (rules 12 to 13): a deferral in the committed rulings file with no Carry-over row fails.
- `[checkpoint] min_saving_pct` (default 10) in the config schema and `reference/orchkit-config.example.toml`.
- The in-flight branch claim skips locked worktree-agent branches.

### Hooks

- Wait-guard rule 5 (subagent calls only): `run_in_background: true` is refused (exit 2). A call with no `timeout` is allowed with a note (warn-only, see the probe outcome). Rules 1 to 4 and main-session calls are unchanged.

### Flow and handoffs

- `validate-report` reads each runner through the new `scripts/runner_profiles.py` and judges each run of a command on its own output. A fix round's implement report needs a `Revert check:` field (a command that fails with the fix reverted, then passes restored), or `n/a <reason>` when every file is a doc.
- The task handoff gains a standing `Checkpoint:` line that never blocks; the template stays at 40 lines.
- Review-protocol and planning rules gain the probe, deferral, landing-suite and rulings-file rules.
- `flow-next` stops its config walk at `GIT_CEILING_DIRECTORIES`; the three baseline self-tests set the ceiling.

### Tests

- The size cap of `review-protocol.md` in `tests/orchkit/test_ledgerview.py` is raised by 356 B (8058 to 8414 B, measured).

### Measured sizes (bytes, 5120a38 to this release)

| File | Before | After |
|---|---|---|
| reference/review-protocol.md | 8058 | 8414 |
| reference/handoff-contract.md | 15616 | 16089 |
| reference/planning-rules.md | 4981 | 5020 |
| reference/orchkit-config.example.toml | 7976 | 8164 |
| templates/task-handoff.md | 3128 | 3620 |
| templates/report-implement.md | 1247 | 1411 |
| skills/flow/bridge.md | 35979 | 36536 |
| skills/flow/scripts/flow-next | 160727 | 161503 |
| scripts/validate-report | 82592 | 76856 |
| scripts/runner_profiles.py | new | 20522 |

### Deferred

- Runner-neutral solo and base re-runs in `suite` (spec item A2b) stay open as a Carry-over row in `progress.md`.

## 0.12.0 — 2026-11-24

Orchkit additions (slot memory admission, `slot run`, wave overlap rules, gate tests, `suite`), a doctor guard, two flow-next fixes and a review-protocol file rule. Every saving or benefit named here is a hypothesis, not a measured figure, except the byte and token figures, which were measured.

### Orchkit

- `slot acquire --gb N` admits by memory: it counts the reservations in the claim files across all slot names under a machine-wide memory guard. New config keys `[slot] mem_headroom_gb` and `mem_floor_gb`.
- New `slot run NAME --gb N [--timeout S] -- CMD`: acquires, runs CMD and releases on every exit; exit 124 on timeout, 127 if CMD cannot start.
- `waves` treats two tasks as overlapping when their Files share a directory prefix or match a glob, and errs toward serialising. New `[waves] hot` list, and `waves --post BASE..HEAD --map Tn=sha` checks the landed commits against the declared Files.
- `pins` prints a `GATE TESTS:` line read from `.supespec/project-rules.md`, and the task-handoff Check command tells a fix handoff to run them.
- New `orchkit suite [--base REF] [--flakes FILE] [--timeout S] [--solo-timeout S] -- CMD...`: runs the suite once, re-runs each failed node alone, then checks the nodes that still fail on a temporary base worktree and classes each as flake (passes alone, which includes a failure caused by test order), pre-existing or new (exit 1 only for a new failure). Exit 2 when the run is broken: a first-run pytest exit other than 0 or 1 (collection error, interrupt, no tests), a `stopping after` run, a head solo run that exits other than 0 or 1, or a timeout. Exit 64 when CMD stops early (`-x`, `--maxfail`, `--sw`, ...). The base run gets `PYTHONPATH` entries under the repo rewritten to the base worktree and carries an import canary plugin: a module file, `sys.path` or `PATH` entry, pytest config file or local-install source in another tree of the repository makes the node new (`base run imported head code`), and so does a run the canary never saw (`base run not observed`). The solo command passes `-n 0` when the CMD's own `pytest --help` lists `--numprocesses`. Config `[suite] timeout_s`, `solo_timeout_s`, `flakes`.
- Ledger summary appends ` flag=<reason>` to a flagged row; `note:` rows and `Task N: complete` prose no longer warn once the task has a shaped `T<n>: fix round` line before them; the no-re-review FLAG points at the review-protocol resume rule.
- Wait-guard rule 4's remedy uses rule 1's wording.

### Doctor

- `doctor --write-ledger` to the shipped ledger is refused (exit 64) when the project or an ancestor has a project `CLAUDE.md` (the walk stops before `HOME`; a project outside `HOME` is walked to the filesystem root); the target is checked against the `--plugin-root` ledger and the doctor's own.

### Flow

- `flow-next` uses here-strings for its task-id checks and has a corrected config comment.

### Review protocol

- A scoped re-review writes its own `<review-file-stem>-rereview.md` and never appends to the committed review file (an appended file failed `validate-report`). The file grows 54 B (8004 to 8058 B, measured), and its size cap is raised to match.

### Preamble

- The orchestrator's 0.11.0 preamble growth of 186 tokens is traced in `docs/research/final-sweep/2026-11-24-pr3-orchestrator-delta.md`: its changed text explains about 16 to 18 tokens; the rest is an untested hypothesis, and only a paid run would settle it. None was run.

## 0.11.0 — 2026-11-23

Two sweeps in one release: the orchkit and wait-guard fixes of the first sweep, then the agent, planner and flow-text sweep. Every saving or benefit named here is a hypothesis, not a measured figure, except the byte and token figures, which were measured.

### Orchkit and hooks (first sweep)

- `orchkit ledger rereview` counts only shaped `T<n>: fix round <k>` lines as fix rounds (no false FLAG on prose such as "no fix round was needed"), accepts lettered task ids such as `T8b`, and WARNs on an unshaped fix-round mention on a risky task. The ledger also gains a summary view and a rulings view.
- New `orchkit spend`: per-model token totals from a transcript, tokens only.
- Scoped-context hook: a Write of exactly 100 lines (with trailing newline) no longer warns, `cat big | tee out` is now warned, and the capped-count wording reads "printed at least N lines".
- Wait-guard (`orchkit-bash-wait-guard.py`): rule 1 passes a while/until loop only when its own condition (strings and comments ignored) compares `$SECONDS`, `$(date +%s)` or a variable the loop body assigns or the condition itself increments; it refuses any `||` in the condition and any other command substitution (`$(pgrep -c x)`, `$(wc -l < f)`, including inside `(( ))` and as a prefix in `[ ]`), and a bound checked in the body. Each clause is read in one code path, pinned by one allow/refuse pair, and stays linear on 6000 unclosed loops. The rule 1 and rule 4 remedies no longer name `scripts/orch/wait.sh`; rule 4 points to the foreground and the Bash tool `timeout` parameter (up to 600000 ms).
- Removed the unused `orchkit/templates/global` staging dir; the handling doc lives only in `reference/orchkit-handling.md`.
- New `orchkit.integration.resolve`: the integration branch falls back to `origin/<b>` with a NOTE for the merges check; cleanup requires a local branch and names `git branch <b> origin/<b>`. New config keys `[red_run] pattern` and `[paths] allow_outside`.
- `disk_budget`: synthetic keys are now `/total` and `/unmeasured`, and `capped` is set only when an entry was skipped; `blocked_shell` skips its second sample when too little budget remains.
- `orchkit sweep` gains three report-only checks: `vendored` (stray orchkit copies, found by package signature), `trailers` (commits ahead of the integration branch with no `Task:` trailer) and `outside_root` (new files under `$TMPDIR` or `/tmp`, honouring `paths.allow_outside`; it lists the 20 oldest, says `more than 20 files`, and no longer reports a project root that lies under `$TMPDIR`).
- `orchkit progress check`: a hand-ticked objective with no plan warns (fails under `--strict` as `objective-hand-tick`), a plan stem ending `-sdd-plan` matches its branch, a spec folder without `spec.md` is plain text, and the integration ref falls back to `origin/<branch>` with a NOTE.
- `validate-report`: the report's own line is exempt from git-state-equal at any status (renames included) and, for review and diagnose, from the repo-state-rerun comparison; a Report, Worktree path, Work from or absolute Files touched path outside `--repo` fails the new rule `outside-root` unless `[paths] allow_outside` covers it.
- Review terms now match their inflections (migrated, dropped, hooked, backfilled), so those tasks get a review.
- The orchkit README: the verb table gains a `writes state` column and a row for every verb, plus the sweep checks, the `objective-hand-tick` rule and the two new config keys; the sweep prompt line says orchkit is on the Bash PATH inside Claude Code.
- Tests: the orchkit suite passes with pytest `--basetemp` under the project root (a git ceiling in `clean_env`, path-relative asserts), and `tests/test_doctor_runtime.py` no longer assumes no `CLAUDE.md` file lies above the temp directory.

### Agents, planner and handoff rules

- Agent bodies are smaller. The reply-size clause is gone from seven bodies; the Red run rule, the root-cause mode, the ctx7 failure chain and the reviewer rules moved out to on-demand files (`reference/test-seat.md`, `reference/root-cause-mode.md`, `reference/blocks/ctx7-chain.md`, `reference/review-rules.md`), and each body keeps only its trigger and a pointer. The orchestrator is described as a session agent, never a dispatched subagent. Scratch replies are rooted under `.scratch/`, and an end of turn on a backgrounded command is not the report.
- A handoff's `Worktree path:` line may read `<absolute path> at base <integration sha>`. The executors use the part before ` at base` for `pwd` and `--repo`, and `validate-report` accepts the plain and the at-base forms. The handoff gains a `Scratch:` line (TMPDIR, GIT_CEILING_DIRECTORIES, pytest `--basetemp`), and a fix seat takes at most 8 items.
- Planner rules: for each edited file the planner runs `git grep -l` of its basename and headings over every test dir, so guard tests join Files (with Go, Rust and JS/TS importer forms for non-Python projects); acceptance commands must fail with the behaviour removed, with a control case; the bridge's plan review warns when a plan has a subagent run a stream, because its cache is re-written after each 5-minute idle.
- A Red run is read per runner. `validate-report` picks a profile from the output: the pytest summary header, else cargo, go, jest, vitest or bats by a signature line. A build, compile or suite-failed-to-run error is refused even beside an assertion failure. Output that no profile reads is judged by the project's `[red_run] pattern` (read from the main worktree's config, never the judged worktree's), and only after no load, build or setup marker of any runner shows; a bad regex is a config error naming the key.
- `doctor`: the preamble ledger is schema 3 and records `figures_sha256`, a hash over every recorded token figure. `doctor static` and `doctor preamble` fail when a figure was edited by hand. `doctor preamble --measure` also prints one per-tool row per role (output only, never written to the ledger).
- `doctor` finds a linked worktree's auto-memory index in the main checkout's project folder, as Claude Code does, so a measuring run in a worktree sees the memory file it was given.
- The shipped ledger is re-measured, in a neutral empty git repo with two `CLAUDE.md` files loaded (the controls). Listing: 1381 → 1401 bytes, 617 → 619 tokens (the orchestrator description was reworded). Per-agent preamble tokens now read, 0.10.0 → 0.11.0: auditor-opus 5674 → 5533, debugger-sonnet 4775 → 4756, executor-haiku 5485 → 5458, executor-opus 5244 → 5199, executor-sonnet 5514 → 5469, lookup-haiku 5235 → 5058, orchestrator-sonnet 11352 → 11538, researcher-sonnet 5545 → 5370, reviewer-sonnet 5084 → 4884. Eight agents are lower (-19 to -200 tokens); the orchestrator is +186. A tool costs 329 to 361 tokens in a fixed seat; the orchestrator's tools cost about 765 each.

### Flow

- `SKILL.md` shrinks: the three stubs are deleted; the event-only sections move to the new on-demand `skills/flow/seams.md`, one pointer line each, with a contents line at the top. `flow-next`'s opening resume question names the plan's `STATE.md` path and Done value when that file is well formed; a resume on a repo with no `STATE.md`, or a malformed one, still works from the flow record alone.
- `flow-next` plan re-check: the controller writes `plan-checked: <sha>` on the record's `isolate` row after a passing plan check, and the planning-end round warns `plan changed since check: <k> commits` (or that the token is not a commit) when the plan file has commits since.
- `flow-next` analyze: on the re-run, and in place of the `NEXT analyze` that follows the owning stage's re-run, an uncommitted change under the feature directory asks to commit the one automatic fix first, so it can be diffed before analyze measures it again.
- `flow-next` config offer: the last question of an opening round offers a minimal `.supespec/orchkit.toml` (`[project] integration_branch` only; it also turns on the opt-in Bash wait-guard) when no orchkit config is found and the project has not declined (`.supespec/orchkit-declined`); the round stays at 4 questions at most.
- When the Opus allowance question is asked in the same round as the plan's Opus approval, the two are one question; the plan's Opus actions are approved by the allowance, a smaller one parks the Opus tasks beyond it, and the blanket "approve every action" option stays when the plan has Opus tasks.
- Reviewer resume rule: the scoped re-review resumes the same reviewer only while it is under about 150k context and idle under 5 minutes, else a fresh seat gets its findings file and the fix diff. The bridge gains controller checkpoints (`orchkit sweep` at every wave boundary, `merge-lock` around merges, advised without an orchkit config), a rule to run coupled seats one after the other, `orchkit ledger summary` and `rulings` and `orchkit spend` at the finish, and a pointer to `reference/orchestration-lessons.md` (new, on-demand), which collects measured lessons.

### Standing cost

Every figure is in bytes read on every load unless marked on-demand.

- Agent bodies: 39,056 B → 36,715 B across the nine bodies (-2,341). The size caps in `tests/test_agent_framework.py` were lowered with them, by 1,942 B in total across seven bodies (executor-sonnet 4740 → 4572, executor-haiku 4513 → 4501, executor-opus 4090 → 3920, reviewer-sonnet 4827 → 4153, auditor-opus 3868 → 3420, researcher-sonnet 3607 → 3140, debugger-sonnet 3855 → 3852), so the bodies cannot regrow. One cap went up: `orchestrator-sonnet.md` 6786 → 6828 B (+42), because the session-agent wording and the review-protocol pointer could not fit in the old cap. `lookup-haiku.md` 2795 → 2329 B (ctx7 chain moved).
- `planning-rules.md` size cap 4670 → 4981 B (+311 over two raises: 4836 for guard-test discovery and falsifiable acceptance, 4981 for the Go, Rust and JS importer forms); read at every planning round. The stream-orchestrator warning is in `bridge.md`, not here.
- `review-protocol.md` size cap 7895 → 8004 B (+109) for the reviewer resume rule.
- `SKILL.md` 19,487 → 15,429 B (-4,058), loaded whenever `/supespec:flow` runs. The agent listing grew from 1381 to 1401 bytes (+20 B, +2 tokens) in every session.
- `bridge.md` 32,366 → 35,979 B (+3,613), on demand, in the bridge's own steps (controller checkpoints, the config offer, the plan-checked writer, coupled seats, finish-time ledger and spend lines, the stream-orchestrator warning).
- On-demand reference growth: new `skills/flow/seams.md` 6,451 B, `reference/test-seat.md` 1,271 B, `reference/review-rules.md` 1,038 B, `reference/root-cause-mode.md` 980 B, `reference/orchestration-lessons.md` 1,303 B; `reference/autonomy.md` 44,452 → 48,932 B; `reference/handoff-contract.md` 14,401 → 15,616 B. None is read unless its trigger fires.

## 0.10.0 — 2026-11-23

Progress snapshot, Tasks 1 to 9 of the progress-snapshot plan (`docs/superpowers/plans/2026-11-21-progress-snapshot.md`). Every saving or benefit named here is a hypothesis, not a measured figure.

- The page: a project keeps one `progress.md` (the file named by `[progress] page`) that says what is done, what is in flight and what is next. A generated zone and the human-written cells (Notes, hand sections, dropped notes) live in the same file; `refresh` rewrites only the generated zones, the generated resume zone among them. supespec's own `progress.md` adopted the page.
- `orchkit progress` has four verbs: `init` (creates the page from the template, never over an existing one), `adopt`, `refresh` and `check`. A project with a tracked `.supespec/progress-declined` file has declined the page; every verb prints one `opted out` line and exits 0.
- Merge matching normalizes both names before it compares them: the plan date prefix and the branch number prefix are removed, the text is lowercased, and `.` and `_` read as `-`.
- A `behind:` line appears when local main is behind its upstream.
- `in-flight-branch-claimed` counts a branch named in a Note, a hand section, the generated resume zone, a dropped note or `ignore_branches`. Generated text (Plans, Missing, Done) never counts.
- `orchkit state set --last` takes a multi-word task followed by a hex sha.
- The opening question set gains a follow-up `opening-progress` question (`keep a progress page (progress.md) for this project?`), asked only when neither `progress.md` nor `.supespec/progress-declined` exists; yes runs `orchkit progress init`, no records the declined file.
- Finish Seam step (`bridge.md`): in the work's branch, `orchkit progress refresh --finishing`, then `orchkit progress check`. When the worktree has no STATE.md (a flow without the bridge), the step runs the `state init` line first, and the State Write-Back step covers any plan SDD builds.
- Standing cost: no agent file changed; SKILL.md 19,486 → 19,487 B; bridge.md 31,011 → 32,366 B (operator-approved, on-demand S7a section).
- The default `[progress] plans` also lists `specs/*/*-sdd-plan.md`, where the bridge saves its plan. The opening's yes answer commits `progress.md` before a new worktree is created, and the opening reads `[progress] page`.
- `check` also judges the Done cells, the Missing table and the `Plans merged` count against the plan rows on the page (a hand-forged ✅ fails), treats a branch of record that does not resolve or a conflict marker outside the zones as broken input (exit 2), and `adopt` marks uncovered spec folders `⬜ unclassified`. `refresh --finishing` picks the STATE.md of the current branch when a worktree holds several. Hand Notes are copied byte for byte and keep an `agent-<id>` the operator typed. A `**Spec:**` line that names a design file is no longer taken as a spec folder.
- Not measured yet: SC-003 (At Most One Merge Behind) and SC-001 (Five Questions Answered From the Page) are measured later, on the first adopter. Until then both are untested claims; nothing here shows the page stays current or answers the five questions.

## 0.9.1 — 2026-11-22

- `orchkit sweep` check `disk_budget` (report-only): reports a `[sweep] budget_paths` entry (default `.scratch`, `.superpowers`, `.claude/worktrees`, `tmp`, `.audit/scratch`) over `scratch_budget_gb` (5) and all of them over `repo_budget_gb` (15), with the three largest children; 30 s time cap, or less when the sweep's remaining budget is smaller ("at least" sizes, and an `unmeasured` finding names the paths not fully walked); measured at most every `disk_check_min` (60) minutes, and again at once when one of the four keys changed. It never deletes or moves anything. New `[sweep]` keys: `scratch_budget_gb`, `repo_budget_gb`, `budget_paths`, `disk_check_min`.

## 0.9.0 — 2026-11-22

Pilot-run fixes, Tasks 1 to 8 of `docs/superpowers/plans/2026-11-21-supespec-0-9-0-fixes.md`. Every saving named here is a hypothesis or an estimate, not a measured or promised dollar figure.

- validate-report counts only the seat's own commits in a parallel wave (`Commit trailer: Task: T<n>` in the handoff). Known limit: when every commit in the range carries another id, the check passes vacuously; a forged `Task:` trailer is not caught.
- `orchkit pins`, a plan-time pin finder, run by hand: the plan writer may run `orchkit pins <plan>` and add the tests that pin the change, judging the rest. The planning-end round and the build gate do not run it (it walks every tracked test file: 19 s to 31 s per call on the pilot record against 0.5 s without it, and its ranking is noisy).
- flow-next planning-end round: the Opus allowance is asked at planning end, and `--intent new` exists. The round prints no pin warnings. The approval round holds at most 4 ASK lines; the plan verdict goes in its own call when that makes more than 4.
- `orchkit ledger rereview` warns on stderr about hand-written fix-round and re-review lines. This is telemetry; the exit code is unchanged and nothing stops.
- Seat wait and wake rule in 8 agent bodies (never `sleep N; cmd`; a backgrounded command ends the turn and the seat is woken), plus the interim-notice rule. It rests on two live runs, a Haiku sleep and a Sonnet suite (`docs/research/pilot-080-observe/wake-probe/`). Six bodies grew 120-208 B (the orchestrator, 6,556 to 6,764 B, the most), with operator approval. Hypothesis: fewer idle polling turns.
- Build-stage and handoff text: parallel streams run as plain `claude` main sessions, one per worktree (tmux), with a prompt that starts `/supespec:flow <args>`; never `--agent` (that session has only the agent's tools and no AskUserQuestion) and never a subagent; `orchkit ledger note` is spelled out in the orchestrator body (6,764 B, all rules kept, the ledger line joined to a Bash call already being made). The validator treats `--task T<n>` as not a bare tier id. The preamble ledger was re-measured with the neutral --project method; a +18-token drift was seen on the unchanged lookup-haiku body (figures in task-6-impl.md).
- Global doctrine says the same about streams: parallel streams run as separate main sessions.
- researcher-sonnet and executor-sonnet maxTurns raised 100/120 -> 250 (operator-directed, 2026-11-22).
- Per-task review only for risky tasks (operator-directed, 2026-11-22): `orchkit classify` reviews K1 risk words, K5 gates, K3 safety boundary and the new K6 state tasks; K2, K4 and consumer-count K3 are advisory notes; executor routing is unchanged. `review-protocol.md` line 19 reworded. Hypothesis: fewer review rounds on low-risk tasks.
- Review-only terms (operator ruling, 2026-11-22): a task whose title or goal names migrate, migration, migrations, schema, drop, backfill, hook, hooks, resumability, re-entrant or reattempt requires a per-task review (K6); `risky`, class and executor are unchanged. Without it a database migration or a pre-commit hook task was skipped under the risky-only rule.
- On-demand reference growth: about +6.4 KB net (`git diff --stat 88ab4df HEAD -- plugins/supespec/reference plugins/supespec/skills`): `reference/` +2,721 B (autonomy.md +1,675; executor-routing.md +356; orchestrator-trial.md +499; handoff-contract.md +143; review-protocol.md +48) and `skills/` +3,682 B (flow-next +3,053; bridge.md +631; SKILL.md -2). Read on demand, not on every turn.
- Known limits: `doctor preamble` guards agent body hashes, not the recorded figures (deferred); `orchkit pins` ranking is noisy (it shows the stem with the most unlisted hits, so a common word hides the precise stems; redesign in 0.9.1).

## 0.8.0 — 2026-11-21

Savings release, Tasks 1 to 5 of `docs/superpowers/plans/2026-11-21-supespec-0-8-0-savings.md`. Every saving named here is model-based or a hypothesis, not a measured or promised dollar figure.

- `Pins:` line. The task handoff template gains `Pins:` (tests that pin each seam the task changes, or `none`); `orchkit waves` reads it language-neutrally and warns on stderr (never fails) for a task with no Pins line, a blank one, or a path that exists nowhere and that no task creates (backticked and plain items are both read, a command or bare word is skipped, and the lookup stops at the plan's git top level). Hypothesis: fewer weak-pin review rounds.
- `orchkit ledger note` appends one `rereview`-parsable ledger line per call, with `--class` on a re-review. With `--timeline PATH` (and `--seat`, `--agent`) it appends one `timeline.tsv` row in the pilot's columns (ISO time, event, task, seat, agent id) in the same call; a failed ledger write writes no row, and a failed row takes its ledger line back. Without the flag it writes only the ledger line. bridge.md states the order: a `fix-round` line before the fix dispatch or joined with `;`, never after `&&` on a command that can fail. Model-based saving: fewer hand-written bookkeeping turns.
- Fresh fix seat. A fix goes to a fresh seat above about 150k context and about 5 minutes idle (executor-routing), and the handoff carries `Rulings:` with every ruling (operator and controller `Ruling:` lines) and the controller does not dispatch it without that line (executor-routing; no agent file reads handoff-contract). Model-based: avoids a cold-cache rewrite of a large context; hypothesis that it holds in practice.
- Orchestrator trial (`reference/orchestrator-trial.md`). The wave-boundary compaction step was withdrawn by the operator on 2026-11-21; the one rule kept: the ledger is current at every wave boundary, so an automatic compaction loses nothing. The trial runs as the main agent only (`claude --agent supespec:orchestrator-sonnet`). The 1h subagent prompt cache was withdrawn by the operator on 2026-11-21 (review-cost research: +$7.9 cache writes against $3.55 saved on 20 transcripts). Hypothesis, untested until the trial is run.
- 0.7.0 follow-ups. `flow-next --auto-decision` pins the choice to its own registry row (a choice from another row is refused, exit 1); a no-table plan's Opus tasks the numeric allowance covers print `COVERED-BY-ALLOWANCE` instead of parking (past the allowance, or an `ask` allowance, they stay NOT-APPROVED); the `NEXT build` WHY names them as `covered by allowance: T<n>, ...`.
- Survivor-severity rule (review-protocol): a non-equivalent mutation survivor that no real behaviour depends on is minor, not blocking; the brief states it and it overrides the reviewer agent's text. Hypothesis: fewer fix and re-review rounds.
- `scripts/validate-agents` is now executable (mode fix, with a test).
- On-demand reference growth: about +2.6 KB net across `reference/` (new orchestrator-trial.md 1,463 B; autonomy.md +775 B; executor-routing.md +275 B; handoff-contract.md +67 B; review-protocol.md -4 B; planning-rules.md -7 B). Read on demand, not on every turn; no agent file changed.

## 0.7.0 — 2026-11-20

Flow autonomy, per the operator rulings of 2026-11-19: the flow stops only for user context, a decision between live options, or an approval; every removed stop still surfaces its decision. Stop ids are the registry ids in `reference/autonomy.md` (read on demand).

- `auto-decision:` token. A removed stop writes `auto-decision: <stop id> = <choice> (<reason>)` in the Note of its record row and shows one inline line in the flow's next message. `flow-next --auto-decision` is the probe; it refuses (exit 1, fail closed) any stop of class `approval` or `context` and any stop the registry does not mark removable (a decision or halt stop whose Replacement is `Task <n>: default` or `retry once`); its once-only guard is keyed on (stop id, record row) and read from the record on disk, so a second occurrence asks (stops `auto-decision-damaged` and `auto-decision-repeat`). The stop registry lists one row per `ASK` prefix `flow-next` emits.
- Stops that now proceed with the default, logged: the start point (`start-point`, #9); the go-back re-run set (`go-back-rerun-set`, #23) with its unmeasured, unknown-target and unresolved-root cases (`go-back-unmeasured`, `go-back-target-unknown`, `repo-root-unresolved`), still asked for a `tasks` target once the build has started; the beyond-checkbox comparison on a late plan baseline (`late-plan-baseline`, #19).
- Stops that retry once, then ask: open tasks after build (`open-tasks`, #17), a failed Sliceability and Coverage Gate (`gate-failed`, #27; the not-evaluated case `gate-not-evaluated` still fails closed) and a CRITICAL analyze finding (`critical-analyze`, #20). Each re-runs its owning stage once and asks only if the problem remains. A re-run keeps every `auto-decision:` token (`record.md`), so the once-only guard is never reset.
- Stops removed: no pending stage (`no-pending-stage`, #29) prints the record summary and ends; a spec gap during planning (#37) is settled by the planner with its assumptions listed at planning end; a `reject` verdict (#36) goes back to the plan writer. These two have no `ASK` of their own and so no registry row. None of the three (#29, #36, #37) writes an `auto-decision:` token: #29 fires when no row is pending (the `END` summary is its inline line), #36 can recur on one task (it is noted in the report's Rulings line) and #37 is in the planning-end assumption list; each is shown inline, never silent.
- Brainstorm questions. The post-brainstorm route question (`specify-seam`, #14) is not removed: it is asked inside the brainstorm, batched with the brainstorm's own questions, with a size-and-risk rule (a short, simple plan may skip the spec; a long, complicated or risky plan is encouraged to go spec then plan).
- One opening question round (`flow-next --opening`, up to 4 questions) folds the resume-or-new question (`opening-resume`, #7), the run-or-skip brainstorm question (`opening-brainstorm`, #12), the worktree question (`opening-worktree`, #13) and the `specify init` offer (`opening-init`, #6, a follow-up call only when needed) into one round beside the flow choice (`opening-flow`) and the Opus allowance (`opening-opus`).
- Opus allowance. `[approvals]` in `.supespec/orchkit.toml` sets a count (`opus_root_cause`) or pre-approves; a missing config asks once, batched, at the opening round. Past the allowance, stop and ask. `auto_approve_listed` is reserved and unread.
- Pre-approvals in plans. A plan carries a `## Pre-approvals` section before Task 1. Approval is per action: `flow-next --approval-check` matches each detected outward, irreversible, Opus or cost action to an approved row; an unmatched action parks its task (`parked-tasks`) while the others continue. `--approval-round` asks the planning-end questions (`approval-actions`, `approval-opus`, `approval-cost`); an unreadable plan fails closed (`approval-plan-unreadable`). Keyword table pinned in `reference/autonomy.md`. Command words are matched as shell-like tokens (match type `cmd`), never by one flag spelling, so `rm -rfv`, `rm -r -f`, `git reset HEAD~1 --hard` and `gh  pr create` are caught; `curl` and `wget` are outward by method only (POST, PUT, DELETE; an implied method such as `-d` is a documented limit a project closes with its own row). Every plan route runs it: `flow-next` runs the round and the check before it prints `NEXT build` on the Spec Kit bridge, Superpowers Only and the Full flow's writing-plans route, and a pending approval prints one ASK (`approval-pending`). An older plan with no table is not failed per wave: it warns once and gets ONE batched question listing every flagged action. Every round offers "approve every action in this plan", which writes `approved: all (<plan path>)` on the `isolate` row; the check then exits 0 for that plan only, prints `APPROVED-BLANKET <plan>` and a `COVERED` line per action, and a plan edited after the approval keeps it.
- Re-review class check. `orchkit ledger rereview` now checks the class of each re-review: a same or similar class needs an Opus root-cause line, and 3 consecutive new-class rounds are flagged.
- orchkit: `[approvals] new_class_cap` is read by `ledger rereview`; `orchkit ledger opus` counts Opus dispatches against the allowance; the missing-class rule's scope is stated.
- Spec requirements amended in `specs/009-supespec-flow-plugin/spec.md`: Spec Kit Init Offer (FR-003), Active Record Detection (FR-004), Single Opening Question Set (FR-005), Flow Choice Question (FR-006), Isolation Question (FR-007), Stage List Shown Before Start (FR-008), Spec to Build Flow Definition (FR-010), CRITICAL Analyze Finding Gate (FR-016), Uncommitted Spec Kit Worktree Guard (FR-022), Brainstorm-to-Specify Seam (S1) — Operator Question (FR-023), Brainstorm-to-Specify Seam (S1) — Vendor Conflict Stated (FR-024), Bridge Seam (S3c) — Sliceability and Coverage Gate (FR-029), Bridge Seam (S3c) — Gate Failure Question (FR-030), Bridge Seam (S3d) — Plan Review Question With Invented Items (FR-031), Checkbox Reconcile Seam (S6) — Tasks.md Updated After Build (FR-034), Tested Next-Step Script Shipped And Tested (FR-051), Single Start Point On Existing Artifacts (FR-053), Every Re-Run Recommendation Is A Question (FR-063). New: Auto-Decision Token And Stop Registry (FR-074) and Pre-Approvals In Plans And The Approval Check (FR-075). Contracts: `flow-next-cli.md`, `identifier-glossary.md`.
- Last fix round. The blanket approval option names what it covers ("approve every action in <plan>: N actions, M Opus tasks"); an Opus answer given beside it (an allowance, 0 included) is the more specific one and wins for the Opus tasks, and `APPROVED-BLANKET` says `Opus excluded (opus-allowance 0)` or `M Opus tasks covered`. `flow-next --auto-decision` accepts only the registered choice of a stop (`{choice: ...}` in its registry row) and exits 1 on any other, so `gate-failed` and `critical-analyze` cannot proceed past their stop; `NEXT build` names the parked tasks; the blanket plan path is compared repo-root-relative; `PATCH` and markdown-wrapped commands are read as outward and irreversible actions. Known limits: `/speckit-implement` run directly, outside the `NEXT build` of `flow-next`, is not gated, and a build with no plan source is not gated.
- Standing cost: no agent file changed; SKILL.md did not grow (19,528 B to 19,505 B); the agent listing is unchanged.

## 0.6.3 — 2026-11-19

Operator-directed autonomy changes (directive of 2026-11-19: do not stop the flow unless user context, a decision or an approval is necessary; warn inline, never stop for a mere confirmation; a removed stop still surfaces what was decided).

- Model guidance is an inline warning, not a question. `flow-next` no longer prints `ASK model-guidance: ... | continue on this model | I will switch models first | stop?`. A due guidance now rides the NEXT line: `NEXT <stage> | WHY <why> | SAY model-guidance: <text> | THEN append \`model-guidance: shown\` to the <stage> row Note`, one line, exit 0. The flow shows the SAY text to the operator, writes the `model-guidance: shown` Note token once, and follows the NEXT; the next call prints the plain NEXT (suppression unchanged). The S1 ASK keeps its final SAY segment. The text is still shown, never dropped. Sites changed: `skills/flow/scripts/flow-next` (`flow_next_say`), `skills/flow/SKILL.md` (the ASK prose removed, 19,775 B to 19,607 B), `skills/flow/record.md`, `skills/flow/bridge.md`, `README.md`, the 009 spec, `contracts/flow-next-cli.md` and `contracts/flow-record-schema.md`, and the pins in `supespec/flow-next/tests/test_flow-next.sh` and `supespec/flow-plugin/tests/test_flow-plugin.sh`.
- Root-cause ruling (operator, 2026-11-19), stated once in `reference/review-protocol.md` (Failed fixes, 6,147 B to 7,344 B, read on demand): the Opus root-cause agent is for a same or similar class of issue; when a scoped re-review returns one, stop mechanical fixing and request the root-cause dispatch (an Opus dispatch, so it is requested against the run's Opus allowance, and the operator is asked when none is left). A new or unrelated issue, such as a regression the fix introduced elsewhere, gets a Sonnet fix and a Sonnet high re-check, with no stop and no Opus. Similar means the same defect-class label, or the same file and line or function as a prior blocking finding or the fix diff; the fix diff is the diff of the fix round just made, and an uncertain relation counts as similar and is ledgered. A still-failing finding is not retried (it is the same class), the protocol says it overrides any agent text that says otherwise (`agents/orchestrator-sonnet.md` still names a retry; the protocol wins), and the only retry left is for a fix that leaves the checks failing. `reference/handoff-contract.md` and `skills/flow/bridge.md` now point to the protocol instead of restating the old retry-then-root-cause rule. Pinned in `tests/test_agent_framework.py`. Operator rulings: a same or similar class goes straight to the root-cause request (no second retry first; the second-failed-fix path stays for a fix that leaves the checks failing); after 2 consecutive new-class fix rounds on one task the next round counts as similar (a rule in prose; a ledger check comes later); Opus is requested against the run's Opus allowance and the operator is asked when none is left (the allowance mechanism is a later task).
- Standing cost: the agent listing, every agent preamble and the always-loaded text did not grow; SKILL.md shrank by 168 B.

## 0.6.2 — 2026-11-19

Three items the operator approved from the 0.6.0 pilot verdict, plus a mechanical check.

- Scoped re-review (`reference/review-protocol.md`, stated once): the same reviewer, resumed after a fix and after the retry, checks its own blocking findings and the fix diff, and a variant of a blocking finding that the fix introduces is blocking. It is never skipped on a risky or load-bearing task (the protocol's Definitions). The protocol already asked for a re-review after every fix and retry; the pilot skipped it and the T3 fix reintroduced a variant of the TLS duplicate-send defect. The bridge, handoff contract and executor-routing Fix rounds text now point to the protocol instead of restating its scope. By operator ruling no agent file changes (an edit would force a paid preamble re-measure): `agents/orchestrator-sonnet.md` line 16 still says "check only its own blocking findings", which omits the fix diff, and the orchestrator reads the protocol before any review seat, so the protocol's wording is the one that governs. The second failed fix still goes to the root-cause seat, never a loop.
- `orchkit ledger rereview LEDGER [--task T<n>]` (a new verb of the existing `ledger` view; no new tool or hook) makes a skip fail loudly. LEDGER is required (no default file; omitting it exits 64). A task line is `T<n>: risky=yes|no complex=yes|no [load-bearing=yes] review=run|skipped ...` (what the pilot ledger wrote), the fix round a line naming `fix round`, `Fix:` or `fixed <sha>`, and the re-review the later line `T<n>: re-review: approve ...`; a mention in another line, `pending`, `approve with fixes` and `reject` clear nothing. Exit 1 prints a `FLAG` line per task whose last fix round on a risky or load-bearing task has no later approving re-review, or whose fix round has no `risky=` label (`unclassified`). `--task` must be `T<digits>` (else 64) and must have a ledger line (else exit 2, never `ok`). The protocol makes its exit 0 a condition of the task's `tasks.md` tick and merge; nothing forces the controller to run it. On the real pilot ledger the whole-file run exits 1 and flags T1, T3, T4, T6 and T7; per task, `--task` exits 1 for those five, 0 (`ok`) for T2 and T5 (no fix round), and 2 for T8, whose ledger line is `- T8 merged; ...` and so has no `T8:` line. A file with no `T<n>:` task line at all (a plan file with `### Task N:` headings) exits 2. A hyphenated `approve-with-fixes` clears nothing.
- `reference/planning-rules.md` rule 18: Files carry the tests that pin a changed behaviour in each seam the task changes (or say how they run: changed-only suite per task), and a task that writes a secret or token file names its backup exclusion and the test for it. 4,569 B to 4,678 B (+109 B, approved at most +120), still 45 lines; the size pin moves from 4,570 to 4,678 B. Existing wording shortened to fit: rule 2 drops `message`, rule 15 reads `unstated prohibitions an executor might break`, rule 17 loses `one-line` and `only`, and `Hand-off to the operator` becomes `Operator hand-off` (`outside the plan` and `implementing brief` are kept).
- Wait-guard rule 4 (`orchkit/templates/hooks/orchkit-bash-wait-guard.py`): refuses a `sleep N` (N at least 10 s; a `timeout [opts] DUR sleep N` counts as the same sleep) outside any loop that the next command of the same call follows by reading a file with tail, head, cat, less, more, tac, wc, grep, rg, sed or awk (only `cd`, `echo`, `date`, `pwd`, `true` and assignments may sit between them). Safe forms in its message: a foreground `timeout N <command>`, `timeout N bash -c 'until grep -q <done-marker> <file>; do sleep 5; done'` for a job already running, or `orchkit wait`. It stays quiet when something earlier in the call explains the wait: a loop, a `timeout` wrapping a bounded wait, a background launch (`cmd &`, a startup settle) or an earlier read of the same file (a rate, not a wait; a read of another file explains nothing). Known bypasses, left on purpose for an accident guard: a variable duration (`sleep $N`), a read through stdin (`tail < log`), other readers (`jq`, `awk`-free `xxd`), a read inside `if` or `&&` after the sleep, and any other command between the pair. Rules 1 to 3 and their tests are unchanged. Measured over the pilot's real commands (distinct commands): plan 2 refused 7 of 1,105 (all true polls); the baseline session 838 of 94,160 (0.9%), of which 837 are polls of a log, a background `.output` or a subagent report and 1 is a false positive (`timeout 115 sleep 100; cd ...; grep -rlE '^(<<<<<<<)' src tests`, a settle before a conflict-marker scan). Against the first version (2e9c176, 797 distinct): 67 are now allowed (53 background launch then startup read, 6 loop, 8 bounded wait or same-file rate) and 108 more are refused (`timeout N sleep M` and the extra readers). An intermediate version that let any earlier read silence the rule reopened 22 of these polls (76 over a wider corpus); it now needs the same file.
- Standing cost: the agent listing (617 tokens, 9 agents) and every agent preamble are unchanged; no agent file changed.

## 0.6.1 — 2026-11-19

Findings of the 0.6.0 pilot.

- `executor-opus` gains a test-seat mode (`Test-first: yes` plus `Constraints: Test seat`): failing tests and signatures, no implementation, a commit with a `Red run`. This is the row-3 test seat of `reference/executor-routing.md`, which 0.6.0 named but the agent refused. A fresh build handoff still gets NEEDS_CONTEXT.
- `validate-report`: a BLOCKED or NEEDS_CONTEXT implement report needs no `Red run`, so a correct refusal passes under `TDD: yes`.
- Two-seat scope check: the handoff's `Base` is the end of the last validated round, set by the orchestrator on every seat round and advanced only when a round's report validates (contract, template and routing text; no validator change), so a validated sibling seat's commits stay out of the diff while a round that ended with no valid report is still checked. Both seats are tested across a fix round.
- Handoff contract and template: importers of a Files module join the verify set; a full suite runs in a clean worktree, never the live checkout; the final commit has a descriptive title and the controller squashes or renames `WIP:` checkpoint commits at merge.
- `reference/planning-rules.md`: every task carries a `Depends:` line (`none` if it has none) and every test path it names exists or is created by the task; importers join the Files list. The size pin moves from 44 lines and 4,460 bytes to 45 lines and 4,570 bytes.
- `orchkit waves` warns on stderr (`WARN depends: ...`) for a task with no Depends line; the exit code and the wave lines are unchanged.
- Standing cost: the agent listing is unchanged (617 tokens), and no other agent body changed. `executor-opus` grows by 51 measured preamble tokens (operator-approved: its body is 3,823 to 3,948 bytes and 572 to 586 words, the `words` target 587 and `total_words` 5,686); it keeps its wait-cap rule and drops 4 phrases: "A failed call's turn and error ride every later turn", "the operator decides", "on the task branch" and "expected" (in "hard-code expected values"). On-demand reads grow, not the preamble: `handoff-contract.md` 12,371 to 13,491 bytes, `executor-routing.md` 2,060 to 2,443, `task-handoff.md` 1,975 to 2,282 and `planning-rules.md` 4,436 to 4,556 (45 lines). The ledger row for `executor-opus` is re-measured against the unchanged `executor-haiku` in one context.

## 0.6.0 — 2026-11-17

- `validate-report` enforces the report contract rules and gains `--handoff` and `--reply` modes. An SDD prompt's Report path takes the same template and checks; a handoff may carry `Base: <sha>` and a wrapped `Tests: locked` list; a brief with no attack-list label needs only the reviewer's own logged attacks (at least one).
- Handoff and report templates gain new fields.
- Executor seats follow one ordered list in `reference/executor-routing.md` (first match wins): a risky or load-bearing exact-text task goes to `executor-sonnet` high, other exact-text work to `executor-haiku`, and complex tasks get a Sonnet or Opus test seat and a Sonnet build seat. A Red run's evidence is pytest output run with `-rfE -vv -o addopts=""` (never `-q`); a summary line cut to the terminal width is rejected as truncated.
- Routing: Haiku comes off code-building seats; the default map's T1 and T2 `start` seats are now `supespec:executor-sonnet` medium (they were `executor-haiku`), and `executor-haiku` is dispatched by name for exact-text work only. The test-first build seat is `supespec:executor-sonnet` (medium; high when load-bearing) against locked tests, escalating to high and then the debugger and root-cause rows; `executor-haiku` is narrowed to exact-text work with a generic stop on the first unexpected failure. A Red run's evidence is pytest output run with `-rfE`, counts line included; SyntaxError, IndentationError, TabError and UnboundLocalError join the load-error types.
- Agents: every reply is capped at 12 lines and 1,200 characters (it was 15 lines), `maxTurns` caps, a scope-extension line and executor rules, a haiku locked-test exit, a reviewer mutation pass, and orchestrator test-first two-seat dispatch.
- orchkit: the census uses the worktree root, and a report-only `dirty_worktrees` sweep check is added. It reports a worktree only when it has uncommitted changes, no process has its cwd inside, and nothing in it changed within `stale_output_min` minutes; in-process subagents have no cwd process, so recent writes are what keep their worktrees out.
- An orchkit Bash wait-guard hook is registered in `plugins/supespec/hooks/hooks.json` for every project that installs the plugin; it runs one `test -f` per Bash call and exits 0 at once. Only its activation is opt-in: it guards a project only when `.supespec/orchkit.toml` exists.
- `reference/planning-rules.md` gains additions.
- Token ledger (`reference/preamble-ledger.json`) re-measured live for all nine agents with `doctor preamble --measure --write-ledger`.

## 0.5.0 — 2026-11-17

- Ships orchkit, a standard-library Python 3.14+ toolkit, inside the plugin: `plugins/supespec/orchkit/`, behind the launcher `plugins/supespec/bin/orchkit` (tries `python3.15`, then `python3.14`, runs with `-I`). Its verbs and config path are in the README's orchkit section. Nothing is registered: no hook, skill or agent is added, and `hooks.example.json` is an example only.
- `orchkit --version` prints `orchkit <version>`, read from `.claude-plugin/plugin.json`.
- New static check `orchkit-version` (`doctor static`, a gate): `bin/orchkit --version` must print the plugin.json version. It SKIPs, never passes, when neither `python3.15` nor `python3.14` is on PATH or the launcher is missing.
- Mutating orchkit verbs are report-only unless `--apply` or `[safety] apply` is set.

## 0.4.0 — 2026-11-17

- `validate-report` accepts `git -C <path> status --short` and `git -C <path> log --oneline -3` in the git bookends when `<path>` is the report's `Worktree path:`/`Work from:` (or `.` if none is named); any other `-C` path still fails.
- Commit identity comes from the Claude Code settings `env`, not from prompts: no agent, template or contract names one, and `validate-report` no longer requires a Commit identity field.
- Plugin planners removed: `planner-opus` and `planner-sonnet` are gone, and so is the plan-writer seat. The bridge's plan is written in the main session with `superpowers:writing-plans`, guided by the on-demand `reference/planning-rules.md`, which is read only at the plan stage. A project routing map that still sets `flow.plan_writer` exits 2 with a clear message.
- Haiku routing for small or low-risk work: a low-risk prose task and a single-site known-cause fix start on `executor-haiku` at Haiku medium. Reviews stay on Sonnet (operator ruling, 2026-11-17). A known-cause fix touching two or more sites stays T3.
- Handoff state: a report with `State: handoff` must read `Status: DONE_WITH_CONCERNS`, and `validate-report` rejects any other status with that state. The state means relaunch a fresh session with no review. The per-task review skip stays on.
- Pilot-run agent concepts adopted with evidence behind them: the planning self-check, falsify and revision rules, skill fallbacks, turn cost, evidence distortions and plan review checks, all inside the agent bodies with no standing context added.
- Minimum-words rewrite of the agent bodies: every rule kept, fewer words.
- `omitClaudeMd: true` on all nine agents. Project rules come from the brief, the plan's Global Constraints, or the root `CLAUDE.md` on demand.
- The debugger loses the Skill tool: `debugger-sonnet` no longer holds it, and a brief that wants a method names the `SKILL.md` path to read.
- The orchestrator gains the TaskStop tool, used only on a child it dispatched past its wait cap, looping or off its brief.
- ORCHKIT pointer: all nine agents carry the line `When a message starts with \`ORCHKIT:\`, read \`${CLAUDE_PLUGIN_ROOT}/reference/orchkit-handling.md\` first.` The handling doc is `reference/orchkit-handling.md`, copied from the operator-approved revision in the orchkit doctrine.
- The agent listing is now 9 agents, down from 11; the measured figures are in `reference/preamble-ledger.json` and the README.

## 0.3.1 — 2026-11-16

- `reviewer-sonnet` and `debugger-sonnet` now set `omitClaudeMd: true` (operator ruling, Batch 28, "Skip test. Drop claude.md"): a dispatch of either no longer loads the project and global `CLAUDE.md` files and the memory index. The saving depends on the project: 10,373 tokens per dispatch in this repo's worktree (4 `CLAUDE.md` files, measured with `doctor preamble --measure`; the research measured about 10,800 here, 9,416 for the project `CLAUDE.md` plus memory index and 1,377 for the global one). The Safety core was already in both bodies. Seven of the 11 agents now omit; `auditor-opus`, `planner-sonnet`, `planner-opus` and `orchestrator-sonnet` keep `CLAUDE.md`.
- Accepted loss (Batch 28): `reviewer-sonnet` and `debugger-sonnet` no longer receive the project's ctx7-before-web-search rule or its other invariants (naming rule, never silently decide, the build verification rules). Their bodies carry no ctx7 block; add `reference/blocks/ctx7-chain.md` to a body if you want it back. Nothing the review protocol depends on is unreachable.
- Measured preamble ledger (operator rulings, Batch 27, 29 and 30): `reference/preamble-ledger.json`, written only by `doctor`, holds the measured listing tokens (745 for 11 agents, 1668 bytes), the brief (16), and each agent's first-request and preamble tokens, keyed by the hash of the listing text and of each agent file. The shipped figures are the **plugin baseline**, measured in a neutral project (an empty git repo outside `$HOME` with no `CLAUDE.md` above it) under a scratch config dir with no `CLAUDE.md`, so every `CLAUDE.md` loads once or not at all, and under the author's preamble-limiting settings, which the ledger records by name and value and every printed figure names: `includeGitInstructions` false, `skillListingBudgetFraction` 0.0001, `syncClaudeAiSkills` false and `skillOverrides` (15 entries). The ledger records its measuring context, not a path: the project and plugin path lengths, the config dir kind and the hashes of the `CLAUDE.md` files that loaded (none). Preamble tokens under that config: `reviewer-sonnet` 4,702, `executor-opus` 4,575, `executor-sonnet` 4,918, `executor-haiku` 4,973, `lookup-haiku` 5,019, `debugger-sonnet` 5,251, `researcher-sonnet` 5,266, `auditor-opus` 5,432, `planner-opus` 5,810, `planner-sonnet` 6,108, `orchestrator-sonnet` 9,997. A stock install pays more, most of all for the four roles that hold the `Skill` tool, because the default skill listing (about 17,000 characters) reaches them and the git instructions are on: measured in the same neutral project under a stock config, `debugger-sonnet` 11,570, `planner-opus` 12,129, `planner-sonnet` 12,427 and `orchestrator-sonnet` 16,316 tokens, and 5,226 to 6,083 for the other seven (`reviewer-sonnet` 5,353). Both sets reproduced exactly on a second `--measure`.
- `doctor listing` prints the measured token count from the ledger, labelled as the plugin baseline (the listing figure, 745, was identical under both configs), and fails closed with the full command that rewrites the ledger when the listing text changed; the chars / 4 estimate is gone. `listing_entry` returns the exact line the harness prints, newline included (`(Tools: *)` for an agent with no `tools`).
- New `doctor preamble` checks every agent file hash against the ledger and prints every shipped figure as `<name>: <tokens> tokens, plugin baseline (...)`, in every context. It never prints "measured" for a shipped figure: nothing a check can see (settings, skills, the rest of the config) proves your project would read the same. Only `doctor preamble --measure`, which measures the current project, prints figures as measured. A changed, added or removed agent file, an empty `agents/`, and a ledger edited by hand (bytes, lines, or a preamble that is not first request minus brief) all fail, with the full command that rewrites the ledger.
- New static check `ledger-hashes` (`doctor static`, a gate) and a shipped-ledger test make a stale ledger fail without `claude` or tokens: the listing hash and every agent file hash must equal the ledger's.
- `--measure` on `listing` and `preamble` reads real token counts from `claude -p` runs and writes the ledger only with `--write-ledger PATH`. `listing --measure` is the difference of two parents' first requests with and without `--plugin-dir`, after a discarded warm-up run (the first run in a fresh config dir reads 256 tokens fewer). `preamble --measure` measures the current project: it dispatches every agent once on haiku from one parent, reads each child's first-request usage from its transcript, measures the brief and the `CLAUDE.md` cost with a two-agent scratch plugin, and FAILs when a child is given the same `CLAUDE.md` text twice or a `CLAUDE.md` the context check cannot see. It makes four parent `claude -p` runs after the warm-up and 14 haiku child dispatches inside two of them. `doctor listing` and `live-dispatch` also start `claude -p`.
- No Claude Code version check: the doctor never compares versions (operator ruling, Batch 29: a Claude Code update says nothing about the health of this repo). The ledger carries no version.
- `doctor static`'s `env-override` check is now a gate: `CLAUDE_CODE_EFFORT_LEVEL` or `CLAUDE_CODE_SUBAGENT_MODEL_FORCE`, set in the environment, in the global settings `env`, or in the `env` of the project's `.claude/settings.json` or `.claude/settings.local.json`, FAILs, naming the variable and the file (each overrides every pinned dispatch). `live-dispatch`, `listing --measure` and `preamble --measure` FAIL on the same variables before running anything. `CLAUDE_CODE_SUBAGENT_MODEL`, which only sets a default, is ignored.
- Every `claude -p` the doctor starts has the inherited `CLAUDE*` environment variables removed except `CLAUDE_CONFIG_DIR`; the login and network settings (`CLAUDE_CODE_OAUTH_TOKEN`, `_OAUTH_REFRESH_TOKEN`, `_OAUTH_TOKEN_FILE_DESCRIPTOR`, `_OAUTH_SCOPES`, `_OAUTH_CLIENT_ID`, `_CUSTOM_OAUTH_URL`, `_API_KEY_FILE_DESCRIPTOR`, `_API_KEY_HELPER_TTL_MS`, `_GATEWAY_TOKEN`, `_GATEWAY_TOKEN_FILE_DESCRIPTOR`, `_CLIENT_CERT`, `_CLIENT_KEY`, `_CLIENT_KEY_PASSPHRASE`, `_CERT_STORE`, `_HTTPS_PROXY`, `_HTTP_PROXY`, `_PROXY_URL`, `_PROXY_AUTHENTICATE`, `_PROXY_RESOLVES_HOSTS`, `_ENABLE_PROXY_AUTH_HELPER`, `_PROXY_AUTH_HELPER_TTL_MS`, `CLAUDE_CODE_USE_*` and `CLAUDE_CODE_SKIP_<PROVIDER>_AUTH`). Everything else is removed, for example `CLAUDECODE`, `CLAUDE_CODE_SESSION_ID`, `_ENTRYPOINT`, `_EXECPATH`, `_MESSAGING_SOCKET`, `_MESSAGING_TOKEN`, `_BRIDGE_SESSION_ID`, `_CHILD_SESSION`, `_SESSION_ATTENDED`, `_MAX_CONTEXT_TOKENS`, `_DISABLE_EXPLORE_PLAN_AGENTS`, `CLAUDE_PID`, `CLAUDE_EFFORT` and `CLAUDE_CODE_SUBAGENT_MODEL`.

## 0.3.0 — 2026-11-15

- Ships 11 agents as `supespec:<name>`: auditor-opus, debugger-sonnet, executor-haiku, executor-opus, executor-sonnet, lookup-haiku, orchestrator-sonnet, planner-opus, planner-sonnet, researcher-sonnet, reviewer-sonnet.
- Ships seven templates (six report kinds and the Task Handoff) and the handoff contract that connects them.
- Ships three scripts: `scripts/validate-report`, `scripts/validate-agents` and `scripts/doctor`.
- Routing map is schema 2 with `limits` and `agents`, and the limits are configurable.
- Breaking: a schema-1 `.supespec/routing-map.json` override now stops every seat with exit 2. Rewrite it as schema 2 (README, Optional routing map).
- New permission: the agents read their report templates from the installed plugin folder, which lies outside your project, so a headless or background run needs `Read(~/.claude/plugins/cache/*/supespec/**)`. Both permission examples in the README carry it; without it an agent stops BLOCKED.
- Adversarial wave fix pass: SDD-prompt compatibility, root-cause mode, parallel-safety rules, and one fix cycle in the bridge.
