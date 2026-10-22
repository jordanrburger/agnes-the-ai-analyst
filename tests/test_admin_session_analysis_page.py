"""Page + nav tests for /admin/session-analysis.

``seeded_app`` is a dict; see tests/conftest.py:1046.
"""


def test_page_requires_admin(seeded_app):
    resp = seeded_app["client"].get("/admin/session-analysis", follow_redirects=False)
    assert resp.status_code in (302, 303, 401, 403)


def test_page_renders_for_an_admin(seeded_app):
    resp = seeded_app["client"].get(
        "/admin/session-analysis",
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )
    assert resp.status_code == 200
    assert 'id="agnes-spa"' in resp.text
