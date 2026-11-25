from __future__ import annotations

import asyncio
import itertools
import json

import httpx
import pytest
from typer.testing import CliRunner

from app.api.mcp.foundation_tools import _AdminChangeWaitTransport
from app.chat.admin_changes import HEADER
from cli import admin_change_wait
from cli.client import AgnesTransportError, api_post
from cli.main import app

HELD = {"status": "admin_change_pending", "request_id": "r1", "expires_at": "2026-11-19T14:05:00Z"}


def _json(status: int, body: dict, headers: dict | None = None) -> httpx.Response:
    return httpx.Response(status, json=body, headers=headers)


def _route_cli_to(monkeypatch, handler) -> None:
    monkeypatch.setattr(
        "cli.client.get_client",
        lambda timeout=30.0: httpx.Client(transport=httpx.MockTransport(handler), base_url="http://agnes"),
    )


def _fast_clock():
    ticks = itertools.count(0, 60)
    return lambda: float(next(ticks))


def test_the_cli_waits_and_returns_the_real_response(monkeypatch):
    replies = iter([_json(202, HELD), _json(201, {"id": "d1"})])
    _route_cli_to(monkeypatch, lambda request: next(replies))
    assert api_post("/api/admin/memory-domains", json={}).status_code == 201


def test_the_cli_refuses_to_report_a_still_pending_change_as_done(monkeypatch):
    _route_cli_to(monkeypatch, lambda request: _json(202, HELD))
    monkeypatch.setattr(admin_change_wait, "_clock", _fast_clock())
    with pytest.raises(AgnesTransportError) as raised:
        api_post("/api/admin/memory-domains", json={})
    assert "agnes chat admin-change wait r1" in raised.value.user_message
    assert raised.value.exit_code == 2


def test_the_wait_command_prints_the_origin_when_it_times_out(monkeypatch):
    _route_cli_to(monkeypatch, lambda request: _json(202, HELD))
    monkeypatch.setattr(admin_change_wait, "_clock", _fast_clock())
    result = CliRunner().invoke(app, ["chat", "admin-change", "wait", "r1"])
    assert result.exit_code == 2
    assert "agnes chat admin-change wait r1" in result.output and "source: server" in result.output


def test_an_ordinary_accepted_response_is_not_waited_for(monkeypatch):
    calls: list[str] = []

    def handler(request):
        calls.append(request.method)
        return _json(202, {"status": "queued"})

    _route_cli_to(monkeypatch, handler)
    assert api_post("/api/jobs", json={}).status_code == 202
    assert calls == ["POST"]


async def _post(transport) -> httpx.Response:
    async with httpx.AsyncClient(transport=transport) as client:
        return await client.post(
            "http://agnes/api/admin/memory-domains", json={}, headers={"Authorization": "Bearer t"}
        )


def _held_then(final_status: int, pending_polls: int = 1):
    polls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return _json(202, HELD, {HEADER: "r1"})
        assert request.headers["Authorization"] == "Bearer t"
        polls["n"] += 1
        if polls["n"] <= pending_polls:
            return _json(202, HELD, {HEADER: "r1"})
        return _json(final_status, {"id": "d1"}, {HEADER: "r1"})

    return handler


def test_the_tool_transport_waits_for_the_outcome():
    transport = _AdminChangeWaitTransport(httpx.MockTransport(_held_then(201)))
    response = asyncio.run(_post(transport))
    assert response.status_code == 201
    assert json.loads(response.content) == {"id": "d1"}


def test_the_tool_transport_never_returns_a_success_when_time_runs_out(monkeypatch):
    ticks = itertools.count(0, 100)
    monkeypatch.setattr("app.api.mcp.foundation_tools._clock", lambda: float(next(ticks)))
    transport = _AdminChangeWaitTransport(httpx.MockTransport(_held_then(201, pending_polls=99)))
    response = asyncio.run(_post(transport))
    assert response.status_code == 409
    detail = json.loads(response.content)["detail"]
    assert detail["code"] == "admin_change_still_pending" and "admin_change_wait" in detail["message"]
    assert "r1" in detail["message"]


def _wait_tool_result(monkeypatch, reply: httpx.Response) -> dict:
    from mcp.server.mcpserver import MCPServer

    from app.api.mcp.foundation_tools import register_foundation_tools

    monkeypatch.setattr(httpx, "AsyncHTTPTransport", lambda **kwargs: httpx.MockTransport(lambda request: reply))
    mcp = MCPServer("test")
    register_foundation_tools(mcp, base_url="http://agnes", headers_fn=dict)
    result = asyncio.run(mcp.call_tool("admin_change_wait", {"request_id": "r1"}))
    return json.loads(result.content[0].text)


@pytest.mark.parametrize(
    ("reply", "state"),
    [
        (_json(202, HELD), "pending"),
        (_json(201, {"id": "d1"}, {HEADER: "r1"}), "executed"),
        (_json(403, {"detail": {"code": "admin_admin_only"}}, {HEADER: "r1"}), "executed"),
        (_json(410, {"detail": {"code": "admin_change_result_gone"}}, {HEADER: "r1"}), "executed"),
        (_json(403, {"detail": {"code": "admin_change_declined"}}, {HEADER: "r1"}), "declined"),
        (_json(410, {"detail": {"code": "admin_change_expired"}}, {HEADER: "r1"}), "expired"),
        (_json(502, {"detail": {"code": "admin_change_failed"}}, {HEADER: "r1"}), "failed"),
        (_json(404, {"detail": "Not Found"}), "error"),
    ],
)
def test_the_wait_tool_classifies_by_the_change_not_the_status(monkeypatch, reply, state):
    result = _wait_tool_result(monkeypatch, reply)
    assert result["state"] == state and result["source"] == "server"


def test_the_self_call_client_waits_through_an_environment_proxy(monkeypatch):
    from app.api.mcp import foundation_tools

    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:3128")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:3128")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    client = foundation_tools._self_call_client()
    transports = [client._transport, *(t for t in client._mounts.values() if t is not None)]
    assert len(transports) > 1
    assert all(isinstance(t, foundation_tools._AdminChangeWaitTransport) for t in transports)
