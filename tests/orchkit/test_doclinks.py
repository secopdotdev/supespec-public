"""`orchkit links table|stamp|check`: links to project documents, never outside the project, never a new way in."""

import datetime
import http.server
import subprocess
import threading
import time
from urllib.parse import unquote

import pytest
from orchkit import BROKEN, OK, REPORT, USAGE, cli, doclinks, layout, layout_new, parallel, progress_sources

NOON = datetime.datetime(2026, 12, 25, 18, 0, tzinfo=datetime.UTC).timestamp()
HOST = "docs.example.com"
ADDRESS = "192.0.2.10"
BEGIN = "[//]: # (orchkit:begin links)"
END = "[//]: # (orchkit:end links)"
LINE = ("Share document links with `orchkit links table <files>` when a plan, spec, progress or roadmap is "
        "finished, code merges, or a review is asked for.")
PLAN_REL = "docs/superpowers/plans/2026-12-20-thing.md"
PLAN = """---
type: plan
status: open
---
# Thing Implementation Plan

**Goal:** Make the thing work.

## Tasks

### Task 1: first

**Files:**
- Modify: `a.py`

- [x] step
- [ ] step

### Task 2: second

**Files:**
- Modify: `b.py`

- [ ] step
"""


def git(root, *args, when="2026-12-20T12:00:00-06:00", monkeypatch=None):
    env = {"GIT_AUTHOR_NAME": "T", "GIT_COMMITTER_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.com",
           "GIT_COMMITTER_EMAIL": "t@example.com", "GIT_COMMITTER_DATE": when, "GIT_AUTHOR_DATE": when,
           "PATH": "/usr/bin:/bin:/usr/local/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"}
    subprocess.run(["git", "-c", "commit.gpgsign=false", *args], cwd=root, check=True, capture_output=True, env=env)


def put(root, rel, text="x\n"):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode())
    return path


def commit(root, when="2026-12-20T12:00:00-06:00"):
    git(root, "add", "-A", when=when)
    git(root, "commit", "-q", "-m", "c", when=when)


@pytest.fixture(autouse=True)
def machine(tmp_path, monkeypatch):
    """A WSL machine with docport: one root `dev` over the projects folder, LAN on all addresses."""
    monkeypatch.setenv("ORCHKIT_NOW", str(NOON))
    monkeypatch.setenv("WSL_DISTRO_NAME", "Ubuntu")
    conf = tmp_path / "xdg-config"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(conf))
    put(conf, "docport/config.toml",
        f'[[roots]]\npath = "{tmp_path / "dev"}"\nlabel = "dev"\n\n[lan]\nbind = "all"\nport = 8080\n\n'
        f'[internet]\nenabled = true\nhostname = "{HOST}"\n')
    monkeypatch.setattr(doclinks, "detect_lan_ip", lambda: ADDRESS)
    monkeypatch.setattr(doclinks, "windows_root", lambda: None)  # never ask the real machine
    return conf


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "dev" / "group" / "my@proj"
    root.mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    put(root, "README.md")
    put(root, PLAN_REL, PLAN)
    commit(root)
    monkeypatch.chdir(root)
    return root


@pytest.fixture
def opted_in(machine):
    """The user's own file asks for links in stamped blocks."""
    put(machine, "supespec/links.toml", "stamp_links = true\n")


def links(*argv):
    return cli.main(["links", *argv])


def block_of(path):
    return path.read_text().split(BEGIN)[1].split(END)[0]


def table_row(capsys, rel=PLAN_REL):
    assert links("table", rel) == OK
    lines = capsys.readouterr().out.strip().split("\n")
    assert lines[0] == "| Document | For | Status | Last change | Links |"
    assert lines[1] == "|---|---|---|---|---|"
    assert len(lines) == 3
    return lines[2]


# --- the table ---------------------------------------------------------------

def test_a_row_names_describes_and_links_the_document(repo, capsys):
    row = table_row(capsys)
    abs_url = f"{repo}/{PLAN_REL}".replace("@", "%40")
    ident = "dev/group/my@proj"
    assert row == (
        f"| Thing Implementation Plan `{PLAN_REL}` | Make the thing work. | open | 2026-12-20 | "
        f"[Open](file://wsl.localhost/Ubuntu{abs_url}) · [VS Code](vscode://vscode-remote/wsl+Ubuntu{abs_url}:1:1) · "
        f"[Web](https://{HOST}/p/{ident}/-/d/{PLAN_REL}) · [LAN](http://{ADDRESS}:8080/p/{ident}/-/d/{PLAN_REL}) |")


def test_outside_wsl_the_local_links_are_plain(repo, capsys, monkeypatch):
    monkeypatch.delenv("WSL_DISTRO_NAME")
    row = table_row(capsys)
    abs_url = f"{repo}/{PLAN_REL}".replace("@", "%40")
    assert f"[Open](file://{abs_url})" in row and f"[VS Code](vscode://file{abs_url}:1:1)" in row


@pytest.mark.parametrize("answer", ["\\\\wsl.localhost\\Debian-x\\", "\\\\wsl$\\Debian-x\\"])
def test_a_shell_without_the_distro_variable_asks_wslpath(repo, capsys, monkeypatch, answer):
    monkeypatch.delenv("WSL_DISTRO_NAME")
    monkeypatch.setattr(doclinks, "windows_root", lambda: answer)
    row = table_row(capsys)
    assert "[Open](file://wsl.localhost/Debian-x/" in row and "vscode://vscode-remote/wsl+Debian-x/" in row


def test_the_unc_form_of_the_vs_code_link(repo, machine, capsys, monkeypatch):
    put(machine, "supespec/links.toml", 'vscode_form = "unc"\n')
    abs_url = f"{repo}/{PLAN_REL}".replace("@", "%40")
    assert f"[VS Code](vscode://file//wsl.localhost/Ubuntu{abs_url}:1:1)" in table_row(capsys)
    monkeypatch.delenv("WSL_DISTRO_NAME")  # there is no share to name outside WSL
    assert f"[VS Code](vscode://file{abs_url}:1:1)" in table_row(capsys)


def test_a_colon_in_a_path_is_encoded_and_only_the_position_stays_literal(repo, capsys):
    put(repo, "docs/a:1.md", "# T\n")
    row = table_row(capsys, "docs/a:1.md")
    assert "/docs/a%3A1.md:1:1)" in row and "/-/d/docs/a%3A1.md)" in row


def test_every_path_segment_is_percent_encoded(repo, capsys):
    name = "a b#c?d%e(f)g|h é.md"
    put(repo, f"docs/{name}", "# T\n")
    assert links("table", f"docs/{name}") == OK
    row = capsys.readouterr().out.strip().split("\n")[2]
    encoded = "docs/a%20b%23c%3Fd%25e%28f%29g%7Ch%20%C3%A9.md"
    assert row.count(encoded) == 4
    assert unquote(encoded) == f"docs/{name}"
    assert f"`docs/a b#c?d%e(f)g\\|h é.md`" in row


def test_file_content_cannot_add_a_link_or_break_the_table(repo, capsys):
    put(repo, "docs/bad.md", "---\nstatus: <img src=x>|[s](http://evil.example)\n---\n"
                             "# A | B [click](http://evil.example) <http://evil.example> ](\n\n"
                             "see www.evil.example, http://evil.example and x@evil.example | [ref][1]\n\n"
                             "[1]: http://evil.example\n")
    row = table_row(capsys, "docs/bad.md")
    cells = [c for c in __import__("re").split(r"(?<!\\)\|", row)]
    assert len(cells) == 7  # five cells between the outer pipes
    text = "".join(cells[1:5])
    assert "http://" not in text and "www.e" not in text and "x@e" not in text
    assert __import__("re").search(r"(?<!\\)[\[\]<>]", text) is None
    assert len(__import__("re").findall(r"(?<!\\)\]\(", row)) == 4  # only the four links


@pytest.mark.parametrize("text, expected", [
    ("---\ndescription: from the header\n---\n# T\n\n**Goal:** g\n\nprose\n", "from the header"),
    ("# T\n\nprose first\n\n**Goal:** g\n", "g"),
    ("# T\n\n> quote\n\n| a |\n\n<!-- c\nstill c -->\n\n## H\n\n```\ncode\n```\n\nreal prose\n", "real prose"),
    ("# T\n\n[//]: # (orchkit:begin other)\n\nmanaged\n\n[//]: # (orchkit:end other)\n\n- an item\n", "an item"),
    ("# T\n", "-"),
    ("# T\n\n" + "word " * 40 + "\n", ("word " * 20)[:97].rstrip() + "..."),
])
def test_the_purpose_column(repo, capsys, text, expected):
    put(repo, "docs/p.md", text)
    assert table_row(capsys, "docs/p.md").split(" | ")[1] == expected


@pytest.mark.parametrize("text, expected", [
    ("# T\n\n- [x] a\n- [ ] b\n* [X] c\n\n```\n- [ ] not one\n```\n", "2/3 tasks ticked"),
    ("---\nstatus: done\n---\n# T\n\n- [ ] a\n", "done"),
    ("# T\n", "-"),
])
def test_the_status_column(repo, capsys, text, expected):
    put(repo, "docs/p.md", text)
    assert table_row(capsys, "docs/p.md").split(" | ")[2] == expected


def test_a_title_falls_back_to_the_file_name(repo, capsys):
    put(repo, "docs/no-title.md", "words\n")
    assert table_row(capsys, "docs/no-title.md").startswith("| no-title.md `docs/no-title.md` |")


def test_last_change_is_uncommitted_for_an_edit_or_a_new_file(repo, capsys):
    assert " | 2026-12-20 | " in table_row(capsys)
    put(repo, PLAN_REL, PLAN + "more\n")
    assert " | uncommitted | " in table_row(capsys)
    put(repo, "docs/new.md", "# New\n")
    assert " | uncommitted | " in table_row(capsys, "docs/new.md")


@pytest.fixture
def zone(monkeypatch):
    def use(name):
        monkeypatch.setenv("TZ", name)
        time.tzset()
    yield use
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize("name, day", [("America/Chicago", "2026-12-22"), ("Pacific/Auckland", "2026-12-23")])
def test_last_change_is_the_local_date(repo, capsys, zone, name, day):
    zone(name)
    put(repo, PLAN_REL, PLAN + "late\n")
    commit(repo, when="2026-12-23T03:00:00+00:00")
    assert f" | {day} | " in table_row(capsys)


def test_no_file_means_the_progress_page_and_the_roadmap(repo, capsys):
    put(repo, "progress.md", "# Progress\n")
    assert links("table") == OK
    out = capsys.readouterr().out
    assert "`progress.md`" in out and "roadmap" not in out
    put(repo, "roadmap.md", "# Roadmap\n")
    assert links("table") == OK
    assert "`roadmap.md`" in capsys.readouterr().out


def test_no_file_and_no_page_is_reported(repo, capsys):
    assert links("table") == REPORT
    assert capsys.readouterr().out == ""


# --- inside the project only ---------------------------------------------------

@pytest.mark.parametrize("target", ["outside", "dir", "missing", "escape"])
def test_a_file_that_is_not_a_regular_file_inside_the_project_is_refused(repo, tmp_path, capsys, target):
    secret = put(tmp_path, "secret.md", "# secret\n")
    (repo / "link.md").symlink_to(secret)
    name = {"outside": "link.md", "dir": "docs", "missing": "docs/none.md", "escape": "../../../secret.md"}[target]
    for verb in ("table", "stamp"):
        assert links(verb, name) == REPORT
        out = capsys.readouterr()
        assert "secret" not in out.out and "file:" not in out.out and name.rsplit("/", 1)[-1] in out.err
    assert secret.read_text() == "# secret\n"


def test_a_refused_file_does_not_hide_the_others(repo, capsys):
    assert links("table", "docs/none.md", PLAN_REL) == REPORT
    assert PLAN_REL in capsys.readouterr().out


def test_no_link_holds_dot_dot(repo, capsys):
    assert links("table", f"docs/../{PLAN_REL}") == OK
    assert ".." not in capsys.readouterr().out


def test_a_worktree_table_opens_the_worktree_copy(repo, capsys, monkeypatch):
    tree = repo / ".claude/worktrees/wt"
    git(repo, "worktree", "add", "-q", "-b", "work", str(tree))
    monkeypatch.chdir(tree)
    row = table_row(capsys)
    assert f"/my%40proj/.claude/worktrees/wt/{PLAN_REL}:1:1)" in row
    assert f"/p/dev/group/my@proj/-/d/.claude/worktrees/wt/{PLAN_REL})" in row


# --- worktrees outside the main checkout -----------------------------------------

@pytest.fixture
def outside_tree(repo, tmp_path):
    """A registered worktree beside the main checkout, not under it."""
    tree = tmp_path / "dev" / "group" / "proj-wt"
    git(repo, "worktree", "add", "-q", "-b", "beside", str(tree))
    return tree


@pytest.mark.parametrize("from_main", [False, True])
def test_a_worktree_outside_the_main_checkout_gets_the_local_links_only(outside_tree, capsys, monkeypatch, from_main):
    if not from_main:
        monkeypatch.chdir(outside_tree)
    row = table_row(capsys, f"{outside_tree}/{PLAN_REL}" if from_main else PLAN_REL)
    assert row == (
        f"| Thing Implementation Plan `{PLAN_REL}` | Make the thing work. | open | 2026-12-20 | "
        f"[Open](file://wsl.localhost/Ubuntu{outside_tree}/{PLAN_REL}) · "
        f"[VS Code](vscode://vscode-remote/wsl+Ubuntu{outside_tree}/{PLAN_REL}:1:1) |")


def test_check_accepts_a_file_of_an_outside_worktree_and_asks_no_server(outside_tree, server, internet, capsys):
    assert links("check", f"{outside_tree}/{PLAN_REL}") == REPORT
    out = capsys.readouterr()
    assert "no docport link" in out.out and "links check:" not in out.err
    assert server.seen == [] and internet.asked == []


@pytest.mark.parametrize("target", ["symlink", "dotdot", "gitfile", "sibling", "claims"])
def test_an_outside_worktree_does_not_widen_what_is_linked(repo, outside_tree, tmp_path, capsys, monkeypatch, target):
    secret = put(tmp_path, "dev/group/other/secret.md", "# secret\n")
    (outside_tree / "link.md").symlink_to(secret)
    # a folder that only claims to be a checkout of this repository: git follows it, `worktree list` does not know it
    claims = put(tmp_path, "dev/group/claims/secret.md", "# secret\n")
    put(claims.parent, ".git", f"gitdir: {repo}/.git\n")
    name = {"symlink": "link.md", "dotdot": "../other/secret.md", "gitfile": ".git", "sibling": str(secret),
            "claims": str(claims)}[target]
    monkeypatch.chdir(outside_tree)
    for verb in ("table", "stamp", "check"):
        assert links(verb, name) == REPORT
        out = capsys.readouterr()
        assert "secret" not in out.out and "file:" not in out.out and f"links {verb}: {name}: " in out.err
    assert secret.read_text() == claims.read_text() == "# secret\n"


# --- settings ------------------------------------------------------------------

def test_the_project_file_wins_key_by_key(repo, machine, capsys):
    put(machine, "supespec/links.toml", 'docport_dns = "global.example.com"\nlan_port = 9000\neditor = "none"\n')
    put(repo, ".supespec/links.toml", 'docport_dns = "project.example.com"\n')
    row = table_row(capsys)
    assert "https://project.example.com/" in row and f"{ADDRESS}:9000/" in row and "VS Code" not in row


@pytest.mark.parametrize("folder", [".claude/worktrees/wt", "../proj-wt"])
def test_the_current_worktrees_file_wins_over_the_main_checkouts(repo, machine, capsys, monkeypatch, folder):
    put(machine, "supespec/links.toml", 'stamp_links = true\ndocport_dns = "global.example.com"\nlan_port = 9000\nvscode_form = "unc"\n')
    put(repo, ".supespec/links.toml", 'docport_dns = "main.example.com"\nlan_ip = "198.51.100.4"\n')
    tree = (repo / folder).resolve()
    git(repo, "worktree", "add", "-q", "-b", "work", str(tree))
    put(tree, ".supespec/links.toml", 'docport_dns = "branch.example.com"\neditor = "none"\n')
    monkeypatch.chdir(tree)
    assert links("stamp", PLAN_REL) == OK
    text = (tree / PLAN_REL).read_text()
    assert "https://branch.example.com/" in text and "http://198.51.100.4:9000/" in text
    assert "main.example.com" not in text and "VS Code" not in text
    monkeypatch.chdir(repo)  # from the main checkout the branch's file does not count
    capsys.readouterr()
    assert "https://main.example.com/" in table_row(capsys)


def test_new_in_a_worktree_reads_that_worktrees_file(repo, opted_in, capsys, monkeypatch):
    tree = repo / ".claude/worktrees/wt"
    git(repo, "worktree", "add", "-q", "-b", "work", str(tree))
    put(tree, ".supespec/links.toml", 'docport_dns = ""\nlan_ip = ""\neditor = "none"\n')
    monkeypatch.chdir(tree)
    cfg = {"project": {"integration_branch": "main"}, "progress": {"page": "progress.md"}}
    assert layout_new.main(["plan", "a"], {"cfg": cfg, "repo_root": repo, "worktree_root": tree}) == OK
    text = (tree / capsys.readouterr().out.strip()).read_text()
    assert BEGIN in text and "](" not in text.split(BEGIN)[1].split(END)[0]
    assert HOST not in text and ADDRESS not in text and str(repo) not in text


def test_an_empty_string_turns_a_link_off(repo, machine, capsys):
    put(machine, "supespec/links.toml", 'docport_dns = ""\nlan_ip = ""\nfile_prefix = ""\n')
    row = table_row(capsys)
    assert row.count("](") == 1 and "[VS Code](" in row


def test_the_settings_can_name_the_prefix_and_address(repo, machine, capsys):
    put(machine, "supespec/links.toml", 'file_prefix = "file:///C:/x/"\nlan_ip = "198.51.100.4"\n')
    row = table_row(capsys)
    assert f"[Open](file:///C:/x{repo}".replace("@", "%40") in row and "http://198.51.100.4:8080/" in row


@pytest.mark.parametrize("text, named", [
    ('colour = "red"\n', "colour"),
    ('lan_port = "80"\n', "lan_port"),
    ('lan_port = true\n', "lan_port"),
    ('docport_dns = 5\n', "docport_dns"),
    ('docport_dns = "a.example.com/x)"\n', "docport_dns"),
    ('lan_ip = "1.2.3.4)[x](y"\n', "lan_ip"),
    ('file_prefix = "https://evil.example"\n', "file_prefix"),
    ('editor = "emacs"\n', "editor"),
    ('vscode_form = "ssh"\n', "vscode_form"),
    ('editor = \n', "links.toml"),
])
def test_a_wrong_setting_is_broken_and_named(repo, capsys, text, named):
    put(repo, ".supespec/links.toml", text)
    assert links("table", PLAN_REL) == BROKEN
    out = capsys.readouterr()
    assert named in out.err and out.out == ""


def test_a_disabled_internet_section_gives_no_web_link(repo, machine, tmp_path, capsys):
    path = machine / "docport/config.toml"
    path.write_text(path.read_text().replace("enabled = true", "enabled = false"))
    row = table_row(capsys)
    assert "[Web]" not in row and "[LAN]" in row


def test_a_loopback_docport_gives_no_lan_link(repo, machine, capsys):
    path = machine / "docport/config.toml"
    path.write_text(path.read_text().replace('bind = "all"', 'bind = "127.0.0.1"'))
    row = table_row(capsys)
    assert "[LAN]" not in row and "[Web]" in row


DETECT = doclinks.detect_lan_ip  # the real one: the `machine` fixture replaces it


@pytest.mark.parametrize("code, output, expected", [
    (0, "192.0.2.1 via 198.51.100.1 dev eth0 src 198.51.100.7 uid 1000 \n    cache \n", "198.51.100.7"),
    (0, "192.0.2.1 dev lo src 127.0.0.1 \n", None),
    (0, "192.0.2.1 via 198.51.100.1 dev eth0 \n", None),
    (0, "192.0.2.1 dev eth0 src", None),
    (2, "RTNETLINK answers: Network is unreachable\n", None),
    (None, "", None),  # no `ip` on this machine
])
def test_the_lan_address_is_the_source_of_the_route(monkeypatch, code, output, expected):
    def run(command, **_):
        assert command == ["ip", "-4", "route", "get", "192.0.2.1"]
        if code is None:
            raise FileNotFoundError("ip")
        return subprocess.CompletedProcess(command, code, output, "")

    monkeypatch.setattr(doclinks.subprocess, "run", run)
    assert DETECT() == expected


def test_no_address_gives_no_lan_link(repo, capsys, monkeypatch):
    monkeypatch.setattr(doclinks, "detect_lan_ip", lambda: None)
    assert "[LAN]" not in table_row(capsys)


def test_a_project_under_no_root_has_no_docport_links(repo, machine, capsys):
    path = machine / "docport/config.toml"
    path.write_text(path.read_text().replace('/dev"', '/elsewhere"'))
    row = table_row(capsys)
    assert "[Web]" not in row and "[LAN]" not in row and "[Open]" in row


def test_without_any_config_only_the_local_links(repo, machine, capsys):
    (machine / "docport/config.toml").unlink()
    row = table_row(capsys)
    assert "[Open]" in row and "[VS Code]" in row and row.count("](") == 2


def test_only_markdown_has_a_docport_link(repo, capsys):
    put(repo, "docs/a.txt", "words\n")
    assert table_row(capsys, "docs/a.txt").count("](") == 2


# --- stamp ---------------------------------------------------------------------

def test_stamp_puts_the_one_row_table_after_the_title_and_keeps_every_other_byte(repo, opted_in, capsys):
    assert links("stamp", PLAN_REL) == OK
    text = (repo / PLAN_REL).read_text()
    head, rest = text.split(f"\n{BEGIN}\n", 1)
    body, tail = rest.split(f"\n{END}\n", 1)
    assert head == PLAN.split("# Thing Implementation Plan\n")[0] + "# Thing Implementation Plan\n"
    assert tail == PLAN.split("# Thing Implementation Plan\n", 1)[1]
    assert body.startswith("\n| Document | For |") and body.endswith(") |\n")
    assert " | 2026-12-20 | " in body


def assert_no_machine_link(block, repo):
    assert " | - |\n" in block and "](" not in block
    assert all(text not in block for text in (str(repo), "vscode", "wsl", HOST, ADDRESS))


def test_a_stamped_block_holds_no_machine_link_by_default(repo):
    assert links("stamp", PLAN_REL) == OK
    assert_no_machine_link(block_of(repo / PLAN_REL), repo)


@pytest.mark.parametrize("own, project, linked", [
    ("", "stamp_links = true\n", False),  # a cloned repo cannot turn it on
    ("stamp_links = true\n", "stamp_links = false\n", False),
    ("stamp_links = true\n", "stamp_links = true\n", True),
    ("stamp_links = true\n", "", True)])
def test_only_the_users_own_file_turns_stamped_links_on(repo, machine, own, project, linked):
    put(machine, "supespec/links.toml", own)
    put(repo, ".supespec/links.toml", project)
    assert links("stamp", PLAN_REL) == OK
    assert ("[VS Code](" in block_of(repo / PLAN_REL)) is linked


def test_stamping_again_without_the_setting_removes_the_links(repo, machine):
    put(machine, "supespec/links.toml", "stamp_links = true\n")
    assert links("stamp", PLAN_REL) == OK
    put(machine, "supespec/links.toml", "")
    assert links("stamp", PLAN_REL) == OK
    assert_no_machine_link(block_of(repo / PLAN_REL), repo)


def test_a_stamped_block_holds_no_file_link(repo, opted_in):
    """docport refuses a whole page that holds a `file:` link; `table` keeps that link."""
    assert links("stamp", PLAN_REL) == OK
    block = (repo / PLAN_REL).read_text().split(BEGIN)[1].split(END)[0]
    assert "file:" not in block and "[Open]" not in block
    assert all(f"[{label}](" in block for label in ("VS Code", "Web", "LAN"))


def test_stamp_is_idempotent_also_after_committing(repo):
    put(repo, PLAN_REL, PLAN + "edited\n")
    assert links("stamp", PLAN_REL) == OK
    first = (repo / PLAN_REL).read_bytes()
    assert b" | 2026-12-25 | " in first and b"uncommitted" not in first
    assert links("stamp", PLAN_REL) == OK
    assert (repo / PLAN_REL).read_bytes() == first
    commit(repo, when="2026-12-25T13:00:00-06:00")
    assert links("stamp", PLAN_REL) == OK
    assert (repo / PLAN_REL).read_bytes() == first


def test_committing_only_the_block_later_does_not_move_the_date(repo):
    assert links("stamp", PLAN_REL) == OK
    first = (repo / PLAN_REL).read_bytes()
    commit(repo, when="2026-12-24T12:00:00-06:00")
    assert links("stamp", PLAN_REL) == OK
    assert (repo / PLAN_REL).read_bytes() == first


def test_stamp_keeps_crlf_endings_and_a_byte_order_mark(repo):
    original = "\ufeff# T\r\n\r\nbody\r\n"
    put(repo, "docs/c.md", original)
    assert links("stamp", "docs/c.md") == OK
    data = (repo / "docs/c.md").read_bytes()
    assert data.startswith("\ufeff# T\r\n\r\n".encode() + BEGIN.encode() + b"\r\n")
    assert data.endswith(END.encode() + b"\r\n\r\nbody\r\n")
    assert b"\n" not in data.replace(b"\r\n", b"")


@pytest.mark.parametrize("original, before", [
    ("body\n", ""),
    ("---\na: b\n---\nbody\n", "---\na: b\n---\n\n"),
    ("---\na: b\n---\nSuperseded by x.md.\n\nbody\n", "---\na: b\n---\nSuperseded by x.md.\n\n"),
    ("<!--\n# not a title\n-->\n# T\nbody\n", "<!--\n# not a title\n-->\n# T\n\n"),
    ("# T", "# T\n\n"),
])
def test_where_the_block_goes(repo, original, before):
    put(repo, "docs/w.md", original)
    assert links("stamp", "docs/w.md") == OK
    text = (repo / "docs/w.md").read_text()
    assert text.startswith(before + BEGIN + "\n\n| Document |"), text
    after = text.split(END + "\n", 1)[1]
    assert after == "" or after.startswith("\n")
    once = text
    assert links("stamp", "docs/w.md") == OK
    assert (repo / "docs/w.md").read_text() == once


def test_an_empty_block_is_filled_where_it_stands(repo):
    put(repo, "docs/e.md", f"# T\n\nintro\n\n{BEGIN}\n\n{END}\n\nbody\n")
    assert links("stamp", "docs/e.md") == OK
    text = (repo / "docs/e.md").read_text()
    assert text.startswith(f"# T\n\nintro\n\n{BEGIN}\n\n| Document |") and text.endswith(f"{END}\n\nbody\n")


@pytest.mark.parametrize("text", [
    f"# T\n\n{BEGIN}\n",
    f"# T\n\n{END}\n",
    f"# T\n\n{END}\n\n{BEGIN}\n",
    f"# T\n\n{BEGIN}\n\n{END}\n\n{BEGIN}\n\n{END}\n",
])
def test_a_broken_block_is_refused_and_nothing_written(repo, capsys, text):
    put(repo, "docs/b.md", text)
    assert links("stamp", "docs/b.md") == REPORT
    assert (repo / "docs/b.md").read_text() == text and "marker" in capsys.readouterr().err


def test_markers_shown_in_a_code_fence_are_not_a_block(repo):
    put(repo, "docs/f.md", f"# T\n\n```\n{BEGIN}\n```\n")
    assert links("stamp", "docs/f.md") == OK
    assert (repo / "docs/f.md").read_text().endswith(f"```\n{BEGIN}\n```\n")


@pytest.mark.parametrize("name", ["CLAUDE.md", "AGENTS.md"])
def test_an_instructions_file_gets_one_line_and_no_table(repo, name):
    put(repo, name, "# P\n\nRules.\n")
    assert links("stamp", name) == OK
    assert (repo / name).read_text() == f"# P\n\n{BEGIN}\n\n{LINE}\n\n{END}\n\nRules.\n"
    assert links("stamp", name) == OK
    assert (repo / name).read_text().count(LINE) == 1


@pytest.mark.parametrize("name", ["progress.md", "roadmap.md", "docs/progress-done.md"])
def test_pages_orchkit_writes_are_never_stamped(repo, capsys, name):
    put(repo, name, "# P\n")
    assert links("stamp", name) == REPORT
    assert (repo / name).read_text() == "# P\n"


def test_stamp_in_a_worktree_writes_main_checkout_paths(repo, opted_in, monkeypatch):
    tree = repo / ".claude/worktrees/wt"
    git(repo, "worktree", "add", "-q", "-b", "work", str(tree))
    monkeypatch.chdir(tree)
    put(tree, "docs/only-here.md", "# New\n")
    assert links("stamp", "docs/only-here.md", PLAN_REL) == OK
    for rel in ("docs/only-here.md", PLAN_REL):
        text = (tree / rel).read_text()
        assert "worktrees" not in text and f"/-/d/{rel})" in text
    assert BEGIN not in (repo / PLAN_REL).read_text()


def test_all_picks_the_build_documents_only(repo, capsys):
    wanted = ["docs/superpowers/specs/2026-12-20-t-design.md", "specs/001-a/spec.md", "specs/001-a/plan.md",
              "specs/001-a/tasks.md", ".specify/memory/constitution.md", "docs/handoffs/2026-12-20-open.md",
              "docs/acceptance/2026-12-20-a.md", "CLAUDE.md", "tools/AGENTS.md"]
    not_wanted = ["progress.md", "roadmap.md", "docs/progress-done.md", "docs/research/x/2026-12-20-x.md",
                  "research/CLAUDE.md", "tests/CLAUDE.md", "tests/fixtures/CLAUDE.md", "plugins/p/CLAUDE.md",
                  "specs/001-a/research.md", "docs/reviews/2026-12-20-a-review.md", "docs/notes.md",
                  "docs/handoffs/2026-12-20-done.md"]
    for rel in wanted + not_wanted:
        put(repo, rel, f"---\nstatus: {'done' if 'done.md' in rel else 'open'}\n---\n# T\n")
    commit(repo)
    put(repo, "docs/superpowers/plans/untracked.md", "# U\n")
    assert links("stamp", "--all") == OK
    stamped = sorted(p.relative_to(repo).as_posix() for p in repo.rglob("*.md")
                     if ".git" not in p.parts and BEGIN in p.read_text())
    assert stamped == sorted([*wanted, PLAN_REL])
    before = {rel: (repo / rel).read_bytes() for rel in stamped}
    assert links("stamp", "--all") == OK
    assert before == {rel: (repo / rel).read_bytes() for rel in stamped}


def test_templates_get_an_empty_block_once(repo):
    for name in ("spec", "plan", "tasks", "constitution", "checklist"):
        put(repo, f".specify/templates/{name}-template.md", "# [NAME]\n\nbody\n")
    (repo / ".specify/templates/constitution-template.md").unlink()
    assert links("stamp", "--templates") == OK
    for name in ("spec", "plan"):
        text = (repo / f".specify/templates/{name}-template.md").read_text()
        assert text == f"# [NAME]\n\n{BEGIN}\n\n{END}\n\nbody\n"
    assert BEGIN not in (repo / ".specify/templates/checklist-template.md").read_text()
    assert BEGIN not in (repo / ".specify/templates/tasks-template.md").read_text()
    assert not (repo / ".specify/templates/constitution-template.md").exists()
    assert links("stamp", "--templates") == OK
    assert (repo / ".specify/templates/spec-template.md").read_text().count(BEGIN) == 1


def test_stamp_needs_something_to_do(repo):
    assert links("stamp") == USAGE
    assert links("check") == USAGE
    assert links("table", "--nope") == USAGE
    assert links("nope") == USAGE


def test_the_plan_readers_see_the_same_tasks_after_a_stamp(repo, capsys):
    cfg = {"progress": {"plans": ["docs/superpowers/plans/*.md"], "plans_exclude": [], "specs": ["specs/*"]}}

    def read():
        assert parallel.main([PLAN_REL], {"cfg": None, "repo_root": repo, "worktree_root": repo,
                                                   "command": "waves"}) == OK
        return capsys.readouterr().out, progress_sources.plans(repo, cfg)

    before = read()
    assert links("stamp", PLAN_REL) == OK
    capsys.readouterr()
    assert read() == before


# --- orchkit new ---------------------------------------------------------------

def new(repo, *argv):
    cfg = {"project": {"integration_branch": "main"}, "progress": {"page": "progress.md"}}
    return layout_new.main(list(argv), {"cfg": cfg, "repo_root": repo, "worktree_root": repo})


@pytest.mark.parametrize("kind", ["plan", "design", "handoff", "acceptance"])
def test_new_fills_the_block_of_the_file_it_creates(repo, opted_in, capsys, kind):
    assert new(repo, kind, "a", "topic") == OK
    rel = capsys.readouterr().out.strip()
    text = (repo / rel).read_text()
    assert f"/-/d/{rel})" in text and " | 2026-12-25 | " in text and text.count(BEGIN) == 1
    assert "file:" not in text and "[VS Code](" in text


def test_new_writes_no_machine_link_by_default(repo, capsys):
    assert new(repo, "plan", "a") == OK
    assert_no_machine_link(block_of(repo / capsys.readouterr().out.strip()), repo)


def test_new_leaves_the_block_empty_when_links_cannot_be_made(repo, capsys):
    put(repo, ".supespec/links.toml", "colour = 1\n")
    assert new(repo, "plan", "a") == OK
    text = (repo / "docs/superpowers/plans/2026-12-25-a.md").read_text()
    assert f"{BEGIN}\n\n{END}\n" in text


def test_the_templates_that_carry_the_block():
    carry = {p.name for p in layout.TEMPLATES.iterdir() if BEGIN in p.read_text(encoding="utf-8")}
    assert carry == {"plan.md", "design.md", "handoff.md", "acceptance.md"}


# --- check ---------------------------------------------------------------------

class Docport(http.server.BaseHTTPRequestHandler):
    """Serves a file of the project on its raw route and as a page; anything else is 404 or the planned answer."""
    root = None
    planned = {}
    seen = []

    def do_GET(self):
        type(self).seen.append((self.command, self.path, dict(self.headers)))
        prefix = "/p/dev/group/my@proj/-/raw/"
        if self.path in type(self).planned:
            status, headers, body = type(self).planned[self.path]
        elif self.path.startswith(prefix) and (type(self).root / unquote(self.path[len(prefix):])).is_file():
            status, headers, body = 200, {}, (type(self).root / unquote(self.path[len(prefix):])).read_bytes()
        elif (self.path.startswith("/p/dev/group/my@proj/-/d/")
              and (type(self).root / unquote(self.path.split("/-/d/")[1])).is_file()):
            status, headers, body = 200, {}, b"<html></html>"
        else:
            status, headers, body = 404, {}, b""
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def server(repo, machine, monkeypatch):
    Docport.root, Docport.planned, Docport.seen = repo, {}, []
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Docport)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    put(machine, "supespec/links.toml", f'lan_ip = ""\nlan_port = {httpd.server_address[1]}\n')
    yield Docport
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def internet(monkeypatch):
    """Answers the https request without any network: the test sets `answer` to (status, headers)."""
    real = doclinks.fetch

    class Edge:
        answer = (302, {"Location": "https://team.cloudflareaccess.com/login"})
        asked = []

    def fetch(url, **kwargs):
        if not url.startswith("https://"):
            return real(url, **kwargs)
        Edge.asked.append(url)
        if isinstance(Edge.answer, Exception):
            raise Edge.answer
        status, headers = Edge.answer
        return status, headers, b""

    monkeypatch.setattr(doclinks, "fetch", fetch)
    return Edge


def test_check_compares_the_bytes_and_wants_a_sign_in(repo, server, internet, capsys):
    assert links("check", PLAN_REL) == OK
    lines = capsys.readouterr().out.strip().split("\n")
    assert len(lines) == 3 and all(line.startswith("OK ") for line in lines)
    assert internet.asked == [f"https://{HOST}/p/dev/group/my@proj/-/d/{PLAN_REL}"]
    assert [(method, path) for method, path, _ in server.seen] == [
        ("GET", f"/p/dev/group/my@proj/-/raw/{PLAN_REL}"), ("GET", f"/p/dev/group/my@proj/-/d/{PLAN_REL}")]
    assert not any({"Authorization", "Cookie"} & set(headers) for _, _, headers in server.seen)


@pytest.mark.parametrize("answer", [(404, {}), (500, {}), (302, {"Location": "/elsewhere"}), (206, {})])
def test_the_right_bytes_with_a_page_that_does_not_open_is_broken(repo, server, internet, capsys, answer):
    page = f"/p/dev/group/my@proj/-/d/{PLAN_REL}"
    server.planned = {page: (*answer, b"")}
    assert links("check", PLAN_REL) == BROKEN
    out = capsys.readouterr().out
    assert f"BROKEN local {PLAN_REL}: the page does not open: HTTP {answer[0]} " in out
    assert f"OK local {PLAN_REL}: the same " in out and "/elsewhere" not in [path for _, path, _ in server.seen]


@pytest.mark.parametrize("answer", [
    (401, {}),
    (302, {"Location": "https://x.example/", "WWW-Authenticate": 'Cloudflare-Access realm="x"'}),
])
def test_other_sign_in_challenges_pass(repo, server, internet, capsys, answer):
    internet.answer = answer
    assert links("check", PLAN_REL) == OK


@pytest.mark.parametrize("answer, code, verdict", [
    ((200, {}), BROKEN, "exposed"),
    ((404, {}), REPORT, "404"),
    ((302, {"Location": "https://cloudflareaccess.com.evil.example/"}), REPORT, "302"),
    (OSError("no route"), BROKEN, "no route"),
])
def test_an_answer_without_a_challenge_fails(repo, server, internet, capsys, answer, code, verdict):
    internet.answer = answer
    assert links("check", PLAN_REL) == code
    assert verdict in capsys.readouterr().out


def test_different_bytes_a_missing_file_and_a_redirect_are_reported(repo, server, internet, capsys):
    raw = f"/p/dev/group/my@proj/-/raw/{PLAN_REL}"
    for planned, shown in [((200, {}, PLAN.encode() + b"x"), "differ"), ((404, {}, b""), "404"),
                           ((302, {"Location": "/elsewhere"}, b""), "302")]:
        server.planned = {raw: planned}
        assert links("check", PLAN_REL) == REPORT
        assert shown in capsys.readouterr().out
    assert {path for _, path, _ in server.seen} == {raw, raw.replace("/-/raw/", "/-/d/")}  # redirect not followed


def test_check_without_a_docport_link_is_reported(repo, machine, internet, capsys):
    (machine / "docport/config.toml").unlink()
    assert links("check", PLAN_REL) == REPORT
    assert "no docport link" in capsys.readouterr().out
