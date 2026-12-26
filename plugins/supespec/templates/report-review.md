Status: DONE|DONE_WITH_CONCERNS|BLOCKED|NEEDS_CONTEXT
Kind: review
Verdict: approve|approve with fixes|reject
Counts: blocking=<n> minor=<n> attacks=<n>
Reviewed: <sha or base..head> against <spec section or brief path>

## Findings
<Zero findings is a valid result: keep the header row and write None. under it.>
| # | Severity | Finding | File:line | Reproduce | Fix |
|---|---|---|---|---|---|
| F1 | <blocking or minor> | <what is wrong and why it matters> | `<path>:<line>` | `$ <command>` (required when blocking) | <smallest fix> |

## Attacks
<At least one row, or replace the table with the line: Attacks: none enumerated>
| # | Attack | Command | Result |
|---|---|---|---|
| A1 | <attack-list item or Review Focus line> | `$ <command>` | <held, or the finding it produced> |

Mutants: <test-first tasks: each mutation, killed or survived; else n/a>
Rulings needed: <None., or each ruling the controller must make>

## Evidence
```
$ git status --short
<verbatim output, or (no output)>
$ git log --oneline -3
<verbatim output>
```
```
$ <each command a blocking finding cites>
<verbatim output, or (no output)>
```
```
$ git status --short
<verbatim output, or (no output)>
$ git log --oneline -3
<verbatim output>
```

Report: <repo-relative path>
