"""``GET /api/catalog/tables`` sync-freshness fields (issue #2535).

Adds ``last_sync`` / ``last_sync_status`` to each ``CatalogTableItem`` so a
polling client (``agnes watch``) can detect when a table synced without a
push channel. Populated the same way ``app.api.admin._read_registry`` does
for the admin registry: one batched ``sync_state_repo().get_all_states()``
call, never N+1 per table, and RBAC filtering (already in place for this
endpoint) is unaffected.
"""

from tests.conftest import create_mock_extract
from tests.test_access_control import _auth, _grant_table_to_analyst


class TestCatalogTablesSyncFreshness:
    def test_last_sync_fields_populated_from_sync_state(self, seeded_app):
        c = seeded_app["client"]
        env = seeded_app["env"]
        create_mock_extract(
            env["extracts_dir"],
            "keboola",
            [{"name": "orders", "data": [{"id": "1"}]}],
        )
        resp = c.post(
            "/api/admin/register-table",
            json={"name": "orders"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 201
        table_id = resp.json()["id"]

        from src.repositories import sync_state_repo

        sync_state_repo().update_sync(
            table_id=table_id,
            rows=10,
            file_size_bytes=100,
            hash="abc123",
            status="ok",
        )

        resp = c.get("/api/catalog/tables", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200
        by_name = {t["name"]: t for t in resp.json()["tables"]}
        assert "orders" in by_name
        entry = by_name["orders"]
        assert entry["last_sync_status"] == "ok"
        assert entry["last_sync"] is not None

    def test_last_sync_status_defaults_to_pending_without_sync_state(self, seeded_app):
        c = seeded_app["client"]
        c.post(
            "/api/admin/register-table",
            json={"name": "never_synced"},
            headers=_auth(seeded_app["admin_token"]),
        )

        resp = c.get("/api/catalog/tables", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200
        by_name = {t["name"]: t for t in resp.json()["tables"]}
        assert by_name["never_synced"]["last_sync_status"] == "pending"
        assert by_name["never_synced"]["last_sync"] is None

    def test_rbac_filtering_still_applies_with_sync_freshness_fields(self, seeded_app):
        c = seeded_app["client"]
        c.post(
            "/api/admin/register-table",
            json={"name": "granted_for_freshness"},
            headers=_auth(seeded_app["admin_token"]),
        )
        c.post(
            "/api/admin/register-table",
            json={"name": "ungranted_for_freshness"},
            headers=_auth(seeded_app["admin_token"]),
        )

        from src.db import get_system_db

        conn = get_system_db()
        try:
            _grant_table_to_analyst(conn, "granted_for_freshness")
        finally:
            conn.close()

        resp = c.get("/api/catalog/tables", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200
        names = {t["name"] for t in resp.json()["tables"]}
        assert "granted_for_freshness" in names
        assert "ungranted_for_freshness" not in names

    def test_endpoint_returns_200_when_sync_state_repo_raises(self, seeded_app, monkeypatch):
        c = seeded_app["client"]
        c.post(
            "/api/admin/register-table",
            json={"name": "resilient_table"},
            headers=_auth(seeded_app["admin_token"]),
        )

        import app.api.catalog as catalog_module

        def _boom():
            raise RuntimeError("sync_state unavailable")

        monkeypatch.setattr(catalog_module, "sync_state_repo", _boom)

        resp = c.get("/api/catalog/tables", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200
        by_name = {t["name"]: t for t in resp.json()["tables"]}
        assert "resilient_table" in by_name
        # Unenriched on failure — status still defaults sanely, never a 500.
        assert by_name["resilient_table"]["last_sync_status"] == "pending"
        assert by_name["resilient_table"]["last_sync"] is None
