# supespec

A Claude Code plugin that joins [Spec Kit](https://github.com/github/spec-kit) and
[Superpowers](https://github.com/obra/superpowers) subagent-driven development into one operator-driven flow.
`/supespec:flow` checks which of the two is available, asks which flow you want, and hands each stage from one tool to the
other. The plugin also ships agent definitions, a model routing map, and `orchkit`, a standard-library Python toolkit
for running multi-agent work.

**Read this before you use it.** The plugin's autonomy rules
([reference/autonomy.md](plugins/supespec/reference/autonomy.md)) tell the agent to push the work branch, open the pull
request, and merge and deploy once the gates pass, without asking again. The plan itself is not asked about: you are
shown its summary and it is approved by default. Deletions, spending, access changes and steps that cannot be undone
still ask, as do the few other cases the rules list. If that is not what you want, change those rules before running a
flow. The rules are instructions to a model, not a sandbox. If you also allow every Bash command (the plugin README's unrestricted permissions), nothing in Claude
Code prompts before a push, a merge or a deploy.

**What pushes.**

- The agent, following the rules above: `git push` of the work branch, `gh pr create`, and the merge.
- `orchkit progress`, only with `--push`: `add`, `fill`, `order`, `done`, `wait`, `land` and `overview` then push their
  commit to the integration branch on `origin`; `add`, `order`, `land` and `sync` then also bring `origin`'s default
  branch up to date with the progress pages. Without `--push` they commit locally (also on your other worktree
  branches) and push nothing. The flow passes `--push` when it lands a plan after the merge, and the orchkit job
  templates pass it when they close or change one.
- `orchkit cleanup --apply`, only with `push_unbacked = true` in its settings: it pushes the merged branch it is about
  to remove.
- `orchkit super` jobs: their instructions tell the agent to push its plan and landed work to the integration branch.

`orchkit links stamp` and `orchkit new` write no link to your machine into a document unless you set
`stamp_links = true` ([doc-links.md](plugins/supespec/reference/doc-links.md)).

## Requirements

- Claude Code 2.1.296 or later.
- `git`, `bash` and `jq`.
- Superpowers, Spec Kit, or both. The plugin's config names Superpowers 7.0.2 and Spec Kit 1.0.6:

  ```bash
  claude plugin install superpowers@claude-plugins-official
  uv tool install specify-cli --from git+https://github.com/github/spec-kit.git@v1.0.6
  ```

- Python 3.11 or later for the vendor-version reader.
- Python 3.14 or later (`python3.14` or `python3.15` on `PATH`). The flow needs it: its own steps call `orchkit`.

Only Linux was used to check this release. macOS and Windows are untested.

## Install

From the root of a clone of this repository:

```bash
claude plugin marketplace add ./
claude plugin install supespec
```

Start a new session afterwards. To remove the plugin, run `claude plugin uninstall supespec`.

## Usage

In a project that is a git repository with at least one commit, start Claude Code and type:

```text
/supespec:flow
```

The flow reports whether Superpowers and Spec Kit are present, then asks its opening questions. The built-in flows are
`Full`, `Spec to Build`, `Superpowers Only` and `Spec Kit Plan Only`; only those your installed tools can support are
offered. With Superpowers alone, choose `Superpowers Only`: it runs isolate, brainstorm, writing-plans, build and finish.
To continue after `/clear` or in a new session:

```text
/supespec:flow resume
```

To see which agent, model and effort a dispatch would use, without running anything (from the clone root):

```bash
bash plugins/supespec/routing/resolve-route T2 start
```

It prints `supespec:executor-sonnet model=sonnet effort=medium`, plus a `route:` line on stderr.

Permissions, agents, `orchkit` verbs and the routing map are described in the
[plugin README](plugins/supespec/README.md) and the [orchkit README](plugins/supespec/orchkit/README.md).

## Tests

You need `pytest` as well as the requirements above. From the root of a checkout:

```bash
python3 -m pytest tests -q
```

The shell suites under `supespec/` run as part of it. Tests that depend on `specify` or the Superpowers plugin are
written to skip when those are absent; that path was not run for this release. `scripts/t` is a wrapper for use inside a
git repository.

## Known limits

- The supervisor and foreman (`orchkit super`) are tested with fakes and one live probe; no live run of them is
  recorded.
- The `/speckit-implement` build option of the Spec Kit Plan Only flow is untested.
- For this published copy, installing the plugin was checked; a `/supespec:flow` session was not run from it.
- The plan check by a small model is advisory evidence only and never blocks.
- The approval check works from keywords. It does not detect every command that needs a yes; the limits are listed in
  [reference/autonomy.md](plugins/supespec/reference/autonomy.md).
- Some optional features use helper scripts under `~/.claude/tools/` that are not part of this repository (a remote test
  run for `orchkit suite`, resume pricing for the supervisor, wait and session-start helpers for the hooks). Without them
  those extras are skipped.
- "Super-doctrine", named in places, is the author's companion project and is not published here. The supervisor's
  plan-limit hold and job cost readings, and the session records the foreman reads, come from files that only it writes:
  without it nothing is held on a plan limit.
- "docport", used by `orchkit links`, is a separate document server that is not part of this repository. Without it
  there are no Web or LAN links.
- Some comments, the changelog and the specs cite design notes that are not published here.
- Rules and notes marked "operator ruling" or "operator requirement" record the author's own past decisions and ship as
  the plugin's defaults. They are not your approval of anything.
- Some test fixtures are shell commands from the author's real agent sessions, with names and paths replaced.
- Measurements quoted in the documentation (token counts, probe results) were taken by the author on the dates given and
  may differ on your machine and model versions.

More limits are listed in the [plugin README](plugins/supespec/README.md#known-limits).

## License

[MIT](LICENSE). Passages quoted from Superpowers and Spec Kit are covered in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
