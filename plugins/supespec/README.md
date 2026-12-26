# supespec

Bridge Spec Kit and Superpowers into one operator-driven flow.

## Install

To install the supespec plugin, first add the supespec marketplace to your Claude Code configuration. From the root
of a clone of this repository:

```bash
claude plugin marketplace add ./
```

Maintainers: bump `version` in `.claude-plugin/plugin.json` on each release, or `claude plugin update` keeps the old copy.

Then install the plugin:

```bash
claude plugin install supespec
```

After installing or updating, restart: start a new session, because plugin skills bind at session start.

The vendor-version reader (`skills/flow/scripts/read-config`) needs Python 3.11 or later (`tomllib`); CI and the contract tests call it. Ubuntu 22.04 ships Python 3.10 and needs a newer Python for these.

## Minimum Claude Code version

The bridge's plan is written in the main session; no plan writer is dispatched. The `effort` parameter on the `Agent` dispatch (used for the Haiku Plan Check and the task agents) is per-invocation and requires Claude Code v2.1.292 or later (Claude Code sub-agents documentation, "Choose an effort level"; the Claude Code changelog entry for 2.1.292 adds the `effort` parameter to the Agent tool). Run Claude Code v2.1.296 or later: the two Haiku agents set `autoCompactWindow: 100000` in their frontmatter so that they always compact at 100K (Claude Code sub-agents documentation; needs 2.1.296). `plugin.json` carries no minimum-version field (the documented plugin manifest has none), so this README is where the requirement is declared. By default the Haiku Plan Check runs on `haiku` at `medium` effort.

## Uninstall

To uninstall the supespec plugin, run:

```bash
claude plugin uninstall supespec
```

## Zero Passive Footprint

When the plugin is installed but `/supespec:flow` has not been invoked: of its three registered hooks, the orchkit Bash wait-guard and the SessionStart resume line exit 0 at once unless the project has `.supespec/orchkit.toml`, and the watcher hook (registered on PreToolUse, PostToolUse, PostToolUseFailure, PostToolBatch, SubagentStart, SubagentStop, Stop and SessionStart) exits 0 with no output unless the watcher has registered the session to a job; so stock Superpowers and Spec Kit flows behave identically to a system without the plugin, except that the plugin lists one skill and 9 agent descriptions (the `supespec:<name>` agents) in every session. Re-measured at release 0.11.0 with `python3 -I plugins/supespec/scripts/doctor listing`, not `claude plugin details supespec --plugin-dir plugins/supespec`, because that command fails here with `error: unknown option '--plugin-dir'`: the always-on listing is 9 agents, 1401 characters (the exact lines the harness prints, newlines included), 619 tokens. The token count is measured, not estimated: it is the difference between the first requests of two real `claude -p` runs, with and without `--plugin-dir`, stored in `reference/preamble-ledger.json`; `doctor listing` fails when the listing text no longer matches it (no Claude Code version is compared), and `doctor listing --measure --write-ledger <that file>` re-measures it.

## Agents

The plugin ships 9 agents, each callable as `supespec:<name>`. Their model and effort come from the routing map (see the optional routing map section).

- `supespec:auditor-opus`: Adversarial review and root-cause seat.
- `supespec:debugger-sonnet`: First failure diagnosis.
- `supespec:executor-haiku`: Exact-text edits only, never risky or load-bearing ones (see `reference/executor-routing.md`).
- `supespec:executor-opus`: Last-resort build of a failed Task Handoff; its test-seat mode is the test seat of `reference/executor-routing.md` row 3.
- `supespec:executor-sonnet`: Builds a Task Handoff that needs interpretation.
- `supespec:lookup-haiku`: Fully specified lookups and plan check.
- `supespec:orchestrator-sonnet`: Session agent for a separate main session, never a dispatched subagent.
- `supespec:researcher-sonnet`: Research, synthesis and design research.
- `supespec:reviewer-sonnet`: Per-task code reviewer.

Security review is the orchestrator's duty: the plugin has no security-review seat and the flow dispatches none.

The Spec Kit Plan Only flow's `/speckit-implement` build option is kept and untested; this plugin does not exercise that build path.

Parallel streams: plain `claude` main sessions, one per worktree (tmux), each started with a prompt that begins `/supespec:flow <args>`; never `--agent`, never a subagent (`reference/orchestrator-trial.md`).

All nine agents set `omitClaudeMd: true` and so do not load the project and global `CLAUDE.md` or the memory index: `executor-haiku`, `executor-sonnet`, `executor-opus`, `lookup-haiku`, `researcher-sonnet`, `reviewer-sonnet`, `debugger-sonnet`, `auditor-opus` and `orchestrator-sonnet`. Every body carries the Safety core, so no safety rule depends on `CLAUDE.md`. `reference/preamble-ledger.json` records each agent's measured preamble in tokens. The shipped figures are the plugin baseline, measured in a neutral repo (an empty git repo outside any project, with no `CLAUDE.md` above it) under the normal config, not a scratch one, with every agent set to `omitClaudeMd`, and under the author's preamble-limiting settings, which the ledger records and every printed figure names (`includeGitInstructions` false, `skillListingBudgetFraction` 0.0001, `syncClaudeAiSkills` false, `skillOverrides` with 15 entries). `python3 -I scripts/doctor preamble` prints every shipped figure as `<name>: <tokens> tokens, plugin baseline (neutral project, ...)` in every context and never as "measured": nothing it can check proves your project and config would read the same. It is a baseline, not your figure; a stock install pays more, most of all for `orchestrator-sonnet`, the one role that holds the `Skill` tool (stock-config figures were measured for the earlier two-Skill-role set and are not repeated here), because the default skill listing is about 17,000 characters. `doctor preamble --measure` measures your own project and config on demand, prints those figures as measured, and writes only with `--write-ledger PATH`; `doctor static` fails (`ledger-hashes`) when the listing or any agent file changed since the ledger was measured, or when a recorded token figure was edited by hand (the ledger's `figures_sha256`), with no tokens spent. `doctor preamble --measure` also prints, per role, the tokens its tool set costs over a one-tool control (329 to 361 tokens per added tool for the eight fixed seats, about 765 for `orchestrator-sonnet`, measured at release 0.11.0); those rows are never written to the ledger.

The plugin ships no commit identity: the author of a commit an agent makes comes from the `GIT_AUTHOR_*` and `GIT_COMMITTER_*` variables in your Claude Code settings `env`; agents never set one.

## Scripts

- `scripts/validate-report`: Check an agent report against its template grammar.
- `scripts/validate-agents`: Gate the agent files of the plugin against the Agent Contract.
- `scripts/doctor`: The Supespec health gate: catches routing and policy drift.
  `doctor listing` and `doctor preamble` read the measured ledger and measure nothing (`doctor listing` still starts one fresh `claude -p` to check that every agent is listed); `--measure` on either measures with real runs (a warm-up run, the listing pair and two parents with 16 haiku child dispatches for `preamble --measure`: 9 agents, 3 controls and 4 per-tool controls, one per distinct tool set whatever its order; a failed per-tool control is a WARN on its rows and the ledger is still written), so run it from a neutral repo (an empty git repo outside any project) under your normal config, with every agent set to `omitClaudeMd`, when you rewrite the shipped ledger after any agent file or description changes. `doctor live-dispatch` and the measuring runs FAIL while `CLAUDE_CODE_EFFORT_LEVEL` or `CLAUDE_CODE_SUBAGENT_MODEL_FORCE` is set in the environment, the config dir's settings, or the project's `.claude/settings.json` or `.claude/settings.local.json` `env` (each overrides every pinned dispatch). Every `claude -p` the doctor starts has the inherited `CLAUDE*` variables removed first, except the config dir, the login and the gateway, proxy and certificate settings.
  `doctor live-dispatch` dispatches each of the 9 agents once, and the children can write files and run git, so run it in a throwaway git repository, never in a repository you care about: `python3 -I scripts/doctor live-dispatch --project <a throwaway git repo>`. Run it once per release. The probe parent runs on `sonnet` at `low` effort and dispatches each agent with a per-call `haiku` `low` override; a parent that drops `model` or `effort` from its Agent call fails the agent with a `probe-parent defect` message, apart from an agent failure. It writes `gate-output.txt` and every agent's report into a run directory, `<project>/.scratch/live-dispatch/<UTC timestamp>/` (or the folder named by `--out`), and prints that path; keep the directory with the release record. A PASS proves the wiring, not the bodies at their routed models.

## orchkit

The plugin ships orchkit, a standard-library Python toolkit for orchestrating multi-agent work: controller sweep, post-merge steps, supervised orchestrator runs, a plan state file, parallel primitives, ledger views and token measurement. It needs Python 3.14 or newer. Nothing runs by itself: the plugin registers no skill or agent for it, and its Bash wait-guard and SessionStart resume line do nothing unless the project has `.supespec/orchkit.toml`. The watcher hook acts only on sessions of a job the watcher registered.

- **Launcher.** `${CLAUDE_PLUGIN_ROOT}/bin/orchkit` (in a checkout, `plugins/supespec/bin/orchkit`) runs the plugin's own copy on `python3.15`, else `python3.14`, with `-I`, so `PYTHONPATH` and the working directory never select another copy. With neither interpreter it prints `orchkit: needs Python 3.14 or newer` and exits 2. `orchkit --version` prints `orchkit <version>`, read from `.claude-plugin/plugin.json`.
- **Config.** `.supespec/orchkit.toml` in the project, or the file named by `ORCHKIT_CONFIG`; start from `reference/orchkit-config.example.toml`. Every environment variable the plugin reads is listed, with usage, in `reference/supespec.env.example`. A legacy `.orchkit.toml` at the project root is still read for one release, with a `NOTE:`. With no config file, every read-only verb runs on defaults and prints `NOTE: no orchkit config; defaults in use`.
- **Report-only by default.** Mutating verbs (`cleanup`, `post-merge`, `super stop`, and any process kill) only report unless `--apply` or `[safety.apply] <verb>` is set. orchkit never kills a process it did not start.
- **Exit codes.** 0 nothing to report, 1 something to report, 2 broken, 64 usage. Global flags: `--budget-s SECONDS` (default 160, at most 170) and `--config FILE`.
- **Examples are not registered.** `hooks.example.json` is an example only: merge it into a project's own `.claude/settings.json` to pilot it. The plugin registers three hooks in `hooks/hooks.json`. The opt-in Bash wait-guard and the SessionStart resume line are each active only when `$CLAUDE_PROJECT_DIR/.supespec/orchkit.toml` exists. The watcher hook (`orchkit-watch.py`) acts only on a session that the watcher has registered to a job: it refuses the 4th identical failing command with no edit, notes and then parks a job that spends without progress, and turns questions into rows in `progress.md` (numbers in `~/.config/supespec/limits.toml`; record and meter file shapes in `orchkit/jobs.py`). All three are a silent exit 0 everywhere else. `permissions.example.json` lists the `orchkit` entries (`Bash(orchkit *)` and `Bash(${CLAUDE_PLUGIN_ROOT}/bin/orchkit *)`) among its permissions.

Verbs (each prints its usage on misuse; `orchkit <verb> --help` is not supported by every verb):

| verb | usage |
|---|---|
| `sweep` | `orchkit sweep [--full] [--json]` |
| `post-merge` | `orchkit post-merge --branch BRANCH [--plan PLAN] [--key KEY] [--apply] [--dry-run] [--resume]` |
| `cleanup` | `orchkit cleanup (--branch BRANCH \| --all-merged) [--apply] [--plan PLAN] [--key KEY]` |
| `super` | `orchkit super launch\|status\|resume\|stop\|tick\|pause-all\|resume-all\|timer\|admit` (supervised orchestrator runs; `stop` needs a NAME; `tick --all-projects` is the foreman, which starts the open plans of the projects in `~/.config/supespec/projects.toml`; `timer --foreman` prints its timer) |
| `state` | `orchkit state init WORKSPACE --plan PLAN --ledger PATH`, `orchkit state check FILE`, `orchkit state live FILE`, `orchkit state set FILE [--status S] [--done N/M] [--last "<task> <sha>"] [--next TEXT] [--blockers TEXT]` |
| `classify` | `orchkit classify --plan PLAN [--task T] [--conflict] [--failing] [--json]` |
| `auditpkg` | `orchkit auditpkg --base REF --head REF --out DIR [--plan P] [--key K] [--force]` |
| `measure` | `orchkit measure TRANSCRIPT [--since TIME] [--until TIME] [--json]` |
| `procs` | `orchkit procs keep PATTERN --reason TEXT`, `orchkit procs list`, `orchkit procs drop PATTERN` |
| `agent` | `orchkit agent finished <role> <path> [--since ISO] [--base REF]` |
| `warn` | `orchkit warn sent <key> --step N --to NAME`, `orchkit warn post <key> --step N`, `orchkit warn ack <key> --outcome owned\|not-mine\|denied`, `orchkit warn list [--json]` |
| `finding` | `orchkit finding show <id>`, `orchkit finding next` |
| `progress` | `orchkit progress init\|adopt\|refresh\|check` (the project's `progress.md` page; `init` writes the template once, never over an existing page); `split [--dry-run] [--section "Title=open\|waiting\|archive"] [--fix]` moves an old page to the split ledger, `unnamed [--all]` lists work no row names and tasks a merged commit names that are still open (writes nothing) |
| `slot` | `orchkit slot acquire\|renew\|release NAME [--owner TOKEN] [--ttl S] [--max N]` (a suite-run slot held by an owner token with a lease; each call is a separate process, so carry the token `acquire` printed into every later call; the token must be unique per claimant; see `orchkit/README.md`) |
| `merge-lock` | `orchkit merge-lock acquire\|renew\|release [--owner TOKEN] [--ttl S] [--force]` (serialises merges per project; same token and lease rules as `slot`) |
| `waves` | `orchkit waves PLAN` (file-disjoint task waves from a plan's Files blocks) |
| `ledger` | `orchkit ledger routes [SOURCES...] [--out FILE]`, `orchkit ledger rereview LEDGER [--task T<n>]` (LEDGER is required; exit 1 and a `FLAG` line per task whose ledgered fix round has no later `T<n>: re-review: approve` line, or no `risky=yes|no` label, or a re-review row (`class: same|similar|new`, or no class unless it is an approve) with no `T<n>: root-cause:` line before the next fix round (or a third consecutive `class: new`); a `--task` that is not `T<n>` exits 64, one with no ledger line exits 2) |
| `pins` | `orchkit pins PLAN [--root DIR]` (lists tests that name a task's modified module but are not in its Pins or Files; run by hand, the approval round and the build gate do not run it) |
| `wait` | `orchkit wait <report-path> [--timeout SECONDS]`: exit 0 valid, 1 invalid, 124 timeout |
| `wait-pid` | `orchkit wait-pid PID [--timeout SECONDS]` (blocks until the process is gone: exit 0 gone, 124 timeout) |
| `suite` | `orchkit suite [--base REF] [--flakes FILE] [--timeout SECONDS] [--solo-timeout SECONDS] -- CMD...` (runs a pytest command and classes each failure as FLAKE, PRE-EXISTING or NEW) |
| `spend` | `orchkit spend <transcript.jsonl> [--since ISO] [--json]` (token totals per model) |

The templates `orchkit/templates/planning-brief.md` and `plan-review-rubric.md` are loaded by no flow step; a controller copies them by hand.

Documentation: `orchkit/README.md` and `orchkit/docs/` (`risk-rubric.md`, `mechanical-tier.md`, `supervisor.md`, `states.md`).

## Project standard

`orchkit/layout.toml` is the one table of where each kind of project file lives and what it is called: document types, fixed files, run state, scratch and worktree folders, command names and the places never judged. `orchkit new` creates a document from it, `orchkit layout check` reports what is out of place, and `orchkit layout migrate` moves an existing project (`orchkit/README.md`).

## Model guidance

`flow-next` delivers its two model-guidance notes (design point, build point) as an inline warning: while the stage's Note lacks `model-guidance: shown`, the NEXT line carries a ` | SAY model-guidance: ...` segment (on the Brainstorm-to-Specify ASK it is a final ` | SAY ` segment too). The flow shows you that text and never stops for it: the flow records `model-guidance: shown` and carries on, so it appears once. Switch models whenever you like; nothing is asked or recorded about it.

## Permissions

A skill's `allowed-tools` grants end with the turn in which the skill was invoked, so `flow-next` and the flow's other Bash calls made after your first plain-text reply can prompt for approval. Nothing in the plugin limits what the flow may do; to avoid the prompts, add this one-time allow list (also shipped as `permissions.example.json`):

```json
{
  "permissions": {
    "allow": [
      "Bash(bash *skills/flow/scripts/flow-next*)",
      "Bash(bash *routing/resolve-route*)",
      "Bash(grep:*)",
      "Bash(awk:*)",
      "Bash(git:*)",
      "Bash(command -v *)",
      "Bash(ls *)",
      "Bash(cat *)",
      "Bash(head *)",
      "Bash(tail *)",
      "Bash(sed *)",
      "Bash(mkdir *)",
      "Bash(mktemp -d*)",
      "Bash(supespec-tick *)",
      "Bash(.specify/scripts/bash/*)",
      "Bash(bash .specify/scripts/bash/*)",
      "Bash(specify *)",
      "Bash(sleep *)",
      "Bash(python3 *)",
      "Bash(bash *subagent-driven-development/scripts/*)",
      "Bash(*/subagent-driven-development/scripts/*)",
      "Bash(cd *)",
      "Bash(echo *)",
      "Bash(pwd*)",
      "Bash(test *)",
      "Bash(wc *)",
      "Bash(find *)",
      "Bash(orchkit *)",
      "Bash(${CLAUDE_PLUGIN_ROOT}/bin/orchkit *)",
      "Read(~/.claude/plugins/cache/*/supespec/**)",
      "Read(~/.claude/plugins/cache/*/superpowers/*/skills/**)"
    ]
  }
}
```

Where to put it:

- `.claude/settings.local.json` in the project: verified live for the flow-next rule (3 flow-next calls across several turns, 0 denied; other commands still prompted). A `--settings` file was verified only for the git rule, in a probe.
- The project's committed `.claude/settings.json` was NOT honored in a headless run in an untrusted directory; it may be honored once you accept the workspace-trust prompt (unverified).
- User settings, `~/.claude/settings.json`: unverified.

Compound commands (`a; b | c`, `a && b`) need each sub-command allowed on its own, which is why the list includes the preflight's `command -v`, `ls`, `head`, `grep` and the Spec Kit scripts under `.specify/scripts/bash/`. `*` matches any text and `:*` is an equivalent trailing wildcard (Claude Code permissions documentation, "Wildcard patterns"). This list is not a security boundary. `*` matches any text including spaces, so `Bash(bash *skills/flow/scripts/flow-next*)`, `Bash(bash *routing/resolve-route*)` and `Bash(bash *subagent-driven-development/scripts/*)` also match `bash -c '<anything>' <that path>`, and `Bash(*/subagent-driven-development/scripts/*)` matches any program whose command text contains that path. `Bash(git:*)` and `Bash(python3 *)` allow every git or python3 command, including ones that run arbitrary programs; `Bash(sed *)` allows GNU sed's `e` flag, which executes commands; `cat`, `head` and `tail` read any file you can read. (Vendor wildcard semantics are documented, not executed here.) `Bash(find *)` still prompts for `-exec`, `-delete` and `-fprint`. You may widen or narrow any rule to suit your project. The scoped list can still prompt for commands the model composes itself (for example `cd`/`$(...)` compounds with other programs); see the unrestricted tier below. No allow rule covers a command that sets a shell variable or uses a heredoc. `Read(~/.claude/plugins/cache/*/supespec/**)` lets the plugin's agents read their own report templates from the installed supespec folder under the plugin cache (`~/.claude/plugins/cache/<marketplace>/supespec/<version>`), which lies outside your project; in a headless `claude -p` run a Read of a path outside the working directory is otherwise refused and the agent stops with BLOCKED. It is narrow on purpose: it covers only a folder named `supespec` one level under a marketplace folder in the cache, not your home directory. `Read(~/.claude/plugins/cache/*/superpowers/*/skills/**)` does the same for the Superpowers skill files that subagent-driven development reads; without it a run under `acceptEdits` stops on a denied read. If a flow-next, git, grep or awk call is denied, the flow tells you the rules to add instead of retrying.

## Unrestricted (optional, for when agents run the flow)

Read this together with the flow's autonomy rules ([reference/autonomy.md](reference/autonomy.md)): the flow merges and deploys once the gates pass without asking, so with every Bash command allowed nothing in Claude Code prompts before a push, a merge or a deploy. A scoped list cannot predict every command a model composes. If you accept that, allow every Bash command, plus the plugin-folder Read rule the agents need to read their report templates (also shipped as `permissions.unrestricted.example.json`):

```json
{
  "permissions": {
    "allow": [
      "Bash",
      "Read(~/.claude/plugins/cache/*/supespec/**)"
    ]
  }
}
```

Placed in your user settings it allows every Bash command in every Claude Code session on this machine, not only supespec flows. Use it in your user settings or in the `.claude/settings.local.json` of a repo or worktree you trust; it is your choice, and it removes the prompts for every Bash command, including destructive ones. Verified live: the `Bash` rule in the project-root and in a worktree `.claude/settings.local.json`. `.claude/settings.local.json` is per working directory, so a New Worktree needs the file copied (or the rule placed in user settings; user settings are unverified). The scoped tier above may still prompt for commands the model composes.

## Optional routing map

`routing/resolve-route TIER SEAT [--consumers N] [--boundary gate|security|irreversible] [--kind research|diagnosis]`
prints the agent, model and effort for one dispatch seat of a tiered plan task (`TIER` is `T1` to `T4`; `SEAT` is
`start`, `review`, `round4` or `root-cause`; `--kind` starts a research or diagnosis task on
that kind's own start seat, and uses the kind's review and round-4 seats where the map defines them) as
`<agent> model=<model> effort=<effort>`, and writes one `route:` line naming the source to stderr.
`--boundary` is passed for the review of a risky task or batch (`reference/review-protocol.md`) and always gives a
high-effort seat, `--kind` or not; `--consumers` and `--kind` are manual-only: the bridge never passes them.
`routing/resolve-route table` prints every seat of the merged map, one per line, then the limits line.
With `--kind research` and a resolved effort above low, the `route:` line ends `reason="<text>"` from `--reason TEXT`
(control characters and quotes removed), or `reason=none (research above low effort)`; it is a log only and changes
neither the printed seat nor the exit code. An effort raised by hand on the dispatch call itself is not visible to the
resolver, so no reason is logged for it.
`resolve-route limits` prints `max_parallel=<n> wait_cap_seconds=<n>`; `resolve-route map` prints the merged map.
The default map `routing/default-map.json` is schema 2: `limits`, `agents` (the 9 shipped `supespec:<name>` agents with
their default model and effort), `opus_seats`, and every tier, kind and flow seat as an inline
`{"agent", "model", "effort"}` (effort may be `unpinned`). Model, effort and limits are map values, never part of a name.
An optional `.supespec/routing-map.json` at the git root of the working directory overrides any subset of its keys,
merged per field, with the same shape: `{"schema": 2, "tiers": {"T2": {"start": {"effort": "high"}}}}` or
`{"schema": 2, "limits": {"max_parallel": 8}}`. The `route:` line then says `source=project`. Without that file nothing
changes. A schema-1 map, an empty or malformed map or an unknown key stops the resolver (exit 2); a bare agent name that is
not defined exits 3, instead of falling back.

The default map holds no Haiku seat above medium, and no tier seat on `supespec:executor-haiku`: the T1 and T2 `start` seats
are `supespec:executor-sonnet` at Sonnet medium, because code work is never on Haiku. Every tier `review` seat is `supespec:reviewer-sonnet` at Sonnet medium (so are `review_consumers3` and the research review; gate and risk seats stay at Sonnet high),
and Opus models appear only on the seats listed in `opus_seats` (`root-cause`).

The map is read only at the git root of the working directory, so a New Worktree does not inherit an untracked
`.supespec/routing-map.json` from the main checkout (the same per-worktree rule as `.claude/settings.local.json`): the
resolver then uses the default map and prints a `NOTE:` naming the main checkout's map file ("exists in the main checkout
but not in this worktree"). Commit the map or copy it into the worktree. The resolver never reads the main checkout's file.

To point a seat at an agent of your own, define it in your project's `.claude/agents/` (or `~/.claude/agents/`) and
name it in the map. For example, `.claude/agents/my-haiku-high.md`:

    ---
    name: my-haiku-high
    description: Executes a plan task on Haiku at high effort.
    model: haiku
    effort: high
    ---
    Implement the task you are given, test-first.

and `.supespec/routing-map.json`:
`{"schema": 2, "tiers": {"T2": {"start": {"agent": "my-haiku-high", "model": "haiku", "effort": "high"}}}}`. The seat's
`model` and `effort` are the map's data and are what the resolver prints; dispatch the printed agent by name with that model
and effort. `CLAUDE_CODE_EFFORT_LEVEL`, when set, overrides every agent's pinned effort, and the resolver warns about it.
`resolve-route` requires `jq`: without it the resolver exits 2 with `jq is required` and nothing is dispatched.

**Flow seat.** `routing/resolve-route flow plan-check` (no flags) resolves the bridge's own dispatch the same way. The map's
`flow` object holds the seat (`plan_check`); the default is `supespec:lookup-haiku` on `haiku` at `medium`. The plan writer
seat was removed in 0.4.0: `resolve-route flow plan-writer`, or a project map that sets `flow.plan_writer`, exits 2 with
`error: the plan writer seat was removed in 0.4.0; the main session writes plans`. The bridge shows you the
printed line and its `route:` line before it dispatches. To change the seat, override its fields:
`{"schema": 2, "flow": {"plan_check": {"agent": "my-checker", "model": "haiku", "effort": "medium"}}}`. The effort `"unpinned"`
passes no effort: stdout omits the effort token, the `route:` line says `effort=unpinned`, and the effort the dispatch then gets is Claude Code's,
not supespec's (not verified here). The bridge also shows you any
`NOTE:` line the resolver prints. An older supespec without schema 2 rejects a map with `limits`, `agents` or `opus_seats`
(unknown top-level key), so every seat exits 2 until the plugin is updated; the resolver never guesses.
A plan check that cannot be resolved is reported in the plan summary as `plan check unavailable` and never blocks.

**Built-in fallback.** When a resolved `supespec:<name>` agent has no file under the plugin's `agents/` directory, the
resolver prints `general-purpose model=<model> effort=<effort>` instead, pinned to the seat's own model and effort:
dispatch Claude Code's built-in `general-purpose` subagent with exactly that per-call `model` and `effort` (the per-call
`effort` needs Claude Code 2.1.292 or later). It also prints a `NOTE:` line and a `route:` line ending
`fallback-for=<name>`, so the substitution is always visible.

## Known limits

- **Uninstall leaves the plugin cache on disk.** `claude plugin uninstall supespec` removes the plugin from the active
  configuration but does not delete the cached plugin files.
- **The Haiku Plan Check is evidence only and does not block.** In its last recorded acceptance run (2026-10-18, on
  `claude-haiku-5-5`) it passed 3 of 3 planted-defect runs; an earlier run on `claude-haiku-4-5-20251001` passed 2 of 3.
- **`SKILL.md` exceeds its 2,500-token soft target.** Its size is under 20,000 bytes, which is under 5,000 tokens by
  bytes / 4 (the stricter estimate), so it is accepted as is. Re-measure with `wc -c
  plugins/supespec/skills/flow/SKILL.md`; a test keeps it under 20,000 bytes.
- **The bridge's coverage gate depends on two plan wordings.** A task with no test needs `No failing test: <reason>` on
  its own line, and a test-first step must say "write the failing test"; `bridge.md` requires both.
