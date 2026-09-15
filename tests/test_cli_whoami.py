"""agnes whoami / agnes status — the desktop's bootstrap reads (spec §5.5)."""

import json

import pytest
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
    "external_identity": None,
}


@pytest.fixture(autouse=True)
def _isolated_cli_config(tmp_path, monkeypatch):
    """Every test in this module runs against an isolated CLI config dir and
    a stubbed token — never the developer's real
    `~/.config/agnes/token.json` (task-7-review C-3), and `_fetch_me`/
    `_identity_for_status` are monkeypatched per test so no test makes a
    real HTTP call to localhost (I-6)."""
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr("cli.commands.auth.get_token", lambda: "test-token")


def test_whoami_json_is_the_server_body(monkeypatch):
    monkeypatch.setattr("cli.commands.auth._fetch_me", lambda: _ME)
    result = runner.invoke(app, ["whoami", "--json"])
    assert result.exit_code == 0
    body = json.loads(result.stdout)
    # `source` is CLI-side enrichment (task-7-review C-1), not part of the
    # server body `_fetch_me` returned verbatim above.
    assert body == {**_ME, "source": "server"}


def test_auth_whoami_is_the_same_command(monkeypatch):
    monkeypatch.setattr("cli.commands.auth._fetch_me", lambda: _ME)
    body = json.loads(runner.invoke(app, ["auth", "whoami", "--json"]).stdout)
    assert body == {**_ME, "source": "server"}


def test_a_reachable_servers_401_is_the_typed_credential_expired_error(monkeypatch):
    """task-7-review C-1: a REACHABLE server's refusal of an existing
    credential (revoked/expired/wrong-instance) must be reported as-is via
    the typed `credential_expired` code — never papered over by falling
    back to the stale local JWT decode."""
    from cli.v2_client import V2ClientError

    def _raise():
        raise V2ClientError(status_code=401, body={"detail": "Invalid or expired token"})

    monkeypatch.setattr("cli.commands.auth._fetch_me", _raise)
    result = runner.invoke(app, ["whoami", "--json"])
    assert result.exit_code == 1
    assert json.loads(result.stdout) == {
        "error": "credential_expired",
        "message": "Your Agnes credential is no longer valid. Run: agnes login",
    }


def test_a_reachable_servers_missing_credential_is_not_signed_in(monkeypatch):
    """The other half of the spec §5.2 vocabulary: the server saying no
    credential arrived at all maps to `not_signed_in`, not
    `credential_expired`."""
    from cli.v2_client import V2ClientError

    def _raise():
        raise V2ClientError(status_code=401, body={"detail": "Missing or invalid Authorization header"})

    monkeypatch.setattr("cli.commands.auth._fetch_me", _raise)
    result = runner.invoke(app, ["whoami", "--json"])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["error"] == "not_signed_in"


def test_an_unreachable_server_falls_back_to_the_cached_token(monkeypatch):
    """task-7-review C-1: ONLY a genuinely unreachable server (a connection
    error or timeout — never a 401/403 from a server that DID answer)
    triggers the offline local-decode fallback, and it must be labelled so
    nothing mistakes it for a live answer."""
    import httpx
    import jwt as pyjwt

    token = pyjwt.encode({"email": "cached@example.com"}, "secret", algorithm="HS256")
    monkeypatch.setattr("cli.commands.auth.get_token", lambda: token)

    def _raise():
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr("cli.commands.auth._fetch_me", _raise)
    monkeypatch.setattr("cli.commands.auth._fetch_external_identity", lambda: None)

    result = runner.invoke(app, ["whoami", "--json"])
    assert result.exit_code == 0
    body = json.loads(result.stdout)
    assert body["source"] == "cached_token"
    assert body["email"] == "cached@example.com"

    human = runner.invoke(app, ["whoami"])
    assert human.exit_code == 0
    assert "Offline (from the cached token)" in human.output


def test_status_json_carries_the_cache_key_fields(monkeypatch):
    monkeypatch.setattr(
        "cli.commands.status._identity_for_status",
        lambda: {"api_url": "https://agnes.example.com", "account_id": "u_1", "instance_id": "i_1"},
    )
    body = json.loads(runner.invoke(app, ["status", "--json"]).stdout)
    assert body["api_url"] == "https://agnes.example.com"
    assert body["account_id"] == "u_1"
    assert body["instance_id"] == "i_1"
