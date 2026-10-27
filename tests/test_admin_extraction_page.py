from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class TestExtractionFleetPageAuth:
    def test_admin_gets_the_spa_shell(self, seeded_app, monkeypatch):
        monkeypatch.setenv("AGNES_SHAREPOINT_ENABLED", "1")
        client, token = seeded_app["client"], seeded_app["admin_token"]
        resp = client.get("/admin/extraction", headers=_auth(token))
        assert resp.status_code == 200
        assert 'id="agnes-spa"' in resp.text

    def test_non_admin_gets_403(self, seeded_app):
        client, token = seeded_app["client"], seeded_app["analyst_token"]
        resp = client.get("/admin/extraction", headers=_auth(token))
        assert resp.status_code == 403

    def test_unauthenticated_redirects(self, seeded_app):
        resp = seeded_app["client"].get("/admin/extraction", follow_redirects=False)
        assert resp.status_code in (302, 303, 307)


class TestExtractionFleetPageNav:
    def test_page_is_registered_off_nav_with_a_reason(self):
        from app.web.admin_nav import ADMIN_NAV_OFFNAV

        entry = next((e for e in ADMIN_NAV_OFFNAV if e["href"] == "/admin/extraction"), None)
        assert entry is not None, "/admin/extraction must be in ADMIN_NAV_OFFNAV with a reached_from"
        assert entry["reached_from"]
        assert "pending" not in entry["reached_from"], entry
