"""TCRD-347 items 1 and 19: the /library "+ New" create menu.

- "Connect a source" now opens the wizard directly (?add=1), matching the
  pattern the Hub's own "+ Add data" CTA already used
  (admin_hub.html:433).
- "Connect an MCP source" is renamed to "Connect a tool server" (the
  builder's own phrasing from TCRD-281), and both "Connect a source" and
  "Connect a tool server" now appear before "New data package" — a data
  package depends on having a source or tool connected first.
"""

from __future__ import annotations

from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_LIBRARY = _ROOT / "app" / "web" / "templates" / "library.html"


def _library_html() -> str:
    return _LIBRARY.read_text(encoding="utf-8")


def test_connect_a_source_opens_the_wizard_directly():
    html = _library_html()
    assert 'href="/admin/data-sources?add=1"' in html


def test_the_old_mcp_source_label_is_gone():
    html = _library_html()
    assert "Connect an MCP source" not in html


def test_the_tool_server_label_is_present():
    html = _library_html()
    assert "Connect a tool server" in html


def test_source_and_tool_server_both_precede_new_data_package():
    html = _library_html()
    source_idx = html.index('href="/admin/data-sources?add=1"')
    tool_server_idx = html.index("Connect a tool server")
    package_idx = html.index("data-new-package")
    assert source_idx < package_idx, "Connect a source must precede New data package"
    assert tool_server_idx < package_idx, "Connect a tool server must precede New data package"


class TestAdminTablesConnectCTAsOpenTheWizard:
    """The two remaining "Connect a ... project" CTAs on /admin/tables must
    also carry ?add=1, matching admin_hub.html's "+ Add data" CTA."""

    _ADMIN_TABLES = _ROOT / "app" / "web" / "templates" / "admin_tables.html"

    def _html(self) -> str:
        return self._ADMIN_TABLES.read_text(encoding="utf-8")

    def test_edit_table_modal_keboola_banner_link(self):
        html = self._html()
        assert (
            'href="/admin/data-sources?add=1" style="color:inherit; text-decoration:underline;">Connect a Keboola project</a>'
            in html
        )

    def test_disconnected_source_strip_link(self):
        html = self._html()
        assert '<a href="/admin/data-sources?add=1">Connect a project →</a>' in html


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_build_agent_template_shown_when_agent_profiles_enabled(seeded_app):
    """ "Build an agent template" opens /skills?type=agent, a Library resource
    others build their own agent from — reachable only when the agent-profiles
    feature (/agents) is itself enabled, the same gate /agents uses."""
    c = seeded_app["client"]
    resp = c.get("/library", headers=_auth(seeded_app["analyst_token"]))
    assert resp.status_code == 200
    assert 'href="/skills?type=agent"' in resp.text


def test_build_agent_template_hidden_when_agent_profiles_disabled(seeded_app, monkeypatch):
    """With the feature off, /agents redirects home (test_web_nav_agents.py),
    so a template built here would have nowhere to be consumed (TCRD-347)."""
    monkeypatch.setattr("app.web.router.get_agent_profiles_enabled", lambda: False)
    c = seeded_app["client"]
    resp = c.get("/library", headers=_auth(seeded_app["analyst_token"]))
    assert resp.status_code == 200
    assert 'href="/skills?type=agent"' not in resp.text
