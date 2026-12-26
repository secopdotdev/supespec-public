Status: DONE|DONE_WITH_CONCERNS|BLOCKED|NEEDS_CONTEXT
Kind: diagnose
Symptom: <what fails, in one line>
Cause: proven|unproven
Root cause: <one or two lines; when unproven, the leading hypothesis and the command that would prove it>
Reproduce: `$ <command that shows the failure>`
Fix: <the change that removes the cause, naming files; not one of the four shallow-fix patterns>

## Evidence
```
$ git status --short
<verbatim output, or (no output)>
$ git log --oneline -3
<verbatim output>
```
```
$ <the Reproduce command, run in your scratch copy>
<verbatim output, or (no output)>
```
```
$ git status --short
<verbatim output, or (no output)>
$ git log --oneline -3
<verbatim output>
```

Report: <repo-relative path>
