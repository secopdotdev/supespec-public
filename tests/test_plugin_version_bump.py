"""Guard: a change under plugins/supespec/ needs a plugin.json version bump.

`claude plugin update` keeps the cached copy while the version is unchanged,
so shipping plugin files without a bump leaves installs stale.
"""
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

PLUGIN_DIR = "plugins/supespec"
MANIFEST = f"{PLUGIN_DIR}/.claude-plugin/plugin.json"
EXEMPT = {
    f"{PLUGIN_DIR}/CHANGELOG.md",
    f"{PLUGIN_DIR}/README.md",
    f"{PLUGIN_DIR}/orchkit/README.md",
}
BASE = "origin/main"
REPO = Path(__file__).resolve().parents[1]


def _git(repo, *args, check=True):
    return subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=check
    )


def has_base(repo, base=BASE):
    return _git(repo, "rev-parse", "--verify", "--quiet", base, check=False).returncode == 0


def vtuple(version):
    """Sort key for `X.Y.Z`, `vX.Y.Z` and `X.Y.Z-rcN`; an rc sorts below its release."""
    m = re.fullmatch(r"v?(\d+(?:\.\d+)*)(?:-rc\.?(\d+))?", version)
    if not m:
        raise ValueError(f"not a version: {version!r}")
    rc = m.group(2)
    return tuple(int(p) for p in m.group(1).split(".")), (1, 0) if rc is None else (0, int(rc))


def base_missing_action(env=None):
    """'fail' when CI is set (a missing base must not hide a failure), else 'skip'."""
    ci = (os.environ if env is None else env).get("CI", "")
    return "fail" if ci.lower() not in ("", "0", "false") else "skip"


def unbumped_files(repo, base=BASE):
    """Changed plugin files (non-exempt) when the version equals the base's, else []."""
    names = set()
    for args in (
        ("diff", "--name-only", f"{base}...HEAD", "--", PLUGIN_DIR),
        ("diff", "--name-only", "HEAD", "--", PLUGIN_DIR),
        ("ls-files", "--others", "--exclude-standard", "--", PLUGIN_DIR),
    ):
        names.update(n for n in _git(repo, *args).stdout.splitlines() if n)
    changed = sorted(n for n in names if n not in EXEMPT)
    if not changed:
        return []
    base_version = json.loads(_git(repo, "show", f"{base}:{MANIFEST}").stdout)["version"]
    cur_version = json.loads((Path(repo) / MANIFEST).read_text())["version"]
    return changed if vtuple(cur_version) <= vtuple(base_version) else []


def test_real_repo_version_bumped():
    if not has_base(REPO):
        msg = f"{BASE} is not available in this checkout"
        if base_missing_action() == "fail":
            pytest.fail(msg + " (CI is set)")
        pytest.skip(msg)
    files = unbumped_files(REPO)
    assert not files, (
        f"plugin.json version unchanged vs {BASE} but these files changed: "
        + ", ".join(files)
    )


@pytest.fixture
def repo(tmp_path):
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@example.invalid")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / PLUGIN_DIR / ".claude-plugin").mkdir(parents=True)
    (tmp_path / MANIFEST).write_text(json.dumps({"version": "1.0.0"}))
    (tmp_path / PLUGIN_DIR / "config.toml").write_text("a = 1\n")
    (tmp_path / PLUGIN_DIR / "README.md").write_text("r\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "base")
    _git(tmp_path, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(tmp_path, "checkout", "-q", "-b", "feat")
    return tmp_path


def _commit(repo, rel, text):
    (repo / rel).write_text(text)
    _git(repo, "add", rel)
    _git(repo, "commit", "-q", "-m", "change")


def test_missing_base_detected(tmp_path):
    _git(tmp_path, "init", "-q")
    assert not has_base(tmp_path)


def test_fixture_fails_on_change_without_bump(repo):
    _commit(repo, f"{PLUGIN_DIR}/config.toml", "a = 2\n")
    assert unbumped_files(repo) == [f"{PLUGIN_DIR}/config.toml"]


def test_fixture_passes_with_bump(repo):
    _commit(repo, f"{PLUGIN_DIR}/config.toml", "a = 2\n")
    _commit(repo, MANIFEST, json.dumps({"version": "1.0.1"}))
    assert unbumped_files(repo) == []


def test_fixture_passes_docs_only(repo):
    _commit(repo, f"{PLUGIN_DIR}/README.md", "changed\n")
    (repo / PLUGIN_DIR / "CHANGELOG.md").write_text("x\n")
    assert unbumped_files(repo) == []


def test_fixture_uncommitted_and_untracked_detected(repo):
    (repo / PLUGIN_DIR / "config.toml").write_text("a = 3\n")
    (repo / PLUGIN_DIR / "new.sh").write_text("x\n")
    assert unbumped_files(repo) == [f"{PLUGIN_DIR}/config.toml", f"{PLUGIN_DIR}/new.sh"]


def test_fixture_downgrade_fails(repo):
    _commit(repo, f"{PLUGIN_DIR}/config.toml", "a = 2\n")
    _commit(repo, MANIFEST, json.dumps({"version": "0.9.9"}))
    assert unbumped_files(repo) == [MANIFEST, f"{PLUGIN_DIR}/config.toml"]


def test_fixture_numeric_not_string_compare(repo):
    _commit(repo, MANIFEST, json.dumps({"version": "1.0.9"}))
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    _commit(repo, f"{PLUGIN_DIR}/config.toml", "a = 2\n")
    _commit(repo, MANIFEST, json.dumps({"version": "1.0.10"}))
    assert unbumped_files(repo) == []


def test_missing_base_action_depends_on_ci():
    assert base_missing_action({}) == "skip"
    assert base_missing_action({"CI": "true"}) == "fail"
    assert base_missing_action({"CI": "false"}) == "skip"


def test_vtuple_reads_rc_and_v_prefixed_tags():
    assert vtuple("v0.15.0") == vtuple("0.15.0")
    assert vtuple("0.14.9") < vtuple("0.15.0-rc1") < vtuple("0.15.0-rc2") < vtuple("0.15.0-rc10") < vtuple("v0.15.0")


def test_fixture_no_changes_outside_plugin(repo):
    (repo / "other.txt").write_text("x\n")
    _git(repo, "add", "other.txt")
    _git(repo, "commit", "-q", "-m", "o")
    assert unbumped_files(repo) == []
