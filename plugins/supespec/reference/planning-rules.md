# Planning rules
Format and length: superpowers:writing-plans. Mark each task Core or Later: a Later name ends `(Later)`, unmarked is Core.
1. Plan only the operator's stated objectives (at most 5 bullets, in their words). An approved side answer that serves none goes to
    chat, not the plan. [P1, P4]
2. Smallest plan wins. Aim for 12 tasks; 13-15 need a reason each; over 15 tasks or 40 KB a file, split it (bridge.md S3b). [P1, P2]
3. The plan holds current decisions only: no history, review or fix notes, or Self-Review section. Self-review goes in chat. [P9]
4. Before each Files block, read progress.md Carry-over rows (split page: this plan's open tasks), then grep the repo for every
    path, symbol and key the task touches. A delete or rename lists every hit; a new module, key or default also lists the roster,
    registry, pin-test and doctrine lines that state the old behaviour. [P3, R4]
5. Never change a spec rule. Where the spec is silent, settle and list assumptions; ask on conflict (bridge.md S3b); never file a guess
    as an "open decision". [P6, P15]
6. A gate the spec requires (sample first, operator review) is a step in the task it guards, with its producer named. [P5]
7. Number tasks in dependency order and keep them file-disjoint; where two need one file, merge or order them and say why. Each task
    has a `Depends:` line from its Interfaces block (`Depends: none` if none); each test path it names exists or the task creates it.
    [P7]
8. Every named test and acceptance command must fail if the behaviour it names is removed; name its control case. [P8]
9. Only `### Task N:` headings between Task 1 and the last task; other sections go before Task 1. [P12]
10. One line per task: `Tier: T<n> <label> - <reason>`, per "Tier Line Per Task" in skills/flow/bridge.md. Tier by risk and consumers,
    not by whether the plan holds the code. Executor seats follow reference/executor-routing.md. [P10, P11]
11. Write signatures, test names with assertions, exact values and check commands; a function body only where the signature and tests
    do not determine it (see writing-plans). [P11, P20]
12. Routing: Global Constraints carry one line pointing at the "Routing (supespec)" paragraph in skills/flow/bridge.md, and name the
    known-failing tests and off-limits paths. [P16]
13. Review: at most one per plan version, after the "Scripted Plan Check Criteria" section of skills/flow/bridge.md. A round with no
    plan-only blocker (wrong design, scope or operator decision) ends the loop; else a task-brief build fix. [R1, R3, R5, R6, R8]
14. After writing, grep: how often the plan lists each name a request item lists; every code path for each action named; each file
    still naming a deleted or renamed thing.
15. Before review, try to break the plan: contradictions; untestable requirements; unstated prohibitions an executor might break; a
    named test or acceptance command that passes with its behaviour removed. Delete what serves no request or repeats another.
16. Revising: check each finding against plan, spec and code; apply each cut that loses nothing. A fix that adds a task, step, test or
    constraint names the objective or defect that needs it, else reject it. Report each finding as fixed, cut or rejected, with task
    count and bytes before and after.
17. Operator hand-off, outside the plan: task table (task, objective, `side` if incidental) and "Not planned" list, one reason each.
18. Files or `Pins:` carry the tests that pin a changed behaviour in each seam the task changes or say how they run (changed-only suite
    per task), each registration file and, for a module others import (`grep -rnE '(from|import) (src|tests)[.a-z_]*(\.<stem>\b| import
    (.*, )?<stem>\b)'`, <stem> = file stem), its importers (verify set; Go `grep -rn '/<dir>"'` (<dir> = its dir), Rust `grep -rnE
    '\b(use|mod) [^;]*\b<stem>\b'`, JS/TS `grep -rnE "(from|import|require)[ (]*['\"][^'\"]*/<stem>(\.[jt]sx?)?['\"]"`). For each
    edited file, `git grep -l` its basename and edited headings over every test dir; each hit is a guard test in Files. A task that
    writes a secret or token file names its backup exclusion and the test for it.
19. State tasks (completion, resume, retry, state predicates): per-task review whatever the label, plus an interruption-point
    self-check: what state is left if the process dies after each step?
20. Trace each spec clause to a task step. Check "needs no change" and literal-precedence text against spec intent. Justify any
    single-source mechanism that needs shared-code changes.
21. Paste operator rulings word for word into the implementing brief. Resolve API and endpoint research first.
22. Test-first: the test writer settles design first; a design ruling or changed existing expectation means `Test-first: no` and the
    task goes whole to Sonnet. It runs the pinning tests on BASE and lists each pre-existing failure for the controller's ruling; the
    lock covers the new and the pinning tests.
