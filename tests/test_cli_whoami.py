"""agnes whoami / agnes status — the desktop's bootstrap reads (spec §5.5)."""

import json

import pytest

from cli.main import app
from tests._cli import CliRunner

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
    assert body == {**_ME, "source": "server", "profile": "default"}


def test_auth_whoami_is_the_same_command(monkeypatch):
    monkeypatch.setattr("cli.commands.auth._fetch_me", lambda: _ME)
    body = json.loads(runner.invoke(app, ["auth", "whoami", "--json"]).stdout)
    assert body == {**_ME, "source": "server", "profile": "default"}


def test_a_reachable_servers_401_is_the_typed_credential_expired_error(monkeypatch):
    """task-7-review C-1: a REACHABLE server's refusal of an existing
    credential (revoked/expired/wrong-instance) must be reported as-is via
    the typed `credential_expired` code — never papered over by falling
    back to the stale local JWT decode.

    A real 401 now arrives as `cli.auth_errors.classify_401`'s own typed
    class (raised directly by `cli/v2_client.py::_raise_for_status`, task-9
    review C-1) rather than a bare `V2ClientError` — so this constructs the
    same way a genuine `/api/me` 401 does, via `classify_401` itself, one
    shared message set (task-9 review I-3)."""
    from cli.auth_errors import classify_401

    def _raise():
        raise classify_401({"detail": "Invalid or expired token"})

    monkeypatch.setattr("cli.commands.auth._fetch_me", _raise)
    result = runner.invoke(app, ["whoami", "--json"])
    assert result.exit_code == 1
    assert json.loads(result.stdout) == {
        "error": "credential_expired",
        "message": "Your credential is invalid or expired. Run: agnes auth login",
    }


def test_a_reachable_servers_missing_credential_is_not_signed_in(monkeypatch):
    """The other half of the spec §5.2 vocabulary: the server saying no
    credential arrived at all maps to `not_signed_in`, not
    `credential_expired`."""
    from cli.auth_errors import classify_401
    from src.auth_error_literals import MISSING_AUTH_HEADER_DETAIL

    def _raise():
        raise classify_401({"detail": MISSING_AUTH_HEADER_DETAIL})

    monkeypatch.setattr("cli.commands.auth._fetch_me", _raise)
    result = runner.invoke(app, ["whoami", "--json"])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["error"] == "not_signed_in"


def test_a_reachable_servers_structural_401_is_credential_rejected(monkeypatch):
    """task-9 review I-1: a 401 for a reason re-signing in will not fix (a
    wrong-surface agent PAT, a deactivated account, ...) is its own third
    code, carrying the server's own message instead of a canned "expired"
    claim that cannot be acted on."""
    from cli.auth_errors import classify_401

    def _raise():
        raise classify_401({"detail": "Agent token not valid on this surface"})

    monkeypatch.setattr("cli.commands.auth._fetch_me", _raise)
    result = runner.invoke(app, ["whoami", "--json"])
    assert result.exit_code == 1
    body = json.loads(result.stdout)
    assert body["error"] == "credential_rejected"
    assert body["message"] == "Agent token not valid on this surface"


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


def _rejected():
    from cli.auth_errors import CredentialRejected

    raise CredentialRejected()


def test_status_asks_to_sign_in_when_the_server_rejects_the_token(monkeypatch):
    monkeypatch.setattr("cli.commands.auth._fetch_me", _rejected)
    human = runner.invoke(app, ["status"])
    assert human.exit_code == 0
    assert "Signed in : no   (run: agnes auth login)" in human.output
    body = json.loads(runner.invoke(app, ["status", "--json"]).stdout)
    assert body["signed_in"] is False and body["account_id"] == ""


def test_status_stays_quiet_about_sign_in_when_the_server_accepts_the_token(monkeypatch):
    monkeypatch.setattr("cli.commands.auth._fetch_me", lambda: _ME)
    human = runner.invoke(app, ["status"])
    assert "Signed in" not in human.output
    body = json.loads(runner.invoke(app, ["status", "--json"]).stdout)
    assert body["signed_in"] is True and body["account_id"] == _ME["account_id"]


def test_status_does_not_claim_signed_out_when_the_server_is_unreachable(monkeypatch):
    def unreachable():
        raise OSError("connection refused")

    monkeypatch.setattr("cli.commands.auth._fetch_me", unreachable)
    human = runner.invoke(app, ["status"])
    assert human.exit_code == 0 and "Signed in" not in human.output


def test_status_in_a_chat_sandbox_does_not_ask_to_sign_in(monkeypatch):
    monkeypatch.setenv("AGNES_SESSION_ID", "sess-1")
    monkeypatch.setattr("cli.commands.auth.get_token", lambda: None)
    monkeypatch.setattr("cli.v2_client.api_get_json", lambda path, **kw: _ME)
    human = runner.invoke(app, ["status"])
    assert human.exit_code == 0 and "Signed in" not in human.output
    body = json.loads(runner.invoke(app, ["status", "--json"]).stdout)
    assert body["signed_in"] is True and body["account_id"] == _ME["account_id"]


def _sandbox_raising(monkeypatch, exc):
    def fail(path, **kw):
        raise exc

    monkeypatch.setenv("AGNES_SESSION_ID", "sess-1")
    monkeypatch.setattr("cli.commands.auth.get_token", lambda: None)
    monkeypatch.setattr("cli.v2_client.api_get_json", fail)


def test_status_in_a_chat_sandbox_with_an_expired_ticket_suggests_a_new_session(monkeypatch):
    from cli.auth_errors import CredentialExpired

    _sandbox_raising(monkeypatch, CredentialExpired())
    human = runner.invoke(app, ["status"])
    assert "start a new session" in human.output and "agnes auth login" not in human.output
    body = json.loads(runner.invoke(app, ["status", "--json"]).stdout)
    assert body["signed_in"] is False and body["brokered"] is True and body["refusal"] is None


def test_status_in_a_chat_sandbox_shows_a_structural_refusal_as_the_server_said_it(monkeypatch):
    from cli.auth_errors import CredentialRejected

    detail = "This account is deactivated."
    _sandbox_raising(monkeypatch, CredentialRejected(detail, body={"detail": detail}))
    human = runner.invoke(app, ["status"])
    assert "This account is deactivated." in human.output
    assert "start a new session" not in human.output and "agnes auth login" not in human.output
    body = json.loads(runner.invoke(app, ["status", "--json"]).stdout)
    assert body["signed_in"] is False and body["refusal"] == "This account is deactivated."


def test_status_in_a_chat_sandbox_treats_a_broker_ticket_code_as_an_expired_session(monkeypatch):
    from cli.auth_errors import classify_401

    _sandbox_raising(monkeypatch, classify_401({"detail": "invalid_or_expired_ticket"}))
    human = runner.invoke(app, ["status"])
    assert "start a new session" in human.output
    body = json.loads(runner.invoke(app, ["status", "--json"]).stdout)
    assert body["signed_in"] is False and body["refusal"] is None
