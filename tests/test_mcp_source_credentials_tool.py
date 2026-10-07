from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

pytest.importorskip("mcp", reason="mcp package not installed")

from mcp.server.mcpserver import MCPServer

from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES, register_foundation_tools

_BODY = [
    {
        "connection": "bigquery",
        "connected": False,
        "status": "not_connected",
        "display_key": None,
        "updated_at": None,
        "required": True,
    }
]


def _tool():
    mcp = MCPServer("test")
    register_foundation_tools(mcp, base_url="http://internal", headers_fn=lambda: {"Authorization": "Bearer tok"})
    return mcp._tool_manager.get_tool("source_credentials_status")


def test_tool_is_a_read_only_foundation_tool():
    assert "source_credentials_status" in FOUNDATION_TOOL_NAMES
    tool = _tool()
    assert tool.annotations is not None and tool.annotations.read_only_hint is True


def test_tool_returns_the_status_json():
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = _BODY
    get = AsyncMock(return_value=resp)
    with patch("httpx.AsyncClient") as MC:
        MC.return_value.__aenter__.return_value.get = get
        out = asyncio.run(_tool().fn())
    assert out == {"sources": _BODY}
    assert get.call_args.args[0] == "http://internal/api/source-credentials"
    assert get.call_args.kwargs["headers"] == {"Authorization": "Bearer tok"}
