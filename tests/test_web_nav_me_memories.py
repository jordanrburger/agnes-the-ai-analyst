from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_the_account_menu_links_the_memories_page_only_when_memory_is_on(seeded_app, monkeypatch):
    import app.web.router as router_mod

    client = seeded_app["client"]
    headers = _auth(seeded_app["analyst_token"])

    monkeypatch.setattr(router_mod, "_chat_user_memory_nav_enabled", lambda user: True)
    on = client.get("/dashboard", headers=headers)
    assert on.status_code == 200
    assert 'href="/me/memories"' in on.text
    assert ">What Agnes remembers<" in on.text

    monkeypatch.setattr(router_mod, "_chat_user_memory_nav_enabled", lambda user: False)
    off = client.get("/dashboard", headers=headers)
    assert off.status_code == 200
    assert 'href="/me/memories"' not in off.text
