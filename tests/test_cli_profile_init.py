from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from cli import profile
from tests._cli import CliRunner

WELCOME = "# Test CLAUDE.md\n\nUse `agnes pull`.\n"
ACME = "https://agnes.acme.example.com"


def _api_get(content=WELCOME):
    def _get(path, *args, **kwargs):
        resp = MagicMock()
        resp.status_code = 200
        if path == "/api/welcome":
            resp.json.return_value = {"content": content}
        elif path == "/api/sync/manifest":
            resp.json.return_value = {"tables": {}}
        elif path == "/api/memory/bundle":
            resp.json.return_value = {"mandatory": [], "approved": []}
        elif path == "/api/catalog/tables":
            resp.json.return_value = []
        else:
            resp.json.return_value = {}
        return resp

    return _get


@pytest.fixture
def iso(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(cfg))
    for name in ("AGNES_PROFILE", "AGNES_SESSION_ID", "AGNES_SERVER", "AGNES_TOKEN", "AGNES_LOCAL_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("cli.profile.agnes_home", lambda: home / ".agnes")
    api_get = _api_get()
    monkeypatch.setattr("cli.commands.init.api_get", api_get, raising=False)
    monkeypatch.setattr("cli.lib.pull.api_get", api_get, raising=False)
    profile.set_explicit_profile(None)
    plain = tmp_path / "plain"
    plain.mkdir()
    monkeypatch.chdir(plain)
    ws = tmp_path / "ws"
    yield {"cfg": cfg, "ws": ws, "tmp": tmp_path}
    profile.set_explicit_profile(None)


def _init(ws, server, *extra):
    from cli.commands.init import init_app

    return CliRunner().invoke(init_app, ["--server-url", server, "--token", "pat", "--workspace", str(ws), *extra])


def test_named_profile_init_writes_marker_and_block(iso):
    with profile.activated("acme"):
        result = _init(iso["ws"], ACME)
    assert result.exit_code == 0, result.output
    marker = json.loads((iso["ws"] / ".claude" / "agnes" / "profile.json").read_text(encoding="utf-8"))
    assert marker == {"version": 1, "profile": "acme", "server": ACME}
    text = (iso["ws"] / "CLAUDE.md").read_text(encoding="utf-8")
    assert text.startswith(WELCOME)
    assert text.rstrip("\n").endswith(profile.PROFILE_BLOCK_END)
    assert "bound to the Agnes CLI profile `acme`" in text
    assert profile.workspace_is_recorded("acme", iso["ws"])
    assert (iso["cfg"] / "profiles" / "acme" / "config.yaml").is_file()


def test_default_init_writes_marker_and_no_block(iso):
    result = _init(iso["ws"], "https://agnes.example.com")
    assert result.exit_code == 0, result.output
    marker = json.loads((iso["ws"] / ".claude" / "agnes" / "profile.json").read_text(encoding="utf-8"))
    assert marker["profile"] == "default"
    assert (iso["ws"] / "CLAUDE.md").read_text(encoding="utf-8") == WELCOME
    assert not (iso["cfg"] / "profiles").exists()


def test_reinit_under_another_profile_rebinds(iso):
    assert _init(iso["ws"], "https://agnes.example.com").exit_code == 0
    with profile.activated("acme"):
        result = _init(iso["ws"], ACME, "--force")
    assert result.exit_code == 0, result.output
    assert f"Rebinding workspace: profile default (https://agnes.example.com) -> acme ({ACME})" in result.output
    assert profile.read_marker(iso["ws"])["profile"] == "acme"
    assert not profile.workspace_is_recorded("default", iso["ws"])
    assert profile.workspace_is_recorded("acme", iso["ws"])


def test_rebind_to_default_removes_block(iso):
    with profile.activated("acme"):
        assert _init(iso["ws"], ACME).exit_code == 0
    result = _init(iso["ws"], "https://agnes.example.com", "--force")
    assert result.exit_code == 0, result.output
    assert profile.PROFILE_BLOCK_BEGIN not in (iso["ws"] / "CLAUDE.md").read_text(encoding="utf-8")


def _welcome_resp(content):
    def _get(path, *args, **kwargs):
        resp = MagicMock()
        resp.json.return_value = {"content": content}
        return resp

    return _get


def test_refresh_ignores_profile_block(iso, monkeypatch):
    from cli.commands import update

    ws = iso["ws"]
    ws.mkdir()
    block = profile.workspace_claude_md_block("acme", ACME)
    from cli.lib.user_scope import upsert_rails_block

    (ws / "CLAUDE.md").write_text(WELCOME, encoding="utf-8")
    upsert_rails_block(ws / "CLAUDE.md", block, profile.PROFILE_BLOCK_BEGIN, profile.PROFILE_BLOCK_END)
    before = (ws / "CLAUDE.md").read_text(encoding="utf-8")
    monkeypatch.setattr("cli.client.api_get", _welcome_resp(WELCOME))
    report: list[dict] = []
    with profile.activated("acme"):
        update._refresh_default_claude_md(ws, server_url=ACME, token="t", report=report)
    assert report[-1]["status"] == "ok"
    assert (ws / "CLAUDE.md").read_text(encoding="utf-8") == before
    assert not list(ws.glob("CLAUDE.md.bak.*"))


def test_refresh_rewrites_and_reappends_block(iso, monkeypatch):
    from cli.commands import update

    ws = iso["ws"]
    ws.mkdir()
    (ws / "CLAUDE.md").write_text(WELCOME, encoding="utf-8")
    monkeypatch.setattr("cli.client.api_get", _welcome_resp("# New content\n"))
    (iso["cfg"] / "profiles" / "acme").mkdir(parents=True)
    (iso["cfg"] / "profiles" / "acme" / "config.yaml").write_text(f"server: {ACME}\n", encoding="utf-8")
    report: list[dict] = []
    with profile.activated("acme"):
        update._refresh_default_claude_md(ws, server_url=ACME, token="t", report=report)
    text = (ws / "CLAUDE.md").read_text(encoding="utf-8")
    assert report[-1]["status"] == "refreshed"
    assert text.startswith("# New content\n")
    assert profile.PROFILE_BLOCK_BEGIN in text


def test_agnes_owned_step_adds_and_removes_block(iso):
    from cli.commands import update

    ws = iso["ws"]
    ws.mkdir()
    (ws / "CLAUDE.md").write_text(WELCOME, encoding="utf-8")
    (iso["cfg"] / "profiles" / "acme").mkdir(parents=True)
    (iso["cfg"] / "profiles" / "acme" / "config.yaml").write_text(f"server: {ACME}\n", encoding="utf-8")
    with profile.activated("acme"):
        update._step_agnes_owned(ws, report=[])
    assert profile.PROFILE_BLOCK_BEGIN in (ws / "CLAUDE.md").read_text(encoding="utf-8")
    update._step_agnes_owned(ws, report=[])
    assert (ws / "CLAUDE.md").read_text(encoding="utf-8") == WELCOME


def test_agnes_owned_step_leaves_default_file_alone(iso):
    from cli.commands import update

    ws = iso["ws"]
    ws.mkdir()
    (ws / "CLAUDE.md").write_text("no trailing newline", encoding="utf-8")
    update._step_agnes_owned(ws, report=[])
    assert (ws / "CLAUDE.md").read_text(encoding="utf-8") == "no trailing newline"


def test_failed_reinit_keeps_the_old_binding(iso, monkeypatch):
    assert _init(iso["ws"], "https://agnes.example.com").exit_code == 0

    def failing_get(path, *args, **kwargs):
        if path == "/api/welcome":
            raise RuntimeError("server down")
        return _api_get()(path, *args, **kwargs)

    monkeypatch.setattr("cli.commands.init.api_get", failing_get, raising=False)
    with profile.activated("acme"):
        result = _init(iso["ws"], ACME, "--force")
    assert result.exit_code != 0
    assert profile.read_marker(iso["ws"])["profile"] == "default"
    assert profile.workspace_is_recorded("default", iso["ws"])
    assert not profile.workspace_is_recorded("acme", iso["ws"])
