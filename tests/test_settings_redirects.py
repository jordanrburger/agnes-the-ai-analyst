import pytest


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("/settings", "/settings/profile"),
        ("/me/profile", "/settings/profile"),
        ("/me/connections?connected=bigquery", "/settings/connections?connected=bigquery"),
        ("/me/memories", "/settings/memory"),
    ],
)
def test_old_personal_pages_redirect_to_settings(seeded_app, old, new):
    r = seeded_app["client"].get(
        old, headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"}, follow_redirects=False
    )
    assert r.status_code == 302
    assert r.headers["location"] == new


def test_a_signed_in_person_gets_settings_from_the_app_shell(seeded_app, monkeypatch):
    from fastapi.responses import HTMLResponse

    from app.web import spa

    monkeypatch.setattr(spa, "render_shell", lambda request, user, route, routes: HTMLResponse(f"SHELL|{route.path}"))
    r = seeded_app["client"].get(
        "/settings/profile",
        headers={"Authorization": f"Bearer {seeded_app['analyst_token']}", "Accept": "text/html"},
        follow_redirects=False,
    )
    assert r.status_code == 200
    assert r.text == "SHELL|/settings/profile"
