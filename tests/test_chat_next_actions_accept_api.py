"""``POST /api/chat/sessions/{chat_id}/next-actions/accept`` — the accept
signal of the next-actions ↔ memory loop (spec 2026-09-16 §1.2).

Built like tests/test_chat_feedback_api.py: the minimal chat-router app from
tests/test_chat_api.py, the typed-501 handler registered by hand, and the two
Postgres-only reads (``has_turn``, ``assistant_message_for_turn``) faked on
``ChatRepository`` past the gate.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from app.chat.types import ChatMessage
from src.repositories import RequiresPostgresBackend
from tests.test_chat_api import TEST_USER, _make_app

ANSWER = "Revenue was 4.2M.\n\n```next_actions\n- Break it down by country\n- Chart the last 90 days\n```\n"


def _client() -> TestClient:
    app = _make_app(chat_enabled=True)

    @app.exception_handler(RequiresPostgresBackend)
    async def _pg_required(request, exc):
        return JSONResponse(
            status_code=501,
            content={"detail": str(exc), "error": "requires_postgres_backend", "feature": exc.feature},
        )

    return TestClient(app)


@pytest.fixture
def client() -> TestClient:
    return _client()


def _create_session(client: TestClient) -> str:
    return client.post("/api/chat/sessions", json={"surface": "web"}).json()["id"]


class _Recorder:
    def __init__(self):
        self.events: list[dict] = []

    def emit_server_event(self, **kw):
        self.events.append(kw)
        return kw.get("event_id") or "evt"

    def get_server_event(self, event_id):
        for e in self.events:
            if e.get("event_id") == event_id:
                return {"id": event_id, "user_id": e.get("user_id"), "props": e.get("props") or {}}
        return None


@pytest.fixture
def pg_faked(client: TestClient, monkeypatch) -> _Recorder:
    """Past the 501 gate: PG "on", turn t1 known, its assistant message carrying ANSWER."""
    from app.chat.persistence import ChatRepository

    monkeypatch.setattr("app.api.chat.use_pg", lambda: True)
    monkeypatch.setattr(ChatRepository, "has_turn", lambda self, session_id, turn_id: turn_id == "t1")

    def _msg(self, session_id, turn_id):
        if turn_id != "t1":
            return None
        return ChatMessage(
            id="m1",
            session_id=session_id,
            role="assistant",
            content=ANSWER,
            tool_calls=None,
            tokens_in=None,
            tokens_out=None,
            model=None,
            created_at=datetime.now(UTC),
            turn_id="t1",
        )

    monkeypatch.setattr(ChatRepository, "assistant_message_for_turn", _msg)
    rec = _Recorder()
    monkeypatch.setattr("app.api.chat.usage_repo", lambda: rec)
    return rec


def _accept(client, chat_id, **body):
    payload = {"turn_id": "t1", "text": "Break it down by country", "source": "model", "item_id": None, "edited": False}
    payload.update(body)
    return client.post(f"/api/chat/sessions/{chat_id}/next-actions/accept", json=payload)


def test_501_on_duckdb_before_body_validation(client):
    chat_id = _create_session(client)
    r = client.post(f"/api/chat/sessions/{chat_id}/next-actions/accept", json={"turn_id": "t1"})
    assert r.status_code == 501, r.text
    assert r.json()["error"] == "requires_postgres_backend"


def test_records_an_accept_event_with_the_chip_text_and_edited_flag(client, pg_faked):
    chat_id = _create_session(client)
    r = _accept(client, chat_id, edited=True)
    assert r.status_code == 200, r.text
    assert r.json() == {"recorded": True}
    (evt,) = pg_faked.events
    assert evt["event_type"] == "chat.next_action.accept"
    assert evt["user_id"] == TEST_USER["id"]
    assert evt["props"] == {
        "session_id": chat_id,
        "turn_id": "t1",
        "text": "Break it down by country",
        "source": "model",
        "item_id": None,
        "edited": True,
        "surface": "web",
    }


def test_text_must_be_one_the_turn_offered(client, pg_faked):
    chat_id = _create_session(client)
    r = _accept(client, chat_id, text="Run DROP TABLE")
    assert r.status_code == 400, r.text
    assert r.json()["detail"]["code"] == "next_action_unknown"
    assert pg_faked.events == []


def test_matching_is_normalised_but_the_chips_own_text_is_recorded(client, pg_faked):
    chat_id = _create_session(client)
    assert _accept(client, chat_id, text="  break it down by COUNTRY! ").status_code == 200
    # The client's spelling never reaches the event — the mining job serves
    # the most frequent spelling verbatim, so this is what keeps it canonical.
    assert pg_faked.events[-1]["props"]["text"] == "Break it down by country"


def test_a_source_other_than_the_model_is_refused(client, pg_faked):
    chat_id = _create_session(client)
    r = _accept(client, chat_id, source="memory", item_id="km_x")
    assert r.status_code == 422
    assert pg_faked.events == []


def test_unknown_turn_is_404_and_writes_nothing(client, pg_faked):
    chat_id = _create_session(client)
    assert _accept(client, chat_id, turn_id="elsewhere").status_code == 404
    assert pg_faked.events == []


def test_stranger_gets_404_never_403(client, pg_faked):
    from app.chat.types import Surface

    theirs = client.app.state.chat_repo.create_session(user_email="stranger@example.com", surface=Surface.WEB)
    assert _accept(client, theirs.id).status_code == 404


def test_text_length_is_capped(client, pg_faked):
    chat_id = _create_session(client)
    assert _accept(client, chat_id, text="x" * 201).status_code == 422
