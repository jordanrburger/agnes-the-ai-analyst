from __future__ import annotations

import hashlib
import uuid
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token
from app.auth.session_principal import AgentPrincipal, DataAppViewerPrincipal, SessionPrincipal

DENIED = {"detail": {"code": "chat_access_denied"}}
NOT_FOUND = {"detail": {"code": "agent_not_found"}}
CREATION_ROUTES = ("responses", "sessions")
SUCCESS_STATUS = {"responses": 200, "sessions": 201}


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class _FakeManager:
    def __init__(self) -> None:
        self.created: list[str] = []

    async def create_session(self, *, user_email, surface, agent_id=None, **kwargs):
        from src.repositories import chat_session_repo

        self.created.append(user_email)
        return chat_session_repo().create_session(user_email=user_email, surface=surface, agent_id=agent_id)


@pytest.fixture
def env(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")

    from src.db import SYSTEM_ADMIN_GROUP, get_system_db
    from src.repositories import agents_repo, resource_grants_repo, user_group_members_repo, user_groups_repo
    from src.repositories.users import UserRepository

    conn = get_system_db()
    users = {
        "owner": ("owner1", "owner@test.com"),
        "grantee": ("grantee1", "grantee@test.com"),
        "stranger": ("stranger1", "stranger@test.com"),
        "admin": ("admin1", "admin@test.com"),
    }
    for uid, email in users.values():
        UserRepository(conn).create(id=uid, email=email, name=uid)
    conn.close()

    admin_group = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
    user_group_members_repo().add_member("admin1", admin_group["id"], source="system_seed")

    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id="owner1", name="Support Bot", slug="support-bot")
    deleted_id = str(uuid.uuid4())
    agents_repo().create(id=deleted_id, owner_user_id="owner1", name="Gone Bot", slug="gone-bot")
    agents_repo().soft_delete(deleted_id)

    share = user_groups_repo().create(name="agent-share", description="t", created_by="t")
    user_group_members_repo().add_member("grantee1", share["id"], source="admin", added_by="t")
    resource_grants_repo().create(share["id"], "agent", agent_id, assigned_by="owner1")
    resource_grants_repo().create(share["id"], "agent", deleted_id, assigned_by="owner1")

    chatters = user_groups_repo().create(name="chatters", description="t", created_by="t")
    resource_grants_repo().create(chatters["id"], "chat", "chat", assigned_by="t")

    def grant_chat(role: str) -> None:
        user_group_members_repo().add_member(users[role][0], chatters["id"], source="admin", added_by="t")

    manager = _FakeManager()
    run_calls: list[str] = []

    async def _fake_run_one_shot(mgr, *, user_email, agent_id, prompt, timeout_s, **_kwargs):
        run_calls.append(user_email)
        return {"chat_id": "chat-1", "answer": "ok", "timed_out": False, "turn_ended": True, "error": None}

    from app.api import agent_runtime, agent_sessions

    monkeypatch.setattr(agent_runtime, "run_one_shot", _fake_run_one_shot)
    monkeypatch.setattr(agent_runtime, "get_current_chat_manager", lambda: object())
    monkeypatch.setattr(agent_sessions, "get_current_chat_manager", lambda: manager)

    return {
        "client": TestClient(shared_app),
        "tokens": {role: create_access_token(uid, email) for role, (uid, email) in users.items()},
        "agent_id": agent_id,
        "deleted_id": deleted_id,
        "grant_chat": grant_chat,
        "manager": manager,
        "run_calls": run_calls,
    }


def _create(env, route: str, slug: str, token: str, *, background: bool = False):
    body = {"input": "hi", "background": background} if route == "responses" else {}
    return env["client"].post(f"/api/v1/agents/{slug}/{route}", json=body, headers=_auth(token))


def _assert_nothing_started(env) -> None:
    from src.repositories import jobs_repo

    assert env["manager"].created == []
    assert env["run_calls"] == []
    assert jobs_repo().list(kind="agent_response") == []


def _target(env, caller: str, target: str) -> str:
    if target == "existing":
        return "support-bot" if caller == "owner" else env["agent_id"]
    if target == "deleted":
        return "gone-bot" if caller == "owner" else env["deleted_id"]
    return "no-such-agent"


MATRIX = [
    (caller, target, chat)
    for caller in ("owner", "grantee", "stranger")
    for target in ("existing", "missing", "deleted")
    for chat in (True, False)
]


@pytest.mark.parametrize("route", CREATION_ROUTES)
@pytest.mark.parametrize(("caller", "target", "chat"), MATRIX)
def test_creation_matrix(env, route, caller, target, chat):
    if chat:
        env["grant_chat"](caller)
    r = _create(env, route, _target(env, caller, target), env["tokens"][caller])

    if not chat:
        assert r.status_code == 403, r.text
        assert r.json() == DENIED
        _assert_nothing_started(env)
    elif target == "existing" and caller in ("owner", "grantee"):
        assert r.status_code == SUCCESS_STATUS[route], r.text
    else:
        assert r.status_code == 404, r.text
        assert r.json() == NOT_FOUND
        _assert_nothing_started(env)


@pytest.mark.parametrize("route", CREATION_ROUTES)
@pytest.mark.parametrize("chat", [True, False])
def test_grantee_addressing_by_owner_slug(env, route, chat):
    if chat:
        env["grant_chat"]("grantee")
    r = _create(env, route, "support-bot", env["tokens"]["grantee"])
    if chat:
        assert (r.status_code, r.json()) == (404, NOT_FOUND)
    else:
        assert (r.status_code, r.json()) == (403, DENIED)
    _assert_nothing_started(env)


@pytest.mark.parametrize("chat", [True, False])
def test_background_refusal_enqueues_no_job(env, chat):
    if chat:
        env["grant_chat"]("stranger")
    r = _create(env, "responses", "no-such-agent", env["tokens"]["stranger"], background=True)
    assert r.status_code == (404 if chat else 403)
    _assert_nothing_started(env)


def _agent_pat(env, agent_id: str, *, register: bool = True) -> str:
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token(
        user_id="owner1",
        email="owner@test.com",
        token_id=token_id,
        typ="agent_pat",
        extra_claims={"agent_id": agent_id},
    )
    if register:
        access_token_repo().create(
            id=token_id,
            user_id="owner1",
            name="agent-pat",
            token_hash=hashlib.sha256(token.encode()).hexdigest(),
            prefix=token_id.replace("-", "")[:8],
            agent_id=agent_id,
        )
    return token


def _run_list(env, slug: str, token: str):
    return env["client"].get(f"/api/v1/agents/{slug}/runs", headers=_auth(token))


@pytest.mark.parametrize("route", CREATION_ROUTES)
@pytest.mark.parametrize("chat", [True, False])
def test_agent_pat_precedence(env, route, chat):
    from src.repositories import agents_repo

    if chat:
        env["grant_chat"]("owner")
    second_id = str(uuid.uuid4())
    agents_repo().create(id=second_id, owner_user_id="owner1", name="Second", slug="second-bot")

    matching = _agent_pat(env, env["agent_id"])
    r = _create(env, route, "support-bot", matching)
    if chat:
        assert r.status_code == SUCCESS_STATUS[route], r.text
    else:
        assert (r.status_code, r.json()) == (403, DENIED)

    wrong = _agent_pat(env, second_id)
    r = _create(env, route, "support-bot", wrong)
    assert (r.status_code, r.json()) == (403, {"detail": {"code": "agent_pat_wrong_agent"}})

    r = _create(env, route, "no-such-agent", matching)
    assert (r.status_code, r.json()) == (404, NOT_FOUND)
    listed = _run_list(env, "no-such-agent", matching)
    assert (listed.status_code, listed.json()) == (r.status_code, r.json())

    r = _create(env, route, "gone-bot", matching)
    assert (r.status_code, r.json()) == (404, NOT_FOUND)

    unregistered = _agent_pat(env, env["agent_id"], register=False)
    r = _create(env, route, "no-such-agent", unregistered)
    listed = _run_list(env, "no-such-agent", unregistered)
    assert r.status_code == 401
    assert (r.status_code, r.json()) == (listed.status_code, listed.json())


@pytest.mark.parametrize("route", CREATION_ROUTES)
def test_revoked_agent_pat_is_unauthenticated(env, route):
    from src.repositories import access_token_repo

    token = _agent_pat(env, env["agent_id"])
    token_id = next(t["id"] for t in access_token_repo().list_for_user("owner1") if t.get("agent_id"))
    access_token_repo().revoke(token_id)
    r = _create(env, route, "no-such-agent", token)
    assert r.status_code == 401
    _assert_nothing_started(env)


@pytest.mark.parametrize("route", CREATION_ROUTES)
def test_pat_for_deleted_agent_keeps_runtime_answer(env, route):
    token = _agent_pat(env, env["deleted_id"])
    r = _create(env, route, "gone-bot", token)
    listed = _run_list(env, "gone-bot", token)
    assert (r.status_code, r.json()) == (listed.status_code, listed.json())
    assert r.json() != DENIED


def _restricted_principals():
    return [
        SessionPrincipal(
            session_id="s",
            participant_user_ids=["u1", "u2"],
            participant_emails=["a@example.com", "b@example.com"],
            intersection={},
        ),
        AgentPrincipal(
            session_id="s",
            agent_id="a",
            owner_user_id="owner1",
            owner_email="owner@test.com",
            intersection={},
        ),
        DataAppViewerPrincipal(
            slug="app",
            app_id="app-1",
            owner_user_id="owner1",
            owner_email="owner@test.com",
            viewer_user_id="stranger1",
            viewer_email="stranger@test.com",
            intersection={},
        ),
    ]


@pytest.mark.parametrize("principal", _restricted_principals(), ids=lambda p: type(p).__name__)
def test_restricted_principals_unchanged(env, principal):
    from app.api.agent_runtime import require_agent_creation_principal, require_agent_runtime_principal

    for dependency in (require_agent_runtime_principal, require_agent_creation_principal):
        with pytest.raises(HTTPException) as exc:
            dependency(slug="no-such-agent", request=MagicMock(), user=principal, conn=None)
        assert exc.value.status_code == 403
        assert exc.value.detail == {"code": "agent_runtime_requires_owner_credential"}


def test_creation_dependency_reraises_other_errors_unchanged(env, monkeypatch):
    from app.api import agent_runtime

    original = HTTPException(status_code=404, detail={"code": "something_else"})

    def _raise(*args, **kwargs):
        raise original

    monkeypatch.setattr(agent_runtime, "require_agent_runtime_principal", _raise)
    request = MagicMock()
    monkeypatch.setattr(agent_runtime, "agent_id_from_request", lambda _r: None)
    with pytest.raises(HTTPException) as exc:
        agent_runtime.require_agent_creation_principal(slug="x", request=request, user={"id": "stranger1"}, conn=None)
    assert exc.value is original


@pytest.mark.parametrize("route", CREATION_ROUTES)
def test_admin_has_effective_chat_access_and_still_cannot_run_foreign_agents(env, route):
    for slug in (env["agent_id"], "support-bot", "no-such-agent"):
        r = _create(env, route, slug, env["tokens"]["admin"])
        assert (r.status_code, r.json()) == (404, NOT_FOUND)
    _assert_nothing_started(env)


@pytest.mark.parametrize("route", CREATION_ROUTES)
def test_admin_with_paused_elevation_and_no_grant_is_denied(env, route):
    from app.auth.elevation import ELEVATION_COOKIE, PAUSED

    env["client"].cookies.set(ELEVATION_COOKIE, PAUSED)
    r = _create(env, route, "no-such-agent", env["tokens"]["admin"])
    assert (r.status_code, r.json()) == (403, DENIED)
    _assert_nothing_started(env)


def test_admin_usage_fallback_preserved(env):
    r = env["client"].get(f"/api/v1/agents/{env['agent_id']}/usage", headers=_auth(env["tokens"]["admin"]))
    assert r.status_code == 200, r.text


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("get", "/api/v1/agents/{slug}/usage", None),
        ("get", "/api/v1/agents/{slug}/runs", None),
        ("get", "/api/v1/agents/{slug}/runs/r1", None),
        ("post", "/api/v1/agents/{slug}/runs/r1/acknowledge", {}),
        ("post", "/api/v1/agents/{slug}/runs/r1/outcome", {"result": "success", "kind": "custom"}),
    ],
)
@pytest.mark.parametrize("target", ["missing", "foreign"])
def test_read_and_run_routes_keep_agent_not_found(env, method, path, body, target):
    slug = "no-such-agent" if target == "missing" else env["agent_id"]
    kwargs = {"headers": _auth(env["tokens"]["stranger"])}
    if body is not None:
        kwargs["json"] = body
    r = getattr(env["client"], method)(path.format(slug=slug), **kwargs)
    assert (r.status_code, r.json()) == (404, NOT_FOUND)
