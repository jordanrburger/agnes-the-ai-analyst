from __future__ import annotations

from tests._page_refusal import page_bootstrap


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _nav(client, headers: dict) -> dict:
    return page_bootstrap(client, "/library", headers=headers)["nav"]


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

    monkeypatch.setattr(router_mod, "notifications_nav_enabled", lambda user: True)

    monkeypatch.setattr("app.web.chrome_state.notifications_nav_enabled", lambda user: True)
    monkeypatch.setattr("app.notifications.bell_counts", lambda user_id: _counts(12, 2, 0))
    on = _nav(client, headers)
    assert on["can"]["can_notifications"] is True
    assert (on["bell"]["needs_you"], on["bell"]["needs_you_new"]) == (12, True)

    monkeypatch.setattr("app.notifications.bell_counts", lambda user_id: _counts(0, 0, 0))
    quiet = _nav(client, headers)
    assert quiet["can"]["can_notifications"] is True
    assert (quiet["bell"]["needs_you"], quiet["bell"]["needs_you_new"]) == (0, False)

    monkeypatch.setattr(router_mod, "notifications_nav_enabled", lambda user: False)

    monkeypatch.setattr("app.web.chrome_state.notifications_nav_enabled", lambda user: False)
    assert _nav(client, headers)["can"]["can_notifications"] is False


def test_the_duckdb_backend_hides_the_bell(seeded_app, duckdb_backend_pinned):
    resp = seeded_app["client"].get("/dashboard", headers=_auth(seeded_app["analyst_token"]))
    assert resp.status_code == 200
    assert 'id="nav-notifications"' not in resp.text


def test_the_bell_is_empty_when_the_read_fails(monkeypatch):
    import app.web.router as router_mod

    class _Boom:
        def counts(self, user_id, kinds):
            raise RuntimeError("pool exhausted")

    monkeypatch.setattr(router_mod, "notifications_nav_enabled", lambda user: True)

    monkeypatch.setattr("app.web.chrome_state.notifications_nav_enabled", lambda user: True)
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
    monkeypatch.setattr(router_mod, "notifications_nav_enabled", lambda user: True)
    monkeypatch.setattr("app.web.chrome_state.notifications_nav_enabled", lambda user: True)
    monkeypatch.setattr("app.notifications.bell_counts", count)
    nav = page_bootstrap(seeded_app["client"], "/inbox", headers=_auth(seeded_app["analyst_token"]))["nav"]
    assert nav["bell"]["needs_you"] == 3
    assert on_loop and not any(on_loop)


def test_the_old_notifications_address_lands_in_the_inbox(seeded_app):
    headers = _auth(seeded_app["analyst_token"])
    plain = seeded_app["client"].get("/notifications", headers=headers, follow_redirects=False)
    assert plain.status_code == 308
    assert plain.headers["location"] == "/inbox"
    kept = seeded_app["client"].get("/notifications?tab=updates", headers=headers, follow_redirects=False)
    assert kept.headers["location"] == "/inbox?tab=updates"


def test_the_bell_counts_agents_with_the_agents_inbox_switch_alone(seeded_app, monkeypatch):
    import app.web.router as router_mod

    headers = _auth(seeded_app["analyst_token"])
    monkeypatch.setattr(router_mod, "notifications_nav_enabled", lambda user: True)
    monkeypatch.setattr("app.web.chrome_state.notifications_nav_enabled", lambda user: True)
    monkeypatch.setattr(router_mod, "_agent_attention_count", lambda user: 2)
    monkeypatch.setattr("app.notifications.bell_counts", lambda user_id: _counts(3, 1, 0))

    monkeypatch.setattr(router_mod, "get_agents_inbox_next_enabled", lambda: False)
    monkeypatch.setitem(router_mod.templates.env.globals, "agents_inbox_next_enabled", lambda: False)
    off = seeded_app["client"].get("/library", headers=headers).text
    assert _nav(seeded_app["client"], headers)["bell"]["needs_you"] == 3
    assert "data-agents-inbox-next" not in off

    monkeypatch.setattr(router_mod, "get_agents_inbox_next_enabled", lambda: True)
    monkeypatch.setitem(router_mod.templates.env.globals, "agents_inbox_next_enabled", lambda: True)
    on = seeded_app["client"].get("/library", headers=headers).text
    assert _nav(seeded_app["client"], headers)["bell"]["needs_you"] == 5
    assert "data-agents-inbox-next" in on
