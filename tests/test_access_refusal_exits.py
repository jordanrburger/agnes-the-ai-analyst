"""TCRD-268 — every refusal carries its exit.

Five checks the product computed and rendered nowhere. Each one had been
written once, was right, and had no way to reach a reader:

1. ``tables[].policy`` on the effective-access payload — a live ``COUNT(*)``
   per policied table, on every call, drawn by none of the three surfaces
   that fetch it. And positive-only, so a table somebody CANNOT read was
   absent rather than explained.
2. A ``resource_grants`` row orphaned by a soft-deleted data package, which
   the group and bundle lenses both skip by construction (they walk the live
   projection and look the grant up), so a group's access list read as
   complete while carrying a grant that re-arms on restore.
3. ``bundleFootnote()`` — named in a comment, never written, while the lens
   claimed exhaustiveness ("Every bundle on the instance was searched") about
   a table kind it deliberately omits.
4. ``/admin/activity``'s Resource filter, hardcoded, missing the ``grant:``
   and ``group:`` prefixes the RBAC writes it advertises actually use.

Every test here asserts the RENDERED output or the resolved value, never that
a source file contains the string it is searching for — that inference is
what let this ticket's own findings sit unnoticed, and four of the five sites
below contained a comment describing the fix.
"""

from __future__ import annotations

from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# ===========================================================================
# 1 — the per-table read-out reaches a reader
# ===========================================================================


@pytest.fixture
def two_table_workspace(seeded_app, mock_extract_factory):
    """Two registered tables and one analyst who reaches exactly one of them.

    `tbl_orders` is wrapped in a data package granted to a group the analyst
    is in; `tbl_secrets` is registered and granted to nobody. So the analyst
    reaches one table and is refused the other — the shape the `tables` block
    could not express before, because it only ever listed the reachable one.
    """
    from app.auth.jwt import create_access_token
    from src.db import get_system_db
    from src.orchestrator import SyncOrchestrator
    from src.repositories.table_registry import TableRegistryRepository
    from src.repositories.users import UserRepository
    from tests.conftest import grant_table_via_package

    env = seeded_app["env"]
    mock_extract_factory(
        "keboola",
        [
            {"name": "orders", "data": [{"id": "1", "amount": "100"}]},
            {"name": "secrets", "data": [{"id": "1", "payload": "hidden"}]},
        ],
    )
    SyncOrchestrator(analytics_db_path=env["analytics_db"]).rebuild()

    conn = get_system_db()
    try:
        registry = TableRegistryRepository(conn)
        registry.register(id="tbl_orders", name="orders", source_type="keboola", query_mode="local")
        registry.register(id="tbl_secrets", name="secrets", source_type="keboola", query_mode="local")

        users = UserRepository(conn)
        users.create(id="u_analyst", email="analyst@example.com", name="Analyst")
        grant_table_via_package(conn, "tbl_orders", "u_analyst", group_name="Analysts")
    finally:
        conn.close()

    return {**seeded_app, "analyst_token": create_access_token("u_analyst", "analyst@example.com")}


def _entry(tables: list, table_id: str):
    return next((t for t in tables if t["table_id"] == table_id), None)


class TestTheUnreachableHalfIsReported:
    """The field's own docstring says it exists to answer "X says Agnes shows
    her nothing" in one page load. Positive-only, the one table she cannot
    read was the one it could not name."""

    def test_admin_read_names_the_table_the_person_cannot_reach(self, two_table_workspace):
        c = two_table_workspace["client"]
        r = c.get(
            "/api/admin/users/u_analyst/effective-access",
            headers=_auth(two_table_workspace["admin_token"]),
        )
        assert r.status_code == 200, r.text
        tables = r.json()["tables"]

        reached = _entry(tables, "tbl_orders")
        assert reached is not None, tables
        assert reached["readable"] is True

        refused = _entry(tables, "tbl_secrets")
        assert refused is not None, f"the unreachable table is absent, not explained: {tables}"
        assert refused["readable"] is False
        assert refused["policy"]["reason"] == "not_granted"
        assert refused["policy"]["rows_visible"] == 0

    def test_the_self_audit_stays_positive_only(self, two_table_workspace):
        """A non-admin auditing themselves must not learn the id of every
        table on the instance. The unreachable half is an operator's answer
        about somebody else, and it is served where an operator is."""
        c = two_table_workspace["client"]
        r = c.get("/api/me/effective-access", headers=_auth(two_table_workspace["analyst_token"]))
        assert r.status_code == 200, r.text
        tables = r.json()["tables"]
        assert _entry(tables, "tbl_orders") is not None
        assert _entry(tables, "tbl_secrets") is None, "the self-audit disclosed an unreachable table"
        assert all(t["readable"] is True for t in tables)

    def test_an_admin_target_has_no_unreachable_remainder(self, two_table_workspace):
        """Admin bypass reaches every registered table, so asking for the
        unreachable remainder must not invent one."""
        c = two_table_workspace["client"]
        r = c.get(
            "/api/admin/users/admin1/effective-access",
            headers=_auth(two_table_workspace["admin_token"]),
        )
        assert r.status_code == 200, r.text
        tables = r.json()["tables"]
        assert _entry(tables, "tbl_secrets") is not None
        assert all(t["readable"] is True for t in tables), tables

    def test_an_unreachable_collection_table_names_the_real_route(self, two_table_workspace):
        """`get_accessible_tables` grants `source_type='collection'` tables
        through collection ownership/sharing, not the data-package stack
        (src/rbac.py). An unreachable collection-derived table pointing the
        analyst at "get a data package granted" would send them chasing a
        remedy that was never the mechanism here — it needs its own note."""
        from src.db import get_system_db
        from src.repositories import file_corpora_repo, table_registry_repo
        from src.repositories.users import UserRepository

        conn = get_system_db()
        try:
            UserRepository(conn).create(id="u_owner", email="owner@example.com", name="Owner")
        finally:
            conn.close()

        corpus_id = file_corpora_repo().create(
            name="Owner Upload", slug="owner-upload", description=None, created_by="u_owner"
        )
        table_id = f"collection_{corpus_id}_notes_abcd1234"
        table_registry_repo().register(
            id=table_id,
            name="notes",
            registered_by="u_owner",
            source_type="collection",
            bucket=corpus_id,
        )

        c = two_table_workspace["client"]
        r = c.get(
            "/api/admin/users/u_analyst/effective-access",
            headers=_auth(two_table_workspace["admin_token"]),
        )
        assert r.status_code == 200, r.text
        tables = r.json()["tables"]

        collection_entry = _entry(tables, table_id)
        assert collection_entry is not None, f"the unreachable collection table is absent: {tables}"
        assert collection_entry["readable"] is False
        assert collection_entry["policy"]["reason"] == "not_granted"
        assert "collection" in collection_entry["policy"]["note"]
        assert collection_entry["policy"]["note"] != "no data package granted to their groups carries this table"

        package_entry = _entry(tables, "tbl_secrets")
        assert package_entry is not None
        assert package_entry["policy"]["note"] == "no data package granted to their groups carries this table"


# ===========================================================================
# 3 — bundleFootnote(): the lens says what it does not list
# ===========================================================================


# ===========================================================================
# 5 — the person lens's truncation names its remainder
# ===========================================================================


# ===========================================================================
# 4 — /admin/activity can filter to the prefixes it records
# ===========================================================================


class TestTheActivityResourceFilterKnowsRbacWrites:
    """The page's copy advertises RBAC writes, both prefixes are what
    `app/api/access.py` logs them under, and neither was on the dropdown."""

    def test_the_endpoint_reports_the_prefixes_a_grant_write_leaves(self, seeded_app):
        """End to end: write a grant through the API, then ask the facets
        endpoint what prefixes the trail holds."""
        c = seeded_app["client"]
        admin = _auth(seeded_app["admin_token"])

        g = c.post("/api/admin/groups", json={"name": "tcrd268-group"}, headers=admin)
        assert g.status_code == 201, g.text
        group_id = g.json()["id"]

        pkg = c.post(
            "/api/admin/data-packages",
            json={"name": "TCRD-268 package", "slug": "tcrd-268-package", "description": "d"},
            headers=admin,
        )
        assert pkg.status_code in (200, 201), pkg.text
        pkg_id = pkg.json()["id"]

        gr = c.post(
            "/api/admin/grants",
            json={"group_id": group_id, "resource_type": "data_package", "resource_id": pkg_id},
            headers=admin,
        )
        assert gr.status_code == 201, gr.text

        r = c.get("/api/admin/observability/facets?since_minutes=60", headers=admin)
        assert r.status_code == 200, r.text
        prefixes = {p["value"] for p in r.json()["resource_prefixes"]}
        assert "grant:" in prefixes, f"a grant write left no filterable prefix: {sorted(prefixes)}"
        assert "group:" in prefixes, f"a group write left no filterable prefix: {sorted(prefixes)}"

        # Selecting one prefix and re-fetching (a window change re-runs
        # `loadFacets` with the current `resource_prefix` still on the
        # request, per `filterParams()`) must not erase the other.
        r2 = c.get(
            "/api/admin/observability/facets?since_minutes=60&resource_prefix=grant:",
            headers=admin,
        )
        assert r2.status_code == 200, r2.text
        prefixes2 = {p["value"] for p in r2.json()["resource_prefixes"]}
        assert "grant:" in prefixes2
        assert "group:" in prefixes2, (
            f"picking `grant:` narrowed the Resource dropdown's own option set to just itself: {sorted(prefixes2)}"
        )


# ===========================================================================
# 2 — a grant orphaned by a soft-deleted package is visible
# ===========================================================================


class TestADanglingGrantIsVisibleInstanceWide:
    """The soft delete keeps the grant deliberately, for the undo. Nothing
    counted them, and both lenses skip them by construction."""

    def test_the_signal_is_silent_while_every_grant_resolves(self, seeded_app):
        """Rule 1 — zero renders nothing. Asserted first, so the positive
        test below cannot be passing on a resolver that always fires."""
        from app.web.admin_signals import _resolve_dangling_grants

        c = seeded_app["client"]
        admin = _auth(seeded_app["admin_token"])
        g = c.post("/api/admin/groups", json={"name": "tcrd268-live"}, headers=admin)
        pkg = c.post(
            "/api/admin/data-packages",
            json={"name": "Live package", "slug": "tcrd268-live-pkg"},
            headers=admin,
        )
        assert pkg.status_code in (200, 201), pkg.text
        gr = c.post(
            "/api/admin/grants",
            json={
                "group_id": g.json()["id"],
                "resource_type": "data_package",
                "resource_id": pkg.json()["id"],
            },
            headers=admin,
        )
        assert gr.status_code == 201, gr.text
        assert _resolve_dangling_grants() is None

    def test_soft_deleting_the_package_leaves_a_counted_grant(self, seeded_app):
        """The whole finding, end to end: grant, delete the package, and the
        grant is still there — now with something that says so."""
        from app.web.admin_signals import _resolve_dangling_grants

        c = seeded_app["client"]
        admin = _auth(seeded_app["admin_token"])
        g = c.post("/api/admin/groups", json={"name": "tcrd268-orphan"}, headers=admin)
        pkg = c.post(
            "/api/admin/data-packages",
            json={"name": "Doomed package", "slug": "tcrd268-doomed"},
            headers=admin,
        )
        pkg_id = pkg.json()["id"]
        gr = c.post(
            "/api/admin/grants",
            json={"group_id": g.json()["id"], "resource_type": "data_package", "resource_id": pkg_id},
            headers=admin,
        )
        assert gr.status_code == 201, gr.text

        d = c.delete(f"/api/admin/data-packages/{pkg_id}", headers=admin)
        assert d.status_code in (200, 204), d.text

        # The grant survives the delete — that is the documented behaviour
        # this signal exists to make visible, not a bug to fix here.
        grants = c.get("/api/admin/grants", headers=admin).json()
        assert any(x["resource_id"] == pkg_id for x in grants), "the soft delete took the grant with it"

        signal = _resolve_dangling_grants()
        assert signal is not None, "a grant pointing at a deleted package went uncounted"
        assert signal.count == 1
        assert signal.href == "/admin/access"
        assert "deleted data package" in signal.blurb

    def test_the_signal_is_registered_in_the_breakage_zone(self):
        from app.web.admin_signals import ZONE_NEEDS_FIXING, signals_for_zone

        spec = next((s for s in signals_for_zone(ZONE_NEEDS_FIXING) if s.key == "dangling_grants"), None)
        assert spec is not None, "the resolver exists but no row on /admin renders it"
        assert spec.resolve is not None

    def test_a_grant_that_never_pointed_at_a_real_package_reads_differently(self, seeded_app):
        """A soft-deleted package and an id that was never a real package
        both fail the live-projection lookup, but only the first has a
        restore that re-arms the grant — the blurb has to say which."""
        from app.web.admin_signals import _resolve_dangling_grants

        c = seeded_app["client"]
        admin = _auth(seeded_app["admin_token"])
        g = c.post("/api/admin/groups", json={"name": "tcrd268-never-existed"}, headers=admin)
        gr = c.post(
            "/api/admin/grants",
            json={"group_id": g.json()["id"], "resource_type": "data_package", "resource_id": "pkg_never_existed"},
            headers=admin,
        )
        assert gr.status_code == 201, gr.text

        signal = _resolve_dangling_grants()
        assert signal is not None
        assert signal.count == 1
        assert "no longer exists" in signal.blurb
        assert "deleted data package" not in signal.blurb

    def test_a_mixed_batch_names_both_reasons(self, seeded_app):
        from app.web.admin_signals import _resolve_dangling_grants

        c = seeded_app["client"]
        admin = _auth(seeded_app["admin_token"])
        g = c.post("/api/admin/groups", json={"name": "tcrd268-mixed"}, headers=admin)
        gid = g.json()["id"]
        pkg = c.post(
            "/api/admin/data-packages",
            json={"name": "Doomed mixed package", "slug": "tcrd268-doomed-mixed"},
            headers=admin,
        )
        pkg_id = pkg.json()["id"]
        c.post(
            "/api/admin/grants",
            json={"group_id": gid, "resource_type": "data_package", "resource_id": pkg_id},
            headers=admin,
        ).raise_for_status()
        c.delete(f"/api/admin/data-packages/{pkg_id}", headers=admin)
        c.post(
            "/api/admin/grants",
            json={"group_id": gid, "resource_type": "data_package", "resource_id": "pkg_never_existed_2"},
            headers=admin,
        ).raise_for_status()

        signal = _resolve_dangling_grants()
        assert signal is not None
        assert signal.count == 2
        assert "deleted data package" in signal.blurb
        assert "no longer exists" in signal.blurb

    def test_the_overview_payload_carries_the_dangling_status(self, seeded_app):
        """`/api/admin/access-overview` is what the group lens actually
        reads (`admin_access.js`'s `overview.grants`) — the split has to
        reach the payload, not just the signal blurb."""
        c = seeded_app["client"]
        admin = _auth(seeded_app["admin_token"])
        g = c.post("/api/admin/groups", json={"name": "tcrd268-overview"}, headers=admin)
        gid = g.json()["id"]
        pkg = c.post(
            "/api/admin/data-packages",
            json={"name": "Overview doomed package", "slug": "tcrd268-overview-doomed"},
            headers=admin,
        )
        pkg_id = pkg.json()["id"]
        c.post(
            "/api/admin/grants",
            json={"group_id": gid, "resource_type": "data_package", "resource_id": pkg_id},
            headers=admin,
        ).raise_for_status()
        c.delete(f"/api/admin/data-packages/{pkg_id}", headers=admin)
        c.post(
            "/api/admin/grants",
            json={"group_id": gid, "resource_type": "data_package", "resource_id": "pkg_never_existed_overview"},
            headers=admin,
        ).raise_for_status()

        overview = c.get("/api/admin/access-overview", headers=admin).json()
        by_rid = {r["resource_id"]: r for r in overview["grants"] if r["group_id"] == gid}
        assert by_rid[pkg_id]["dangling_status"] == "deleted"
        assert by_rid["pkg_never_existed_overview"]["dangling_status"] == "missing"
        # An ordinary, live grant carries no dangling status at all.
        live_pkg = c.post(
            "/api/admin/data-packages",
            json={"name": "Overview live package", "slug": "tcrd268-overview-live"},
            headers=admin,
        ).json()["id"]
        c.post(
            "/api/admin/grants",
            json={"group_id": gid, "resource_type": "data_package", "resource_id": live_pkg},
            headers=admin,
        ).raise_for_status()
        overview2 = c.get("/api/admin/access-overview", headers=admin).json()
        by_rid2 = {r["resource_id"]: r for r in overview2["grants"] if r["group_id"] == gid}
        assert by_rid2[live_pkg]["dangling_status"] is None
