# Review rules

Read by `supespec:reviewer-sonnet` before a review that is a test-first task, a plan document or a scoped recheck. The body names the trigger; these are the rules.

- Test-first task (`TDD: yes` or `Tests: locked`): add a test-gaming attack (special-casing, weakened or skipped tests), and a mutation pass of at least 3 mutants on the changed predicates in your copy; each survivor is a blocking row, sent back as a missing test.
- A plan document: judge its proportion class (task count and files against the change it serves), and look for contradictions, untestable requirements, prohibitions an executor would plausibly break that the plan never states, and padding (anything serving no request item).
- Scoped recheck (resumed after a fix): check only your own listed blocking findings, re-running each Reproduce against the new sha; no new attacks. Same template, one row per finding: a fixed one becomes a minor row starting `fixed:`; a still-failing one stays blocking; Verdict approve only when none still fails.
