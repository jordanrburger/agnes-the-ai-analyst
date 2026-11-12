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
    monkeypatch.setattr("cli.commands.global_scope._claude_cmd", lambda: None)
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


def test_headers_helper_requires_the_exact_mcp_url(iso, monkeypatch):
    from cli.commands.mcp import mcp_app

    (iso["cfg"] / "config.yaml").write_text("server: https://shared.example.com/one\n", encoding="utf-8")
    (iso["cfg"] / "token.json").write_text(
        json.dumps({"access_token": "tok-one", "email": "d@x", "server": "https://shared.example.com/one"})
    )
    monkeypatch.setenv("CLAUDE_CODE_MCP_SERVER_URL", "https://shared.example.com/two/api/mcp/http")
    result = CliRunner().invoke(mcp_app, ["headers"])
    assert result.exit_code == 1
    assert "tok-one" not in result.stdout
    monkeypatch.setenv("CLAUDE_CODE_MCP_SERVER_URL", "https://shared.example.com/one/api/mcp/http")
    result = CliRunner().invoke(mcp_app, ["headers"])
    assert json.loads(result.stdout) == {"Authorization": "Bearer tok-one"}


@pytest.mark.parametrize(
    ("argv", "creates"),
    [
        (["agnes", "--profile", "nope", "auth", "login", "--server", "x"], True),
        (["agnes", "auth", "import-token", "--token", "t"], True),
        (["agnes", "auth", "whoami"], False),
        (["agnes", "auth", "logout"], False),
        (["agnes", "init"], True),
        (["agnes", "config", "set-server", "x"], True),
        (["agnes", "catalog"], False),
    ],
)
def test_only_creating_commands_may_create_a_profile(monkeypatch, argv, creates):
    from cli.main import _creates_profile

    monkeypatch.setattr("sys.argv", argv)
    assert _creates_profile() is creates


def test_remove_keeps_the_profile_when_global_teardown_fails(iso, monkeypatch):
    from cli.main import app

    (iso["acme"] / "config.yaml").write_text(f"server: {ACME}\nglobal_scope: true\n", encoding="utf-8")
    (iso["acme"] / "token.json").write_text(json.dumps({"access_token": _jwt("j"), "email": "a@x", "server": ACME}))

    def failing_teardown(report):
        report.append({"stage": "mcp", "status": "error", "detail": "remove exited 1"})
        return ["mcp: entry could not be removed"]

    revoked = []
    monkeypatch.setattr("cli.commands.global_scope._remove_claude_code", failing_teardown)
    monkeypatch.setattr("cli.commands.profile._revoke_profile_token", lambda name: revoked.append(name) or True)
    result = CliRunner().invoke(app, ["profile", "remove", "acme", "--yes"])
    assert result.exit_code == 1
    assert "mcp: entry could not be removed" in result.output
    assert iso["acme"].is_dir()
    assert revoked == []


def test_remove_points_at_manual_revocation_when_offline(iso, monkeypatch):
    from cli.main import app

    monkeypatch.setattr("cli.commands.profile._revoke_profile_token", lambda name: False)
    monkeypatch.setattr("cli.commands.profile._unregister_marketplace", lambda name: False)
    result = CliRunner().invoke(app, ["profile", "remove", "acme", "--yes"])
    assert result.exit_code == 0, result.output
    assert f"{ACME}/settings/api" in result.output


def test_pull_with_explicit_workspace_checks_the_binding(iso, monkeypatch):
    from cli.main import app

    ws = iso["tmp"] / "ws"
    (ws / ".claude").mkdir(parents=True)
    (ws / ".claude" / "init-complete").write_text("", encoding="utf-8")
    profile.bind_workspace(ws, "acme", ACME)
    monkeypatch.setattr("cli.commands.pull.run_pull", lambda *a, **k: pytest.fail("pull must not run"), raising=False)
    result = CliRunner().invoke(app, ["pull", "--workspace", str(ws)])
    assert result.exit_code != 0
    assert isinstance(result.exception, profile.WorkspaceProfileMismatch)


def test_update_reports_a_skipped_plugin_sync(iso, monkeypatch):
    from cli.commands import update

    clone = iso["home"] / ".agnes" / "profiles" / "acme" / "marketplace"
    (clone / ".git").mkdir(parents=True)
    monkeypatch.setattr("cli.commands.refresh_marketplace.refresh_marketplace", lambda **k: None)
    monkeypatch.setattr(
        "cli.commands.refresh_marketplace._verify_profile_marketplace", lambda: "listed at /somewhere/else"
    )
    report: list[dict] = []
    with profile.activated("acme"):
        update._step_marketplace(report=report, quiet=True)
    assert report[-1]["status"] == "skipped"
    assert "listed at /somewhere/else" in report[-1]["detail"]


def test_remove_tears_down_only_the_profiles_enabled_clients(iso, monkeypatch):
    from cli.main import app

    (iso["acme"] / "config.yaml").write_text(
        f"server: {ACME}\nglobal_scope: true\nclients:\n- codex\n", encoding="utf-8"
    )

    from types import SimpleNamespace

    class _Codex:
        def remove_global(self):
            removed.append("codex")
            return SimpleNamespace(rows=[], errors=[])

    removed: list[str] = []
    monkeypatch.setattr("cli.commands.global_scope._remove_claude_code", lambda report: removed.append("claude"))
    monkeypatch.setattr("cli.clients.get", lambda cid: _Codex())
    monkeypatch.setattr("cli.commands.profile._revoke_profile_token", lambda name: True)
    monkeypatch.setattr("cli.commands.profile._unregister_marketplace", lambda name: False)
    result = CliRunner().invoke(app, ["profile", "remove", "acme", "--yes"])
    assert result.exit_code == 0, result.output
    assert removed == ["codex"]
    assert not iso["acme"].exists()


def test_remove_keeps_codex_entries_another_profile_uses(iso, monkeypatch):
    from types import SimpleNamespace

    from cli.main import app

    (iso["cfg"] / "config.yaml").write_text(
        f"server: {DEFAULT}\nglobal_scope: true\nclients:\n- codex\n", encoding="utf-8"
    )
    (iso["acme"] / "config.yaml").write_text(
        f"server: {ACME}\nglobal_scope: true\nclients:\n- codex\n", encoding="utf-8"
    )
    removed: list[str] = []
    converged: list[str | None] = []

    class _Codex:
        def remove_global(self):
            removed.append("codex")
            return SimpleNamespace(rows=[], errors=[])

        def converge_global(self, **kwargs):
            from cli.config import resolve_server_url

            converged.append(resolve_server_url())
            return SimpleNamespace(rows=[], errors=[])

    monkeypatch.setattr("cli.clients.get", lambda cid: _Codex())
    monkeypatch.setattr("cli.commands.profile._revoke_profile_token", lambda name: True)
    monkeypatch.setattr("cli.commands.profile._unregister_marketplace", lambda name: False)
    result = CliRunner().invoke(app, ["profile", "remove", "acme", "--yes", "--json"])
    assert result.exit_code == 0, result.output
    assert removed == []
    assert converged == [DEFAULT]
    rows = json.loads(result.stdout)["global_layer"]
    assert rows == [
        {"stage": "codex/global", "status": "skipped", "detail": "shared with profile default; left in place"},
        {"stage": "codex/global", "status": "reconverged", "detail": "shared entries now follow profile 'default'"},
    ]


def test_named_profile_headers_helper_fails_closed_without_url(iso):
    from cli.commands.mcp import mcp_app

    (iso["acme"] / "token.json").write_text(json.dumps({"access_token": "tok-acme", "email": "a@x", "server": ACME}))
    with profile.activated("acme"):
        result = CliRunner().invoke(mcp_app, ["headers"])
    assert result.exit_code == 1
    assert "tok-acme" not in result.stdout
    assert json.loads(result.stdout) == {}


def test_recreated_profile_token_never_reaches_the_old_entry_url(iso, monkeypatch):
    from cli.commands.mcp import mcp_app

    new_server = "https://agnes.new.example.com"
    (iso["acme"] / "config.yaml").write_text(f"server: {new_server}\n", encoding="utf-8")
    (iso["acme"] / "token.json").write_text(
        json.dumps({"access_token": "tok-new", "email": "a@x", "server": new_server})
    )
    monkeypatch.setenv("CLAUDE_CODE_MCP_SERVER_URL", f"{ACME}/api/mcp/http")
    with profile.activated("acme"):
        result = CliRunner().invoke(mcp_app, ["headers"])
    assert result.exit_code == 1
    assert "tok-new" not in result.stdout


def test_remove_takes_down_own_entries_even_without_the_flag(iso, monkeypatch):
    import cli.commands.global_scope as gs
    from cli.main import app

    calls: list[list[str]] = []

    def fake_run(base, *args):
        calls.append(list(args))
        import subprocess

        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(gs, "_claude_cmd", lambda: ["claude"])
    monkeypatch.setattr(gs, "_mcp_entry_state", lambda: "ours")
    monkeypatch.setattr(gs, "_http_mcp_info", lambda: ("ours", f"{ACME}/api/mcp/http", ""))
    monkeypatch.setattr(gs, "_http_mcp_run", fake_run)
    monkeypatch.setattr("cli.commands.profile._revoke_profile_token", lambda name: True)
    monkeypatch.setattr("cli.commands.profile._unregister_marketplace", lambda name: False)
    result = CliRunner().invoke(app, ["profile", "remove", "acme", "--yes"])
    assert result.exit_code == 0, result.output
    assert ["remove", "agnes-acme", "-s", "user"] in calls
    assert ["remove", "agnes_server-acme", "-s", "user"] in calls
    assert not iso["acme"].exists()


def test_remove_refuses_when_own_entry_cannot_be_removed(iso, monkeypatch):
    import subprocess

    import cli.commands.global_scope as gs
    from cli.main import app

    monkeypatch.setattr(gs, "_claude_cmd", lambda: ["claude"])
    monkeypatch.setattr(gs, "_mcp_entry_state", lambda: "ours")
    monkeypatch.setattr(gs, "_http_mcp_info", lambda: ("absent", None, ""))
    monkeypatch.setattr(gs, "_http_mcp_run", lambda base, *a: subprocess.CompletedProcess(a, 1, stdout="", stderr="x"))
    monkeypatch.setattr("cli.commands.profile._revoke_profile_token", lambda name: True)
    result = CliRunner().invoke(app, ["profile", "remove", "acme", "--yes"])
    assert result.exit_code == 1
    assert iso["acme"].is_dir()


def test_remove_without_claude_and_without_flag_still_removes(iso, monkeypatch):
    import cli.commands.global_scope as gs
    from cli.main import app

    monkeypatch.setattr(gs, "_claude_cmd", lambda: None)
    monkeypatch.setattr("cli.commands.profile._revoke_profile_token", lambda name: True)
    monkeypatch.setattr("cli.commands.profile._unregister_marketplace", lambda name: False)
    result = CliRunner().invoke(app, ["profile", "remove", "acme", "--yes"])
    assert result.exit_code == 0, result.output
    assert not iso["acme"].exists()


@pytest.mark.parametrize("claude_available", [False, True])
def test_remove_refuses_when_a_registered_entry_cannot_be_verified(iso, monkeypatch, claude_available):
    import cli.commands.global_scope as gs
    from cli.main import app

    (iso["home"] / ".claude.json").write_text(
        json.dumps({"mcpServers": {"agnes-acme": {"command": "/x/agnes", "args": ["--profile", "acme", "mcp"]}}})
    )
    monkeypatch.setattr(gs, "_claude_cmd", (lambda: ["claude"]) if claude_available else (lambda: None))
    monkeypatch.setattr(gs, "_mcp_entry_state", lambda: "unknown")
    monkeypatch.setattr(gs, "_http_mcp_info", lambda: ("absent", None, ""))
    monkeypatch.setattr("cli.commands.profile._revoke_profile_token", lambda name: True)
    result = CliRunner().invoke(app, ["profile", "remove", "acme", "--yes"])
    assert result.exit_code == 1
    assert "agnes-acme" in result.output
    assert iso["acme"].is_dir()


def test_forced_self_upgrade_reinstalls_the_current_version(iso, monkeypatch):
    from cli.commands import self_upgrade as su
    from cli.update_check import UpdateInfo

    calls = []
    monkeypatch.setattr(su, "_install_with_smoke_and_rollback_locked", lambda info, quiet: calls.append(1) or 0)
    monkeypatch.setattr(su, "_live_installed_version", lambda: "2.0.0")
    info = UpdateInfo(installed="2.0.0", latest="2.0.0", download_url="http://x/w.whl")
    assert su._do_install_with_smoke_and_rollback(info, quiet=True, force=True) == su._INSTALL_OK
    assert calls == [1]
    assert su._do_install_with_smoke_and_rollback(info, quiet=True) == su._INSTALL_OK
    assert calls == [1]


def test_init_pins_the_profile_it_started_with(iso, monkeypatch):
    from cli.main import _root_pins_profile

    monkeypatch.setenv("AGNES_PROFILE", "acme")
    monkeypatch.setattr("sys.argv", ["agnes", "init"])
    restore = _root_pins_profile()
    try:
        ws = iso["tmp"] / "fresh"
        (ws / ".claude").mkdir(parents=True)
        (ws / ".claude" / "init-complete").write_text("", encoding="utf-8")
        monkeypatch.chdir(ws)
        assert profile.active_profile() == "acme"
    finally:
        restore()
    assert profile.explicit_profile() is None


def test_named_profile_does_not_converge_the_shared_codex_layer(iso, monkeypatch):
    import cli.commands.global_scope as gs

    called = []
    monkeypatch.setattr("cli.clients.get", lambda cid: called.append(cid))
    report: list[dict] = []
    with profile.activated("acme"):
        gs.run_convergence(want_hook=True, force=False, report=report, clients=["codex"])
    assert called == []
    assert any(r["stage"] == "codex/global" and r["status"] == "skipped" for r in report)


def test_direct_user_refresh_respects_the_plugin_owner(iso, monkeypatch):
    import cli.commands.refresh_marketplace as rm

    clone = iso["home"] / ".agnes" / "profiles" / "acme" / "marketplace"
    (clone / ".git").mkdir(parents=True)
    (iso["acme"] / "token.json").write_text(json.dumps({"access_token": "t", "email": "a@x", "server": ACME}))
    monkeypatch.setattr("cli.commands.global_scope._user_scope_plugin_owner", lambda: "default")
    monkeypatch.setattr(rm, "_git_fetch_and_reset", lambda token: pytest.fail("must not sync"))
    with profile.activated("acme"):
        result = CliRunner().invoke(rm.refresh_marketplace_app, ["--target", "user"])
    assert result.exit_code == 0, result.output
    assert "already come from profile 'default'" in result.output


def test_remove_stops_on_malformed_user_settings(iso, monkeypatch):
    from cli.main import app

    monkeypatch.setattr("cli.lib.user_scope.remove_user_session_hook", lambda name=None: "skipped_malformed")
    monkeypatch.setattr("cli.commands.profile._revoke_profile_token", lambda name: pytest.fail("must not revoke"))
    result = CliRunner().invoke(app, ["profile", "remove", "acme", "--yes"])
    assert result.exit_code == 1
    assert iso["acme"].is_dir()


def test_failed_survivor_reconvergence_keeps_the_profile(iso, monkeypatch):
    from types import SimpleNamespace

    from cli.main import app

    for path, server in ((iso["cfg"], DEFAULT), (iso["acme"], ACME)):
        (path / "config.yaml").write_text(
            f"server: {server}\nglobal_scope: true\nclients:\n- codex\n", encoding="utf-8"
        )

    class _Codex:
        def converge_global(self, **kwargs):
            return SimpleNamespace(rows=[SimpleNamespace(capability="mcp", state="error", detail="boom")], errors=[])

    monkeypatch.setattr("cli.clients.get", lambda cid: _Codex())
    monkeypatch.setattr("cli.commands.profile._revoke_profile_token", lambda name: pytest.fail("must not revoke"))
    result = CliRunner().invoke(app, ["profile", "remove", "acme", "--yes"])
    assert result.exit_code == 1
    assert iso["acme"].is_dir()


def test_update_bootstrap_reports_withheld_plugin_sync(iso, monkeypatch):
    from cli.commands import update

    monkeypatch.setattr("cli.commands.refresh_marketplace.refresh_marketplace", lambda **k: None)
    monkeypatch.setattr("cli.commands.refresh_marketplace._verify_profile_marketplace", lambda: "not listed")
    report: list[dict] = []
    with profile.activated("acme"):
        update._step_marketplace(report=report, quiet=True)
    assert report[-1]["status"] == "skipped"
    assert "not listed" in report[-1]["detail"]


def test_forced_self_upgrade_never_downgrades_a_newer_install(iso, monkeypatch):
    from cli.commands import self_upgrade as su
    from cli.update_check import UpdateInfo

    installed_by_first_run = "2.1.0"
    calls = []
    monkeypatch.setattr(su, "_install_with_smoke_and_rollback_locked", lambda info, quiet: calls.append(1) or 0)
    monkeypatch.setattr(su, "_live_installed_version", lambda: installed_by_first_run)
    stale = UpdateInfo(installed="2.0.0", latest="2.0.0", download_url="http://x/w-2.0.0.whl")
    assert su._do_install_with_smoke_and_rollback(stale, quiet=True, force=True) == su._INSTALL_FAIL
    assert calls == []


def test_named_profile_refuses_codex_global_enable(iso, monkeypatch):
    import cli.commands.global_scope as gs

    monkeypatch.setattr(gs, "_claude_cmd", lambda: ["claude"])
    with profile.activated("acme"):
        result = CliRunner().invoke(gs.global_app, ["enable", "--client", "codex"])
    assert result.exit_code == 2
    assert "Codex" in result.output and "default profile" in result.output
    assert "clients" not in (iso["acme"] / "config.yaml").read_text(encoding="utf-8")
    assert "global_scope" not in (iso["acme"] / "config.yaml").read_text(encoding="utf-8")


def test_named_profile_status_does_not_report_codex_enabled(iso, monkeypatch):
    import cli.commands.global_scope as gs

    (iso["acme"] / "config.yaml").write_text(f"server: {ACME}\nclients:\n- codex\n", encoding="utf-8")
    monkeypatch.setattr("cli.clients.get", lambda cid: pytest.fail("must not probe the shared Codex layer"))
    with profile.activated("acme"):
        result = CliRunner().invoke(gs.global_app, ["status", "--json"])
    rows = {r["artifact"]: r for r in json.loads(result.stdout)["artifacts"]}
    assert rows["codex/global"]["state"] == "disabled"


def test_direct_user_refresh_skips_while_another_profile_holds_the_plugin_lock(iso, monkeypatch):
    from filelock import FileLock

    import cli.commands.refresh_marketplace as rm

    clone = iso["home"] / ".agnes" / "profiles" / "acme" / "marketplace"
    (clone / ".git").mkdir(parents=True)
    (iso["acme"] / "token.json").write_text(json.dumps({"access_token": "t", "email": "a@x", "server": ACME}))
    monkeypatch.setattr("cli.commands.global_scope._user_scope_plugin_owner", lambda: None)
    monkeypatch.setattr(rm, "_git_fetch_and_reset", lambda token: pytest.fail("must not sync"))
    holder = FileLock(str(iso["cfg"] / "global-plugins.lock"))
    holder.acquire()
    try:
        with profile.activated("acme"):
            result = CliRunner().invoke(rm.refresh_marketplace_app, ["--target", "user"])
    finally:
        holder.release()
    assert result.exit_code == 0, result.output
    assert "another profile is converging user-scope plugins" in result.output


def test_plugin_lock_is_reentrant_within_one_process(iso):
    import cli.commands.global_scope as gs

    with gs.user_plugins_lock() as outer, gs.user_plugins_lock() as inner:
        assert outer is True and inner is True


def test_plugin_lock_does_not_let_another_thread_through(iso):
    import threading

    import cli.commands.global_scope as gs

    acquired = threading.Event()
    attempted = threading.Event()
    results: dict[str, bool] = {}

    def holder():
        with gs.user_plugins_lock() as ok:
            results["holder"] = ok
            acquired.set()
            attempted.wait()

    def contender():
        acquired.wait()
        try:
            with gs.user_plugins_lock() as ok:
                results["contender"] = ok
        finally:
            attempted.set()

    threads = [threading.Thread(target=holder), threading.Thread(target=contender)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results == {"holder": True, "contender": False}
    with gs.user_plugins_lock() as ok:
        assert ok is True
