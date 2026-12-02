import pytest

from tests._page_refusal import closed_guard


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
    monkeypatch.setattr("app.web.router.issue_reporting_available", lambda: True)


@pytest.mark.parametrize("path", ADMIN_PAGES)
def test_the_spa_shell_is_refused_to_a_non_admin(seeded_app, switches_on, path):
    resp = seeded_app["client"].get(path, headers=_auth(seeded_app["analyst_token"]), follow_redirects=False)
    assert resp.status_code in (302, 303, 403)
    assert 'id="agnes-spa"' not in resp.text


@pytest.mark.parametrize("path", [*ADMIN_PAGES, "/admin/studio"])
def test_an_anonymous_visitor_is_sent_to_sign_in(seeded_app, switches_on, path):
    client = seeded_app["client"]
    client.cookies.clear()
    resp = client.get(path, follow_redirects=False)
    assert resp.status_code in (302, 303, 401)
    assert 'id="agnes-spa"' not in resp.text


def test_store_moderation_off_sends_the_shell_home(seeded_app, monkeypatch):
    from app.web import spa

    monkeypatch.setitem(spa.GUARDS, "store_moderation", lambda: False)
    client, admin = seeded_app["client"], _auth(seeded_app["admin_token"])
    assert closed_guard(client, "/admin/store", headers=admin) == "store_moderation"


def test_issue_reports_unavailable_sends_the_shell_home(seeded_app, monkeypatch):
    from app.web import spa

    monkeypatch.setitem(spa.GUARDS, "issue_reports", lambda: False)
    for path, token_key in (("/admin/issues", "admin_token"), ("/me/issues", "analyst_token")):
        assert closed_guard(seeded_app["client"], path, headers=_auth(seeded_app[token_key])) == "issue_reports", path


@pytest.mark.parametrize("path", ["/api/page-data/chat", "/api/page-data/artifact-updates"])
@pytest.mark.parametrize(
    "profiles_enabled,conversations_enabled", [(False, True), (True, True), (True, False), (False, False)]
)
def test_page_data_agent_conversations_requires_both_switches(
    seeded_app, monkeypatch, profiles_enabled, conversations_enabled, path
):
    from app.instance_config import load_instance_config

    config = load_instance_config()
    monkeypatch.setitem(
        config, "features", {**config.get("features", {}), "agent_conversations_enabled": conversations_enabled}
    )
    monkeypatch.setenv("AGNES_AGENT_PROFILES_ENABLED", "1" if profiles_enabled else "0")
    client = seeded_app["client"]
    analyst = _auth(seeded_app["analyst_token"])
    response = client.get(path, headers=analyst)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["agent_conversations"] is (profiles_enabled and conversations_enabled), path
    if path.endswith("/chat"):
        assert isinstance(data["artifacts"], dict)
        assert isinstance(data["user_memory"], dict)
        assert isinstance(data["voice"], dict)
    else:
        assert isinstance(data["standing_instructions"], bool)


def test_agent_profiles_off_sends_the_schedules_shell_home(seeded_app, monkeypatch):
    from app.web import spa

    monkeypatch.setitem(spa.GUARDS, "agent_profiles", lambda: False)
    analyst = _auth(seeded_app["analyst_token"])
    assert closed_guard(seeded_app["client"], "/agents/schedules", headers=analyst) == "agent_profiles"
