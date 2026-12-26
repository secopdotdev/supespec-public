import os
import subprocess

import pytest

from orchkit import cli, config, roots

SECTION_KEYS = {
    "project": ["toolkit", "integration_branch", "state_dir", "workspaces", "worktrees", "deny_names"],
    "sweep": ["max_age_s", "ignore_procs", "task_outputs", "stale_output_min", "stuck_wait_min", "blocked_min", "waiting_min", "stalled_min", "runaway_gb", "mem_floor_gb", "psi_avg10_max",
              "rereport_min", "first_sweep_max", "ladder_window_min",
              "idle", "idle_cmd", "capacity_cmd", "long_jobs",
              "scratch_budget_gb", "repo_budget_gb", "budget_paths", "disk_check_min", "checks"],
    "post_merge": ["steps"],
    "cleanup": ["auto_apply", "dry_run_merges", "remote", "push_unbacked", "archive_max_mb",
                "scratch_globs", "disposable"],
    "supervisor": ["claude_bin", "permission_mode", "disallowed_tools", "memory_max_gb",
                   "max_attempts", "backoff_s", "usage_limit_patterns", "resume_prompt"],
    "classify": ["src_globs", "risk_terms", "risk_paths", "mechanical_paths"],
    "measure": ["turn_prefixes", "bash_classes"],
    "audit": ["areas", "attack_globs", "minors_globs"],
    "safety": ["apply"],
    "watch": ["deliver", "stale_minutes"],
    "approvals": ["opus_root_cause", "auto_approve_listed", "budget_usd", "new_class_cap"],
    "slot": ["mem_headroom_gb", "mem_floor_gb"],
    "checkpoint": ["min_saving_pct"],
    "waves": ["hot"],
    "suite": ["timeout_s", "solo_timeout_s", "flakes", "remote_host"],
    "layout": ["migrated", "keep"],
    "progress": ["plans", "plans_exclude", "specs", "ignore_branches", "page", "other_pages", "plan_dir", "done_page", "overview"],
    "red_run": ["pattern"],
    "paths": ["allow_outside"],
}


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_loader_finds_the_project_root_config_from_a_nested_cwd(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    write(root / ".supespec" / "orchkit.toml", '[project]\nintegration_branch = "trunk"\n')
    nested = root / "a" / "b" / "c"
    nested.mkdir(parents=True)
    monkeypatch.chdir(nested)
    cfg = config.load()
    assert cfg["project"]["integration_branch"] == "trunk"
    assert cfg.config_file == (root / ".supespec" / "orchkit.toml").resolve()


def test_environment_override_beats_the_walk(tmp_path, monkeypatch):
    write(tmp_path / "work" / ".orchkit.toml", '[project]\nintegration_branch = "near"\n')
    other = write(tmp_path / "elsewhere" / "custom.toml", '[project]\nintegration_branch = "far"\n')
    monkeypatch.setenv("ORCHKIT_CONFIG", str(other))
    assert config.load()["project"]["integration_branch"] == "far"


def test_no_file_gives_every_default():
    cfg = config.load()
    assert cfg.config_file is None
    expected = config.defaults()
    for sec, keys in SECTION_KEYS.items():
        for key in keys:
            if (sec, key) in config.PATH_KEYS:
                continue
            want = expected[sec][key]
            if (sec, key) == ("sweep", "task_outputs"):
                want = f"{os.environ.get('TMPDIR') or '/tmp'}/claude-{os.getuid()}/*/*/tasks/b*.output"
            assert cfg[sec][key] == want, (sec, key)


def test_every_section_has_its_documented_defaults():
    d = config.defaults()
    assert set(d) == set(SECTION_KEYS)
    for sec, keys in SECTION_KEYS.items():
        assert set(d[sec]) == set(keys), sec
    assert d["project"]["state_dir"] == ".scratch/orchkit"
    assert d["project"]["worktrees"] == ".claude/worktrees"
    assert d["project"]["workspaces"] == [".superpowers/sdd/*", ".claude/worktrees/*/.superpowers/sdd/*"]
    assert d["layout"] == {"migrated": False, "keep": []}
    assert d["sweep"]["max_age_s"] == 3600
    assert d["sweep"]["stale_output_min"] == 30
    assert d["sweep"]["stuck_wait_min"] == 30
    assert d["sweep"]["idle"] == "auto"
    assert d["sweep"]["task_outputs"] == "${TMPDIR:-/tmp}/claude-${UID}/*/*/tasks/b*.output"
    assert d["sweep"]["long_jobs"] == [".claude/worktrees/*/.superpowers/sdd/*/logs/*.pid"]
    assert d["sweep"]["checks"] == []
    assert d["post_merge"]["steps"] == []
    assert d["cleanup"]["auto_apply"] is False
    assert d["cleanup"]["dry_run_merges"] == 5
    assert d["cleanup"]["remote"] == "origin"
    assert d["cleanup"]["push_unbacked"] is False
    assert d["cleanup"]["archive_max_mb"] == 200
    assert d["cleanup"]["disposable"] == ["**/__pycache__/**", "**/.pytest_cache/**",
                                          "**/node_modules/**", "**/mutants/**"]
    assert d["supervisor"]["claude_bin"] == "claude"
    assert d["supervisor"]["permission_mode"] == "auto"
    assert d["supervisor"]["memory_max_gb"] == 8
    assert d["supervisor"]["max_attempts"] == 3
    assert d["supervisor"]["backoff_s"] == [300, 1800, 3600]
    assert d["supervisor"]["usage_limit_patterns"] == ["usage limit", "rate limit", "429"]
    assert d["supervisor"]["resume_prompt"] == ""
    assert "submit" in d["classify"]["risk_terms"]
    assert d["classify"]["mechanical_paths"] == ["docs/**", "*.md"]
    assert d["audit"]["areas"] == {}
    assert d["checkpoint"]["min_saving_pct"] == 10
    assert d["watch"]["stale_minutes"] == 45


def test_watch_stale_minutes_is_a_whole_number_of_minutes(tmp_path):
    assert config.load(write(tmp_path / "a.toml", "[watch]\nstale_minutes = 10\n"))["watch"]["stale_minutes"] == 10
    with pytest.raises(config.ConfigError, match=r"watch\.stale_minutes"):
        config.load(write(tmp_path / "b.toml", '[watch]\nstale_minutes = "soon"\n'))


def test_defaults_are_independent_copies():
    a = config.defaults()
    a["project"]["workspaces"].append("x")
    assert "x" not in config.defaults()["project"]["workspaces"]


@pytest.mark.parametrize("body, key", [
    ('[project]\nintegration_brnach = "x"\n', "project.integration_brnach"),
    ('[sweep]\nbogus = 1\n', "sweep.bogus"),
    ('[post_merge]\nstepz = []\n', "post_merge.stepz"),
    ('[cleanup]\nnope = true\n', "cleanup.nope"),
    ('[supervisor]\nclaude = "x"\n', "supervisor.claude"),
    ('[classify]\nrisk = []\n', "classify.risk"),
    ('[audit]\narea = {}\n', "audit.area"),
    ('[nosuch]\nx = 1\n', "nosuch"),
    ('[sweep]\nchecks = [{ name = "a", cmd = ["x"], timout_s = 3 }]\n', "timout_s"),
    ('[post_merge]\nsteps = [{ name = "a", comand = ["x"] }]\n', "comand"),
])
def test_an_unknown_key_exits_two_and_names_it(body, key, tmp_path, capsys):
    f = write(tmp_path / "c.toml", body)
    with pytest.raises(config.ConfigError, match=key.replace(".", r"\.")):
        config.load(f)
    assert cli.main(["--config", str(f), "sweep"]) == 2
    assert key in capsys.readouterr().err


def test_checkpoint_min_saving_pct_accepts_a_positive_number(tmp_path):
    assert config.load(write(tmp_path / "a.toml", "[checkpoint]\nmin_saving_pct = 25\n"))["checkpoint"]["min_saving_pct"] == 25
    assert config.load(write(tmp_path / "b.toml", "[checkpoint]\nmin_saving_pct = 2.5\n"))["checkpoint"]["min_saving_pct"] == 2.5


@pytest.mark.parametrize("value", ["0", "-5", '"ten"', "true"])
def test_checkpoint_min_saving_pct_rejects_zero_and_a_non_number(value, tmp_path):
    with pytest.raises(config.ConfigError, match=r"checkpoint\.min_saving_pct"):
        config.load(write(tmp_path / "t.toml", f"[checkpoint]\nmin_saving_pct = {value}\n"))


def test_a_wrong_type_is_an_error(tmp_path):
    for body in ('[sweep]\nmax_age_s = "soon"\n', '[cleanup]\nauto_apply = 1\n',
                 '[sweep]\nidle = "sometimes"\n', '[supervisor]\nbackoff_s = ["a"]\n',
                 '[sweep]\nchecks = [{ cmd = ["x"] }]\n', 'this is = = not toml\n'):
        with pytest.raises(config.ConfigError):
            config.load(write(tmp_path / "t.toml", body))


def test_relative_paths_resolve_against_the_config_directory(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    f = write(root / "conf" / ".orchkit.toml",
              '[project]\nstate_dir = "state"\nworktrees = "wt"\ntoolkit = "tk"\n'
              '[supervisor]\nresume_prompt = "p.md"\n')
    monkeypatch.chdir(tmp_path)
    cfg = config.load(f)
    base = (root / "conf").resolve()
    assert cfg["project"]["state_dir"] == str(base / "state")
    assert cfg["project"]["worktrees"] == str(base / "wt")
    assert cfg["project"]["toolkit"] == str(base / "tk")
    assert cfg["supervisor"]["resume_prompt"] == str(base / "p.md")
    assert cfg.config_dir == base


def test_an_absolute_path_and_an_empty_path_stay_as_given(tmp_path):
    f = write(tmp_path / "c.toml", f'[project]\nstate_dir = "{tmp_path}/abs"\n')
    cfg = config.load(f)
    assert cfg["project"]["state_dir"] == f"{tmp_path}/abs"
    assert cfg["project"]["toolkit"] == ""


def test_environment_variables_expand(tmp_path, monkeypatch):
    monkeypatch.setenv("UID", "4242")
    monkeypatch.setenv("HOME", "/h/user")
    monkeypatch.setenv("TMPDIR", "/t")
    f = write(tmp_path / "c.toml",
              '[sweep]\ntask_outputs = "${TMPDIR:-/tmp}/c-${UID}/x"\n'
              'long_jobs = ["${HOME}/jobs/*.pid"]\n')
    cfg = config.load(f)
    assert cfg["sweep"]["task_outputs"] == "/t/c-4242/x"
    assert cfg["sweep"]["long_jobs"] == ["/h/user/jobs/*.pid"]


def test_the_default_value_applies_when_the_variable_is_unset(tmp_path, monkeypatch):
    monkeypatch.delenv("TMPDIR", raising=False)
    monkeypatch.delenv("UID", raising=False)
    cfg = config.load(write(tmp_path / "c.toml", ""))
    assert cfg["sweep"]["task_outputs"] == f"/tmp/claude-{os.getuid()}/*/*/tasks/b*.output"


def test_other_dollar_text_is_left_alone(tmp_path):
    f = write(tmp_path / "c.toml", '[sweep]\nidle_cmd = ["sh", "-c", "echo ${OTHER} $X"]\n')
    assert config.load(f)["sweep"]["idle_cmd"][-1] == "echo ${OTHER} $X"


def test_plan_and_key_placeholders_stay_literal_until_fill(tmp_path):
    f = write(tmp_path / "c.toml",
              '[cleanup]\nscratch_globs = ["w/{plan}/*scratch*", "b/p{key}"]\n'
              '[audit]\nattack_globs = ["{plan}/{key}/A.md"]\n')
    cfg = config.load(f)
    assert cfg["cleanup"]["scratch_globs"] == ["w/{plan}/*scratch*", "b/p{key}"]
    assert cfg["audit"]["attack_globs"] == ["{plan}/{key}/A.md"]
    filled = cfg.fill(plan="2026-x", key="7")
    assert filled["cleanup"]["scratch_globs"] == ["w/2026-x/*scratch*", "b/p7"]
    assert filled["audit"]["attack_globs"] == ["2026-x/7/A.md"]
    assert cfg["cleanup"]["scratch_globs"] == ["w/{plan}/*scratch*", "b/p{key}"]
    assert config.fill(cfg, plan="only")["cleanup"]["scratch_globs"] == ["w/only/*scratch*", "b/p{key}"]


def test_a_free_form_areas_table_and_entries_load(tmp_path):
    f = write(tmp_path / "c.toml",
              '[audit]\nareas = { backend = ["src/**"], ui = ["web/**"] }\n'
              '[sweep]\nchecks = [{ name = "c", cmd = ["bash", "x.sh"], timeout_s = 20 }]\n'
              '[post_merge]\nsteps = [{ name = "h", wait_http = "http://127.0.0.1:1/h", timeout_s = 80 },'
              ' { name = "cl", cleanup = true }]\n')
    cfg = config.load(f)
    assert cfg["audit"]["areas"] == {"backend": ["src/**"], "ui": ["web/**"]}
    assert cfg["sweep"]["checks"][0]["timeout_s"] == 20
    assert cfg["post_merge"]["steps"][1]["cleanup"] is True


def test_a_wait_cmd_step_loads_and_a_wrong_type_is_refused(tmp_path):
    f = write(tmp_path / "c.toml",
              '[post_merge]\nsteps = [{ name = "up", wait_cmd = ["bash", "up.sh"], timeout_s = 30 }]\n')
    assert config.load(f)["post_merge"]["steps"][0]["wait_cmd"] == ["bash", "up.sh"]
    bad = write(tmp_path / "d.toml", '[post_merge]\nsteps = [{ name = "up", wait_cmd = "up.sh" }]\n')
    with pytest.raises(config.ConfigError):
        config.load(bad)


def test_package_token_in_a_path_value_resolves_inside_the_package(tmp_path):
    cfg = config.load(write(tmp_path / "c.toml", '[supervisor]\nresume_prompt = "@package/templates/resume-prompt.md"\n'))
    assert cfg["supervisor"]["resume_prompt"] == str(roots.resolve_package_path("@package/templates/resume-prompt.md"))
    with pytest.raises(config.ConfigError):
        config.load(write(tmp_path / "d.toml", '[supervisor]\nresume_prompt = "@package/../x"\n'))


def test_new_path_preferred_over_legacy(clean_env, capsys):
    work = clean_env
    write(work / ".supespec" / "orchkit.toml", '[project]\nintegration_branch = "new"\n')
    write(work / ".orchkit.toml", '[project]\nintegration_branch = "old"\n')
    cfg = config.load()
    assert cfg["project"]["integration_branch"] == "new"
    assert cfg.config_file == (work / ".supespec" / "orchkit.toml").resolve()
    assert "legacy" not in capsys.readouterr().err


def test_legacy_auto_apply_maps_to_safety_apply_cleanup(clean_env, capsys):
    work = clean_env
    write(work / ".orchkit.toml", "[cleanup]\nauto_apply = false\n")
    cfg = config.load()
    assert cfg["safety"]["apply"]["cleanup"] is False
    assert cfg["cleanup"]["auto_apply"] is False
    assert "NOTE: legacy .orchkit.toml read; move it to .supespec/orchkit.toml" in capsys.readouterr().err


def test_explicit_safety_apply_cleanup_wins_over_legacy_auto_apply(clean_env):
    work = clean_env
    write(work / ".orchkit.toml", "[cleanup]\nauto_apply = true\n[safety.apply]\ncleanup = false\n")
    cfg = config.load()
    assert cfg["safety"]["apply"]["cleanup"] is False
    assert config.apply_enabled(cfg, "cleanup") is False


def test_safety_apply_is_per_verb():
    cfg = {"safety": {"apply": {"cleanup": True}}}
    assert config.apply_enabled(cfg, "cleanup") is True
    for verb in ("post_merge", "super_stop", "yes", ""):
        assert config.apply_enabled(cfg, verb) is False, verb
    cfg = {"safety": {"apply": {"super_stop": True, "post_merge": False}}}
    assert [config.apply_enabled(cfg, v) for v in ("cleanup", "post_merge", "super_stop")] == [False, False, True]
    assert config.apply_enabled({}, "cleanup") is False


def test_no_config_runs_on_defaults_with_note(clean_env, capsys):
    cfg = config.load()
    assert cfg.config_file is None
    assert cfg["cleanup"]["dry_run_merges"] == 5
    assert cfg["safety"]["apply"] == {}
    assert "NOTE: no orchkit config; defaults in use" in capsys.readouterr().err


def test_unknown_key_is_error(clean_env):
    work = clean_env
    write(work / ".supespec" / "orchkit.toml", '[project]\nintegration_brnach = "x"\n')
    with pytest.raises(config.ConfigError, match="integration_brnach"):
        config.load()
    (work / ".supespec" / "orchkit.toml").unlink()
    write(work / ".orchkit.toml", "[cleanup]\nnope = true\n")
    with pytest.raises(config.ConfigError, match="cleanup.nope"):
        config.load()


def _project_with_new_path_config(tmp_path, body='[post_merge]\nsteps = []\n'):
    root = tmp_path / "proj"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    toml = write(root / ".supespec" / "orchkit.toml", body)
    return root.resolve(), toml


def test_supespec_config_resolves_relative_paths_against_the_project_root(tmp_path, monkeypatch):
    root, toml = _project_with_new_path_config(tmp_path)
    monkeypatch.chdir(root)
    cfg = config.load()
    assert cfg.config_dir == root
    assert cfg["project"]["state_dir"] == str(root / ".scratch" / "orchkit")
    assert cfg["project"]["worktrees"] == str(root / ".claude" / "worktrees")


def test_supespec_config_named_by_path_from_elsewhere_still_uses_its_project_root(tmp_path):
    root, toml = _project_with_new_path_config(tmp_path)
    cfg = config.load(toml)  # the cwd is not the project
    assert cfg.config_dir == root
    assert cfg["project"]["state_dir"] == str(root / ".scratch" / "orchkit")


def test_a_config_outside_a_supespec_folder_still_resolves_against_its_own_folder(tmp_path):
    toml = write(tmp_path / "deep" / "c.toml", "[project]\nstate_dir = \"st\"\n")
    cfg = config.load(toml)
    assert cfg.config_dir == toml.parent.resolve()
    assert cfg["project"]["state_dir"] == str(toml.parent.resolve() / "st")


def test_legacy_root_config_dir_is_the_project_root(tmp_path, monkeypatch, capsys):
    root, toml = _project_with_new_path_config(tmp_path)
    toml.unlink()
    write(root / ".orchkit.toml", "[cleanup]\nremote = \"origin\"\n")
    monkeypatch.chdir(root)
    assert config.load().config_dir == root


def test_legacy_auto_apply_is_not_an_explicit_command_line_apply(clean_env, capsys):
    work = clean_env
    write(work / ".orchkit.toml", "[cleanup]\nauto_apply = true\n")
    cfg = config.load()
    assert config.apply_enabled(cfg, "cleanup") is True
    assert config.apply_enabled_on_cli(cfg, "cleanup") is False
    assert config.apply_enabled_on_cli(config.fill(cfg, plan="p"), "cleanup") is False  # fill keeps the marker


def test_explicit_safety_apply_is_a_command_line_apply_even_beside_the_legacy_key(clean_env, capsys):
    work = clean_env
    write(work / ".orchkit.toml", "[cleanup]\nauto_apply = false\n[safety.apply]\ncleanup = true\n")
    assert config.apply_enabled_on_cli(config.load(), "cleanup") is True
    (work / ".orchkit.toml").unlink()
    write(work / ".supespec" / "orchkit.toml", "[safety.apply]\ncleanup = true\n")
    assert config.apply_enabled_on_cli(config.load(), "cleanup") is True
    assert config.apply_enabled_on_cli({}, "cleanup") is False


# --- [approvals] ---------------------------------------------------------------------------

def test_approvals_defaults_apply_when_the_section_is_absent(tmp_path):
    cfg = config.load(write(tmp_path / "c.toml", '[project]\nstate_dir = "s"\n'))
    assert cfg["approvals"] == {
        "opus_root_cause": "ask", "auto_approve_listed": False, "budget_usd": None, "new_class_cap": 2,
    }


@pytest.mark.parametrize("value", ["3", "0", '"ask"'])
def test_approvals_opus_root_cause_takes_ask_or_an_integer(tmp_path, value):
    cfg = config.load(write(tmp_path / "c.toml", f"[approvals]\nopus_root_cause = {value}\n"))
    assert cfg["approvals"]["opus_root_cause"] == (value.strip('"') if value == '"ask"' else int(value))
    assert cfg["approvals"]["new_class_cap"] == 2  # the other keys keep their defaults


@pytest.mark.parametrize("body", [
    '[approvals]\nopus_root_cause = "always"\n',
    '[approvals]\nopus_root_cause = -1\n',
    '[approvals]\nopus_root_cause = true\n',
    '[approvals]\nauto_approve_listed = "yes"\n',
    '[approvals]\nbudget_usd = "ten"\n',
    '[approvals]\nbudget_usd = 0\n',
    '[approvals]\nbudget_usd = -5\n',
    '[approvals]\nbudget_usd = true\n',
    '[approvals]\nbudget_usd = inf\n',
    '[approvals]\nbudget_usd = nan\n',
    '[approvals]\nnew_class_cap = 1.5\n',
    '[approvals]\nnew_class_cap = -1\n',
])
def test_approvals_wrong_values_are_refused(tmp_path, body):
    with pytest.raises(config.ConfigError, match="approvals"):
        config.load(write(tmp_path / "c.toml", body))


def test_approvals_unknown_key_is_rejected_and_named(tmp_path, capsys):
    f = write(tmp_path / "c.toml", "[approvals]\nopus_budget = 3\n")
    with pytest.raises(config.ConfigError, match=r"approvals\.opus_budget"):
        config.load(f)
    assert cli.main(["--config", str(f), "sweep"]) == 2
    assert "approvals.opus_budget" in capsys.readouterr().err


def test_approvals_full_section_loads(tmp_path):
    body = "[approvals]\nopus_root_cause = 2\nauto_approve_listed = true\nbudget_usd = 12.5\nnew_class_cap = 3\n"
    cfg = config.load(write(tmp_path / "c.toml", body))
    assert cfg["approvals"] == {
        "opus_root_cause": 2, "auto_approve_listed": True, "budget_usd": 12.5, "new_class_cap": 3,
    }


def test_red_run_pattern_accepts_str(tmp_path):
    assert config.defaults()["red_run"] == {"pattern": None}
    cfg = config.load(write(tmp_path / "c.toml", '[red_run]\npattern = "^FAILED "\n'))
    assert cfg["red_run"]["pattern"] == "^FAILED "
    with pytest.raises(config.ConfigError, match=r"red_run\.pattern"):
        config.load(write(tmp_path / "bad.toml", "[red_run]\npattern = 3\n"))


def test_paths_allow_outside_accepts_list(tmp_path):
    assert config.defaults()["paths"] == {"allow_outside": []}
    cfg = config.load(write(tmp_path / "c.toml", '[paths]\nallow_outside = ["../shared/**", "/opt/x"]\n'))
    assert cfg["paths"]["allow_outside"] == ["../shared/**", "/opt/x"]
    assert ("paths", "allow_outside") not in config.PATH_KEYS
    assert ("red_run", "pattern") not in config.PATH_KEYS
    with pytest.raises(config.ConfigError, match=r"paths\.allow_outside"):
        config.load(write(tmp_path / "bad.toml", '[paths]\nallow_outside = "x"\n'))


def test_paths_unknown_key_still_errors(tmp_path):
    with pytest.raises(config.ConfigError, match=r"unknown key paths\.allow_inside"):
        config.load(write(tmp_path / "c.toml", "[paths]\nallow_inside = []\n"))
    with pytest.raises(config.ConfigError, match=r"unknown key red_run\.patern"):
        config.load(write(tmp_path / "d.toml", '[red_run]\npatern = "x"\n'))
