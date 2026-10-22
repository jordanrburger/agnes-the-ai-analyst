from __future__ import annotations

import uuid

import pytest

from app import agent_looks
from app.agent_avatar import ACCESSORIES, GLASS_COLORS, glass_colour, glass_shape, purpose_basis


@pytest.fixture
def repo(pg_engine_at_head, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", str(pg_engine_at_head.url))
    from src import db_pg

    db_pg.dispose()
    from src.repositories import agent_avatars_repo

    yield agent_avatars_repo()
    db_pg.dispose()


OWNER = "u_owner"


def _agent(agent_id: str, owner: str = OWNER, **fields) -> dict:
    return {
        "id": agent_id,
        "owner_user_id": owner,
        "name": "Weekly digest",
        "role": "",
        "description": "Writes the weekly recap",
        "system_prompt": "",
        "plugins": None,
        "knowledge": None,
        "is_default": False,
        **fields,
    }


def _ids_sharing_a_colour() -> tuple[str, str]:
    seen: dict[str, str] = {}
    while True:
        candidate = str(uuid.uuid4())
        colour = glass_colour(candidate)
        if colour in seen:
            return seen[colour], candidate
        seen[colour] = candidate


def test_repository_round_trip_and_owner_choice_is_not_overwritten(repo):
    repo.upsert("a1", colour="cobalt", accessory="glasses", role="analyst", source="auto", basis="b1")
    assert repo.get_many(["a1", "missing"])["a1"]["accessory"] == "glasses"
    assert "missing" not in repo.get_many(["a1", "missing"])
    repo.upsert("a1", colour="rose", accessory="cap", shape="cloud", role=None, source="owner", basis="b1")
    repo.upsert("a1", colour="lime", accessory="bowtie", shape="egg", role="sales", source="ai", basis="b2")
    stored = repo.get_many(["a1"])["a1"]
    assert (stored["colour"], stored["accessory"], stored["shape"], stored["source"]) == (
        "rose",
        "cap",
        "cloud",
        "owner",
    )
    repo.delete("a1")
    assert repo.get_many(["a1"]) == {}


def test_two_agents_of_one_owner_with_the_same_role_do_not_share_a_look(repo):
    first, second = _ids_sharing_a_colour()
    looks = agent_looks.looks_for_agents([_agent(first), _agent(second)], allow_ai=False)
    assert looks[first]["accessory"] == looks[second]["accessory"]
    assert looks[first]["colour"] != looks[second]["colour"]
    assert {looks[first]["colour"], looks[second]["colour"]} <= set(GLASS_COLORS)
    assert agent_looks.looks_for_agents([_agent(second), _agent(first)], allow_ai=False) == looks


def test_agents_of_different_owners_avoid_an_exact_twin(repo):
    first, second = _ids_sharing_a_colour()
    looks = agent_looks.looks_for_agents([_agent(first), _agent(second, owner="u_other")], allow_ai=False)
    assert looks[first]["accessory"] == looks[second]["accessory"]
    assert looks[first]["colour"] != looks[second]["colour"]


def test_owner_choice_survives_a_purpose_change_but_auto_follows_it(repo):
    owned, auto = str(uuid.uuid4()), str(uuid.uuid4())
    repo.upsert(
        owned,
        colour="midnight",
        accessory="monocle",
        role="finance",
        source="owner",
        basis=purpose_basis(_agent(owned)),
    )
    agent_looks.looks_for_agents([_agent(auto)], allow_ai=False, writer=OWNER)
    stored_colour = repo.get_many([auto])[auto]["colour"]

    changed = {"name": "Support triage", "description": "Sorts customer tickets"}
    looks = agent_looks.looks_for_agents(
        [_agent(owned, **changed), _agent(auto, **changed)], allow_ai=False, writer=OWNER
    )
    assert (looks[owned]["colour"], looks[owned]["accessory"], looks[owned]["source"]) == (
        "midnight",
        "monocle",
        "owner",
    )
    assert looks[auto]["accessory"] == "headset"
    assert looks[auto]["colour"] == stored_colour
    assert looks[auto]["accessory"] in ACCESSORIES


def test_default_agent_has_no_look(repo):
    assert agent_looks.looks_for_agents([_agent(str(uuid.uuid4()), is_default=True)]) == {}


def test_model_refinement_replaces_the_keyword_accessory_for_the_same_purpose(repo, monkeypatch):
    agent = _agent(str(uuid.uuid4()))
    agent_looks.looks_for_agents([agent], allow_ai=False, writer=OWNER)
    basis = purpose_basis(agent)
    monkeypatch.setattr("app.agent_avatar_ai.infer_role", lambda row: "sales")
    agent_looks._refine_with_ai({k: agent[k] for k in agent_looks._SNAPSHOT_FIELDS}, basis)
    stored = repo.get_many([agent["id"]])[agent["id"]]
    assert (stored["accessory"], stored["role"], stored["source"]) == ("bowtie", "sales", "ai")

    agent_looks._refine_with_ai({k: agent[k] for k in agent_looks._SNAPSHOT_FIELDS}, "stale-basis")
    assert repo.get_many([agent["id"]])[agent["id"]]["basis"] == basis


@pytest.fixture
def api(tmp_path, monkeypatch, pg_engine):
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    monkeypatch.setattr("app.switches.switch_value", lambda name: name == "agent_glass_avatars")
    monkeypatch.setattr(agent_looks, "_enqueue_ai", lambda row, basis: None)
    users_repo().create(id="owner1", email="owner@test.com", name="Owner")
    users_repo().create(id="other1", email="other@test.com", name="Other")
    return {
        "client": client,
        "admin": {"Authorization": f"Bearer {admin_token}"},
        "owner": {"Authorization": f"Bearer {create_access_token('owner1', 'owner@test.com')}"},
        "other": {"Authorization": f"Bearer {create_access_token('other1', 'other@test.com')}"},
    }


def test_owner_picks_a_look_and_asks_agnes_to_choose_again(api):
    client, owner = api["client"], api["owner"]
    created = client.post("/api/v1/agents", json={"name": "Weekly digest"}, headers=owner)
    assert created.status_code == 201
    agent_id = created.json()["id"]
    assert created.json()["avatar"]["accessory"] == "pencil"

    picked = client.put(
        f"/api/v1/agents/{agent_id}/avatar",
        json={"colour": "midnight", "accessory": "monocle", "shape": "cloud"},
        headers=owner,
    )
    assert picked.json() == {"colour": "midnight", "accessory": "monocle", "shape": "cloud", "source": "owner"}
    client.put(f"/api/v1/agents/{agent_id}", json={"description": "Sorts customer tickets"}, headers=owner)
    assert client.get(f"/api/v1/agents/{agent_id}", headers=owner).json()["avatar"]["colour"] == "midnight"
    looks = client.get("/api/v1/agents/avatar-looks", headers=owner).json()["looks"]
    assert looks[agent_id] == ["midnight", "monocle", "cloud"]

    reset = client.delete(f"/api/v1/agents/{agent_id}/avatar", headers=owner)
    assert reset.status_code == 200
    assert reset.json()["source"] == "auto"
    assert reset.json()["accessory"] != "monocle"
    assert reset.json()["shape"] == glass_shape(agent_id)


def test_only_someone_who_may_edit_the_agent_can_change_its_look(api):
    client = api["client"]
    agent_id = client.post("/api/v1/agents", json={"name": "Private"}, headers=api["owner"]).json()["id"]
    body = {"colour": "rose"}
    assert client.put(f"/api/v1/agents/{agent_id}/avatar", json=body, headers=api["other"]).status_code == 404
    assert client.put(f"/api/v1/agents/{agent_id}/avatar", json=body, headers=api["admin"]).status_code == 403
    assert client.delete(f"/api/v1/agents/{agent_id}/avatar", headers=api["other"]).status_code == 404
    assert client.put(f"/api/v1/agents/{agent_id}/avatar", json={}, headers=api["owner"]).status_code == 400
    assert (
        client.put(f"/api/v1/agents/{agent_id}/avatar", json={"colour": "x"}, headers=api["owner"]).status_code == 400
    )
    assert (
        client.put(f"/api/v1/agents/{agent_id}/avatar", json={"accessory": "x"}, headers=api["owner"]).status_code
        == 400
    )
    assert client.put(f"/api/v1/agents/{agent_id}/avatar", json={"shape": "x"}, headers=api["owner"]).status_code == 400
