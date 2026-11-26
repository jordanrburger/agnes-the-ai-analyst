from __future__ import annotations

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.auth.dependencies import require_person_credential

_USER = {"id": "u1", "email": "person@example.com"}


def _request(payload: dict | None) -> Request:
    request = Request(
        {"type": "http", "method": "GET", "path": "/api/connectors/params", "headers": [], "query_string": b""}
    )
    if payload is not None:
        request.state.token_payload = payload
    return request


def _claims(**claims) -> dict:
    return {"sub": _USER["id"], "email": _USER["email"], **claims}


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(_claims(typ="session"), id="browser-session"),
        pytest.param(_claims(typ="pat"), id="legacy-unscoped-pat"),
        pytest.param(_claims(typ="pat", scope="cli-login"), id="cli-login-pat"),
        pytest.param(_claims(typ="pat", scope="general"), id="self-service-pat"),
        pytest.param(_claims(typ="pat", scope="bootstrap-analyst"), id="bootstrap-analyst-pat"),
    ],
)
@pytest.mark.parametrize("surface", [None, "all", "stack"])
def test_admits_a_persons_own_credential(payload, surface):
    user = dict(_USER) if surface is None else {**_USER, "credential_surface": surface}
    assert require_person_credential(_request(payload), user) is user


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(None, id="no-authenticated-payload"),
        pytest.param({}, id="empty-payload"),
        pytest.param(_claims(scope="chat", chat_session_id="c1"), id="chat-runner-token"),
        pytest.param(_claims(typ="session", scope="chat", chat_session_id="c1"), id="broker-chat-jwt"),
        pytest.param(_claims(typ="agent_session", scope="chat"), id="agent-session"),
        pytest.param(_claims(typ="session", scope="mcp-oauth"), id="mcp-oauth"),
        pytest.param(_claims(typ="session", scope="future-scope"), id="unknown-scoped-session"),
        pytest.param(_claims(typ="agent_pat", agent_id="a1"), id="agent-pat"),
        pytest.param(_claims(typ="pat", scope="data-app:x"), id="data-app-service-token"),
        pytest.param(_claims(typ="pat", scope="data-app-git:x"), id="data-app-git-token"),
        pytest.param(_claims(typ="pat", scope="data-app-preview:x"), id="data-app-preview-token"),
        pytest.param(_claims(typ="data_app_viewer", scope="data-app-viewer:x"), id="data-app-viewer"),
        pytest.param(_claims(typ="pat", scope="mcp-headless"), id="mcp-headless-pat"),
        pytest.param(_claims(typ="pat", scope="cowork"), id="cowork-pat"),
        pytest.param(_claims(typ="pat", scope="cowork-bundle"), id="cowork-bundle-pat"),
        pytest.param(_claims(typ="pat", scope="chat"), id="chat-scoped-pat"),
    ],
)
def test_refuses_every_other_credential(payload):
    with pytest.raises(HTTPException) as exc:
        require_person_credential(_request(payload), dict(_USER))
    assert exc.value.status_code == 403


def test_refuses_restricted_principal_even_with_session_payload():
    from app.auth.session_principal import AgentPrincipal

    principal = AgentPrincipal(session_id="c2", agent_id="agent-restricted", owner_user_id="u1", owner_email="person@example.com", intersection={})
    with pytest.raises(HTTPException) as exc:
        require_person_credential(_request(_claims(typ="session")), principal)
    assert exc.value.status_code == 403


@pytest.mark.parametrize(
    "user",
    [
        pytest.param({**_USER, "kind": "service"}, id="service-account"),
        pytest.param({**_USER, "kind": "system"}, id="system-identity"),
        pytest.param({"id": "s1", "email": "scheduler@system.local"}, id="system-identity-by-email"),
    ],
)
def test_refuses_a_pat_of_a_non_person_account(user):
    with pytest.raises(HTTPException) as exc:
        require_person_credential(_request(_claims(typ="pat", scope="cli-login")), user)
    assert exc.value.status_code == 403


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(_claims(typ="session"), id="browser-session"),
        pytest.param(_claims(typ="pat", scope="cli-login"), id="cli-login-pat"),
        pytest.param(_claims(scope="chat", chat_session_id="c1"), id="chat-runner-token"),
        pytest.param(_claims(typ="agent_session", scope="chat"), id="passthrough-agent-session"),
        pytest.param(_claims(typ="session", scope="mcp-oauth"), id="mcp-connector"),
    ],
)
def test_person_or_their_agent_surface_admits_the_persons_own_chat(payload):
    from app.auth.dependencies import require_person_or_their_agent_surface

    user = dict(_USER)
    assert require_person_or_their_agent_surface(_request(payload), user) is user


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(None, id="no-authenticated-payload"),
        pytest.param(_claims(typ="agent_pat", agent_id="a1"), id="agent-pat"),
        pytest.param(_claims(typ="pat", scope="data-app:x"), id="data-app-service-token"),
        pytest.param(_claims(typ="data_app_viewer", scope="data-app-viewer:x"), id="data-app-viewer"),
        pytest.param(_claims(typ="pat", scope="mcp-headless"), id="mcp-headless-pat"),
    ],
)
def test_person_or_their_agent_surface_refuses_other_credentials(payload):
    from app.auth.dependencies import require_person_or_their_agent_surface

    with pytest.raises(HTTPException) as exc:
        require_person_or_their_agent_surface(_request(payload), dict(_USER))
    assert exc.value.status_code == 403


def test_person_or_their_agent_surface_refuses_a_narrowed_agent_and_a_service_account():
    from app.auth.dependencies import require_person_or_their_agent_surface
    from app.auth.session_principal import AgentPrincipal

    principal = AgentPrincipal(
        session_id="c2", agent_id="a1", owner_user_id="u1", owner_email="person@example.com", intersection={}
    )
    chat = _claims(scope="chat", chat_session_id="c2")
    for user in (principal, {**_USER, "kind": "service"}):
        with pytest.raises(HTTPException) as exc:
            require_person_or_their_agent_surface(_request(chat), user)
        assert exc.value.status_code == 403
