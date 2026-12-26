Status: DONE
Kind: review
Verdict: approve
Counts: blocking=0 minor=0 attacks=3
Reviewed: abc1234 against the fixture spec

## Findings
| # | Severity | Finding | File:line | Reproduce | Fix |
|---|---|---|---|---|---|
None.

## Attacks
| # | Attack | Command | Result |
|---|---|---|---|
| A1 | an empty input is rejected | `$ python3 src/a.py /dev/null` | held, exit 1 |
| A2 | a rename of a locked path counts as touched | `$ git diff --name-only --no-renames HEAD~1..HEAD` | held, both names listed |
| A3 | Unreadable record on resume | `$ python3 src/a.py corrupt.json` | held, asks the operator |

Mutants: n/a
Rulings needed: None.

## Evidence
```
$ git status --short
(no output)
$ git log --oneline -3
abc1234 add the fixture feature
```
```
$ python3 src/a.py /dev/null
exit 1
```
```
$ git status --short
(no output)
$ git log --oneline -3
abc1234 add the fixture feature
```

Report: tests/fixtures/validate-report/attacks/pass-review.md
