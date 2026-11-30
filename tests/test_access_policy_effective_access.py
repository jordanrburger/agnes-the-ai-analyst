"""Task 17 -- effective-access diagnosis + error contracts (table access
policies design doc §10.2, §16; plan Task 17).

``GET /api/me/effective-access`` and ``GET /api/admin/users/{id}/effective-
access`` already exist as the self-audit / operator-audit surface for the
generic ``resource_grants`` graph. This adds a per-table ``policy`` block
(§10.2) to both, computed over the stack-gated table set
``src.rbac.get_accessible_tables`` already uses for authorization -- NOT the
legacy per-table ``resource_grants`` rows the existing ``items`` list
carries, which are a no-op for analyst visibility (see ``can_access_table``).

End-to-end over a real ``TestClient`` + real DuckDB (no mocks): a
``server_only`` table filters by ``$user_groups``; a second, unpolicied
table sits in the same stack; a third table's policy depends on a
``policy_mapping`` table that is registered but never synced (§15.1).
"""

from __future__ import annotations

import pytest

ORDERS_POLICY_SQL = "SELECT * EXCLUDE (secret) FROM orders WHERE list_contains($user_groups, unit)"
INVOICES_POLICY_SQL = "SELECT * FROM invoices WHERE unit IN (SELECT unit FROM user_access WHERE email = $user_email)"


@pytest.fixture
def policied_workspace(seeded_app, mock_extract_factory, monkeypatch):
    """Four registered tables:

    - ``tbl_orders`` (server_only): policied, filters by ``$user_groups``.
      TeamA sees 2 rows, TeamB sees 1.
    - ``tbl_products``: no policy at all.
    - ``tbl_invoices`` (server_only): policied, depends on a
      ``policy_mapping`` table (``user_access``) that is registered but
      NEVER extracted/synced -- ``sync_state`` carries no row for it,
      simulating an upstream mapping sync that failed or never ran (§15.1).
    - ``user_access``: the (empty/unsynced) mapping table itself. Marking it
      ``policy_mapping=True`` does NOT grant analysts access to it (§15) --
      it is never granted via a data package.

    TeamA is granted ``tbl_orders``, ``tbl_products``, ``tbl_invoices``.
    TeamB is granted only ``tbl_orders``.
    """
    from app.auth.jwt import create_access_token
    from src.db import get_system_db
    from src.orchestrator import SyncOrchestrator
    from src.repositories.table_registry import TableRegistryRepository
    from src.repositories.users import UserRepository
    from tests.conftest import grant_table_via_package

    monkeypatch.setenv("AGNES_ACCESS_POLICIES_ENABLED", "true")

    env = seeded_app["env"]
    mock_extract_factory(
        "keboola",
        [
            {
                "name": "orders",
                "data": [
                    {"id": "1", "unit": "TeamA", "secret": "s1", "amount": "100"},
                    {"id": "2", "unit": "TeamA", "secret": "s2", "amount": "150"},
                    {"id": "3", "unit": "TeamB", "secret": "s3", "amount": "300"},
                ],
            },
            {"name": "products", "data": [{"id": "1", "sku": "widget"}]},
            {
                "name": "invoices",
                "data": [
                    {"id": "1", "unit": "TeamA", "total": "10"},
                    {"id": "2", "unit": "TeamB", "total": "20"},
                ],
            },
        ],
    )
    SyncOrchestrator(analytics_db_path=env["analytics_db"]).rebuild()

    conn = get_system_db()
    try:
        registry = TableRegistryRepository(conn)

        registry.register(id="tbl_orders", name="orders", source_type="keboola", query_mode="local", server_only=True)
        registry.set_access_policy("tbl_orders", sql=ORDERS_POLICY_SQL, note="unit filter", updated_by="admin")

        registry.register(id="tbl_products", name="products", source_type="keboola", query_mode="local")

        registry.register(
            id="tbl_invoices", name="invoices", source_type="keboola", query_mode="local", server_only=True
        )
        registry.set_access_policy("tbl_invoices", sql=INVOICES_POLICY_SQL, note="mapping filter", updated_by="admin")

        # Registered as a mapping table, but never extracted/synced -- no
        # sync_state row at all (the "sync never ran" half of §15.1).
        registry.register(id="user_access", name="user_access", source_type="keboola", query_mode="local")
        registry.set_policy_mapping("user_access", True)

        users = UserRepository(conn)
        users.create(id="u_team_a", email="team-a@example.com", name="Team A")
        users.create(id="u_team_b", email="team-b@example.com", name="Team B")

        grant_table_via_package(conn, "tbl_orders", "u_team_a", group_name="TeamA")
        grant_table_via_package(conn, "tbl_orders", "u_team_b", group_name="TeamB")
        grant_table_via_package(conn, "tbl_products", "u_team_a", group_name="TeamA")
        grant_table_via_package(conn, "tbl_invoices", "u_team_a", group_name="TeamA")
    finally:
        conn.close()

    return {
        **seeded_app,
        "team_a_token": create_access_token("u_team_a", "team-a@example.com"),
        "team_b_token": create_access_token("u_team_b", "team-b@example.com"),
    }


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _find(tables: list, table_id: str):
    return next((t for t in tables if t["table_id"] == table_id), None)


def test_me_effective_access_reports_policy_block_for_policied_table(policied_workspace):
    c = policied_workspace["client"]
    r = c.get("/api/me/effective-access", headers=_auth(policied_workspace["team_a_token"]))
    assert r.status_code == 200, r.text
    tables = r.json()["tables"]
    entry = _find(tables, "tbl_orders")
    assert entry is not None, tables
    assert entry["policy"]["applies"] is True
    assert entry["policy"]["reason"] == "ok"
    assert entry["policy"]["rows_visible"] == 2


def test_me_effective_access_other_persona_sees_their_own_slice(policied_workspace):
    c = policied_workspace["client"]
    r = c.get("/api/me/effective-access", headers=_auth(policied_workspace["team_b_token"]))
    assert r.status_code == 200, r.text
    tables = r.json()["tables"]
    entry = _find(tables, "tbl_orders")
    assert entry is not None, tables
    assert entry["policy"]["applies"] is True
    assert entry["policy"]["rows_visible"] == 1


def test_me_effective_access_reports_non_policied_table_as_not_applying(policied_workspace):
    c = policied_workspace["client"]
    r = c.get("/api/me/effective-access", headers=_auth(policied_workspace["team_a_token"]))
    assert r.status_code == 200, r.text
    tables = r.json()["tables"]
    entry = _find(tables, "tbl_products")
    assert entry is not None, tables
    assert entry["policy"]["applies"] is False
    assert entry["policy"]["rows_visible"] is None
    assert entry["policy"]["reason"] == "ok"


def test_admin_effective_access_endpoint_reports_target_users_own_slice(policied_workspace):
    """The admin `/users/{id}/effective-access` endpoint reports the
    TARGET user's slice, not the calling admin's own (unfiltered) view."""
    c = policied_workspace["client"]
    r = c.get(
        "/api/admin/users/u_team_b/effective-access",
        headers=_auth(policied_workspace["admin_token"]),
    )
    assert r.status_code == 200, r.text
    tables = r.json()["tables"]
    entry = _find(tables, "tbl_orders")
    assert entry is not None, tables
    assert entry["policy"]["applies"] is True
    assert entry["policy"]["rows_visible"] == 1


def test_admin_target_who_is_admin_sees_unfiltered_count(policied_workspace):
    """§12 admin bypass: `applies` is structural (the table has a policy),
    but `rows_visible` reflects the admin-bypass unfiltered count -- the
    same thing a live `/api/query` call with that identity would show."""
    c = policied_workspace["client"]
    r = c.get(
        "/api/admin/users/admin1/effective-access",
        headers=_auth(policied_workspace["admin_token"]),
    )
    assert r.status_code == 200, r.text
    tables = r.json()["tables"]
    entry = _find(tables, "tbl_orders")
    assert entry is not None, tables
    assert entry["policy"]["applies"] is True
    assert entry["policy"]["rows_visible"] == 3
    assert entry["policy"]["reason"] == "ok"


def test_me_effective_access_shows_a_paused_admin_their_filtered_slice(policied_workspace, monkeypatch):
    from src.db import get_system_db
    from tests.conftest import grant_table_via_package

    conn = get_system_db()
    try:
        grant_table_via_package(conn, "tbl_orders", "admin1", group_name="Ops")
    finally:
        conn.close()
    c = policied_workspace["client"]
    c.cookies.set("agnes_elevation", "paused")
    try:
        r = c.get("/api/me/effective-access", headers=_auth(policied_workspace["admin_token"]))
    finally:
        c.cookies.delete("agnes_elevation")
    assert r.status_code == 200, r.text
    tables = r.json()["tables"]
    assert _find(tables, "tbl_products") is None, tables
    entry = _find(tables, "tbl_orders")
    assert entry is not None, tables
    assert entry["policy"]["applies"] is True
    assert entry["policy"]["rows_visible"] == 0
    assert entry["policy"]["reason"] == "empty_slice"

    r = c.get("/api/me/effective-access", headers=_auth(policied_workspace["admin_token"]))
    tables = r.json()["tables"]
    assert _find(tables, "tbl_orders")["policy"]["rows_visible"] == 3
    assert _find(tables, "tbl_products") is not None


def test_empty_mapping_table_reports_mapping_empty_reason(policied_workspace):
    c = policied_workspace["client"]
    r = c.get("/api/me/effective-access", headers=_auth(policied_workspace["team_a_token"]))
    assert r.status_code == 200, r.text
    tables = r.json()["tables"]
    entry = _find(tables, "tbl_invoices")
    assert entry is not None, tables
    assert entry["policy"]["applies"] is True
    assert entry["policy"]["rows_visible"] is None
    assert entry["policy"]["reason"] == "mapping_empty"
    assert "user_access" in (entry["policy"].get("note") or "")


def test_an_admin_read_past_a_row_policy_is_marked_in_its_audit_row(policied_workspace):
    import json

    from src.repositories import audit_repo

    c = policied_workspace["client"]
    r = c.post(
        "/api/query",
        json={"sql": "SELECT count(*) AS n FROM orders"},
        headers=_auth(policied_workspace["admin_token"]),
    )
    assert r.status_code == 200, r.text
    assert r.json()["rows"][0][0] == 3
    rows, _ = audit_repo().query(action="query.local", limit=5)
    marked = [json.loads(row["params"]).get("admin_bypass") for row in rows if row["params"]]
    assert {"tables": ["tbl_orders"]} in marked

    c.post(
        "/api/query",
        json={"sql": "SELECT count(*) AS n FROM products"},
        headers=_auth(policied_workspace["team_a_token"]),
    )
    r = c.post(
        "/api/query",
        json={"sql": "SELECT count(*) AS n FROM orders"},
        headers=_auth(policied_workspace["team_a_token"]),
    )
    assert r.status_code == 200, r.text
    rows, _ = audit_repo().query(action="query.local", limit=1)
    assert "admin_bypass" not in json.loads(rows[0]["params"])


def _orders_count(c, token):
    r = c.post("/api/query", json={"sql": "SELECT count(*) AS n FROM orders"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["rows"][0][0]


def _grant_full_data_access(group_name: str, user_id: str) -> None:
    from app.resource_types import ResourceType
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name=group_name, description="test", created_by="test")
    user_group_members_repo().add_member(user_id=user_id, group_id=group["id"], source="admin", added_by="test")
    right = ResourceType.FULL_DATA_ACCESS.value
    resource_grants_repo().create(group_id=group["id"], resource_type=right, resource_id=right, assigned_by="test")


def test_with_super_admin_mode_on_the_row_policy_bypass_needs_full_data_access(policied_workspace, super_admin_on):
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id="root1", email="root@test.com", name="Root")
    root_token = create_access_token("root1", "root@test.com")
    c = policied_workspace["client"]
    admin_token = policied_workspace["admin_token"]
    hybrid = {"sql": "SELECT 1 AS n", "register_bq": {}}
    assert _orders_count(c, admin_token) == 3

    super_admin_on(["root@test.com"])

    assert _orders_count(c, admin_token) == 0
    assert _orders_count(c, root_token) == 0
    assert c.get("/api/me/effective-access", headers=_auth(admin_token)).status_code == 200
    refused = c.post("/api/query/hybrid", json=hybrid, headers=_auth(admin_token))
    assert refused.status_code == 403 and refused.json()["detail"] == "full_data_access_required", refused.text
    preview = c.get("/api/admin/registry/tbl_orders/policy/columns", headers=_auth(admin_token))
    assert preview.status_code == 403 and preview.json()["detail"] == "full_data_access_required", preview.text

    _grant_full_data_access("Row readers", "admin1")

    assert _orders_count(c, admin_token) == 3
    assert _orders_count(c, root_token) == 0
    assert c.get("/api/admin/registry/tbl_orders/policy/columns", headers=_auth(admin_token)).status_code == 200
    assert c.post("/api/query/hybrid", json=hybrid, headers=_auth(admin_token)).status_code != 403


def test_full_data_access_counts_only_memberships_an_admin_added(policied_workspace, super_admin_on):
    from app.auth.jwt import create_access_token
    from app.resource_types import ResourceType
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo, users_repo

    users_repo().create(id="root1", email="root@test.com", name="Root")
    root_token = create_access_token("root1", "root@test.com")
    c = policied_workspace["client"]
    admin_token = policied_workspace["admin_token"]
    synced = user_groups_repo().create(name="Synced readers", description="test", created_by="test")
    user_group_members_repo().add_member(user_id="admin1", group_id=synced["id"], source="google_sync", added_by="test")
    right = ResourceType.FULL_DATA_ACCESS.value
    resource_grants_repo().create(group_id=synced["id"], resource_type=right, resource_id=right, assigned_by="test")

    super_admin_on(["root@test.com"])

    assert _orders_count(c, admin_token) == 0
    refused = c.post(
        "/api/admin/grants",
        json={"group_id": synced["id"], "resource_type": right, "resource_id": right},
        headers=_auth(root_token),
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["error"] == "unit_group_protected_right"

    empty_okta = user_groups_repo().create(name="okta:00gE", description="grp_finance", created_by="system:okta-sync")
    refused = c.post(
        "/api/admin/grants",
        json={"group_id": empty_okta["id"], "resource_type": right, "resource_id": right},
        headers=_auth(root_token),
    )
    assert refused.status_code == 409, refused.text
