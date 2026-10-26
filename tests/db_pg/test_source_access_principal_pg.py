from __future__ import annotations

import types

import pytest

from src.source_access.principal import PassthroughHuman, resolve_passthrough_human
from src.source_access.refusals import SourceAccessRefusal

pytestmark = pytest.mark.pg_only

_SECRET = "test-secret-key-minimum-32-characters!!"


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
def pg_env(state_backend, tmp_path, monkeypatch):
    if state_backend != "pg":
        pytest.skip("service accounts and system identities carry users.kind only on Postgres")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", _SECRET)
    from src.repositories import users_repo

    users_repo().create(id="human-1", email="human@example.com", name="Human")
    return state_backend


def _resolve(token, path="/api/query"):
    from app.auth.pat_resolver import resolve_token_to_user

    user, reason = resolve_token_to_user(None, token, _FakeRequest(path))
    assert reason is None, reason
    assert isinstance(user, dict)
    return user


def _mint_pat(user_id, email):
    from app.api.tokens import CreateTokenRequest, mint_pat

    return mint_pat(user_id, email, CreateTokenRequest(name="t")).token


def _refused(user, user_id):
    with pytest.raises(SourceAccessRefusal) as exc:
        resolve_passthrough_human(user)
    assert exc.value.reason == "principal_unresolvable"
    assert exc.value.user_id == user_id


def test_service_account_pat_is_refused(pg_env):
    from src.repositories import users_repo

    users_repo().create_service_account(id="svc-1", email="ci-bot@service.local", name="CI bot")
    user = _resolve(_mint_pat("svc-1", "ci-bot@service.local"))
    assert user["kind"] == "service"
    _refused(user, "svc-1")


def test_semantic_drafter_broker_session_is_refused(pg_env):
    from app.auth.jwt import create_access_token
    from app.auth.system_users import ensure_semantic_drafter_user

    drafter = ensure_semantic_drafter_user()
    token = create_access_token(
        user_id=drafter["id"], email=drafter["email"], extra_claims={"scope": "chat", "chat_session_id": "s1"}
    )
    user = _resolve(token)
    _refused(user, drafter["id"])


def test_human_session_is_accepted(pg_env):
    from app.auth.jwt import create_access_token

    user = _resolve(create_access_token("human-1", "human@example.com"))
    assert user["kind"] == "human"
    assert resolve_passthrough_human(user) == PassthroughHuman(user_id="human-1", email="human@example.com")


def test_human_pat_is_accepted(pg_env):
    user = _resolve(_mint_pat("human-1", "human@example.com"))
    assert resolve_passthrough_human(user) == PassthroughHuman(user_id="human-1", email="human@example.com")


def test_dict_without_kind_is_judged_by_its_users_row(pg_env):
    from src.repositories import users_repo

    users_repo().create_service_account(id="svc-2", email="etl@service.local", name="ETL")
    _refused({"id": "svc-2", "email": "etl@service.local"}, "svc-2")
    assert resolve_passthrough_human({"id": "human-1", "email": "human@example.com"}) == PassthroughHuman(
        user_id="human-1", email="human@example.com"
    )
    _refused({"id": "ghost", "email": "ghost@example.com"}, "ghost")


def _agent(caller_id, caller_email):
    from app.auth.session_principal import AgentPrincipal

    return AgentPrincipal(
        session_id="s",
        agent_id="a",
        owner_user_id="human-1",
        owner_email="human@example.com",
        intersection={},
        caller_user_id=caller_id,
        caller_email=caller_email,
    )


def _viewer(viewer_id, viewer_email):
    from app.auth.session_principal import DataAppViewerPrincipal

    return DataAppViewerPrincipal(
        slug="app",
        app_id="app-1",
        owner_user_id="human-1",
        owner_email="human@example.com",
        viewer_user_id=viewer_id,
        viewer_email=viewer_email,
        intersection={},
    )


def test_agent_driven_by_a_service_account_is_refused(pg_env):
    from src.repositories import users_repo

    users_repo().create_service_account(id="svc-3", email="agent-bot@service.local", name="Bot")
    _refused(_agent("svc-3", "agent-bot@service.local"), "svc-3")


def test_agent_driven_by_a_system_identity_is_refused(pg_env):
    from app.auth.system_users import ensure_semantic_drafter_user

    drafter = ensure_semantic_drafter_user()
    _refused(_agent(drafter["id"], drafter["email"]), drafter["id"])


def test_agent_caller_without_a_users_row_is_refused(pg_env):
    _refused(_agent("ghost", "ghost@example.com"), "ghost")


def test_data_app_viewer_service_account_is_refused(pg_env):
    from src.repositories import users_repo

    users_repo().create_service_account(id="svc-4", email="viewer-bot@service.local", name="Bot")
    _refused(_viewer("svc-4", "viewer-bot@service.local"), "svc-4")


def test_human_agent_caller_and_viewer_are_accepted(pg_env):
    expected = PassthroughHuman(user_id="human-1", email="human@example.com")
    assert resolve_passthrough_human(_agent("human-1", "human@example.com")) == expected
    assert resolve_passthrough_human(_viewer("human-1", "human@example.com")) == expected


def test_kind_none_dict_is_judged_by_its_users_row(pg_env):
    from src.repositories import users_repo

    users_repo().create_service_account(id="svc-5", email="nk@service.local", name="NK")
    _refused({"id": "svc-5", "email": "nk@service.local", "kind": None}, "svc-5")
