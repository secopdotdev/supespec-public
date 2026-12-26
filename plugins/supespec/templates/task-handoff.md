Handoff: <task name>
Objective: <the outcome in one or two lines; for a plan task its **Goal:** line, else its heading>
Source: <spec section, plan path and task number, or report path the task comes from>
Worktree path: <absolute path> at base <integration sha>
Preflight: before the suite, pwd equals the Worktree path and `git merge-base --is-ancestor <sha> HEAD` holds (<sha> = the sha after `at base`), else NEEDS_CONTEXT
Scratch: .scratch/<task>/ under the Worktree path; <it> is its absolute path (TMPDIR=<it>/tmp, GIT_CEILING_DIRECTORIES=<it>, pytest --basetemp=<it>/bt; never the system temp)
Report path: <repo-relative path; its basename starts with none of report, summary, findings or analysis>
Project rules: <path; default .supespec/project-rules.md>
Constraints: <at most 3 lines, else delete this line>
TDD: yes|no
Test-first: yes|no
Base: <the end of the last validated round (a first round: where the task branch started); else delete this line. validate-report diffs Base..Commit, so a checkpoint commit cannot hide a locked-test edit>
Commit trailer: Task: <task id>; every commit, checkpoints included, ends with this line (git commit -m <title> -m 'Task: <task id>'); else delete this line
Tests: locked <paths; else delete this line>
Rulings: <fresh-seat fix only (executor-routing.md): every ruling; else delete this line>
Checkpoint: before coding list (a) any decision touching an operator ruling the brief does not cover, (b) for profile-then-decide work the best-case saving (top callers' share x expected speedup); then build anyway on your best reading; (a), and (b) under `[checkpoint] min_saving_pct` (<N>, filled by the builder), go to the report's `Rulings needed:`. Never move code across an error-handling boundary (try/except, try/catch, defer/recover, `?`/Result propagation) unless the brief says so.
Checkpoint commits on the task branch are allowed and expected.
Mode: <only in the brief that dispatches the root-cause seat, else delete this line: the word root-cause>
Cause: <root-cause mode only, else delete this line: the proven cause and the command output that proves it>
## Task
<A plan task: paste its block exactly as superpowers task-brief extracts it, and delete everything below this line.>
Tier: T<n> <label> — <reason>
Check command: `$ <command whose exit 0 means done; it also runs the importing files of any Files module others import (grep -rnE '(from|import) (src|tests)[.a-z_]*(\.<stem>\b| import (.*, )?<stem>\b)'; <stem> = file stem, not a dotted path; Go, Rust, JS/TS forms: planning-rules.md rule 18); a full suite only in a clean worktree, never the live checkout; a fix handoff also runs the tests on the GATE TESTS: line orchkit pins <plan> prints>`
Pins: <tests that pin each seam the task changes, repo-relative path with an optional `::name`, or none>
**Files:**
- Create: `<repo-relative path>`
- Modify: `<repo-relative path>`

**Interfaces:**
- Consumes: <names and signatures this task uses, or None.>
- Produces: <names and signatures later tasks rely on, or None.>

**Steps:**
- [ ] **Step 1: Write the failing test and run it to see it fail** (or one line of its own: `No failing test: <reason>`)
- [ ] **Step 2: <implement; one step per finding or fix-definition item>**
- [ ] **Step 3: Run the Check command and paste its output in the report**
- [ ] **Step 4: Commit the named files with `git add <path>` and a descriptive title (`WIP:` is for checkpoints only)** (delete when the brief says not to commit)

**Attack list:**
- <review briefs only, else delete this block: one attack per line; the report logs each in its Attacks table>
