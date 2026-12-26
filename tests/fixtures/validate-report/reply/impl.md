Status: DONE
Kind: implement
Handoff: P5 fixture reply cap
Source: docs/superpowers/specs/2026-11-17-supespec-0-6-0-design.md B3
Commit: abc1234
Red run: n/a
Pre-existing failures: None.
Scope extension: None.
Gate: passed `python3 -m pytest tests/ -q`
Rulings needed: None.

## Summary
Built the fixture feature.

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
$ python3 -m pytest tests/ -q
12 passed
```
```
$ git status --short
(no output)
$ git log --oneline -3
abc1234 add the fixture feature
```

Report: tests/fixtures/validate-report/reply/impl.md
