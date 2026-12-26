# orchkit

A standard-library Python toolkit that aims to cut the token cost of multi-agent orchestration: a scripted controller sweep, a post-merge script, supervised orchestrator processes, a plan state file, a risk rubric and prebuilt auditor packages. Measure the effect with `orchkit measure`.

"Super-doctrine", named below, is the author's companion project and is not published here: what reads its files does nothing without it.

Run it through the launcher, which needs only `python3`:

```
plugins/supespec/bin/orchkit --help
```

## Commands

| command | purpose | writes state |
|---|---|---|
| `orchkit sweep` | what needs attention now, as a diff against the previous sweep | yes (state dir, findings) |
| `orchkit post-merge` | the steps to run after a merge, then the clean-up | yes |
| `orchkit cleanup` | `cleanup (--branch BRANCH \| --all-merged) [--apply] [--plan PLAN] [--key KEY]`: remove a merged branch's worktree and scratch directories, after every check; `--all-merged` does this for every merged worktree whose tip reached its remote (no `--branch`, `--plan` or `--key`), skips a locked worktree, and lists each kept one with the reason | yes |
| `orchkit super` | `launch`, `status`, `resume`, `stop`, `tick`, `pause-all`, `resume-all`, `timer`, `admit`, `ready` for supervised runs (interactive Remote Control sessions in tmux, behind one start gate); `stop` is refused until the orchestrator has finished, unless `--force --reason`; `watch <name> [--interval S] [--once]` resumes a dead run with no model and prints one line per new event; `admit --name N --pid P` counts a session something else starts against the same gate, or refuses it (exit 1), and never queues; `tick --all-projects` is the foreman, a script that starts one visible session per open plan of each project in `~/.config/supespec/projects.toml`; `ready <ID> --sha <tip>` records a built plan of a project with `land = "batch"` as waiting for the foreman's one landing session, and `ready <ID> --failed "<why>"` takes it out again; `status --all` shows every listed project; `timer --foreman` prints its timer units (`docs/supervisor.md`, Foreman); `supervise <name>` starts the tmux push seat that forwards those lines to the operator's phone | yes |
| `orchkit state` | `init`, `check`, `live`, `set` for a plan's STATE.md; `set FILE [--status S] [--done N/M] [--last "<task> <sha>"] [--next TEXT] [--blockers TEXT]` rewrites only the named fields and `Updated:` | yes (init, live, set) |
| `orchkit classify` | the risk rubric and the mechanical-edit classifier | no |
| `orchkit auditpkg` | prebuilt auditor packages for a branch | yes (package files) |
| `orchkit measure` | transcript token counts | no |
| `orchkit procs` | `keep`, `list`, `drop`: patterns of long-lived processes the sweep must not report, in `<state_dir>/keep.txt` (a worktree uses the main checkout's file) | yes (keep, drop) |
| `orchkit agent` | `finished <role> <path> [--since ISO] [--base REF]`: did an implementer, reviewer, researcher or orchestrator end its cycle with its work in place (exit 0 finished, 1 not, 64 usage) | no |
| `orchkit warn` | `sent <key> --step N --to NAME`, `post <key> --step N` (writes the relay into the owner's inbox socket and records `sent --via socket` before it sends; refused, with nothing recorded, unless the live census record names a prompting permission mode, `default` or `acceptEdits`, so a bypass or unknown mode stays with the controller relay; owner gone, errno 2 or 111, is recorded without a retry and the ladder moves to step 2), `ack <key> --outcome owned\|not-mine\|denied`, `list [--json]`: the relay record. The sweep prints `RELAY` lines and `OPERATOR` lines; the controller sends each relay with `SendMessage` to the named session, then runs `warn sent`, every message starts `ORCHKIT: [finding <key>]` (the ledger key, so a recipient can confirm it in `~/.local/state/orchkit/findings.jsonl` and ignore one it cannot find), and the owner's `ORCHKIT-ACK <key> <outcome>` reply is recorded with `warn ack` (the toolkit never signals a process; the only message it sends itself is a `warn post`) | yes |
| `orchkit ledger` | `routes [SOURCES...] [--out FILE]`, `opus LEDGER [--allowance N]` (counts ledger lines `opus: <seat> <free text>`, prints `opus: used <n> of <allowance>`; the allowance is `[approvals] opus_root_cause` unless `--allowance` is given; exit 0 while used < allowance, 1 at or past it or when the allowance is `"ask"` ("allowance not set; ask"), 64 for a bad `--allowance`, 2 for an unreadable ledger or config or an `opus:` line with no seat), `rereview LEDGER [--task T<n>]`: LEDGER is required (no default); exit 1 and one `FLAG` line per task whose last ledgered fix round has no later `T<n>: re-review: approve` line or no `risky=yes\|no` label, or whose re-review row `T<n>: re-review: <verdict>; class: same\|similar\|new` has class same, similar or an empty or unknown value with no `T<n>: root-cause: <text>` line before the task's next fix round, or is the consecutive `class: new` round after `[approvals] new_class_cap` (default 2: the third; an unreadable config is exit 2); a non-approve row with no `class:` key on a risky or load-bearing task counts as similar (`unclassified`), an approve row's class is ignored; a hedged class or two disagreeing `class:` values count as similar; a row starting `re-review` with no colon is flagged `unparsed re-review row` on a risky task or when it has a `class:`; `rereview` also prints one `WARN hand-written` line per fix-round or re-review ledger line not in the shape `orchkit ledger note` writes (telemetry, exit unchanged), and without `--task` one `WARN hand-written ledger line <n> (no task id)` per non-heading line that reads as a fix round or re-review but has no task id and is not a `Ruling:`, `Routing:`, `Gate:`, `opus:`, `Controller:` or `Hand off:` line; `--task` not `T<n>` is 64, a task with no ledger line or a file with no task line is 2. Known limit: `re review:`, `second re-review:` and `class :` are not read, so on a `risky=no` task they evade the check (by design: the shapes are exact). `note LEDGER --task T<n> --event fix-round\|re-review\|merged\|ready\|note [--text TEXT] [--class same\|similar\|new] [--timeline PATH [--seat SEAT] [--agent ID]]` appends one line in the shape `rereview` reads (`T<n>: fix round[: text]`, `T<n>: re-review: <verdict>[; class: <c>]`, `T<n>: merged\|ready[: text]`, `T<n>: note: text`); `re-review` and `note` need `--text`, `--class` only goes with `re-review`, a one-line text (any Unicode line break counts; a text that starts with `-` is given as `--text=VALUE`), and a non-fix event's text that would read as a fix round is refused (all 64); an unreadable or unwritable ledger is 2. `--timeline PATH` appends one tab-separated row in the pilot's columns `iso_time, event, task, seat, agent_id` (local time with offset, the `--event` name, the task, `--seat` and `--agent`, empty when not given; a header row first when the file is new or empty) in the same call; `--seat` and `--agent` without it, or with a tab or line break, are 64. Without `--timeline` it writes only the ledger line. A failed ledger write writes no row; a failed row (exit 2) takes its ledger line back, so neither or both land. Order matters on the controller's side: write a `fix-round` line before its dispatch or joined with `;`, never after `&&` on a command that can fail. Any project: it reads only the ledger text; `first-review <base>..<head> [--allowance N] [--risky]` (`--risky`: the batch holds a plan with a risky task, so the allowance-0 reviewer is high, documents-only excepted): the seat for a merge batch's first review, `supespec:auditor-opus`, or `supespec:reviewer-sonnet` at medium effort when the range only changes documents or the Opus allowance is 0 (`[approvals] opus_root_cause` unless `--allowance` is given; `reference/review-protocol.md`; 64 for a bad `--allowance`, exit 2 for a range git cannot read or a config it cannot read); `reviews PATH... [--split YYYY-MM-DD]`: findings per first review (blocking and minor, from the `Kind: review` and `Counts:` header lines of the reports under the paths; re-check reports counted apart by file name; `--split` by file modification time); `summary [--ledger PATH]`: one line per task (risky, fix rounds, re-review, state) plus totals, a warning for lines that name a task in no known shape, exit 1 when a task is flagged; `rulings [--ledger PATH]`: every `Ruling:` or `Ruling (topic):` line as `L<line>: <text>` plus a count, exit 0; `rereview` counts only a line shaped `T<n>: fix round <k>` (what `ledger note --event fix-round` writes) as a fix round, accepts task ids with a lowercase letter such as `T8b`, and warns on prose that says "fix round" for a risky task | yes (note, routes --out) |
| `orchkit pins` | `pins PLAN [--root DIR]`: per task, tracked test files that mention a `Modify:` stem but are not in its Pins or Files, as `WARN Task <id>: tests mention <stem> but are not in Pins or Files: <path>, ... (+<k> more)`; at most 5 paths (a test-named or `test`/`tests`/`__tests__` path before one under only `spec`/`specs`, each group in string order) and a count; stems under 4 characters are skipped; with several stems the one with most unlisted tests is named; the search is the `Pin search:` regex (`{stem}` placeholder) in `.supespec/project-rules.md`, else the word; files over 1 MB are skipped; a `Gate tests:` line in the rules is printed last as `GATE TESTS: <tests>`. Exit 0 for a readable plan, 2 for an unreadable plan or a `--root` that is not a git work tree, 64 usage | no |
| `orchkit progress` | `init`, `adopt`, `refresh`, `check`, `next`, `show`, `doing`, `claims`, `used`, `done`, `wait`, `add`, `land`, `overview`, `split` (the split layout, which `init` now starts, is described under [Progress: the split layout](#progress-the-split-layout); what follows about `adopt`, the zones and the numbered rules is the legacy single page) for the project's `progress.md` page (the file named by `[progress] page`, in the tree the command runs in; not the per-run SDD `progress.md` under `.superpowers/sdd/`, which is a different file). `init` creates the page from the template and never overwrites it (exit 1, `exists`); a project with a tracked `.supespec/progress-declined` file has declined the page, and every verb prints one `opted out` line and exits 0. `adopt` creates the page when it is missing and adds one row, marked `⬜ unclassified`, for every plan file and spec folder not yet covered (listing each as `added <kind> <path>`), and changes nothing when re-run. `refresh` rewrites only the generated zones from the plan files, spec folders, git and every worktree's STATE.md; `refresh --finishing` also writes `merging (tip <sha>)` for the plan of the STATE.md in this worktree (the one matching the branch, else the newest `Updated:`; exit 2 naming the candidates when still ambiguous). `check` never writes: it judges the page against the design's rules, exit 0 fine, 1 problems (each line names its rule), 2 broken input (no page, not a repository, no commit, a branch of record that does not resolve, a conflict marker outside the zones), 64 usage; `check --strict` also fails each unclassified row. `[progress] plans` lists `docs/superpowers/plans/*.md` and the bridge's `specs/*/*-sdd-plan.md` by default.  `refresh --finishing` also writes the plan's rulings file (`Ruling:` lines of the SDD ledger) and appends a Carry-over row for each deferred finding; `check` rule 13, `deferrals-have-carry-rows`, fails when the committed rulings file names a deferral with no Carry-over row (check rules 12 to 13). The page is the one unified, sequenced log to 100%: every plan, spec, task and operator requirement is a row or claimed by one, in one order; handoffs point to it and never hold open items. `check` rule 14, `one-progress-page`, fails when another git-tracked file has the page's name (`templates/` folders, `docs/research/*/ledgers/` and the globs in `[progress] other_pages` aside). No network, except the split layout's writers (below) | yes (init, adopt, refresh, doing, done, wait, add, land, overview; every verb that exits 0, `used` and `unnamed` excepted, logs its run; `unnamed` asks `gh`) |
| `orchkit slot`, `orchkit merge-lock` | `acquire` (slot: `--gb N` reserves RAM), `renew`, `release`, and `slot status [NAME]` (live claims, `MemTotal`, headroom, reserved and unreserved use, GB free to admit; read-only), `slot run NAME --gb N [--max M] [--timeout S] [--wait-s W] [--owner T] -- CMD...` (acquire, run, always release; exit is the command's, 124 stopped for no progress, 127 cannot start, 1 not admitted; `--timeout` is no total limit, the run is stopped only after S seconds with no new output and no CPU use): a suite-run slot (`slot NAME [--max N]`) and the per-project merge lock, held by an owner token with a lease (see below) | yes |
| `orchkit finding` | `show`, `next`: check a finding id from an ORCHKIT message in the findings ledger before acting | yes (next) |
| `orchkit wait` | `wait <report-path> [--timeout S]`: block until a report validates; exit 0 valid, 1 invalid, 124 timeout | no |
| `orchkit wait-pid` | `wait-pid PID [--timeout S]`: block until the process is gone (a zombie counts as gone); exit 0 gone, 124 timeout, 64 bad PID or timeout; the timeout (default `wait_cap_seconds`) is capped at the global `--budget-s` (160 s by default, longer than the Bash tool's 120 s default timeout: pass the Bash `timeout` yourself or keep `--timeout` under 120) | no |
| `orchkit waves` | file-disjoint task waves from a plan's Files blocks (`--post BASE..HEAD --map Tn=sha` checks landed diffs) | no |
| `orchkit suite` | `suite [--base REF] [--flakes FILE] [--timeout S] [--solo-timeout S] -- CMD...`: run a pytest command once, re-run each failed node alone (`FLAKE` when it passes alone), re-run the nodes that still fail on the merge base with `[project] integration_branch` (or `--base`) in a temporary detached worktree (`PRE-EXISTING` when red there too, `NEW` when green), print one `<CLASS> <node>` line per node and `suite: N failed first run, F flake, P pre-existing, K new`. Exit 1 only when a NEW exists, 2 when the run cannot be read (a first-run pytest exit other than 0 or 1, which covers collection errors, interrupts, internal and usage errors and "no tests" (exit 5); a first run that printed pytest's `stopping after` line; a head solo run that exits other than 0 or 1, so the node was never measured; a run stopped for making no progress; no pytest summary), 64 when CMD holds no pytest invocation or stops early (`-x`, `--exitfirst`, `--maxfail`, `--sw`, `--stepwise`, `--stepwise-skip`: suite needs the whole run). `PRE-EXISTING` needs the base run's own `FAILED`/`ERROR` line for the node; any other base outcome (pass, node absent, command not found, no progress) is `NEW` with the reason. No run has a total time limit: a slow run that is still working ends with its own result. `--timeout` and `--solo-timeout` say how long a run may go with no new output and no CPU use (less than 2% of one core, over its whole process tree) before it is stopped, with `TERM` and then `KILL` after 60 s. The solo command keeps CMD's options after the pytest invocation (not its targets or xdist options), and passes `-n 0` when the CMD's own `pytest --help` lists `--numprocesses` (else `-p no:xdist`). The base run gets `PYTHONPATH` entries under the repo rewritten to the base worktree, and carries a canary plugin (`PYTEST_PLUGINS`). At session end the canary records every module file, `sys.path` entry, `PATH` entry, pytest config file and `direct_url.json` install source inside any worktree of the repository but outside the base worktree, its `.scratch/` and the interpreter's prefix. `PRE-EXISTING` needs the node's own failure line in a run the canary saw clean. A leak gives `NEW (base run imported head code: <what>)`, and a run the canary never saw (an env-cleaning wrapper, `python -I`) gives `NEW (base run not observed: ...)`. So an editable or local install of the project makes every still-failing node NEW. Limit: code a test reaches only in a child process, through a channel other than `PATH` or `PYTHONPATH` (another environment variable, a hard-coded path), is not seen. Every tree's `.scratch/` is exempt from the canary check, so a head worktree nested under a tree's `.scratch/`, or a package installed from a `.scratch/` source, is not detected. A pytest older than 6.1 has no `inipath`, so its run reads `NEW (base run imported head code: config not checked)`. FLAKE means only "passes alone": a failure caused by test order, including order a head change created, is FLAKE. With the base equal to HEAD and uncommitted changes, exit 2. SIGTERM, SIGINT and SIGHUP stop the child's process group, remove the base worktree and exit 128+signal. Over the `disk_budget` limit the base run is skipped and the nodes print `NEW (base not checked: disk budget)`. When the run cannot be read (exit 2), stderr also carries the run's own counts (`suite: counts seen: N passed, M failed (<runner>)`) and its first error block, read by the runner profiles (else `[red_run] pattern`, else a bounded tail); a run killed by a signal (memory cap) says `BROKEN, killed (memory cap?)`. The solo and base re-runs stay pytest-only. `[suite]` keys: `timeout_s`, `solo_timeout_s`, `flakes`, `remote_host` (with it set and `~/.claude/tools/remote_suite.py` present, the first whole run of a clean tree goes to that test VM; re-runs and base runs stay local; if the VM gives no result, the run happens here and stderr says why) | yes (temporary base worktree under .scratch/, always removed) |
| `orchkit spend` | `spend <transcript.jsonl> [--since ISO] [--json]`: token totals per model and a total (tokens only, no dollars); notes when `[approvals] budget_usd` is set | no |
| `orchkit new` | `new <type> <topic words...> [--item ID] [--folder TOPIC] [--root DIR] [--dry-run]`: create a document where `layout.toml` puts it, from its template, and print its path alone on stdout (`--folder`: an existing research topic folder). `spec` and `constitution` are refused (64): Spec Kit creates them. Exit 0 created, 1 the path exists or leads outside the root (nothing changed), 2 broken table or git, 64 usage | yes (the new file) |
| `orchkit layout` | `layout check [--all] [--root DIR]`: one line per file outside its place or misnamed; judges files new since the merge base with the integration branch, staged and untracked ones (every tracked file with `--all` or `migrated`); `--root` uses that tree's own settings; exit 0 clean, 1 problems, 2 git or table or no integration branch to compare with, 64 usage. `layout migrate [--apply [--commit]] [--map FILE] [--json] [--root DIR]`: move documents to their places and fix links; a dry run unless `--apply` (clean whole clone, a branch of its own: not the integration branch, `origin/HEAD`'s, or without `integration_branch` `main`, `master` or `trunk`; settings in `.supespec/orchkit.toml`), which sets `migrated`; a folder that code reads as data stays, with the file and line, and goes to `keep` (file by file in a current place), and what code may read but no rule can prove is listed under check by hand; `--commit` makes two commits, `--map` rows are `old<TAB>new` or `old<TAB>keep`; exit 0 done, 1 failed and undone, 2 broken or not restored (the command to run is printed), 64 usage. `layout map`: print the table as TSV. `[layout]` settings: `migrated` (false), and `keep` (files left where they are, never judged; an entry ending `/` is a whole folder) | yes (`migrate --apply`) |
| `orchkit links` | `links table [FILE...]`, `links stamp FILE...\|--all\|--templates`, `links check FILE...`: links to project documents that open the file, VS Code and docport (a separate document server, not part of this repository); a stamped block holds links only with `stamp_links = true`; settings and link forms in `../reference/doc-links.md`; exit 0 ok, 1 a file refused or a check failed, 2 broken settings or an exposed link, 64 usage | yes (`stamp` writes the files) |

### Sweep checks

| check | what it reports |
|---|---|
| `disk_budget` | report-only: a `[sweep] budget_paths` entry over `scratch_budget_gb` (5), all of them over `repo_budget_gb` (15; 0 disables either), measured at most every `disk_check_min` (60) minutes (again when a key changed); stops at 30 s or when the sweep budget runs low and names the paths it did not finish (`unmeasured`) |
| `vendored` (label "vendored copy") | report-only: a stray copy of the package named `orchkit` (a dir `orchkit` holding `cli.py`, `__init__.py` and `__main__.py`, or any `tools/orchkit`) among the tracked files of the repo and all its worktrees and in `.scratch/` to depth 4; the plugin's own package is exempt; rescans at most every `sweep.disk_check_min` minutes. Finding: `<path> copy of orchkit; delete it and call orchkit`; `+partial` when the budget ran out |
| `layout` | each line of `orchkit layout check`; `BROKEN` when git or the table fails |
| `trailers` (label "task trailer") | report-only: each non-merge commit in `<integration ref>..HEAD` with no `Task:` trailer, key = short sha; silent on the integration branch |
| `outside_root` (label "outside root") | report-only: files owned by the current uid under `$TMPDIR` (else `/tmp`), two levels deep, newer than the sweep's first run, skipping `/tmp/claude-<uid>/` and `paths.allow_outside` globs; lists the 20 oldest entries, then `more than 20 files` when there are more; a project root under `$TMPDIR` is not walked |
| `objective-hand-tick` (`orchkit progress check`, strict-only rule) | a ticked objective with no plan link and no `unplanned since` warns `objective "<name>": ticked by hand with no plan`; under `--strict` it is a problem with rule `objective-hand-tick` |

Config keys: `[red_run] pattern` (string, unset by default): a regex the output of a runner no built-in profile (pytest, go, cargo, jest, vitest, bats) reads must match; unset means the built-in profiles only; a bad regex is a config error naming the key; the file read is the main worktree's, and the pattern never accepts a build, load or setup error. `[paths] allow_outside` (list of strings, default `[]`): globs of paths a handoff may name outside the repository root; `[]` allows none, and a glob is matched against the real path, not resolved against the config directory.

Config key `[checkpoint] min_saving_pct` (number above 0, default 10): the percent a planned checkpoint must save for the handoff's standing `Checkpoint:` line; the line never blocks a task.

Global flags: `--budget-s SECONDS` (default 160, at most 170) and `--config FILE`. Exit codes: 0 nothing to report, 1 something to report, 2 broken, 64 usage.

**Which copy is answering.** A session keeps the `orchkit` whose `bin/` is on its `PATH`, so it can stay on an old copy after an update. `orchkit --version` prints the running version. When that is lower than the version in `<CLAUDE_CONFIG_DIR or ~/.claude>/plugins/installed_plugins.json`, every command also prints one line on stderr: `orchkit: this session runs <running>, <installed> is installed; run /reload-plugins or start a new session`. Stdout and exit codes do not change, and a missing or unreadable file means no line. An unknown `progress` verb names the running version. Copies released before this check say nothing.

## Progress: the split layout

A page is split layout when its `## Sequence to 100%` section holds a table headed exactly `ID | Plan | Needs | Touches | State | Tasks | Proof`. Any other page is legacy and keeps the behaviour in the `orchkit progress` row above.

| file | holds | changed |
|---|---|---|
| `progress.md` (`[progress] page`) | one row per unfinished plan, no tasks, 16 KB at most | on the integration branch, by the tool |
| `docs/superpowers/plans/*.md` (`plan_dir`) | a header (`type`, `date`, `item`, `status`), the requirement, the task table `ID \| Task \| Done when \| Needs \| State \| Proof` and a `### Task N` section each; 15 tasks and 40 KB at most | by the plan's own branch; `small-changes.md` (ID `S`) on the integration branch |
| `docs/progress-done.md` (`done_page`) | one row per finished plan | on the integration branch |
| `roadmap.md` (`overview`) | generated, for people; deny Claude `Read` of it | on the integration branch |

The requirement holds one line per thing said: `> U1: "<words the user typed>" (<where>, <date>)` and `> P1: "<text Claude wrote>" (Claude, <date>)`. `doing` and `next <plan ID>` refuse a plan whose open tasks have not all passed `scope`, a task added or renamed later included. `S` and plans with no `U` line (older than 0.24.0) are not checked.

States are `open`, `waiting you`, `waiting <ID>`, `done <date>` and `dropped <date> <why>` (in the current layout: `build`, `land`, `blocked <ID>, <ID>` (all must be done), `yours`, `later`, `done`, `dropped`). `doing <branch>` is a live claim: commands show it, no file ever holds it.

| verb | what it does |
|---|---|
| `next --plan [--limit N] [--json]` | the next plans with a task to start (not `(Later)`, its Needs met), whose Needs are done and that no other session holds, in index order (3; `--limit 0` for all). With none it exits 1 and counts what is still open: `progress: nothing to start: 1 task waits on you, 1 plan held as Later (R2), 1 plan held by another session, 1 task can never start (see check), 1 task waits for other work` (only the parts that apply). `progress: nothing open` means no task is open or waiting. A plan that is not ready is listed with `not ready: <what is missing>` ([Ready plans](#ready-plans)); a parked page prints its `**Parked` line and offers nothing |
| `next <plan ID>` | the next such task of one plan; no Later task while a Core task is unfinished ([Core before Later](#core-before-later)) |
| `show <ID>` | one plan's requirement and task table, or one task's section |
| `doing [--release] <ID>` | claim a plan (for `S`, one task) and print it; a `waiting` row opens again |
| `claims [--json]` | the live claims |
| `overlap --json` | whether the paths on stdin meet a plan another session holds (contract below) |
| `used --session ID [--since EPOCH]` | whether that session ran a progress verb |
| `done <task ID> --proof "<sha>; <check>"` | tick a task; an `R` plan is written into this worktree and left uncommitted, `S` is committed |
| `wait <task ID> (--question Q --pick P --reason R --tried T \| --on ID)` | mark a task as waiting; on the user, only with a reason that holds ([A wait on the user](#a-wait-on-the-user)) |
| `add (--title T --requirement W --task "t :: done when"... \| --plan FILE \| --small "t :: done when")` | a new plan file and its row, from any branch (`--plan` takes a writing-plans file; also `--needs`, `--touches`, `--requirement-id`). `--requirement` is what the user typed and becomes `U1`, `U2`...; `--proposal` is what a Claude session wrote (a spec, an order, a review) and becomes `P1`, `P2`...; both can be repeated. `--title` and `--plan` refuse a title like an open or finished plan's (2 shared words of 4+ letters, half of the shorter title) and list those; add it there, or repeat with `--new`. A `--requirement-id` of the same number (`R7b` beside `R7a`) passes |
| `fill <plan ID> --touches <paths> --sections FILE [--push]` | write what a plan lacks to be ready ([Ready plans](#ready-plans)): FILE holds every `### Task N` section of the plan, which replace the old ones, and the paths go in the row's Touches, committed on the integration branch as `add` does. A section count, number or title that differs from the task table, or text outside the sections, is refused; so is a claimed plan. The task table is never changed |
| `scope <plan ID> [--record FILE [--keep "<task> <U line> <words>"]... [--anyway]]` | the scope check: prints a prompt with the requirement and the task titles for one fresh reader, then applies its saved answer to the plan in this worktree. A task the user's words don't need is dropped with the reason; a folded one hands its check to the task it belongs to; one that a kept task needs stays. `--keep` overrules the reader with at least 3 words from that U line. An answer that sets aside more than half of the tasks is refused without `--anyway`: a missing U line looks the same |
| `land <plan ID> (--merge SHA --proof CHECK [--done <task>=<proof>]... \| --dropped WHY)`, `land S` | close a plan in one commit; `land S` moves its finished tasks at 15 |
| `overview` | rebuild the counts and the roadmap (integration branch only) |
| `unnamed` | work no row names, and tasks a merged commit names that are still open; writes nothing ([Work no row names](#work-no-row-names-progress-unnamed)) |

**One source** (`progress sync`). The branch of record is `[project] integration_branch`. After `add`, `order` and `land`, and on `orchkit progress sync`, the page, the overview, the finished-plans page and the plan files get the record's version in every worktree (one commit of those paths alone, `progress: sync pages from <sha>`) and, only when the command has `--push` (`sync [--push]`), on origin's default branch (without it nothing is pushed and a line says what was not; with it, a push of commits that hold only pages and handoffs, or one such commit on top of another default branch; never forced, a refusal is printed; nothing is pushed past a `pre-push` hook). Sync runs no hook of the repo and sets no uncommitted file aside. The record is the local branch or origin's, whichever holds the other; when they diverged, nothing is copied or pushed and `--merge` refuses. Left, each with a line: a worktree with uncommitted changes in a page to be written, a page the branch changed itself, a worktree that is mid-merge or mid-rebase, detached, locked, behind its own upstream or holding an `index.lock`, and a checkout of origin's default branch that is not level with it. A branch's own plan file is never touched. A killed sync can leave a worktree with the record's pages uncommitted and an `index.lock` that names the sync: remove the lock, then commit or restore the pages. `cleanup` and the unmerged-branch readers do not count sync commits. Merge check: `progress sync --check <branch>` (also run by `super ready`) refuses a build branch that changed a shared page other than its own plan file, unless that version is the record's current one or one it has had since the branch was cut. Merge build branches, and the record into them, with `progress sync --merge <rev>`: it gives each page copy its newest version. A plain `git merge` or a pull request merged on the server can still conflict, or bring back a line the record has since reverted, when the branch holds a copy older than the record; a branch and the record that both changed one plan file can conflict either way. `done`, `wait` and hand commits of pages do not sync by themselves.

`add`, `land`, `overview` and the index or `S` changes of `done`, `wait` and `doing` commit on the integration branch from a temporary worktree, under the merge lock, after fetching it from `origin` when there is one. Nothing is pushed without `--push` (not taken by `doing`), never with force, and `--push` is refused when it would publish other commits of the branch that `origin` lacks. Here `refresh` only recounts and rebuilds the overview (`refresh --finishing` only writes the rulings file of this worktree's plan), and `check` judges these tables, sizes, ticks, headers and what a plan branch edited. It also compares the task states of the integration branch with that branch's commits (`progress:` commits, reverted commits and reverts, and commits touching only the page, the plans, the specs, `docs/handoffs/`, the finished-plans page or the overview, do not count): an open or waiting task that a commit names is warned about (`merged-not-ticked`, never a failure), with the `done` command, unless this tree's plan already has it done; nothing is ticked for you. It warns on a done task whose proof commit is not merged and that no merged commit names (`tick-not-merged`), and, on a branch holding a claim, on a code commit that names no task of the claimed plan (`commit-without-id`). On such a branch it fails when a commit names a claimed plan's task, or `S.<n>`, that is still open (`task-not-ticked`): tick it, `wait` it, or write `(part of X.n)` in the subject for work that goes on.

### A wait on the user

The user is asked only for what they alone can do. `wait` with `--question` needs `--reason` and `--tried`. Without both, or with another reason, it exits 64 and writes nothing: take the step yourself, or hand it to a session that can. `--on` waits on a plan or task and takes neither. No reason loosens a permission guard: a denied call is reported as denied.

| `--reason` | holds when |
|---|---|
| `sign-in` | a personal sign-in or passkey |
| `password` | a password only the user holds |
| `payment` | a payment |
| `signature` | a signature, or terms to accept |
| `physical` | something physical |
| `approval` | a yes still owed for deleting, spending, publishing or changing access |

The line under the task's heading (`### R5.1`; `### Task N` in older files), which Super-doctrine's end-of-turn check reads, names the fields `Pick:`, `Reason:` and `Tried:`:

```
Waiting on you: <question> Pick: <pick> Reason: <reason>. Tried: <what was tried>
```

Tried text with no letter or digit counts as none. `check` warns (`wait-without-reason`, never a failure) about each task in `waiting you` whose line has no such reason or no tried text, one written before this rule or by `progress split` included.

### Ready plans

The foreman starts a plan fresh only when a session can finish it unattended. A plan is **ready** when it has a task that can start, its row has `Touches`, and each open task without `(Later)` has a line `Check:` in its `### Task N` section: a command in backticks, or `look:` with what to see and where. `Done when` alone is not enough, and a fenced line does not count. A plan with no task table has no such task, so `Touches` alone makes it ready. A plan already begun (a restart or a continued session) is not asked again.

```
Check: `scripts/t tests/test_restore.py` exits 0
Check: look: the Restore button on the Settings page
```

With fewer than three ready plans and one that is not, the foreman starts one job (`templates/ready.md`, Sonnet medium, at most one per project). It counts at the start gate, not toward `max_plans`, takes the claims of the plans it fills, reads only them and the code they name, changes no code and writes with `progress fill`; a plan it cannot fill gets `progress wait`. The same tasks are never given to a second job: a task added later is.

A page with a line starting `**Parked` or `> **Parked` above its first `##` heading is **parked**: `next --plan` prints that line and offers nothing, and the foreman prints `PARKED <project> <line>` once and starts no session there. Runs already going are left alone.

### Core before Later

A task is Later when its Task cell ends with `(Later)`, in any case (in a plan file, end the `### Task N: <name> (Later)` heading so); every other task is Core. `check` warns (`later-mark`) about a task that says later in brackets elsewhere in the cell. While a plan has a Core task that is not `done` or `dropped`, one waiting on the user included:

- `doing`, `show` and `done` refuse a Later task and name the open Core tasks; an `S` task already claimed by this session, or by one that ended, stays workable (in an `R` plan a newly added Core task comes first). `doing` and `show` of a whole plan list the held tasks. An `R` plan is claimed whole, so take each of its tasks from `next <plan ID>`.
- `next <plan ID>` offers no Later task, and a plan whose only movable tasks are Later turns `waiting you` or `waiting <ID>` with its Core task.

A Later task that an unfinished Core task needs or waits on, itself or through another, may start: held back, neither could. The scope check keeps a marked task its reader answers `later` for.

Across plans, a plan with no Core task at all (a split `Deferred` section becomes one) is never offered by `next --plan` and the foreman starts no new run of it, also when another plan needs it; drop the `(Later)` mark to have it offered. While another plan has a Core task that is not `done` or `dropped`, one waiting on the user included, the free plan an overlap warning names leaves it out too, and `next <plan ID>` says which plans hold it; a plan that such a Core plan needs or waits on is not held that way. `doing`, `show` and `done` of one of its tasks are not refused.

A **parked** plan (tasks left, every one `(Later)`) stays parked until you take the mark off. When unfinished work of another plan needs or waits on it, `check` warns (`parked-need`) and the foreman prints one `HELD` line: `R2 waits for R1, which is parked: unpark it or drop the need`. Neither is said while a session holds the parked plan. A parked plan does not keep the foreman from starting the standing plan `S`.

`add` refuses a new plan with no Core task (also one made with `--from`), and a `--from` that would free a Later task left behind, and `check` warns (`no-core-task`) about an unfinished plan with none; the standing plan `S` is not listed.

### Moving a legacy page: `progress split`

```
orchkit progress split [--dry-run] [--section "Title=open|waiting|archive"]... [--fix] [--leftovers PATH] [--map PATH] [--names TSV] [--plan-map TSV] [--states TSV]
```

It builds the split layout from a legacy `[progress] page` in the current worktree, so no session has to read the big page. It never commits or pushes and reads no other repo.

It writes the current layout: the index columns `Plan | Needs | Touches | State | Built | Done`, task tables with `Check` and `State`, a `## Objective` in each plan file, and what the old page said about a task under `### <task ID>` in `## Notes`; a Task cell holds a short name (60 characters at most), and a longer title stands whole under that heading.

**Which plan a row goes into.** A packet table on the page (a `Closes` column) groups the rows it closes; the other rows go by ID stem, else by heading. Without one, the unfinished rows of each section are one plan, named after it (cut at a word, 40 characters); a parked row that unfinished work needs goes to `Later work that other work needs`. An order of work (waves, depth of needs) is never a plan: a task is `blocked` on the tasks it needs, and plan A needs plan B only when all of A waits for all of B.

**Finished rows** are in plans of their own, which go straight to `docs/progress-done.md`, so `land` never meets them. With a packet table only a done row whose proof `land` would refuse leaves its packet. A ticked item of a carry-over list goes there too.

**State words.** An unfinished row is `build`; `land` when its State, `Proof` or `Evidence` cell says the work is built and only a check is owed (`merged`, `built`, `queued`, `deployed`, `not proven live`, `check owed`, `unproven`) and nothing says work is left (`partly`, `not built`, `still red`, `first pass`, ...); `blocked <ID>[, <ID>]` until every task it needs is done; `yours` when it waits on the user; `later` when parked or deferred. A `yours` task takes its question from the bold item name, with the `Pick:` of the page's `User-only steps` list.

**`--names TSV`** (key, name, then optionally objective, needs, touches; tab-separated) renames a plan; the key is its old section or plan ID. A key that names nothing refuses the split.

**`--plan-map TSV`** (kind, old ID, plan ID, state, reason) replaces the grouping above with one decided elsewhere. `P01` is written `R1`; `-` is no plan. The old ID of a `task` line is the row name. Every row of the page needs a line unless it is parked. `kept` takes the state the rules above give (a finished one is `land`); `merged` makes no task: the row its reason begins with gets its text and check in its notes; `done`, `dropped` and `later` are written so; a `kept` or `later` line with no row on the page is added. The work no plan has goes to `Deferred until after the objectives`; done and dropped rows go to `Done before the move`; a plan of the map over the limit is cut into `R13a`, `R13b`, while the deferred and the finished work stay one bundle each, whatever their number. The finished bundle is marked `moved` on the done page: it is not counted as a done plan or listed as landed. `--names` is keyed by plan ID, and its needs and touches go into the index; a task need that contradicts the plans' needs is left out and reported. Needs that name no task stay in the notes and refuse nothing. A `plan-file` line `superseded` or `merged` sets `status: superseded` in that file's header, only where the header already has `type`, `date` and `item`. No old plan file gets an index row or is deleted.

**`--states TSV`** (title, state `build|land|later|yours|done`, evidence; `#` comments) sets the state of the one task with that bold title and writes the evidence in its notes; a title that names no task, or two, refuses the split. A task the old page's `User-only steps` prose says is `deferred by a pick` is written `later`. An old plan file with front matter gets the `type`, `date`, `item` and `status` lines it lacks.

Each source line of the old page is checked, before the build and against what is written for it. The split exits 1 with nothing written and names every line and cell to edit first, so one edit of the page can answer them all.

A `State` cell is accepted only when the whole cell is one of these forms (any case; the state may be in `**`):

| state | accepted cell |
|---|---|
| done | `done`, or a check mark with or without `done`; then an optional date, bare or in `()`; then optional evidence after a space, `:`, `;`, `,` or `.` |
| dropped | `dropped`, optional date (the reason goes in a `Why`, `Reason` or `Ruling` column) |
| waiting | `waiting`, `waiting on user` (or `you`, `operator`), `waiting you`, `blocked`, `user`, `user: U4`, a raised hand; optional date; optional `(deferred DATE)` |
| open (written `build`, `land`, `blocked` or `later`, above) | `open`, `todo`, `no`, `unproven`, `partly`, `parked`, `running`, `merged`; optional date |

Evidence is only references (a code span, a file name, `::test`, `test_name`, a commit, a run ID, `PR 4`, a date), the words that lead to one (`ran`, `see`, `run`, `record`, `suite at`, `passed in full gate run`) and good results (`rc=0`, `exit 0`, `12 passed, 3 skipped`, `0 fail`, `9/9`, `same run`). Any other word refuses: move it to a proof, reason or check column, whose words are carried verbatim and not judged.

A done or dropped row takes the date beside its state, else its date column, else the one date of its proof (dropped: of its reason) outside code spans and file names. With none, or several, it takes the day of the split and a `note:` names the row.

It also refuses:

- in a table with an ID column and no `State` column: it is all done (with a `Proof` column) or all dropped only when its heading, or a line above it, is wholly `Done`, `Done, with proof:` or `Dropped` (the last colon optional; the line may be in `**`). Any other heading or line above it with done or date wording or the word open refuses, and so does another line above it beside a stated one.
- done or date wording in a heading, label or other line of `Waiting on you`, `Carry-over`, `Deferred` or `Steps only you can do` (a section given the role `archive` is not checked; except the old template's own `*Open tasks left behind ... or you drop it.*` line, exactly as shipped), or in a row or list item there: a check mark, struck-out words, a ticked box inside an item, a date outside a `Date` column, or the words done, dropped, completed, finished, outside code spans and file names. A `State` or `Status` cell there follows the table above and may not be done or dropped. Other wording (`closed last week`) is not recognised and stays open, word for word. A ticked item becomes a done task, dated the day of the split, except in a waiting or `Deferred` section: there it stays in the archive, since nothing proves it.
- text in a column it does not know. `Evidence` is read as proof, `Item` or `Task` beside an ID column as the text, `#` as the ID of a table with only `Item`, `Now -> target` is kept with the check, and `Source` is kept only in the archive (a `note:` says so).
- a proof that would be kept only in the archive: a `Source` cell that reads like a result, or a filled `Proof` or `Evidence` cell of a table that is not moved.
- a cell under no column, or with an unpaired backtick (a `|` cut it; write it as `\|`).
- a date column that holds no date, or another date than the state.

**Box lists.** An unticked `- [ ]` line outside a code fence must be in a task. No open box is left only in the archive: the split exits 1, names each section with its count and line numbers, and writes nothing. That covers a box in a quote, an empty box and another mark such as `[~]`. The list items of `Waiting on you`, `Carry-over`, `Deferred` and `Steps only you can do` are tasks already. Under any other heading a box list is a task only when the heading is given a role:

- `--section "Title=open"` or `--section "Title=waiting"`, repeatable. The title is the heading text, in any case. The role covers the headings below it, but for those given a role of their own.
- each unticked box under it, with its wrapped lines, is one task (`Done when`: `done as written`); a nested box is its own task; each heading's items make one plan. `waiting` tasks wait on the user, so `next` and the foreman offer none of them.
- ticked boxes make no task: they stay in the archive and are listed there.
- a title that is no heading of the page is refused, and so is `open` or `waiting` for one of the four sections above.

**`--section "Title=archive"`** is only for those four sections: for one that repeats work the plans already hold. Its items become no tasks and stay in the archive; the report gives their count and line numbers, and one open task per section lists them with their line numbers, to compare them with the plans. Lines of plain text in the section are named and listed the same way, also when the section has no items. Rows with an ID and a `State` column are tasks wherever they stand.

A plain (unboxed) list outside those four sections is kept in the archive only, and reported.

**Three kinds of row are marked**, with `--fix` or without. The old words stay, and the report counts what each rule changed (`rows changed by rule:`).

| row | written as |
|---|---|
| parked, deferred or out of scope: the `State` cell begins with `parked`, `deferred` or `out of scope` (or says `(deferred DATE)`), the text or item begins with such a word as a mark (`Parked: ...`; "Deferred findings fixed" is not one), it stands under such a heading, or it is in the `Deferred` section | `later`, and the task name ends with `(Later)`, also when unfinished work needs the row: that work waits, and the report names both lines (with `--fix` the need refuses the write) |
| the `Kind` cell is `user`, or a cell or item holds the mark `kind: user` in brackets or on a line of its own (prose that names it is not one) | `waiting you` |
| the `State` cell begins with `unproven` or `merged`, whatever follows | `land`, and the task name starts with `Check live: `, so that it is checked and not built again |

A `State` cell that begins with one of these words needs no other form. A ticked item of a waiting or `Deferred` section is never written as done: it stays in the archive.

Two readings to check by hand at the move: `running` becomes `open`, though a page may mean that a session is on it now; and `blocked` with more words (`blocked by A1`) becomes `waiting you`, which is right only where the page's `blocked` means blocked on the user. Where it means another row, write that row in a `Needs` column and `open` in `State`.

**Needs.** Each part of a `Needs` cell between commas is read as a whole name first, in any letter case, and only then cut at `and`, `+` or `&`. A need that names no row is kept in the task name as `(needs: ...)` and holds nothing back. A need on a dropped row is reported as `unmatched:`: that row's plan may count as done, so the need holds nothing back.

**Ticked boxes that say work is left** (`Left:`, `Left,`, `not yet` or `still`) are printed with their text as a `note:`. Nothing is refused: add what is left with `orchkit progress add`.

A plan made from a `Deferred` section has `later` tasks only, which `next` does not offer until the State is changed; see [Core before Later](#core-before-later) for when it starts.

**`--fix`** rewrites what has one sure reading and lists the rest instead of refusing on it:

- a `State` cell that starts with a state word and says more keeps that word, and the whole cell is carried unchanged to the task's notes as `State on the old page:`, never to `Proof`. `user-only`, `blocked`, `waiting` and the other words for the user wait on the user. `partly`, `running`, `todo`, `open`, `no` and `done` are open: `done` with more words is never done.
- a `Source` or other cell with no place in the layout is carried as `name: value`; the labels `Done, with proof:`, `Dropped (...)` and `Proof is ...` are read; date-only wording in a heading or label is accepted.
- every line no rule covers (`closed`, `discard`, a cell with no state word) is listed under `leftovers: N`, grouped by reason, and is in no plan. A real run with leftovers exits 1 with nothing written unless `--leftovers PATH` names a new file for the list. Read that file and move each line by hand.
- each need of an unfinished row that would not hold as written is listed under `unresolved needs: N`: it names no row (or one that is a leftover), a dropped row, or a parked row while the needing row is not parked; or the row needs itself, or rows need each other. The real run exits 1 with nothing written, `--leftovers` or not, until those `Needs` cells or rows are corrected on the page.

On a page that is split already, `split` prints `nothing to do`, writes nothing and exits 0.

1. Start a docs-only branch in a repo no other session is working in.
2. Run `orchkit progress split --dry-run`, with a `--section` for each heading whose boxes are open work and `=archive` for a section that only repeats other rows. It writes nothing to the tree and prints the report below. Refused lines that share a reason are listed under one statement of it.
3. Read the `unmatched:`, `skipped:`, `note:` and `kept in the archive only:` lines. A skipped table that holds tasks means its header shape is not read: stop and report it; do not move the project.
4. Run `orchkit progress split`, with `--map PATH` to keep the old ID to new ID list (tab-separated; the file must not exist yet).
5. Run `orchkit progress check`. It also reads files the split does not write: a `header-lines` line about an older plan or open handoff means its front matter lacks one of `type`, `date`, `item`, `status`; add it.
6. Commit everything the run wrote on that branch.

| report line | meaning |
|---|---|
| `before:` / `after:` | task rows by state on the old page, and in the files to be written; they are equal or nothing is written |
| `from other sections:` | tasks made from `Waiting on you`, `Carry-over`, `Deferred` and `Steps only you can do` |
| `note:` | header text or link titles shortened so the index fits 16 KB, a plan file's `item:` value replaced, a row dated the day of the split, or a section kept only in the archive |
| `kept in the archive only:` | every table row and list item that is placed nowhere in the new layout, by line number and name; more than 20 are given as line numbers under each heading (long `note:` and `unmatched:` lists are put together too) |
| `unmatched:` | an unknown or repeated need or ID, a need of a task on itself, a cycle; never guessed |
| `skipped:` | a table that was not read as tasks, with its row count |
| `plan` | one per plan file, with the tasks it takes |

It writes `progress.md` (the index), the plan files (a plan file already in the standard form is not changed), `docs/progress-done.md`, `roadmap.md`, `docs/progress-archive.md` (the old page, byte for byte), `docs/decisions/operator-rulings.md` when the page has that section, and two `Read` deny rules (overview and archive) in `.claude/settings.json`. `Resume point` is not copied. A done row with no commit or check gets the proof `split: recorded done on the old page`.

Rows and list items are counted apart from the reader that places them. A table row that no reader sees (no header above it, a blank or comment line inside its table, no leading pipe, a quoted table) or anything behind a code fence that never closes refuses the split, naming each line.

A failed or stopped write puts the tree back. A file that cannot be put back is named; after that, or after a killed run, `docs/progress-archive.md` still equals the unsplit page and the next run is refused until what the run wrote is restored or removed.

Exit 0 done or nothing to do, 1 refused with nothing written (an open box that no task holds, a cell outside the accepted forms, a row not accounted for, lost or counted twice, a hand-written file or a stopped run's archive in the way, two outputs on one path, a plan over 40 KB, an index that cannot fit 16 KB), 2 a file cannot be read or written, 64 usage.

### Work no row names: `progress unnamed`

```
orchkit progress unnamed [--all]
```

A read-only report. It lists open PRs (`gh`), local and `origin` branches not merged into the integration branch, and handoffs under `docs/handoffs/` with front matter `status: open`, each only when no row names it (PR number or branch name; a handoff by its file name). A row is a table row of the page, a plan or the finished-plans page (on a page that is not split, a list item too).

On a split ledger it also lists, under `named by a merged commit, still open`, each open or waiting task that the subject of a code commit on the integration branch names. `progress:` commits, commits of ledger pages only, reverted commits and work older than the task's row do not count. Nothing is ticked: a commit that names an ID proves neither completion nor a passing check, so whoever ran the check calls `done` or `land`.

Each source prints its count and its first 20 lines; `--all` prints every line. On a large repo nearly every branch is unnamed, so run it once per move and never from a foreman.

Exit 0 nothing listed, 1 something listed, 2 a source could not be read (a missing or failing `gh` among them), printed as `not checked:`. Run it after a fetch: it reads the refs present.

### The contract Super-doctrine reads

Run these inside the project. Notes go to stderr. In a project that declined the page, `next`, `claims` and `used` print one `progress: opted out (...)` line, not JSON, and exit 0; `overlap` prints `{"decision": "ok"}`.

`orchkit progress next --plan --json` prints one line, a JSON array:

```
[{"id": "R1", "title": "Restore works", "path": "docs/superpowers/plans/2026-12-20-restore.md", "needs": [], "touches": ["scripts/restore/"], "state": "open", "tasks_done": 1, "tasks_total": 2, "not_ready": "Check line for R1.2"}]
```

`state` is `open`, or `doing <branch>` for a plan this session holds (plans others hold are left out). `needs` and `touches` are arrays of strings. `not_ready` is there only on a plan that is not ready (see Ready plans) and says what is missing. A plan whose file is missing counts 0 of 0. Exit 0 with plans; 1 with `[]` when nothing is open or the page is parked (its `**Parked` line goes to stderr); 1 with a plain-text line, not JSON, when the page is not split; 2 broken input (message on stderr); 64 usage.

`orchkit progress claims --json` prints one line, a JSON array, `[]` when there are no claims; exit 0:

```
[{"plan": "R1", "branch": "feat/restore", "worktree": "/work/proj", "pid": 4242, "ticks": 123456, "session": "0f3c", "ts": 1798000000.25}]
```

`plan` is the claimed ID (`R1`, or `S.2`), `session` is `CLAUDE_CODE_SESSION_ID` (empty when unset), `ts` is epoch seconds. A claim whose process has ended is removed by the reader.

`orchkit progress overlap --json` says whether an edit or a commit would meet another session's plan. Its working directory is the repository or worktree of the paths, and it reads one JSON object on stdin:

```
{"session": "<session_id>", "paths": ["src/a.py", "/abs/path/b.py"], "commit": false}
```

`session` is a non-empty string. A relative path starts at the working directory; paths outside its tree are ignored. With `"commit": true` the command also takes the files of `git diff --name-only HEAD`, so the caller parses no git. It prints one line and exits 0, one of:

```
{"decision": "ok"}
{"decision": "refuse", "reason": "<text to show>", "with": [{"plan": "R2", "branch": "feat/x", "worktree": "/w", "session": "0f3c", "paths": ["src/a.py"]}], "next": {"id": "R3", "title": "t", "path": "p"}}
```

`next` is the first open plan that nobody holds and whose `Touches` do not meet the paths, or `null`. A claim known only from a pushed branch has `branch` `origin/<name>` and empty `worktree` and `session`; only fetched branches are read, with no network. A branch a dead local claim left (the one it was made on, or the one its worktree is on) counts for nobody: the next session takes it over. A branch name is printed with unprintable characters as `?`, at most 100 long. A path meets a plan when it equals a `Touches` entry, lies under it (with or without a final `/`), or matches it as a glob (`*` also matches `/`). The given session's own claims never count. Each session is refused once per other plan, so the same call again is `ok`. A page that is missing or not split, and no claims, are `ok`; so is a project that declined the page. 64 is bad input or usage. **On any other exit, or output it cannot read, the caller lets the call through.**

The caller sends this for every Write, Edit, MultiEdit and `git commit` in the main session, whether or not the repository was briefed, and on `refuse` denies with `reason`. It runs `<installPath>/bin/orchkit` of `supespec@supespec` from `~/.claude/plugins/installed_plugins.json`, not whatever is on `PATH`.

`orchkit progress used --session <id> [--since <epoch>]` prints nothing. Exit 0 used, 1 not (also when nothing is logged), 2 the log cannot be read, 64 usage. It counts only verbs that exited 0, so a `next` that found nothing does not count; `used` itself never counts, and `claims` does. `--since` keeps runs at or after that time.

## Slots and the merge lock

An agent runs each Bash call as its own short-lived process, so a claim cannot belong to a process id: it would end with the call that took it. A claim belongs to an owner token and is kept by a lease, so it holds across separate Bash calls of one agent session.

```
orchkit slot acquire suite --ttl 1800       # OK slot suite 1/1 held by owner o-1a2b3c4d until <time>, then a line: owner=o-1a2b3c4d
orchkit slot renew suite --owner o-1a2b3c4d   # in a long run, before the lease ends
orchkit slot release suite --owner o-1a2b3c4d # when the guarded command is done
```

- The owner token must be unique per claimant. Let `acquire` make it (it prints `owner=<token>`; carry that token into every later call) or use your own agent id. Never use an agent type or a shared name (`executor-sonnet` is the same for every parallel executor), and never set a session-wide environment variable for it: the toolkit takes no owner from the environment. Two claimants with the same token would look like one.
- An owner that already holds a claim cannot acquire it again: it gets `BUSY` naming itself (exit 1), never a second hold. Extending a lease is `renew`.
- A different claimant gets `BUSY` (exit 1) while the lease is live. `--wait-s S` polls that long first.
- The lease is `--ttl` seconds (default 1800, at most 86400). `renew --owner T [--ttl S]` extends it. A lease that ends without a release frees a slot for the next acquirer, who is told `EXPIRED slot ...: lease of owner T ended <time>`; a live claim is never taken. A lease that ends on the merge lock is never taken over: `acquire` prints `STALE`, and the lock stays until its owner renews or releases it, or an operator runs `orchkit merge-lock release --force`.
- `--pid PID` instead of an owner binds the claim to a long-lived process (not the call's own pid) with no lease: it is live while that process lives, and a dead pid is `RECLAIMED` on a slot and `STALE` on the merge lock. It cannot be combined with `--owner`, `--ttl` or `renew`.
- `orchkit merge-lock acquire|renew|release --owner T` takes the same flags. Always release, and size `--ttl` to the guarded command: a lease that ends mid-run lets another agent in.
- RAM admission: `slot acquire NAME --gb N` writes a `gb=N` line in the claim and is refused (`BUSY`, exit 1, naming the GB shortfall) unless reservations of every live slot claim, plus the current use no reservation owns, plus N fit `MemTotal - [slot] mem_headroom_gb` (default 6), and `MemAvailable - N` stays at or above `[slot] mem_floor_gb` (default 4). Reservations, not momentary use, fill the budget, so two heavy runs cannot both start into free-looking memory. A claim with no `--gb` reserves nothing, and a dead pid's reservation is not counted. `renew` keeps the reservation. A leased `--gb` claim (an owner, no pid) owns none of the memory its job really uses, so that use is counted twice (reserved and unreserved) and admission errs toward refusing: prefer `slot run` or `--pid` for `--gb` claims. `slot run` takes a pid-bound claim on its own process, runs the command (with `--timeout`, a command with no progress for that long gets TERM, then KILL after 60 s; its output is then passed on through a pipe), and releases on every exit, including SIGTERM and SIGINT (exit 143, 130).
- Never-fit refusal: `slot acquire` and `slot run` with `--gb N` refuse at once (exit 1, `can never fit` on stderr) when N exceeds the whole budget (`MemTotal - mem_headroom_gb`), instead of waiting for room that cannot come. If the memory figure cannot be read, they print a NOTE (`memory unknown`) and proceed.
- Calls from separate Bash calls: the owner token and the lease are all that tie the calls together, so keep the token in the agent's own notes, not in a shared variable.

### Bash wait-guard rule 5 (subagents)

For a Bash call made inside a subagent (the payload carries `agent_id`), rule 5 refuses `run_in_background: true` (exit 2, with the foreground form). A call with no `timeout` is allowed with a note (`additionalContext` naming `timeout: 170000`, with the end-the-turn rule for anything longer); the hook never supplies the timeout itself, because the Task 1 probe showed auto mode denies a call whose input a hook changed (`Outcome: denied`), so this build is warn-only. Whether a subagent in auto mode sees the `additionalContext` note is unverified. No remedy advises a foreground timeout above 170000 ms for a subagent or 240000 ms for the main session, the limits the operator's global wait guard accepts; a longer run goes to the background (main session), or Claude Code moves it there (subagent), and the completion notice wakes the agent.

### Waves overlap, hot list, `--post`

- Two Files paths overlap when they are equal, when one is a directory (`src/pkg/`) that starts the other, or when either matches the other as a glob (`src/*.py`; `*` crosses `/`). Write a directory with a trailing `/`: `src/pkg` is a file name and does not overlap `src/pkg/x.py`. Plain files behave as before.
- `[waves] hot = ["package.json"]` lists paths a task may not share a wave with: computed waves run such a task alone; a declared wave that shares it prints `HOT wave N: Task X touches hot file F` and exits 1.
- `orchkit waves PLAN --post BASE..HEAD --map T1=sha[,sha] --map T2=sha` checks what landed (read-only git: `rev-list`, `rev-parse`, `diff-tree`; writes state `no`). Every mapped commit must be in the range, each file it touches must overlap one of its task's Files (`.superpowers/` and `.scratch/` are exempt), and two tasks' diffs may not overlap. Map the tasks of one wave per run. A mapped merge commit exits 1 (`POST Task <n>: <sha7> is a merge; map the task's own commits`): `diff-tree` prints nothing for a merge, so it is never diffed against its first parent. `--post` must be a range with `..` (a bare `HEAD` is 64), and a `NOTE: <k> commit(s) in <range> not in --map` line counts the range's commits no task claims. Violations exit 1; a git failure exits 2; `--map` without `--post` exits 64.

## Configuration

The project file is `.supespec/orchkit.toml`, found by walking up from the current directory; `ORCHKIT_CONFIG` overrides it. Unknown keys are an error. Start from `reference/orchkit-config.example.toml` in the plugin.

The `[approvals]` section holds the operator's standing approvals; a missing section means these defaults:

- `opus_root_cause = "ask"`: how many Opus dispatches (fix re-checks and root cause) are pre-approved. `"ask"` asks once; an integer (0 or more) is the allowance. Past it, the flow stops and asks.
- `auto_approve_listed = false`: reserved: `flow-next --approval-check` does not read it, so it approves nothing; a plan row is approved only by its `approved:` Note.
- `budget_usd` (no default, no cap): a positive finite number (the example file's commented-out `25` is a sample). A note only: supervised runs get no `--max-budget-usd`, and no dollar total stops a run or asks.
- `new_class_cap = 2`: consecutive new-class review rounds before the next is treated as similar; `orchkit ledger rereview` reads it (2 flags the third).

## Templates and docs

- `templates/brief.md`: the orchestrator brief; `templates/helper-contract.md`: the lifetime rule for helper briefs (the same text as the brief's Lifetime section); `templates/auditor-brief.md`: the auditor brief; `templates/restart-brief.md`: the controller restart brief; `templates/STATE.md` and `templates/resume-prompt.md`.
- `docs/risk-rubric.md`, `docs/mechanical-tier.md`, `docs/supervisor.md`.

## Enabling

The toolkit installs nothing. It creates no timer, service, cron entry or git hook, and no command of it enables one. A project turns each piece on itself; the examples below only document how.

Post-merge script: the controller or the project runs it after a merge, by hand or from a hook the project writes.

```
orchkit post-merge --branch <branch> --plan <plan>
```

A project that wants it automatic can have its own post-merge hook call that command.

The foreman's landing runs these steps as its deploy and live check. A project with only clean-up steps, or none, gets no new session that would land (no plan session, continuation or landing session; triage and runs already going stay): the foreman says `SKIPPED <project> no landing steps in .supespec/orchkit.toml`.
A project with nothing to deploy names its test command as its step. For example, a restart, a health check and a clean-up:

```
[post_merge]
steps = [
  { name = "server",  cmd = ["systemctl", "--user", "restart", "app-server.service"] },
  { name = "health",  wait_http = "http://127.0.0.1:8080/api/health", timeout_s = 80 },
  { name = "cleanup", cleanup = true },
]
```

A `cmd` step is never killed because the command's budget ran out: it prints `PENDING <name>`, keeps running on its own, and the next run (`--resume`) watches the same process and reports its result. It is stopped only after 15 minutes with no new output and no CPU use, or at the step's own `timeout_s`, whether or not a `post-merge` is watching. While an older run of a step is still going after another merge of the branch or an edited `cmd`, the step waits for it within the budget and then stays `PENDING`: no second copy starts.

No run has a total time limit unless a project sets one. So a run that hangs while it keeps printing, or keeps using 2% of a core or more, never ends on its own (`orchkit suite`, `orchkit slot run --timeout`, a post-merge `cmd`): stop it yourself. A `slot run` holds its slot until then.

Sweep cron prompt: the controller creates a recurring prompt that runs the sweep. The prompt text is one line.

```
Inside Claude Code the active plugin's bin/ is on the Bash PATH: call `orchkit` directly and delete per-repo wrapper scripts. Hooks and non-Claude callers (CI) still need an explicit path. Run orchkit sweep: exit 0, end the turn with no report; exit 1, act on the printed lines; exit 2, fix or report the broken check.
```

Supervisor pilot: the controller launches one chosen plan.

```
orchkit super launch --name <plan> --workspace <dir> --cwd <worktree> --brief <file> --model <m> --effort <e>
orchkit super status
```

Supervisor watch and push seat: a dead supervised run is resumed by a script at zero token cost, and the operator gets one push per event that needs a human.

```
orchkit super watch <name> [--interval S] [--once]
orchkit super supervise <name>
```

Each run is an interactive `claude --remote-control <name>` session in its own window of the tmux session `supespec`, with every value as its own argument (no shell). Numbers come from `templates/limits.toml` (copy a line to `~/.config/supespec/limits.toml` to change it). Trust the worktree's repository once in `claude` first: an untrusted folder stops at the trust dialog.

One start gate covers every starter (launch, resume, fresh start, the push seat): `max_sessions` live sessions, `min_free_gb` free memory, `pause-all`, and the plan limit. A job that does not fit is `queued` and starts by itself at a later tick. Plan use is read from `~/.local/state/claude-meter/*.json` (`five_hour` and `seven_day` at the top level, each `{"used_percentage", "resets_at"}` or null, as Super-doctrine writes it; the statusline input's `rate_limits` wrapper is read too); nothing in this plugin writes it, and a missing reading never blocks. Running sessions are never touched by the gate. A redraw dates nothing, so the gate takes a reading as new only when a look finds that session's cost higher (percentages that move without it are neither dated nor kept), and it judges each window by the newest such reading alone, never the highest: older ones, from before a usage reset among them, are not used. A reset more than 8 days ahead is ignored. Three limits are accepted: nothing is held until some session's cost has risen between two looks; a change made before a reset but first seen after it counts until the next dated reading; and when two terminals on one session draw between the same two looks, a rising cost and then an older figure, the file cannot tell them apart, so the older figure is dated and can hold until the next dated reading.

A dead run is resumed once, then started fresh once, then `held`; a cold session that is costly to reload takes the fresh start first (see docs/supervisor.md, Resume). Two sessions in a row with no commit and no closed `progress.md` item also hold it. A held job gets one row under "Waiting on you" and starts again only with `super launch ... --release`. A job the watcher hooks parked is `parked`: it frees its gate slot, is never resumed, and starts again with `--release`.

`super tick` is one watch pass over every run of the project, then the queue, with no model call. `super timer` prints a systemd user service and timer that run it every `timer_minutes`; nothing is installed for you.

`super watch` loops forever (default `--interval 60`; `--once` runs one tick and exits 0). Each tick reads the runs registry and calls the same function as `super resume`, so the crash ladder, the backoff and every refusal of `super resume` apply; it never resumes while a run of that name is alive. A run whose `orch-done.md` passes and is unchanged for one timer period is `done` (`blocked` for a blocker report, `incomplete` and continued without `validated.md`, `docs/supervisor.md`) and its window is closed. A new session id after `/clear` is registered at the next tick (read from `~/.claude/sessions/<pid>.json`); until then the watcher hooks ignore that session. It prints one line per new event and flushes after each line (writes state `yes`: the dedupe file `<state_dir>/watch-<name>.json`):

| Line | When |
|---|---|
| `DEAD <name>-<n> <status>; resumed as <name>-<n+1>` (or `started fresh as`, `queued as`) | a dead run with a resumable status (`limited`, `crashed`, `failed`, `incomplete`) was started again |
| `BLOCKED <name>-<n> <reason>` | the resume was refused (a `limited` reset time not reached, a missing `claude`), the run ended `held`, `parked`, `blocked`, `broken` or `stopped-budget`, or it waits at the trust dialog |
| `QUESTION <name> <first 120 characters>` | the workspace `STATE.md` `Questions:` line is not `none`. The line names the questions file (a path relative to the workspace; an absolute path counts only inside it). The text is that file's first non-empty line, never the path; the push repeats only when the file's content changes. A missing, empty or outside-the-workspace file makes the value itself the text |
| `DONE <name>` | the run finished |
| `STALE <name>-<n>` | a live run whose `STATE.md` and `.cmd` file have not changed for the stale window; once per stall |

The stale window is `watch.stale_minutes` (`[watch] stale_minutes`, an integer of 1 or more, default 45). A hung subagent is caught here, not by a wait ceiling. An operator `super stop` prints nothing: it records the run as `stopping` before it signals, and the watcher never resumes a `stopping` run (a `stopping` run whose process is gone becomes `stopped`). The keys of printed events are saved before the line goes out, so a repeated tick or a restarted watcher prints nothing for an old event; an idle tick prints nothing and starts no model. A `BLOCKED` run is retried silently on later ticks where the refusal can clear (for example a `limited` reset time), and the later `DEAD` line then reports the resume.

`super supervise <name>` starts the push seat: `tmux new-session -d -s <name>-watch`, in the project root, running an interactive `claude --remote-control=<name>-watch --model sonnet --effort low` with the supervision prompt (`templates/supervision-prompt.md`). Use the `=` form of the flag: with a space, the optional name argument can swallow the prompt. The prompt tells the seat to run `orchkit super watch <name>` under the Monitor tool, to call `PushNotification` with each output line (under 200 characters, no file contents), never to edit files, and to run `super resume` or `super stop` only when the operator says so. `PushNotification` reaches a phone only while Remote Control is connected, which is why the seat is an interactive session. It refuses with a plain message and exit 64, before any `tmux` call, when the registry holds no run named `<name>` (see `orchkit super status`). It also refuses, and starts nothing, when `tmux` or `claude` is missing from `PATH` or the tmux session `<name>-watch` already exists. The seat idles at zero tokens until a line arrives; attach with `tmux attach -t <name>-watch`.

## Tests

```
python3.14 -m pytest tests/orchkit -q
```
