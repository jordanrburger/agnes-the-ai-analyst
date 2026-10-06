"""One registry (app/web/agent_registry.py) drives every tool list on the web
pages — the picker on /home, the connector tabs on /how-it-works#connect and
the snippet tabs on /mcp-connect. These tests fail when a page grows its own
hardcoded tool list again (the drift the registry replaced), or when the
registry and the `_connect/` partials disagree."""

from __future__ import annotations

import re
from pathlib import Path

from app.web.agent_registry import AGENTS, connect_agents, token_snippet_agents

TEMPLATES = Path(__file__).resolve().parents[1] / "app" / "web" / "templates"


def test_connect_guides_cover_the_seven_tools_in_registry_order():
    assert [a.id for a in connect_agents()] == [
        "claude-code",
        "codex",
        "cursor",
        "vscode-copilot",
        "claude-desktop",
        "claude-ai",
        "chatgpt",
    ]


def test_token_snippets_exist_for_the_three_editor_clients():
    assert [a.id for a in token_snippet_agents()] == ["claude-code", "cursor", "vscode-copilot"]


def test_every_connect_agent_has_its_partial():
    for agent in connect_agents():
        assert agent.connect_guide == f"_connect/{agent.id}.html"
        assert (TEMPLATES / agent.connect_guide).is_file(), agent.connect_guide


def test_every_connect_partial_belongs_to_a_registered_agent():
    ids = {a.id for a in AGENTS}
    for path in (TEMPLATES / "_connect").glob("*.html"):
        assert path.stem in ids, f"{path.name} has no registry entry — add the Agent or delete the partial"


def test_how_it_works_has_no_hardcoded_tool_tabs():
    src = (TEMPLATES / "how_it_works.html").read_text(encoding="utf-8")
    literal = re.findall(r'class="aic-tab[^"]*"[^>]*data-tab="([a-z][a-z0-9-]*)"', src)
    assert literal == [], f"tool tabs come from the registry loop; literal ids found: {literal}"
    assert 'data-tab="{{ agent.id }}"' in src
    assert "{% include agent.connect_guide %}" in src


def test_mcp_connect_has_no_hardcoded_tool_tabs():
    src = (TEMPLATES / "mcp_connect.html").read_text(encoding="utf-8")
    literal = re.findall(r'class="mcp-tab-btn[^"]*"[^>]*data-tab="([a-z][a-z0-9-]*)"', src)
    assert literal == [], f"snippet tabs come from the registry loop; literal ids found: {literal}"
    for agent in token_snippet_agents():
        assert f'id="tab-{agent.id}"' in src, agent.id
        assert f'id="snippet-{agent.id}"' in src, agent.id


def test_how_it_works_renders_a_tab_and_panel_per_connect_agent(seeded_app):
    body = (
        seeded_app["client"]
        .get("/how-it-works", headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"})
        .text
    )
    for agent in connect_agents():
        assert f'data-tab="{agent.id}"' in body, agent.id
        assert f'data-panel="{agent.id}"' in body, agent.id
    assert 'data-tab="claude-web"' not in body
    assert 'data-tab="vscode"' not in body


def test_how_it_works_honours_the_tool_query_parameter(seeded_app):
    body = (
        seeded_app["client"]
        .get("/how-it-works", headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"})
        .text
    )
    assert "URLSearchParams(window.location.search).get('tool')" in body


def test_local_adapter_tiles_come_from_src_clients():
    from src.clients import CLIENTS

    tiles = {a.id: a for a in AGENTS}
    for c in CLIENTS:
        assert c.id in tiles, c.id
        assert tiles[c.id].label == c.label
        assert tiles[c.id].capability == "commands"
