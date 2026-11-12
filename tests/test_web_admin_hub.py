from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class TestAdminDashboard:
    def test_admin_gets_the_spa_shell(self, seeded_app):
        resp = seeded_app["client"].get("/admin", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200
        assert 'id="agnes-spa"' in resp.text

    def test_non_admin_gets_403(self, seeded_app):
        resp = seeded_app["client"].get("/admin", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 403

    def test_sync_is_reached_from_the_surface_that_owns_it(self, seeded_app):
        from app.web.admin_nav import ADMIN_NAV_OFFNAV

        entry = next((e for e in ADMIN_NAV_OFFNAV if e["href"] == "/admin/sync"), None)
        assert entry is not None, "/admin/sync left ADMIN_NAV_OFFNAV without gaining a nav row"
        assert entry.get("reached_from"), "an off-nav page must record the door it IS reached from"
