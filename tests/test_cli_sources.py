from __future__ import annotations

import json

import httpx
import pytest

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()


def _resp(status: int, body=None) -> httpx.Response:
    req = httpx.Request("GET", "http://agnes.test/api/source-credentials")
    if body is None:
        return httpx.Response(status, request=req)
    return httpx.Response(status, json=body, request=req)


_NOT_CONNECTED = [
    {
        "connection": "bigquery",
        "connected": False,
        "status": "not_connected",
        "display_key": None,
        "updated_at": None,
        "required": True,
    }
]
_CONNECTED = [
    {
        "connection": "bigquery",
        "connected": True,
        "status": "active",
        "display_key": "analyst@example.com",
        "updated_at": "2026-09-30T10:00:00+00:00",
        "required": False,
    }
]


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setenv("AGNES_SERVER", "https://agnes.example.com")
    calls: list[tuple[str, str]] = []
    state = {"get": [_resp(200, _NOT_CONNECTED)], "delete": _resp(204)}

    def fake_get(path, **kw):
        calls.append(("GET", path))
        queue = state["get"]
        return queue.pop(0) if len(queue) > 1 else queue[0]

    def fake_delete(path, **kw):
        calls.append(("DELETE", path))
        return state["delete"]

    import cli.commands.sources as mod

    monkeypatch.setattr(mod, "api_get", fake_get)
    monkeypatch.setattr(mod, "api_delete", fake_delete)
    opened: list[str] = []
    monkeypatch.setattr(mod.webbrowser, "open", lambda url: opened.append(url) or True)
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)
    return {"calls": calls, "state": state, "opened": opened, "mod": mod}


def test_status_renders_not_connected_and_required(server):
    r = runner.invoke(app, ["sources", "status"])
    assert r.exit_code == 0, r.output
    assert "bigquery" in r.output
    assert "not connected" in r.output
    assert "required" in r.output
    assert "agnes sources connect bigquery" in r.output
    assert server["calls"] == [("GET", "/api/source-credentials")]


def test_status_renders_connected_account(server):
    server["state"]["get"] = [_resp(200, _CONNECTED)]
    r = runner.invoke(app, ["sources", "status"])
    assert r.exit_code == 0, r.output
    assert "connected" in r.output and "analyst@example.com" in r.output
    assert "not connected" not in r.output


def test_status_json_is_the_server_body(server):
    server["state"]["get"] = [_resp(200, _CONNECTED)]
    r = runner.invoke(app, ["sources", "status", "--json"])
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout) == _CONNECTED


def test_status_error_is_rendered_and_exits_nonzero(server):
    server["state"]["get"] = [
        _resp(501, {"detail": "requires Postgres", "error": "requires_postgres_backend", "feature": "x"})
    ]
    r = runner.invoke(app, ["sources", "status"])
    assert r.exit_code == 1
    assert "501" in r.output


def test_connect_non_interactive_prints_url_without_opening_browser(server, monkeypatch):
    monkeypatch.setattr(server["mod"], "_interactive", lambda: False)
    r = runner.invoke(app, ["sources", "connect", "bigquery"])
    assert r.exit_code == 0, r.output
    assert "https://agnes.example.com/api/source-credentials/bigquery/connect" in r.output
    assert server["opened"] == []


def test_connect_interactive_opens_browser_and_waits_for_connection(server, monkeypatch):
    monkeypatch.setattr(server["mod"], "_interactive", lambda: True)
    server["state"]["get"] = [_resp(200, _NOT_CONNECTED), _resp(200, _NOT_CONNECTED), _resp(200, _CONNECTED)]
    r = runner.invoke(app, ["sources", "connect", "bigquery"])
    assert r.exit_code == 0, r.output
    assert server["opened"] == ["https://agnes.example.com/api/source-credentials/bigquery/connect"]
    assert "https://agnes.example.com/api/source-credentials/bigquery/connect" in r.output
    assert "Connected bigquery as analyst@example.com" in r.output


def test_connect_unknown_connection_is_refused_locally(server):
    r = runner.invoke(app, ["sources", "connect", "snowflake"])
    assert r.exit_code != 0
    assert server["opened"] == []


def test_disconnect_calls_delete(server):
    r = runner.invoke(app, ["sources", "disconnect", "bigquery", "--yes"])
    assert r.exit_code == 0, r.output
    assert ("DELETE", "/api/source-credentials/bigquery") in server["calls"]
    assert "Disconnected bigquery" in r.output


def test_disconnect_error_exits_nonzero(server):
    server["state"]["delete"] = _resp(
        403, {"detail": {"reason": "principal_unresolvable", "connection": "bigquery", "hint": "h"}}
    )
    r = runner.invoke(app, ["sources", "disconnect", "bigquery", "--yes"])
    assert r.exit_code == 1
    assert "principal_unresolvable" in r.output
