from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()
TWO_HOURS_AGO = (datetime.now(UTC) - timedelta(hours=2, minutes=1)).isoformat()


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()
    from rich.console import Console

    monkeypatch.setattr("cli.commands.admin_mcp._console", Console(width=250))
    yield tmp_path


def _resp(status_code=200, json_data=None):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data if json_data is not None else {}
    return r


FAILED_CHECK = {
    "available": True,
    "checked_at": TWO_HOURS_AGO,
    "outcome": "unreachable",
    "ok_at": None,
    "error": {
        "at": TWO_HOURS_AGO,
        "phase": "connect",
        "class": "ConnectError",
        "http_status": None,
        "message": "All connection attempts failed",
    },
}

ROWS = [
    {
        "id": "src_dead",
        "name": "adp_tunnel",
        "transport": "http",
        "url": "https://tunnel.example/mcp",
        "enabled": True,
        "last_check": FAILED_CHECK,
        "created_by": {"kind": "user", "id": "u1", "display": "admin@example.com", "label": None, "funded_by": None},
    },
    {
        "id": "src_bought",
        "name": "purchased",
        "transport": "http",
        "url": "https://api.example/mcp",
        "enabled": False,
        "last_check": {"available": True, "checked_at": None, "outcome": None, "ok_at": None, "error": None},
        "created_by": {
            "kind": "agent",
            "id": "a1",
            "display": "buyer",
            "label": None,
            "funded_by": {"id": "u2", "display": "funder@example.com"},
        },
    },
    {"id": "src_duck", "name": "legacy", "transport": "stdio", "command": "x", "last_check": {"available": False}},
]


def test_list_renders_enabled_last_check_and_creator():
    with patch("cli.commands.admin_mcp.api_get", return_value=_resp(200, ROWS)):
        result = runner.invoke(app, ["admin", "mcp", "source", "list"])
    assert result.exit_code == 0, result.output
    for header in ("ENABLED", "LAST CHECK", "CREATED BY"):
        assert header in result.output
    assert "unreachable 2h" in result.output
    assert "admin@example.com" in result.output
    assert "agent buyer (funded by funder@example.com)" in result.output
    assert "unavailable" in result.output
    assert "unknown" in result.output


def test_show_renders_the_last_check_block_and_creator():
    detail = {**ROWS[0], "created_at": "2026-10-01T08:00:00+00:00"}
    with (
        patch("cli.commands.admin_mcp.api_get", side_effect=[_resp(200, ROWS), _resp(200, detail)]),
    ):
        result = runner.invoke(app, ["admin", "mcp", "source", "show", "adp_tunnel"])
    assert result.exit_code == 0, result.output
    assert "created_by         admin@example.com" in result.output
    assert "last check         unreachable 2h ago" in result.output
    assert "last ok            never" in result.output
    assert "[connect] ConnectError - All connection attempts failed" in result.output


def test_test_renders_blocked_and_checked_results():
    blocked = {
        "ok": False,
        "tool_count": 0,
        "error": "url failed validation: x",
        "checked": False,
        "blocked_reason": "url_policy",
    }
    checked = {
        "ok": False,
        "tool_count": 0,
        "error": "ConnectError: refused",
        "checked": True,
        "last_check": FAILED_CHECK,
    }
    with (
        patch("cli.commands.admin_mcp.api_get", return_value=_resp(200, ROWS)),
        patch("cli.commands.admin_mcp.api_post", side_effect=[_resp(200, blocked), _resp(200, checked)]),
    ):
        first = runner.invoke(app, ["admin", "mcp", "source", "test", "adp_tunnel"])
        second = runner.invoke(app, ["admin", "mcp", "source", "test", "adp_tunnel"])
    assert "NOT CHECKED" in first.output
    assert "blocked_reason     url_policy" in first.output
    assert "last check" not in first.output
    assert "FAILED" in second.output
    assert "last check         unreachable 2h ago" in second.output


def test_json_passes_the_new_fields_through_unchanged():
    with patch("cli.commands.admin_mcp.api_get", return_value=_resp(200, ROWS)):
        result = runner.invoke(app, ["admin", "mcp", "source", "list", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == ROWS
