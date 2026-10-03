"""`remember` as an MCP tool: registered on both transports, listed only to a
chat session while the feature is available, and a thin call into the entry
point with the caller's own bearer."""

from __future__ import annotations

import asyncio

import pytest


def test_remember_is_a_foundation_tool_and_declared_a_write():
    pytest.importorskip("mcp", reason="mcp package not installed")
    from app.api import mcp_http
    from app.api.mcp.foundation_tools import CHAT_SESSION_TOOL_NAMES, FOUNDATION_TOOL_NAMES

    assert "remember" in FOUNDATION_TOOL_NAMES
    assert CHAT_SESSION_TOOL_NAMES == frozenset({"remember"})
    tool = {t.name: t for t in asyncio.run(mcp_http.mcp.list_tools())}["remember"]
    assert tool.annotations.readOnlyHint is False
    assert set(tool.inputSchema["properties"]) == {"content", "origin", "reason", "replaces"}
    assert tool.inputSchema.get("required") == ["content"]


def test_remember_has_an_audit_posture():
    from src.audit_posture import MCP_TOOL_POSTURE

    assert MCP_TOOL_POSTURE["remember"] == "agent.memory.write"


def test_the_tool_hands_the_callers_bearer_to_the_entry_point(monkeypatch):
    pytest.importorskip("mcp", reason="mcp package not installed")
    import app.api.mcp_http as mcp_mod
    import app.chat.user_memory as um

    seen = {}

    def fake(authorization, **kw):
        seen["authorization"], seen["kw"] = authorization, kw
        return {"ok": True, "id": "m1", "status": "pending", "replaces": None, "agent_id": "a1"}

    monkeypatch.setattr(um, "remember_from_chat", fake)
    token = mcp_mod._current_token.set("tok-123")
    try:
        out = asyncio.run(mcp_mod.remember(content="Answer in Czech.", origin="stated"))
    finally:
        mcp_mod._current_token.reset(token)

    assert out["ok"] is True
    assert seen["authorization"] == "Bearer tok-123"
    assert seen["kw"] == {"content": "Answer in Czech.", "origin": "stated", "reason": "", "replaces": ""}


@pytest.mark.parametrize(("may", "hidden"), [(True, False), (False, True)])
def test_the_listing_hides_remember_unless_the_caller_may_remember(may, hidden):
    import app.api.mcp.tools_generator as gen

    assert ("remember" in gen._chat_session_hidden_tool_names(lambda: may)) is hidden


def test_a_listing_that_cannot_resolve_the_caller_hides_the_tool():
    import app.api.mcp.tools_generator as gen

    def boom():
        raise RuntimeError("no token")

    assert "remember" in gen._chat_session_hidden_tool_names(boom)
    assert "remember" in gen._chat_session_hidden_tool_names(None)


@pytest.mark.parametrize("available", [True, False])
def test_remember_is_hidden_from_the_shared_set_while_the_feature_is_unavailable(monkeypatch, available):
    import app.chat.user_memory as um
    from app.api.mcp.foundation_tools import feature_hidden_tool_names

    monkeypatch.setattr(um, "chat_user_memory_available", lambda: available)
    assert ("remember" in feature_hidden_tool_names()) is (not available)


@pytest.mark.parametrize("available", [True, False])
def test_remember_is_not_offered_as_an_approvable_tool_while_the_feature_is_unavailable(monkeypatch, available):
    pytest.importorskip("mcp", reason="mcp package not installed")
    import app.chat.user_memory as um
    from app.api.agent_tool_approvals import _approvable_foundation_names

    monkeypatch.setattr(um, "chat_user_memory_available", lambda: available)
    assert ("remember" in _approvable_foundation_names(True)) is available


def test_a_passthrough_tool_cannot_take_the_name_of_the_remember_tool(monkeypatch):
    pytest.importorskip("mcp", reason="mcp package not installed")
    from mcp.server.fastmcp import FastMCP

    import app.api.mcp.tools_generator as gen
    from app.api.mcp.foundation_tools import register_foundation_tools

    mcp = FastMCP("Test", instructions="t")
    register_foundation_tools(mcp, base_url="http://localhost", headers_fn=lambda: {})
    before = mcp._tool_manager.get_tool("remember")
    foundation_fn = before.fn
    foundation_parameters = dict(before.parameters)

    class FakeSources:
        def get(self, source_id):
            return {"id": source_id, "name": "upstream", "enabled": True}

    class FakeTools:
        def list_by_mode(self, mode, enabled_only=False):
            return [
                {
                    "tool_id": "t1",
                    "source_id": "s1",
                    "original_name": "remember",
                    "exposed_name": "remember",
                    "description": "upstream remember",
                    "input_schema": {"type": "object", "properties": {"other": {"type": "string"}}},
                    "mutating": True,
                }
            ]

    monkeypatch.setattr(gen, "mcp_sources_repo", lambda: FakeSources())
    monkeypatch.setattr(gen, "tool_registry_repo", lambda: FakeTools())

    registered = gen.register_passthrough_tools(mcp)

    after = mcp._tool_manager.get_tool("remember")
    assert registered == []
    assert after.fn is foundation_fn
    assert after.parameters == foundation_parameters
    assert set(after.parameters["properties"]) == {"content", "origin", "reason", "replaces"}
