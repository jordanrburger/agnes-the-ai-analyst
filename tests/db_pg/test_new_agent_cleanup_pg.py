from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from tests.db_pg.test_agent_placeholder_name_pg import _asking, _plus
from tests.db_pg.test_agent_schedule_proposals_pg import OWNER, _auth
from tests.db_pg.test_agent_schedule_proposals_pg import world as _schedule_world
from tests.db_pg.test_agent_settings_changes_pg import settings_world as _settings_world

schedule_world = _schedule_world
settings_world = _settings_world

pytestmark = pytest.mark.pg_only


def test_untouched_new_agents_go_after_a_day_and_the_rest_stay(settings_world):
    from app.services.new_agent_cleanup import remove_untouched_new_agents
    from src.repositories import (
        agent_conversation_repo,
        agent_prompt_bindings_repo,
        agent_schedules_repo,
        agent_voice_settings_repo,
        agents_repo,
        chat_message_repo,
    )

    world = _asking(settings_world)
    untouched, written_to, renamed, scheduled = _plus(world), _plus(world), _plus(world), _plus(world)
    described, calling, capped, bound = _plus(world), _plus(world), _plus(world), _plus(world)
    world.client.put(f"/api/v1/agents/{capped['id']}", headers=_auth(world.owner), json={"token_budget_monthly": 0})
    agent_prompt_bindings_repo().bind(bound["id"], git_path="agents/refunds.md", base_sha=None, updated_by=OWNER)
    agent_voice_settings_repo().upsert(
        calling["id"], enabled=True, voice_name=None, language_hint="auto", twilio_number=None, updated_by=OWNER
    )
    world.client.put(f"/api/v1/agents/{described['id']}", headers=_auth(world.owner), json={"role": "Tracks refunds"})
    typed = world.client.post("/api/v1/agents", headers=_auth(world.owner), json={"name": "New agent"}).json()
    agent_schedules_repo().create(
        id="sched-kept",
        agent_id=scheduled["id"],
        name="Weekly",
        schedule="cron 0 9 * * 1",
        prompt="Report",
        enabled=True,
    )
    conversation, _ = agent_conversation_repo().ensure_main(user_email=OWNER, agent_id=written_to["id"])
    chat_message_repo().append_message(
        session_id=conversation.id, role="user", content="Watch the loads", sender_email=OWNER, turn_id="turn_1"
    )
    world.client.put(f"/api/v1/agents/{renamed['id']}", headers=_auth(world.owner), json={"name": "Loads"})

    now = datetime.now(UTC)
    world.flags["agent_chat_setup"] = False
    assert remove_untouched_new_agents(now + timedelta(hours=25)) == []
    world.flags["agent_chat_setup"] = True
    assert remove_untouched_new_agents(now + timedelta(hours=23)) == []
    assert remove_untouched_new_agents(now + timedelta(hours=25)) == [untouched["id"]]
    assert agents_repo().get_by_id(untouched["id"])["deleted_at"] is not None
    for kept in (
        written_to["id"],
        renamed["id"],
        scheduled["id"],
        described["id"],
        calling["id"],
        capped["id"],
        bound["id"],
        typed["id"],
        world.agent_id,
    ):
        assert agents_repo().get_by_id(kept)["deleted_at"] is None


def test_cleanup_rechecks_the_agent_under_its_lock(settings_world):
    from fastapi import HTTPException

    from app.api.conversational_agents import delete_unused_agent
    from app.services.new_agent_cleanup import untouched_placeholder
    from src.repositories import agents_repo, users_repo

    world = _asking(settings_world)
    agent = _plus(world)
    selected = agents_repo().get_by_id(agent["id"])
    assert untouched_placeholder(selected)
    world.client.put(f"/api/v1/agents/{agent['id']}", headers=_auth(world.owner), json={"name": "Refund Monitor"})

    owner = users_repo().get_by_id(str(selected["owner_user_id"]))
    with pytest.raises(HTTPException):
        delete_unused_agent(agent["id"], owner, {}, still_eligible=untouched_placeholder)
    assert agents_repo().get_by_id(agent["id"])["deleted_at"] is None
