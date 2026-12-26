# Executor routing (the one place; first matching row wins)

Scope: a plan task's first build dispatch only. Fix, fix-wave, escalation and diagnosis dispatches route by their own rows in the routing map, never by this list.

Traits of a task: `exact_text` (the brief holds the exact text: doc, pin, count and evidence edits, transcription, same-shape batches, no code-writing judgment), `risky` and `load_bearing` (the definitions at the end of `review-protocol.md`), `complex` (250+ line task block, or 3+ files or interfaces; otherwise simple), `test_first_no` (the handoff says `Test-first: no`).

| # | Condition | Seats |
|---|---|---|
| 1 | `exact_text and (risky or load_bearing)` | one seat: `supespec:executor-sonnet` high |
| 2 | `exact_text` | one seat: `supespec:executor-haiku` medium |
| 3 | `complex and load_bearing and not test_first_no` | test seat `supespec:executor-opus` high, build seat `supespec:executor-sonnet` high |
| 4 | `complex and risky and not test_first_no` | one seat: `supespec:executor-sonnet` high |
| 5 | `complex and not test_first_no` | test seat `supespec:executor-sonnet` high, build seat `supespec:executor-sonnet` medium |
| 6 | `test_first_no or (not complex and (risky or load_bearing))` | one seat: `supespec:executor-sonnet` high |
| 7 | `True` | one seat: `supespec:executor-sonnet` medium |

Sonnet high is `resolve-route T4 start`, Sonnet medium is `resolve-route T3 start`; the Opus test seat and Haiku are named by hand. Code work is never on Haiku. A two-seat row is `Test-first: yes`: the test seat writes the failing tests, the build seat gets `Tests: locked <paths>`. The test seat's handoff carries `Test-first: yes` and `Constraints: Test seat`; that is executor-opus's test-seat mode, its only start seat. A fresh build handoff to it still gets NEEDS_CONTEXT.

Fix rounds (operator ruling 2026-11-18; the one place): a review finding about the code resumes the build seat, tests still locked; a finding about the tests themselves (weak or gameable) resumes the test seat to fix them, then the build seat reruns against them; a one-seat task resumes its one executor. A fix seat takes at most 8 items; a longer list is split across fix rounds. Each fix round then gets the scoped re-review of `reference/review-protocol.md`. Every resumed seat's handoff carries `Base` = the end of the last validated round, so a validated sibling seat's commits are not its own diff and an unvalidated round's commits still are. A build that fails its locked tests is re-dispatched at high with the same locked tests, then the debugger and root-cause rows. Fresh seat: a seat at about 150k+ context, idle 5 minutes+, is replaced by a fresh seat of the same route, its handoff carrying the locked tests and `Rulings:` (every ruling: operator and controller `Ruling:` lines, or `none`), and is not dispatched without it; else resume.

Test-seat handoff rules (moved here from the orchestrator body): the test seat runs the pinning tests on BASE, lists each pre-existing failure for the controller's ruling, writes failing tests and signatures (no implementation) and commits them with a `Red run`; the build seat gets `Tests: locked <paths>` (new tests, every pinning test) and `TDD: yes`.
