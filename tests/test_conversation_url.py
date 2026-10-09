from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api.agent_runtime import AgentRunListOut, AgentRunOut, _serialize_run
from app.chat.conversation_link import ConversationLinks, conversation_url, viewer_email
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


_SESSION_OWNER = {"id": "u_session", "email": "session-owner@example.com"}
_AGENT_OWNER = {"id": "u_agent", "email": "agent-owner@example.com"}
_GRANTEE = {"id": "u_grantee", "email": "grantee@example.com"}
_PARTICIPANT = {"id": "u_part", "email": "participant@example.com"}
_LEFT = {"id": "u_left", "email": "left@example.com"}

_OWNERS = {f"chat_{i}": _SESSION_OWNER["email"] for i in range(50)} | {"chat_abc": _SESSION_OWNER["email"]}
_LIVE = {("chat_abc", _PARTICIPANT["email"])}


@pytest.fixture
def sessions(monkeypatch):
    import src.repositories as repos

    calls: list[tuple[list[str], str]] = []

    def _openable(session_ids, email):
        calls.append((list(session_ids), email))
        return {sid for sid in session_ids if _OWNERS.get(sid) == email or (sid, email) in _LIVE}

    monkeypatch.setattr(repos, "chat_session_repo", lambda: SimpleNamespace(openable_session_ids=_openable))
    return calls


def _url_for(viewer, **overrides):
    row = _run_row(**overrides)
    return _serialize_run(row, ConversationLinks.resolve(viewer_email(viewer), [row["session_id"]]))["url"]


def test_the_session_owner_gets_the_conversation_url(sessions):
    assert _url_for(_SESSION_OWNER) == "/chat?session=chat_abc"
    row = _run_row()
    body = _serialize_run(row, ConversationLinks.resolve(viewer_email(_SESSION_OWNER), [row["session_id"]]))
    assert AgentRunOut.model_validate(body).url == "/chat?session=chat_abc"


def test_a_live_participant_gets_the_conversation_url(sessions):
    assert _url_for(_PARTICIPANT) == "/chat?session=chat_abc"


def test_the_agent_owner_who_cannot_open_the_session_gets_null(sessions):
    assert _url_for(_AGENT_OWNER) is None


def test_another_grantee_gets_null(sessions):
    assert _url_for(_GRANTEE) is None


def test_a_participant_who_left_gets_null(sessions):
    assert _url_for(_LEFT) is None


def test_an_unknown_session_gets_null(sessions):
    assert _url_for(_SESSION_OWNER, session_id="chat_gone") is None


def test_a_viewer_without_an_email_gets_null_without_a_query(sessions):
    assert _url_for(object()) is None
    assert sessions == []


def test_serializing_without_a_viewer_never_links(sessions):
    assert _serialize_run(_run_row())["url"] is None
    assert sessions == []


def test_a_page_of_distinct_sessions_is_resolved_in_one_query(sessions):
    rows = [_run_row(id=f"run_{i}", session_id=f"chat_{i}") for i in range(50)]
    rows += [_run_row(id="run_dup", session_id="chat_0"), _run_row(id="run_none", session_id=None)]
    links = ConversationLinks.resolve(viewer_email(_SESSION_OWNER), [r["session_id"] for r in rows])
    urls = [_serialize_run(r, links)["url"] for r in rows]
    assert len(sessions) == 1
    assert sorted(sessions[0][0]) == sorted(f"chat_{i}" for i in range(50))
    assert urls[:50] == [f"/chat?session=chat_{i}" for i in range(50)]
    assert urls[50] == "/chat?session=chat_0"
    assert urls[51] is None


def test_a_repo_failure_degrades_to_no_links(monkeypatch):
    import src.repositories as repos

    def _boom(session_ids, email):
        raise RuntimeError("db down")

    monkeypatch.setattr(repos, "chat_session_repo", lambda: SimpleNamespace(openable_session_ids=_boom))
    assert _url_for(_SESSION_OWNER) is None


def test_the_listing_handlers_resolve_links_off_the_event_loop(sessions, monkeypatch):
    import asyncio

    import app.api.agent_runtime as runtime

    offloaded: list[object] = []
    real = asyncio.to_thread

    async def _spy(fn, *args, **kwargs):
        offloaded.append(fn)
        return await real(fn, *args, **kwargs)

    monkeypatch.setattr(runtime.asyncio, "to_thread", _spy)
    links = asyncio.run(runtime._conversation_links(_SESSION_OWNER, [_run_row()]))
    assert offloaded == [ConversationLinks.resolve]
    assert links.url_for("chat_abc") == "/chat?session=chat_abc"


def test_a_run_without_a_session_has_a_null_url(sessions):
    body = _serialize_run(_run_row(session_id=None), ConversationLinks.resolve(viewer_email(_SESSION_OWNER), [None]))
    assert body["url"] is None
    page = AgentRunListOut.model_validate({"data": [body], "has_more": False, "next_cursor": None})
    assert page.model_dump()["data"][0]["url"] is None
    assert sessions == []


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
