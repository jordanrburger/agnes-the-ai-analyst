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
    assert '<span class="rail-i-attn" data-rail-badge="notifications" aria-hidden="true">12</span>' in on.text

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
    assert 'data-rail-badge="notifications" aria-hidden="true">99</span>' in at_cap
    assert 'aria-label="Inbox — 99 need you, 3 new"' in at_cap
    monkeypatch.setattr("app.notifications.bell_counts", lambda user_id: _counts(250, 120, 0))
    over = seeded_app["client"].get("/dashboard", headers=headers).text
    assert 'data-rail-badge="notifications" aria-hidden="true">99+</span>' in over
    assert 'aria-label="Inbox — 99+ need you, 99+ new"' in over
    assert 'class="rail-i-attn is-wide" data-rail-badge' in over
    assert "is-wide" not in at_cap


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


def test_seen_work_shows_a_grey_number_and_unread_updates_a_dot(seeded_app, monkeypatch):
    import app.web.router as router_mod

    monkeypatch.setattr(router_mod, "_notifications_nav_enabled", lambda user: True)
    monkeypatch.setattr("app.notifications.bell_counts", lambda user_id: _counts(3, 0, 2))
    page = seeded_app["client"].get("/dashboard", headers=_auth(seeded_app["analyst_token"])).text
    assert '<span class="rail-i-attn is-quiet" data-rail-badge="notifications" aria-hidden="true">3</span>' in page
    assert 'data-rail-dot="notifications"' in page
    assert 'aria-label="Inbox — 3 need you, 2 unread updates"' in page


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


def test_the_bell_sits_in_the_account_row_between_the_name_and_help(seeded_app, monkeypatch):
    import app.web.router as router_mod

    monkeypatch.setattr(router_mod, "_notifications_nav_enabled", lambda user: True)
    monkeypatch.setattr("app.notifications.bell_counts", lambda user_id: _counts(3, 1, 0))
    page = seeded_app["client"].get("/dashboard", headers=_auth(seeded_app["analyst_token"])).text
    rail = page.split('<nav class="rail', 1)[1].split("</nav>", 1)[0]
    account = rail.split('class="rail-account"', 1)[1]
    assert account.index('id="userMenu"') < account.index('id="nav-notifications"') < account.index('id="railHelpMenu"')
    assert "nav-notifications" not in rail.split('class="rail-foot"', 1)[0], "the bell is not a row in the main list"
    assert 'class="rail-collapse-toggle has-unread"' in rail, "the closed phone bar shows that something is unread"
    assert 'aria-label="Menu — new notifications"' in rail, "screen readers hear the dot too"

    monkeypatch.setattr("app.notifications.bell_counts", lambda user_id: _counts(3, 0, 0))
    quiet = seeded_app["client"].get("/dashboard", headers=_auth(seeded_app["analyst_token"])).text
    assert 'class="rail-collapse-toggle has-unread"' not in quiet


def test_the_bell_is_an_icon_with_its_count_on_the_corner():
    from pathlib import Path

    css = Path("app/web/static/css/rail.css").read_text(encoding="utf-8")
    wide = css.split("@media (min-width: 1025px) {", 1)[1].split("\n}\n", 1)[0]
    bell = wide.split(".rail:not(.rail-icon-mode):not(.rail-topbar) .rail-account > .rail-bell {", 1)[1].split("}", 1)[
        0
    ]
    assert "order: 1;" in bell and "width: 26px;" in bell
    badge = wide.split(".rail:not(.rail-icon-mode):not(.rail-topbar) .rail-bell .rail-i-attn {", 1)[1].split("}", 1)[0]
    assert "position: absolute;" in badge
    assert ".rail.rail-icon-mode .rail-account > .rail-bell { order: 1; }" in css, "collapsed, the bell tops the stack"


def test_the_old_notifications_address_lands_in_the_inbox(seeded_app):
    headers = _auth(seeded_app["analyst_token"])
    plain = seeded_app["client"].get("/notifications", headers=headers, follow_redirects=False)
    assert plain.status_code == 308
    assert plain.headers["location"] == "/inbox"
    kept = seeded_app["client"].get("/notifications?tab=updates", headers=headers, follow_redirects=False)
    assert kept.headers["location"] == "/inbox?tab=updates"
