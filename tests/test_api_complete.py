"""Tests for all new API endpoints — catalog, telegram, admin, web UI."""

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-32chars-minimum!!!!!")

    from src.db import get_system_db
    from src.repositories.users import UserRepository
    from app.auth.jwt import create_access_token

    from tests.helpers.auth import grant_admin

    conn = get_system_db()
    ur = UserRepository(conn)
    ur.create(id="admin1", email="admin@test.com", name="Admin")
    ur.create(id="analyst1", email="analyst@test.com", name="Analyst")
    grant_admin(conn, "admin1")
    conn.close()

    app = shared_app
    c = TestClient(app)
    return {
        "client": c,
        "admin": create_access_token("admin1", "admin@test.com"),
        "analyst": create_access_token("analyst1", "analyst@test.com"),
    }


def _h(token):
    return {"Authorization": f"Bearer {token}"}


# ---- Catalog ----


class TestCatalog:
    def test_catalog_profile_not_found(self, client):
        # Admin can see 404 for truly missing tables (bypasses access control)
        resp = client["client"].get("/api/catalog/profile/nonexistent", headers=_h(client["admin"]))
        assert resp.status_code == 404

    def test_catalog_profile_access_denied_for_analyst(self, client):
        # Non-registered (non-public) table returns 403 for analyst
        resp = client["client"].get("/api/catalog/profile/private_table", headers=_h(client["analyst"]))
        assert resp.status_code == 403

    def test_catalog_profile_refresh_access_denied_for_analyst(self, client):
        # Refresh endpoint also enforces access control
        resp = client["client"].post("/api/catalog/profile/private_table/refresh", headers=_h(client["analyst"]))
        assert resp.status_code == 403

    def test_catalog_profile_granted_table_accessible_to_analyst(self, client):
        """v19+ — no implicit `is_public`. Analyst gets access via an explicit
        resource_grants(group, "table", id) row, then sees 404 (no profile yet)."""
        client["client"].post(
            "/api/admin/register-table",
            json={"name": "granted_table", "source_type": "keboola"},
            headers=_h(client["admin"]),
        )
        from src.db import get_system_db
        from tests.conftest import grant_table_via_package

        conn = get_system_db()
        try:
            grant_table_via_package(
                conn,
                "granted_table",
                "analyst1",
                group_name="api-complete-grant",
            )
        finally:
            conn.close()
        resp = client["client"].get("/api/catalog/profile/granted_table", headers=_h(client["analyst"]))
        assert resp.status_code == 404  # access granted, but no profile data yet


# ---- Admin Tables ----


class TestAdminTables:
    def test_list_registry_empty(self, client):
        resp = client["client"].get("/api/admin/registry", headers=_h(client["admin"]))
        assert resp.status_code == 200
        assert resp.json()["count"] == 0

    def test_register_and_list(self, client):
        resp = client["client"].post(
            "/api/admin/register-table",
            json={"name": "Orders", "folder": "sales", "sync_strategy": "incremental"},
            headers=_h(client["admin"]),
        )
        assert resp.status_code == 201

        resp = client["client"].get("/api/admin/registry", headers=_h(client["admin"]))
        assert resp.json()["count"] == 1

    def test_register_duplicate(self, client):
        client["client"].post(
            "/api/admin/register-table", json={"name": "Test", "folder": "f"}, headers=_h(client["admin"])
        )
        resp = client["client"].post(
            "/api/admin/register-table", json={"name": "Test", "folder": "f"}, headers=_h(client["admin"])
        )
        assert resp.status_code == 409

    def test_unregister(self, client):
        client["client"].post("/api/admin/register-table", json={"name": "Temp"}, headers=_h(client["admin"]))
        resp = client["client"].delete("/api/admin/registry/temp", headers=_h(client["admin"]))
        assert resp.status_code == 204

    def test_analyst_blocked(self, client):
        resp = client["client"].get("/api/admin/registry", headers=_h(client["analyst"]))
        assert resp.status_code == 403


# ---- Sync Settings (new naming) ----


class TestSyncSettings:
    def test_get_sync_settings(self, client):
        resp = client["client"].get("/api/sync/settings", headers=_h(client["analyst"]))
        assert resp.status_code == 200
        assert resp.json() == {"user_id": "analyst1", "settings": [], "enabled_datasets": []}

    def test_update_sync_settings(self, client):
        resp = client["client"].post(
            "/api/sync/settings", json={"datasets": {"sales": True}}, headers=_h(client["analyst"])
        )
        assert resp.status_code == 200
        assert resp.json() == {"updated": {"sales": {"error": "no permission"}}}

    def test_table_subscriptions(self, client):
        resp = client["client"].get("/api/sync/table-subscriptions", headers=_h(client["analyst"]))
        assert resp.status_code == 200
        assert resp.json() == {"user_id": "analyst1", "subscriptions": []}


# ---- Web UI ----


class TestWebUI:
    def test_root_redirects(self, client):
        resp = client["client"].get("/", follow_redirects=False)
        assert resp.status_code == 302


# ---- Upload ----


class TestUpload:
    def test_upload_rejects_oversized_file(self, client):
        import io

        large_data = b"x" * (50 * 1024 * 1024 + 1)
        resp = client["client"].post(
            "/api/upload/artifacts",
            files={"file": ("big.csv", io.BytesIO(large_data), "text/csv")},
            headers=_h(client["admin"]),
        )
        assert resp.status_code == 413

    def test_upload_does_not_leak_absolute_path(self, client):
        """Upload response should not contain absolute filesystem paths."""
        import io

        resp = client["client"].post(
            "/api/upload/artifacts",
            files={"file": ("test.txt", io.BytesIO(b"hello"), "text/plain")},
            headers=_h(client["admin"]),
        )
        assert resp.status_code == 200
        data = resp.json()
        assert not data.get("path", "").startswith("/"), "Response should not leak absolute path"
        assert "filename" in data, "Response should contain filename"
