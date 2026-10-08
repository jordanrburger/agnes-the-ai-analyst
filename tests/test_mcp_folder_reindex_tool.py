from __future__ import annotations

import asyncio
import json
from unittest.mock import patch

import httpx
import pytest

pytest.importorskip("mcp", reason="mcp package not installed")

from mcp.server.mcpserver import MCPServer

from app.api.mcp.foundation_tools import register_foundation_tools

LARGE = {"error": "folder_is_large", "path": "Projects", "files_in_folder": 12_000, "size_level": "notice"}


def _call(arguments: dict, answer: httpx.Response) -> tuple[list[dict], object]:
    sent: list[dict] = []
    real_client = httpx.AsyncClient

    def _client_factory(*args, **kwargs):
        def _handler(request: httpx.Request) -> httpx.Response:
            sent.append(json.loads(request.content))
            return answer

        kwargs["transport"] = httpx.MockTransport(_handler)
        return real_client(*args, **kwargs)

    mcp = MCPServer("t")
    register_foundation_tools(mcp, base_url="http://internal", headers_fn=lambda: {})
    with patch("app.api.mcp.foundation_tools.httpx.AsyncClient", _client_factory):
        result = asyncio.run(mcp.call_tool("collection_folder_reindex", arguments))
    return sent, result


def test_a_large_folder_comes_back_as_a_question_for_the_user_not_an_error():
    sent, result = _call({"collection_id": "col_1", "path": "Projects"}, httpx.Response(409, json=LARGE))

    assert sent == [{"path": "Projects", "confirm_large": False}]
    assert "folder_is_large" in repr(result) and "12000" in repr(result)


def test_the_agent_confirms_a_large_folder_on_the_second_call():
    queued = {"job_id": "job_1", "state": "queued", "files_in_folder": 12_000, "size_level": "notice"}
    sent, result = _call(
        {"collection_id": "col_1", "path": "Projects", "confirm_large": True}, httpx.Response(202, json=queued)
    )

    assert sent == [{"path": "Projects", "confirm_large": True}]
    assert "job_1" in repr(result)


def test_there_is_one_folder_reindex_tool():
    mcp = MCPServer("t")
    register_foundation_tools(mcp, base_url="http://internal", headers_fn=lambda: {})
    names = {tool.name for tool in asyncio.run(mcp.list_tools())}
    assert {name for name in names if "folder_reindex" in name} == {"collection_folder_reindex"}
