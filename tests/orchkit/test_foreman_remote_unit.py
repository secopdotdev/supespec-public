"""`super timer --remote-control`: the unit that keeps `claude remote-control` running, printed and never installed."""
from orchkit import cli, paths, roots


def printed(tmp_path, monkeypatch, capsys, flag) -> str:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    assert cli.main(["super", "timer", flag]) == 0
    return capsys.readouterr().out


def test_the_unit_is_printed_and_holds_no_versioned_or_user_specific_path(tmp_path, monkeypatch, capsys):
    out = printed(tmp_path, monkeypatch, capsys, "--remote-control")
    assert out.startswith("# ~/.config/systemd/user/claude-remote-control.service\n")
    for line in ("WorkingDirectory=%h/dev", "ExecStart=%h/.local/bin/claude remote-control", "Restart=on-failure",
                 "RestartSec=60", "WantedBy=default.target"):
        assert f"\n{line}\n" in out
    body = out.split("\n", 1)[1]
    for said in ("/home/", "/Users/", str(tmp_path), str(roots.package_root().parent), "plugins/cache", "@"):
        assert said not in body, said
    assert not (paths.home() / ".config").exists()


def test_the_foreman_units_leave_it_out(tmp_path, monkeypatch, capsys):
    assert "remote-control" not in printed(tmp_path, monkeypatch, capsys, "--foreman")
