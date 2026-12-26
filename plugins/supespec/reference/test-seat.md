# Test seat

A `Red run` is pytest output run with `-rfE -vv -o addopts=""` (never `-q`), counts line included: assertion failures against stubs only; ImportError, NameError, AttributeError, SyntaxError, UnboundLocalError, collection errors do not count.

Another runner is read the same way, on its own output, with a build, compile or load error never counting:
- `go test`: a `--- FAIL:` line counts; `[build failed]` or `[setup failed]` does not.
- `cargo test`: a `test result: FAILED` line counts; any `error` line (a compile error) does not.
- jest: a failed test in the `Tests:` line counts; `Test suite failed to run`, ReferenceError, SyntaxError or `Cannot find module` does not.
- vitest: a failed test in the `Tests` line counts; `Failed Suites` or a failed import does not.
- bats: a `not ok` line counts; `command not found`, status 127, a missing file, a syntax error or a failing `setup` does not.

A load error beside a genuine failure still refuses the run. For a runner none of these reads, set `[red_run] pattern` in the main worktree's `.supespec/orchkit.toml` (never the judged worktree's own): a regex its failure output must match, and it never accepts output that shows a build, load or setup error; a bad regex is a config error naming the key.
