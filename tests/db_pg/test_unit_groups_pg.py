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


def test_a_record_with_only_a_bare_unit_does_not_join(tmp_path, monkeypatch, pg_engine):
    from src.repositories import users_repo

    client, admin, _ = _client(tmp_path, monkeypatch, pg_engine)
    group = _create(client, admin, "Sales below", SALES).json()["id"]
    users_repo().create(id="u-bo", email="bo@example.com", name="bo")
    plan, applied = _upsert(client, admin, [{"email": "bo@example.com", "unit": "Sales"}])
    assert applied.status_code == 200, applied.text
    assert "unit_group_access" not in {n["code"] for n in plan["notices"]}
    assert "bo" not in _members(client, admin, group)
    preview = client.post("/api/admin/unit-groups/preview", json={"unit_path": SALES}, headers=admin).json()
    assert (preview["would_join"], preview["bare_unit_only"], "bo" in preview["sample"]) == (6, 1, False)
    assert client.get(f"/api/admin/unit-groups/{group}", headers=admin).json()["bare_unit_only"] == 1

    plan, applied = _upsert(client, admin, [{"email": "sales0@example.com", "unit": "Sales"}])
    assert applied.status_code == 200, applied.text
    notice = next(n for n in plan["notices"] if n["code"] == "unit_group_access")
    assert (notice["detail"]["groups"][0]["leaving"], notice["detail"]["groups"][0]["joining"]) == (1, 0)
    assert "sales0" not in _members(client, admin, group)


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


def _super_admin_mode(tmp_path) -> dict:
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id="u-boss", email="boss@example.com", name="Boss")
    _features(tmp_path, access={"super_admin_enabled": True, "super_admins": ["boss@example.com"]})
    return {"Authorization": f"Bearer {create_access_token('u-boss', 'boss@example.com')}"}


def _right(group_id: str, right: str) -> dict:
    return {"group_id": group_id, "resource_type": right, "resource_id": right}


def test_a_unit_group_never_holds_a_super_admin_only_right(tmp_path, monkeypatch, pg_engine):
    from src.repositories import resource_grants_repo

    client, admin, _ = _client(tmp_path, monkeypatch, pg_engine)
    group = _create(client, admin, "Ops", OPS).json()["id"]
    plain = client.post("/api/admin/groups", json={"name": "Auditors"}, headers=admin).json()["id"]
    boss = _super_admin_mode(tmp_path)

    single = client.post("/api/admin/grants", json=_right(group, "transcript_access"), headers=boss)
    assert (single.status_code, single.json()["detail"]["error"]) == (409, "unit_group_protected_right")
    batch = client.post(
        "/api/admin/grants:batch", json={"items": [{"op": "create", **_right(group, "audit_log_access")}]}, headers=boss
    )
    assert batch.status_code == 422, batch.text
    assert [item["error"] for item in batch.json()["detail"]["items"]] == ["unit_group_protected_right"]
    assert resource_grants_repo().list_for_groups([group], include_everyone=False) == []
    assert client.post("/api/admin/grants", json=_right(plain, "transcript_access"), headers=boss).status_code == 201


def test_a_unit_group_holding_a_protected_right_anyway_is_not_repointed(tmp_path, monkeypatch, pg_engine):
    from src.repositories import resource_grants_repo

    client, admin, _ = _client(tmp_path, monkeypatch, pg_engine)
    group = _create(client, admin, "Ops", OPS).json()["id"]
    resource_grants_repo().create(group, "transcript_access", "transcript_access", assigned_by="admin1")
    boss = _super_admin_mode(tmp_path)
    url = f"/api/admin/unit-groups/{group}"
    assert client.patch(url, json={"unit_path": SALES, "dry_run": True}, headers=admin).status_code == 200
    by_admin = client.patch(url, json={"unit_path": SALES}, headers=admin)
    assert (by_admin.status_code, by_admin.json()["detail"]) == (403, "super_admin_required")
    by_boss = client.patch(url, json={"unit_path": SALES}, headers=boss)
    assert (by_boss.status_code, by_boss.json()["detail"]["error"]) == (409, "unit_group_protected_right")
    assert _members(client, admin, group) == {"ops0", "ops1"}
