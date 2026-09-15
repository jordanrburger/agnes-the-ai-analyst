"""agnes auth status|login|logout and the shared typed errors (spec §5.8)."""

import json
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import httpx
import jwt as pyjwt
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


def _token_with_jti(jti: str = "tok-abc123", **claims) -> str:
    payload = {"email": "a@example.com", "jti": jti, **claims}
    return pyjwt.encode(payload, "test-secret", algorithm="HS256")


def _json_response(status_code: int, body: dict, url: str = "http://example.test/x") -> httpx.Response:
    return httpx.Response(status_code, json=body, request=httpx.Request("GET", url))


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


# ---------------------------------------------------------------------------
# `logout` — I-4 (local-first ordering, 5s timeout) and I-5 (real helpers)
# ---------------------------------------------------------------------------


def test_logout_reports_whether_the_server_token_was_revoked(monkeypatch):
    monkeypatch.setattr("cli.commands.auth._revoke_server_token", lambda token: False)
    body = json.loads(runner.invoke(app, ["auth", "logout", "--json"]).stdout)
    assert body["signed_out"] is True
    assert body["server_token_revoked"] is False


def test_logout_reports_a_successful_server_side_revoke(monkeypatch):
    monkeypatch.setattr("cli.commands.auth._revoke_server_token", lambda token: True)
    body = json.loads(runner.invoke(app, ["auth", "logout", "--json"]).stdout)
    assert body["signed_out"] is True
    assert body["server_token_revoked"] is True


def test_logout_human_output_notes_an_unconfirmed_revoke(monkeypatch):
    monkeypatch.setattr("cli.commands.auth._revoke_server_token", lambda token: False)
    result = runner.invoke(app, ["auth", "logout"])
    assert result.exit_code == 0
    assert "Logged out." in result.output
    assert "not confirmed" in result.output.lower()


def test_logout_clears_the_local_token(monkeypatch):
    """`logout` must clear the local token file regardless of whether the
    server-side revoke succeeds — the LOCAL sign-out is unconditional."""
    calls: list[bool] = []
    monkeypatch.setattr("cli.commands.auth._revoke_server_token", lambda token: False)
    monkeypatch.setattr("cli.commands.auth.clear_token", lambda: calls.append(True))
    runner.invoke(app, ["auth", "logout", "--json"])
    assert calls == [True]


def test_logout_clears_local_token_before_attempting_the_server_revoke(monkeypatch):
    """task-9 review I-4: the local file must be gone BEFORE the network
    call starts, so a Ctrl-C during the revoke can never leave the machine
    still signed in locally. Verified by call order, not just "both
    happened"."""
    order: list[str] = []
    monkeypatch.setattr("cli.commands.auth.clear_token", lambda: order.append("clear_token"))

    def _revoke(token):
        order.append("revoke_server_token")
        return False

    monkeypatch.setattr("cli.commands.auth._revoke_server_token", _revoke)
    runner.invoke(app, ["auth", "logout", "--json"])
    assert order == ["clear_token", "revoke_server_token"]


def test_logout_a_keyboard_interrupt_during_the_revoke_leaves_the_token_cleared(monkeypatch):
    """task-9 review I-4: even when the best-effort server call is
    interrupted (Ctrl-C — not caught by `_revoke_server_token`'s own
    `except Exception`), the local token file is already gone by the time
    that happens."""
    cleared: list[bool] = []
    monkeypatch.setattr("cli.commands.auth.clear_token", lambda: cleared.append(True))

    def _revoke(token):
        assert cleared == [True], "the local token must already be cleared before the revoke runs"
        raise KeyboardInterrupt()

    monkeypatch.setattr("cli.commands.auth._revoke_server_token", _revoke)
    result = runner.invoke(app, ["auth", "logout", "--json"])
    assert cleared == [True]
    # CliRunner surfaces an uncaught KeyboardInterrupt as a non-zero exit
    # without a JSON body — the assertion above is what this test is for.
    assert result.exit_code != 0


def test_revoke_server_token_true_on_a_confirmed_204(monkeypatch):
    """Real `_revoke_server_token`, mocked HTTP boundary only (task-9 review
    I-5/I-6): a valid `jti` claim maps to `DELETE /auth/tokens/{jti}`, and a
    204 is the only success signal."""
    from cli.commands.auth import _revoke_server_token

    token = _token_with_jti("tok-xyz")
    with patch("cli.client.api_delete", autospec=True) as mock_delete:
        mock_delete.return_value = httpx.Response(204, request=httpx.Request("DELETE", "http://x/auth/tokens/tok-xyz"))
        assert _revoke_server_token(token) is True
    mock_delete.assert_called_once()
    called_path = mock_delete.call_args.args[0]
    assert called_path == "/auth/tokens/tok-xyz"
    assert mock_delete.call_args.kwargs.get("timeout") == 5.0


def test_revoke_server_token_false_on_a_404(monkeypatch):
    """Already revoked, or predates PATs — not an error, just not a success."""
    from cli.commands.auth import _revoke_server_token

    token = _token_with_jti("tok-gone")
    with patch("cli.client.api_delete", autospec=True) as mock_delete:
        mock_delete.return_value = httpx.Response(404, request=httpx.Request("DELETE", "http://x/auth/tokens/tok-gone"))
        assert _revoke_server_token(token) is False


def test_revoke_server_token_false_when_the_server_is_unreachable(monkeypatch):
    from cli.commands.auth import _revoke_server_token

    token = _token_with_jti("tok-net")
    with patch("cli.client.api_delete", autospec=True) as mock_delete:
        mock_delete.side_effect = httpx.ConnectError("refused")
        assert _revoke_server_token(token) is False


def test_revoke_server_token_false_with_no_jti_claim():
    """A token with no `jti` (should not happen for anything this CLI
    mints, but must degrade safely rather than DELETE-ing a bogus path)."""
    from cli.commands.auth import _revoke_server_token

    token = pyjwt.encode({"email": "a@example.com"}, "secret", algorithm="HS256")
    with patch("cli.client.api_delete", autospec=True) as mock_delete:
        assert _revoke_server_token(token) is False
    mock_delete.assert_not_called()


def test_revoke_server_token_false_with_no_token():
    from cli.commands.auth import _revoke_server_token

    assert _revoke_server_token(None) is False
    assert _revoke_server_token("") is False


def test_revoke_server_token_uses_the_explicit_token_not_the_stored_one(monkeypatch):
    """task-9 review I-4: `logout` calls this AFTER `clear_token()`, so
    `get_token()` would see nothing — the explicit `token` argument must be
    what gets decoded, not a fallback read of the (now-empty) store."""
    from cli.commands.auth import _revoke_server_token

    monkeypatch.setattr("cli.commands.auth.get_token", lambda: None)
    token = _token_with_jti("tok-explicit")
    with patch("cli.client.api_delete", autospec=True) as mock_delete:
        mock_delete.return_value = httpx.Response(
            204, request=httpx.Request("DELETE", "http://x/auth/tokens/tok-explicit")
        )
        assert _revoke_server_token(token) is True


# ---------------------------------------------------------------------------
# `_auth_status_payload` — real helper, mocked HTTP boundary (I-5/I-6)
# ---------------------------------------------------------------------------


def test_auth_status_payload_no_token_is_signed_out_with_no_http_call(monkeypatch):
    from cli.commands.auth import _auth_status_payload

    monkeypatch.setattr("cli.commands.auth.get_token", lambda: None)
    with patch("cli.v2_client.httpx.get", autospec=True) as mock_get:
        payload = _auth_status_payload()
    mock_get.assert_not_called()
    assert payload == {
        "signed_in": False,
        "credential": None,
        "account_id": None,
        "instance_id": None,
        "expires_at": None,
    }


def test_auth_status_payload_success_reads_real_api_me_fields(monkeypatch):
    from cli.commands.auth import _auth_status_payload

    exp = datetime.now(UTC) + timedelta(days=10)
    token = _token_with_jti("tok-1", exp=int(exp.timestamp()))
    monkeypatch.setattr("cli.commands.auth.get_token", lambda: token)
    server_body = {
        "account_id": "u_42",
        "credential": "user_pat",
        "instance": {"id": "i_9", "web_url": "https://agnes.example.com"},
    }
    with patch("cli.v2_client.httpx.get", autospec=True) as mock_get:
        mock_get.return_value = _json_response(200, server_body, "http://example.test/api/me")
        payload = _auth_status_payload()
    assert payload["signed_in"] is True
    assert payload["credential"] == "user_pat"
    assert payload["account_id"] == "u_42"
    assert payload["instance_id"] == "i_9"
    # Local JWT decode, not a server-provided field — /api/me has none.
    assert payload["expires_at"] is not None
    assert payload["expires_at"].startswith(str(exp.year))


def test_auth_status_payload_rejected_credential_is_signed_out(monkeypatch):
    """A REACHABLE server's 401 means this credential no longer works — not
    usefully "signed in" even though a token is still on disk."""
    from cli.commands.auth import _auth_status_payload
    from src.auth_error_literals import MISSING_AUTH_HEADER_DETAIL

    exp = datetime.now(UTC) + timedelta(days=1)
    token = _token_with_jti("tok-2", exp=int(exp.timestamp()))
    monkeypatch.setattr("cli.commands.auth.get_token", lambda: token)
    with patch("cli.v2_client.httpx.get", autospec=True) as mock_get:
        mock_get.return_value = _json_response(401, {"detail": "Token revoked"}, "http://example.test/api/me")
        payload = _auth_status_payload()
    assert payload["signed_in"] is False
    assert payload["credential"] is None
    assert payload["account_id"] is None
    assert payload["instance_id"] is None
    # Local expiry is still informative even for a rejected credential.
    assert payload["expires_at"] is not None
    assert MISSING_AUTH_HEADER_DETAIL != "Token revoked"  # documents the contrast with not_signed_in


def test_auth_status_payload_unreachable_server_stays_signed_in(monkeypatch):
    """A network problem is not the same as a rejection — the locally
    present token still counts as "signed in", with the account fields left
    `None` rather than guessed."""
    from cli.commands.auth import _auth_status_payload

    exp = datetime.now(UTC) + timedelta(days=1)
    token = _token_with_jti("tok-3", exp=int(exp.timestamp()))
    monkeypatch.setattr("cli.commands.auth.get_token", lambda: token)
    with patch("cli.v2_client.httpx.get", autospec=True) as mock_get:
        mock_get.side_effect = httpx.ConnectError("refused")
        payload = _auth_status_payload()
    assert payload["signed_in"] is True
    assert payload["credential"] is None
    assert payload["account_id"] is None
    assert payload["instance_id"] is None
    assert payload["expires_at"] is not None


def test_auth_status_payload_expires_at_is_none_without_an_exp_claim(monkeypatch):
    from cli.commands.auth import _auth_status_payload

    token = _token_with_jti("tok-4")  # no `exp` claim
    monkeypatch.setattr("cli.commands.auth.get_token", lambda: token)
    with patch("cli.v2_client.httpx.get", autospec=True) as mock_get:
        mock_get.return_value = _json_response(
            200,
            {"account_id": "u_1", "credential": "session", "instance": {"id": "i_1"}},
            "http://example.test/api/me",
        )
        payload = _auth_status_payload()
    assert payload["expires_at"] is None


# ---------------------------------------------------------------------------
# `cli.auth_errors` — the shared typed vocabulary itself
# ---------------------------------------------------------------------------


def test_classify_401_missing_header_is_not_signed_in():
    from cli.auth_errors import NotSignedIn, classify_401
    from src.auth_error_literals import MISSING_AUTH_HEADER_DETAIL

    err = classify_401({"detail": MISSING_AUTH_HEADER_DETAIL})
    assert isinstance(err, NotSignedIn)
    assert err.code == "not_signed_in"


def test_classify_401_a_reauth_fixing_detail_is_credential_expired():
    from cli.auth_errors import CredentialExpired, classify_401

    err = classify_401({"detail": "Token revoked"})
    assert isinstance(err, CredentialExpired)
    assert err.code == "credential_expired"
    assert str(err) == "Your credential expired. Run: agnes auth login"


def test_classify_401_a_structural_detail_is_credential_rejected_and_passthrough():
    """task-9 review I-1: a 401 reason re-signing in will not fix gets its
    own code, and the server's own message — never the canned "expired"
    line, which would send the analyst on a retry that fails identically."""
    from cli.auth_errors import CredentialRejected, classify_401

    for detail in (
        "Agent token not valid on this surface",
        "Account deactivated",
        "The token belongs to a different Keboola project than this instance",
    ):
        err = classify_401({"detail": detail})
        assert isinstance(err, CredentialRejected), detail
        assert err.code == "credential_rejected"
        assert str(err) == detail
        assert "agnes auth login" not in str(err)


def test_classify_401_empty_detail_falls_back_to_credential_expired():
    from cli.auth_errors import CredentialExpired, classify_401

    assert isinstance(classify_401({}), CredentialExpired)
    assert isinstance(classify_401(None), CredentialExpired)
    assert isinstance(classify_401({"detail": ""}), CredentialExpired)


def test_emit_json_shape():
    import typer

    from cli.auth_errors import NotSignedIn, emit

    with pytest.raises(typer.Exit):
        emit(NotSignedIn(), as_json=True)


def test_the_server_and_cli_literal_cannot_silently_drift():
    """Pinning test (task-9 brief + review I-2): EVERY server 401 raise site
    for "no credential at all" must read the one shared constant in
    `src/auth_error_literals.py` — never a re-typed copy of the prose,
    anywhere under `app/`. A re-typed literal would still pass a same-value
    `==` check (Python interns short strings) and even a bare "imported
    somewhere in this module" check, so this greps the raw literal itself
    out of every `app/**/*.py` file and asserts it appears nowhere but the
    one file that defines it."""
    import pathlib

    from src.auth_error_literals import MISSING_AUTH_HEADER_DETAIL

    repo_root = pathlib.Path(__file__).resolve().parent.parent
    literal_source = repo_root / "src" / "auth_error_literals.py"
    offenders = []
    for path in (repo_root / "app").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if f'"{MISSING_AUTH_HEADER_DETAIL}"' in text or f"'{MISSING_AUTH_HEADER_DETAIL}'" in text:
            offenders.append(path)
    assert not offenders, f"re-typed literal outside {literal_source}: {offenders}"

    # And every site that raises "no credential at all" for real does import
    # the shared constant — not just contains its name in a docstring.
    for module_name in (
        "app.auth.dependencies",
        "app.api.initial_workspace",
        "app.api.data_apps",
        "app.api.data_apps_proxy",
    ):
        import importlib

        mod = importlib.import_module(module_name)
        assert mod.MISSING_AUTH_HEADER_DETAIL is MISSING_AUTH_HEADER_DETAIL, module_name


def test_v2_client_raises_typed_auth_error_for_401(monkeypatch):
    """`cli/v2_client.py::_raise_for_status` raises the typed error directly
    for a 401 — the interface `agnes library`/`agnes chat` rely on."""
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


def test_v2_client_401_is_also_a_v2_client_error_for_unmigrated_callers():
    """task-9 review C-1: every pre-existing `except V2ClientError` handler
    across the CLI (catalog, connectors, my-stack, MCP tool bodies, ...)
    must keep catching a 401 exactly as before this module existed — so
    `AuthError` must actually satisfy `isinstance(exc, V2ClientError)`, not
    merely resemble one."""
    from cli.v2_client import V2ClientError, _raise_for_status
    from src.auth_error_literals import MISSING_AUTH_HEADER_DETAIL

    resp = httpx.Response(
        401,
        json={"detail": MISSING_AUTH_HEADER_DETAIL},
        request=httpx.Request("GET", "http://example.test/api/v2/catalog"),
    )
    with pytest.raises(V2ClientError) as excinfo:
        _raise_for_status(resp)
    assert excinfo.value.status_code == 401
    # str(exc) must render something readable — a non-migrated command's
    # existing `typer.echo(f"...: {exc}")` still gets a usable message.
    assert str(excinfo.value)


def test_v2_client_403_stays_a_plain_v2_client_error():
    """A 403 (authenticated but forbidden — an RBAC refusal) must NOT be
    reclassified as an auth failure: only 401 means "this credential no
    longer works"."""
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


# ---------------------------------------------------------------------------
# C-1 — a non-migrated command still renders a typed credential error
# ---------------------------------------------------------------------------


def test_catalog_renders_the_typed_message_on_a_mocked_401(monkeypatch):
    """`agnes catalog` never special-cased `AuthError` — it only ever caught
    `V2ClientError`. Because `AuthError` now IS one, this must keep working,
    with the SAME exit code as before this task (task-9 review C-1)."""
    from cli.auth_errors import CredentialExpired

    def _raise(*args, **kwargs):
        raise CredentialExpired()

    monkeypatch.setattr("cli.commands.catalog.api_get_json", _raise)
    result = runner.invoke(app, ["catalog"])
    assert result.exit_code == 5
    assert "Your credential expired. Run: agnes auth login" in result.output


def test_my_stack_show_renders_the_typed_message_on_a_mocked_401(monkeypatch):
    from cli.auth_errors import NotSignedIn

    def _raise(*args, **kwargs):
        raise NotSignedIn()

    monkeypatch.setattr("cli.commands.my_stack.api_get_json", _raise)
    result = runner.invoke(app, ["my-stack", "show"])
    assert result.exit_code == 1
    assert "Not signed in. Run: agnes auth login" in result.output


def test_connectors_list_renders_the_typed_message_on_a_mocked_401(monkeypatch):
    from cli.auth_errors import CredentialExpired

    def _raise(*args, **kwargs):
        raise CredentialExpired()

    monkeypatch.setattr("cli.commands.connectors.api_get_json", _raise)
    result = runner.invoke(app, ["connectors", "list"])
    assert result.exit_code == 1
    assert "Your credential expired. Run: agnes auth login" in result.output


def test_main_wrapper_renders_the_typed_message_for_an_escaping_auth_error(monkeypatch, capsys):
    """task-9 review C-1: `cli/main.py::main()` is the last-resort net for
    any command that does not catch `V2ClientError`/`AuthError` at all — it
    must still print the shared typed message and exit 1 via the SAME
    `emit()` renderer, not "internal CLI error"."""
    import typer

    from cli.auth_errors import NotSignedIn

    def _boom():
        raise NotSignedIn()

    monkeypatch.setattr("cli.main.app", _boom)
    import cli.main

    with pytest.raises(typer.Exit) as excinfo:
        cli.main.main()
    assert excinfo.value.exit_code == 1
    assert "Not signed in. Run: agnes auth login" in capsys.readouterr().err
