from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from mcp.server.mcpserver import MCPServer

from app.api.mcp.tools_generator import ADMIN_CHANGE_CARD_NOTE
from src.chat_admin_categories import ADMIN_WRITE_TOOL_CATEGORIES
from src.chat_admin_policy import CATEGORIES
from tests.db_pg import _chat_admin_change_world

pytestmark = pytest.mark.pg_only

admin_change_world = _chat_admin_change_world.admin_change_world


def _listed(world, monkeypatch, *, token: str | None = None) -> dict[str, str]:
    from mcp.server.auth.middleware import auth_context

    from app.api.mcp.foundation_tools import register_foundation_tools
    from app.api.mcp.tools_generator import install_passthrough
    from app.auth.mcp_oauth import NATIVE_SANDBOX_BROKER_CLIENT_ID

    bearer = token or world.foundation_headers()["Authorization"].removeprefix("Bearer ")
    monkeypatch.setattr(
        auth_context,
        "get_access_token",
        lambda: SimpleNamespace(token=bearer, client_id=NATIVE_SANDBOX_BROKER_CLIENT_ID),
    )
    mcp = MCPServer("test")
    register_foundation_tools(mcp, base_url="http://agnes", headers_fn=dict)
    list_tools = install_passthrough(
        mcp,
        caller_id_fn=lambda: "admin1",
        admin_closed_fn=lambda: False,
        admin_reads_only_fn=lambda: True,
    )
    return {tool.name: tool.description or "" for tool in asyncio.run(list_tools())}


def test_listed_admin_tools_follow_the_policy(admin_change_world, monkeypatch):
    world = admin_change_world
    world.set_policy("other_admin", "deny")
    assert "admin_register_table" not in _listed(world, monkeypatch)
    world.set_policy("other_admin", "allow")
    listed = _listed(world, monkeypatch)
    assert ADMIN_CHANGE_CARD_NOTE in listed["admin_register_table"]
    world.set_policy("other_admin", "ask")
    assert "admin_register_table" in _listed(world, monkeypatch)


def test_a_tool_without_a_category_set_is_never_listed(admin_change_world, monkeypatch):
    from app.api import mcp_http
    from app.api.mcp.foundation_tools import ADMIN_TOOL_NAMES

    world = admin_change_world
    for category in CATEGORIES:
        world.set_policy(category, "allow")
    uncategorised = {
        tool.name
        for tool in mcp_http.mcp._tool_manager.list_tools()
        if tool.name in ADMIN_TOOL_NAMES
        and tool.name not in ADMIN_WRITE_TOOL_CATEGORIES
        and not (tool.annotations and tool.annotations.read_only_hint)
    }
    assert uncategorised
    assert not uncategorised & set(_listed(world, monkeypatch))


def test_the_listing_is_unchanged_when_not_eligible(admin_change_world, monkeypatch):
    world = admin_change_world
    world.set_policy("other_admin", "allow")
    world.overrides["data_apps_allow_same_origin"] = True
    names = _listed(world, monkeypatch)
    assert "admin_register_table" not in names
    assert "admin_change_wait" not in names


def test_an_eligible_chat_lists_the_wait_tool(admin_change_world, monkeypatch):
    assert "admin_change_wait" in _listed(admin_change_world, monkeypatch)


def test_tool_docs_hide_exactly_the_admin_write_tools_the_listing_hides(admin_change_world, monkeypatch):
    from app.api import mcp_streamable
    from app.api.mcp.foundation_tools import register_foundation_tools
    from app.api.mcp.tools_generator import current_admin_hidden_tool_names

    world = admin_change_world
    world.set_policy("other_admin", "allow")
    assert "admin_register_table" in _listed(world, monkeypatch)
    monkeypatch.setattr(mcp_streamable, "_admin_gate_closed", lambda: False)
    monkeypatch.setattr(mcp_streamable, "_admin_reads_only", lambda: True)
    monkeypatch.setattr(mcp_streamable, "_current_caller_id", lambda: "admin1")
    mcp = MCPServer("test")
    register_foundation_tools(mcp, base_url="http://agnes", headers_fn=dict)
    assert "admin_register_table" not in current_admin_hidden_tool_names(mcp)
    world.set_policy("other_admin", "deny")
    assert "admin_register_table" not in _listed(world, monkeypatch)
    assert "admin_register_table" in current_admin_hidden_tool_names(mcp)
