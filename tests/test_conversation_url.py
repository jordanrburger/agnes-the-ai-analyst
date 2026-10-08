from __future__ import annotations

from datetime import UTC, datetime

from app.chat.conversation_link import conversation_url
from fastapi.testclient import TestClient

from app.api.agent_runtime import AgentRunListOut, AgentRunOut, _serialize_run
from tests.test_chat_agent_binding import _make_app


def _run_row(**overrides):
    row = {
        "id": "run_1",
        "agent_id": "ag_1",
        "trigger_kind": "schedule",
        "status": "completed",
        "started_at": datetime(2026, 10, 1, 12, 0, tzinfo=UTC),
        "session_id": "chat_abc",
    }
    row.update(overrides)
    return row


def test_conversation_url_is_relative_and_quotes_the_id():
    assert conversation_url("chat_abc") == "/chat?session=chat_abc"
    assert conversation_url("a/b&c d") == "/chat?session=a%2Fb%26c%20d"
    assert conversation_url(None) is None
    assert conversation_url("") is None


def test_a_run_with_a_session_carries_its_conversation_url():
    body = _serialize_run(_run_row())
    assert body["url"] == "/chat?session=chat_abc"
    assert AgentRunOut.model_validate(body).url == "/chat?session=chat_abc"


def test_a_run_without_a_session_has_a_null_url():
    body = _serialize_run(_run_row(session_id=None))
    assert body["url"] is None
    page = AgentRunListOut.model_validate({"data": [body], "has_more": False, "next_cursor": None})
    assert page.model_dump()["data"][0]["url"] is None


def test_session_listing_rows_carry_url_in_both_shapes(tmp_path, monkeypatch):
    app, _repo = _make_app(tmp_path, monkeypatch)
    client = TestClient(app)
    created = client.post("/api/chat/sessions", json={})
    assert created.status_code == 201
    chat_id = created.json()["id"]

    bare = client.get("/api/chat/sessions")
    assert bare.status_code == 200
    assert isinstance(bare.json(), list)
    assert [r["url"] for r in bare.json()] == [f"/chat?session={chat_id}"]

    paged = client.get("/api/chat/sessions", params={"limit": 5})
    assert paged.status_code == 200
    body = paged.json()
    assert set(body) >= {"sessions", "next_cursor"}
    assert [r["url"] for r in body["sessions"]] == [f"/chat?session={chat_id}"]
