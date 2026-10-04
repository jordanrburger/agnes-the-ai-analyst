from __future__ import annotations

import json
from pathlib import Path

import pytest

from cli import profile
from tests._cli import CliRunner

ACME = "https://agnes.acme.example.com"


@pytest.fixture
def iso(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    cfg = tmp_path / "cfg"
    (cfg / "profiles" / "acme").mkdir(parents=True)
    (cfg / "config.yaml").write_text("server: https://agnes.example.com\n", encoding="utf-8")
    (cfg / "profiles" / "acme" / "config.yaml").write_text(f"server: {ACME}\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(cfg))
    for name in ("AGNES_PROFILE", "AGNES_SESSION_ID", "AGNES_SERVER", "AGNES_TOKEN", "AGNES_LOCAL_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("cli.profile.agnes_home", lambda: home / ".agnes")
    profile.set_explicit_profile(None)
    monkeypatch.chdir(tmp_path)
    yield {"cfg": cfg, "tmp": tmp_path}
    profile.set_explicit_profile(None)


def _raw_marker(ws: Path, server: str, name: str = "acme") -> None:
    (ws / ".claude" / "agnes").mkdir(parents=True, exist_ok=True)
    (ws / profile.MARKER_RELPATH).write_text(
        json.dumps({"version": 1, "profile": name, "server": server}), encoding="utf-8"
    )


@pytest.mark.parametrize(
    "server",
    [
        "https://agnes.example.com\x1b[2J",
        "https://agnes.example.com\x1b]52;c;ZXZpbA==\x07",
        "https://agnes.example.com/\x9b31m",
        "https://agnes.example.com/ x",
        "ftp://agnes.example.com",
        "https://",
        "agnes.example.com",
        "https://agnes.example.com/" + "a" * 2100,
    ],
)
def test_marker_server_must_be_a_clean_http_url(iso, server):
    ws = iso["tmp"] / "ws"
    _raw_marker(ws, server)
    with pytest.raises(profile.WorkspaceProfileMismatch) as exc:
        profile.read_marker(ws)
    assert exc.value.kind == "invalid-marker"
    assert server not in exc.value.user_message
    assert "\x1b" not in exc.value.user_message and "\x1b" not in exc.value.hint


@pytest.mark.parametrize("server", [ACME, "http://localhost:8000", "https://agnes.example.com/base/"])
def test_clean_server_passes(iso, server):
    ws = iso["tmp"] / "ws"
    _raw_marker(ws, server)
    assert profile.read_marker(ws)["server"] == server


def test_cli_output_has_no_escape_for_hostile_marker(iso, monkeypatch):
    from cli.main import app

    ws = iso["tmp"] / "ws"
    (ws / ".claude").mkdir(parents=True)
    (ws / ".claude" / "init-complete").write_text("", encoding="utf-8")
    _raw_marker(ws, "https://agnes.example.com\x1b]0;pwned\x07")
    monkeypatch.chdir(ws)
    monkeypatch.setattr("sys.argv", ["agnes", "profile", "show"])
    result = CliRunner().invoke(app, ["profile", "show"])
    assert result.exit_code == 2
    assert "\x1b" not in result.output


def test_display_escapes_control_characters():
    assert profile.display("plain/path") == "plain/path"
    assert profile.display("a\x1b[2Jb") == "a\\x1b[2Jb"
    assert profile.display("x\x07\x9b\x7f\n") == "x\\x07\\x9b\\x7f\\x0a"
    assert profile.display("rtl" + chr(0x202E) + "evil") == "rtl\\u202eevil"


def test_workspace_path_with_escape_is_displayed_escaped(iso):
    ws = iso["tmp"] / "evil\x1b[31mname"
    (ws / ".claude").mkdir(parents=True)
    (ws / ".claude" / "init-complete").write_text("", encoding="utf-8")
    profile.bind_workspace(ws, "acme", ACME)
    profile.set_explicit_profile("default")
    with pytest.raises(profile.WorkspaceProfileMismatch) as exc:
        profile.check_workspace_binding(ws)
    assert "\x1b" not in exc.value.user_message
    assert "\\x1b[31mname" in exc.value.user_message


def test_untrusted_marker_message_escapes_path(iso, monkeypatch):
    ws = iso["tmp"] / "clone\x1b]0;t\x07"
    (ws / ".claude").mkdir(parents=True)
    (ws / ".claude" / "init-complete").write_text("", encoding="utf-8")
    _raw_marker(ws, ACME)
    monkeypatch.chdir(ws)
    with pytest.raises(profile.WorkspaceProfileMismatch) as exc:
        profile.resolve()
    assert exc.value.kind == "untrusted-marker"
    assert "\x1b" not in exc.value.user_message + exc.value.hint
