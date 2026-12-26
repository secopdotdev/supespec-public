import ast
import os
import re
import sys
from pathlib import Path

import pytest

TOOLKIT = Path(__file__).resolve().parents[2] / "plugins" / "supespec"
DEFAULT_DENY = "acme-internal,example-private-project"  # set ORCHKIT_DENY_NAMES to your own private project names
SKIP_DIRS = {"__pycache__", ".pytest_cache", ".git"}
# Text that names an action which installs something: a cron entry, an enabled unit, lingering
# sessions, a timer or service unit, a git hook or a hooks path.
INSTALL_PATTERNS = {
    "crontab": re.compile(r"\bcrontab\b"),
    "systemctl enable": re.compile(r"\bsystemctl\b[^\n]*\benable(?:-linger)?\b"),
    "loginctl": re.compile(r"\bloginctl\b"),
    "timer unit": re.compile(r"\.timer\b"),
    "service unit": re.compile(r"\.service\b"),
    ".git/hooks": re.compile(r"\.git/hooks"),
    # `-c core.hooksPath=/dev/null` turns hooks off for one command and installs nothing; every other use is refused
    "core.hooksPath": re.compile(r"core\.hooksPath(?!=/dev/null\b)"),
}
INSTALL_ARGV = [("systemctl", {"enable", "enable-linger"}), ("loginctl", {"enable-linger"})]


def deny_names() -> list[str]:
    raw = os.environ.get("ORCHKIT_DENY_NAMES") or DEFAULT_DENY
    return [n.strip().lower() for n in raw.split(",") if n.strip()]


def package_files(root: Path):
    pkg = root / "orchkit"
    if not pkg.is_dir():
        return []
    return sorted(p for p in pkg.rglob("*.py") if not (set(p.parts) & SKIP_DIRS))


def scan_imports(root: Path) -> list[str]:
    bad = []
    allowed = set(sys.stdlib_module_names) | {"orchkit"}
    for f in package_files(root):
        for node in ast.walk(ast.parse(f.read_text(), str(f))):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module.split(".")[0]]
            bad += [f"{f}: {n}" for n in names if n not in allowed]
    return bad


def scan_deny_names(root: Path, names: list[str]) -> list[str]:
    skip_dir = root / "tests"
    bad = []
    for f in sorted(p for p in root.rglob("*") if p.is_file()):
        if (set(f.parts) & SKIP_DIRS) or skip_dir in f.parents:
            continue
        text = f.read_text(errors="ignore").lower()
        bad += [f"{f}: {n}" for n in names if n in text]
    return bad


def scan_home_literals(root: Path) -> list[str]:
    bad = []
    for f in package_files(root):
        for node in ast.walk(ast.parse(f.read_text(), str(f))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if node.value.startswith(("/home/", "/Users/")):
                    bad.append(f"{f}: {node.value}")
    return bad


def _fold(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _fold(node.left), _fold(node.right)
        if left is not None and right is not None:
            return left + right
    return None


def _folded_strings(tree: ast.AST):
    """String constants, with `"a" + "b"` joins of constants folded into one string."""
    for node in ast.walk(tree):
        text = _fold(node)
        if text is not None:
            yield text


def _argv_installs(tree: ast.AST) -> list[str]:
    """Command lists such as ["systemctl", "--user", "enable", "x"], however the words are split."""
    hits = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.List, ast.Tuple)):
            continue
        words = [w for w in (_fold(e) for e in node.elts) if w is not None]
        for program, verbs in INSTALL_ARGV:
            if program in words and verbs & set(words[words.index(program) + 1:]):
                hits.append(f"{program} {' '.join(sorted(verbs & set(words)))}")
    return hits


def scan_installs(root: Path) -> list[str]:
    bad = []
    for f in package_files(root):
        text = f.read_text()
        bad += [f"{f}: {name}" for name, rx in INSTALL_PATTERNS.items() if rx.search(text)]
        tree = ast.parse(text, str(f))
        joined = "\n".join(_folded_strings(tree))
        bad += [f"{f}: {name} (joined literal)" for name, rx in INSTALL_PATTERNS.items() if rx.search(joined)
                and not rx.search(text)]
        bad += [f"{f}: argv {h}" for h in _argv_installs(tree)]
    return bad


def plant(root: Path, name: str, body: str) -> Path:
    f = root / "orchkit" / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(body)
    return f


def test_the_package_imports_only_the_standard_library():
    assert package_files(TOOLKIT), "scanner found no package files"
    assert scan_imports(TOOLKIT) == []


def test_no_project_names_outside_the_example_and_the_tests():
    assert scan_deny_names(TOOLKIT, deny_names()) == []


def test_no_hardcoded_home_directory_strings():
    assert scan_home_literals(TOOLKIT) == []


def test_the_toolkit_installs_nothing():
    assert scan_installs(TOOLKIT) == []


@pytest.mark.parametrize("body", ["import requests\n", "from yaml import safe_load\n",
                                  "def f():\n    import numpy\n"])
def test_import_scan_fails_on_a_planted_third_party_import(tmp_path, body):
    plant(tmp_path, "good.py", "import os\nfrom pathlib import Path\nfrom orchkit import x\nfrom . import y\n")
    assert scan_imports(tmp_path) == []
    plant(tmp_path, "bad.py", body)
    assert len(scan_imports(tmp_path)) == 1


def test_deny_scan_fails_on_a_planted_project_name_and_spares_the_exempt_files(tmp_path):
    plant(tmp_path, "ok.py", "x = 1\n")
    assert scan_deny_names(tmp_path, ["secretproj"]) == []
    plant(tmp_path, "leak.py", "# belongs to SecretProj\n")
    assert len(scan_deny_names(tmp_path, ["secretproj"])) == 1
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "n.md").write_text("secretproj notes")
    assert len(scan_deny_names(tmp_path, ["secretproj"])) == 2
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "t.py").write_text("secretproj")
    (tmp_path / "reference").mkdir()
    (tmp_path / "reference" / "orchkit-config.example.toml").write_text("secretproj")
    assert len(scan_deny_names(tmp_path, ["secretproj"])) == 3


def test_the_deny_list_comes_from_the_environment(monkeypatch):
    monkeypatch.setenv("ORCHKIT_DENY_NAMES", "Alpha, beta")
    assert deny_names() == ["alpha", "beta"]
    monkeypatch.delenv("ORCHKIT_DENY_NAMES")
    assert deny_names() == DEFAULT_DENY.split(",")


@pytest.mark.parametrize("literal", ["/home/someone/x", "/Users/someone"])
def test_home_scan_fails_on_a_planted_path_literal(tmp_path, literal):
    plant(tmp_path, "good.py", "p = '/var/tmp/x'\nq = 'see /home' + 'x'\n")
    assert scan_home_literals(tmp_path) == []
    plant(tmp_path, "bad.py", f"p = {literal!r}\n")
    assert len(scan_home_literals(tmp_path)) == 1


@pytest.mark.parametrize("text", [
    "crontab -l", "systemctl enable x", "systemctl --user enable x", "systemctl enable --now x",
    "systemctl  --user  enable-linger", "loginctl enable-linger", "loginctl", "a.timer", "b.service",
    "p = '.git/hooks/pre-push'", "git config core.hooksPath hooks",
])
def test_install_scan_fails_on_planted_install_text(tmp_path, text):
    plant(tmp_path, "good.py", "import os\n")
    assert scan_installs(tmp_path) == []
    plant(tmp_path, "bad.py", f"# {text}\n")
    assert len(scan_installs(tmp_path)) >= 1


@pytest.mark.parametrize("body", [
    'cmd = ["systemctl", "enable", "x"]\n',
    'cmd = ["systemctl", "--user", "enable", "x"]\n',
    'cmd = ("systemctl", "--user", "enable", "--now", "x")\n',
    'cmd = ["systemctl", "--user", "enable-linger"]\n',
    'cmd = ["loginctl", "enable-linger", "me"]\n',
    'cmd = ["git", "config", "core.hooksPath", "h"]\n',
    'cmd = ["git", "-c", "core.hooksPath=hooks", "commit"]\n',
    'cmd = ["cron" + "tab", "-e"]\n',
    'p = ".git" + "/" + "hooks"\n',
    'cmd = ["sys" + "temctl", "enable"]\n',
])
def test_install_scan_fails_on_planted_command_lists_and_split_strings(tmp_path, body):
    plant(tmp_path, "good.py", "import os\n")
    assert scan_installs(tmp_path) == []
    plant(tmp_path, "bad.py", body)
    assert len(scan_installs(tmp_path)) >= 1


@pytest.mark.parametrize("body", [
    'cmd = ["systemctl", "--user", "restart", "x.svc"]\n',
    'cmd = ["systemctl", "--user", "status"]\n',
    'cmd = ["git", "config", "user.name", "x"]\n',
    'doc = "enable the feature; restart with systemctl"\n',
    'verbs = ["enable", "disable"]\n',
])
def test_install_scan_passes_commands_that_install_nothing(tmp_path, body):
    plant(tmp_path, "ok.py", body)
    assert scan_installs(tmp_path) == []


def test_scans_see_nothing_in_an_empty_root(tmp_path):
    assert scan_imports(tmp_path) == scan_home_literals(tmp_path) == scan_installs(tmp_path) == []
    assert scan_deny_names(tmp_path, ["x"]) == []
