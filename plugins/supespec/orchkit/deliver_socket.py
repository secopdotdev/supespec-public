"""Direct delivery of one ladder message into a live session's inbox socket (W2).

The frame is the one in docs/research/2026-11-16-orchkit-socket-frame.md: one LF-terminated
JSON line `{"type":"user","message":{"role":"user","content":<text>}}`, no auth line, no token.
This module never reads an environment variable, never opens a session record itself (the census
does, read-only), and never sends an auth line: the only token at hand would belong to another session.

A post is refused, with the reason, unless all of these hold:
- the text is one line of at most 2000 characters that starts `ORCHKIT: [finding <id>]`;
- a fresh census still lists the session (same pid, start time and session id) and the socket
  path is the one in that live record, a socket file owned by this user;
- the live record names the receiver's permission mode and it is one the frame probe saw wrap a
  peer message (`default`, `acceptEdits`). In bypassPermissions mode the message arrives bare,
  as if the user typed it; with no mode in the record nothing is known. Both are refused.

An OSError with errno 2 or 111 means the owner is gone: `post` answers `refused: owner gone`
and never retries. Nothing here signals a process.
"""

import errno
import json
import os
import socket
import stat

from orchkit import census, config, ladder, paths

MAX_CHARS = 2000
TIMEOUT_S = 5.0
SAFE_MODES = ("default", "acceptEdits")
OWNER_GONE = "refused: owner gone"
GONE_ERRNOS = (errno.ENOENT, errno.ECONNREFUSED)
SUN_PATH_MAX = 107


def _text_problem(text) -> str | None:
    if not isinstance(text, str) or not text.strip():
        return "the text is empty"
    if len(text) > MAX_CHARS:
        return f"the text is {len(text)} characters, the limit is {MAX_CHARS}"
    if text.splitlines() != [text] or "\x00" in text or "\x1b" in text:
        return "the text is not one plain line"
    if not text.startswith(f"{ladder.PREFIX} [finding "):
        return f"the text does not start `{ladder.PREFIX} [finding <id>]`"
    return None


def _live(session, ctx, sessions_fn):
    """The live census record that is this session, else None. Never reuses a cached census."""
    fresh = {**(ctx or {"cfg": config.defaults(), "remaining": lambda: TIMEOUT_S * 3}), "cache": {}}
    try:
        found = sessions_fn(fresh)
    except Exception:
        return None
    for s in found:
        if (s.pid, s.proc_start, s.session_id) == (session.pid, session.proc_start, session.session_id):
            return s
    return None


def _path_problem(path) -> str | None:
    if not isinstance(path, str) or not path.startswith("/") or "\x00" in path:
        return "the live record has no usable socket path"
    try:
        too_long = len(path.encode("utf-8")) > SUN_PATH_MAX
    except UnicodeEncodeError:
        return "the socket path is not valid text"
    if too_long:
        return "the socket path is too long"
    try:
        st = os.lstat(path)
    except OSError as exc:
        if exc.errno in GONE_ERRNOS:
            return OWNER_GONE
        return f"refused: cannot stat the socket ({exc.strerror})"
    if not stat.S_ISSOCK(st.st_mode) or st.st_uid != paths.uid():
        return "the path is not a socket owned by this user"
    return None


def frame(text) -> bytes:
    """The exact bytes of one post."""
    line = json.dumps({"type": "user", "message": {"role": "user", "content": text}}, separators=(",", ":"))
    return line.encode("utf-8") + b"\n"


def _send(path, data) -> None:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(TIMEOUT_S)
    try:
        s.connect(path)
        s.sendall(data)
        s.shutdown(socket.SHUT_WR)
    finally:
        s.close()


def refusal(session, text, ctx=None, sessions_fn=None) -> tuple[str | None, "census.Session | None"]:
    """(reason, live record): why a post would be refused before any connection, else (None, record)."""
    problem = _text_problem(text)
    if problem:
        return f"refused: {problem}", None
    live = _live(session, ctx, sessions_fn or census.sessions)
    if live is None:
        return "refused: the session is not live in the census", None
    if session.socket_path != live.socket_path:
        return "refused: the socket path is not the one in the live census record", None
    if live.permission_mode is None:
        return "refused: the receiver's permission mode is unknown", None
    if live.permission_mode not in SAFE_MODES:
        return f"refused: the receiver is in {live.permission_mode} mode", None
    bad = _path_problem(live.socket_path)
    if bad:
        return (bad if bad.startswith("refused") else f"refused: {bad}"), None
    return None, live


def post(session, text, ctx=None, sessions_fn=None) -> str:
    """Deliver `text` to the session: "sent" or "refused: <reason>". One attempt, never a retry.

    `ctx` is the census context (config, claude_bin); `sessions_fn` replaces `census.sessions`
    in tests and in a hand-run check that knows the receiver's mode.
    """
    reason, live = refusal(session, text, ctx, sessions_fn)
    if reason:
        return reason
    try:
        _send(live.socket_path, frame(text))
    except OSError as exc:
        if exc.errno in GONE_ERRNOS:
            return f"{OWNER_GONE} (errno {exc.errno})"
        return f"refused: send failed ({type(exc).__name__}: {exc.strerror or exc})"
    return "sent"
