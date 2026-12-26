"""The foreman's project list, `~/.config/supespec/projects.toml`."""
import pytest

from orchkit import foreman_projects, paths


def repo(tmp_path, name):
    folder = tmp_path / name
    (folder / ".git").mkdir(parents=True)
    return folder


def entry(folder, **keys):
    lines = ["[[project]]", f'path = "{folder}"'] + [f"{k} = {v}" for k, v in keys.items()]
    return "\n".join(lines) + "\n"


def write(text):
    file = paths.home() / ".config" / "supespec" / "projects.toml"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")
    return file


def test_no_file_is_an_empty_list():
    assert foreman_projects.load() == []


def test_an_empty_file_is_an_empty_list():
    write("")
    assert foreman_projects.load() == []


def test_defaults(tmp_path):
    a = repo(tmp_path, "a")
    write(entry(a))
    assert foreman_projects.load() == [foreman_projects.Project(a, priority=100, max_plans=2, land="each")]


def test_order_is_priority_then_list_order(tmp_path):
    a, b, c, d = (repo(tmp_path, n) for n in "abcd")
    write(entry(a) + entry(b, priority=5, max_plans=3, land='"batch"') + entry(c) + entry(d, priority=-1))
    got = foreman_projects.load()
    assert [p.path for p in got] == [d, b, a, c]
    assert (got[1].max_plans, got[1].land) == (3, "batch")


def test_a_worktree_with_a_git_file_is_a_repo(tmp_path):
    a = tmp_path / "a"
    a.mkdir()
    (a / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
    write(entry(a))
    assert [p.path for p in foreman_projects.load()] == [a]


def test_a_gone_folder_is_skipped_with_a_line(tmp_path, capsys):
    a = repo(tmp_path, "a")
    gone = tmp_path / "gone"
    write(entry(gone) + entry(a))
    assert [p.path for p in foreman_projects.load()] == [a]
    err = capsys.readouterr().err
    assert str(gone) in err and "projects.toml" in err and len(err.splitlines()) == 1


@pytest.mark.parametrize("text, key", [
    ('other = 1\n', "other"),
    ('project = 1\n', "project"),
    ('project = [1]\n', "project"),
    ('[project]\npath = "/x"\n', "project"),
    ('[[project]]\npriority = 1\n', "path"),
    ('[[project]]\npath = 3\n', "path"),
    ('[[project]]\npath = "relative/repo"\n', "path"),
    ('[[project]]\npath = "~/repo"\n', "path"),
    ('[[project]]\npath = "/a\\u0000b"\n', "path"),
])
def test_bad_shape(text, key):
    file = write(text)
    with pytest.raises(foreman_projects.ProjectsError) as err:
        foreman_projects.load()
    assert str(file) in str(err.value) and key in str(err.value)


@pytest.mark.parametrize("keys, key", [
    ({"color": '"red"'}, "color"),
    ({"priority": '"1"'}, "priority"),
    ({"priority": "true"}, "priority"),
    ({"priority": "1.5"}, "priority"),
    ({"max_plans": "0"}, "max_plans"),
    ({"max_plans": "4"}, "max_plans"),
    ({"max_plans": "true"}, "max_plans"),
    ({"land": '"later"'}, "land"),
    ({"land": "1"}, "land"),
])
def test_bad_value(tmp_path, keys, key):
    file = write(entry(repo(tmp_path, "a"), **keys))
    with pytest.raises(foreman_projects.ProjectsError) as err:
        foreman_projects.load()
    assert str(file) in str(err.value) and key in str(err.value)


@pytest.mark.parametrize("make", [lambda p: p.mkdir(), lambda p: p.write_text("x", encoding="utf-8")])
def test_a_path_that_is_not_a_git_repo(tmp_path, make):
    make(tmp_path / "plain")
    write(entry(tmp_path / "plain"))
    with pytest.raises(foreman_projects.ProjectsError, match="path.*git"):
        foreman_projects.load()


@pytest.mark.parametrize("name", ["a", "gone"])
def test_a_duplicate_path(tmp_path, name):
    repo(tmp_path, "a")
    write(entry(tmp_path / name) + entry(f"{tmp_path / name}/"))
    with pytest.raises(foreman_projects.ProjectsError, match="path.*twice"):
        foreman_projects.load()


@pytest.mark.parametrize("data", [b"[[project]\n", b"\xff\xfe"])
def test_a_file_that_is_not_toml(data):
    file = write("")
    file.write_bytes(data)
    with pytest.raises(foreman_projects.ProjectsError, match="projects.toml"):
        foreman_projects.load()


def test_an_unreadable_file_is_an_error():
    write("").unlink()
    (paths.home() / ".config" / "supespec" / "projects.toml").mkdir()
    with pytest.raises(foreman_projects.ProjectsError, match="projects.toml"):
        foreman_projects.load()


@pytest.fixture
def home(tmp_path, monkeypatch):
    folder = tmp_path / "home"
    folder.mkdir()
    monkeypatch.setenv("HOME", str(folder))
    return folder


def write_map(home, text):
    file = home / ".claude" / "doctrine" / "dev-layout.tsv"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")
    return file


ROWS = "# category\tproject\trepo-url\n@root\tdev\n\ntools\tapp\thttps://example.invalid/app\n"


def named(name):
    return f'[[project]]\nname = "{name}"\n'


def test_a_name_resolves_through_the_map(home):
    a = repo(home, "dev/tools/app")
    write_map(home, ROWS)
    write(named("tools/app") + "priority = 7\n")
    assert foreman_projects.load() == [foreman_projects.Project(a, priority=7)]


def test_home_is_read_at_run_time(home, tmp_path, monkeypatch):
    other = tmp_path / "other"
    a = repo(other, "dev/tools/app")
    write_map(other, ROWS)
    monkeypatch.setenv("HOME", str(other))
    write(named("tools/app"))
    assert [p.path for p in foreman_projects.load()] == [a]


def test_a_path_entry_needs_no_map(home, tmp_path):
    a = repo(tmp_path, "a")
    write_map(home, "").unlink()
    (home / ".claude" / "doctrine" / "dev-layout.tsv").mkdir()
    write(entry(a))
    assert [p.path for p in foreman_projects.load()] == [a]


@pytest.mark.parametrize("name", ["tools/other", "app", "@root/dev", "# category/project", "tools/app/x", ""])
def test_a_name_not_in_the_map(home, name):
    write_map(home, ROWS)
    file = write(named(name))
    with pytest.raises(foreman_projects.ProjectsError, match="name.*not in") as err:
        foreman_projects.load()
    assert str(file) in str(err.value)


@pytest.mark.parametrize("make", [
    lambda f: None,
    lambda f: f.mkdir(parents=True),
    lambda f: (f.parent.mkdir(parents=True), f.write_bytes(b"\xff\xfe")),
])
def test_a_name_with_no_readable_map(home, make):
    make(home / ".claude" / "doctrine" / "dev-layout.tsv")
    file = write(named("tools/app"))
    with pytest.raises(foreman_projects.ProjectsError, match="name.*dev-layout.tsv") as err:
        foreman_projects.load()
    assert str(file) in str(err.value)


@pytest.mark.parametrize("text, key", [
    ('[[project]]\nname = "tools/app"\npath = "/x"\n', "name.*exactly one"),
    ('[[project]]\nname = 3\n', "name"),
])
def test_a_bad_name_entry(home, text, key):
    write_map(home, ROWS)
    write(text)
    with pytest.raises(foreman_projects.ProjectsError, match=key):
        foreman_projects.load()


def test_a_gone_named_folder_is_skipped(home, capsys):
    write_map(home, ROWS)
    write(named("tools/app"))
    assert foreman_projects.load() == []
    assert str(home / "dev" / "tools" / "app") in capsys.readouterr().err


def test_a_named_folder_that_is_not_a_git_repo(home):
    (home / "dev" / "tools" / "app").mkdir(parents=True)
    write_map(home, ROWS)
    write(named("tools/app"))
    with pytest.raises(foreman_projects.ProjectsError, match="name.*git"):
        foreman_projects.load()


@pytest.mark.parametrize("name_first", [True, False])
def test_a_name_and_a_path_to_one_folder_are_a_duplicate(home, name_first):
    a = repo(home, "dev/tools/app")
    write_map(home, ROWS)
    both = [named("tools/app"), entry(a)]
    write("".join(both if name_first else both[::-1]))
    with pytest.raises(foreman_projects.ProjectsError, match="twice"):
        foreman_projects.load()
