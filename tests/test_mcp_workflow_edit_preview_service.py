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


def _preview(answer: httpx.Response) -> tuple[object, list[httpx.Request]]:
    sent: list[httpx.Request] = []
    real_client = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        if request.url.path.endswith("/edits/preview"):
            return answer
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


def test_a_service_workflow_refused_for_a_stack_credential_is_handed_to_the_page():
    refusal = {"detail": {"error": "not_eligible", "reason": "stack_surface_credential", "message": "m"}}
    content, sent = _preview(httpx.Response(403, json=refusal))
    body = _body(content)
    assert body["handed_to_page"] is True and body["checked"] is False and body["ops"] == 1
    assert "designer panel" in body["message"]
    assert json.loads(sent[-1].content)["ops"] == OPS


def test_any_other_refusal_stays_an_error_and_a_check_passes_through():
    other = {"detail": {"error": "not_eligible", "message": "only an admin operates an instance workflow"}}
    with pytest.raises(Exception, match="only an admin"):
        _preview(httpx.Response(403, json=other))
    checked = {"base_version": 1, "valid": True, "errors": [], "ops": [{"index": 0, "applied": True}]}
    assert _body(_preview(httpx.Response(200, json=checked))[0])["valid"] is True
