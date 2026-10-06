from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_the_rail_shows_the_bell_with_a_capped_badge_only_on_postgres(seeded_app, monkeypatch):
    import app.web.router as router_mod

    client = seeded_app["client"]
    headers = _auth(seeded_app["analyst_token"])

    monkeypatch.setattr(router_mod, "_notifications_nav_enabled", lambda user: True)
    monkeypatch.setattr(router_mod, "_notifications_unread_count", lambda user: 12)
    on = client.get("/dashboard", headers=headers)
    assert on.status_code == 200
    assert 'id="nav-notifications"' in on.text and 'href="/notifications"' in on.text
    assert 'aria-label="Notifications — 12 unread"' in on.text
    assert '<span class="rail-i-attn" data-rail-badge="notifications" aria-hidden="true">9+</span>' in on.text

    monkeypatch.setattr(router_mod, "_notifications_unread_count", lambda user: 0)
    quiet = client.get("/dashboard", headers=headers)
    assert 'id="nav-notifications"' in quiet.text
    assert 'aria-label="Notifications"' in quiet.text

    monkeypatch.setattr(router_mod, "_notifications_nav_enabled", lambda user: False)
    off = client.get("/dashboard", headers=headers)
    assert 'id="nav-notifications"' not in off.text


def test_the_duckdb_backend_hides_the_bell(seeded_app, duckdb_backend_pinned):
    resp = seeded_app["client"].get("/dashboard", headers=_auth(seeded_app["analyst_token"]))
    assert resp.status_code == 200
    assert 'id="nav-notifications"' not in resp.text


def test_the_unread_count_is_zero_when_the_read_fails(monkeypatch):
    import app.web.router as router_mod

    class _Boom:
        def unread_count(self, user_id):
            raise RuntimeError("pool exhausted")

    monkeypatch.setattr(router_mod, "_notifications_nav_enabled", lambda user: True)
    monkeypatch.setattr("src.repositories.notifications_inbox_repo", lambda: _Boom())
    assert router_mod._notifications_unread_count({"id": "u1"}) == 0
    assert router_mod._notifications_unread_count(None) == 0


def test_the_page_renders_on_the_duckdb_backend_and_its_api_fails_clean(seeded_app, duckdb_backend_pinned):
    headers = _auth(seeded_app["analyst_token"])
    page = seeded_app["client"].get("/notifications", headers=headers, follow_redirects=False)
    assert page.status_code == 200
    api = seeded_app["client"].get("/api/notifications", headers=headers)
    assert api.status_code == 501
    assert api.json()["error"] == "requires_postgres_backend"


def test_the_spa_shell_reads_the_unread_count_off_the_event_loop(seeded_app, monkeypatch):
    import asyncio

    import app.web.router as router_mod
    import app.web.spa as spa_mod

    on_loop: list[bool] = []

    def count(user):
        try:
            asyncio.get_running_loop()
            on_loop.append(True)
        except RuntimeError:
            on_loop.append(False)
        return 3

    monkeypatch.setitem(spa_mod.GUARDS, "notifications", lambda: True)
    monkeypatch.setattr(router_mod, "_notifications_nav_enabled", lambda user: True)
    monkeypatch.setattr(router_mod, "_notifications_unread_count", count)
    resp = seeded_app["client"].get("/notifications", headers=_auth(seeded_app["analyst_token"]))
    assert resp.status_code == 200, resp.text
    assert 'aria-label="Notifications — 3 unread"' in resp.text
    assert on_loop and not any(on_loop)
