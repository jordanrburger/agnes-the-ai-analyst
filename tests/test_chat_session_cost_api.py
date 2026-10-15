"""``GET /api/chat/sessions/{chat_id}/cost`` — self-service session cost
(TEAG-28).

The measured chat-cost readout used to be admin-only
(``GET /api/admin/telemetry/chat-cost``), so a user had no way to gauge what
their OWN conversation had cost. This route answers that, scoped strictly to
the caller's own session — 404 for a stranger or an unknown id, never 403,
matching the sibling per-session routes (pin/rename/archive/messages).

``ChatRepository.cost_breakdown`` is Postgres-only (the prompt-cache and
completion-timing columns have no DuckDB sibling, A3 freeze), so this suite
proves the gate first (works on the frozen DuckDB backend, since ownership
is checked before the PG-only call), then the 501 fail-clean shape, then —
with ``cost_breakdown`` monkeypatched — the payload shape, which must be
byte-for-byte the same builder (``src/chat_cost.py::build_payload``) the
admin route uses.

Built exactly like ``tests/test_chat_feedback_api.py`` — a minimal FastAPI
app with only the chat router, so this suite runs without a running DuckDB
system.db.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi import Depends
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from app.auth.dependencies import get_current_user
from app.chat.persistence import ChatRepository
from src import chat_cost
from src.repositories import RequiresPostgresBackend
from tests.test_chat_api import TEST_USER, _make_app

BOB = {"id": "user2", "email": "bob@test.com", "is_admin": False}


def _cost_client(**kwargs) -> TestClient:
    """Same ``RequiresPostgresBackend`` -> 501 translation the real
    ``app/main.py`` registers globally (see ``test_chat_feedback_api.py``'s
    identical helper)."""
    app = _make_app(**kwargs)

    @app.exception_handler(RequiresPostgresBackend)
    async def _pg_required(request, exc):
        return JSONResponse(
            status_code=501,
            content={"detail": str(exc), "error": "requires_postgres_backend", "feature": exc.feature},
        )

    return TestClient(app)


def _create_session(client: TestClient) -> str:
    return client.post("/api/chat/sessions", json={"surface": "web"}).json()["id"]


# ---------------------------------------------------------------------------
# Ownership gate (works even on the frozen DuckDB backend — checked before
# the Postgres-only cost_breakdown call).
# ---------------------------------------------------------------------------


def test_cost_404_for_an_unknown_session():
    client = _cost_client(chat_enabled=True)
    r = client.get("/api/chat/sessions/chat_nonexistent/cost")
    assert r.status_code == 404


def test_cost_404_for_a_stranger_never_403():
    client = _cost_client(chat_enabled=True)
    chat_id = _create_session(client)
    app = client.app
    app.dependency_overrides[get_current_user] = lambda: BOB
    try:
        r = client.get(f"/api/chat/sessions/{chat_id}/cost")
        assert r.status_code == 404
    finally:
        app.dependency_overrides[get_current_user] = lambda: TEST_USER


def test_cost_is_denied_to_a_live_participant_who_is_not_the_owner():
    """Unlike feedback, a live co-drive participant is NOT granted access —
    a session's spend is the owner's business alone."""
    client = _cost_client(chat_enabled=True)
    chat_id = _create_session(client)
    repo = client.app.state.chat_repo
    repo.add_session_participant(session_id=chat_id, user_email=BOB["email"], user_id=BOB["id"], role="collaborator")

    app = client.app
    app.dependency_overrides[get_current_user] = lambda: BOB
    try:
        r = client.get(f"/api/chat/sessions/{chat_id}/cost")
        assert r.status_code == 404
    finally:
        app.dependency_overrides[get_current_user] = lambda: TEST_USER


def test_cost_rejects_a_restricted_principal():
    from app.api.chat import require_chat_access
    from app.auth.session_principal import SessionPrincipal

    client = _cost_client(chat_enabled=True)
    chat_id = _create_session(client)

    async def _restricted(_user: dict = Depends(get_current_user)):
        return SessionPrincipal(
            session_id="co_1",
            participant_user_ids=[TEST_USER["id"]],
            participant_emails=[TEST_USER["email"]],
            intersection={},
        )

    client.app.dependency_overrides[require_chat_access] = _restricted
    r = client.get(f"/api/chat/sessions/{chat_id}/cost")
    assert r.status_code == 403


def test_bad_window_is_a_clean_400():
    client = _cost_client(chat_enabled=True)
    chat_id = _create_session(client)
    r = client.get(f"/api/chat/sessions/{chat_id}/cost", params={"window": "forever"})
    assert r.status_code == 400
    assert "window" in r.json()["detail"]


# ---------------------------------------------------------------------------
# Fail-clean on the frozen DuckDB backend
# ---------------------------------------------------------------------------


def test_cost_is_501_on_duckdb_for_the_owner():
    client = _cost_client(chat_enabled=True)
    chat_id = _create_session(client)
    r = client.get(f"/api/chat/sessions/{chat_id}/cost")
    assert r.status_code == 501, r.text
    assert r.json()["error"] == "requires_postgres_backend"


# ---------------------------------------------------------------------------
# With cost_breakdown faked: payload shape, session_id scoping
# ---------------------------------------------------------------------------


def _row(**overrides):
    base = {
        "session_id": "s1",
        "user_email": TEST_USER["email"],
        "model": "claude-sonnet-5",
        "messages": 2,
        "cache_recorded_messages": 2,
        "tokens_in": 1_000_000,
        "tokens_out": 0,
        "cache_read_tokens": 0,
        "cache_creation_tokens": 0,
        "last_message_at": None,
    }
    base.update(overrides)
    return base


def test_cost_returns_the_shared_builders_payload(monkeypatch):
    client = _cost_client(chat_enabled=True)
    chat_id = _create_session(client)

    calls: list[dict] = []

    def fake_cost_breakdown(self, *, session_id=None, since=None, user_email=None, limit=50):
        calls.append({"session_id": session_id, "since": since, "user_email": user_email, "limit": limit})
        return [_row(session_id=chat_id)]

    monkeypatch.setattr(ChatRepository, "cost_breakdown", fake_cost_breakdown)

    r = client.get(f"/api/chat/sessions/{chat_id}/cost")
    assert r.status_code == 200, r.text
    body = r.json()

    # Scoped to THIS session — never the caller's user_email filter, which
    # would be a second, looser authorization path than the explicit
    # ownership check the route already did.
    # Scoped to this session, and UNCAPPED. The cap is applied after
    # `GROUP BY (session, model)`, so a session that ran on more models than
    # the cap would report a lifetime total missing its oldest ones, with
    # nothing in the payload saying it had been truncated (Devin review).
    assert calls == [{"session_id": chat_id, "since": None, "user_email": None, "limit": None}]

    assert body["sessions"][0]["session_id"] == chat_id
    assert body["sessions"][0]["cost_usd"] == 3.0  # 1M input tokens @ $3/Mtok
    assert body["totals"]["cost_usd"] == 3.0
    assert body["window"] == "all"


def test_cost_default_window_is_all_not_seven_days(monkeypatch):
    """Unlike the admin route's 7d default, a session's own cost defaults to
    its whole lifetime — the question this route exists to answer."""
    client = _cost_client(chat_enabled=True)
    chat_id = _create_session(client)

    def fake_cost_breakdown(self, *, session_id=None, since=None, user_email=None, limit=50):
        assert since is None
        return []

    monkeypatch.setattr(ChatRepository, "cost_breakdown", fake_cost_breakdown)
    r = client.get(f"/api/chat/sessions/{chat_id}/cost")
    assert r.status_code == 200, r.text
    assert r.json()["window"] == "all"


def test_cost_window_narrows_since(monkeypatch):
    client = _cost_client(chat_enabled=True)
    chat_id = _create_session(client)

    seen = {}

    def fake_cost_breakdown(self, *, session_id=None, since=None, user_email=None, limit=50):
        seen["since"] = since
        return []

    monkeypatch.setattr(ChatRepository, "cost_breakdown", fake_cost_breakdown)
    frozen = datetime(2026, 3, 15, 12, 0, tzinfo=UTC)

    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return frozen

    monkeypatch.setattr(chat_cost, "datetime", _FrozenDatetime)
    r = client.get(f"/api/chat/sessions/{chat_id}/cost", params={"window": "7d"})
    assert r.status_code == 200, r.text
    assert seen["since"] == frozen - timedelta(days=7)
    assert r.json()["window"] == "7d"


def test_cost_no_rows_reports_the_no_activity_note(monkeypatch):
    client = _cost_client(chat_enabled=True)
    chat_id = _create_session(client)
    monkeypatch.setattr(
        ChatRepository,
        "cost_breakdown",
        lambda self, **kw: [],
    )
    r = client.get(f"/api/chat/sessions/{chat_id}/cost")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["sessions"] == []
    assert any("No assistant messages" in note for note in body["notes"])


def test_uncapped_cost_breakdown_refuses_to_run_without_a_session_filter():
    """``limit=None`` is "this query is bounded by something else".

    It is bounded by ``session_id`` — one conversation's models. Without that
    filter the same call is an uncapped group-by over every session the
    instance has ever held, which is a table scan wearing a readout's name,
    so the repository refuses it rather than trusting the caller to pass a
    cap (Devin review on PR #2562). Raised before the engine is touched, so
    no connection is needed to prove it.
    """
    from src.repositories.chat_messages_pg import ChatMessagePgRepository

    repo = ChatMessagePgRepository(engine=None)  # never reached
    with pytest.raises(ValueError, match="session_id"):
        repo.cost_breakdown(limit=None)

    # …and the paired, legal call gets past the guard (it fails later, on the
    # None engine, which is what proves the guard let it through).
    with pytest.raises(AttributeError):
        repo.cost_breakdown(session_id="s1", limit=None)
