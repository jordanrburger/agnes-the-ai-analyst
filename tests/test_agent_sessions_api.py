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

import contextlib
import hashlib
import json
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


def test_create_session_at_the_cap_says_how_many_of_how_many(env, monkeypatch):
    from app.chat.manager import ConcurrencyCapHit

    class CappedManager(FakeManager):
        async def create_session(self, *, user_email, surface, agent_id=None, **kwargs):
            raise ConcurrencyCapHit(
                f"user {user_email} has 5 active sessions; cap = 5", active=5, cap=5, session_ids=("a", "b")
            )

    _patch_manager(monkeypatch, CappedManager())
    r = env["client"].post(
        "/api/v1/agents/support-bot/sessions",
        json={},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 429
    detail = r.json()["detail"]
    assert detail["code"] == "concurrency_cap"
    assert (detail["open"], detail["cap"], detail["sessions"]) == (5, 5, ["a", "b"])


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


@pytest.mark.parametrize("failure_kind", ["generic", "plugins"])
def test_post_message_send_failure_after_attach_detaches_sink_and_releases_lock(env, monkeypatch, failure_kind):
    """M1: if `attach()` seats the sink but `send_user_message` then raises,
    the sink must still be detached — otherwise it lingers in `live.sinks`
    forever (undrained queue, skewed linger/pause lifecycle) — and the turn
    lock must still be released so a follow-up call isn't wedged too."""
    from fastapi.testclient import TestClient

    from app.chat.manager import SessionPluginsChanged
    from app.chat.streaming_sink import StreamingSink

    session_id = _create_session(env, monkeypatch)
    manager = FakeManager()
    manager.send_raises = {
        "generic": RuntimeError("boom"),
        "plugins": SessionPluginsChanged(session_id),
    }[failure_kind]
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
    assert r.status_code == (500 if failure_kind == "generic" else 409)
    if failure_kind != "generic":
        assert r.json()["detail"] == {"code": manager.send_raises.code, "message": str(manager.send_raises)}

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


def test_post_message_keeps_the_clear_command_exact_when_a_response_format_is_sent(env, monkeypatch):
    monkeypatch.setattr("app.chat.context_clear.clear_command_enabled", lambda: True)
    session_id = _create_session(env, monkeypatch)
    manager = FakeManager()
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "/clear", "response_format": {"type": "json_schema", "schema": {"type": "object"}}},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200
    assert [text for _, text, _ in manager.sent_messages] == ["/clear"]


class _SinkRecordingManager(FakeManager):
    """Records the `supports_approvals` flag of the sink seated for the turn."""

    def __init__(self):
        super().__init__()
        self.seated_supports_approvals: list[bool] = []

    async def attach(self, chat_id, sink, is_primary: bool = True) -> None:
        self.seated_supports_approvals.append(getattr(sink, "supports_approvals", False))
        await super().attach(chat_id, sink)


def test_interactive_true_makes_the_turn_sink_approval_capable(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    manager = _SinkRecordingManager()
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi", "interactive": True},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200
    assert manager.seated_supports_approvals == [True]


def test_interactive_defaults_to_false(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    manager = _SinkRecordingManager()
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200
    assert manager.seated_supports_approvals == [False]


def test_interactive_must_be_a_boolean(env, monkeypatch):
    # NOT `"yes"`: pydantic v2's lax bool validator accepts "yes"/"on"/"1"
    # and would coerce it to True, so that value proves nothing. A list is
    # rejected by every mode.
    session_id = _create_session(env, monkeypatch)
    _patch_manager(monkeypatch, FakeManager())
    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi", "interactive": ["maybe"]},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 422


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
# POST /api/v1/sessions/{id}/approvals/{request_id}
# POST /api/v1/sessions/{id}/questions/{request_id}
# ---------------------------------------------------------------------------


class _AnsweringManager(FakeManager):
    """Records answer routing and replays a scripted `Delivery`."""

    def __init__(self, delivery=None):
        super().__init__()
        from app.chat.manager import Delivery, DeliveryOutcome

        self.delivery = delivery if delivery is not None else Delivery(DeliveryOutcome.ACCEPTED_LOCAL)
        self.approvals: list[tuple] = []
        self.questions: list[tuple] = []
        self.keys: list[str | None] = []

    async def deliver_approval_decision(
        self,
        chat_id,
        request_id,
        decision,
        *,
        sender_email=None,
        by_person=False,
        by_agent=False,
        idempotency_key=None,
    ):
        from app.chat.manager import Delivery, DeliveryOutcome

        if by_agent:
            return Delivery(DeliveryOutcome.FAILED, "person_required")
        self.approvals.append((chat_id, request_id, decision, sender_email))
        self.keys.append(idempotency_key)
        return self.delivery

    async def deliver_question_answer(
        self, chat_id, request_id, *, answers=None, dismissed=False, sender_email=None, idempotency_key=None
    ):
        self.questions.append((chat_id, request_id, answers, dismissed, sender_email))
        self.keys.append(idempotency_key)
        return self.delivery


def test_approval_route_returns_202_with_outcome_and_threads_the_sender(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    manager = _AnsweringManager()
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/approvals/appr-1",
        json={"decision": "allow_session"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 202
    assert r.json() == {"delivered": True, "outcome": "accepted_local"}
    assert manager.approvals == [(session_id, "appr-1", "allow_session", "owner@test.com")]


@pytest.mark.parametrize(
    "outcome_name,delivered",
    [("ACCEPTED_LOCAL", True), ("PUBLISHED", True), ("NO_DESTINATION", False), ("FAILED", False)],
)
def test_approval_route_reports_every_outcome(env, monkeypatch, outcome_name, delivered):
    from app.chat.manager import Delivery, DeliveryOutcome

    session_id = _create_session(env, monkeypatch)
    outcome = getattr(DeliveryOutcome, outcome_name)
    _patch_manager(monkeypatch, _AnsweringManager(Delivery(outcome)))

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/approvals/appr-1",
        json={"decision": "deny"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 202
    assert r.json() == {"delivered": delivered, "outcome": outcome.value}


def test_approval_route_surfaces_unknown_request_reason(env, monkeypatch):
    """A duplicate (or a question id sent here) is dropped by the engine
    handle; the route reports the drop rather than a hollow `delivered`."""
    from app.chat.manager import Delivery, DeliveryOutcome

    session_id = _create_session(env, monkeypatch)
    _patch_manager(monkeypatch, _AnsweringManager(Delivery(DeliveryOutcome.FAILED, "unknown_request")))

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/approvals/ques-1",
        json={"decision": "allow"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 202
    assert r.json() == {"delivered": False, "outcome": "failed", "reason": "unknown_request"}


def test_question_route_surfaces_unknown_request_reason(env, monkeypatch):
    """Devin review round 2: an engine question id the handle no longer holds
    must reach the caller as a typed refusal — the engine drops the answer
    silently, so a `delivered: true` here strands the caller waiting for a
    resolution that can never arrive."""
    from app.chat.manager import Delivery, DeliveryOutcome

    session_id = _create_session(env, monkeypatch)
    _patch_manager(monkeypatch, _AnsweringManager(Delivery(DeliveryOutcome.FAILED, "unknown_request")))

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/questions/ques-gone",
        json={"answers": {"Which environment?": "staging"}},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 202
    assert r.json() == {"delivered": False, "outcome": "failed", "reason": "unknown_request"}

    dismiss = env["client"].post(
        f"/api/v1/sessions/{session_id}/questions/ques-gone",
        json={"dismissed": True},
        headers=_auth(env["owner_token"]),
    )
    assert dismiss.json() == {"delivered": False, "outcome": "failed", "reason": "unknown_request"}


def test_approval_route_rejects_an_unknown_decision(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    _patch_manager(monkeypatch, _AnsweringManager())
    for payload in ({"decision": "maybe"}, {"decision": ""}, {}):
        r = env["client"].post(
            f"/api/v1/sessions/{session_id}/approvals/appr-1",
            json=payload,
            headers=_auth(env["owner_token"]),
        )
        assert r.status_code == 400, payload
        assert r.json()["detail"]["code"] == "invalid_decision"


def test_approval_route_never_returns_409_for_a_second_answer(env, monkeypatch):
    """No 409: the manager cannot prove a runner is still parked, so the route
    reports what it observed and answers 202 both times (spec Decision 4)."""
    session_id = _create_session(env, monkeypatch)
    manager = _AnsweringManager()
    _patch_manager(monkeypatch, manager)
    for _ in range(2):
        r = env["client"].post(
            f"/api/v1/sessions/{session_id}/approvals/appr-1",
            json={"decision": "allow"},
            headers=_auth(env["owner_token"]),
        )
        assert r.status_code == 202
    assert len(manager.approvals) == 2


def test_answer_routes_thread_the_idempotency_key_and_refuse_a_reused_one_with_409(env, monkeypatch):
    from app.chat.manager import Delivery, DeliveryOutcome

    session_id = _create_session(env, monkeypatch)
    manager = _AnsweringManager()
    _patch_manager(monkeypatch, manager)
    headers = {**_auth(env["owner_token"]), "Idempotency-Key": "k-1"}
    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/approvals/appr-1", json={"decision": "allow"}, headers=headers
    )
    assert r.status_code == 202
    assert manager.keys == ["k-1"]

    manager.delivery = Delivery(DeliveryOutcome.FAILED, "idempotency_key_reused")
    for path, body in (("approvals/appr-1", {"decision": "deny"}), ("questions/ques-1", {"dismissed": True})):
        r = env["client"].post(f"/api/v1/sessions/{session_id}/{path}", json=body, headers=headers)
        assert r.status_code == 409, path
        assert r.json()["detail"]["code"] == "idempotency_key_reused"


def test_question_route_accepts_answers(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    manager = _AnsweringManager()
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/questions/ques-1",
        json={"answers": {"Which environment?": "staging"}},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 202
    assert r.json()["delivered"] is True
    assert manager.questions == [(session_id, "ques-1", {"Which environment?": "staging"}, False, "owner@test.com")]


def test_question_route_accepts_a_dismissal(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    manager = _AnsweringManager()
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/questions/ques-1",
        json={"dismissed": True},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 202
    assert manager.questions == [(session_id, "ques-1", None, True, "owner@test.com")]


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"answers": {"q": "a"}, "dismissed": True},
        {"dismissed": False},
    ],
)
def test_question_route_requires_exactly_one_of_answers_or_dismissed(env, monkeypatch, payload):
    session_id = _create_session(env, monkeypatch)
    _patch_manager(monkeypatch, _AnsweringManager())
    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/questions/ques-1",
        json=payload,
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 400, payload
    assert r.json()["detail"]["code"] == "invalid_answer"


@pytest.mark.parametrize(
    "answers",
    [
        {},
        {"Which environment?": "   "},
        {"Which environment?": 5},
        {"Which environment?": ["staging"]},
    ],
)
def test_question_route_rejects_answers_that_harden_to_nothing(env, monkeypatch, answers):
    """An `answers` dict that survives pydantic (it IS a dict) but has
    nothing usable inside it (empty, whitespace-only value, non-string value,
    non-string key) must be a `400 invalid_answer` at the edge — never
    silently delivered as a dismissal. A caller who sent answers asked for
    those answers to be recorded; turning that into a decline with no signal
    back would contradict the 202 body it gets."""
    session_id = _create_session(env, monkeypatch)
    manager = _AnsweringManager()
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/questions/ques-1",
        json={"answers": answers},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 400, answers
    assert r.json()["detail"]["code"] == "invalid_answer"
    assert manager.questions == [], "a rejected payload must never reach the manager"


def test_answer_routes_are_404_for_an_unknown_session(env, monkeypatch):
    _patch_manager(monkeypatch, _AnsweringManager())
    for path, payload in (
        ("/api/v1/sessions/nope/approvals/a1", {"decision": "allow"}),
        ("/api/v1/sessions/nope/questions/q1", {"dismissed": True}),
    ):
        r = env["client"].post(path, json=payload, headers=_auth(env["owner_token"]))
        assert r.status_code == 404
        assert r.json()["detail"]["code"] == "session_not_found"


def test_answer_routes_are_404_cross_owner(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    _patch_manager(monkeypatch, _AnsweringManager())
    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/approvals/a1",
        json={"decision": "allow"},
        headers=_auth(env["other_token"]),
    )
    assert r.status_code == 404


def _session_bound_sandbox_token(session_id: str) -> str:
    from app.auth.jwt import create_access_token

    return create_access_token(
        user_id="owner1", email="owner@test.com", extra_claims={"scope": "chat", "chat_session_id": session_id}
    )


@pytest.mark.parametrize("credential", ["agent_pat", "sandbox"])
def test_only_a_person_answers_an_approval_card(env, monkeypatch, credential):
    session_id = _create_session(env, monkeypatch, slug="support-bot")
    manager = _AnsweringManager()
    _patch_manager(monkeypatch, manager)
    if credential == "agent_pat":
        token_id = "tok-right-agent-approval"
        token = _mint_agent_pat("owner@test.com", "owner1", env["agent_id"], token_id)
        _register_agent_pat_row("owner1", env["agent_id"], token, token_id)
    else:
        token = _session_bound_sandbox_token(session_id)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/approvals/appr-1",
        json={"decision": "allow"},
        headers=_auth(token),
    )
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["code"] == "person_required"
    assert manager.approvals == []


def test_approval_route_wrong_agent_pat_returns_404(env, monkeypatch):
    session_id = _create_session(env, monkeypatch, slug="support-bot")
    _patch_manager(monkeypatch, _AnsweringManager())

    token_id = "tok-wrong-agent-approval"
    token = _mint_agent_pat("owner@test.com", "owner1", env["other_agent_id"], token_id)
    _register_agent_pat_row("owner1", env["other_agent_id"], token, token_id)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/approvals/appr-1",
        json={"decision": "allow"},
        headers=_auth(token),
    )
    assert r.status_code == 404


def test_answer_routes_are_403_when_the_chat_grant_was_revoked(env, monkeypatch):
    """`require_session_principal` re-checks the CHAT grant on every call —
    a session outlives the grant that let its owner create it. Same revoke
    mechanics as `test_post_message_revoked_chat_grant_returns_403` above."""
    from src.repositories import resource_grants_repo

    session_id = _create_session(env, monkeypatch)
    _patch_manager(monkeypatch, _AnsweringManager())
    resource_grants_repo().delete_by_resource("chat", "chat")

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/approvals/a1",
        json={"decision": "allow"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "chat_access_denied"


def test_answer_routes_audit_without_the_answer_text(env, monkeypatch):
    from src.audit_events import is_cataloged

    assert is_cataloged("agent.session.approval")
    assert is_cataloged("agent.session.question")

    session_id = _create_session(env, monkeypatch)
    _patch_manager(monkeypatch, _AnsweringManager())
    env["client"].post(
        f"/api/v1/sessions/{session_id}/questions/ques-1",
        json={"answers": {"Which environment?": "staging"}},
        headers=_auth(env["owner_token"]),
    )

    from src.repositories import audit_repo

    rows, _ = audit_repo().query(action="agent.session.question", limit=50)
    assert rows, "the answer route wrote no audit row"
    blob = json.dumps(rows[0], default=str)
    assert "ques-1" in blob
    assert "staging" not in blob, "the answer text must never reach the audit log"


def test_a_long_interactive_turn_renews_its_lease_and_still_blocks_a_competitor(env, monkeypatch):
    """The 600 s TTL is wall-clock and was never renewed, while the runner's
    idle watchdog PAUSES during a human-input gate — so an interactive turn
    can legitimately outlive it and a competing POST would be admitted onto
    the same runner (spec Decision 6).

    Review finding 5: assert on the REAL `_renew_turn_lease` result and a
    shrunk `_TURN_LOCK_TTL_S`, not merely that the helper was called — a
    stub that always returned `False` must not make this test pass."""
    from app.api import agent_sessions
    from app.coordination.factory import coordination

    renewal_results: list[str] = []
    real_renew = agent_sessions._renew_turn_lease

    async def _recording_renew(lock_key, lock_holder):
        result = await real_renew(lock_key, lock_holder)
        renewal_results.append(result)
        return result

    monkeypatch.setattr(agent_sessions, "_renew_turn_lease", _recording_renew)
    monkeypatch.setattr(agent_sessions, "_TURN_LOCK_TTL_S", 0.2)  # shrunk: renewal must extend past this
    monkeypatch.setattr(agent_sessions, "_TURN_LOCK_RENEW_GRACE_S", 0.2)
    monkeypatch.setattr(agent_sessions, "_TURN_LOCK_RENEW_S", 0.0)  # renew on every tick
    monkeypatch.setattr(agent_sessions, "_SSE_HEARTBEAT_S", 0.02)
    # Long enough to outlast the competitor probe at 0.35s below, short
    # enough that the request (the fake manager stalls after `ready` and
    # never emits a terminal frame) does not hang the test.
    monkeypatch.setattr(agent_sessions, "_IDLE_TIMEOUT_S", 0.6)

    session_id = _create_session(env, monkeypatch)
    manager = FakeManager(stall_after_ready=True)
    _patch_manager(monkeypatch, manager)

    lock_key = f"agent-session-turn:{session_id}"

    import threading

    competitor_result: dict[str, bool] = {}

    def _probe_after_original_ttl():
        # The original (shrunk) TTL would have lapsed by 0.2s; probe well
        # past it while the turn is still streaming (it ends via idle
        # timeout only after 0.6s, i.e. well after this probe).
        competitor_result["acquired"] = coordination().lease_acquire(lock_key, "competitor", ttl_s=600)

    timer = threading.Timer(0.35, _probe_after_original_ttl)
    timer.start()
    try:
        r = env["client"].post(
            f"/api/v1/sessions/{session_id}/messages",
            json={"input": "hi", "interactive": True},
            headers=_auth(env["owner_token"]),
        )
    finally:
        timer.cancel()

    assert r.status_code == 200
    assert renewal_results, "the turn lease was never renewed"
    assert all(r == agent_sessions._RENEW_OK for r in renewal_results), (
        "a renewal attempt did not succeed under normal operation"
    )
    assert competitor_result.get("acquired") is False, (
        "a competitor acquired the lease after the original (shrunk) TTL lapsed — renewal did not actually extend it"
    )
    coordination().lease_release(lock_key, "competitor")


def test_a_lost_lease_ends_the_stream_with_lease_lost(env, monkeypatch):
    """A CONFIRMED loss (`_RENEW_LOST`) ends the stream on the very first
    renewal even though the grace period here is enormous: the grace applies
    only to an UNAVAILABLE backend (Devin review, "Lost lease permits
    concurrent turns"). A `lease_renew -> False` proves the lease is free or
    another holder's, so a competitor can already be running a second turn."""
    from app.api import agent_sessions

    async def _always_lost(lock_key, lock_holder):
        return agent_sessions._RENEW_LOST

    monkeypatch.setattr(agent_sessions, "_renew_turn_lease", _always_lost)
    monkeypatch.setattr(agent_sessions, "_TURN_LOCK_RENEW_S", 0.0)
    monkeypatch.setattr(agent_sessions, "_TURN_LOCK_RENEW_GRACE_S", 3600.0)
    monkeypatch.setattr(agent_sessions, "_SSE_HEARTBEAT_S", 0.02)
    monkeypatch.setattr(agent_sessions, "_IDLE_TIMEOUT_S", 30.0)

    session_id = _create_session(env, monkeypatch)
    manager = FakeManager(stall_after_ready=True)
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200
    assert "event: RUN_ERROR" in r.text
    assert '"code": "lease_lost"' in r.text
    assert manager.detached == [session_id], "the sink must still be detached on the way out"


def test_a_confirmed_loss_stops_the_stream_before_the_grace_period(monkeypatch):
    """Devin review, "Lost lease permits concurrent turns": the lease is taken
    away mid-turn (released externally, then grabbed by a competitor), so the
    REAL `_renew_turn_lease` observes `lease_renew -> False`. Exclusivity is
    gone at that instant, so this stream must end immediately — even though
    the grace period is set to an hour, which is what used to keep the old
    stream running alongside the competitor's turn.

    Drives `_event_stream` directly against the real coordination backend (no
    stub for the helper under test), and is synchronised on the competitor
    actually holding the lease before the first renewal tick — no sleeps.
    """
    import asyncio

    from app.api import agent_sessions
    from app.coordination.factory import coordination

    monkeypatch.setattr(agent_sessions, "_SSE_HEARTBEAT_S", 0.01)
    monkeypatch.setattr(agent_sessions, "_TURN_LOCK_RENEW_S", 0.0)  # renew on every tick
    monkeypatch.setattr(agent_sessions, "_TURN_LOCK_RENEW_GRACE_S", 3600.0)
    monkeypatch.setattr(agent_sessions, "_IDLE_TIMEOUT_S", 3600.0)

    lock_key = "agent-session-turn:lost-to-competitor"
    lock_holder = "holder-original"
    assert coordination().lease_acquire(lock_key, lock_holder, ttl_s=600)
    # The turn's exclusivity is taken away: released, then held by someone
    # else. `lease_renew` for the original holder now returns False.
    coordination().lease_release(lock_key, lock_holder)
    assert coordination().lease_acquire(lock_key, "competitor", ttl_s=600), (
        "the competitor must actually hold the lease before the stream renews"
    )

    class StallingSink:
        """Never produces a frame — only the renewal path can end this."""

        def __aiter__(self):
            return self

        async def __anext__(self):
            await asyncio.Event().wait()
            raise StopAsyncIteration

    class RecordingManager:
        def __init__(self):
            self.detached: list[str] = []

        async def detach_sink(self, session_id, sink) -> None:
            self.detached.append(session_id)

    manager = RecordingManager()

    async def _drive():
        chunks: list[bytes] = []
        gen = agent_sessions._event_stream(manager, "sess-lost", StallingSink(), lock_key, lock_holder)
        async for chunk in gen:
            chunks.append(chunk)
        return b"".join(chunks)

    body = asyncio.run(asyncio.wait_for(_drive(), timeout=10)).decode()

    assert "event: RUN_ERROR" in body
    assert '"code": "lease_lost"' in body
    assert manager.detached == ["sess-lost"]
    # The competitor's lease is untouched by the loser's teardown release.
    assert coordination().lease_owner(lock_key) == "competitor"
    coordination().lease_release(lock_key, "competitor")


def test_the_grace_clock_starts_at_acquisition_not_at_the_first_byte(monkeypatch):
    """Devin review round 8: the lease's TTL runs from `lease_acquire`, but the
    renewer used to anchor its grace clock to whenever it started — after
    `attach()` (a sandbox spawn) and the first message. With coordination
    unavailable throughout, the real lease could therefore expire, and a
    competitor be admitted, while this stream still believed it was inside its
    grace window.

    Staged, not waited out: the renewer is handed an `acquired_at` one full
    grace period in the past, which is exactly what a slow attach produces,
    and the FIRST unavailable renewal must then declare the loss."""
    import asyncio

    from app.api import agent_sessions

    monkeypatch.setattr(agent_sessions, "_TURN_LOCK_RENEW_S", 0.01)
    monkeypatch.setattr(agent_sessions, "_TURN_LOCK_RENEW_GRACE_S", 60.0)

    async def _always_unavailable(lock_key, lock_holder):
        return agent_sessions._RENEW_UNAVAILABLE

    monkeypatch.setattr(agent_sessions, "_renew_turn_lease", _always_unavailable)

    async def _run(anchor_age: float) -> bool:
        lost = asyncio.Event()
        acquired_at = asyncio.get_running_loop().time() - anchor_age
        task = asyncio.ensure_future(agent_sessions._renew_until_lost("k", "h", lost, acquired_at))
        try:
            await asyncio.wait_for(lost.wait(), timeout=2)
            return True
        except TimeoutError:
            return False
        finally:
            lost.set()
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    # Acquired a full grace period ago (a slow attach): the lease has lapsed,
    # so the first unavailable renewal must declare the loss.
    assert asyncio.run(_run(61.0)) is True

    # Acquired just now: the grace still has time to run, so an unavailable
    # backend is retried rather than treated as a loss.
    assert asyncio.run(_run(0.0)) is False


def test_the_renewer_starts_before_attach_so_a_slow_spawn_is_covered(env, monkeypatch):
    """The other half of the same finding: the route must start renewing at
    acquisition, not hand the job to the response body. A slow `attach` is
    time the lease is already spending."""
    import asyncio

    from app.api import agent_sessions

    renewed_during_attach: list[str] = []
    renewal: dict[str, asyncio.Event] = {}

    async def _recording_renew(lock_key, lock_holder):
        renewed_during_attach.append(lock_key)
        if "event" in renewal:
            renewal["event"].set()
        return agent_sessions._RENEW_OK

    monkeypatch.setattr(agent_sessions, "_renew_turn_lease", _recording_renew)
    monkeypatch.setattr(agent_sessions, "_TURN_LOCK_RENEW_S", 0.01)

    session_id = _create_session(env, monkeypatch)

    class _SlowAttachManager(FakeManager):
        async def attach(self, chat_id, sink):
            renewal["event"] = asyncio.Event()
            if not renewed_during_attach:
                await asyncio.wait_for(renewal["event"].wait(), timeout=5)
            return await super().attach(chat_id, sink)

    manager = _SlowAttachManager()
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200
    assert renewed_during_attach, "nothing renewed the lease while attach was still running"


def test_the_lease_is_renewed_while_a_slow_consumer_holds_the_stream(monkeypatch):
    """Devin review round 7: renewal used to ride the stream's tick loop, so a
    consumer that takes its time accepting a chunk suspended the generator at a
    `yield` and NOTHING renewed until it came back — past the TTL the lease
    lapses and a competitor is admitted onto the same session, caused by
    nothing worse than a slow reader.

    The consumer here parks inside the `async for` (transport backpressure,
    staged) and the test waits for a renewal to happen anyway. Synchronised on
    the renewal itself, never on a sleep long enough to "probably" work."""
    import asyncio

    from app.api import agent_sessions
    from app.coordination.factory import coordination

    monkeypatch.setattr(agent_sessions, "_SSE_HEARTBEAT_S", 0.01)
    monkeypatch.setattr(agent_sessions, "_TURN_LOCK_RENEW_S", 0.01)
    monkeypatch.setattr(agent_sessions, "_IDLE_TIMEOUT_S", 1000.0)

    renewals: list[str] = []
    real_renew = agent_sessions._renew_turn_lease
    renewed = asyncio.Event()

    async def _recording_renew(lock_key, lock_holder):
        result = await real_renew(lock_key, lock_holder)
        renewals.append(result)
        renewed.set()
        return result

    monkeypatch.setattr(agent_sessions, "_renew_turn_lease", _recording_renew)

    lock_key = "agent-session-turn:slow-consumer"
    lock_holder = "holder-slow"
    assert coordination().lease_acquire(lock_key, lock_holder, ttl_s=600)

    class OneFrameSink:
        def __aiter__(self):
            return self

        async def __anext__(self):
            await asyncio.sleep(0)
            return {"type": "token", "text": "x", "id": "f1"}

    class RecordingManager:
        def __init__(self):
            self.detached: list[str] = []

        async def detach_sink(self, session_id, sink) -> None:
            self.detached.append(session_id)

    manager = RecordingManager()

    async def _drive():
        gen = agent_sessions._event_stream(manager, "sess-slow", OneFrameSink(), lock_key, lock_holder)
        agen = gen.__aiter__()
        await agen.__anext__()  # the first chunk reaches the "client"
        # ...which now takes its time before asking for the next one. The
        # generator is suspended at its `yield` for this whole window.
        await asyncio.wait_for(renewed.wait(), timeout=5)
        await agen.aclose()

    asyncio.run(asyncio.wait_for(_drive(), timeout=10))

    assert renewals, "no renewal happened while the consumer held the stream"
    assert all(r == agent_sessions._RENEW_OK for r in renewals)
    assert coordination().lease_owner(lock_key) is None, "the lease must be released on the way out"


def _drive_lease_loss_stream(monkeypatch, manager, *, turn_id, lock_suffix):
    """Drive `_event_stream` to a CONFIRMED lease loss and return its body.

    The lease is handed to a competitor before the first renewal, so the real
    `_renew_turn_lease` observes `lease_renew -> False`. No sleeps: the state
    is arranged before the stream starts.
    """
    import asyncio

    from app.api import agent_sessions
    from app.coordination.factory import coordination

    monkeypatch.setattr(agent_sessions, "_SSE_HEARTBEAT_S", 0.01)
    monkeypatch.setattr(agent_sessions, "_TURN_LOCK_RENEW_S", 0.0)
    monkeypatch.setattr(agent_sessions, "_TURN_LOCK_RENEW_GRACE_S", 3600.0)
    monkeypatch.setattr(agent_sessions, "_IDLE_TIMEOUT_S", 3600.0)

    lock_key = f"agent-session-turn:{lock_suffix}"
    lock_holder = "holder-original"
    assert coordination().lease_acquire(lock_key, lock_holder, ttl_s=600)
    coordination().lease_release(lock_key, lock_holder)
    assert coordination().lease_acquire(lock_key, "competitor", ttl_s=600)

    class StallingSink:
        def __aiter__(self):
            return self

        async def __anext__(self):
            await asyncio.sleep(3600)
            raise StopAsyncIteration

    async def _drive():
        chunks: list[bytes] = []
        gen = agent_sessions._event_stream(manager, lock_suffix, StallingSink(), lock_key, lock_holder, turn_id)
        async for chunk in gen:
            chunks.append(chunk)
        return b"".join(chunks)

    try:
        return asyncio.run(asyncio.wait_for(_drive(), timeout=10)).decode()
    finally:
        coordination().lease_release(lock_key, "competitor")


class _LeaseLossManager:
    """Manager stand-in that records cancels and answers the turn-id check the
    way `ChatManager.cancel` does — under its own lock, not in the caller."""

    def __init__(self, current_turn: str | None):
        self._current_turn = current_turn
        self.detached: list[str] = []
        self.cancelled: list[str] = []
        self.refused: list[str] = []

    def current_turn_id(self, chat_id: str) -> str | None:
        return self._current_turn

    async def cancel(self, chat_id: str, *, expected_turn_id: str | None = None) -> str:
        from app.chat.manager import CANCEL_DELIVERED, CANCEL_TURN_CHANGED

        if expected_turn_id is not None and expected_turn_id != self._current_turn:
            self.refused.append(chat_id)
            return CANCEL_TURN_CHANGED
        self.cancelled.append(chat_id)
        return CANCEL_DELIVERED

    async def detach_sink(self, session_id, sink) -> None:
        self.detached.append(session_id)


def test_a_confirmed_lease_loss_cancels_the_runner_it_started(monkeypatch):
    """Devin review round 4: closing the stream alone left the original runner
    going while the new lease holder started a second turn on the same
    session. The loss now cancels the runner too — the turn id still matches,
    so the runner is provably still executing THIS stream's turn."""
    manager = _LeaseLossManager(current_turn="turn-1")
    body = _drive_lease_loss_stream(monkeypatch, manager, turn_id="turn-1", lock_suffix="sess-cancel-on-loss")

    assert '"code": "lease_lost"' in body
    assert manager.cancelled == ["sess-cancel-on-loss"], "the runner was left running after a confirmed loss"
    assert manager.detached == ["sess-cancel-on-loss"]


def test_a_confirmed_lease_loss_never_cancels_a_newer_holders_turn(monkeypatch):
    """The other half, and the reason the cancel is conditional: the runner is
    per SESSION. If it has already moved on to the new holder's turn, the loser
    of the lease must not kill it — that would trade one overlap bug for a
    worse one."""
    manager = _LeaseLossManager(current_turn="turn-2")  # the runner moved on
    body = _drive_lease_loss_stream(monkeypatch, manager, turn_id="turn-1", lock_suffix="sess-no-cross-cancel")

    assert '"code": "lease_lost"' in body
    assert manager.cancelled == [], "the loser of the lease cancelled someone else's turn"
    assert manager.refused == ["sess-no-cross-cancel"], (
        "the turn id must travel INTO the cancel, so the manager can check it under the runner's lock"
    )


def test_a_lease_loss_with_no_live_turn_id_cancels_nothing(monkeypatch):
    """No live session on this process (the runner is elsewhere, or gone):
    there is nothing here to prove ownership of, so nothing is cancelled."""
    manager = _LeaseLossManager(current_turn=None)
    body = _drive_lease_loss_stream(monkeypatch, manager, turn_id=None, lock_suffix="sess-no-turn-id")

    assert '"code": "lease_lost"' in body
    assert manager.cancelled == []


def test_a_renewal_blip_then_recovery_keeps_the_turn_alive(env, monkeypatch):
    """Review finding 3 (ruling): a failed renewal is retried every tick, and
    the turn is NOT ended as long as a subsequent renewal succeeds before the
    grace period (measured from the last successful renewal) elapses."""
    from app.api import agent_sessions

    calls = {"n": 0}
    real_renew = agent_sessions._renew_turn_lease

    async def _fail_once_then_succeed(lock_key, lock_holder):
        calls["n"] += 1
        if calls["n"] == 1:
            # An UNAVAILABLE backend — ownership unknown, which is the only
            # failure mode the grace period forgives.
            return agent_sessions._RENEW_UNAVAILABLE
        return await real_renew(lock_key, lock_holder)

    monkeypatch.setattr(agent_sessions, "_renew_turn_lease", _fail_once_then_succeed)
    monkeypatch.setattr(agent_sessions, "_TURN_LOCK_RENEW_S", 0.0)
    # Grace period generous relative to the tick cadence: one failed tick
    # must not exhaust it.
    monkeypatch.setattr(agent_sessions, "_TURN_LOCK_RENEW_GRACE_S", 10.0)
    monkeypatch.setattr(agent_sessions, "_SSE_HEARTBEAT_S", 0.02)
    monkeypatch.setattr(agent_sessions, "_IDLE_TIMEOUT_S", 0.3)

    session_id = _create_session(env, monkeypatch)
    manager = FakeManager(stall_after_ready=True)
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200
    assert calls["n"] >= 2, "the renewal was not retried after the first failure"
    assert '"code": "lease_lost"' not in r.text, "a single renewal blip ended the turn"
    # The stream still ends eventually (idle timeout here, since the fake
    # manager stalls after `ready`), proving the turn wasn't just hung.
    assert '"code": "idle_timeout"' in r.text


def test_renewal_failures_past_the_ttl_grace_end_the_turn(env, monkeypatch):
    """Review finding 3 (ruling): once an UNAVAILABLE backend persists long
    enough that the lease, measured from the last successful renewal, would
    actually have lapsed, the turn DOES end with `lease_lost` — the grace
    period is a bounded tolerance, not unconditional forgiveness."""
    from app.api import agent_sessions

    async def _always_unavailable(lock_key, lock_holder):
        return agent_sessions._RENEW_UNAVAILABLE

    monkeypatch.setattr(agent_sessions, "_renew_turn_lease", _always_unavailable)
    monkeypatch.setattr(agent_sessions, "_TURN_LOCK_RENEW_S", 0.02)
    monkeypatch.setattr(agent_sessions, "_TURN_LOCK_RENEW_GRACE_S", 0.05)
    monkeypatch.setattr(agent_sessions, "_SSE_HEARTBEAT_S", 0.02)
    monkeypatch.setattr(agent_sessions, "_IDLE_TIMEOUT_S", 30.0)

    session_id = _create_session(env, monkeypatch)
    manager = FakeManager(stall_after_ready=True)
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200
    assert '"code": "lease_lost"' in r.text


def test_a_continuously_streaming_turn_still_renews_every_tick(monkeypatch):
    """Review finding 1 (Critical): a turn with NO quiet tick at all — every
    heartbeat wait resolves early because a frame is already ready — must
    still renew, and that renewal must actually extend the lease past the
    original (shrunk) TTL. Drives `_event_stream` directly (no wholesale
    replacement of `_renew_turn_lease` — it is wrapped, not stubbed) so this
    exercises the real renewal call end to end."""
    import asyncio

    from app.api import agent_sessions
    from app.coordination.factory import coordination

    monkeypatch.setattr(agent_sessions, "_SSE_HEARTBEAT_S", 0.05)
    monkeypatch.setattr(agent_sessions, "_TURN_LOCK_RENEW_S", 0.005)
    monkeypatch.setattr(agent_sessions, "_TURN_LOCK_TTL_S", 0.2)
    monkeypatch.setattr(agent_sessions, "_TURN_LOCK_RENEW_GRACE_S", 0.2)
    monkeypatch.setattr(agent_sessions, "_IDLE_TIMEOUT_S", 1000.0)

    backend = coordination()
    clock = {"now": backend._now()}
    monkeypatch.setattr(backend, "_now", lambda: clock["now"])

    renewal_results: list[str] = []
    renewed = asyncio.Event()
    real_renew = agent_sessions._renew_turn_lease

    async def _recording_renew(lock_key, lock_holder):
        result = await real_renew(lock_key, lock_holder)
        renewal_results.append(result)
        renewed.set()
        return result

    monkeypatch.setattr(agent_sessions, "_renew_turn_lease", _recording_renew)

    lock_key = "agent-session-turn:continuous-stream"
    lock_holder = "holder-continuous"
    assert coordination().lease_acquire(lock_key, lock_holder, ttl_s=0.2)

    class ContinuousSink:
        """Never has a quiet tick: a frame is ready almost immediately every
        time, for far longer than the (monkeypatched, tiny) original TTL."""

        def __init__(self, n_frames: int):
            self.n_frames = n_frames
            self.i = 0

        def __aiter__(self):
            return self

        async def __anext__(self):
            if self.i >= self.n_frames:
                raise StopAsyncIteration
            self.i += 1
            await asyncio.wait_for(renewed.wait(), timeout=5)
            renewed.clear()
            clock["now"] += 0.15
            if self.i == self.n_frames:
                return {"type": "done", "id": f"f{self.i}"}
            return {"type": "token", "text": "x", "id": f"f{self.i}"}

    class RecordingManager:
        def __init__(self):
            self.detached: list[str] = []

        async def detach_sink(self, session_id, sink) -> None:
            self.detached.append(session_id)

    manager = RecordingManager()
    sink = ContinuousSink(n_frames=30)

    competitor_result: dict[str, bool] = {}

    async def _drive():
        gen = agent_sessions._event_stream(manager, "sess-continuous", sink, lock_key, lock_holder)
        n_events = 0
        async for _chunk in gen:
            n_events += 1
            if n_events == 20 and "acquired" not in competitor_result:
                competitor_result["acquired"] = coordination().lease_acquire(lock_key, "competitor", ttl_s=600)

    asyncio.run(_drive())

    assert renewal_results, "renewal was never attempted on a continuously streaming turn"
    assert any(r == agent_sessions._RENEW_OK for r in renewal_results), "no renewal attempt succeeded"
    assert competitor_result.get("acquired") is False, (
        "a competitor acquired the lease mid-stream even though renewal should have kept it "
        "held past the original TTL — the renewal check must run every tick, not only on a "
        "quiet (no-frame) tick"
    )
    assert manager.detached == ["sess-continuous"]
    assert coordination().lease_owner(lock_key) is None


def test_a_competing_post_during_an_in_flight_turn_is_409(env, monkeypatch):
    """The lock is held for the whole streamed turn, renewed or not."""
    session_id = _create_session(env, monkeypatch)
    _patch_manager(monkeypatch, FakeManager())

    from app.coordination.factory import coordination

    lock_key = f"agent-session-turn:{session_id}"
    assert coordination().lease_acquire(lock_key, "the-in-flight-turn", ttl_s=600)
    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi", "interactive": True},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 409 and r.json()["detail"]["code"] == "turn_in_flight"
    coordination().lease_release(lock_key, "the-in-flight-turn")


def test_renew_turn_lease_direct_branches(monkeypatch):
    """Review finding 6: the real `_renew_turn_lease` helper's own branches —
    never exercised by tests that stub it out wholesale."""
    import asyncio

    from app.api import agent_sessions
    from app.coordination.base import CoordinationUnavailable

    class _RaisingBackend:
        def lease_renew(self, name, holder_id, *, ttl_s):
            raise CoordinationUnavailable("simulated transport failure")

    class _DenyingBackend:
        def lease_renew(self, name, holder_id, *, ttl_s):
            return False

    class _GrantingBackend:
        def __init__(self):
            self.seen_ttl_s = None

        def lease_renew(self, name, holder_id, *, ttl_s):
            self.seen_ttl_s = ttl_s
            return True

    # The two failure modes must stay DISTINGUISHABLE: an unavailable backend
    # says nothing about ownership, a `False` return proves the lease is gone.
    monkeypatch.setattr(agent_sessions, "coordination", lambda: _RaisingBackend())
    assert asyncio.run(agent_sessions._renew_turn_lease("k", "h")) == agent_sessions._RENEW_UNAVAILABLE

    monkeypatch.setattr(agent_sessions, "coordination", lambda: _DenyingBackend())
    assert asyncio.run(agent_sessions._renew_turn_lease("k", "h")) == agent_sessions._RENEW_LOST

    granting = _GrantingBackend()
    monkeypatch.setattr(agent_sessions, "coordination", lambda: granting)
    assert asyncio.run(agent_sessions._renew_turn_lease("k", "h")) == agent_sessions._RENEW_OK
    assert granting.seen_ttl_s == agent_sessions._TURN_LOCK_TTL_S


def test_renew_turn_lease_lets_unexpected_exceptions_propagate(monkeypatch):
    """Review finding 2: only `CoordinationUnavailable` is fail-closed — a
    programming error (wrong signature, a broken backend refactor, ...) must
    not be silently turned into a client-visible `lease_lost`."""
    import asyncio

    from app.api import agent_sessions

    class _BrokenBackend:
        def lease_renew(self, name, holder_id, *, ttl_s):
            raise TypeError("simulated programming error")

    monkeypatch.setattr(agent_sessions, "coordination", lambda: _BrokenBackend())
    with pytest.raises(TypeError):
        asyncio.run(agent_sessions._renew_turn_lease("k", "h"))


def test_an_unexpected_renewal_exception_propagates_and_does_not_leak_the_pending_task(monkeypatch):
    """Findings 2 + 4 together: when `_renew_turn_lease` raises something
    other than `CoordinationUnavailable`, `_event_stream` must let it
    propagate (not swallow it into `lease_lost`) AND must still drain the
    pending `aiter.__anext__()` task on the way out — no leaked task, sink
    still detached, lease still released."""
    import asyncio

    from app.api import agent_sessions
    from app.coordination.factory import coordination

    # Heartbeat small so the first tick (and thus the renewal check) fires
    # promptly, even though the sink itself never resolves within the test.
    monkeypatch.setattr(agent_sessions, "_SSE_HEARTBEAT_S", 0.02)
    monkeypatch.setattr(agent_sessions, "_TURN_LOCK_RENEW_S", 0.0)  # renew on the very first tick
    monkeypatch.setattr(agent_sessions, "_IDLE_TIMEOUT_S", 1000.0)

    async def _broken_renew(lock_key, lock_holder):
        raise RuntimeError("simulated broken renewal")

    monkeypatch.setattr(agent_sessions, "_renew_turn_lease", _broken_renew)

    lock_key = "agent-session-turn:exception-test"
    lock_holder = "holder-exc"
    assert coordination().lease_acquire(lock_key, lock_holder, ttl_s=600)

    class HangingSink:
        def __init__(self):
            self.anext_cancelled = False

        def __aiter__(self):
            return self

        async def __anext__(self):
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.anext_cancelled = True
                raise
            raise StopAsyncIteration

    class RecordingManager:
        def __init__(self):
            self.detached: list[str] = []

        async def detach_sink(self, session_id, sink) -> None:
            self.detached.append(session_id)

    sink = HangingSink()
    manager = RecordingManager()

    async def _drive():
        gen = agent_sessions._event_stream(manager, "sess-exc", sink, lock_key, lock_holder)
        await gen.__anext__()

    with pytest.raises(RuntimeError, match="simulated broken renewal"):
        asyncio.run(_drive())

    assert sink.anext_cancelled, "the pending aiter.__anext__() task leaked past the propagated exception"
    assert manager.detached == ["sess-exc"]
    assert coordination().lease_owner(lock_key) is None


def test_client_disconnect_mid_tick_cancels_the_pending_frame_task_and_releases_the_lock(monkeypatch):
    """A client disconnect (Starlette cancelling the generator's task, here
    simulated by cancelling the task driving `_event_stream.__anext__()`)
    must not leak the ONE pending `aiter.__anext__()` task the tick loop
    carries across ticks — it is cancelled in the `finally`, and the sink is
    still detached and the turn lock still released."""
    import asyncio

    from app.api import agent_sessions
    from app.coordination.factory import coordination
    from tests._wait import wait_until

    # Heartbeat kept LONG (not the 0.02 s used elsewhere in this file) so no
    # `: keepalive` tick fires within the test's sleep window — a fired
    # keepalive would resolve `driver` with a comment chunk instead of
    # leaving it pending on the sink's own hung `__anext__()`, which is
    # exactly the task this test needs to catch leaking.
    monkeypatch.setattr(agent_sessions, "_SSE_HEARTBEAT_S", 1000.0)
    monkeypatch.setattr(agent_sessions, "_TURN_LOCK_RENEW_S", 1000.0)
    monkeypatch.setattr(agent_sessions, "_IDLE_TIMEOUT_S", 1000.0)

    lock_key = "agent-session-turn:disconnect-test"
    lock_holder = "holder-1"
    assert coordination().lease_acquire(lock_key, lock_holder, ttl_s=600)

    class HangingSink:
        """Never yields a frame — the sink's own `__anext__` task is the
        one `_event_stream` keeps pending across heartbeat ticks."""

        def __init__(self):
            self.anext_cancelled = False
            self.entered = asyncio.Event()

        def __aiter__(self):
            return self

        async def __anext__(self):
            self.entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.anext_cancelled = True
                raise
            raise StopAsyncIteration

    class RecordingManager:
        def __init__(self):
            self.detached: list[str] = []

        async def detach_sink(self, session_id, sink) -> None:
            self.detached.append(session_id)

    sink = HangingSink()
    manager = RecordingManager()

    async def _drive():
        gen = agent_sessions._event_stream(manager, "sess-disconnect", sink, lock_key, lock_holder)
        driver = asyncio.ensure_future(gen.__anext__())
        await asyncio.wait_for(sink.entered.wait(), timeout=5)
        assert not driver.done()
        driver.cancel()
        with pytest.raises(asyncio.CancelledError):
            await driver
        await asyncio.to_thread(
            wait_until,
            lambda: sink.anext_cancelled and manager.detached and coordination().lease_owner(lock_key) is None,
        )

    asyncio.run(_drive())

    assert sink.anext_cancelled, "the pending aiter.__anext__() task leaked past the client disconnect"
    assert manager.detached == ["sess-disconnect"]
    assert coordination().lease_owner(lock_key) is None


def test_cancellation_during_the_lease_release_itself_still_releases_the_lease(monkeypatch):
    """Final review Minor 13: the `finally` block's lease release is wrapped
    in `asyncio.shield`, since a bare `await` there is a theoretical risk if
    this `finally` is ever reached inside an already-cancelled context —
    `CancelledError` raised before the release call runs would leave the
    session locked for the lease's full TTL. `asyncio.to_thread` submits its
    executor job synchronously (before its own first suspension point), so
    in practice cancelling the awaiting task does not stop the release
    either way — this test does not discriminate the fix from its absence,
    it pins the intended behavior (release always completes, and a
    `CancelledError` raised while awaiting it does not propagate out of
    `_event_stream`) so a future change to this shape cannot regress it
    silently."""
    import asyncio

    from app.api import agent_sessions
    from app.coordination.factory import coordination

    monkeypatch.setattr(agent_sessions, "_SSE_HEARTBEAT_S", 1000.0)
    monkeypatch.setattr(agent_sessions, "_TURN_LOCK_RENEW_S", 1000.0)
    monkeypatch.setattr(agent_sessions, "_IDLE_TIMEOUT_S", 1000.0)

    lock_key = "agent-session-turn:shield-test"
    lock_holder = "holder-1"
    assert coordination().lease_acquire(lock_key, lock_holder, ttl_s=600)

    import threading

    release_started = asyncio.Event()
    release_finished = asyncio.Event()
    may_finish = threading.Event()
    real_release = coordination().lease_release
    main_loop: asyncio.AbstractEventLoop | None = None

    def slow_release(key, holder):
        # Runs inside `asyncio.to_thread`, i.e. a real worker thread — using
        # asyncio primitives from here requires the loop (captured from
        # inside `_drive` below, once it is actually running) to schedule
        # the set() call thread-safely.
        assert main_loop is not None
        main_loop.call_soon_threadsafe(release_started.set)
        assert may_finish.wait(5)
        real_release(key, holder)
        main_loop.call_soon_threadsafe(release_finished.set)

    monkeypatch.setattr(coordination(), "lease_release", slow_release)

    class ImmediateEOFSink:
        def __aiter__(self):
            return self

        async def __anext__(self):
            raise StopAsyncIteration

    class NoopManager:
        async def detach_sink(self, session_id, sink) -> None:
            return None

    async def _drive():
        nonlocal main_loop
        main_loop = asyncio.get_running_loop()
        gen = agent_sessions._event_stream(NoopManager(), "sess-shield", ImmediateEOFSink(), lock_key, lock_holder)
        driver = asyncio.ensure_future(gen.__anext__())
        # Wait for the release to actually START inside the shielded
        # to_thread call, then cancel the awaiting task at exactly that
        # moment — the scenario the shield exists for.
        await asyncio.wait_for(release_started.wait(), timeout=2.0)
        driver.cancel()
        with pytest.raises((asyncio.CancelledError, StopAsyncIteration, StopIteration)):
            await driver
        may_finish.set()
        # The release, once started, must complete despite the cancellation.
        await asyncio.wait_for(release_finished.wait(), timeout=2.0)

    asyncio.run(_drive())

    assert coordination().lease_owner(lock_key) is None, "cancellation during release must not skip it"


def test_the_stream_emits_keepalive_comments_while_waiting(env, monkeypatch):
    """A 320 s CLI read timeout and any proxy in between need bytes on the
    wire. A comment line is transport liveness only — it is NEVER runner
    progress, so it does not reset the idle allowance (spec Decision 7)."""
    from app.api import agent_sessions

    monkeypatch.setattr(agent_sessions, "_SSE_HEARTBEAT_S", 0.02)
    monkeypatch.setattr(agent_sessions, "_IDLE_TIMEOUT_S", 0.3)

    session_id = _create_session(env, monkeypatch)
    _patch_manager(monkeypatch, FakeManager(stall_after_ready=True))

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200
    assert r.text.count(": keepalive") >= 2
    # Heartbeats did NOT keep the stalled turn alive forever.
    assert '"code": "idle_timeout"' in r.text


def test_the_cli_sse_parser_ignores_keepalive_comments(env, monkeypatch):
    """The comment must be invisible to `cli/client.py::api_post_sse`, which
    only folds `data:` lines into a record and dispatches on the blank line."""
    import httpx

    import cli.client as client_mod

    body = b': keepalive\n\nid: s1:1\nevent: RUN_STARTED\ndata: {"type": "RUN_STARTED"}\n\n: keepalive\n\n'

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    monkeypatch.setattr(
        client_mod,
        "get_client",
        lambda timeout=30.0: httpx.Client(transport=httpx.MockTransport(handler), base_url="http://test"),
    )
    events = list(client_mod.api_post_sse("/x", json={}, with_ids=True))
    assert events == [{"id": "s1:1", "event": {"type": "RUN_STARTED"}}]


def test_a_pending_card_stretches_the_idle_allowance(env, monkeypatch):
    """A card's own `timeout_seconds` can exceed the idle window, and a turn
    waiting on a human is not a wedged turn. The allowance becomes the LATEST
    pending deadline and is never shortened below `_IDLE_TIMEOUT_S` — two
    overlapping cards keep the later one's deadline (spec Decision 7)."""
    from app.api import agent_sessions

    now = 1000.0
    deadlines: dict[str, float] = {}
    for event in (
        {"type": "APPROVAL_REQUEST", "request_id": "a1", "timeout_seconds": 120},
        {"type": "QUESTION_REQUEST", "request_id": "q1", "timeout_seconds": 600},
    ):
        agent_sessions._track_pending_request(deadlines, event, now)
    assert set(deadlines) == {"a1", "q1"}
    # 600 + 30 grace, measured from `now`.
    assert agent_sessions._idle_allowance(deadlines, now) == pytest.approx(630.0)

    # Retiring the long one falls back to the short one — still above the
    # default floor only if it exceeds it, which 150 s does not.
    agent_sessions._track_pending_request(deadlines, {"type": "QUESTION_RESOLVED", "request_id": "q1"}, now)
    assert agent_sessions._idle_allowance(deadlines, now) == agent_sessions._IDLE_TIMEOUT_S

    agent_sessions._track_pending_request(deadlines, {"type": "APPROVAL_RESOLVED", "request_id": "a1"}, now)
    assert deadlines == {}
    assert agent_sessions._idle_allowance(deadlines, now) == agent_sessions._IDLE_TIMEOUT_S


def test_the_allowance_is_never_shortened_below_the_default(env, monkeypatch):
    from app.api import agent_sessions

    deadlines = {"a1": 1000.0}  # already in the past relative to `now`
    assert agent_sessions._idle_allowance(deadlines, 5000.0) == agent_sessions._IDLE_TIMEOUT_S


def test_a_card_with_no_timeout_seconds_uses_the_default_window(env, monkeypatch):
    from app.api import agent_sessions

    deadlines: dict[str, float] = {}
    agent_sessions._track_pending_request(deadlines, {"type": "APPROVAL_REQUEST", "request_id": "a1"}, 0.0)
    assert deadlines["a1"] == pytest.approx(agent_sessions._IDLE_TIMEOUT_S + agent_sessions._HITL_GRACE_S)


def test_track_pending_request_ignores_malformed_request_ids(env, monkeypatch):
    """The `request_id` guard (review finding 2) must swallow every shape a
    hand-built or future caller's frame could carry without raising and
    without recording a deadline — a missing key, `None`, an empty string,
    and a non-string all fall through the same early return."""
    from app.api import agent_sessions

    deadlines: dict[str, float] = {}
    for bad_request_id in (None, "", 123, 1.5, [], {}):
        agent_sessions._track_pending_request(
            deadlines,
            {"type": "APPROVAL_REQUEST", "request_id": bad_request_id, "timeout_seconds": 10},
            0.0,
        )
    # Key entirely absent, and a RESOLVED event with the same bad shapes.
    agent_sessions._track_pending_request(deadlines, {"type": "APPROVAL_REQUEST"}, 0.0)
    for bad_request_id in (None, "", 123):
        agent_sessions._track_pending_request(
            deadlines, {"type": "APPROVAL_RESOLVED", "request_id": bad_request_id}, 0.0
        )
    assert deadlines == {}


def test_track_pending_request_falls_back_on_non_numeric_or_bool_timeout(env, monkeypatch):
    """`timeout_seconds` of a string, `None`, or a `bool` (a `bool` IS an
    `int` in Python — the explicit `isinstance(..., bool)` exclusion in
    `_track_pending_request` is what review finding 2 flags as untested)
    must all fall back to the default idle window, never raise, and never
    be silently treated as "no timeout at all"."""
    from app.api import agent_sessions

    for bad_timeout in ("600", None, True, False, [], {}):
        deadlines: dict[str, float] = {}
        agent_sessions._track_pending_request(
            deadlines,
            {"type": "QUESTION_REQUEST", "request_id": "a1", "timeout_seconds": bad_timeout},
            0.0,
        )
        assert deadlines["a1"] == pytest.approx(agent_sessions._IDLE_TIMEOUT_S + agent_sessions._HITL_GRACE_S), (
            f"timeout_seconds={bad_timeout!r} should fall back to the default window, not raise or go unbounded"
        )


def test_track_pending_request_honors_a_genuine_zero_timeout(env, monkeypatch):
    """A numeric `0` is a legitimate (if aggressive) timeout, not an absent
    one — a truthiness check in place of the `isinstance` type check would
    wrongly treat it as missing and substitute the default window instead."""
    from app.api import agent_sessions

    deadlines: dict[str, float] = {}
    agent_sessions._track_pending_request(
        deadlines, {"type": "APPROVAL_REQUEST", "request_id": "a1", "timeout_seconds": 0}, 0.0
    )
    assert deadlines["a1"] == pytest.approx(agent_sessions._HITL_GRACE_S)


def test_a_pending_card_s_deadline_bounds_when_idle_timeout_actually_fires(monkeypatch):
    """Critical regression guard (review finding 1): `_idle_allowance` and
    the two call sites that consume it must share ONE reference point. The
    bug fixed here anchored the allowance to `now` while comparing elapsed
    time from `last_frame_at`, which made the idle check fire at the
    MIDPOINT between the card's frame and its real deadline instead of at
    the deadline itself.

    With `_IDLE_TIMEOUT_S=0.05`, `_HITL_GRACE_S=0.05` and a card
    `timeout_seconds=0.6`, the true deadline is 0.65 s after the card frame;
    the midpoint bug would fire at ~0.325 s. Assert the stream is still open
    well past the midpoint and closes close to the true deadline."""
    import asyncio

    from app.api import agent_sessions
    from app.coordination.factory import coordination

    monkeypatch.setattr(agent_sessions, "_SSE_HEARTBEAT_S", 0.02)
    monkeypatch.setattr(agent_sessions, "_IDLE_TIMEOUT_S", 0.05)
    monkeypatch.setattr(agent_sessions, "_HITL_GRACE_S", 0.05)
    monkeypatch.setattr(agent_sessions, "_TURN_LOCK_RENEW_S", 1000.0)

    lock_key = "agent-session-turn:timing-test"
    lock_holder = "holder-timing"
    assert coordination().lease_acquire(lock_key, lock_holder, ttl_s=600)

    class _CardThenHang:
        """Yields `ready` then one `approval_request` (timeout_seconds=0.6),
        then hangs forever — the sink's own `__anext__` becomes the pending
        task the tick loop carries across heartbeats while nothing resolves
        the card."""

        def __init__(self):
            self._step = 0

        def __aiter__(self):
            return self

        async def __anext__(self):
            self._step += 1
            if self._step == 1:
                return {"type": "ready", "id": "s1:1", "seq": 1}
            if self._step == 2:
                return {
                    "type": "approval_request",
                    "request_id": "appr-1",
                    "tool": "Bash",
                    "command": "ls",
                    "reason": "r",
                    "timeout_seconds": 0.6,
                    "id": "s1:2",
                    "seq": 2,
                }
            await asyncio.Event().wait()
            raise StopAsyncIteration

    class RecordingManager:
        def __init__(self):
            self.detached: list[str] = []

        async def detach_sink(self, session_id, sink) -> None:
            self.detached.append(session_id)

    sink = _CardThenHang()
    manager = RecordingManager()

    async def _drive():
        loop = asyncio.get_running_loop()
        gen = agent_sessions._event_stream(manager, "sess-timing", sink, lock_key, lock_holder)
        start = loop.time()
        card_frame_at = None
        idle_timeout_at = None
        async for chunk in gen:
            now = loop.time()
            if b"APPROVAL_REQUEST" in chunk:
                card_frame_at = now
            if b"idle_timeout" in chunk:
                idle_timeout_at = now
                break
            # Safety valve: a regression that never times out must not hang
            # the test suite.
            if now - start > 2.0:
                break
        return card_frame_at, idle_timeout_at

    card_frame_at, idle_timeout_at = asyncio.run(_drive())

    assert card_frame_at is not None, "the approval_request frame was never observed"
    assert idle_timeout_at is not None, "the stream never emitted idle_timeout"
    elapsed = idle_timeout_at - card_frame_at
    assert elapsed > 0.45, (
        f"idle_timeout fired too early (at {elapsed:.3f}s after the card) — looks like the midpoint bug"
    )
    assert elapsed < 0.95, f"idle_timeout fired too late (at {elapsed:.3f}s after the card)"

    assert manager.detached == ["sess-timing"]
    assert coordination().lease_owner(lock_key) is None


def test_a_stalled_turn_with_a_pending_card_still_times_out_eventually(env, monkeypatch):
    """Bounded lateness, not unbounded patience: `timeout_seconds + 30`."""
    from app.api import agent_sessions

    monkeypatch.setattr(agent_sessions, "_SSE_HEARTBEAT_S", 0.02)
    monkeypatch.setattr(agent_sessions, "_IDLE_TIMEOUT_S", 0.05)
    monkeypatch.setattr(agent_sessions, "_HITL_GRACE_S", 0.05)

    class _CardThenSilence(FakeManager):
        async def attach(self, chat_id, sink, is_primary: bool = True) -> None:
            self.attached.append(chat_id)
            await sink.send_json({"type": "ready", "id": f"{chat_id}:1", "seq": 1})
            await sink.send_json(
                {
                    "type": "approval_request",
                    "request_id": "appr-1",
                    "tool": "Bash",
                    "command": "ls",
                    "reason": "r",
                    "timeout_seconds": 0.2,
                    "id": f"{chat_id}:2",
                    "seq": 2,
                }
            )

    session_id = _create_session(env, monkeypatch)
    manager = _CardThenSilence()
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi", "interactive": True},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200
    assert "event: APPROVAL_REQUEST" in r.text
    assert '"code": "idle_timeout"' in r.text
    assert manager.detached == [session_id]


def test_an_engine_resolved_card_retracts_the_allowance_end_to_end(env, monkeypatch):
    """The interesting retraction case (review finding 6) is the gate/engine
    resolving the card itself and the resulting `approval_resolved` frame
    traveling manager -> sink -> stream -> mapper before the stream's own
    idle window has run out — not just the pure `_track_pending_request`
    helper on a hand-built dict. Give the card a long `timeout_seconds` (one
    that would keep the allowance stretched well past this test's budget if
    retraction did not happen) and resolve it, then assert the turn times
    out on the SHORT default window rather than the long stretched one."""
    from app.api import agent_sessions

    monkeypatch.setattr(agent_sessions, "_SSE_HEARTBEAT_S", 0.02)
    monkeypatch.setattr(agent_sessions, "_IDLE_TIMEOUT_S", 0.1)
    monkeypatch.setattr(agent_sessions, "_HITL_GRACE_S", 0.05)

    class _CardThenResolvedThenSilence(FakeManager):
        async def attach(self, chat_id, sink, is_primary: bool = True) -> None:
            self.attached.append(chat_id)
            await sink.send_json({"type": "ready", "id": f"{chat_id}:1", "seq": 1})
            await sink.send_json(
                {
                    "type": "approval_request",
                    "request_id": "appr-1",
                    "tool": "Bash",
                    "command": "ls",
                    "reason": "r",
                    # Long enough that the STRETCHED allowance (60 + 0.05)
                    # would never fire within this test's runtime — only
                    # retraction back to `_IDLE_TIMEOUT_S` (0.1 s) explains
                    # an idle_timeout appearing quickly.
                    "timeout_seconds": 60,
                    "id": f"{chat_id}:2",
                    "seq": 2,
                }
            )
            await sink.send_json(
                {
                    "type": "approval_resolved",
                    "request_id": "appr-1",
                    "decision": "approved",
                    "id": f"{chat_id}:3",
                    "seq": 3,
                }
            )

    session_id = _create_session(env, monkeypatch)
    manager = _CardThenResolvedThenSilence()
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi", "interactive": True},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200
    assert "event: APPROVAL_REQUEST" in r.text
    assert "event: APPROVAL_RESOLVED" in r.text
    assert '"code": "idle_timeout"' in r.text
    assert manager.detached == [session_id]


def test_the_sink_async_generator_is_closed_on_teardown(monkeypatch):
    """`_event_stream` must `aclose()` the sink's own `__aiter__()` generator
    on every exit path rather than leaving it suspended at its last `yield`
    for GC/asyncgen-finalizer hooks to clean up eventually (Task 6 re-review
    finding 4).

    The generator here has an UNCONSUMED frame still queued after the
    terminal one, so when the loop breaks on `RUN_FINISHED` the generator is
    genuinely SUSPENDED (paused mid-body, not yet exhausted) — the real
    regression class (review finding 3): a one-frame generator is already
    exhausted by the time `StopAsyncIteration` ends the loop, at which point
    `aclose()` is a no-op and a test built on it cannot tell a real close
    from a removed call. Asserting through the generator's own `finally`
    (rather than a wrapper's call-count) proves the REAL object was closed:
    `finally` runs only if something drives `GeneratorExit` into the
    suspended generator, which is exactly what `aclose()` does.

    Verified this catches the regression it targets: commenting out
    `await aiter.aclose()` in `_event_stream` makes this test fail (the
    generator is left suspended and `closed_marker` never gets appended)."""
    import asyncio

    from app.api import agent_sessions
    from app.coordination.factory import coordination

    lock_key = "agent-session-turn:aclose-test"
    lock_holder = "holder-1"
    assert coordination().lease_acquire(lock_key, lock_holder, ttl_s=600)

    closed_marker: list[bool] = []

    async def _frames():
        try:
            yield {"type": "ready", "id": "s1:1", "seq": 1}
            yield {"type": "done", "id": "s1:2", "seq": 2}
            # Unreachable in this test: `_event_stream` breaks on the
            # terminal RUN_FINISHED frame above without requesting this one,
            # so the generator is left suspended at the PREVIOUS yield —
            # never exhausted by iteration alone.
            yield {"type": "token", "text": "unreachable", "id": "s1:3", "seq": 3}
        finally:
            closed_marker.append(True)

    class Sink:
        def __aiter__(self):
            return _frames()

    class RecordingManager:
        def __init__(self):
            self.detached: list[str] = []

        async def detach_sink(self, session_id, sink) -> None:
            self.detached.append(session_id)

    manager = RecordingManager()

    async def _drive():
        events = []
        async for chunk in agent_sessions._event_stream(manager, "sess-aclose", Sink(), lock_key, lock_holder):
            events.append(chunk)
        # Assert HERE, still inside the coroutine `asyncio.run` is driving —
        # NOT after `asyncio.run` returns. `asyncio.run` itself calls
        # `loop.shutdown_asyncgens()` during its own teardown, which would
        # close any still-suspended async generator anyway and make a
        # missing `_event_stream` `aclose()` call invisible to an assertion
        # made after `asyncio.run(...)` returns — exactly the false-pass this
        # test must not have (confirmed by temporarily removing the
        # `aclose()` call in `_event_stream`: asserting post-`asyncio.run`
        # stayed green, asserting here — before that fallback runs — failed).
        assert closed_marker == [True], "the sink's async generator must be closed (aclose()'d) on teardown"
        return events

    events = asyncio.run(_drive())

    assert any(b"RUN_STARTED" in e for e in events)
    assert any(b"RUN_FINISHED" in e for e in events)
    assert manager.detached == ["sess-aclose"]
    assert coordination().lease_owner(lock_key) is None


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
    monkeypatch.setattr(agent_memory, "memory_notes_repo", lambda: _TripwireMemories())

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


# ---------------------------------------------------------------------------
# artifact-companion sessions are web-only: the agent-session API never drives one
# ---------------------------------------------------------------------------


#: The artifact-bound rows these refusals cover (#2983): a companion, and an
#: `artifact-discuss` conversation bound to the artifact's chat settings.
_ARTIFACT_BOUND_ROWS = [
    pytest.param(
        "artifact-companion",
        {"artifact_id": "shr_1", "version": 1, "agent_id": None, "pin_fingerprint": None},
        id="companion",
    ),
    pytest.param(
        "artifact-discuss",
        {"kind": "artifact_chat", "artifact_id": "shr_1", "agent_id": None, "pin_fingerprint": None},
        id="bound_discuss",
    ),
]


def _mark_companion(
    monkeypatch,
    session_id: str,
    profile: str = "artifact-companion",
    context: dict | None = None,
) -> None:
    """Overlay the PG-only companion columns on the DuckDB harness's row."""
    if context is None:
        context = {"artifact_id": "shr_1", "version": 1, "agent_id": None, "pin_fingerprint": None}
    import dataclasses

    from app.api import agent_sessions

    real_repo = agent_sessions.chat_session_repo

    class _Overlay:
        def get_session(self, sid):
            row = real_repo().get_session(sid)
            if row is not None and sid == session_id:
                return dataclasses.replace(
                    row,
                    profile=profile,
                    profile_subject_id="shr_1",
                    profile_context=context,
                )
            return row

        def __getattr__(self, name):
            return getattr(real_repo(), name)

    monkeypatch.setattr(agent_sessions, "chat_session_repo", lambda: _Overlay())


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("post", "/messages", {"input": "hello"}),
        ("post", "/approvals/appr-1", {"decision": "allow"}),
        ("post", "/questions/q-1", {"answers": {"k": "v"}}),
    ],
)
@pytest.mark.parametrize(("profile", "context"), _ARTIFACT_BOUND_ROWS)
def test_a_companion_session_cannot_be_driven_by_the_agent_session_api(
    env, monkeypatch, method, path, body, profile, context
):
    """Ask Agnes phase 2 (B4): a companion exists on the interactive web
    surface only. Driving it by PAT/token through the agent-session API
    would let a turn (or an affirmative continuation) bypass the companion's
    human-in-the-loop posture — refused with the route's own non-leak 404."""
    session_id = _create_session(env, monkeypatch)
    manager = FakeManager()
    _patch_manager(monkeypatch, manager)
    _mark_companion(monkeypatch, session_id, profile, context)

    r = getattr(env["client"], method)(
        f"/api/v1/sessions/{session_id}{path}", json=body, headers=_auth(env["owner_token"])
    )
    assert r.status_code == 404, r.text
    assert r.json()["detail"]["code"] == "session_not_found"
    assert manager.attached == [] and manager.sent_messages == []
