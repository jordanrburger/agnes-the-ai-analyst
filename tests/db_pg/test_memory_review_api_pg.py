from __future__ import annotations

import json

import pytest

pytestmark = pytest.mark.pg


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def api(pg_engine_with_schema, monkeypatch, tmp_path):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine_with_schema)
    from app.auth.jwt import create_access_token
    from src.repositories import (
        improvement_proposals_repo,
        memory_domains_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
    )

    memory_domains_repo().ensure_seed(domain_id="md_finance", slug="finance", name="Finance")
    memory_domains_repo().ensure_seed(domain_id="md_data", slug="data", name="Data")
    group = user_groups_repo().create("Finance curators", created_by="admin1")
    user_group_members_repo().add_member("analyst1", group["id"], "admin", "admin1")
    resource_grants_repo().create(group["id"], "memory_domain_curation", "md_finance", assigned_by="admin1")
    proposals = improvement_proposals_repo()

    def propose(domains=("md_finance",), action="create", target_id=None):
        return proposals.create(
            action=action,
            subject="definition of bench",
            target_id=target_id,
            payload={
                "title": "definition of bench",
                "statement": "Bench means the is_bench flag.",
                "entities": [],
                "audience": "all",
                "domain_ids": list(domains),
                "conflict_item_ids": [],
            },
            evidence=[
                {
                    "evidence_kind": "signal",
                    "source": "chat",
                    "thread_id": "c1",
                    "user_id": "u1",
                    "statement": "Bench means the is_bench flag.",
                    "evidence_quote": "bench is the is_bench flag",
                }
            ],
        )

    return {
        "client": client,
        "admin": _auth(admin_token),
        "curator": _auth(create_access_token("analyst1", "analyst@test.com")),
        "propose": propose,
    }


def test_an_admin_lists_and_reads_a_proposal_with_its_evidence(api):
    proposal = api["propose"]()
    c = api["client"]
    listed = c.get("/api/memory/proposals", headers=api["admin"])
    assert listed.status_code == 200, listed.text
    assert [p["id"] for p in listed.json()["proposals"]] == [proposal["id"]]
    detail = c.get(f"/api/memory/proposals/{proposal['id']}", headers=api["admin"])
    assert detail.status_code == 200
    assert detail.json()["evidence"][0]["evidence_quote"] == "bench is the is_bench flag"
    assert detail.json()["support_distinct_users"] == 1


def test_approving_creates_an_item_visible_in_the_item_list(api):
    proposal = api["propose"]()
    c = api["client"]
    decided = c.patch(
        f"/api/memory/proposals/{proposal['id']}",
        json={"decision": "approve", "statement": "Bench means the is_bench flag on assignments."},
        headers=api["admin"],
    )
    assert decided.status_code == 200, decided.text
    item_id = decided.json()["item"]["id"]
    assert decided.json()["proposal"]["status"] == "applied"
    items = c.get("/api/memory/items", headers=api["admin"]).json()["items"]
    assert [i["id"] for i in items] == [item_id]
    detail = c.get(f"/api/memory/items/{item_id}", headers=api["admin"]).json()
    assert detail["statement"] == "Bench means the is_bench flag on assignments."
    assert [r["revision"] for r in detail["revisions"]] == [1]


def test_deciding_twice_is_a_conflict(api):
    proposal = api["propose"]()
    c = api["client"]
    assert (
        c.patch(
            f"/api/memory/proposals/{proposal['id']}", json={"decision": "reject"}, headers=api["admin"]
        ).status_code
        == 200
    )
    again = c.patch(f"/api/memory/proposals/{proposal['id']}", json={"decision": "approve"}, headers=api["admin"])
    assert again.status_code == 409
    assert again.json()["detail"]["error"] == "proposal_not_open"


def test_a_curator_sees_and_decides_only_their_domain(api):
    mine = api["propose"](("md_finance",))
    other = api["propose"](("md_data",))
    unassigned = api["propose"](())
    c = api["client"]
    listed = c.get("/api/memory/proposals", headers=api["curator"])
    assert listed.status_code == 200
    assert {p["id"] for p in listed.json()["proposals"]} == {mine["id"]}
    assert c.get(f"/api/memory/proposals/{other['id']}", headers=api["curator"]).status_code == 403
    assert (
        c.patch(
            f"/api/memory/proposals/{other['id']}", json={"decision": "approve"}, headers=api["curator"]
        ).status_code
        == 403
    )
    assert (
        c.patch(
            f"/api/memory/proposals/{unassigned['id']}", json={"decision": "approve"}, headers=api["curator"]
        ).status_code
        == 403
    )
    assert (
        c.patch(f"/api/memory/proposals/{mine['id']}", json={"decision": "approve"}, headers=api["curator"]).status_code
        == 200
    )


def test_a_curator_cannot_move_a_proposal_into_another_domain(api):
    mine = api["propose"](("md_finance",))
    moved = api["client"].patch(
        f"/api/memory/proposals/{mine['id']}",
        json={"decision": "approve", "domain_ids": ["md_data"]},
        headers=api["curator"],
    )
    assert moved.status_code == 403


def test_someone_without_a_grant_is_refused(api, monkeypatch):
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id="stranger1", email="stranger@test.com", name="Stranger")
    stranger = _auth(create_access_token("stranger1", "stranger@test.com"))
    c = api["client"]
    assert c.get("/api/memory/proposals", headers=stranger).status_code == 403
    assert c.get("/api/memory/items", headers=stranger).status_code == 403


@pytest.mark.parametrize("principal_type", ["SessionPrincipal", "AgentPrincipal", "DataAppViewerPrincipal"])
def test_a_restricted_principal_is_refused_not_crashed(api, principal_type):
    import app.auth.session_principal as principals
    from app.auth.dependencies import get_current_user

    proposal = api["propose"]()
    principal_cls = getattr(principals, principal_type)
    principal = principal_cls.__new__(principal_cls)
    c = api["client"]
    c.app.dependency_overrides[get_current_user] = lambda: principal
    try:
        responses = [
            c.get("/api/memory/proposals"),
            c.get(f"/api/memory/proposals/{proposal['id']}"),
            c.patch(f"/api/memory/proposals/{proposal['id']}", json={"decision": "approve"}),
            c.get("/api/memory/items"),
            c.get("/api/memory/items/mem_x"),
            c.post("/api/memory/items/mem_x/retire", json={}),
        ]
    finally:
        c.app.dependency_overrides.pop(get_current_user, None)
    assert [r.status_code for r in responses] == [403] * len(responses)
    assert {r.json()["detail"]["error"] for r in responses} == {"not_a_curator"}


def test_an_invalid_edit_is_unprocessable(api):
    proposal = api["propose"]()
    response = api["client"].patch(
        f"/api/memory/proposals/{proposal['id']}",
        json={"decision": "approve", "audience": "everyone"},
        headers=api["admin"],
    )
    assert response.status_code == 422
    assert response.json()["detail"]["error"] == "invalid_audience"


def test_retiring_an_item(api):
    proposal = api["propose"]()
    c = api["client"]
    item_id = c.patch(
        f"/api/memory/proposals/{proposal['id']}", json={"decision": "approve"}, headers=api["admin"]
    ).json()["item"]["id"]
    retired = c.post(f"/api/memory/items/{item_id}/retire", json={"note": "outdated"}, headers=api["curator"])
    assert retired.status_code == 200, retired.text
    assert retired.json()["status"] == "retired"
    again = c.post(f"/api/memory/items/{item_id}/retire", json={}, headers=api["admin"])
    assert again.status_code == 409


def test_a_retirement_is_audited_with_its_actor_and_note(api):
    from src.repositories import audit_repo

    proposal = api["propose"]()
    c = api["client"]
    item_id = c.patch(
        f"/api/memory/proposals/{proposal['id']}", json={"decision": "approve"}, headers=api["admin"]
    ).json()["item"]["id"]
    assert (
        c.post(f"/api/memory/items/{item_id}/retire", json={"note": "outdated"}, headers=api["curator"]).status_code
        == 200
    )
    rows, _ = audit_repo().query(action="memory.item_retire", limit=10)
    assert len(rows) == 1
    params = rows[0]["params"]
    params = json.loads(params) if isinstance(params, str) else params
    assert rows[0]["user_id"] == "analyst1"
    assert rows[0]["resource"] == f"memory_item:{item_id}"
    assert params["note"] == "outdated"


def test_unknown_ids_are_not_found(api):
    c = api["client"]
    assert c.get("/api/memory/proposals/prop_missing", headers=api["admin"]).status_code == 404
    assert c.get("/api/memory/items/mem_missing", headers=api["admin"]).status_code == 404
    assert (
        c.patch("/api/memory/proposals/prop_missing", json={"decision": "reject"}, headers=api["admin"]).status_code
        == 404
    )
