"""The orchkit README verb table lists every verb once and says whether it writes state."""
import re
from pathlib import Path

from orchkit import cli

README = Path(__file__).resolve().parents[2] / "plugins" / "supespec" / "orchkit" / "README.md"


def _verb_rows():
    rows = []
    in_table = False
    for line in README.read_text().splitlines():
        if line.startswith("| command |"):
            in_table = True
            continue
        if not in_table:
            continue
        if not line.startswith("|"):
            break
        if set(line.replace("|", "").strip()) <= {"-", " "}:
            continue
        cells = re.split(r"(?<!\\)\|", line.strip().strip("|"))
        rows.append([c.strip() for c in cells])
    return rows


def test_the_verb_table_has_a_writes_state_column():
    header = next(l for l in README.read_text().splitlines() if l.startswith("| command |"))
    assert [c.strip() for c in header.strip().strip("|").split("|")] == ["command", "purpose", "writes state"]


def test_every_command_has_exactly_one_table_row():
    names = []
    for cells in _verb_rows():
        names.extend(re.findall(r"`orchkit ([a-z-]+)`", cells[0]))
    for verb in cli.COMMANDS:
        assert names.count(verb) == 1, (verb, names.count(verb))
    assert sorted(set(names) - set(cli.COMMANDS)) == []


def test_every_row_says_whether_it_writes_state():
    rows = _verb_rows()
    assert rows
    for cells in rows:
        assert len(cells) == 3, cells[0]
        third = cells[2]
        assert third == "no" or third == "yes" or third.startswith("yes ("), (cells[0], third)


def test_the_super_row_lists_every_super_verb_including_watch_and_supervise():
    row = next(cells for cells in _verb_rows() if "`orchkit super`" in cells[0])
    for verb in cli.SUPER_VERBS:
        assert f"`{verb}" in row[1], verb
    assert {"watch", "supervise"} <= set(cli.SUPER_VERBS)


def test_the_readme_documents_the_watcher_events_the_stale_window_and_the_seat():
    text = README.read_text()
    for must in ("orchkit super watch", "orchkit super supervise", "DEAD", "BLOCKED", "QUESTION", "DONE", "STALE",
                 "watch.stale_minutes", "tmux", "--remote-control=<name>-watch"):
        assert must in text, must


def test_state_and_finding_rows_name_the_subcommands_that_write():
    by_verb = {}
    for cells in _verb_rows():
        for name in re.findall(r"`orchkit ([a-z-]+)`", cells[0]):
            by_verb[name] = cells[2]
    assert by_verb["state"] == "yes (init, live, set)"
    assert by_verb["finding"] == "yes (next)"
