from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import app.chat.artifact_delegation_guard as guard


def _repo(monkeypatch, session):
    from src import repositories

    monkeypatch.setattr(repositories, "chat_session_repo", lambda: SimpleNamespace(get_session=lambda sid: session))


@pytest.mark.parametrize("profile", ["artifact-discuss", "artifact-companion"])
def test_an_artifact_profile_session_is_an_artifact_conversation(monkeypatch, profile):
    _repo(monkeypatch, SimpleNamespace(profile=profile))
    assert guard.session_is_artifact_conversation("s1") is True


def test_an_ordinary_session_is_not(monkeypatch):
    _repo(monkeypatch, SimpleNamespace(profile=None))
    assert guard.session_is_artifact_conversation("s1") is False
    assert guard.session_is_artifact_conversation(None) is False


def test_a_failed_lookup_fails_closed(monkeypatch):
    from src import repositories

    def boom():
        raise RuntimeError("db down")

    monkeypatch.setattr(repositories, "chat_session_repo", boom)
    assert guard.session_is_artifact_conversation("s1") is True


def test_deny_raises_403_for_an_artifact_session(monkeypatch):
    _repo(monkeypatch, SimpleNamespace(profile="artifact-companion"))
    request = SimpleNamespace(state=SimpleNamespace(chat_session_id="s1"))
    with pytest.raises(HTTPException) as err:
        guard.deny_in_artifact_conversation(request)
    assert err.value.status_code == 403
    assert err.value.detail["code"] == "not_available_in_artifact_conversation"


def test_agent_ask_is_hidden_from_an_artifact_conversation():
    from app.api.mcp.tools_generator import _delegation_hidden_tool_names

    assert _delegation_hidden_tool_names(lambda: True) == {"agent_ask"}
    assert _delegation_hidden_tool_names(lambda: False) == set()
    assert _delegation_hidden_tool_names(None) == set()

    def boom():
        raise RuntimeError("x")

    assert _delegation_hidden_tool_names(boom) == {"agent_ask"}


def _ensure_chat_session(session_id: str, email: str) -> None:
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    chat_session_repo().create_session(user_email=email, surface=Surface.WEB, session_id=session_id)


def test_the_responses_route_refuses_an_artifact_conversation(monkeypatch, shared_app, tmp_path):
    import uuid

    from fastapi.testclient import TestClient

    from app.auth.jwt import create_access_token

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")
    from src.db import SYSTEM_EVERYONE_GROUP, get_system_db
    from src.repositories import agents_repo, resource_grants_repo, user_group_members_repo, user_groups_repo
    from src.repositories.users import UserRepository

    conn = get_system_db()
    UserRepository(conn).create(id="owner1", email="owner@test.com", name="Owner")
    conn.close()
    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    user_group_members_repo().add_member("owner1", everyone["id"], source="system_seed")
    resource_grants_repo().create(everyone["id"], "chat", "chat")
    agents_repo().create(id=str(uuid.uuid4()), owner_user_id="owner1", name="Finops", slug="finops-reviewer")
    monkeypatch.setattr(guard, "session_is_artifact_conversation", lambda sid: sid == "chat_x")
    _ensure_chat_session("chat_x", "owner@test.com")
    token = create_access_token("owner1", "owner@test.com", extra_claims={"chat_session_id": "chat_x", "scope": "chat"})
    resp = TestClient(shared_app).post(
        "/api/v1/agents/finops-reviewer/responses",
        json={"input": "how much is AWS?"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"]["code"] == "not_available_in_artifact_conversation"
