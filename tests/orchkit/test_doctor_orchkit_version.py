"""The doctor's orchkit-version check, driven directly so an always-SKIP check cannot pass."""
import importlib.machinery
import importlib.util
import json
import shutil
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[2] / "plugins" / "supespec"


def load_doctor():
    loader = importlib.machinery.SourceFileLoader("supespec_doctor_under_test", str(PLUGIN / "scripts" / "doctor"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class Ctx:
    def __init__(self, plugin_root):
        self.plugin_root = plugin_root


class Rep:
    def __init__(self):
        self.rows = []

    def add(self, level, check, detail):
        self.rows.append((level, check, detail))


def fake_plugin(tmp_path, printed):
    root = tmp_path / "plugin"
    (root / "bin").mkdir(parents=True)
    (root / ".claude-plugin").mkdir()
    (root / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": "supespec", "version": "9.9.9"}))
    (root / "bin" / "orchkit").write_text(f"#!/bin/bash\necho '{printed}'\n")
    return root


def test_a_wrong_version_fails(tmp_path, monkeypatch):
    doctor = load_doctor()
    monkeypatch.setattr(doctor.shutil, "which", lambda name: "/usr/bin/" + name)  # pretend an interpreter exists
    rep = Rep()
    doctor.check_orchkit_version(Ctx(fake_plugin(tmp_path, "orchkit 1.2.3")), rep)
    assert [r[0] for r in rep.rows] == ["FAIL"]
    assert "expected orchkit 9.9.9" in rep.rows[0][2]


def test_the_matching_version_passes(tmp_path, monkeypatch):
    doctor = load_doctor()
    monkeypatch.setattr(doctor.shutil, "which", lambda name: "/usr/bin/" + name)
    rep = Rep()
    doctor.check_orchkit_version(Ctx(fake_plugin(tmp_path, "orchkit 9.9.9")), rep)
    assert [r[0] for r in rep.rows] == ["PASS"]


def test_the_shipped_launcher_passes_when_an_interpreter_is_on_path():
    if not any(shutil.which(py) for py in ("python3.15", "python3.14")):
        pytest.skip("no python3.14 or 3.15 on PATH")
    rep = Rep()
    load_doctor().check_orchkit_version(Ctx(PLUGIN), rep)
    assert [r[0] for r in rep.rows] == ["PASS"], rep.rows
    version = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text())["version"]
    assert rep.rows[0][2] == f"orchkit {version}"


def test_no_interpreter_skips(tmp_path, monkeypatch):
    doctor = load_doctor()
    monkeypatch.setattr(doctor.shutil, "which", lambda name: None)
    rep = Rep()
    doctor.check_orchkit_version(Ctx(fake_plugin(tmp_path, "orchkit 9.9.9")), rep)
    assert [r[0] for r in rep.rows] == ["SKIP"]


def test_a_plugin_that_shipped_the_package_but_lost_its_launcher_fails_not_skips(tmp_path):
    root = fake_plugin(tmp_path, "orchkit 9.9.9")
    (root / "bin" / "orchkit").unlink()
    (root / "orchkit").mkdir()
    (root / "orchkit" / "cli.py").write_text("")
    rep = Rep()
    load_doctor().check_orchkit_version(Ctx(root), rep)
    assert [r[0] for r in rep.rows] == ["FAIL"]
    assert "bin/orchkit" in rep.rows[0][2]


def test_a_plugin_with_neither_package_nor_launcher_still_skips(tmp_path):
    root = fake_plugin(tmp_path, "orchkit 9.9.9")
    (root / "bin" / "orchkit").unlink()
    rep = Rep()
    load_doctor().check_orchkit_version(Ctx(root), rep)
    assert [r[0] for r in rep.rows] == ["SKIP"]
