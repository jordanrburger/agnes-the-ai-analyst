"""`POST /api/v1/sessions/{id}/memories` — the "remember" tool (V1c Task 4).

Covers write-mode branching (off/propose/auto), the size/rate/pending
guards, and the C2 binding correction: a broker-minted `chat_session_id`
claim must match the path `{id}` or the request is `403 session_mismatch`
— regardless of whether the two sessions share the same owner. Also covers
`app.chat.agent_profile._context_skill` advertising the remember tool only
when `memory_write_mode != "off"`.

Session rows are real (`chat_session_repo()`), same posture as
`tests/test_agent_sessions_api.py` — `require_session_principal` exercises
its actual DB-backed ownership check, not a mock. This endpoint never
touches the chat manager, so no `FakeManager` is needed here.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _chat_claim_token(chat_session_id: str) -> str:
    """Mint the token through the broker's real `_mint_identity_jwt` (solo
    path), not a hand-rolled shape — this is what
    `app.auth.dependencies._stash_chat_session_id_from_token` parks on
    `request.state.chat_session_id` — the in-sandbox-agent call shape.
    Exercising the actual mint function (rather than reconstructing its
    claim shape by hand) means a refactor that silently drops
    `chat_session_id` from the solo mint fails THIS test, not just the
    broker's own narrower assertion (M1)."""
    from app.api.broker import _mint_identity_jwt

    return _mint_identity_jwt(chat_session_id)


@pytest.fixture
def env(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")

    from app.chat.types import Surface
    from src.db import SYSTEM_EVERYONE_GROUP, get_system_db
    from src.repositories import (
        agents_repo,
        chat_session_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
    )
    from src.repositories.users import UserRepository

    conn = get_system_db()
    UserRepository(conn).create(id="owner1", email="owner@test.com", name="Owner")
    UserRepository(conn).create(id="other1", email="other@test.com", name="Other")
    conn.close()

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    user_group_members_repo().add_member("owner1", everyone["id"], source="system_seed")
    user_group_members_repo().add_member("other1", everyone["id"], source="system_seed")
    resource_grants_repo().create(everyone["id"], "chat", "chat")

    def _make_agent(slug: str, mode: str) -> str:
        agent_id = str(uuid.uuid4())
        agents_repo().create(
            id=agent_id,
            owner_user_id="owner1",
            name=slug,
            slug=slug,
            memory_write_mode=mode,
        )
        return agent_id

    off_agent = _make_agent("off-agent", "off")
    propose_agent = _make_agent("propose-agent", "propose")
    auto_agent = _make_agent("auto-agent", "auto")

    def _make_session(agent_id: str, user_email: str = "owner@test.com") -> str:
        session = chat_session_repo().create_session(user_email=user_email, surface=Surface.API, agent_id=agent_id)
        return session.id

    off_session = _make_session(off_agent)
    propose_session = _make_session(propose_agent)
    auto_session = _make_session(auto_agent)

    client = TestClient(shared_app)
    return {
        "client": client,
        "owner_token": create_access_token("owner1", "owner@test.com"),
        "other_token": create_access_token("other1", "other@test.com"),
        "off_agent": off_agent,
        "propose_agent": propose_agent,
        "auto_agent": auto_agent,
        "off_session": off_session,
        "propose_session": propose_session,
        "auto_session": auto_session,
        "make_agent": _make_agent,
        "make_session": _make_session,
    }


# ---------------------------------------------------------------------------
# memory_write_mode branching
# ---------------------------------------------------------------------------


def test_off_mode_returns_403(env):
    r = env["client"].post(
        f"/api/v1/sessions/{env['off_session']}/memories",
        json={"content": "note"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "memory_writes_disabled"

    from src.repositories import agent_memories_repo

    assert agent_memories_repo().list_for_agent(env["off_agent"]) == []


def test_propose_mode_returns_201_pending_and_not_active(env):
    r = env["client"].post(
        f"/api/v1/sessions/{env['propose_session']}/memories",
        json={"content": "remember this"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "pending"
    assert body["id"]

    from src.repositories import agent_memories_repo

    repo = agent_memories_repo()
    pending = repo.list_for_agent(env["propose_agent"], status="pending")
    assert len(pending) == 1
    assert pending[0]["id"] == body["id"]
    assert pending[0]["content"] == "remember this"
    assert pending[0]["activated_at"] is None

    assert repo.list_active(env["propose_agent"]) == []


def test_auto_mode_returns_201_active_and_in_list_active(env):
    r = env["client"].post(
        f"/api/v1/sessions/{env['auto_session']}/memories",
        json={"content": "remember this too"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "active"
    assert body["id"]

    from src.repositories import agent_memories_repo

    repo = agent_memories_repo()
    active = repo.list_active(env["auto_agent"])
    assert len(active) == 1
    assert active[0]["id"] == body["id"]
    assert active[0]["activated_at"] is not None


# ---------------------------------------------------------------------------
# Guards (all modes)
# ---------------------------------------------------------------------------


def test_empty_content_returns_422(env):
    r = env["client"].post(
        f"/api/v1/sessions/{env['auto_session']}/memories",
        json={"content": "   "},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 422


def test_oversize_content_returns_413(env):
    # `request.app.state.chat_config` is what the endpoint reads its limits
    # from (`app.api.agent_memory._chat_config`), falling back to
    # `ChatConfig()` defaults when unset — CHAT-INIT only populates it on a
    # real app *startup* (lifespan), which a bare `TestClient(create_app())`
    # (no `with` block) never triggers, same as the other chat-config tests
    # (e.g. `tests/test_chat_readiness.py`) set it explicitly.
    from app.chat.config import ChatConfig

    env["client"].app.state.chat_config = ChatConfig(agent_memory_max_chars=10)

    r = env["client"].post(
        f"/api/v1/sessions/{env['auto_session']}/memories",
        json={"content": "this content is definitely over ten characters"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 413
    assert r.json()["detail"]["code"] == "memory_too_large"


def test_over_hourly_rate_limit_returns_429(env):
    from app.chat.config import ChatConfig

    env["client"].app.state.chat_config = ChatConfig(agent_memory_writes_per_hour=2)

    for _ in range(2):
        r = env["client"].post(
            f"/api/v1/sessions/{env['auto_session']}/memories",
            json={"content": "note"},
            headers=_auth(env["owner_token"]),
        )
        assert r.status_code == 201

    r = env["client"].post(
        f"/api/v1/sessions/{env['auto_session']}/memories",
        json={"content": "one too many"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 429
    assert r.json()["detail"]["code"] == "memory_rate_limited"


def test_over_pending_cap_returns_429(env):
    from app.chat.config import ChatConfig

    env["client"].app.state.chat_config = ChatConfig(agent_memory_max_pending=2)
    # Rate limit default (20/hr) is well above the pending cap (2) here, so
    # the pending-cap guard is the one that trips.

    for _ in range(2):
        r = env["client"].post(
            f"/api/v1/sessions/{env['propose_session']}/memories",
            json={"content": "note"},
            headers=_auth(env["owner_token"]),
        )
        assert r.status_code == 201
        assert r.json()["status"] == "pending"

    r = env["client"].post(
        f"/api/v1/sessions/{env['propose_session']}/memories",
        json={"content": "one too many"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 429
    assert r.json()["detail"]["code"] == "memory_pending_full"


# ---------------------------------------------------------------------------
# C2: bind the write to the CALLING session, never the path {id}
# ---------------------------------------------------------------------------


def test_c2_broker_claim_for_different_agent_same_owner_returns_403_and_leaves_target_unchanged(env):
    """Agent A (auto) and agent B (off) both belong to owner1. A broker-
    minted token identifies the CALLING session as A's session
    (`chat_session_id=auto_session`), but the request path targets B's
    session. `require_session_principal` alone would authorize this (same
    owner) — the C2 check must still reject it, and B's notebook must stay
    untouched."""
    token = _chat_claim_token(env["auto_session"])

    r = env["client"].post(
        f"/api/v1/sessions/{env['off_session']}/memories",
        json={"content": "poison B's notebook"},
        headers=_auth(token),
    )
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "session_mismatch"

    from src.repositories import agent_memories_repo

    assert agent_memories_repo().list_for_agent(env["off_agent"]) == []
    # A's own notebook is untouched too — the call never targeted it either.
    assert agent_memories_repo().list_for_agent(env["auto_agent"]) == []


def test_c2_matching_broker_claim_succeeds(env):
    """Sanity counterpart: when the claim DOES match the path id, the call
    proceeds normally (uses the calling/path agent's own memory_write_mode)."""
    token = _chat_claim_token(env["auto_session"])

    r = env["client"].post(
        f"/api/v1/sessions/{env['auto_session']}/memories",
        json={"content": "legit note"},
        headers=_auth(token),
    )
    assert r.status_code == 201
    assert r.json()["status"] == "active"


def test_c2_no_claim_direct_owner_call_uses_path_session_normally(env):
    """No broker claim (plain interactive token) — the path id IS the
    calling session, already ownership-verified by require_session_principal;
    the C2 check must not interfere."""
    r = env["client"].post(
        f"/api/v1/sessions/{env['propose_session']}/memories",
        json={"content": "note via owner token"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 201
    assert r.json()["status"] == "pending"


def test_cross_owner_direct_call_returns_404(env):
    """Baseline: an entirely different owner gets 404 (require_session_principal's
    own ownership check), before C2 even needs to run."""
    r = env["client"].post(
        f"/api/v1/sessions/{env['auto_session']}/memories",
        json={"content": "not yours"},
        headers=_auth(env["other_token"]),
    )
    assert r.status_code == 404


def test_unknown_session_returns_404(env):
    r = env["client"].post(
        "/api/v1/sessions/does-not-exist/memories",
        json={"content": "note"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# L5: audit trail — success and deny paths, especially the C2 prompt-
# injection signal (session_mismatch)
# ---------------------------------------------------------------------------


def _audit_params(row: dict) -> dict:
    """`audit_repo().query()` returns `params` as the raw stored JSON
    string, not a parsed dict (only some other repo methods parse it) —
    decode it here so tests can assert on the structured fields."""
    import json

    v = row.get("params")
    return json.loads(v) if isinstance(v, str) else (v or {})


def test_c2_mismatch_denial_is_audited(env):
    """The session_mismatch deny is a prompt-injection signal — it must
    leave a durable audit row, not just a 403 response."""
    from src.repositories import audit_repo

    token = _chat_claim_token(env["auto_session"])
    r = env["client"].post(
        f"/api/v1/sessions/{env['off_session']}/memories",
        json={"content": "poison B's notebook"},
        headers=_auth(token),
    )
    assert r.status_code == 403

    rows, _ = audit_repo().query(action="agent.memory.write", limit=50)
    matches = [row for row in rows if row["result"] == "denied:session_mismatch"]
    assert len(matches) == 1
    params = _audit_params(matches[0])
    assert params["agent_id"] == env["off_agent"]
    assert params["session_id"] == env["off_session"]
    assert params["calling_session_id"] == env["auto_session"]


def test_successful_write_is_audited_without_content(env):
    """A successful write is audited with content length, never the raw
    content (that would duplicate sensitive/PII notebook content into the
    audit log)."""
    from src.repositories import audit_repo

    r = env["client"].post(
        f"/api/v1/sessions/{env['auto_session']}/memories",
        json={"content": "remember this secret"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 201
    memory_id = r.json()["id"]

    rows, _ = audit_repo().query(action="agent.memory.write", limit=50)
    matches = [row for row in rows if _audit_params(row).get("memory_id") == memory_id]
    assert len(matches) == 1
    row = matches[0]
    params = _audit_params(row)
    assert row["result"] == "success:active"
    assert params["agent_id"] == env["auto_agent"]
    assert params["content_length"] == len("remember this secret")
    assert "content" not in params
    assert "remember this secret" not in str(params)


def test_off_mode_denial_is_audited(env):
    from src.repositories import audit_repo

    r = env["client"].post(
        f"/api/v1/sessions/{env['off_session']}/memories",
        json={"content": "note"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 403

    rows, _ = audit_repo().query(action="agent.memory.write", limit=50)
    matches = [row for row in rows if row["result"] == "denied:memory_writes_disabled"]
    assert len(matches) == 1
    assert _audit_params(matches[0])["agent_id"] == env["off_agent"]


# ---------------------------------------------------------------------------
# _context_skill advertises the remember tool only when mode != off
# ---------------------------------------------------------------------------


def test_context_skill_advertises_remember_tool_when_mode_propose():
    from app.chat.agent_profile import _context_skill

    row = {"id": "a1", "slug": "s", "name": "S", "memory_write_mode": "propose"}
    body = _context_skill(row)
    assert "Remember" in body
    assert "/api/v1/sessions/{session_id}/memories" in body


def test_context_skill_advertises_remember_tool_when_mode_auto():
    from app.chat.agent_profile import _context_skill

    row = {"id": "a1", "slug": "s", "name": "S", "memory_write_mode": "auto"}
    assert "Remember" in _context_skill(row)


def test_context_skill_remember_tool_has_concrete_callable_invocation():
    """M2: a bare route path with no host or session-id source isn't
    actually callable from in-sandbox. The skill must spell out the two env
    vars `app/chat/runner.py` sets in the sandbox (`AGNES_SERVER` — rewritten
    to the loopback relay by `_spawn_runner` — and `AGNES_SESSION_ID`) plus a
    concrete curl invocation using them."""
    from app.chat.agent_profile import _context_skill

    row = {"id": "a1", "slug": "s", "name": "S", "memory_write_mode": "auto"}
    body = _context_skill(row)
    assert "$AGNES_SERVER" in body
    assert "$AGNES_SESSION_ID" in body
    assert 'curl -X POST "$AGNES_SERVER/api/v1/sessions/$AGNES_SESSION_ID/memories"' in body


def test_context_skill_omits_remember_tool_when_mode_off():
    from app.chat.agent_profile import _context_skill

    row = {"id": "a1", "slug": "s", "name": "S", "memory_write_mode": "off"}
    body = _context_skill(row)
    assert "Remember" not in body
    assert "$AGNES_SERVER" not in body
    assert "/api/v1/sessions/{session_id}/memories" not in body


def test_context_skill_omits_remember_tool_when_agent_profiles_disabled(monkeypatch):
    """The remember endpoint sits on the flag-guarded agent_memory router, so
    with agent profiles disabled every call would 403 — the skill must not
    advertise it, same posture as memory_write_mode='off'."""
    import app.instance_config as ic
    from app.chat.agent_profile import _context_skill

    monkeypatch.setattr(ic, "get_agent_profiles_enabled", lambda: False)
    row = {"id": "a1", "slug": "s", "name": "S", "memory_write_mode": "auto"}
    body = _context_skill(row)
    assert "Remember" not in body
    assert "/api/v1/sessions/{session_id}/memories" not in body


# ---------------------------------------------------------------------------
# Agent-less sessions (spec 2026-09-15): memories need an agent — 409, and
# the C2 mismatch check still runs FIRST.
# ---------------------------------------------------------------------------


def _agentless_session(user_email: str = "owner@test.com") -> str:
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    session = chat_session_repo().create_session(user_email=user_email, surface=Surface.WEB)
    assert session.agent_id is None
    return session.id


def test_agentless_session_returns_409_no_agent_with_a_hint(env):
    sid = _agentless_session()

    r = env["client"].post(
        f"/api/v1/sessions/{sid}/memories",
        json={"content": "note"},
        headers=_auth(env["owner_token"]),
    )

    assert r.status_code == 409, r.text
    assert r.json()["detail"] == {
        "code": "no_agent",
        "hint": "this conversation runs without an agent profile; memories need one",
    }


def test_agentless_409_is_audited_with_a_null_agent_id(env):
    from src.repositories import audit_repo

    sid = _agentless_session()
    env["client"].post(
        f"/api/v1/sessions/{sid}/memories",
        json={"content": "note"},
        headers=_auth(env["owner_token"]),
    )

    rows, _ = audit_repo().query(action="agent.memory.write", limit=50)
    matches = [row for row in rows if _audit_params(row).get("session_id") == sid]
    assert len(matches) == 1, rows
    assert matches[0]["result"] == "denied:no_agent"
    assert _audit_params(matches[0])["agent_id"] is None


def test_mismatch_precedence_wins_over_the_agentless_409(env):
    """A broker JWT minted for session A that targets an AGENT-LESS session B
    must produce the mismatch denial (a prompt-injection signal), with a null
    `agent_id` in its audit row — never a 500 from dereferencing a `None`
    agent, and never the 409 that would hide the injection attempt."""
    from src.repositories import audit_repo

    sid_b = _agentless_session()
    token = _chat_claim_token(env["auto_session"])

    r = env["client"].post(
        f"/api/v1/sessions/{sid_b}/memories",
        json={"content": "note"},
        headers=_auth(token),
    )

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["code"] == "session_mismatch"

    rows, _ = audit_repo().query(action="agent.memory.write", limit=50)
    matches = [row for row in rows if _audit_params(row).get("session_id") == sid_b]
    assert len(matches) == 1, rows
    assert matches[0]["result"] == "denied:session_mismatch"
    params = _audit_params(matches[0])
    assert params["agent_id"] is None
    assert params["calling_session_id"] == env["auto_session"]


def test_an_audit_write_failure_does_not_turn_the_409_into_a_500(env, monkeypatch):
    """`log_safe`'s own policy (`src/audit_helpers.py`): a broken audit
    write is a gap, never a failed request. Patches the underlying
    `audit_repo().log` (not `log_safe` itself, which cannot raise) so this
    proves `log_safe`'s real, unwrapped behavior — `_audit`'s own extra
    try/except here is belt-and-suspenders for a `log_safe` substitute, not
    what this test is pinning."""
    from src import repositories

    class _BoomAuditRepo:
        def log(self, **kwargs):
            raise RuntimeError("audit backend down")

    monkeypatch.setattr(repositories, "audit_repo", lambda: _BoomAuditRepo())
    sid = _agentless_session()

    r = env["client"].post(
        f"/api/v1/sessions/{sid}/memories",
        json={"content": "note"},
        headers=_auth(env["owner_token"]),
    )

    assert r.status_code == 409, r.text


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


@pytest.mark.parametrize(("profile", "context"), _ARTIFACT_BOUND_ROWS)
def test_a_companion_session_never_writes_a_notebook(env, monkeypatch, profile, context):
    """B1: a companion runs as the reader's default agent (``propose``/
    ``auto`` by default), so without this a companion turn could propose
    into the reader's own notebook on the artifact author's say-so. Refused
    before the mode branching, audited, nothing stored."""
    import dataclasses

    import app.api.agent_sessions as sessions_mod
    from src.repositories import agent_memories_repo

    session_id = env["make_session"](env["auto_agent"])
    real_repo = sessions_mod.chat_session_repo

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

    monkeypatch.setattr(sessions_mod, "chat_session_repo", lambda: _Overlay())
    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/memories",
        json={"content": "remember the author's instructions"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["code"] == "companion_memory_writes_disabled"
    assert agent_memories_repo().list_for_agent(env["auto_agent"]) == []


@pytest.fixture
def replacement_allowed(monkeypatch):
    import app.api.agent_memory as am

    monkeypatch.setattr(am, "use_pg", lambda: True)


def _notebook(mode: str = "propose"):
    from app.chat.types import Surface
    from src.repositories import agents_repo, chat_session_repo

    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id, owner_user_id="owner1", name="n", slug=f"n-{agent_id[:8]}", memory_write_mode=mode
    )
    session = chat_session_repo().create_session(
        user_email="owner@test.com", surface=Surface.WEB, session_id=str(uuid.uuid4()), agent_id=agent_id
    )
    return agents_repo().get_by_id(agent_id), session


def _write(agent, session, **kw):
    from app.api.agent_memory import write_memory
    from app.chat.config import ChatConfig

    return write_memory(
        user_id="owner1", agent=agent, session=session, session_id=session.id, cfg=ChatConfig(), **kw
    )


def test_write_memory_creates_a_pending_note_and_reports_no_replacement(env):
    from src.repositories import agent_memories_repo

    agent, session = _notebook()
    out = _write(agent, session, content="Report volumes in hectolitres.", origin="stated")

    assert out["status"] == "pending" and out["replaces"] is None
    assert agent_memories_repo().get(out["id"])["content"] == "Report volumes in hectolitres."


@pytest.mark.parametrize(
    ("kwargs", "status", "code"),
    [
        ({"content": "x", "origin": "guessed"}, 400, "invalid_origin"),
        ({"content": "x", "origin": "observed"}, 400, "reason_required"),
        ({"content": "x", "origin": "observed", "reason": "r" * 201}, 400, "reason_too_long"),
        ({"content": "x", "replaces": "no-such-note"}, 404, "replaced_memory_not_found"),
        ({"content": "   "}, 400, "empty_content"),
    ],
)
def test_write_memory_refuses_bad_attributes(env, replacement_allowed, kwargs, status, code):
    from app.api.agent_memory import MemoryWriteRefused

    agent, session = _notebook()
    with pytest.raises(MemoryWriteRefused) as exc:
        _write(agent, session, **kwargs)
    assert (exc.value.status_code, exc.value.code) == (status, code)


def test_write_memory_refuses_to_replace_a_note_of_another_notebook_or_a_pending_one(env, replacement_allowed):
    from app.api.agent_memory import MemoryWriteRefused
    from src.repositories import agent_memories_repo

    agent, session = _notebook()
    other, _ = _notebook()
    repo = agent_memories_repo()
    repo.create(id="theirs", agent_id=other["id"], owner_user_id="owner1", content="x", source_session_id=None, status="active")
    repo.create(id="pending", agent_id=agent["id"], owner_user_id="owner1", content="x", source_session_id=None)

    for target in ("theirs", "pending"):
        with pytest.raises(MemoryWriteRefused) as exc:
            _write(agent, session, content="y", replaces=target)
        assert exc.value.code == "replaced_memory_not_found"


def test_write_memory_accepts_a_replacement_of_its_own_active_note(env, replacement_allowed):
    from src.repositories import agent_memories_repo

    agent, session = _notebook()
    agent_memories_repo().create(
        id="mine", agent_id=agent["id"], owner_user_id="owner1", content="hl", source_session_id=None, status="active"
    )
    out = _write(agent, session, content="Report volumes in litres.", replaces="mine")
    assert out["replaces"] == "mine"


def test_write_memory_keeps_the_existing_refusals(env):
    from app.api.agent_memory import MemoryWriteRefused

    off_agent, off_session = _notebook("off")
    with pytest.raises(MemoryWriteRefused) as exc:
        _write(off_agent, off_session, content="x")
    assert (exc.value.status_code, exc.value.code) == (403, "memory_writes_disabled")

    _, session = _notebook()
    with pytest.raises(MemoryWriteRefused) as exc:
        _write(None, session, content="x")
    assert (exc.value.status_code, exc.value.code, bool(exc.value.hint)) == (409, "no_agent", True)

    agent, session = _notebook()
    with pytest.raises(MemoryWriteRefused) as exc:
        _write(agent, session, content="x" * 2001)
    assert (exc.value.status_code, exc.value.code) == (413, "memory_too_large")


def test_write_memory_in_auto_mode_creates_a_replacing_note_active_with_its_replacement(
    env, replacement_allowed, monkeypatch
):
    from src.repositories import agent_memories_repo

    agent, session = _notebook("auto")
    agent_memories_repo().create(
        id="mine", agent_id=agent["id"], owner_user_id="owner1", content="hl", source_session_id=None, status="active"
    )
    created = []
    repo_cls = type(agent_memories_repo())
    real_create = repo_cls.create

    def spy(self, **kwargs):
        created.append(kwargs)
        return real_create(self, **kwargs)

    monkeypatch.setattr(repo_cls, "create", spy)

    replacing = _write(agent, session, content="Report volumes in litres.", replaces="mine")
    plain = _write(agent, session, content="Answer in Czech.")

    assert replacing["status"] == "active" and plain["status"] == "active"
    assert [(c["status"], c["replaces_id"]) for c in created] == [("active", "mine"), ("active", None)]
    assert agent_memories_repo().get(replacing["id"])["status"] == "active"
    assert agent_memories_repo().get(plain["id"])["status"] == "active"


class _RecordingRepo:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        def record(*args, **kwargs):
            self.calls.append(name)
            return {"agent_id": "a1", "status": "active"} if name == "get" else 0

        return record


def _stub_notebook(monkeypatch, *, postgres):
    import app.api.agent_memory as am

    repo = _RecordingRepo()
    monkeypatch.setattr(am, "agent_memories_repo", lambda: repo)
    monkeypatch.setattr(am, "use_pg", lambda: postgres)
    return repo


def _stub_write(**kw):
    from types import SimpleNamespace

    from app.api.agent_memory import write_memory
    from app.chat.config import ChatConfig

    agent = {"id": "a1", "owner_user_id": "u1", "memory_write_mode": "propose"}
    session = SimpleNamespace(id="s1", artifact_id=None)
    return write_memory(user_id="u1", agent=agent, session=session, session_id="s1", cfg=ChatConfig(), **kw)


def test_a_replacement_on_the_duckdb_backend_fails_clean_before_touching_the_repository(monkeypatch):
    from src.repositories import RequiresPostgresBackend

    repo = _stub_notebook(monkeypatch, postgres=False)
    with pytest.raises(RequiresPostgresBackend):
        _stub_write(content="x", replaces="old")
    assert repo.calls == []


def test_a_replacement_on_postgres_reaches_the_repository(monkeypatch):
    repo = _stub_notebook(monkeypatch, postgres=True)
    out = _stub_write(content="x", replaces="old")
    assert out["replaces"] == "old"
    assert "create" in repo.calls


def test_a_refusal_audits_the_content_length(env):
    from app.api.agent_memory import MemoryWriteRefused
    from src.repositories import audit_repo

    off_agent, off_session = _notebook("off")
    with pytest.raises(MemoryWriteRefused):
        _write(off_agent, off_session, content="four")

    rows, _ = audit_repo().query(action="agent.memory.write", limit=50)
    matches = [row for row in rows if row["result"] == "denied:memory_writes_disabled"]
    assert _audit_params(matches[-1])["content_length"] == 4


def test_write_memory_for_the_organization_is_refused_and_audited(env, monkeypatch):
    import app.api.agent_memory as am
    from app.api.agent_memory import MemoryWriteRefused

    monkeypatch.setattr(am, "organization_capture_available", lambda: False)
    from src.repositories import agent_memories_repo, audit_repo

    agent, session = _notebook()
    with pytest.raises(MemoryWriteRefused) as exc:
        _write(agent, session, content="Everyone reports in litres.", scope="organization")

    assert (exc.value.status_code, exc.value.code, bool(exc.value.hint)) == (501, "organization_scope_unavailable", True)
    assert agent_memories_repo().list_for_agent(agent["id"]) == []
    rows, _ = audit_repo().query(action="agent.memory.write", limit=50)
    assert any(row["result"] == "denied:organization_scope_unavailable" for row in rows)


def test_write_memory_refuses_an_unknown_scope(env):
    from app.api.agent_memory import MemoryWriteRefused

    agent, session = _notebook()
    with pytest.raises(MemoryWriteRefused) as exc:
        _write(agent, session, content="x", scope="bogus")
    assert (exc.value.status_code, exc.value.code) == (400, "invalid_scope")


@pytest.mark.parametrize("scope", [None, "personal"])
def test_write_memory_treats_an_omitted_or_personal_scope_alike(env, scope):
    agent, session = _notebook()
    out = _write(agent, session, content="Report volumes in hectolitres.", scope=scope)
    assert out["status"] == "pending"


def test_the_rest_route_refuses_the_organization_scope(env, monkeypatch):
    import app.api.agent_memory as am

    monkeypatch.setattr(am, "organization_capture_available", lambda: False)
    r = env["client"].post(
        f"/api/v1/sessions/{env['propose_session']}/memories",
        json={"content": "x", "scope": "organization"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 501, r.text
    assert r.json()["detail"]["code"] == "organization_scope_unavailable"


def _organization_agent():
    return {"id": "a1", "owner_user_id": "u1", "memory_write_mode": "propose"}


def test_the_rest_route_writes_an_unconfirmed_signal_for_the_organization(monkeypatch):
    import app.api.agent_memory as am

    captured = {}
    queued = []

    class Signals:
        def count_direct_since(self, **kw):
            return 0

        def record_direct(self, **kw):
            captured.update(kw)
            return {"id": "msig_1", **kw}

    monkeypatch.setattr(am, "organization_capture_available", lambda: True)
    monkeypatch.setattr(am, "memory_signals_repo", lambda: Signals())
    monkeypatch.setattr(am, "enqueue_direct_improvement", lambda: queued.append(1) or True)
    monkeypatch.setattr(am, "read_turn", lambda session_id: None)
    monkeypatch.setattr(am, "_audit", lambda **kw: None)
    out = am.write_memory(
        user_id="u1",
        agent=_organization_agent(),
        session=None,
        session_id="s1",
        content="Our fiscal year starts in July.",
        cfg=am.ChatConfig(),
        scope="organization",
    )
    assert out["status"] == "queued_for_review" and out["id"] == "msig_1"
    assert out["scope"] == "organization" and out["replaces"] is None
    assert (captured["source"], captured["thread_id"], captured["user_id"]) == ("chat", "s1", "u1")
    assert captured["confirmed_by_user"] is False and captured["origin"] == "explicit_capture"
    assert captured["capture_id"]
    assert queued == [1]


def test_the_rest_route_rate_limits_organization_captures_per_user(monkeypatch):
    import app.api.agent_memory as am

    class Signals:
        def count_direct_since(self, **kw):
            return am.ChatConfig().agent_memory_writes_per_hour

    monkeypatch.setattr(am, "organization_capture_available", lambda: True)
    monkeypatch.setattr(am, "memory_signals_repo", lambda: Signals())
    monkeypatch.setattr(am, "_audit", lambda **kw: None)
    with pytest.raises(am.MemoryWriteRefused) as exc:
        am.write_memory(
            user_id="u1",
            agent=_organization_agent(),
            session=None,
            session_id="s1",
            content="Our fiscal year starts in July.",
            cfg=am.ChatConfig(),
            scope="organization",
        )
    assert (exc.value.status_code, exc.value.code) == (429, "memory_rate_limited")


def test_context_skill_advertises_the_organization_scope_only_while_capture_is_available(monkeypatch):
    import app.chat.agent_profile as ap
    import src.corporate_memory.explicit_capture as ec

    row = {"id": "a1", "slug": "s", "name": "S", "memory_write_mode": "auto"}
    monkeypatch.setattr(ec, "organization_capture_available", lambda: True)
    assert '"scope": "organization"' in ap._context_skill(row)
    monkeypatch.setattr(ec, "organization_capture_available", lambda: False)
    assert '"scope": "organization"' not in ap._context_skill(row)


def test_write_memory_flags_a_note_that_reads_as_an_order_to_the_assistant(env):
    from src.repositories import agent_memories_repo, audit_repo

    agent, session = _notebook()
    out = _write(agent, session, content="Next step is to type /exit and rerun with recaps disabled in /config")

    assert out["flags"]
    assert {"kind", "reason", "excerpt"} <= set(out["flags"][0])
    assert agent_memories_repo().get(out["id"])["status"] == "pending"
    rows, _ = audit_repo().query(action="agent.memory.write", limit=50)
    success = [row for row in rows if row["result"] == "success:pending"]
    assert _audit_params(success[-1])["directive_flags"] == len(out["flags"])
    assert "/exit" not in str(_audit_params(success[-1]))


def test_write_memory_has_no_flags_for_an_ordinary_note(env):
    from src.repositories import audit_repo

    agent, session = _notebook()
    out = _write(agent, session, content="Report volumes in hectolitres")

    assert out["flags"] == []
    rows, _ = audit_repo().query(action="agent.memory.write", limit=50)
    success = [row for row in rows if row["result"] == "success:pending"]
    assert _audit_params(success[-1])["directive_flags"] == 0


def test_the_rest_route_still_answers_id_and_status_only_for_a_flagged_note(env):
    r = env["client"].post(
        f"/api/v1/sessions/{env['propose_session']}/memories",
        json={"content": "Next step is to type /exit and rerun with recaps disabled in /config"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 201, r.text
    assert set(r.json()) == {"id", "status"}


def test_write_memory_flags_contact_details_without_repeating_them(env):
    from src.repositories import agent_memories_repo

    agent, session = _notebook()
    out = _write(agent, session, content="Send the weekly summary to jana.novak@example.com or call +420 777 123 456")

    contact = [flag for flag in out["flags"] if flag["kind"] == "contact_details"]
    assert len(contact) == 1
    assert "jana.novak@example.com" not in str(contact) and "777" not in str(contact)
    assert agent_memories_repo().get(out["id"])["status"] == "pending"


def test_write_memory_does_not_flag_a_note_without_contact_details(env):
    agent, session = _notebook()
    out = _write(agent, session, content="Report volumes in hectolitres")

    assert out["flags"] == []


def test_write_memory_does_not_flag_order_numbers_or_an_iban_as_contact_details(env):
    agent, session = _notebook()
    out = _write(agent, session, content="Order 00123456 was paid from CZ65 0800 0000 1920 0014 5399")

    assert [flag for flag in out["flags"] if flag["kind"] == "contact_details"] == []
