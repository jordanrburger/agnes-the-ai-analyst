from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

pytest.importorskip("mcp", reason="mcp package not installed")

from mcp.server.mcpserver import MCPServer

from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES, register_foundation_tools


def _resp(data, status: int = 200) -> MagicMock:
    r = MagicMock()
    r.status_code = status
    r.json.return_value = data
    r.raise_for_status = MagicMock()
    return r


@pytest.fixture
def tools():
    mcp = MCPServer("test")
    register_foundation_tools(mcp, base_url="http://internal", headers_fn=lambda: {"Authorization": "Bearer tok"})
    manager = mcp._tool_manager
    return {name: manager.get_tool(name).fn for name in ("notifications_list", "notification_mark_read", "notification_mark_unread")}


def test_both_tools_are_foundation_tools():
    assert {"notifications_list", "notification_mark_read", "notification_mark_unread"} <= set(FOUNDATION_TOOL_NAMES)


def test_list_forwards_the_callers_token_and_filters(tools):
    get = AsyncMock(return_value=_resp({"items": [], "next_cursor": None}))
    with patch("httpx.AsyncClient") as client:
        client.return_value.__aenter__.return_value.get = get
        out = asyncio.run(tools["notifications_list"](unread=True, limit=500))
    assert out == {"items": [], "next_cursor": None}
    assert get.call_args.args[0] == "http://internal/api/notifications"
    assert get.call_args.kwargs["params"] == {"limit": 200, "unread": "true"}
    assert get.call_args.kwargs["headers"] == {"Authorization": "Bearer tok"}


def test_mark_read_one_and_all(tools):
    post = AsyncMock(side_effect=[_resp({"id": "n/1", "read": True}), _resp({"marked": 2})])
    with patch("httpx.AsyncClient") as client:
        client.return_value.__aenter__.return_value.post = post
        asyncio.run(tools["notification_mark_read"](notification_id="n/1"))
        asyncio.run(tools["notification_mark_read"](all=True))
    urls = [c.args[0] for c in post.call_args_list]
    assert urls == ["http://internal/api/notifications/n%2F1/read", "http://internal/api/notifications/read-all"]


def test_mark_unread_posts_to_the_unread_path(tools):
    post = AsyncMock(return_value=_resp({"id": "n/1", "read": False}))
    with patch("httpx.AsyncClient") as client:
        client.return_value.__aenter__.return_value.post = post
        out = asyncio.run(tools["notification_mark_unread"](notification_id="n/1"))
    assert out == {"id": "n/1", "read": False}
    assert post.call_args.args[0] == "http://internal/api/notifications/n%2F1/unread"


def test_mark_read_needs_exactly_one_target(tools):
    with pytest.raises(ValueError):
        asyncio.run(tools["notification_mark_read"]())
    with pytest.raises(ValueError):
        asyncio.run(tools["notification_mark_read"](notification_id="n1", all=True))


def test_a_refused_caller_gets_an_error_not_data(tools):
    import httpx

    refused = httpx.Response(
        403,
        json={"detail": "This endpoint requires an interactive session or a qualifying user PAT"},
        request=httpx.Request("GET", "http://internal/api/notifications"),
    )
    with patch("httpx.AsyncClient") as client:
        client.return_value.__aenter__.return_value.get = AsyncMock(return_value=refused)
        client.return_value.__aenter__.return_value.post = AsyncMock(return_value=refused)
        with pytest.raises(httpx.HTTPStatusError):
            asyncio.run(tools["notifications_list"]())
        with pytest.raises(httpx.HTTPStatusError):
            asyncio.run(tools["notification_mark_read"](all=True))


def test_list_forwards_the_cursor(tools):
    get = AsyncMock(return_value=_resp({"items": [], "next_cursor": None}))
    with patch("httpx.AsyncClient") as client:
        client.return_value.__aenter__.return_value.get = get
        asyncio.run(tools["notifications_list"](before="CUR1"))
    assert get.call_args.kwargs["params"] == {"limit": 50, "before": "CUR1"}


def test_list_forwards_the_section(tools):
    get = AsyncMock(return_value=_resp({"items": [], "next_cursor": None}))
    with patch("httpx.AsyncClient") as client:
        client.return_value.__aenter__.return_value.get = get
        asyncio.run(tools["notifications_list"](section="needs_you"))
    assert get.call_args.kwargs["params"] == {"limit": 50, "section": "needs_you"}


def test_mark_read_all_forwards_the_section(tools):
    post = AsyncMock(return_value=_resp({"marked": 1}))
    with patch("httpx.AsyncClient") as client:
        client.return_value.__aenter__.return_value.post = post
        asyncio.run(tools["notification_mark_read"](all=True, section="updates"))
    assert post.call_args.kwargs["params"] == {"section": "updates"}


def test_a_section_needs_all(tools):
    with pytest.raises(ValueError):
        asyncio.run(tools["notification_mark_read"](notification_id="n1", section="updates"))
