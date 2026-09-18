"""`POST /api/v1/agents/{slug}/sessions`, `POST /api/v1/sessions/{id}/messages`
(SSE), `GET/POST(cancel)/DELETE /api/v1/sessions/{id}` (V1b Task 4).

The chat manager is faked at the attach/stream seam
(`app.api.agent_sessions.get_current_chat_manager`) — these are API-contract
+ auth-chain tests, not chat-sandbox integration tests. `FakeManager.attach`
feeds the seated `StreamingSink` a canned `ready -> token -> assistant_message
-> done` frame sequence, mirroring what `ChatManager._seat_sink` +
`_pump_subprocess_to_ws` do for a real session. Session rows themselves are
real (`chat_session_repo()`/`chat_message_repo()`) so `require_session_principal`
exercises its actual DB-backed ownership check, not a mock.

C2.3 (shared-agent runtime) widened session CREATION from owner-only to
owner-or-runnable-grantee (see the "Shared-agent runtime" section below) —
session ACCESS stayed narrower than "any current grantee": a grantee may
only drive the session THEY created, never a different grantee's, which
`test_a_different_grantee_cannot_drive_someone_elses_session` pins.
"""

from __future__ import annotations

import hashlib
import uuid

import pytest
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class FakeManager:
    """Fakes the attach/stream/cancel/kill seam; delegates session creation
    to the REAL chat_session_repo() so require_session_principal's DB-backed
    ownership check has a real row to look up."""

    def __init__(self, *, stall_after_ready: bool = False):
        self.attached: list[str] = []
        self.detached: list[str] = []
        self.detached_sinks: list[object] = []
        self.sent_messages: list[tuple[str, str, str | None]] = []
        self.cancelled: list[str] = []
        self.killed: list[tuple[str, str]] = []
        self.attach_raises: Exception | None = None
        self.send_raises: Exception | None = None
        # Simulates a runner that never emits anything past "ready" (wedged
        # / crashed silently) — exercises the SSE generator's idle timeout.
        self.stall_after_ready = stall_after_ready

    async def create_session(self, *, user_email, surface, agent_id=None, **kwargs):
        from src.repositories import chat_session_repo

        return chat_session_repo().create_session(
            user_email=user_email,
            surface=surface,
            agent_id=agent_id,
        )

    async def attach(self, chat_id, sink, is_primary: bool = True) -> None:
        if self.attach_raises is not None:
            raise self.attach_raises
        self.attached.append(chat_id)
        if self.stall_after_ready:
            await sink.send_json({"type": "ready", "id": f"{chat_id}:1", "seq": 1})
            return
        frames = [
            {"type": "ready"},
            {"type": "token", "content": "Hel"},
            {"type": "assistant_message", "content": "Hello!"},
            {"type": "done"},
        ]
        for i, frame in enumerate(frames, start=1):
            await sink.send_json({**frame, "id": f"{chat_id}:{i}", "seq": i})

    async def send_user_message(self, chat_id, text, *, sender_email=None, **kwargs):
        if self.send_raises is not None:
            raise self.send_raises
        self.sent_messages.append((chat_id, text, sender_email))

    async def detach_sink(self, chat_id, sink) -> None:
        self.detached.append(chat_id)
        self.detached_sinks.append(sink)

    async def cancel(self, chat_id) -> None:
        self.cancelled.append(chat_id)

    async def kill(self, chat_id, *, reason: str) -> None:
        self.killed.append((chat_id, reason))


@pytest.fixture
def env(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")

    from src.db import SYSTEM_EVERYONE_GROUP, get_system_db
    from src.repositories import agents_repo, resource_grants_repo, user_group_members_repo, user_groups_repo
    from src.repositories.users import UserRepository

    conn = get_system_db()
    UserRepository(conn).create(id="owner1", email="owner@test.com", name="Owner")
    UserRepository(conn).create(id="other1", email="other@test.com", name="Other")
    UserRepository(conn).create(id="admin1", email="admin@test.com", name="Admin")
    conn.close()

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    user_group_members_repo().add_member("owner1", everyone["id"], source="system_seed")
    user_group_members_repo().add_member("other1", everyone["id"], source="system_seed")
    resource_grants_repo().create(everyone["id"], "chat", "chat")

    from src.db import SYSTEM_ADMIN_GROUP

    user_group_members_repo().add_member("admin1", everyone["id"], source="system_seed")
    admin_group = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
    user_group_members_repo().add_member("admin1", admin_group["id"], source="system_seed")

    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id="owner1", name="Support Bot", slug="support-bot")
    other_agent_id = str(uuid.uuid4())
    agents_repo().create(id=other_agent_id, owner_user_id="owner1", name="Other Agent", slug="other-agent")

    client = TestClient(shared_app)
    return {
        "client": client,
        "owner_token": create_access_token("owner1", "owner@test.com"),
        "other_token": create_access_token("other1", "other@test.com"),
        "admin_token": create_access_token("admin1", "admin@test.com"),
        "agent_id": agent_id,
        "other_agent_id": other_agent_id,
    }


def _mint_agent_pat(owner_email: str, owner_id: str, agent_id: str, token_id: str) -> str:
    return create_access_token(
        user_id=owner_id,
        email=owner_email,
        token_id=token_id,
        typ="agent_pat",
        extra_claims={"agent_id": agent_id},
    )


def _register_agent_pat_row(owner_id: str, agent_id: str, token: str, token_id: str) -> None:
    from src.repositories import access_token_repo

    token_hash = hashlib.sha256(token.encode()).hexdigest()
    access_token_repo().create(
        id=token_id,
        user_id=owner_id,
        name="agent-pat",
        token_hash=token_hash,
        prefix=token_id.replace("-", "")[:8],
        agent_id=agent_id,
    )


def _patch_manager(monkeypatch, manager: FakeManager) -> None:
    from app.api import agent_sessions

    monkeypatch.setattr(agent_sessions, "get_current_chat_manager", lambda: manager)


def _create_session(env, monkeypatch, slug="support-bot", token=None) -> str:
    manager = FakeManager()
    _patch_manager(monkeypatch, manager)
    r = env["client"].post(
        f"/api/v1/agents/{slug}/sessions",
        json={},
        headers=_auth(token or env["owner_token"]),
    )
    assert r.status_code == 201, r.text
    return r.json()["session_id"]


def _mint_user_pat(user_id: str, email: str, *, surface: str = "all") -> str:
    """A REAL registered user PAT (`typ="pat"` + a `personal_access_tokens`
    row), not a bare session JWT — `pat_resolver` only resolves a PAT it can
    find and hash-match in the DB. `surface="stack"` is what `agnes login` /
    `agnes init` mint by default, so both surfaces must be exercised."""
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    jwt_token = create_access_token(user_id=user_id, email=email, token_id=token_id, typ="pat")
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name=f"test-pat-{surface}",
        token_hash=hashlib.sha256(jwt_token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        surface=surface,
    )
    return jwt_token


def _create_agentless_session(user_email: str = "owner@test.com") -> str:
    """A SOLO session with `agent_id IS NULL` — the row shape Slack DMs,
    `run_one_shot` without an agent, and pre-2026-08-18 web rows leave
    behind."""
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    session = chat_session_repo().create_session(user_email=user_email, surface=Surface.WEB)
    assert session.agent_id is None
    return session.id


def _create_co_session() -> str:
    """An agent-less CO-session (`is_co_session=TRUE`). Out of scope by
    design — a separate authority model — so it must keep 404ing."""
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    repo = chat_session_repo()
    source = repo.create_session(user_email="owner@test.com", surface=Surface.WEB)
    co = repo.fork_session_as_co_session(
        source.id,
        owner_email="owner@test.com",
        owner_user_id="owner1",
        invitee_email="other@test.com",
        invitee_user_id="other1",
    )
    assert co.agent_id is None and co.is_co_session
    return co.id


#: Every route under `/api/v1/sessions/{id}` — `(method, path template, body)`.
#: The denial matrix asserts the SAME status and body on all of them.
_SESSION_ROUTES = [
    ("POST", "/api/v1/sessions/{sid}/messages", {"input": "hi"}),
    ("GET", "/api/v1/sessions/{sid}", None),
    ("POST", "/api/v1/sessions/{sid}/cancel", {}),
    ("DELETE", "/api/v1/sessions/{sid}", None),
    ("POST", "/api/v1/sessions/{sid}/memories", {"content": "note"}),
    ("GET", "/api/v1/sessions/{sid}/artifacts", None),
    ("GET", "/api/v1/sessions/{sid}/artifacts/art-1", None),
    ("GET", "/api/v1/sessions/{sid}/artifacts/art-1?redirect=1", None),
]


def _call(client, method: str, url: str, body, token: str):
    if method == "GET":
        return client.get(url, headers=_auth(token))
    if method == "DELETE":
        return client.delete(url, headers=_auth(token))
    return client.post(url, json=body or {}, headers=_auth(token))


# ---------------------------------------------------------------------------
# POST /api/v1/agents/{slug}/sessions
# ---------------------------------------------------------------------------


def test_create_session_returns_201_with_session_id(env, monkeypatch):
    manager = FakeManager()
    _patch_manager(monkeypatch, manager)
    r = env["client"].post(
        "/api/v1/agents/support-bot/sessions",
        json={},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 201
    assert r.json()["session_id"]


def test_create_session_chat_disabled_returns_503(env, monkeypatch):
    """L2: `ChatManager.create_session` raises `RuntimeError("chat.enabled
    is false")` when the config-level chat.enabled flag is off — this must
    map to `503 chat_disabled` (matching the `manager is None` branch just
    above it and app/api/chat.py's `_get_manager`), not fall through to the
    catch-all 500 handler."""

    class DisabledManager(FakeManager):
        async def create_session(self, *, user_email, surface, agent_id=None, **kwargs):
            raise RuntimeError("chat.enabled is false")

    manager = DisabledManager()
    _patch_manager(monkeypatch, manager)
    r = env["client"].post(
        "/api/v1/agents/support-bot/sessions",
        json={},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 503
    assert r.json()["detail"]["code"] == "chat_disabled"


def test_create_session_unknown_slug_returns_404(env, monkeypatch):
    manager = FakeManager()
    _patch_manager(monkeypatch, manager)
    r = env["client"].post(
        "/api/v1/agents/does-not-exist/sessions",
        json={},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# POST /api/v1/sessions/{id}/messages — SSE
# ---------------------------------------------------------------------------


def test_post_message_streams_agui_events(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    manager = FakeManager()
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hello there"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    assert r.headers["x-request-id"]

    body = r.text
    assert "event: RUN_STARTED" in body
    assert "event: TEXT_MESSAGE_CONTENT" in body
    assert "event: RUN_FINISHED" in body
    assert f"id: {session_id}:1" in body
    assert f"id: {session_id}:4" in body

    assert manager.attached == [session_id]
    assert manager.detached == [session_id]
    assert manager.sent_messages == [(session_id, "hello there", "owner@test.com")]


def test_post_message_run_started_appears_exactly_once(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    manager = FakeManager()
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200
    assert r.text.count("event: RUN_STARTED") == 1


def test_post_message_idle_timeout_emits_run_error_and_releases_lock(env, monkeypatch):
    """C9: a turn that never reaches a terminal frame (runner wedged) must
    not hang the response forever — the generator force-terminates with a
    RUN_ERROR after `_IDLE_TIMEOUT_S`, and the turn lock is released so a
    follow-up call isn't wedged too."""
    from app.api import agent_sessions

    monkeypatch.setattr(agent_sessions, "_IDLE_TIMEOUT_S", 0.05)

    session_id = _create_session(env, monkeypatch)
    manager = FakeManager(stall_after_ready=True)
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200
    body = r.text
    assert "event: RUN_STARTED" in body
    assert "event: RUN_ERROR" in body
    assert '"code": "idle_timeout"' in body
    assert manager.detached == [session_id]

    # Lock released -> a follow-up call on the same session succeeds rather
    # than 409ing.
    manager2 = FakeManager()
    _patch_manager(monkeypatch, manager2)
    r2 = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi again"},
        headers=_auth(env["owner_token"]),
    )
    assert r2.status_code == 200


def test_post_message_send_failure_after_attach_detaches_sink_and_releases_lock(env, monkeypatch):
    """M1: if `attach()` seats the sink but `send_user_message` then raises,
    the sink must still be detached — otherwise it lingers in `live.sinks`
    forever (undrained queue, skewed linger/pause lifecycle) — and the turn
    lock must still be released so a follow-up call isn't wedged too."""
    from fastapi.testclient import TestClient

    from app.chat.streaming_sink import StreamingSink

    session_id = _create_session(env, monkeypatch)
    manager = FakeManager()
    manager.send_raises = RuntimeError("boom")
    _patch_manager(monkeypatch, manager)

    # The default TestClient re-raises unhandled server exceptions in-test
    # (see tests/test_request_id_middleware.py for the same pattern) — use a
    # non-raising client wrapping the SAME app so we can assert on the
    # response status instead of catching the RuntimeError ourselves.
    non_raising_client = TestClient(env["client"].app, raise_server_exceptions=False)
    r = non_raising_client.post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 500

    assert manager.attached == [session_id]
    assert manager.detached == [session_id]
    assert len(manager.detached_sinks) == 1
    assert isinstance(manager.detached_sinks[0], StreamingSink)

    from app.coordination.factory import coordination

    lock_key = f"agent-session-turn:{session_id}"
    # Lock released -> a follow-up call on the same session succeeds rather
    # than 409ing.
    manager2 = FakeManager()
    _patch_manager(monkeypatch, manager2)
    r2 = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi again"},
        headers=_auth(env["owner_token"]),
    )
    assert r2.status_code == 200
    # Sanity: the lock really was free before the second call (not just
    # incidentally re-acquirable) — acquiring/releasing it directly confirms
    # no leftover holder from the first request.
    assert coordination().lease_acquire(lock_key, "probe", ttl_s=1)
    coordination().lease_release(lock_key, "probe")


def test_post_message_attach_session_not_found_does_not_call_detach(env, monkeypatch):
    """Counterpart to the regression above: when `attach()` itself raises
    `SessionNotFound` (before seating a sink), there is nothing to detach —
    `detach_sink` must not be called."""
    from app.chat.manager import SessionNotFound

    session_id = _create_session(env, monkeypatch)
    manager = FakeManager()
    manager.attach_raises = SessionNotFound(session_id)
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 404
    assert manager.detached == []
    assert manager.detached_sinks == []


def test_post_message_accepts_response_format_without_error(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    manager = FakeManager()
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi", "response_format": {"type": "json_schema", "schema": {"type": "object"}}},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200


def test_post_message_empty_input_returns_422(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    manager = FakeManager()
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "   "},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 422


def test_post_message_cross_owner_returns_404(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    manager = FakeManager()
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi"},
        headers=_auth(env["other_token"]),
    )
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# Shared-agent runtime (C2.3): a grantee may create AND drive their OWN
# session against a shared agent, but not someone else's session against
# that same shared agent — "run+read", never "read anyone's session".
# ---------------------------------------------------------------------------


def _grant_agent_to_group(user_id: str, agent_id: str, group_name: str) -> None:
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    grp = user_groups_repo().get_by_name(group_name)
    if grp is None:
        grp = user_groups_repo().create(name=group_name, created_by="owner1")
    user_group_members_repo().add_member(user_id, grp["id"], source="admin", added_by="owner1")
    if not resource_grants_repo().has_grant([grp["id"]], "agent", agent_id):
        resource_grants_repo().create(grp["id"], "agent", agent_id, assigned_by="owner1")


def test_grantee_can_create_and_drive_their_own_session_against_a_shared_agent(env, monkeypatch):
    """Pre-C2.3 this 404'd at session creation (`agent_not_found`) — the
    grantee is neither the owner nor holds a slug in this agent's
    namespace, so it must be addressed by id."""
    _grant_agent_to_group("other1", env["agent_id"], "c23-sessions-api-grp")

    session_id = _create_session(env, monkeypatch, slug=env["agent_id"], token=env["other_token"])
    manager = FakeManager()
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi"},
        headers=_auth(env["other_token"]),
    )
    assert r.status_code == 200, r.text
    assert manager.sent_messages == [(session_id, "hi", "other@test.com")]


def test_a_different_grantee_cannot_drive_someone_elses_session(env, monkeypatch):
    """Two members of the SAME group both hold a runnable grant on the
    agent -- that grant lets each of them START their own sessions, not
    read or drive a DIFFERENT grantee's."""
    from src.db import get_system_db
    from src.repositories.users import UserRepository

    conn = get_system_db()
    UserRepository(conn).create(id="other2", email="other2@test.com", name="Other Two")
    conn.close()
    other2_token = create_access_token("other2", "other2@test.com")

    _grant_agent_to_group("other1", env["agent_id"], "c23-sessions-api-grp")
    _grant_agent_to_group("other2", env["agent_id"], "c23-sessions-api-grp")

    session_id = _create_session(env, monkeypatch, slug=env["agent_id"], token=env["other_token"])
    manager = FakeManager()
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi"},
        headers=_auth(other2_token),
    )
    assert r.status_code == 404, r.text


def test_post_message_revoked_chat_grant_returns_403(env, monkeypatch):
    """L1: `require_session_principal` re-checks the `ResourceType.CHAT`
    grant AFTER the owner match, matching `require_agent_runtime_principal`
    (`/responses` + create-session). A session outlives the grant that let
    its owner create it — a caller whose CHAT grant is later revoked must
    not keep driving `/messages` on an existing session. `403
    chat_access_denied` mirrors `/responses`'s `test_missing_chat_grant_returns_403`.
    """
    session_id = _create_session(env, monkeypatch)
    manager = FakeManager()
    _patch_manager(monkeypatch, manager)

    from src.repositories import resource_grants_repo

    resource_grants_repo().delete_by_resource("chat", "chat")

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "chat_access_denied"


def test_get_session_revoked_chat_grant_returns_403(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)

    from src.repositories import resource_grants_repo

    resource_grants_repo().delete_by_resource("chat", "chat")

    r = env["client"].get(f"/api/v1/sessions/{session_id}", headers=_auth(env["owner_token"]))
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "chat_access_denied"


def test_post_message_wrong_agent_pat_returns_404(env, monkeypatch):
    session_id = _create_session(env, monkeypatch, slug="support-bot")
    manager = FakeManager()
    _patch_manager(monkeypatch, manager)

    token_id = "tok-wrong-agent-session"
    token = _mint_agent_pat("owner@test.com", "owner1", env["other_agent_id"], token_id)
    _register_agent_pat_row("owner1", env["other_agent_id"], token, token_id)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi"},
        headers=_auth(token),
    )
    assert r.status_code == 404


def test_post_message_matching_agent_pat_succeeds(env, monkeypatch):
    session_id = _create_session(env, monkeypatch, slug="support-bot")
    manager = FakeManager()
    _patch_manager(monkeypatch, manager)

    token_id = "tok-right-agent-session"
    token = _mint_agent_pat("owner@test.com", "owner1", env["agent_id"], token_id)
    _register_agent_pat_row("owner1", env["agent_id"], token, token_id)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi"},
        headers=_auth(token),
    )
    assert r.status_code == 200


def test_post_message_unknown_session_returns_404(env, monkeypatch):
    manager = FakeManager()
    _patch_manager(monkeypatch, manager)
    r = env["client"].post(
        "/api/v1/sessions/does-not-exist/messages",
        json={"input": "hi"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 404


def test_second_concurrent_message_returns_409_turn_in_flight(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    manager = FakeManager()
    _patch_manager(monkeypatch, manager)

    from app.coordination.factory import coordination

    lock_key = f"agent-session-turn:{session_id}"
    acquired = coordination().lease_acquire(lock_key, "some-other-request", ttl_s=300)
    assert acquired

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "turn_in_flight"

    coordination().lease_release(lock_key, "some-other-request")
    r2 = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi"},
        headers=_auth(env["owner_token"]),
    )
    assert r2.status_code == 200


# ---------------------------------------------------------------------------
# GET /api/v1/sessions/{id}
# ---------------------------------------------------------------------------


def test_get_session_returns_state_and_history(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)

    from src.repositories import chat_message_repo

    chat_message_repo().append_message(session_id=session_id, role="user", content="hi there")
    chat_message_repo().append_message(session_id=session_id, role="assistant", content="hello!")

    r = env["client"].get(f"/api/v1/sessions/{session_id}", headers=_auth(env["owner_token"]))
    assert r.status_code == 200
    body = r.json()
    assert body["session_id"] == session_id
    assert body["agent_id"] == env["agent_id"]
    assert body["state"]
    assert len(body["messages"]) == 2
    assert body["messages"][0]["role"] == "user"
    assert body["messages"][0]["content"] == "hi there"
    assert body["messages"][1]["role"] == "assistant"


def test_get_session_cross_owner_returns_404(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    r = env["client"].get(f"/api/v1/sessions/{session_id}", headers=_auth(env["other_token"]))
    assert r.status_code == 404


def test_get_session_unknown_returns_404(env):
    r = env["client"].get("/api/v1/sessions/does-not-exist", headers=_auth(env["owner_token"]))
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# POST /api/v1/sessions/{id}/cancel
# ---------------------------------------------------------------------------


def test_cancel_session_returns_202_and_calls_manager_cancel(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    manager = FakeManager()
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(f"/api/v1/sessions/{session_id}/cancel", headers=_auth(env["owner_token"]))
    assert r.status_code == 202
    assert manager.cancelled == [session_id]


def test_cancel_session_cross_owner_returns_404(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    manager = FakeManager()
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(f"/api/v1/sessions/{session_id}/cancel", headers=_auth(env["other_token"]))
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# DELETE /api/v1/sessions/{id}
# ---------------------------------------------------------------------------


def test_delete_session_returns_204_and_archives(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    manager = FakeManager()
    _patch_manager(monkeypatch, manager)

    r = env["client"].delete(f"/api/v1/sessions/{session_id}", headers=_auth(env["owner_token"]))
    assert r.status_code == 204
    assert manager.killed == [(session_id, "agent_api_delete")]

    from src.repositories import chat_session_repo

    s = chat_session_repo().get_session(session_id)
    assert s.archived is True


def test_delete_session_cross_owner_returns_404(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    manager = FakeManager()
    _patch_manager(monkeypatch, manager)

    r = env["client"].delete(f"/api/v1/sessions/{session_id}", headers=_auth(env["other_token"]))
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# Agent-less sessions (spec 2026-09-15): the CREATOR of a SOLO session with
# `agent_id IS NULL` may drive every route; everyone else gets the same 404 a
# nonexistent id gets.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("surface", ["all", "stack"])
def test_creator_streams_a_turn_on_an_agentless_session_with_either_pat_surface(env, monkeypatch, surface):
    manager = FakeManager()
    _patch_manager(monkeypatch, manager)
    sid = _create_agentless_session()
    token = _mint_user_pat("owner1", "owner@test.com", surface=surface)

    r = env["client"].post(f"/api/v1/sessions/{sid}/messages", json={"input": "hi"}, headers=_auth(token))

    assert r.status_code == 200, r.text
    assert "RUN_STARTED" in r.text and "RUN_FINISHED" in r.text
    assert manager.attached == [sid]
    assert manager.sent_messages == [(sid, "hi", "owner@test.com")]


@pytest.mark.parametrize("surface", ["all", "stack"])
def test_creator_reads_an_agentless_session_with_a_null_agent_id(env, surface):
    sid = _create_agentless_session()
    token = _mint_user_pat("owner1", "owner@test.com", surface=surface)

    r = env["client"].get(f"/api/v1/sessions/{sid}", headers=_auth(token))

    assert r.status_code == 200, r.text
    assert r.json()["agent_id"] is None
    assert r.json()["state"] == "active"


def test_creator_cancels_deletes_and_lists_artifacts_on_an_agentless_session(env, monkeypatch):
    manager = FakeManager()
    _patch_manager(monkeypatch, manager)
    sid = _create_agentless_session()
    token = _mint_user_pat("owner1", "owner@test.com")

    assert env["client"].post(f"/api/v1/sessions/{sid}/cancel", json={}, headers=_auth(token)).status_code == 202
    assert manager.cancelled == [sid]

    r = env["client"].get(f"/api/v1/sessions/{sid}/artifacts", headers=_auth(token))
    assert r.status_code == 200
    assert r.json() == {"data": [], "has_more": False, "next_cursor": None}

    r = env["client"].get(f"/api/v1/sessions/{sid}/artifacts/nope", headers=_auth(token))
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "artifact_not_found"

    assert env["client"].delete(f"/api/v1/sessions/{sid}", headers=_auth(token)).status_code == 204
    assert manager.killed == [(sid, "agent_api_delete")]

    from src.repositories import chat_session_repo

    assert chat_session_repo().get_session(sid).archived is True


def test_memory_write_on_an_agentless_session_is_409_not_404(env):
    """The one route that genuinely needs an agent. Distinct from the denial
    matrix below: the caller IS authorized, so the status must not be 404."""
    sid = _create_agentless_session()
    token = _mint_user_pat("owner1", "owner@test.com")

    r = env["client"].post(f"/api/v1/sessions/{sid}/memories", json={"content": "note"}, headers=_auth(token))

    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "no_agent"


@pytest.mark.parametrize("method,path,body", _SESSION_ROUTES)
def test_every_non_creator_gets_the_same_404_as_a_nonexistent_agentless_session(env, monkeypatch, method, path, body):
    """Existence must never leak: a different user, an unrelated admin, a
    same-owner agent PAT and any other agent PAT all get byte-identical
    answers to what an id that does not exist returns — on EVERY route."""
    manager = FakeManager()
    _patch_manager(monkeypatch, manager)
    sid = _create_agentless_session()

    same_tid, other_tid = str(uuid.uuid4()), str(uuid.uuid4())
    same_owner_pat = _mint_agent_pat("owner@test.com", "owner1", env["agent_id"], same_tid)
    _register_agent_pat_row("owner1", env["agent_id"], same_owner_pat, same_tid)
    other_agent_pat = _mint_agent_pat("owner@test.com", "owner1", env["other_agent_id"], other_tid)
    _register_agent_pat_row("owner1", env["other_agent_id"], other_agent_pat, other_tid)

    baseline = _call(env["client"], method, path.format(sid="chat_doesnotexist"), body, env["owner_token"])
    assert baseline.status_code == 404
    assert baseline.json()["detail"]["code"] == "session_not_found"

    for token in (env["other_token"], env["admin_token"], same_owner_pat, other_agent_pat):
        r = _call(env["client"], method, path.format(sid=sid), body, token)
        assert r.status_code == baseline.status_code, (method, path, r.text)
        assert r.json() == baseline.json(), (method, path, r.text)

    # …and nothing ran: no attach, no turn, no cancel, no kill.
    assert manager.attached == []
    assert manager.sent_messages == []
    assert manager.cancelled == []
    assert manager.killed == []


def test_a_denied_caller_touches_neither_the_object_store_nor_the_memory_repo(env, monkeypatch):
    """Side-effect assertion, not just a status assertion: the dependency
    denies BEFORE any handler body runs, so the two side-effecting seams
    below must never be reached."""
    from app.api import agent_memory, agent_sessions

    manager = FakeManager()
    _patch_manager(monkeypatch, manager)
    sid = _create_agentless_session()

    store_calls: list[str] = []

    class _TripwireStore:
        def get_bytes(self, key):
            store_calls.append(key)
            return b""

    memory_calls: list[str] = []

    class _TripwireMemories:
        def count_recent(self, *a, **kw):
            memory_calls.append("count_recent")
            return 0

        def count_pending(self, *a, **kw):
            memory_calls.append("count_pending")
            return 0

        def create(self, **kw):
            memory_calls.append("create")

    monkeypatch.setattr(agent_sessions, "object_store", lambda: _TripwireStore())
    monkeypatch.setattr(agent_memory, "agent_memories_repo", lambda: _TripwireMemories())

    for method, path, body in _SESSION_ROUTES:
        r = _call(env["client"], method, path.format(sid=sid), body, env["other_token"])
        assert r.status_code == 404, (method, path, r.text)

    assert store_calls == []
    assert memory_calls == []
    assert manager.attached == []


@pytest.mark.parametrize("method,path,body", _SESSION_ROUTES)
def test_an_agentless_co_session_is_404_for_its_own_creator(env, monkeypatch, method, path, body):
    """Co-sessions carry a different authority model (the broker mints a
    participant-intersection JWT) and are explicitly out of scope."""
    _patch_manager(monkeypatch, FakeManager())
    sid = _create_co_session()

    r = _call(env["client"], method, path.format(sid=sid), body, env["owner_token"])

    assert r.status_code == 404, (method, path, r.text)
    assert r.json()["detail"]["code"] == "session_not_found"


def test_agent_bound_sessions_keep_their_old_404s(env, monkeypatch):
    """Regression pin for the restructured branch: an agent-bound session
    whose agent was soft-deleted, and a foreign caller on a healthy
    agent-bound session, must both still answer the SAME 404 — the agent-less
    branch must not have widened either."""
    from src.repositories import agents_repo

    _patch_manager(monkeypatch, FakeManager())
    healthy = _create_session(env, monkeypatch)
    orphaned = _create_session(env, monkeypatch, slug="other-agent")
    agents_repo().soft_delete(env["other_agent_id"])

    r = env["client"].get(f"/api/v1/sessions/{orphaned}", headers=_auth(env["owner_token"]))
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "session_not_found"

    r = env["client"].get(f"/api/v1/sessions/{healthy}", headers=_auth(env["other_token"]))
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "session_not_found"


def test_a_restricted_principal_is_404_on_an_agentless_session(env):
    """A `SessionPrincipal` (co-drive credential) carries no single owner
    identity — hard-denied before the session row is even read."""
    from types import SimpleNamespace

    from fastapi import HTTPException

    from app.api.agent_sessions import require_session_principal
    from app.auth.session_principal import SessionPrincipal
    from src.db import get_system_db

    sid = _create_agentless_session()
    principal = SessionPrincipal("co1", ["owner1"], ["owner@test.com"], {})
    request = SimpleNamespace(state=SimpleNamespace(token_payload=None))
    conn = get_system_db()
    try:
        with pytest.raises(HTTPException) as exc:
            require_session_principal(sid, request, user=principal, conn=conn)
    finally:
        conn.close()

    assert exc.value.status_code == 404
    assert exc.value.detail == {"code": "session_not_found"}


def test_creator_of_an_agentless_session_with_a_revoked_chat_grant_gets_403(env, monkeypatch):
    """Identity resolved, authorization pulled — 403, not 404: this caller
    already knows the session exists."""
    from src.repositories import resource_grants_repo

    _patch_manager(monkeypatch, FakeManager())
    sid = _create_agentless_session()
    # Same revoke the existing `test_post_message_revoked_chat_grant_returns_403`
    # uses — drop the grant for the resource, whoever held it.
    resource_grants_repo().delete_by_resource("chat", "chat")

    r = env["client"].get(f"/api/v1/sessions/{sid}", headers=_auth(env["owner_token"]))

    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "chat_access_denied"


# ---------------------------------------------------------------------------
# DELETE harvests through the shared manager helper (spec 2026-09-15)
# ---------------------------------------------------------------------------


class _HarvestSpyManager(FakeManager):
    """FakeManager + the `harvest_session_now` seam, recording the order the
    delete path calls things in — the harvest MUST precede the kill, since the
    sandbox handle is only reachable while the session is still live."""

    def __init__(self) -> None:
        super().__init__()
        self.harvested: list[str] = []
        self.calls: list[str] = []
        self.harvest_raises: Exception | None = None

    async def harvest_session_now(self, session_id: str):
        self.calls.append("harvest")
        if self.harvest_raises is not None:
            raise self.harvest_raises
        self.harvested.append(session_id)
        from app.chat.artifact_harvest import HarvestSummary

        return HarvestSummary(session_id=session_id, agent_id=None, owner_user_id="owner1")

    async def kill(self, chat_id, *, reason: str) -> None:
        self.calls.append("kill")
        await super().kill(chat_id, reason=reason)


def test_delete_of_an_agentless_session_harvests_before_killing(env, monkeypatch):
    manager = _HarvestSpyManager()
    _patch_manager(monkeypatch, manager)
    sid = _create_agentless_session()

    r = env["client"].delete(f"/api/v1/sessions/{sid}", headers=_auth(env["owner_token"]))

    assert r.status_code == 204, r.text
    assert manager.harvested == [sid]
    assert manager.calls == ["harvest", "kill"]


def test_delete_of_an_agent_bound_session_uses_the_same_helper(env, monkeypatch):
    """No second harvest implementation for the agent-bound path: the route
    passes only the session id, and attribution is the helper's job."""
    manager = _HarvestSpyManager()
    _patch_manager(monkeypatch, manager)
    sid = _create_session(env, monkeypatch)
    _patch_manager(monkeypatch, manager)

    r = env["client"].delete(f"/api/v1/sessions/{sid}", headers=_auth(env["owner_token"]))

    assert r.status_code == 204, r.text
    assert manager.harvested == [sid]


def test_delete_still_succeeds_when_the_harvest_blows_up(env, monkeypatch):
    manager = _HarvestSpyManager()
    manager.harvest_raises = RuntimeError("object store down")
    _patch_manager(monkeypatch, manager)
    sid = _create_agentless_session()

    r = env["client"].delete(f"/api/v1/sessions/{sid}", headers=_auth(env["owner_token"]))

    assert r.status_code == 204, r.text
    assert manager.killed == [(sid, "agent_api_delete")]

    from src.repositories import chat_session_repo

    assert chat_session_repo().get_session(sid).archived is True


def test_delete_on_a_manager_without_the_helper_is_a_no_op_not_a_500(env, monkeypatch):
    """A manager shape that predates the helper (or a test fake) must not
    break the delete."""
    manager = FakeManager()
    assert not hasattr(manager, "harvest_session_now")
    _patch_manager(monkeypatch, manager)
    sid = _create_agentless_session()

    r = env["client"].delete(f"/api/v1/sessions/{sid}", headers=_auth(env["owner_token"]))

    assert r.status_code == 204, r.text
    assert manager.killed == [(sid, "agent_api_delete")]


# ---------------------------------------------------------------------------
# Audit params (spec 2026-09-15): all three mutations carry `agent_id`,
# null and non-null.
# ---------------------------------------------------------------------------


def _session_audit_params(action: str, session_id: str) -> dict:
    import json

    from src.repositories import audit_repo

    rows, _ = audit_repo().query(action=action, limit=100)
    matches = [row for row in rows if row.get("resource") == f"session:{session_id}"]
    assert len(matches) == 1, (action, session_id, rows)
    params = matches[0].get("params")
    return json.loads(params) if isinstance(params, str) else (params or {})


def test_audit_params_carry_a_null_agent_id_for_an_agentless_session(env, monkeypatch):
    manager = _HarvestSpyManager()
    _patch_manager(monkeypatch, manager)
    sid = _create_agentless_session()
    token = env["owner_token"]

    env["client"].post(f"/api/v1/sessions/{sid}/messages", json={"input": "hi"}, headers=_auth(token))
    env["client"].post(f"/api/v1/sessions/{sid}/cancel", json={}, headers=_auth(token))
    env["client"].delete(f"/api/v1/sessions/{sid}", headers=_auth(token))

    message_params = _session_audit_params("agent.session.message", sid)
    assert message_params["agent_id"] is None
    assert message_params["chars"] == 2
    assert _session_audit_params("agent.session.cancel", sid)["agent_id"] is None
    assert _session_audit_params("agent.session.delete", sid)["agent_id"] is None


def test_audit_params_carry_the_agent_id_for_an_agent_bound_session(env, monkeypatch):
    manager = _HarvestSpyManager()
    sid = _create_session(env, monkeypatch)
    _patch_manager(monkeypatch, manager)
    token = env["owner_token"]

    env["client"].post(f"/api/v1/sessions/{sid}/messages", json={"input": "hi"}, headers=_auth(token))
    env["client"].post(f"/api/v1/sessions/{sid}/cancel", json={}, headers=_auth(token))
    env["client"].delete(f"/api/v1/sessions/{sid}", headers=_auth(token))

    assert _session_audit_params("agent.session.message", sid)["agent_id"] == env["agent_id"]
    assert _session_audit_params("agent.session.cancel", sid)["agent_id"] == env["agent_id"]
    assert _session_audit_params("agent.session.delete", sid)["agent_id"] == env["agent_id"]


def test_an_audit_failure_does_not_fail_the_mutation(env, monkeypatch):
    """`log_safe`'s own policy (`src/audit_helpers.py`): a broken audit
    write is a gap in the record, never a failed cancel. Patches the
    underlying `audit_repo().log` (not `log_safe` itself, which cannot
    raise) so this proves `log_safe`'s real, unwrapped behavior on the
    route — `cancel_session` calls it bare, exactly like `.message` and
    `.delete`."""
    from src import repositories

    manager = _HarvestSpyManager()
    _patch_manager(monkeypatch, manager)
    sid = _create_agentless_session()

    class _BoomAuditRepo:
        def log(self, **kwargs):
            raise RuntimeError("audit backend down")

    monkeypatch.setattr(repositories, "audit_repo", lambda: _BoomAuditRepo())

    r = env["client"].post(f"/api/v1/sessions/{sid}/cancel", json={}, headers=_auth(env["owner_token"]))

    assert r.status_code == 202, r.text
    assert manager.cancelled == [sid]
