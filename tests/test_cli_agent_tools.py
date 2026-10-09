from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()
    yield tmp_path


def _resp(status_code=200, json_data=None):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data if json_data is not None else {}
    r.text = json.dumps(json_data or {})
    return r


def _body(**overrides):
    body = {
        "engine": "kai",
        "surface": "interactive",
        "checked_at": "2026-10-09T10:00:00+00:00",
        "check": "ok",
        "code": None,
        "message": None,
        "evaluated_user_id": None,
        "tools": [
            {
                "tool_id": "t1",
                "name": "search_docs",
                "source_id": "s1",
                "source_name": "Docs",
                "mutating": False,
                "status": "available",
                "code": None,
                "message": None,
                "remedy": None,
                "asks_approval": False,
            },
            {
                "tool_id": "t2",
                "name": "create_run",
                "source_id": "s2",
                "source_name": "Runner",
                "mutating": False,
                "status": "limited",
                "code": "credential_missing",
                "message": "You are not signed in to Runner.",
                "remedy": "Connect Runner from your Connections page.",
                "asks_approval": False,
            },
        ],
        "sources": [],
        "hidden_unavailable": 2,
        "summary": {"available": 1, "limited": 1, "unavailable": 0},
    }
    body.update(overrides)
    return body


def test_tools_lists_status_reason_remedy_and_the_hidden_count():
    with patch("cli.commands.agent.api_get", return_value=_resp(200, _body())) as m:
        result = runner.invoke(app, ["agent", "tools", "support-bot"])
    assert result.exit_code == 0, result.output
    assert m.call_args.args[0] == "/api/v1/agents/support-bot/tools"
    assert m.call_args.kwargs["params"] == {"surface": "interactive"}
    assert "search_docs" in result.output and "credential_missing" in result.output
    assert "Connect Runner from your Connections page." in result.output
    assert "2 more tool(s) are unavailable" in result.output


def test_tools_json_passes_the_body_through():
    with patch("cli.commands.agent.api_get", return_value=_resp(200, _body())):
        result = runner.invoke(app, ["agent", "tools", "support-bot", "--json", "--surface", "api"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["summary"]["limited"] == 1


def test_a_failed_check_is_an_error_not_an_empty_list():
    failed = _body(check="failed", code="check_failed", message="The tools could not be checked right now.", tools=[])
    with patch("cli.commands.agent.api_get", return_value=_resp(200, failed)):
        result = runner.invoke(app, ["agent", "tools", "support-bot"])
    assert result.exit_code == 1
    assert "Could not check" in result.output
    assert "No passthrough tools" not in result.output


def test_an_engine_that_is_not_checked_says_not_checked():
    unchecked = _body(check="not_supported", code="not_supported", message="Tool check is not available.", tools=[])
    with patch("cli.commands.agent.api_get", return_value=_resp(200, unchecked)):
        result = runner.invoke(app, ["agent", "tools", "support-bot"])
    assert result.exit_code == 0
    assert "Not checked" in result.output
    assert "No passthrough tools" not in result.output


def test_a_bad_surface_is_a_usage_error():
    result = runner.invoke(app, ["agent", "tools", "support-bot", "--surface", "paper"])
    assert result.exit_code == 2


def test_the_admin_command_names_the_person_and_asks_the_admin_route():
    body = _body(evaluated_user_id="u9")
    with patch("cli.commands.admin_mcp.api_get", return_value=_resp(200, body)) as m:
        result = runner.invoke(app, ["admin", "mcp", "effective-tools", "agent-1", "--user", "pat@example.com"])
    assert result.exit_code == 0, result.output
    assert m.call_args.args[0] == "/api/admin/agents/agent-1/tools"
    assert m.call_args.kwargs["params"] == {"user": "pat@example.com", "surface": "interactive"}
    assert "Tools for u9" in result.output
