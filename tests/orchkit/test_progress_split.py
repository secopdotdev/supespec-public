"""`orchkit progress split`: the count proof, the dry run and the check on its result. Invented pages; no clock."""
import signal

import pytest

from orchkit import progress_index as pi, progress_split_group as grouping, progress_split_write as writer, progress_write
from test_progress_read import git, make_repo, run

PLANS = "docs/superpowers/plans"
STANDARD = ("---\ntype: plan\ndate: 2029-01-01\nitem: R10\nstatus: open\n---\n# Old work Implementation Plan\n\n"
            "## Tasks\n\n| ID | Task | Done when | Needs | State | Proof |\n|---|---|---|---|---|---|\n"
            "| R10.1 | t | d | - | open | |\n\n### Task 1: t\n\nDone when: d\n")
MIXED = """# Progress

**Goal:** Ship the widget.

## Sequence to 100%

| Item | Done when | Check | Needs | State | Reason |
|---|---|---|---|---|---|
| A-1 | parts listed | `make list` | - | done 2029-01-02 |
| A-2 | parts cut \\| sanded | saw | A-1, Z-9 | open |
| B-1 | frame built | frame stands | - | blocked |
| B-2 | frame painted | swatch | - | dropped 2029-01-03 | no paint |
| C-1 | logo drawn | | - | done |

## Waiting on you

| Question | Plan | Blocks |
|---|---|---|
| Which paint? Pick: blue | B-1 | painting |

## Deferred

- a second widget

## Tools

| Tool | Use |
|---|---|
| saw | cut |
| brush | paint |
"""


def large():
    """Long header text, many groups, groups over the task limit, long titles, packets and every state."""
    lines = ["# Progress", "", "## Goal", "", *(f"Fact {n}: " + "x" * 200 for n in range(100)), "",
             "## Sequence to 100%", ""]
    states = ["done 2029-01-02", "open", "blocked", "dropped 2029-01-03", "todo"]
    total = 0
    for g in range(40):
        lines += [f"### Group {g}: " + "a long heading about the work of this group " * 2, "",
                  "| ID | Done when | Check | Needs | State |", "|---|---|---|---|---|"]
        for n in range(1, 21):
            state = "done 2029-01-02" if g % 10 == 0 else states[n % 5]
            need = f"G{g}-{n - 1}" if n > 1 else (f"G{g - 1}-1" if g else "-")
            lines.append(f"| G{g}-{n} | " + f"thing {n} of group {g} is true " * 6 + f"| check {n} | {need} | {state} |")
            total += 1
        lines.append("")
    lines += ["## Carry-over", "", *(f"- sand edge {n}" for n in range(30)), ""]
    return "\n".join(lines), total


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(pi, "today", lambda: "2030-05-05")


def tree(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() if p.is_file() else None
            for p in root.rglob("*")  # .scratch holds the tool's own ignored log of the verbs run
            if not {".git", ".scratch"} & set(p.relative_to(root).parts)}


def repo_with(tmp_path, monkeypatch, files):
    repo = make_repo(tmp_path / "repo", files)
    monkeypatch.chdir(repo)
    return repo


def commit_all(repo):
    git(repo, "add", "--", "progress.md", "docs", ".claude", "roadmap.md")
    git(repo, "commit", "-m", "split")


def line(out, start):
    return next(text for text in out.splitlines() if text.startswith(start))


def test_counts_are_equal_and_reported(tmp_path, monkeypatch, capsys):
    repo = repo_with(tmp_path, monkeypatch, {"progress.md": MIXED, f"{PLANS}/2029-01-01-old.md": STANDARD})
    code, out, err = run(capsys, "split", "--map", str(tmp_path / "map.tsv"))
    assert code == 0, out + err
    assert line(out, "before:") == "before: open=1 waiting=1 done=2 dropped=1"
    assert line(out, "after:") == "after: open=1 waiting=1 done=2 dropped=1"
    assert line(out, "from other sections:") == "from other sections: open=1 waiting=1 done=0 dropped=0"
    assert "unmatched: A-2: unknown need: Z-9" in out
    assert "skipped: Tools: 2 rows" in out
    assert f"plan R10 {PLANS}/2029-01-01-old.md: 0 tasks from the old page" in out
    mapping = dict(row.split("\t") for row in (tmp_path / "map.tsv").read_text().splitlines())
    assert set(mapping) == {"A-1", "A-2", "B-1", "B-2", "C-1"}
    assert all(new.startswith("R") for new in mapping.values())
    assert (repo / "docs/progress-archive.md").read_bytes() == MIXED.encode()


def test_dry_run_writes_nothing(tmp_path, monkeypatch, capsys):
    repo = repo_with(tmp_path, monkeypatch, {"progress.md": MIXED})
    before = tree(repo)
    code, out, err = run(capsys, "split", "--dry-run", "--map", str(tmp_path / "map.tsv"))
    assert code == 0, out + err
    assert "after: open=1 waiting=1 done=2 dropped=1" in out and "dry run: nothing written" in out
    assert tree(repo) == before and not (tmp_path / "map.tsv").exists()
    assert git(repo, "status", "--porcelain") == ""


@pytest.mark.parametrize("fault", ["lost", "twice", "state", "proof", "date"])
def test_a_lost_or_changed_row_exits_1_and_writes_nothing(tmp_path, monkeypatch, capsys, fault):
    repo = repo_with(tmp_path, monkeypatch, {"progress.md": MIXED})
    real = grouping.group

    def faulty(*args):
        result = real(*args)
        tasks = next(p for p in result.plans if p.done).tasks  # A-1, B-2 and C-1: the plan of the finished rows
        if fault == "lost":
            tasks.pop()
        elif fault == "twice":
            tasks[-1].title = tasks[0].title
        elif fault == "proof":
            tasks[0].proof = tasks[0].proof[:-1]
        elif fault == "date":
            tasks[0].state = pi.State("done", "2029-01-09")
        else:
            tasks[0].state, tasks[0].proof = pi.State("open"), ""
        return result

    monkeypatch.setattr(grouping, "group", faulty)
    before = tree(repo)
    code, out, err = run(capsys, "split", "--map", str(tmp_path / "map.tsv"))
    assert code == 1, out + err
    assert "nothing written" in err
    assert tree(repo) == before and not (tmp_path / "map.tsv").exists()


def test_a_split_page_is_nothing_to_do(tmp_path, monkeypatch, capsys):
    repo = repo_with(tmp_path, monkeypatch, {"progress.md": MIXED})
    assert run(capsys, "split")[0] == 0
    before = tree(repo)
    code, out, err = run(capsys, "split")
    assert code == 0 and "nothing to do" in out, out + err
    assert tree(repo) == before


def test_an_existing_map_file_is_not_written_over(tmp_path, monkeypatch, capsys):
    repo = repo_with(tmp_path, monkeypatch, {"progress.md": MIXED})
    (tmp_path / "map.tsv").write_text("mine\n")
    before = tree(repo)
    assert run(capsys, "split", "--map", str(tmp_path / "map.tsv"))[0] == 1
    assert tree(repo) == before and (tmp_path / "map.tsv").read_text() == "mine\n"


@pytest.mark.parametrize("argv", [["--apply"], ["--map"]])
def test_bad_arguments_are_usage(tmp_path, monkeypatch, capsys, argv):
    repo_with(tmp_path, monkeypatch, {"progress.md": MIXED})
    assert run(capsys, "split", *argv)[0] == 64


@pytest.mark.parametrize("branch", ["main", "docs/split"])
def test_check_accepts_a_mixed_result(tmp_path, monkeypatch, capsys, branch):
    repo = repo_with(tmp_path, monkeypatch, {"progress.md": MIXED, f"{PLANS}/2029-01-01-old.md": STANDARD})
    if branch != "main":
        git(repo, "checkout", "-b", branch)
    assert run(capsys, "split")[0] == 0
    code, out, err = run(capsys, "check")
    assert code == 0, out + err
    commit_all(repo)
    code, out, err = run(capsys, "check")
    assert code == 0, out + err


def test_check_accepts_a_large_result_and_the_index_fits(tmp_path, monkeypatch, capsys):
    page, total = large()
    repo = repo_with(tmp_path, monkeypatch, {"progress.md": page})
    git(repo, "checkout", "-b", "docs/split")
    code, out, err = run(capsys, "split")
    assert code == 0, out + err
    counts = dict(part.split("=") for part in line(out, "after:").split()[1:])
    assert sum(map(int, counts.values())) == total
    assert line(out, "before:")[len("before:"):] == line(out, "after:")[len("after:"):]
    index = (repo / "progress.md").read_bytes()
    assert len(index) <= 16 * 1024
    assert "docs/progress-archive.md" in index.decode() and "shortened" in out
    commit_all(repo)
    code, out, err = run(capsys, "check")
    assert code == 0, out + err


HEAD = "| Item | Done when | Check | Needs | State |\n|---|---|---|---|---|\n"


def legacy(rows="| A-1 | one | c | - | open |\n", more=""):
    return "# Progress\n\n**Goal:** x\n\n## Sequence to 100%\n\n" + HEAD + rows + "\n" + more


def refused(tmp_path, monkeypatch, capsys, files, *said):
    repo = repo_with(tmp_path, monkeypatch, files)
    before = tree(repo)
    code, out, err = run(capsys, "split")
    assert code == 1, out + err
    for words in said:
        assert words in err
    assert tree(repo) == before
    return repo


UNREAD = {
    "blank line": legacy("| A-1 | one | c | - | open |\n\n| A-2 | two | c | - | open |\n"),
    "comment": legacy("| A-1 | one | c | - | open |\n<!-- marker -->\n| A-2 | two | c | - | open |\n"),
    "no leading pipe in the table": "# P\n\n## Sequence to 100%\n\nItem | Done when | State\n---|---|---\nA-2 | two | open\n",
    "no leading pipe on a row": legacy("| A-1 | one | c | - | open |\nA-2 | two | c | - | open\n"),
    "no leading pipe after a blank line": legacy("| A-1 | one | c | - | open |\n\nA-2 | two | c | - | open |\n"),
    "unclosed fence": legacy(more="```\ncode\n\n## More\n\n" + HEAD + "| A-2 | two | c | - | open |\n"),
    "quoted": legacy(more="> | ID | Done when | State |\n> |---|---|---|\n> | A-2 | two | open |\n"),
}


@pytest.mark.parametrize("shape", list(UNREAD))
def test_f1_a_row_that_is_not_read_refuses_by_name(tmp_path, monkeypatch, capsys, shape):
    refused(tmp_path, monkeypatch, capsys, {"progress.md": UNREAD[shape]}, "A-2 | two", "line ")


def test_a_page_with_lone_carriage_returns_is_refused(tmp_path, monkeypatch, capsys):
    refused(tmp_path, monkeypatch, capsys, {"progress.md": legacy().replace("\n", "\r")}, "carriage return")


def test_every_row_and_list_item_not_moved_is_listed_by_name(tmp_path, monkeypatch, capsys):
    more = ("## Blocked by vendor\n\n- call the vendor\n  - ask for Sam\n1. send the form\n\n"
            "## Tools\n\n| Tool | Use |\n|---|---|\n| saw | cut |\n\n"
            "## Waiting on you\n\n- none\n\n```\n- an example in a fence\n```\n")
    repo_with(tmp_path, monkeypatch, {"progress.md": legacy(more=more)})
    code, out, err = run(capsys, "split", "--dry-run")
    assert code == 0, out + err
    listed = [text for text in out.splitlines() if text.startswith("kept in the archive only: line ")]
    for name in ("call the vendor", "ask for Sam", "send the form", "saw | cut", "none"):
        assert any(text.endswith(f": {name}") for text in listed), (name, listed)
    assert "an example in a fence" not in out and "A-1" not in "".join(listed)


def test_f2_a_row_with_a_mark_in_the_first_cell_becomes_a_task(tmp_path, monkeypatch, capsys):
    more = ("## Waiting on you\n\n| | Question | Pick |\n|---|---|---|\n| \U0001f64b | Which paint? | blue |\n"
            "| | Which size? | big |\n| ? | Which wood? | oak |\n\n## Carry-over\n\n| # | Open task | Why |\n"
            "|---|---|---|\n| - | sand edge | late |\n\n## Deferred\n\n| | Idea |\n|---|---|\n| - | a second widget |\n\n"
            "## Steps only you can do\n\n| | Step |\n|---|---|\n| - | sign the form |\n")
    repo = repo_with(tmp_path, monkeypatch, {"progress.md": legacy(more=more)})
    code, out, err = run(capsys, "split")
    assert code == 0, out + err
    assert line(out, "from other sections:") == "from other sections: open=2 waiting=4 done=0 dropped=0"
    plans = "".join(p.read_text() for p in (repo / PLANS).glob("*.md"))
    for words in ("Which paint?", "Which size?", "Which wood?", "sand edge", "a second widget", "sign the form"):
        assert words in plans


def test_f6_text_kept_only_in_the_archive_is_reported(tmp_path, monkeypatch, capsys):
    more = ("## Waiting on you\n\nDecide the colour before Friday.\n\n- a listed question\n\n"
            "## Resume point\n\nhalfway through\n")
    repo_with(tmp_path, monkeypatch, {"progress.md": legacy(more=more)})
    code, out, err = run(capsys, "split", "--dry-run")
    assert code == 0, out + err
    assert "unmatched: Waiting on you: text that is not a table or a list" in out
    assert "section kept only in the archive: Resume point" in out


def failing_saves(monkeypatch, fails):
    real = progress_write.save

    def save(root, path, body):
        if fails(path, body):
            raise OSError(f"cannot write {path.name}")
        real(root, path, body)

    monkeypatch.setattr(progress_write, "save", save)


def test_f3_a_file_that_cannot_be_written_leaves_the_repo_as_before(tmp_path, monkeypatch, capsys):
    repo = repo_with(tmp_path, monkeypatch, {"progress.md": MIXED, ".claude/settings.json": "{}\n"})
    before = tree(repo)
    failing_saves(monkeypatch, lambda path, body: path == repo / ".claude/settings.json")
    code, out, err = run(capsys, "split")
    assert code == 2, out + err
    assert tree(repo) == before


def test_f3_a_file_that_cannot_be_restored_is_named_and_blocks_the_rerun(tmp_path, monkeypatch, capsys):
    repo = repo_with(tmp_path, monkeypatch, {"progress.md": MIXED, ".claude/settings.json": "{}\n"})
    calls = []

    def fails(path, body):
        if path.name == "settings.json" and path.is_relative_to(repo):
            calls.append(path)
            path.write_bytes(b"half")
            return True
        return False

    failing_saves(monkeypatch, fails)
    code, out, err = run(capsys, "split")
    assert code == 2 and "not restored" in err and ".claude/settings.json" in err, out + err
    assert list((repo / PLANS).glob("*.md")) == [], "every other file is put back"
    assert (repo / "docs/progress-archive.md").exists()
    monkeypatch.undo()
    monkeypatch.chdir(repo)
    before = tree(repo)
    code, out, err = run(capsys, "split")
    assert code == 1 and "earlier run" in err, out + err
    assert tree(repo) == before


def test_f4_the_rerun_after_a_killed_run_is_refused(tmp_path, monkeypatch, capsys):
    repo = repo_with(tmp_path, monkeypatch, {"progress.md": MIXED})
    (repo / "docs").mkdir()
    (repo / "docs/progress-archive.md").write_bytes(MIXED.encode())
    before = tree(repo)
    code, out, err = run(capsys, "split")
    assert code == 1 and "earlier run" in err, out + err
    assert tree(repo) == before


def test_f4_sigterm_during_the_write_restores_the_tree(tmp_path, monkeypatch, capsys):
    repo = repo_with(tmp_path, monkeypatch, {"progress.md": MIXED})
    before = tree(repo)
    real = progress_write.save

    def save(root, path, body):
        real(root, path, body)
        if root == repo and path.name == "roadmap.md":
            assert signal.getsignal(signal.SIGTERM) not in (signal.SIG_DFL, signal.SIG_IGN), "no handler"
            signal.raise_signal(signal.SIGTERM)

    monkeypatch.setattr(progress_write, "save", save)
    with pytest.raises(progress_write.Stopped):
        run(capsys, "split")
    assert tree(repo) == before


@pytest.mark.parametrize("key", ["done_page", "overview"])
def test_f5_two_outputs_on_one_path_are_refused(tmp_path, monkeypatch, capsys, key):
    refused(tmp_path, monkeypatch, capsys,
            {"progress.md": MIXED, ".supespec/orchkit.toml": f'[progress]\n{key} = "docs/progress-archive.md"\n'},
            "docs/progress-archive.md", "two outputs")


def test_f7_a_replaced_item_value_is_noted(tmp_path, monkeypatch, capsys):
    plan = "---\ntype: plan\nitem: SEC-4 keep\nstatus: open\n---\n# Real plan\n"
    page = legacy(f"| A-1 | [p]({PLANS}/2029-01-01-real.md) | c | - | open |\n")
    repo_with(tmp_path, monkeypatch, {"progress.md": page, f"{PLANS}/2029-01-01-real.md": plan})
    code, out, err = run(capsys, "split", "--dry-run")
    assert code == 0, out + err
    assert f"note: {PLANS}/2029-01-01-real.md: `item: SEC-4 keep` is replaced by `item: R1`" in out


def test_f8_a_row_too_large_for_a_plan_is_refused(tmp_path, monkeypatch, capsys):
    page = legacy("| A-1 | " + "word " * 9000 + " | c | - | open |\n")
    refused(tmp_path, monkeypatch, capsys, {"progress.md": page}, "line 9", "40960")


def test_f9_a_long_chain_of_needs_is_walked():
    graph = {f"R{n}": [f"R{n + 1}"] for n in range(20000)}
    graph["R20000"] = ["R0"]
    assert writer._break_cycles(graph) == [("R19999", "R20000")]


@pytest.mark.parametrize("cell", ["a/" * 40000, "-" * 40000 + "a", "[" * 40000, "a" + " " * 40000 + "b"])
def test_f10_a_long_cell_is_read_quickly(tmp_path, monkeypatch, capsys, cell):
    page = legacy(f"| A-1 | {cell} | c | - | open |\n", f"## Carry-over\n\n- {cell}\n\n### {cell}\n")
    repo_with(tmp_path, monkeypatch, {"progress.md": page})
    def too_slow(*_):
        raise AssertionError("a long cell is not read quickly")

    previous = signal.signal(signal.SIGALRM, too_slow)
    signal.alarm(20)
    try:
        run(capsys, "split", "--dry-run")
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


@pytest.mark.parametrize("cell", ["\u2705", "**\u2713**"])
def test_f11_a_lone_check_mark_is_done(tmp_path, monkeypatch, capsys, cell):
    repo_with(tmp_path, monkeypatch, {"progress.md": legacy(f"| A-1 | one | c | - | {cell} |\n")})
    code, out, err = run(capsys, "split", "--dry-run")
    assert code == 0, out + err
    assert line(out, "after:") == "after: open=0 waiting=0 done=1 dropped=0"


def test_an_index_that_cannot_fit_is_refused(tmp_path, monkeypatch, capsys):
    page = "# Progress\n\n" + "".join(
        f"### Group {g}\n\n| ID | Done when | State |\n|---|---|---|\n| G{g}-1 | x | open |\n\n" for g in range(200))
    repo = repo_with(tmp_path, monkeypatch, {"progress.md": page})
    before = tree(repo)
    code, out, err = run(capsys, "split")
    assert code == 1 and "16384" in err, out + err
    assert tree(repo) == before


@pytest.mark.parametrize("row", [
    "| A-1 | one | c | - | done `cat a | wc` |\n",  # the pipe cuts the cell in two
    "| A-1 | one | c | - | done | `log` |\n",  # a cell under no header
])
def test_a_cell_under_no_column_is_refused(tmp_path, monkeypatch, capsys, row):
    refused(tmp_path, monkeypatch, capsys, {"progress.md": legacy(row)}, "line ", "A-1")


def table(header, *rows, heading="Sequence to 100%"):
    lines = [header, ["---"] * len(header), *rows]
    return f"# Progress\n\n**Goal:** x\n\n## {heading}\n\n" + "".join("| " + " | ".join(r) + " |\n" for r in lines)


PLAIN = ["ID", "What", "State"]


@pytest.mark.parametrize("page, said", [
    (table([*PLAIN, "Notes"], ["A-1", "t", "done 2029-03-01", "make x rc=0"]), "notes"),
    (table(["ID", "What", "Done when", "State"], ["A-1", "t", "u", "open"]), "`what`"),
    (table([*PLAIN, "Date", "Done"], ["A-1", "t", "done", "2029-03-01", "2029-03-02"]), "done"),
    (table([*PLAIN, "Why"], ["A-1", "t", "open", "t"]), "why"),
    (table(["ID", "What", "State", "Proof", "Needs"], ["A-1", "t", "done", "`a", "b`"]), "cut it"),
])
def test_split_f1_a_cell_the_task_does_not_carry_refuses(tmp_path, monkeypatch, capsys, page, said):
    refused(tmp_path, monkeypatch, capsys, {"progress.md": page}, "line 9", "A-1", said)


def test_split_f1_synonym_columns_are_carried_and_source_is_named(tmp_path, monkeypatch, capsys):
    page = table(["ID", "Item", "State", "Evidence", "Source"], ["A-1", "kettle boils", "done", "`boil` rc=0", "memo 4"])
    page += "\n## More\n\n" + table(["#", "Item", "Now -> target", "State"], ["K1", "heat", "cold -> hot", "open"]
                                    ).split("## Sequence to 100%\n\n")[1]
    repo = repo_with(tmp_path, monkeypatch, {"progress.md": page})
    code, out, err = run(capsys, "split")
    assert code == 0, out + err
    plans = "".join(p.read_text() for p in (repo / PLANS).glob("*.md"))
    for words in ("A-1 kettle boils", "`boil` rc=0", "K1 heat", "now -> target: cold -> hot"):
        assert words in plans
    assert "note: column `source` is kept only in the archive" in out


@pytest.mark.parametrize("cell", [
    "\u2705 user confirmed 2029-03-01", "\u2705 merged", "\u2705 not yet", "~~done~~ reopened, leaks",
    "\u274c done", "done but reopened", "done? no", "code done 2029-03-01", "user confirmed", "someday",
])
def test_split_f2_a_state_only_partly_understood_refuses(tmp_path, monkeypatch, capsys, cell):
    refused(tmp_path, monkeypatch, capsys, {"progress.md": table(PLAIN, ["A-1", "t", cell])}, "line 9", "A-1", "State")


@pytest.mark.parametrize("proof, date", [
    ("passed 2029-03-01", "2029-03-01"),
    ("passed 2029-03-01, again 2029-03-01", "2029-03-01"),
    ("docs/2029-03-01-log.md and `run 2029-03-02`", "2030-05-05"),
    ("from 2029-03-01 to 2029-03-02", "2030-05-05"),
])
def test_split_f3_the_one_date_of_the_proof_dates_the_row(tmp_path, monkeypatch, capsys, proof, date):
    repo = repo_with(tmp_path, monkeypatch, {"progress.md": table(["ID", "What", "Proof", "State"],
                                                                  ["A-1", "t", proof, "done"])})
    code, out, err = run(capsys, "split")
    assert code == 0, out + err
    assert f"| done {date} |" in "".join(p.read_text() for p in (repo / PLANS).glob("*.md"))


@pytest.mark.parametrize("more, said", [
    ("## Carry-over\n\n| Task | State |\n|---|---|\n| fix kettle | done 2029-03-01 |\n", "state"),
    ("## Carry-over\n\n| Task |\n|---|\n| fix kettle | run 9 |\n", "no column"),
    ("## Carry-over\n\n| Task | Why |\n|---|---|\n| run `a | b` |\n", "cut it"),
    ("## Carry-over\n\n| | Task |\n|---|---|\n| \u2705 | fix kettle |\n", "done"),
    ("## Waiting on you\n\n| Question | Date | State |\n|---|---|---|\n| which? | 2029-03-01 | answered |\n", "state"),
    ("## Deferred\n\n- [x] pot 2029-03-02\n", "date"),
    ("## Deferred\n\n- ~~pot~~\n", "wording"),
    ("## Deferred\n\n- \u2705 pot\n", "done"),
])
def test_split_f4_a_section_row_that_would_change_refuses(tmp_path, monkeypatch, capsys, more, said):
    refused(tmp_path, monkeypatch, capsys, {"progress.md": legacy(more=more)}, "line ", said)
