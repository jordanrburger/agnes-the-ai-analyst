import json
import tomllib
from pathlib import Path

import pytest

from tests.helpers.codex_shim import install_shim


@pytest.fixture
def codex_env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".codex").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("AGNES_SERVER", "https://agnes.example.com")
    bin_dir, state = install_shim(tmp_path)
    monkeypatch.setenv("PATH", f"{bin_dir}:{Path('/usr/bin')}:{Path('/bin')}")
    launcher = tmp_path / "bin" / "agnes"
    launcher.parent.mkdir(exist_ok=True)
    launcher.write_text("#!/bin/sh\nexit 0\n")
    launcher.chmod(0o755)
    monkeypatch.setattr("cli.commands.global_scope._agnes_binary", lambda: str(launcher))
    clone = tmp_path / "clone" / "marketplace"
    (clone / ".claude-plugin").mkdir(parents=True)
    (clone / ".claude-plugin" / "marketplace.json").write_text(
        json.dumps(
            {
                "name": "agnes",
                "plugins": [
                    {"name": "agnes-analyst", "source": "./plugins/a", "version": "1.0.0"},
                    {"name": "extra", "source": "./plugins/b", "version": "2.0.0"},
                ],
            }
        )
    )
    monkeypatch.setattr("cli.profile.agnes_home", lambda: clone.parent)
    monkeypatch.setattr(
        "cli.commands.refresh_marketplace._read_marketplace_plugin_versions",
        lambda: {"agnes-analyst": "1.0.0", "extra": "2.0.0"},
    )
    return home, state, clone


def _argv(state):
    return [json.loads(line) for line in (Path(state).parent / "argv.log").read_text().splitlines()]


def _args(state):
    return [a[1:] for a in _argv(state)]


def _converge(**kw):
    from cli import clients

    opts = {"want_hook": False, "cli_access": False, "mcp_required": False, "force": False, **kw}
    return clients.get("codex").converge_global(**opts)


def test_converge_installs_missing_plugins_registers_marketplace_and_writes_mcp_and_rails(codex_env):
    home, state, clone = codex_env
    rep = _converge()
    args = _args(state)
    assert ["plugin", "marketplace", "add", str(clone)] in args
    assert ["plugin", "add", "agnes-analyst@agnes"] in args and ["plugin", "add", "extra@agnes"] in args
    cfg = tomllib.loads((home / ".codex/config.toml").read_text())
    entry = cfg["mcp_servers"]["agnes"]
    assert entry["args"] == ["mcp"] and entry["startup_timeout_sec"] == 30 and "required" not in entry
    text = (home / ".codex/AGENTS.md").read_text()
    assert "<!-- agnes:begin -->" in text and "`snapshot_create`" in text
    assert {r.capability: r.state for r in rep.rows}.items() >= {
        "plugins": "ok",
        "mcp": "ok",
        "instructions": "ok",
    }.items()


def test_second_converge_is_idempotent(codex_env):
    home, state, clone = codex_env
    _converge()
    before = len(_argv(state))
    config_before = (home / ".codex/config.toml").read_text()
    rep = _converge()
    tail = _args(state)[before:]
    assert not [a for a in tail if a[:2] in (["plugin", "add"], ["plugin", "remove"])]
    assert ["plugin", "marketplace", "add", str(clone)] not in tail
    assert (home / ".codex/config.toml").read_text() == config_before
    assert all(r.state == "ok" for r in rep.rows if r.capability in ("plugins", "mcp", "instructions"))


def test_disabled_plugin_is_never_re_added(codex_env):
    _home, state, _clone = codex_env
    _converge()
    s = json.loads(Path(state).read_text())
    s["installed"]["extra@agnes"]["enabled"] = False
    Path(state).write_text(json.dumps(s))
    before = len(_argv(state))
    rep = _converge()
    assert ["plugin", "add", "extra@agnes"] not in _args(state)[before:]
    assert any(r.capability == "plugins" and r.state == "drifted" and "disabled by user" in r.detail for r in rep.rows)


def test_stale_plugin_is_re_added_and_prune_removes(codex_env, monkeypatch):
    _home, state, _clone = codex_env
    _converge()
    monkeypatch.setattr(
        "cli.commands.refresh_marketplace._read_marketplace_plugin_versions", lambda: {"agnes-analyst": "1.1.0"}
    )
    before = len(_argv(state))
    _converge()
    tail = _args(state)[before:]
    assert ["plugin", "add", "agnes-analyst@agnes"] in tail and ["plugin", "remove", "extra@agnes"] in tail


def test_override_file_wins_and_other_tables_survive(codex_env):
    home, _state, _clone = codex_env
    (home / ".codex/AGENTS.override.md").write_text("mine\n")
    (home / ".codex/config.toml").write_text('# keep\n[mcp_servers.other]\ncommand = "/x"\n')
    _converge(mcp_required=True)
    assert "<!-- agnes:begin -->" in (home / ".codex/AGENTS.override.md").read_text()
    assert not (home / ".codex/AGENTS.md").exists()
    text = (home / ".codex/config.toml").read_text()
    assert text.startswith("# keep\n[mcp_servers.other]")
    assert tomllib.loads(text)["mcp_servers"]["agnes"]["required"] is True


def test_whitespace_only_override_counts_as_empty(codex_env):
    home, _state, _clone = codex_env
    (home / ".codex/AGENTS.override.md").write_text("  \n\n")
    _converge()
    assert "<!-- agnes:begin -->" in (home / ".codex/AGENTS.md").read_text()
    assert (home / ".codex/AGENTS.override.md").read_text() == "  \n\n"


def test_unparsable_config_is_reported_not_rewritten(codex_env):
    home, _state, _clone = codex_env
    (home / ".codex/config.toml").write_text("[broken\n")
    rep = _converge()
    assert (home / ".codex/config.toml").read_text() == "[broken\n"
    assert any(r.capability == "mcp" and r.state == "unknown" and "parse" in r.detail for r in rep.rows)


def test_foreign_mcp_table_is_left_unless_forced(codex_env):
    home, _state, _clone = codex_env
    (home / ".codex/config.toml").write_text('[mcp_servers.agnes]\ncommand = "/usr/bin/other"\n')
    rep = _converge()
    assert "/usr/bin/other" in (home / ".codex/config.toml").read_text()
    assert next(r for r in rep.rows if r.capability == "mcp").state == "drifted"
    _converge(force=True)
    assert tomllib.loads((home / ".codex/config.toml").read_text())["mcp_servers"]["agnes"]["args"] == ["mcp"]


def test_mcp_table_registered_as_the_cli_module_script_is_repaired(codex_env, tmp_path):
    home, _state, _clone = codex_env
    script = tmp_path / "venv" / "lib" / "site-packages" / "cli" / "main.py"
    script.parent.mkdir(parents=True)
    script.write_text("")
    (home / ".codex/config.toml").write_text(f'[mcp_servers.agnes]\ncommand = "{script}"\nargs = ["mcp"]\n')
    _converge()
    entry = tomllib.loads((home / ".codex/config.toml").read_text())["mcp_servers"]["agnes"]
    assert entry["command"] == str(tmp_path / "bin" / "agnes")


def test_remove_global_reverts_exactly(codex_env):
    home, state, _clone = codex_env
    (home / ".codex/config.toml").write_text('# keep\n[mcp_servers.other]\ncommand = "/x"\n')
    _converge()
    from cli import clients

    rep = clients.get("codex").remove_global()
    assert not rep.errors
    agents = home / ".codex/AGENTS.md"
    assert not agents.exists() or "<!-- agnes:begin -->" not in agents.read_text()
    config = (home / ".codex/config.toml").read_text()
    assert "mcp_servers.agnes" not in config and "[mcp_servers.other]" in config
    assert ["plugin", "remove", "extra@agnes"] in _args(state)
    assert ["plugin", "marketplace", "remove", "agnes"] not in _args(state)


def test_remove_global_takes_back_the_workspace_root_marker(codex_env):
    home, _state, _clone = codex_env
    from cli import clients
    from cli.clients import _codex_workspace

    config = home / ".codex/config.toml"
    config.write_text('model = "mine"\n')
    _codex_workspace.ensure_root_marker(config)
    rep = clients.get("codex").remove_global()
    assert not rep.errors
    assert any(r.capability == "project-root-markers" and r.state == "removed" for r in rep.rows)
    assert "project_root_markers" not in tomllib.loads(config.read_text())
    assert tomllib.loads(config.read_text())["model"] == "mine"


def test_status_reports_ok_after_converge_and_drift_after_edit(codex_env):
    home, _state, _clone = codex_env
    _converge()
    from cli import clients

    rows = {r.capability: r.state for r in clients.get("codex").status_global()}
    assert rows["plugins"] == "ok" and rows["mcp"] == "ok" and rows["instructions"] == "ok"
    (home / ".codex/config.toml").write_text('[mcp_servers.agnes]\ncommand = "/usr/bin/other"\n')
    rows = {r.capability: r.state for r in clients.get("codex").status_global()}
    assert rows["mcp"] == "drifted"


def test_unreadable_clone_is_unknown_with_repair_hint(codex_env, monkeypatch):
    monkeypatch.setattr("cli.commands.refresh_marketplace._read_marketplace_plugin_versions", lambda: None)
    rep = _converge()
    row = next(r for r in rep.rows if r.capability == "plugins")
    assert row.state == "unknown" and "refresh-marketplace" in row.hint


def test_cli_access_writes_the_block_into_the_user_config(codex_env, monkeypatch):
    home, _state, _clone = codex_env
    monkeypatch.setenv("AGNES_SERVER", "https://agnes.example.com:8443")
    rep = _converge(cli_access=True)
    row = next(r for r in rep.rows if r.capability == "cli_access")
    assert row.state == "ok"
    cfg = tomllib.loads((home / ".codex/config.toml").read_text())
    assert cfg["features"]["network_proxy"]["domains"] == {"agnes.example.com:8443": "allow"}
    assert cfg["sandbox_workspace_write"]["network_access"] is True


def test_no_cli_access_takes_the_grant_back(codex_env):
    home, _state, _clone = codex_env
    (home / ".codex/config.toml").write_text('model = "x"\n')
    _converge(cli_access=True)
    rep = _converge(cli_access=False)
    row = next(r for r in rep.rows if r.capability == "cli_access")
    assert row.state == "removed"
    cfg = tomllib.loads((home / ".codex/config.toml").read_text())
    assert "sandbox_workspace_write" not in cfg and "network_proxy" not in cfg.get("features", {})
    assert not [r for r in _converge(cli_access=False).rows if r.capability == "cli_access"]


def test_remove_global_takes_the_grant_back(codex_env):
    home, _state, _clone = codex_env
    _converge(cli_access=True)
    from cli import clients

    rep = clients.get("codex").remove_global()
    assert any(r.capability == "cli_access" and r.state == "removed" for r in rep.rows)
    cfg = tomllib.loads((home / ".codex/config.toml").read_text())
    assert "sandbox_workspace_write" not in cfg and "network_proxy" not in cfg.get("features", {})


def test_a_server_change_replaces_the_allowed_host(codex_env, monkeypatch):
    home, _state, _clone = codex_env
    _converge(cli_access=True)
    monkeypatch.setenv("AGNES_SERVER", "https://new.example.com")
    _converge(cli_access=True)
    cfg = tomllib.loads((home / ".codex/config.toml").read_text())
    assert cfg["features"]["network_proxy"]["domains"] == {"new.example.com": "allow"}


def test_status_reports_cli_access_and_its_drift(codex_env):
    home, _state, _clone = codex_env
    from cli import clients
    from cli.config import save_config

    def access_row():
        return next(r for r in clients.get("codex").status_global() if r.capability == "cli_access")

    assert access_row().state == "disabled"
    save_config({"codex_cli_access": True})
    _converge(cli_access=True)
    assert access_row().state == "ok"
    text = (home / ".codex/config.toml").read_text()
    start = text.index("[features.network_proxy]")
    (home / ".codex/config.toml").write_text(text[:start])
    assert access_row().state == "drifted"


def test_codex_not_installed_is_one_missing_row(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    from cli import clients
    from cli.clients import codex

    monkeypatch.setattr(codex, "_app_bundled_codex", list)
    rows = clients.get("codex").status_global()
    assert len(rows) == 1 and rows[0].state == "missing" and "not found" in rows[0].detail
    rep = clients.get("codex").converge_global(want_hook=False, cli_access=False, mcp_required=False, force=False)
    assert [r.state for r in rep.rows] == ["missing"]


def test_detect_reports_version_and_home(codex_env):
    home, _state, _clone = codex_env
    from cli import clients

    found = clients.get("codex").detect()
    assert found is not None and found.version == "0.159.2" and found.config_home == home / ".codex"


def test_hooks_plugin_is_rendered_installed_and_reported_awaiting_review(codex_env):
    home, state, _clone = codex_env
    rep = _converge(want_hook=True)
    root = home / ".agnes/codex-marketplace"
    hooks = json.loads((root / "plugins/agnes-hooks/hooks/hooks.json").read_text())
    assert hooks["hooks"]["SessionStart"][0]["hooks"][0]["command"] == "agnes hook session-start --client codex"
    assert hooks["hooks"]["SessionEnd"][0]["hooks"][0]["timeout"] == 3
    assert ["plugin", "marketplace", "add", str(root)] in _args(state)
    assert ["plugin", "add", "agnes-hooks@agnes-local"] in _args(state)
    row = next(r for r in rep.rows if r.capability == "hooks")
    assert row.state == "awaiting_review" and "/hooks" in row.hint


def test_hooks_reported_ok_once_trusted(codex_env):
    _home, state, _clone = codex_env
    from cli import clients

    _converge(want_hook=True)
    s = json.loads(Path(state).read_text())
    s["hooks_trust"] = "trusted"
    Path(state).write_text(json.dumps(s))
    assert next(r for r in clients.get("codex").status_global() if r.capability == "hooks").state == "ok"


def test_modified_hook_is_awaiting_review_again(codex_env):
    _home, state, _clone = codex_env
    from cli import clients

    _converge(want_hook=True)
    s = json.loads(Path(state).read_text())
    s["hooks_trust"] = "modified"
    Path(state).write_text(json.dumps(s))
    row = next(r for r in clients.get("codex").status_global() if r.capability == "hooks")
    assert row.state == "awaiting_review" and "changed" in row.detail


def test_second_converge_does_not_re_add_the_hooks_plugin(codex_env):
    _home, state, _clone = codex_env
    _converge(want_hook=True)
    before = len(_argv(state))
    _converge(want_hook=True)
    assert ["plugin", "add", "agnes-hooks@agnes-local"] not in _args(state)[before:]


def test_disabled_hooks_plugin_is_not_re_added(codex_env):
    _home, state, _clone = codex_env
    _converge(want_hook=True)
    s = json.loads(Path(state).read_text())
    s["installed"]["agnes-hooks@agnes-local"]["enabled"] = False
    Path(state).write_text(json.dumps(s))
    before = len(_argv(state))
    rep = _converge(want_hook=True)
    assert ["plugin", "add", "agnes-hooks@agnes-local"] not in _args(state)[before:]
    assert next(r for r in rep.rows if r.capability == "hooks").state == "drifted"


def test_no_hook_removes_a_previously_installed_hooks_plugin(codex_env):
    _home, state, _clone = codex_env
    _converge(want_hook=True)
    rep = _converge(want_hook=False)
    assert ["plugin", "remove", "agnes-hooks@agnes-local"] in _args(state)
    assert next(r for r in rep.rows if r.capability == "hooks").state == "ok"


def test_hooks_without_the_plugin_are_missing(codex_env):
    from cli import clients

    _converge()
    assert next(r for r in clients.get("codex").status_global() if r.capability == "hooks").state in (
        "missing",
        "disabled",
    )


def test_app_server_failure_is_unknown(codex_env, monkeypatch):
    from cli import clients

    _converge(want_hook=True)
    monkeypatch.setattr("cli.clients.codex._app_server_hooks", lambda cwd: None)
    assert next(r for r in clients.get("codex").status_global() if r.capability == "hooks").state == "unknown"


def test_remove_global_removes_the_hooks_plugin_and_leaves_marketplaces(codex_env):
    _home, state, _clone = codex_env
    from cli import clients

    _converge(want_hook=True)
    clients.get("codex").remove_global()
    assert ["plugin", "remove", "agnes-hooks@agnes-local"] in _args(state)
    assert not [a for a in _args(state) if a[:3] == ["plugin", "marketplace", "remove"]]


def test_rendering_is_idempotent_so_the_hook_hash_is_stable(codex_env):
    home, _state, _clone = codex_env
    from cli.clients._codex_hooks_plugin import render_hooks_marketplace

    root = home / ".agnes/codex-marketplace"
    hooks_file = root / "plugins/agnes-hooks/hooks/hooks.json"
    render_hooks_marketplace(root)
    m1 = hooks_file.stat().st_mtime_ns
    render_hooks_marketplace(root)
    assert hooks_file.stat().st_mtime_ns == m1


def test_doctor_lists_enabled_codex_rows(codex_env, monkeypatch):
    from cli.commands import doctor

    _converge(want_hook=True)
    monkeypatch.setattr("cli.clients.enabled_clients", lambda: ["claude-code", "codex"])
    rows = doctor._collect_clients()
    assert any(r["client"] == "codex" and r["capability"] == "hooks" and r["state"] == "awaiting_review" for r in rows)


def test_expected_version_comes_from_plugin_json_when_the_clone_has_it(codex_env):
    home, state, clone = codex_env
    (clone / "plugins" / "a" / ".claude-plugin").mkdir(parents=True)
    (clone / "plugins" / "a" / ".claude-plugin" / "plugin.json").write_text(
        json.dumps({"name": "agnes-analyst", "version": "1.2.3"})
    )
    for folder, version in ((".claude-plugin", "2.0.0"), (".codex-plugin", "2.1.0")):
        (clone / "plugins" / "b" / folder).mkdir(parents=True)
        (clone / "plugins" / "b" / folder / "plugin.json").write_text(json.dumps({"name": "extra", "version": version}))
    from cli.clients import codex as C

    assert C._expected_versions({"agnes-analyst": "1.0.0", "extra": "2.0.0"}) == {
        "agnes-analyst": "1.2.3",
        "extra": "2.1.0",
    }


def _fail_add(state, pid, message):
    Path(state).write_text(json.dumps({"marketplaces": {}, "installed": {}, "add_errors": {pid: message}}))


def test_update_global_stays_ok_when_codex_refuses_a_plugin_manifest(codex_env, tmp_path):
    import cli.commands.update as update_module

    _home, state, clone = codex_env
    (tmp_path / "cfg").mkdir(exist_ok=True)
    (tmp_path / "cfg" / "config.yaml").write_text("global_scope: true\nclients: [codex]\n")
    (clone / ".git").mkdir()
    (clone / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    noise = "WARN codex_core::plugins: " + "x" * 300
    _fail_add(
        state,
        "extra@agnes",
        f"{noise}\nError: missing or invalid plugin.json\n\nCaused by:\n    missing or invalid plugin.json",
    )
    report: list[dict] = []
    update_module._step_global(report=report, quiet=True)
    assert report[0]["status"] == "ok"
    assert "codex/plugins=drifted" in report[0]["detail"] and "extra@agnes" in report[0]["detail"]
    assert "agnes-analyst@agnes" in json.loads(Path(state).read_text())["installed"]
    assert next(r for r in _converge().rows if r.capability == "plugins").hint


def test_a_codex_add_failure_not_about_the_manifest_is_still_an_error(codex_env):
    _home, state, _clone = codex_env
    _fail_add(state, "extra@agnes", "Error: failed to write plugin cache: Permission denied")
    row = next(r for r in _converge().rows if r.capability == "plugins")
    assert row.state == "error" and "Permission denied" in row.detail


LOCAL_TOOLS = [
    "query",
    "query_local",
    "pull",
    "snapshot_create",
    "snapshot_list",
    "snapshot_drop",
    "disk_info",
    "skills_show",
    "server_info",
    "catalog",
    "schema",
    "describe",
]


def _config(home):
    return tomllib.loads((home / ".codex/config.toml").read_text())


def test_converge_writes_the_hosted_http_table_and_limits_the_stdio_tools(codex_env):
    home, _state, _clone = codex_env
    rep = _converge()
    servers = _config(home)["mcp_servers"]
    http = servers["agnes_server"]
    assert http["url"] == "https://agnes.example.com/api/mcp/http"
    assert http["http_headers_helper"].endswith(" mcp headers")
    assert http["startup_timeout_sec"] == 30
    assert "bearer_token" not in http and "http_headers" not in http
    assert servers["agnes"]["enabled_tools"] == LOCAL_TOOLS
    assert next(r for r in rep.rows if r.capability == "mcp_server").state == "ok"


def test_the_http_table_leaves_other_tables_untouched(codex_env):
    home, _state, _clone = codex_env
    (home / ".codex/config.toml").write_text('# keep\n[mcp_servers.other]\ncommand = "/x"\n')
    _converge()
    text = (home / ".codex/config.toml").read_text()
    assert text.startswith('# keep\n[mcp_servers.other]\ncommand = "/x"\n')


def test_the_headers_helper_is_shell_quoted_when_the_launcher_has_spaces(codex_env, monkeypatch, tmp_path):
    home, _state, _clone = codex_env
    spaced = tmp_path / "my bin" / "agnes"
    spaced.parent.mkdir()
    spaced.write_text("#!/bin/sh\nexit 0\n")
    spaced.chmod(0o755)
    monkeypatch.setattr("cli.commands.global_scope._agnes_binary", lambda: str(spaced))
    _converge()
    helper = _config(home)["mcp_servers"]["agnes_server"]["http_headers_helper"]
    assert helper == f"'{spaced}' mcp headers"


def test_no_server_configured_writes_no_http_table(codex_env, monkeypatch):
    home, _state, _clone = codex_env
    monkeypatch.delenv("AGNES_SERVER")
    rep = _converge()
    row = next(r for r in rep.rows if r.capability == "mcp_server")
    assert row.state == "missing" and "agnes auth login" in row.hint
    assert "agnes_server" not in _config(home)["mcp_servers"]


def test_second_converge_leaves_the_http_table_unchanged(codex_env):
    home, _state, _clone = codex_env
    _converge()
    before = (home / ".codex/config.toml").read_text()
    rep = _converge()
    assert (home / ".codex/config.toml").read_text() == before
    assert next(r for r in rep.rows if r.capability == "mcp_server").detail == "unchanged"


def test_status_reports_the_http_table_and_its_drift(codex_env):
    home, _state, _clone = codex_env
    from cli import clients

    _converge()
    rows = {r.capability: r.state for r in clients.get("codex").status_global()}
    assert rows["mcp_server"] == "ok"
    path = home / ".codex/config.toml"
    path.write_text(path.read_text().replace("/api/mcp/http", "/elsewhere"))
    rows = {r.capability: r.state for r in clients.get("codex").status_global()}
    assert rows["mcp_server"] == "drifted"
    _converge()
    rows = {r.capability: r.state for r in clients.get("codex").status_global()}
    assert rows["mcp_server"] == "ok"


def test_a_foreign_http_table_is_left_unless_forced(codex_env):
    home, _state, _clone = codex_env
    (home / ".codex/config.toml").write_text('[mcp_servers.agnes_server]\nurl = "https://other.example/mcp"\n')
    rep = _converge()
    assert _config(home)["mcp_servers"]["agnes_server"]["url"] == "https://other.example/mcp"
    assert next(r for r in rep.rows if r.capability == "mcp_server").state == "drifted"
    _converge(force=True)
    assert _config(home)["mcp_servers"]["agnes_server"]["url"].endswith("/api/mcp/http")


def test_the_connector_from_the_connect_page_is_taken_over_by_the_full_setup(codex_env):
    home, _state, _clone = codex_env
    _converge()
    url = _config(home)["mcp_servers"]["agnes_server"]["url"]
    (home / ".codex/config.toml").write_text(f'[mcp_servers.agnes_server]\nurl = "{url}"\n')
    rep = _converge()
    assert next(r for r in rep.rows if r.capability == "mcp_server").state == "ok"
    entry = _config(home)["mcp_servers"]["agnes_server"]
    assert entry["url"] == url and entry["http_headers_helper"].endswith(" mcp headers")
    assert "agnes" in _config(home)["mcp_servers"]


def test_editing_enabled_tools_is_drift_and_converge_restores_it(codex_env):
    home, _state, _clone = codex_env
    from cli import clients

    _converge()
    path = home / ".codex/config.toml"
    path.write_text(path.read_text().replace('"describe"]', '"describe", "metrics_list"]'))
    rows = {r.capability: r.state for r in clients.get("codex").status_global()}
    assert rows["mcp"] == "drifted"
    _converge()
    assert _config(home)["mcp_servers"]["agnes"]["enabled_tools"] == LOCAL_TOOLS


def test_remove_global_removes_both_tables(codex_env):
    home, _state, _clone = codex_env
    from cli import clients

    _converge()
    rep = clients.get("codex").remove_global()
    assert not rep.errors
    assert "mcp_servers" not in _config(home) or not set(_config(home)["mcp_servers"]) & {"agnes", "agnes_server"}
    assert next(r for r in rep.rows if r.capability == "mcp_server").state == "removed"


def test_local_tools_are_all_stdio_server_tools():
    from cli.clients import codex as C
    from cli.mcp import server

    registered = set(server._registered_tool_names())
    assert {"catalog", "schema", "describe"} <= set(C.LOCAL_TOOLS)
    assert set(C.LOCAL_TOOLS) <= registered


@pytest.mark.parametrize(
    ("platform", "launcher", "expected"),
    [
        ("win32", r"C:\Users\u\.local\bin\agnes.EXE", r"C:\Users\u\.local\bin\agnes.EXE mcp headers"),
        ("win32", r"C:\Users\my user\bin\agnes.EXE", r'"C:\Users\my user\bin\agnes.EXE" mcp headers'),
        ("linux", "/opt/my bin/agnes", "'/opt/my bin/agnes' mcp headers"),
    ],
)
def test_headers_helper_quotes_the_launcher_per_platform(codex_env, monkeypatch, platform, launcher, expected):
    from cli.clients import codex as C

    monkeypatch.setattr(C.sys, "platform", platform)
    monkeypatch.setattr(C, "_launcher", lambda: launcher)
    assert C._headers_helper() == expected


def test_windows_headers_helper_written_is_not_seen_as_drift(codex_env, monkeypatch):
    from cli.clients import codex as C

    monkeypatch.setattr(C.sys, "platform", "win32")
    monkeypatch.setattr(C, "_launcher", lambda: r"C:\Users\u\.local\bin\agnes.EXE")
    body = C._server_body("https://agnes.example.com/api/mcp/http")
    entry = tomllib.loads(body)
    assert entry["http_headers_helper"] == C._headers_helper()
    assert C._server_is_ours(entry)


def test_app_server_probe_uses_group_helpers(codex_env, monkeypatch, tmp_path):
    from cli.clients import codex as C

    monkeypatch.setattr("src.process_group.sys.platform", "win32")
    monkeypatch.delattr(C.os, "killpg", raising=False)
    seen = {}

    class _P:
        pid = 9
        stdin = None
        stdout = iter(())

        def wait(self, timeout=None):
            return 0

    def fake_popen(cmd, **kw):
        seen.update(kw)
        raise OSError("no codex")

    monkeypatch.setattr(C, "_codex_cmd", lambda: ["codex"])
    monkeypatch.setattr(C.subprocess, "Popen", fake_popen)
    assert C._app_server_hooks(tmp_path) is None
    assert seen["creationflags"] == 0x00000200
    assert "start_new_session" not in seen
