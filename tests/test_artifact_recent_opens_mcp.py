from __future__ import annotations

import asyncio

import pytest

from src.artifacts.recent_opens import PRIVATE_HISTORY_TOOL_NAMES

pytest.importorskip("mcp", reason="mcp package not installed")


def _instrumented(monkeypatch):
    from mcp.server.mcpserver import MCPServer

    from app.api.mcp import tools_generator

    rows: list[dict] = []
    events: list[dict] = []
    monkeypatch.setattr("src.audit_helpers.log_safe", lambda **kw: rows.append(kw))
    monkeypatch.setattr(tools_generator, "_record_tool_called", lambda **kw: events.append(kw))
    mcp = MCPServer("recent-probe", instructions="t")

    @mcp.tool()
    async def artifact_recent_remove(artifact_id: str) -> str:
        return "ok"

    @mcp.tool()
    async def artifact_follow_remove(artifact_id: str) -> str:
        return "ok"

    @mcp.tool()
    async def artifact_recent(cursor: str = "") -> str:
        return "ok"

    tools_generator.install_tool_call_audit(mcp, caller_id_fn=lambda: "person-1")
    return mcp, rows, events


def test_history_tool_calls_leave_no_trace_of_their_arguments(monkeypatch):
    mcp, rows, events = _instrumented(monkeypatch)
    asyncio.run(mcp.call_tool("artifact_recent_remove", {"artifact_id": "known-artifact-id"}))
    [row] = rows
    assert row["action"] == "mcp.tool_call"
    assert "args_hash" not in row["params"]
    assert "known-artifact-id" not in repr(row)
    assert events == []


def test_history_reads_leave_no_mcp_audit_row(monkeypatch):
    mcp, rows, events = _instrumented(monkeypatch)
    asyncio.run(mcp.call_tool("artifact_recent", {"cursor": "secret-cursor-value"}))
    assert rows == []
    assert events == []


def test_other_tool_calls_keep_their_argument_hash(monkeypatch):
    mcp, rows, events = _instrumented(monkeypatch)
    asyncio.run(mcp.call_tool("artifact_follow_remove", {"artifact_id": "known-artifact-id"}))
    [row] = rows
    assert row["params"]["args_hash"]
    assert len(events) == 1


def _hidden(monkeypatch, *, recent: bool, personal: bool) -> frozenset[str]:
    from app import switches
    from app.api.mcp import foundation_tools

    real = switches.switch_value
    values = {"artifact_recently_opened": recent, "personal_artifact_agent": personal}
    monkeypatch.setattr(switches, "switch_value", lambda name: values[name] if name in values else real(name))
    monkeypatch.setattr("app.instance_config.feature_enabled_with_legacy", lambda *a, **k: True)
    return foundation_tools.feature_hidden_tool_names()


def test_people_see_the_history_tools_without_the_personal_agent(monkeypatch):
    hidden = _hidden(monkeypatch, recent=True, personal=False)
    assert not PRIVATE_HISTORY_TOOL_NAMES & hidden
    assert "artifact_follow_list" in hidden


def test_switching_the_history_off_hides_only_the_list(monkeypatch):
    hidden = _hidden(monkeypatch, recent=False, personal=True)
    assert "artifact_recent" in hidden
    assert not (PRIVATE_HISTORY_TOOL_NAMES - {"artifact_recent"}) & hidden


def test_the_personal_agent_is_offered_only_the_list():
    from app.api.mcp.foundation_tools import PERSONAL_ARTIFACT_AGENT_TOOL_NAMES

    assert PERSONAL_ARTIFACT_AGENT_TOOL_NAMES & PRIVATE_HISTORY_TOOL_NAMES == {"artifact_recent"}
