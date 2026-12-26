#!/usr/bin/env python3
"""orchkit PreToolUse guard for the Bash tool (R12).

An accident guard, not a security boundary. Reads the PreToolUse JSON on stdin and acts only when
tool_name is "Bash". Exit 0 allows. Exit 2 refuses, with stderr
"orchkit: refused: <rule>. Use: <safe form>" (one line per rule hit).
Malformed JSON, missing keys, a timeout of its own or any exception exit 0 (fail open on purpose).

Rules:
  1. An until/while loop whose text has sleep or pgrep, unless `timeout` is the command in front of
     the loop.
  2. pgrep -f / pkill -f whose pattern, read as a regex, matches the command's own text (it then
     matches its own shell).
  3. `cat >` / `cat >>` or `python -` / `python3 -` with no `<`, `<<` or preceding pipe.
  4. A `sleep N` (N at least 10 s, also under `timeout DUR`) outside any loop that the next command of the same call
     follows by reading a file (tail, head, cat, less, grep, sed ...): a poll of a log or background output, one call per
     poll. Only cd, echo, date, pwd, true or an assignment may sit between them. Quiet when something earlier in the call
     explains the wait: a loop, a timeout around a bounded wait, a background launch or an earlier read of the same file.
  5. A subagent's Bash call (the payload carries `agent_id`) with `run_in_background` set to true: refused. A subagent's
     call with no `timeout` is allowed and gets a note naming `timeout: 170000` (see SUBAGENT_TIMEOUT_UPDATES_INPUT).
     The main session (no `agent_id`) is never subject to rule 5.
No text here advises a foreground timeout above MAIN_MAX_MS (main session) or SUBAGENT_TIMEOUT (subagent): these
are this plugin's own limits. A longer run goes to the background (main); a subagent's is moved there by
Claude Code, and its completion notice wakes the agent.
Heredoc bodies are data and are skipped; quoted text is searched only as a `-c` script, `eval`
text or a command substitution.
"""
import bisect
import json
import os
import re
import signal
import sys
import time
import warnings

BUDGET_S = 0.6  # CPU seconds, not wall: a loaded host that deschedules the hook must not make it fail open
REGEX_S = 0.15
MAX_DEPTH = 4
MAX_CHARS = 400_000

RULES = {
    1: ("an until/while wait loop with sleep or pgrep and no timeout in front of it",
        "No watch loop: run the job itself as the blocking command."),
    2: ("pgrep -f / pkill -f whose pattern matches this command's own text, so it matches its own shell",
        "a bracketed pattern such as \"[p]attern\", or a pid file"),
    3: ("a stdin-reading cat > / python - with no input",
        "a heredoc with a unique delimiter (<<'EOF_xyz'), or </dev/null"),
    4: ("a standalone sleep N poll of a log or background output, one call per poll",
        "No sleep: run the job itself as the blocking command."),
}
# The longest foreground timeouts this guard advises, in ms.
MAIN_MAX_MS = 240000
SUBAGENT_TIMEOUT = 170000
MAIN_LIMIT = f"A foreground timeout is at most {MAIN_MAX_MS} ms."
LONGER = ("if Claude Code moves it to the background, end your turn with no tool call: the completion notice wakes "
          "you (CI: `gh pr checks --watch`; a process already running: `orchkit wait-pid PID`)")
SUBAGENT_LIMIT = ("Subagent: run the job itself as one foreground call with `timeout` at most "
                  f"{SUBAGENT_TIMEOUT} ms; {LONGER}.")
# The main session may use background Bash, so the job's own exit notifies it. AWAIT_TOOL is optional:
# it is named only when it is installed.
AWAIT_TOOL = "~/.claude/tools/await.py"
MAIN_WAIT = ("Main session: start the job with run_in_background and end the turn: its completion notice wakes you. "
             "Do not poll.")
MAIN_WAIT_TOOL = (" A job that already runs apart from that: one background `" + AWAIT_TOOL +
                  " --file <run.exit> --log <run.log>`.")

RULES[5] = ("a subagent's background Bash call",
            f"run the job itself as one foreground call with the Bash tool's timeout (up to {SUBAGENT_TIMEOUT} ms); "
            f"{LONGER}.")
# Warn-only build. Task 1's probe (docs/superpowers/plans/reviews/2026-11-25-review-fixes-c1-probe.md,
# `Outcome: denied`) showed auto mode denies a call whose input a hook changed, so the hook never emits `updatedInput`
# unless this is flipped to True (the `takes-effect` build).
SUBAGENT_TIMEOUT_UPDATES_INPUT = False
SUBAGENT_NOTE = ("This subagent Bash call has no timeout, so it runs under the default cap. For a long foreground "
                 f"command set the Bash tool's `timeout: {SUBAGENT_TIMEOUT}` (the most a subagent may ask); "
                 f"do not use run_in_background; {LONGER}.")

RESERVED = {"do", "then", "else", "elif", "!", "{", "}", "time", "coproc"}
LEADERS = {"until", "while", "if", "elif"}
WRAPPERS = {"setsid", "nohup", "nice", "exec", "command", "sudo", "env", "stdbuf", "builtin", "ionice"}
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
LOOP_OPEN = {"for", "while", "until", "select"}
SEPS = " \t\n;|()"
PGREP_ARG_LETTERS = set("uUgGPstFd")
TIMEOUT_ARG_FLAGS = {"-k", "-s", "--kill-after", "--signal"}
RX_LOOP_BODY = re.compile(r"\b(sleep|pgrep)\b")
NUM_TESTS = {"-lt", "-le", "-gt", "-ge", "-eq", "-ne"}
BRACKETS = {"[", "[[", "test"}
RX_ENV = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
RX_OUT = re.compile(r"^(?:&|1)?(?:>>?(?![&(])|>&\d)")
RX_IN = re.compile(r"^\d*<(?!\()")
RX_REDIR_BARE = re.compile(r"^(?:\d*|&)(?:<<<|<<-|<<|<&|<|>>|>&|>\||>)$")
RX_REDIR_ANY = re.compile(r"^(?:\d*|&)[<>]")
RX_NO_LIMIT = re.compile(r"^(?:0+(?:\.0*)?[smhd]?|inf(?:inity)?)$", re.I)
RX_PYTHON = re.compile(r"^python(?:3(?:\.\d+)?)?$")
RX_SLEEP_ARG = re.compile(r"^(\d+(?:\.\d+)?)([smhd]?)$")
POLL_MIN_S = 10
READERS = {"tail": 1, "head": 1, "cat": 1, "less": 1, "more": 1, "tac": 1, "wc": 1,
           "grep": 2, "egrep": 2, "fgrep": 2, "rg": 2, "sed": 2, "awk": 2}  # operands needed (a pattern or script, then a file)
IDLE = {"cd", "echo", "date", "pwd", "true", ":"}  # between the sleep and the read, these change nothing


class Stop(Exception):
    """Internal budget or depth stop: the caller fails open."""


class Word:
    __slots__ = ("raw", "val")

    def __init__(self, raw, val):
        self.raw = raw
        self.val = val


class Cmd:
    __slots__ = ("words", "piped", "start", "end")

    def __init__(self, words, piped, start, end):
        self.words = words
        self.piped = piped
        self.start = start
        self.end = end


def _check_time(deadline):
    if time.process_time() > deadline:
        raise Stop()


def _balanced(text, i, deadline):
    """text[i] is the char after an opening paren. Return the index just past the matching paren."""
    depth = 1
    n = len(text)
    while i < n:
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "'":
            j = text.find("'", i + 1)
            i = n if j < 0 else j + 1
            continue
        if c == '"':
            i += 1
            while i < n and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
            i += 1
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return n


def _read_word(text, i, subs, deadline):
    """Read one shell word from text[i]. Return (Word, next_index)."""
    n = len(text)
    start = i
    val = []
    while i < n:
        c = text[i]
        if c in SEPS:
            break
        if c == "&" and not (i > start and text[i - 1] in "<>") and not text.startswith("&>", i):
            break
        if c == "\\":
            if i + 1 < n and text[i + 1] != "\n":
                val.append(text[i + 1])
            i += 2
            continue
        if c == "'":
            j = text.find("'", i + 1)
            j = n if j < 0 else j
            val.append(text[i + 1:j])
            i = j + 1
            continue
        if c == '"':
            i += 1
            while i < n and text[i] != '"':
                d = text[i]
                if d == "\\" and i + 1 < n:
                    if text[i + 1] in '"\\$`':
                        val.append(text[i + 1])
                    else:
                        val.append(d + text[i + 1])
                    i += 2
                elif d == "$" and text.startswith("$(", i):
                    e = _balanced(text, i + 2, deadline)
                    subs.append(text[i + 2:e - 1])
                    val.append(text[i:e])
                    i = e
                elif d == "`":
                    j = text.find("`", i + 1)
                    j = n if j < 0 else j
                    subs.append(text[i + 1:j])
                    val.append(text[i:j + 1])
                    i = j + 1
                else:
                    val.append(d)
                    i += 1
            i += 1
            continue
        if (c == "$" or c in "<>") and text.startswith("(", i + 1):
            e = _balanced(text, i + 2, deadline)
            subs.append(text[i + 2:e - 1])
            val.append(text[i:e])
            i = e
            continue
        if c == "`":
            j = text.find("`", i + 1)
            j = n if j < 0 else j
            subs.append(text[i + 1:j])
            val.append(text[i:j + 1])
            i = j + 1
            continue
        val.append(c)
        i += 1
        if (i & 1023) == 0:
            _check_time(deadline)
    return Word(text[start:i], "".join(val)), i


def _skip_heredocs(text, i, pending):
    """text[i] is just past a newline. Skip each pending heredoc body. Return (new index, bodies)."""
    n = len(text)
    bodies = []
    for delim, dash in pending:
        begin = i
        end = n
        while i < n:
            j = text.find("\n", i)
            line = text[i:] if j < 0 else text[i:j]
            at = i
            i = n if j < 0 else j + 1
            if (line.lstrip("\t") if dash else line) == delim:
                end = at
                break
        bodies.append(text[begin:end])
    pending.clear()
    return i, bodies


def lex(text, deadline):
    """Split text into simple commands. Return (cmds, subs); heredoc bodies are skipped."""
    cmds = []
    subs = []
    n = len(text)
    i = 0
    words = []
    cstart = 0
    cur_piped = False
    pending = []
    want_delim = None

    def flush(end, pipe_after):
        nonlocal words, cur_piped
        if words:
            cmds.append(Cmd(words, cur_piped, cstart, end))
        words = []
        cur_piped = pipe_after

    while i < n:
        _check_time(deadline)
        c = text[i]
        if c in " \t":
            i += 1
        elif c == "\n":
            if words or not cur_piped:
                flush(i, False)
            i += 1
            if pending:
                i, bodies = _skip_heredocs(text, i, pending)
                if cmds and _reads_script_from_stdin(cmds[-1].words):
                    subs.extend(bodies)
        elif c == "#" and (i == 0 or text[i - 1] in " \t\n;|&("):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif c == ";":
            flush(i, False)
            i += 1
        elif c == "|":
            two = text.startswith("||", i)
            flush(i, not two)
            i += 2 if two else (2 if text.startswith("|&", i) else 1)
        elif c == "&" and not text.startswith("&>", i):
            flush(i, False)
            i += 2 if text.startswith("&&", i) else 1
        elif c in "()":
            flush(i, False)
            i += 1
        else:
            if not words:
                cstart = i
            w, i = _read_word(text, i, subs, deadline)
            if w.raw == "" and i < n and text[i] not in SEPS:
                i += 1
                continue
            if want_delim is not None:
                pending.append((w.val, want_delim))
                want_delim = None
            elif w.raw.startswith("<<") and not w.raw.startswith("<<<"):
                rest = w.raw[2:]
                dash = rest.startswith("-")
                rest = rest[1:] if dash else rest
                if rest:
                    pending.append((re.sub(r"""["'\\]""", "", rest), dash))
                else:
                    want_delim = dash
            words.append(w)
    flush(n, False)
    return cmds, subs


def _command_index(words, leaders=False):
    """Index of the command word after reserved words, env assignments and wrappers, or -1.
    With leaders, `until`, `while`, `if` and `elif` are skipped too (their condition is a command)."""
    i = 0
    n = len(words)
    while i < n:
        v = words[i].val
        if v in RESERVED or RX_ENV.match(v) or (leaders and v in LEADERS):
            i += 1
        elif v in WRAPPERS:
            i += 1
            while i < n and (words[i].val.startswith("-") or RX_ENV.match(words[i].val)):
                i += 1
        else:
            return i
    return -1


def _reads_script_from_stdin(words):
    """True for `bash <<EOF` and `bash -s <<EOF`: the heredoc body is code there, not data."""
    idx = _command_index(words)
    if idx < 0 or _base(words[idx].val) not in SHELLS:
        return False
    return not any(re.match(r"^-[A-Za-z]*c[A-Za-z]*$", w.val) for w in words[idx + 1:])


def _base(v):
    return v.rsplit("/", 1)[-1]


def _loop_spans(cmds):
    """Yield (first_cmd, last_cmd) index pairs for each until/while loop, nested ones too (one pass, linear)."""
    n = len(cmds)
    ends = {}
    stack = []
    for j in range(n):
        k = _command_index(cmds[j].words)
        v = cmds[j].words[k].val if k >= 0 else ""
        if v in LOOP_OPEN:
            stack.append(j)
        elif v == "done" and stack:
            ends[stack.pop()] = j
    for j in stack:
        ends[j] = n - 1
    for i in sorted(ends):
        k = _command_index(cmds[i].words)
        if k >= 0 and cmds[i].words[k].val in ("until", "while"):
            yield i, ends[i]


def _subst_end(text, i):
    """Index just past the command substitution that starts at `i` (`$(` or a backtick); len(text) if unclosed."""
    n = len(text)
    if text[i] == "`":
        j = i + 1
        while j < n and text[j] != "`":
            j += 2 if text[j] == "\\" else 1
        return min(j + 1, n)
    depth = 0
    j = i + 1
    while j < n:
        c = text[j]
        if c == "\\":
            j += 1
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return j + 1
        j += 1
    return n


def _normalize(text):
    """`text` at the same length, read the way the bound rule reads it (one pass): comments and single-quoted text
    are blanked; inside double quotes only `$name`, `${...}` and substitutions survive; `$(date +%s)` (or the
    backtick form) becomes SECONDS, a deadline; any other command substitution becomes 0, never a bound."""
    out = []
    i = 0
    n = len(text)
    dq = False
    while i < n:
        c = text[i]
        if c == "\\":
            out.append(" \n" if text[i + 1:i + 2] == "\n" else " " * len(text[i:i + 2]))
            i += 2
        elif c == "`" or (text.startswith("$(", i) and not text.startswith("$((", i)):
            j = _subst_end(text, i)
            inner = text[i + 1:j - 1] if c == "`" else text[i + 2:j - 1]
            out.append(("SECONDS" if inner.split() == ["date", "+%s"] else "0").ljust(j - i))
            i = j
        elif c == '"':
            dq = not dq
            out.append(" ")
            i += 1
        elif dq:
            m = RX_DQ_EXPANSION.match(text, i)
            if m:
                out.append(m.group())
                i = m.end()
            else:
                out.append("\n" if c == "\n" else " ")
                i += 1
        elif c == "'":
            j = text.find("'", i + 1)
            j = n if j < 0 else j + 1
            out.append("".join(ch if ch == "\n" else " " for ch in text[i:j]))
            i = j
        elif c == "#" and (i == 0 or text[i - 1] in " \t\n;|&("):
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i))
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


RX_DQ_EXPANSION = re.compile(r"\$(?:\{[^}\"]*\}|[A-Za-z_]\w*)")
RX_ASSIGN = re.compile(r"(?<![\w$])([A-Za-z_]\w*)\s*(?:[-+*/%&|^]?=(?!=)|\+\+|--)|(?:\+\+|--)\s*([A-Za-z_]\w*)")
RX_INCR = re.compile(r"(?<![\w$])([A-Za-z_]\w*)\s*(?:[-+*/%&|^]=|\+\+|--)|(?:\+\+|--)\s*([A-Za-z_]\w*)")
RX_NAME = re.compile(r"[A-Za-z_]\w*")
RX_ARITH_CMD = re.compile(r"(?<!\$)\(\((.*?)(?:\)\)|\Z)", re.S)
RX_ARITH_CMP = re.compile(r"(.*?)(<=|>=|==|!=|<|>)(.*)", re.S)
RX_COND_SEP = re.compile(r"&&|[;|&\n]")
COND_LEAD = RESERVED | {"while", "until"}


class _Facts:
    """Per-call facts computed once, so a loop check costs a bisect, not a rescan."""

    def __init__(self, cmds, text):
        self.clean = _normalize(text)
        self.sleeps = [m.start() for m in RX_LOOP_BODY.finditer(text)]
        self.assigned = {}
        for m in RX_ASSIGN.finditer(self.clean):
            self.assigned.setdefault(m.group(1) or m.group(2), []).append(m.start())
        self.incremented = {}
        for m in RX_INCR.finditer(self.clean):
            self.incremented.setdefault(m.group(1) or m.group(2), []).append(m.start())
        self.next_do = [-1] * len(cmds)
        nxt = -1
        for j in range(len(cmds) - 1, -1, -1):
            self.next_do[j] = nxt
            if cmds[j].words and cmds[j].words[0].val == "do":
                nxt = j

    def has_sleep(self, lo, hi):
        i = bisect.bisect_left(self.sleeps, lo)
        return i < len(self.sleeps) and self.sleeps[i] < hi

    @staticmethod
    def _within(pos, lo, hi):
        i = bisect.bisect_left(pos, lo)
        return i < len(pos) and pos[i] < hi

    def bound_name(self, name, cond_lo, lo, hi):
        """`name` is a deadline (SECONDS), a counter the body (lo to hi) assigns, or one the condition
        (cond_lo to lo) increments."""
        return name == "SECONDS" or self._within(self.assigned.get(name, ()), lo, hi) or \
            self._within(self.incremented.get(name, ()), cond_lo, lo)


def _comparison_sides(cond):
    """Yield each operand text that the normalized condition `cond` compares: both sides of every
    `[ a -lt b ]` / `[[ ]]` / `test` comparison and of every `(( a < b ))` comparison."""
    for m in RX_ARITH_CMD.finditer(cond):
        for part in re.split(r"&&|,", m.group(1)):
            c = RX_ARITH_CMP.match(part)
            if c:
                yield c.group(1)
                yield c.group(3)
    for seg in RX_COND_SEP.split(cond):
        toks = seg.split()
        while toks and toks[0] in COND_LEAD:
            toks.pop(0)
        if toks and toks[0] in BRACKETS:
            for k in range(2, len(toks) - 1):
                if toks[k] in NUM_TESTS:
                    yield toks[k - 1]
                    yield toks[k + 1]


def _bounded_condition(cmds, first, last, facts):
    """True when the loop's own condition (from `while`/`until` to its `do`, normalized) has no `||` and compares a
    deadline or a counter: `[ $n -lt 60 ]` with the body assigning n, `(( SECONDS >= 300 ))`, `(( n++ < 60 ))`."""
    do = facts.next_do[first]
    if do < 0 or do > last:
        return False
    cond_lo, lo, hi = cmds[first].start, cmds[do].start, cmds[last].end
    cond = facts.clean[cond_lo:lo]
    if "||" in cond:
        return False
    return any(facts.bound_name(name, cond_lo, lo, hi)
               for side in _comparison_sides(cond) for name in RX_NAME.findall(side))


def _operands(words):
    """Words that are not options and not redirections (a redirection's target is skipped)."""
    out = []
    skip = False
    for w in words:
        if skip:
            skip = False
            continue
        if RX_REDIR_ANY.match(w.raw):
            skip = bool(RX_REDIR_BARE.match(w.raw))
            continue
        if w.val.startswith("-"):
            continue
        out.append(w)
    return out


def _search(pattern, text):
    """re.search under a short timer, so a pathological pattern cannot stall the hook (fail open)."""
    armed = hasattr(signal, "setitimer")
    if armed:
        def _fire(signum, frame):
            raise Stop()
        old = signal.signal(signal.SIGALRM, _fire)
        signal.setitimer(signal.ITIMER_REAL, REGEX_S)
    try:
        return re.search(pattern, text) is not None
    except re.error:
        return pattern in text
    except Stop:
        return False
    finally:
        if armed:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, old)


def _pgrep_self_match(args, full_text):
    full = False
    pattern = None
    i = 0
    while i < len(args):
        v = args[i].val
        if v == "--":
            pattern = args[i + 1].val if i + 1 < len(args) else None
            break
        if v == "--full":
            full = True
        elif v.startswith("--"):
            if v in ("--signal", "--euid", "--uid", "--group", "--pgroup", "--parent", "--session",
                     "--terminal", "--pidfile", "--delimiter", "--ns", "--nslist"):
                i += 1
        elif v.startswith("-") and len(v) > 1:
            letters = v[1:]
            if letters.isalpha():
                if "f" in letters:
                    full = True
                if letters[-1] in PGREP_ARG_LETTERS:
                    i += 1
        else:
            pattern = v
            break
        i += 1
    if not full or not pattern:
        return False
    return _search(pattern, full_text)


def _analyze_words(words, piped, bounded, root, hits, depth, deadline):
    idx = _command_index(words, leaders=True)
    if idx < 0:
        return
    name = _base(words[idx].val)
    args = words[idx + 1:]
    if name == "timeout":
        j = 0
        while j < len(args) and args[j].val.startswith("-"):
            j += 2 if args[j].val in TIMEOUT_ARG_FLAGS else 1
        unbounded = j >= len(args) or RX_NO_LIMIT.match(args[j].val) is not None  # duration 0 disables it
        j += 1  # the duration
        if j < len(args):
            _analyze_words(args[j:], piped, bounded if unbounded else True, root, hits, depth, deadline)
        return
    if name in SHELLS:
        for k, a in enumerate(args):
            if re.match(r"^-[A-Za-z]*c[A-Za-z]*$", a.val) and k + 1 < len(args):
                _analyze(args[k + 1].val, bounded, root, hits, depth + 1, deadline)
                break
    elif name == "eval" and args:
        _analyze(" ".join(a.val for a in args), bounded, root, hits, depth + 1, deadline)
    elif name in ("pgrep", "pkill"):
        if _pgrep_self_match(args, root):
            hits.add(2)
    elif name == "cat":
        if (any(RX_OUT.match(w.raw) for w in args) and not any(RX_IN.match(w.raw) for w in args)
                and not piped and not _operands(args)):
            hits.add(3)
    elif RX_PYTHON.match(name):
        reads_stdin = False
        j = 0
        while j < len(args):
            v = args[j].val
            if RX_REDIR_ANY.match(args[j].raw):
                j += 2 if RX_REDIR_BARE.match(args[j].raw) else 1
                continue
            if v == "-":
                reads_stdin = True
                break
            if v in ("-W", "-X"):
                j += 2
                continue
            if v.startswith("-"):
                if re.match(r"^-[A-Za-z]*[cm]$", v):
                    break
                j += 1
                continue
            break
        if reads_stdin and not piped and not any(RX_IN.match(w.raw) for w in args):
            hits.add(3)


def _sleep_seconds(words):
    """Seconds of a `sleep N` command's first operand, or 0."""
    for w in words:
        m = RX_SLEEP_ARG.match(w.val)
        if m:
            return float(m.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]
        if not w.val.startswith("-"):
            return 0
    return 0


def _unwrap(words):
    """(name, args) of the command after env words, wrappers and `timeout [opts] DUR` (a sleep under timeout is a sleep)."""
    while True:
        idx = _command_index(words, leaders=True)
        if idx < 0:
            return "", []
        name = _base(words[idx].val)
        args = words[idx + 1:]
        if name != "timeout":
            return name, args
        j = 0
        while j < len(args) and args[j].val.startswith("-"):
            j += 2 if args[j].val in TIMEOUT_ARG_FLAGS else 1
        if j + 1 >= len(args):
            return name, []
        words = args[j + 1:]


def _read_files(name, args):
    """The files a reader (READERS) reads, or None for another command or too few operands (grep and sed also take a pattern or script)."""
    need = READERS.get(name, 0)
    operands = [w.val for w in _operands(args) if not w.val.isdigit()]
    if need == 0 or len(operands) < need:
        return None
    return set(operands[need - 1:])


def _sleep_polls(cmds, text):
    """True when a sleep of POLL_MIN_S or more, outside every loop, is followed at once (only `cd`, `echo`, `date`,
    `pwd`, `true` between) by a file read, and nothing earlier in the call explains the sleep: no loop or bounded
    wait before it, no background launch (`cmd &`, a startup settle), and no earlier read of the SAME file (a rate,
    not a wait; a read of another file explains nothing)."""
    loops = 0
    slept = False
    quiet = False
    earlier: set = set()
    for c in cmds:
        head = _command_index(c.words)  # no leaders: `until grep ...` opens a loop, its condition is not a read
        first = c.words[head].val if head >= 0 else ""
        name, args = _unwrap(c.words)
        files = _read_files(name, args)
        if first in LOOP_OPEN:
            loops += 1
            quiet = True
            slept = False
        elif first == "done":
            loops = max(0, loops - 1)
        elif loops == 0:
            if slept and files is not None:
                return not (quiet or earlier & files)
            if name == "sleep" and _sleep_seconds(args) >= POLL_MIN_S:
                slept = True
            elif not (slept and (name in IDLE or head < 0)):
                slept = False
                idx = _command_index(c.words, leaders=True)
                bounded = idx >= 0 and _base(c.words[idx].val) == "timeout"
                background = text[c.end:c.end + 1] == "&" and text[c.end:c.end + 2] != "&&"
                quiet = quiet or bounded or background
                earlier |= files or set()
    return False


def _analyze(text, bounded, root, hits, depth, deadline):
    if depth > MAX_DEPTH:
        return
    cmds, subs = lex(text, deadline)
    if _sleep_polls(cmds, text):
        hits.add(4)
    if not bounded:
        spans = list(_loop_spans(cmds))
        facts = _Facts(cmds, text) if spans else None
        for first, last in spans:
            _check_time(deadline)
            if facts.has_sleep(cmds[first].start, cmds[last].end) and \
                    not _bounded_condition(cmds, first, last, facts):
                hits.add(1)
    for c in cmds:
        _analyze_words(c.words, c.piped, bounded, root, hits, depth, deadline)
    for s in subs:
        _analyze(s, bounded, root, hits, depth + 1, deadline)


def check(command):
    """Return the sorted rule numbers the command breaks."""
    hits = set()
    _analyze(command, False, command, hits, 0, time.process_time() + BUDGET_S)
    return sorted(hits)


def main_session_wait():
    """The remedy for a wait in the main session, with await.py only when this machine has it."""
    return MAIN_WAIT + (MAIN_WAIT_TOOL if os.path.isfile(os.path.expanduser(AWAIT_TOOL)) else "")


def main():
    warnings.simplefilter("ignore")
    note = None
    subagent = True
    try:
        data = json.loads(sys.stdin.read())
        if data.get("tool_name") != "Bash":
            return 0
        tool_input = data["tool_input"]
        command = tool_input["command"]
        if not isinstance(command, str) or not command.strip():
            return 0
        rules = check(command[:MAX_CHARS])
        subagent = bool(data.get("agent_id"))
        if subagent:
            if tool_input.get("run_in_background") is True:
                rules = sorted(set(rules) | {5})
            elif tool_input.get("timeout") is None:
                inner = {"hookEventName": "PreToolUse", "additionalContext": SUBAGENT_NOTE}
                if SUBAGENT_TIMEOUT_UPDATES_INPUT:
                    inner["updatedInput"] = {**tool_input, "timeout": SUBAGENT_TIMEOUT}
                note = json.dumps({"hookSpecificOutput": inner})
    except BaseException:
        return 0
    if not rules:
        if note:
            try:
                sys.stdout.write(note + "\n")
            except BaseException:
                pass
        return 0
    for r in rules:
        what, safe = RULES[r]
        if r in (1, 4):
            safe += " " + (SUBAGENT_LIMIT if subagent else f"{MAIN_LIMIT} {main_session_wait()}")
        sys.stderr.write(f"orchkit: refused: {what} (rule {r}). Use: {safe}\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
