"""agnes whoami / agnes status — the desktop's bootstrap reads (spec §5.5)."""

import json

from typer.testing import CliRunner

from cli.main import app

runner = CliRunner()

_ME = {
    "account_id": "u_1",
    "name": "Alex Doe",
    "first_name": "Alex",
    "email": "alex@example.com",
    "is_admin": False,
    "admin_elevated": False,
    "credential": "stack_pat",
    "features": {
        "can_chat": True,
        "can_agent_profiles": True,
        "can_news": False,
        "password_auth": False,
        "data_apps": True,
    },
    "brand": {"name": "Agnes"},
    "instance": {"id": "i_1", "web_url": "https://agnes.example.com"},
    "journey": {"started": True, "completed_steps": 5, "total_steps": 6},
}


def test_whoami_json_is_the_server_body(monkeypatch):
    monkeypatch.setattr("cli.commands.auth._fetch_me", lambda: _ME)
    result = runner.invoke(app, ["whoami", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.stdout) == _ME


def test_auth_whoami_is_the_same_command(monkeypatch):
    monkeypatch.setattr("cli.commands.auth._fetch_me", lambda: _ME)
    assert json.loads(runner.invoke(app, ["auth", "whoami", "--json"]).stdout) == _ME


def test_status_json_carries_the_cache_key_fields(monkeypatch):
    monkeypatch.setattr(
        "cli.commands.status._identity_for_status",
        lambda: {"api_url": "https://agnes.example.com", "account_id": "u_1", "instance_id": "i_1"},
    )
    body = json.loads(runner.invoke(app, ["status", "--json"]).stdout)
    assert body["api_url"] == "https://agnes.example.com"
    assert body["account_id"] == "u_1"
    assert body["instance_id"] == "i_1"
