from __future__ import annotations

import hashlib
import uuid

import pytest
import sqlalchemy as sa

from src.artifacts.links import run_index_job
from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifact_search_links_pg import array_sections  # noqa: F401


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")


def _pat(user_id: str, email: str) -> str:
    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token(user_id=user_id, email=email, token_id=token_id, typ="pat")
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name="t",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        surface="all",
    )
    return token


def _sql(statement: str, **params) -> None:
    from src.repositories import artifacts_repo

    with artifacts_repo()._engine.begin() as conn:
        conn.execute(sa.text(statement), params)


def _publish(client, token: str, title: str) -> str:
    r = client.post("/api/artifacts", json={"markdown": f"# {title}\n\nbody"}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


@pytest.fixture
def world(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")
    from app.auth.jwt import create_access_token
    from src.grant_scopes import carrier_group_id
    from src.repositories import (
        artifacts_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    c = seeded_app_both["client"]
    person = seeded_app_both["analyst_token"]
    users_repo().create_service_account(id="svc1", email="svc1@test.com", name="Svc One")
    users_repo().create(id="sys1", email="sys1@test.com", name="Sys One")
    _sql("UPDATE users SET kind = 'system' WHERE id = 'sys1'")
    users_repo().create(id="loner1", email="loner1@test.com", name="Loner")
    svc_group = user_groups_repo().create(name="svc-readers")["id"]
    user_group_members_repo().add_member("svc1", svc_group, source="admin")

    ids = {
        "audience": _publish(c, person, "Zebra audience"),
        "grant": _publish(c, person, "Zebra grant"),
        "group": _publish(c, person, "Zebra group"),
        "direct": _publish(c, person, "Zebra direct"),
        "own": _publish(c, _pat("svc1", "svc1@test.com"), "Zebra own"),
    }
    _sql(
        "UPDATE artifacts SET visibility = 'instance', instance_audience = 'everyone' WHERE id = :a",
        a=ids["audience"],
    )
    resource_grants_repo().create(
        group_id=carrier_group_id(), resource_type="artifact", resource_id=ids["grant"], scope="everyone"
    )
    repo = artifacts_repo()
    repo.set_grant(ids["group"], svc_group, "contribute")
    with repo._engine.begin() as conn:
        repo.replace_user_grants(conn, ids["direct"], {"svc1": "read"}, actor_id="analyst1")
    return {
        "client": c,
        "ids": ids,
        "svc": _auth(_pat("svc1", "svc1@test.com")),
        "sys": _auth(_pat("sys1", "sys1@test.com")),
        "loner": _auth(create_access_token("loner1", "loner1@test.com")),
        "svc_group": svc_group,
        "person": person,
    }


def test_service_account_cannot_read_everyone_shared_but_keeps_other_reach(world):
    c, ids = world["client"], world["ids"]
    for key in ("audience", "grant"):
        assert c.get(f"/api/artifacts/{ids[key]}", headers=world["svc"]).status_code == 404, key
    for key in ("group", "direct", "own"):
        assert c.get(f"/api/artifacts/{ids[key]}", headers=world["svc"]).status_code == 200, key


def test_service_account_inside_the_everyone_group_still_cannot_read_everyone_shared(world):
    from src.grant_scopes import carrier_group_id
    from src.repositories import artifacts_repo, resource_grants_repo

    _sql(
        "INSERT INTO user_group_members (user_id, group_id, source, added_by) VALUES ('svc1', :g, 'admin', 'test')",
        g=carrier_group_id(),
    )
    c, ids = world["client"], world["ids"]
    for key in ("audience", "grant"):
        assert c.get(f"/api/artifacts/{ids[key]}", headers=world["svc"]).status_code == 404, key
    listed = {r["id"] for r in c.get("/api/artifacts?q=Zebra&limit=100", headers=world["svc"]).json()["data"]}
    assert ids["grant"] not in listed
    groups = [world["svc_group"], carrier_group_id()]
    assert ids["grant"] not in artifacts_repo().levels_for_artifacts(
        [ids["grant"]], "svc1", groups, include_everyone=False
    )
    assert not artifacts_repo().has_read_grant(ids["grant"], groups, include_everyone=False)
    assert artifacts_repo().has_read_grant(ids["grant"], [], include_everyone=True)
    resource_grants_repo().create(group_id=world["svc_group"], resource_type="artifact", resource_id=ids["direct"])
    assert artifacts_repo().has_read_grant(ids["direct"], groups, include_everyone=False)


def test_seeded_system_identity_cannot_read_everyone_shared(world):
    c, ids = world["client"], world["ids"]
    assert c.get(f"/api/artifacts/{ids['audience']}", headers=world["sys"]).status_code == 404
    assert c.get(f"/api/artifacts/{ids['grant']}", headers=world["sys"]).status_code == 404


def test_person_in_no_group_still_reads_everyone_shared(world):
    c, ids = world["client"], world["ids"]
    for key in ("audience", "grant"):
        assert c.get(f"/api/artifacts/{ids[key]}", headers=world["loner"]).status_code == 200, key
    for key in ("group", "direct", "own"):
        assert c.get(f"/api/artifacts/{ids[key]}", headers=world["loner"]).status_code == 404, key


@pytest.mark.parametrize("who", ["svc", "sys"])
def test_list_search_facets_and_owners_leave_everyone_shared_out(world, who):
    from src.repositories import artifacts_repo

    c, ids = world["client"], world["ids"]
    expected = {ids["group"], ids["direct"], ids["own"]} if who == "svc" else set()
    owners_expected = {"analyst1", "svc1"} if who == "svc" else set()

    listed = {r["id"] for r in c.get("/api/artifacts?limit=100", headers=world[who]).json()["data"]}
    assert listed == expected

    searched = {r["id"] for r in c.get("/api/artifacts?q=Zebra&limit=100", headers=world[who]).json()["data"]}
    assert searched == expected

    facets = c.get("/api/artifacts/facets?q=Zebra", headers=world[who]).json()
    assert facets["total"] == len(expected)
    assert {o["user_id"] for o in facets["owners"]} == owners_expected

    repo = artifacts_repo()
    uid = "svc1" if who == "svc" else "sys1"
    groups = [world["svc_group"]] if who == "svc" else []
    lexical = {r["id"] for r in repo.lexical_candidates(uid, q="Zebra", group_ids=groups, include_everyone=False)}
    assert lexical == expected
    owners, _ = repo.list_view_owners(uid, group_ids=groups, include_everyone=False)
    assert {o["owner_user_id"] for o in owners} == owners_expected
    assert set(repo.reachable_ids_for_user(uid, groups, include_everyone=False)) == expected


def test_person_search_still_includes_everyone_shared(world):
    c, ids = world["client"], world["ids"]
    searched = {r["id"] for r in c.get("/api/artifacts?q=Zebra&limit=100", headers=world["loner"]).json()["data"]}
    assert searched == {ids["audience"], ids["grant"]}


def test_an_owner_known_only_through_an_everyone_artifact_is_not_offered(world):
    from app.auth.jwt import create_access_token
    from src.repositories import artifacts_repo, users_repo

    users_repo().create(id="boss1", email="boss1@test.com", name="Boss")
    boss = create_access_token("boss1", "boss1@test.com")
    c = world["client"]
    created = _publish(c, boss, "Boss everyone")
    _sql("UPDATE artifacts SET visibility = 'instance', instance_audience = 'everyone' WHERE id = :a", a=created)

    svc_owners = {o["user_id"] for o in c.get("/api/artifacts/facets", headers=world["svc"]).json()["owners"]}
    assert "boss1" not in svc_owners and "svc1" in svc_owners
    person_owners = {o["user_id"] for o in c.get("/api/artifacts/facets", headers=world["loner"]).json()["owners"]}
    assert "boss1" in person_owners

    repo = artifacts_repo()
    hidden, _ = repo.list_view_owners("svc1", group_ids=[world["svc_group"]], include_everyone=False)
    assert "boss1" not in {o["owner_user_id"] for o in hidden}
    shown, _ = repo.list_view_owners("loner1", group_ids=[], include_everyone=True)
    assert "boss1" in {o["owner_user_id"] for o in shown}


def test_semantic_candidates_never_include_everyone_shared_for_a_service_account(
    world,
    array_sections,  # noqa: F811
):
    from src.artifacts import section_vectors
    from src.repositories import artifacts_repo

    sections, config = array_sections
    c, ids = world["client"], world["ids"]
    best = c.post(
        "/api/artifacts",
        json={"markdown": "# Capybara best\n\nThe capybara note.", "title": "Capybara best"},
        headers=_auth(world["person"]),
    )
    assert best.status_code == 201, best.text
    best_id = best.json()["id"]
    _sql("UPDATE artifacts SET visibility = 'instance', instance_audience = 'everyone' WHERE id = :a", a=best_id)
    for artifact_id in [best_id, *ids.values()]:
        assert run_index_job({"artifact_id": artifact_id}) == {"status": "indexed"}

    snapshot = section_vectors.load(sections, config.fingerprint, config.dimensions)

    def candidates(user_id: str, groups: list[str], include_everyone: bool) -> set[str]:
        found = artifacts_repo().semantic_candidates(
            user_id,
            query_vector="",
            fingerprint=config.fingerprint,
            memory=snapshot.scorer([1.0, 0.0, 0.0, 0.0]).sections_for([]),
            include_pages=True,
            group_ids=groups,
            include_everyone=include_everyone,
        )
        return {e["id"] for e in found}

    assert best_id not in candidates("svc1", [world["svc_group"]], False)
    assert best_id in candidates("loner1", [], True)
