Status: DONE
Kind: implement
Handoff: P5 fixture locked tests
Source: docs/superpowers/specs/2026-11-17-supespec-0-6-0-design.md B3
Commit: @BASE@..@HEAD@
Red run: n/a
Pre-existing failures: None.
Scope extension: None.
Gate: passed `python3 -m pytest tests/ -q`
Rulings needed: None.

## Summary
Changed src/a.py only; the locked test is untouched.

## Files touched
- `src/a.py`

## Concerns
None.

## Evidence
```
$ git status --short
(no output)
$ git log --oneline -3
@LOG@
```
```
$ python3 -m pytest tests/ -q
4 passed
```
```
$ git status --short
(no output)
$ git log --oneline -3
@LOG@
```

Report: .scratch/p5/locked-impl.md
