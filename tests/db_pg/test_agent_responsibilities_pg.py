from __future__ import annotations

import pytest

from tests.db_pg.test_agent_schedule_proposals_pg import _auth, _live_turn
from tests.db_pg.test_agent_schedule_proposals_pg import world as _schedule_world
from tests.db_pg.test_agent_settings_changes_pg import PATH, _chat, _scheduled, settings_world

pytestmark = pytest.mark.pg_only

schedule_world = _schedule_world
settings_world = settings_world


@pytest.fixture
def people_world(settings_world):
    settings_world.flags["people"] = True
    return settings_world


def _agent_rows(world, q):
    found = world.client.get("/api/directory/people", params={"q": q, "view": "agents"}, headers=_auth(world.owner))
    assert found.status_code == 200, found.text
    return found.json()["data"]


def test_agent_proposes_responsibilities_and_the_owner_approves(people_world):
    world = people_world
    proposed = _chat(
        world,
        _scheduled(world),
        "post",
        PATH,
        json={
            "patch": {"responsibilities": ["Answers refund questions", "Chases late invoices"]},
            "reason": "I keep getting these questions",
        },
    )
    assert proposed.status_code == 201, proposed.text
    body = proposed.json()
    assert body["status"] == "pending" and body["origin"] == "agent"
    assert body["changes"][0]["field"] == "responsibilities"
    assert _agent_rows(world, "refund") == []

    confirmed = world.client.post(f"{PATH}/{body['id']}/confirm", headers=_auth(world.owner))
    assert confirmed.status_code == 200, confirmed.text

    [row] = _agent_rows(world, "refund")
    assert row["key"] == world.agent_id
    assert row["matched_responsibility"] == 0
    first = row["responsibilities"][0]
    assert first["proposed_by_agent"] is True and first["approved_by"]["user_id"] == "owner1"
    card = world.client.get(f"/api/v1/agents/{world.agent_id}", headers=_auth(world.owner)).json()
    assert [r["text"] for r in card["responsibilities"]] == ["Answers refund questions", "Chases late invoices"]


def test_owner_turn_applies_responsibilities_at_once_and_undo_reverts(people_world):
    world = people_world
    applied = _chat(
        world, _live_turn(world), "post", PATH, json={"patch": {"responsibilities": ["Reconciles invoices"]}}
    )
    assert applied.status_code == 201, applied.text
    assert applied.json()["status"] == "applied"
    [row] = _agent_rows(world, "reconciles")
    assert row["responsibilities"][0]["proposed_by_agent"] is True

    undone = world.client.post(f"{PATH}/{applied.json()['id']}/undo", headers=_auth(world.owner))
    assert undone.status_code == 200, undone.text
    assert _agent_rows(world, "reconciles") == []


def test_agent_proposed_capability_shows_on_the_card_once_approved(people_world):
    world = people_world
    patch = {"patch": {"capabilities": [{"name": "Refund answers", "description": "Policy questions"}]}}
    proposed = _chat(world, _scheduled(world), "post", PATH, json=patch)
    assert proposed.status_code == 201 and proposed.json()["status"] == "pending", proposed.text
    card = f"/api/v1/agents/{world.agent_id}"
    assert world.client.get(card, headers=_auth(world.owner)).json()["capabilities"] == []

    confirmed = world.client.post(f"{PATH}/{proposed.json()['id']}/confirm", headers=_auth(world.owner))
    assert confirmed.status_code == 200, confirmed.text
    [capability] = world.client.get(card, headers=_auth(world.owner)).json()["capabilities"]
    assert capability["name"] == "Refund answers" and capability["state"] == "declared"


def test_responsibilities_answer_people_disabled_while_people_is_off(settings_world):
    world = settings_world
    world.flags["people"] = False
    refused = _chat(world, _live_turn(world), "post", PATH, json={"patch": {"responsibilities": ["Anything"]}})
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "people_disabled"


def test_undo_keeps_who_proposed_a_restored_line(people_world):
    world = people_world
    proposed = _chat(
        world, _scheduled(world), "post", PATH, json={"patch": {"responsibilities": ["Answers refund questions"]}}
    )
    assert world.client.post(f"{PATH}/{proposed.json()['id']}/confirm", headers=_auth(world.owner)).status_code == 200
    removed = _chat(world, _live_turn(world), "post", PATH, json={"patch": {"responsibilities": []}})
    assert removed.status_code == 201 and removed.json()["status"] == "applied", removed.text
    assert _agent_rows(world, "refund") == []

    undone = world.client.post(f"{PATH}/{removed.json()['id']}/undo", headers=_auth(world.owner))
    assert undone.status_code == 200, undone.text
    [row] = _agent_rows(world, "refund")
    assert row["responsibilities"][0]["proposed_by_agent"] is True


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ({"responsibilities": ["Chases late invoices"]}, {"responsibilities": ["Answers refund questions"]}),
        (
            {"capabilities": [{"name": "Refund answers"}]},
            {"capabilities": [{"name": "Invoice matching"}]},
        ),
    ],
)
def test_a_proposal_made_before_the_owner_changed_the_same_field_is_stale(people_world, first, second):
    world = people_world
    proposed = _chat(world, _scheduled(world), "post", PATH, json={"patch": first})
    assert proposed.status_code == 201 and proposed.json()["status"] == "pending", proposed.text
    changed = _chat(world, _live_turn(world), "post", PATH, json={"patch": second})
    assert changed.status_code == 201 and changed.json()["status"] == "applied", changed.text

    stale = world.client.post(f"{PATH}/{proposed.json()['id']}/confirm", headers=_auth(world.owner))
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "changed_since"
