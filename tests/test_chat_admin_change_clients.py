from __future__ import annotations

import asyncio
import itertools
import json

import httpx

from app.api.mcp.foundation_tools import _AdminChangeWaitTransport
from app.chat.admin_changes import HEADER
from cli import admin_change_wait
from cli.client import api_post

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


def test_the_cli_names_the_wait_command_when_the_budget_runs_out(monkeypatch, capsys):
    _route_cli_to(monkeypatch, lambda request: _json(202, HELD))
    monkeypatch.setattr(admin_change_wait, "_clock", _fast_clock())
    assert api_post("/api/admin/memory-domains", json={}).status_code == 202
    assert "agnes chat admin-change wait r1" in capsys.readouterr().err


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


def test_the_tool_transport_returns_the_last_pending_answer_when_time_runs_out(monkeypatch):
    ticks = itertools.count(0, 100)
    monkeypatch.setattr("app.api.mcp.foundation_tools._clock", lambda: float(next(ticks)))
    transport = _AdminChangeWaitTransport(httpx.MockTransport(_held_then(201, pending_polls=99)))
    response = asyncio.run(_post(transport))
    assert response.status_code == 202
