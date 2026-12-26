Status: DONE
Kind: implement
Handoff: P5 fixture pre-existing failures
Source: docs/superpowers/specs/2026-11-17-supespec-0-6-0-design.md B3
Commit: abc1234
Red run: n/a
Pre-existing failures: `tests/test_old.py::test_legacy` fails on BASE too
Scope extension: None.
Gate: passed `python3 -m pytest tests/test_new.py -q`
Rulings needed: None.

## Summary
Built the fixture feature; one legacy test already fails on the base commit.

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
$ cd /tmp/fixture-base-checkout && python3 -m pytest tests/test_old.py -q
FAILED tests/test_old.py::test_legacy - assert 0
1 failed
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

Report: tests/fixtures/validate-report/pre-existing/pass-impl.md
