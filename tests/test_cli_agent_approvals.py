"""CLI tests for `agnes agent approvals list|set|add|remove` — unattended
tool approvals (§B, docs/superpowers/specs/2026-09-23-autonomous-coding-
agents-design.md). Same HTTP-mocking shape as ``tests/test_cli_agent.py``.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from cli.main import app

runner = CliRunner()

_AGENTS = {"data": [{"id": "ag_1", "slug": "fixer", "name": "Fixer"}], "has_more": False, "next_cursor": None}
_URL = "/api/v1/agents/ag_1/tool-approvals"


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


def _body(approvals, available=None):
    return {"approvals": approvals, "available": available or []}


def _get_router(approvals, available=None):
    def _get(path, **kwargs):
        if path == "/api/v1/agents":
            return _resp(200, _AGENTS)
        assert path == _URL
        return _resp(200, _body(approvals, available))

    return _get


def test_list_shows_the_approved_keys():
    with patch("cli.commands.agent.api_get", side_effect=_get_router(["tool:t1"])):
        result = runner.invoke(app, ["agent", "approvals", "list", "fixer"])
    assert result.exit_code == 0, result.output
    assert "tool:t1" in result.output


def test_list_available_marks_what_is_approved_and_warns_about_allow_mutating():
    available = [
        {"key": "tool:t1", "label": "create_pr", "source": "github", "mutating": True, "kind": "passthrough"},
        {"key": "agnes:report_issue", "label": "report_issue", "source": "agnes", "mutating": True, "kind": "agnes"},
    ]
    with patch("cli.commands.agent.api_get", side_effect=_get_router(["tool:t1"], available)):
        result = runner.invoke(app, ["agent", "approvals", "list", "fixer", "--available"])
    assert result.exit_code == 0, result.output
    assert "[x] tool:t1" in result.output
    assert "[ ] agnes:report_issue" in result.output
    assert "allow_mutating" in result.output


def test_list_json_is_the_server_body():
    with patch("cli.commands.agent.api_get", side_effect=_get_router(["agnes:report_issue"])):
        result = runner.invoke(app, ["agent", "approvals", "list", "fixer", "--json"])
    assert json.loads(result.output) == _body(["agnes:report_issue"])


def test_set_replaces_the_set():
    with (
        patch("cli.commands.agent.api_get", side_effect=_get_router([])),
        patch("cli.commands.agent.api_put", return_value=_resp(200, _body(["tool:a", "tool:b"]))) as put,
    ):
        result = runner.invoke(app, ["agent", "approvals", "set", "fixer", "tool:a", "tool:b"])
    assert result.exit_code == 0, result.output
    assert put.call_args.args[0] == _URL
    assert put.call_args.kwargs["json"] == {"approvals": ["tool:a", "tool:b"]}


def test_set_with_no_keys_clears():
    with (
        patch("cli.commands.agent.api_get", side_effect=_get_router(["tool:a"])),
        patch("cli.commands.agent.api_put", return_value=_resp(200, _body([]))) as put,
    ):
        result = runner.invoke(app, ["agent", "approvals", "set", "fixer"])
    assert result.exit_code == 0, result.output
    assert put.call_args.kwargs["json"] == {"approvals": []}


def test_add_appends_to_what_the_server_holds():
    with (
        patch("cli.commands.agent.api_get", side_effect=_get_router(["tool:a"])),
        patch("cli.commands.agent.api_put", return_value=_resp(200, _body(["tool:a", "tool:b"]))) as put,
    ):
        result = runner.invoke(app, ["agent", "approvals", "add", "fixer", "tool:b", "tool:a"])
    assert result.exit_code == 0, result.output
    assert put.call_args.kwargs["json"] == {"approvals": ["tool:a", "tool:b"]}


def test_remove_drops_the_keys():
    with (
        patch("cli.commands.agent.api_get", side_effect=_get_router(["tool:a", "tool:b"])),
        patch("cli.commands.agent.api_put", return_value=_resp(200, _body(["tool:b"]))) as put,
    ):
        result = runner.invoke(app, ["agent", "approvals", "remove", "fixer", "tool:a"])
    assert result.exit_code == 0, result.output
    assert put.call_args.kwargs["json"] == {"approvals": ["tool:b"]}


def test_remove_of_an_unapproved_key_fails_with_a_hint():
    with (
        patch("cli.commands.agent.api_get", side_effect=_get_router(["tool:a"])),
        patch("cli.commands.agent.api_put") as put,
    ):
        result = runner.invoke(app, ["agent", "approvals", "remove", "fixer", "tool:zzz"])
    assert result.exit_code == 1
    assert "agnes agent approvals list fixer" in result.output
    put.assert_not_called()


def test_a_server_refusal_is_rendered():
    refusal = {"detail": {"code": "invalid_grant_key", "message": "'x': not a grant key"}}
    with (
        patch("cli.commands.agent.api_get", side_effect=_get_router([])),
        patch("cli.commands.agent.api_put", return_value=_resp(400, refusal)),
    ):
        result = runner.invoke(app, ["agent", "approvals", "set", "fixer", "x"])
    assert result.exit_code == 1
    assert "invalid_grant_key" in result.output
