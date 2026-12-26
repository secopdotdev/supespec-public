"""The action ladder: who is told about a stuck entity, and when.

Step 1 warns the owning session once, step 2 the project's single other interactive session
(its controller) after `ladder_window_min`, step 3 reports to the operator with the exact
command. A denied action or a finished launcher goes straight to step 3, and a denial is never
routed around. Only the owning project's sweep plans actions. The plan is built from the
ledger, so a relay stays pending (and is printed again) until `orchkit warn sent` records it.
This module sends nothing and signals nothing: the controller delivers a relay, and the
operator runs a step-3 command.
"""

import re
from dataclasses import dataclass
from pathlib import Path

from orchkit.checks import fmt_age

PREFIX = "ORCHKIT:"
ACK_OUTCOMES = ("owned", "not-mine", "denied")
ACK_RE = re.compile(r"ORCHKIT-ACK (\S+) (" + "|".join(ACK_OUTCOMES) + r")(?![\w-])")
COMMAND_MAX = 80


@dataclass(frozen=True)
class Action:
    kind: str  # "relay" or "operator"
    step: int
    key: str
    to_name: str | None
    to_session_id: str | None
    text: str
    command: str | None


def tag(key) -> str:
    """The start of every message: the prefix and the ledger finding id the recipient can check."""
    return f"{PREFIX} [finding {key}]"


def _one_line(text, limit=None) -> str:
    text = " ".join(str(text).split())
    return text if limit is None or len(text) <= limit else text[:limit - 3] + "..."


def _task_id(output) -> str | None:
    return Path(output).stem if output else None


def relay_text(step, key, ent, age_s, owner_name=None, window_min=60) -> str:
    """The one-line message a relay carries; it always starts with `ORCHKIT: [finding <key>]`."""
    att = ent.attribution
    output = getattr(att, "output", None)
    task = _task_id(output)
    waited = bool(output) and output in str(ent.command)  # a path the loop waits on, not one it holds open
    shown = f"waits-on {output}" if waited else (output or "none")
    head = (f"{tag(key)} step {step} class {ent.cls} pid {ent.ident} age {fmt_age(age_s)} "
            f"cmd `{_one_line(ent.command, COMMAND_MAX)}` output {shown} task {'none' if waited else task or 'none'}.")
    if step == 1 and waited:
        body = (f" It waits on {output}, whose producer {task} may have finished, so TaskStop {task} would not end it. "
                f"Stop the wait loop itself (shell pid {ent.ident}) if it is yours; kill only a pid you started.")
    elif step == 1:
        who = ("Stop it with TaskStop " + task + " if it is yours" if task else "Stop it if it is yours")
        body = f" {who}; kill only a pid you started."
    else:
        body = (f" Step 1 went to session {owner_name or 'its owner'} and was not answered within "
                f"{window_min}m. Ask the session that started it to stop it, or stop it if it is yours; "
                "kill only a pid you started.")
    tail = (f" If it is yours reply `ORCHKIT-ACK {key} owned` and your dispatcher stops it; if denied or not yours reply "
            f"`ORCHKIT-ACK {key} denied` or `ORCHKIT-ACK {key} not-mine`. Never retry a denied action.")
    return head + body + tail


def _step3_command(ent) -> str:
    if ent.cls == "F3":
        return f"TaskStop {ent.ident}"
    return f"kill -TERM {ent.ident}"


def _name_problem(s, recorded, sessions) -> str | None:
    """Why session s cannot be addressed by name, or None when its name resolves to it alone."""
    if not s.name:
        return "the session has no name"
    if not s.name_unique or sum(1 for x in sessions if x.name == s.name) != 1:
        return f"the name {s.name!r} belongs to more than one session"
    if recorded and recorded != s.name:
        return f"the session was named {recorded!r} and is now {s.name!r}"
    return None


def _resolve_owner(att, sessions):
    """(session, None) when the owner can be named; (None, reason) when a human must send it; (None, None) when gone."""
    sid = getattr(att, "session_id", None)
    live = [s for s in sessions if sid and s.session_id == sid]
    if not live:
        return None, None
    problem = _name_problem(live[0], getattr(att, "session_name", None), sessions)
    return (None, problem) if problem else (live[0], None)


def _controller(owner_sid, project, sessions):
    """The single other live interactive session of the project, else None."""
    found = [s for s in sessions
             if s.kind == "interactive" and s.project == project and s.session_id != owner_sid]
    return found[0] if len(found) == 1 else None


def _operator(step, key, ent, st, att, command, why, text=None) -> Action:
    where = f"{Path(st.project).name or st.project}/{getattr(att, 'session_name', None) or '?'}"
    return Action("operator", step, key, where, getattr(att, "session_id", None),
                  text if text is not None else f"{tag(key)} {why}", command)


def plan(entities, state, sessions, repo_root, now, cfg) -> list[Action]:
    """The actions this project's sweep owes, from the ledger `state` and the live `sessions`.

    `entities` is {ledger key: (check, finding key, finding, entity)}, the entities present now.
    """
    window_s = cfg["sweep"]["ladder_window_min"] * 60
    window_min = cfg["sweep"]["ladder_window_min"]
    out: list[Action] = []
    for key in sorted(entities):
        _check, _fkey, _value, ent = entities[key]
        st = state.get(key)
        if st is None or st.resolved or st.project != str(repo_root) or st.ack == "owned":
            continue
        att = ent.attribution
        age = ent.age_s
        gone2 = st.sent.get(2, {}).get("owner_gone") is True and st.ack is None
        if st.ack == "denied" or gone2 or getattr(att, "launcher_finished", None) is True:
            why = ("its owner was denied" if st.ack == "denied"
                   else "the session relayed to at step 2 is gone" if gone2
                   else "the process that started it has finished and left no stop handle")
            out.append(_operator(3, key, ent, st, att, _step3_command(ent), why))
            continue
        step = None
        if st.ack == "not-mine" and 2 not in st.sent:
            step = 2
        elif 1 not in st.sent and st.ack is None:
            step = 1
        elif 1 in st.sent and 2 not in st.sent and st.ack is None:
            sent_at = st.sent[1].get("at")
            if st.sent[1].get("owner_gone") is True:
                step = 2  # a socket post found the owner gone: nobody to wait for
            elif isinstance(sent_at, (int, float)) and now - sent_at >= window_s:
                step = 2
        if step is None:
            continue
        if step == 1:
            owner, why = _resolve_owner(att, sessions)
            if owner is None and why is None:
                continue  # the owner is gone; there is no one to warn
            target, reason = owner, why
            text = relay_text(1, key, ent, age)
        else:
            sid = getattr(att, "session_id", None)
            target = _controller(sid, st.project, sessions)
            if target is None:
                continue
            reason = _name_problem(target, None, sessions)
            if reason:
                target = None
            text = relay_text(2, key, ent, age, getattr(att, "session_name", None), window_min)
        if target is None:
            out.append(_operator(step, key, ent, st, att, None, reason,
                                 f"{tag(key)} send by hand ({reason}): {text}"))
        else:
            out.append(Action("relay", step, key, target.name, target.session_id, text, None))
    return out
