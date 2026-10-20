from __future__ import annotations

from types import SimpleNamespace

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg

SEARCH = "/api/me/conversations/search"


@pytest.fixture
def world(tmp_path, monkeypatch, pg_engine):
    import app.chat.user_memory as user_memory
    from app.auth.jwt import create_access_token
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import (
        agents_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, _admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    monkeypatch.setattr(user_memory, "chat_user_memory_available", lambda: True)
    users_repo().create(id="bob1", email="bob@test.com", name="Bob")
    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP) or user_groups_repo().create(
        SYSTEM_EVERYONE_GROUP, is_system=True
    )
    for user_id in ("analyst1", "bob1"):
        user_group_members_repo().add_member(user_id, everyone["id"], source="system_seed")
    resource_grants_repo().create(everyone["id"], "chat", "chat", assigned_by="test")
    resource_grants_repo().create(everyone["id"], "agent", "bob-agent", assigned_by="test")
    default = agents_repo().get_or_create_default("analyst1")
    agents_repo().create(id="bob-agent", owner_user_id="bob1", name="Bob's helper", slug="bob-helper")
    agents_repo().create(id="own-agent", owner_user_id="analyst1", name="Scoped", slug="scoped", tables_mode="selected")
    return SimpleNamespace(
        client=client,
        engine=pg_engine,
        default_agent=default["id"],
        analyst={"Authorization": f"Bearer {create_access_token('analyst1', 'analyst@test.com')}"},
    )


def _chat(world, words, *, user_email="analyst@test.com", sender="analyst@test.com", **kwargs):
    from app.chat.types import Surface
    from src.repositories import chat_message_repo, chat_session_repo

    kwargs.setdefault("surface", Surface.WEB)
    kwargs.setdefault("agent_id", world.default_agent)
    session = chat_session_repo().create_session(user_email=user_email, title="t", **kwargs)
    turn = chat_message_repo().append_message(session_id=session.id, role="user", content=words, sender_email=sender)
    return session, turn


def _from(session_id):
    from app.api.broker import _mint_identity_jwt

    return {"Authorization": f"Bearer {_mint_identity_jwt(session_id)}"}


def _found(world, query, headers=None):
    response = world.client.get(SEARCH, params={"q": query}, headers=headers or world.analyst)
    assert response.status_code == 200, response.text
    return response.json()


def test_finds_numbers_emails_and_paths_in_the_persons_own_chats(world):
    _session, turn = _chat(
        world,
        "The Q3 target is 12.5 per cent; ask bob@example.com and check src/db.py v1.2.3",
        user_email="Analyst@Test.com",
        sender="ANALYST@test.com",
    )
    for query in ("12.5", "bob@example.com", "src/db.py", "v1.2.3", "Q3 target"):
        body = _found(world, query)
        assert [r["message_id"] for r in body["results"]][:1] == [turn.id], query
    empty = _found(world, "zebra")
    assert empty["results"] == [] and empty["hint"]


def test_searches_only_what_the_person_could_see(world):
    from app.chat.types import Surface
    from src.repositories import chat_message_repo, chat_session_participants_repo, chat_session_repo

    messages, participants, sessions = chat_message_repo(), chat_session_participants_repo(), chat_session_repo()
    current, _ = _chat(world, "marmalade in the current chat")
    _kept, kept = _chat(world, "marmalade in an earlier chat")
    archived, _ = _chat(world, "marmalade archived")
    sessions.archive_session(archived.id)
    _chat(world, "marmalade without memory", memory_off=True)
    _chat(world, "marmalade over slack", surface=Surface.SLACK_DM, slack_channel_id="D1")
    _chat(world, "marmalade is bob's", user_email="bob@test.com", sender="bob@test.com", agent_id=None)
    ephemeral, _ = _chat(world, "marmalade ephemeral")
    left, _ = _chat(world, "marmalade where analyst left", user_email="bob@test.com", sender="analyst@test.com")
    shared, _ = _chat(world, "kickoff", user_email="bob@test.com", sender="bob@test.com", agent_id=None)
    messages.append_message(session_id=shared.id, role="assistant", content="marmalade before the analyst joined")
    with world.engine.begin() as conn:
        conn.execute(sa.text("UPDATE chat_sessions SET ephemeral = TRUE WHERE id = :id"), {"id": ephemeral.id})
        conn.execute(
            sa.text("UPDATE chat_sessions SET is_co_session = TRUE WHERE id = ANY(:ids)"), {"ids": [left.id, shared.id]}
        )
    participants.add_session_participant(
        session_id=left.id, user_email="analyst@test.com", user_id="analyst1", role="guest"
    )
    participants.remove_participant(left.id, "analyst@test.com")
    participants.add_session_participant(
        session_id=shared.id, user_email="analyst@test.com", user_id="analyst1", role="guest"
    )
    messages.append_message(
        session_id=shared.id, role="user", content="marmalade from bob", sender_email="bob@test.com"
    )
    mine = messages.append_message(
        session_id=shared.id, role="user", content="marmalade from me", sender_email="analyst@test.com"
    )
    reply = messages.append_message(session_id=shared.id, role="assistant", content="marmalade after I joined")

    body = _found(world, "marmalade", _from(current.id))

    assert {r["message_id"] for r in body["results"]} == {kept.id, mine.id, reply.id}


def test_refused_wherever_someone_else_reads_the_answer_or_an_agent_sees_less(world):
    from app.chat.types import Surface

    shared_agent, _ = _chat(world, "hello", agent_id="bob-agent")
    channel_binding, _ = _chat(
        world, "hello", agent_id="bob-agent", surface=Surface.SLACK_THREAD, slack_channel_id="C1", slack_thread_ts="1.0"
    )
    own_scoped_agent, _ = _chat(world, "hello", agent_id="own-agent")
    for session in (shared_agent, channel_binding, own_scoped_agent):
        response = world.client.get(SEARCH, params={"q": "hello"}, headers=_from(session.id))
        assert response.status_code == 403, (session.agent_id, session.surface, response.text)
        assert response.json()["detail"]["code"] == "not_a_person"


def test_private_conversation_reaches_only_another_private_conversation_of_the_person(world):
    _private, secret = _chat(world, "quokka rows read as me", private=True)
    plain, _ = _chat(world, "an ordinary chat")
    other_private, _ = _chat(world, "another private chat", private=True)

    assert _found(world, "quokka")["results"] == []
    assert _found(world, "quokka", _from(plain.id))["results"] == []
    assert [r["message_id"] for r in _found(world, "quokka", _from(other_private.id))["results"]] == [secret.id]
