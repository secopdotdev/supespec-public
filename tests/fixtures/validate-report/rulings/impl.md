Status: DONE_WITH_CONCERNS
Kind: implement
Handoff: P5 fixture rulings line
Source: docs/superpowers/specs/2026-11-17-supespec-0-6-0-design.md B3
Commit: abc1234
Red run: n/a
Pre-existing failures: None.
Scope extension: None.
Gate: passed `python3 -m pytest tests/ -q`
Rulings needed: keep the legacy flag; drop the old alias

## Summary
Built the fixture feature; two rulings are open.

## Files touched
- `src/a.py`

## Concerns
Two rulings are needed from the controller.

## Evidence
```
$ git status --short
(no output)
$ git log --oneline -3
abc1234 add the fixture feature
```
```
$ python3 -m pytest tests/ -q
12 passed
```
```
$ git status --short
(no output)
$ git log --oneline -3
abc1234 add the fixture feature
```

Report: tests/fixtures/validate-report/rulings/impl.md
