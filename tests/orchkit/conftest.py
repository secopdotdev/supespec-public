import os
import sys
from pathlib import Path

import pytest
import realstate
from launcher_python import LAUNCHER_PYTHON, SKIP_REASON

TOOLKIT = Path(__file__).resolve().parents[2] / "plugins" / "supespec"
if str(TOOLKIT) not in sys.path:
    sys.path.insert(0, str(TOOLKIT))
TESTS = str(Path(__file__).resolve().parents[1])  # for dep_guards, also when only this folder is run
if TESTS not in sys.path:
    sys.path.append(TESTS)


@pytest.fixture(autouse=True)
def clean_env(tmp_path, monkeypatch):
    """Every test starts in an empty directory with no toolkit variables set."""
    for name in list(os.environ):
        if name.startswith("ORCHKIT_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("ORCHKIT_TEST_CLOCK", "1")  # lets a test set ORCHKIT_NOW; a production call ignores it
    monkeypatch.setenv("ORCHKIT_LEDGER_DIR", str(tmp_path / "ledger"))  # never the real ledger
    monkeypatch.setenv("HOME", str(tmp_path / "home"))  # never the real ~/.claude/sessions (the folder is not created)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)  # never the real plugin record
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg-state"))  # never the real ~/.local/state/orchkit
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))  # git never finds a repo above the tmp root
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    return work


@pytest.fixture(autouse=True)
def plenty_of_memory(monkeypatch):
    """The start gate reads free memory; a test never depends on what this machine has left."""
    from orchkit import gate
    monkeypatch.setattr(gate, "free_gb", lambda: 64.0)


@pytest.fixture(autouse=True)
def real_state_untouched():
    """Fail the test that changes a real place orchkit writes (realstate.REAL_DIRS)."""
    before = {root: realstate.snapshot(root) for root in realstate.REAL_DIRS}
    yield
    for root, was in before.items():
        changed = realstate.changes(was, realstate.snapshot(root))
        if changed:  # a watcher running on this machine writes on its own; those writes are not this test's
            watches = realstate.live_watches(os.getpid())
            changed = (realstate.without_watched(changed, root, watches) if root == realstate.REAL_STATE
                       else [] if watches else changed)
        assert not changed, f"this test wrote to the real dir {root}: {changed[:5]}"


@pytest.fixture
def toolkit_root():
    return TOOLKIT


@pytest.fixture
def fake_proc(tmp_path, monkeypatch):
    """A fake /proc tree: add(pid, ticks, comm) writes <proc>/<pid>/stat."""
    root = tmp_path / "proc"
    root.mkdir()
    monkeypatch.setenv("ORCHKIT_PROC_DIR", str(root))

    class Proc:
        path = root

        def set_btime(self, btime: int) -> None:
            (root / "stat").write_text(f"cpu  1 2 3\nbtime {btime}\nprocesses 9\n")

        def add(self, pid: int, ticks: int, comm: str = "worker") -> None:
            d = root / str(pid)
            d.mkdir(exist_ok=True)
            # fields 3..21 are filler; field 22 is the start time in ticks.
            tail = " ".join(["S"] + ["0"] * 18 + [str(ticks)] + ["0"] * 10)
            (d / "stat").write_text(f"{pid} ({comm}) {tail}\n")

    proc = Proc()
    proc.set_btime(1_000_000)
    return proc


@pytest.fixture
def tree(tmp_path, monkeypatch):
    """A FakeProc in tmp_path; sets ORCHKIT_PROC_DIR, ORCHKIT_NOW and HOME (tmp_path/home)."""
    from procfs import FakeProc

    t = FakeProc(tmp_path / "fakeproc")
    home = tmp_path / "home"
    home.mkdir()
    t.home = home
    monkeypatch.setenv("ORCHKIT_PROC_DIR", str(t.root))
    monkeypatch.setenv("ORCHKIT_NOW", str(t.now))
    monkeypatch.setenv("HOME", str(home))
    return t


def pytest_collection_modifyitems(config, items):
    """ORCHKIT_TEST_REVERSE=1 runs the collected tests in reverse order, to expose order dependence.

    Launcher tests are skipped, with the reason, on a host with no python3.14 or python3.15 on PATH.

    Under pytest 9.1.1 a path order that splits this folder around another (orchkit, tests, orchkit) collects it a
    second time without this file's fixtures, so its tests would run against the real HOME: refuse the run before
    any test starts.
    """
    here = Path(__file__).resolve().parent
    bare = [i.nodeid for i in items
            if Path(i.path).is_relative_to(here) and "clean_env" not in getattr(i, "fixturenames", ())]
    if bare:
        raise pytest.UsageError(f"{len(bare)} test(s) collected without the tests/orchkit isolation fixtures "
                                f"(first: {bare[0]}); keep the tests/orchkit paths together on the command line")
    if os.environ.get("ORCHKIT_TEST_REVERSE") == "1":
        items.reverse()
    if LAUNCHER_PYTHON:
        return
    skip = pytest.mark.skip(reason=SKIP_REASON)
    for item in items:
        if item.get_closest_marker("launcher_python"):
            item.add_marker(skip)


def pytest_configure(config):
    config.addinivalue_line("markers", "launcher_python: runs bin/orchkit, which needs python3.14+ on PATH")
