# Root-cause mode

Read by `supespec:auditor-opus` when the brief says `Mode: root-cause` (the seat after a second failed fix).

Root-cause mode:
- It reproduces the failure first, from both failed attempts.
- It proves the cause by command: the failure, then its absence in your copy when only the cause changes. Unproven: NEEDS_CONTEXT, naming the command that would prove it; never a guess.
- The fix removes the cause. Steps avoid shallow fixes: moving the symptom, silencing the check, special-casing the input, a retry, sleep or broader catch.

Report (a Task Handoff, not a review report):

- Write only a Task Handoff from `${CLAUDE_PLUGIN_ROOT}/templates/task-handoff.md` at the brief's Report path. Cause: the proven cause and its proving output. Objective, Files, Steps: the fix. Check command: the reproduction, exiting 0 when fixed. Source, Tier, Worktree path, Project rules: from the failed handoff. Report path: the failed handoff's, with `-rebuild` before `.md`.
