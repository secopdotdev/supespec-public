import hashlib
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from orchkit import cleanup, cli, config, statefile

REAL_GIT = shutil.which("git")
LEDGER_BYTES = b"ledger \xff\xfe not utf-8\n"
PYCACHE_BYTES = b"compiled"
needs_user = pytest.mark.skipif(os.geteuid() == 0, reason="permission tests need a non-root user")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def toml_value(value):
    return json.dumps(value)


class Repo:
    """A throwaway repo under tmp_path with a local bare remote and a recording git on PATH."""

    def __init__(self, tmp, monkeypatch, fake_proc):
        self.tmp = tmp
        self.mp = monkeypatch
        self.proc = fake_proc
        self.root = tmp / "proj"
        self.state = tmp / "state"
        self.remote = tmp / "remote.git"
        self.wtdir = self.root / ".claude" / "worktrees"
        self.log = tmp / "git.log"
        self.log.write_text("")
        self.pids = []
        bindir = tmp / "bin"
        bindir.mkdir()
        stub = bindir / "git"
        stub.write_text(
            "#!/bin/sh\n"
            '{ for a in "$@"; do printf \'%s\\t\' "$a"; done; printf \'\\n\'; } >> "$ORCH_TEST_GIT_LOG"\n'
            f'exec {REAL_GIT} "$@"\n'
        )
        stub.chmod(0o755)
        self.bindir = bindir
        monkeypatch.setenv("ORCH_TEST_GIT_LOG", str(self.log))
        monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
        monkeypatch.setenv("HOME", str(tmp / "home"))
        (tmp / "home").mkdir()
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
        monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
        monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
        for who in ("AUTHOR", "COMMITTER"):
            monkeypatch.setenv(f"GIT_{who}_NAME", "t")
            monkeypatch.setenv(f"GIT_{who}_EMAIL", "t@example.invalid")
        self.git("init", "-q", "-b", "main", str(self.root), cwd=tmp)
        (self.root / ".gitignore").write_text(
            ".superpowers/\n.scratch/\n*.log\n__pycache__/\n.claude/\n.orchkit.toml\n")
        (self.root / "a.txt").write_text("a\n")
        self.git("add", ".gitignore", "a.txt")
        self.git("commit", "-q", "-m", "base")
        self.git("init", "-q", "--bare", "-b", "main", str(self.remote), cwd=tmp)
        self.git("remote", "add", "origin", str(self.remote))
        self.git("push", "-q", "origin", "main")
        url = self.git("remote", "get-url", "origin").strip()
        assert url.startswith(str(tmp)), "the remote must be a local directory under tmp_path"
        self.configure()

    # --- git helpers -----------------------------------------------------------
    def git(self, *args, cwd=None, check=True):
        out = subprocess.run([REAL_GIT, *args], cwd=cwd or self.root, capture_output=True, text=True)
        if check and out.returncode != 0:
            raise AssertionError(f"git {args} failed: {out.stderr}")
        return out.stdout

    def has_ref(self, branch):
        return subprocess.run([REAL_GIT, "-C", str(self.root), "rev-parse", "--verify", "-q",
                               f"refs/heads/{branch}"], capture_output=True).returncode == 0

    def sha(self, ref, cwd=None):
        return self.git("rev-parse", ref, cwd=cwd).strip()

    def remote_has(self, sha):
        return subprocess.run([REAL_GIT, "-C", str(self.remote), "cat-file", "-e", sha],
                              capture_output=True).returncode == 0

    def argv(self):
        rows = [ln.split("\t")[:-1] for ln in self.log.read_text().splitlines() if ln]
        return rows

    def argv_text(self):
        return [" ".join(a) for a in self.argv()]

    # --- config ----------------------------------------------------------------
    def configure(self, long_jobs=None, **cleanup_keys):
        lines = ["[project]", 'integration_branch = "main"', f"state_dir = {toml_value(str(self.state))}", ""]
        if long_jobs is not None:
            lines += ["[sweep]", f"long_jobs = {toml_value(long_jobs)}", ""]
        lines += ["[cleanup]"]
        lines += [f"{k} = {toml_value(v)}" for k, v in cleanup_keys.items()]
        (self.root / ".orchkit.toml").write_text("\n".join(lines) + "\n")
        self.cfg = config.load(self.root / ".orchkit.toml")
        self.toml = self.root / ".orchkit.toml"
        return self.cfg

    # --- fixtures --------------------------------------------------------------
    def branch(self, name, commits=1, merge=True, push=True, where=None, ledger=True):
        path = Path(where) if where else self.wtdir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        self.git("worktree", "add", "-q", "-b", name, str(path), "main")
        for i in range(commits):
            (path / f"{name}-{i}.txt").write_text(f"{name} {i}\n")
            self.git("add", f"{name}-{i}.txt", cwd=path)
            self.git("commit", "-q", "-m", f"{name} {i}", cwd=path)
        if merge and commits:
            self.git("merge", "-q", "--no-ff", "-m", f"merge {name}", name)
        if push:
            self.git("push", "-q", "origin", "main", name)
        if ledger:
            (path / ".superpowers" / "sdd" / "plan").mkdir(parents=True)
            (path / ".superpowers" / "sdd" / "plan" / "ledger.md").write_bytes(LEDGER_BYTES)
            (path / "notes.txt").write_text("untracked notes\n")
            (path / "run.log").write_text("ignored log\n")
            (path / "pkg" / "__pycache__").mkdir(parents=True)
            (path / "pkg" / "__pycache__" / "x.pyc").write_bytes(PYCACHE_BYTES)
        return path

    def snapshot(self, path):
        out = {}
        for dirpath, dirnames, filenames in os.walk(path):
            for name in filenames + dirnames:
                full = os.path.join(dirpath, name)
                st = os.lstat(full)
                out[os.path.relpath(full, path)] = (st.st_mode, st.st_size)
        return out

    def run(self, branch, apply=True, plan=None, key=None):
        return cleanup.plan_and_apply(self.cfg, branch, plan, key, apply)

    def run_with_budget(self, branch, budget_s, apply=True):
        return cleanup.plan_and_apply(self.cfg, branch, None, None, apply, budget_s=budget_s)

    def set_reports(self, names, **extra):
        data = {"branches": {"old": {"status": "ok", "pending_step": None, "steps": {}}},
                "cleanup_reports": list(names)}
        data.update(extra)
        statefile.save(self.state / "post-merge.json", data)

    def reports(self):
        return statefile.load(self.state / "post-merge.json").get("cleanup_reports")

    def spawn(self, cwd=None, stdin=None):
        proc = subprocess.Popen(["sleep", "60"], cwd=cwd, stdin=stdin or subprocess.DEVNULL)
        self.pids.append(proc)
        return proc

    def add_proc(self, pid, comm, cwd=None, fds=()):
        self.proc.add(pid, 100, comm)
        d = self.proc.path / str(pid)
        (d / "comm").write_text(comm + "\n")
        if cwd is not None:
            os.symlink(str(cwd), d / "cwd")
        if fds:
            (d / "fd").mkdir()
            for i, target in enumerate(fds):
                os.symlink(str(target), d / "fd" / str(i))
        return d

    def archive(self, branch):
        return self.state / "archive" / branch

    def kill_all(self):
        for proc in self.pids:
            proc.kill()
            proc.wait()


@pytest.fixture
def repo(tmp_path, monkeypatch, fake_proc):
    r = Repo(tmp_path, monkeypatch, fake_proc)
    yield r
    r.kill_all()


def assert_kept(repo, path, lines, reason, before=None, branch="feat"):
    path = Path(path)
    keep = [ln for ln in lines if ln.startswith(f"KEEP {path}: ")]
    assert keep, lines
    assert reason in keep[0], keep
    assert not any(ln.startswith(("REMOVED", "WOULD REMOVE")) and str(path) in ln for ln in lines), lines
    assert path.exists() or path.is_symlink()
    if before is not None:
        assert repo.snapshot(path) == before
    assert repo.has_ref(branch)
    assert not any(a[:2] == ["worktree", "remove"] for a in repo.argv())


def run_keep(repo, name="feat", reason="", path=None, branch=None, apply=True, **kw):
    path = path or repo.wtdir / name
    before = repo.snapshot(path) if Path(path).is_dir() and not Path(path).is_symlink() else None
    lines, code = repo.run(branch or name, apply=apply, **kw)
    assert code == 1, (lines, code)
    assert_kept(repo, path, lines, reason, before, branch or name)
    return lines


def removed(repo, name="feat"):
    return not (repo.wtdir / name).exists()


# --- positive control and removal order ----------------------------------------

def test_a_merged_backed_up_worktree_is_archived_then_removed_and_the_branch_ref_stays(repo):
    path = repo.branch("feat")
    lines, code = repo.run("feat", apply=True)
    assert code == 0, lines
    assert not path.exists()
    assert repo.has_ref("feat")
    assert any(ln.startswith(f"REMOVED {path} ") for ln in lines), lines
    arc = repo.archive("feat")
    assert (arc / ".superpowers" / "sdd" / "plan" / "ledger.md").read_bytes() == LEDGER_BYTES
    assert (arc / "notes.txt").read_text() == "untracked notes\n"
    assert (arc / "run.log").read_text() == "ignored log\n"
    assert not (arc / "pkg" / "__pycache__").exists(), "disposable files are not archived"
    manifest = {}
    for ln in (arc / "MANIFEST").read_text().splitlines():
        rel, size, digest = ln.split("\t")
        manifest[rel] = (int(size), digest)
    assert manifest[".superpowers/sdd/plan/ledger.md"] == (len(LEDGER_BYTES), sha256(LEDGER_BYTES))
    assert manifest["notes.txt"] == (len(b"untracked notes\n"), sha256(b"untracked notes\n"))
    assert set(manifest) == {".superpowers/sdd/plan/ledger.md", "notes.txt", "run.log"}
    for rel, (size, digest) in manifest.items():
        assert sha256((arc / rel).read_bytes()) == digest


def test_removal_order_archive_then_worktree_remove_then_prune_with_no_force_and_no_branch_delete(repo):
    path = repo.branch("feat")
    real_copy = cleanup.copy_file

    def logging_copy(src, dst):
        with open(repo.log, "a") as fh:
            fh.write("COPY\t\n")
        return real_copy(src, dst)

    repo.mp.setattr(cleanup, "copy_file", logging_copy)
    lines, code = repo.run("feat", apply=True)
    assert code == 0 and not path.exists()
    events = [a[0] if a[0] == "COPY" else " ".join(a[:2]) for a in repo.argv()]
    assert events.count("COPY") == 3
    last_copy = max(i for i, e in enumerate(events) if e == "COPY")
    remove_at = events.index("worktree remove")
    assert remove_at > last_copy
    assert events.index("worktree prune") > remove_at
    flat = [word for a in repo.argv() for word in a]
    assert "--force" not in flat and "-f" not in flat
    assert not any(a[0] == "branch" for a in repo.argv())
    remove_argv = next(a for a in repo.argv() if a[:2] == ["worktree", "remove"])
    assert remove_argv == ["worktree", "remove", str(path)]


def test_a_non_utf8_file_name_is_archived_and_printed_without_a_traceback(repo, capsys):
    path = repo.branch("feat")
    odd = os.path.join(os.fsencode(path), b"caf\xe9.txt")
    with open(odd, "wb") as fh:
        fh.write(b"odd")
    code = cli.main(["--config", str(repo.toml), "cleanup", "--branch", "feat", "--apply"])
    out = capsys.readouterr()
    assert code == 0, out
    assert not path.exists()
    assert os.path.exists(os.fsencode(repo.archive("feat")) + b"/caf\xe9.txt")
    out.out.encode("utf-8")  # printable


@pytest.mark.parametrize("rel", ["mutants/m1.py", "pkg/node_modules/x/y.js"])
def test_a_disposable_file_git_does_not_ignore_is_deleted_so_the_worktree_goes(repo, rel):
    path = repo.branch("feat")
    target = path / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("regenerable\n")
    assert repo.git("status", "--porcelain", "--ignored", "--untracked-files=all", cwd=path).count(rel) == 1
    assert repo.git("check-ignore", rel, cwd=path, check=False) == "", "the fixture file must not be git-ignored"
    lines, code = repo.run("feat", apply=False)
    assert code == 1 and any(ln.startswith("WOULD REMOVE ") for ln in lines)
    lines, code = repo.run("feat", apply=True)
    assert code == 0 and not path.exists(), lines
    assert not (repo.archive("feat") / rel).exists(), "disposable files are not archived"
    assert (repo.archive("feat") / "notes.txt").exists()
    flat = [w for a in repo.argv() for w in a]
    assert "--force" not in flat and "-f" not in flat


def test_a_locked_worktree_is_refused(repo):
    path = repo.branch("feat")
    repo.git("worktree", "lock", str(path))
    run_keep(repo, "feat", "worktree is locked")
    repo.git("worktree", "unlock", str(path))  # positive control
    lines, code = repo.run("feat", apply=True)
    assert code == 0 and not path.exists(), lines


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def spy_git(repo, clock, per_call=0.0):
    seen = []
    real = cleanup._run_git

    def wrapper(args, cwd, timeout, binary):
        seen.append((args[0], timeout))
        clock.t += per_call
        return real(args, cwd, timeout, binary)

    repo.mp.setattr(cleanup, "_run_git", wrapper)
    return seen


def test_every_git_timeout_is_capped_by_what_is_left_of_the_budget(repo):
    clock = FakeClock()
    repo.mp.setattr(cleanup, "clock", clock)
    path = repo.branch("feat")
    seen = spy_git(repo, clock, per_call=2.0)
    lines, code = repo.run_with_budget("feat", 30)
    assert code == 0 and not path.exists(), lines
    fetch = next(t for name, t in seen if name == "fetch")
    assert fetch < cleanup.NET_TIMEOUT_S and fetch <= 30
    assert all(t <= 30 for _, t in seen)
    timeouts = [t for _, t in seen]
    assert timeouts == sorted(timeouts, reverse=True), "the allowance only shrinks as the budget is used"
    seen.clear()
    repo.branch("feat2")
    spy = spy_git(repo, clock)
    repo.run_with_budget("feat2", 1000)
    assert max(t for _, t in spy) == cleanup.NET_TIMEOUT_S


def test_a_run_out_of_budget_is_keep_with_a_reason_and_removes_nothing(repo):
    clock = FakeClock()
    repo.mp.setattr(cleanup, "clock", clock)
    path = repo.branch("feat")
    spy_git(repo, clock, per_call=20.0)  # each git call uses 20 s of a 30 s budget
    before = repo.snapshot(path)
    lines, code = repo.run_with_budget("feat", 30)
    assert code == 1, lines
    assert any(ln.startswith("KEEP ") and "budget used up" in ln for ln in lines), lines
    assert repo.snapshot(path) == before and repo.has_ref("feat")
    assert not any(a[:2] == ["worktree", "remove"] for a in repo.argv())


def test_main_passes_the_context_budget(repo, capsys):
    clock = FakeClock()
    repo.mp.setattr(cleanup, "clock", clock)
    path = repo.branch("feat")
    spy_git(repo, clock, per_call=20.0)
    ctx = {"cfg": repo.cfg, "budget_s": 30, "repo_root": repo.root, "state_dir": repo.state}
    assert cleanup.main(["--branch", "feat", "--apply"], ctx) == 1
    assert "budget used up" in capsys.readouterr().out and path.is_dir()


# --- refusals -------------------------------------------------------------------

def test_only_the_named_branch_is_touched(repo):
    other = repo.branch("other")
    repo.branch("feat")
    before = repo.snapshot(other)
    lines, code = repo.run("feat", apply=True)
    assert code == 0 and removed(repo)
    assert other.is_dir() and repo.snapshot(other) == before
    assert not any(str(other) in ln for ln in lines)


def test_a_fresh_worktree_at_the_integration_tip_is_untouched_unless_it_is_the_named_branch(repo):
    fresh = repo.branch("fresh", commits=0, merge=False, ledger=False)
    repo.branch("feat")
    lines, code = repo.run("feat", apply=True)
    assert code == 0 and fresh.is_dir() and not any(str(fresh) in ln for ln in lines)
    lines, code = repo.run("fresh", apply=True)  # positive control: the named fresh worktree is removed
    assert code == 0 and not fresh.exists(), lines


def test_the_integration_branch_is_refused(repo):
    repo.branch("feat")
    lines, code = repo.run("main", apply=True)
    assert code == 1
    assert any(ln.startswith("KEEP ") and "integration branch" in ln for ln in lines), lines
    assert (repo.wtdir / "feat").is_dir() and repo.root.is_dir() and repo.has_ref("main")
    assert not any(a[:2] == ["worktree", "remove"] for a in repo.argv())


def test_cleanup_without_local_integration_names_git_branch_fix(repo):
    feat = repo.branch("feat")
    repo.git("checkout", "-q", "--detach")
    repo.git("branch", "-D", "main")
    assert not repo.has_ref("main") and repo.sha("origin/main")
    before = len(repo.argv())
    lines, code = repo.run("feat", apply=True)
    assert code == 2, lines
    text = "\n".join(lines)
    assert "git branch main origin/main" in text, lines
    assert 'integration branch "main" has no local branch' in text, lines
    assert feat.is_dir() and repo.has_ref("feat"), lines  # no fallback: nothing deleted
    assert not any(ln.startswith("REMOVED") for ln in lines), lines
    assert not any(a[:2] in (["worktree", "remove"], ["branch", "-D"], ["branch", "-d"])
                   for a in repo.argv()[before:]), repo.argv()[before:]


@pytest.mark.parametrize("code", [None, 128])
def test_cleanup_failed_integration_rev_parse_is_a_git_failure_not_a_missing_branch(repo, monkeypatch, code):
    feat = repo.branch("feat")
    real = cleanup._run_git

    def flaky(args, cwd, timeout=cleanup.GIT_TIMEOUT_S, binary=False):
        if args[:3] == ["rev-parse", "--verify", "-q"] and args[3] == "refs/heads/main":
            return code, "", "timed out" if code is None else "fatal: boom"
        return real(args, cwd, timeout, binary)

    monkeypatch.setattr(cleanup, "_run_git", flaky)
    before = len(repo.argv())
    lines, rc = repo.run("feat", apply=True)
    text = "\n".join(lines)
    assert rc == 2, lines
    assert "cannot test whether integration branch main exists" in text, lines
    assert "has no local branch" not in text and "git branch main" not in text, lines
    assert feat.is_dir() and repo.has_ref("feat") and repo.has_ref("main"), lines
    assert not any(a[:2] in (["worktree", "remove"], ["branch", "-D"], ["branch", "-d"])
                   for a in repo.argv()[before:]), repo.argv()[before:]


def test_the_main_worktree_is_refused(repo):
    repo.git("branch", "side", "main")
    repo.git("push", "-q", "origin", "side")
    repo.git("checkout", "-q", "side")
    lines, code = repo.run("side", apply=True)
    assert code == 1
    assert any(ln.startswith(f"KEEP {repo.root}: ") and "main worktree" in ln for ln in lines), lines
    assert (repo.root / "a.txt").exists() and repo.has_ref("side")
    assert not any(a[:2] == ["worktree", "remove"] for a in repo.argv())


def test_an_unmerged_tip_is_refused(repo):
    repo.branch("feat", merge=False)
    run_keep(repo, "feat", "not merged")


def test_a_modified_tracked_file_blocks(repo):
    path = repo.branch("feat")
    (path / "feat-0.txt").write_text("changed\n")
    run_keep(repo, "feat", "tracked change")
    (path / "feat-0.txt").write_text("feat 0\n")  # positive control: the same worktree, unchanged, goes
    lines, code = repo.run("feat", apply=True)
    assert code == 0 and not path.exists()


@pytest.mark.parametrize("flag", ["--skip-worktree", "--assume-unchanged"])
def test_an_edit_git_status_is_told_to_ignore_still_blocks(repo, flag):
    path = repo.branch("feat")
    repo.git("update-index", flag, "feat-0.txt", cwd=path)
    (path / "feat-0.txt").write_text("changed\n")
    assert repo.git("status", "--porcelain", "--untracked-files=no", cwd=path) == ""
    run_keep(repo, "feat", "tracked change")
    (path / "feat-0.txt").write_text("feat 0\n")  # positive control: flagged but unchanged, it goes
    lines, code = repo.run("feat", apply=True)
    assert code == 0 and not path.exists(), lines


def test_a_skip_worktree_file_that_is_absent_as_in_a_sparse_checkout_does_not_block(repo):
    path = repo.branch("feat")
    repo.git("update-index", "--skip-worktree", "feat-0.txt", cwd=path)
    (path / "feat-0.txt").unlink()
    lines, code = repo.run("feat", apply=True)
    assert code == 0 and not path.exists(), lines


def test_a_symlinked_worktree_path_is_refused(repo):
    path = repo.branch("feat")
    real = repo.wtdir / "feat_real"
    path.rename(real)
    path.symlink_to(real)
    run_keep(repo, path=path, name="feat", reason="symlink in the path")
    assert (real / "feat-0.txt").exists()


def test_a_worktree_under_a_symlinked_directory_is_refused(repo):
    real_dir = repo.wtdir / "subreal"
    path = repo.branch("feat", where=real_dir / "feat")
    link_dir = repo.wtdir / "sub"
    link_dir.symlink_to(real_dir)
    gitdir = repo.root / ".git" / "worktrees" / "feat" / "gitdir"
    gitdir.write_text(str(link_dir / "feat" / ".git") + "\n")
    lines, code = repo.run("feat", apply=True)
    assert code == 1, lines
    assert any(ln.startswith("KEEP ") and "symlink in the path" in ln for ln in lines), lines
    assert (path / "feat-0.txt").exists() and repo.has_ref("feat")
    assert not any(a[:2] == ["worktree", "remove"] for a in repo.argv())


def test_a_worktree_outside_the_repo_and_worktrees_dir_is_refused(repo):
    outside = repo.tmp / "outside" / "feat"
    repo.branch("feat", where=outside)
    run_keep(repo, path=outside, name="feat", reason="outside")


def test_unbacked_commits_are_listed_and_nothing_is_pushed_when_push_is_off(repo):
    path = repo.branch("feat", push=False)
    tip = repo.sha("feat")
    lines = run_keep(repo, "feat", "not on origin")
    keep = next(ln for ln in lines if ln.startswith("KEEP "))
    assert tip[:12] in keep
    assert not any(a[0] == "push" for a in repo.argv())
    assert not repo.remote_has(tip)
    assert path.is_dir()


def test_a_failed_fetch_is_cannot_verify_backup_never_a_pass(repo):
    repo.branch("feat")
    shutil.move(str(repo.remote), str(repo.tmp / "gone.git"))
    run_keep(repo, "feat", "cannot verify backup")
    assert any(a[0] == "fetch" for a in repo.argv())


def test_a_remote_with_a_later_commit_but_not_an_earlier_one_is_still_unbacked(repo):
    path = repo.branch("feat", merge=False, push=False)
    (path / "early.txt").write_text("early\n")
    repo.git("add", "early.txt", cwd=path)
    repo.git("commit", "-q", "-m", "early", cwd=path)
    early = repo.sha("HEAD", cwd=path)
    # a later commit on a side line, pushed alone
    repo.git("checkout", "-q", "-b", "side", "main")
    (repo.root / "late.txt").write_text("late\n")
    repo.git("add", "late.txt")
    repo.git("commit", "-q", "-m", "late")
    late = repo.sha("HEAD")
    repo.git("push", "-q", "origin", "side")
    repo.git("checkout", "-q", "main")
    repo.git("merge", "-q", "-m", "take late", "side", cwd=path)
    repo.git("merge", "-q", "--no-ff", "-m", "merge feat", "feat")
    assert repo.remote_has(late) and not repo.remote_has(early)
    lines = run_keep(repo, "feat", "not on origin")
    keep = next(ln for ln in lines if ln.startswith("KEEP "))
    assert early[:12] in keep


def test_a_live_process_with_its_cwd_inside_blocks_and_a_positive_control_does_not(repo):
    repo.mp.delenv("ORCHKIT_PROC_DIR")
    path = repo.branch("feat")
    proc = repo.spawn(cwd=path)
    run_keep(repo, "feat", f"live process {proc.pid}")
    proc.kill()
    proc.wait()
    # the real /proc of this user can hold entries nobody can read, so the control reads a fake tree
    repo.mp.setenv("ORCHKIT_PROC_DIR", str(repo.proc.path))
    lines, code = repo.run("feat", apply=True)
    assert code == 0 and not path.exists(), lines


def test_a_live_process_with_an_open_file_inside_blocks(repo):
    repo.mp.delenv("ORCHKIT_PROC_DIR")
    path = repo.branch("feat")
    with open(path / "notes.txt") as held:
        proc = repo.spawn(cwd=repo.tmp, stdin=held)
    lines = run_keep(repo, "feat", f"live process {proc.pid}")
    assert "open file" in next(ln for ln in lines if ln.startswith("KEEP "))


def test_a_claude_named_process_with_its_cwd_inside_blocks(repo):
    path = repo.branch("feat")
    repo.add_proc(4321, "claude", cwd=path / "pkg")
    lines = run_keep(repo, "feat", "live process 4321")
    assert "claude" in next(ln for ln in lines if ln.startswith("KEEP "))


def test_a_sibling_directory_with_a_shared_prefix_is_not_inside(repo):
    path = repo.branch("feat")
    sibling = Path(str(path) + "-two")
    sibling.mkdir()
    repo.add_proc(4322, "worker", cwd=sibling, fds=[sibling / "f"])
    lines, code = repo.run("feat", apply=True)
    assert code == 0 and not path.exists(), lines


def test_the_callers_own_cwd_inside_blocks(repo):
    path = repo.branch("feat")
    repo.mp.chdir(path)
    run_keep(repo, "feat", "live process")


@needs_user
def test_an_unreadable_proc_entry_of_the_current_uid_blocks(repo):
    path = repo.branch("feat")
    entry = repo.add_proc(4323, "mystery", cwd=repo.tmp)
    entry.chmod(0)
    try:
        run_keep(repo, "feat", "cannot verify liveness")
    finally:
        entry.chmod(0o755)
    shutil.rmtree(entry)  # positive control: without the entry the worktree goes
    lines, code = repo.run("feat", apply=True)
    assert code == 0 and not path.exists(), lines


def test_a_zombie_the_kernel_hides_is_not_unreadable_but_a_live_unreadable_entry_is(repo):
    path = repo.branch("feat")
    entry = repo.add_proc(4330, "gone", cwd=repo.tmp)
    entry.joinpath("cwd").unlink()
    entry.joinpath("cwd").mkdir()  # readlink on a directory fails the way a hidden entry does
    stat_file = entry / "stat"
    live_text = stat_file.read_text()
    run_keep(repo, "feat", "cannot verify liveness")
    stat_file.write_text(live_text.replace(") S ", ") Z ", 1))
    lines, code = repo.run("feat", apply=True)
    assert code == 0 and not path.exists(), lines


@pytest.mark.parametrize("status", ["running", "limited", "crashed", "failed", "mystery"])
@pytest.mark.parametrize("field", ["cwd", "workspace"])
def test_an_unfinished_supervisor_run_using_the_path_blocks(repo, status, field):
    path = repo.branch("feat")
    where = str(path) if field == "cwd" else str(path / ".superpowers" / "sdd" / "plan")
    statefile.save(repo.state / "runs.json", {"runs": [{"name": "p", "n": 1, field: where, "status": status}]})
    run_keep(repo, "feat", "unfinished run")


@pytest.mark.parametrize("status", ["done", "stopped-budget", "blocked", "broken", "stopped"])
def test_a_finished_run_or_one_elsewhere_does_not_block(repo, status):
    path = repo.branch("feat")
    statefile.save(repo.state / "runs.json", {"runs": [
        {"name": "p", "n": 1, "cwd": str(path), "status": status},
        {"name": "q", "n": 1, "cwd": str(repo.tmp / "elsewhere"), "status": "running"},
    ]})
    lines, code = repo.run("feat", apply=True)
    assert code == 0 and not path.exists(), lines


def test_a_run_with_no_status_or_a_dict_registry_still_blocks(repo):
    path = repo.branch("feat")
    statefile.save(repo.state / "runs.json", {"runs": {"p-1": {"cwd": str(path)}}})
    run_keep(repo, "feat", "unfinished run")


def test_an_unreadable_runs_file_blocks(repo):
    repo.branch("feat")
    repo.state.mkdir(exist_ok=True)
    (repo.state / "runs.json").write_text("{not json")
    run_keep(repo, "feat", "cannot verify")


def test_a_live_pid_file_inside_blocks_and_a_dead_one_does_not(repo):
    repo.configure(long_jobs=[".claude/worktrees/*/.superpowers/sdd/*/logs/*.pid"])
    path = repo.branch("feat")
    logs = path / ".superpowers" / "sdd" / "plan" / "logs"
    logs.mkdir()
    pidfile = logs / "job.pid"
    pidfile.write_text("4242\n")
    repo.proc.add(4242, 100, "worker")
    run_keep(repo, "feat", "live pid file")
    pidfile.write_text("4243\n")  # a dead pid
    lines, code = repo.run("feat", apply=True)
    assert code == 0 and not path.exists(), lines


@needs_user
def test_an_unreadable_source_file_keeps_the_path(repo):
    path = repo.branch("feat")
    secret = path / "notes.txt"
    secret.chmod(0)
    try:
        run_keep(repo, "feat", "cannot read")
    finally:
        secret.chmod(0o644)
    assert not repo.archive("feat").exists() or not any(repo.archive("feat").rglob("notes.txt"))


def test_a_total_over_the_archive_limit_keeps_the_path(repo):
    repo.configure(archive_max_mb=1)
    path = repo.branch("feat")
    (path / "big.bin").write_bytes(b"x" * (2 * 1024 * 1024))
    run_keep(repo, "feat", "too large")
    (path / "big.bin").unlink()  # positive control: under the limit it goes
    lines, code = repo.run("feat", apply=True)
    assert code == 0 and not path.exists(), lines


def test_a_copy_whose_sha256_does_not_match_keeps_the_path_and_removes_nothing(repo):
    path = repo.branch("feat")

    def bad_copy(src, dst):
        Path(dst).parent.mkdir(parents=True, exist_ok=True)
        Path(dst).write_bytes(b"corrupted")

    repo.mp.setattr(cleanup, "copy_file", bad_copy)
    lines = run_keep(repo, "feat", "sha256")
    assert (path / "notes.txt").read_text() == "untracked notes\n"
    assert (path / ".superpowers" / "sdd" / "plan" / "ledger.md").read_bytes() == LEDGER_BYTES


def test_a_conflicting_archive_file_is_never_overwritten(repo):
    path = repo.branch("feat")
    arc = repo.archive("feat")
    arc.mkdir(parents=True)
    (arc / "notes.txt").write_text("an older archive\n")
    run_keep(repo, "feat", "archive")
    assert (arc / "notes.txt").read_text() == "an older archive\n"
    assert (path / "notes.txt").exists()


def test_a_fifo_in_a_scratch_dir_is_kept_not_read_and_one_in_a_worktree_holds_no_data(repo):
    repo.configure(scratch_globs=[".scratch/build"])
    path = repo.branch("feat")
    os.mkfifo(path / "pipe")  # git neither lists nor blocks on it, and it goes with the worktree
    scratch = make_scratch(repo, ".scratch/build")
    os.mkfifo(scratch / "pipe")
    lines, code = repo.run("feat", apply=True)
    assert code == 1 and not path.exists(), lines
    assert scratch.is_dir() and (scratch / "out.txt").exists()
    assert any(ln.startswith(f"KEEP {scratch}: ") and "special file" in ln for ln in lines), lines


def test_a_nested_repository_inside_is_kept(repo):
    path = repo.branch("feat")
    nested = path / "vendor" / "lib"
    nested.mkdir(parents=True)
    repo.git("init", "-q", str(nested))
    run_keep(repo, "feat", "nested repository")


def test_a_symlink_leaving_the_path_is_kept_and_one_staying_inside_is_archived(repo):
    path = repo.branch("feat")
    (path / "inside-link").symlink_to("notes.txt")
    (path / "out-link").symlink_to(repo.tmp)
    run_keep(repo, "feat", "leaves the path")
    (path / "out-link").unlink()
    lines, code = repo.run("feat", apply=True)
    assert code == 0 and not path.exists(), lines
    assert (repo.archive("feat") / "inside-link").is_symlink()
    assert os.readlink(repo.archive("feat") / "inside-link") == "notes.txt"


def test_a_branch_name_that_looks_like_an_option_is_refused(repo):
    repo.branch("feat")
    lines, code = repo.run("--all", apply=True)
    assert code in (1, 2) and (repo.wtdir / "feat").is_dir()
    assert not any(a[0] in ("push", "worktree") for a in repo.argv())


def test_an_unknown_branch_removes_nothing(repo):
    repo.branch("feat")
    lines, code = repo.run("nope", apply=True)
    assert code == 1 and any("not found" in ln for ln in lines), lines
    assert (repo.wtdir / "feat").is_dir()


def test_without_git_the_result_is_code_2_not_a_traceback(repo):
    repo.branch("feat")
    empty = repo.tmp / "nogit"
    empty.mkdir()
    repo.mp.setenv("PATH", str(empty))
    lines, code = repo.run("feat", apply=True)
    assert code == 2, lines
    assert any(ln.startswith("BROKEN") for ln in lines), lines
    assert (repo.wtdir / "feat").is_dir()


# --- mode: dry-run counter -------------------------------------------------------

@pytest.mark.parametrize("count", [0, 1, 2, 3, 4])
def test_the_first_five_merges_are_report_only_and_counted_once(repo, count):
    path = repo.branch("feat")
    repo.set_reports([f"b{i}" for i in range(count)])
    lines, code = repo.run("feat", apply=None)
    assert code == 1, lines
    assert any(ln.startswith(f"WOULD REMOVE {path} ") for ln in lines), lines
    assert path.is_dir() and not any(a[:2] == ["worktree", "remove"] for a in repo.argv())
    assert repo.reports() == [f"b{i}" for i in range(count)] + ["feat"]
    assert statefile.load(repo.state / "post-merge.json")["branches"]["old"]["status"] == "ok"
    lines, code = repo.run("feat", apply=None)
    assert code == 1 and path.is_dir()
    assert repo.reports().count("feat") == 1 and len(repo.reports()) == count + 1


def test_a_missing_state_file_counts_as_zero_merges(repo):
    path = repo.branch("feat")
    lines, code = repo.run("feat", apply=None)
    assert code == 1 and path.is_dir() and repo.reports() == ["feat"]


def test_with_five_reports_and_auto_apply_it_removes(repo):
    repo.configure(auto_apply=True)
    path = repo.branch("feat")
    repo.set_reports([f"b{i}" for i in range(5)])
    lines, code = repo.run("feat", apply=None)
    assert code == 0 and not path.exists(), lines
    assert repo.reports() == [f"b{i}" for i in range(5)]


def test_a_branch_already_in_the_list_stays_report_only_on_a_rerun(repo):
    path = repo.branch("feat")
    repo.set_reports(["a", "b", "c", "d", "feat"])
    lines, code = repo.run("feat", apply=None)
    assert code == 1 and path.is_dir() and repo.reports().count("feat") == 1


def test_with_auto_apply_off_five_reports_only_report(repo):
    repo.configure(auto_apply=False)
    path = repo.branch("feat")
    repo.set_reports([f"b{i}" for i in range(5)])
    lines, code = repo.run("feat", apply=None)
    assert code == 1 and path.is_dir()
    assert any(ln.startswith("WOULD REMOVE ") for ln in lines)
    assert len(repo.reports()) == 5


@pytest.mark.parametrize("body", ["{not json", '["a list"]', '{"cleanup_reports": "five"}',
                                  '{"cleanup_reports": {"a": 1}}'])
def test_a_corrupt_state_file_reports_only_and_returns_2(repo, body):
    path = repo.branch("feat")
    repo.state.mkdir(exist_ok=True)
    (repo.state / "post-merge.json").write_text(body)
    lines, code = repo.run("feat", apply=None)
    assert code == 2, lines
    assert path.is_dir() and any(ln.startswith("BROKEN") for ln in lines), lines
    assert (repo.state / "post-merge.json").read_text() == body
    assert not any(a[:2] == ["worktree", "remove"] for a in repo.argv())


def test_apply_true_skips_the_count_but_not_the_checks(repo):
    path = repo.branch("feat")
    lines, code = repo.run("feat", apply=True)
    assert code == 0 and not path.exists()
    assert not (repo.state / "post-merge.json").exists()
    other = repo.branch("feat2", push=False)
    repo.log.write_text("")
    run_keep(repo, "feat2", "not on origin", branch="feat2")


def test_apply_false_is_report_only_whatever_the_count(repo):
    path = repo.branch("feat")
    repo.set_reports([f"b{i}" for i in range(9)])
    lines, code = repo.run("feat", apply=False)
    assert code == 1 and path.is_dir() and len(repo.reports()) == 9
    assert any(ln.startswith("WOULD REMOVE ") for ln in lines)


def test_would_remove_prints_a_size(repo):
    path = repo.branch("feat")
    (path / "big.bin").write_bytes(b"x" * 3000)
    lines, code = repo.run("feat", apply=False)
    line = next(ln for ln in lines if ln.startswith("WOULD REMOVE "))
    assert line.startswith(f"WOULD REMOVE {path} ") and line.split()[-1][0].isdigit()


def test_plan_and_apply_works_while_the_caller_holds_the_state_lock(repo):
    path = repo.branch("feat")
    with statefile.locked(repo.state / "post-merge.json", nonblocking=True):
        lines, code = repo.run("feat", apply=None)
    assert code == 1 and path.is_dir() and repo.reports() == ["feat"]


# --- mode: backup ----------------------------------------------------------------

def test_push_unbacked_pushes_exactly_the_branch_fetches_again_then_removes(repo):
    repo.configure(push_unbacked=True)
    path = repo.branch("feat", push=False)
    tip = repo.sha("feat")
    lines, code = repo.run("feat", apply=True)
    assert code == 0 and not path.exists(), lines
    assert repo.remote_has(tip)
    pushes = [a for a in repo.argv() if a[0] == "push"]
    assert pushes == [["push", "origin", "refs/heads/feat:refs/heads/feat"]]
    flat = [w for a in repo.argv() for w in a]
    for bad in ("--force", "-f", "--all", "--mirror", "--delete", "--force-with-lease"):
        assert bad not in flat
    names = [a[0] for a in repo.argv()]
    push_at = names.index("push")
    assert "fetch" in names[push_at + 1:] and "rev-list" in names[push_at + 1:]
    assert names.index("fetch") < names.index("rev-list") < push_at < names.index("worktree", push_at)


def test_a_rejected_push_is_kept(repo):
    repo.configure(push_unbacked=True)
    path = repo.branch("feat", merge=False, push=False)
    # the remote already holds an unrelated `feat`, so the push is not a fast-forward
    repo.git("checkout", "-q", "-b", "other", "main")
    (repo.root / "x.txt").write_text("x\n")
    repo.git("add", "x.txt")
    repo.git("commit", "-q", "-m", "other")
    repo.git("push", "-q", "origin", "other:feat")
    repo.git("checkout", "-q", "main")
    repo.git("merge", "-q", "--no-ff", "-m", "m", "feat")
    run_keep(repo, "feat", "push")
    assert any(a == ["push", "origin", "refs/heads/feat:refs/heads/feat"] for a in repo.argv())
    flat = [w for a in repo.argv() for w in a]
    assert "--force" not in flat and "-f" not in flat


def test_a_report_only_run_does_not_push_but_says_it_would(repo):
    repo.configure(push_unbacked=True)
    path = repo.branch("feat", push=False)
    tip = repo.sha("feat")
    lines, code = repo.run("feat", apply=False)
    assert code == 1 and path.is_dir() and not repo.remote_has(tip)
    assert any(ln.startswith("WOULD PUSH origin feat") for ln in lines), lines
    assert not any(a[0] == "push" for a in repo.argv())


# --- scratch ---------------------------------------------------------------------

def make_scratch(repo, rel, files=None):
    d = repo.root / rel
    d.mkdir(parents=True)
    for name, data in (files or {"out.txt": b"scratch data"}).items():
        (d / name).write_bytes(data)
    return d


def test_scratch_globs_with_plan_and_key_filled_are_archived_and_removed(repo):
    repo.configure(scratch_globs=[".scratch/build/p{key}", ".superpowers/sdd/{plan}/*scratch*"])
    path = repo.branch("feat")
    mine = make_scratch(repo, ".scratch/build/p7")
    theirs = make_scratch(repo, ".scratch/build/p8")
    plan_scratch = make_scratch(repo, ".superpowers/sdd/2026-x/the-scratch-dir")
    other_plan = make_scratch(repo, ".superpowers/sdd/2026-y/the-scratch-dir")
    lines, code = repo.run("feat", apply=True, plan="2026-x", key="7")
    assert code == 0, lines
    assert not mine.exists() and not plan_scratch.exists() and not path.exists()
    assert theirs.is_dir() and other_plan.is_dir()
    arc = repo.archive("feat") / "scratch"
    assert (arc / ".scratch" / "build" / "p7" / "out.txt").read_bytes() == b"scratch data"
    assert (arc / ".superpowers" / "sdd" / "2026-x" / "the-scratch-dir" / "out.txt").exists()
    assert any(ln.startswith(f"REMOVED {mine} ") for ln in lines)


def test_scratch_globs_with_unfilled_names_match_nothing(repo):
    repo.configure(scratch_globs=[".scratch/build/p{key}"])
    repo.branch("feat")
    odd = make_scratch(repo, ".scratch/build/p{key}")
    lines, code = repo.run("feat", apply=True, plan="x")
    assert odd.is_dir(), lines


def test_scratch_is_report_only_in_the_counting_mode(repo):
    repo.configure(scratch_globs=[".scratch/build/p{key}"])
    repo.branch("feat")
    mine = make_scratch(repo, ".scratch/build/p7")
    lines, code = repo.run("feat", apply=None, key="7")
    assert code == 1 and mine.is_dir()
    assert any(ln.startswith(f"WOULD REMOVE {mine} ") for ln in lines)


def test_scratch_outside_the_repo_root_is_kept(repo):
    outside = repo.tmp / "outside-scratch"
    outside.mkdir()
    (outside / "f").write_text("x")
    repo.configure(scratch_globs=[str(outside), "../outside-scratch"])
    repo.branch("feat")
    lines, code = repo.run("feat", apply=True)
    assert code == 1 and (outside / "f").exists(), lines
    assert any(ln.startswith("KEEP ") and "outside" in ln for ln in lines), lines


def test_a_symlinked_scratch_dir_is_kept(repo):
    target = repo.tmp / "elsewhere"
    target.mkdir()
    (target / "f").write_text("x")
    link = repo.root / ".scratch" / "build"
    link.parent.mkdir(parents=True)
    link.symlink_to(target)
    repo.configure(scratch_globs=[".scratch/build"])
    repo.branch("feat")
    lines, code = repo.run("feat", apply=True)
    assert code == 1 and (target / "f").exists() and link.is_symlink(), lines
    assert any(ln.startswith("KEEP ") and "symlink in the path" in ln for ln in lines), lines


def test_a_scratch_dir_with_a_live_process_or_live_pid_file_is_kept(repo):
    repo.configure(scratch_globs=[".scratch/build/p*"], long_jobs=[".scratch/build/p*/*.pid"])
    repo.branch("feat")
    live = make_scratch(repo, ".scratch/build/p1")
    pid = make_scratch(repo, ".scratch/build/p2", {"j.pid": b"4242\n"})
    repo.proc.add(4242, 100, "worker")
    repo.add_proc(4400, "worker", cwd=live)
    lines, code = repo.run("feat", apply=True)
    assert code == 1 and live.is_dir() and pid.is_dir(), lines
    assert any(ln.startswith(f"KEEP {live}: ") and "live process" in ln for ln in lines), lines
    assert any(ln.startswith(f"KEEP {pid}: ") and "live pid file" in ln for ln in lines), lines
    assert not (repo.wtdir / "feat").exists(), "the worktree itself still goes"


def test_a_scratch_dir_with_tracked_files_is_kept(repo):
    repo.configure(scratch_globs=["docs"])
    repo.branch("feat")
    (repo.root / "docs").mkdir()
    (repo.root / "docs" / "t.md").write_text("tracked\n")
    repo.git("add", "docs/t.md")
    repo.git("commit", "-q", "-m", "docs")
    lines, code = repo.run("feat", apply=True)
    assert code == 1 and (repo.root / "docs" / "t.md").exists(), lines
    assert any(ln.startswith("KEEP ") and "tracked" in ln for ln in lines), lines


@pytest.mark.parametrize("glob_", [".", ".claude/worktrees", ".claude", ".git", "*", "a.txt"])
def test_scratch_globs_never_take_the_repo_root_a_worktree_the_git_dir_or_the_state_dir(repo, glob_):
    repo.configure(scratch_globs=[glob_])
    repo.git("branch", "keepme", "main")
    path = repo.branch("feat")
    (repo.root / ".scratch").mkdir(exist_ok=True)
    repo.state.mkdir(exist_ok=True)
    lines, code = repo.run("feat", apply=True)
    assert (repo.root / ".git").is_dir() and (repo.root / "a.txt").exists()
    assert repo.has_ref("keepme") and repo.has_ref("feat")
    assert code == 1, lines


def test_scratch_matching_a_dir_and_its_child_is_handled_once(repo):
    repo.configure(scratch_globs=[".scratch/*", ".scratch/*/*"])
    repo.branch("feat")
    d = make_scratch(repo, ".scratch/a")
    lines, code = repo.run("feat", apply=True)
    assert code == 0 and not d.exists(), lines
    assert sum(1 for ln in lines if ln.startswith("REMOVED") and str(d) in ln) == 1


# --- lock and CLI ----------------------------------------------------------------

def test_main_is_busy_when_another_run_holds_the_lock(repo, capsys):
    path = repo.branch("feat")
    ctx = {"cfg": repo.cfg, "budget_s": 160, "repo_root": repo.root, "state_dir": repo.state}
    with statefile.locked(repo.state / "post-merge.json", nonblocking=True):
        code = cleanup.main(["--branch", "feat", "--apply"], ctx)
    assert code == 1 and "busy" in capsys.readouterr().out
    assert path.is_dir() and not any(a[:2] == ["worktree", "remove"] for a in repo.argv())


def test_main_applies_with_apply_and_only_reports_without_it(repo, capsys):
    path = repo.branch("feat")
    ctx = {"cfg": repo.cfg, "budget_s": 160, "repo_root": repo.root, "state_dir": repo.state}
    assert cleanup.main(["--branch", "feat"], ctx) == 1
    out = capsys.readouterr().out
    assert f"WOULD REMOVE {path} " in out and path.is_dir() and not (repo.state / "post-merge.json").exists()
    assert cleanup.main(["--branch", "feat", "--apply"], ctx) == 0
    assert f"REMOVED {path} " in capsys.readouterr().out and not path.exists()


def test_main_passes_plan_and_key(repo, capsys):
    repo.configure(scratch_globs=[".scratch/build/p{key}"])
    repo.branch("feat")
    mine = make_scratch(repo, ".scratch/build/p7")
    ctx = {"cfg": repo.cfg, "budget_s": 160, "repo_root": repo.root, "state_dir": repo.state}
    assert cleanup.main(["--branch=feat", "--apply", "--plan", "p", "--key=7"], ctx) == 0
    assert not mine.exists()


@pytest.mark.parametrize("argv", [[], ["--apply"], ["--branch"], ["--branch", "x", "--bogus"],
                                  ["--branch", "x", "--plan"], ["--branch", "x", "--key", ""],
                                  ["--branch", "x", "--key="], ["--branch", "x", "--plan", ""]])
def test_main_usage_errors_are_64(repo, capsys, argv):
    ctx = {"cfg": repo.cfg, "budget_s": 160, "repo_root": repo.root, "state_dir": repo.state}
    assert cleanup.main(argv, ctx) == 64
    assert "usage" in capsys.readouterr().err
    assert not any(a[:2] == ["worktree", "remove"] for a in repo.argv())


def test_the_cli_runs_cleanup_end_to_end(repo, capsys):
    path = repo.branch("feat")
    code = cli.main(["--config", str(repo.toml), "cleanup", "--branch", "feat", "--apply"])
    assert code == 0 and not path.exists()


def test_the_remote_is_a_local_directory_and_nothing_else_is_fetched(repo):
    repo.branch("feat")
    repo.run("feat", apply=True)
    for argv in repo.argv():
        if argv[0] in ("fetch", "push"):
            assert argv[1:][argv[0] == "fetch"] == "origin"  # fetch is `fetch --prune origin`
    assert repo.git("remote", "get-url", "origin").strip().startswith(str(repo.tmp))


# --- fix wave B -------------------------------------------------------------------

def test_a_user_file_named_manifest_is_kept_not_overwritten_or_lost(repo):
    path = repo.branch("feat")
    mine = path / "MANIFEST"
    mine.write_bytes(b"my own notes, not the archive index\n")
    lines = run_keep(repo, "feat", "archive conflict")
    assert mine.read_bytes() == b"my own notes, not the archive index\n"
    assert not (repo.archive("feat") / "MANIFEST").exists(), "nothing was archived"
    assert not any(ln.startswith("ARCHIVED") for ln in lines), lines


def test_an_unknown_the_integration_and_an_unmerged_branch_do_not_use_up_the_counter(repo):
    repo.branch("feat", merge=False)
    repo.set_reports(["a"])
    for name in ("no-such-branch", "main", "feat"):
        lines, code = repo.run(name, apply=None)
        assert code == 1, (name, lines)
        assert repo.reports() == ["a"], (name, lines)


def test_a_merged_branch_with_nothing_to_remove_still_counts_once(repo):
    repo.branch("feat", ledger=False)
    repo.git("worktree", "remove", str(repo.wtdir / "feat"))
    repo.set_reports(["a"])
    repo.run("feat", apply=None)
    assert repo.reports() == ["a", "feat"]


def test_a_plan_or_key_with_glob_characters_does_not_widen_the_scratch_globs(repo):
    repo.configure(scratch_globs=[".scratch/build/p{key}", ".superpowers/sdd/{plan}/*scratch*"])
    repo.branch("feat")
    pa = make_scratch(repo, ".scratch/build/pA")
    pb = make_scratch(repo, ".scratch/build/pB")
    sa = make_scratch(repo, ".superpowers/sdd/planA/the-scratch-dir")
    sb = make_scratch(repo, ".superpowers/sdd/planB/the-scratch-dir")
    for plan, key in (("*", "*"), ("plan[AB]", "[AB]"), ("plan?", "?"), ("**", "**")):
        lines, code = repo.run("feat", apply=True, plan=plan, key=key)
        rel = [ln.replace(str(repo.tmp), "") for ln in lines if ln.startswith(("WOULD REMOVE", "REMOVED"))]  # the tmp root may itself sit under .scratch
        assert not any("scratch" in ln or "build" in ln for ln in rel), lines
        for d in (pa, pb, sa, sb):
            assert d.is_dir(), (plan, key, lines)


def test_a_literal_name_with_glob_characters_still_matches_itself(repo):
    repo.configure(scratch_globs=[".scratch/build/p{key}"])
    path = repo.branch("feat")
    star = make_scratch(repo, ".scratch/build/p[1]*")
    other = make_scratch(repo, ".scratch/build/p1x")
    lines, code = repo.run("feat", apply=True, key="[1]*")
    assert code == 0, lines
    assert not star.exists() and other.is_dir() and not path.exists()


def test_a_branch_named_with_a_leading_plus_is_never_pushed_forced(repo):
    repo.configure(push_unbacked=True)
    path = repo.branch("+x", push=False)
    tip = repo.sha("refs/heads/+x")
    repo.git("branch", "x", "main")  # a local `x` that a forced `+x` refspec would push over the remote one
    other = repo.tmp / "other"
    repo.git("clone", "-q", str(repo.remote), str(other), cwd=repo.tmp)
    repo.git("checkout", "-q", "-b", "x", "origin/main", cwd=other)
    (other / "remote-only.txt").write_text("only on the remote\n")
    repo.git("add", "remote-only.txt", cwd=other)
    repo.git("commit", "-q", "-m", "remote only", cwd=other)
    repo.git("push", "-q", "origin", "x", cwd=other)
    remote_x = repo.git("rev-parse", "refs/heads/x", cwd=repo.remote).strip()
    lines, code = repo.run("+x", apply=True)
    assert code == 0 and not path.exists(), lines
    assert repo.git("rev-parse", "refs/heads/x", cwd=repo.remote).strip() == remote_x, "x was forced"
    assert repo.git("rev-parse", "refs/heads/+x", cwd=repo.remote).strip() == tip
    pushes = [a for a in repo.argv() if a[0] == "push"]
    assert pushes == [["push", "origin", "refs/heads/+x:refs/heads/+x"]]


def test_the_fetch_prunes_so_a_branch_deleted_on_the_remote_is_not_counted_as_backed_up(repo):
    path = repo.branch("feat", push=False)
    repo.git("push", "-q", "origin", "feat")
    repo.git("-C", str(repo.remote), "update-ref", "-d", "refs/heads/feat", cwd=repo.tmp)
    assert repo.git("rev-parse", "--verify", "refs/remotes/origin/feat").strip(), "the stale ref is there"
    lines = run_keep(repo, "feat", "not on origin")
    fetch = next(a for a in repo.argv() if a[0] == "fetch")
    assert fetch == ["fetch", "--prune", "origin"]


def test_report_only_fetch_deletes_no_remote_tracking_ref_yet_a_stale_one_is_not_a_backup(repo):
    repo.branch("feat", push=False)
    repo.git("push", "-q", "origin", "feat")
    repo.git("-C", str(repo.remote), "update-ref", "-d", "refs/heads/feat", cwd=repo.tmp)
    assert repo.git("rev-parse", "--verify", "refs/remotes/origin/feat").strip(), "the stale ref is there"
    lines = run_keep(repo, "feat", "not on origin", apply=False)
    fetch = next(a for a in repo.argv() if a[0] == "fetch")
    assert "--prune" not in fetch and fetch == ["fetch", "origin"]
    assert repo.git("rev-parse", "--verify", "refs/remotes/origin/feat").strip(), "report mode deleted a remote-tracking ref"


def test_the_result_says_when_the_budget_ended_the_run_and_only_then(repo):
    clock = FakeClock()
    repo.mp.setattr(cleanup, "clock", clock)
    repo.branch("feat")
    lines, _ = repo.run_with_budget("feat", 1000)
    assert lines.out_of_budget is False
    repo.branch("feat2")
    spy_git(repo, clock, per_call=20.0)
    lines, code = repo.run_with_budget("feat2", 30)
    assert code == 1 and lines.out_of_budget is True, lines
    lines, _ = repo.run("main", apply=None)  # an ordinary KEEP is not a budget stop
    assert lines.out_of_budget is False


def test_cleanup_without_apply_changes_nothing(repo, capsys):
    path = repo.branch("feat")
    before = repo.snapshot(path)
    code = cli.main(["--config", str(repo.toml), "cleanup", "--branch", "feat"])
    out = capsys.readouterr().out
    assert code == 1 and path.is_dir() and repo.snapshot(path) == before
    assert "WOULD REMOVE" in out
    assert not (repo.state / "archive").exists()


def test_post_merge_default_never_applies_even_past_the_count(repo):
    path = repo.branch("feat")
    repo.set_reports([f"b{i}" for i in range(5)])
    lines, code = repo.run("feat", apply=None)
    assert code == 1 and path.is_dir()


def test_safety_apply_cleanup_applies_from_the_command_line(repo, capsys):
    cfg = repo.configure()
    cfg["safety"]["apply"] = {"cleanup": True}
    path = repo.branch("feat")
    code = cleanup.main(["--branch", "feat"], {"cfg": cfg, "state_dir": repo.state})
    assert code == 0 and not path.exists(), capsys.readouterr().out


def test_a_live_pid_file_blocks_with_the_supespec_config_too(repo):
    """The new config path must not move the project root: check 6 globs from the main checkout."""
    path = repo.branch("feat")
    toml = repo.root / ".supespec" / "orchkit.toml"
    toml.parent.mkdir()
    toml.write_text(f"[project]\nintegration_branch = \"main\"\nstate_dir = {toml_value(str(repo.state))}\n"
                    f"[sweep]\nlong_jobs = {toml_value(['.claude/worktrees/*/.superpowers/sdd/*/logs/*.pid'])}\n")
    repo.cfg = config.load(toml)
    logs = path / ".superpowers" / "sdd" / "plan" / "logs"
    logs.mkdir(parents=True)
    (logs / "job.pid").write_text("4242\n")
    repo.proc.add(4242, 100, "worker")
    run_keep(repo, "feat", "live pid file")


def test_legacy_auto_apply_never_applies_from_the_command_line(repo, capsys):
    """Report-only is the CLI default: the legacy `cleanup.auto_apply` only gates the counted post-merge apply."""
    cfg = repo.configure(auto_apply=True)  # a legacy .orchkit.toml
    assert config.apply_enabled(cfg, "cleanup") is True  # the post-merge path still sees it
    path = repo.branch("feat")
    ctx = {"cfg": cfg, "budget_s": 160, "repo_root": repo.root, "state_dir": repo.state}
    code = cleanup.main(["--branch", "feat"], ctx)
    out = capsys.readouterr().out
    assert code == 1 and path.is_dir() and "WOULD REMOVE" in out, out
    assert cleanup.main(["--branch", "feat", "--apply"], ctx) == 0 and not path.exists()


def test_legacy_auto_apply_still_applies_after_the_count_on_the_post_merge_path(repo):
    repo.configure(auto_apply=True)
    path = repo.branch("feat")
    repo.set_reports([f"b{i}" for i in range(5)])
    lines, code = repo.run("feat", apply=None)
    assert code == 0 and not path.exists(), lines
