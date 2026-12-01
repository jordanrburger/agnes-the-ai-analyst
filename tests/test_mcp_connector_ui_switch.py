"""MCP connector UI switch (#1024, TEAG-3303).

`mcp.connector_ui_enabled` (env `AGNES_MCP_CONNECTOR_UI_ENABLED`, default
`true`) is turned off on an instance reachable only on a private network. Off,
it hides only the setups whose client reaches Agnes from its vendor's cloud
(Claude Desktop, Claude.ai and ChatGPT connectors); every setup that works
in-network stays. It never touches the MCP protocol itself.
"""

from __future__ import annotations

import pytest

CLOUD_IDS = {"claude-desktop", "claude-ai", "chatgpt"}


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def switch_off(monkeypatch):
    monkeypatch.setenv("AGNES_MCP_CONNECTOR_UI_ENABLED", "0")


def test_registry_marks_exactly_the_cloud_side_connectors():
    from app.web.agent_registry import AGENTS

    assert {agent.id for agent in AGENTS if agent.cloud} == CLOUD_IDS


class TestHomeAgents:
    def _agent_ids(self, seeded_app) -> set[str]:
        resp = seeded_app["client"].get("/api/home", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200
        return {agent["id"] for agent in resp.json()["agents"]}

    def test_lists_cloud_connectors_by_default(self, seeded_app):
        assert CLOUD_IDS <= self._agent_ids(seeded_app)

    def test_drops_only_cloud_connectors_when_off(self, seeded_app, switch_off):
        ids = self._agent_ids(seeded_app)
        assert not ids & CLOUD_IDS
        assert {"claude-code", "codex", "cursor", "vscode-copilot"} <= ids


class TestInNetworkSetupsStayWhenOff:
    def test_ai_connector_redirects_to_the_connect_section(self, seeded_app, switch_off):
        resp = seeded_app["client"].get(
            "/me/ai-connector",
            headers=_auth(seeded_app["analyst_token"]),
            follow_redirects=False,
        )
        from app.instance_config import get_connect_page_enabled

        assert resp.status_code == 302
        assert resp.headers["location"] == ("/connect" if get_connect_page_enabled() else "/home#connect")

    def test_mcp_connect_config_is_served(self, seeded_app, switch_off):
        resp = seeded_app["client"].get("/api/mcp-connect", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200
        assert {editor["id"] for editor in resp.json()["editors"]} >= {"claude-code", "cursor"}

    def test_mcp_connect_page_renders(self, seeded_app, switch_off):
        token = seeded_app["analyst_token"]
        resp = seeded_app["client"].get(
            "/mcp-connect",
            headers=_auth(token),
            cookies={"access_token": token},
            follow_redirects=False,
        )
        assert resp.status_code == 200

    def test_nav_keeps_the_token_setup_entry(self, seeded_app, switch_off):
        body = seeded_app["client"].get("/dashboard", headers=_auth(seeded_app["analyst_token"])).text
        assert '"href": "/mcp-connect"' in body
