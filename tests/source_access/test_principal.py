from __future__ import annotations

import hashlib
import types
import uuid

import pytest

from app.auth.session_principal import AgentPrincipal, DataAppViewerPrincipal, SessionPrincipal
from src.source_access.principal import PassthroughHuman, resolve_passthrough_human
from src.source_access.refusals import SourceAccessRefusal

_HUMAN_IDS = {"owner", "caller", "viewer", "c"}


@pytest.fixture(autouse=True)
def _human_rows(request, monkeypatch):
    if "auth_env" in request.fixturenames:
        return
    from src.source_access import principal

    monkeypatch.setattr(
        principal,
        "_users_row",
        lambda uid: {"id": uid, "email": f"{uid}@example.com", "kind": "human"} if uid in _HUMAN_IDS else None,
    )


def test_plain_user_dict_resolves_to_that_user():
    assert resolve_passthrough_human(
        {"id": "u1", "email": "u1@example.com", "name": "U", "kind": "human"}
    ) == PassthroughHuman(user_id="u1", email="u1@example.com")


def test_agent_run_by_its_owner_resolves_to_owner():
    p = AgentPrincipal(
        session_id="s",
        agent_id="a",
        owner_user_id="owner",
        owner_email="owner@example.com",
        intersection={},
        caller_user_id="owner",
        caller_email="owner@example.com",
    )
    assert resolve_passthrough_human(p) == PassthroughHuman(user_id="owner", email="owner@example.com")


@pytest.mark.parametrize("caller_user_id", [None, ""])
def test_agent_without_a_caller_refuses_never_falls_back_to_owner(caller_user_id):
    p = AgentPrincipal(
        session_id="s",
        agent_id="a",
        owner_user_id="owner",
        owner_email="owner@example.com",
        intersection={},
        caller_user_id=caller_user_id,
        caller_email="owner@example.com",
    )
    with pytest.raises(SourceAccessRefusal) as exc:
        resolve_passthrough_human(p)
    assert exc.value.reason == "principal_unresolvable"


def test_agent_caller_without_email_refuses():
    p = AgentPrincipal(
        session_id="s",
        agent_id="a",
        owner_user_id="owner",
        owner_email="owner@example.com",
        intersection={},
        caller_user_id="c",
        caller_email=None,
    )
    with pytest.raises(SourceAccessRefusal) as exc:
        resolve_passthrough_human(p)
    assert exc.value.reason == "principal_unresolvable"
    assert exc.value.user_id == "c"


def test_shared_agent_resolves_to_the_caller_never_the_owner():
    p = AgentPrincipal(
        session_id="s",
        agent_id="a",
        owner_user_id="owner",
        owner_email="owner@example.com",
        intersection={},
        caller_user_id="caller",
        caller_email="caller@example.com",
    )
    assert resolve_passthrough_human(p) == PassthroughHuman(user_id="caller", email="caller@example.com")


def test_data_app_viewer_resolves_to_viewer_never_owner():
    p = DataAppViewerPrincipal(
        slug="app",
        app_id="app-1",
        owner_user_id="owner",
        owner_email="owner@example.com",
        viewer_user_id="viewer",
        viewer_email="viewer@example.com",
        intersection={},
    )
    assert resolve_passthrough_human(p) == PassthroughHuman(user_id="viewer", email="viewer@example.com")


def test_co_session_is_unresolvable():
    p = SessionPrincipal(
        session_id="s",
        participant_user_ids=["u1", "u2"],
        participant_emails=["u1@example.com", "u2@example.com"],
        intersection={},
    )
    with pytest.raises(SourceAccessRefusal) as exc:
        resolve_passthrough_human(p)
    assert exc.value.reason == "principal_unresolvable"


@pytest.mark.parametrize(
    "user",
    [None, "u1", {"id": "u1"}, {"email": "u1@example.com"}, {"id": "", "email": "u1@example.com"}, object()],
)
def test_anything_else_is_unresolvable(user):
    with pytest.raises(SourceAccessRefusal) as exc:
        resolve_passthrough_human(user)
    assert exc.value.reason == "principal_unresolvable"


class _FakeURL:
    def __init__(self, path):
        self.path = path


class _FakeRequest:
    def __init__(self, path):
        self.url = _FakeURL(path)
        self.headers = {}
        self.client = None
        self.state = types.SimpleNamespace()


@pytest.fixture
def auth_env(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")
    from src.db import get_system_db
    from src.repositories.users import UserRepository

    conn = get_system_db()
    UserRepository(conn).create(id="u1", email="owner@test.com", name="Owner")
    conn.close()
    return {"id": "u1", "email": "owner@test.com"}


def _mint_pat(*, typ="pat", scope=None, agent_id=None, expires_delta=None):
    from datetime import UTC, datetime

    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    claims = {}
    if scope:
        claims["scope"] = scope
    if agent_id:
        claims["agent_id"] = agent_id
    jwt_token = create_access_token(
        user_id="u1",
        email="owner@test.com",
        token_id=token_id,
        typ=typ,
        expires_delta=expires_delta,
        omit_exp=expires_delta is None,
        extra_claims=claims,
    )
    access_token_repo().create(
        id=token_id,
        user_id="u1",
        name=scope or "pat",
        token_hash=hashlib.sha256(jwt_token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        expires_at=None if expires_delta is None else datetime.now(UTC) + expires_delta,
        **({"agent_id": agent_id} if agent_id else {}),
    )
    return jwt_token


def _resolve(token, path, **kw):
    from app.auth.pat_resolver import resolve_token_to_user

    user, reason = resolve_token_to_user(None, token, _FakeRequest(path), **kw)
    assert reason is None, reason
    assert isinstance(user, dict)
    return user


def _assert_unresolvable(user, user_id="u1"):
    with pytest.raises(SourceAccessRefusal) as exc:
        resolve_passthrough_human(user)
    assert exc.value.reason == "principal_unresolvable"
    assert exc.value.user_id == user_id


def test_plain_user_pat_resolves_to_its_owner(auth_env):
    user = _resolve(_mint_pat(), "/api/query")
    assert resolve_passthrough_human(user) == PassthroughHuman(user_id="u1", email="owner@test.com")


def test_owner_mode_data_app_service_token_is_unresolvable(auth_env):
    from src.repositories import data_apps_repo

    data_apps_repo().create(slug="demo", name="Demo", owner_user_id="u1")
    user = _resolve(_mint_pat(scope="data-app:demo"), "/api/query")
    assert user["id"] == "u1"
    _assert_unresolvable(user)


def test_data_app_git_token_is_unresolvable(auth_env):
    user = _resolve(_mint_pat(scope="data-app-git:demo"), "/api/query", allow_data_app_git_scope=True)
    _assert_unresolvable(user)


def test_data_app_preview_token_is_unresolvable(auth_env):
    from datetime import timedelta

    user = _resolve(
        _mint_pat(scope="data-app-preview:demo", expires_delta=timedelta(minutes=30)),
        "/api/query",
        allow_data_app_preview_scope=True,
    )
    _assert_unresolvable(user)


def test_agent_pat_is_unresolvable_even_without_get_current_user_stamp(auth_env):
    from src.repositories import agents_repo

    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id="u1", name="A", slug="a-" + agent_id[:8])
    user = _resolve(_mint_pat(typ="agent_pat", agent_id=agent_id), "/api/v1/agents/")
    assert "token_type" not in user
    _assert_unresolvable(user)


def test_agent_pat_stamped_by_get_current_user_is_unresolvable():
    _assert_unresolvable({"id": "u1", "email": "owner@test.com", "kind": "human", "token_type": "agent_pat"})


@pytest.mark.parametrize(
    "row",
    [
        {"id": "sched", "email": "scheduler@system.local", "kind": "system"},
        {"id": "sched", "email": "scheduler@system.local", "kind": "human"},
        {"id": "sched", "email": "memory-curator@system.local", "kind": "system"},
        {"id": "sched", "email": "bot@service.local", "kind": "service"},
    ],
)
def test_system_and_service_identities_are_unresolvable(row):
    _assert_unresolvable(row, user_id="sched")


def test_keboola_storage_token_header_user_is_unresolvable():
    _assert_unresolvable({"id": "u1", "email": "u1@example.com", "kind": "human", "token_type": "keboola_token"})


def test_view_as_never_reads_with_the_target_credential():
    from app.auth.view_as import ViewAsTicket, reset_for_request, set_active_for_request

    ticket = ViewAsTicket(
        viewer_user_id="admin", viewer_email="admin@example.com", target_user_id="u1", target_email="u1@example.com"
    )
    token = set_active_for_request(ticket)
    try:
        _assert_unresolvable({"id": "u1", "email": "u1@example.com", "kind": "human"}, user_id="admin")
    finally:
        reset_for_request(token)


def test_view_as_ticket_with_a_bearer_pat_is_refused_too():
    from app.auth.view_as import ViewAsTicket, reset_for_request, set_active_for_request

    ticket = ViewAsTicket(
        viewer_user_id="admin", viewer_email="admin@example.com", target_user_id="u1", target_email="u1@example.com"
    )
    token = set_active_for_request(ticket)
    try:
        _assert_unresolvable(
            {"id": "admin", "email": "admin@example.com", "kind": "human", "token_type": "pat", "pat_kind": "pat"},
            user_id="admin",
        )
    finally:
        reset_for_request(token)


def test_kind_none_is_looked_up_like_a_missing_key(monkeypatch):
    from src.source_access import principal

    monkeypatch.setattr(
        principal, "_users_row", lambda uid: {"id": uid, "email": "bot@service.local", "kind": "service"}
    )
    _assert_unresolvable({"id": "u1", "email": "u1@example.com", "kind": None})


@pytest.mark.parametrize(
    "user",
    [
        {"id": "u1", "email": "u1@example.com"},
        AgentPrincipal(
            session_id="s",
            agent_id="a",
            owner_user_id="o",
            owner_email="o@example.com",
            intersection={},
            caller_user_id="c",
            caller_email="c@example.com",
        ),
        DataAppViewerPrincipal(
            slug="app",
            app_id="app-1",
            owner_user_id="o",
            owner_email="o@example.com",
            viewer_user_id="viewer",
            viewer_email="viewer@example.com",
            intersection={},
        ),
    ],
)
def test_failing_user_lookup_is_an_error_never_acceptance(monkeypatch, user):
    from src.source_access import principal

    def broken(uid):
        raise RuntimeError("users table unreachable")

    monkeypatch.setattr(principal, "_users_row", broken)
    with pytest.raises(RuntimeError):
        resolve_passthrough_human(user)
