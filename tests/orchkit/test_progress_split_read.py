"""`progress_split_read.read`: every task table on a legacy page, from small invented fixtures."""
import pytest

from orchkit.progress_split_read import read


def table(header, *rows):
    head = "| " + " | ".join(header) + " |"
    sep = "|" + "---|" * len(header)
    return "\n".join([head, sep, *("| " + " | ".join(r) + " |" for r in rows)]) + "\n"


# (header, row, expected id, text, check, needs)
SHAPES = {
    "dns": (["ID", "Item (what must be true)", "Source", "Check (command or evidence that proves it)", "Depends", "State"],
            ["A1", "lamp is on", "user", "look", "A0", "open"], "A1", "lamp is on", "look", "A0"),
    "eight-columns": (["Item", "What must be true", "Source", "Check", "Depends on", "Kind", "State", "Spec tasks"],
                 ["P01", "door shuts", "spec", "push it", "P00", "build", "no", "T1"], "P01", "door shuts", "push it", "P00"),
    "six-columns": (["Item", "Must be true", "Source", "Check", "Needs", "State"],
                ["G1-1", "tap drips not", "user", "watch", "-", "todo"], "G1-1", "tap drips not", "watch", "-"),
    "owner-marks": (["Item", "Must be true", "Source", "Check that proves it", "After", "State", "Owner", "Marks"],
                ["B-2", "kite flies", "me", "run", "B-1", "partly", "x", ""], "B-2", "kite flies", "run", "B-1"),
    "supespec": (["Item", "Done when", "Source", "Check", "After", "State"],
                 ["C3", "cup is full", "me", "pour", "C2", "done 2026-01-02"], "C3", "cup is full", "pour", "C2"),
    "bridge": (["Item", "Done when", "Source", "Check", "State"],
               ["D4", "rope holds", "me", "pull", "blocked"], "D4", "rope holds", "pull", ""),
    "doctrine": (["Id", "What must be true", "Source", "Check", "Depends", "State"],
                 ["E5", "bell rings", "me", "ring", "E4", "waiting"], "E5", "bell rings", "ring", "E4"),
    "true": (["ID", "What is true", "Proof", "State"],
             ["F6", "sun sets", "seen", "open"], "F6", "sun sets", "seen", ""),
}


@pytest.mark.parametrize("name", list(SHAPES))
def test_header_shape(name):
    header, row, ident, text, check, needs = SHAPES[name]
    items, packets, skipped = read("## Tasks\n\n" + table(header, row))
    assert (packets, skipped) == ([], [])
    [item] = items
    assert (item.id, item.text, item.check, item.needs) == (ident, text, check, needs)
    assert item.state == row[header.index("State")]
    assert item.line == 5
    assert item.cells["source" if "Source" in header else "proof"] == row[2]


def test_nearest_group_heading_and_line_number():
    head = ["Item", "Must be true", "State"]
    text = ("## Plan\n\n### G1 pipes\n\n" + table(head, ["G1-1", "a", "open"])
            + "\n#### sinks\n\nwords\n\n" + table(head, ["G1-2", "b", "open"])
            + "\n## Other\n\n" + table(head, ["Z1", "c", "open"]))
    items, _, _ = read(text)
    assert [(i.id, i.heading, i.line) for i in items] == [
        ("G1-1", "G1 pipes", 7), ("G1-2", "sinks", 15), ("Z1", "", 21)]


def test_done_and_dropped_tables_without_state():
    text = ("## Done\n\n" + table(["Item", "Must be true", "Proof"], ["H1", "a", "commit abc"])
            + "\n## Dropped\n\n" + table(["Item", "Why"], ["H2", "moot"]))
    items, _, skipped = read(text)
    assert [(i.id, i.state, i.check) for i in items] == [("H1", "done", "commit abc"), ("H2", "dropped", "")]
    assert items[1].cells["why"] == "moot"
    assert skipped == []


def test_done_table_without_state_under_a_subheading_of_no_done_is_skipped():
    items, _, skipped = read("## Done\n\n### notes\n\n" + table(["Id", "What", "Source", "Proof"], ["S1", "a", "b", "c"]))
    assert items == [] and skipped == [("notes", 1)]


def test_packet_table_gives_packets_not_items():
    text = "### Packets\n\n" + table(["Order", "Packet", "Goal", "Closes", "After", "Waits on"],
                                     ["1", "K1", "tidy", "P01, P02", "-", "user"])
    items, packets, skipped = read(text)
    assert items == [] and skipped == []
    [packet] = packets
    assert (packet.name, packet.closes, packet.heading, packet.line) == ("K1", "P01, P02", "Packets", 5)
    assert packet.cells["waits on"] == "user"


def test_escaped_pipes():
    items, _, _ = read(table(["ID", "Done when", "Check", "State"], ["A1", r"a \| b", r"x \|", "open"]))
    assert (items[0].text, items[0].check, items[0].state) == ("a | b", "x |", "open")


def test_skipped_table_is_listed_with_its_row_count():
    text = ("## Hosts\n\n" + table(["Host", "Role"], ["a", "b"], ["c", "d"])
            + "\n## Flags\n\n" + table(["Name", "State"], ["x", "on"]))
    assert read(text) == ([], [], [("Hosts", 2), ("Flags", 1)])


def test_tables_in_fences_are_ignored():
    inner = table(["ID", "Done when", "State"], ["A1", "a", "open"])
    text = "```\n" + inner + "```\n\n~~~~md\n~~~\n## Done\n" + inner + "~~~~\n"
    assert read(text) == ([], [], [])


def test_short_and_blank_rows_and_crlf():
    text = table(["ID", "Done when", "State"], ["A1"], ["", "", ""], ["", "orphan", "open"]).replace("\n", "\r\n")
    items, _, _ = read(text)
    assert [(i.id, i.text, i.state) for i in items] == [("A1", "", ""), ("", "orphan", "open")]


@pytest.mark.parametrize("label", ["Done, with proof:", "**Done:**"])
def test_a_done_label_line_marks_a_table_without_state(label):
    text = ("### Items\n\n" + table(["ID", "Done when", "State"], ["A1", "a", "open"])
            + "\n" + label + "\n\n" + table(["Id", "What", "Proof"], ["H1", "a", "commit abc"])
            + "\nSee also:\n\n" + table(["Id", "What", "Proof"], ["H2", "b", "x"]))
    items, _, skipped = read(text)
    assert [(i.id, i.state) for i in items] == [("A1", "open"), ("H1", "done")]
    assert skipped == [("Items", 1)]


def test_dropped_item_column_is_an_id():
    items, _, skipped = read("## Dropped\n\n" + table(["Dropped item", "Date", "Ruling"], ["old kettle", "2029-01-02", "no"]))
    assert skipped == []
    assert [(i.id, i.state) for i in items] == [("old kettle", "dropped")]
