from __future__ import annotations

import base64
from datetime import UTC, datetime

import httpx
import pytest

from app.api.mcp_policy import connection_error_text, source_unavailable_text, tool_error_text
from src import mcp_source_health
from src.mcp_source_health import Diag, diagnose

TOKEN = "tok-9f8e7d6c5b4a3210"
SOURCE = {"id": "src_crm", "name": "CRM Tools", "url": "http://mcp.internal.example:8080/mcp"}
NEVER = (True, None)


class ConnectError(Exception):
    pass


def _status_error(status: int, message: str) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", SOURCE["url"])
    return httpx.HTTPStatusError(message, request=request, response=httpx.Response(status, request=request))


def test_the_resolved_bearer_token_and_its_base64_form_never_reach_the_message():
    b64 = base64.b64encode(TOKEN.encode()).decode()
    exc = ConnectError(f"connect failed sending Bearer {TOKEN} and Basic {b64}")
    diag = diagnose(exc, "connect", [f"Bearer {TOKEN}", TOKEN])
    assert TOKEN not in diag.message and b64 not in diag.message
    for is_admin in (True, False):
        text = connection_error_text(SOURCE, diag, NEVER, is_admin=is_admin)
        assert TOKEN not in text and b64 not in text


def test_a_stdio_env_secret_embedded_in_a_spawn_error_is_scrubbed():
    exc = FileNotFoundError(f"[Errno 2] No such file or directory: 'crm-mcp --key {TOKEN}'")
    diag = diagnose(exc, "connect", [TOKEN])
    assert diag.outcome == "unreachable"
    assert diag.error_class == "FileNotFoundError"
    assert TOKEN not in diag.message


def test_url_userinfo_and_query_strings_are_scrubbed():
    exc = ConnectError("failed for https://alice:hunter2@mcp.example.com/mcp?api_key=abc123&x=1")
    diag = diagnose(exc, "connect")
    assert "hunter2" not in diag.message and "alice" not in diag.message
    assert "abc123" not in diag.message
    assert "mcp.example.com/mcp" in diag.message


def test_an_authorization_header_in_a_message_is_scrubbed():
    exc = ConnectError("request headers: Authorization: Bearer abcdefghijk; token=zzz-secret")
    diag = diagnose(exc, "connect")
    assert "abcdefghijk" not in diag.message
    assert "zzz-secret" not in diag.message


def test_a_class_outside_the_allowlist_stores_other_and_no_message():
    diag = diagnose(RuntimeError(f"weird failure {TOKEN}"), "handshake")
    assert diag.error_class == "Other"
    assert diag.stored()["message"] is None
    assert diag.message is None


def test_messages_are_capped_and_control_characters_stripped():
    diag = diagnose(ConnectError("a\x00b\x1bc " + "x" * 500), "connect")
    assert len(diag.message) == mcp_source_health.MESSAGE_LIMIT
    assert "\x00" not in diag.message and "\x1b" not in diag.message


def test_an_exception_group_is_diagnosed_by_its_real_leaf():
    group = BaseExceptionGroup("unhandled errors in a TaskGroup", [ConnectError("refused")])
    assert diagnose(group, "handshake").outcome == "unreachable"


def test_a_cancellation_is_not_diagnosed():
    import asyncio

    assert diagnose(asyncio.CancelledError(), "call") is None


def test_unreachable_text_names_the_connection_and_the_last_success():
    diag = diagnose(ConnectError("[Errno 61] Connection refused"), "connect")
    ok_at = datetime(2026, 10, 1, 8, 0, tzinfo=UTC)
    text = connection_error_text(SOURCE, diag, (True, ok_at), is_admin=True)
    assert text.startswith('Connection to MCP source "CRM Tools" failed: could not connect (ConnectError: ')
    assert 'This is a problem with the "CRM Tools" connection in Agnes, not with the service' in text
    assert "Last successful call: 2026-10-01T08:00:00+00:00." in text
    assert "/admin/mcp-sources" in text


def test_the_last_success_reads_never_and_is_omitted_when_unknown():
    diag = diagnose(ConnectError("refused"), "connect")
    assert "Last successful call: never." in connection_error_text(SOURCE, diag, NEVER, is_admin=False)
    assert "Last successful call" not in connection_error_text(SOURCE, diag, (False, None), is_admin=False)


def test_a_non_admin_never_sees_the_source_host_and_an_admin_sees_the_source_name():
    diag = diagnose(ConnectError("connect to http://mcp.internal.example:8080/mcp failed"), "connect")
    analyst = connection_error_text(SOURCE, diag, NEVER, is_admin=False)
    admin = connection_error_text(SOURCE, diag, NEVER, is_admin=True)
    assert "mcp.internal.example" not in analyst
    assert '"CRM Tools"' in analyst and '"CRM Tools"' in admin
    assert "mcp.internal.example" in admin


@pytest.mark.parametrize(
    ("diag", "expected"),
    [
        (
            Diag(outcome="timeout", phase="call", error_class="ReadTimeout"),
            "connected, but no answer within the time limit (ReadTimeout).",
        ),
        (
            Diag(outcome="auth_rejected", phase="handshake", error_class="MCPError", http_status=401),
            "the source rejected the shared credential (HTTP 401).",
        ),
        (
            Diag(outcome="endpoint_error", phase="handshake", error_class="MCPError", http_status=500),
            "the source answered with an error (HTTP 500).",
        ),
        (
            Diag(outcome="endpoint_error", phase="call", error_class="MCPError", mcp_code=-32602, message="bad id"),
            "the source answered with an error (MCP error -32602: bad id).",
        ),
    ],
)
def test_each_outcome_has_its_own_wording(diag, expected):
    text = connection_error_text(SOURCE, diag, NEVER, is_admin=True)
    assert text.startswith(f'Connection to MCP source "CRM Tools" failed: {expected}')


def test_a_rejected_personal_sign_in_points_at_reconnecting():
    diag = Diag(outcome=None, phase="handshake", error_class="MCPError", http_status=401, personal_credential=True)
    text = connection_error_text(SOURCE, diag, NEVER, is_admin=False)
    assert text == (
        'Connection to MCP source "CRM Tools" failed: your sign-in for this source was rejected (HTTP 401). '
        "Reconnect it at /settings/connections?source=src_crm."
    )


def test_disabled_removed_and_tool_error_wording():
    assert source_unavailable_text(SOURCE, "lookup") == (
        'MCP source "CRM Tools" behind tool "lookup" is disabled or was removed.'
    )
    assert source_unavailable_text(None, "lookup", "src_gone") == (
        'MCP source "src_gone" behind tool "lookup" is disabled or was removed.'
    )
    assert tool_error_text(SOURCE, "lookup", "x" * 400, is_admin=True) == (
        'Tool "lookup" on MCP source "CRM Tools" returned an error: ' + "x" * 300
    )


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        ("missing_scope", "The Slack connection lacks permission for this action."),
        ("channel_not_found", "Slack could not open that conversation. Check the link and your access in Slack."),
        ("token_revoked", "Slack rejected your sign-in. Reconnect Slack at /settings/connections?source=src_crm."),
    ],
)
def test_slack_tool_errors_give_a_specific_remedy(error, expected):
    slack = {**SOURCE, "url": "https://mcp.slack.com/mcp", "scope": "per_user"}
    assert tool_error_text(slack, "slack_read_thread", error, is_admin=False).startswith(expected)
    assert tool_error_text(SOURCE, "slack_read_thread", error, is_admin=False).endswith(error)


def test_a_tool_error_never_forwards_credentials_or_the_host_to_a_non_admin():
    raw = (
        f"denied: Authorization: Bearer {TOKEN} calling "
        "http://bob:hunter2@mcp.internal.example:8080/mcp?api_key=abc123 token=zzz-secret\x00"
    )
    text = tool_error_text(SOURCE, "lookup", raw, is_admin=False)
    for leaked in (TOKEN, "hunter2", "abc123", "zzz-secret", "mcp.internal.example", "\x00"):
        assert leaked not in text
    assert text.startswith('Tool "lookup" on MCP source "CRM Tools" returned an error: denied')


def test_a_tool_error_prefers_the_client_scrubbed_text_with_the_resolved_credential_removed():
    text = tool_error_text(SOURCE, "lookup", f"echo {TOKEN}", is_admin=True, scrubbed="echo [redacted]")
    assert TOKEN not in text and text.endswith("echo [redacted]")


def test_a_credential_that_cannot_be_loaded_is_a_transient_agnes_failure_not_a_reconnect():
    diag = diagnose(RuntimeError("refresh lease unavailable"), "local", credential_failure=True)
    assert diag.outcome is None
    assert diag.credential_unavailable and not diag.personal_credential
    text = connection_error_text(SOURCE, diag, NEVER, is_admin=False)
    assert text == (
        'Connection to MCP source "CRM Tools" failed: Agnes could not load the credential for this source '
        "right now (Other). This is a temporary problem in Agnes, not with your sign-in; try again shortly."
    )
    assert "Reconnect" not in text


def test_a_rejected_personal_sign_in_still_asks_to_reconnect():
    diag = diagnose(_status_error(401, "Client error '401 Unauthorized'"), "handshake", personal_credential=True)
    assert diag.personal_credential and not diag.credential_unavailable
    assert "Reconnect it at /settings/connections?source=src_crm." in connection_error_text(SOURCE, diag, NEVER, is_admin=False)


def test_a_deleted_source_falls_back_to_its_id():
    diag = diagnose(ConnectError("refused"), "connect")
    text = connection_error_text({"id": "src_gone"}, diag, (False, None), is_admin=True)
    assert text.startswith('Connection to MCP source "src_gone" failed')


def test_a_status_error_keeps_its_status():
    diag = diagnose(_status_error(503, "Server error '503 Service Unavailable'"), "call")
    assert (diag.outcome, diag.http_status) == ("endpoint_error", 503)


def test_a_system_creator_serializes_with_an_explicit_id_and_label():
    payload = mcp_source_health.created_by_payload(
        {"created_by_kind": "system", "created_by_id": "system:keboola-chat-tools"}
    )
    assert payload["kind"] == "system"
    assert payload["id"] == "system:keboola-chat-tools"
    assert payload["label"] == "Agnes (keboola-chat-tools)"


def test_fingerprint_ignores_names_but_not_connection_settings_or_env_values():
    base = {
        "transport": "stdio",
        "command": "crm-mcp",
        "auth_method": "bearer",
        "env": {"CRM_URL": "https://a.example"},
    }
    same = {**base, "name": "renamed", "connect_hint": "hint"}
    moved = {**base, "command": "other-mcp"}
    new_value = {**base, "env": {"CRM_URL": "https://b.example"}}
    assert mcp_source_health.fingerprint(base) == mcp_source_health.fingerprint(same)
    assert mcp_source_health.fingerprint(base) != mcp_source_health.fingerprint(moved)
    assert mcp_source_health.fingerprint(base) != mcp_source_health.fingerprint(new_value)
    assert "https://a.example" not in mcp_source_health.fingerprint(base)
