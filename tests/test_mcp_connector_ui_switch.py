"""MCP connector UI visibility switch (#1024).

On a VPN/intranet-only instance the MCP endpoints (`/api/mcp/http`,
`/api/mcp/sse`) work fine for in-network clients, but a cloud-side connector
client (configured from outside the network) can never reach them — so
showing install instructions for that surface is showing a path that cannot
work. `mcp.connector_ui_enabled` (env `AGNES_MCP_CONNECTOR_UI_ENABLED`, default
`true` — current behavior unchanged) lets an operator hide the surface
instead: the standalone connector pages, the MCP tab of `/how-it-works#connect`,
and every nav entry pointing at them. It never touches the MCP protocol itself
— see docs/DEPLOYMENT.md.

The connector surface renders through TWO chrome variants (legacy `/me/
ai-connector` standalone page vs. the redesign's consolidated `/how-it-works`
mode-tab) and TWO context builders (`_build_context` vs. `_chrome_ctx`) — every
test class below exercises both so a fix to one half cannot pass while the
other stays broken.
"""

from __future__ import annotations

import pytest


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class TestAiConnectorRouteRedirect:
    """`/me/ai-connector` is an unconditional redirect (Wave 0, 2026-08 legacy
    retirement collapsed the legacy-chrome standalone page it used to branch
    to — `me_cowork_legacy.html` is gone, rail is the only chrome) — the
    switch must still short-circuit it home when the MCP connector surface
    is hidden."""

    def test_redirects_home_when_disabled(self, seeded_app, monkeypatch):
        monkeypatch.setattr("app.web.server_routes.get_mcp_connector_ui_enabled", lambda: False)
        c = seeded_app["client"]
        resp = c.get(
            "/me/ai-connector",
            headers=_auth(seeded_app["analyst_token"]),
            follow_redirects=False,
        )
        assert resp.status_code == 302
        assert resp.headers["location"] == "/"

    def test_redirects_to_connect_section_by_default(self, seeded_app):
        """Default (switch on): redirects to the consolidated connect
        section — it never renders a page of its own (full redirect-chain
        contract in tests/test_web_nav_cowork.py)."""
        c = seeded_app["client"]
        resp = c.get(
            "/me/ai-connector",
            headers=_auth(seeded_app["analyst_token"]),
            follow_redirects=False,
        )
        assert resp.status_code == 302
        assert resp.headers["location"] == "/home#connect"


class TestMcpConnectPage:
    def test_redirects_home_when_disabled(self, seeded_app, monkeypatch):
        from app.web import spa

        monkeypatch.setitem(spa.GUARDS, "mcp_connector_ui", lambda: False)
        c = seeded_app["client"]
        token = seeded_app["analyst_token"]
        resp = c.get(
            "/mcp-connect",
            headers=_auth(token),
            cookies={"access_token": token},
            follow_redirects=False,
        )
        assert resp.status_code == 302
        assert resp.headers["location"] == "/"

    def test_still_renders_by_default(self, seeded_app):
        c = seeded_app["client"]
        token = seeded_app["analyst_token"]
        resp = c.get(
            "/mcp-connect",
            headers=_auth(token),
            cookies={"access_token": token},
            follow_redirects=False,
        )
        assert resp.status_code == 200



class TestNavEntriesHiddenOnBothContextBuilders:
    """`_build_context` (e.g. /dashboard) and `_chrome_ctx` (e.g.
    /me/connections) are two separate code paths that each render the same
    chrome partials — a fix to only one is the dual-surface bug this repo has
    hit before (Studio's #1190 nav-hidden test uses the same two pages)."""

    def test_build_context_page_hides_nav_and_search(self, seeded_app, monkeypatch):
        c = seeded_app["client"]
        token = seeded_app["analyst_token"]

        # Sanity: present by default.
        body = c.get("/dashboard", headers=_auth(token)).text
        assert '"href": "/mcp-connect"' in body

        monkeypatch.setattr("app.web.router.get_mcp_connector_ui_enabled", lambda: False)
        body = c.get("/dashboard", headers=_auth(token)).text
        assert '"href": "/mcp-connect"' not in body

    def test_chrome_ctx_page_hides_search_entry(self, seeded_app, monkeypatch):
        c = seeded_app["client"]
        token = seeded_app["analyst_token"]

        body = c.get("/settings/connections", headers=_auth(token)).text
        assert '"href": "/mcp-connect"' in body

        monkeypatch.setattr("app.web.router.get_mcp_connector_ui_enabled", lambda: False)
        body = c.get("/settings/connections", headers=_auth(token)).text
        assert '"href": "/mcp-connect"' not in body


class TestUserMenuKeepsAnOrientationEntry:
    """Original concern (Devin Review on #1024): the topnav's default
    (non-paper) chrome rendered an MCP-only "AI Connector" row where paper
    rendered "Learn how it works" — gating the connector row alone left the
    default chrome with an entry to NEITHER surface, so hiding MCP silently
    took `/how-it-works` (which also carries the CLI setup, the
    first-session narrative and the privacy content) out of the user menu as
    a side effect.

    Wave 0 (2026-08 legacy retirement) deleted that topnav chrome along with
    the "AI Connector"/"Learn how it works" fallback branch it required —
    rail is the only chrome now, and its user menu carries ONE unconditional
    "How {brand} works" → /documentation/getting-started entry with no
    `can_mcp_connector_ui` gate at all (confirmed: no such conditional
    wraps it in `_app_rail.html`, and it predates this wave — present since
    the original #896 redesign commit). There is no fallback branch left to
    regress, but the switch-independence itself is worth pinning so it
    cannot quietly grow one back."""

    @pytest.mark.usefixtures("server_rail")
    def test_orientation_entry_survives_the_switch_either_way(self, seeded_app, monkeypatch):
        c = seeded_app["client"]
        token = seeded_app["analyst_token"]

        def _rail_orientation_entry_present() -> bool:
            body = c.get("/skills", headers=_auth(token)).text
            rail = body.split('<nav class="rail"', 1)[1].split("</nav>", 1)[0]
            return 'href="/documentation/getting-started"' in rail and "<span>How Agnes works</span></a>" in rail

        assert _rail_orientation_entry_present(), "orientation entry must be present with the switch on"

        monkeypatch.setattr("app.web.router.get_mcp_connector_ui_enabled", lambda: False)
        assert _rail_orientation_entry_present(), (
            "orientation entry must survive the MCP connector switch being turned off — "
            "this is the #1024 regression class, now guarded by construction (no shared "
            "conditional), not by a fallback branch"
        )


