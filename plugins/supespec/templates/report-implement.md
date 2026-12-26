Status: DONE|DONE_WITH_CONCERNS|BLOCKED|NEEDS_CONTEXT
Kind: implement
Handoff: <the brief's Handoff line, after "Handoff: ">
Source: <the brief's Source line>
Commit: <sha, or base..head for several commits, or the word none when the brief said not to commit>

Red run: <command (pytest: -rfE -vv -o addopts=""; go, cargo, jest, vitest, bats as-is), failing count, expected-failure messages; or n/a>
Revert check: <fix handoff only: `<test command>` run with the fix reverted (failing, assertions only) and restored (0 failed); n/a <reason> if Files are docs only>
Pre-existing failures: <None., or the failing tests present before this task>
Scope extension: <None., or each file outside the handoff Files, with its reason>
Gate: passed <cmd>|deferred-to-controller <cmd>
Rulings needed: <None., or each ruling the controller must make>

## Summary
<at most 5 lines: what was built; each brief step not done, and why>

## Files touched
- `<repo-relative path>`

## Concerns
<None., or one line per concern; required unless Status is DONE>

## Evidence
```
$ git status --short
<verbatim output, or (no output)>
$ git log --oneline -3
<verbatim output>
```
```
$ <the brief's Check command; for a plan task, each Run: command of its steps>
<verbatim output, or (no output)>
```
```
$ git status --short
<verbatim output, or (no output)>
$ git log --oneline -3
<verbatim output>
```
Report: <repo-relative path>
