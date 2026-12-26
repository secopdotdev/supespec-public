# Quickstart: Validating the supespec Flow Plugin

This is a validation/run guide, not an implementation guide — it documents runnable scenarios that
prove the feature works end-to-end once built. Implementation steps belong in `tasks.md`
(Phase 2, not yet generated). Full acceptance-test definitions are design §10; this quickstart
gives the commands to actually run them.

## Prerequisites

- Claude Code CLI installed, with Superpowers 6.4.1 and Spec Kit 1.0.6 available as the Assumptions
  section of `spec.md` specifies (these are the versions the design measured and the acceptance
  tests run against).
- This repo checked out; run all commands from the repo root
  (wherever the checkout lives; never hardcode the path in a script).
- The live run (Live-Run Load Mode, ruled: marketplace install) installs the plugin from this
  checkout's marketplace: `claude plugin marketplace add <this checkout>` then
  `claude plugin install supespec@supespec`, run by the operator (the harness
  `supespec/live-run/make-scratch-repo.sh` prints both commands and installs nothing). For local
  iteration during development, `--plugin-dir plugins/supespec` remains the loop (never
  `claude plugin install`/`claude plugin marketplace add` during development, per Hard Limits).

## Scenario 1 — `flow-next` unit-level validation (no agent session needed)

Proves the script's own contract (`contracts/flow-next-cli.md`) independent of any Claude Code
session:

```bash
cd <this checkout>
bash supespec/flow-next/tests/test_flow-next.sh
```

Expected: exit `0`, every assertion `PASS` (style matches
`supespec/git-validate/test-validate-branch.sh`'s own assertion-table output). This also runs
under the repo-wide suite:

```bash
python3 -m pytest tests/test_bash_suites.py -k flow_next -v
```

## Scenario 2 — Install and Uninstall (T1, design §10)

Proves the plugin installs cleanly, its file hashes are stable, and the two host-behavior
assumptions hold (AskUserQuestion In Plugin Skill Unverified, NB5; Vendor Detection Unverified,
NF-3) plus the Research §1 residual permission-prompt check recommended above:

```bash
# Live run: install from the marketplace (Live-Run Load Mode); the operator runs these two commands
# in an isolated HOME/test environment, per design §10 (--plugin-dir stays the development loop):
claude plugin marketplace add "$(git rev-parse --show-toplevel)"
claude plugin install supespec@supespec
# then start a session in the scratch repo the live-run harness created, with auto-update off
# for this process (DISABLE_AUTOUPDATER=1, the Phase 8 preamble's vendor-stability rule; the harness
# prints and records the same command):
DISABLE_AUTOUPDATER=1 claude
# Interactively: /supespec:flow "a small test idea"
# Confirm: the opening screen appears, an AskUserQuestion-style prompt is used (or its markdown
# fallback, per design §12), and no permission prompt beyond the initial skill invocation appears
# when the skill runs flow-next/grep/awk (Research §1's open item).
```

Expected: two-command install and one-command uninstall (Two-Command Install and Clean Uninstall,
SC-001) leave no trace outside `docs/supespec/flows/` (which is user data and persists by design).

## Scenario 3 — Not Invoked (T2, design §10)

Proves the plugin is inert until the operator explicitly runs `/supespec:flow`:

```bash
claude --plugin-dir plugins/supespec
# Do NOT invoke /supespec:flow. Run a stock Superpowers or Spec Kit skill instead
# (e.g. /speckit-specify) and confirm it behaves identically to an install without this plugin.
```

Expected: no hook fires, no subagent from this plugin runs (its 11 agent descriptions are only listed), stock vendor flows are byte-for-byte
unchanged (Zero Passive Footprint).

## Scenario 4 — Bridge Acceptance (T3, design §10) — exercises FR-051/FR-052/FR-064

Run the Bridge Seam (S3) against a real, already-planned feature (this repo has two candidates:
`specs/005-scoped-context-guard-hook/` and `specs/007-sdd-bridge-activation/`):

```bash
# Inside the flow, once it reaches the Bridge Seam for one of these features:
# 1. flow-next reports NEXT/ASK per contracts/flow-next-cli.md
# 2. The Sliceability and Coverage Gate runs using the vendor's exact regex
#    (Sliceability Check Uses Vendor Regex Byte-For-Byte, FR-064) — verify independently:
awk '/^#+[ \t]+Task[ \t]+[0-9]+/{n++} END{print n+0}' specs/007-sdd-bridge-activation/007-sdd-bridge-activation-sdd-plan.md
# 3. The Haiku Plan Check (FR-052) dispatches once, unconditionally, and its verdict appears
#    at the plan review question (FR-031) — confirm the dispatch's model is the one resolved by `resolve-route flow plan-check` (`supespec:lookup-haiku` on haiku at medium on the default map):
#    inspect the transcript / dispatch log for the general-purpose subagent call.
```

Expected: `K` from the `awk` command above matches what the flow's own gate reports; the Haiku
Plan Check verdict is visible at the plan review question 100% of the time (Haiku Plan Check
Verdict Always Shown, SC-010).

## Scenario 5 — Change Size Classification worked examples (SC-013)

Reproduces the three worked examples design §14.4.1/§14.4 and
`research/round25-conditional-flows/20-rerun-recommender-v3.md` §6 already define, using
`flow-next --measure-rerun` directly:

```bash
plugins/supespec/skills/flow/scripts/flow-next specs/<feature>/ docs/supespec/flows/<record>.md --measure-rerun
```

Expected: measured size class and recommended re-run set match each of the three documented
examples (content-level spec change from plan review; minor spec change from a CRITICAL analyze
finding; structural tasks change from an operator-initiated go-back) — Re-Run Size Classification
Matches Worked Examples (SC-013).

## Scenario 6 — Drift Test (T7, design §9)

Proves the drift test fails on a mutated vendor copy and passes on stock, on all three cases
(nothing / wrong / right per this project's Verification Discipline):

```bash
# Against the pinned Superpowers commit CI already provisions (.github/workflows/ci.yml,
# SUPERPOWERS_PIN_SHA): run the drift test unmodified (expect PASS), then against a locally
# mutated copy of scripts/task-brief with the regex changed (expect FAIL), then against no
# vendor install at all (expect the test's own defined "nothing" behavior, not a silent skip —
# per this project's CI doctrine, a skip here is a defect).
```

Expected: three distinct, correctly-labeled outcomes (negative result / broken check / pass),
never conflated as one "nonzero," per Verification Discipline.

## Scenario 7 — Model Guidance Lines (SC-014) — exercises FR-067/FR-068, Amendment 2026-09-26 round 26

```bash
# Unit-level (no agent session needed) — flow-next's own suite covers the round-26 cases:
bash supespec/flow-next/tests/test_flow-next.sh   # see contracts/flow-next-cli.md's Testing contract addition
```

Then, in a live flow session on the Full flow:

1. At the first solution-design stage this run executes (`brainstorm`, or `specify`/`plan`/
   `writing-plans` on a mid-flow start under Propose One Start Point, D53), confirm `flow-next`'s
   stdout carries a second line prefixed `model-guidance:` recommending `/model opus` (exact text,
   `contracts/flow-next-cli.md`), and that the flow records `model-guidance: shown` in that stage
   row's `Note` in the flow record (`docs/supespec/flows/<record>.md`).
2. Confirm the line does NOT repeat on the next `flow-next` invocation for the same stage, once that
   row's `Note` carries `model-guidance: shown`.
2a. Round-26 remediation (third-reviewer finding Q13): with the line shown on `brainstorm`, skip
   `brainstorm` so the next design stage is `specify`; confirm the line does NOT re-emit on
   `specify`, because `flow-next` now checks every design-stage row, not only the one it is about to
   report.
3. At the Build Seam (S4), when the plan review answer is "approve and build with SDD" (stage row
   named `build`), confirm the build-point `model-guidance:` line appears exactly once, naming SDD's
   own Model Selection, its final whole-branch review on the most capable model, and its fix-round
   4–5 escalation.
4. Repeat step 3, choosing "build another way" with `/speckit-implement` or `executing-plans`
   instead of SDD; confirm NO `model-guidance:` line appears (stage row named `implement` or
   `executing-plans` — Build Path Recorded By Stage Name, FR-071).

Expected: both lines appear exactly where design §15.2 and `contracts/flow-next-cli.md` specify,
never repeat once shown, never appear on a non-SDD build path, and each is recorded as shown in its
stage row's `Note` — Model Guidance Emitted Exactly Where Specified (SC-014).

## Scenario 8 — Scripted Plan Check and Headless Haiku Plan Check Acceptance (SC-015, SC-017) — exercises FR-070, FR-072

**Scripted plan-check mode (FR-072, round-26 remediation)** — no agent session needed; deterministic,
part of `flow-next`'s own bash suite:

```bash
plugins/supespec/skills/flow/scripts/flow-next specs/<feature>/ docs/supespec/flows/<record>.md --plan-check
bash supespec/flow-next/tests/test_flow-next.sh   # includes the C1/C2 real-content-trap fixtures
```

Expected: `PLAN-CHECK-C1`/`PLAN-CHECK-C2` lines per task, matching the probe's recommended rule
(`research/round26-flow-adversarial-review/11-plan-check-script-probe.md`); 100% of the bash suite's
plan-check tests pass, including the real-content traps (a fenced example task heading, a
self-referencing task title, soft-wrapped continuation lines, a cross-task TDD split, the exact
exemption marker, and a planted defect flagged under the wrong criterion, which MUST fail) plus a
real repo plan — Scripted Plan Check Decides Deterministically (SC-017).

**Headless Haiku Plan Check acceptance (FR-070, narrowed)** — uses the non-stalling invocation shape
proven by execution in `research/round26-flow-adversarial-review/06-headless-plan-check-probe.md`
(Research §5/R-a): the check's prompt plus the fixture plan and the relevant `spec.md`/`tasks.md`
excerpts, all inlined into one document, piped on stdin, with all tools disabled so the run cannot
stall on a permission prompt, run 3 times (round-26 remediation: Acceptance Run Count):

```bash
for i in 1 2 3; do
  cat <fixture-prompt-with-plan-spec-tasks-inlined>.txt | \
    claude -p --model haiku --tools "" --output-format json | tee run-$i.json
done
```

The fixture (Haiku Plan Check Headless Acceptance, FR-070) now contains: one task exempted with a
justified `No failing test: <reason>` line, one task exempted with an unjustified one, one Invented
Item that is grounded in the supplied inputs, and one that is ungrounded — the C1/C2 planted defects
moved to the scripted mode above.

Expected: all 3 runs' JSON `plan-check:` output flags exactly the unjustified reason and the
ungrounded Invented Item, each under the correct category (`exemption-unjustified` / `ungrounded`),
flags neither the justified reason nor the grounded item — Planted Plan Defects All Flagged
(SC-015). Verdicts across the 3 runs are compared mechanically. Verbatim output from all 3 runs is
saved as Build-phase evidence for operator review at Verify (design §15.4/§15.9's own acceptance
rule).

## Scenario 9 — Constitution Carry Disclosed (SC-016) — exercises FR-050, design §15.5

On a Superpowers Only run in a repo with a filled-in `.specify/memory/constitution.md`:

1. Confirm the `writing-plans` stage row's `Note` (`docs/supespec/flows/<record>.md`) contains
   `constitution-carried: <principle names>`, joined with `; ` to any other `Note` convention on
   that row (e.g. a `model-guidance: shown` note from Scenario 7).
2. Confirm the flow's next operator-facing message names the carry, the same way Conditional
   Constitution Stage (FR-014) already discloses its own skip.
3. Repeat step 1 and 2 on a Full flow run where the operator answered "Superpowers-native
   writing-plans" at the Brainstorm-to-Specify Seam (S1) — Operator Question (FR-023): the same
   carry and disclosure MUST occur there too (Constitution Carried Into Writing-Plans, FR-050;
   `/speckit-analyze` finding U2).

Expected: in every run exercised in testing that reaches writing-plans with a filled-in
constitution, whichever flow or path got it there, both the `Note` and the operator message
disclose the carry — Constitution Carry Always Disclosed (SC-016).

## What "done" looks like for Phase 1

Every scenario above is runnable once `tasks.md` (Phase 2) is generated and Build produces the
files this plan's Project Structure names. This quickstart does not itself prove the feature
works — it is the checklist for someone doing that proof later, pointed at the exact commands and
expected outcomes, with no implementation code duplicated here.
