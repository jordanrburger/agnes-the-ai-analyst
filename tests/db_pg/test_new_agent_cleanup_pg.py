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
    from src.repositories import agent_conversation_repo, agents_repo, chat_message_repo

    world = _asking(settings_world)
    untouched, written_to, renamed = _plus(world), _plus(world), _plus(world)
    conversation, _ = agent_conversation_repo().ensure_main(user_email=OWNER, agent_id=written_to["id"])
    chat_message_repo().append_message(
        session_id=conversation.id, role="user", content="Watch the loads", sender_email=OWNER, turn_id="turn_1"
    )
    world.client.put(f"/api/v1/agents/{renamed['id']}", headers=_auth(world.owner), json={"name": "Loads"})

    now = datetime.now(UTC)
    assert remove_untouched_new_agents(now + timedelta(hours=23)) == []
    assert remove_untouched_new_agents(now + timedelta(hours=25)) == [untouched["id"]]
    assert agents_repo().get_by_id(untouched["id"])["deleted_at"] is not None
    for kept in (written_to["id"], renamed["id"], world.agent_id):
        assert agents_repo().get_by_id(kept)["deleted_at"] is None
