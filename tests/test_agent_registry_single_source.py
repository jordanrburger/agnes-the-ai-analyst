from __future__ import annotations
from pathlib import Path

from app.web.agent_registry import AGENTS, connect_agents, token_snippet_agents

TEMPLATES = Path(__file__).resolve().parents[1] / "app" / "web" / "templates"


def test_every_connect_agent_has_its_partial():
    for agent in connect_agents():
        assert agent.connect_guide == f"_connect/{agent.id}.html"
        assert (TEMPLATES / agent.connect_guide).is_file(), agent.connect_guide


def test_every_connect_partial_belongs_to_a_registered_agent():
    ids = {a.id for a in AGENTS}
    for path in (TEMPLATES / "_connect").glob("*.html"):
        assert path.stem in ids, f"{path.name} has no registry entry — add the Agent or delete the partial"


def test_mcp_connect_snippets_cover_exactly_the_token_snippet_agents():
    from app.api.mcp_connect import EDITOR_SNIPPETS

    assert set(EDITOR_SNIPPETS) == {a.id for a in token_snippet_agents()}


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
