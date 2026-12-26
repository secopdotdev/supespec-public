# Status vocabulary and states

Two layers, never mixed.

## Report status (supespec)

Line 1 of every agent report: `Status: DONE`, `DONE_WITH_CONCERNS`, `BLOCKED` or `NEEDS_CONTEXT`.
`orchkit agent finished` decides a report by running supespec's `scripts/validate-report`
(`python3 -I`, resolved from `roots.package_root().parent / "scripts" / "validate-report"`):
exit 0 finished, 1 invalid, 2 validator error (both not finished).

`State: handoff` (header line, only with `Status: DONE_WITH_CONCERNS`) means relaunch a fresh session
on the same plan; never dispatch a review. `agent finished` reports such a report as finished and says so.

The old first lines `MERGE READY`, `MERGED`, `HANDOFF READY`, `BLOCKED` and `WAITING ON` are still
accepted by `agent finished orchestrator` for one release and print a deprecation note.

## Orchestrator state (STATE.md)

`Status: building | waiting | handoff | blocked | merged` in STATE.md (and the `MERGE READY` phase) is
orchestrator progress, checked by `orchkit state check`. It is a separate layer from the report codes
above: STATE `handoff` is the same relaunch-no-review signal, STATE `blocked` is not a report `BLOCKED`.
