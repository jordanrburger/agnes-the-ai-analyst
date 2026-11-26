from __future__ import annotations

import json

import pytest

from app.chat.types import Surface
from src.source_access.outside_text import REFUSAL_CODE

OWNER = "analyst@test.com"


@pytest.fixture
def client(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("chat sessions are Postgres-only")
    return seeded_app_both["client"]


def _session(origin: str) -> str:
    from src.repositories import chat_session_repo

    return chat_session_repo().create_session(user_email=OWNER, surface=Surface.API, origin=origin).id


def _call(tool: str) -> dict:
    return {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool}}


def _forwarded(monkeypatch, module) -> list[str]:
    from fastapi.responses import JSONResponse

    reached: list[str] = []

    async def forward(request, token):
        reached.append(token)
        return JSONResponse({"jsonrpc": "2.0", "id": 1, "result": {"forwarded": True}})

    monkeypatch.setattr(module, "_forward_mcp_request", forward)
    monkeypatch.setattr(module, "_mint_mcp_access_token", lambda *args, **kwargs: "tok")
    return reached


@pytest.mark.parametrize(
    ("tool", "refused"),
    [("remember", True), ("my_secret_test", True), ("wallet_access_list", True), ("post_to_conversation", False)],
)
def test_the_foundation_route_refuses_a_write_of_an_outside_text_session(client, monkeypatch, tool, refused):
    from app.api import sandbox_foundation
    from src.repositories import ticket_repo

    reached = _forwarded(monkeypatch, sandbox_foundation)
    monkeypatch.setattr("app.api.broker.foundation_mcp_enabled", lambda: True)
    ticket = ticket_repo().mint(_session("webhook"), "foundation_mcp", ttl_seconds=60)
    response = client.post(
        "/api/broker/agnes-foundation", headers={"Authorization": f"Bearer {ticket}"}, json=_call(tool)
    )
    assert response.status_code == 200, response.text
    if refused:
        assert response.json()["result"]["isError"] is True
        assert REFUSAL_CODE in response.json()["result"]["content"][0]["text"]
        assert not reached
    else:
        assert response.json()["result"] == {"forwarded": True}
        assert reached


@pytest.mark.parametrize(("tool", "refused"), [("remember", True), ("post_to_conversation", False)])
def test_the_kai_route_refuses_a_write_of_an_outside_text_session(client, monkeypatch, tool, refused):
    from app.api import kai
    from src.repositories import ticket_repo

    monkeypatch.setenv("KAI_HOST_JWT_SECRET", "test-kai-host-secret-that-is-at-least-32-chars")
    monkeypatch.setenv("KAI_BROKER_MCP_ENABLED", "1")
    reached = _forwarded(monkeypatch, kai)
    ticket = ticket_repo().mint(_session("artifact_watch"), "kai_mcp", ttl_seconds=60)
    response = client.post(
        "/api/kai/mcp", headers={"Authorization": f"Bearer {ticket}"}, content=json.dumps(_call(tool))
    )
    assert response.status_code == 200, response.text
    if refused:
        assert response.json()["result"]["isError"] is True
        assert REFUSAL_CODE in response.json()["result"]["content"][0]["text"]
        assert not reached
    else:
        assert response.json()["result"] == {"forwarded": True}
        assert reached
