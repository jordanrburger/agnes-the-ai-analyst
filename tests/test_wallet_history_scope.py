from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.wallet_history import resolve_history_scope, safe_resource_url

USER = {"id": "owner1", "email": "owner@test.com"}


def _request(payload=None, chat_session_id=None):
    return SimpleNamespace(state=SimpleNamespace(token_payload=payload, chat_session_id=chat_session_id))


def _refused(request):
    with pytest.raises(HTTPException) as exc:
        resolve_history_scope(request, USER)
    assert exc.value.status_code == 403
    return exc.value.detail["code"]


@pytest.mark.parametrize(
    "payload",
    [
        {"typ": "session"},
        {"typ": "pat"},
        {"typ": "pat", "scope": "cli-login"},
        {"typ": "pat", "scope": "general"},
        {"typ": "pat", "scope": "bootstrap-analyst"},
    ],
)
def test_person_scope_only_for_interactive_session_and_own_user_pat(payload):
    scope = resolve_history_scope(_request(payload), USER)
    assert scope.agent_id is None and scope.funding_user_id == "owner1"


@pytest.mark.parametrize(
    "payload",
    [
        {"typ": "session", "scope": "mcp-oauth"},
        {"typ": "session", "scope": "chat"},
        {"scope": "chat"},
        {"typ": "pat", "scope": "mcp-headless"},
        {"typ": "session", "scope": "data-app:demo"},
        {"typ": "pat", "scope": "something-else"},
        {"typ": "pubview"},
        {},
        None,
    ],
)
def test_connector_and_sandbox_credentials_without_a_session_never_reach_person_scope(payload):
    assert _refused(_request(payload)) == "wallet_history_not_available"


def test_connector_credential_bound_to_a_personal_chat_session_gets_that_owners_history(monkeypatch):
    session = SimpleNamespace(user_email="owner@test.com", is_co_session=False, agent_id=None)
    monkeypatch.setattr(
        "app.api.wallet_history.chat_session_repo", lambda: SimpleNamespace(get_session=lambda _sid: session)
    )
    request = _request({"typ": "session", "scope": "mcp-oauth", "chat_session_id": "s1"})
    scope = resolve_history_scope(request, USER)
    assert scope.agent_id is None and scope.funding_user_id == "owner1"


def test_carried_session_claim_counts_as_a_session_binding(monkeypatch):
    session = SimpleNamespace(user_email="other@test.com", is_co_session=False, agent_id=None)
    monkeypatch.setattr(
        "app.api.wallet_history.chat_session_repo", lambda: SimpleNamespace(get_session=lambda _sid: session)
    )
    request = _request({"typ": "session", "driving_chat_session_id": "s1"})
    assert _refused(request) == "wallet_history_not_available"


def test_safe_resource_url_keeps_ipv6_brackets():
    assert safe_resource_url("https://[2001:db8::1]/v1/data?key=x") == "https://[2001:db8::1]/v1/data"
    assert safe_resource_url("https://[2001:db8::1]:8443/v1/data#f") == "https://[2001:db8::1]:8443/v1/data"
    assert safe_resource_url("https://example.com:8443/a") == "https://example.com:8443/a"


@pytest.mark.parametrize(
    "path",
    [
        "/v1/sk_live_abcdefghijklmnop/data",
        "/v1/Ab3dEf6hIj9kLm2nOp5qRs8tUv/data",
        "/api/key-9f8e7d6c5b4a3/data",
        "/hook/token-abc/x",
        "/t/pk_test_1234/x",
    ],
)
def test_secret_looking_path_segments_are_redacted(path):
    out = safe_resource_url("https://m.example:9000" + path)
    assert out.startswith("https://m.example:9000/")
    assert "sk_live" not in out and "Ab3dEf6h" not in out and "9f8e7d6c" not in out
    assert "abc" not in out and "1234" not in out
    assert "…" in out
    assert out.endswith(("/data", "/x"))


@pytest.mark.parametrize(
    "path",
    ["/v1/forecast/prague", "/v1/forecast/prague-central-europe-weather", "/api/2024/10/06/report.json", "/"],
)
def test_ordinary_paths_are_unchanged(path):
    assert safe_resource_url("https://m.example" + path) == "https://m.example" + path


def test_local_dev_seeded_user_without_a_token_reads_own_history(monkeypatch):
    monkeypatch.setattr("app.api.wallet_history.is_local_dev_mode", lambda: True)
    scope = resolve_history_scope(_request(None), USER)
    assert scope.agent_id is None and scope.funding_user_id == "owner1"


def test_local_dev_mode_does_not_lift_a_connector_token(monkeypatch):
    monkeypatch.setattr("app.api.wallet_history.is_local_dev_mode", lambda: True)
    assert _refused(_request({"typ": "session", "scope": "mcp-oauth"})) == "wallet_history_not_available"
