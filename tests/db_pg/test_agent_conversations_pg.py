from __future__ import annotations

import contextlib
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

OWNER = "owner@test.com"
GRANTEE = "grantee@test.com"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def world(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("agent conversations are Postgres-only")
    from app.auth.jwt import create_access_token
    from src.repositories import (
        agents_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    users_repo().create(id="owner1", email=OWNER, name="owner1")
    users_repo().create(id="grantee1", email=GRANTEE, name="grantee1")
    everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
    for uid in ("owner1", "grantee1"):
        with contextlib.suppress(Exception):
            user_group_members_repo().add_member(uid, everyone["id"], source="system_seed")
    with contextlib.suppress(Exception):
        resource_grants_repo().create(everyone["id"], "chat", "chat", assigned_by="test")
    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id="owner1", name="Researcher", slug="researcher")
    shared = user_groups_repo().create(name=f"share-{uuid.uuid4().hex[:6]}", created_by="admin1")
    user_group_members_repo().add_member("grantee1", shared["id"], source="admin", added_by="admin1")
    resource_grants_repo().create(shared["id"], "agent", agent_id, assigned_by="admin1")
    return SimpleNamespace(
        client=seeded_app_both["client"],
        agent_id=agent_id,
        owner_token=create_access_token("owner1", OWNER),
        grantee_token=create_access_token("grantee1", GRANTEE),
    )


def test_ensure_main_is_one_conversation_under_a_race(world):
    from src.repositories import agent_conversation_repo

    repo = agent_conversation_repo()
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: repo.ensure_main(user_email=GRANTEE, agent_id=world.agent_id), range(8)))

    assert len({session.id for session, _ in results}) == 1
    assert sum(1 for _, created in results if created) == 1
    assert repo.get_main(OWNER, world.agent_id) is None


def test_agent_owner_cannot_reach_another_persons_main_conversation(world):
    from src.repositories import agent_conversation_repo

    session, _ = agent_conversation_repo().ensure_main(user_email=GRANTEE, agent_id=world.agent_id)

    own = world.client.get(f"/api/v1/sessions/{session.id}", headers=_auth(world.grantee_token))
    owner = world.client.get(f"/api/v1/sessions/{session.id}", headers=_auth(world.owner_token))
    refused = world.client.delete(f"/api/v1/sessions/{session.id}", headers=_auth(world.grantee_token))

    assert own.status_code == 200
    assert owner.status_code == 404
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "main_conversation"


def test_history_pages_back_to_the_oldest_message(world):
    from src.repositories import agent_conversation_repo, chat_message_repo

    session, _ = agent_conversation_repo().ensure_main(user_email=GRANTEE, agent_id=world.agent_id)
    for index in range(5):
        chat_message_repo().append_message(session_id=session.id, role="user", content=f"m{index}")

    url = f"/api/v1/sessions/{session.id}"
    headers = _auth(world.grantee_token)
    first = world.client.get(url, params={"direction": "backward", "limit": 2}, headers=headers).json()
    second = world.client.get(
        url, params={"direction": "backward", "limit": 2, "cursor": first["next_cursor"]}, headers=headers
    ).json()
    last = world.client.get(
        url, params={"direction": "backward", "limit": 2, "cursor": second["next_cursor"]}, headers=headers
    ).json()
    everything = world.client.get(url, headers=headers).json()

    assert [m["content"] for m in first["messages"]] == ["m3", "m4"]
    assert [m["content"] for m in second["messages"]] == ["m1", "m2"]
    assert [m["content"] for m in last["messages"]] == ["m0"] and last["next_cursor"] is None
    assert [m["content"] for m in everything["messages"]] == ["m0", "m1", "m2", "m3", "m4"]


def test_agent_post_with_the_same_key_is_stored_once(world):
    from src.db_pg import get_engine
    from src.repositories import agent_conversation_repo

    pg_engine = get_engine()

    repo = agent_conversation_repo()
    session, _ = repo.ensure_main(user_email=GRANTEE, agent_id=world.agent_id)

    with pg_engine.begin() as conn:
        first = repo.append_agent_post(conn, session_id=session.id, content="hello", client_msg_id="post:1")
    with pg_engine.begin() as conn:
        again = repo.append_agent_post(conn, session_id=session.id, content="hello", client_msg_id="post:1")

    assert first.created and not again.created
    assert again.message.id == first.message.id
    refreshed = repo.get_main(GRANTEE, world.agent_id)
    assert refreshed.thread_agent_post_seq == 1 and refreshed.message_count == 1
    assert repo.mark_read(session.id, 5) == 1
