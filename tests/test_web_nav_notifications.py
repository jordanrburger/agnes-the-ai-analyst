from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _counts(needs_you: int, needs_you_new: int, updates_unread: int) -> dict:
    return {
        "unread": needs_you_new + updates_unread,
        "needs_you": needs_you,
        "needs_you_new": needs_you_new,
        "updates_unread": updates_unread,
    }


def test_the_rail_shows_the_bell_only_on_postgres(seeded_app, monkeypatch):
    import app.web.router as router_mod

    client = seeded_app["client"]
    headers = _auth(seeded_app["analyst_token"])

    monkeypatch.setattr(router_mod, "_notifications_nav_enabled", lambda user: True)
    monkeypatch.setattr("app.notifications.bell_counts", lambda user_id: _counts(12, 2, 0))
    on = client.get("/dashboard", headers=headers)
    assert on.status_code == 200
    assert 'id="nav-notifications"' in on.text and 'href="/inbox"' in on.text
    assert 'aria-label="Inbox — 12 need you, 2 new"' in on.text
    assert '<span class="rail-i-attn" data-rail-badge="notifications" aria-hidden="true" title="12 items need you">12</span>' in on.text

    monkeypatch.setattr("app.notifications.bell_counts", lambda user_id: _counts(0, 0, 0))
    quiet = client.get("/dashboard", headers=headers)
    assert 'id="nav-notifications"' in quiet.text
    assert 'aria-label="Inbox"' in quiet.text

    monkeypatch.setattr(router_mod, "_notifications_nav_enabled", lambda user: False)
    off = client.get("/dashboard", headers=headers)
    assert 'id="nav-notifications"' not in off.text


def test_the_bell_number_stops_at_99_plus_and_the_label_follows(seeded_app, monkeypatch):
    import app.web.router as router_mod

    headers = _auth(seeded_app["analyst_token"])
    monkeypatch.setattr(router_mod, "_notifications_nav_enabled", lambda user: True)
    monkeypatch.setattr("app.notifications.bell_counts", lambda user_id: _counts(99, 3, 0))
    at_cap = seeded_app["client"].get("/dashboard", headers=headers).text
    assert 'data-rail-badge="notifications" aria-hidden="true" title="99 items need you">99</span>' in at_cap
    assert 'aria-label="Inbox — 99 need you, 3 new"' in at_cap
    monkeypatch.setattr("app.notifications.bell_counts", lambda user_id: _counts(250, 120, 0))
    over = seeded_app["client"].get("/dashboard", headers=headers).text
    assert 'data-rail-badge="notifications" aria-hidden="true" title="250 items need you">99+</span>' in over
    assert 'aria-label="Inbox — 99+ need you, 99+ new"' in over
    assert 'class="rail-i-attn is-wide" data-rail-badge' in over
    assert "is-wide" not in at_cap


def test_the_bell_counts_agents_that_need_you_like_home_does(seeded_app, monkeypatch):
    import app.web.router as router_mod

    headers = _auth(seeded_app["analyst_token"])
    monkeypatch.setattr(router_mod, "_notifications_nav_enabled", lambda user: True)
    monkeypatch.setattr(router_mod, "_agent_attention_count", lambda user: 2)
    monkeypatch.setattr("app.notifications.bell_counts", lambda user_id: _counts(5, 0, 0))
    page = seeded_app["client"].get("/dashboard", headers=headers).text
    assert 'title="7 items need you">7</span>' in page
    assert 'aria-label="Inbox — 7 need you"' in page


def test_the_bell_counts_admin_checks_for_an_admin(seeded_app, monkeypatch):
    import app.web.router as router_mod
    from app.services import admin_dashboard

    class _Signal:
        def __init__(self, count, failed=False):
            self.count, self.failed = count, failed

    headers = _auth(seeded_app["admin_token"])
    monkeypatch.setattr(router_mod, "_notifications_nav_enabled", lambda user: True)
    monkeypatch.setattr(router_mod, "_agent_attention_count", lambda user: 0)
    monkeypatch.setattr("app.notifications.bell_counts", lambda user_id: _counts(5, 0, 0))
    monkeypatch.setattr(admin_dashboard, "_cache_value", [_Signal(3), _Signal(0, failed=True), _Signal(0)])
    page = seeded_app["client"].get("/dashboard", headers=headers).text
    assert 'title="7 items need you">7</span>' in page

    analyst = seeded_app["client"].get("/dashboard", headers=_auth(seeded_app["analyst_token"])).text
    assert 'title="5 items need you">5</span>' in analyst


def test_the_polled_count_resolves_admin_checks_only_for_admins(monkeypatch):
    from app.notifications import admin_signal_count
    from app.services import admin_dashboard

    class _Signal:
        count, failed = 2, False

    monkeypatch.setattr(admin_dashboard, "resolve_needs_fixing", lambda: [_Signal(), _Signal()])
    monkeypatch.setattr("app.auth.access.is_admin_session", lambda user: user["id"] == "admin1")
    assert admin_signal_count({"id": "admin1"}) == 2
    assert admin_signal_count({"id": "analyst1"}) == 0
    assert admin_signal_count(None) == 0


def test_the_duckdb_backend_hides_the_bell(seeded_app, duckdb_backend_pinned):
    resp = seeded_app["client"].get("/dashboard", headers=_auth(seeded_app["analyst_token"]))
    assert resp.status_code == 200
    assert 'id="nav-notifications"' not in resp.text


def test_the_bell_is_empty_when_the_read_fails(monkeypatch):
    import app.web.router as router_mod

    class _Boom:
        def counts(self, user_id, kinds):
            raise RuntimeError("pool exhausted")

    monkeypatch.setattr(router_mod, "_notifications_nav_enabled", lambda user: True)
    monkeypatch.setattr("src.repositories.notifications_inbox_repo", lambda: _Boom())
    assert router_mod._notifications_bell({"id": "u1"})["needs_you"] == 0
    assert router_mod._notifications_bell({"id": "u1"})["label"] == "Inbox"
    assert router_mod._notifications_bell(None)["label"] == "Inbox"


def test_the_page_renders_on_the_duckdb_backend_and_its_api_fails_clean(seeded_app, duckdb_backend_pinned):
    headers = _auth(seeded_app["analyst_token"])
    page = seeded_app["client"].get("/inbox", headers=headers, follow_redirects=False)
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
        return _counts(3, 1, 0)

    monkeypatch.setitem(spa_mod.GUARDS, "notifications", lambda: True)
    monkeypatch.setattr(router_mod, "_notifications_nav_enabled", lambda user: True)
    monkeypatch.setattr("app.notifications.bell_counts", count)
    resp = seeded_app["client"].get("/inbox", headers=_auth(seeded_app["analyst_token"]))
    assert resp.status_code == 200, resp.text
    assert 'aria-label="Inbox — 3 need you, 1 new"' in resp.text
    assert on_loop and not any(on_loop)


def test_the_old_notifications_address_lands_in_the_inbox(seeded_app):
    headers = _auth(seeded_app["analyst_token"])
    plain = seeded_app["client"].get("/notifications", headers=headers, follow_redirects=False)
    assert plain.status_code == 308
    assert plain.headers["location"] == "/inbox"
    kept = seeded_app["client"].get("/notifications?tab=updates", headers=headers, follow_redirects=False)
    assert kept.headers["location"] == "/inbox?tab=updates"
