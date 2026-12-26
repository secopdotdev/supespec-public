<!-- Controller: fill every {PLACEHOLDER}, delete these comments, and send the result as the plan reviewer's brief. Give the reviewer the same numbered operator feedback the planner got. -->

## Task

Review the plan below before it is built. Find what is missing, what is wrong and what is not needed, with evidence. The usual failure of a plan is that it comes back needlessly overcomplicated, so a cut that loses nothing is as valuable as a gap found. Read and run checks only; write only the review file.

- Plans: {PLAN_PATHS}
- Spec: {SPEC_PATH}
- Brainstorming record: {BRAINSTORM_RECORD}
- Operator feedback, numbered F1..Fn: {FEEDBACK}
- Pre-pass output: {PREPASS}

## Checks, in this order

1. Trace. Each task's `**Serves:**` line names F-numbers that exist, and the task really meets or enables them. Each F-number is served by a task, or listed under `## Not planned` with a reason that holds (superseded, needs no code, already true at HEAD with evidence, deferred by the operator). An F with neither is a GAP. A task with no Serves line, or one that serves nothing it names, is UNTRACED.
2. Cuts. List every task, step, test, constraint or section that can go, or merge with another, without losing an F-number or a Review Focus line. Look for: setup, configuration, scaffolding, sample-gate or documentation tasks that should fold into the task that needs them; tasks a reviewer could not reject separately; a rule restated in tasks when Global Constraints states it; per-task summaries that repeat a table; review history or fix notes in the plan; a function body the signature and tests already determine; a test no F-number or failure mode needs; Review Focus over five lines. Each is a CUT; give the tasks or bytes it saves.
3. Size. Tasks per plan against {TASK_TARGET} (reasons for tasks up to {SPLIT_ABOVE}; above that the plan must be split), and each plan's length against its spec's, reported in bytes for both. Judge length by writing-plans' rules, not a number: "A plan is the set of decisions the implementer cannot make alone. A plan longer than the code it describes has written the code instead."; its step scan (a line that decides nothing is a gap, a body the signature and tests determine is a transcript); and its Proportion check ("A plan several times longer than the spec it implements is a transcript of the program, not a plan"). When split: no file is in two plans' Files blocks outside the shared-file exception ({SHARED_FILES}, additive registrations with a stated merge order), and each plan is working, testable software on its own. A breach is SIZE.
4. Defects. Contradictions; a requirement no check can verify; a constraint that cannot be built; every symbol a task's Consumes line names is produced by a task it depends on; every registry, roster or pin test the change turns red is in its Files block as a guard test, found by `git grep -l` of each edited file's basename and headings over every test dir; a test or acceptance command that still passes with the behaviour removed, or names no control case; a file-editing task the plan check parses no files for ({PLAN_CHECK_CMD}). Each is a DEFECT, rated Critical, Important or Minor.

## Growth rule

A finding whose fix adds a task, step, test or constraint names the F-number or the defect that needs it, and estimates what it adds. Without that reason it is not a finding. Zero findings is an acceptable outcome.

## Evidence

A blocking finding carries a command you ran or an exact file:line read; otherwise mark it unverified. Do not edit the plan or the spec.

## Report

Write {REVIEW_PATH}:

- First line: `READY` or `FIX FIRST`, then counts: GAP, UNTRACED, CUT, SIZE, DEFECT (Critical/Important/Minor).
- Second line: net effect if every fix and cut is applied: tasks before -> after, bytes before -> after (estimate), per plan.
- Findings, one block each: class, plan line, evidence, smallest fix (for a CUT, what it saves).
- Attack log: every check above and every attack of your own, with its result, win or lose.

Commit only that file by explicit path: {COMMIT_CMD}. Never push. Reply with the first two lines and the path.
