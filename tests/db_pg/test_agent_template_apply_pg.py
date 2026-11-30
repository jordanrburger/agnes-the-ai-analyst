from __future__ import annotations

import pytest

from tests.db_pg.test_agent_placeholder_name_pg import _asking, _plus
from tests.db_pg.test_agent_schedule_proposals_pg import OWNER, _auth, _live_turn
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
    from src.agent_chat_setup.check_before import check_before_of, with_check_before
    from src.repositories import agent_schedules_repo, agent_settings_changes_repo, agents_repo, audit_repo

    world = _asking(settings_world)
    created = _plus(world)
    agents_repo().update(created["id"], system_prompt=with_check_before("Help me.", "writes"))
    applied = _apply(world, created["id"], world.owner)
    assert applied.status_code == 200, applied.text
    body = applied.json()
    assert set(body["applied"]) == {"role", "instructions", "tone", "greeting", "name"}
    agent = agents_repo().get_by_id(created["id"])
    assert agent["name"] == "Weekly KPI digest" and agent["tone"] == "concise"
    assert check_before_of(agent["system_prompt"]) == "writes"
    assert agent_schedules_repo().list_for_agent(created["id"]) == []
    [proposal] = body["proposals"]
    assert "schedules" in proposal["fields"]
    assert agent_settings_changes_repo().get(proposal["id"])["status"] == "pending"

    named = _plus(world)
    world.client.put(
        f"/api/v1/agents/{named['id']}",
        headers=_auth(world.owner),
        json={"name": "Loads", "instructions": "Watch the nightly loads."},
    )
    kept = _apply(world, named["id"], world.owner)
    assert kept.status_code == 200, kept.text
    assert kept.json()["applied"] == []
    assert {"role", "instructions", "greeting"} <= set(kept.json()["proposals"][0]["fields"])
    assert agents_repo().get_by_id(named["id"])["name"] == "Loads"
    assert agents_repo().get_by_id(named["id"])["greeting"] != agent["greeting"]
    rows, _ = audit_repo().query(resource=f"agent:{created['id']}", limit=50)
    actions = [row["action"] for row in rows]
    assert "agent.template_applied" in actions

    assert _apply(world, created["id"], world.grantee).status_code == 404


def test_from_a_chat_only_the_owners_live_turn_applies_a_template(settings_world):
    world = _asking(settings_world)
    unattended = _chat(world, _scheduled(world), "post", "/api/v1/agents/self/apply-template", json=TEMPLATE)
    assert unattended.status_code == 403, unattended.text
    live = _chat(world, _live_turn(world), "post", "/api/v1/agents/self/apply-template", json=TEMPLATE)
    assert live.status_code == 200, live.text
    assert live.json()["agent_id"] == world.agent_id


def test_the_agent_of_the_chat_applies_a_template_in_its_owners_live_turn(settings_world):
    from app.auth.dependencies import get_current_user
    from app.auth.session_principal import AgentPrincipal

    world = _asking(settings_world)
    session = _live_turn(world)
    principal = AgentPrincipal(
        session_id=session.id,
        agent_id=world.agent_id,
        owner_user_id="owner1",
        owner_email=OWNER,
        intersection={},
        caller_user_id="owner1",
        caller_email=OWNER,
    )
    app = world.client.app
    app.dependency_overrides[get_current_user] = lambda: principal
    try:
        live = world.client.post("/api/v1/agents/self/apply-template", json=TEMPLATE)
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert live.status_code == 200, live.text
    assert live.json()["agent_id"] == world.agent_id


def test_a_template_is_found_by_its_name(settings_world):
    world = _asking(settings_world)
    created = _plus(world)
    applied = world.client.post(
        f"/api/v1/agents/{created['id']}/apply-template",
        headers=_auth(world.owner),
        json={"template_id": "weekly kpi DIGEST"},
    )
    assert applied.status_code == 200, applied.text
    assert "instructions" in applied.json()["applied"]
