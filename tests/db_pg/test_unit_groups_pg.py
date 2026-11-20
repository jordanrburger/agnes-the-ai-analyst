from __future__ import annotations

import yaml

from ._parity_sweep_util import build_seeded_client

SOURCE = "/api/admin/directory/sources/hr"
STAMP = "2026-11-10T08:00:00Z"
CO = ["Co"]
SALES = ["Co", "Sales"]
PRAGUE = ["Co", "Sales", "Prague"]
OPS = ["Co", "Ops"]


def _features(tmp_path, access=None, **flags) -> None:
    from app import instance_config

    base = {"directory": True, "people": True, "unit_groups": True, "service_accounts_v2": True}
    config = {"features": {**base, **flags}, **({"access": access} if access else {})}
    (tmp_path / "state" / "instance.yaml").write_text(yaml.dump(config))
    instance_config._instance_config = None


def _client(tmp_path, monkeypatch, pg_engine):
    from src.repositories import users_repo

    client, token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _features(tmp_path)
    admin = {"Authorization": f"Bearer {token}"}
    rows = []
    for unit, count in ((PRAGUE, 4), (SALES, 2), (OPS, 2)):
        for i in range(count):
            email = f"{unit[-1].lower()}{i}@example.com"
            users_repo().create(id=f"u-{unit[-1].lower()}{i}", email=email, name=email.split("@")[0])
            rows.append({"email": email, "unit_path": unit})
    rows.append({"email": "newcomer@example.com", "unit_path": PRAGUE})
    assert client.put(SOURCE, json={"generated_at": STAMP, "rows": rows}, headers=admin).status_code == 200
    return client, admin, rows


def _create(client, admin, name, path, **extra):
    return client.post("/api/admin/unit-groups", json={"name": name, "unit_path": path, **extra}, headers=admin)


def _members(client, admin, group_id) -> set[str]:
    r = client.get(f"/api/admin/groups/{group_id}/members", headers=admin)
    assert r.status_code == 200, r.text
    assert {m["source"] for m in r.json()} <= {"directory"}
    return {m["email"].split("@")[0] for m in r.json()}


def _group_events(client, admin, email) -> list[tuple[str, str, str]]:
    changes = client.get("/api/directory/changes", params={"since": "2026-01-01T00:00:00Z"}, headers=admin).json()
    return [
        (c["kind"], (c["before"] or c["after"])["group"], c["source"])
        for c in reversed(changes["data"])
        if c["email"] == email and c["kind"].startswith("group_")
    ]


def _upsert(client, admin, rows, mode="upsert", accept=()):
    plan = client.post(f"{SOURCE}/imports", json={"generated_at": STAMP, "mode": mode, "rows": rows}, headers=admin)
    assert plan.status_code == 201, plan.text
    applied = client.post(
        f"{SOURCE}/imports/{plan.json()['plan_id']}/apply", json={"accept": list(accept)}, headers=admin
    )
    return plan.json(), applied


def test_a_unit_group_holds_the_unit_and_below_or_only_the_unit(tmp_path, monkeypatch, pg_engine):
    client, admin, _ = _client(tmp_path, monkeypatch, pg_engine)
    preview = client.post("/api/admin/unit-groups/preview", json={"unit_path": SALES}, headers=admin).json()
    assert (preview["would_join"], preview["without_account"], len(preview["sample"])) == (6, 1, 6)

    below = _create(client, admin, "Sales below", SALES)
    assert below.status_code == 201, below.text
    assert below.json()["joined"] == 6
    fetched = client.get(f"/api/admin/unit-groups/{below.json()['id']}", headers=admin).json()
    listed_units = {g["id"]: g for g in client.get("/api/admin/unit-groups", headers=admin).json()}
    assert (fetched["without_account"], listed_units[below.json()["id"]]["without_account"]) == (1, 1)
    assert _members(client, admin, below.json()["id"]) == {
        "prague0",
        "prague1",
        "prague2",
        "prague3",
        "sales0",
        "sales1",
    }
    only = _create(client, admin, "Sales only", SALES, include_below=False)
    assert _members(client, admin, only.json()["id"]) == {"sales0", "sales1"}

    listed = {g["name"]: g for g in client.get("/api/admin/groups", headers=admin).json()}
    assert (
        listed["Sales only"]["origin"],
        listed["Sales only"]["unit_path"],
        listed["Sales only"]["include_below"],
    ) == (
        "directory",
        SALES,
        False,
    )
    assert _create(client, admin, "Nowhere", ["Co", "Nope"]).status_code == 422


def test_moving_leaving_and_returning_follow_the_directory(tmp_path, monkeypatch, pg_engine):
    client, admin, _ = _client(tmp_path, monkeypatch, pg_engine)
    group = _create(client, admin, "Sales below", SALES).json()["id"]

    moved, applied = _upsert(
        client,
        admin,
        [{"email": "prague0@example.com", "unit_path": OPS}, {"email": "ops0@example.com", "unit_path": PRAGUE}],
    )
    assert applied.status_code == 200, applied.text
    assert "unit_group_access" in {n["code"] for n in moved["notices"]}
    assert _members(client, admin, group) == {"prague1", "prague2", "prague3", "sales0", "sales1", "ops0"}
    changes = client.get("/api/directory/changes", params={"since": "2026-01-01T00:00:00Z"}, headers=admin).json()[
        "data"
    ]
    assert {(c["email"], c["kind"]) for c in changes if c["kind"].startswith("group_")} >= {
        ("prague0@example.com", "group_left"),
        ("ops0@example.com", "group_joined"),
    }

    ops = _create(client, admin, "Ops", OPS).json()["id"]
    assert _upsert(client, admin, [{"email": "sales1@example.com"}], mode="delete")[1].status_code == 200
    assert "sales1" not in _members(client, admin, group)
    assert _upsert(client, admin, [{"email": "sales1@example.com", "unit_path": OPS}])[1].status_code == 200
    assert ("sales1" in _members(client, admin, ops), "sales1" in _members(client, admin, group)) == (True, False)
    assert [e[:2] for e in _group_events(client, admin, "sales1@example.com")] == [
        ("group_joined", "Sales below"),
        ("group_left", "Sales below"),
        ("group_joined", "Ops"),
    ]

    moved_by_admin = client.patch(
        "/api/admin/directory/people/sales0@example.com", json={"unit_path": OPS}, headers=admin
    )
    assert moved_by_admin.status_code == 200, moved_by_admin.text
    assert _group_events(client, admin, "sales0@example.com")[-2:] == [
        ("group_left", "Sales below", "admin"),
        ("group_joined", "Ops", "admin"),
    ]


def test_an_account_joins_when_it_pairs_with_the_person(tmp_path, monkeypatch, pg_engine):
    from src.repositories import users_repo

    client, admin, _ = _client(tmp_path, monkeypatch, pg_engine)
    group = _create(client, admin, "Prague", PRAGUE).json()["id"]
    assert "other" not in _members(client, admin, group)
    users_repo().create(id="u-other", email="other@example.com", name="Other")
    linked = client.post(
        "/api/admin/directory/people/newcomer@example.com/link", json={"user_id": "u-other"}, headers=admin
    )
    assert linked.status_code == 200, linked.text
    assert "other" in _members(client, admin, group)


def test_members_of_a_unit_group_are_not_edited_by_hand(tmp_path, monkeypatch, pg_engine):
    client, admin, _ = _client(tmp_path, monkeypatch, pg_engine)
    group = _create(client, admin, "Ops", OPS).json()["id"]
    added = client.post(f"/api/admin/groups/{group}/members", json={"email": "sales0@example.com"}, headers=admin)
    assert (added.status_code, added.json()["detail"]["error"]) == (409, "unit_group_members_managed")
    removed = client.delete(f"/api/admin/groups/{group}/members/u-ops0", headers=admin)
    assert (removed.status_code, removed.json()["detail"]["error"]) == (409, "unit_group_members_managed")


def test_an_import_that_empties_a_unit_group_waits_until_accepted(tmp_path, monkeypatch, pg_engine):
    client, admin, rows = _client(tmp_path, monkeypatch, pg_engine)
    group = _create(client, admin, "Ops", OPS).json()["id"]
    renamed = [{**r, "unit_path": ["Co", "Operations"]} if r["unit_path"] == OPS else r for r in rows]

    plan, blocked = _upsert(client, admin, renamed, mode="replace")
    guard = next(g for g in plan["guards"] if g["code"] == "unit_group_emptied")
    assert guard["accept"] == "unit_group_emptied"
    assert guard["detail"]["groups"][0]["leaving"] == guard["detail"]["groups"][0]["members"] == 2
    assert blocked.status_code == 409
    assert _members(client, admin, group) == {"ops0", "ops1"}

    applied = client.post(
        f"{SOURCE}/imports/{plan['plan_id']}/apply", json={"accept": ["unit_group_emptied"]}, headers=admin
    )
    assert applied.status_code == 200, applied.text
    assert _members(client, admin, group) == set()

    dry = client.patch(
        f"/api/admin/unit-groups/{group}", json={"unit_path": ["Co", "Operations"], "dry_run": True}, headers=admin
    )
    assert dry.json()["preview"]["would_join"] == 2
    repointed = client.patch(f"/api/admin/unit-groups/{group}", json={"unit_path": ["Co", "Operations"]}, headers=admin)
    assert (repointed.json()["joined"], repointed.json()["left"]) == (2, 0)
    assert _members(client, admin, group) == {"ops0", "ops1"}


def test_the_routes_answer_409_while_the_switch_is_off_and_existing_groups_keep_following(
    tmp_path, monkeypatch, pg_engine
):
    client, admin, _ = _client(tmp_path, monkeypatch, pg_engine)
    group = _create(client, admin, "Ops", OPS).json()["id"]
    _features(tmp_path, unit_groups=False)
    r = _create(client, admin, "Ops again", OPS)
    assert (r.status_code, r.json()["detail"]["error"]) == (409, "unit_groups_disabled")
    _, applied = _upsert(client, admin, [{"email": "ops1@example.com", "unit_path": SALES}])
    assert applied.status_code == 200, applied.text
    assert _members(client, admin, group) == {"ops0"}


def test_relinking_a_person_moves_the_membership_and_removing_the_source_goes_through(tmp_path, monkeypatch, pg_engine):
    from src.repositories import users_repo

    client, admin, _ = _client(tmp_path, monkeypatch, pg_engine)
    group = _create(client, admin, "Ops", OPS).json()["id"]
    users_repo().create(id="u-ops0-new", email="ops0.new@example.com", name="ops0new")
    linked = client.post(
        "/api/admin/directory/people/ops0@example.com/link", json={"user_id": "u-ops0-new"}, headers=admin
    )
    assert linked.status_code == 200, linked.text
    assert _members(client, admin, group) == {"ops0.new", "ops1"}
    removed = client.delete(SOURCE, headers=admin)
    assert removed.status_code == 200, removed.text
    assert _members(client, admin, group) == set()


def test_a_unit_only_record_follows_the_branch_people_places_it_in(tmp_path, monkeypatch, pg_engine):
    from src.repositories import users_repo

    client, admin, _ = _client(tmp_path, monkeypatch, pg_engine)
    group = _create(client, admin, "Sales below", SALES).json()["id"]
    users_repo().create(id="u-bo", email="bo@example.com", name="bo")
    assert _upsert(client, admin, [{"email": "bo@example.com", "unit": "Sales"}])[1].status_code == 200
    assert "bo" in _members(client, admin, group)
    preview = client.post("/api/admin/unit-groups/preview", json={"unit_path": SALES}, headers=admin).json()
    assert ("bo" in preview["sample"], preview["would_join"]) == (True, 7)

    assert _upsert(client, admin, [{"email": "x@example.com", "unit_path": ["Other", "Sales"]}])[1].status_code == 200
    assert "bo" not in _members(client, admin, group)


def test_a_service_account_paired_with_a_person_never_joins(tmp_path, monkeypatch, pg_engine):
    from src.repositories import users_repo

    client, admin, _ = _client(tmp_path, monkeypatch, pg_engine)
    group = _create(client, admin, "Ops", OPS).json()["id"]
    users_repo().create_service_account(id="u-svc", email="svc@example.com", name="svc")
    plan, applied = _upsert(
        client,
        admin,
        [{"email": "svc@example.com", "unit_path": OPS}, {"email": "nobody@example.com", "unit_path": OPS}],
    )
    assert applied.status_code == 200, applied.text
    assert "unit_group_access" not in {n["code"] for n in plan["notices"]}
    assert _members(client, admin, group) == {"ops0", "ops1"}
    preview = client.post("/api/admin/unit-groups/preview", json={"unit_path": OPS}, headers=admin).json()
    assert (preview["would_join"], preview["without_account"], "svc" in preview["sample"]) == (2, 1, False)


def _protected(tmp_path, monkeypatch, pg_engine):
    from app.auth.jwt import create_access_token
    from src.repositories import resource_grants_repo, users_repo

    client, admin, rows = _client(tmp_path, monkeypatch, pg_engine)
    group = _create(client, admin, "Ops", OPS).json()["id"]
    resource_grants_repo().create(group, "transcript_access", "transcript_access", assigned_by="admin1")
    users_repo().create(id="u-boss", email="boss@example.com", name="Boss")
    _features(tmp_path, access={"super_admin_enabled": True, "super_admins": ["boss@example.com"]})
    boss = {"Authorization": f"Bearer {create_access_token('u-boss', 'boss@example.com')}"}
    return client, admin, boss, group


def _refused(response) -> None:
    assert response.status_code == 403, response.text
    detail = response.json()["detail"]
    assert (detail if isinstance(detail, str) else detail["error"]) == "super_admin_required"


def test_only_a_super_admin_repoints_a_unit_group_with_protected_rights(tmp_path, monkeypatch, pg_engine):
    client, admin, boss, group = _protected(tmp_path, monkeypatch, pg_engine)
    url = f"/api/admin/unit-groups/{group}"
    assert client.patch(url, json={"unit_path": SALES, "dry_run": True}, headers=admin).status_code == 200
    _refused(client.patch(url, json={"unit_path": SALES}, headers=admin))
    assert _members(client, admin, group) == {"ops0", "ops1"}
    assert client.patch(url, json={"unit_path": SALES}, headers=boss).status_code == 200
    assert "sales0" in _members(client, admin, group)


def test_a_content_admin_cannot_move_a_person_into_a_protected_unit_group(tmp_path, monkeypatch, pg_engine):
    client, admin, _, group = _protected(tmp_path, monkeypatch, pg_engine)
    _refused(client.patch("/api/admin/directory/people/admin@test.com", json={"unit_path": OPS}, headers=admin))
    assert _members(client, admin, group) == {"ops0", "ops1"}
    record = client.get("/api/admin/directory/people/admin@test.com", headers=admin).json()
    assert record["edits"] == []


def test_a_content_admin_cannot_pair_an_account_into_a_protected_unit_group(tmp_path, monkeypatch, pg_engine):
    client, admin, _, group = _protected(tmp_path, monkeypatch, pg_engine)
    assert _upsert(client, admin, [{"email": "vacant@example.com", "unit_path": OPS}])[1].status_code == 200
    _refused(
        client.post("/api/admin/directory/people/vacant@example.com/link", json={"user_id": "admin1"}, headers=admin)
    )
    assert _members(client, admin, group) == {"ops0", "ops1"}


def test_a_content_admin_cannot_import_a_person_into_a_protected_unit_group(tmp_path, monkeypatch, pg_engine):
    client, admin, _, group = _protected(tmp_path, monkeypatch, pg_engine)
    _, applied = _upsert(client, admin, [{"email": "admin@test.com", "unit_path": OPS}])
    _refused(applied)
    assert _members(client, admin, group) == {"ops0", "ops1"}
