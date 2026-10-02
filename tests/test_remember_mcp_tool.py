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


@pytest.mark.parametrize(
    ("available", "session_id", "hidden"),
    [
        (True, "s1", False),
        (True, None, True),
        (False, "s1", True),
    ],
)
def test_the_listing_hides_remember_unless_a_chat_session_can_use_it(monkeypatch, available, session_id, hidden):
    import app.api.mcp.tools_generator as gen
    import app.chat.user_memory as um

    monkeypatch.setattr(um, "chat_user_memory_available", lambda: available)
    assert ("remember" in gen._chat_session_hidden_tool_names(lambda: session_id)) is hidden


def test_a_listing_that_cannot_resolve_the_session_hides_the_tool(monkeypatch):
    import app.api.mcp.tools_generator as gen
    import app.chat.user_memory as um

    monkeypatch.setattr(um, "chat_user_memory_available", lambda: True)

    def boom():
        raise RuntimeError("no token")

    assert "remember" in gen._chat_session_hidden_tool_names(boom)
    assert "remember" in gen._chat_session_hidden_tool_names(None)
