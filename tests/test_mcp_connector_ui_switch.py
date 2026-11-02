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
from tests._page_refusal import closed_guard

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
        guard = closed_guard(c, "/mcp-connect", headers=_auth(token), cookies={"access_token": token})
        assert guard == "mcp_connector_ui"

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
