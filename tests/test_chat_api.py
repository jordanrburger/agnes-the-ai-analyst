"""Tests for the chat REST API — POST/GET/DELETE sessions, 503 when disabled.

Fixture pattern: build a minimal FastAPI app with the chat router attached,
set up app.state manually (chat_manager + chat_repo), and override the
get_current_user dependency to inject a test user dict.
"""

from __future__ import annotations

import json
from datetime import UTC
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.auth.dependencies import get_current_user
from app.chat.config import ChatConfig
from app.chat.manager import ChatManager
from app.chat.persistence import ChatRepository
from app.switches import switch_value
from tests._system_db import migrated_system_db
from tests._wait import wait_until

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

TEST_USER = {"id": "user1", "email": "alice@test.com", "is_admin": False}


def _receive_delivery_frame(ws):
    for _ in range(4):
        frame = ws.receive_json()
        if frame.get("type") != "ready":
            return frame
        assert frame.get("heartbeat") is True or isinstance(frame.get("steering_supported"), bool), frame
    raise AssertionError("Expected a delivery response after readiness metadata")


def _make_mock_manager(repo: ChatRepository) -> ChatManager:
    """Return a ChatManager wired to a real repo but with a no-op provider."""
    from app.chat.workdir import WorkdirManager

    provider = MagicMock()
    provider.spawn = AsyncMock()

    workdir_mgr = MagicMock(spec=WorkdirManager)
    workdir_mgr.ensure_user_workdir = MagicMock()
    workdir_mgr.prepare_session_dir = MagicMock(return_value="/tmp/fake")

    # Pin the native provider: these tests assert on chat_<hex> session ids,
    # which `engine_session_id` replaces with UUIDs under the (default)
    # kai-agent provider.
    config = ChatConfig(enabled=True, concurrency_per_user=3, provider="docker")
    return ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=config,
    )


def _make_app(*, chat_enabled: bool = True) -> FastAPI:
    """Build a minimal FastAPI test app with the chat router attached."""
    from app.api.chat import router as chat_router

    app = FastAPI()
    app.include_router(chat_router)

    conn = migrated_system_db()
    repo = ChatRepository(conn)

    if chat_enabled:
        mgr = _make_mock_manager(repo)
        app.state.chat_manager = mgr
    # When chat_enabled=False we intentionally leave chat_manager absent.

    app.state.chat_repo = repo

    # Override auth so we don't need a running DuckDB system.db. Chat is now an
    # RBAC resource, so the endpoints depend on ``require_chat_access`` (which
    # internally resolves the user + checks the grant). Override that gate to
    # *delegate* to whatever get_current_user returns — skipping only the
    # access check (these tests exercise endpoint behavior, and some switch the
    # user mid-test). Default-deny is covered by test_chat_requires_rbac_grant.
    from app.api.chat import require_chat_access

    async def _granted_user(user: dict = Depends(get_current_user)) -> dict:
        return user

    app.dependency_overrides[get_current_user] = lambda: TEST_USER
    app.dependency_overrides[require_chat_access] = _granted_user

    return app


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def api_client() -> TestClient:
    return TestClient(_make_app(chat_enabled=True))


@pytest.fixture
def api_client_chat_disabled() -> TestClient:
    return TestClient(_make_app(chat_enabled=False))


@pytest.fixture
def logged_in_user():
    """Dummy fixture referenced by plan tests — value unused, auth is overridden."""
    return TEST_USER


# ---------------------------------------------------------------------------
# Tests (5 per plan Step 1)
# ---------------------------------------------------------------------------


def test_create_web_session(api_client: TestClient, logged_in_user):
    r = api_client.post("/api/chat/sessions", json={"surface": "web"})
    assert r.status_code == 201
    data = r.json()
    assert data["id"].startswith("chat_")
    assert "/stream" in data["ws_url"]
    assert data["ws_ticket"]


def test_an_engine_runtime_conversation_continues_after_a_provider_switch(api_client):
    """A conversation whose sandbox ref was left by the kai-agent engine is
    an ordinary conversation to a docker-provider instance: its history reads,
    and preparing it is accepted — the manager hands it over on spawn
    (app/chat/runtime_handoff.py) instead of refusing it."""
    created = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    chat_id = created["id"]
    repo = api_client.app.state.chat_repo
    repo.set_sandbox_ref(chat_id, sandbox_id=f"kai-engine:{chat_id}", runner_pid=1)
    repo.append_message(session_id=chat_id, role="assistant", content="Saved historical answer")

    history = api_client.get(f"/api/chat/sessions/{chat_id}/messages")
    assert history.status_code == 200
    assert "Saved historical answer" in history.text
    prepared = api_client.post(f"/api/chat/sessions/{chat_id}/prepare")
    assert prepared.status_code == 202
    assert repo.get_session(chat_id).archived is False
    assert repo.list_messages(chat_id)[0].content == "Saved historical answer"


def test_list_sessions(api_client: TestClient, logged_in_user):
    api_client.post("/api/chat/sessions", json={"surface": "web"})
    r = api_client.get("/api/chat/sessions")
    assert r.status_code == 200
    arr = r.json()
    assert len(arr) == 1
    assert arr[0]["surface"] == "web"


def test_list_sessions_collapses_repeated_questions_and_says_which_were_answered(
    api_client: TestClient, logged_in_user, monkeypatch
):
    repo = api_client.app.state.chat_repo

    def ask(question: str) -> str:
        chat_id = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()["id"]
        repo.append_message(session_id=chat_id, role="user", content=question)
        return chat_id

    older = ask("Summarize a document")
    newer = ask("Summarize a document")
    answered = ask("Which region sells more?")
    repo.append_message(session_id=answered, role="assistant", content="North.")

    classic = {row["id"]: row for row in api_client.get("/api/chat/sessions?collapse=1").json()}
    overview = {row["id"]: row for row in api_client.get("/api/chat/overview").json()["rows"]}

    assert {older, newer, answered} <= set(classic)
    assert "answered" not in classic[answered]
    assert overview[answered]["last_message_preview"] == ""
    assert "north" not in overview[answered]["search"]

    monkeypatch.setattr("app.api.chat.look_next", lambda request: True)
    rows = {row["id"]: row for row in api_client.get("/api/chat/sessions?collapse=1").json()}
    overview = {row["id"]: row for row in api_client.get("/api/chat/overview").json()["rows"]}

    assert overview[answered]["last_message_preview"] == "North."
    assert "north" in overview[answered]["search"]

    assert older not in rows
    assert rows[newer]["answered"] is False
    assert rows[answered]["answered"] is True
    assert rows[answered]["title"] == "Which region sells more"

    plain = {row["id"]: row for row in api_client.get("/api/chat/sessions").json()}

    assert {older, newer, answered} <= set(plain)
    assert plain[answered]["answered"] is True
    assert plain[answered]["title"] == "Which region sells more"


def test_created_session_and_its_list_row_say_whether_memory_is_off(api_client: TestClient, logged_in_user):
    created = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    assert created["memory_off"] is False
    rows = api_client.get("/api/chat/sessions").json()
    assert [row["memory_off"] for row in rows] == [False]


def test_create_session_reports_the_agent_it_runs_as(api_client: TestClient, logged_in_user):
    """``agent_id`` on the wire.

    ``chat_sessions.agent_id`` has recorded this since v101 and both backends
    round-trip it into ``ChatSession``, but no response ever carried it — which
    is what made the composer's agent picker impossible to build: a client had
    no way to learn who a conversation was with. Never null, because an unnamed
    web session is attributed to the caller's default agent.
    """
    from src.repositories import agents_repo

    r = api_client.post("/api/chat/sessions", json={"surface": "web"})
    assert r.status_code == 201, r.text
    assert r.json()["agent_id"] == agents_repo().get_or_create_default(TEST_USER["id"])["id"]


def test_list_sessions_reports_the_agent_of_each(api_client: TestClient, logged_in_user):
    """Without this the sidebar cannot restore the picker's label on reopen."""
    created = api_client.post("/api/chat/sessions", json={"surface": "web"})
    assert created.status_code == 201, created.text
    r = api_client.get("/api/chat/sessions")
    assert r.status_code == 200
    row = next(s for s in r.json() if s["id"] == created.json()["id"])
    assert row["agent_id"] == created.json()["agent_id"]


def test_create_session_accepts_known_profile(api_client: TestClient, logged_in_user):
    r = api_client.post("/api/chat/sessions", json={"surface": "web", "profile": "data-package-builder"})
    assert r.status_code == 201, r.text


def test_create_session_rejects_unknown_profile(api_client: TestClient, logged_in_user):
    r = api_client.post("/api/chat/sessions", json={"surface": "web", "profile": "nope"})
    assert r.status_code == 400
    assert r.json()["detail"]["kind"] == "unknown_profile"


def test_get_messages_empty(api_client: TestClient, logged_in_user):
    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    r = api_client.get(f"/api/chat/sessions/{c['id']}/messages")
    assert r.status_code == 200
    assert r.json() == []


def test_get_messages_exposes_sender_email(api_client: TestClient, logged_in_user):
    """`chat.js` filters two things on `m.sender_email`: the ArrowUp prompt-recall
    stack (so a co-drive peer's prompt never surfaces under the owner's history)
    and `renderMessage`'s peer-attribution badge. Both read rows from THIS
    endpoint, which did not serialize the field — so `!m.sender_email` was
    unconditionally true, the recall filter was dead code, and peer names
    vanished from the transcript after a reload.

    The value is already carried by the repository layer and already exposed to
    participants by `/api/chat/copresence`; this route is owner-only (a
    non-owner gets 404 before reaching the payload), so serializing it here
    discloses nothing new.
    """
    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    repo = api_client.app.state.chat_repo
    repo.append_message(session_id=c["id"], role="user", content="mine", sender_email=None)
    repo.append_message(session_id=c["id"], role="user", content="theirs", sender_email="peer@example.com")

    rows = api_client.get(f"/api/chat/sessions/{c['id']}/messages").json()
    assert len(rows) == 2, rows
    assert all("sender_email" in r for r in rows), (
        "chat.js's recall filter and peer badge both read m.sender_email -- omitting it makes both dead code"
    )
    assert [r["sender_email"] for r in rows] == [None, "peer@example.com"]


def test_get_messages_exposes_the_submit_id_for_the_callers_own_user_rows_only(api_client: TestClient, logged_in_user):
    """Devin Review on #2701, round 6: `chat.js` reconciles a submit that was
    on the wire when the socket dropped against the rows persisted after
    the last one it had seen — and by text alone another tab of the SAME
    reader sending the same words settled it. The row now carries the
    submit's `client_msg_id` (migration 0133, Postgres; the frozen DuckDB
    backend drops it and the field reads null), handed out for the caller's
    own user rows only: a peer's id is a peer's business, and an
    assistant row has none."""
    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    repo = api_client.app.state.chat_repo
    repo.append_message(session_id=c["id"], role="user", content="mine", sender_email=None, client_msg_id="s-mine")
    repo.append_message(
        session_id=c["id"], role="user", content="theirs", sender_email="peer@example.com", client_msg_id="s-peer"
    )
    repo.append_message(session_id=c["id"], role="assistant", content="answer", client_msg_id="s-bogus")

    rows = api_client.get(f"/api/chat/sessions/{c['id']}/messages").json()
    assert [r["role"] for r in rows] == ["user", "user", "assistant"]
    assert all("client_msg_id" in r for r in rows), "chat.js reads m.client_msg_id on every row"
    assert rows[1]["client_msg_id"] is None, "a peer's submit id is never handed out"
    assert rows[2]["client_msg_id"] is None, "an assistant row carries none"
    # The DuckDB test backend drops the value (PG-only column); on Postgres
    # the same row would read "s-mine". Either way the key is present and
    # never a peer's.
    assert rows[0]["client_msg_id"] in (None, "s-mine")
    from app.api.chat import _own_client_msg_id

    class _Row:
        role = "user"
        sender_email = "me@example.com"
        client_msg_id = "s-1"

    assert _own_client_msg_id(_Row(), {"email": "me@example.com"}) == "s-1"
    assert _own_client_msg_id(_Row(), {"email": "other@example.com"}) is None


def test_a_follow_up_verifies_a_document_read_in_an_earlier_turn(api_client: TestClient, logged_in_user):
    """TEAG-216: turn 1 reads Acme_Report.pdf via a real tool call and cites
    it — verified. Turn 2 answers from context already in the model's
    memory, with no new tool call, and cites the SAME document — it must
    still verify, because the document WAS read earlier in this exact chat.
    A citation naming something nobody ever touched in the whole session
    must still come back unverified, so the fix must not turn the badge
    into a rubber stamp."""
    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    repo = api_client.app.state.chat_repo
    repo.append_message(
        session_id=c["id"],
        role="assistant",
        content="Forte: keep pushing the roadmap.\n\n```sources\ndocument: Acme_Report.pdf\n```\n",
        tool_calls=[{"tool": "Bash", "args": {"command": "agnes facts search engagement acme"}}],
        parts=[
            {
                "type": "tool",
                "tool_use_id": "c1",
                "tool": "Bash",
                "args": {"command": "agnes facts search engagement acme"},
                "state": "output-available",
                "result": "1. Acme_Report.pdf (engagement:acme)",
                "is_error": False,
            }
        ],
    )
    repo.append_message(
        session_id=c["id"],
        role="assistant",
        content=(
            "Shorter version, same source.\n\n```sources\ndocument: Acme_Report.pdf\ndocument: Never_Read.pdf\n```\n"
        ),
    )

    rows = api_client.get(f"/api/chat/sessions/{c['id']}/messages").json()
    assert [claim["verified"] for claim in rows[0]["sources"]["claims"]] == [True], "turn 1 verifies its own reads"
    follow_up_claims = {claim["ref"]: claim["verified"] for claim in rows[1]["sources"]["claims"]}
    assert follow_up_claims == {
        "Acme_Report.pdf": True,
        "Never_Read.pdf": False,
    }, "a follow-up must see an earlier turn's tool activity, but still catch a citation nothing ever touched"


def test_an_after_id_delta_fetch_still_sees_earlier_tool_activity(api_client: TestClient, logged_in_user):
    """Devin Review on this PR: `chat.js`'s `_ownRowsAfter` calls this
    endpoint with `?after_id=<X>` to fetch only what's new since a reconnect
    — the SQL layer returns just the tail, so an accumulator built only from
    the returned rows would re-open TEAG-216 for exactly that response. The
    seed (this chat's recent tail, gathered independently of `after_id`)
    must close that gap."""
    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    repo = api_client.app.state.chat_repo
    first = repo.append_message(
        session_id=c["id"],
        role="assistant",
        content="Forte: keep pushing the roadmap.\n\n```sources\ndocument: Acme_Report.pdf\n```\n",
        tool_calls=[{"tool": "Bash", "args": {"command": "agnes facts search engagement acme"}}],
        parts=[
            {
                "type": "tool",
                "tool_use_id": "c1",
                "tool": "Bash",
                "args": {"command": "agnes facts search engagement acme"},
                "state": "output-available",
                "result": "1. Acme_Report.pdf (engagement:acme)",
                "is_error": False,
            }
        ],
    )
    repo.append_message(
        session_id=c["id"],
        role="assistant",
        content="Shorter version, same source.\n\n```sources\ndocument: Acme_Report.pdf\n```\n",
    )

    rows = api_client.get(f"/api/chat/sessions/{c['id']}/messages", params={"after_id": first.id}).json()
    assert len(rows) == 1, "after_id must return only the tail, same as before this fix"
    claims = {claim["ref"]: claim["verified"] for claim in rows[0]["sources"]["claims"]}
    assert claims == {"Acme_Report.pdf": True}, (
        "a delta fetch must still see tool activity from before the cutoff it was given"
    )


def test_an_after_id_seed_does_not_verify_against_a_later_returned_messages_reads(
    api_client: TestClient, logged_in_user
):
    """Devin Review round 2: the seed above must stop AT the cursor, not
    include the whole recent-tail fetch. A: the after_id cursor, no tool
    activity of its own. B: cites Roadmap.pdf with no tool call — nothing
    before it has ever read that file, so it must stay unverified. C: runs
    the search and cites the same file — its OWN activity verifies it. A
    request after A returns [B, C]; B must not borrow C's evidence just
    because both landed in the same response."""
    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    repo = api_client.app.state.chat_repo
    a = repo.append_message(session_id=c["id"], role="assistant", content="Anything.")
    repo.append_message(
        session_id=c["id"],
        role="assistant",
        content="Roadmap: on track.\n\n```sources\ndocument: Roadmap.pdf\n```\n",
    )
    repo.append_message(
        session_id=c["id"],
        role="assistant",
        content="Found it.\n\n```sources\ndocument: Roadmap.pdf\n```\n",
        tool_calls=[{"tool": "Bash", "args": {"command": "agnes facts search roadmap"}}],
        parts=[
            {
                "type": "tool",
                "tool_use_id": "c1",
                "tool": "Bash",
                "args": {"command": "agnes facts search roadmap"},
                "state": "output-available",
                "result": "1. Roadmap.pdf",
                "is_error": False,
            }
        ],
    )

    rows = api_client.get(f"/api/chat/sessions/{c['id']}/messages", params={"after_id": a.id}).json()
    assert len(rows) == 2
    b_claims = {claim["ref"]: claim["verified"] for claim in rows[0]["sources"]["claims"]}
    c_claims = {claim["ref"]: claim["verified"] for claim in rows[1]["sources"]["claims"]}
    assert b_claims == {"Roadmap.pdf": False}, "B must not verify against evidence C only produces later"
    assert c_claims == {"Roadmap.pdf": True}, "C verifies from its own tool activity, unaffected by the fix"


def test_wire_timestamps_carry_a_utc_offset(api_client: TestClient, logged_in_user):
    """Sessions and messages must emit offset-bearing datetimes on the wire.

    Both routes used to pre-stringify with ``.isoformat()``, which bypassed
    the app-wide datetime encoder (``app/serialization.py``) — a naive-UTC
    read went out offset-less, ``new Date(...)`` in the browser parsed it as
    LOCAL time, and every reloaded timestamp shifted by the viewer's UTC
    offset (a message sent at 14:21 CEST reloaded as 12:21). Returning the
    raw ``datetime`` lets the encoder label it ``+00:00``.
    """
    import app.serialization  # noqa: F401 — installs the ENCODERS_BY_TYPE override
    from tests.test_datetime_serialization import ISO_WITH_OFFSET

    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    repo = api_client.app.state.chat_repo
    repo.append_message(session_id=c["id"], role="user", content="hi", sender_email=None)

    session = api_client.get("/api/chat/sessions").json()[0]
    assert ISO_WITH_OFFSET.match(session["started_at"]), session["started_at"]

    row = api_client.get(f"/api/chat/sessions/{c['id']}/messages").json()[0]
    assert ISO_WITH_OFFSET.match(row["created_at"]), row["created_at"]


def test_archive_session(api_client: TestClient, logged_in_user):
    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    r = api_client.delete(f"/api/chat/sessions/{c['id']}")
    assert r.status_code == 204
    r2 = api_client.get("/api/chat/sessions")
    assert r2.json() == []  # archived sessions excluded


def test_create_when_disabled(api_client_chat_disabled: TestClient, logged_in_user):
    r = api_client_chat_disabled.post("/api/chat/sessions", json={"surface": "web"})
    assert r.status_code == 503
    assert r.json()["detail"]["kind"] == "chat_disabled"


def test_reissue_ticket_for_existing_session(api_client: TestClient, logged_in_user):
    """``POST /sessions/{id}/ticket`` mints a fresh WS ticket against the
    SAME chat_id — used by the frontend when the user clicks an old
    conversation in the sidebar after their WS dropped. Resuming via
    the existing session preserves message history threading. Without
    this endpoint the frontend can only ``POST /sessions`` which creates
    a brand-new session each time, defeating the point of the sidebar."""
    created = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    chat_id = created["id"]
    original_ticket = created["ws_ticket"]

    r = api_client.post(f"/api/chat/sessions/{chat_id}/ticket")
    assert r.status_code == 201
    body = r.json()
    assert body["id"] == chat_id
    assert body["ws_ticket"]
    assert body["ws_ticket"] != original_ticket  # fresh
    assert body["ws_url"].startswith(f"/api/chat/sessions/{chat_id}/stream?ticket=")


_SESSION_ROUTES = [
    pytest.param("post", "ticket", None, id="ticket"),
    pytest.param("post", "prepare", None, id="prepare"),
    pytest.param("put", "pin", {"pinned": True}, id="pin"),
    pytest.param("put", "title", {"title": "hijacked"}, id="rename"),
]


@pytest.mark.parametrize(("method", "route", "body"), _SESSION_ROUTES)
def test_session_route_404_for_unknown_session(api_client: TestClient, logged_in_user, method, route, body):
    r = api_client.request(method, f"/api/chat/sessions/chat_nonexistent/{route}", json=body)
    assert r.status_code == 404


@pytest.mark.parametrize(("method", "route", "body"), _SESSION_ROUTES)
def test_session_route_404_for_other_users_session(api_client: TestClient, logged_in_user, method, route, body):
    chat_id = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()["id"]
    before = api_client.get("/api/chat/sessions").json()[0]

    app = api_client.app
    app.dependency_overrides[get_current_user] = lambda: {
        "id": "user2",
        "email": "bob@test.com",
        "is_admin": False,
    }
    try:
        r = api_client.request(method, f"/api/chat/sessions/{chat_id}/{route}", json=body)
        assert r.status_code == 404
    finally:
        app.dependency_overrides[get_current_user] = lambda: TEST_USER

    after = api_client.get("/api/chat/sessions").json()[0]
    assert after["id"] == chat_id
    assert after["pinned"] is False
    assert after["title"] == before["title"]


def test_prepare_session_starts_a_prewarm(api_client: TestClient, logged_in_user):
    """``POST /sessions/{id}/prepare`` is what the composer calls on focus, so
    the engine can build the sandbox while the user types instead of after
    they hit send."""
    created = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    chat_id = created["id"]

    r = api_client.post(f"/api/chat/sessions/{chat_id}/prepare")
    assert r.status_code == 202
    assert r.json() == {"started": True}

    # The manager owns the dedupe: a second focus inside the cooldown spends
    # nothing, and still answers 202 rather than an error the composer would
    # have to handle.
    again = api_client.post(f"/api/chat/sessions/{chat_id}/prepare")
    assert again.status_code == 202
    assert again.json() == {"started": False}


# ---------------------------------------------------------------------------
# RBAC gate — chat is default-deny
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Task 10: ws disconnect detaches (not kills) + paused flag in session list
# ---------------------------------------------------------------------------


def _make_app_with_fake_provider() -> FastAPI:
    """Like _make_app but wires a real FakeProvider so attach/detach_sink work."""
    from fastapi import FastAPI

    from app.api.chat import router as chat_router
    from app.chat.config import ChatConfig
    from app.chat.workdir import WorkdirManager
    from tests.chat_fakes import FakeProvider

    app = FastAPI()
    app.include_router(chat_router)

    conn = migrated_system_db()
    repo = ChatRepository(conn)

    fake_provider = FakeProvider()
    workdir_mgr = MagicMock(spec=WorkdirManager)
    workdir_mgr.ensure_user_workdir = MagicMock()
    workdir_mgr.prepare_session_dir = MagicMock(return_value="/tmp/fake")

    config = ChatConfig(
        enabled=True,
        provider="docker",
        concurrency_per_user=3,
        on_detach="pause",
        detach_linger_seconds=0,
        idle_grace_seconds=0,
    )
    mgr = ChatManager(
        provider=fake_provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=config,
    )
    app.state.chat_manager = mgr
    app.state.chat_repo = repo
    app.state._fake_provider = fake_provider

    from app.api.chat import require_chat_access
    from app.auth.dependencies import get_current_user

    async def _granted_user(user: dict = Depends(get_current_user)) -> dict:
        return user

    app.dependency_overrides[get_current_user] = lambda: TEST_USER
    app.dependency_overrides[require_chat_access] = _granted_user
    return app


@pytest.fixture
def fake_provider_client():
    return TestClient(_make_app_with_fake_provider())


def test_ws_disconnect_detaches_but_does_not_kill(fake_provider_client: TestClient):
    """After WS closes, the manager session stays in _live (ACTIVE or linger),
    the runner handle is not killed — only the sink is detached."""
    app = fake_provider_client.app
    mgr = app.state.chat_manager
    provider = app.state._fake_provider

    created = fake_provider_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    chat_id = created["id"]
    ticket_resp = fake_provider_client.post(f"/api/chat/sessions/{chat_id}/ticket").json()
    ws_url = ticket_resp["ws_url"]

    with fake_provider_client.websocket_connect(ws_url) as ws:
        # Drain the ready frame emitted by _seat_sink.
        frame = ws.receive_json()
        assert frame["type"] == "ready"
        # WS disconnects here (context manager exit).

    # Session must still be in the live registry (not killed).
    import asyncio

    loop = asyncio.new_event_loop()
    try:
        live = mgr._live.get(chat_id)
        assert live is not None, "session was removed from _live on WS close — should stay"
        # Handle must not have been killed (linger_task may or may not have fired
        # yet, but if it fired with linger=0 and paused, handle becomes None after
        # pause — the important invariant is we never called handle.kill()).
        provider_handle = provider.spawned[0] if provider.spawned else None
        if provider_handle is not None:
            assert not provider_handle.killed, "handle was hard-killed on WS disconnect"
    finally:
        loop.close()


def test_ws_stream_tells_a_computer_start_while_the_socket_is_open(fake_provider_client: TestClient, monkeypatch):
    monkeypatch.setattr("src.computers.config.switch_value", lambda name: name == "computers" or switch_value(name))
    mgr = fake_provider_client.app.state.chat_manager
    chat_id = fake_provider_client.post("/api/chat/sessions", json={"surface": "web"}).json()["id"]
    ws_url = fake_provider_client.post(f"/api/chat/sessions/{chat_id}/ticket").json()["ws_url"]
    with fake_provider_client.websocket_connect(ws_url) as ws:
        seen = [ws.receive_json()]
        while seen[-1].get("steering_supported") is None:
            seen.append(ws.receive_json())
        assert not any(f.get("computer_starting") for f in seen)
        mgr.__dict__.setdefault("_computer_spawns", set()).add(chat_id)
        try:
            frame = ws.receive_json()
        finally:
            mgr.__dict__["_computer_spawns"].discard(chat_id)
    assert (frame["type"], frame.get("heartbeat"), frame.get("computer_starting")) == ("ready", True, True)


def test_ws_stream_closes_4503_on_coordination_unavailable(fake_provider_client: TestClient, monkeypatch):
    """A coordination backend blip (e.g. Redis unreachable) during ticket
    consume must close the WS with 4503, not propagate an uncaught
    ``CoordinationUnavailable`` out of the WS handler — FastAPI's HTTP
    exception handler does not cover the WS scope, so an unhandled raise
    here would drop the connection ungracefully with a traceback."""
    from starlette.websockets import WebSocketDisconnect

    import app.api.chat as chat_mod
    from app.coordination.base import CoordinationUnavailable

    created = fake_provider_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    chat_id = created["id"]
    ticket_resp = fake_provider_client.post(f"/api/chat/sessions/{chat_id}/ticket").json()
    ws_url = ticket_resp["ws_url"]

    def _raise(_ticket: str):
        raise CoordinationUnavailable("redis blip")

    monkeypatch.setattr(chat_mod, "_consume_session_ticket", _raise)

    with pytest.raises(WebSocketDisconnect) as excinfo, fake_provider_client.websocket_connect(ws_url) as ws:
        ws.receive_json()
    assert excinfo.value.code == 4503


def test_ws_stream_answers_delivery_failed_on_an_unexpected_send_error(fake_provider_client: TestClient, monkeypatch):
    """TEAG-126 ("submitted prompts silently disappear"): an exception
    between receiving a ``user_msg`` and persisting it — a DB error out of
    ``append_message``, an ``InboundPublishFailed``, anything reader_loop
    has no narrower handler for — used to unwind the WS handler and let
    uvicorn close the socket with no explanation, which the client could not
    tell apart from its message never having left the tab. It must instead
    answer on the SAME socket with a typed ``delivery_failed`` frame, never
    the exception text (security playbook: no internals to the client), and
    leave the socket open for a retry."""
    app = fake_provider_client.app
    mgr = app.state.chat_manager

    created = fake_provider_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    chat_id = created["id"]
    ticket_resp = fake_provider_client.post(f"/api/chat/sessions/{chat_id}/ticket").json()
    ws_url = ticket_resp["ws_url"]

    calls = {"n": 0}

    async def _boom(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("boom: internal db handle exploded at /data/state/system.duckdb")

    monkeypatch.setattr(mgr, "send_user_message", _boom)

    with fake_provider_client.websocket_connect(ws_url) as ws:
        frame = ws.receive_json()
        assert frame["type"] == "ready"
        ws.send_json({"type": "user_msg", "text": "hello"})
        err = _receive_delivery_frame(ws)
        assert err["type"] == "error"
        assert err["kind"] == "delivery_failed"
        # Fixed copy only — nothing from the exception leaks to the client.
        assert "boom" not in err["message"]
        assert "RuntimeError" not in err["message"]
        assert "duckdb" not in err["message"].lower()
        # The socket is still usable: a second submit reaches the (now
        # succeeding) manager instead of a closed connection. If the
        # exception had been left to unwind the handler, the `err =
        # ws.receive_json()` above would itself have raised
        # WebSocketDisconnect rather than returning this frame.
        ws.send_json({"type": "user_msg", "text": "hello again"})
        wait_until(lambda: calls["n"] == 2)
    assert calls["n"] == 2


@pytest.mark.parametrize(
    ("client_msg_id", "expected_id"),
    [
        pytest.param("submit-abc", "submit-abc", id="short-id"),
        pytest.param("submit-" + "x" * 121 + "overflow", "submit-" + "x" * 121, id="id-capped-at-128"),
    ],
)
def test_ws_stream_acks_a_persisted_submit_with_its_client_msg_id(
    fake_provider_client: TestClient, monkeypatch, client_msg_id, expected_id
):
    from contextlib import ExitStack

    app = fake_provider_client.app
    repo = app.state.chat_repo
    created = fake_provider_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    chat_id = created["id"]
    sender = TEST_USER["email"]
    ws_url = fake_provider_client.post(f"/api/chat/sessions/{chat_id}/ticket").json()["ws_url"]

    with ExitStack() as sockets:
        ws = sockets.enter_context(fake_provider_client.websocket_connect(ws_url))
        assert ws.receive_json()["type"] == "ready"
        ws.send_json({"type": "user_msg", "text": "hello", "client_msg_id": client_msg_id})
        frame = _receive_delivery_frame(ws)
        rows = repo.list_messages(chat_id)
        assert [(row.role, row.content, row.sender_email) for row in rows] == [("user", "hello", sender)]
        persisted = repo.get_message_by_client_msg_id(chat_id, expected_id)
        turn = {"turn_id": persisted.turn_id} if persisted is not None and persisted.turn_id else {}
        assert frame == {"type": "user_message_ack", "client_msg_id": expected_id, "message_id": rows[0].id, **turn}
        ws.send_json({"type": "user_msg", "text": "hello", "client_msg_id": expected_id})
        for _ in range(8):
            duplicate = _receive_delivery_frame(ws)
            if duplicate["type"] == "user_message_ack":
                break
            assert duplicate["type"] in {"user_msg", "session_renamed"}
        else:
            pytest.fail("Expected the repeated submit's acknowledgement")
        assert duplicate == {
            "type": "user_message_ack",
            "client_msg_id": expected_id,
            "duplicate": True,
        }
        assert [row.id for row in repo.list_messages(chat_id)] == [rows[0].id]


@pytest.mark.parametrize(("cause", "kind"), [(None, "delivery_failed"), ("cap", "concurrency_cap")])
def test_ws_stream_reports_a_persisted_but_undelivered_submit_without_inviting_a_retry(
    fake_provider_client: TestClient, monkeypatch, cause, kind
):
    """Devin Review on #2701: the row exists, only the runner hand-off failed.
    Answering plain `delivery_failed` made the client refill the composer and
    the retry landed a second row. `persisted: true` names the row instead."""
    from app.api.chat import _CONVERSATION_LIMIT_UNDELIVERED_MESSAGE
    from app.chat.manager import (
        DELIVERY_FAILED_AFTER_PERSIST_MESSAGE,
        ConcurrencyCapHit,
        UserMessagePersistedButUndelivered,
    )

    app = fake_provider_client.app
    mgr = app.state.chat_manager
    created = fake_provider_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    chat_id = created["id"]
    ws_url = fake_provider_client.post(f"/api/chat/sessions/{chat_id}/ticket").json()["ws_url"]

    async def _after_persist(*args, **kwargs):
        refused = UserMessagePersistedButUndelivered("msg-row-1", kwargs.get("client_msg_id"))
        if cause == "cap":
            raise refused from ConcurrencyCapHit("The active conversation limit was reached")
        raise refused

    monkeypatch.setattr(mgr, "send_user_message", _after_persist)

    with fake_provider_client.websocket_connect(ws_url) as ws:
        assert ws.receive_json()["type"] == "ready"
        ws.send_json({"type": "user_msg", "text": "hello", "client_msg_id": "submit-abc"})
        frame = ws.receive_json()
        while frame["type"] != "error":
            frame = ws.receive_json()
        assert frame["kind"] == kind
        assert frame["persisted"] is True
        assert frame["client_msg_id"] == "submit-abc"
        assert frame["message_id"] == "msg-row-1"
        assert frame["message"] == (
            _CONVERSATION_LIMIT_UNDELIVERED_MESSAGE if cause else DELIVERY_FAILED_AFTER_PERSIST_MESSAGE
        )
        # The socket is still the reader's: a second submit is answered too.
        ws.send_json({"type": "user_msg", "text": "again", "client_msg_id": "submit-def"})
        frame = ws.receive_json()
        while frame["type"] != "error":
            frame = ws.receive_json()
        assert frame["client_msg_id"] == "submit-def"


def test_ws_stream_nacks_a_refused_submit_by_its_client_msg_id(fake_provider_client: TestClient, monkeypatch):
    """Devin Review on #2701: a sender-limit refusal is the server's answer to
    ONE submit; the broadcast error frame carries no id, so a small nack
    names it and the client stops tracking exactly that submit."""
    from app.chat.manager import SENDER_LIMIT_REASONS

    app = fake_provider_client.app
    mgr = app.state.chat_manager
    created = fake_provider_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    chat_id = created["id"]
    ws_url = fake_provider_client.post(f"/api/chat/sessions/{chat_id}/ticket").json()["ws_url"]
    # A BUDGET reason, picked by name: the set also carries the companion
    # refusal, which the route names differently (see the next test).
    reason = "daily_budget_exhausted"
    assert reason in SENDER_LIMIT_REASONS

    async def _refused(*args, **kwargs):
        raise RuntimeError(reason)

    monkeypatch.setattr(mgr, "send_user_message", _refused)

    with fake_provider_client.websocket_connect(ws_url) as ws:
        assert ws.receive_json()["type"] == "ready"
        ws.send_json({"type": "user_msg", "text": "hello", "client_msg_id": "submit-abc"})
        frame = ws.receive_json()
        while frame["type"] != "user_message_nack":
            frame = ws.receive_json()
        assert frame["client_msg_id"] == "submit-abc"
        assert frame["reason"] == "sender_limit"


def test_ws_stream_nacks_a_companion_refusal_as_companion_access(fake_provider_client: TestClient, monkeypatch):
    """An `artifact-companion` refusal (Ask Agnes phase 2, B5a) rides the
    sender-limit path — the socket stays attached, the submit is nacked —
    but is named for what it is, so a companion page can say "closed" rather
    than "try again tomorrow"."""
    app = fake_provider_client.app
    mgr = app.state.chat_manager
    created = fake_provider_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    chat_id = created["id"]
    ws_url = fake_provider_client.post(f"/api/chat/sessions/{chat_id}/ticket").json()["ws_url"]

    async def _refused(*args, **kwargs):
        from app.chat.manager import CompanionTurnRefused

        raise CompanionTurnRefused("artifact_chat_disabled")

    monkeypatch.setattr(mgr, "send_user_message", _refused)

    with fake_provider_client.websocket_connect(ws_url) as ws:
        assert ws.receive_json()["type"] == "ready"
        ws.send_json({"type": "user_msg", "text": "hello", "client_msg_id": "submit-cmp"})
        frame = ws.receive_json()
        while frame["type"] != "user_message_nack":
            frame = ws.receive_json()
        assert frame["client_msg_id"] == "submit-cmp"
        assert frame["reason"] == "companion_access"


def test_ws_stream_refuses_a_selection_on_a_plain_session(fake_provider_client: TestClient, monkeypatch):
    """Ask Agnes phase 2 (C3): the `selection` field of a `user_msg` frame is
    honoured only on an `artifact-companion` session. Anywhere else the
    whole frame is refused — a nack naming `selection_unsupported`, nothing
    persisted, the manager never asked — rather than the quote being
    silently dropped from the question."""
    app = fake_provider_client.app
    mgr = app.state.chat_manager
    created = fake_provider_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    chat_id = created["id"]
    ws_url = fake_provider_client.post(f"/api/chat/sessions/{chat_id}/ticket").json()["ws_url"]
    calls: list = []

    async def _record(*args, **kwargs):
        calls.append((args, kwargs))
        return "msg-row-1"

    monkeypatch.setattr(mgr, "send_user_message", _record)

    with fake_provider_client.websocket_connect(ws_url) as ws:
        assert ws.receive_json()["type"] == "ready"
        ws.send_json(
            {"type": "user_msg", "text": "why?", "client_msg_id": "submit-sel", "selection": {"exact": "grew 12 %"}}
        )
        frame = ws.receive_json()
        while frame["type"] != "user_message_nack":
            frame = ws.receive_json()
        assert frame["client_msg_id"] == "submit-sel"
        assert frame["reason"] == "selection_unsupported"
        # A frame WITHOUT the field on the same socket still goes through.
        ws.send_json({"type": "user_msg", "text": "why?", "client_msg_id": "submit-plain"})
        frame = ws.receive_json()
        while frame["type"] != "user_message_ack":
            frame = ws.receive_json()
        assert frame["client_msg_id"] == "submit-plain"
    assert len(calls) == 1 and calls[0][0][1] == "why?"


def _attachable_world(monkeypatch, readable: bool):
    """One artifact, `art_ok`/`shr_ok`, readable by grant or not at all."""
    from tests.test_artifacts_companion_context import USER, _pub

    pub = _pub(id="art_ok", share_id="shr_ok", head_version=2, title="Quarterly report")

    class _Artifacts:
        def get(self, ref):
            return dict(pub) if ref == "art_ok" else None

        def get_by_share_id(self, ref):
            return dict(pub) if ref == "shr_ok" else None

    class _Users:
        def get_by_email(self, email):
            return dict(USER, email=email)

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _Artifacts())
    monkeypatch.setattr("src.repositories.users_repo", lambda: _Users())
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, pub: "read" if readable else None)
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": True, "external_access": "allow"})


def test_ws_stream_attaches_artifacts_on_a_plain_session(fake_provider_client: TestClient, monkeypatch):
    """ "+ → Artifact" (#2983 PR D): the `artifacts` field of a `user_msg`
    frame is honoured on a plain session — the manager receives the
    server-composed block ahead of the question, never the bare text or the
    client's list."""
    from app.chat.artifact_attachments import split_attached

    app = fake_provider_client.app
    mgr = app.state.chat_manager
    created = fake_provider_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    chat_id = created["id"]
    ws_url = fake_provider_client.post(f"/api/chat/sessions/{chat_id}/ticket").json()["ws_url"]
    _attachable_world(monkeypatch, readable=True)
    calls: list = []

    async def _record(*args, **kwargs):
        calls.append((args, kwargs))
        return "msg-row-1"

    monkeypatch.setattr(mgr, "send_user_message", _record)

    with fake_provider_client.websocket_connect(ws_url) as ws:
        assert ws.receive_json()["type"] == "ready"
        ws.send_json(
            {"type": "user_msg", "text": "summarize", "client_msg_id": "submit-art", "artifacts": [{"ref": "shr_ok"}]}
        )
        frame = ws.receive_json()
        while frame["type"] != "user_message_ack":
            assert frame["type"] != "user_message_nack", frame
            frame = ws.receive_json()
        assert frame["client_msg_id"] == "submit-art"
    assert len(calls) == 1
    parsed = split_attached(calls[0][0][1])
    assert parsed is not None
    assert parsed[0] == [{"ref": "shr_ok", "version": 2, "title": "Quarterly report"}] and parsed[1] == "summarize"


def test_ws_stream_refuses_an_unreadable_artifact_without_persisting(fake_provider_client: TestClient, monkeypatch):
    """A ref the sender may not read refuses the WHOLE message: an `error`
    frame naming the submit (so the text goes back to the composer) that
    names no artifact, a nack, and the manager never asked."""
    app = fake_provider_client.app
    mgr = app.state.chat_manager
    created = fake_provider_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    chat_id = created["id"]
    ws_url = fake_provider_client.post(f"/api/chat/sessions/{chat_id}/ticket").json()["ws_url"]
    _attachable_world(monkeypatch, readable=False)
    calls: list = []

    async def _record(*args, **kwargs):
        calls.append((args, kwargs))
        return "msg-row-1"

    monkeypatch.setattr(mgr, "send_user_message", _record)

    with fake_provider_client.websocket_connect(ws_url) as ws:
        assert ws.receive_json()["type"] == "ready"
        ws.send_json(
            {"type": "user_msg", "text": "summarize", "client_msg_id": "submit-bad", "artifacts": [{"ref": "art_ok"}]}
        )
        frames = []
        frame = ws.receive_json()
        while frame["type"] != "user_message_nack":
            frames.append(frame)
            frame = ws.receive_json()
        assert frame == {"type": "user_message_nack", "client_msg_id": "submit-bad", "reason": "artifact_not_found"}
        errors = [f for f in frames if f["type"] == "error"]
        assert len(errors) == 1
        assert errors[0]["kind"] == "artifact_not_found" and errors[0]["client_msg_id"] == "submit-bad"
        assert errors[0]["persisted"] is False
        assert "art_ok" not in errors[0]["message"] and "Quarterly" not in errors[0]["message"]
        # A frame WITHOUT the field on the same socket still goes through.
        ws.send_json({"type": "user_msg", "text": "plain", "client_msg_id": "submit-plain"})
        frame = ws.receive_json()
        while frame["type"] != "user_message_ack":
            frame = ws.receive_json()
    assert len(calls) == 1 and calls[0][0][1] == "plain"


def test_ws_stream_answers_a_typed_501_frame_for_artifacts_on_the_duckdb_backend(
    fake_provider_client: TestClient, monkeypatch
):
    """Review P2: on the frozen DuckDB app-state backend `artifacts_repo()`
    raises `RequiresPostgresBackend`; uncaught on an accepted socket it
    closed the conversation. Answered instead as an `error` naming the
    submit (`requires_postgres_backend`, `persisted: false`) plus a nack;
    the socket stays, a plain frame still goes through."""
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    app = fake_provider_client.app
    mgr = app.state.chat_manager
    created = fake_provider_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    chat_id = created["id"]
    ws_url = fake_provider_client.post(f"/api/chat/sessions/{chat_id}/ticket").json()["ws_url"]
    calls: list = []

    async def _record(*args, **kwargs):
        calls.append((args, kwargs))
        return "msg-row-1"

    mgr.send_user_message = _record  # type: ignore[method-assign]

    # The sender has a user row (the resolver reads as them); the artifacts
    # repo is the REAL factory, PG-only, which is what raises here.
    class _Users:
        def get_by_email(self, email):
            return {"id": "u-alice", "email": email, "is_admin": False}

    monkeypatch.setattr("src.repositories.users_repo", lambda: _Users())
    with fake_provider_client.websocket_connect(ws_url) as ws:
        assert ws.receive_json()["type"] == "ready"
        ws.send_json({"type": "user_msg", "text": "x", "client_msg_id": "s-pg", "artifacts": [{"ref": "art_1"}]})
        frames = []
        frame = ws.receive_json()
        while frame["type"] != "user_message_nack":
            frames.append(frame)
            frame = ws.receive_json()
        assert frame == {"type": "user_message_nack", "client_msg_id": "s-pg", "reason": "requires_postgres_backend"}
        err = [f for f in frames if f["type"] == "error"]
        assert len(err) == 1 and err[0]["kind"] == "requires_postgres_backend" and err[0]["persisted"] is False
        assert "Postgres" in err[0]["message"]
        ws.send_json({"type": "user_msg", "text": "plain", "client_msg_id": "s-plain"})
        frame = ws.receive_json()
        while frame["type"] != "user_message_ack":
            frame = ws.receive_json()
    assert len(calls) == 1 and calls[0][0][1] == "plain"


def test_compose_user_msg_grounds_a_companion_selection_and_audits_lengths_only(monkeypatch):
    """The WS route's composer over a companion row: the persisted text is
    the grounded block ahead of the question (`app/chat/artifact_selection`),
    and the audit row carries the verdict and lengths, never the quote."""
    import asyncio

    from app.api import chat as chat_mod
    from tests.test_artifact_selection_grounding import BINDING, _Service, _session
    from tests.test_artifacts_companion_context import USER, _agent, _AgentsRepo, _ArtifactsRepo, _pub

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _ArtifactsRepo(_pub()))
    monkeypatch.setattr("src.repositories.agents_repo", lambda: _AgentsRepo([_agent()]))
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, pub: "read")
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: True)
    monkeypatch.setattr("src.artifacts.service.service", lambda: _Service())

    class _Users:
        def get_by_email(self, email):
            return dict(USER) if email == USER["email"] else None

    monkeypatch.setattr("src.repositories.users_repo", lambda: _Users())
    audits: list[dict] = []
    monkeypatch.setattr(chat_mod, "log_safe", lambda **kw: audits.append(kw))

    class _Repo:
        def get_session(self, chat_id):
            return _session() if chat_id == "chat-1" else None

    ws = _RecordingWs()
    selection = {"exact": "grew 12 %", "prefix": "the US ", "suffix": " year"}
    text = asyncio.run(
        chat_mod._compose_user_msg(ws, _Repo(), "chat-1", USER["email"], "Why?", selection, client_msg_id="s1")
    )
    assert text is not None and text.startswith("Selection from the document") and text.rstrip().endswith("Why?")
    assert "grew 12 %" in text
    assert ws.sent == []
    assert len(audits) == 1
    row = audits[0]
    assert row["action"] == "chat.companion_selection"
    assert row["resource"] == "session:chat-1"
    assert row["params"] == {
        "session_id": "chat-1",
        "version": BINDING.version,
        "verified": True,
        "occurrences": 1,
        "exact_chars": len("grew 12 %"),
        "context_chars": len("the US ") + len(" year"),
    }
    assert "grew 12" not in repr(row)

    # A bad shape on the companion row: nacked as `selection_invalid`, no
    # audit row, nothing composed.
    ws2 = _RecordingWs()
    out = asyncio.run(
        chat_mod._compose_user_msg(ws2, _Repo(), "chat-1", USER["email"], "Why?", {"exact": ""}, client_msg_id="s2")
    )
    assert out is None
    assert ws2.sent == [{"type": "user_message_nack", "client_msg_id": "s2", "reason": "selection_invalid"}]
    assert len(audits) == 1


def test_compose_user_msg_answers_a_lost_reader_as_a_companion_refusal(monkeypatch):
    """Grounding reads as the reader; a reader who can no longer see the
    artifact gets the same `companion_access` frame + nack the per-turn
    gate would answer, and the message is not persisted."""
    import asyncio

    from app.api import chat as chat_mod
    from tests.test_artifact_selection_grounding import _Service, _session
    from tests.test_artifacts_companion_context import USER, _agent, _AgentsRepo, _ArtifactsRepo, _pub

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _ArtifactsRepo(_pub()))
    monkeypatch.setattr("src.repositories.agents_repo", lambda: _AgentsRepo([_agent()]))
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, pub: None)
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: True)
    monkeypatch.setattr("src.artifacts.service.service", lambda: _Service())

    class _Users:
        def get_by_email(self, email):
            return dict(USER)

    monkeypatch.setattr("src.repositories.users_repo", lambda: _Users())

    class _Repo:
        def get_session(self, chat_id):
            return _session()

    ws = _RecordingWs()
    out = asyncio.run(
        chat_mod._compose_user_msg(ws, _Repo(), "chat-1", USER["email"], "Why?", {"exact": "grew"}, client_msg_id="s3")
    )
    assert out is None
    assert [f["type"] for f in ws.sent] == ["error", "user_message_nack"]
    assert ws.sent[0]["kind"] == "companion_access"
    assert ws.sent[0]["reason"] == "artifact_not_found"
    assert ws.sent[1] == {"type": "user_message_nack", "client_msg_id": "s3", "reason": "companion_access"}


def test_ws_stream_treats_a_marked_publish_failure_as_persisted(fake_provider_client: TestClient, monkeypatch):
    from app.chat import inbound

    app = fake_provider_client.app
    mgr = app.state.chat_manager
    created = fake_provider_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    chat_id = created["id"]
    ws_url = fake_provider_client.post(f"/api/chat/sessions/{chat_id}/ticket").json()["ws_url"]

    async def _after_persist(*args, **kwargs):
        exc = inbound.InboundPublishFailed("redis said no")
        exc.persisted_message_id = "msg-row-7"
        exc.client_msg_id = kwargs.get("client_msg_id")
        raise exc

    monkeypatch.setattr(mgr, "send_user_message", _after_persist)

    with fake_provider_client.websocket_connect(ws_url) as ws:
        assert ws.receive_json()["type"] == "ready"
        ws.send_json({"type": "user_msg", "text": "hello", "client_msg_id": "submit-abc"})
        frame = ws.receive_json()
        while frame["type"] != "error":
            frame = ws.receive_json()
        assert frame["kind"] == "delivery_failed"
        assert frame["persisted"] is True
        assert frame["message_id"] == "msg-row-7"


def test_ws_stream_acks_a_dropped_duplicate_as_such(fake_provider_client: TestClient, monkeypatch):
    """A resend that the claim dropped (its original had landed after all)
    is acknowledged with `duplicate: true` so the client knows nothing new
    was persisted for it (the resend's bubble stays as the row's only
    representation on that tab — Devin Review on #2701, round 5)."""
    app = fake_provider_client.app
    mgr = app.state.chat_manager
    created = fake_provider_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    chat_id = created["id"]
    ws_url = fake_provider_client.post(f"/api/chat/sessions/{chat_id}/ticket").json()["ws_url"]

    async def _dropped(*args, **kwargs):
        return None

    monkeypatch.setattr(mgr, "send_user_message", _dropped)

    with fake_provider_client.websocket_connect(ws_url) as ws:
        assert ws.receive_json()["type"] == "ready"
        ws.send_json({"type": "user_msg", "text": "hello", "client_msg_id": "submit-abc"})
        frame = ws.receive_json()
        while frame["type"] != "user_message_ack":
            frame = ws.receive_json()
        assert frame["client_msg_id"] == "submit-abc"
        assert frame.get("duplicate") is True
        assert "message_id" not in frame


class _RecordingWs:
    """The two methods `_deliver_user_msg` / `_send_answer_frame` use."""

    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send_json(self, frame: dict) -> None:
        self.sent.append(frame)


def test_answer_frames_are_never_sequenced(monkeypatch):
    """Devin Review on #2701, rounds 5 and 9: an answer to one socket's own
    submit (ack, nack, `delivery_failed`, `runner_not_ready`) is private —
    not a turn frame, in no replay buffer — so it carries no `seq`. Stamped,
    it took a number from the session counter without `_broadcast`'s
    ordering lock, so an ack stamped 11 could reach the socket before the
    turn frame stamped 10 and the client's dedup guard dropped the turn
    frame (round 9); and the stamp needed the coordination backend, whose
    outage is what made the forwarding producer fail in the first place —
    the answer was swallowed with it (round 5). `stamp_frame` is not even
    consulted."""
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.api import chat as chat_mod
    from app.chat.manager import SessionPluginsChanged, SessionRuntimeUnavailable

    def _never(chat_id, frame):
        raise AssertionError("answer frames must not be stamped")

    monkeypatch.setattr(chat_mod, "stamp_frame", _never)
    ws = _RecordingWs()
    asyncio.run(chat_mod._answer_delivery_failed(ws, "chat-x", client_msg_id="submit-abc"))
    asyncio.run(chat_mod._send_answer_frame(ws, "chat-x", {"type": "user_message_ack", "client_msg_id": "s1"}))
    assert [f["type"] for f in ws.sent] == ["error", "user_message_ack"]
    failed = ws.sent[0]
    assert failed["kind"] == "delivery_failed"
    assert failed["client_msg_id"] == "submit-abc"
    assert failed["persisted"] is False
    for frame in ws.sent:
        assert "seq" not in frame and "id" not in frame, frame
    for refusal_type in (SessionPluginsChanged,):
        for persisted in (False, True):
            refusal = refusal_type("chat-x")
            refusal.persisted = persisted
            refusal.persisted_message_id = "saved-message" if persisted else None
            manager = SimpleNamespace(send_user_message=AsyncMock(side_effect=refusal))
            ws.close = AsyncMock()
            outcome = {}
            with pytest.raises(SessionRuntimeUnavailable) as caught:
                asyncio.run(
                    chat_mod._deliver_user_msg(
                        ws,
                        manager,
                        "chat-x",
                        "hello",
                        sender_email="alice@example.com",
                        client_msg_id="submit-runtime",
                        outcome=outcome,
                    )
                )
            asyncio.run(chat_mod._close_session_runtime_unavailable(ws, "chat-x", caught.value))
            frame = ws.sent[-1]
            assert frame["kind"] == refusal.code
            assert frame["client_msg_id"] == "submit-runtime"
            assert frame["persisted"] is persisted
            assert bool(outcome.get("persisted")) is persisted
            assert "seq" not in frame and "id" not in frame
            ws.close.assert_awaited_once_with(code=4409, reason=refusal.code)


def test_runner_not_ready_names_the_submit_it_answers(monkeypatch):
    """Devin Review on #2701, round 5: sixty `SessionNotFound` misses used to
    answer with a `runner_not_ready` that named no submit, so the client
    left the submit pending with an empty composer — the text gone until a
    reconciliation that never came. The frame now carries the submit's
    `client_msg_id` and `persisted: false`, the same answer as an
    unpersisted `delivery_failed`: the client puts the text back."""
    import asyncio

    from app.api import chat as chat_mod
    from app.chat.manager import SessionNotFound

    class _NeverReady:
        async def send_user_message(self, *args, **kwargs):
            raise SessionNotFound("still booting")

    async def _no_wait(_seconds):
        return None

    monkeypatch.setattr(chat_mod.asyncio, "sleep", _no_wait)
    ws = _RecordingWs()
    asyncio.run(
        chat_mod._deliver_user_msg(
            ws, _NeverReady(), "chat-x", "hello", sender_email="alice@example.com", client_msg_id="submit-abc"
        )
    )
    assert len(ws.sent) == 1
    frame = ws.sent[0]
    assert frame["type"] == "error"
    assert frame["kind"] == "runner_not_ready"
    assert frame["client_msg_id"] == "submit-abc"
    assert frame["persisted"] is False
    assert "seq" not in frame, "private answers are never sequenced (round 9)"


def test_ws_stream_acks_a_row_the_unique_index_refused_as_a_duplicate(fake_provider_client: TestClient, monkeypatch):
    """Devin Review on #2701, round 9: the coordination claim on a submit id
    lives an hour and its process cache is bounded, while a "Not sent"
    bubble can be resent any time later — so a resend of a submit whose row
    exists could pass the claim and land a second row. The row's own
    partial unique index (migration 0133) refuses it, the repository raises
    the typed `DuplicateClientMessage`, and the manager drops the submit
    like a claim-refused duplicate: the client is acknowledged with
    `duplicate: true` and keeps its bubble, no second row, no second turn."""
    from app.chat.types import DuplicateClientMessage

    app = fake_provider_client.app
    mgr = app.state.chat_manager
    created = fake_provider_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    chat_id = created["id"]
    ws_url = fake_provider_client.post(f"/api/chat/sessions/{chat_id}/ticket").json()["ws_url"]

    real_append = mgr._repo.append_message

    def _index_refuses(**kwargs):
        if kwargs.get("client_msg_id") == "submit-abc":
            raise DuplicateClientMessage(kwargs["session_id"], "submit-abc")
        return real_append(**kwargs)

    monkeypatch.setattr(mgr._repo, "append_message", _index_refuses)

    with fake_provider_client.websocket_connect(ws_url) as ws:
        assert ws.receive_json()["type"] == "ready"
        ws.send_json({"type": "user_msg", "text": "hello", "client_msg_id": "submit-abc"})
        frame = ws.receive_json()
        while frame["type"] != "user_message_ack":
            assert frame["type"] != "error", frame
            frame = ws.receive_json()
        assert frame["client_msg_id"] == "submit-abc"
        assert frame.get("duplicate") is True
    assert [m.content for m in mgr._repo.list_messages(chat_id) if m.role == "user"] == []


def test_a_busy_claim_is_waited_out_and_never_acknowledged_as_a_duplicate(monkeypatch):
    """Devin Review on #2701, round 10: a claim held by another producer
    only says that producer is AT the submit, not that its row committed.
    `_deliver_user_msg` keeps asking: the claim resolves into a row (a real
    duplicate, acknowledged as such), or into a released claim (the send
    goes through) — and if it resolves into neither within the wait, the
    submit is answered as not delivered, never as persisted."""
    import asyncio

    from app.api import chat as chat_mod
    from app.chat.manager import UserMessageClaimBusy

    monkeypatch.setattr(chat_mod, "_DELIVER_RETRY_SLEEP_S", 0)
    monkeypatch.setattr(chat_mod, "_DELIVER_RETRY_ATTEMPTS", 4)

    class _Mgr:
        """`send_user_message` answers from `sends`; `poll_busy_claim` from
        `polls` (the last one repeats). Round 11: a busy claim is waited out
        through the poll, never through another send — every send re-runs
        the sender-limit accounting."""

        def __init__(self, sends, polls):
            self.sends = list(sends)
            self.polls = list(polls)
            self.send_calls = 0
            self.poll_calls = 0

        async def send_user_message(self, chat_id, text, *, sender_email, client_msg_id):
            self.send_calls += 1
            answer = self.sends.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        async def poll_busy_claim(self, chat_id, client_msg_id):
            self.poll_calls += 1
            return self.polls.pop(0) if len(self.polls) > 1 else self.polls[0]

    def _run(sends, polls):
        ws = _RecordingWs()
        mgr = _Mgr(sends, polls)
        asyncio.run(
            chat_mod._deliver_user_msg(ws, mgr, "chat-x", "hello", sender_email="a@example.com", client_msg_id="s1")
        )
        return ws.sent, mgr

    busy = UserMessageClaimBusy("chat-x", "s1")
    # The other producer let go: one fresh attempt, which lands.
    sent, mgr = _run([busy, "msg-9"], ["busy", "released"])
    assert (mgr.send_calls, mgr.poll_calls) == (2, 2)
    assert sent == [{"type": "user_message_ack", "client_msg_id": "s1", "message_id": "msg-9"}]
    # The other producer's row appeared: a confirmed duplicate, no second send.
    sent, mgr = _run([busy], ["busy", "landed"])
    assert (mgr.send_calls, mgr.poll_calls) == (1, 2)
    assert sent == [{"type": "user_message_ack", "client_msg_id": "s1", "duplicate": True}]
    # Busy for the whole budget: ONE send (one sender-limit accounting),
    # then answered as not delivered — never as persisted.
    sent, mgr = _run([busy, "never reached"], ["busy"])
    assert (mgr.send_calls, mgr.poll_calls) == (1, 3)
    (frame,) = sent
    assert (frame["type"], frame["kind"], frame["persisted"], frame["client_msg_id"]) == (
        "error",
        "delivery_failed",
        False,
        "s1",
    )


def test_ws_stream_tells_a_persisted_duplicate_from_a_claim_still_in_flight(
    fake_provider_client: TestClient, monkeypatch, caplog
):
    """Through the real manager: with the claim refused, a row found by
    `client_msg_id` is a duplicate (`duplicate: true`), no row is a producer
    still in flight — waited out and, unresolved, answered as not delivered."""
    from types import SimpleNamespace

    from app.api import chat as chat_mod
    from app.chat import manager as manager_mod

    app = fake_provider_client.app
    mgr = app.state.chat_manager
    created = fake_provider_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    chat_id = created["id"]
    ws_url = fake_provider_client.post(f"/api/chat/sessions/{chat_id}/ticket").json()["ws_url"]

    async def _refused(chat_id, client_msg_id):
        return False

    async def _held(chat_id, client_msg_id):
        return True

    monkeypatch.setattr(manager_mod, "claim_user_message", _refused)
    monkeypatch.setattr(manager_mod, "is_user_message_claimed", _held)
    monkeypatch.setattr(chat_mod, "_DELIVER_RETRY_SLEEP_S", 0)
    monkeypatch.setattr(chat_mod, "_DELIVER_RETRY_ATTEMPTS", 5)
    real_limits = mgr._enforce_sender_limits
    limit_checks = {"n": 0}

    async def _counted_limits(*args, **kwargs):
        limit_checks["n"] += 1
        return await real_limits(*args, **kwargs)

    monkeypatch.setattr(mgr, "_enforce_sender_limits", _counted_limits)

    with fake_provider_client.websocket_connect(ws_url) as ws:
        assert ws.receive_json()["type"] == "ready"
        # The frozen DuckDB test backend has no column to look up: no row
        # is ever confirmed, so this is a claim still in flight.
        ws.send_json({"type": "user_msg", "text": "hello", "client_msg_id": "in-flight"})
        frame = ws.receive_json()
        while frame["type"] != "error":
            assert frame["type"] != "user_message_ack", "a busy claim must never be acknowledged"
            frame = ws.receive_json()
        assert (frame["kind"], frame["persisted"], frame["client_msg_id"]) == ("delivery_failed", False, "in-flight")
        [undelivered] = [r for r in caplog.records if r.name == chat_mod.logger.name and r.levelname == "ERROR"]
        assert not undelivered.exc_info
        # Round 11: the wait ran no further sends — the sender's quota was
        # charged for one submit, not for every tick of the wait.
        assert limit_checks["n"] == 1

        monkeypatch.setattr(
            mgr._repo,
            "get_message_by_client_msg_id",
            lambda session_id, client_msg_id: SimpleNamespace(id="msg-existing"),
        )
        ws.send_json({"type": "user_msg", "text": "hello", "client_msg_id": "landed"})
        frame = ws.receive_json()
        while frame["type"] != "user_message_ack":
            assert frame["type"] != "error", frame
            frame = ws.receive_json()
        assert frame["client_msg_id"] == "landed"
        assert frame.get("duplicate") is True
    assert [m.content for m in mgr._repo.list_messages(chat_id) if m.role == "user"] == []


def test_ws_stream_closes_4512_on_chat_shutting_down(fake_provider_client: TestClient, monkeypatch):
    """The lifespan's session drain (#2480) refuses to make a session live
    from the moment it arms. A dedicated close code rather than letting this
    unwind into uvicorn's generic 1011: chat.js maps 4512 to "the server is
    draining, keep the draft, no silent reconnect" instead of the ordinary
    dropped-connection retry, which would just retry straight into the same
    drain (TEAG-126 / gap B)."""
    from starlette.websockets import WebSocketDisconnect

    from app.chat.manager import ChatShuttingDown

    app = fake_provider_client.app
    mgr = app.state.chat_manager

    created = fake_provider_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    chat_id = created["id"]
    ticket_resp = fake_provider_client.post(f"/api/chat/sessions/{chat_id}/ticket").json()
    ws_url = ticket_resp["ws_url"]

    async def _shutting_down(*args, **kwargs):
        raise ChatShuttingDown("the chat server is shutting down; cannot deliver a message")

    monkeypatch.setattr(mgr, "send_user_message", _shutting_down)

    with pytest.raises(WebSocketDisconnect) as excinfo, fake_provider_client.websocket_connect(ws_url) as ws:
        frame = ws.receive_json()
        assert frame["type"] == "ready"
        ws.send_json({"type": "user_msg", "text": "hello"})
        _receive_delivery_frame(ws)
    assert excinfo.value.code == 4512


def test_ws_stream_closes_4513_when_the_sandbox_cannot_start(fake_provider_client: TestClient, monkeypatch):
    from starlette.websockets import WebSocketDisconnect

    from app.chat.sandbox_runner_client import SandboxRunnerError

    provider = fake_provider_client.app.state._fake_provider

    created = fake_provider_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    ticket_resp = fake_provider_client.post(f"/api/chat/sessions/{created['id']}/ticket").json()

    async def _spawn_fails(*args, **kwargs):
        raise SandboxRunnerError(503, "host_memory_capacity_exceeded")

    monkeypatch.setattr(provider, "spawn", _spawn_fails)

    with (
        pytest.raises(WebSocketDisconnect) as excinfo,
        fake_provider_client.websocket_connect(ticket_resp["ws_url"]) as ws,
    ):
        ws.receive_json()
    assert excinfo.value.code == 4513
    assert excinfo.value.reason == "sandbox_start_failed"


def test_sessions_list_exposes_paused(fake_provider_client: TestClient):
    """GET /api/chat/sessions includes 'paused': true for paused sessions."""
    created = fake_provider_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    chat_id = created["id"]

    # Directly set paused_at on the repo row to simulate a paused session.
    from datetime import datetime

    repo = fake_provider_client.app.state.chat_repo
    repo.set_sandbox_paused_at(chat_id, datetime.now(UTC))

    r = fake_provider_client.get("/api/chat/sessions")
    assert r.status_code == 200
    sessions = r.json()
    assert len(sessions) == 1
    assert sessions[0]["paused"] is True


def test_sessions_list_not_paused_for_active(fake_provider_client: TestClient):
    """GET /api/chat/sessions includes 'paused': false for non-paused sessions."""
    fake_provider_client.post("/api/chat/sessions", json={"surface": "web"})
    r = fake_provider_client.get("/api/chat/sessions")
    assert r.status_code == 200
    sessions = r.json()
    assert len(sessions) == 1
    assert sessions[0]["paused"] is False


# ---------------------------------------------------------------------------
# Pinned conversations — PUT /sessions/{id}/pin
# ---------------------------------------------------------------------------


def test_sessions_list_unpinned_by_default(api_client: TestClient, logged_in_user):
    api_client.post("/api/chat/sessions", json={"surface": "web"})
    sessions = api_client.get("/api/chat/sessions").json()
    assert sessions[0]["pinned"] is False
    assert sessions[0]["pinned_at"] is None


def test_pin_and_unpin_round_trip(api_client: TestClient, logged_in_user):
    chat_id = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()["id"]

    r = api_client.put(f"/api/chat/sessions/{chat_id}/pin", json={"pinned": True})
    assert r.status_code == 200, r.text
    assert r.json() == {"id": chat_id, "pinned": True}

    pinned = api_client.get("/api/chat/sessions").json()[0]
    assert pinned["pinned"] is True
    assert pinned["pinned_at"] is not None  # the timestamp orders the Pinned group

    assert api_client.put(f"/api/chat/sessions/{chat_id}/pin", json={"pinned": False}).status_code == 200
    unpinned = api_client.get("/api/chat/sessions").json()[0]
    assert unpinned["pinned"] is False
    assert unpinned["pinned_at"] is None


def test_pin_survives_messages(api_client: TestClient, logged_in_user):
    """Pinning happens on real conversations, i.e. AFTER chat_messages rows
    exist. On DuckDB 1.5.3 that combination is exactly what the FK+index bug
    breaks if ``pinned_at`` is ever indexed — this is the regression guard for
    that (the same guard test_chat_pg.py applies to the sandbox-ref columns)."""
    chat_id = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()["id"]
    repo = api_client.app.state.chat_repo
    repo.append_message(session_id=chat_id, role="user", content="hello")
    repo.append_message(session_id=chat_id, role="assistant", content="hi")

    assert api_client.put(f"/api/chat/sessions/{chat_id}/pin", json={"pinned": True}).status_code == 200
    assert api_client.get("/api/chat/sessions").json()[0]["pinned"] is True


def test_pinned_sessions_lead_the_list(api_client: TestClient, logged_in_user):
    """The panel renders the server order, so an old pinned chat must come back
    ahead of newer unpinned ones — even though its own recency puts it last.

    Each session gets a message before the next is created: creating a session
    archives the caller's still-empty ones, so a message is what makes a session
    outlive the next ``POST /sessions``.
    """
    repo = api_client.app.state.chat_repo
    ids = []
    for n in range(3):
        chat_id = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()["id"]
        repo.append_message(session_id=chat_id, role="user", content=f"msg {n}")
        ids.append(chat_id)
    first, second, third = ids

    # Sanity: plain recency order is newest-first, i.e. the reverse of creation.
    assert [s["id"] for s in api_client.get("/api/chat/sessions").json()] == [third, second, first]

    api_client.put(f"/api/chat/sessions/{first}/pin", json={"pinned": True})
    ordered = [s["id"] for s in api_client.get("/api/chat/sessions").json()]
    assert ordered == [first, third, second], "the pin leads despite being the least recent"

    # Most-recently-pinned leads within the pinned block.
    api_client.put(f"/api/chat/sessions/{second}/pin", json={"pinned": True})
    assert [s["id"] for s in api_client.get("/api/chat/sessions").json()] == [second, first, third]


# ---------------------------------------------------------------------------
# Rename — PUT /sessions/{id}/title (the row menu's Rename action)
# ---------------------------------------------------------------------------


def test_rename_session(api_client: TestClient, logged_in_user):
    chat_id = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()["id"]

    r = api_client.put(f"/api/chat/sessions/{chat_id}/title", json={"title": "Q3 pipeline review"})
    assert r.status_code == 200, r.text
    assert r.json() == {"id": chat_id, "title": "Q3 pipeline review"}
    assert api_client.get("/api/chat/sessions").json()[0]["title"] == "Q3 pipeline review"


def test_rename_announces_the_new_title_to_live_sinks(api_client: TestClient, logged_in_user):
    """A rename reaches the session's other sinks (co-driver, second tab) via
    the manager's local broadcast — and a broadcast failure never fails the
    rename."""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    chat_id = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()["id"]
    announce = AsyncMock(return_value=True)
    api_client.app.state.chat_manager = SimpleNamespace(announce_title=announce)
    r = api_client.put(f"/api/chat/sessions/{chat_id}/title", json={"title": "Q3 pipeline review"})
    assert r.status_code == 200, r.text
    announce.assert_awaited_once_with(chat_id)  # it re-reads the persisted title itself

    api_client.app.state.chat_manager = SimpleNamespace(
        announce_title=AsyncMock(side_effect=RuntimeError("socket gone"))
    )
    r = api_client.put(f"/api/chat/sessions/{chat_id}/title", json={"title": "Still renamed"})
    assert r.status_code == 200, r.text
    assert api_client.get("/api/chat/sessions").json()[0]["title"] == "Still renamed"


def test_rename_strips_surrounding_whitespace(api_client: TestClient, logged_in_user):
    chat_id = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()["id"]
    r = api_client.put(f"/api/chat/sessions/{chat_id}/title", json={"title": "  padded  "})
    assert r.status_code == 200
    assert r.json()["title"] == "padded"


def test_rename_rejects_blank_title(api_client: TestClient, logged_in_user):
    """An all-whitespace title is a 400, not a silent no-op: the row would
    otherwise render as "Untitled chat" with no explanation."""
    chat_id = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()["id"]
    for blank in ("", "   ", "\t\n"):
        r = api_client.put(f"/api/chat/sessions/{chat_id}/title", json={"title": blank})
        assert r.status_code == 400, blank
        assert r.json()["detail"]["kind"] == "invalid_title"


def test_rename_rejects_overlong_title(api_client: TestClient, logged_in_user):
    from app.api.chat import _TITLE_MAX

    chat_id = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()["id"]
    assert api_client.put(f"/api/chat/sessions/{chat_id}/title", json={"title": "x" * _TITLE_MAX}).status_code == 200
    r = api_client.put(f"/api/chat/sessions/{chat_id}/title", json={"title": "x" * (_TITLE_MAX + 1)})
    assert r.status_code == 400
    assert r.json()["detail"]["kind"] == "invalid_title"


def test_rename_preserves_pin_state(api_client: TestClient, logged_in_user):
    """Renaming a pinned conversation must not unpin it — they are independent
    columns, and the row menu offers both actions side by side."""
    chat_id = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()["id"]
    api_client.put(f"/api/chat/sessions/{chat_id}/pin", json={"pinned": True})
    api_client.put(f"/api/chat/sessions/{chat_id}/title", json={"title": "still pinned"})
    row = api_client.get("/api/chat/sessions").json()[0]
    assert (row["title"], row["pinned"]) == ("still pinned", True)


def test_chat_requires_rbac_grant():
    """Default-deny: a user with no chat grant (and not admin) is refused 403
    by the chat API. This is the whole-feature RBAC gate — chat is off for
    everyone until an admin grants `(group, chat, chat)`."""
    from app.api.chat import router as chat_router
    from app.auth.dependencies import _get_db

    app = FastAPI()
    app.include_router(chat_router)

    conn = migrated_system_db()
    repo = ChatRepository(conn)
    app.state.chat_repo = repo
    app.state.chat_manager = _make_mock_manager(repo)

    # Real require_chat_access (NOT overridden): the user belongs to no group
    # with a chat grant, so can_access returns False.
    app.dependency_overrides[get_current_user] = lambda: TEST_USER
    app.dependency_overrides[_get_db] = lambda: conn

    client = TestClient(app)
    for method, path in [
        ("post", "/api/chat/sessions"),
        ("get", "/api/chat/sessions"),
    ]:
        r = client.request(method, path, json={"surface": "web"})
        assert r.status_code == 403, f"{method} {path} -> {r.status_code}"


# ---------------------------------------------------------------------------
# GET/PUT /api/chat/journey — per-user onboarding journey state
# ---------------------------------------------------------------------------


def test_get_journey_defaults(api_client: TestClient, logged_in_user):
    from src.repositories import user_journey_repo

    user_journey_repo().reset(TEST_USER["id"])
    r = api_client.get("/api/chat/journey")
    assert r.status_code == 200
    assert r.json() == {
        "first_asked": False,
        "stack_setup_done": False,
        "explored_stack": False,
        "catalog_discovered": False,
        "use_anywhere": False,
        "agent_created": False,
        "onboarded": False,
        "successful_answers": 0,
    }


def test_put_journey_partial_update(api_client: TestClient, logged_in_user):
    from src.repositories import user_journey_repo

    user_journey_repo().reset(TEST_USER["id"])
    r = api_client.put("/api/chat/journey", json={"first_asked": True})
    assert r.status_code == 200
    assert r.json()["first_asked"] is True
    assert r.json()["onboarded"] is False

    r2 = api_client.put("/api/chat/journey", json={"onboarded": True, "successful_answers": 2})
    assert r2.status_code == 200
    assert r2.json()["first_asked"] is True  # previous update preserved
    assert r2.json()["onboarded"] is True
    assert r2.json()["successful_answers"] == 2

    r3 = api_client.get("/api/chat/journey")
    assert r3.json() == r2.json()


def test_put_journey_can_reset_explicit_false(api_client: TestClient, logged_in_user):
    """The "Start over" journey-panel button (#1038) PUTs explicit `false`
    for every step. `JourneyUpdateBody`'s partial-update filter only drops
    `None` (`if v is not None`), so `False` — a legitimate value, not "field
    absent" — must be written through, not silently skipped."""
    from src.repositories import user_journey_repo

    user_journey_repo().reset(TEST_USER["id"])
    api_client.put(
        "/api/chat/journey",
        json={
            "first_asked": True,
            "stack_setup_done": True,
            "explored_stack": True,
            "catalog_discovered": True,
            "use_anywhere": True,
            "agent_created": True,
        },
    )

    r = api_client.put(
        "/api/chat/journey",
        json={
            "first_asked": False,
            "stack_setup_done": False,
            "explored_stack": False,
            "catalog_discovered": False,
            "use_anywhere": False,
            "agent_created": False,
        },
    )
    assert r.status_code == 200
    assert r.json() == {
        "first_asked": False,
        "stack_setup_done": False,
        "explored_stack": False,
        "catalog_discovered": False,
        "use_anywhere": False,
        "agent_created": False,
        "onboarded": False,
        "successful_answers": 0,
    }


def test_journey_requires_rbac_grant():
    """Same default-deny gate as the rest of chat — no grant means 403."""
    from app.api.chat import router as chat_router
    from app.auth.dependencies import _get_db

    app = FastAPI()
    app.include_router(chat_router)

    conn = migrated_system_db()
    repo = ChatRepository(conn)
    app.state.chat_repo = repo
    app.state.chat_manager = _make_mock_manager(repo)

    app.dependency_overrides[get_current_user] = lambda: TEST_USER
    app.dependency_overrides[_get_db] = lambda: conn

    client = TestClient(app)
    r = client.get("/api/chat/journey")
    assert r.status_code == 403


# ---------------------------------------------------------------------------
# GET /api/chat/sessions — archived filter, paging, guaranteed flags
# (task-5-brief.md / spec §5.3)
# ---------------------------------------------------------------------------


def test_sessions_row_carries_guaranteed_pinned_archived_and_agent_label(api_client: TestClient, logged_in_user):
    from src.repositories import agents_repo

    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    row = api_client.get("/api/chat/sessions").json()[0]
    assert row["id"] == c["id"]
    assert row["pinned"] is False
    assert row["archived"] is False
    default_agent = agents_repo().get_or_create_default(TEST_USER["id"])
    assert row["agent_label"] == default_agent["name"]


def _seed_session(api_client: TestClient, *, title: str) -> str:
    """Seed a session directly through the repo, not the create-session HTTP
    route: two POSTs against this fixture's in-memory DuckDB connection race
    across FastAPI's worker threadpool and can silently collapse to one row
    (a harness quirk, not a chat behavior this task touches) — every test
    below that needs several sessions in one go seeds them this way instead,
    same pattern as `tests/test_web_chats_page.py::_seed`."""
    from app.chat.types import Surface

    repo = api_client.app.state.chat_repo
    return repo.create_session(user_email=TEST_USER["email"], surface=Surface.WEB, title=title).id


def test_sessions_limit_switches_to_the_paged_envelope(api_client: TestClient, logged_in_user):
    _seed_session(api_client, title="one")
    _seed_session(api_client, title="two")
    body = api_client.get("/api/chat/sessions", params={"limit": 1}).json()
    assert set(body) == {"sessions", "next_cursor"}
    assert len(body["sessions"]) == 1
    assert body["next_cursor"]

    body2 = api_client.get("/api/chat/sessions", params={"limit": 1, "cursor": body["next_cursor"]}).json()
    assert len(body2["sessions"]) == 1
    assert body2["sessions"][0]["id"] != body["sessions"][0]["id"]
    assert body2["next_cursor"] is None


def test_sessions_paging_does_not_repeat_a_row_when_the_list_reorders(api_client: TestClient, logged_in_user):
    """Devin #2529 round 5: the sessions cursor was an array offset over a
    list that is rebuilt and re-sorted per request, so pinning (or answering)
    a conversation between two pages shifted everything under the offset and
    page two handed back a row page one had already returned.

    Traversal is not a snapshot — a row that moves AHEAD of the boundary is
    not chased — but no row may be served twice."""
    a = _seed_session(api_client, title="a")
    b = _seed_session(api_client, title="b")
    _seed_session(api_client, title="c")

    page1 = api_client.get("/api/chat/sessions", params={"limit": 1}).json()
    assert len(page1["sessions"]) == 1
    first_id = page1["sessions"][0]["id"]

    # The mutation Devin's example uses: pin a conversation that has not been
    # returned yet, which moves it to the head of the list.
    moved = b if b != first_id else a
    assert api_client.put(f"/api/chat/sessions/{moved}/pin", json={"pinned": True}).status_code == 200

    page2 = api_client.get("/api/chat/sessions", params={"limit": 5, "cursor": page1["next_cursor"]}).json()
    returned = [row["id"] for row in page2["sessions"]]
    assert first_id not in returned, "an offset cursor re-served page one's row after the reorder"


def test_sessions_full_traversal_covers_every_row_exactly_once(api_client: TestClient, logged_in_user):
    ids = {_seed_session(api_client, title=f"s{i}") for i in range(7)}
    seen: list[str] = []
    cursor = None
    for _ in range(10):
        params: dict = {"limit": 2}
        if cursor:
            params["cursor"] = cursor
        body = api_client.get("/api/chat/sessions", params=params).json()
        seen.extend(row["id"] for row in body["sessions"])
        cursor = body["next_cursor"]
        if not cursor:
            break
    assert cursor is None
    assert sorted(seen) == sorted(ids)
    assert len(seen) == len(set(seen)), "a row was served twice"


def test_a_sessions_cursor_is_bound_to_its_filter(api_client: TestClient, logged_in_user):
    """Devin #2529 round 9: `archived`/`all`/live are three different lists,
    and a keyset cursor is a position in ONE of them. An `all=true` cursor
    replayed without it applied an archived conversation's boundary to the
    live-only list."""
    live = _seed_session(api_client, title="live one")
    _seed_session(api_client, title="live two")
    archived = _seed_session(api_client, title="archived one")
    assert api_client.put(f"/api/chat/sessions/{archived}/archived", json={"archived": True}).status_code == 200

    all_page = api_client.get("/api/chat/sessions", params={"all": True, "limit": 1}).json()
    assert all_page["next_cursor"]

    # Same cursor, different list -> refused, never silently applied.
    for params in ({"limit": 1}, {"archived": True, "limit": 1}):
        r = api_client.get("/api/chat/sessions", params={**params, "cursor": all_page["next_cursor"]})
        assert r.status_code == 400, f"{params} -> {r.status_code}: {r.text}"
        assert r.json()["detail"]["error"] == "invalid_cursor"

    # The same list continues normally.
    ok = api_client.get("/api/chat/sessions", params={"all": True, "limit": 5, "cursor": all_page["next_cursor"]})
    assert ok.status_code == 200
    assert live in {row["id"] for row in ok.json()["sessions"]} or ok.json()["sessions"]


def test_sessions_pages_are_resolved_by_the_repository(api_client: TestClient, logged_in_user):
    """Devin #2529 round 9: every page used to load and sort the caller's
    WHOLE history in Python. The boundary and the limit must reach the
    repository, so one page reads one page (plus the row that decides
    `next_cursor`)."""
    for i in range(12):
        _seed_session(api_client, title=f"repo paging {i}")

    repo = api_client.app.state.chat_repo
    calls: list[dict] = []
    original = type(repo).list_sessions

    def _recording(self, user_email, **kwargs):
        calls.append(kwargs)
        return original(self, user_email, **kwargs)

    seen: list[str] = []
    cursor = None
    with patch.object(type(repo), "list_sessions", _recording):
        for _ in range(6):
            params: dict = {"limit": 5}
            if cursor:
                params["cursor"] = cursor
            body = api_client.get("/api/chat/sessions", params=params).json()
            seen.extend(row["id"] for row in body["sessions"])
            cursor = body["next_cursor"]
            if not cursor:
                break

    assert len(seen) == 12 and len(set(seen)) == 12
    assert len(calls) == 3, f"one repository read per page, got {len(calls)}"
    assert [c["limit"] for c in calls] == [6, 6, 6]
    assert calls[0]["after"] is None
    assert all(c["after"] is not None for c in calls[1:]), "the boundary must reach the repository"


def test_sessions_rejects_an_offset_cursor(api_client: TestClient, logged_in_user):
    """The old cursor shape is not a position in the new (keyset) ordering —
    it must be refused, never reinterpreted."""
    from app.cursor import encode_cursor

    _seed_session(api_client, title="one")
    r = api_client.get("/api/chat/sessions", params={"limit": 1, "cursor": encode_cursor(1)})
    assert r.status_code == 400
    assert r.json()["detail"]["error"] == "invalid_cursor"


def test_sessions_invalid_cursor_is_a_typed_400(api_client: TestClient, logged_in_user):
    r = api_client.get("/api/chat/sessions", params={"limit": 1, "cursor": "not-a-cursor"})
    assert r.status_code == 400
    assert r.json()["detail"]["error"] == "invalid_cursor"


def test_sessions_limit_over_the_ceiling_is_a_typed_400_not_a_bare_422(api_client: TestClient, logged_in_user):
    """task-13 final-review I-3: a bare FastAPI `le=` range check answers a
    422 with no `{"error", "message"}` body — `cli.commands.chat._unwrap_
    chat_error` cannot parse it and degrades to `request_failed`, dropping
    the actual ceiling. The route must answer the same typed shape
    `GET /api/library` does."""
    import app.api.chat as chat_api

    r = api_client.get("/api/chat/sessions", params={"limit": chat_api.SESSIONS_MAX_PAGE_SIZE + 1})
    assert r.status_code == 400
    body = r.json()
    assert body["detail"]["error"] == "invalid_query"
    assert str(chat_api.SESSIONS_MAX_PAGE_SIZE) in body["detail"]["message"]


def test_sessions_archived_only_and_all_are_distinct_views(api_client: TestClient, logged_in_user):
    live_id = _seed_session(api_client, title="live")
    archived_id = _seed_session(api_client, title="archived")
    api_client.put(f"/api/chat/sessions/{archived_id}/archived", json={"archived": True})

    live_view = api_client.get("/api/chat/sessions", params={"limit": 50}).json()
    archived_view = api_client.get("/api/chat/sessions", params={"limit": 50, "archived": True}).json()
    all_view = api_client.get("/api/chat/sessions", params={"limit": 50, "all": True}).json()

    live_ids = {s["id"] for s in live_view["sessions"]}
    archived_ids = {s["id"] for s in archived_view["sessions"]}
    all_ids = {s["id"] for s in all_view["sessions"]}

    assert live_id in live_ids and live_id not in archived_ids
    assert archived_id in archived_ids and archived_id not in live_ids
    assert live_ids | archived_ids == all_ids


def test_sessions_pinned_rows_lead_the_default_order(api_client: TestClient, logged_in_user):
    first_id = _seed_session(api_client, title="first")
    second_id = _seed_session(api_client, title="second")
    api_client.put(f"/api/chat/sessions/{second_id}/pin", json={"pinned": True})

    body = api_client.get("/api/chat/sessions", params={"limit": 50}).json()
    assert body["sessions"][0]["id"] == second_id
    assert first_id in {s["id"] for s in body["sessions"]}


def test_sessions_archived_only_excludes_live_even_with_no_limit(api_client: TestClient, logged_in_user):
    """`archived=true` alone (no `limit`/`cursor`) still opts into the paged
    envelope — the legacy bare array has no way to carry an archived-only
    view."""
    to_archive = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    api_client.put(f"/api/chat/sessions/{to_archive['id']}/archived", json={"archived": True})
    body = api_client.get("/api/chat/sessions", params={"archived": True}).json()
    assert set(body) == {"sessions", "next_cursor"}
    assert {s["id"] for s in body["sessions"]} == {to_archive["id"]}


def test_sessions_page_projects_only_the_returned_rows(api_client: TestClient, logged_in_user, monkeypatch):
    """task-5-review Important 4: `_session_row` does an agent-label lookup
    per row (memoized per distinct agent, but still one call per row until
    memoized) — slicing after projecting did that for the whole history on
    every `?limit=1` page."""
    import app.api.chat as chat_api

    for i in range(5):
        _seed_session(api_client, title=f"s{i}")

    calls: list[str] = []
    original = chat_api._session_row

    def _counting(s, cache, *rest, **kwargs):
        calls.append(s.id)
        return original(s, cache, *rest, **kwargs)

    monkeypatch.setattr(chat_api, "_session_row", _counting)
    body = api_client.get("/api/chat/sessions", params={"limit": 2}).json()
    assert len(body["sessions"]) == 2
    assert len(calls) == 2, f"projected {len(calls)} rows for a 2-row page out of 5"


# ---------------------------------------------------------------------------
# GET /api/chat/sessions/{id}/messages — optional paging (task-5-brief.md)
# ---------------------------------------------------------------------------


def test_messages_limit_switches_to_the_paged_envelope(api_client: TestClient, logged_in_user):
    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    repo = api_client.app.state.chat_repo
    for i in range(3):
        repo.append_message(session_id=c["id"], role="user", content=f"msg {i}", sender_email=None)

    body = api_client.get(f"/api/chat/sessions/{c['id']}/messages", params={"limit": 2}).json()
    assert set(body) == {"messages", "next_cursor"}
    assert len(body["messages"]) == 2
    assert body["next_cursor"]

    body2 = api_client.get(
        f"/api/chat/sessions/{c['id']}/messages", params={"limit": 2, "cursor": body["next_cursor"]}
    ).json()
    assert len(body2["messages"]) == 1
    assert body2["next_cursor"] is None
    assert body2["agent_post_seq"] == 0
    assert [m["content"] for m in body["messages"] + body2["messages"]] == ["msg 0", "msg 1", "msg 2"]


def test_paged_messages_are_not_capped_at_the_repository_slice(api_client: TestClient, logged_in_user):
    """Devin #2529: `ChatRepository.list_messages` caps at 500 by default,
    and the paged branch treated that slice as the whole thread — so a
    650-message conversation paged to exactly 500 and `agnes chat
    transcript`, documented as never capped, exported 500 of them."""
    import app.api.chat as chat_api

    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    repo = api_client.app.state.chat_repo
    total = 620
    for i in range(total):
        repo.append_message(session_id=c["id"], role="user", content=f"m{i}", sender_email=None)

    seen: list[str] = []
    cursor = None
    pages = 0
    while True:
        params = {"limit": chat_api.MESSAGES_MAX_PAGE_SIZE}
        if cursor:
            params["cursor"] = cursor
        body = api_client.get(f"/api/chat/sessions/{c['id']}/messages", params=params).json()
        seen.extend(m["content"] for m in body["messages"])
        cursor = body["next_cursor"]
        pages += 1
        assert pages < 10, "paging must terminate"
        if not cursor:
            break
    assert len(seen) == total
    assert seen == [f"m{i}" for i in range(total)]


def test_paged_messages_read_one_page_per_request(api_client: TestClient, logged_in_user):
    """Devin #2529 round 3: the first fix for the 500-message truncation read
    the WHOLE thread per page, so a long export was quadratic. Each request
    must hit the repository once, for `limit + 1` rows (the extra row is how
    `next_cursor` is decided without counting the thread)."""
    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    repo = api_client.app.state.chat_repo
    total = 1200
    for i in range(total):
        repo.append_message(session_id=c["id"], role="user", content=f"m{i}", sender_email=None)

    calls: list[dict] = []
    original = type(repo).list_messages

    def _counting(self, session_id, *, after_id=None, limit=500):
        calls.append({"after_id": after_id, "limit": limit})
        return original(self, session_id, after_id=after_id, limit=limit)

    seen: list[str] = []
    cursor = None
    with patch.object(type(repo), "list_messages", _counting):
        for _ in range(3):
            params = {"limit": 400}
            if cursor:
                params["cursor"] = cursor
            body = api_client.get(f"/api/chat/sessions/{c['id']}/messages", params=params).json()
            seen.extend(m["content"] for m in body["messages"])
            cursor = body["next_cursor"]

    assert seen == [f"m{i}" for i in range(1200)]
    assert cursor is None, "the third page of a 1200-message thread is the last"
    assert len(calls) == 3, f"one repository read per page, got {len(calls)}"
    assert [call["limit"] for call in calls] == [401, 401, 401]
    assert calls[0]["after_id"] is None and calls[1]["after_id"] and calls[2]["after_id"]


def test_a_cursor_from_another_conversation_is_refused(api_client: TestClient, logged_in_user):
    """Devin #2529 round 5: a keyset cursor is a message id, and both
    repositories resolved it with an UNSCOPED lookup — conversation A's
    cursor replayed against B applied A's timestamp as B's lower bound and
    silently dropped every earlier B message. The cursor is bound to its
    conversation now."""
    repo = api_client.app.state.chat_repo
    a = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    b = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    for i in range(3):
        repo.append_message(session_id=a["id"], role="user", content=f"a{i}", sender_email=None)
    for i in range(3):
        repo.append_message(session_id=b["id"], role="user", content=f"b{i}", sender_email=None)

    page_a = api_client.get(f"/api/chat/sessions/{a['id']}/messages", params={"limit": 1}).json()
    foreign = page_a["next_cursor"]
    assert foreign

    r = api_client.get(f"/api/chat/sessions/{b['id']}/messages", params={"cursor": foreign})
    assert r.status_code == 400, r.text
    assert r.json()["detail"]["error"] == "invalid_cursor"

    # And B's own transcript is still whole.
    whole = api_client.get(f"/api/chat/sessions/{b['id']}/messages", params={"limit": 50}).json()
    assert [m["content"] for m in whole["messages"]] == ["b0", "b1", "b2"]


def test_a_raw_after_id_from_another_conversation_cannot_skip_messages(api_client: TestClient, logged_in_user):
    """`after_id` is a query parameter of its own, so the repository-level
    scoping is what protects it — a foreign id is simply not a position in
    this conversation, and the transcript answers from the start rather than
    from another conversation's timestamp."""
    repo = api_client.app.state.chat_repo
    a = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    b = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    repo.append_message(session_id=b["id"], role="user", content="b-old", sender_email=None)
    late = repo.append_message(session_id=a["id"], role="user", content="a-late", sender_email=None)
    repo.append_message(session_id=b["id"], role="user", content="b-new", sender_email=None)

    late_id = late.id if hasattr(late, "id") else late["id"]
    rows = api_client.get(f"/api/chat/sessions/{b['id']}/messages", params={"after_id": late_id}).json()
    assert [m["content"] for m in rows] == ["b-old", "b-new"], "a foreign after_id must not bound this transcript"


def test_a_cursor_naming_a_deleted_message_is_refused(api_client: TestClient, logged_in_user):
    repo = api_client.app.state.chat_repo
    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    for i in range(3):
        repo.append_message(session_id=c["id"], role="user", content=f"m{i}", sender_email=None)
    body = api_client.get(f"/api/chat/sessions/{c['id']}/messages", params={"limit": 1}).json()
    from app.cursor import encode_id_cursor

    ghost = encode_id_cursor("msg_does_not_exist", scope=c["id"])
    assert body["next_cursor"]
    r = api_client.get(f"/api/chat/sessions/{c['id']}/messages", params={"cursor": ghost})
    assert r.status_code == 400
    assert r.json()["detail"]["error"] == "invalid_cursor"


def test_messages_invalid_cursor_is_a_typed_400(api_client: TestClient, logged_in_user):
    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    r = api_client.get(f"/api/chat/sessions/{c['id']}/messages", params={"limit": 1, "cursor": "garbage"})
    assert r.status_code == 400
    assert r.json()["detail"]["error"] == "invalid_cursor"


def test_messages_limit_over_the_ceiling_is_a_typed_400_not_a_bare_422(api_client: TestClient, logged_in_user):
    """task-13 final-review I-3, same reasoning as the sessions-route sibling
    above — the Messages ceiling (500, not 200) must answer identically."""
    import app.api.chat as chat_api

    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    r = api_client.get(f"/api/chat/sessions/{c['id']}/messages", params={"limit": chat_api.MESSAGES_MAX_PAGE_SIZE + 1})
    assert r.status_code == 400
    body = r.json()
    assert body["detail"]["error"] == "invalid_query"
    assert str(chat_api.MESSAGES_MAX_PAGE_SIZE) in body["detail"]["message"]


def test_messages_page_projects_only_the_returned_rows(api_client: TestClient, logged_in_user, monkeypatch):
    """task-5-review Important 4: `_message_row` does a sources-verdict pass
    (and a document-URL resolution per assistant message), so projecting
    the whole thread before slicing to a page is O(N) work per page instead
    of O(page size) — the exact shape the "never capped" transcript export
    hits hardest. Counts calls on the projection helper itself rather than
    inferring cost from timing."""
    import app.api.chat as chat_api

    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    repo = api_client.app.state.chat_repo
    for i in range(5):
        repo.append_message(session_id=c["id"], role="user", content=f"m{i}", sender_email=None)

    calls: list[str] = []
    original = chat_api._message_row

    def _counting(m, user, *args):
        # TEAG-216: `_message_rows` now calls `_message_row` with two extra
        # positional accumulators (prior_tool_calls/prior_tool_results) — the
        # invariant this test pins is the CALL COUNT, so it forwards
        # whatever it's given rather than pinning the arity too.
        calls.append(m.id)
        return original(m, user, *args)

    monkeypatch.setattr(chat_api, "_message_row", _counting)
    body = api_client.get(f"/api/chat/sessions/{c['id']}/messages", params={"limit": 2}).json()
    assert len(body["messages"]) == 2
    assert len(calls) == 2, f"projected {len(calls)} rows for a 2-row page out of 5"


# ---------------------------------------------------------------------------
# profile_context — per-session context for a profile that takes one
# ---------------------------------------------------------------------------


def test_create_session_refuses_context_for_a_profile_that_takes_none(api_client: TestClient, logged_in_user):
    r = api_client.post(
        "/api/chat/sessions",
        json={"surface": "web", "profile": "data-package-builder", "profile_context": {"x": 1}},
    )
    assert r.status_code == 400
    assert r.json()["detail"]["kind"] == "profile_context_unexpected"


def test_create_session_refuses_context_without_a_profile(api_client: TestClient, logged_in_user):
    r = api_client.post("/api/chat/sessions", json={"surface": "web", "profile_context": {"agent_id": "a"}})
    assert r.status_code == 400
    assert r.json()["detail"]["kind"] == "profile_context_unexpected"


def test_create_session_refuses_a_malformed_profile_context(api_client: TestClient, logged_in_user):
    r = api_client.post(
        "/api/chat/sessions",
        json={"surface": "web", "profile": "workflow-designer", "profile_context": {"config": {}}},
    )
    assert r.status_code == 400
    assert r.json()["detail"]["kind"] == "profile_context_invalid"


def test_create_session_hands_the_rendered_context_to_the_manager(api_client: TestClient, logged_in_user, monkeypatch):
    import app.api.chat as chat_mod

    monkeypatch.setattr(chat_mod, "render_profile_context", lambda profile, ctx, user: "## Session context\nagent a1")
    r = api_client.post(
        "/api/chat/sessions",
        json={"surface": "web", "profile": "workflow-designer", "profile_context": {"artifact_id": "a1"}},
    )
    assert r.status_code == 201, r.text
    mgr = api_client.app.state.chat_manager
    assert mgr._session_profile_contexts[r.json()["id"]] == "## Session context\nagent a1"


def test_builder_lookup_needs_both_halves(api_client: TestClient, logged_in_user):
    """`profile` and `subject` name one conversation together. Half a pair is
    a client bug, and answering it with the caller's whole history — what an
    ignored parameter would do — hands a builder somebody's chat list."""
    for query in ("?profile=agent-builder", "?subject=agent-1"):
        r = api_client.get("/api/chat/sessions" + query)
        assert r.status_code == 400, query
        assert r.json()["detail"]["kind"] == "invalid_query"


def test_builder_lookup_answers_an_array(api_client: TestClient, logged_in_user):
    """With no marker stored (the frozen DuckDB app-state backend) the answer
    is an empty array, not an error: the page then opens a fresh conversation,
    which is what it did before the marker existed."""
    api_client.post("/api/chat/sessions", json={"surface": "web"})

    r = api_client.get("/api/chat/sessions?profile=agent-builder&subject=agent-1")

    assert r.status_code == 200
    assert r.json() == []


def test_ws_stream_closes_4409_when_a_companion_cannot_be_made_live(fake_provider_client: TestClient, monkeypatch):
    """A companion whose binding no longer holds is refused at attach (spawn,
    resume, takeover). A dedicated close code — chat.js lists 4409 in
    WS_CLOSE_REJECTED — rather than uvicorn's generic 1011, which the client
    would answer with three silent reconnects into the same refusal."""
    from starlette.websockets import WebSocketDisconnect

    from app.chat.artifact_companion import CompanionRefused

    app = fake_provider_client.app
    mgr = app.state.chat_manager
    created = fake_provider_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    chat_id = created["id"]
    ws_url = fake_provider_client.post(f"/api/chat/sessions/{chat_id}/ticket").json()["ws_url"]

    async def _refused(*args, **kwargs):
        raise CompanionRefused("artifact_chat_disabled", 409)

    monkeypatch.setattr(mgr, "attach", _refused)

    with pytest.raises(WebSocketDisconnect) as excinfo, fake_provider_client.websocket_connect(ws_url) as ws:
        frame = ws.receive_json()
        assert frame["type"] == "error" and frame["kind"] == "companion_access"
        assert frame["message"]
        assert frame["reason"] == "artifact_chat_disabled"
        ws.receive_json()
    assert excinfo.value.code == 4409
    assert excinfo.value.reason == "companion_access_revoked"


def test_ws_stream_nacks_a_companion_refusal_raised_by_the_send_path_spawn(
    fake_provider_client: TestClient, monkeypatch
):
    """``send_user_message`` can spawn/resume before its own gate runs, and
    that lifecycle refusal is a ``CompanionRefused``, not a RuntimeError:
    named the same way (``companion_access`` frame + nack), never a generic
    ``delivery_failed`` the client would retry."""
    from app.chat.artifact_companion import CompanionRefused

    app = fake_provider_client.app
    mgr = app.state.chat_manager
    created = fake_provider_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    chat_id = created["id"]
    ws_url = fake_provider_client.post(f"/api/chat/sessions/{chat_id}/ticket").json()["ws_url"]

    async def _refused(*args, **kwargs):
        raise CompanionRefused("companion_pin_changed", 409)

    monkeypatch.setattr(mgr, "send_user_message", _refused)

    with fake_provider_client.websocket_connect(ws_url) as ws:
        assert ws.receive_json()["type"] == "ready"
        ws.send_json({"type": "user_msg", "text": "hello", "client_msg_id": "submit-life"})
        frames = [_receive_delivery_frame(ws), _receive_delivery_frame(ws)]
        kinds = {(f.get("type"), f.get("kind"), f.get("reason")) for f in frames}
        assert ("error", "companion_access", "companion_pin_changed") in kinds
        assert ("user_message_nack", None, "companion_access") in kinds
        assert not any(f.get("kind") == "delivery_failed" for f in frames)
        nack = next(f for f in frames if f["type"] == "user_message_nack")
        assert nack["client_msg_id"] == "submit-life"


# ---------------------------------------------------------------------------
# Artifact sources and "Artifacts in this conversation" on reload (#2983)
# ---------------------------------------------------------------------------

_ARTIFACTS = {
    "art1": {
        "artifact_id": "art1",
        "share_id": "shr_1",
        "title": "Infra cost",
        "url": "https://a.example.com/p/shr_1",
        "review_url": "https://a.example.com/p/shr_1/review",
        "head_version": 2,
    },
    "art2": {
        "artifact_id": "art2",
        "share_id": "shr_2",
        "title": "<b>Proposal</b>",
        "url": "https://a.example.com/p/shr_2",
        "review_url": "https://a.example.com/p/shr_2/review",
        "head_version": 5,
    },
}


def _fake_resolve(ref, user):
    for row in _ARTIFACTS.values():
        if ref in (row["artifact_id"], row["share_id"]):
            return dict(row)
    return None


def _read_part(ref: str, version: int) -> dict:
    return {
        "type": "tool",
        "tool_use_id": f"r-{ref}",
        "tool": "mcp__agnes__artifact_read",
        "args": {"artifact_id": ref, "version": version},
        "state": "output-available",
        "result": f'{{"artifact_id": "{ref}", "version": {version}, "content": "x"}}',
        "is_error": False,
    }


def test_a_reload_lists_the_artifacts_an_answer_read_and_what_the_conversation_did(
    api_client: TestClient, logged_in_user, monkeypatch
):
    """The live frame and the reload must agree (same rule as the verdict):
    the artifact chip comes from the row's OWN tool record, resolved for the
    reader; the conversation strip rides the LAST assistant row only."""
    monkeypatch.setattr("app.chat.artifact_sources.resolve_artifact", _fake_resolve)
    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    repo = api_client.app.state.chat_repo
    repo.append_message(
        session_id=c["id"],
        role="assistant",
        content="Read the dashboard (`shr_1`, version 2).",
        tool_calls=[{"tool": "mcp__agnes__artifact_read", "args": {"artifact_id": "shr_1", "version": 2}}],
        parts=[_read_part("shr_1", 2)],
    )
    repo.append_message(session_id=c["id"], role="user", content="Comment on the proposal.")
    repo.append_message(
        session_id=c["id"],
        role="assistant",
        content="Done.",
        parts=[
            {
                "type": "tool",
                "tool_use_id": "cm1",
                "tool": "mcp__agnes__artifact_comment",
                "args": {"artifact_id": "art2", "body": "LGTM"},
                "state": "output-available",
                "result": '{"id": "pct_1"}',
                "is_error": False,
            }
        ],
    )

    rows = api_client.get(f"/api/chat/sessions/{c['id']}/messages").json()

    first = rows[0]["sources"]
    assert first["declared"] is False
    assert first["claims"] == [
        {
            "kind": "artifact",
            "ref": "art1",
            "verified": True,
            "title": "Infra cost",
            "url": "https://a.example.com/p/shr_1",
            "share_id": "shr_1",
            "version": 2,
            "query": None,
            "refreshed_at": None,
        }
    ]
    assert "artifacts" not in rows[0] and "artifacts" not in rows[1]
    assert rows[2]["sources"]["claims"] == [], "a comment is not a source"
    assert [(a["artifact_id"], a["roles"], a["version"], a["comment_url"]) for a in rows[2]["artifacts"]] == [
        ("art2", ["commented"], 5, "https://a.example.com/p/shr_2/review"),
        ("art1", ["read"], 2, None),
    ]
    assert rows[2]["artifacts"][0]["title"] == "<b>Proposal</b>", "the title is data; the client renders it as text"


def test_an_artifact_the_reader_cannot_open_is_not_surfaced_on_reload(
    api_client: TestClient, logged_in_user, monkeypatch
):
    monkeypatch.setattr("app.chat.artifact_sources.resolve_artifact", lambda ref, user: None)
    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    api_client.app.state.chat_repo.append_message(
        session_id=c["id"], role="assistant", content="Read it.", parts=[_read_part("shr_1", 2)]
    )
    rows = api_client.get(f"/api/chat/sessions/{c['id']}/messages").json()
    assert rows[0]["sources"]["claims"] == []
    assert rows[0]["artifacts"] == []


def test_the_paged_transcript_carries_artifact_sources_but_no_conversation_strip(
    api_client: TestClient, logged_in_user, monkeypatch
):
    """A page is not the conversation; the aggregate is stamped only where
    the whole history is in hand."""
    monkeypatch.setattr("app.chat.artifact_sources.resolve_artifact", _fake_resolve)
    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    api_client.app.state.chat_repo.append_message(
        session_id=c["id"], role="assistant", content="Read it.", parts=[_read_part("art1", 2)]
    )
    body = api_client.get(f"/api/chat/sessions/{c['id']}/messages?limit=10").json()
    (row,) = body["messages"]
    assert [cl["kind"] for cl in row["sources"]["claims"]] == ["artifact"]
    assert "artifacts" not in row


def test_files_by_turn_drops_helper_scripts_beside_a_deliverable(monkeypatch):
    from types import SimpleNamespace

    import app.api.chat as chat_api

    rows = [
        {"filename": "report.docx", "size_bytes": 42, "turn_id": "t1"},
        {"filename": "build.py", "size_bytes": 5, "turn_id": "t1"},
        {"filename": "scrape.py", "size_bytes": 9, "turn_id": "t2"},
    ]
    monkeypatch.setattr(
        "app.api.chat_session_files.agent_artifacts_repo",
        lambda: SimpleNamespace(list_for_session=lambda chat_id: rows),
    )

    by_turn = chat_api._files_by_turn("c1")

    assert [f["name"] for f in by_turn["t1"]] == ["report.docx"]
    assert [f["name"] for f in by_turn["t2"]] == ["scrape.py"]


def test_files_by_turn_gives_a_resaved_name_to_its_newest_turn_only(monkeypatch):
    from types import SimpleNamespace

    import app.api.chat as chat_api

    rows = [
        {"filename": "report.docx", "size_bytes": 10, "turn_id": "t1"},
        {"filename": "chart.png", "size_bytes": 7, "turn_id": "t1"},
        {"filename": "report.docx", "size_bytes": 20, "turn_id": "t3"},
    ]
    monkeypatch.setattr(
        "app.api.chat_session_files.agent_artifacts_repo",
        lambda: SimpleNamespace(list_for_session=lambda chat_id: rows),
    )

    by_turn = chat_api._files_by_turn("c1")

    assert [f["name"] for f in by_turn["t1"]] == ["chart.png"]
    assert [(f["name"], f["size_bytes"]) for f in by_turn["t3"]] == [("report.docx", 20)]


def test_files_by_turn_keeps_the_chip_when_the_newest_harvest_row_has_no_turn(monkeypatch):
    from types import SimpleNamespace

    import app.api.chat as chat_api

    rows = [
        {"filename": "report.docx", "size_bytes": 10, "turn_id": "t1"},
        {"filename": "report.docx", "size_bytes": 20, "turn_id": None},
    ]
    monkeypatch.setattr(
        "app.api.chat_session_files.agent_artifacts_repo",
        lambda: SimpleNamespace(list_for_session=lambda chat_id: rows),
    )

    by_turn = chat_api._files_by_turn("c1")

    assert [f["name"] for f in by_turn["t1"]] == ["report.docx"]


def test_get_messages_carries_a_files_list_on_every_assistant_row(api_client: TestClient, logged_in_user):
    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    api_client.app.state.chat_repo.append_message(session_id=c["id"], role="user", content="make me a doc")
    api_client.app.state.chat_repo.append_message(session_id=c["id"], role="assistant", content="here it is")

    r = api_client.get(f"/api/chat/sessions/{c['id']}/messages")
    assert r.status_code == 200
    rows = r.json()
    assert "files" not in rows[0]
    assert rows[1]["files"] == []


def test_a_reload_resolves_each_artifact_once_per_request(api_client: TestClient, logged_in_user, monkeypatch):
    """Review on PR E (perf): a fresh resolver cache per row was ~one lookup
    per assistant row per artifact on the event loop. One cache per request."""
    calls: list[str] = []

    def counting(ref, user):
        calls.append(ref)
        return _fake_resolve(ref, user)

    monkeypatch.setattr("app.chat.artifact_sources.resolve_artifact", counting)
    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    repo = api_client.app.state.chat_repo
    for i in range(4):
        repo.append_message(session_id=c["id"], role="assistant", content=f"Read {i}.", parts=[_read_part("shr_1", 2)])
    repo.append_message(session_id=c["id"], role="assistant", content="By id.", parts=[_read_part("art1", 2)])

    rows = api_client.get(f"/api/chat/sessions/{c['id']}/messages").json()

    assert all(row["sources"]["claims"][0]["title"] == "Infra cost" for row in rows)
    assert sorted(calls) == ["art1", "shr_1"], "each distinct ref resolved once for the whole request"


def test_the_reload_projection_runs_off_the_event_loop():
    """`_message_rows` runs a verdict pass plus repository lookups per row."""
    import inspect

    from app.api.chat import list_messages

    assert not inspect.iscoroutinefunction(list_messages), "FastAPI runs a sync route in its threadpool"


def test_the_strip_window_is_the_newest_slice_like_the_live_path():
    """Review on PR E: the reload aggregated the OLDEST 500 rows while the
    live path folds the NEWEST 500. Both use the newest window now; a
    conversation inside the bound needs no second read."""
    from types import SimpleNamespace

    from app.api.chat import ARTIFACTS_WINDOW, _artifact_history

    class Repo:
        def __init__(self, newest_first):
            self.calls = 0
            self._newest = newest_first

        def list_recent_messages(self, chat_id, *, limit=500):
            self.calls += 1
            return list(self._newest)

    short = [SimpleNamespace(id=str(i)) for i in range(3)]
    repo = Repo([])
    assert _artifact_history(repo, "c", short) is short and repo.calls == 0

    full = [SimpleNamespace(id=str(i)) for i in range(ARTIFACTS_WINDOW)]
    newest = [SimpleNamespace(id=str(i)) for i in range(900, 900 - ARTIFACTS_WINDOW, -1)]
    repo = Repo(newest)
    history = _artifact_history(repo, "c", full)
    assert repo.calls == 1
    assert [m.id for m in history] == [m.id for m in reversed(newest)], "oldest-first, newest window"


def test_a_raising_artifact_derivation_still_returns_the_transcript(
    api_client: TestClient, logged_in_user, monkeypatch
):
    """review on #3017: a parsing bug in the artifact-source derivation
    (an `agnes artifact` with an empty argv did it) must cost a chip, never
    the conversation — the history route answers every row, with its
    verdict, and the strip is simply absent."""
    import app.api.chat as chat_api

    def boom(*_a, **_k):
        raise IndexError("list index out of range")

    monkeypatch.setattr(chat_api, "attach_artifact_sources", boom)
    monkeypatch.setattr(chat_api, "conversation_artifacts", boom)
    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    repo = api_client.app.state.chat_repo
    repo.append_message(session_id=c["id"], role="user", content="Read it.")
    repo.append_message(session_id=c["id"], role="assistant", content="Read.", parts=[_read_part("shr_1", 2)])

    r = api_client.get(f"/api/chat/sessions/{c['id']}/messages")

    assert r.status_code == 200
    rows = r.json()
    assert [row["role"] for row in rows] == ["user", "assistant"]
    assert rows[1]["sources"] == {"declared": False, "claims": []}, "the verdict itself is still there"
    assert "artifacts" not in rows[1] or rows[1]["artifacts"] == [], "no strip, not a 500"


def test_a_declared_artifact_the_reader_cannot_open_never_reaches_the_transcript(
    api_client: TestClient, logged_in_user, monkeypatch
):
    """Security (review on #3017): a model-written `artifact: X` with NO
    artifact tool use in the turn used to pass through untouched. It is
    resolved for the reader like everything else: unreadable → gone (not
    even the id), readable → the titled chip. And the strip is stamped on
    the last assistant row even when it is empty."""
    monkeypatch.setattr("app.chat.artifact_sources.resolve_artifact", _fake_resolve)
    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    repo = api_client.app.state.chat_repo
    fence = "```sources\nartifact: art_secret\nartifact: shr_1\n```"
    repo.append_message(session_id=c["id"], role="assistant", content="Per the docs.\n\n" + fence)

    rows = api_client.get(f"/api/chat/sessions/{c['id']}/messages").json()

    (row,) = rows
    # The verdict (what the chips are drawn from) never names it; the raw
    # `content` is the model's own text, which the client renders with the
    # fence stripped — the claims are the only place an artifact is surfaced.
    assert "art_secret" not in json.dumps(row["sources"]), "an artifact the reader cannot open is never named"
    assert [(cl["ref"], cl.get("title")) for cl in row["sources"]["claims"]] == [("art1", "Infra cost")]
    assert row["artifacts"] == [], "the strip is stamped even when nothing was touched"


def _spy_on_create_session(api_client, monkeypatch) -> dict:
    seen: dict = {}
    mgr = api_client.app.state.chat_manager
    real = mgr.create_session

    async def spy(**kwargs):
        seen.update(kwargs)
        kwargs.pop("memory_off", None)
        return await real(**kwargs)

    monkeypatch.setattr(mgr, "create_session", spy)
    return seen


def test_create_session_passes_memory_off_only_when_the_feature_is_available(
    api_client: TestClient, logged_in_user, monkeypatch
):
    import app.api.chat as chat_mod

    seen = _spy_on_create_session(api_client, monkeypatch)

    monkeypatch.setattr(chat_mod, "chat_user_memory_available", lambda: True)
    assert api_client.post("/api/chat/sessions", json={"surface": "web", "memory_off": True}).status_code == 201
    assert seen["memory_off"] is True

    monkeypatch.setattr(chat_mod, "chat_user_memory_available", lambda: False)
    assert api_client.post("/api/chat/sessions", json={"surface": "web", "memory_off": True}).status_code == 201
    assert seen["memory_off"] is False

    assert api_client.post("/api/chat/sessions", json={"surface": "web"}).status_code == 201
    assert seen["memory_off"] is False


def test_the_frozen_backend_refuses_to_store_memory_off():
    import duckdb

    from app.chat.persistence import ChatRepository
    from app.chat.types import Surface
    from src.db import _ensure_schema
    from src.repository_errors import RequiresPostgresBackend

    conn = duckdb.connect(":memory:")
    _ensure_schema(conn)
    repo = ChatRepository(conn)

    assert repo.create_session(user_email="a@example.com", surface=Surface.WEB).memory_off in (None, False)
    with pytest.raises(RequiresPostgresBackend):
        repo.create_session(user_email="a@example.com", surface=Surface.WEB, memory_off=True)


@pytest.fixture
def carried_uploads(tmp_path, monkeypatch):
    import src.repositories as repos_module
    from tests.test_chat_uploads_attach_endpoint import _FakeChatUploadsRepo, _write_upload

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    repo = _FakeChatUploadsRepo()
    monkeypatch.setattr(repos_module, "chat_uploads_repo", lambda: repo)

    def stored(owner_email: str, filename: str, chat_id: str = "older_chat"):
        _write_upload(data_dir, owner_email, filename, b"x" * 2048)
        return repo.record_upload(owner_email=owner_email, chat_id=chat_id, filename=filename)

    return repo, stored


def _session_count(api_client) -> int:
    return len(api_client.get("/api/chat/sessions").json())


def test_create_session_attaches_the_callers_uploads_before_it_answers(api_client, carried_uploads):
    repo, stored = carried_uploads
    big = stored(TEST_USER["email"], "big.csv")

    r = api_client.post("/api/chat/sessions", json={"surface": "web", "attach_upload_ids": [big.id]})

    assert r.status_code == 201, r.text
    created = r.json()
    assert created["attached_upload_ids"] == [big.id]
    assert created["id"] in repo.get(big.id).visible_chat_ids


def test_create_session_without_uploads_attaches_nothing(api_client, carried_uploads):
    repo, stored = carried_uploads
    other = stored(TEST_USER["email"], "other.csv")

    r = api_client.post("/api/chat/sessions", json={"surface": "web"})

    assert r.status_code == 201
    assert r.json()["attached_upload_ids"] == []
    assert repo.get(other.id).visible_chat_ids == ["older_chat"]


def test_create_session_refuses_another_users_upload_and_creates_nothing(api_client, carried_uploads):
    repo, stored = carried_uploads
    foreign = stored("bob@test.com", "secret.csv")
    before = _session_count(api_client)

    r = api_client.post("/api/chat/sessions", json={"surface": "web", "attach_upload_ids": [foreign.id]})

    assert r.status_code == 404
    assert _session_count(api_client) == before
    assert repo.get(foreign.id).visible_chat_ids == ["older_chat"]


def test_create_session_refuses_an_upload_whose_file_is_gone(api_client, carried_uploads):
    repo, _ = carried_uploads
    ghost = repo.record_upload(owner_email=TEST_USER["email"], chat_id="older_chat", filename="gone.csv")
    before = _session_count(api_client)

    r = api_client.post("/api/chat/sessions", json={"surface": "web", "attach_upload_ids": [ghost.id]})

    assert r.status_code == 404
    assert _session_count(api_client) == before


def test_create_session_refuses_two_uploads_with_the_same_name(api_client, carried_uploads):
    _, stored = carried_uploads
    first = stored(TEST_USER["email"], "data.csv", chat_id="chat_a")
    second = stored(TEST_USER["email"], "data.csv", chat_id="chat_b")
    before = _session_count(api_client)

    r = api_client.post("/api/chat/sessions", json={"surface": "web", "attach_upload_ids": [first.id, second.id]})

    assert r.status_code == 409
    assert _session_count(api_client) == before


def test_a_cancel_that_lands_while_the_socket_stops_attaching_stays_the_callers_own():
    import asyncio

    import anyio

    from app.api.chat import _read_during_attach

    async def run():
        events: list[str] = []
        with anyio.CancelScope() as scope:

            async def reader():
                return None

            async def attach():
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    scope.cancel()
                    await asyncio.sleep(0)
                    events.append("attach stopped")
                    raise

            await _read_during_attach(attach, reader)
            events.append("returned")
            await asyncio.sleep(0)
        return scope.cancelled_caught, events

    async def run_with_a_task_cancel():
        events: list[str] = []

        async def reader():
            return None

        async def attach():
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                caller.cancel()
                await asyncio.sleep(0)
                events.append("attach stopped")
                raise

        async def call():
            try:
                await _read_during_attach(attach, reader)
            finally:
                events.append("returned")

        caller = asyncio.create_task(call())
        await asyncio.wait({caller})
        return caller.cancelled(), events

    assert asyncio.run(run()) == (True, ["attach stopped", "returned"])
    assert asyncio.run(run_with_a_task_cancel()) == (True, ["attach stopped", "returned"])


def test_early_admission_ack_precedes_attach_and_preserves_the_private_receipt(api_client, monkeypatch):
    import asyncio
    from threading import Event

    from app.api.chat import _issue_ticket
    from app.chat.early_admission import request_digest
    from src.repositories.chat_turns_pg import Admission

    repo = api_client.app.state.chat_repo
    mgr = api_client.app.state.chat_manager
    chat_id = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()["id"]
    sender = TEST_USER["email"]
    ticket = _issue_ticket(chat_id, sender)
    route = "stream"
    entered = Event()
    release = Event()
    calls = []
    wakes = []
    legacy = repo.append_message(
        session_id=chat_id, role="user", content="saved earlier", sender_email=sender, client_msg_id="legacy"
    )

    async def attach(_chat_id, gate, *_args, **_kwargs):
        entered.set()
        assert await asyncio.to_thread(release.wait, 3)
        await gate.send_json({"type": "ready", "turn_in_flight": False})

    async def admit(received_chat, text, **kwargs):
        assert entered.is_set() and not release.is_set()
        if kwargs["client_msg_id"] == "legacy":
            return Admission("duplicate", turn_id="legacy-turn", message_id=legacy.id)
        calls.append((received_chat, text, kwargs))
        message_id = repo.append_message(
            session_id=received_chat,
            role="user",
            content=text,
            sender_email=kwargs["sender_email"],
            client_msg_id=kwargs["client_msg_id"],
        )
        return Admission("accepted", "turn-queued", message_id.id, 1, "pending")

    monkeypatch.setattr(mgr, "early_admission_available", lambda: True, raising=False)
    monkeypatch.setattr(mgr, "admit_user_message", admit, raising=False)
    monkeypatch.setattr(mgr, "schedule_pending_dispatch", lambda cid: wakes.append(cid), raising=False)
    monkeypatch.setattr(mgr, "attach", attach)
    monkeypatch.setattr(mgr, "add_sink", attach)
    try:
        with api_client.websocket_connect(f"/api/chat/sessions/{chat_id}/{route}?ticket={ticket}") as ws:
            assert ws.receive_json() == {"type": "admission_ready", "protocol": 1}
            assert entered.wait(3)
            ws.send_json({"type": "user_msg", "text": "hello", "client_msg_id": "early", "admission_protocol": True})
            assert ws.receive_json() == {
                "type": "user_message_nack",
                "client_msg_id": "early",
                "reason": "invalid_submit",
            }
            ws.send_json(
                {
                    "type": "user_msg",
                    "text": "hello",
                    "client_msg_id": "early",
                    "admission_protocol": 1,
                    "sender_email": "untrusted@example.com",
                }
            )
            ack = ws.receive_json()
            assert ack == {
                "type": "user_message_ack",
                "client_msg_id": "early",
                "message_id": repo.list_messages(chat_id)[-1].id,
                "turn_id": "turn-queued",
                "state": "queued",
            }
            assert calls == [
                (
                    chat_id,
                    "hello",
                    {
                        "sender_email": sender,
                        "client_msg_id": "early",
                        "request_digest": request_digest("hello", {}),
                        "dispatch_options": {},
                    },
                )
            ]
            assert wakes == [chat_id]
            ws.send_json(
                {"type": "user_msg", "text": "saved earlier", "client_msg_id": "legacy", "admission_protocol": 1}
            )
            assert ws.receive_json() == {
                "type": "user_message_ack",
                "client_msg_id": "legacy",
                "message_id": legacy.id,
                "turn_id": "legacy-turn",
                "state": "saved",
                "duplicate": True,
            }
            assert len(repo.list_messages(chat_id)) == 2
            release.set()
            ws.send_json({"type": "ping"})
            while ws.receive_json()["type"] != "pong":
                pass
    finally:
        release.set()


@pytest.mark.parametrize(
    ("change", "kind"),
    [
        ("owner_deactivated", "agent_owner_deactivated"),
        ("agent_deleted", "agent_deleted"),
        ("both", "agent_deleted"),
    ],
)
def test_continue_without_plugins_is_refused_when_the_agent_cannot_answer(
    api_client: TestClient, logged_in_user, change, kind
):
    import uuid

    from app.chat.types import Surface
    from src.repositories import agents_repo, users_repo

    owner_id = f"left_{uuid.uuid4().hex[:8]}"
    users_repo().create(id=owner_id, email=f"{owner_id}@test.com", name="Owner Who Left")
    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id=owner_id, name="Left Behind", slug=f"left-{owner_id}")
    chat_id = api_client.app.state.chat_repo.create_session(
        user_email=TEST_USER["email"], surface=Surface.WEB, agent_id=agent_id
    ).id
    if change != "agent_deleted":
        users_repo().update(owner_id, active=False)
    if change != "owner_deactivated":
        agents_repo().soft_delete(agent_id)

    r = api_client.post(f"/api/chat/sessions/{chat_id}/continue-without-plugins")
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["kind"] == kind
