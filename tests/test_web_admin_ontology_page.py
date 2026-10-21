from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_admin_gets_the_spa_shell(seeded_app):
    r = seeded_app["client"].get("/admin/ontology", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200
    assert 'id="agnes-spa"' in r.text


def test_anon_redirects(seeded_app):
    r = seeded_app["client"].get("/admin/ontology", follow_redirects=False)
    assert r.status_code in (302, 303, 307)


def test_non_admin_403(seeded_app):
    r = seeded_app["client"].get("/admin/ontology", headers=_auth(seeded_app["analyst_token"]))
    assert r.status_code == 403

