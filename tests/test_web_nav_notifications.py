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
    assert router_mod._notifications_bell({"id": "u1"})["label"] == "Notifications"
    assert router_mod._notifications_bell(None)["label"] == "Notifications"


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
        return _counts(3, 1, 0)

    monkeypatch.setitem(spa_mod.GUARDS, "notifications", lambda: True)
    monkeypatch.setattr(router_mod, "_notifications_nav_enabled", lambda user: True)
    monkeypatch.setattr("app.notifications.bell_counts", count)
    resp = seeded_app["client"].get("/notifications", headers=_auth(seeded_app["analyst_token"]))
    assert resp.status_code == 200, resp.text
    assert 'aria-label="Notifications — 3 need you, 1 new"' in resp.text
    assert on_loop and not any(on_loop)
