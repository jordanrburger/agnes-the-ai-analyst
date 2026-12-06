from __future__ import annotations

import asyncio
import json
from unittest.mock import patch

import httpx
import pytest

pytest.importorskip("mcp", reason="mcp package not installed")

from mcp.server.mcpserver import MCPServer

from app.api.mcp.foundation_tools import register_foundation_tools

OPS = [{"op": "insert", "kind": "call", "call": "agnes.query", "slot": {"list": {"owner": None}}}]
HIDDEN = httpx.Response(404, json={"detail": {"error": "artifact_not_found"}})


def _preview(preview: httpx.Response) -> object:
    real_client = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        return preview if request.url.path.endswith("/edits/preview") else HIDDEN

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    mcp = MCPServer("test")
    register_foundation_tools(mcp, base_url="http://internal", headers_fn=lambda: {"Authorization": "Bearer t"})
    tool = mcp._tool_manager.get_tool("workflow_edit_preview")
    with patch("app.api.mcp.foundation_tools.httpx.AsyncClient", side_effect=factory):
        content = asyncio.run(tool.fn(artifact_id="wf-1", ops=OPS, base_version=2, working_copy=True))
    return json.loads(content[0].text) if isinstance(content, list) else content


def test_operations_of_the_wrong_shape_answer_a_refusal_the_agent_can_fix_not_a_tool_error():
    detail = [
        {
            "type": "extra_forbidden",
            "loc": ["body", "ops", 0, "insert", "call"],
            "msg": "Extra inputs are not permitted",
            "input": "agnes.query",
        }
    ]
    body = _preview(httpx.Response(422, json={"detail": detail}))
    assert body["refused"] is True and body["checked"] is False and body["valid"] is False
    assert body["errors"] == [
        {"code": "extra_forbidden", "path": "ops.0.insert.call", "message": "Extra inputs are not permitted"}
    ]


def test_a_missing_working_copy_and_an_unknown_version_are_refusals_too():
    missing = {"error": "working_copy_unavailable", "reason": "no_working_copy", "message": "No working copy came."}
    body = _preview(httpx.Response(409, json={"detail": missing}))
    assert body["refused"] is True and body["errors"][0]["code"] == "working_copy_unavailable"
    body = _preview(httpx.Response(404, json={"detail": {"error": "version_not_found"}}))
    assert body["errors"][0]["code"] == "version_not_found"


def test_access_and_server_failures_stay_tool_errors():
    with pytest.raises(Exception, match="artifact_not_found"):
        _preview(HIDDEN)
    with pytest.raises(Exception, match="500"):
        _preview(httpx.Response(500, json={"detail": "boom"}))
