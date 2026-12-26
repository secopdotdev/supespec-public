Status: DONE
Kind: review
Verdict: approve
Counts: blocking=0 minor=0 attacks=1
Reviewed: abc1234 against the fixture spec

## Findings
| # | Severity | Finding | File:line | Reproduce | Fix |
|---|---|---|---|---|---|
None.

## Attacks
| # | Attack | Command | Result |
|---|---|---|---|
| A1 | an empty input is rejected | `$ python3 src/a.py /dev/null` | held, exit 1 |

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

Report: tests/fixtures/validate-report/attacks/fail-review.md
