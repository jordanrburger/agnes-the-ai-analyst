from __future__ import annotations

import json

import pytest

from app.api.admin_agents import AdminAgentTokensRevoked
from app.services.admin_agents_inventory import AdminAgentsInventory, build_inventory


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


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
    assert [(s["group"], s["is_everyone"]) for s in analyst["shares"]] == [("Everyone", True)]


def test_the_inventory_leaves_out_default_agents_but_keeps_system_ones(world):
    from src.repositories import agents_repo, users_repo

    users_repo().create(id="sys-curator", email="memory-curator@system.local", name="Memory Curator")
    agents_repo().create(id="ag-curator", owner_user_id="sys-curator", name="Memory Curator", slug="memory-curator")
    body = build_inventory()
    assert not any(row["is_default"] for row in body["rows"])
    assert {row["id"] for row in body["rows"]} == {"ada-analyst", "bo-reviewer", "ag-curator"}
    assert body["total"] == 3
    assert body["owners"] == 3


def test_platform_agents_come_after_peoples_agents(world):
    from src.repositories import agents_repo, users_repo

    users_repo().create(id="aaa-curator", email="memory-curator@system.local", name="Memory Curator")
    agents_repo().create(id="ag-curator", owner_user_id="aaa-curator", name="Memory Curator", slug="memory-curator")
    agents_repo().create(id="ada-late", owner_user_id="ada", name="Zebra", slug="zebra", status="ready")
    states = [row["owner_state"] for row in build_inventory()["rows"]]
    assert states[-1] == "system"
    assert "system" not in states[:-1]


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
        "items": [],
    }


def test_reach_counts_attachments_by_type(world):
    from src.repositories import agents_repo, data_packages_repo, memory_domains_repo

    pkg = data_packages_repo().create(
        name="Finance", slug="finance", description=None, icon=None, color=None, created_by="ada"
    )
    agents_repo().update("ada-analyst", tables_mode="selected")
    agents_repo().set_scope(
        "ada-analyst",
        [("data_package", pkg), ("data_package", "deleted-package"), ("plugin", "m/one"), ("plugin", "m/churn-watch")],
    )
    reach = next(r for r in build_inventory()["rows"] if r["id"] == "ada-analyst")["reach"]
    assert (reach["packages"], reach["collections"], reach["memory_domains"], reach["skills"]) == (1, 0, 0, 2)
    assert reach["items"] == [
        {"type": "data_package", "name": "Finance"},
        {"type": "skill", "name": "Churn watch"},
        {"type": "skill", "name": "one"},
    ]
    assert sum(1 for i in reach["items"] if i["type"] == "data_package") == reach["packages"]


def test_each_row_carries_its_scheduled_run_health_from_one_read(world, monkeypatch):
    from datetime import UTC, datetime

    from app.services import agent_activity

    calls = []

    class _Repo:
        def schedule_health_for_agents(self, agent_ids, *, since):
            calls.append(sorted(agent_ids))
            return {
                "ada-analyst": {
                    "runs": 5,
                    "failed": 2,
                    "last_run_at": datetime.now(UTC),
                    "last_status": "failed",
                    "last_finished_status": "failed",
                    "failed_unhandled": True,
                    "owner_notified": True,
                }
            }

    monkeypatch.setattr(agent_activity, "agent_runs_repo", lambda: _Repo())

    raw = build_inventory()
    rows = {row["id"]: row for row in raw["rows"]}

    assert len(calls) == 1
    assert {"ada-analyst", "bo-reviewer"} <= set(calls[0])
    health = rows["ada-analyst"]["run_health"]
    assert (health["state"], health["runs_7d"], health["failed_7d"], health["owner_notified"]) == (
        "failing",
        5,
        2,
        True,
    )
    assert health["failed"] is True
    assert rows["bo-reviewer"]["run_health"] is None
    assert rows["bo-reviewer"]["run_health_known"] is True
    assert AdminAgentsInventory.model_validate(raw).model_dump() == raw


def test_run_health_is_unknown_where_runs_are_not_recorded(world):
    rows = {row["id"]: row for row in build_inventory()["rows"]}

    assert rows["ada-analyst"]["run_health"] is None
    assert rows["ada-analyst"]["run_health_known"] is False


def test_a_connection_that_signs_in_as_the_owner_says_so(world, monkeypatch):
    from app.services import admin_agents_inventory
    from src.repositories import agents_repo

    agents_repo().update("ada-analyst", connections_mode="selected")
    agents_repo().set_scope("ada-analyst", [("connection", "src-keboola"), ("connection", "src-jira")])
    monkeypatch.setattr(admin_agents_inventory, "_owner_sign_ins", lambda ids: {"ada-analyst": {"src-keboola"}})

    reach = next(r for r in build_inventory()["rows"] if r["id"] == "ada-analyst")["reach"]

    acts = {i["name"]: i["acts_as_owner"] for i in reach["items"] if i["type"] == "connection"}
    assert acts == {"src-keboola": True, "src-jira": False}


def test_connection_sign_ins_are_unknown_off_postgres(world):
    from app.services.admin_agents_inventory import _owner_sign_ins

    assert _owner_sign_ins(["ada-analyst"]) == {}


@pytest.mark.parametrize(
    ("slug", "name"),
    [
        ("sql-helper", "SQL helper"),
        ("csv-export", "CSV export"),
        ("churn_watch", "Churn watch"),
        ("api-crm-sync", "API CRM sync"),
        ("Forecast", "Forecast"),
        ("forecast", "forecast"),
    ],
)
def test_skill_names_read_like_the_agent_panel(slug, name):
    from app.services.admin_agents_inventory import friendly_name

    assert friendly_name(slug) == name


def test_skill_name_acronyms_match_the_agent_panel():
    from pathlib import Path

    from app.services.admin_agents_inventory import _ACRONYMS

    shared = Path(__file__).resolve().parents[1] / "web/src/features/agents-list/acronyms.json"
    assert _ACRONYMS == frozenset(json.loads(shared.read_text()))
