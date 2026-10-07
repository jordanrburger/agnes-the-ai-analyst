import pytest


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


ADMIN_PAGES = [
    "/admin/store",
    "/admin/tokens",
    "/admin/sync",
    "/admin/marketplaces",
    "/admin/database",
    "/admin/semantic-sources",
    "/admin/studio/suggestions",
    "/admin/issues",
]


@pytest.fixture
def switches_on(monkeypatch):
    from app.web import spa

    monkeypatch.setitem(spa.GUARDS, "store_moderation", lambda: True)
    monkeypatch.setitem(spa.GUARDS, "studio", lambda: True)
    monkeypatch.setitem(spa.GUARDS, "issue_reports", lambda: True)
    monkeypatch.setattr("app.web.router.get_store_moderation_enabled", lambda: True)
    monkeypatch.setattr("app.web.router.get_studio_enabled", lambda: True)
    monkeypatch.setattr("app.web.router._issue_reporting_available", lambda: True)


@pytest.mark.parametrize("path", [*ADMIN_PAGES, "/me/memory-mining"])
def test_canonical_path_serves_the_spa_shell_and_legacy_the_jinja_page(seeded_app, switches_on, path):
    client = seeded_app["client"]
    token = seeded_app["analyst_token" if path == "/me/memory-mining" else "admin_token"]
    spa = client.get(path, headers=_auth(token))
    legacy = client.get(f"/_legacy{path}", headers=_auth(token))
    assert spa.status_code == legacy.status_code == 200
    assert 'id="agnes-spa"' in spa.text and 'id="agnes-bootstrap"' in spa.text
    assert 'id="agnes-spa"' not in legacy.text


@pytest.mark.parametrize("path", ADMIN_PAGES)
def test_the_spa_shell_is_refused_to_a_non_admin(seeded_app, switches_on, path):
    resp = seeded_app["client"].get(path, headers=_auth(seeded_app["analyst_token"]), follow_redirects=False)
    assert resp.status_code in (302, 303, 403)
    assert 'id="agnes-spa"' not in resp.text


@pytest.mark.parametrize("path", [*ADMIN_PAGES, "/me/memory-mining", "/admin/studio"])
def test_an_anonymous_visitor_is_sent_to_sign_in(seeded_app, switches_on, path):
    client = seeded_app["client"]
    client.cookies.clear()
    resp = client.get(path, follow_redirects=False)
    assert resp.status_code in (302, 303, 401)
    assert 'id="agnes-spa"' not in resp.text


def test_store_moderation_off_sends_the_shell_home(seeded_app, monkeypatch):
    from app.web import spa

    monkeypatch.setitem(spa.GUARDS, "store_moderation", lambda: False)
    resp = seeded_app["client"].get("/admin/store", headers=_auth(seeded_app["admin_token"]), follow_redirects=False)
    assert resp.status_code == 302
    assert resp.headers["location"] == "/"


def test_issue_reports_unavailable_sends_the_shell_home(seeded_app, monkeypatch):
    from app.web import spa

    monkeypatch.setitem(spa.GUARDS, "issue_reports", lambda: False)
    for path, token_key in (("/admin/issues", "admin_token"), ("/me/issues", "analyst_token")):
        resp = seeded_app["client"].get(path, headers=_auth(seeded_app[token_key]), follow_redirects=False)
        assert resp.status_code == 302, path
        assert resp.headers["location"] == "/", path


def test_agent_profiles_off_sends_the_schedules_shell_home(seeded_app, monkeypatch):
    from app.web import spa

    monkeypatch.setitem(spa.GUARDS, "agent_profiles", lambda: False)
    resp = seeded_app["client"].get(
        "/agents/schedules", headers=_auth(seeded_app["analyst_token"]), follow_redirects=False
    )
    assert resp.status_code == 302
    assert resp.headers["location"] == "/"
