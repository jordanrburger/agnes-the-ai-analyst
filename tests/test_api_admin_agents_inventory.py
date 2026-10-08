from __future__ import annotations

import json

import pytest

from app.api.admin_agents import AdminAgentTokensRevoked
from app.services.admin_agents_inventory import AdminAgentRow, AdminAgentsInventory, build_inventory


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


REPRESENTATIVE_ROW = {
    "id": "bo-reviewer",
    "name": "Ticket reviewer",
    "slug": "ticket-reviewer",
    "role": "Reviews tickets",
    "status": "ready",
    "is_default": False,
    "owner_id": "bo",
    "owner_email": "bo@test.com",
    "owner_name": "Bo",
    "owner_state": "deactivated",
    "reach": {
        "kind": "narrowed",
        "knowledge": 2,
        "plugins": 1,
        "knowledge_names": ["Finance pack", "Sales memory"],
        "plugin_names": ["Ticketing"],
        "tables_mode": "all",
        "plugins_mode": "selected",
        "connections_mode": "selected",
        "memory_mode": "selected",
        "packages": 1,
        "collections": 0,
        "memory_domains": 1,
        "skills": 1,
        "connections": 0,
    },
    "shares": [
        {
            "group_id": "g-1",
            "group": "Everyone",
            "requirement": "available",
            "granted_by": None,
            "granted_at": None,
            "source": None,
        }
    ],
    "shares_known": True,
    "pending_shares": [],
    "live_tokens": 2,
    "tokens_known": True,
    "updated_at": "2026-09-01 10:00:00",
}


@pytest.fixture
def world(seeded_app):
    from src.repositories import access_token_repo, agents_repo, resource_grants_repo, user_groups_repo, users_repo

    users_repo().create(id="ada", email="ada@test.com", name="Ada")
    users_repo().create(id="bo", email="bo@test.com", name="Bo")
    users_repo().update("bo", active=False)
    repo = agents_repo()
    repo.get_or_create_default("ada")
    repo.create(id="ada-analyst", owner_user_id="ada", name="Revenue analyst", slug="revenue-analyst", status="ready")
    repo.create(id="bo-reviewer", owner_user_id="bo", name="Ticket reviewer", slug="ticket-reviewer", status="ready")
    everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
    resource_grants_repo().create(everyone["id"], "agent", "ada-analyst", assigned_by="ada")
    access_token_repo().create(id="tok-bo", user_id="bo", name="t", token_hash="h", prefix="p", agent_id="bo-reviewer")
    return seeded_app


def test_a_representative_row_dumps_to_the_untyped_dict():
    assert AdminAgentRow.model_validate(REPRESENTATIVE_ROW).model_dump() == REPRESENTATIVE_ROW


def test_the_inventory_dumps_to_the_untyped_dict(world):
    raw = build_inventory()
    assert raw["rows"]
    assert AdminAgentsInventory.model_validate(raw).model_dump() == raw


def test_the_endpoint_returns_the_inventory_unchanged(world):
    r = world["client"].get("/api/admin/agents", headers=_auth(world["admin_token"]))
    assert r.status_code == 200, r.text
    assert r.json() == json.loads(json.dumps(build_inventory(), default=str))
    body = r.json()
    assert body["leaver_count"] == 1
    assert body["leaver_tokens"] == 1
    reviewer = next(row for row in body["rows"] if row["id"] == "bo-reviewer")
    assert reviewer["owner_state"] == "deactivated"
    analyst = next(row for row in body["rows"] if row["id"] == "ada-analyst")
    assert [s["group"] for s in analyst["shares"]] == ["Everyone"]


def test_a_non_admin_cannot_read_the_inventory(world):
    r = world["client"].get("/api/admin/agents", headers=_auth(world["analyst_token"]))
    assert r.status_code == 403


def test_revoke_tokens_keeps_its_wire_shape(world):
    r = world["client"].post("/api/admin/agents/bo-reviewer/revoke-tokens", headers=_auth(world["admin_token"]))
    assert r.status_code == 200, r.text
    assert r.json() == {"agent_id": "bo-reviewer", "revoked": 1}
    assert AdminAgentTokensRevoked.model_validate(r.json()).model_dump() == r.json()


def test_the_inventory_makes_no_per_agent_lookups(world, monkeypatch):
    import app.api.agents_admin as agents_admin

    def _per_agent(*_args, **_kwargs):
        raise AssertionError("the inventory must not look anything up per agent")

    monkeypatch.setattr(agents_admin, "_schedule_count", _per_agent)
    monkeypatch.setattr(agents_admin, "_prompt_binding_git_path", _per_agent)
    rows = {row["id"]: row for row in build_inventory()["rows"]}
    assert rows["ada-analyst"]["status"] == "ready"
    assert rows["ada-analyst"]["reach"] == {
        "kind": "all",
        "knowledge": 0,
        "plugins": 0,
        "knowledge_names": [],
        "plugin_names": [],
        "tables_mode": "all",
        "plugins_mode": "all",
        "connections_mode": "all",
        "memory_mode": "all",
        "packages": 0,
        "collections": 0,
        "memory_domains": 0,
        "skills": 0,
        "connections": 0,
    }


def test_reach_counts_attachments_by_type(world):
    from src.repositories import agents_repo, data_packages_repo, memory_domains_repo

    pkg = data_packages_repo().create(
        name="Finance", slug="finance", description=None, icon=None, color=None, created_by="ada"
    )
    agents_repo().update("ada-analyst", tables_mode="selected")
    agents_repo().set_scope("ada-analyst", [("data_package", pkg), ("plugin", "m/one"), ("plugin", "m/two")])
    reach = next(r for r in build_inventory()["rows"] if r["id"] == "ada-analyst")["reach"]
    assert (reach["packages"], reach["collections"], reach["memory_domains"], reach["skills"]) == (1, 0, 0, 2)
