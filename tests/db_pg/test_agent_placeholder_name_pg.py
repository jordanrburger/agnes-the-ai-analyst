from __future__ import annotations

import pytest

from tests.db_pg.test_agent_schedule_proposals_pg import OWNER, _auth, _level, _live_turn
from tests.db_pg.test_agent_schedule_proposals_pg import world as _schedule_world
from tests.db_pg.test_agent_settings_changes_pg import _chat
from tests.db_pg.test_agent_settings_changes_pg import settings_world as _settings_world

schedule_world = _schedule_world
settings_world = _settings_world

pytestmark = pytest.mark.pg_only

CHANGES = "/api/v1/agent-settings-changes"


def _asking(world):
    world.flags["approval_levels"] = True
    world.flags["agent_chat_setup"] = True
    _level("ask")
    return world


def _plus(world) -> dict:
    created = world.client.post("/api/v1/agents", headers=_auth(world.owner), json={"created_via": "agents_plus"})
    assert created.status_code == 201, created.text
    return created.json()


def test_plus_agent_asks_its_job_and_names_itself_once(settings_world):
    from src.agent_chat_setup.opening import setup_turn_note
    from src.repositories import agent_conversation_repo, agents_repo, chat_message_repo

    world = _asking(settings_world)

    first, second = _plus(world), _plus(world)
    assert (first["name"], first["status"]) == ("New agent", "ready")
    assert [agents_repo().get_by_id(a["id"])["slug"] for a in (first, second)] == ["new-agent", "new-agent-2"]

    conversation, _ = agent_conversation_repo().ensure_main(user_email=OWNER, agent_id=first["id"])
    opening = chat_message_repo().list_recent_messages(conversation.id, limit=5)
    assert len(opening) == 1 and "What should I do for you?" in opening[0].content
    assert "check with you before acting" not in opening[0].content
    assert "```next_actions" not in opening[0].content and "template" not in opening[0].content
    note = setup_turn_note(first["id"], conversation.id)
    assert "Your name is still `New agent`" in note and "template" not in note

    session = _live_turn(world)
    named = _chat(
        world,
        session,
        "post",
        CHANGES,
        json={
            "agent_id": first["id"],
            "patch": {
                "name": "Pipeline Watch",
                "role": "Checks last night's loads",
                "instructions": "Every morning, check last night's loads and report the failed ones.",
            },
        },
    )
    assert named.status_code == 201, named.text
    assert named.json()["status"] == "applied"
    agent = agents_repo().get_by_id(first["id"])
    assert (agent["name"], agent["slug"]) == ("Pipeline Watch", "pipeline-watch")
    assert "Your name is still" not in setup_turn_note(first["id"], conversation.id)

    again = _chat(world, session, "post", CHANGES, json={"agent_id": first["id"], "patch": {"name": "Loads"}})
    assert again.status_code == 201, again.text
    assert again.json()["status"] != "applied"
    agent = agents_repo().get_by_id(first["id"])
    assert (agent["name"], agent["slug"]) == ("Pipeline Watch", "pipeline-watch")


def test_a_name_the_person_gave_is_never_replaced(settings_world):
    from src.repositories import agents_repo

    world = _asking(settings_world)
    created = _plus(world)
    renamed = world.client.put(f"/api/v1/agents/{created['id']}", headers=_auth(world.owner), json={"name": "Loads"})
    assert renamed.status_code == 200, renamed.text
    assert agents_repo().get_by_id(created["id"])["slug"] == "loads"

    session = _live_turn(world)
    proposed = _chat(
        world, session, "post", CHANGES, json={"agent_id": created["id"], "patch": {"name": "Pipeline Watch"}}
    )
    assert proposed.status_code == 201, proposed.text
    assert proposed.json()["status"] != "applied"
    assert agents_repo().get_by_id(created["id"])["name"] == "Loads"

    world.flags["agent_chat_setup"] = False
    plain = world.client.post(
        "/api/v1/agents", headers=_auth(world.owner), json={"created_via": "agents_plus", "name": "Plain agent"}
    )
    assert plain.status_code == 201, plain.text
    assert plain.json()["name"] == "Plain agent"
