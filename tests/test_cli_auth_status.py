"""agnes auth status|login|logout and the shared typed errors (spec §5.8)."""

import json
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import httpx
import jwt as pyjwt
import pytest

from cli.main import app
from tests._cli import CliRunner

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
    assert set(body) == {
        "signed_in",
        "credential",
        "account_id",
        "instance_id",
        "expires_at",
        "profile",
        "server",
        "elevation",
    }
    assert body["profile"] == "default"
    assert body["signed_in"] is True


def test_status_json_server_is_the_effective_target_or_null_never_the_localhost_default(monkeypatch, tmp_path):
    monkeypatch.setattr("cli.commands.auth.get_token", lambda: None)
    monkeypatch.delenv("AGNES_SERVER", raising=False)
    unconfigured = json.loads(runner.invoke(app, ["auth", "status", "--json"]).stdout)
    assert unconfigured["server"] is None

    (tmp_path / "config").mkdir(exist_ok=True)
    (tmp_path / "config" / "config.yaml").write_text("server: https://saved.example.com/\n")
    saved = json.loads(runner.invoke(app, ["auth", "status", "--json"]).stdout)
    assert saved["server"] == "https://saved.example.com"

    monkeypatch.setenv("AGNES_SERVER", "https://env.example.com")
    from_env = json.loads(runner.invoke(app, ["auth", "status", "--json"]).stdout)
    assert from_env["server"] == "https://env.example.com"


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
        "verified": None,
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
    assert payload["verified"] is True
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
    assert payload["verified"] is False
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
    assert payload["verified"] is None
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
    result = runner.invoke(app, ["tools", "list"])
    assert result.exit_code == 1
    assert "Your credential expired. Run: agnes auth login" in result.output


def test_main_wrapper_terminates_cleanly_for_an_escaping_auth_error(monkeypatch, capsys):
    """task-9 review C-1 / re-review New-1: `cli/main.py::main()` is the
    last-resort net for any command that does not catch
    `V2ClientError`/`AuthError` at all. `emit()` ends in `raise
    typer.Exit(...)` — a contract every MIGRATED command relies on Click's
    own standalone-mode invocation to convert into a clean process exit, but
    `main()` calls `app()` directly and does NOT run under that machinery,
    so a `typer.Exit` raised from inside this `except` block used to escape
    `main()` itself as an uncaught exception (message printed, THEN a
    traceback). `main()` must catch it and call `sys.exit(...)`, matching
    every sibling handler in the same function — this test asserts on the
    real process boundary (`SystemExit`, not `typer.Exit`) rather than the
    delivered-then-flagged `pytest.raises(typer.Exit)` shape."""
    from cli.auth_errors import NotSignedIn

    def _boom():
        raise NotSignedIn()

    monkeypatch.setattr("cli.main.app", _boom)
    import cli.main

    with pytest.raises(SystemExit) as excinfo:
        cli.main.main()
    assert excinfo.value.code == 1
    assert "Not signed in. Run: agnes auth login" in capsys.readouterr().err


def test_main_wrapper_honours_json_for_an_escaping_auth_error(monkeypatch, capsys):
    """task-9 re-review New-1: the net has no `--json` context from Click
    (it intercepts before any subcommand's own option parsing runs), so it
    reads the raw argv the process was invoked with."""
    import sys

    from cli.auth_errors import CredentialExpired

    def _boom():
        raise CredentialExpired()

    monkeypatch.setattr("cli.main.app", _boom)
    monkeypatch.setattr(sys, "argv", ["agnes", "whoami", "--json"])
    import cli.main

    with pytest.raises(SystemExit) as excinfo:
        cli.main.main()
    assert excinfo.value.code == 1
    out = capsys.readouterr().out
    assert json.loads(out) == {
        "error": "credential_expired",
        "message": "Your credential expired. Run: agnes auth login",
    }


def test_main_top_level_net_via_a_real_subprocess_no_traceback():
    """task-9 re-review New-1: a real `python -m cli.main` invocation — not
    `typer.testing.CliRunner`, which never exercises `main()`'s own
    process-exit path at all — with a local mock HTTP server answering
    every request with a real 401, and the CLI's own machinery (a real
    `_fetch_me()` call against that server) producing the `AuthError`,
    exactly the shape `cli/main.py`'s top-level net exists for: a command
    with no handler of its own around a v2_client call. Asserts stdout
    carries the typed JSON line, stderr carries no traceback, and the exit
    code is 1."""
    import http.server
    import json as _json
    import os
    import subprocess
    import sys
    import tempfile
    import threading

    import jwt as pyjwt

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = _json.dumps({"detail": "Token revoked"}).encode()
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):  # silence the test-run output
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    repo_root = str(__import__("pathlib").Path(__file__).resolve().parent.parent)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            config_dir = os.path.join(tmp, "config")
            home_dir = os.path.join(tmp, "home")
            os.makedirs(config_dir)
            os.makedirs(home_dir)
            token = pyjwt.encode({"email": "a@example.com", "jti": "t-sub-1"}, "s", algorithm="HS256")
            with open(os.path.join(config_dir, "token.json"), "w") as f:
                _json.dump({"access_token": token, "email": "a@example.com"}, f)

            driver = (
                "import cli.main\n"
                "from cli.commands.auth import _fetch_me\n"
                "def _leaky_command():\n"
                "    # Simulates a command with NO handler at all around a\n"
                "    # v2_client call reaching a real server and getting a\n"
                "    # real 401 back — exactly the case the top-level net\n"
                "    # in cli/main.py exists for.\n"
                "    _fetch_me()\n"
                "cli.main.app = _leaky_command\n"
                "cli.main.main()\n"
            )
            env = dict(os.environ)
            env["AGNES_CONFIG_DIR"] = config_dir
            env["HOME"] = home_dir
            env["AGNES_SERVER"] = f"http://127.0.0.1:{port}"
            result = subprocess.run(
                [sys.executable, "-c", driver, "--json"],
                check=False,
                cwd=repo_root,
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
            )
    finally:
        server.shutdown()
        thread.join(timeout=5)

    assert result.returncode == 1, result.stderr
    assert "Traceback" not in result.stderr
    assert "traceback" not in result.stderr.lower()
    assert json.loads(result.stdout)["error"] == "credential_expired"


# ---------------------------------------------------------------------------
# I-1 follow-up (re-review New-2, Minor-3) — the reason vocabulary is shared
# with the server, and a bare machine code never becomes the whole message.
# ---------------------------------------------------------------------------


def test_reauth_fixes_it_is_derived_from_the_servers_own_reason_map():
    """task-9 re-review New-2: `cli.auth_errors` must not re-type the six
    "re-auth fixes it" literals — they are a VIEW over the same
    `AUTH_DETAIL_BY_REASON` dict `app/auth/dependencies.py` builds its
    responses from, keyed by a small set of reason names, not a second
    prose copy."""
    from cli.auth_errors import REAUTH_FIXES_IT_DETAILS
    from src.auth_error_literals import AUTH_DETAIL_BY_REASON, REAUTH_FIXES_IT_REASONS

    # Every reason this set names must exist in the server's own map — a
    # typo'd reason name fails loudly here instead of silently vanishing.
    assert REAUTH_FIXES_IT_REASONS <= set(AUTH_DETAIL_BY_REASON)
    expected = {AUTH_DETAIL_BY_REASON[r] for r in REAUTH_FIXES_IT_REASONS}
    assert set(REAUTH_FIXES_IT_DETAILS) == expected


def test_reauth_fixes_it_details_identity_with_cli_auth_errors():
    """The set `classify_401` actually branches on IS the derived constant
    from `src/auth_error_literals.py`, not a CLI-local re-declaration."""
    import cli.auth_errors
    from src.auth_error_literals import REAUTH_FIXES_IT_DETAILS

    assert cli.auth_errors.REAUTH_FIXES_IT_DETAILS is REAUTH_FIXES_IT_DETAILS


def test_server_auth_detail_by_reason_is_the_shared_dict():
    """task-9 re-review New-2: `app/auth/dependencies.py` must import the
    canonical dict, not redefine its own copy that could silently diverge."""
    from app.auth import dependencies as server_dependencies
    from src.auth_error_literals import AUTH_DETAIL_BY_REASON

    assert server_dependencies._AUTH_DETAIL_BY_REASON is AUTH_DETAIL_BY_REASON


def test_classify_401_every_structural_reason_from_the_server_map_passes_through_or_falls_back():
    """Drive every entry of the server's own `AUTH_DETAIL_BY_REASON` through
    `classify_401`: the re-auth-fixing ones must be `credential_expired`;
    every other one must be `credential_rejected`, with EITHER the server's
    own prose (if it reads like a sentence) or the canned line (if it is a
    bare machine code like `git_scope_token_not_allowed`) — never an empty
    message either way."""
    from cli.auth_errors import CredentialExpired, CredentialRejected, classify_401
    from src.auth_error_literals import AUTH_DETAIL_BY_REASON, REAUTH_FIXES_IT_REASONS

    for reason, detail in AUTH_DETAIL_BY_REASON.items():
        err = classify_401({"detail": detail})
        if reason in REAUTH_FIXES_IT_REASONS:
            assert isinstance(err, CredentialExpired), reason
        else:
            assert isinstance(err, CredentialRejected), reason
        assert str(err), reason


def test_classify_401_a_bare_machine_code_falls_back_to_the_canned_message():
    """task-9 re-review Minor-3: `pat_scope_forbidden`'s detail
    (`git_scope_token_not_allowed`) is a bare identifier, not a sentence —
    it must never become the analyst's ENTIRE error message."""
    from cli.auth_errors import CredentialRejected, classify_401

    err = classify_401({"detail": "git_scope_token_not_allowed"})
    assert isinstance(err, CredentialRejected)
    assert str(err) == "This credential was rejected by the server."


def test_classify_401_broker_runner_codes_also_fall_back():
    """Broker/runner 401 reasons (`bad_runner_token`,
    `missing_broker_ticket`, `ticket_scope_mismatch`) are snake_case codes
    too, and would hit this same client if ever routed through it."""
    from cli.auth_errors import CredentialRejected, classify_401

    for code in ("bad_runner_token", "missing_broker_ticket", "ticket_scope_mismatch"):
        err = classify_401({"detail": code})
        assert isinstance(err, CredentialRejected), code
        assert str(err) == "This credential was rejected by the server.", code


def test_classify_401_a_prose_structural_detail_still_passes_through():
    """The fallback in the two tests above must not swallow genuine prose —
    only bare codes."""
    from cli.auth_errors import CredentialRejected, classify_401

    err = classify_401({"detail": "Agent token not valid on this surface"})
    assert isinstance(err, CredentialRejected)
    assert str(err) == "Agent token not valid on this surface"


# ---------------------------------------------------------------------------
# Minor-4 — pin the `whoami --json` 403 shape (a defensible, deliberate
# contract: 403 means "authenticated but forbidden", never an auth failure).
# ---------------------------------------------------------------------------


def test_whoami_json_403_is_request_failed_not_a_credential_code(monkeypatch):
    """A 403 on `/api/me` is not one of the three credential codes — it is
    rendered via the existing generic `request_failed` fallback. Pinned
    here so a future change to this shape is deliberate, not an
    accident (task-9 re-review Minor-4)."""
    from cli.v2_client import V2ClientError

    def _raise():
        raise V2ClientError(status_code=403, body={"detail": "Forbidden"})

    monkeypatch.setattr("cli.commands.auth._fetch_me", _raise)
    result = runner.invoke(app, ["whoami", "--json"])
    assert result.exit_code == 1
    assert json.loads(result.stdout) == {
        "error": "request_failed",
        "message": "HTTP 403: Forbidden",
    }


# ---------------------------------------------------------------------------
# I-3 remainder — no `agnes login` remedy survives anywhere under cli/ (it
# is not a registered command; `agnes auth login` is the only spelling).
# ---------------------------------------------------------------------------


def test_no_bogus_agnes_login_remedy_survives_under_cli():
    """task-9 re-review I-3 (partial → closed): `agnes login` is not a
    registered command (`agnes auth login` is). Sweeps every `.py` and
    `.md` file under `cli/` for the literal substring `"agnes login"` not
    immediately followed by being part of `"agnes auth login"` — i.e. a
    real escaped remedy/doc reference to the nonexistent top-level form.
    Fails loudly (naming the offending file) if a new one is introduced."""
    import pathlib
    import re

    repo_root = pathlib.Path(__file__).resolve().parent.parent
    cli_root = repo_root / "cli"
    # Matches "agnes login" NOT preceded by "auth " (so "agnes auth login"
    # does not match, but a bare "agnes login" does) — case sensitive, this
    # codebase always spells the command lowercase.
    pattern = re.compile(r"(?<!auth )agnes login\b")
    offenders: list[str] = []
    for path in cli_root.rglob("*"):
        if path.suffix not in (".py", ".md") or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        if pattern.search(text):
            offenders.append(str(path.relative_to(repo_root)))
    assert not offenders, f"bogus 'agnes login' remedy in: {offenders}"


# ---------------------------------------------------------------------------
# `logout` — the revoke request must actually be authenticated (Devin #2529)
# ---------------------------------------------------------------------------


def _pat_jwt(jti: str = "pat-1") -> str:
    import jwt as pyjwt

    return pyjwt.encode({"sub": "u-1", "email": "a@b.test", "jti": jti}, "unused", algorithm="HS256")


def test_logout_revoke_carries_the_saved_token_as_its_bearer(monkeypatch):
    """Devin #2529: `logout` clears the local token FIRST, and the revoke
    call built its `Authorization` header from `get_token()` — empty by
    then. The DELETE went out unauthenticated, so the server rejected it and
    the credential stayed usable until expiry. The saved token must be
    passed explicitly, and never re-read from disk."""
    from unittest.mock import MagicMock

    token = _pat_jwt("pat-42")
    seen: dict = {}

    def _fake_delete(path, *, timeout=30.0, **kwargs):
        seen["path"] = path
        seen["headers"] = kwargs.get("headers")
        seen["timeout"] = timeout
        resp = MagicMock()
        resp.status_code = 204
        return resp

    monkeypatch.setattr("cli.commands.auth.get_token", lambda: token)
    monkeypatch.setattr("cli.commands.auth.clear_token", lambda: None)
    monkeypatch.setattr("cli.client.api_delete", _fake_delete)
    # `get_token` inside cli.client would answer for a caller that let the
    # client build its own header — make it empty, exactly as it is after
    # `clear_token()`, so this test fails if the header is not explicit.
    monkeypatch.setattr("cli.client.get_token", lambda: "")

    body = json.loads(runner.invoke(app, ["auth", "logout", "--json"]).stdout)
    assert body["server_token_revoked"] is True
    assert seen["path"] == "/auth/tokens/pat-42"
    assert seen["headers"] == {"Authorization": f"Bearer {token}"}


def test_logout_reports_a_rejected_revoke_rather_than_claiming_success(monkeypatch):
    """A 401/403 on the revoke is exactly the bug above — it must surface as
    `server_token_revoked: false`, never be swallowed into a success."""
    from unittest.mock import MagicMock

    def _fake_delete(path, *, timeout=30.0, **kwargs):
        resp = MagicMock()
        resp.status_code = 401
        return resp

    monkeypatch.setattr("cli.commands.auth.get_token", lambda: _pat_jwt())
    monkeypatch.setattr("cli.commands.auth.clear_token", lambda: None)
    monkeypatch.setattr("cli.client.api_delete", _fake_delete)

    body = json.loads(runner.invoke(app, ["auth", "logout", "--json"]).stdout)
    assert body["signed_out"] is True
    assert body["server_token_revoked"] is False


def test_status_human_output_signed_out_service_account_gets_admin_hint(monkeypatch):
    bot = pyjwt.encode({"email": "bot@service.local"}, "s" * 32, algorithm="HS256")
    monkeypatch.setattr("cli.commands.auth.get_token", lambda: bot)
    monkeypatch.setattr(
        "cli.commands.auth._auth_status_payload",
        lambda: {
            "signed_in": False,
            "credential": None,
            "account_id": None,
            "instance_id": None,
            "expires_at": None,
            "verified": False,
        },
    )
    result = runner.invoke(app, ["auth", "status"])
    assert result.exit_code == 0
    assert "agnes admin service-account token bot" in result.output
    assert "agnes auth login" not in result.output


def test_status_signed_out_survives_a_token_read_failure(monkeypatch):
    def _boom():
        raise ValueError("malformed token file")

    monkeypatch.setattr("cli.commands.auth.get_token", _boom)
    monkeypatch.setattr(
        "cli.commands.auth._auth_status_payload",
        lambda: {
            "signed_in": False,
            "credential": None,
            "account_id": None,
            "instance_id": None,
            "expires_at": None,
            "verified": False,
        },
    )
    result = runner.invoke(app, ["auth", "status"])
    assert result.exit_code == 0
    assert "agnes auth login" in result.output
