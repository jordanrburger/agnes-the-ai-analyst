from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.chat.types import Surface

OWNER = "analyst@test.com"
OWNER_ID = "analyst1"
WRITE = {"method": "POST", "path": "/api/v1/agent-handoffs", "body": {"agent": "helper", "goal": "Pay the invoice"}}


@pytest.fixture
def world(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("agent exchanges are Postgres-only")
    from app import switches
    from src.repositories import agents_repo

    real = switches.switch_value
    flags = {name: True for name in ("agent_exchanges", "agent_handoffs", "autonomous_agent", "chat_channels")}
    monkeypatch.setattr(switches, "switch_value", lambda name: flags[name] if name in flags else real(name))
    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id=OWNER_ID, name="Answers", slug="answers", status="ready")
    return SimpleNamespace(client=seeded_app_both["client"], agent_id=agent_id)


def _session(world, *, origin: str, delegated_from: str | None = None):
    from src.repositories import chat_session_repo

    return chat_session_repo().create_session(
        user_email=OWNER,
        surface=Surface.API,
        agent_id=world.agent_id,
        origin=origin,
        delegated_from=delegated_from,
        delegation_depth=1 if delegated_from else 0,
    )


def _ticket(session_id: str, scope: str) -> dict:
    from src.repositories import ticket_repo

    return {"Authorization": f"Bearer {ticket_repo().mint(session_id, scope, ttl_seconds=60)}"}


def test_the_broker_refuses_writes_from_an_answering_run_and_the_agent_it_consults(world):
    from src.agent_exchanges.guard import REFUSAL_CODE
    from src.source_access.session_origin import AGENT_EXCHANGE_ORIGIN, inherited_origin

    answering = _session(world, origin=AGENT_EXCHANGE_ORIGIN)
    consulted = _session(world, origin=inherited_origin(answering.id), delegated_from=answering.id)
    ordinary = _session(world, origin="schedule")

    for session in (answering, consulted):
        replay = world.client.post("/api/broker/agnes-api", headers=_ticket(session.id, "main"), json=WRITE)
        assert replay.status_code == 403 and replay.json()["detail"] == REFUSAL_CODE, replay.text
        tool = world.client.post(
            "/api/broker/agnes-foundation",
            headers=_ticket(session.id, "foundation_mcp"),
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "hand_off_to_agent"}},
        )
        assert tool.status_code == 200 and tool.json()["result"]["isError"] is True, tool.text
        assert REFUSAL_CODE in tool.json()["result"]["content"][0]["text"]

    allowed = world.client.post("/api/broker/agnes-api", headers=_ticket(ordinary.id, "main"), json=WRITE)
    assert REFUSAL_CODE not in allowed.text
