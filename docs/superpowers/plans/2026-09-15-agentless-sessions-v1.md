# Agent-less sessions on the v1 session routes — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let the creator of a **solo agent-less** chat session drive it through every `/api/v1/sessions/{id}*` route (SSE turn, history, cancel, delete, artifacts), instead of the blanket `404 session_not_found` that `require_session_principal` returns today whenever `session.agent_id is None`.

**Architecture:** One auth dependency (`app/api/agent_sessions.py::require_session_principal`) grows an agent-less branch — co-sessions and agent-PAT callers stay denied, a non-creator still gets the same `404` a nonexistent id gets — and `SessionRuntimePrincipal.agent` becomes `Optional[dict]`. Everything downstream that reads `principal.agent` is then either agent-independent already (messages/cancel/get/artifacts) or fixed: the memory write answers `409 no_agent`, and `DELETE`'s bespoke harvest is replaced by one shared `ChatManager.harvest_session_now(session_id)` helper extracted from the turn-end harvest, so both paths attribute artifacts to the **session's creator**, adapt engine-backed handles, and respect the remaining per-session budget. No default agent is substituted, no persona or memories are materialized, and the runtime keeps running these sessions exactly as the web/Slack/headless surfaces already run them.

**Tech Stack:** Python 3.11+, FastAPI + Starlette `TestClient`, pytest (`shared_app` session fixture), DuckDB/Postgres repositories reached through `src.repositories` factories, `app.chat.manager.ChatManager`, `app.chat.artifact_harvest`.

**Spec:** [`docs/superpowers/specs/2026-09-15-agentless-sessions-v1-api-design.md`](../specs/2026-09-15-agentless-sessions-v1-api-design.md) — binding authority; read it alongside this plan.

## Global Constraints

- **No new route, no new audit action.** `agent.session.message`, `.cancel`, `.delete` already exist in `src/audit_events.py`'s `CATALOG` and `src/audit_posture.py`; this change only adds `params["agent_id"]` to them. Do not add a `ResourceType`, a route, or a posture row — `tests/test_documentation_api_triple_surface.py`, `tests/test_audit_catalog.py` and `tests/test_audit_route_posture.py` stay untouched except for the one stale prose fix in Task 5.
- **Every new audit write goes through `log_safe`** (`src/audit_helpers.py`), never a bare `audit_repo().log`. A failed audit write must never fail the mutation it describes.
- **Denial posture is non-leaking:** a missing session and a session the caller may not drive return the *same* `404 {"detail": {"code": "session_not_found"}}`. An authorized caller may still get `403 chat_access_denied` (CHAT grant revoked) or `409 no_agent` (memory write); an invalid credential fails upstream with `401`.
- **Co-sessions stay out.** `session.is_co_session` with `agent_id IS NULL` → `404` on every route. They have a separate authority model (the broker mints a participant-intersection JWT).
- **An agent PAT must never drive a session outside its binding.** `agent_id_from_request(request) is not None` on an agent-less session → `404`, before the creator check.
- **No new DuckDB app-state surface** (A3 PG-first ratchet): this change adds no repository, no `_REGISTRY` entry and no `src/db.py` migration step. It only calls existing repo methods (`users_repo().get_by_email`, `chat_session_repo().get_session`).
- **Vendor-agnostic:** no customer names, deployments, hostnames, project ids or internal paths in code, comments, docs, changelog fragments, commit messages or the PR body.
- **No AI attribution** in any commit message or PR description.
- **Security playbook** `.claude/skills/agnes-conventions/references/security.md` applies to every edit here: this is untrusted-input code (the broker replays an in-sandbox agent's own `{method, path, body}`), so the calling-session mismatch check keeps running **first**, before anything about the path session's agent is trusted.
- **Exact error envelope for the memory route:** `HTTPException(409, detail={"code": "no_agent", "hint": "this conversation runs without an agent profile; memories need one"})`.
- **Verification per task:** `.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`. Before the final push: `python scripts/verify_syncmap.py` and `.venv/bin/pytest tests/ connectors/ --lane fast --tb=short -n auto -q`.

## File Structure

| File | Responsibility in this change |
|---|---|
| `app/api/agent_sessions.py` | `SessionRuntimePrincipal.agent: Optional[dict]`; the agent-less branch in `require_session_principal`; `_harvest_before_kill` reduced to a delegation to the manager helper; `agent_id` in the `.message` / `.cancel` / `.delete` audit params. |
| `app/api/agent_memory.py` | `_audit` takes a nullable `agent_id` and writes through `log_safe`; `remember` answers `409 no_agent` after the mismatch check and before any `principal.agent[...]` dereference. |
| `app/chat/artifact_harvest.py` | New `HarvestSummary` dataclass + `HARVEST_SKIP_REASONS` vocabulary — the shape both harvest call sites return. |
| `app/chat/manager.py` | New public `ChatManager.harvest_session_now(session_id) -> HarvestSummary` (the extracted body of `_harvest_turn_artifacts`, now attributing to `session.user_email`); `_harvest_turn_artifacts` becomes a one-line wrapper. |
| `tests/test_agent_sessions_api.py` | Registered user PATs (both surfaces), the admin user, agent-less + co-session builders, the success matrix, the identical-denial matrix with side-effect assertions, the DELETE harvest spy, the audit-params cases. |
| `tests/test_agent_memory_write_api.py` | `409 no_agent`, mismatch precedence on an agent-less session, nullable `agent_id` in the deny audit. |
| `tests/test_chat_artifact_harvest.py` | `harvest_session_now` unit cases: creator attribution, engine-backed handle, at-cap session, missing user row, no live session. |
| `tests/test_documentation_api_triple_surface.py` | One stale prose sentence in `_AGENT_SESSION_REASON` (Task 5, conditional — see the step). |
| `changelog.d/agentless-sessions-v1.md` | The CHANGELOG fragment (Task 5). |

## Task list

1. The auth dependency accepts a solo agent-less session (and keeps denying everything else).
2. The memory write answers `409 no_agent`, with the mismatch check still first.
3. `ChatManager.harvest_session_now` — one shared harvest for both call sites.
4. `DELETE /sessions/{id}` delegates to that helper.
5. Audit `agent_id` on the three events, the stale doc sentence, the CHANGELOG fragment, full verification.

---

### Task 1: `require_session_principal` accepts a solo agent-less session

**Files:**
- Modify: `app/api/agent_sessions.py:144-210` (the `SessionRuntimePrincipal` class and the whole body of `require_session_principal`)
- Test: `tests/test_agent_sessions_api.py` (extend the `env` fixture; add helpers and the new test block)

**Interfaces:**
- Produces: `SessionRuntimePrincipal(user: dict, agent: Optional[dict], session: ChatSession)` — `principal.agent` is `None` exactly when `principal.session.agent_id is None`. Tasks 2, 4 and 5 read `principal.agent is None` and `principal.session.agent_id`.
- Produces (test helpers other tasks reuse): `_mint_user_pat(user_id, email, *, surface="all") -> str`, `_create_agentless_session(user_email="owner@test.com") -> str`, `_create_co_session() -> str`, `env["admin_token"]`.
- Consumes: nothing from earlier tasks.

- [ ] **Step 1: Extend the `env` fixture and add the test helpers**

In `tests/test_agent_sessions_api.py`, add an admin user to the `env` fixture. Replace the three lines that create the two users:

```python
    conn = get_system_db()
    UserRepository(conn).create(id="owner1", email="owner@test.com", name="Owner")
    UserRepository(conn).create(id="other1", email="other@test.com", name="Other")
    conn.close()
```

with:

```python
    conn = get_system_db()
    UserRepository(conn).create(id="owner1", email="owner@test.com", name="Owner")
    UserRepository(conn).create(id="other1", email="other@test.com", name="Other")
    UserRepository(conn).create(id="admin1", email="admin@test.com", name="Admin")
    conn.close()
```

Then, right after the existing `resource_grants_repo().create(everyone["id"], "chat", "chat")` line, add the admin's memberships:

```python
    from src.db import SYSTEM_ADMIN_GROUP

    user_group_members_repo().add_member("admin1", everyone["id"], source="system_seed")
    admin_group = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
    user_group_members_repo().add_member("admin1", admin_group["id"], source="system_seed")
```

and add one key to the dict the fixture returns, next to `"other_token"`:

```python
        "admin_token": create_access_token("admin1", "admin@test.com"),
```

Now append these helpers after the existing `_create_session` helper:

```python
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
```

- [ ] **Step 2: Write the failing tests**

Append to `tests/test_agent_sessions_api.py`:

```python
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
    import app.api.agent_memory as agent_memory
    import app.api.agent_sessions as agent_sessions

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
```

Confirm the soft-delete method name before running (`get_by_id` must then
return a row with `deleted_at` set):

```bash
grep -n "def soft_delete\|deleted_at" src/repositories/agents.py | head
```

If it is named differently, use that name in the regression test above.

- [ ] **Step 3: Run the tests and verify they fail**

Run: `.venv/bin/pytest tests/test_agent_sessions_api.py -k agentless -x -q`
Expected: FAIL — every agent-less success case returns `404 session_not_found` (the current `if session is None or session.agent_id is None` guard), and `test_memory_write_on_an_agentless_session_is_409_not_404` returns `404` instead of `409`. The denial, co-session and restricted-principal cases already pass (they are regression pins).

- [ ] **Step 4: Widen `SessionRuntimePrincipal`**

In `app/api/agent_sessions.py`, replace the class:

```python
class SessionRuntimePrincipal:
    """Resolved (user, agent, session) triple for one `/api/v1/sessions/{id}/...` call."""

    def __init__(self, user: dict, agent: dict, session: Any) -> None:
        self.user = user
        self.agent = agent
        self.session = session
```

with:

```python
class SessionRuntimePrincipal:
    """Resolved (user, agent, session) triple for one `/api/v1/sessions/{id}/...` call.

    ``agent`` is ``None`` exactly when ``session.agent_id is None`` — a SOLO
    agent-less session (Slack DM, headless `run_one_shot` without an agent, a
    web row created before `_resolve_agent_id` landed). Every route that
    reads ``principal.agent`` must handle that; the only one that cannot
    proceed without an agent is the memory write, which answers `409
    no_agent` (`app/api/agent_memory.py`).
    """

    def __init__(self, user: dict, agent: Optional[dict], session: Any) -> None:
        self.user = user
        self.agent = agent
        self.session = session
```

- [ ] **Step 5: Add the agent-less branch to `require_session_principal`**

Replace the body from `if isinstance(user, PRINCIPAL_TYPES):` through the `return` with:

```python
    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(status_code=404, detail={"code": "session_not_found"})

    session = chat_session_repo().get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail={"code": "session_not_found"})

    pat_agent_id = agent_id_from_request(request)

    if session.agent_id is None:
        # SOLO agent-less session: the creator, and only the creator, may
        # drive it. Ordered deliberately — a co-session and an agent PAT are
        # refused BEFORE the creator comparison, so neither can be reached by
        # a caller who happens to also be the creator.
        if session.is_co_session:
            raise HTTPException(status_code=404, detail={"code": "session_not_found"})
        if pat_agent_id is not None:
            raise HTTPException(status_code=404, detail={"code": "session_not_found"})
        if session.user_email != user["email"]:
            raise HTTPException(status_code=404, detail={"code": "session_not_found"})
        agent: Optional[dict] = None
    else:
        agent = agents_repo().get_by_id(session.agent_id)
        if agent is None or agent.get("deleted_at") is not None:
            raise HTTPException(status_code=404, detail={"code": "session_not_found"})
        if pat_agent_id is not None:
            if pat_agent_id != agent["id"]:
                raise HTTPException(status_code=404, detail={"code": "session_not_found"})
        elif agent["owner_user_id"] != user["id"] and session.user_email != user["email"]:
            raise HTTPException(status_code=404, detail={"code": "session_not_found"})

    if not can_access(user["id"], ResourceType.CHAT.value, "chat", conn):
        raise HTTPException(status_code=403, detail={"code": "chat_access_denied"})

    return SessionRuntimePrincipal(user=user, agent=agent, session=session)
```

- [ ] **Step 6: Document the new branch in the dependency's docstring**

Insert this paragraph into `require_session_principal`'s docstring, immediately after the "Access (C2.3, shared-agent runtime)" paragraph:

```
    Agent-less sessions (spec 2026-09-15): a SOLO session with ``agent_id
    IS NULL`` — a Slack DM, a headless ``run_one_shot`` without an agent, a
    web row created before ``_resolve_agent_id`` landed — is driveable by
    its CREATOR (``session.user_email == user["email"]``), with
    ``principal.agent = None``. Three exclusions come first and are not
    negotiable: a CO-session (different authority model — the broker mints a
    participant-intersection JWT), an agent PAT (an agent credential must
    never drive a session outside its binding, and ``/api/v1/sessions/`` is
    in ``_AGENT_PAT_ALLOWED_PREFIXES``), and any non-creator. No default
    agent is substituted and no persona/memories are materialized: the
    runtime keeps running the session exactly as the web/Slack/headless
    surface ran it.
```

- [ ] **Step 7: Run the tests and verify they pass**

Run: `.venv/bin/pytest tests/test_agent_sessions_api.py tests/test_agent_memory_write_api.py -q`
Expected: every agent-less case passes EXCEPT `test_memory_write_on_an_agentless_session_is_409_not_404`, which now fails with a `TypeError`/`500` from `principal.agent["id"]` being `None` — that is Task 2's job. Mark it `@pytest.mark.xfail(reason="409 no_agent lands in Task 2", strict=True)` for this commit only, and delete the marker in Task 2 Step 5.

- [ ] **Step 8: Run the impacted lane**

Run: `.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`
Expected: PASS. If `tests/test_agent_reads_on_pat.py` or another session-auth test fails, the failure is real — read it before changing anything.

- [ ] **Step 9: Commit**

```bash
git add app/api/agent_sessions.py tests/test_agent_sessions_api.py
git commit -m "feat(api): v1 session routes accept a solo agent-less session from its creator"
```

---

### Task 2: the memory write answers `409 no_agent`

**Files:**
- Modify: `app/api/agent_memory.py:88-113` (`_audit`), `:118-140` (the head of `remember`), and the `src.repositories` import line
- Test: `tests/test_agent_memory_write_api.py`, `tests/test_agent_sessions_api.py` (drop the xfail marker)

**Interfaces:**
- Consumes: `SessionRuntimePrincipal.agent: Optional[dict]` from Task 1.
- Produces: `409 {"detail": {"code": "no_agent", "hint": "this conversation runs without an agent profile; memories need one"}}`; `_audit(..., agent_id: str | None, ...)` writing through `log_safe`.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_agent_memory_write_api.py`:

```python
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
    """`log_safe` policy: a broken audit trail is a gap, never a failed
    request."""
    import app.api.agent_memory as agent_memory

    def _boom(**kwargs):
        raise RuntimeError("audit backend down")

    monkeypatch.setattr(agent_memory, "log_safe", _boom)
    sid = _agentless_session()

    r = env["client"].post(
        f"/api/v1/sessions/{sid}/memories",
        json={"content": "note"},
        headers=_auth(env["owner_token"]),
    )

    assert r.status_code == 409, r.text
```

Note on the mismatch test: the broker JWT resolves to the owner's identity, so `require_session_principal` authorizes session B (the owner created it) and the handler then hits the mismatch branch — which is exactly the precedence being pinned.

- [ ] **Step 2: Run the tests and verify they fail**

Run: `.venv/bin/pytest tests/test_agent_memory_write_api.py -k "agentless or mismatch_precedence or audit_write_failure" -x -q`
Expected: FAIL — `TypeError: 'NoneType' object is not subscriptable` (surfacing as a 500) from `principal.agent["id"]`, and `test_an_audit_write_failure_...` fails with `AttributeError` because `log_safe` is not yet imported in that module.

- [ ] **Step 3: Move `_audit` onto `log_safe` and make `agent_id` nullable**

In `app/api/agent_memory.py`, change the repositories import line:

```python
from src.repositories import agent_memories_repo, audit_repo
```

to:

```python
from src.audit_helpers import log_safe
from src.repositories import agent_memories_repo
```

Then replace `_audit`'s signature and body:

```python
def _audit(
    *,
    action: str,
    result: str,
    user_id: str,
    agent_id: str | None,
    session_id: str,
    extra: Dict[str, Any] | None = None,
) -> None:
    """Best-effort audit log for a memory-write call — success or deny.

    Goes through `src.audit_helpers.log_safe`, the one place the
    "a failed audit write never fails the request it describes" policy
    lives. The C2 `session_mismatch` deny in particular is a
    prompt-injection signal worth a durable record — a broker-replayed
    request whose claimed calling session doesn't match the path it
    targeted.

    `agent_id` is nullable: a denial on a SOLO agent-less session
    (`principal.agent is None`, spec 2026-09-15) still gets an audit row,
    with the field recorded as null rather than the row being dropped.
    """
    params: Dict[str, Any] = {"agent_id": agent_id, "session_id": session_id}
    if extra:
        params.update(extra)
    log_safe(user_id=user_id, action=action, params=params, result=result, client_kind="agent")
```

- [ ] **Step 4: Add the `409 no_agent` branch after the mismatch check**

In `remember`, replace the mismatch block's `agent_id=principal.agent["id"],` line with `agent_id=principal.agent["id"] if principal.agent is not None else None,`, then insert the new branch between `raise _err(403, "session_mismatch")` and `agent = principal.agent`:

```python
    # Spec 2026-09-15: a SOLO agent-less session has no notebook to write
    # into. Deliberately AFTER the C2 mismatch check — a broker-replayed
    # request that targeted the wrong session must produce the injection
    # signal, not a friendlier 409 that hides it — and BEFORE every
    # `principal.agent[...]` dereference below.
    if principal.agent is None:
        _audit(
            action="agent.memory.write",
            result="denied:no_agent",
            user_id=principal.user["id"],
            agent_id=None,
            session_id=session_id,
        )
        raise HTTPException(
            status_code=409,
            detail={
                "code": "no_agent",
                "hint": "this conversation runs without an agent profile; memories need one",
            },
        )

    agent = principal.agent
```

(The existing `agent = principal.agent` line is consumed by this replacement — do not leave a duplicate.)

Also extend the module docstring: append this paragraph to the end of the docstring that starts `"""The "remember" tool`:

```
Agent-less sessions (spec 2026-09-15): `require_session_principal` now
resolves a SOLO session with `agent_id IS NULL` to
`principal.agent is None`. Such a conversation has no notebook, so this
route answers `409 no_agent` — after the C2 mismatch check above, never
before it, and before any `principal.agent[...]` dereference.
```

- [ ] **Step 5: Drop Task 1's xfail marker**

In `tests/test_agent_sessions_api.py`, delete the `@pytest.mark.xfail(reason="409 no_agent lands in Task 2", strict=True)` line above `test_memory_write_on_an_agentless_session_is_409_not_404`.

- [ ] **Step 6: Run the tests and verify they pass**

Run: `.venv/bin/pytest tests/test_agent_memory_write_api.py tests/test_agent_sessions_api.py -q`
Expected: PASS (all of them, including the pre-existing mode/rate/pending cases).

- [ ] **Step 7: Run the impacted lane**

Run: `.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`
Expected: PASS.

- [ ] **Step 8: Commit**

```bash
git add app/api/agent_memory.py tests/test_agent_memory_write_api.py tests/test_agent_sessions_api.py
git commit -m "feat(api): memory write answers 409 no_agent on an agent-less session"
```

---

### Task 3: `ChatManager.harvest_session_now` — one shared harvest

**Files:**
- Modify: `app/chat/artifact_harvest.py` (imports + new `HarvestSummary` / `HARVEST_SKIP_REASONS` after the `chat_session_budget` function)
- Modify: `app/chat/manager.py:16` (typing import), the import block tail (~`:51`), and `:3499-3564` (`_harvest_turn_artifacts`)
- Test: `tests/test_chat_artifact_harvest.py`

**Interfaces:**
- Produces: `app.chat.artifact_harvest.HarvestSummary(session_id: str, agent_id: Optional[str], owner_user_id: Optional[str], artifacts: list[dict] = [], skipped: Optional[str] = None)` and `HARVEST_SKIP_REASONS: tuple[str, ...]`.
- Produces: `async ChatManager.harvest_session_now(session_id: str) -> HarvestSummary` — never raises. Task 4 awaits it from the DELETE route.
- Consumes: nothing from earlier tasks (independent of Tasks 1–2; it may be built in parallel).

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_chat_artifact_harvest.py`:

```python
# ---------------------------------------------------------------------------
# `harvest_session_now` — the ONE helper both the turn end and
# `DELETE /api/v1/sessions/{id}` run (spec 2026-09-15)
# ---------------------------------------------------------------------------


def _stub_owner_lookup_by_email(monkeypatch: pytest.MonkeyPatch, table: dict[str, str | None]) -> None:
    """`users_repo().get_by_email` over an explicit email -> user_id table, so
    a test can prove WHICH email the harvest attributed to."""
    import app.chat.manager as mgr_mod

    def _get_by_email(email: str):
        if email not in table:
            return None
        user_id = table[email]
        return {"id": user_id} if user_id else None

    monkeypatch.setattr(mgr_mod, "users_repo", lambda: SimpleNamespace(get_by_email=_get_by_email))


def test_harvest_session_now_attributes_to_the_session_creator_not_the_live_email(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """Alice owns the agent, Bob created the session: the files are Bob's.
    Attribution comes from the SESSION row, never from whoever is live or
    whoever is deleting."""
    _stub_owner_lookup_by_email(monkeypatch, {OWNER["email"]: OWNER["id"], OTHER["email"]: OTHER["id"]})

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OTHER["email"], surface=Surface.WEB)
        files = _FakeFiles({"report.docx": b"deliverable bytes"})
        # Seat the live entry under a DIFFERENT email than the session's
        # creator — the exact skew the old `live.user_email` attribution got
        # wrong.
        _seat_live(mgr, session.id, OWNER["email"], FakeWS(), files)

        summary = await mgr.harvest_session_now(session.id)

        assert summary.skipped is None
        assert summary.owner_user_id == OTHER["id"]
        assert summary.agent_id is None
        assert [a["filename"] for a in summary.artifacts] == ["report.docx"]
        assert [r["owner_user_id"] for r in fake_repo.list_for_session(session.id)] == [OTHER["id"]]

    asyncio.run(_run())


def test_harvest_session_now_carries_the_sessions_agent_id_when_there_is_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    _stub_owner_lookup_by_email(monkeypatch, {OWNER["email"]: OWNER["id"]})

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.API, agent_id="agent-7")
        _seat_live(mgr, session.id, OWNER["email"], FakeWS(), _FakeFiles({"a.txt": b"x"}))

        summary = await mgr.harvest_session_now(session.id)

        assert summary.agent_id == "agent-7"
        assert [r["agent_id"] for r in fake_repo.list_for_session(session.id)] == ["agent-7"]

    asyncio.run(_run())


def test_harvest_session_now_skips_when_the_creator_has_no_user_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """Never fall back to some other identity: no row, no harvest."""
    _stub_owner_lookup_by_email(monkeypatch, {OWNER["email"]: None})

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        files = _FakeFiles({"report.docx": b"bytes"})
        _seat_live(mgr, session.id, OWNER["email"], FakeWS(), files)

        summary = await mgr.harvest_session_now(session.id)

        assert summary.skipped == "no_user_row"
        assert summary.artifacts == []
        assert fake_repo.list_for_session(session.id) == []
        assert files.list_calls == []

    asyncio.run(_run())


def test_harvest_session_now_skips_a_session_that_is_not_live(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """Already torn down / never spawned a sandbox — a no-op, never a raise."""
    _stub_owner_lookup_by_email(monkeypatch, {OWNER["email"]: OWNER["id"]})

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)

        summary = await mgr.harvest_session_now(session.id)

        assert summary.skipped == "not_live"
        assert summary.artifacts == []

    asyncio.run(_run())


def test_harvest_session_now_on_a_session_at_its_cap_harvests_nothing_more(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """The per-SESSION budget is what makes this helper safe to call again at
    delete time: already-harvested rows are subtracted, and at the cap nothing
    is read and nothing already stored is touched."""
    from app.chat.artifact_harvest import CHAT_ARTIFACT_MAX_FILES

    _stub_owner_lookup_by_email(monkeypatch, {OWNER["email"]: OWNER["id"]})

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        for i in range(CHAT_ARTIFACT_MAX_FILES):
            fake_repo.create(
                id=f"old{i}",
                session_id=session.id,
                agent_id=None,
                owner_user_id=OWNER["id"],
                filename=f"old{i}.txt",
                object_key=f"agent-artifacts/{session.id}/old{i}.txt",
                size_bytes=1,
                content_type="text/plain",
                md5="d",
            )
        files = _FakeFiles({"new.txt": b"new"})
        _seat_live(mgr, session.id, OWNER["email"], FakeWS(), files)

        summary = await mgr.harvest_session_now(session.id)

        assert summary.skipped == "at_cap"
        assert files.list_calls == []
        assert len(fake_repo.list_for_session(session.id)) == CHAT_ARTIFACT_MAX_FILES

    asyncio.run(_run())


def test_harvest_session_now_uses_the_engine_adapter_for_a_handle_without_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """Under `provider: kai-agent` the live handle has no `.files` at all —
    the shared helper must go through `EngineFilesHandle`, which is precisely
    what the old DELETE-only harvest (reading `live.handle` directly) could
    not do."""
    _stub_owner_lookup_by_email(monkeypatch, {OWNER["email"]: OWNER["id"]})

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/sandbox/files"):
            return httpx.Response(
                200,
                json={"entries": [{"name": "deck.pptx", "path": "outputs/deck.pptx", "type": "file", "size": 4}]},
            )
        return httpx.Response(200, content=b"deck")

    import app.chat.kai_engine_files as kef
    from app.api import kai

    monkeypatch.setattr(kai, "mint_engine_session_token", lambda email, chat_id: ("engine-jwt", 0))
    real_cls = kef.EngineFilesHandle
    monkeypatch.setattr(
        kef,
        "EngineFilesHandle",
        lambda **kw: real_cls(**{**kw, "transport": httpx.MockTransport(handler)}),
    )

    async def _run() -> None:
        mgr = _make_manager(tmp_path, provider="kai-agent")
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        _seat_live(mgr, session.id, OWNER["email"], FakeWS(), None)

        summary = await mgr.harvest_session_now(session.id)

        assert summary.skipped is None
        assert [a["filename"] for a in summary.artifacts] == ["deck.pptx"]
        assert fake_store.objects[f"agent-artifacts/{session.id}/deck.pptx"][0] == b"deck"

    asyncio.run(_run())


def test_harvest_session_now_never_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """It hangs off a completed turn and off a delete — neither may become an
    error because a harvest blew up."""
    _stub_owner_lookup_by_email(monkeypatch, {OWNER["email"]: OWNER["id"]})

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        _seat_live(mgr, session.id, OWNER["email"], FakeWS(), _FakeFiles({"a.txt": b"x"}))

        async def _explode(*args, **kwargs):
            raise RuntimeError("store exploded")

        import app.chat.artifact_harvest as ah

        monkeypatch.setattr(ah, "harvest_session_artifacts", _explode)

        summary = await mgr.harvest_session_now(session.id)

        assert summary.skipped == "error"
        assert summary.artifacts == []

    asyncio.run(_run())


def test_turn_end_harvest_still_goes_through_the_shared_helper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: _FakeStore, fake_repo: _FakeArtifactsRepo
) -> None:
    """One code path, not two: the turn-end wrapper must delegate, so a fix in
    the helper reaches both call sites."""
    _stub_owner_lookup_by_email(monkeypatch, {OWNER["email"]: OWNER["id"]})

    async def _run() -> None:
        mgr = _make_manager(tmp_path)
        session = await mgr.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        live = _seat_live(mgr, session.id, OWNER["email"], FakeWS(), _FakeFiles({"a.txt": b"x"}))

        seen: list[str] = []
        real = mgr.harvest_session_now

        async def _spy(session_id: str):
            seen.append(session_id)
            return await real(session_id)

        monkeypatch.setattr(mgr, "harvest_session_now", _spy)

        await mgr._harvest_turn_artifacts(live)

        assert seen == [session.id]
        assert [r["filename"] for r in fake_repo.list_for_session(session.id)] == ["a.txt"]

    asyncio.run(_run())
```

`_FakeFiles` has no `write` helper used above beyond the existing one — the new tests only construct it with a dict, which the existing class already supports.

- [ ] **Step 2: Run the tests and verify they fail**

Run: `.venv/bin/pytest tests/test_chat_artifact_harvest.py -k harvest_session_now -x -q`
Expected: FAIL with `AttributeError: 'ChatManager' object has no attribute 'harvest_session_now'`.

- [ ] **Step 3: Add `HarvestSummary` to `app/chat/artifact_harvest.py`**

Change the stdlib import block at the top of the file:

```python
import asyncio
import hashlib
import logging
import mimetypes
import os
import uuid
from typing import Any, Optional
```

to:

```python
import asyncio
import hashlib
import logging
import mimetypes
import os
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional
```

Then insert, immediately before `async def harvest_session_artifacts(`:

```python
#: Closed vocabulary for :attr:`HarvestSummary.skipped` — why a harvest read
#: nothing out of the sandbox. A new reason belongs here AND in the caller's
#: branch that produces it; a test asserting on a reason that is not in this
#: tuple is asserting on a typo.
HARVEST_SKIP_REASONS = (
    "no_object_store",
    "no_session_row",
    "no_user_row",
    "not_live",
    "at_cap",
    "no_files_handle",
    "error",
)


@dataclass(frozen=True)
class HarvestSummary:
    """Outcome of one ``ChatManager.harvest_session_now`` call.

    ``skipped`` is ``None`` when the harvest actually ran (``artifacts`` may
    still be empty — an untouched ``outputs/`` dir is the common case);
    otherwise it names the reason from :data:`HARVEST_SKIP_REASONS`. Both
    harvest call sites — turn end and ``DELETE /api/v1/sessions/{id}`` —
    return this same shape, which is what lets a caller (and a test) tell
    "nothing to harvest" from "could not harvest".
    """

    session_id: str
    agent_id: Optional[str]
    owner_user_id: Optional[str]
    artifacts: list[dict] = field(default_factory=list)
    skipped: Optional[str] = None
```

- [ ] **Step 4: Extract the helper in `app/chat/manager.py`**

Change the typing import on line 16 from `from typing import Any` to:

```python
from typing import TYPE_CHECKING, Any
```

and insert, immediately after the closing `)` of the `from src.repositories import (...)` block and before `logger = logging.getLogger(__name__)`:

```python
if TYPE_CHECKING:  # import cost only where it is free
    from app.chat.artifact_harvest import HarvestSummary
```

Now replace the whole body of `_harvest_turn_artifacts` (keep the method name and its docstring) and add the new public method above it:

```python
    async def harvest_session_now(self, session_id: str) -> "HarvestSummary":
        """Copy whatever this session wrote to ``outputs/`` out of the sandbox
        and into the object store + ``agent_artifacts`` — the ONE harvest both
        call sites run (#2268, spec 2026-09-15).

        Callers: the turn-end hook (``_harvest_turn_artifacts``) and
        ``DELETE /api/v1/sessions/{id}`` (``app/api/agent_sessions.py``),
        which awaits this BEFORE ``kill()`` tears the sandbox down.

        Attribution comes from the SESSION row, never from whoever is live or
        whoever is deleting: ``users_repo().get_by_email(session.user_email)``
        for the owner, ``session.agent_id`` (nullable) for the agent. A
        creator email that no longer resolves to a user row skips the harvest
        and logs — it is never re-attributed to another identity.

        Budget is the remaining PER-SESSION one (``chat_session_budget``), so
        calling this again at delete time neither re-reads what an earlier
        turn already stored nor re-opens a cap the session has already spent.

        Never raises: a delivered answer must not become an error, and a
        delete must not fail, because a harvest did.
        """
        from app.chat import artifact_harvest
        from app.chat.artifact_harvest import (
            HarvestSummary,
            chat_session_budget,
            harvest_session_artifacts,
        )

        session = self._repo.get_session(session_id)
        agent_id = getattr(session, "agent_id", None)

        def _skip(reason: str, owner_user_id: str | None = None) -> "HarvestSummary":
            return HarvestSummary(
                session_id=session_id,
                agent_id=agent_id,
                owner_user_id=owner_user_id,
                skipped=reason,
            )

        try:
            if artifact_harvest.object_store() is None:
                # Nowhere to put the bytes (signed-URL distribution not
                # configured). Checked FIRST so an instance without an object
                # store spends nothing per turn — no user lookup, no engine
                # token mint, no listing round trip.
                logger.debug(
                    "artifact harvest: object store not configured — skipping session %s",
                    session_id,
                )
                return _skip("no_object_store")

            owner_email = getattr(session, "user_email", None)
            if not owner_email:
                logger.debug("artifact harvest: no session row for %s — skipping", session_id)
                return _skip("no_session_row")

            owner_user_id = (users_repo().get_by_email(owner_email) or {}).get("id")
            if not owner_user_id:
                logger.debug(
                    "artifact harvest: no user row for %s — skipping session %s",
                    owner_email,
                    session_id,
                )
                return _skip("no_user_row")

            live = self._live.get(session_id)
            if live is None:
                # Already torn down, paused with no handle, or never spawned a
                # sandbox at all (a session created but never messaged).
                return _skip("not_live", owner_user_id)

            budget = chat_session_budget(session_id)
            if budget is None:
                # At the session cap. chat_session_budget already logged it;
                # nothing already harvested is touched.
                return _skip("at_cap", owner_user_id)
            max_bytes, max_files = budget

            handle = await self._artifact_files_handle(live)
            if handle is None:
                return _skip("no_files_handle", owner_user_id)

            artifacts = await harvest_session_artifacts(
                session_id,
                agent_id,
                owner_user_id,
                handle,
                max_bytes=max_bytes,
                max_files=max_files,
            )
            return HarvestSummary(
                session_id=session_id,
                agent_id=agent_id,
                owner_user_id=owner_user_id,
                artifacts=artifacts,
            )
        except Exception:
            logger.exception("artifact harvest failed for %s — the caller is unaffected", session_id)
            return _skip("error")

    async def _harvest_turn_artifacts(self, live: LiveSession) -> None:
        """Turn-end hook: harvest this session's ``outputs/`` (#2268).

        A chat deliverable used to live only inside the sandbox, so once the
        idle reaper paused the session its files were gone — for
        ``provider: kai-agent`` irrecoverably, since the engine rebuilds a
        resumed sandbox from the workspace tarball and a produced file was
        never a tarball member. Harvesting at the end of every turn is what
        makes the Files panel independent of a live sandbox.

        Cheap by construction: one directory listing per turn, and an
        already-harvested file is skipped by ``object_key`` BEFORE its bytes
        are read (``harvest_session_artifacts``), so an unchanged
        ``outputs/`` costs exactly that listing.

        A thin wrapper on purpose: ``harvest_session_now`` is the shared
        implementation the delete path runs too, so a fix here reaches both.
        """
        await self.harvest_session_now(live.chat_id)
```

- [ ] **Step 5: Run the tests and verify they pass**

Run: `.venv/bin/pytest tests/test_chat_artifact_harvest.py -q`
Expected: PASS — the new cases plus every pre-existing turn-end case (they call `_harvest_turn_artifacts`, which now delegates).

- [ ] **Step 6: Run the impacted lane**

Run: `.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add app/chat/artifact_harvest.py app/chat/manager.py tests/test_chat_artifact_harvest.py
git commit -m "refactor(chat): one shared harvest_session_now for turn end and session delete"
```

---

### Task 4: `DELETE /sessions/{id}` delegates to the shared helper

**Files:**
- Modify: `app/api/agent_sessions.py:400-440` (`_harvest_before_kill` and its one call site in `delete_session`), and the now-unused `caps_from_manager` import path
- Test: `tests/test_agent_sessions_api.py`

**Interfaces:**
- Consumes: `ChatManager.harvest_session_now(session_id) -> HarvestSummary` (Task 3); `SessionRuntimePrincipal.agent: Optional[dict]` (Task 1).
- Produces: `_harvest_before_kill(manager: Any, session_id: str) -> None` — note the dropped third parameter; nothing else calls it.

- [ ] **Step 1: Write the failing tests**

These cover the ROUTE half of the spec's harvest matrix — that the delete
path calls the shared helper, in the right order, and survives its failure.
The attribution half (creator-not-agent-owner, creator email with no user
row, engine-backed handle, at-cap session) is pinned at the helper itself in
Task 3 and is deliberately not duplicated here.

Append to `tests/test_agent_sessions_api.py`:

```python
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
```

- [ ] **Step 2: Run the tests and verify they fail**

Run: `.venv/bin/pytest tests/test_agent_sessions_api.py -k "harvests_before_killing or same_helper or harvest_blows_up" -x -q`
Expected: FAIL — `manager.harvested == []`, because `_harvest_before_kill` still looks for `list_live` and never calls `harvest_session_now`.

- [ ] **Step 3: Replace `_harvest_before_kill`**

In `app/api/agent_sessions.py`, replace the whole function:

```python
async def _harvest_before_kill(manager: Any, session_id: str) -> None:
    """Best-effort artifact harvest on `DELETE /api/v1/sessions/{id}`, run
    BEFORE `manager.kill()` tears the sandbox down (the handle is only
    reachable while the session is still live).

    Delegates to `ChatManager.harvest_session_now` — the SAME helper the
    turn-end harvest runs (spec 2026-09-15). That is what makes the two paths
    agree on the three things this route used to get wrong on its own:
    artifacts belong to the SESSION's creator (not the agent's owner, and not
    the deleting actor), an engine-backed handle is read through the engine
    adapter rather than skipped, and the remaining per-session budget is
    respected instead of a fresh per-call cap.

    No-ops (never raises) when the manager has no such helper — a fake or a
    manager shape that predates it — or when the helper itself fails.
    """
    harvest = getattr(manager, "harvest_session_now", None)
    if harvest is None:
        return
    try:
        await harvest(session_id)
    except Exception:
        logger.exception("delete_session: artifact harvest failed for %s", session_id)
```

and change the call site inside `delete_session` from:

```python
        await _harvest_before_kill(manager, session_id, principal.agent)
```

to:

```python
        await _harvest_before_kill(manager, session_id)
```

- [ ] **Step 4: Drop the now-dead import**

`caps_from_manager` and `harvest_session_artifacts` were imported inside the old function body, so nothing at module scope changes — but confirm no stale reference is left:

```bash
grep -n "caps_from_manager\|harvest_session_artifacts" app/api/agent_sessions.py
```

Expected: no output. If either name still appears in this file, delete that line — the helper owns both now.

- [ ] **Step 5: Run the tests and verify they pass**

Run: `.venv/bin/pytest tests/test_agent_sessions_api.py -q`
Expected: PASS.

- [ ] **Step 6: Run the impacted lane**

Run: `.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`
Expected: PASS. `tests/test_agent_artifacts_api.py` exercises the delete-time harvest too — read any failure there carefully rather than adjusting the assertion.

- [ ] **Step 7: Commit**

```bash
git add app/api/agent_sessions.py tests/test_agent_sessions_api.py
git commit -m "fix(api): session delete harvests through the shared helper, attributing to the creator"
```

---

### Task 5: audit `agent_id`, the stale doc sentence, and the CHANGELOG fragment

**Files:**
- Modify: `app/api/agent_sessions.py` (the three `log_safe` calls in `post_session_message`, `cancel_session`, `delete_session`)
- Modify: `tests/test_documentation_api_triple_surface.py:593-614` (`_AGENT_SESSION_REASON` — conditional, see Step 5)
- Create: `changelog.d/agentless-sessions-v1.md`
- Test: `tests/test_agent_sessions_api.py`

**Interfaces:**
- Consumes: `SessionRuntimePrincipal.session.agent_id` (Task 1) — nullable.
- Produces: `agent.session.message` / `.cancel` / `.delete` audit rows carrying `params["agent_id"]`; `.message` keeps `params["chars"]`.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_agent_sessions_api.py`:

```python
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
    """`log_safe` policy, pinned at this route: a broken audit trail is a gap
    in the record, never a failed cancel."""
    import app.api.agent_sessions as agent_sessions

    manager = _HarvestSpyManager()
    _patch_manager(monkeypatch, manager)
    sid = _create_agentless_session()

    def _boom(**kwargs):
        raise RuntimeError("audit backend down")

    monkeypatch.setattr(agent_sessions, "log_safe", _boom)

    r = env["client"].post(f"/api/v1/sessions/{sid}/cancel", json={}, headers=_auth(env["owner_token"]))

    assert r.status_code == 202, r.text
    assert manager.cancelled == [sid]
```

Note: `log_safe` swallows its own exceptions, so `monkeypatch.setattr` replacing it with a raiser is what actually tests the route's tolerance; if the route ever stops routing through `log_safe`, this test fails — which is the point.

- [ ] **Step 2: Run the tests and verify they fail**

Run: `.venv/bin/pytest tests/test_agent_sessions_api.py -k audit -x -q`
Expected: FAIL with `KeyError: 'agent_id'` — the three audit calls do not write that param yet. (`test_an_audit_failure_does_not_fail_the_mutation` passes already; keep it as a pin.)

- [ ] **Step 3: Add `agent_id` to the three audit calls**

In `app/api/agent_sessions.py`, in `post_session_message`:

```python
    log_safe(
        user_id=principal.user["id"],
        action="agent.session.message",
        resource=f"session:{session_id}",
        params={"chars": len(effective_input), "agent_id": principal.session.agent_id},
    )
```

in `cancel_session`:

```python
    log_safe(
        user_id=principal.user["id"],
        action="agent.session.cancel",
        resource=f"session:{session_id}",
        params={"agent_id": principal.session.agent_id},
    )
```

and in `delete_session`:

```python
    log_safe(
        user_id=principal.user["id"],
        action="agent.session.delete",
        resource=f"session:{session_id}",
        params={"agent_id": principal.session.agent_id},
    )
```

`principal.session.agent_id` — not `principal.agent` — deliberately: the param must be present and `null` for an agent-less session, not absent. `user_id` stays `principal.user["id"]` on all three: the DELETING principal remains the audit actor even though the harvest now attributes the files to the session's creator. Those are two different questions and the spec answers them differently on purpose.

- [ ] **Step 4: Run the tests and verify they pass**

Run: `.venv/bin/pytest tests/test_agent_sessions_api.py -q`
Expected: PASS.

- [ ] **Step 5: Correct the stale `_AGENT_SESSION_REASON` sentence (conditional)**

The spec asks for this because `agnes chat --session <id>`'s `_resume_session` calls `GET /api/v1/sessions/{id}`. That CLI code arrives with the `--session` work; check whether it is on your base first:

```bash
grep -rn "_resume_session" cli/ | head
```

**If that prints nothing**, the claim in `_AGENT_SESSION_REASON` is still true on this base — leave the file untouched and say so in the PR body ("the `_AGENT_SESSION_REASON` correction rides the branch that adds `agnes chat --session`; `_resume_session` is not on this base").

**If it prints a match**, replace the final sentence of `_AGENT_SESSION_REASON` in `tests/test_documentation_api_triple_surface.py`:

```python
    "this group `agnes chat` genuinely never calls is `GET "
    "/api/v1/sessions/{session_id}` (read back state + full history) — the "
    "REPL renders its own live transcript from the SSE stream as it "
    "arrives and never re-fetches history from the server, so that really "
    "is CLI-unreached, unlike its three siblings above."
```

with:

```python
    "`agnes chat --session <id>` additionally GETs `GET "
    "/api/v1/sessions/{session_id}` to read back state + history when "
    "resuming a conversation it did not start, so all four routes in this "
    "group now have a CLI caller — the group stays non-`_COHORT` purely on "
    "the 'a REPL is not four one-shot subcommands, and there is still no "
    "MCP analogue' reasoning above."
```

Match the exact surrounding string fragments in the file before editing; the concatenated literal must stay syntactically valid.

- [ ] **Step 6: Write the CHANGELOG fragment**

Create `changelog.d/agentless-sessions-v1.md`:

```markdown
### Fixed
- **A conversation that runs without an agent profile can now be resumed
  through the v1 session API.** Its creator can stream a turn, read the
  history, cancel, delete and list artifacts on `/api/v1/sessions/{id}*`,
  where every one of those routes previously answered `404` — the case that
  made Slack DMs and older web conversations visible in `agnes chat
  sessions` but impossible to open. Everyone else still gets the same `404` a
  nonexistent id gets; co-sessions and agent tokens stay out; a memory write
  answers `409 no_agent`.
- **Deleting a session now harvests its output files the same way the end of
  a turn does** — attributed to whoever created the session (previously the
  agent's owner, which mis-filed files on a shared agent), reading an
  engine-backed sandbox through the engine adapter instead of skipping it,
  and honoring what the session has already harvested.
```

- [ ] **Step 7: Run the full verification loop**

```bash
python scripts/verify_syncmap.py
.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q
.venv/bin/pytest tests/ connectors/ --lane fast --tb=short -n auto -q
```

Expected: `verify_syncmap.py` clean (the fragment satisfies its changelog row; no `ResourceType`, no new CLI scope flag, no connector change). Both lanes PASS. Fix anything your diff caused; for an unrelated failure, confirm with `git stash` that it reproduces on a clean branch and note it in the PR body.

- [ ] **Step 8: Commit**

```bash
git add app/api/agent_sessions.py tests/test_agent_sessions_api.py changelog.d/agentless-sessions-v1.md
# add tests/test_documentation_api_triple_surface.py too, if Step 5 applied
git commit -m "feat(api): audit agent_id on the v1 session mutations"
```

---

## Out of scope (from the spec — do not implement)

- Co-sessions through the v1 routes.
- Restoring an archived session; `remember` on an agent-less session beyond the `409`.
- The approvals attended-ness change (it belongs to the approvals spec). Today, over the v1 SSE route, an agent-less `API`-origin session gets an immediate unattended **deny** and a `WEB`/`SLACK_DM`-origin one parks until the approval timeout and then denies — both denials, which is why deferring is safe.
- The consumer-side doc edits the spec lists (`docs/cli-chat-jsonl.md`, `clients/macos/README.md`, the CLI `--session` 404 hint): those files/strings do not exist on this base — they arrive with the branch that adds `agnes chat --session`. Only the `_AGENT_SESSION_REASON` sentence is in reach here, and only conditionally (Task 5, Step 5).
