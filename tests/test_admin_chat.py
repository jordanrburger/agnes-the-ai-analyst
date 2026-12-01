"""Admin chat dashboard tests (Task 11.1).

Three tests per the plan:
- list active sessions (admin gets 200 + session list)
- kill session (admin DELETE returns 200)
- non-admin forbidden (403)
"""

from __future__ import annotations

import os
from datetime import UTC
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.auth.access import require_admin
from app.auth.dependencies import get_current_user
from app.auth.super_admin import require_super_admin, require_transcript_access
from app.chat.config import ChatConfig
from app.chat.manager import ChatManager
from app.chat.persistence import ChatRepository
from tests._system_db import migrated_system_db

TEST_ADMIN = {"id": "admin1", "email": "admin@test.com", "is_admin": True}
TEST_USER = {"id": "user1", "email": "alice@test.com", "is_admin": False}


def _make_mock_manager(repo: ChatRepository) -> ChatManager:
    from app.chat.workdir import WorkdirManager

    provider = MagicMock()
    provider.spawn = AsyncMock()

    workdir_mgr = MagicMock(spec=WorkdirManager)
    workdir_mgr.ensure_user_workdir = MagicMock()
    workdir_mgr.prepare_session_dir = MagicMock(return_value="/tmp/fake")

    config = ChatConfig(enabled=True, concurrency_per_user=3)
    return ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=config,
    )


def _make_app(*, as_admin: bool = True) -> tuple[FastAPI, ChatRepository]:
    from app.api.admin_chat import router as admin_chat_router
    from app.api.chat import router as chat_router

    app = FastAPI()
    app.include_router(chat_router)
    app.include_router(admin_chat_router)

    conn = migrated_system_db()
    repo = ChatRepository(conn)
    mgr = _make_mock_manager(repo)
    app.state.chat_manager = mgr
    app.state.chat_repo = repo

    user = TEST_ADMIN if as_admin else TEST_USER

    # Override auth for both user-level and admin-level deps
    app.dependency_overrides[get_current_user] = lambda: user

    # Chat is an RBAC resource (default-deny). These tests create sessions via
    # the chat API to set up admin-dashboard fixtures — they exercise the admin
    # surface, not the chat gate — so delegate require_chat_access to whatever
    # get_current_user returns (skip only the grant check). Default-deny is
    # covered by test_chat_api::test_chat_requires_rbac_grant.
    from app.api.chat import require_chat_access

    async def _granted_user(u: dict = Depends(get_current_user)) -> dict:
        return u

    app.dependency_overrides[require_chat_access] = _granted_user
    if as_admin:
        app.dependency_overrides[require_admin] = lambda: user
        app.dependency_overrides[require_super_admin] = lambda: user
        app.dependency_overrides[require_transcript_access] = lambda: user
    # For non-admin case, require_admin is NOT overridden, so it uses the
    # real implementation — but since get_current_user is overridden to return
    # a non-admin user and require_admin calls is_user_admin() against a real
    # DB that has no Admin group membership for this user, it will 403.
    # Simpler: for non-admin tests, just don't override require_admin but do
    # inject a user without admin rights.  The require_admin dep calls
    # is_user_admin(user["id"], conn) — the in-memory DB has the Admin group
    # seeded but the non-admin user is not a member, so it raises 403.
    # However, require_admin also depends on _get_db (system DB). For a clean
    # unit test without a real system.duckdb, override require_admin to raise
    # 403 explicitly.
    if not as_admin:
        from fastapi import HTTPException

        def _deny():
            raise HTTPException(status_code=403, detail="Admin access required")

        app.dependency_overrides[require_admin] = _deny
        app.dependency_overrides[require_super_admin] = _deny
        app.dependency_overrides[require_transcript_access] = _deny

    return app, repo


@pytest.fixture
def api_client() -> TestClient:
    app, _ = _make_app(as_admin=True)
    return TestClient(app)


@pytest.fixture
def api_client_non_admin() -> TestClient:
    app, _ = _make_app(as_admin=False)
    return TestClient(app)


@pytest.fixture
def logged_in_admin():
    return TEST_ADMIN


@pytest.fixture
def logged_in_user():
    return TEST_USER


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_admin_lists_active_sessions(api_client: TestClient, logged_in_admin):
    """Admin GET /admin/chat returns 200 with sessions list.

    Newly-created sessions are only added to the in-memory live dict after
    a WebSocket attach (see ChatManager.attach). Here we inject a mock live
    session directly into the manager to test the endpoint shape.
    """
    from datetime import datetime
    from unittest.mock import MagicMock

    from app.chat.manager import LiveSession, SinkEntry
    from app.chat.types import SessionState

    # First create a session so we have a real chat_id in the repo.
    create = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    chat_id = create["id"]

    # Inject the session into the manager's _live dict as if it were attached.
    mgr = api_client.app.state.chat_manager
    now = datetime.now(UTC)
    mgr._live[chat_id] = LiveSession(
        chat_id=chat_id,
        user_email="admin@test.com",
        state=SessionState.ACTIVE,
        handle=None,
        started_at=now,
        last_activity=now,
        sinks=[SinkEntry(participant_email="admin@test.com", sink=MagicMock())],
    )

    r = api_client.get("/admin/chat")
    assert r.status_code == 200
    data = r.json()
    assert any(s["id"] == chat_id for s in data["sessions"])


def test_admin_kills_session(api_client: TestClient, logged_in_admin):
    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    r = api_client.delete(f"/admin/chat/{c['id']}")
    assert r.status_code == 204


def test_non_admin_forbidden(api_client_non_admin: TestClient, logged_in_user):
    r = api_client_non_admin.get("/admin/chat")
    assert r.status_code == 403


# ---------------------------------------------------------------------------
# admin_tail WebSocket — ticket-based auth (architect finding #2)
# ---------------------------------------------------------------------------


def test_admin_tail_rejects_anonymous_ws(api_client: TestClient, logged_in_admin):
    """No ticket → WS closes with 4401 before any frame is sent.

    Confidentiality bypass test: another user's run.log must not stream
    over an unauthenticated WebSocket.
    """
    from starlette.websockets import WebSocketDisconnect

    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    with pytest.raises(WebSocketDisconnect) as excinfo:
        with api_client.websocket_connect(f"/admin/chat/{c['id']}/tail") as ws:
            ws.receive_json()
    assert excinfo.value.code == 4401


def test_admin_tail_accepts_valid_ticket(api_client: TestClient, logged_in_admin):
    """A freshly-issued admin ticket opens the WS; we receive a sentinel frame."""
    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    tk = api_client.post(f"/admin/chat/{c['id']}/tail-ticket")
    assert tk.status_code == 200
    ticket = tk.json()["ticket"]
    with api_client.websocket_connect(f"/admin/chat/{c['id']}/tail?ticket={ticket}") as ws:
        frame = ws.receive_json()
        # No run.log on disk for a freshly-minted session → no_log frame.
        # Either no_log or line — both prove the WS opened (accept-after-auth).
        assert frame.get("type") in ("no_log", "line")


def test_admin_tail_rejects_non_admin_ticket_request(api_client_non_admin: TestClient, logged_in_user):
    """Non-admin cannot mint a tail-ticket."""
    # Non-admin can still POST a session for themselves
    c = api_client_non_admin.post("/api/chat/sessions", json={"surface": "web"}).json()
    r = api_client_non_admin.post(f"/admin/chat/{c['id']}/tail-ticket")
    assert r.status_code == 403


def test_admin_tail_rejects_expired_or_unknown_ticket(api_client: TestClient, logged_in_admin):
    """A bogus ticket value closes the WS with 4401."""
    from starlette.websockets import WebSocketDisconnect

    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    with pytest.raises(WebSocketDisconnect) as excinfo:
        with api_client.websocket_connect(f"/admin/chat/{c['id']}/tail?ticket=not-a-real-ticket") as ws:
            ws.receive_json()
    assert excinfo.value.code == 4401


def test_admin_tail_ticket_expires_after_ttl(api_client: TestClient, logged_in_admin, monkeypatch):
    """The admin tail ticket now rides the coordination backend's TTL — once
    it elapses, the ticket is gone even though it was never explicitly
    consumed (same contract as the chat-WS ticket in app/api/chat.py)."""
    import app.api.admin_chat as admin_chat_mod
    from app.coordination.factory import coordination

    backend = coordination()
    issued_at = backend._now()
    live = admin_chat_mod._issue_admin_ticket("admin1")
    expired = admin_chat_mod._issue_admin_ticket("admin1")
    ttl = admin_chat_mod._ADMIN_TICKET_TTL_SEC
    monkeypatch.setattr(backend, "_now", lambda: issued_at + ttl - 1)
    assert admin_chat_mod._consume_admin_ticket(live) == "admin1"
    monkeypatch.setattr(backend, "_now", lambda: issued_at + ttl + 1)
    assert admin_chat_mod._consume_admin_ticket(expired) is None


def test_admin_tail_closes_4503_on_coordination_unavailable(api_client: TestClient, logged_in_admin, monkeypatch):
    """A coordination backend blip (e.g. Redis unreachable) during ticket
    consume must close the WS with 4503, not propagate an uncaught
    ``CoordinationUnavailable`` out of the WS handler."""
    from starlette.websockets import WebSocketDisconnect

    import app.api.admin_chat as admin_chat_mod
    from app.coordination.base import CoordinationUnavailable

    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    tk = api_client.post(f"/admin/chat/{c['id']}/tail-ticket")
    ticket = tk.json()["ticket"]

    def _raise(_ticket: str):
        raise CoordinationUnavailable("redis blip")

    monkeypatch.setattr(admin_chat_mod, "_consume_admin_ticket", _raise)

    with pytest.raises(WebSocketDisconnect) as excinfo:
        with api_client.websocket_connect(f"/admin/chat/{c['id']}/tail?ticket={ticket}") as ws:
            ws.receive_json()
    assert excinfo.value.code == 4503


# ---------------------------------------------------------------------------
# Task B.3: GET /admin/chat HTML page (content-negotiated)
# ---------------------------------------------------------------------------


def test_admin_chat_json_still_works_for_programmatic_caller(
    api_client: TestClient,
    logged_in_admin,
):
    """JSON callers still receive the sessions list (no regression on B.3)."""
    r = api_client.get("/admin/chat", headers={"Accept": "application/json"})
    assert r.status_code == 200
    assert "application/json" in r.headers["content-type"]
    assert "sessions" in r.json()


def test_admin_chat_html_route_forbidden_for_non_admin(
    api_client_non_admin: TestClient,
    logged_in_user,
):
    """Non-admin caller gets 403 from /admin/chat regardless of Accept."""
    r = api_client_non_admin.get(
        "/admin/chat",
        headers={"Accept": "text/html"},
        follow_redirects=False,
    )
    assert r.status_code in (302, 307, 403)


# ---------------------------------------------------------------------------
# /admin/chat/{id}/debug — process-local counter introspection
# (replaces the pre-E2B docker-exec poke; see tests/e2e/test_bq_budget.py)
# ---------------------------------------------------------------------------


def test_admin_debug_returns_bq_bytes_zero_for_fresh_session(
    api_client: TestClient,
    logged_in_admin,
):
    """A freshly-created session has no BQ scan attributed yet → bq_bytes == 0."""
    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    r = api_client.get(f"/admin/chat/{c['id']}/debug")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["chat_id"] == c["id"]
    assert body["bq_bytes"] == 0
    # `live` is None until the session is attached.
    assert body["live"] is None


def test_admin_debug_reflects_charged_bq_bytes(
    api_client: TestClient,
    logged_in_admin,
):
    """After accumulate_session_bq_bytes runs, the endpoint reports the total."""
    from app.api.query import accumulate_session_bq_bytes

    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    accumulate_session_bq_bytes(c["id"], 1_234_567, limit_bytes=0)

    r = api_client.get(f"/admin/chat/{c['id']}/debug")
    assert r.status_code == 200
    assert r.json()["bq_bytes"] == 1_234_567


def test_admin_debug_forbidden_for_non_admin(
    api_client_non_admin: TestClient,
    logged_in_user,
):
    """Debug endpoint is admin-only (guards counter introspection)."""
    r = api_client_non_admin.get("/admin/chat/some-id/debug")
    assert r.status_code in (401, 403)


# ---------------------------------------------------------------------------
# Provider-aware "test connections"
# ---------------------------------------------------------------------------


def test_test_connections_probes_only_anthropic_for_the_kai_agent_provider(
    api_client: TestClient, logged_in_admin, monkeypatch
):
    """The engine owns its own sandbox backing — a kai-agent instance gets
    only the anthropic probe, never a sandbox row for infrastructure it does
    not use."""
    api_client.app.state.chat_config = ChatConfig(enabled=True, provider="kai-agent")
    monkeypatch.setattr(
        "app.api.admin_chat.test_anthropic_key",
        AsyncMock(return_value={"ok": True, "detail": "Anthropic API key valid"}),
    )
    body = api_client.post("/admin/chat/secrets/test").json()
    assert body["anthropic_api_key"]["ok"] is True
    assert "docker_sandbox" not in body
    assert "e2b_api_key" not in body


def test_test_connections_probes_the_docker_sandbox_for_the_docker_provider(
    api_client: TestClient, logged_in_admin, monkeypatch
):
    """A docker instance must report the sidecar/daemon/image, not a red row
    for a credential it will never use."""
    api_client.app.state.chat_config = ChatConfig(enabled=True, provider="docker", docker_image="agnes-chat-sandbox:1")
    probe = AsyncMock(return_value={"ok": True, "detail": "docker sandbox runner ready"})
    monkeypatch.setattr("app.api.admin_chat.test_docker_sandbox", probe)
    monkeypatch.setattr(
        "app.api.admin_chat.test_anthropic_key",
        AsyncMock(return_value={"ok": True, "detail": "Anthropic API key valid"}),
    )
    body = api_client.post("/admin/chat/secrets/test").json()
    assert body["docker_sandbox"] == {"ok": True, "detail": "docker sandbox runner ready"}
    assert "e2b_api_key" not in body
    probe.assert_awaited_once_with("agnes-chat-sandbox:1")


def test_readiness_reports_docker_rows(api_client: TestClient, logged_in_admin, monkeypatch):
    monkeypatch.delenv("APPS_RUNNER_TOKEN", raising=False)
    api_client.app.state.chat_config = ChatConfig(enabled=True, provider="docker")
    body = api_client.get("/admin/chat/readiness").json()
    assert body["provider"] == "docker"
    assert body["secrets"]["apps_runner_token"]["required"] is True
    assert "apps_runner_token" in body["missing"]


# ---------------------------------------------------------------------------
# admin_tail audit coverage (wave 2 — the WS gap the read-posture task flagged)
# ---------------------------------------------------------------------------


def test_admin_tail_view_writes_audit_row(api_client: TestClient, logged_in_admin):
    """Watching another user's live chat log leaves a record.

    The ticket issuance is audited separately, but that only proves permission
    was granted — this row is the one a "who read whose conversation" question
    is actually asking about.
    """
    from src.repositories import audit_repo

    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    ticket = api_client.post(f"/admin/chat/{c['id']}/tail-ticket").json()["ticket"]
    with api_client.websocket_connect(f"/admin/chat/{c['id']}/tail?ticket={ticket}") as ws:
        ws.receive_json()

    rows, _ = audit_repo().query(action="chat.session.tail_view", limit=5)
    assert rows, "streaming another user's chat log must be audited"
    assert rows[0]["resource"] == f"chat_session:{c['id']}"
    assert rows[0]["user_id"], "the watching admin must be attributed"


def test_admin_tail_rejection_writes_denied_row(api_client: TestClient, logged_in_admin):
    """A refused stream is recorded too — a failed attempt to read someone
    else's conversation is exactly what an auditor wants to see."""
    from starlette.websockets import WebSocketDisconnect

    from src.repositories import audit_repo

    c = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()
    with pytest.raises(WebSocketDisconnect):
        with api_client.websocket_connect(f"/admin/chat/{c['id']}/tail?ticket=bogus") as ws:
            ws.receive_json()

    rows, _ = audit_repo().query(action="chat.session.tail_rejected", limit=5)
    assert rows
    assert rows[0]["result"] == "denied"


class _FakeTailRepo:
    def __init__(self, sessions: dict[str, str]):
        self._sessions = sessions

    def get_session(self, chat_id: str):
        from types import SimpleNamespace

        email = self._sessions.get(chat_id)
        return None if email is None else SimpleNamespace(id=chat_id, user_email=email)


_TAIL_EMAIL = "alice+tail@test.com"


def _tail_client(tmp_path, monkeypatch, sessions: dict[str, str]) -> TestClient:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    app, _ = _make_app(as_admin=True)
    app.state.chat_repo = _FakeTailRepo(sessions)
    app.state.chat_data_dir = data_dir
    return TestClient(app)


class _ScoringTailRepo:
    def get_session(self, chat_id: str):
        from types import SimpleNamespace

        return SimpleNamespace(
            id=chat_id,
            user_email="brain-score-runner@system.local",
            acting_user_id="persona1",
            initiator_user_id="admin1",
            brain_score_run_id="run1",
            brain_score_attempt_id="att1",
        )


def test_chat_tail_hides_runner_session_from_admin_who_may_not_view_as_persona(tmp_path, monkeypatch):
    persona = {"id": "persona1", "email": "persona@test.com", "active": True, "deactivated_at": None}
    monkeypatch.setattr("src.repositories.users_repo", lambda: MagicMock(get_by_id=lambda uid: persona))
    monkeypatch.setattr("app.auth.admin_gate.person_is_admin", lambda uid: True)
    monkeypatch.setattr("app.auth.view_as.viewer_still_permitted", lambda viewer, target, conn=None: False)
    client = _tail_client(tmp_path, monkeypatch, {})
    client.app.state.chat_repo = _ScoringTailRepo()
    assert client.post("/admin/chat/c1/tail-ticket").status_code == 403

    monkeypatch.setattr("app.auth.view_as.viewer_still_permitted", lambda viewer, target, conn=None: True)
    assert client.post("/admin/chat/c1/tail-ticket").status_code == 200

    persona["active"] = False
    assert client.post("/admin/chat/c1/tail-ticket").status_code == 403


def _first_tail_frame(client: TestClient, chat_id: str) -> dict:
    ticket = client.post(f"/admin/chat/{chat_id}/tail-ticket").json()["ticket"]
    with client.websocket_connect(f"/admin/chat/{chat_id}/tail?ticket={ticket}") as ws:
        return ws.receive_json()


def test_admin_tail_answers_no_log_for_an_id_that_is_not_a_safe_path_segment(tmp_path, monkeypatch):
    client = _tail_client(tmp_path, monkeypatch, {"x.y": _TAIL_EMAIL})
    raw_log = tmp_path / "data" / "users" / _TAIL_EMAIL / "sessions" / "x.y" / "run.log"
    raw_log.parent.mkdir(parents=True)
    raw_log.write_text("")
    opened = []
    real_open = __import__("pathlib").Path.open

    def _spy_open(self, *args, **kwargs):
        opened.append(self)
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr("pathlib.Path.open", _spy_open)
    assert _first_tail_frame(client, "x.y") == {"type": "no_log"}
    assert raw_log not in opened


def test_admin_tail_streams_the_log_under_the_safe_email_directory(tmp_path, monkeypatch):
    import threading

    from app.chat.workdir import _safe_email_dir
    from tests._wait import wait_until

    chat_id = "chat_0123456789ab"
    client = _tail_client(tmp_path, monkeypatch, {chat_id: _TAIL_EMAIL})
    log = tmp_path / "data" / "users" / _safe_email_dir(_TAIL_EMAIL) / "sessions" / chat_id / "run.log"
    log.parent.mkdir(parents=True)
    log.write_text("before the tail opened\n")
    polled = threading.Event()
    real_open = __import__("pathlib").Path.open

    class _PollSpy:
        def __init__(self, handle):
            self._handle = handle

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return self._handle.__exit__(*exc)

        def seek(self, *args):
            return self._handle.seek(*args)

        def readline(self):
            polled.set()
            return self._handle.readline()

    def _spy_open(self, *args, **kwargs):
        handle = real_open(self, *args, **kwargs)
        return _PollSpy(handle) if self == log and args[:1] == ("r",) else handle

    monkeypatch.setattr("pathlib.Path.open", _spy_open)
    ticket = client.post(f"/admin/chat/{chat_id}/tail-ticket").json()["ticket"]
    with client.websocket_connect(f"/admin/chat/{chat_id}/tail?ticket={ticket}") as ws:
        wait_until(polled.is_set)
        with real_open(log, "a") as f:
            f.write("hello from the runner\n")
        frame = ws.receive_json()
    assert frame == {"type": "line", "text": "hello from the runner"}


def test_session_list_endpoint_emits_null_pid_and_no_warning_key(api_client: TestClient, logged_in_admin):
    from datetime import datetime

    from app.chat.manager import LiveSession
    from app.chat.types import SessionState

    chat_id = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()["id"]
    now = datetime(2026, 9, 30, 10, 0, tzinfo=UTC)
    api_client.app.state.chat_manager._live[chat_id] = LiveSession(
        chat_id=chat_id,
        user_email="admin@test.com",
        state=SessionState.ACTIVE,
        handle=None,
        started_at=now,
        last_activity=now,
        sinks=[],
    )
    body = api_client.get("/admin/chat", headers={"Accept": "application/json"}).json()
    assert body == {
        "sessions": [
            {
                "id": chat_id,
                "user_email": "admin@test.com",
                "state": SessionState.ACTIVE.value,
                "pid": None,
                "started_at": now.isoformat(),
                "last_activity": now.isoformat(),
                "crash_count": 0,
            }
        ]
    }


def test_session_list_endpoint_reports_chat_disabled(api_client: TestClient, logged_in_admin):
    api_client.app.state.chat_manager = None
    body = api_client.get("/admin/chat", headers={"Accept": "application/json"}).json()
    assert body == {"sessions": [], "warning": "chat_disabled"}


def test_tail_ticket_model_keeps_the_untyped_wire_shape(api_client: TestClient, logged_in_admin):
    from app.api.admin_chat import AdminChatTailTicket

    chat_id = api_client.post("/api/chat/sessions", json={"surface": "web"}).json()["id"]
    body = api_client.post(f"/admin/chat/{chat_id}/tail-ticket").json()
    assert set(body) == {"ticket", "ws_url"}
    assert body["ws_url"] == f"/admin/chat/{chat_id}/tail?ticket={body['ticket']}"
    assert AdminChatTailTicket.model_validate(body).model_dump() == body


def test_browser_request_gets_the_spa_shell(api_client: TestClient, logged_in_admin, monkeypatch):
    from fastapi.responses import HTMLResponse

    from app.web import spa

    flipped = [spa.SpaRoute(path="/admin/chat", spa=True, title="Chat runners")]
    monkeypatch.setattr(spa, "SPA_ROUTES", flipped)
    monkeypatch.setattr(
        spa,
        "render_shell",
        lambda request, user, route, routes: HTMLResponse(f"SHELL|{route.path}|{user['email']}|{len(routes)}"),
    )
    r = api_client.get("/admin/chat", headers={"Accept": "text/html"})
    assert r.text == "SHELL|/admin/chat|admin@test.com|1"
    body = api_client.get("/admin/chat", headers={"Accept": "application/json"}).json()
    assert body == {"sessions": []}


def test_anonymous_json_client_gets_401_on_bare_route(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    client = TestClient(shared_app)
    resp = client.get("/admin/chat", headers={"Accept": "application/json"}, follow_redirects=False)
    assert resp.status_code == 401
    page = client.get("/admin/chat", headers={"Accept": "text/html"}, follow_redirects=False)
    assert page.status_code == 302


def test_readiness_says_where_the_chat_key_comes_from(api_client: TestClient, monkeypatch):
    from app.secrets import _SERVER_ENV

    monkeypatch.setattr("app.secrets.overlay_token_present", lambda name: True)
    assert api_client.get("/admin/chat/readiness").json()["anthropic_api_key_source"] == "page"
    monkeypatch.setattr("app.secrets.overlay_token_present", lambda name: False)
    monkeypatch.setitem(_SERVER_ENV, "ANTHROPIC_API_KEY", "sk-from-the-server")
    assert api_client.get("/admin/chat/readiness").json()["anthropic_api_key_source"] == "server"
    monkeypatch.delitem(_SERVER_ENV, "ANTHROPIC_API_KEY")
    assert api_client.get("/admin/chat/readiness").json()["anthropic_api_key_source"] == "unset"


def test_a_key_saved_from_the_page_can_be_removed(api_client: TestClient, monkeypatch):
    removed: list[tuple[str, object]] = []
    monkeypatch.setattr("app.secrets.overlay_token_present", lambda name: True)
    monkeypatch.setattr("app.secrets.persist_overlay_token", lambda name, value: removed.append((name, value)))
    assert api_client.delete("/admin/chat/secrets/anthropic_api_key").status_code == 204
    assert removed == [("ANTHROPIC_API_KEY", None)]


def test_a_key_set_on_the_server_cannot_be_removed_here(api_client: TestClient, monkeypatch):
    monkeypatch.setattr("app.secrets.overlay_token_present", lambda name: False)
    called: list[str] = []
    monkeypatch.setattr("app.secrets.persist_overlay_token", lambda name, value: called.append(name))
    response = api_client.delete("/admin/chat/secrets/anthropic_api_key")
    assert response.status_code == 409
    assert response.json()["detail"]["error"] == "set_on_server"
    assert called == []


def test_removing_the_chat_key_is_admin_only(api_client_non_admin: TestClient):
    assert api_client_non_admin.delete("/admin/chat/secrets/anthropic_api_key").status_code == 403


def test_removing_a_saved_key_falls_back_to_the_servers_own_key(monkeypatch, tmp_path):
    from app import secrets

    monkeypatch.setattr(secrets, "_state_dir", lambda: tmp_path)
    monkeypatch.setattr("app.secrets_vault.vault_key_state", lambda: secrets_vault_state("ABSENT"))
    monkeypatch.setattr(secrets, "_SERVER_ENV", {"ANTHROPIC_API_KEY": "sk-server-own"})
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-server-own")
    secrets.persist_overlay_token("ANTHROPIC_API_KEY", "sk-saved-on-page")
    assert secrets.overlay_token_present("ANTHROPIC_API_KEY")
    assert os.environ["ANTHROPIC_API_KEY"] == "sk-saved-on-page"
    secrets.persist_overlay_token("ANTHROPIC_API_KEY", None)
    assert not secrets.overlay_token_present("ANTHROPIC_API_KEY")
    assert os.environ["ANTHROPIC_API_KEY"] == "sk-server-own"


def test_removing_a_saved_key_with_no_server_key_unsets_it(monkeypatch, tmp_path):
    from app import secrets

    monkeypatch.setattr(secrets, "_state_dir", lambda: tmp_path)
    monkeypatch.setattr("app.secrets_vault.vault_key_state", lambda: secrets_vault_state("ABSENT"))
    monkeypatch.setattr(secrets, "_SERVER_ENV", {})
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    secrets.persist_overlay_token("ANTHROPIC_API_KEY", "sk-saved-on-page")
    secrets.persist_overlay_token("ANTHROPIC_API_KEY", None)
    assert "ANTHROPIC_API_KEY" not in os.environ


def secrets_vault_state(name: str):
    from app.secrets_vault import VaultKeyState

    return getattr(VaultKeyState, name)
