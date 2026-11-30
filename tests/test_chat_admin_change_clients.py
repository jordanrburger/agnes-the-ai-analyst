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


def test_app_cleanup_resumes_from_its_approved_preview_and_asks_again_for_the_delete(monkeypatch):
    from mcp.server.mcpserver import MCPServer

    from app.api.mcp.foundation_tools import register_foundation_tools

    sent: list[tuple[str, str, dict]] = []
    approved = {
        "dry_run": True,
        "trash": True,
        "idle_days": 30,
        "candidates": [{"slug": "old-app"}],
        "deleted": [],
        "failed": [],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        sent.append((request.method, request.url.path, body))
        if request.url.path.startswith("/api/chat/admin-changes/"):
            return _json(200, approved, {HEADER: "p1"})
        return _json(202, {**HELD, "request_id": "d1" if not body.get("dry_run") else "p1"}, {HEADER: "p1"})

    monkeypatch.setattr(httpx, "AsyncHTTPTransport", lambda **kwargs: httpx.MockTransport(handler))
    monkeypatch.setattr(
        "app.api.mcp.foundation_tools._self_call_client",
        lambda: httpx.AsyncClient(transport=_AdminChangeHeldTransport(httpx.MockTransport(handler))),
    )
    mcp = MCPServer("test")
    register_foundation_tools(mcp, base_url="http://agnes", headers_fn=dict)

    def call(args: dict) -> dict:
        result = asyncio.run(mcp.call_tool("admin_data_apps_gc", args))
        return json.loads(result.content[0].text)

    first = call({"delete": True})
    assert first["state"] == "waiting_on_card" and first["request_id"] == "p1"
    assert [m for m, _, _ in sent] == ["POST"]
    sent.clear()
    second = call({"delete": True, "preview_request_id": "p1"})
    assert second["state"] == "waiting_on_card" and second["step"] == "delete"
    assert [(m, p) for m, p, _ in sent] == [("GET", "/api/chat/admin-changes/p1"), ("POST", "/api/admin/data-apps/gc")]
    assert sent[1][2]["slugs"] == ["old-app"] and sent[1][2]["dry_run"] is False
    assert sent[1][2]["trash"] is True and sent[1][2]["trash_days"] == 30 and "idle_days" not in sent[1][2]


def test_cli_cleanup_and_handover_stop_on_a_card_and_say_how_to_continue(monkeypatch):
    approved = {"dry_run": True, "trash": True, "idle_days": 30, "candidates": [{"slug": "old-app", "tables": 0}]}
    deleted: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/chat/admin-changes/p1":
            return _json(200, approved)
        body = json.loads(request.content)
        if request.url.path.endswith("/gc") and not body.get("dry_run"):
            deleted.append(body)
            return _json(200, {"deleted": ["old-app"], "failed": []})
        return _json(202, {**HELD, "request_id": "p1"})

    _route_cli_to(monkeypatch, handler)
    held = CliRunner().invoke(app, ["admin", "apps", "gc", "--delete"])
    assert held.exit_code == 2 and "--from-preview p1" in held.output
    resumed = CliRunner().invoke(app, ["admin", "apps", "gc", "--delete", "--from-preview", "p1", "--yes"])
    assert resumed.exit_code == 0, resumed.output
    assert deleted and deleted[0]["slugs"] == ["old-app"] and deleted[0]["trash_days"] == 30

    from cli.commands.admin_artifacts import reassign_artifacts, reassign_succeeded

    summary = reassign_artifacts("from-user", "to-user", None)
    assert summary["waiting_on_card"] == "p1" and not reassign_succeeded(summary, False)
