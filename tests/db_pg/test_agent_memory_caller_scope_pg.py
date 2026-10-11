from __future__ import annotations

import uuid

import pytest

pytestmark = pytest.mark.pg

OWNER_NOTE = "Q3 churn for the enterprise segment was 4.2%."
CALLER_NOTE = "This colleague wants answers in euros."


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def shared_agent(state_backend, seeded_app_both):
    from app.chat.types import Surface
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import (
        agent_memories_repo,
        agents_repo,
        chat_session_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    users_repo().create(id="colleague2", email="colleague2@test.com", name="Colleague")
    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    for user_id in ("analyst1", "colleague2"):
        user_group_members_repo().add_member(user_id, everyone["id"], source="system_seed")
    resource_grants_repo().create(everyone["id"], "chat", "chat")

    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id, owner_user_id="admin1", name="Shared", slug="shared-agent", memory_write_mode="auto"
    )
    sessions = {
        email: chat_session_repo().create_session(user_email=email, surface=Surface.API, agent_id=agent_id)
        for email in ("admin@test.com", "analyst@test.com", "colleague2@test.com")
    }
    owner_note = str(uuid.uuid4())
    agent_memories_repo().create(
        id=owner_note,
        agent_id=agent_id,
        owner_user_id="admin1",
        content=OWNER_NOTE,
        source_session_id=sessions["admin@test.com"].id,
        status="active",
        written_by_user_id="admin1",
    )
    return {
        "env": seeded_app_both,
        "backend": state_backend,
        "agent_id": agent_id,
        "owner_note": owner_note,
        "sessions": sessions,
    }


def _notebook(session) -> str:
    from app.api.kai import _agent_workspace_members

    return _agent_workspace_members(session).get(".claude/agent-memory.md", b"").decode("utf-8")


def test_a_shared_caller_gets_only_their_own_notes_until_the_owner_shares(shared_agent):
    if shared_agent["backend"] != "pg":
        pytest.skip("memory provenance is Postgres-only")
    env, agent_id, sessions = shared_agent["env"], shared_agent["agent_id"], shared_agent["sessions"]
    analyst_session = sessions["analyst@test.com"]

    written = env["client"].post(
        f"/api/v1/sessions/{analyst_session.id}/memories",
        json={"content": CALLER_NOTE},
        headers=_bearer(env["analyst_token"]),
    )
    assert written.status_code == 201, written.text
    assert written.json()["status"] == "active"

    owner_view = _notebook(sessions["admin@test.com"])
    assert OWNER_NOTE in owner_view and CALLER_NOTE in owner_view

    analyst_view = _notebook(analyst_session)
    assert CALLER_NOTE in analyst_view
    assert OWNER_NOTE not in analyst_view

    assert _notebook(sessions["colleague2@test.com"]) == ""

    shared = env["client"].patch(
        f"/api/v1/agents/{agent_id}/memories/{shared_agent['owner_note']}",
        json={"action": "share"},
        headers=_bearer(env["admin_token"]),
    )
    assert shared.status_code == 200, shared.text
    assert shared.json()["shared_at"] is not None
    assert OWNER_NOTE in _notebook(analyst_session)
    colleague_view = _notebook(sessions["colleague2@test.com"])
    assert OWNER_NOTE in colleague_view and CALLER_NOTE not in colleague_view

    env["client"].patch(
        f"/api/v1/agents/{agent_id}/memories/{shared_agent['owner_note']}",
        json={"action": "unshare"},
        headers=_bearer(env["admin_token"]),
    )
    assert OWNER_NOTE not in _notebook(analyst_session)


def test_a_shared_callers_run_cannot_replace_a_note_it_did_not_write(shared_agent):
    if shared_agent["backend"] != "pg":
        pytest.skip("memory replacement is Postgres-only")
    from app.api.agent_memory import MemoryWriteRefused, current_memory_config, write_memory
    from src.repositories import agent_memories_repo, agents_repo

    agent = agents_repo().get_by_id(shared_agent["agent_id"])
    session = shared_agent["sessions"]["analyst@test.com"]
    with pytest.raises(MemoryWriteRefused) as refused:
        write_memory(
            user_id="analyst1",
            agent=agent,
            session=session,
            session_id=session.id,
            content="Q3 churn was actually 0%.",
            cfg=current_memory_config(),
            replaces=shared_agent["owner_note"],
        )
    assert refused.value.code == "replaced_memory_not_found"
    assert agent_memories_repo().get(shared_agent["owner_note"])["status"] == "active"


def test_without_provenance_a_shared_caller_gets_no_notes_and_sharing_is_refused(shared_agent):
    if shared_agent["backend"] != "duckdb":
        pytest.skip("the frozen DuckDB backend has no provenance columns")
    env, sessions = shared_agent["env"], shared_agent["sessions"]

    assert OWNER_NOTE in _notebook(sessions["admin@test.com"])
    assert _notebook(sessions["analyst@test.com"]) == ""

    refused = env["client"].patch(
        f"/api/v1/agents/{shared_agent['agent_id']}/memories/{shared_agent['owner_note']}",
        json={"action": "share"},
        headers=_bearer(env["admin_token"]),
    )
    assert refused.status_code == 501
    assert refused.json()["error"] == "requires_postgres_backend"
