from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from tests._cli import CliRunner
from tests.test_cli_global_scope import env  # noqa: F401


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
    monkeypatch.chdir(tmp_path)
    import cli.config

    monkeypatch.setattr(cli.config, "_warned_server_mismatch", False)
    return {"home": home, "cfg": cfg, "tmp": tmp_path}


def _tree(root: Path) -> set[str]:
    if not root.exists():
        return set()
    return {str(p.relative_to(root)) for p in root.rglob("*")}


def test_config_dir_is_agnes_config_dir_when_set(iso):
    from cli.config import _config_dir

    assert _config_dir() == iso["cfg"]


def test_config_dir_defaults_to_dot_config_agnes(iso, monkeypatch):
    monkeypatch.delenv("AGNES_CONFIG_DIR")
    from cli.config import _config_dir

    assert _config_dir() == iso["home"] / ".config" / "agnes"


def test_state_files_land_directly_in_the_config_dir(iso):
    from cli.config import _read_token_file, get_sync_state, load_config, save_config, save_sync_state, save_token
    from cli.update_check import _cache_path
    from cli.upgrade_status import _status_path

    cfg = iso["cfg"]
    save_config({"server": "https://agnes.example.com"})
    save_token("tok", "a@example.com", server="https://agnes.example.com")
    save_sync_state({"tables": {}})
    assert (cfg / "config.yaml").is_file()
    assert (cfg / "token.json").is_file()
    assert (cfg / "sync_state.json").is_file()
    assert load_config()["server"] == "https://agnes.example.com"
    assert _read_token_file()["access_token"] == "tok"
    assert get_sync_state() == {"tables": {}}
    assert _cache_path() == cfg / "update_check.json"
    assert _status_path() == cfg / "upgrade_status.json"


def test_error_log_path_read_by_doctor(iso):
    from cli.commands.doctor import _collect_error_log_tail

    (iso["cfg"] / "last-error.log").write_text("line-a\nline-b\n", encoding="utf-8")
    assert _collect_error_log_tail() == ["line-a", "line-b"]


def test_server_moved_points_at_the_config_dir(iso):
    from cli.config import _config_dir
    from cli.server_moved import config_file_path

    assert Path(config_file_path()) == _config_dir() / "config.yaml"


def test_marketplace_clone_and_name(iso):
    import cli.commands.refresh_marketplace as rm_module

    assert rm_module.clone_dir() == iso["home"] / ".agnes" / "marketplace"
    assert rm_module.marketplace_name() == "agnes"


def test_bootstrap_token_path(iso):
    from cli.commands.onboard import _bootstrap_token_path

    assert _bootstrap_token_path() == iso["home"] / ".agnes" / "token"


def test_whoami_and_catalog_create_no_state(iso, monkeypatch):
    monkeypatch.setenv("AGNES_NO_UPDATE_CHECK", "1")
    cfg = iso["cfg"]
    (cfg / "config.yaml").write_text("server: https://agnes.example.com\n", encoding="utf-8")
    (cfg / "token.json").write_text(
        json.dumps({"access_token": "tok", "email": "a@example.com", "server": "https://agnes.example.com"}),
        encoding="utf-8",
    )
    before_cfg, before_home = _tree(cfg), _tree(iso["home"])
    from cli.main import app

    with patch("cli.commands.auth._fetch_me", return_value={"email": "a@example.com", "name": "A"}):
        result = CliRunner().invoke(app, ["whoami"])
    assert result.exit_code == 0, result.output

    class _Resp:
        status_code = 200

        def json(self):
            return {"tables": [], "metrics": []}

    with patch("cli.commands.catalog.api_get", return_value=_Resp()):
        CliRunner().invoke(app, ["catalog", "--json"])
    assert _tree(cfg) == before_cfg
    assert _tree(iso["home"]) == before_home


def test_workspace_hooks_are_todays_literals(iso):
    from cli.lib.hooks import SESSION_START_CONTEXT_HOOK_CMD, install_claude_hooks

    ws = iso["tmp"] / "ws"
    ws.mkdir()
    install_claude_hooks(ws)
    cfg = json.loads((ws / ".claude" / "settings.json").read_text(encoding="utf-8"))
    start = [h["command"] for e in cfg["hooks"]["SessionStart"] for h in e["hooks"]]
    end = [h["command"] for e in cfg["hooks"]["SessionEnd"] for h in e["hooks"]]
    assert start == [
        'bash -c "( nohup agnes update --quiet </dev/null >/dev/null 2>&1 & ) ; true"',
        SESSION_START_CONTEXT_HOOK_CMD,
    ]
    assert SESSION_START_CONTEXT_HOOK_CMD == 'bash -c "agnes statusline --session-start 2>/dev/null ; true"'
    assert end == [
        (
            'bash -c "( nohup agnes push --quiet --client claude-code --workspace \\"${CLAUDE_PROJECT_DIR:-.}\\" '
            '</dev/null >/dev/null 2>&1 & ) ; true"'
        )
    ]
    assert all("--profile" not in c and "cd " not in c for c in start + end)


def test_user_scope_hook_literals(iso, monkeypatch):
    from cli.lib import user_scope

    settings = iso["tmp"] / "user-claude" / "settings.json"
    monkeypatch.setattr("cli.lib.user_scope.user_settings_path", lambda: settings)
    assert user_scope.GLOBAL_SESSION_START_CMDS == (
        'bash -c "( nohup agnes update --quiet </dev/null >/dev/null 2>&1 & ) ; true"',
        'bash -c "agnes statusline --session-start --user-scope 2>/dev/null ; true"',
    )
    user_scope.install_user_session_hook()
    cfg = json.loads(settings.read_text(encoding="utf-8"))
    assert cfg == {
        "hooks": {
            "SessionStart": [
                {"hooks": [{"type": "command", "command": user_scope.GLOBAL_SESSION_START_CMDS[0]}]},
                {"hooks": [{"type": "command", "command": user_scope.GLOBAL_SESSION_START_CMDS[1]}]},
            ]
        }
    }


def test_user_scope_mcp_registration_argv(env):  # noqa: F811
    import cli.commands.global_scope as gs_module

    result = CliRunner().invoke(gs_module.global_app, ["enable"])
    assert result.exit_code == 0, result.output
    adds = [c for c in env["rec"].calls if c[:3] == ["claude", "mcp", "add"]]
    assert adds == [["claude", "mcp", "add", "--scope", "user", "agnes", "--", str(env["agnes_bin"]), "mcp"]]


def test_token_for_another_server_is_withheld(iso, monkeypatch):
    from cli.config import get_token

    cfg = iso["cfg"]
    (cfg / "token.json").write_text(
        json.dumps({"access_token": "saved", "email": "a@x", "server": "https://one.example.com"}), encoding="utf-8"
    )
    monkeypatch.setenv("AGNES_SERVER", "https://two.example.com")
    assert get_token() is None
    monkeypatch.setenv("AGNES_TOKEN", "envtok")
    assert get_token() == "envtok"


def test_agnes_config_dir_relocates_all_state(iso, tmp_path, monkeypatch):
    from cli.config import save_config, save_token

    other = tmp_path / "other-cfg"
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(other))
    save_config({"server": "https://two.example.com"})
    save_token("t2", "b@x")
    assert (other / "config.yaml").is_file() and (other / "token.json").is_file()
    assert not (iso["cfg"] / "token.json").exists()


def test_unmarked_workspace_resolves_with_agnes_profile_exported(iso, monkeypatch):
    from cli.commands.update import _resolve_workspace
    from cli.lib.workspace_resolve import resolve_data_workspace

    ws = iso["tmp"] / "ws"
    (ws / ".claude").mkdir(parents=True)
    (ws / ".claude" / "init-complete").write_text("", encoding="utf-8")
    monkeypatch.setenv("AGNES_PROFILE", "acme")
    monkeypatch.chdir(ws)
    assert resolve_data_workspace() == ws.resolve()
    assert Path(_resolve_workspace()).resolve() == ws.resolve()


def test_root_spawns_background_update_for_default(iso, monkeypatch):
    from cli.main import _maybe_warn_outdated
    from cli.update_check import UpdateInfo

    monkeypatch.delenv("AGNES_NO_UPDATE_CHECK", raising=False)
    monkeypatch.setenv("AGNES_SERVER", "http://server.test:8000")
    monkeypatch.setattr("sys.argv", ["agnes", "catalog"])
    info = UpdateInfo(installed="2.0.0", latest="2.1.0", download_url="http://server.test:8000/cli/wheel/x.whl")
    with patch("cli.update_check.check", return_value=info), patch("subprocess.Popen") as popen:
        _maybe_warn_outdated()
    assert popen.call_count == 1
    assert popen.call_args.args[0][-2:] == ["update", "--quiet"]


def _install_script() -> str:
    import asyncio

    from app.api.cli_artifacts import cli_install_script

    class _Req:
        base_url = "https://agnes.example.com/"

    return asyncio.run(cli_install_script(_Req()))


@pytest.mark.skipif(sys.platform.startswith("win"), reason="bash installer is POSIX-only")
def test_install_script_without_profile(tmp_path):
    body = _install_script()
    assert "${AGNES_CONFIG_DIR:-$HOME/.config/agnes}" in body
    script = tmp_path / "install.sh"
    script.write_text(body, encoding="utf-8")
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir()
    (fakebin / "curl").write_text("#!/usr/bin/env bash\ntouch agnes_fake-1.0-py3-none-any.whl\nexit 0\n")
    (fakebin / "uv").write_text("#!/usr/bin/env bash\nexit 0\n")
    for name in ("curl", "uv"):
        (fakebin / name).chmod(0o755)
    cfg = tmp_path / "cfg"
    run_env = {k: v for k, v in os.environ.items() if k != "AGNES_PROFILE"}
    run_env.update({"PATH": f"{fakebin}:{os.environ['PATH']}", "AGNES_CONFIG_DIR": str(cfg)})
    r = subprocess.run(["bash", str(script)], env=run_env, capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stderr
    assert (cfg / "config.yaml").read_text(encoding="utf-8") == "server: https://agnes.example.com\n"
    assert not (cfg / "profiles").exists()
    assert (
        "Next steps:\n"
        "  1. Sign in to https://agnes.example.com and create a personal access token at "
        "https://agnes.example.com/me/profile\n"
        "  2. Export it:   export AGNES_TOKEN=<your-token>\n"
        "  3. Verify:      agnes auth whoami\n"
    ) in r.stdout


def test_sandbox_token_and_config_dir(iso, monkeypatch):
    from cli.config import _config_dir, get_token

    (iso["cfg"] / "token.json").write_text(json.dumps({"access_token": "file", "email": "a@x"}), encoding="utf-8")
    monkeypatch.setenv("AGNES_SESSION_ID", "x")
    monkeypatch.setenv("AGNES_TOKEN", "t")
    monkeypatch.setenv("AGNES_PROFILE", "acme")
    assert get_token() == "t"
    assert _config_dir() == iso["cfg"]


def test_scope_lines_are_todays_strings(iso):
    from cli.lib import query_scope
    from cli.query_hints import row_scope_note

    assert query_scope.no_local_data_note() == "[scope] no local data yet — running server-side"
    assert query_scope.table_miss_note("t") == "[scope] 't' not found locally — running server-side"
    assert row_scope_note({"note": "n"}) == "[scope] n"
