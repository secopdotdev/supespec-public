# Orchestration lessons

On-demand. Each line is measured in one pilot project unless marked thin; none is a hard rule beyond the agent rules.

- Dispatch: pass an agent's `model` and `effort` together, always. A dispatch that kept the effort and dropped the model ran Sonnet at max effort, about 6x the cost (5 reviews).
- Branch review: give the two seats disjoint parts of the diff, the risky-task diffs to the Opus seat and the rest to the `review` seat. Evidence is thin (4 branches, one rater).
- Tests: a test that fails in the full run but passes alone is a state-leak or order-dependence suspect, not a pass, unless it is on the known-flake list. Bound parallel test workers by memory as well as CPU.
- Tests: no test asserts an elapsed-time bound; it flakes under parallel load. Assert the work done.
- Hosts: admit a heavy job against what running jobs have reserved, not their current usage, and give every long job a memory cap. Several heavy jobs started close together stopped one host.
- Subagent context: a subagent loads the project `CLAUDE.md` whatever the brief says (about 80% of a 26-31K-token start in one project). Do not tell it to read `CLAUDE.md`, a playbook or other plans; the brief carries the task, file list and gate. Keep `CLAUDE.md` to invariants, failure modes and commands.
