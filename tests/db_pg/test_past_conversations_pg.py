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


def _from(session_id, *, engine="kai"):
    from app.api import broker, kai

    token = kai._mint_mcp_access_token(session_id) if engine == "kai" else broker._mint_identity_jwt(session_id)
    return {"Authorization": f"Bearer {token}"}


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


def test_searches_only_the_persons_own_plain_web_chats(world):
    from app.chat.types import Surface
    from src.repositories import chat_message_repo, chat_session_repo

    current, _ = _chat(world, "marmalade in the current chat")
    _kept, kept = _chat(world, "marmalade in an earlier chat")
    reply = chat_message_repo().append_message(session_id=_kept.id, role="assistant", content="marmalade noted")
    chat_message_repo().append_message(
        session_id=_kept.id, role="user", content="marmalade typed by someone else", sender_email="bob@test.com"
    )
    archived, _ = _chat(world, "marmalade archived")
    chat_session_repo().archive_session(archived.id)
    ephemeral, _ = _chat(world, "marmalade ephemeral")
    with world.engine.begin() as conn:
        conn.execute(sa.text("UPDATE chat_sessions SET ephemeral = TRUE WHERE id = :id"), {"id": ephemeral.id})
    _chat(world, "marmalade without memory", memory_off=True)
    _chat(world, "marmalade over slack", surface=Surface.SLACK_DM, slack_channel_id="D1")
    _chat(world, "marmalade through the agent API", surface=Surface.API)
    _chat(world, "marmalade started with a token", origin="user_pat")
    _chat(world, "marmalade later shared", origin="shared")
    _chat(world, "marmalade with a shared agent", agent_id="bob-agent")
    _chat(world, "marmalade with my scoped agent", agent_id="own-agent")
    _chat(world, "marmalade is bob's", user_email="bob@test.com", sender="bob@test.com", agent_id=None)

    body = _found(world, "marmalade", _from(current.id))

    assert {r["message_id"] for r in body["results"]} == {kept.id, reply.id}


def test_refused_wherever_someone_else_reads_the_answer_or_an_agent_sees_less(world):
    from app.auth.jwt import create_access_token
    from app.chat.types import Surface

    callers = {
        "shared agent": _from(_chat(world, "hello", agent_id="bob-agent")[0].id, engine="broker"),
        "slack channel binding": _from(
            _chat(world, "hi", agent_id="bob-agent", surface=Surface.SLACK_THREAD, slack_channel_id="C1", slack_thread_ts="1")[
                0
            ].id,
            engine="broker",
        ),
        "own scoped agent": _from(_chat(world, "hello", agent_id="own-agent")[0].id, engine="broker"),
        "slack thread": _from(
            _chat(world, "hi", surface=Surface.SLACK_THREAD, slack_channel_id="C2", slack_thread_ts="2")[0].id
        ),
        "slack dm": _from(_chat(world, "hi", surface=Surface.SLACK_DM, slack_channel_id="D2")[0].id),
        "scheduled run": _from(_chat(world, "hi", origin="schedule")[0].id),
        "connector token": {
            "Authorization": "Bearer "
            + create_access_token("analyst1", "analyst@test.com", typ="session", extra_claims={"scope": "mcp-oauth"})
        },
    }
    for label, headers in callers.items():
        response = world.client.get(SEARCH, params={"q": "hello"}, headers=headers)
        assert response.status_code == 403, (label, response.text)
        assert response.json()["detail"]["code"] == "not_a_person", label


def test_private_conversation_reaches_only_another_private_conversation_of_the_person(world):
    _private, secret = _chat(world, "quokka rows read as me", private=True)
    plain, _ = _chat(world, "an ordinary chat")
    other_private, _ = _chat(world, "another private chat", private=True)

    assert _found(world, "quokka")["results"] == []
    assert _found(world, "quokka", _from(plain.id))["results"] == []
    for engine in ("kai", "broker"):
        found = _found(world, "quokka", _from(other_private.id, engine=engine))
        assert [r["message_id"] for r in found["results"]] == [secret.id], engine


def test_a_conversation_that_read_the_repository_reaches_only_another_that_did(world):
    from src.source_access.session_audience import mark_repository_touched

    marked, secret = _chat(world, "wombat from my notes", private=True)
    mark_repository_touched([marked.id])
    private, _ = _chat(world, "a passthrough private chat", private=True)
    other_marked, _ = _chat(world, "another chat that read my notes", private=True)
    mark_repository_touched([other_marked.id])

    assert _found(world, "wombat", _from(private.id))["results"] == []
    found = _found(world, "wombat", _from(other_marked.id))
    assert [r["message_id"] for r in found["results"]] == [secret.id]
