"""Health Check, Static (BU-05) checks for the Supespec Agent Bundle (spec 011).

`doctor static` is a gate the operator and the release gate run. Its worst
failure is a pass on drift, so most of this file is wrong inputs that must fail
and name the check and the seat that caught them. Five named checks are covered:
route-targets-exist, map-policy, global-shadow, env-override, version-bumped.

Every run points HOME at a temp directory, so the real `~/.claude` is never
read, and removes the three env-override variables from the inherited
environment. Fixture plugins carry a stub `routing/resolve-route` that prints a
map chosen by the test; the real resolver is used for the shipped map and for
project-override cases. Nothing here skips.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugins" / "supespec"
DOCTOR = PLUGIN / "scripts" / "doctor"
SHIPPED_MAP = json.loads((PLUGIN / "routing" / "default-map.json").read_text())

ENV_VARS = ("CLAUDE_CODE_SUBAGENT_MODEL", "CLAUDE_CODE_SUBAGENT_MODEL_FORCE", "CLAUDE_CODE_EFFORT_LEVEL")
OVERRIDES = ("CLAUDE_CODE_SUBAGENT_MODEL_FORCE", "CLAUDE_CODE_EFFORT_LEVEL")  # override every pinned dispatch: the env-override gate FAILs
BRIEF = "Reply with the word ok. Do nothing else."


# ---------------------------------------------------------------- harness


def run_doctor(args, home, cwd=None, env_extra=None, plugin_root=None, project=None):
    """Run `doctor` under `python3 -I` with HOME at `home`; return the CompletedProcess."""
    env = {k: v for k, v in os.environ.items() if k not in ENV_VARS and k != "CLAUDE_CONFIG_DIR"}
    env["HOME"] = str(home)
    env.update(env_extra or {})
    cmd = [sys.executable, "-I", str(DOCTOR)]
    cmd += list(args)
    if plugin_root is not None:
        cmd += ["--plugin-root", str(plugin_root)]
    if project is not None:
        cmd += ["--project", str(project)]
    return subprocess.run(cmd, capture_output=True, text=True, cwd=str(cwd or home), env=env, timeout=120)


def lines(proc):
    return (proc.stdout + proc.stderr).splitlines()


def find(proc, level, check):
    return [ln for ln in lines(proc) if ln.startswith(f"{level} {check}")]


def agent_text(name, fm_name=None):
    return f"---\nname: {fm_name or name}\ndescription: test agent\nmodel: sonnet\n---\nbody\n"


def make_plugin(base: Path, map_obj=None, map_text=None, agents=None, version="0.2.0"):
    """A fixture plugin: stub resolver printing the map, agent files, plugin.json."""
    plugin = base / "plugin"
    if plugin.exists():
        shutil.rmtree(plugin)
    (plugin / "routing").mkdir(parents=True)
    (plugin / "agents").mkdir()
    (plugin / ".claude-plugin").mkdir()
    text = map_text if map_text is not None else json.dumps(SHIPPED_MAP if map_obj is None else map_obj)
    (plugin / "routing" / "map.json").write_text(text)
    resolver = plugin / "routing" / "resolve-route"
    resolver.write_text('#!/usr/bin/env bash\n[ "$1" = map ] || exit 2\ncat "$(dirname "$0")/map.json"\n')
    resolver.chmod(resolver.stat().st_mode | stat.S_IXUSR)
    names = agents if agents is not None else [k.split(":", 1)[1] for k in SHIPPED_MAP["agents"]]
    for n in names:
        (plugin / "agents" / f"{n}.md").write_text(agent_text(n))
    (plugin / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": "fixture", "version": version}))
    write_ledger(plugin)
    return plugin


def sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()


def figures_hash(doc):
    """The figures_sha256 the doctor writes: the hash over every recorded token figure, written out here independently of the doctor."""
    figures = {
        "brief_tokens": doc["brief_tokens"], "claude_md_tokens": doc["claude_md_tokens"]["tokens"],
        "listing_tokens": doc["listing"]["tokens"], "listing_bytes": doc["listing"]["bytes"],
        "roles": {n: [r["first_request_tokens"], r["preamble_tokens"]] for n, r in sorted(doc["roles"].items())},
    }
    return hashlib.sha256(json.dumps(figures, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def write_ledger(plugin, mutate=None):
    """A ledger that matches the fixture plugin's agent files (the listing text is written out here by hand: one line per file, no tools)."""
    names = sorted(p.stem for p in (plugin / "agents").glob("*.md"))
    text = "".join(f"- supespec:{n}: test agent (Tools: *)\n" for n in names)
    doc = {
        "schema": 3, "brief": BRIEF, "brief_tokens": 16,
        "context": {"cwd_chars": 10, "plugin_root_chars": 10, "config_dir_kind": "home", "claude_md_sha256": []},
        "listing": {"text_sha256": sha(text), "bytes": len(text.encode()), "lines": len(names), "tokens": 100},
        "claude_md_tokens": {"tokens": 0},
        "roles": {n: {"file_sha256": sha((plugin / "agents" / f"{n}.md").read_bytes()), "omit_claude_md": False,
                      "first_request_tokens": 4016, "preamble_tokens": 4000} for n in names},
    }
    doc["figures_sha256"] = figures_hash(doc)  # signed before `mutate`, so a mutation of a figure is a hand edit
    if mutate:
        mutate(doc)
    (plugin / "reference").mkdir(exist_ok=True)
    (plugin / "reference" / "preamble-ledger.json").write_text(json.dumps(doc))
    return doc


def mutated(fn):
    m = copy.deepcopy(SHIPPED_MAP)
    fn(m)
    return m


@pytest.fixture(autouse=True)
def _git_ceiling_at_the_temp_root(tmp_path, monkeypatch):
    """Task 12: the project and plugin fixtures are built under the pytest temp root, which can sit inside this very repository;
    git must never find a repository above that root (precedent: tests/test_doctor_runtime.py, tests/orchkit/conftest.py).
    run_doctor and the git helpers copy os.environ, so the variable reaches every child."""
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "home"
    h.mkdir()
    return h


@pytest.fixture
def work(tmp_path):
    w = tmp_path / "work"
    w.mkdir()
    return w


def static(home, work, map_obj=None, args=(), map_text=None, agents=None, env_extra=None):
    plugin = make_plugin(work, map_obj=map_obj, map_text=map_text, agents=agents)
    return run_doctor(["static", *args], home, cwd=work, env_extra=env_extra, plugin_root=plugin, project=work)


# ---------------------------------------------------------------- shipped map


def test_shipped_map_passes_every_check_with_exit_zero(home, work):
    proc = run_doctor(["static"], home, cwd=work, project=work)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert find(proc, "PASS", "map-policy")
    assert find(proc, "PASS", "route-targets-exist")
    assert find(proc, "PASS", "global-shadow")
    assert find(proc, "PASS", "env-override")
    assert not [ln for ln in lines(proc) if ln.startswith("FAIL")]


def test_shipped_map_passes_strict_when_nothing_warns(home, work):
    proc = run_doctor(["static", "--strict", "--ci"], home, cwd=work, project=work)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_bare_doctor_runs_static(home, work):
    proc = run_doctor([], home, cwd=work, project=work)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert find(proc, "PASS", "map-policy")


def test_every_shipped_seat_is_checked_and_named_in_the_summary(home, work):
    proc = run_doctor(["static"], home, cwd=work, project=work)
    out = proc.stdout
    assert "map-policy" in out and "seats" in out


# ---------------------------------------------------------------- empty / broken map


@pytest.mark.parametrize(
    "text",
    ["", "   \n", "{}", '{"schema": 2}', "not json", "[]", '{"schema": 1}'],
    ids=["empty", "blank", "empty-object", "schema2-bare", "not-json", "array", "schema1"],
)
def test_empty_or_broken_map_fails(home, work, text):
    proc = static(home, work, map_text=text)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert find(proc, "FAIL", "map-policy")


def test_unreadable_resolver_fails_not_crashes(home, work):
    plugin = make_plugin(work)
    (plugin / "routing" / "resolve-route").write_text("#!/usr/bin/env bash\necho boom >&2\nexit 2\n")
    proc = run_doctor(["static"], home, cwd=work, plugin_root=plugin, project=work)
    assert proc.returncode == 1
    assert find(proc, "FAIL", "map-policy")
    assert "boom" in proc.stdout + proc.stderr
    assert "Traceback" not in proc.stderr


def test_missing_resolver_is_an_environment_error_exit_two(home, work):
    plugin = make_plugin(work)
    (plugin / "routing" / "resolve-route").unlink()
    proc = run_doctor(["static"], home, cwd=work, plugin_root=plugin, project=work)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert find(proc, "ERROR", "map-policy")
    assert find(proc, "ERROR", "route-targets-exist")
    assert not find(proc, "FAIL", "map-policy")
    assert "Traceback" not in proc.stderr


def test_missing_bash_is_an_environment_error_exit_two(home, work, tmp_path):
    plugin = make_plugin(work)
    empty = tmp_path / "emptybin"
    empty.mkdir()
    proc = run_doctor(["static"], home, cwd=work, env_extra={"PATH": str(empty)}, plugin_root=plugin, project=work)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert any("bash" in ln for ln in find(proc, "ERROR", "map-policy"))


def test_a_resolver_that_rejects_the_map_is_exit_one_not_two(home, work):
    plugin = make_plugin(work)
    (plugin / "routing" / "resolve-route").write_text("#!/usr/bin/env bash\necho bad map >&2\nexit 2\n")
    proc = run_doctor(["static"], home, cwd=work, plugin_root=plugin, project=work)
    assert proc.returncode == 1
    assert find(proc, "FAIL", "map-policy")
    assert not find(proc, "ERROR", "map-policy")


def test_unreadable_map_also_fails_route_targets_exist(home, work):
    proc = static(home, work, map_text="")
    assert find(proc, "FAIL", "route-targets-exist")


# ---------------------------------------------------------------- map-policy: seeded violations


def _set(path, **kw):
    def fn(m):
        node = m
        for part in path:
            node = node[part]
        node.update(kw)

    return fn


# the shipped T1 start is Sonnet, so the T1 start cases seed Haiku themselves
HAIKU_VIOLATIONS = {
    "t1-start-high": (_set(["tiers", "T1", "start"], agent="supespec:executor-haiku", model="haiku", effort="high"), "tiers.T1.start"),
    "t1-start-xhigh": (_set(["tiers", "T1", "start"], agent="supespec:executor-haiku", model="haiku", effort="xhigh"), "tiers.T1.start"),
    "t1-start-max": (_set(["tiers", "T1", "start"], agent="supespec:executor-haiku", model="haiku", effort="max"), "tiers.T1.start"),
    "flow-plan-check-high": (_set(["flow", "plan_check"], effort="high"), "flow.plan_check"),
    "t3-round4-haiku-high": (_set(["tiers", "T3", "round4"], model="haiku", effort="high"), "tiers.T3.round4"),
    "agents-default-high": (_set(["agents", "supespec:executor-haiku"], effort="high"), "agents.supespec:executor-haiku"),
}

REVIEW_VIOLATIONS = {
    "t2-review-high": (_set(["tiers", "T2", "review"], effort="high"), "tiers.T2.review"),
    "t2-review-low": (_set(["tiers", "T2", "review"], effort="low"), "tiers.T2.review"),
    "t2-review-xhigh": (_set(["tiers", "T2", "review"], effort="xhigh"), "tiers.T2.review"),
    "t3-review-haiku": (_set(["tiers", "T3", "review"], model="haiku", effort="medium"), "tiers.T3.review"),
    "t4-review-opus": (_set(["tiers", "T4", "review"], model="opus", effort="high"), "tiers.T4.review"),
    "t1-review-wrong-agent": (_set(["tiers", "T1", "review"], agent="supespec:executor-sonnet"), "tiers.T1.review"),
    "t1-review-gate-medium": (_set(["tiers", "T1", "review_gate"], effort="medium"), "tiers.T1.review_gate"),
    "t4-review-risk-wrong-agent": (_set(["tiers", "T4", "review_risk"], agent="supespec:auditor-opus"), "tiers.T4.review_risk"),
    "t3-review-consumers3-high": (_set(["tiers", "T3", "review_consumers3"], effort="high"), "tiers.T3.review_consumers3"),
    "research-review-high": (_set(["kinds", "research", "review"], effort="high"), "kinds.research.review"),
}

OPUS_VIOLATIONS = {
    "t2-start-opus": (_set(["tiers", "T2", "start"], model="opus"), "tiers.T2.start"),
    "t3-round4-opus": (_set(["tiers", "T3", "round4"], model="opus"), "tiers.T3.round4"),
    "diagnosis-start-opus": (_set(["kinds", "diagnosis", "start"], model="opus"), "kinds.diagnosis.start"),
    "plan-check-opus": (_set(["flow", "plan_check"], model="opus"), "flow.plan_check"),
    "research-start-opus": (_set(["kinds", "research", "start"], model="opus"), "kinds.research.start"),
}


def _drop_root_cause_from_opus_seats(m):
    m["opus_seats"] = []


def _list_plan_writer_in_opus_seats(m):
    m["opus_seats"] = ["plan_writer", "root-cause"]


def _opus_seats_not_a_list(m):
    m["opus_seats"] = "root-cause"


def _opus_seats_missing(m):
    del m["opus_seats"]


OPUS_LIST_VIOLATIONS = {
    "root-cause-not-listed": (_drop_root_cause_from_opus_seats, "root-cause"),
    "plan-writer-listed": (_list_plan_writer_in_opus_seats, "plan_writer"),
    "opus-seats-not-a-list": (_opus_seats_not_a_list, "opus_seats"),
    "opus-seats-missing": (_opus_seats_missing, "opus_seats"),
}


def _limit(key, value):
    def fn(m):
        m["limits"][key] = value

    return fn


@pytest.mark.parametrize("tier", ["T1", "T2", "T3", "T4"])
@pytest.mark.parametrize("key", ["review_gate", "review_risk"])
def test_a_map_without_a_tiers_boundary_review_seat_fails(home, work, tier, key):
    m = copy.deepcopy(SHIPPED_MAP)
    del m["tiers"][tier][key]
    proc = static(home, work, map_obj=m)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert any(f"tiers.{tier}.{key}" in ln for ln in find(proc, "FAIL", "map-policy"))


def _drop_limits(m):
    del m["limits"]


LIMIT_VIOLATIONS = {
    "max-parallel-zero": (_limit("max_parallel", 0), "limits.max_parallel"),
    "max-parallel-negative": (_limit("max_parallel", -1), "limits.max_parallel"),
    "max-parallel-fraction": (_limit("max_parallel", 2.5), "limits.max_parallel"),
    "max-parallel-float-whole": (_limit("max_parallel", 5.0), "limits.max_parallel"),
    "max-parallel-string": (_limit("max_parallel", "5"), "limits.max_parallel"),
    "max-parallel-bool": (_limit("max_parallel", True), "limits.max_parallel"),
    "max-parallel-null": (_limit("max_parallel", None), "limits.max_parallel"),
    "wait-cap-zero": (_limit("wait_cap_seconds", 0), "limits.wait_cap_seconds"),
    "wait-cap-negative": (_limit("wait_cap_seconds", -110), "limits.wait_cap_seconds"),
    "wait-cap-string": (_limit("wait_cap_seconds", "110"), "limits.wait_cap_seconds"),
    "limits-missing": (_drop_limits, "limits"),
}


def _seat_is_string(m):
    m["tiers"]["T1"]["start"] = "supespec:executor-haiku"


def _seat_model_missing(m):
    del m["tiers"]["T2"]["start"]["model"]


def _seat_effort_unknown(m):
    m["tiers"]["T2"]["start"]["effort"] = "ultra"


def _no_seats(m):
    m["tiers"] = {}
    m["kinds"] = {}
    m["flow"] = {}


SHAPE_VIOLATIONS = {
    "seat-is-string": (_seat_is_string, "tiers.T1.start"),
    "seat-model-missing": (_seat_model_missing, "tiers.T2.start"),
    "seat-effort-unknown": (_seat_effort_unknown, "tiers.T2.start"),
    "no-seats-at-all": (_no_seats, "no seats"),
}

ALL_VIOLATIONS = {
    **{f"haiku/{k}": v for k, v in HAIKU_VIOLATIONS.items()},
    **{f"review/{k}": v for k, v in REVIEW_VIOLATIONS.items()},
    **{f"opus/{k}": v for k, v in OPUS_VIOLATIONS.items()},
    **{f"opus-list/{k}": v for k, v in OPUS_LIST_VIOLATIONS.items()},
    **{f"limits/{k}": v for k, v in LIMIT_VIOLATIONS.items()},
    **{f"shape/{k}": v for k, v in SHAPE_VIOLATIONS.items()},
}


@pytest.mark.parametrize("case", list(ALL_VIOLATIONS), ids=list(ALL_VIOLATIONS))
def test_seeded_map_policy_violation_fails_and_names_the_seat(home, work, case):
    fn, where = ALL_VIOLATIONS[case]
    proc = static(home, work, map_obj=mutated(fn))
    assert proc.returncode == 1, proc.stdout + proc.stderr
    fails = find(proc, "FAIL", "map-policy")
    assert fails, proc.stdout
    assert any(where in ln for ln in fails), (where, fails)


@pytest.mark.parametrize(
    "case,rule",
    [
        ("haiku/t1-start-high", "haiku"),
        ("review/t2-review-high", "review"),
        ("opus/t2-start-opus", "opus"),
        ("limits/max-parallel-zero", "limits"),
    ],
)
def test_violation_names_its_rule(home, work, case, rule):
    fn, _ = ALL_VIOLATIONS[case]
    proc = static(home, work, map_obj=mutated(fn))
    assert any(rule in ln.lower() for ln in find(proc, "FAIL", "map-policy"))


def test_each_violation_is_reported_not_just_the_first(home, work):
    def fn(m):
        m["tiers"]["T1"]["start"].update(agent="supespec:executor-haiku", model="haiku", effort="high")
        m["tiers"]["T2"]["review"]["effort"] = "high"
        m["tiers"]["T3"]["start"]["model"] = "opus"
        m["limits"]["max_parallel"] = 0

    proc = static(home, work, map_obj=mutated(fn))
    fails = " ".join(find(proc, "FAIL", "map-policy"))
    for where in ("tiers.T1.start", "tiers.T2.review", "tiers.T3.start", "limits.max_parallel"):
        assert where in fails


def test_map_policy_failure_is_a_gate_without_ci_flag(home, work):
    fn, _ = ALL_VIOLATIONS["haiku/t1-start-high"]
    assert static(home, work, map_obj=mutated(fn)).returncode == 1


# ---------------------------------------------------------------- map-policy: allowed shapes


def test_opus_is_allowed_on_the_one_opus_seat(home, work):
    m = mutated(lambda m: None)
    assert m["tiers"]["T1"]["root-cause"]["model"] == "opus"
    proc = static(home, work, map_obj=m)
    assert proc.returncode == 0, proc.stdout


def test_opus_seats_can_be_widened_and_the_list_and_source_are_printed(home, work):
    def fn(m):
        m["opus_seats"] = ["root-cause", "start"]
        m["tiers"]["T2"]["start"]["model"] = "opus"

    proc = static(home, work, map_obj=mutated(fn))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    (line,) = find(proc, "PASS", "map-policy")
    assert "opus_seats=[root-cause, start]" in line
    assert "source:" in line


def test_a_seat_added_to_opus_seats_without_using_opus_passes(home, work):
    proc = static(home, work, map_obj=mutated(lambda m: m.update(opus_seats=["root-cause", "extra"])))
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_default_opus_seats_are_printed_with_source_default(home, work):
    proc = run_doctor(["static"], home, cwd=work, project=work)
    (line,) = find(proc, "PASS", "map-policy")
    assert "opus_seats=[root-cause] (source: default)" in line


def test_override_that_widens_opus_seats_is_allowed_and_shows_source_project(home, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git_init(repo)
    write_override(repo, {"opus_seats": ["root-cause", "start"], "tiers": {"T2": {"start": {"model": "opus"}}}})
    proc = run_doctor(["static"], home, cwd=repo, project=repo)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    (line,) = find(proc, "PASS", "map-policy")
    assert "opus_seats=[root-cause, start] (source: project)" in line


def test_override_that_removes_an_opus_seat_still_fails_the_seat(home, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git_init(repo)
    write_override(repo, {"opus_seats": ["start"]})
    proc = run_doctor(["static"], home, cwd=repo, project=repo)
    assert proc.returncode == 1
    assert any("root-cause" in ln for ln in find(proc, "FAIL", "map-policy"))


def test_no_maximum_on_max_parallel(home, work):
    proc = static(home, work, map_obj=mutated(_limit("max_parallel", 1_000_000)))
    assert proc.returncode == 0, proc.stdout
    assert static(home, work, map_obj=mutated(_limit("max_parallel", 1))).returncode == 0


def test_haiku_low_and_unpinned_are_not_above_medium(home, work):
    for eff in ("low", "medium", "unpinned"):
        proc = static(home, work, map_obj=mutated(_set(["tiers", "T1", "start"], effort=eff)))
        assert proc.returncode == 0, (eff, proc.stdout)


def test_review_seat_extra_review_keys_pass_when_sonnet_high(home, work):
    assert static(home, work).returncode == 0


def test_non_review_seat_may_be_sonnet_any_effort(home, work):
    proc = static(home, work, map_obj=mutated(_set(["tiers", "T4", "start"], effort="low")))
    assert proc.returncode == 0, proc.stdout


# ---------------------------------------------------------------- map-policy through the real resolver


def git_init(path: Path):
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    subprocess.run(["git", "init", "-q"], cwd=path, check=True, env=env)
    return env


def write_override(repo: Path, obj=None, text=None):
    (repo / ".supespec").mkdir(exist_ok=True)
    (repo / ".supespec" / "routing-map.json").write_text(text if text is not None else json.dumps(obj))


def test_project_override_reaches_the_policy_check_through_resolve_route(home, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git_init(repo)
    write_override(repo, {"tiers": {"T2": {"start": {"model": "opus"}}}})
    proc = run_doctor(["static"], home, cwd=repo, project=repo)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert any("tiers.T2.start" in ln for ln in find(proc, "FAIL", "map-policy"))


def test_project_override_partial_merge_still_passes_policy(home, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git_init(repo)
    write_override(repo, {"limits": {"max_parallel": 8}})
    proc = run_doctor(["static"], home, cwd=repo, project=repo)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_empty_project_override_fails_the_gate(home, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git_init(repo)
    write_override(repo, text="")
    proc = run_doctor(["static"], home, cwd=repo, project=repo)
    assert proc.returncode == 1
    assert find(proc, "FAIL", "map-policy")


def test_schema_one_override_fails_the_gate(home, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git_init(repo)
    write_override(repo, {"schema": 1, "builtin": {}})
    proc = run_doctor(["static"], home, cwd=repo, project=repo)
    assert proc.returncode == 1
    assert find(proc, "FAIL", "map-policy")


def test_doctor_has_no_second_merge(home):
    src = DOCTOR.read_text()
    assert "default-map.json" not in src
    assert "routing-map.json" not in src


# ---------------------------------------------------------------- route-targets-exist


def ghost_map(seat_agent="supespec:ghost"):
    def fn(m):
        m["tiers"]["T2"]["start"]["agent"] = seat_agent
        m["flow"]["plan_check"]["agent"] = seat_agent

    return mutated(fn)


def test_missing_agent_file_warns_without_ci_and_exits_zero(home, work):
    proc = static(home, work, map_obj=ghost_map())
    assert proc.returncode == 0, proc.stdout
    warns = find(proc, "WARN", "route-targets-exist")
    assert any("tiers.T2.start" in ln and "supespec:ghost" in ln for ln in warns)
    assert any("flow.plan_check" in ln for ln in warns)
    assert not find(proc, "FAIL", "route-targets-exist")


def test_missing_agent_file_fails_with_ci(home, work):
    proc = static(home, work, map_obj=ghost_map(), args=["--ci"])
    assert proc.returncode == 1
    fails = find(proc, "FAIL", "route-targets-exist")
    assert any("tiers.T2.start" in ln for ln in fails)
    assert any("flow.plan_check" in ln for ln in fails)


def test_missing_agent_file_with_strict_exits_one(home, work):
    assert static(home, work, map_obj=ghost_map(), args=["--strict"]).returncode == 1


def test_deleted_agent_file_is_found(home, work):
    names = [k.split(":", 1)[1] for k in SHIPPED_MAP["agents"] if k != "supespec:lookup-haiku"]
    proc = static(home, work, agents=names, args=["--ci"])
    assert proc.returncode == 1
    assert any("flow.plan_check" in ln for ln in find(proc, "FAIL", "route-targets-exist"))


def test_no_agent_files_at_all_fails_with_ci(home, work):
    assert static(home, work, agents=[], args=["--ci"]).returncode == 1


def test_bare_agent_name_is_surfaced_not_passed_silently(home, work):
    proc = static(home, work, map_obj=ghost_map("my-agent"))
    warns = find(proc, "WARN", "route-targets-exist")
    assert any("my-agent" in ln for ln in warns)
    assert proc.returncode == 0


def test_other_plugin_agent_name_is_surfaced(home, work):
    proc = static(home, work, map_obj=ghost_map("otherplugin:thing"))
    assert any("otherplugin:thing" in ln for ln in find(proc, "WARN", "route-targets-exist"))


def test_other_plugin_agent_name_stays_a_warn_under_ci(home, work):
    proc = static(home, work, map_obj=ghost_map("otherplugin:thing"), args=["--ci"])
    assert proc.returncode == 0, proc.stdout
    assert any("otherplugin:thing" in ln for ln in find(proc, "WARN", "route-targets-exist"))


def test_bare_agent_missing_everywhere_fails_under_ci(home, work):
    proc = static(home, work, map_obj=ghost_map("my-agent"), args=["--ci"])
    assert proc.returncode == 1, proc.stdout
    fails = find(proc, "FAIL", "route-targets-exist")
    assert any("tiers.T2.start" in ln and "my-agent" in ln for ln in fails)


def put_project_agent(project: Path, name: str):
    d = project / ".claude" / "agents"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{name}.md").write_text(agent_text(name))


def test_bare_agent_found_in_the_project_agents_dir_passes_under_ci(home, work):
    put_project_agent(work, "my-agent")
    proc = static(home, work, map_obj=ghost_map("my-agent"), args=["--ci", "--strict"])
    assert proc.returncode == 0, proc.stdout
    assert find(proc, "PASS", "route-targets-exist")


def test_bare_agent_in_the_home_agents_dir_does_not_satisfy_the_check(home, work):
    put_global_agent(home, "my-agent.md")
    proc = static(home, work, map_obj=ghost_map("my-agent"), args=["--ci"])
    assert proc.returncode == 1
    assert find(proc, "FAIL", "route-targets-exist")


def test_bare_agent_is_looked_up_from_the_git_root_of_the_project(home, tmp_path):
    repo = tmp_path / "repo"
    (repo / "sub").mkdir(parents=True)
    git_init(repo)
    put_project_agent(repo, "my-agent")
    fixture = tmp_path / "fx"
    fixture.mkdir()
    plugin = make_plugin(fixture, map_obj=ghost_map("my-agent"))
    proc = run_doctor(["static", "--ci"], home, cwd=repo / "sub", plugin_root=plugin, project=repo / "sub")
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_all_shipped_seats_resolve_to_shipped_agent_files(home, work):
    proc = run_doctor(["static", "--ci"], home, cwd=work, project=work)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert find(proc, "PASS", "route-targets-exist")


# ---------------------------------------------------------------- global-shadow


def put_global_agent(home: Path, filename: str, fm_name=None):
    d = home / ".claude" / "agents"
    d.mkdir(parents=True, exist_ok=True)
    (d / filename).write_text(agent_text(Path(filename).stem, fm_name))


def test_global_agent_sharing_a_shipped_name_warns(home, work):
    put_global_agent(home, "executor-sonnet.md")
    proc = static(home, work)
    assert proc.returncode == 0, proc.stdout
    warns = find(proc, "WARN", "global-shadow")
    assert any("executor-sonnet" in ln for ln in warns)


def test_global_shadow_warn_exits_one_with_strict(home, work):
    put_global_agent(home, "executor-sonnet.md")
    assert static(home, work, args=["--strict"]).returncode == 1


def test_every_shadowing_global_agent_is_listed(home, work):
    put_global_agent(home, "executor-sonnet.md")
    put_global_agent(home, "reviewer-sonnet.md")
    warns = " ".join(find(static(home, work), "WARN", "global-shadow"))
    assert "executor-sonnet" in warns and "reviewer-sonnet" in warns


def test_global_agent_with_another_name_is_fine(home, work):
    put_global_agent(home, "my-own-agent.md")
    proc = static(home, work, args=["--strict"])
    assert proc.returncode == 0, proc.stdout
    assert find(proc, "PASS", "global-shadow")


def test_global_agent_shadowing_by_frontmatter_name_warns(home, work):
    put_global_agent(home, "renamed.md", fm_name="reviewer-sonnet")
    assert any("reviewer-sonnet" in ln for ln in find(static(home, work), "WARN", "global-shadow"))


def test_global_agent_with_broken_frontmatter_still_checked_by_filename(home, work):
    d = home / ".claude" / "agents"
    d.mkdir(parents=True)
    (d / "lookup-haiku.md").write_text("no frontmatter at all\n")
    assert any("lookup-haiku" in ln for ln in find(static(home, work), "WARN", "global-shadow"))


def test_non_markdown_global_files_are_ignored(home, work):
    d = home / ".claude" / "agents"
    d.mkdir(parents=True)
    (d / "executor-sonnet.txt").write_text("x")
    assert static(home, work, args=["--strict"]).returncode == 0


def test_no_global_agents_dir_passes(home, work):
    assert not (home / ".claude").exists()
    assert find(static(home, work), "PASS", "global-shadow")


def test_global_shadow_reads_the_home_it_is_given_not_the_real_one(home, work):
    # The real machine has global copies; an empty HOME must not see them.
    assert find(static(home, work), "PASS", "global-shadow")


def test_global_shadow_compares_with_the_fixture_plugin_agents_only(home, work):
    put_global_agent(home, "executor-sonnet.md")
    proc = static(home, work, agents=["lookup-haiku"] + [k.split(":", 1)[1] for k in SHIPPED_MAP["agents"] if k != "supespec:executor-sonnet"])
    assert find(proc, "PASS", "global-shadow")


# ---------------------------------------------------------------- env-override


@pytest.mark.parametrize("var", OVERRIDES)
def test_override_variable_set_fails_naming_the_variable_and_why(home, work, var):
    proc = static(home, work, env_extra={var: "haiku"})
    assert proc.returncode == 1, proc.stdout
    fails = find(proc, "FAIL", "env-override")
    assert len(fails) == 1 and var in fails[0] and "overrides" in fails[0]
    assert not find(proc, "WARN", "env-override") and not find(proc, "PASS", "env-override")


def test_the_default_only_subagent_model_variable_is_ignored(home, work):
    proc = static(home, work, env_extra={"CLAUDE_CODE_SUBAGENT_MODEL": "opus"}, args=["--strict"])
    assert proc.returncode == 0, proc.stdout
    assert find(proc, "PASS", "env-override") and "CLAUDE_CODE_SUBAGENT_MODEL" not in "\n".join(find(proc, "FAIL", "env-override") + find(proc, "WARN", "env-override"))


def test_force_variable_is_named_distinctly_from_plain(home, work):
    proc = static(home, work, env_extra={"CLAUDE_CODE_SUBAGENT_MODEL_FORCE": "opus"})
    fails = find(proc, "FAIL", "env-override")
    assert any("CLAUDE_CODE_SUBAGENT_MODEL_FORCE" in ln for ln in fails)


def test_empty_env_var_does_not_fail(home, work):
    proc = static(home, work, env_extra={"CLAUDE_CODE_EFFORT_LEVEL": ""}, args=["--strict"])
    assert proc.returncode == 0
    assert find(proc, "PASS", "env-override")


def test_both_overrides_are_listed_at_once(home, work):
    proc = static(home, work, env_extra={v: "x" for v in ENV_VARS})
    fails = " ".join(find(proc, "FAIL", "env-override"))
    for v in OVERRIDES:
        assert v in fails


def write_settings(home: Path, text: str):
    (home / ".claude").mkdir(exist_ok=True)
    (home / ".claude" / "settings.json").write_text(text)


@pytest.mark.parametrize("var", OVERRIDES)
def test_settings_env_block_override_fails(home, work, var):
    write_settings(home, json.dumps({"env": {var: "haiku"}}))
    proc = static(home, work)
    assert proc.returncode == 1
    fails = find(proc, "FAIL", "env-override")
    assert any(var in ln and "settings.json" in ln for ln in fails)


def test_settings_env_block_default_only_variable_is_ignored(home, work):
    write_settings(home, json.dumps({"env": {"CLAUDE_CODE_SUBAGENT_MODEL": "opus"}}))
    proc = static(home, work, args=["--strict"])
    assert proc.returncode == 0 and find(proc, "PASS", "env-override")


def test_settings_numeric_env_value_counts_as_set(home, work):
    write_settings(home, json.dumps({"env": {"CLAUDE_CODE_EFFORT_LEVEL": 3}}))
    assert find(static(home, work), "FAIL", "env-override")


def test_settings_without_the_variables_passes(home, work):
    write_settings(home, json.dumps({"env": {"OTHER": "1"}, "model": "opus"}))
    proc = static(home, work, args=["--strict"])
    assert proc.returncode == 0
    assert find(proc, "PASS", "env-override")


def test_settings_with_empty_value_does_not_fail(home, work):
    write_settings(home, json.dumps({"env": {"CLAUDE_CODE_EFFORT_LEVEL": ""}}))
    assert not find(static(home, work), "FAIL", "env-override")


@pytest.mark.parametrize("text", ["{not json", "[]", '{"env": "x"}', '{"env": []}'], ids=["bad-json", "array", "env-string", "env-array"])
def test_unreadable_settings_is_surfaced_as_a_warn(home, work, text):
    write_settings(home, text)
    proc = static(home, work)
    assert proc.returncode == 0
    assert find(proc, "WARN", "env-override")
    assert "Traceback" not in proc.stderr


def test_unreadable_settings_exits_one_with_strict(home, work):
    write_settings(home, "{not json")
    assert static(home, work, args=["--strict"]).returncode == 1


def test_settings_in_real_home_is_not_read(home, work):
    # HOME is a temp dir with no settings file: nothing to warn about.
    assert find(static(home, work), "PASS", "env-override")


# ---------------------------------------------------------------- version-bumped


def build_repo(base: Path, version="0.2.0"):
    """A git repo whose plugin sits at repo/plugin, committed once; returns (repo, plugin, env)."""
    repo = base / "repo"
    repo.mkdir()
    env = git_init(repo)
    plugin = make_plugin(repo, version=version)
    git(repo, env, "add", "-A")
    git(repo, env, "commit", "-q", "-m", "base")
    return repo, plugin, env


def git(repo, env, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True, env=env)


def set_version(plugin: Path, version: str):
    (plugin / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": "fixture", "version": version}))


def doctor_vs(home, repo, plugin, *extra):
    return run_doctor(["static", *extra], home, cwd=repo, plugin_root=plugin, project=repo)


def test_version_bumped_is_visibly_skipped_without_base(home, work):
    proc = static(home, work)
    assert proc.returncode == 0
    assert find(proc, "SKIP", "version-bumped")


def test_version_bumped_unchanged_agents_pass(home, tmp_path):
    repo, plugin, _ = build_repo(tmp_path)
    proc = doctor_vs(home, repo, plugin, "--base", "HEAD")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert find(proc, "PASS", "version-bumped")


def test_agent_edit_without_bump_fails(home, tmp_path):
    repo, plugin, _ = build_repo(tmp_path)
    (plugin / "agents" / "executor-sonnet.md").write_text(agent_text("executor-sonnet") + "more\n")
    proc = doctor_vs(home, repo, plugin, "--base", "HEAD")
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert any("0.2.0" in ln for ln in find(proc, "FAIL", "version-bumped"))


def test_agent_edit_with_bump_passes(home, tmp_path):
    repo, plugin, _ = build_repo(tmp_path)
    (plugin / "agents" / "executor-sonnet.md").write_text(agent_text("executor-sonnet") + "more\n")
    write_ledger(plugin)  # the ledger follows the edit: a release re-measures, and ledger-hashes is its own gate
    set_version(plugin, "0.2.1")
    proc = doctor_vs(home, repo, plugin, "--base", "HEAD")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert find(proc, "PASS", "version-bumped")


def test_committed_agent_edit_without_bump_fails_against_older_base(home, tmp_path):
    repo, plugin, env = build_repo(tmp_path)
    (plugin / "agents" / "executor-sonnet.md").write_text(agent_text("executor-sonnet") + "more\n")
    write_ledger(plugin)  # the ledger follows the edit: a release re-measures, and ledger-hashes is its own gate
    git(repo, env, "add", "-A")
    git(repo, env, "commit", "-q", "-m", "edit agent")
    assert doctor_vs(home, repo, plugin, "--base", "HEAD~1").returncode == 1
    assert doctor_vs(home, repo, plugin, "--base", "HEAD").returncode == 0


def test_untracked_new_agent_without_bump_fails(home, tmp_path):
    repo, plugin, _ = build_repo(tmp_path)
    (plugin / "agents" / "brand-new.md").write_text(agent_text("brand-new"))
    assert doctor_vs(home, repo, plugin, "--base", "HEAD").returncode == 1


def test_deleted_agent_without_bump_fails(home, tmp_path):
    repo, plugin, _ = build_repo(tmp_path)
    (plugin / "agents" / "executor-sonnet.md").unlink()
    assert doctor_vs(home, repo, plugin, "--base", "HEAD").returncode == 1


def test_any_change_inside_the_plugin_directory_needs_a_bump(home, tmp_path):
    # The shipped plugin is the whole directory, README included: `claude plugin update` keeps the old copy until the version moves.
    repo, plugin, _ = build_repo(tmp_path)
    (plugin / "README.md").write_text("docs\n")
    proc = doctor_vs(home, repo, plugin, "--base", "HEAD")
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert any("README.md" in ln for ln in find(proc, "FAIL", "version-bumped"))
    set_version(plugin, "0.2.1")
    assert doctor_vs(home, repo, plugin, "--base", "HEAD").returncode == 0


def test_version_lowered_is_not_a_bump(home, tmp_path):
    repo, plugin, _ = build_repo(tmp_path, version="0.2.0")
    (plugin / "agents" / "executor-sonnet.md").write_text(agent_text("executor-sonnet") + "more\n")
    set_version(plugin, "0.1.9")
    assert doctor_vs(home, repo, plugin, "--base", "HEAD").returncode == 1


def test_version_bump_compares_numbers_not_text(home, tmp_path):
    repo, plugin, _ = build_repo(tmp_path, version="0.2.9")
    (plugin / "agents" / "executor-sonnet.md").write_text(agent_text("executor-sonnet") + "more\n")
    write_ledger(plugin)  # the ledger follows the edit: a release re-measures, and ledger-hashes is its own gate
    set_version(plugin, "0.2.10")
    assert doctor_vs(home, repo, plugin, "--base", "HEAD").returncode == 0


def test_unparseable_version_fails_when_agents_changed(home, tmp_path):
    repo, plugin, _ = build_repo(tmp_path)
    (plugin / "agents" / "executor-sonnet.md").write_text(agent_text("executor-sonnet") + "more\n")
    set_version(plugin, "banana")
    assert doctor_vs(home, repo, plugin, "--base", "HEAD").returncode == 1


def test_template_edit_without_bump_fails(home, tmp_path):
    # A release that changes only a template ships nothing new unless the version moves.
    repo, plugin, env = build_repo(tmp_path)
    (plugin / "templates").mkdir()
    (plugin / "templates" / "report-implement.md").write_text("one\n")
    git(repo, env, "add", "-A")
    git(repo, env, "commit", "-q", "-m", "template")
    (plugin / "templates" / "report-implement.md").write_text("one\ntwo\n")
    proc = doctor_vs(home, repo, plugin, "--base", "HEAD")
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert any("templates/report-implement.md" in ln and "0.2.0" in ln for ln in find(proc, "FAIL", "version-bumped"))


def test_resolver_edit_without_bump_fails(home, tmp_path):
    repo, plugin, _ = build_repo(tmp_path)
    resolver = plugin / "routing" / "resolve-route"
    resolver.write_text(resolver.read_text() + "# changed\n")
    proc = doctor_vs(home, repo, plugin, "--base", "HEAD")
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert any("routing/resolve-route" in ln for ln in find(proc, "FAIL", "version-bumped"))


def test_new_untracked_template_without_bump_fails(home, tmp_path):
    repo, plugin, _ = build_repo(tmp_path)
    (plugin / "templates").mkdir()
    (plugin / "templates" / "report-new.md").write_text("new\n")
    assert doctor_vs(home, repo, plugin, "--base", "HEAD").returncode == 1


def test_template_edit_with_bump_passes(home, tmp_path):
    repo, plugin, env = build_repo(tmp_path)
    (plugin / "templates").mkdir()
    (plugin / "templates" / "report-implement.md").write_text("one\n")
    git(repo, env, "add", "-A")
    git(repo, env, "commit", "-q", "-m", "template")
    (plugin / "templates" / "report-implement.md").write_text("one\ntwo\n")
    set_version(plugin, "0.2.1")
    proc = doctor_vs(home, repo, plugin, "--base", "HEAD")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert find(proc, "PASS", "version-bumped")


def test_a_change_outside_the_plugin_directory_needs_no_bump(home, tmp_path):
    repo, plugin, _ = build_repo(tmp_path)
    (repo / "README.md").write_text("repo readme\n")
    proc = doctor_vs(home, repo, plugin, "--base", "HEAD")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert find(proc, "PASS", "version-bumped")


def test_missing_plugin_json_fails_when_agents_changed(home, tmp_path):
    repo, plugin, _ = build_repo(tmp_path)
    (plugin / "agents" / "executor-sonnet.md").write_text(agent_text("executor-sonnet") + "more\n")
    (plugin / ".claude-plugin" / "plugin.json").unlink()
    assert doctor_vs(home, repo, plugin, "--base", "HEAD").returncode == 1


def test_unknown_base_ref_is_an_environment_error_exit_two(home, tmp_path):
    repo, plugin, _ = build_repo(tmp_path)
    proc = doctor_vs(home, repo, plugin, "--base", "no-such-ref")
    assert proc.returncode == 2, proc.stdout + proc.stderr
    (line,) = find(proc, "ERROR", "version-bumped")
    assert "no-such-ref" in line
    assert not find(proc, "FAIL", "version-bumped")


def test_base_outside_a_git_repo_is_an_environment_error_exit_two(home, work):
    proc = static(home, work, args=["--base", "HEAD"])
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert find(proc, "ERROR", "version-bumped")
    assert not find(proc, "FAIL", "version-bumped")


def test_missing_git_binary_is_an_environment_error_exit_two(home, tmp_path):
    repo, plugin, _ = build_repo(tmp_path)
    bindir = tmp_path / "nogitbin"
    bindir.mkdir()
    for tool in ("bash", "env", "cat", "dirname"):
        (bindir / tool).symlink_to(shutil.which(tool))
    proc = run_doctor(["static", "--base", "HEAD"], home, cwd=repo, env_extra={"PATH": str(bindir)}, plugin_root=plugin, project=repo)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert any("git" in ln for ln in find(proc, "ERROR", "version-bumped"))
    assert "Traceback" not in proc.stderr


def test_an_environment_error_does_not_hide_the_other_checks(home, work):
    proc = static(home, work, args=["--base", "HEAD"])
    assert find(proc, "PASS", "map-policy")
    assert find(proc, "PASS", "route-targets-exist")


def test_changed_agents_without_a_bump_is_still_a_gate_failure_exit_one(home, tmp_path):
    repo, plugin, _ = build_repo(tmp_path)
    (plugin / "agents" / "executor-sonnet.md").write_text(agent_text("executor-sonnet") + "more\n")
    proc = doctor_vs(home, repo, plugin, "--base", "HEAD")
    assert proc.returncode == 1
    assert find(proc, "FAIL", "version-bumped")
    assert not find(proc, "ERROR", "version-bumped")


def test_version_bumped_is_a_gate_only_with_base(home, tmp_path):
    repo, plugin, _ = build_repo(tmp_path)
    (plugin / "agents" / "executor-sonnet.md").write_text(agent_text("executor-sonnet") + "more\n")
    write_ledger(plugin)  # the ledger follows the edit: a release re-measures, and ledger-hashes is its own gate
    assert doctor_vs(home, repo, plugin).returncode == 0  # no --base: skipped, visible


# ---------------------------------------------------------------- --strict, --ci, exit codes


def test_strict_turns_a_warn_into_exit_one_and_says_so(home, work):
    put_global_agent(home, "executor-sonnet.md")
    plain = static(home, work)
    strict = static(home, work, args=["--strict"])
    assert plain.returncode == 0 and strict.returncode == 1
    assert "strict" in (strict.stdout + strict.stderr).lower()


def test_strict_alone_on_a_clean_run_exits_zero(home, work):
    assert static(home, work, args=["--strict"]).returncode == 0


def test_a_fail_beats_everything_even_without_strict(home, work):
    put_global_agent(home, "executor-sonnet.md")
    fn, _ = ALL_VIOLATIONS["haiku/t1-start-high"]
    assert static(home, work, map_obj=mutated(fn)).returncode == 1


def test_summary_line_counts_pass_warn_fail(home, work):
    put_global_agent(home, "executor-sonnet.md")
    out = static(home, work).stdout
    last = out.strip().splitlines()[-1]
    assert "warn" in last.lower() and "fail" in last.lower() and "pass" in last.lower()


def test_unknown_option_is_a_usage_error(home, work):
    proc = run_doctor(["static", "--nope"], home, cwd=work)
    assert proc.returncode == 2


def test_unknown_subcommand_is_a_usage_error(home, work):
    proc = run_doctor(["bogus"], home, cwd=work)
    assert proc.returncode == 2


def test_base_requires_a_value(home, work):
    assert run_doctor(["static", "--base"], home, cwd=work).returncode == 2


def test_plugin_root_that_is_not_a_directory_is_a_usage_error(home, work):
    proc = run_doctor(["static"], home, cwd=work, plugin_root=work / "absent")
    assert proc.returncode == 2


def test_no_traceback_on_any_seeded_violation(home, work):
    for name, (fn, _) in ALL_VIOLATIONS.items():
        proc = static(home, work, map_obj=mutated(fn))
        assert "Traceback" not in proc.stderr, name


# ---------------------------------------------------------------- --help and structure


def test_help_declares_both_home_reads(home):
    proc = run_doctor(["--help"], home)
    assert proc.returncode == 0
    out = proc.stdout
    assert "~/.claude/agents" in out
    assert "~/.claude/settings.json" in out
    assert "global-shadow" in out and "env-override" in out
    assert "static" in out


def test_static_help_lists_the_five_checks_and_the_reads(home):
    proc = run_doctor(["static", "--help"], home)
    assert proc.returncode == 0
    out = proc.stdout
    for name in ("route-targets-exist", "map-policy", "global-shadow", "env-override", "version-bumped"):
        assert name in out
    for flag in ("--ci", "--strict", "--base"):
        assert flag in out
    assert "~/.claude/agents" in out and "~/.claude/settings.json" in out


def test_help_says_only_those_two_reads_touch_the_home_config(home):
    out = run_doctor(["--help"], home).stdout.lower()
    assert "only" in out and "diagnostic" in out


def test_doctor_source_reads_the_home_config_only_where_declared():
    src = DOCTOR.read_text()
    assert src.count('".claude"') <= 2
    assert "~/.claude/agents" in src and "~/.claude/settings.json" in src


def test_doctor_is_organised_as_subcommands_for_later_units():
    src = DOCTOR.read_text()
    assert "add_subparsers" in src
    assert "SUBCOMMANDS" in src


def load_doctor_module():
    import importlib.machinery
    import importlib.util

    loader = importlib.machinery.SourceFileLoader("doctor_under_test", str(DOCTOR))
    spec = importlib.util.spec_from_loader("doctor_under_test", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_main_is_generic_a_new_subcommand_needs_no_change_to_main(capsys):
    mod = load_doctor_module()
    seen = {}

    def add(sub):
        sub.add_argument("--live", action="store_true")

    def validate(parser, args):
        seen["validated"] = args.live

    def run(args):
        seen["ran"] = True
        return 7

    mod.SUBCOMMANDS["fake"] = (add, validate, run)
    assert mod.main(["fake", "--live"]) == 7
    assert seen == {"validated": True, "ran": True}


def test_a_new_subcommands_validate_step_can_exit_two(capsys):
    mod = load_doctor_module()
    mod.SUBCOMMANDS["fake"] = (lambda sub: None, lambda parser, args: parser.error("bad"), lambda args: 0)
    with pytest.raises(SystemExit) as exc:
        mod.main(["fake"])
    assert exc.value.code == 2


def test_main_names_no_subcommand_in_its_body():
    src = DOCTOR.read_text()
    assert 'args.command == "static"' not in src


def test_doctor_runs_under_isolated_python(home, work):
    proc = subprocess.run(
        [sys.executable, "-I", str(DOCTOR), "static"],
        capture_output=True, text=True, cwd=str(work),
        env={"PATH": os.environ["PATH"], "HOME": str(home)},
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


# ---------------------------------------------------------------- ledger-hashes (Batch 29: a stale ledger must be red without tokens)


def ledger_fails(proc):
    return find(proc, "FAIL", "ledger-hashes")


def test_ledger_hashes_passes_when_the_ledger_matches_the_files(home, work):
    proc = static(home, work)
    assert proc.returncode == 0, proc.stdout
    line = find(proc, "PASS", "ledger-hashes")[0]
    assert "all 32 agent file hashes" in line or "agent file hashes equal the ledger's" in line


def test_ledger_hashes_needs_no_claude_and_no_tokens(home, work, tmp_path):
    fake = tmp_path / "fakebin"
    fake.mkdir()
    marker = tmp_path / "claude-was-run"
    exe = fake / "claude"
    exe.write_text(f"#!/bin/sh\ntouch {marker}\nexit 1\n")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    proc = static(home, work, env_extra={"PATH": f"{fake}{os.pathsep}{os.environ['PATH']}"})
    assert find(proc, "PASS", "ledger-hashes") and not marker.exists()


def test_ledger_hashes_fails_when_the_ledger_is_missing(home, work):
    plugin = make_plugin(work)
    (plugin / "reference" / "preamble-ledger.json").unlink()
    proc = run_doctor(["static"], home, cwd=work, plugin_root=plugin, project=work)
    assert proc.returncode == 1
    assert "cannot read the preamble ledger" in ledger_fails(proc)[0]


def test_one_word_in_an_agent_body_turns_ledger_hashes_red_and_names_the_agent_and_the_fix(home, work):
    plugin = make_plugin(work)
    path = plugin / "agents" / "executor-sonnet.md"
    path.write_text(path.read_text().replace("body", "bodies"))
    proc = run_doctor(["static"], home, cwd=work, plugin_root=plugin, project=work)
    assert proc.returncode == 1
    fails = ledger_fails(proc)
    assert len(fails) == 1 and fails[0].startswith("FAIL ledger-hashes: executor-sonnet: agent file changed since it was measured")
    assert f"preamble --measure --write-ledger {plugin.resolve() / 'reference' / 'preamble-ledger.json'}" in fails[0]


def test_a_changed_description_fails_the_listing_hash(home, work):
    plugin = make_plugin(work)
    path = plugin / "agents" / "lookup-haiku.md"
    path.write_text(path.read_text().replace("test agent", "another agent"))
    fails = ledger_fails(run_doctor(["static"], home, cwd=work, plugin_root=plugin, project=work))
    assert any("listing text changed" in f for f in fails) and any("lookup-haiku" in f for f in fails)


def test_a_new_agent_file_and_a_removed_one_both_fail(home, work):
    plugin = make_plugin(work)
    (plugin / "agents" / "brand-new.md").write_text(agent_text("brand-new"))
    (plugin / "agents" / "lookup-haiku.md").unlink()
    text = " ".join(ledger_fails(run_doctor(["static"], home, cwd=work, plugin_root=plugin, project=work)))
    assert "brand-new: no ledger row" in text and "lookup-haiku: ledger row without an agent file" in text


def test_a_ledger_edited_by_hand_fails(home, work):
    plugin = make_plugin(work)
    write_ledger(plugin, lambda d: d["listing"].update(bytes=99999))
    assert any("edited by hand" in f for f in ledger_fails(run_doctor(["static"], home, cwd=work, plugin_root=plugin, project=work)))
    write_ledger(plugin, lambda d: d["roles"]["executor-sonnet"].update(preamble_tokens=7))
    assert any("executor-sonnet" in f and "edited by hand" in f for f in ledger_fails(run_doctor(["static"], home, cwd=work, plugin_root=plugin, project=work)))


HAND_EDITS = {
    "brief_tokens": lambda d: d.update(brief_tokens=d["brief_tokens"] + 1),
    "listing_tokens": lambda d: d["listing"].update(tokens=d["listing"]["tokens"] + 1),
    "claude_md_tokens": lambda d: d["claude_md_tokens"].update(tokens=d["claude_md_tokens"]["tokens"] + 1),
    "listing_bytes": lambda d: d["listing"].update(bytes=d["listing"]["bytes"] + 1),
    "first_request_tokens": lambda d: d["roles"]["executor-sonnet"].update(first_request_tokens=d["roles"]["executor-sonnet"]["first_request_tokens"] + 1),
    "preamble_tokens": lambda d: d["roles"]["executor-sonnet"].update(preamble_tokens=d["roles"]["executor-sonnet"]["preamble_tokens"] + 1),
    "both_row_figures": lambda d: d["roles"]["executor-sonnet"].update(first_request_tokens=1016, preamble_tokens=1000),
    "figures_sha256_removed": lambda d: d.pop("figures_sha256"),
}


@pytest.mark.parametrize("edit", sorted(HAND_EDITS))
def test_a_single_figure_edited_by_hand_fails_static(home, work, edit):
    plugin = make_plugin(work)
    write_ledger(plugin, HAND_EDITS[edit])
    proc = run_doctor(["static"], home, cwd=work, plugin_root=plugin, project=work)
    assert proc.returncode == 1, proc.stdout
    assert ledger_fails(proc), proc.stdout


def test_an_untouched_written_ledger_passes_static(home, work):
    plugin = make_plugin(work)
    write_ledger(plugin)
    proc = run_doctor(["static"], home, cwd=work, plugin_root=plugin, project=work)
    assert proc.returncode == 0, proc.stdout
    assert not ledger_fails(proc) and find(proc, "PASS", "ledger-hashes")


@pytest.mark.parametrize("text", ["", "{}", '{"schema": 3}'], ids=["empty-file", "empty-object", "schema3-bare"])
def test_an_empty_ledger_fails_static(home, work, text):
    plugin = make_plugin(work)
    (plugin / "reference" / "preamble-ledger.json").write_text(text)
    proc = run_doctor(["static"], home, cwd=work, plugin_root=plugin, project=work)
    assert proc.returncode == 1 and ledger_fails(proc)


def test_a_schema_two_ledger_fails_static(home, work):
    plugin = make_plugin(work)
    write_ledger(plugin, lambda d: d.update(schema=2))
    assert ledger_fails(run_doctor(["static"], home, cwd=work, plugin_root=plugin, project=work))


@pytest.mark.parametrize("mutate", [lambda d: d.pop("roles"), lambda d: d.pop("context"), lambda d: d.update(schema=1), lambda d: d.pop("listing")],
                         ids=["no-roles", "no-context", "schema-1", "no-listing"])
def test_a_malformed_ledger_fails(home, work, mutate):
    plugin = make_plugin(work)
    write_ledger(plugin, mutate)
    proc = run_doctor(["static"], home, cwd=work, plugin_root=plugin, project=work)
    assert proc.returncode == 1 and ledger_fails(proc)


def test_the_shipped_ledger_matches_every_shipped_file_by_an_independent_hash():
    ledger = json.loads((PLUGIN / "reference" / "preamble-ledger.json").read_text())
    files = sorted((PLUGIN / "agents").glob("*.md"))
    assert sorted(ledger["roles"]) == [f.stem for f in files] and len(files) == 9
    for f in files:
        assert ledger["roles"][f.stem]["file_sha256"] == sha(f.read_bytes()), f"{f.stem}: re-measure the ledger"
    lines = (ROOT / "tests" / "fixtures" / "real-listing-lines.txt").read_text()
    assert ledger["listing"]["text_sha256"] == sha(lines) and ledger["listing"]["bytes"] == len(lines.encode()) and ledger["listing"]["lines"] == 9


def test_the_shipped_ledger_is_the_plugin_baseline_with_no_machine_path():
    raw = (PLUGIN / "reference" / "preamble-ledger.json").read_text()
    ledger = json.loads(raw)
    assert ledger["schema"] == 3 and "claude_version" not in ledger
    # operator ruling 2026-11-17: normal config, omitClaudeMd on all nine agents; CLAUDE.md hashes are allowed only when every role omits them
    assert "label" not in ledger["context"]
    # the normal-config contract: measured under the home config, which holds CLAUDE.md files, with every role omitting them;
    # the scratch-config shape (no hashes, a relocated config dir) is the reverted contract
    assert ledger["context"]["config_dir_kind"] == "home"
    hashes = ledger["context"]["claude_md_sha256"]
    assert hashes and all(re.fullmatch(r"[0-9a-f]{64}", h) for h in hashes)
    assert len(ledger["roles"]) == 9 and all(row["omit_claude_md"] is True for row in ledger["roles"].values())
    config = ledger["context"]["measuring_config"]  # the author's preamble-limiting settings the baseline was measured under (Batch 30)
    assert set(config) == {"includeGitInstructions", "skillListingBudgetFraction", "syncClaudeAiSkills", "skillOverrides"}
    assert config["includeGitInstructions"] is False and config["skillListingBudgetFraction"] == 0.0001 and config["syncClaudeAiSkills"] is False
    assert isinstance(config["skillOverrides"], dict) and len(config["skillOverrides"]) == 15
    assert "/home/" not in raw and "/tmp/" not in raw and "worktrees" not in raw
    for name, row in ledger["roles"].items():
        assert row["preamble_tokens"] == row["first_request_tokens"] - ledger["brief_tokens"], name


def test_one_word_edit_of_a_shipped_agent_body_in_a_scratch_copy_is_red(home, tmp_path):
    scratch = tmp_path / "supespec-copy"
    shutil.copytree(PLUGIN, scratch, ignore=shutil.ignore_patterns("__pycache__"))
    path = scratch / "agents" / "reviewer-sonnet.md"
    text = path.read_text()
    assert "a claim, not evidence" in text
    green = run_doctor(["static"], home, cwd=tmp_path, plugin_root=scratch, project=tmp_path)
    assert find(green, "PASS", "ledger-hashes"), green.stdout
    path.write_text(text.replace("a claim, not evidence", "a claim, never evidence"))
    red = run_doctor(["static"], home, cwd=tmp_path, plugin_root=scratch, project=tmp_path)
    assert red.returncode == 1
    assert len(ledger_fails(red)) == 1 and "reviewer-sonnet: agent file changed since it was measured" in ledger_fails(red)[0]


# ---------------------------------------------------------------- round 3: overrides in the project's own settings files


@pytest.mark.parametrize("name", [".claude/settings.json", ".claude/settings.local.json"])
@pytest.mark.parametrize("var", OVERRIDES)
def test_override_in_the_projects_settings_env_fails_naming_the_file(home, work, name, var):
    path = work / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"env": {var: "haiku"}}))
    proc = static(home, work)
    assert proc.returncode == 1, proc.stdout
    fails = find(proc, "FAIL", "env-override")
    assert any(var in ln and str(path) in ln and "overrides" in ln for ln in fails), fails


@pytest.mark.parametrize("name", [".claude/settings.json", ".claude/settings.local.json"])
def test_the_default_only_variable_in_the_projects_settings_env_is_ignored(home, work, name):
    path = work / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"env": {"CLAUDE_CODE_SUBAGENT_MODEL": "opus"}}))
    proc = static(home, work, args=["--strict"])
    assert proc.returncode == 0 and find(proc, "PASS", "env-override")


# ---------------------------------------------------------------- plan-writer seat removed (0.4.0)

RESOLVE = PLUGIN / "routing" / "resolve-route"
REMOVED_MESSAGE = "error: the plan writer seat was removed in 0.4.0; the main session writes plans"


def run_resolve(cwd, *args):
    return subprocess.run([str(RESOLVE), *args], capture_output=True, text=True, cwd=str(cwd), timeout=60)


def test_plan_writer_seat_removed(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    proc = run_resolve(work, "flow", "plan-writer")
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert REMOVED_MESSAGE in proc.stderr
    assert run_resolve(work, "flow", "plan-check").returncode == 0


@pytest.mark.parametrize("args", [("flow", "plan-check"), ("map",), ("T2", "start")])
def test_project_map_that_sets_flow_plan_writer_gets_the_same_error(tmp_path, args):
    repo = tmp_path / "repo"
    repo.mkdir()
    git_init(repo)
    write_override(repo, {"flow": {"plan_writer": {"agent": "supespec:lookup-haiku", "model": "haiku", "effort": "low"}}})
    proc = run_resolve(repo, *args)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert REMOVED_MESSAGE in proc.stderr


def test_no_planner_agents_shipped_in_the_map():
    assert not [k for k in SHIPPED_MAP["agents"] if "planner" in k]
    assert "plan_writer" not in SHIPPED_MAP["flow"]


def test_opus_seats_without_plan_writer():
    assert SHIPPED_MAP["opus_seats"] == ["root-cause"]


# ---------------------------------------------------------------- Haiku routing for T2 (0.4.0)

BRIDGE = PLUGIN / "skills" / "flow" / "bridge.md"


@pytest.mark.parametrize("tier", ["T1", "T2"])
def test_t1_and_t2_start_is_sonnet_medium_never_haiku(tmp_path, tier):
    # operator ruling 2026-11-18: Haiku comes off code-building seats
    work = tmp_path / "work"
    work.mkdir()
    proc = run_resolve(work, tier, "start")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "supespec:executor-sonnet model=sonnet effort=medium" in proc.stdout.splitlines()


def test_no_tier_seat_of_the_shipped_map_routes_to_executor_haiku():
    shipped = json.loads((PLUGIN / "routing" / "default-map.json").read_text())
    seats = [f"{t}.{seat}" for t, row in shipped["tiers"].items() for seat, v in row.items() if v["agent"] == "supespec:executor-haiku"]
    assert seats == []


def test_t2_review_stays_sonnet(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    proc = run_resolve(work, "T2", "review")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "supespec:reviewer-sonnet model=sonnet effort=medium" in proc.stdout.splitlines()


def test_multi_site_known_cause_fix_is_t3():
    text = " ".join(BRIDGE.read_text().split())
    assert "whose cause is known and that touches 2 or more sites" in text


# ---------------------------------------------------------------- orchkit-version (0.5.0: the bundled toolkit answers --version)


def _manifest_version():
    return json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text())["version"]


def test_doctor_static_reports_orchkit_version_or_skip(home, work):
    proc = run_doctor(["static"], home, cwd=work, project=work)
    passed = find(proc, "PASS", "orchkit-version")
    skipped = find(proc, "SKIP", "orchkit-version")
    assert bool(passed) != bool(skipped), proc.stdout
    if passed:
        assert f"orchkit {_manifest_version()}" in passed[0], passed[0]


def test_doctor_static_skips_orchkit_when_no_python_314_is_on_path(home, work, tmp_path):
    only_bash = tmp_path / "only-bash"
    only_bash.mkdir()
    (only_bash / "bash").symlink_to(shutil.which("bash"))
    proc = run_doctor(["static"], home, cwd=work, env_extra={"PATH": str(only_bash)}, project=work)
    assert find(proc, "SKIP", "orchkit-version"), proc.stdout + proc.stderr
    assert not find(proc, "PASS", "orchkit-version") and not find(proc, "FAIL", "orchkit-version")
