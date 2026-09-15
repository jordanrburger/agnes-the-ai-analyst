"""agnes auth status|login|logout and the shared typed errors (spec §5.8)."""

import json

import pytest
from typer.testing import CliRunner

from cli.main import app

runner = CliRunner()


@pytest.fixture(autouse=True)
def _isolated_cli_config(tmp_path, monkeypatch):
    """Every test in this module runs against an isolated CLI config dir and
    a stubbed token — never the developer's real
    `~/.config/agnes/token.json`, and every server-reaching helper is
    monkeypatched per test so no test makes a real HTTP call to localhost."""
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr("cli.commands.auth.get_token", lambda: "test-token")


def test_status_json_shape_when_signed_in(monkeypatch):
    monkeypatch.setattr(
        "cli.commands.auth._auth_status_payload",
        lambda: {
            "signed_in": True,
            "credential": "stack_pat",
            "account_id": "u_1",
            "instance_id": "i_1",
            "expires_at": "2026-12-01T00:00:00+00:00",
        },
    )
    body = json.loads(runner.invoke(app, ["auth", "status", "--json"]).stdout)
    assert set(body) == {"signed_in", "credential", "account_id", "instance_id", "expires_at"}
    assert body["signed_in"] is True


def test_status_json_when_signed_out_is_not_an_error(monkeypatch):
    monkeypatch.setattr(
        "cli.commands.auth._auth_status_payload",
        lambda: {
            "signed_in": False,
            "credential": None,
            "account_id": None,
            "instance_id": None,
            "expires_at": None,
        },
    )
    result = runner.invoke(app, ["auth", "status", "--json"])
    assert result.exit_code == 0, "`status` reports the signed-out state; it does not fail on it"
    assert json.loads(result.stdout)["signed_in"] is False


def test_status_human_output_signed_out(monkeypatch):
    monkeypatch.setattr(
        "cli.commands.auth._auth_status_payload",
        lambda: {
            "signed_in": False,
            "credential": None,
            "account_id": None,
            "instance_id": None,
            "expires_at": None,
        },
    )
    result = runner.invoke(app, ["auth", "status"])
    assert result.exit_code == 0
    assert "Signed in: no" in result.output
    assert "agnes auth login" in result.output


def test_status_human_output_signed_in(monkeypatch):
    monkeypatch.setattr(
        "cli.commands.auth._auth_status_payload",
        lambda: {
            "signed_in": True,
            "credential": "user_pat",
            "account_id": "u_2",
            "instance_id": "i_2",
            "expires_at": "2026-12-01T00:00:00+00:00",
        },
    )
    result = runner.invoke(app, ["auth", "status"])
    assert result.exit_code == 0
    assert "yes" in result.output
    assert "u_2" in result.output
    assert "i_2" in result.output


def test_a_missing_credential_is_the_typed_not_signed_in_error(monkeypatch):
    from cli.auth_errors import NotSignedIn

    def _raise():
        raise NotSignedIn()

    monkeypatch.setattr("cli.commands.auth._fetch_me", _raise)
    result = runner.invoke(app, ["whoami", "--json"])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["error"] == "not_signed_in"


def test_an_expired_credential_is_its_own_code(monkeypatch):
    from cli.auth_errors import CredentialExpired

    def _raise():
        raise CredentialExpired()

    monkeypatch.setattr("cli.commands.auth._fetch_me", _raise)
    result = runner.invoke(app, ["whoami", "--json"])
    assert json.loads(result.stdout)["error"] == "credential_expired"


def test_logout_reports_whether_the_server_token_was_revoked(monkeypatch):
    monkeypatch.setattr("cli.commands.auth._revoke_server_token", lambda: False)
    body = json.loads(runner.invoke(app, ["auth", "logout", "--json"]).stdout)
    assert body["signed_out"] is True
    assert body["server_token_revoked"] is False


def test_logout_reports_a_successful_server_side_revoke(monkeypatch):
    monkeypatch.setattr("cli.commands.auth._revoke_server_token", lambda: True)
    body = json.loads(runner.invoke(app, ["auth", "logout", "--json"]).stdout)
    assert body["signed_out"] is True
    assert body["server_token_revoked"] is True


def test_logout_human_output_notes_an_unconfirmed_revoke(monkeypatch):
    monkeypatch.setattr("cli.commands.auth._revoke_server_token", lambda: False)
    result = runner.invoke(app, ["auth", "logout"])
    assert result.exit_code == 0
    assert "Logged out." in result.output
    assert "could not confirm" in result.output.lower()


def test_logout_clears_the_local_token(monkeypatch):
    """`logout` must clear the local token file regardless of whether the
    server-side revoke succeeds — the LOCAL sign-out is unconditional."""
    calls: list[bool] = []
    monkeypatch.setattr("cli.commands.auth._revoke_server_token", lambda: False)
    monkeypatch.setattr("cli.commands.auth.clear_token", lambda: calls.append(True))
    runner.invoke(app, ["auth", "logout", "--json"])
    assert calls == [True]


# ---------------------------------------------------------------------------
# `cli.auth_errors` — the shared typed vocabulary itself
# ---------------------------------------------------------------------------


def test_classify_401_missing_header_is_not_signed_in():
    from cli.auth_errors import NotSignedIn, classify_401
    from src.auth_error_literals import MISSING_AUTH_HEADER_DETAIL

    err = classify_401({"detail": MISSING_AUTH_HEADER_DETAIL})
    assert isinstance(err, NotSignedIn)
    assert err.code == "not_signed_in"


def test_classify_401_any_other_detail_is_credential_expired():
    from cli.auth_errors import CredentialExpired, classify_401

    err = classify_401({"detail": "Token revoked"})
    assert isinstance(err, CredentialExpired)
    assert err.code == "credential_expired"


def test_emit_json_shape():
    import typer

    from cli.auth_errors import NotSignedIn, emit

    with pytest.raises(typer.Exit):
        emit(NotSignedIn(), as_json=True)


def test_the_server_and_cli_literal_cannot_silently_drift():
    """Pinning test (task-9 brief): `app/auth/dependencies.py` and
    `cli/auth_errors.py` must read the exact same literal for "no credential
    arrived at all" — imported from the one shared constant in
    `src/auth_error_literals.py`, never duplicated as a second string on
    either side."""
    import inspect

    from app.auth import dependencies as server_dependencies
    from src.auth_error_literals import MISSING_AUTH_HEADER_DETAIL

    # The server module must actually reference the shared constant by name
    # in its source, not a copy of the literal string.
    source = inspect.getsource(server_dependencies)
    assert "MISSING_AUTH_HEADER_DETAIL" in source
    assert server_dependencies.MISSING_AUTH_HEADER_DETAIL is MISSING_AUTH_HEADER_DETAIL


def test_v2_client_raises_typed_auth_error_for_401(monkeypatch):
    """`cli/v2_client.py::_raise_for_status` raises the typed error directly
    for a 401 — the interface `agnes library`/`agnes chat` rely on."""
    import httpx

    from cli.auth_errors import AuthError
    from cli.v2_client import _raise_for_status
    from src.auth_error_literals import MISSING_AUTH_HEADER_DETAIL

    resp = httpx.Response(
        401,
        json={"detail": MISSING_AUTH_HEADER_DETAIL},
        request=httpx.Request("GET", "http://example.test/api/me"),
    )
    with pytest.raises(AuthError) as excinfo:
        _raise_for_status(resp)
    assert excinfo.value.code == "not_signed_in"


def test_v2_client_403_stays_a_plain_v2_client_error():
    """A 403 (authenticated but forbidden — an RBAC refusal) must NOT be
    reclassified as an auth failure: only 401 means "this credential no
    longer works"."""
    import httpx

    from cli.v2_client import V2ClientError, _raise_for_status

    resp = httpx.Response(
        403,
        json={"detail": {"error": "admin_only", "message": "Admins only"}},
        request=httpx.Request("GET", "http://example.test/api/library/x/y"),
    )
    with pytest.raises(V2ClientError) as excinfo:
        _raise_for_status(resp)
    assert excinfo.value.status_code == 403


def test_library_maps_a_401_to_the_typed_not_signed_in_error(monkeypatch):
    """`agnes library list` routes a 401 through the SAME `cli.auth_errors`
    vocabulary as `agnes auth`/`agnes chat` — not a fourth, ad hoc mapping."""
    from cli.auth_errors import NotSignedIn

    def _raise(*args, **kwargs):
        raise NotSignedIn()

    monkeypatch.setattr("cli.commands.library.api_get_json", _raise)
    result = runner.invoke(app, ["library", "list", "--json"])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["error"] == "not_signed_in"


def test_chat_maps_a_401_to_the_typed_credential_expired_error(monkeypatch):
    from cli.auth_errors import CredentialExpired

    def _raise(*args, **kwargs):
        raise CredentialExpired()

    monkeypatch.setattr("cli.commands.chat.api_get_json", _raise)
    result = runner.invoke(app, ["chat", "suggestions", "--json"])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["error"] == "credential_expired"
