# Supervisor

The supervisor starts an orchestrator as its own interactive Remote Control session in a tmux window, so one plan's crash, memory use or usage limit stops only that plan. It reports through files; no process sends a message to the controller.

## Launch

```
orchkit super launch --name <plan> --workspace <dir> --cwd <worktree> --brief <file> --model <m> --effort <e> [--memory-gb N] [--release]
```

Model and effort are mandatory. The launch:

1. generates a session id (a UUID) and a machine-wide job name (the run name and a digest of the registry path), and registers both with the watcher hooks (`jobs`);
2. writes `<workspace>/runs/<name>-<n>.cmd`, the exact tmux command;
3. passes the start gate (below), then opens a window in the tmux session `supespec` running `claude --session-id <id> --remote-control <name> ... -- "Read the brief at <file> and carry it out."`, inside `systemd-run --user --scope -p MemoryMax=<N>G` when it is available (otherwise it warns and runs with no cap). Every value is its own argument; no shell is involved. `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN` and the parent Claude session's variables are removed from the session's environment;
4. records the run in `<state_dir>/runs.json`, written atomically under a lock.

`permission_mode` in `[supervisor]` must be one of `auto`, `dontAsk`, `acceptEdits`, `plan`. Any other value, `bypassPermissions` included, is a configuration error (exit 2). `disallowed_tools` is passed as `--disallowedTools`. When `capacity_cmd` is set, the launch runs it first and refuses (exit 1) if it answers `wait`. No dollar or turn cap is passed. The repository must already be trusted in `claude`: a new folder stops at the trust dialog, which the watcher reports.

## Start gate

`~/.local/state/supespec/gate.json`, one per user, under a file lock. A start waits in the queue (`queued`) while `max_sessions` sessions are live, less than `min_free_gb` memory is free, `super pause-all` is on, or a plan window's newest dated reading is `plan_percent_stop` percent or more (until its reset; a reading is dated only when its session's cost rises, kept under `meter` in `gate.json`). Ticks start queued jobs oldest first. A parked job holds no slot. A project whose registry cannot be read keeps its entry queued and the others go on. `launch` says so when it queues and this project's timer is not installed. Limits: `templates/limits.toml`, overridden by `~/.config/supespec/limits.toml`.

The plan reading and the job cost come from `~/.local/state/claude-meter/<session_id>.json`, which Super-doctrine's status line writes (`five_hour`, `seven_day`, `cost_usd` at the top level; the statusline input's `rate_limits` and `cost.total_cost_usd` are read too). No hook receives these numbers and nothing in this plugin writes the file; without it nothing is held. Never using paid extra usage cannot be enforced from here: turn usage credits off at claude.ai.

## Watch, tick and timer

`super watch <name>` and `super tick` (every run of the project) classify dead runs, resume them, close finished sessions (report written and unchanged for one timer period, and no subagent or test run listed for the job), mark parked jobs and start queued ones, with no model call. `super timer` prints a systemd user service and timer (`templates/systemd/`) for the project, named `supespec-watcher-<project digest>`; you install them.

## Foreman

The foreman is a script (`orchkit/foreman*.py`) that starts the next open plan of each project you list, one visible session per plan. It is not a Claude session and calls no model, except the usage-limit check below. One pass is `orchkit super tick --all-projects`; a second pass at the same time does nothing.

**Project list.** `~/.config/supespec/projects.toml`:

```
[[project]]
name = "<category>/<project>"   # preferred: a row of the project map
priority = 100                  # optional, lower goes first
```

Each table gives exactly one of `name` or `path`. `name` is looked up in `~/.claude/doctrine/dev-layout.tsv` (tab-separated `category, project, repo-url` rows; `#` lines are comments, `@` lines settings) and means `$HOME/dev/<category>/<project>`, so a moved project needs only the map changed. A name that is not in the map, or a map that cannot be read, stops the pass. `path`, the absolute path of a git repository, is for a project outside the map and needs no map.

`max_plans` (1 to 3, default 2) is how many sessions of the project may be going at once. `land` is `"each"` (default: each plan's session merges and checks its own plan, under the merge lock) or `"batch"` (plan sessions stop at `orchkit super ready`, and one landing session merges, deploys and checks the ready plans together, `templates/land-batch.md`). An unknown key, a folder listed twice or a bad value stops the pass; a folder that is gone is skipped with a line.

**What a pass does, per project.** It fetches `origin`, closes the runs whose plan has landed, runs the usual watch tick over the others, then starts at most one session:

- It takes the first open plan whose needs are done and that no session holds. At most `max_plans` sessions are going, and a plan starts beside another only when their `Touches` do not overlap; with no `Touches` on either side it runs alone. A `Touches` entry that is not a plain relative path or glob counts as overlapping. A plan with `urgent: yes` in its front matter is picked first.
- Plans with fewer than 3 open tasks whose `Touches` overlap share a session, up to 6 open tasks together. A plan with `deploy: own` in its header runs alone. The numbers are `own_session_tasks` and `shared_session_tasks` in the limits file.
- The standing plan `S` starts only when no other plan of the project is open.
- The session is Sonnet at medium effort, in the worktree `.claude/worktrees/plan-<ID>` on branch `plan/<ID>-<slug>`, cut from `origin/<integration_branch>` after a fetch. Its prompt is `templates/plan-job.md`, saved as `brief.md` in the workspace.
- It goes through the start gate and is never queued: a refusal ends the picking for this pass.
- A plan whose open tasks all wait on you is not started; you get its `WAITING` line.
- While paused (`super pause-all`) nothing is prepared, probed or typed.

**How a run ends.** A plan has landed only when the finished-plans page on the fetched integration branch (`origin/<integration_branch>`) lists it. A row that is gone from the index without that entry closes nothing: you get one `HELD` line and the run is left as it is. A landed run's window is closed one timer period after its report is due, and never while its job lists a running subagent or test run, or cannot be read.

A run that ended with its plan still open is started again in the same worktree, twice at most while no task of its plan closes (commits alone do not count); then the plan is held. Two runs in a row with no commit and no closed item hold it too. The next open plan is then picked; `super launch ... --release` starts a held plan again. A run that reported `BLOCKED` or `NEEDS_CONTEXT` stays held after you answer, until you release it.

**Triage.** The first time a plan is held, the foreman starts one Sonnet medium session for it (`templates/triage.md`). It reads the task table and the two newest handoffs, then splits the plan (`progress add --from`), reorders it (`progress order`) or asks you one question (`progress wait`), and changes no code. It takes the claim on the held plan, counts at the start gate but not toward `max_plans`, and the next plan starts without waiting for it. While it is going, `super launch --release` of that plan is refused. A plan held again gets no second triage, and a plan held because another session claims it gets none.

**Ready plans.** A new session starts only for a ready plan: startable, `Touches` filled, and every open task without `(Later)` has a `Check:` line. With fewer than three ready plans and one that could be made ready, the foreman starts one Sonnet medium job (`templates/ready.md`) that writes them with `progress fill` or holds a plan with `progress wait`, and changes no code. A plan page marked Parked starts nothing.

**Claims.** A session of a foreman run is started or resumed only with the claim on its plans, whatever starts it: the foreman, the queue, `super resume-all`, `super resume` or `super launch --release`. A run whose plan another live session claims is held and gets no session. `super launch --release` is also refused while another plan with overlapping `Touches` has a session. A session that is already running is never stopped over a claim.

**What you see.** One line, once per event, on stdout and in `~/.local/state/supespec/foreman.log`: `DONE <project> <ID>`, `HELD <project> <ID> <why>` or `WAITING <project> <ID> <question>`. `orchkit super status --all` shows the runs of every listed project and the last 20 of these lines.

**Usage limit.** It types into and resumes only runs the foreman started; one you launched yourself is not marked, typed into or resumed, and does not hold the others back (a session of yours that claims a plan does: see Sessions you open). While any foreman run is at a usage limit, nothing starts or resumes in any project. At most every 15 minutes one small `claude -p` call checks whether the limit has reset; a reply that used paid extra usage does not count. After a reset the same sessions continue: a live one gets a line typed into its empty prompt, a dead one is resumed. A prompt that holds any text, a suggestion included, gets nothing: you get one `WAITING` line, and it goes on once you send or clear the text.

A damaged `foreman-told.json` or `foreman-limit.json` is moved aside to `<name>.damaged`.

**Timer.** `orchkit super timer --foreman` prints the `supespec-foreman` service unit, its timer unit and a launcher with their target paths. It writes and installs nothing. The launcher, `~/.local/share/orchkit/run-installed.py`, runs the installed plugin's `orchkit`, so an update is used from the next start.

It is tested with a fake `claude` and `tmux`; no live run is recorded here.

**Remote control.** `orchkit super timer --remote-control` prints a user service that keeps `claude remote-control` running in `~/dev`, restarted 60 s after a failure, with its target path. It writes, installs and starts nothing. `claude remote-control` exits in an untrusted folder when there is no terminal, so trust `~/dev` first, and keep only one server running.

## Admit

`orchkit super admit --name N --pid P` is for a session something else starts. It records the live process at the start gate and exits 0, or exits 1 with the reason it may not start. It never queues.

## Sessions you open

Super-doctrine's session record hook writes one file per main Claude session, `~/.local/state/claude-sessions/<session_id>.json` (`id`, `pid`, `cwd`, `entrypoint`, `phone`, `remote_control`, `started`, and `limited` after a usage limit until the next prompt). A record whose process is alive counts toward `max_sessions`, unless the start gate already holds that process or one above it (a shell given to `super admit`); a headless `claude -p` run has a record and counts too. The session of a parked job is not counted. A pid taken by a process that started after the record was last written is not that session, unless it is a claude process. The count only holds back automatic starts: nothing refuses or stops a session you opened. A file with another key or type, or that does not parse, or whose folder is not an absolute printable path, is ignored, and without the folder nothing changes. `super status` lists these sessions as `session <id> phone|terminal <folder>` (`--json`: `opened`); `phone` means the session came from `claude remote-control`.

**Continued.** A plan you claim in a session of your own (`orchkit progress doing`) is left alone while that claim lives. When its process is gone and the plan is still open, the foreman starts one visible session on it in the claim's worktree, on the claim's branch; it never makes a branch. It waits while a record shows that session alive in another process, or another session or foreman run in that worktree; a second plan of the same session waits for the first this way.

**Which sessions.** Only one you drive from the phone: its record says `phone`, or `remote_control` with an entrypoint that is not headless (`sdk...`), and no starter seated it at the start gate (`super admit`, another foreman). The claim notes this when it is made, for a record that is gone by the time the session is seen dead. Any other claim (headless, a plain terminal, another starter's, outside a Claude session) is not continued: once dead, its plan is picked like any open plan.

**Where and until when.** The folder must be a linked worktree of the project, still on the claim's branch, and neither a main checkout nor a listed project folder. The last sign of the session (its claim, its record's times, its transcript) must be at most 24 hours old, a usage limit included; an older mark holds no other start back. Otherwise you get one `HELD` line and the plan is not started until you free it: `orchkit progress doing <ID>`, then `doing --release <ID>`.

The continuation is an ordinary foreman run, restarted and held by the same rules, and one check comes on top, made again before every start: the first one, a restart, a resume after a crash or a usage limit, a queued start, `super resume-all`, its triage, and a line typed into its prompt after a limit. The folder must still be as above, or the run is held. The last sign of life (of the claiming session, or of the continuation: when it last started, its transcripts) must be at most 24 hours old, or the run is held. The claiming session and every other session must be gone from the worktree; while one is there the run waits, queued if it was being resumed, and goes on once that session ends. The session left open at a usage limit counts as gone until its transcript goes on.

**Not seen.** A record holds only the folder a session was opened in. A session working in the worktree from a parent folder, without claiming the plan, is not seen, and a continuation may start beside it; the same goes for processes a dead session left running there.

**At a usage limit.** A claiming session of the kind above (matched by its process too, since `/clear` gives it a new id) whose record says `limited` holds back every automatic start, as a limited run does, until the probe finds the limit reset. Then the foreman starts the continuation, moves the claim to it and removes the mark; the old session is not closed. If you write in the old session first, the mark goes and nothing happens; the same when its transcript shows it went on by itself.

## Status

`orchkit super status [--json]` prints one line per run: `<name> <status> <age> <next>` (`--all`: every listed project, see Foreman). A run whose process has exited is classified from its JSON result:

| condition | status |
|---|---|
| the hooks parked the job | `parked`: never resumed |
| two sessions in a row with no commit or closed item | `held` |
| the process is gone, no result file, `orch-done.md` passes and the job shows validated (below) | `done` |
| `orch-done.md` passes and its first line says `BLOCKED` or `NEEDS_CONTEXT` (or legacy `WAITING ON`) | `blocked`: never resumed |
| `orch-done.md` passes without a validated record, or is a handoff (`State: handoff`) | `incomplete`: resume it |
| `subtype` is `success`, `is_error` is false, and `<workspace>/orch-done.md` passes `validate-report` (line 1 `Status: <code>`) and was written since the run started | `done`: read `orch-done.md` and `STATE.md` |
| `subtype` is `success` and `is_error` is false, but `orch-done.md` is missing, older than the run's start or has no status line first | `incomplete`: the process ended its turn before it finished its cycle; resume it |
| `api_error_status` is 429, or the result text or `errors` match `usage_limit_patterns` | `limited`, with `next_attempt_at` from `backoff_s` or a parsed reset time |
| `error_max_turns` or `error_max_budget_usd` | `stopped-budget` |
| any other `is_error` | `failed` |
| no parsable JSON and the process is gone | `crashed` |
| otherwise | `running` |

An interactive run writes no result file: the `subtype`, `api_error_status` and turn or budget rows apply only to records left by an earlier release. The usage-limit and 429 result shapes have not been observed on this machine: the patterns are fixtures, so this detection is unvalidated until a live limit is seen.

Statuses a run can end in: `done`, `incomplete`, `limited`, `stopped-budget`, `failed`, `crashed`, `broken`, `blocked`, `held`, `parked`, `stopped`; `queued` has not started. While a stop is under way the status is `stopping`: stop has been asked and the process is not yet confirmed gone; the watcher and `super resume` never resume it, and `super launch` refuses its name.

## Validated

A run is finished only when `<workspace>/validated.md` holds the check on the live result: a `Command:` line, then `Output:` and what it printed, written since the job was launched (a resume or fresh start keeps that time). The orchestrator writes it after the deploy, or after the merge when nothing is deployed, only for a check that passed; the watcher reads it and does not run the command. A live session whose report is a timer period old without it has its window closed and is continued. A live session that never reported is only pushed as `STALE`.

## Resume

`orchkit super resume <name>` runs only when the recorded process is dead (its start ticks are checked) and the status is `limited` (after `next_attempt_at`), `crashed`, `failed` or `incomplete`. The crash ladder: first `claude --resume <session id>`, told to read the file named by `resume_prompt` in `[supervisor]` (default: `templates/resume-prompt.md`); then one fresh session with the brief; then `held`, with one question under "Waiting on you" in the worktree's `progress.md`. `resumes`, `fresh_starts` and `runs_without_progress` are in the limits file; `max_attempts` is no longer read. `super launch ... --release` starts a held or parked job again.

Before the resume of a run that did not stop on a usage limit, the reload is priced: `~/.claude/tools/wake_price.py <session id>` (not shipped here; it holds the only price table). The session starts fresh from its handoff instead, using the one fresh start, when the script says `cold` with `reload_usd` at or over `resume_reload_usd` (limits file), a fresh start is left, the no-progress limit is not reached, and the handoff is usable: the brief is readable and not empty, and `STATE.md` in the workspace has a `Next:` line other than `none`. Otherwise (no script, an error, a timeout of 10 seconds, no price, warm, cheaper) it is resumed. The resume that was not used stays available for the next crash. The output, the watcher's line and the run record (`reload_usd`) show a priced fresh start.

## Stop

`orchkit super stop <name>` only reports what it would do, and exits 0, unless `--apply` (or `[safety.apply] super_stop`) is set. With it, `stop` sends SIGTERM and, after 10 s, SIGKILL to the recorded process group, and only when the process's start ticks still match the record. It refuses a pid of 1 or below and a process group equal to the caller's, and records the status `stopped`; it records `stopping` first, and running `stop` again on a `stopping` run finishes it. When the recorded process is already dead, `stop` signals nothing and exits 1, and with `--apply` (or `[safety.apply] super_stop`) it first records a `stopping`, `crashed`, `failed`, `limited` or `incomplete` run as `stopped`, so no watcher resumes it. It never signals an object the toolkit did not record.

Before it signals anything (and in the report), `stop` runs the orchestrator finish check on the run's workspace (`orchkit agent finished orchestrator <workspace> --since <the run's start>`: `orch-done.md` passes `validate-report` and is not older than the run). When the check fails, `stop` exits 1 and signals nothing, unless `--force --reason "<text>"` is given. A forced stop appends the reason, the run and the failed check to `<state_dir>/forced-stops.jsonl` and syncs the file before the first signal; when that append fails, nothing is signalled and the exit is 2. `--force` and `--reason` go together, and the reason must not be blank. A run that finished needs neither.

## Finish check

`orchkit agent finished <role> <path> [--since ISO] [--base REF]` answers whether an agent ended its cycle with its work in place; exit 0 is finished, 1 is not (the reason is printed) and 64 is usage (an empty path included). The roles:

| role | `<path>` | finished when |
|---|---|---|
| `implementer` | the root of a git worktree | at least one commit beyond `--base REF` (required), and `git status` shows nothing except `__pycache__` paths; a sub-directory, an empty directory inside a repository and a non-repository are not finished |
| `reviewer` | a file | a line `Verdict: <something>` is present (case-insensitive), and the file is not older than `--since` |
| `researcher` | a file | it is non-empty and not older than `--since` |
| `orchestrator` | a directory | its `orch-done.md` passes `validate-report` (see above) and is not older than `--since`; for one more release a run whose brief said `REPORT.md` is read from that file when `orch-done.md` is absent |

`--since` marks the start of a cycle, so a file left by an earlier cycle does not count; an ISO time without a zone is read as UTC.

## Results are files

The orchestrator writes its final report to `<workspace>/orch-done.md` (`Status:` first, then the orchestrate report), its questions to `<workspace>/QUESTIONS.md`, and keeps `<workspace>/STATE.md` current. The sweep's `runs` check reports a changed status, a changed first line of `orch-done.md` and a changed `QUESTIONS.md`, so the controller wakes on the sweep or an operator prompt, never per orchestrator message.

## Clean-up after a merge

`orchkit post-merge` and `orchkit cleanup` treat a run as unfinished when its status is `running`, `incomplete`, `limited`, `crashed`, `failed`, `queued`, `held`, `parked` or any status the toolkit does not know, and keep any worktree or workspace such a run uses. Finished statuses are `done`, `stopped-budget`, `blocked`, `broken` and `stopped`.

The live-agent check before any removal scans `/proc/<pid>/cwd` and `/proc/<pid>/fd/*` of every process, counts a `claude` process by its cwd like any other, and counts the caller's own cwd. A `/proc` entry of the current uid that cannot be read is KEEP "cannot verify liveness": the path is kept, never removed. This fails closed on purpose and is not softened.

## Adoption

One plan is piloted under the supervisor, chosen by the controller after the toolkit is built and tested. The supervisor is tested with fakes and one live probe; no live run of it is recorded here, so treat it as unvalidated until the pilot runs.
