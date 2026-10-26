from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class TestActivityCenterGate:
    def test_non_admin_still_gets_denied(self, seeded_app):
        resp = seeded_app["client"].get("/admin/activity", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code in (302, 303, 307, 308, 403)
