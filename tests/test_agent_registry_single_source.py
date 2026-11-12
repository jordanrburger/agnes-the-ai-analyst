from __future__ import annotations

from app.web.agent_registry import AGENTS, token_snippet_agents


def test_mcp_connect_snippets_cover_exactly_the_token_snippet_agents():
    from app.api.mcp_connect import EDITOR_SNIPPETS

    assert set(EDITOR_SNIPPETS) == {a.id for a in token_snippet_agents()}


def test_how_it_works_redirects_to_home_and_carries_a_known_tool(seeded_app):
    client, headers = seeded_app["client"], {"Authorization": f"Bearer {seeded_app['analyst_token']}"}

    def location(query: str) -> str:
        resp = client.get(f"/how-it-works{query}", headers=headers, follow_redirects=False)
        assert resp.status_code == 302
        return resp.headers["location"]

    assert location("") == "/home"
    assert location("?tool=claude-desktop") == "/home?tool=claude-desktop"
    assert location("?tool=nope%22%3E") == "/home"


def test_local_adapter_tiles_come_from_src_clients():
    from src.clients import CLIENTS

    tiles = {a.id: a for a in AGENTS}
    for c in CLIENTS:
        assert c.id in tiles, c.id
        assert tiles[c.id].label == c.label
        assert tiles[c.id].capability == "commands"
