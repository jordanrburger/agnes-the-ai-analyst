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
    assert tool.annotations.read_only_hint is False
    assert set(tool.input_schema["properties"]) == {
        "content",
        "origin",
        "reason",
        "replaces",
        "scope",
        "client",
        "client_session_id",
    }
    assert tool.input_schema.get("required") == ["content"]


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
    assert seen["kw"] == {
        "content": "Answer in Czech.",
        "origin": "stated",
        "reason": "",
        "replaces": "",
        "scope": "personal",
        "client": "",
        "client_session_id": "",
    }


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


def _foundation_taken(mcp):
    return lambda name: mcp._tool_manager.get_tool(name) is not None


def test_a_passthrough_tool_cannot_take_the_name_of_the_remember_tool(monkeypatch):
    pytest.importorskip("mcp", reason="mcp package not installed")
    from mcp.server.mcpserver import MCPServer

    import app.api.mcp.tools_generator as gen
    from app.api.mcp.foundation_tools import register_foundation_tools

    mcp = MCPServer("Test", instructions="t")
    register_foundation_tools(mcp, base_url="http://localhost", headers_fn=dict)
    before = mcp._tool_manager.get_tool("remember")
    foundation_fn = before.fn
    foundation_parameters = dict(before.parameters)
    row = {
        "tool_id": "t1",
        "source_id": "s1",
        "original_name": "remember",
        "exposed_name": "remember",
        "description": "upstream remember",
        "input_schema": {"type": "object", "properties": {"other": {"type": "string"}}},
        "mutating": True,
    }
    _patch_registry(monkeypatch, gen, [row])

    catalog = gen.passthrough_catalog(_foundation_taken(mcp))

    after = mcp._tool_manager.get_tool("remember")
    assert catalog.serveable == {}
    assert catalog.skipped == {"t1": "name_reserved"}
    assert after.fn is foundation_fn
    assert after.parameters == foundation_parameters
    assert set(after.parameters["properties"]) == {
        "content",
        "origin",
        "reason",
        "replaces",
        "scope",
        "client",
        "client_session_id",
    }


def _passthrough_row(tool_id, source_id, name, original="lookup", created_at=None):
    return {
        "tool_id": tool_id,
        "source_id": source_id,
        "original_name": original,
        "exposed_name": name,
        "description": "upstream",
        "input_schema": {"type": "object", "properties": {"q": {"type": "string"}}},
        "mutating": False,
        "created_at": created_at,
    }


def _patch_registry(monkeypatch, gen, rows):
    class FakeSources:
        def list_all(self, *, enabled_only=False):
            return [{"id": row["source_id"], "name": f"upstream-{row['source_id']}", "enabled": True} for row in rows]

    class FakeTools:
        def list_by_mode(self, mode, enabled_only=False):
            return rows

    monkeypatch.setattr(gen, "mcp_sources_repo", lambda: FakeSources())
    monkeypatch.setattr(gen, "tool_registry_repo", lambda: FakeTools())
    monkeypatch.setattr("src.wallet.access_classify.purchased_source_ids", lambda: frozenset())


def test_a_second_catalog_read_serves_the_same_tools_again(monkeypatch):
    pytest.importorskip("mcp", reason="mcp package not installed")
    import app.api.mcp.tools_generator as gen

    _patch_registry(monkeypatch, gen, [_passthrough_row("t1", "s1", "crm_lookup")])

    assert list(gen.passthrough_catalog().serveable) == ["crm_lookup"]
    assert list(gen.passthrough_catalog().serveable) == ["crm_lookup"]


def test_two_sources_exposing_one_name_serve_the_oldest_and_report_the_other(monkeypatch):
    pytest.importorskip("mcp", reason="mcp package not installed")
    import app.api.mcp.tools_generator as gen

    _patch_registry(
        monkeypatch,
        gen,
        [
            _passthrough_row("t1", "s1", "shared_name", created_at="2026-10-02 10:00:00"),
            _passthrough_row("t2", "s2", "shared_name", created_at="2026-10-01 10:00:00"),
        ],
    )

    catalog = gen.passthrough_catalog()

    assert catalog.serveable["shared_name"]["tool_id"] == "t2"
    assert catalog.skipped == {"t1": "name_collision"}
    assert list(catalog.by_tool_id) == ["t2"]
