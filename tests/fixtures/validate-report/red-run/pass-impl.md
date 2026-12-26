Status: DONE
Kind: implement
Handoff: P5 fixture red run
Source: docs/superpowers/specs/2026-11-17-supespec-0-6-0-design.md B3
Commit: abc1234
Red run: `python3 -m pytest tests/test_x.py -q -rfE`; 2 failed; AssertionError: expected 3, got None
Pre-existing failures: None.
Scope extension: None.
Gate: passed `python3 -m pytest tests/ -q`
Rulings needed: None.

## Summary
Built the fixture feature test-first.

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
$ python3 -m pytest tests/test_x.py -q -rfE
F                                                                        [100%]
=================================== FAILURES ===================================
_________________________________ test_lookup __________________________________

    def test_lookup():
>       assert lookup("k") == 3
E       AssertionError: assert None == 3
E        +  where None = lookup('k')

t_assert.py:3: AssertionError
----------------------------- Captured stdout call -----------------------------
ERROR could not reach cache
------------------------------ Captured log call -------------------------------
ERROR    svc:a.py:4 lookup failed for k
=========================== short test summary info ============================
FAILED t_assert.py::test_lookup - AssertionError: assert None == 3
1 failed in 0.03s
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

Report: tests/fixtures/validate-report/red-run/pass-impl.md
