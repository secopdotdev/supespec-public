"""The State cells `orchkit progress split` accepts. Pure. An allowlist: `read_state` reads a cell only when the WHOLE
cell is one of these forms, in any case, bare or with the state in `**`; every other cell is None and refuses the split.

  done | <check mark> [done]   then [DATE | (DATE)]   then [`:` `;` `,` or `.`] EVIDENCE
  dropped                      then [DATE | (DATE)]
  waiting | waiting on user | waiting you | blocked | user | user: ID | <raised hand>   then [DATE] [(deferred DATE)]
  open | todo | no | unproven | partly | parked | running | merged   then [DATE]

EVIDENCE is made only of references (code span, file, `::test`, `test_name`, commit, run ID, `PR 4`, date) with a few words that lead
to one (`ran`, `see`, `suite at`, `passed in full gate run`), and good results (`rc=0`, `exit 0`, `12 passed, 3
skipped`, `0 fail`, `9/9`, `passed`). No word that takes a state back is in it, so none has to be looked for.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from orchkit import progress_index as pi

FILE = re.compile(r"[\w.~/-]*\w\.(?:md|py|sh|ps1|js|ts|json|toml|ya?ml|txt|log|html)(?:::\w+)?(?::\d+(?:-\d+)?)?")
_DATE = r"\d{4}-\d{2}-\d{2}"
_DATED = rf"(?: ({_DATE})| \(({_DATE})\))?"


def _form(state: str, after: str) -> re.Pattern:
    return re.compile(rf"(\*\*)?(?:{state}){_DATED}(?(1)\*\*){_DATED}{after}", re.I)


_FORMS = {
    "done": _form("[\u2705\u2713\u2714]\ufe0f?(?: ?done)?|done", r"(?:\.|[:;,.]? +(\S.*))?"),
    "dropped": _form("dropped", "()"),
    "waiting": _form(r"waiting(?: (?:on|for) (?:the )?(?:user|you|operator)| you)?|blocked|user(?:: (?-i:[A-Z]+\d+))?"
                     "|\U0001f64b\ufe0f?", rf"()(?: \(deferred {_DATE}\))?"),
    "open": _form("open|todo|no|unproven|partly|parked|running|merged", "()"),
}
_REFERENCE = re.compile(r"(?=[a-f]*\d)(?=\d*[a-f])[0-9a-f]{7,40}|(?:::|test_)\w+|#\d+|\d{8}T\d{6}Z(?:-[0-9a-f]+)?")
# Over the words of the evidence, a reference written `@` and `9/9` written `=`; one way to match, so linear.
_EVIDENCE = re.compile(
    r"(?:(?:(?:ran:?|run|see|suite|record|and|at|on|in|full gate run) )*"
    r"(?:@ |pr (?:@|\d+) |rc=0 |exit 0 |all pass |same run |passed |= |0 (?:fail|fails|failed|failures|errors) "
    r"|[1-9]\d* (?:(?:and )?[1-9]\d* )*(?:tests )?(?:pass|passes|passed) (?:\d+ skipped )?))+")


@dataclass
class Stated:
    kind: str
    date: str  # written right after the state word, else ""
    evidence: str  # what a done cell says after that, verbatim


def valid_date(text: str) -> bool:
    return bool(re.fullmatch(_DATE, text)) and pi._is_date(text)


def _word(token: str) -> str:
    if token in ("@", "="):  # its own marks stand for nothing a page says
        return "?"
    token = token.rstrip(".")
    if _REFERENCE.fullmatch(token) or FILE.fullmatch(token) or valid_date(token):
        return "@"
    whole = re.fullmatch(r"([1-9]\d*)/([1-9]\d*)", token)
    return "=" if whole and whole[1] == whole[2] else token.lower()


def _is_evidence(text: str) -> bool:
    plain = re.sub(r"`[^`]+`", " #0 ", text)  # a code span is a reference, whatever it holds
    plain = re.sub(r"(:\d+(?:-\d+)?)(?:,\d+(?:-\d+)?)+", r"\1", plain)  # `a.md:11,38-47` is one reference
    words = [w for w in re.split(r"[\s;,()]+", plain) if w]
    return plain.count("(") == plain.count(")") and bool(_EVIDENCE.fullmatch("".join(f"{_word(w)} " for w in words)))


def read_state(cell: str) -> Stated | None:
    for kind, form in _FORMS.items():
        if found := form.fullmatch(cell):
            dates = [d for d in found.groups()[1:5] if d]
            evidence = found[6] or ""
            if len(dates) > 1 or not all(map(valid_date, dates)) or (evidence and not _is_evidence(evidence)):
                return None
            return Stated(kind, dates[0] if dates else "", evidence)
    return None


# `land`: built, with only the merge, the deploy or a live check left. Read from the State cell and the status columns,
# never from what the task says must be true: a page's own words for work that exists.
_BUILT = re.compile(
    r"\b(?:merged|built|queued|deployed)\b"
    r"|\bnot (?:yet )?proven live\b"
    r"|\b(?:live|prod|render|upload|deploy)[\w ]{0,20}?(?:check|proof|test|cell)s? (?:still )?owed\b", re.I)
_BUILT_STATE = re.compile(r"[\W_]*(?:unproven|merged)\b", re.I)
# Something is still to be written, or fails: any of these keeps the row open whatever else it says.
_UNBUILT = re.compile(
    r"\bpartly\b|\bpartial(?:ly)?\b|\bhalf\b|\bnot (?:yet )?built\b|\bnot (?:yet )?started\b|\bnothing built\b"
    r"|\bstill (?:open|red|fail\w*|need\w*|missing)\b|\bneeds files\b|\bthe rest\b|\bexcept\b|\bfirst pass\b"
    r"|\bunconfirmed\b|\bwaits? for (?:their|its|the|a) branch\b|\b[1-9]\d* red\b(?! (?:now )?fixed)|\bqueued for (?:a )?build\b|\bto be built\b", re.I)
_NOT_STARTED = re.compile(r"[\W_]*(?:todo|no|parked|running|partly)\b", re.I)


def built(cell: str, status: str) -> bool:
    """Whether an open row's State cell and status columns say the work is built."""
    said = f"{cell} ; {status}"
    if _NOT_STARTED.match(cell) or _UNBUILT.search(said):
        return False
    return bool(_BUILT_STATE.match(cell) or _BUILT.search(said))
