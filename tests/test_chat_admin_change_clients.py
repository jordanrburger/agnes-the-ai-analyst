from __future__ import annotations

import asyncio
import itertools
import json

import httpx
import pytest
from typer.testing import CliRunner

from app.api.mcp.foundation_tools import _AdminChangeHeldTransport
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


def test_the_cli_returns_a_held_change_at_once_and_says_how_to_wait(monkeypatch):
    calls: list[str] = []

    def handler(request):
        calls.append(request.method)
        return _json(202, HELD)

    _route_cli_to(monkeypatch, handler)
    with pytest.raises(AgnesTransportError) as raised:
        api_post("/api/admin/memory-domains", json={})
    assert "agnes chat admin-change wait r1" in raised.value.user_message
    assert raised.value.exit_code == 2
    assert calls == ["POST"]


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


def test_the_tool_transport_answers_a_held_change_at_once_and_never_as_a_success():
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        return _json(202, HELD, {HEADER: "r1"})

    response = asyncio.run(_post(_AdminChangeHeldTransport(httpx.MockTransport(handler))))
    assert calls == ["POST"]
    assert response.status_code == 409
    detail = json.loads(response.content)["detail"]
    assert detail["code"] == "admin_change_waiting_on_card" and "admin_change_wait" in detail["message"]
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
    assert all(isinstance(t, foundation_tools._AdminChangeHeldTransport) for t in transports)


def test_the_next_message_says_what_happened_to_cards_the_agent_waited_on(monkeypatch):
    from datetime import UTC, datetime, timedelta

    from app.chat import admin_change_outcomes

    now = datetime.now(UTC)

    def row(change_id: str, state: str, policy: str = "ask", **extra) -> dict:
        return {
            "id": change_id,
            "state": state,
            "policy": policy,
            "method": "POST",
            "route_template": "/api/jobs",
            "preview": {"summary": f"Run job {change_id}"},
            "created_at": now - timedelta(minutes=10),
            "decided_at": now - timedelta(minutes=5),
            "finished_at": now - timedelta(minutes=5),
            "expires_at": now + timedelta(minutes=5),
            "result_status": 202 if state == "executed" else None,
            **extra,
        }

    rows = [
        row("ran", "executed"),
        row("no", "declined"),
        row("waiting", "pending"),
        row("allowed", "executed", policy="allow"),
        row("old", "declined", finished_at=now - timedelta(days=3), decided_at=now - timedelta(days=3)),
    ]

    class Repo:
        def list_for_session(self, session_id, user_id):
            assert (session_id, user_id) == ("s1", "u1")
            return rows

    monkeypatch.setattr("src.repositories.chat_admin_changes_repo", lambda: Repo())
    told, note = admin_change_outcomes.outcomes_turn("s1", "u1", {})
    assert told == {"ran": "executed", "no": "declined"}
    assert "Run job ran" in note and "server answered 202" in note and "Run job no" in note
    assert "waiting" not in told and "allowed" not in note and "old" not in told
    assert admin_change_outcomes.outcomes_turn("s1", "u1", told) == ({}, "")
