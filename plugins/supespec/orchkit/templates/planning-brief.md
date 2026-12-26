<!-- Controller: fill every {PLACEHOLDER}, delete these comments, and send the result as the planner's brief. Use "Revision round" in place of "Task" when revising an existing plan after a review. -->

## Task

Write the implementation plan for the spec below: the smallest set of tasks that meets every operator feedback item in this brief. Invoke `superpowers:writing-plans` with the Skill tool and follow it. Docs only: no code edits, no test runs beyond the plan check.

- Repo and branch: {REPO} on {BRANCH}
- Spec: {SPEC_PATH}
- Plan: {PLAN_PATH} (a split adds `-a`, `-b`, ... before `.md`)
- Brainstorming record: {BRAINSTORM_RECORD}
<!-- The design doc path from the brainstorming session and its goals, non-goals and anti-goals, or "none". -->

## Operator feedback (all of it)

<!-- Paste every operator message about this work verbatim. For each question you asked, give the question and the answer, verbatim or as your one-line summary marked "summary:". Number the items F1, F2, ... in the order they were given, and cite the source of each (file and section, or "chat, date"). Mark an item a later one replaced "superseded by Fk". There is no length limit: leave nothing out because it looks minor, and add nothing the operator did not say. -->

{OPERATOR_FEEDBACK}

## This plugin's defaults for planning

- The planner gets all of the user's feedback, or the main session's summary of the questions asked and answered, and the brainstorming session if there was one.
- A plan that would go well over 12 tasks is split into separate plans whose tasks do not collide.
- Keep the plan simple: the usual failure is a plan that is needlessly overcomplicated.

## Rules for this plan

- Every task has a `**Serves:**` line with the F-numbers it meets or directly enables. A task that serves none stays out of the plan and goes in your report as an extra.
- Every F-number is served by a task or listed once under `## Not planned` with one reason: superseded by Fk, needs no code, already true at HEAD (with the evidence), or deferred by the operator.
- Size: up to {TASK_TARGET} tasks per plan needs no reason; above {TASK_TARGET} and up to {SPLIT_ABOVE}, one reason line per task above {TASK_TARGET} in your report; above {SPLIT_ABOVE}, split. Defaults: 12 and 15.
- Split: separate plans whose tasks touch disjoint files, each producing working, testable software on its own. Shared-file exception: {SHARED_FILES} may appear in more than one plan only for additive registrations (a row, a key, a roster entry); each such plan names the plans it merges after. Any other file two plans need goes to one plan, or into your report as a question.
- Length: writing-plans sets it, with no number: "A plan is the set of decisions the implementer cannot make alone. A plan longer than the code it describes has written the code instead." Run its step scan and its Proportion check on every plan.
- Files: the skill's `**Files:**` block, one `- Create:` / `- Modify:` / `- Test:` line per path, so the plan check can read it.
- Every named test and acceptance command fails with the behaviour removed and names a control case.
- Each rule once, in Global Constraints. Review Focus at most five lines. The plan holds current decisions only; reviews, fix notes and question-and-answer history stay in their own files.
- Questions you cannot settle from the feedback go in your report with the options and your recommendation; do not plan them.

## Constraints

- Sources: the spec, the code the plan touches, and these documents: {SOURCES}
- Files you may write: the plan path above (and its split siblings) only.
- Off-limits: {OFF_LIMITS}
- Known-failing tests: {KNOWN_FAILING}
- Scratch: {SCRATCH} (set TMPDIR to its `tmp` and pytest `--basetemp` to its `bt`)
- Commit by explicit path: {COMMIT_CMD}. Never push. Never stage everything.

## Exit check

- {PLAN_CHECK_CMD} exits 0 on each plan, and parses the files of every task that edits files.
- Every task has a Serves line; every F-number appears in a Serves line or in Not planned.
- Split plans: {SHARED_FILE_CMD} on all of them prints no file in two plans outside {SHARED_FILES}; move any other to one plan or put it in your report as a question.
- Greps, each miss fixed in the plan: `grep -c '<name>' <plan>` per name a feedback item lists; `grep -rn '<what the item names>' {CODE_DIRS}` for every code path that does it; `grep -rl '<name>' {CODE_DIRS} tests` per deleted, renamed or merged name (each hit in a Files block or given a reason); `git grep -l '<basename>' -- <every test dir>` per edited file and edited heading (each hit in a Files block as a guard test); `grep -rl '<sibling name>' tests` per new module, setting or queue kind (each roster, layout or default pin test in a Files block); `grep -n '<KEY>' {SETTINGS_REGISTRY}` per new setting (an existing key is a default change).
<!-- SHARED_FILE_CMD: the command that lists files named in more than one plan's Files blocks. CODE_DIRS: the source directories and entry scripts. SETTINGS_REGISTRY: the file that registers settings keys. -->

## Report

First line: DONE | DONE_WITH_CONCERNS | BLOCKED | NEEDS_CONTEXT. Then per plan `Size: plan=<path> tasks=<n> bytes=<b> spec_bytes=<s>`, a task table (task, one-line objective, F-numbers served, flagged `side` when it serves only an incidental approval), the self-review result (not in the plan), the commit, the Not planned list, extras not added, reason lines for tasks above the target, and questions for the operator. At most {REPORT_WORDS} words.

## Revision round

<!-- Use in place of "Task" for a fix round; keep every other section, with the same F list. -->

Revise {PLAN_PATH} after its review {REVIEW_PATH}. For each finding, check it against the plan, the spec, the feedback above and the code before you change anything.

- Apply every CUT that loses no F-number.
- Fix each GAP, SIZE and DEFECT finding that holds, with the smallest change.
- A change that adds a task, test or constraint names the F-number or defect that needs it. A finding that would grow the plan without one is rejected with that reason.
- Minor findings: fix only when the fix is clear and does not grow the plan; otherwise reject them in the review file, not in the plan.
- Append to the review file one line per finding: fixed, cut or rejected, with the reason. The plan gets no fix notes.
- Report the task count and bytes before and after, per plan.
