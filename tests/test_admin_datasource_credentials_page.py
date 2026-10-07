from __future__ import annotations

PAGE = "/admin/datasource-credentials"


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


class TestDatasourceCredentialsPageAuth:
    def test_admin_gets_the_spa_shell_and_no_legacy_twin(self, seeded_app):
        c = seeded_app["client"]
        headers = _auth(seeded_app["admin_token"])
        spa = c.get(PAGE, headers=headers)
        legacy = c.get(f"/_legacy{PAGE}", headers=headers)
        assert spa.status_code == 200, spa.text
        assert 'id="agnes-spa"' in spa.text and 'id="agnes-bootstrap"' in spa.text
        assert legacy.status_code == 404

    def test_non_admin_cannot_load_page(self, seeded_app):
        c = seeded_app["client"]
        resp = c.get(PAGE, headers=_auth(seeded_app["analyst_token"]), follow_redirects=False)
        assert resp.status_code == 403
        assert 'id="agnes-spa"' not in resp.text

    def test_unauthenticated_redirects(self, seeded_app):
        c = seeded_app["client"]
        c.cookies.clear()
        resp = c.get(PAGE, follow_redirects=False)
        assert resp.status_code in (302, 303, 307)
        assert 'id="agnes-spa"' not in resp.text
