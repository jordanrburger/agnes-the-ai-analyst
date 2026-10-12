from __future__ import annotations

import asyncio
import base64
from unittest.mock import patch

import httpx
import pytest

pytest.importorskip("mcp", reason="mcp package not installed")

from mcp.server.mcpserver import MCPServer

from app.api.mcp.foundation_tools import register_foundation_tools
from src.data_apps.files import MCP_UPLOAD_MAX_BYTES

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8


@pytest.fixture
def harness():
    sent: list[httpx.Request] = []
    responses: list[httpx.Response] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return responses.pop(0) if responses else httpx.Response(200, json={})

    real_client = httpx.AsyncClient

    def _factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(_handler)
        return real_client(*args, **kwargs)

    mcp = MCPServer("test")
    register_foundation_tools(mcp, base_url="http://internal", headers_fn=lambda: {"Authorization": "Bearer t"})
    tools = {
        name: mcp._tool_manager.get_tool(name).fn
        for name in ("data_app_files_list", "data_app_file_put", "data_app_file_delete")
    }
    with patch("app.api.mcp.foundation_tools.httpx.AsyncClient", side_effect=_factory):
        yield {"tools": tools, "sent": sent, "responses": responses}


def _run(coro):
    return asyncio.run(coro)


def test_put_decodes_base64_and_sends_the_raw_body_with_its_type(harness):
    harness["responses"].append(httpx.Response(200, json={"created": True}))
    result = _run(
        harness["tools"]["data_app_file_put"]("demo", "img/a.png", base64.b64encode(PNG).decode(), "image/png")
    )
    assert result == {"created": True}
    request = harness["sent"][0]
    assert request.method == "PUT"
    assert request.url.path == "/api/data-apps/demo/files/img/a.png"
    assert request.content == PNG
    assert request.headers["content-type"] == "image/png"
    assert request.headers["authorization"] == "Bearer t"


def test_put_keeps_hostile_segments_inside_the_files_route(harness):
    _run(harness["tools"]["data_app_file_put"]("demo", "../../x/..", base64.b64encode(PNG).decode()))
    raw = harness["sent"][0].url.raw_path.decode()
    assert raw == "/api/data-apps/demo/files/%2E%2E/%2E%2E/x/%2E%2E"


def test_put_refuses_bad_base64_and_oversize_before_any_request(harness):
    with pytest.raises(ValueError, match="base64"):
        _run(harness["tools"]["data_app_file_put"]("demo", "a.png", "###"))
    big = base64.b64encode(b"x" * (MCP_UPLOAD_MAX_BYTES + 1)).decode()
    with pytest.raises(ValueError, match="capped"):
        _run(harness["tools"]["data_app_file_put"]("demo", "a.png", big))
    assert harness["sent"] == []


def test_put_surfaces_the_server_detail(harness):
    harness["responses"].append(httpx.Response(415, json={"detail": {"error": "content_type_not_allowed"}}))
    with pytest.raises(httpx.HTTPStatusError, match="content_type_not_allowed"):
        _run(harness["tools"]["data_app_file_put"]("demo", "a.html", base64.b64encode(b"x").decode(), "text/html"))


def test_list_sends_prefix_and_limit(harness):
    harness["responses"].append(httpx.Response(200, json={"files": [], "count": 0, "total_bytes": 0}))
    _run(harness["tools"]["data_app_files_list"]("demo", prefix="img", limit=3))
    assert dict(harness["sent"][0].url.params) == {"prefix": "img", "limit": "3"}


def test_delete_returns_status(harness):
    harness["responses"].append(httpx.Response(204))
    assert _run(harness["tools"]["data_app_file_delete"]("demo", "img/a.png")) == {"status": "deleted"}
    assert harness["sent"][0].method == "DELETE"
    assert harness["sent"][0].url.path == "/api/data-apps/demo/files/img/a.png"
