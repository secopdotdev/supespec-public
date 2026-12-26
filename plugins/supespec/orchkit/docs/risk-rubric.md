# Risk rubric

A task gets its one per-task review only when it is risky: K1, K3 by a safety term, K5 or K6 holds. K2, K4 and K3 by consumer count alone are advisory: the classifier prints them as `notes=` and they never require a review (a K3 by consumer count still gets the risk executor row). Otherwise its review is skipped (K0), and the whole-branch review covers it. If no branch review is guaranteed for the plan, every task keeps its review. The rubric applies only to a plan that ends in a whole-branch review.

The table below is the one `orchkit classify` uses.

| id | rule |
|---|---|
| K0 | none of the above: the review is skipped and the branch review covers the task |
| K1 | risk content: a built-in word list (send, submit, claim, owner, ownership, lock, token, auth, http, tunnel, proxy, delete, push, restart, secret, credential, irreversible, money, payment, password, oauth, invite, dm, outbound, atomic, deny, denylist, isolation), each also matched with the plain suffix forms s, es, ed, ing, d, whole words only; configured terms extend that list and never replace it; or a configured risk path |
| K2 | advisory, no review: touches 3 or more source files or interfaces (the configured source globs) |
| K3 | load-bearing: its title or goal names a safety boundary (review required); 3 or more later tasks consume its output (advisory, no review, still the risk executor) |
| K4 | advisory, no review: complex: the task text is 250 or more lines, or lists 10 or more test functions, or has 2 or more consuming tasks |
| K5 | its title names a validator, gate or test suite: risk content, so the executor row is executor-sonnet high and the edit is never mechanical |
| K6 | state task: its title or goal names completion, resume, retry or a state predicate (planning rule 19), or a destructive-change word (migrate, migration, migrations, schema, drop, backfill, hook, hooks, resumability, re-entrant, reattempt); a review is required and the executor row is unchanged |

## Classifier

```
orchkit classify --plan <file> --task <id> [--failing <file>] [--conflict <file>] [--json]
```

It reads one task block (the heading `### Task <id>`, or `### R5.<id>` in a progress plan, up to the next such heading) and prints one line:

```
class=M|S|R mechanical=<a|b|c|d|-> review=required(K1,K6)|skipped(K0) [notes=K2,K3,K4] executor=<row agent effort> reviewer=<row agent effort|none>
```

With `--json` it adds the matched terms and paths. A term matches as a whole word, case-insensitive. The classifier errs toward review: a task it cannot parse gives `review=required(parse)` and exit 1.

## Configuration

`[classify]` in `.supespec/orchkit.toml` holds `src_globs` (what counts as a source file for K2), `risk_terms` (extends the built-in K1 word list, never replaces it), `risk_paths` (a match is K1) and `mechanical_paths`.

## Use

The orchestrator runs the classifier before each dispatch and puts the line into the brief. It may raise a task to review and never lowers one. Mechanical edits are described in `mechanical-tier.md`.
