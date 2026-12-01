from __future__ import annotations

import asyncio
import json
from unittest.mock import patch

import httpx
import pytest

pytest.importorskip("mcp", reason="mcp package not installed")

from mcp.server.mcpserver import MCPServer

from app.api.mcp.foundation_tools import register_foundation_tools

OPS = [{"op": "set", "step": None, "field": "goal", "value": "Tell finance"}]
HIDDEN = httpx.Response(404, json={"detail": {"error": "artifact_not_found"}})


def _preview(preview: httpx.Response, propose: httpx.Response) -> tuple[object, list[httpx.Request]]:
    sent: list[httpx.Request] = []
    real_client = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        if request.url.path.endswith("/edits/preview"):
            return preview
        if request.url.path.endswith("/edits/propose"):
            return propose
        return httpx.Response(404, json={"detail": "not found"})

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    mcp = MCPServer("test")
    register_foundation_tools(mcp, base_url="http://internal", headers_fn=lambda: {"Authorization": "Bearer t"})
    tool = mcp._tool_manager.get_tool("workflow_edit_preview")
    with patch("app.api.mcp.foundation_tools.httpx.AsyncClient", side_effect=factory):
        content = asyncio.run(tool.fn(artifact_id="wf-service", ops=OPS, yaml="workflow: w\n"))
    return content, sent


def _body(content: object) -> dict:
    return json.loads(content[0].text) if isinstance(content, list) else content


def test_a_refused_preview_is_handed_to_the_page_only_when_the_server_confirms_the_designer():
    handed = {"handed_to_page": True, "checked": False, "ops": 1, "message": "m"}
    content, sent = _preview(HIDDEN, httpx.Response(200, json=handed))
    assert _body(content) == handed
    assert json.loads(sent[-1].content) == {"ops": OPS}
    with pytest.raises(Exception, match="artifact_not_found"):
        _preview(HIDDEN, HIDDEN)


def test_a_checked_preview_never_asks_for_a_hand_off():
    checked = {"base_version": 1, "valid": True, "errors": [], "ops": [{"index": 0, "applied": True}]}
    content, sent = _preview(httpx.Response(200, json=checked), HIDDEN)
    assert _body(content)["valid"] is True
    assert [r.url.path.rsplit("/", 1)[-1] for r in sent if "/edits/" in r.url.path] == ["preview"]


def test_a_preview_on_the_turns_working_copy_sends_only_the_operations_and_answers_without_the_copy():
    checked = {"valid": True, "errors": [], "definition": {"workflow": "w"}, "yaml": "workflow: w\n", "ops": []}
    sent: list[httpx.Request] = []
    real_client = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(
            lambda request: sent.append(request) or httpx.Response(200, json=checked)
        )
        return real_client(*args, **kwargs)

    mcp = MCPServer("test")
    register_foundation_tools(mcp, base_url="http://internal", headers_fn=lambda: {"Authorization": "Bearer t"})
    tool = mcp._tool_manager.get_tool("workflow_edit_preview")
    with patch("app.api.mcp.foundation_tools.httpx.AsyncClient", side_effect=factory):
        content = asyncio.run(tool.fn(artifact_id="wf-1", ops=OPS, base_version=3, working_copy=True))
    assert json.loads(sent[-1].content) == {"ops": OPS, "base_version": 3, "working_copy": True}
    assert _body(content) == {"valid": True, "errors": [], "ops": []}
