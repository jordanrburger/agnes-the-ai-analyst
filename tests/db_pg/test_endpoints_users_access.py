"""TDD-first endpoint integration tests for the users + access cluster.

Written BEFORE the callsite swap is fully proven. These tests must pass
on BOTH backends through ``seeded_app_both`` — the same test runs once
against DuckDB (legacy) and once against Postgres (post-cutover).

If any test regresses after a callsite swap, the swap is wrong — revert.

Covered endpoints (load-bearing, not exhaustive):

  * GET   /api/users                          — admin lists every user
  * GET   /api/users/{id}                     — admin reads one user
  * GET   /api/admin/groups                   — admin lists user groups
  * POST  /api/admin/groups                   — admin creates a group
  * GET   /api/admin/groups/{id}              — admin reads a group
  * POST  /api/admin/groups/{id}/members      — adds a user to a group
  * GET   /api/admin/groups/{id}/members      — lists group members
  * POST  /api/me/onboarded                   — flips users.onboarded
"""
from __future__ import annotations

import pytest


# ---------------------------------------------------------------------------
# /api/users (admin-only)
# ---------------------------------------------------------------------------

def test_get_users_lists_seeded_users_for_admin(seeded_app_both):
    """GET /api/users returns the seeded users for an admin caller."""
    client = seeded_app_both["client"]
    admin_token = seeded_app_both["admin_token"]
    r = client.get(
        "/api/users",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert r.status_code == 200, r.text
    # response is a bare list of UserResponse per `response_model=List[UserResponse]`
    users = r.json()
    assert isinstance(users, list)
    emails = {u["email"] for u in users}
    assert "admin@test.com" in emails
    assert "analyst@test.com" in emails


def test_get_users_forbids_non_admin(seeded_app_both):
    """GET /api/users 403s for non-admin callers (analyst is Everyone-only)."""
    client = seeded_app_both["client"]
    analyst_token = seeded_app_both["analyst_token"]
    r = client.get(
        "/api/users",
        headers={"Authorization": f"Bearer {analyst_token}"},
    )
    assert r.status_code == 403, r.text


def test_get_user_by_id(seeded_app_both):
    """GET /api/users/{id} returns a single user for admin."""
    client = seeded_app_both["client"]
    admin_token = seeded_app_both["admin_token"]
    r = client.get(
        "/api/users/analyst1",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert r.status_code == 200, r.text
    user = r.json()
    assert user["id"] == "analyst1"
    assert user["email"] == "analyst@test.com"


# ---------------------------------------------------------------------------
# /api/me/onboarded — exercises both auth lookup AND a state mutation
# ---------------------------------------------------------------------------

def test_post_onboarded_flips_flag(seeded_app_both):
    """POST /api/me/onboarded persists the flag for the authenticated user."""
    client = seeded_app_both["client"]
    analyst_token = seeded_app_both["analyst_token"]
    r = client.post(
        "/api/me/onboarded",
        json={"onboarded": True, "source": "self_acknowledged"},
        headers={"Authorization": f"Bearer {analyst_token}"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["onboarded"] is True

    # Verify via the repo factory — backend-correct lookup
    from src.repositories import users_repo
    row = users_repo().get_by_id("analyst1")
    assert row["onboarded"] is True


# ---------------------------------------------------------------------------
# /api/admin/groups
# ---------------------------------------------------------------------------

def test_list_groups_returns_system_seeds(seeded_app_both):
    """The seed step (DuckDB _seed_system_groups OR the PG fixture seed)
    must produce both Admin and Everyone groups."""
    client = seeded_app_both["client"]
    admin_token = seeded_app_both["admin_token"]
    r = client.get(
        "/api/admin/groups",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert r.status_code == 200, r.text
    groups = r.json()
    assert isinstance(groups, list)
    names = {g["name"] for g in groups}
    assert "Admin" in names
    assert "Everyone" in names


def test_create_group_then_list_includes_it(seeded_app_both):
    """POST /api/admin/groups → GET shows the new group."""
    client = seeded_app_both["client"]
    admin_token = seeded_app_both["admin_token"]
    r = client.post(
        "/api/admin/groups",
        json={"name": "data-team", "description": "Data analysts"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert r.status_code in (200, 201), r.text
    created = r.json()
    assert created["name"] == "data-team"
    assert "id" in created

    r = client.get(
        "/api/admin/groups",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert r.status_code == 200
    names = {g["name"] for g in r.json()}
    assert "data-team" in names


def test_create_group_forbidden_for_non_admin(seeded_app_both):
    """Non-admin cannot create a group (require_admin gate)."""
    client = seeded_app_both["client"]
    analyst_token = seeded_app_both["analyst_token"]
    r = client.post(
        "/api/admin/groups",
        json={"name": "rogue", "description": "..."},
        headers={"Authorization": f"Bearer {analyst_token}"},
    )
    assert r.status_code == 403, r.text


def test_get_group_by_id(seeded_app_both):
    """GET /api/admin/groups/{id} returns a single group."""
    client = seeded_app_both["client"]
    admin_token = seeded_app_both["admin_token"]
    create = client.post(
        "/api/admin/groups",
        json={"name": "for-detail-test", "description": "x"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert create.status_code in (200, 201), create.text
    gid = create.json()["id"]

    r = client.get(
        f"/api/admin/groups/{gid}",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert r.status_code == 200
    assert r.json()["name"] == "for-detail-test"


# ---------------------------------------------------------------------------
# group memberships
# ---------------------------------------------------------------------------

def test_add_user_to_group_then_membership_visible(seeded_app_both):
    """End-to-end: create group, add analyst, verify membership."""
    client = seeded_app_both["client"]
    admin_token = seeded_app_both["admin_token"]

    create = client.post(
        "/api/admin/groups",
        json={"name": "members-test", "description": "y"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert create.status_code in (200, 201), create.text
    gid = create.json()["id"]

    r = client.post(
        f"/api/admin/groups/{gid}/members",
        json={"email": "analyst@test.com"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert r.status_code in (200, 201, 204), r.text

    # GET list
    r = client.get(
        f"/api/admin/groups/{gid}/members",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert r.status_code == 200
    members = r.json()
    # MemberResponse uses user_id; repo dicts use id — accept either
    member_user_ids = {m.get("user_id") or m.get("id") for m in members}
    assert "analyst1" in member_user_ids

    # Cross-check via factory — agnostic to backend
    from src.repositories import user_group_members_repo
    factory_members = user_group_members_repo().list_members_for_group(gid)
    factory_ids = {m.get("user_id") or m.get("id") for m in factory_members}
    assert "analyst1" in factory_ids


# ---------------------------------------------------------------------------
# audit_log written by endpoint mutations
# ---------------------------------------------------------------------------

def test_create_group_writes_audit_entry(seeded_app_both):
    """Mutations land in audit_log regardless of backend."""
    client = seeded_app_both["client"]
    admin_token = seeded_app_both["admin_token"]

    r = client.post(
        "/api/admin/groups",
        json={"name": "audited-group", "description": "x"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert r.status_code in (200, 201), r.text

    from src.repositories import audit_repo
    rows, _ = audit_repo().query(action_prefix="user_group.", limit=20)
    actions = [r_["action"] for r_ in rows]
    assert any(a.startswith("user_group.") for a in actions), (
        f"no user_group.* audit row found in {actions}"
    )


def _seed_mixed_people() -> dict:
    from app.auth.jwt import create_access_token
    from app.auth.super_admin import add_super_admin_member
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories import (
        data_packages_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    users, groups, members = users_repo(), user_groups_repo(), user_group_members_repo()
    admin_gid = groups.get_by_name(SYSTEM_ADMIN_GROUP)["id"]
    synced = groups.ensure("eng@example.com")["id"]
    custom = groups.create(name="Finance", description="c", created_by="admin1")["id"]
    package = data_packages_repo().create(
        name="Sales", slug="sales", description=None, icon=None, color=None, created_by="admin1"
    )
    resource_grants_repo().create(group_id=custom, resource_type="data_package", resource_id=package, assigned_by="t")
    for uid, gid, source in (
        ("p-sync", synced, "google_sync"),
        ("p-sync", custom, "admin"),
        ("p-admin-google", admin_gid, "google_sync"),
        ("p-admin-manual", admin_gid, "admin"),
        ("p-admin-seed", admin_gid, "system_seed"),
        ("admin2", admin_gid, "admin"),
    ):
        if users.get_by_id(uid) is None:
            users.create(id=uid, email=f"{uid}@test.com", name=uid)
        members.add_member(uid, gid, source=source)
    users.create(id="p-none", email="p-none@test.com", name="p-none")
    add_super_admin_member("p-none", "super_admin", "t")
    return {
        "super_admin_group": groups.get_by_name("Super Admin")["id"],
        "plain_admin": {"Authorization": f"Bearer {create_access_token('admin2', 'admin2@test.com')}"},
    }


@pytest.mark.parametrize("mode", ["off", "on"])
def test_teag_1761_listing_matches_single_user_reads(seeded_app_both, super_admin_on, monkeypatch, mode):
    if mode == "on" and seeded_app_both["backend"] != "pg":
        pytest.skip("super-admin mode needs the Postgres backend")
    monkeypatch.setenv("AGNES_GROUP_ADMIN_EMAIL", "agnes-admins@example.com")
    if mode == "on":
        super_admin_on(["admin@test.com"])
    seeded = _seed_mixed_people()
    client = seeded_app_both["client"]
    root = {"Authorization": f"Bearer {seeded_app_both['admin_token']}"}

    for headers, query in (
        (root, ""),
        (seeded["plain_admin"], ""),
        (root, f"?group_id={seeded['super_admin_group']}"),
    ):
        listed = client.get(f"/api/users{query}", headers=headers)
        assert listed.status_code == 200, listed.text
        for row in listed.json():
            single = client.get(f"/api/users/{row['id']}", headers=headers)
            assert single.json() == row

    by_id = {u["id"]: u for u in client.get("/api/users", headers=root).json()}
    assert by_id["p-sync"]["is_sso_user"] and by_id["p-sync"]["data_package_count"] == 1
    assert [by_id[f"p-admin-{s}"]["is_sso_user"] for s in ("google", "manual", "seed")] == [True, False, False]
    hidden_for_plain = {u["id"]: u for u in client.get("/api/users", headers=seeded["plain_admin"]).json()}
    assert "Super Admin" not in {g["name"] for g in hidden_for_plain["p-none"]["groups"]}
    assert ("Super Admin" in {g["name"] for g in by_id["p-none"]["groups"]}) is (mode == "on")


@pytest.mark.parametrize("mode", ["off", "on"])
def test_teag_1761_listing_query_count_does_not_grow_with_users(
    seeded_app_both, super_admin_on, monkeypatch, mode
):
    if seeded_app_both["backend"] != "pg":
        pytest.skip("statement counting reads the Postgres engine")
    import sqlalchemy as sa

    import src.db_pg as db_pg

    if mode == "on":
        super_admin_on(["admin@test.com"])
    client = seeded_app_both["client"]
    headers = {"Authorization": f"Bearer {seeded_app_both['admin_token']}"}
    _seed_mixed_people()
    statements: list[str] = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    def count_listing() -> tuple[int, int]:
        statements.clear()
        sa.event.listen(db_pg.get_engine(), "before_cursor_execute", capture)
        try:
            rows = client.get("/api/users", headers=headers).json()
        finally:
            sa.event.remove(db_pg.get_engine(), "before_cursor_execute", capture)
        return len(rows), len(statements)

    few = count_listing()
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    synced = user_groups_repo().get_by_name("eng@example.com")["id"]
    for i in range(25):
        users_repo().create(id=f"p-more-{i}", email=f"p-more-{i}@test.com", name=f"More {i}")
        user_group_members_repo().add_member(f"p-more-{i}", synced, source="google_sync")
    many = count_listing()

    assert many[0] == few[0] + 25
    assert many[1] == few[1], f"statements grew from {few[1]} to {many[1]} with 25 more users"
