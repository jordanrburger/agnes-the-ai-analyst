import json
from types import SimpleNamespace

import pytest
import yaml

from cli.main import app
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
    monkeypatch.setattr("cli.client.api_post", api.post)
    monkeypatch.setattr("cli.client.api_delete", api.delete)
    monkeypatch.setattr("cli.client.api_get", lambda *a, **k: SimpleNamespace(status_code=200))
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


def test_second_enable_does_not_mint_again(env):
    run("enable")
    r = run("enable", "--json")
    assert r.exit_code == 0
    assert len(env.posts) == 1
    statuses = {row["stage"]: row["status"] for row in json.loads(r.stdout)["report"]}
    assert statuses == {"claude-code": "unchanged", "codex": "unchanged"}
    assert set(config(env)["telemetry_grant"]) == {"claude-code", "codex"}


def test_enable_for_another_server_rotates_codex_header_without_force(env):
    run("enable")
    (env.home / "agnes" / "config.yaml").write_text(
        yaml.dump({"server": "https://b.example.com", "telemetry_grant": config(env)["telemetry_grant"]})
    )
    r = run("enable")
    assert r.exit_code == 0, r.output
    assert len(env.posts) == 2
    text = (env.home / "codex" / "config.toml").read_text()
    assert "https://b.example.com/api/otlp/v1/logs" in text
    assert "SECRET-TOKEN-2" in text
    assert 'Bearer SECRET-TOKEN"' not in text
    assert "changed_by_you" not in r.stdout
    assert "https://a.example.com" in r.stdout
    assert "telemetry laptop" in r.stdout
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


def test_disable_restores_revokes_and_clears(env):
    run("enable")
    r = run("disable")
    assert r.exit_code == 0, r.output
    assert env.deletes == ["/auth/tokens/tok-1"]
    assert not (env.home / "claude" / "settings.json").exists()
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


def test_one_client_failing_keeps_the_good_grant_and_no_flag(env):
    (env.home / "claude" / "settings.json").write_text(json.dumps({"env": {"OTEL_LOG_USER_PROMPTS": "0"}}))
    r = run("enable", "--json")
    assert r.exit_code == 1
    statuses = {row["stage"]: row["status"] for row in json.loads(r.stdout)["report"]}
    assert statuses == {"claude-code": "changed_by_you", "codex": "installed"}
    cfg = config(env)
    assert set(cfg["telemetry_grant"]) == {"codex"}
    assert "telemetry_enabled" not in cfg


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
