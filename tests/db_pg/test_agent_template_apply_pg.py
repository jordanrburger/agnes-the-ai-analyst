from __future__ import annotations

import pytest

from tests.db_pg.test_agent_placeholder_name_pg import _asking, _plus
from tests.db_pg.test_agent_schedule_proposals_pg import _auth, _live_turn
from tests.db_pg.test_agent_schedule_proposals_pg import world as _schedule_world
from tests.db_pg.test_agent_settings_changes_pg import _chat, _scheduled
from tests.db_pg.test_agent_settings_changes_pg import settings_world as _settings_world

schedule_world = _schedule_world
settings_world = _settings_world

pytestmark = pytest.mark.pg_only

TEMPLATE = {"template_id": "builtin:weekly-kpi-digest"}


def _apply(world, agent_id, credential):
    return world.client.post(f"/api/v1/agents/{agent_id}/apply-template", headers=_auth(credential), json=TEMPLATE)


def test_template_gives_content_and_proposes_the_rest(settings_world):
    from src.repositories import agent_schedules_repo, agent_settings_changes_repo, agents_repo

    world = _asking(settings_world)
    created = _plus(world)
    applied = _apply(world, created["id"], world.owner)
    assert applied.status_code == 200, applied.text
    body = applied.json()
    assert set(body["applied"]) == {"role", "instructions", "tone", "greeting", "name"}
    agent = agents_repo().get_by_id(created["id"])
    assert agent["name"] == "Weekly KPI digest" and agent["tone"] == "concise"
    assert agent_schedules_repo().list_for_agent(created["id"]) == []
    [proposal] = body["proposals"]
    assert "schedules" in proposal["fields"]
    assert agent_settings_changes_repo().get(proposal["id"])["status"] == "pending"

    named = _plus(world)
    world.client.put(f"/api/v1/agents/{named['id']}", headers=_auth(world.owner), json={"name": "Loads"})
    kept = _apply(world, named["id"], world.owner)
    assert kept.status_code == 200, kept.text
    assert "name" not in kept.json()["applied"]
    assert agents_repo().get_by_id(named["id"])["name"] == "Loads"

    assert _apply(world, created["id"], world.grantee).status_code == 404


def test_from_a_chat_only_the_owners_live_turn_applies_a_template(settings_world):
    world = _asking(settings_world)
    unattended = _chat(world, _scheduled(world), "post", "/api/v1/agents/self/apply-template", json=TEMPLATE)
    assert unattended.status_code == 403, unattended.text
    live = _chat(world, _live_turn(world), "post", "/api/v1/agents/self/apply-template", json=TEMPLATE)
    assert live.status_code == 200, live.text
    assert live.json()["agent_id"] == world.agent_id
