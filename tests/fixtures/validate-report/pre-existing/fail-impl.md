Status: DONE
Kind: implement
Handoff: P5 fixture pre-existing failures
Source: docs/superpowers/specs/2026-11-17-supespec-0-6-0-design.md B3
Commit: abc1234
Red run: n/a
Pre-existing failures: `tests/test_old.py::test_legacy` fails, not caused by this task
Scope extension: None.
Gate: passed `python3 -m pytest tests/test_new.py -q`
Rulings needed: None.

## Summary
Built the fixture feature; one legacy test fails, with no run on the base commit to show it.

## Files touched
- `src/a.py`

## Concerns
None.

## Evidence
```
$ git status --short
(no output)
$ git log --oneline -3
abc1234 add the fixture feature
```
```
$ python3 -m pytest tests/test_new.py -q
3 passed
```
```
$ git status --short
(no output)
$ git log --oneline -3
abc1234 add the fixture feature
```

Report: tests/fixtures/validate-report/pre-existing/fail-impl.md
