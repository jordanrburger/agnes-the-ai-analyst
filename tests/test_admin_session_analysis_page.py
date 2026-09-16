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
    assert "Session analysis" in resp.text


def test_page_is_reachable_from_the_admin_nav():
    from app.web.admin_nav import ADMIN_NAV_SECTIONS

    hrefs = []
    for section in ADMIN_NAV_SECTIONS:
        for entry in list(section.get("items", [])) + list(section.get("tabs", [])):
            hrefs.append(entry.get("href"))
    assert "/admin/session-analysis" in hrefs


def test_page_lives_in_the_activity_section():
    from app.web.admin_nav import ADMIN_NAV_SECTIONS

    activity = next(s for s in ADMIN_NAV_SECTIONS if s.get("label") == "Activity")
    hrefs = [i["href"] for i in activity.get("items", [])]
    assert "/admin/session-analysis" in hrefs
