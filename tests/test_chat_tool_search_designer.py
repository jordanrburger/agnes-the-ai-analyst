from __future__ import annotations

from types import SimpleNamespace


def _sessions(monkeypatch):
    profiles = {"chat_designer": "workflow-designer", "chat_plain": None}
    repo = SimpleNamespace(get_session=lambda chat_id: SimpleNamespace(profile=profiles.get(chat_id)))
    monkeypatch.setattr("src.repositories.chat_session_repo", lambda: repo)


def test_a_workflow_designer_session_gets_its_workflow_tools_without_a_tool_search(monkeypatch):
    from app.chat import tool_search

    _sessions(monkeypatch)
    designer = tool_search.always_loaded_tool_names("chat_designer")
    plain = tool_search.always_loaded_tool_names("chat_plain")

    assert {"workflow_show", "workflow_edit_preview", "workflow_dsl", "query"} <= designer
    assert {"collections_list", "collection_get", "artifact_settings"} <= designer
    assert "workflow_edit_preview" not in plain and "query" in plain
    assert plain == tool_search.always_loaded_tool_names(None)


def test_the_core_surface_lists_only_the_always_loaded_tools_and_the_deferred_surface_the_rest(monkeypatch):
    import asyncio

    from app.api import mcp_streamable

    _sessions(monkeypatch)
    monkeypatch.setattr(mcp_streamable, "_transport_label", lambda: "native")
    monkeypatch.setattr(mcp_streamable, "_current_chat_session_id", lambda: "chat_designer")

    async def listing(_ctx):
        return {"tools": [{"name": "workflow_edit_preview"}, {"name": "query"}, {"name": "artifact_create"}]}

    def listed(surface):
        headers = {"x-agnes-mcp-surface": surface} if surface else {}
        ctx = SimpleNamespace(method="tools/list", request=SimpleNamespace(headers=headers))
        return asyncio.run(mcp_streamable._mark_always_loaded_tools(ctx, listing))["tools"]

    assert [tool["name"] for tool in listed("core")] == ["workflow_edit_preview", "query"]
    assert all(tool["_meta"] == {"anthropic/alwaysLoad": True} for tool in listed("core"))
    assert [tool["name"] for tool in listed("deferred")] == ["artifact_create"]
    assert [tool["name"] for tool in listed(None)] == ["workflow_edit_preview", "query", "artifact_create"]


def test_every_foundation_tool_is_in_the_always_loaded_tier_or_in_a_group():
    from mcp.server.mcpserver import MCPServer

    from app.api.mcp.foundation_tools import register_foundation_tools
    from app.chat import tool_search

    server = MCPServer("coverage")
    register_foundation_tools(server, base_url="http://x", headers_fn=lambda: {})
    registered = {tool.name for tool in server._tool_manager.list_tools()}
    tier = tool_search.always_loaded_base_names()

    unplaced = {name for name in registered - tier if tool_search.tool_group_of(name) is None}
    assert not unplaced
    assert {"query", "catalog", "remember", "tool_docs", "post_to_conversation"} <= tier
    for group in tool_search.TOOL_GROUPS:
        assert group.sentence or group.id == tool_search.LEGACY_GROUP_ID
