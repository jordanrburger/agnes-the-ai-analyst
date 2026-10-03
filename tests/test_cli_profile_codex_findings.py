from __future__ import annotations

import json
import time

import pytest

from cli import profile
from tests._cli import CliRunner

ACME = "https://agnes.acme.example.com"
DEFAULT = "https://agnes.example.com"


@pytest.fixture
def iso(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    cfg = tmp_path / "cfg"
    acme = cfg / "profiles" / "acme"
    acme.mkdir(parents=True)
    (cfg / "config.yaml").write_text(f"server: {DEFAULT}\n", encoding="utf-8")
    (cfg / "token.json").write_text(json.dumps({"access_token": "tok-default", "email": "d@x", "server": DEFAULT}))
    (acme / "config.yaml").write_text(f"server: {ACME}\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("AGNES_NO_UPDATE_CHECK", "1")
    for name in ("AGNES_PROFILE", "AGNES_SESSION_ID", "AGNES_SERVER", "AGNES_TOKEN", "AGNES_LOCAL_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("CLAUDE_CODE_MCP_SERVER_URL", raising=False)
    monkeypatch.setattr("cli.profile.agnes_home", lambda: home / ".agnes")
    profile.set_explicit_profile(None)
    monkeypatch.chdir(tmp_path)
    import cli.config

    monkeypatch.setattr(cli.config, "_warned_server_mismatch", False)
    yield {"cfg": cfg, "acme": acme, "home": home, "tmp": tmp_path}
    profile.set_explicit_profile(None)


def _jwt(jti):
    import jwt

    return jwt.encode({"jti": jti}, "k" * 32, algorithm="HS256")


def test_headers_helper_refuses_a_token_for_another_server(iso, monkeypatch):
    from cli.commands.mcp import mcp_app

    (iso["acme"] / "token.json").write_text(json.dumps({"access_token": "tok-acme", "email": "a@x", "server": ACME}))
    monkeypatch.setenv("CLAUDE_CODE_MCP_SERVER_URL", f"{DEFAULT}/api/mcp/http")
    with profile.activated("acme"):
        result = CliRunner().invoke(mcp_app, ["headers"])
    assert result.exit_code == 1
    assert "tok-acme" not in result.stdout
    assert json.loads(result.stdout) == {}


def test_headers_helper_emits_the_matching_token(iso, monkeypatch):
    from cli.commands.mcp import mcp_app

    monkeypatch.setenv("CLAUDE_CODE_MCP_SERVER_URL", f"{DEFAULT}/api/mcp/http")
    result = CliRunner().invoke(mcp_app, ["headers"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"Authorization": "Bearer tok-default"}


def test_headers_helper_without_url_env_is_unchanged(iso):
    from cli.commands.mcp import mcp_app

    result = CliRunner().invoke(mcp_app, ["headers"])
    assert json.loads(result.stdout) == {"Authorization": "Bearer tok-default"}


def test_remove_never_revokes_an_environment_credential(iso, monkeypatch):
    from cli.main import app

    (iso["acme"] / "token.json").write_text(
        json.dumps({"access_token": _jwt("acme-jti"), "email": "a@x", "server": ACME}), encoding="utf-8"
    )
    monkeypatch.setenv("AGNES_SERVER", "https://agnes.other.example.com")
    monkeypatch.setenv("AGNES_TOKEN", _jwt("env-jti"))
    calls = []

    def fake_delete(path, **kwargs):
        from cli.config import get_server_url

        calls.append((get_server_url(), path, kwargs["headers"]["Authorization"]))

        class _R:
            status_code = 204

        return _R()

    monkeypatch.setattr("cli.client.api_delete", fake_delete)
    monkeypatch.setattr("cli.commands.profile._unregister_marketplace", lambda name: False)
    result = CliRunner().invoke(app, ["profile", "remove", "acme", "--yes"])
    assert result.exit_code == 0, result.output
    assert calls == [(ACME, "/auth/tokens/acme-jti", f"Bearer {_jwt('acme-jti')}")]
    import os

    assert os.environ["AGNES_SERVER"] == "https://agnes.other.example.com"


def test_remove_skips_revoke_for_a_token_of_another_server(iso, monkeypatch):
    from cli.main import app

    (iso["acme"] / "token.json").write_text(
        json.dumps({"access_token": _jwt("x"), "email": "a@x", "server": "https://elsewhere.example.com"})
    )
    calls = []
    monkeypatch.setattr("cli.client.api_delete", lambda *a, **k: calls.append(a))
    monkeypatch.setattr("cli.commands.profile._unregister_marketplace", lambda name: False)
    result = CliRunner().invoke(app, ["profile", "remove", "acme", "--yes"])
    assert result.exit_code == 0, result.output
    assert calls == []


@pytest.mark.parametrize("name", ["acme-", "a-b-", "x"])
def test_hook_ownership_with_trailing_hyphen_names(name):
    from cli.lib.hooks import command_is_ours, command_profile
    from cli.lib.user_scope import global_context_hook_cmd, global_update_hook_cmd

    for cmd in (global_update_hook_cmd(name), global_context_hook_cmd(name)):
        assert command_is_ours(cmd)
        assert command_profile(cmd) == name


def test_install_refused_while_a_deferred_update_is_pending(iso, monkeypatch):
    from cli.commands import self_upgrade as su
    from cli.update_check import UpdateInfo

    (iso["cfg"] / "deferred-update.active").write_text("x", encoding="utf-8")
    installer = []
    monkeypatch.setattr(su, "_install_with_smoke_and_rollback_locked", lambda info, quiet: installer.append(1))
    monkeypatch.setattr(su, "_live_installed_version", lambda: None)
    info = UpdateInfo(installed="1.0.0", latest="2.0.0", download_url="http://x/w.whl")
    assert su._do_install_with_smoke_and_rollback(info, quiet=True) == su._INSTALL_FAIL
    assert installer == []
    old = time.time() - 3600
    import os

    os.utime(iso["cfg"] / "deferred-update.active", (old, old))
    monkeypatch.setattr(su, "_install_with_smoke_and_rollback_locked", lambda info, quiet: su._INSTALL_OK)
    assert su._do_install_with_smoke_and_rollback(info, quiet=True) == su._INSTALL_OK


def test_windows_spawn_marks_the_deferred_update_before_releasing_the_lock(iso, monkeypatch, tmp_path):
    from pathlib import Path

    from cli.commands import self_upgrade as su
    from cli.update_check import UpdateInfo

    monkeypatch.setattr(su, "_helper_interpreter", lambda: "python")
    monkeypatch.setattr(su, "_cached_wheel_for", lambda meta: None)

    def fake_dl(url, dest, *, quiet):
        p = Path(dest) / "w.whl"
        p.write_bytes(b"w")
        return p

    monkeypatch.setattr(su, "_download_wheel", fake_dl)
    monkeypatch.setattr("cli.commands.self_upgrade.subprocess.Popen", lambda argv, **kw: object())
    info = UpdateInfo(
        installed="1.0.0", latest="2.0.0", download_url="http://s/agnes_the_ai_analyst-2.0.0-py3-none-any.whl"
    )
    assert su._spawn_windows_deferred_update(info, {}, quiet=True) is True
    assert (iso["cfg"] / "deferred-update.active").exists()


def test_user_plugin_stage_skips_while_another_profile_converges(iso, monkeypatch):
    from filelock import FileLock

    import cli.commands.global_scope as gs

    monkeypatch.setattr(gs, "_user_scope_plugin_owner", lambda: None)
    ran = []
    monkeypatch.setattr(gs, "_converge_user_plugins", lambda report: ran.append(1))
    holder = FileLock(str(iso["cfg"] / "global-plugins.lock"))
    holder.acquire()
    try:
        report: list[dict] = []
        gs._converge_plugins_stage(report)
    finally:
        holder.release()
    assert ran == []
    assert report[0]["stage"] == "plugins" and report[0]["status"] == "skipped"
    report = []
    gs._converge_plugins_stage(report)
    assert ran == [1]
