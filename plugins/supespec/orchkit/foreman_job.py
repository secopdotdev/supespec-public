"""One plan job: the worktree a foreman session works in and the prompt it is given (`templates/plan-job.md`).

Rows are data. Only a plan's ID and file path reach a command or the prompt, both checked, and every command is an
argument list. A row's title reaches neither, so the branch is named from the plan file and a retitle keeps it.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from orchkit import OK, config, progress_index as pi, roots, statemd

GIT_TIMEOUT_S = 120
_PLAN_PATH = re.compile(r"[A-Za-z0-9_.][A-Za-z0-9._/-]*\.md")
_BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*")
_DATE_PREFIX = re.compile(r"^\d{4}-\d{2}-\d{2}-")
_SLOT = re.compile(r"\{([A-Z_]+)\}")


class JobError(RuntimeError):
    pass


def _slug(text: str, fallback: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40].rstrip("-") or fallback


def _git(repo: Path, *args: str) -> str:
    try:
        done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                              timeout=GIT_TIMEOUT_S, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise JobError(f"git {args[0]} in {repo}: {exc}") from exc
    if done.returncode != 0:
        raise JobError(f"git {args[0]} in {repo}: {' '.join(done.stderr.split())}")
    return done.stdout


def _checked(row: pi.Row) -> None:
    if not pi._PLAN_ID.fullmatch(row.id):
        raise JobError(f"not a plan ID: {row.id!r}")
    if not _PLAN_PATH.fullmatch(row.path) or ".." in row.path.split("/"):
        raise JobError(f"{row.id}: unusable plan path {row.path!r}")


def _worktree(repo: Path, path: Path, branch: str, base: str) -> Path:
    """The worktree of `branch`, made at `path` when none is there. An existing branch keeps its commits."""
    listed = None
    for line in _git(repo, "worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "):
            listed = Path(line[len("worktree "):])
        elif line == f"branch refs/heads/{branch}" and listed.is_dir():
            if listed.resolve() == repo.resolve():
                raise JobError(f"{branch} is checked out in {repo} itself")
            return listed
    if _git(repo, "for-each-ref", f"refs/heads/{branch}").strip():
        # --force: the branch may still be registered to a worktree folder that is gone
        _git(repo, "worktree", "add", "--force", str(path), branch)
    else:
        _git(repo, "worktree", "add", "--no-track", str(path), "-b", branch, base)
    return path


def _workspace(cwd: Path, plan: str) -> Path:
    workspace = cwd / ".superpowers" / "sdd" / Path(plan).stem
    if not workspace.resolve().is_relative_to(cwd.resolve()):
        raise JobError(f"{workspace} leads outside the worktree")
    workspace.mkdir(parents=True, exist_ok=True)
    ignore = workspace.parent / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8")
    ledger = workspace / "ledger.md"
    if not (workspace / "STATE.md").exists():
        if statemd.main(["init", str(workspace), "--plan", plan, "--ledger", str(ledger)], {}) != OK:
            raise JobError(f"no state file in {workspace}")
    return workspace


def _fill(values: dict[str, str], name: str = "plan-job.md", mode: str = "each") -> str:
    """The template with each `{NAME}` replaced once; a value is never read again for names. A block between
    `<!-- each -->` or `<!-- batch -->` and its closing line stays only in that land mode."""
    template = (roots.package_root() / "templates" / name).read_text(encoding="utf-8")
    if (names := set(_SLOT.findall(template))) != set(values):
        raise JobError(f"{name} names {sorted(names)}, not {sorted(values)}")
    for slot, value in values.items():
        if not value or (slot not in ("PLANS", "CLAIMS") and not value.isprintable()):
            raise JobError(f"unusable value for {slot}: {value!r}")
    other = "batch" if mode == "each" else "each"
    template = re.sub(rf"<!-- {other} -->\n.*?<!-- /{other} -->\n", "", template, flags=re.S)
    template = re.sub(rf"<!-- /?{mode} -->\n", "", template)
    return _SLOT.sub(lambda found: values[found[1]], template)


def job_name(project, row: pi.Row) -> str:
    """The session name of the job whose first plan is `row`."""
    return f"{_slug(Path(project.path).name, 'project')}-{row.id}"


def _claim(row: pi.Row) -> str:
    if row.id == "S":  # several sessions share it, so `progress doing` takes it one task at a time
        return "`orchkit progress doing S.<n>` for each open task before you start it"
    return f"`orchkit progress doing {row.id}`"


def prepare(project, rows: list[pi.Row], kept: dict | None = None) -> tuple[str, Path, Path, Path]:
    """(name, cwd, workspace, brief) for one session on `rows`, plans of `project`; the first one names it. `kept`, an
    earlier run record of these plans, keeps its name, and its worktree while that exists: the plan that named them may
    have landed."""
    if not rows:
        raise JobError("no plan to prepare")
    for row in rows:
        _checked(row)
    repo, first = Path(project.path), rows[0]
    base = _fetch_base(repo)
    name = kept["name"] if kept else job_name(project, first)
    if kept and name != job_name(project, first) and Path(kept["cwd"]).is_dir():
        cwd, workspace = Path(kept["cwd"]), Path(kept["workspace"])
        branch = _git(cwd, "rev-parse", "--abbrev-ref", "HEAD").strip()
        workspace.mkdir(parents=True, exist_ok=True)
    else:
        branch = f"plan/{first.id}-{_slug(_DATE_PREFIX.sub('', Path(first.path).stem), 'plan')}"
        cwd = _worktree(repo, repo / ".claude" / "worktrees" / f"plan-{first.id}", branch, base)
        workspace = _workspace(cwd, first.path)
    brief = _brief(project, rows, name, cwd, branch, base, workspace)
    return name, cwd, workspace, brief


def continuation_name(project, row: pi.Row) -> str:
    """Never `job_name`: a restart under this name stays in the same worktree and makes no branch."""
    return f"{job_name(project, row)}-cont"


def linked_branch(repo: Path, tree: Path) -> str | None:
    """The branch checked out in `tree` when it is a linked worktree of `repo`, else None: never for the repository's
    main checkout, which git lists first, and not for a detached head."""
    if not tree.is_dir():
        return None
    listed, number = None, 0
    for line in _git(repo, "worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "):
            listed, number = Path(line[len("worktree "):]), number + 1
        elif number > 1 and line.startswith("branch refs/heads/") and listed.resolve() == tree.resolve():
            return line[len("branch refs/heads/"):]
    return None


def prepare_continuation(project, row: pi.Row, tree: Path) -> tuple[str, Path, Path, Path]:
    """`prepare` for a plan another session left: in that session's worktree, on the branch checked out there."""
    _checked(row)
    base = _fetch_base(Path(project.path))
    branch = linked_branch(Path(project.path), tree)
    if branch is None:
        raise JobError(f"{tree} is no longer a linked worktree of {project.path} on a branch")
    name, workspace = continuation_name(project, row), _workspace(tree, row.path)
    return name, tree, workspace, _brief(project, [row], name, tree, branch, base, workspace)


def _brief(project, rows, name: str, cwd: Path, branch: str, base: str, workspace: Path) -> Path:
    brief = workspace / "brief.md"
    brief.write_text(_fill({
        "PLANS": "\n".join(f"- {row.id}: {row.path}" for row in rows),
        "CLAIMS": ", ".join(map(_claim, rows)),
        "NAME": name, "WORKTREE": str(cwd), "BRANCH": branch, "BASE": base, "WORKSPACE": str(workspace),
        "STATE_PATH": str(workspace / "STATE.md"), "LEDGER_PATH": str(workspace / "ledger.md"),
        "ROUTE": str(roots.package_root().parent / "routing" / "resolve-route"),
        **_report_paths(),
    }, mode="batch" if project.land == "batch" and all(row.id != "S" for row in rows) else "each"), encoding="utf-8")
    return brief


def prepare_triage(project, run: dict, rows: list[pi.Row]) -> tuple[Path, Path, Path]:
    """(cwd, workspace, brief) for the one look at the held plans `rows` of `run`: in its worktree, made again when it
    is gone, with a workspace of its own."""
    for row in rows:
        _checked(row)
    repo, first = Path(project.path), rows[0]
    base = _fetch_base(repo)
    cwd = Path(run["cwd"])
    if cwd.is_dir():
        branch = _git(cwd, "rev-parse", "--abbrev-ref", "HEAD").strip()
    else:
        branch = f"plan/{first.id}-{_slug(_DATE_PREFIX.sub('', Path(first.path).stem), 'plan')}"
        cwd = _worktree(repo, repo / ".claude" / "worktrees" / f"plan-{first.id}", branch, base)
    workspace = cwd / ".superpowers" / "sdd" / f"triage-{first.id}"
    if not workspace.resolve().is_relative_to(cwd.resolve()):
        raise JobError(f"{workspace} leads outside the worktree")
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace.parent / ".gitignore").write_text("*\n", encoding="utf-8")
    brief = workspace / "brief.md"
    brief.write_text(_fill({
        "PLANS": "\n".join(f"- {row.id}: {row.path}" for row in rows),
        "NAME": f"{run['name']}-triage", "WORKTREE": str(cwd), "BRANCH": branch, "BASE": base,
        "WORKSPACE": str(workspace), **_report_paths(),
    }, "triage.md"), encoding="utf-8")
    return cwd, workspace, brief


def prepare_ready(project, name: str, n: int, plans: list[tuple[pi.Row, str]]) -> tuple[Path, Path, Path]:
    """(cwd, workspace, brief) for ready job `n` on `plans` (row, what it lacks), in a worktree of its own. The branch
    names no plan, so pushing it claims none."""
    for row, _missing in plans:
        _checked(row)
    repo = Path(project.path)
    base = _fetch_base(repo)
    branch = f"ready/{n}"
    cwd = _worktree(repo, repo / ".claude" / "worktrees" / f"ready-{n}", branch, base)
    workspace = cwd / ".superpowers" / "sdd" / "ready"
    if not workspace.resolve().is_relative_to(cwd.resolve()):
        raise JobError(f"{workspace} leads outside the worktree")
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace.parent / ".gitignore").write_text("*\n", encoding="utf-8")
    brief = workspace / "brief.md"
    brief.write_text(_fill({
        "PLANS": "\n".join(f"- {row.id}: {row.path} (missing: {missing})" for row, missing in plans),
        "NAME": name, "WORKTREE": str(cwd), "BRANCH": branch, "BASE": base,
        "INTEGRATION": base.removeprefix("origin/"), "WORKSPACE": str(workspace), **_report_paths(),
    }, "ready.md"), encoding="utf-8")
    return cwd, workspace, brief


def _report_paths() -> dict[str, str]:
    root = roots.package_root().parent
    return {"REPORT_TEMPLATE": str(root / "templates" / "report-orchestrate.md"),
            "VALIDATE": str(root / "scripts" / "validate-report")}


def _fetch_base(repo: Path) -> str:
    """Fetch, and name the integration branch a session's worktree is cut from."""
    try:
        integration = config.load(start=repo)["project"]["integration_branch"]
    except config.ConfigError as exc:
        raise JobError(f"{repo}: {exc}") from exc
    if not _BRANCH.fullmatch(integration):
        raise JobError(f"{repo}: unusable integration_branch {integration!r}")
    _git(repo, "fetch", "origin")
    return f"origin/{integration}"


def prepare_landing(project, name: str, n: int, plans: dict[str, dict]) -> tuple[Path, Path, Path]:
    """(cwd, workspace, brief) for landing attempt `n` of `plans` ({ID: ready record}), on a branch of its own."""
    repo = Path(project.path)
    base = _fetch_base(repo)
    branch = f"land/batch-{n}"
    cwd = _worktree(repo, repo / ".claude" / "worktrees" / f"land-batch-{n}", branch, base)
    workspace = cwd / ".superpowers" / "sdd" / "land-batch"
    if not workspace.resolve().is_relative_to(cwd.resolve()):
        raise JobError(f"{workspace} leads outside the worktree")
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace.parent / ".gitignore").write_text("*\n", encoding="utf-8")
    brief = workspace / "brief.md"
    brief.write_text(_fill({
        "PLANS": "\n".join(f"- {ident}: no branch, already built; its `land` tasks are in {r['path']}" if "path" in r
                           else f"- {ident}: branch {r['branch']} at {r['sha']}" for ident, r in plans.items()),
        "NAME": name, "WORKTREE": str(cwd), "BRANCH": branch, "BASE": base, "WORKSPACE": str(workspace),
        **_report_paths(),
    }, "land-batch.md"), encoding="utf-8")
    return cwd, workspace, brief
