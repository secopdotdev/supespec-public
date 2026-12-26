import threading

from orchkit import wait

REPORT = """Status: DONE
Kind: orchestrate
Objective: build the plan

## Children
| Child | Route | Report | Exit |
|---|---|---|---|
| T1 executor | supespec:executor-sonnet model=sonnet effort=medium | `r/t1-done.md` | 0 |

## Rulings I made
None.

## Evidence
```
$ git status --short
(no output)
$ git log --oneline -3
abc1234 base
```
```
$ python3 -I plugins/supespec/scripts/doctor audit-dispatch t
ok
```
```
$ git status --short
(no output)
$ git log --oneline -3
abc1234 base
```

Report: r/orch-done.md
"""


def _make_valid(path):
    path.write_text(REPORT)


def test_wait_returns_on_valid_report(tmp_path, capsys):
    (tmp_path / "r").mkdir()
    report = tmp_path / "r" / "orch-done.md"
    timer = threading.Timer(0.3, lambda: _make_valid(report))
    timer.start()
    code = wait.main([str(report), "--timeout", "20"], {})
    timer.join()
    assert code == 0
    assert capsys.readouterr().out == ""


def test_wait_invalid_report_exits_1(tmp_path):
    (tmp_path / "r").mkdir()
    report = tmp_path / "r" / "orch-done.md"
    report.write_text("nonsense\n")
    assert wait.main([str(report), "--timeout", "5"], {}) == 1


def test_wait_timeout_exits_124(tmp_path, capsys):
    code = wait.main([str(tmp_path / "never.md"), "--timeout", "1"], {})
    assert code == 124
    assert capsys.readouterr().out == ""


def test_wait_usage_errors(tmp_path):
    assert wait.main([], {}) == 64
    assert wait.main([str(tmp_path / "x.md"), "--timeout", "abc"], {}) == 64
    assert wait.main([str(tmp_path / "x.md"), "--timeout", "0"], {}) == 64


def test_wait_default_timeout_comes_from_limits():
    assert wait.default_timeout() >= 1
