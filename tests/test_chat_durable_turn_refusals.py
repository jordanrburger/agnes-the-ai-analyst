from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.chat.durable_turns import ChatOwnedElsewhere, ChatTurnQuiescing
from tests.test_chat_api import fake_provider_client  # noqa: F401


@pytest.mark.parametrize(
    ("exc", "code", "retry_after"),
    [
        (ChatTurnQuiescing("c"), "chat_turn_quiescing", "3"),
        (ChatOwnedElsewhere("c"), "chat_owned_elsewhere", "5"),
    ],
)
def test_the_refusals_map_to_a_retryable_503(shared_app, exc, code, retry_after):
    handler = shared_app.exception_handlers[type(exc)]
    response = asyncio.run(handler(None, exc))
    assert response.status_code == 503
    assert json.loads(response.body)["error"] == code
    assert response.headers["Retry-After"] == retry_after


@pytest.mark.parametrize(
    ("exc", "reason"),
    [
        (ChatTurnQuiescing("c"), "chat_turn_quiescing"),
        (ChatOwnedElsewhere("c"), "chat_owned_elsewhere"),
    ],
)
def test_ws_stream_closes_1013_with_the_reason_the_client_retries_on(
    fake_provider_client: TestClient,  # noqa: F811
    monkeypatch,
    exc,
    reason,
):
    mgr = fake_provider_client.app.state.chat_manager
    created = fake_provider_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    ticket = fake_provider_client.post(f"/api/chat/sessions/{created['id']}/ticket").json()

    async def refuse(*args, **kwargs):
        raise exc

    monkeypatch.setattr(mgr, "send_user_message", refuse)
    with pytest.raises(WebSocketDisconnect) as excinfo, fake_provider_client.websocket_connect(ticket["ws_url"]) as ws:
        assert ws.receive_json()["type"] == "ready"
        assert ws.receive_json() == {"type": "ready", "steering_supported": False}
        ws.send_json({"type": "user_msg", "text": "hello"})
        ws.receive_json()
    assert excinfo.value.code == 1013
    assert excinfo.value.reason == reason
