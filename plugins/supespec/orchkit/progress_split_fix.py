"""The rules `orchkit progress split --fix` adds to the strict ones. Pure. Each either keeps a line's words and gives it
a state that cannot tick it, or says nothing, and the line is then listed as a leftover.

  State cell   a leading `user-only`, `blocked`, `waiting` (or another word of the user's) with more words after it is
               waiting on the user; `unproven`, `partly`, `parked`, `running`, `todo`, `merged` or `done` with more
               words is open, never done (`parked` then waits, as all parked work does: `progress_split_read`). The
               whole cell is carried in `Done when`, never in `Proof`. Any other cell is not covered.
  other cells  a column with no place of its own is carried as `name: value`.
  labels       `Done, with proof:` may name the proof; a `Dropped (...)` table is not open work and stays in the
               archive; a `Proof is ...` line above a done table says nothing about state.
  wording      a date alone, in a section item or line, does not change the state the section gives.
"""
from __future__ import annotations

import re

_LEAD = re.compile(
    r"(\*\*)?(?:(user-only|waiting|blocked|user|\U0001f64b\ufe0f?)"
    r"|(open|todo|no|unproven|partly|parked|running|merged|done))(?(1)\*\*)(?=$|[\s:;,.(])", re.I)
_DONE_LABEL = re.compile(r"(\*\*)?done, with(?: \w+)? proof:?(?(1)\*\*)", re.I)
_DROPPED_LABEL = re.compile(r"(\*\*)?dropped \([^()]*\):?(?(1)\*\*)", re.I)
_PROOF_NOTE = re.compile(r"proof (?:is|means) ", re.I)
_STATE_WORD = re.compile(r"\b(?:done|dropped|completed|finished|open|not|reopened|reverted)\b|~~|\[[ xX]\]", re.I)


def leading(cell: str) -> str:
    """`open` or `waiting` when the cell begins with such a state word, else "". Never `done` or `dropped`. A cell that
    is one of the strict forms is read by `read_state`, which is asked first."""
    found = _LEAD.match(cell)
    return "" if not found else "waiting" if found[2] else "open"


def done_label(line: str) -> bool:
    return bool(_DONE_LABEL.fullmatch(line))


def dropped_label(line: str) -> bool:
    return bool(_DROPPED_LABEL.fullmatch(line))


def proof_note(line: str) -> bool:
    return bool(_PROOF_NOTE.match(line)) and not _STATE_WORD.search(line)
