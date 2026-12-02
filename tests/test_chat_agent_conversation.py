from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.auth.dependencies import get_current_user
from tests.test_chat_agent_binding import TEST_USER, _make_app

OTHER_USER = {"id": "webuser2", "email": "webuser2@test.com", "is_admin": False}


@pytest.fixture
def env(tmp_path, monkeypatch):
    app, repo = _make_app(tmp_path, monkeypatch)
    monkeypatch.setattr("app.chat.agent_conversations.conversations_enabled", lambda: False)
    from src.repositories import agents_repo, users_repo

    users_repo().create(id=TEST_USER["id"], email=TEST_USER["email"], name="Owner")
    agents_repo().create(id="agent-conv-1", owner_user_id=TEST_USER["id"], name="Helper", slug="helper")
    current = {"user": TEST_USER}
    app.dependency_overrides[get_current_user] = lambda: current["user"]
    return {"client": TestClient(app), "repo": repo, "agent_id": "agent-conv-1", "current": current}


def _say(repo, session_id):
    repo.append_message(session_id=session_id, role="user", content="hello")


def _start(repo, user_email, agent_id):
    session = repo.create_session(user_email=user_email, surface=_web(), agent_id=agent_id)
    _say(repo, session.id)
    return session.id


def test_get_never_creates_a_conversation(env):
    client, repo = env["client"], env["repo"]
    r = client.get("/api/chat/agents/helper/conversation")
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "conversation_not_found"
    assert repo.list_agent_sessions(TEST_USER["email"], env["agent_id"]) == []
    assert client.get("/api/chat/agents/helper/conversations").json() == {"live_session_id": None, "items": []}


def test_get_returns_the_same_conversation_every_time(env):
    sid = _start(env["repo"], TEST_USER["email"], env["agent_id"])
    first = env["client"].get("/api/chat/agents/helper/conversation")
    assert first.status_code == 200
    assert first.json()["session"]["id"] == sid
    assert first.json()["session"]["agent_id"] == env["agent_id"]
    assert "created" not in first.json()
    assert env["client"].get("/api/chat/agents/helper/conversation").json()["session"]["id"] == sid


def test_fresh_and_restore_are_gone(env):
    sid = _start(env["repo"], TEST_USER["email"], env["agent_id"])
    assert env["client"].post("/api/chat/agents/helper/conversation/fresh").status_code in (404, 405)
    r = env["client"].post("/api/chat/agents/helper/conversation/restore", json={"session_id": sid})
    assert r.status_code in (404, 405)
    assert env["repo"].get_session(sid).archived is False


def test_with_agent_conversations_on_only_the_main_conversation_counts(env, monkeypatch):
    monkeypatch.setattr("app.chat.agent_conversations.conversations_enabled", lambda: True)
    _start(env["repo"], TEST_USER["email"], env["agent_id"])
    r = env["client"].get("/api/chat/agents/helper/conversation")
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "conversation_not_found"


def test_with_agent_conversations_on_a_plain_web_chat_is_listed_as_an_earlier_conversation(env, monkeypatch):
    monkeypatch.setattr("app.chat.agent_conversations.conversations_enabled", lambda: True)
    orphan = _start(env["repo"], TEST_USER["email"], env["agent_id"])
    env["repo"].create_session(user_email=TEST_USER["email"], surface=_web(), agent_id=env["agent_id"])
    listed = env["client"].get("/api/chat/agents/helper/conversations").json()
    assert listed["live_session_id"] is None
    assert [(i["id"], i["live"]) for i in listed["items"]] == [(orphan, False)]


def test_message_bearing_session_wins_over_newer_empty_one(env):
    repo = env["repo"]
    old = repo.create_session(user_email=TEST_USER["email"], surface=_web(), agent_id=env["agent_id"])
    _say(repo, old.id)
    repo.create_session(user_email=TEST_USER["email"], surface=_web(), agent_id=env["agent_id"])
    got = env["client"].get("/api/chat/agents/helper/conversation").json()
    assert got["session"]["id"] == old.id


def test_default_agent_is_refused(env):
    from src.repositories import agents_repo

    default_id = agents_repo().get_or_create_default(TEST_USER["id"])["id"]
    r = env["client"].get(f"/api/chat/agents/{default_id}/conversation")
    assert r.status_code == 400
    assert r.json()["detail"]["error"] == "default_agent_has_chats"


def test_stranger_cannot_open_private_agent(env):
    env["current"]["user"] = OTHER_USER
    assert env["client"].get(f"/api/chat/agents/{env['agent_id']}/conversation").status_code == 404


def test_shared_user_gets_their_own_conversation(env):
    from src.db import get_system_db
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    conn = get_system_db()
    grp = UserGroupsRepository(conn).create(name="conv-share", description="t", created_by="t")
    UserGroupMembersRepository(conn).add_member(OTHER_USER["id"], grp["id"], source="admin", added_by="t")
    ResourceGrantsRepository(conn).create(grp["id"], "agent", env["agent_id"], assigned_by="t")
    owner_sid = _start(env["repo"], TEST_USER["email"], env["agent_id"])
    env["current"]["user"] = OTHER_USER
    assert env["client"].get(f"/api/chat/agents/{env['agent_id']}/conversation").status_code == 404
    mine = _start(env["repo"], OTHER_USER["email"], env["agent_id"])
    got = env["client"].get(f"/api/chat/agents/{env['agent_id']}/conversation")
    assert got.status_code == 200
    assert got.json()["session"]["id"] == mine != owner_sid


def _web():
    from app.chat.types import Surface

    return Surface.WEB


def test_a_run_ensures_the_owners_main_conversation(monkeypatch):
    from app.chat import agent_conversations

    calls = []

    class Repo:
        def ensure_main(self, *, user_email, agent_id, session_id):
            calls.append((user_email, agent_id))
            return type("S", (), {"id": "chat_main"})(), True

    monkeypatch.setattr(agent_conversations, "conversations_enabled", lambda: True)
    monkeypatch.setattr(agent_conversations, "new_thread_session_id", lambda: "chat_main")
    monkeypatch.setattr("src.repositories.agent_conversation_repo", lambda: Repo())
    monkeypatch.setattr("src.voice.instructions.assert_email_may_use", lambda email, agent_id: None)
    assert agent_conversations.ensure_main_for_run("owner@test.com", "agent-1") == "chat_main"
    assert calls == [("owner@test.com", "agent-1")]


def test_a_run_ensures_nothing_with_agent_conversations_off(monkeypatch):
    from app.chat import agent_conversations

    monkeypatch.setattr(agent_conversations, "conversations_enabled", lambda: False)
    monkeypatch.setattr("src.repositories.agent_conversation_repo", lambda: pytest.fail("must not be reached"))
    assert agent_conversations.ensure_main_for_run("owner@test.com", "agent-1") is None


def test_a_failed_ensure_does_not_stop_the_run(monkeypatch):
    from app.api import agent_schedules

    def boom(email, agent_id):
        raise RuntimeError("no")

    monkeypatch.setattr("app.chat.agent_conversations.ensure_main_for_run", boom)
    agent_schedules._ensure_owner_conversation({"email": "owner@test.com"}, {"id": "agent-1"})
