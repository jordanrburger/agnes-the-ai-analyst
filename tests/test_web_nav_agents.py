"""Inbound-link guards for two pages that shipped with zero entry points.

`/agents` (the agent-profile builder) and `/mcp-connect` (token-based editor
setup) were both reachable only by typing the URL — same bug class as #919's
`/me/connections` (see `tests/test_web_nav_me_connections.py`). Placement
contract, mirroring the AI Connector / My connections entries:

- `/agents`      → a rail destination of its own. It shipped in the topnav's
                   user dropdown as "My agents"; the rail promoted it to a
                   first-class row ("Agents") when that chrome was retired
                   (Wave 0, 2026-08). Either way the contract is the same one
                   this file exists for: it is linked from ordinary chrome,
                   not reachable only by typing the URL.
- `/mcp-connect` → contextual link from the AI Connector page, which owns the
                   "connect an AI client" job. OAuth is the happy path there;
                   the token page is the fallback, so it gets a cross-link
                   rather than a second near-duplicate nav entry.
"""

from __future__ import annotations

from tests._page_refusal import page_bootstrap


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_agents_link_in_chrome_for_non_admin(seeded_app):
    c = seeded_app["client"]
    nav = page_bootstrap(c, "/library", headers=_auth(seeded_app["analyst_token"]))["nav"]
    assert nav["user"]["admin"] is False
    assert nav["can"]["can_agent_profiles"] is True


def test_news_link_in_user_dropdown_for_non_admin(seeded_app, monkeypatch):
    """`/news`'s other two entry points are both conditional: /home's "What's
    new" strip needs a published version AND `home_route == '/home'`, and the
    command palette bails out unless `#adminMenu` is in the DOM. On the
    `/dashboard` default that left a non-admin unable to reach the page at all
    (Devin Review on #1159), so it gets a dropdown entry like the others.

    Scoped to an instance that HAS news: the surface is hidden by default since
    the admin cleanup, and the rail item is behind the same `can_news` flag as
    the route — a link to a redirect would be worse than no link. The property
    defended here is that whenever the page exists, a non-admin can reach it.
    `tests/test_retired_admin_surfaces.py` owns the hidden direction."""
    monkeypatch.setenv("AGNES_NEWS_ENABLED", "1")
    c = seeded_app["client"]
    nav = page_bootstrap(c, "/library", headers=_auth(seeded_app["analyst_token"]))["nav"]
    assert nav["user"]["admin"] is False
    assert nav["can"]["can_news"] is True


def test_search_lists_these_pages_for_a_non_admin(seeded_app, monkeypatch):
    monkeypatch.setenv("AGNES_NEWS_ENABLED", "1")
    c = seeded_app["client"]
    body = c.get("/dashboard", headers=_auth(seeded_app["analyst_token"])).text
    index = body.split('id="agnes-search-pages">', 1)[1].split("</script>", 1)[0]
    assert '"href": "/agents"' in index
    assert '"href": "/mcp-connect"' in index
    assert '"href": "/news"' in index
    assert '"where": "Admin"' not in index, "a non-admin must not be offered admin pages"
