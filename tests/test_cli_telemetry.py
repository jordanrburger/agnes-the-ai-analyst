import json
import os
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest
import typer
import yaml

from cli.main import app
from src.session_telemetry.folder import folder_fingerprint
from tests._cli import CliRunner

SERVER = "https://a.example.com"


class Api:
    def __init__(self):
        self.posts = []
        self.deletes = []
        self.post_status = 201
        self.delete_status = 204
        self.body = None

    def post(self, path, **kw):
        self.posts.append((path, kw))
        n = len(self.posts)
        body = self.body or {
            "id": f"tok-{n}",
            "name": "telemetry laptop",
            "token": "SECRET-TOKEN" if n == 1 else f"SECRET-TOKEN-{n}",
            "expires_at": None,
        }
        return SimpleNamespace(status_code=self.post_status, json=lambda: body, text="")

    def delete(self, path, **kw):
        self.deletes.append(path)
        return SimpleNamespace(status_code=self.delete_status, json=dict, text="")


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "agnes"))
    (tmp_path / "claude").mkdir()
    (tmp_path / "codex").mkdir()
    (tmp_path / "agnes").mkdir()
    (tmp_path / "agnes" / "token.json").write_text(json.dumps({"access_token": "pat", "email": "t@example.com"}))
    (tmp_path / "agnes" / "config.yaml").write_text(f"server: {SERVER}\n")
    monkeypatch.delenv("AGNES_SERVER", raising=False)
    from cli.clients import codex

    monkeypatch.setattr(codex, "_codex_cmd", lambda: ["/bin/true"])
    monkeypatch.setattr(codex, "_run", lambda *a, **k: None)
    api = Api()
    api.probe = 200
    api.probes = []

    def probe(server, token, *, as_json=False):
        api.probes.append((server, token))
        return api.probe

    monkeypatch.setattr("cli.commands.telemetry._probe_token", probe)
    monkeypatch.setattr("cli.client.api_post", api.post)
    monkeypatch.setattr("cli.client.api_delete", api.delete)
    api.gets = []

    def get(*a, **k):
        api.gets.append(a)
        return SimpleNamespace(status_code=200)

    monkeypatch.setattr("cli.client.api_get", get)
    api.home = tmp_path
    return api


def run(*args):
    return CliRunner().invoke(app, ["telemetry", *args])


def config(env):
    return yaml.safe_load((env.home / "agnes" / "config.yaml").read_text())


def test_enable_installs_both_and_saves_record(env):
    r = run("enable")
    assert r.exit_code == 0, r.output
    assert "Prompts, answers and tool content are sent to https://a.example.com" in r.stdout
    cfg = config(env)
    assert cfg["telemetry_enabled"] is True
    assert set(cfg["telemetry_grant"]) == {"claude-code", "codex"}
    assert len(env.posts) == 1
    assert env.posts[0][0] == "/auth/tokens/telemetry"
    from cli.lib import telemetry_token

    assert telemetry_token.load()["token"] == "SECRET-TOKEN"
    assert "SECRET-TOKEN" in (env.home / "codex" / "config.toml").read_text()
    assert "SECRET-TOKEN" not in (env.home / "claude" / "settings.json").read_text()
    assert "SECRET-TOKEN" not in (env.home / "agnes" / "config.yaml").read_text()


def test_second_enable_does_not_mint_again(env):
    run("enable")
    r = run("enable", "--json")
    assert r.exit_code == 0
    assert len(env.posts) == 1
    statuses = {row["stage"]: row["status"] for row in json.loads(r.stdout)["report"]}
    assert statuses == {"claude-code": "unchanged", "codex": "unchanged"}
    assert set(config(env)["telemetry_grant"]) == {"claude-code", "codex"}


def switch_server(env):
    (env.home / "agnes" / "config.yaml").write_text(
        yaml.dump({"server": "https://b.example.com", "telemetry_grant": config(env)["telemetry_grant"]})
    )


def test_enable_for_another_server_refuses_and_changes_nothing(env):
    run("enable")
    switch_server(env)
    codex = (env.home / "codex" / "config.toml").read_bytes()
    r = run("enable")
    assert r.exit_code == 1
    assert "https://a.example.com" in r.output
    assert "agnes telemetry disable" in r.output
    assert "--replace" in r.output
    assert len(env.posts) == 1
    assert (env.home / "codex" / "config.toml").read_bytes() == codex
    from cli.lib import telemetry_token

    assert telemetry_token.load()["server"] == "https://a.example.com"


def test_enable_for_another_server_rotates_codex_header_with_replace(env):
    run("enable")
    switch_server(env)
    r = run("enable", "--replace")
    assert r.exit_code == 0, r.output
    assert len(env.posts) == 2
    text = (env.home / "codex" / "config.toml").read_text()
    assert "https://b.example.com/api/otlp/v1/logs" in text
    assert "SECRET-TOKEN-2" in text
    assert 'Bearer SECRET-TOKEN"' not in text
    assert "changed_by_you" not in r.stdout
    assert "https://a.example.com" in r.stdout
    assert "stays valid on https://a.example.com" in r.stdout
    assert "SECRET-TOKEN" not in r.stdout


def test_codex_not_installed_is_a_row_and_exit_zero(env, monkeypatch):
    from cli.clients import codex

    monkeypatch.setattr(codex, "_codex_cmd", lambda: None)
    monkeypatch.setenv("PATH", "/nonexistent")
    r = run("enable", "--json")
    assert r.exit_code == 0, r.output
    statuses = {row["stage"]: row["status"] for row in json.loads(r.stdout)["report"]}
    assert statuses["codex"] == "not_installed"
    assert statuses["claude-code"] == "installed"
    assert set(config(env)["telemetry_grant"]) == {"claude-code"}


@pytest.mark.parametrize("client", ["claude-code", "codex"])
def test_enable_mints_nothing_when_no_client_can_be_enabled(env, monkeypatch, client):
    from cli.clients import codex

    monkeypatch.setattr("cli.commands.telemetry._claude_installed", lambda: False)
    monkeypatch.setattr(codex, "_codex_cmd", lambda: None)
    r = run("enable", "--client", client)
    assert r.exit_code == 1
    assert env.posts == []
    from cli.lib import telemetry_token

    assert telemetry_token.load() is None


def test_501_writes_nothing_and_exits_one(env):
    env.post_status = 501
    r = run("enable")
    assert r.exit_code == 1
    assert "this server does not support session telemetry" in r.output
    assert not (env.home / "claude" / "settings.json").exists()
    assert not (env.home / "codex" / "config.toml").exists()
    assert not (env.home / "agnes" / "telemetry.json").exists()
    assert "telemetry_enabled" not in config(env)


def test_no_login_exits_one(env, monkeypatch):
    (env.home / "agnes" / "token.json").unlink()
    r = run("enable")
    assert r.exit_code == 1
    assert "agnes auth login" in r.output


def test_user_set_key_is_not_overwritten_without_force(env):
    (env.home / "claude" / "settings.json").write_text(json.dumps({"env": {"OTEL_LOG_USER_PROMPTS": "0"}}))
    r = run("enable", "--client", "claude-code", "--json")
    assert r.exit_code == 1
    assert json.loads(r.stdout)["report"][0]["status"] == "changed_by_you"
    assert "telemetry_enabled" not in config(env)
    r = run("enable", "--client", "claude-code", "--force")
    assert r.exit_code == 0


def test_unknown_client_exits_two(env):
    assert run("enable", "--client", "vim").exit_code == 2


def test_status_never_prints_the_token(env):
    run("enable")
    r = run("status")
    assert r.exit_code == 0
    assert "SECRET-TOKEN" not in r.output
    assert "telemetry laptop" in r.output
    j = run("status", "--json")
    assert "SECRET-TOKEN" not in j.output
    body = json.loads(j.stdout)
    assert body["enabled"] is True
    assert {row["stage"]: row["status"] for row in body["report"]} == {"claude-code": "installed", "codex": "installed"}
    (env.home / "agnes" / "telemetry-headers.json").unlink()
    j = run("status", "--json")
    assert "SECRET-TOKEN" not in j.output
    rows = {row["stage"]: row for row in json.loads(j.stdout)["report"]}
    assert rows["claude-code"]["status"] == "no_token"
    assert "telemetry-headers.json" in rows["claude-code"]["detail"]
    assert rows["codex"]["status"] == "installed"


def test_disable_restores_revokes_and_clears(env):
    run("enable")
    r = run("disable")
    assert r.exit_code == 0, r.output
    assert env.deletes == ["/auth/tokens/tok-1"]
    assert not (env.home / "claude" / "settings.json").exists()
    assert not (env.home / "agnes" / "telemetry-headers.json").exists()
    assert not (env.home / "agnes" / "telemetry-headers.sh").exists()
    assert not (env.home / "codex" / "config.toml").exists()
    assert not (env.home / "agnes" / "telemetry.json").exists()
    cfg = config(env)
    assert cfg["telemetry_enabled"] is None and cfg["telemetry_grant"] is None


def test_disable_keeps_everything_when_a_removal_is_left_behind(env):
    run("enable")
    path = env.home / "claude" / "settings.json"
    data = json.loads(path.read_text())
    data["env"]["OTEL_LOG_USER_PROMPTS"] = "0"
    path.write_text(json.dumps(data))
    r = run("disable")
    assert r.exit_code == 1
    assert "claude-code" in r.output
    assert env.deletes == []
    cfg = config(env)
    assert cfg["telemetry_enabled"] is True
    assert set(cfg["telemetry_grant"]) == {"claude-code"}
    assert (env.home / "agnes" / "telemetry.json").exists()


def test_disable_one_client_keeps_the_flag(env):
    run("enable")
    r = run("disable", "--client", "codex")
    assert r.exit_code == 0
    assert env.deletes == []
    cfg = config(env)
    assert cfg["telemetry_enabled"] is True
    assert set(cfg["telemetry_grant"]) == {"claude-code"}


def test_disable_keeps_record_when_revoke_fails(env):
    run("enable")
    env.delete_status = 500
    r = run("disable")
    assert r.exit_code == 1
    assert (env.home / "agnes" / "telemetry.json").exists()


def test_disable_after_failed_revoke_keeps_removal_and_retries(env):
    run("enable")
    env.delete_status = 500
    r = run("disable")
    assert r.exit_code == 1
    assert "still valid on the server" in r.output
    cfg = config(env)
    assert cfg["telemetry_enabled"] is None
    assert not cfg["telemetry_grant"]
    assert not (env.home / "claude" / "settings.json").exists()
    assert (env.home / "agnes" / "telemetry.json").exists()
    env.delete_status = 204
    r = run("disable")
    assert r.exit_code == 0, r.output
    assert env.deletes == ["/auth/tokens/tok-1", "/auth/tokens/tok-1"]
    assert not (env.home / "agnes" / "telemetry.json").exists()


def test_not_logged_in_json_is_one_object(env):
    (env.home / "agnes" / "token.json").unlink()
    r = run("enable", "--json")
    assert r.exit_code == 1
    body = json.loads(r.stdout)
    assert body["report"][0]["status"] == "error"
    assert "agnes auth login" in body["report"][0]["detail"]


@pytest.mark.parametrize("status", [401, 503])
def test_failed_mint_writes_nothing(env, status):
    env.post_status = status
    r = run("enable")
    assert r.exit_code == 1
    assert not (env.home / "claude" / "settings.json").exists()
    assert not (env.home / "codex" / "config.toml").exists()
    assert not (env.home / "agnes" / "telemetry.json").exists()
    assert "telemetry_grant" not in config(env)


@pytest.mark.parametrize("body", [{"name": "x"}, {"id": "1", "name": "x"}, {"token": "t", "name": "x"}])
def test_malformed_mint_reply_is_an_error_row(env, body):
    env.body = body
    r = run("enable", "--json")
    assert r.exit_code == 1
    assert "Traceback" not in r.output
    assert json.loads(r.stdout)["report"][0]["status"] == "error"
    assert not (env.home / "agnes" / "telemetry.json").exists()


def test_one_client_failing_keeps_the_good_grant_and_sets_the_flag(env):
    (env.home / "claude" / "settings.json").write_text(json.dumps({"env": {"OTEL_LOG_USER_PROMPTS": "0"}}))
    r = run("enable", "--json")
    assert r.exit_code == 1
    statuses = {row["stage"]: row["status"] for row in json.loads(r.stdout)["report"]}
    assert statuses == {"claude-code": "changed_by_you", "codex": "installed"}
    cfg = config(env)
    assert set(cfg["telemetry_grant"]) == {"codex"}
    assert cfg["telemetry_enabled"] is True
    status = run("status")
    assert "content sent" in status.stdout
    assert "telemetry is off" not in status.stdout


def test_disable_json_is_one_object(env):
    run("enable")
    r = run("disable", "--json")
    assert r.exit_code == 0
    assert "report" in json.loads(r.stdout)


def test_second_enable_leaves_files_byte_identical(env):
    run("enable")
    paths = [env.home / "claude" / "settings.json", env.home / "codex" / "config.toml"]
    before = [p.read_bytes() for p in paths]
    run("enable")
    assert [p.read_bytes() for p in paths] == before


def test_status_when_never_enabled(env):
    r = run("status")
    assert r.exit_code == 0
    assert "telemetry is off" in r.stdout
    assert "content sent" not in r.stdout
    j = json.loads(run("status", "--json").stdout)
    assert j["enabled"] is False and j["token_name"] is None


def test_json_emits_one_object(env):
    r = run("enable", "--json")
    assert len(json.loads(r.stdout)["report"]) == 2


def test_disable_after_a_server_change_does_not_revoke_and_keeps_the_record(env):
    run("enable")
    switch_server(env)
    r = run("disable")
    assert r.exit_code == 1
    assert env.deletes == []
    assert "revoked" not in r.stdout.replace("not revoked", "")
    assert "https://a.example.com" in r.output
    assert not (env.home / "claude" / "settings.json").exists()
    assert not (env.home / "codex" / "config.toml").exists()
    from cli.lib import telemetry_token

    assert telemetry_token.load()["token_id"] == "tok-1"


def test_disable_never_prints_revoked_when_the_server_refuses(env):
    run("enable")
    env.delete_status = 403
    r = run("disable")
    assert r.exit_code == 1
    assert "revoked" not in r.stdout.replace("not revoked", "").replace("revoke the token", "")


def test_disable_on_the_matching_server_treats_404_as_revoked(env):
    run("enable")
    env.delete_status = 404
    r = run("disable")
    assert r.exit_code == 0
    assert "revoked" in r.stdout
    assert not (env.home / "agnes" / "telemetry.json").exists()


def test_codex_grant_in_config_yaml_never_holds_the_token(env):
    run("enable")
    text = (env.home / "agnes" / "config.yaml").read_text()
    assert "SECRET-TOKEN" not in text
    assert "<telemetry-token>" in text


def test_a_grant_that_holds_a_token_is_migrated_on_the_next_enable(env):
    run("enable")
    cfg = config(env)
    exporter = "otel.exporter.otlp-http"
    cfg["telemetry_grant"]["codex"]["tables"][exporter] = cfg["telemetry_grant"]["codex"]["tables"][exporter].replace(
        "<telemetry-token>", "SECRET-TOKEN"
    )
    (env.home / "agnes" / "config.yaml").write_text(yaml.dump(cfg))
    assert "SECRET-TOKEN" in (env.home / "agnes" / "config.yaml").read_text()
    r = run("enable")
    assert r.exit_code == 0, r.output
    assert "SECRET-TOKEN" not in (env.home / "agnes" / "config.yaml").read_text()


def test_disable_after_edit_keeps_the_codex_file_owner_only(env):
    run("enable")
    path = env.home / "codex" / "config.toml"
    path.chmod(0o644)
    path.write_text(path.read_text().replace("/api/otlp/v1/logs", "/api/otlp/v1/other"))
    r = run("disable", "--client", "codex")
    assert r.exit_code == 1
    assert (path.stat().st_mode & 0o777) == 0o600
    assert "0600" in r.output


def test_hostname_is_sanitized_to_printable_ascii(env, monkeypatch):
    monkeypatch.setattr("socket.gethostname", lambda: "m\u00e1c\tb\u00f6\u00f6k-" + "x" * 80)
    run("enable")
    device = env.posts[0][1]["json"]["device"]
    assert len(device) <= 60
    assert all(" " <= c <= "~" for c in device)
    assert device.startswith("mcbk-")


def test_hostname_without_printable_characters_falls_back(env, monkeypatch):
    monkeypatch.setattr("socket.gethostname", lambda: "\u00e9\u00e8")
    run("enable")
    assert env.posts[0][1]["json"]["device"] == "device"


def test_non_default_profile_skips_codex(env, monkeypatch):
    monkeypatch.setattr("cli.profile.is_default", lambda: False)
    r = run("enable", "--json")
    rows = {row["stage"]: row for row in json.loads(r.stdout)["report"]}
    assert rows["codex"]["status"] == "skipped"
    assert rows["codex"]["detail"] == "Codex follows only the default agnes profile"
    assert not (env.home / "codex" / "config.toml").exists()
    assert "codex" not in config(env).get("telemetry_grant", {})
    d = run("disable", "--json")
    drows = {row["stage"]: row for row in json.loads(d.stdout)["report"]}
    assert drows["codex"]["status"] == "skipped"


def test_enable_reuses_a_stored_token_the_server_accepts(env):
    run("enable")
    r = run("enable")
    assert r.exit_code == 0, r.output
    assert len(env.posts) == 1
    assert env.probes == [(SERVER, "SECRET-TOKEN")]


def test_enable_mints_again_when_the_stored_token_was_revoked(env):
    run("enable")
    env.probe = 401
    r = run("enable")
    assert r.exit_code == 0, r.output
    assert len(env.posts) == 2
    from cli.lib import telemetry_token

    assert telemetry_token.load()["token"] == "SECRET-TOKEN-2"
    text = (env.home / "codex" / "config.toml").read_text()
    assert "SECRET-TOKEN-2" in text
    assert 'Bearer SECRET-TOKEN"' not in text
    assert "changed_by_you" not in r.stdout
    assert "SECRET-TOKEN" not in r.stdout


@pytest.mark.parametrize("probe", [None, 500, 503])
def test_enable_keeps_the_stored_token_when_the_check_fails(env, probe):
    run("enable")
    env.probe = probe
    r = run("enable")
    assert r.exit_code == 0, r.output
    assert len(env.posts) == 1
    assert "not verified" in r.stdout
    from cli.lib import telemetry_token

    assert telemetry_token.load()["token"] == "SECRET-TOKEN"
    assert "SECRET-TOKEN" not in r.stdout


@pytest.mark.parametrize(
    ("server", "refused"),
    [
        ("http://agnes.example.com", True),
        ("http://10.0.0.5:8000", True),
        ("http://127.0.0.1:8000", False),
        ("http://127.0.0.2:8000", False),
        ("http://[::1]:8000", False),
        ("http://localhost:8000", False),
        ("http://agnes.localhost", False),
        ("https://agnes.example.com", False),
    ],
)
def test_enable_sends_a_token_only_over_https_or_to_this_machine(env, server, refused):
    (env.home / "agnes" / "config.yaml").write_text(f"server: {server}\n")
    result = run("enable", "--json")
    if refused:
        assert result.exit_code == 1
        assert "not HTTPS" in result.stdout
        assert env.posts == []
        assert not (env.home / "claude" / "settings.json").exists()
        assert env.gets == []
    else:
        assert "not HTTPS" not in result.stdout


def test_the_probe_sends_the_telemetry_token_and_stops_on_a_moved_server(monkeypatch):
    import httpx

    from cli.commands import telemetry

    seen = {}
    status = {"code": 401, "headers": {}}

    def handler(request):
        seen["auth"] = request.headers.get("authorization")
        seen["url"] = str(request.url)
        seen["agent"] = request.headers.get("user-agent")
        return httpx.Response(status["code"], headers=status["headers"])

    real = httpx.Client

    def client(*args, **kwargs):
        return real(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(httpx, "Client", client)
    assert telemetry._probe_token("https://a.example.com", "tel-tok", as_json=True) == 401
    assert seen["auth"] == "Bearer tel-tok"
    assert seen["url"] == "https://a.example.com/api/otlp/v1/logs"
    assert seen["agent"].startswith("agnes/")
    status.update(code=308, headers={"location": "https://b.example.com/api/otlp/v1/logs"})
    with pytest.raises(typer.Exit):
        telemetry._probe_token("https://a.example.com", "tel-tok", as_json=True)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX helper script")
def test_claude_reads_the_token_through_a_helper_script_not_the_cli(env, monkeypatch):
    r = run("enable")
    assert r.exit_code == 0, r.output
    header_file = env.home / "agnes" / "telemetry-headers.json"
    helper = env.home / "agnes" / "telemetry-headers.sh"
    assert json.loads(header_file.read_text()) == {"Authorization": "Bearer SECRET-TOKEN"}
    assert header_file.stat().st_mode & 0o777 == 0o600
    settings = json.loads((env.home / "claude" / "settings.json").read_text())
    assert settings["otelHeadersHelper"] == str(helper)
    assert helper.stat().st_mode & 0o777 == 0o700
    shell = [shutil.which("dash")] if shutil.which("dash") else [shutil.which("bash"), "--posix"]
    folder = env.home / "Proj \u011bx" / "sub"
    folder.mkdir(parents=True)
    tools = env.home / "bin"
    tools.mkdir()
    (tools / "cat").symlink_to(shutil.which("cat"))

    def headers_sent(path: str) -> dict:
        done = subprocess.run([*shell, str(helper)], cwd=folder, env={"PATH": path}, capture_output=True, check=True)
        assert done.stderr == b""
        return json.loads(done.stdout)

    token = {"Authorization": "Bearer SECRET-TOKEN"}
    fingerprint = folder_fingerprint(os.path.realpath(folder))
    assert headers_sent(os.environ["PATH"]) == {"X-Agnes-Folder": fingerprint, **token}
    assert headers_sent(str(tools)) == {"X-Agnes-Folder": "unknown", **token}
    header_file.unlink()
    refused = subprocess.run([*shell, str(helper)], cwd=folder, capture_output=True, text=True, check=False)
    assert refused.returncode == 1 and refused.stdout == ""
    assert "Run: agnes telemetry enable" in refused.stderr
    header_file.write_text(json.dumps(token))
    helper.chmod(0o600)
    rows = {row["stage"]: row for row in json.loads(run("status", "--json").stdout)["report"]}
    assert rows["claude-code"]["status"] == "no_token"
    assert "not executable" in rows["claude-code"]["detail"]
    helper.chmod(0o700)

    def helper_exit(**switch: str) -> int:
        environment = {"PATH": os.environ["PATH"], **switch}
        return subprocess.run([*shell, str(helper)], cwd=folder, env=environment, capture_output=True).returncode

    assert helper_exit(AGNES_TELEMETRY="off") == 0
    monkeypatch.setattr("cli.lib.server_features.cached_server_features", lambda: {"telemetry-opt-in"})
    monkeypatch.setattr("cli.lib.server_features.refresh_server_features", lambda: {"telemetry-opt-in"})
    monkeypatch.setattr("cli.lib.telemetry_policy.required_by_server", lambda **_: False)
    opted = run("enable", "--mode", "opt-in", "--client", "claude-code", "--json")
    assert opted.exit_code == 0, opted.output
    assert {r["stage"]: r for r in json.loads(opted.stdout)["report"]}["codex"]["status"] == "removed"
    assert (helper_exit(), helper_exit(AGNES_TELEMETRY="on"), helper_exit(AGNES_TELEMETRY=" ON ")) == (1, 0, 0)
    monkeypatch.chdir(folder)
    assert run("on").exit_code == 0
    assert json.loads((folder / ".claude" / "settings.local.json").read_text())["env"]["AGNES_TELEMETRY"] == "on"
    assert json.loads(run("status", "--json").stdout)["this_folder"]["sends"] is True
    assert run("enable", "--mode", "always").exit_code == 0
    assert (helper_exit(), helper_exit(AGNES_TELEMETRY="off"), helper_exit(AGNES_TELEMETRY="OFF")) == (0, 1, 1)
    monkeypatch.setattr("cli.lib.telemetry_policy.required_by_server", lambda **_: None)
    assert run("enable", "--mode", "opt-in").exit_code != 0
    assert run("off").exit_code != 0
    monkeypatch.setattr("cli.lib.telemetry_policy.required_by_server", lambda **_: True)
    assert run("off").exit_code != 0
    assert helper_exit(AGNES_TELEMETRY="off") == 0
    assert run("enable", "--mode", "opt-in").exit_code != 0
    assert run("enable").exit_code == 0
    assert (helper_exit(), helper_exit(AGNES_TELEMETRY="off")) == (0, 0)
    assert run("off").exit_code != 0


def test_enable_replaces_the_cli_helper_an_earlier_version_recorded(env):
    run("enable")
    legacy = "/home/u/.local/bin/agnes --profile default telemetry headers"
    path = env.home / "claude" / "settings.json"
    data = json.loads(path.read_text())
    data["otelHeadersHelper"] = legacy
    path.write_text(json.dumps(data))
    cfg = config(env)
    cfg["telemetry_grant"]["claude-code"]["otelHeadersHelper"] = legacy
    (env.home / "agnes" / "config.yaml").write_text(yaml.dump(cfg))
    r = run("enable", "--json")
    assert r.exit_code == 0, r.output
    statuses = {row["stage"]: row["status"] for row in json.loads(r.stdout)["report"]}
    assert statuses["claude-code"] == "installed"
    helper = str(env.home / "agnes" / "telemetry-headers.sh")
    assert json.loads(path.read_text())["otelHeadersHelper"] == helper
    assert config(env)["telemetry_grant"]["claude-code"]["otelHeadersHelper"] == helper


def test_a_codex_only_rotation_refreshes_claude_header_only_for_this_server(env):
    run("enable")
    header_file = env.home / "agnes" / "telemetry-headers.json"
    env.probe = 401
    r = run("enable", "--client", "codex")
    assert r.exit_code == 0, r.output
    assert json.loads(header_file.read_text()) == {"Authorization": "Bearer SECRET-TOKEN-2"}
    path = env.home / "claude" / "settings.json"
    data = json.loads(path.read_text())
    data["env"]["OTEL_EXPORTER_OTLP_ENDPOINT"] = "https://collector.example.org/otlp"
    path.write_text(json.dumps(data))
    r = run("enable", "--client", "codex", "--json")
    assert r.exit_code == 0, r.output
    assert len(env.posts) == 3
    assert not header_file.exists()
    rows = {row["stage"]: row for row in json.loads(r.stdout)["report"]}
    assert rows["codex"]["status"] == "installed"
    assert rows["claude-code"]["status"] == "notice"
    assert "withheld while OTEL_EXPORTER_OTLP_ENDPOINT does not point at" in rows["claude-code"]["detail"]
    assert "header file was removed" in rows["claude-code"]["detail"]


def test_status_shows_when_telemetry_last_arrived_and_warns_when_quiet(env, monkeypatch):
    run("enable")
    body = {
        "telemetry_token": True,
        "token_minted_at": "2026-10-01T00:00:00Z",
        "last_received_at": None,
        "quiet": True,
        "quiet_after_hours": 24,
    }
    monkeypatch.setattr(
        "cli.client.api_get",
        lambda path, **kw: SimpleNamespace(status_code=200, json=lambda: body if path == "/api/me/telemetry" else {}),
    )
    r = run("status")
    assert "last received:" in r.stdout
    assert "warning: no session telemetry from you reached the server in the last 24 hours" in r.stdout
    assert json.loads(run("status", "--json").stdout)["quiet"] is True


def _advertise_the_export_policy(env):
    from cli.lib.server_features import TELEMETRY_HONOURS_CONTENT_EXPORT, store_server_features

    store_server_features({"session-gzip", TELEMETRY_HONOURS_CONTENT_EXPORT})


def _workspace_with_policy(env, monkeypatch, *, exported):
    workspace = env.home / "workspace"
    (workspace / ".claude" / "agnes").mkdir(parents=True)
    (workspace / ".claude" / "agnes" / "content-export.json").write_text(
        json.dumps({"session_content_export": exported})
    )
    monkeypatch.chdir(workspace)
    return workspace


def test_status_reports_the_export_policy_of_this_workspace_only(env, monkeypatch):
    _advertise_the_export_policy(env)
    workspace = _workspace_with_policy(env, monkeypatch, exported=False)
    report = json.loads(run("status", "--json").stdout)["content_export"]
    assert report["workspace"] == str(workspace)
    assert report["covers"] == "this-workspace-only"
    assert report["marks_sessions_private"] is True
    assert report["hook_installed"] is False
    assert str(workspace) in run("status").stdout

    monkeypatch.chdir(env.home)
    elsewhere = json.loads(run("status", "--json").stdout)["content_export"]
    assert elsewhere["workspace"] is None and elsewhere["marks_sessions_private"] is False


def test_status_leaves_the_policy_out_while_the_server_does_not_advertise_it(env, monkeypatch):
    workspace = _workspace_with_policy(env, monkeypatch, exported=False)
    assert "content_export" not in json.loads(run("status", "--json").stdout)
    assert str(workspace) not in run("status").stdout
