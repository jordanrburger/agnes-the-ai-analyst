"""CLI tests for `agnes agent trigger list|create|delete|rotate|deliveries`.

Mocks the HTTP layer (``cli.commands.agent_trigger.api_*``) like
``tests/test_cli_agent.py`` does for the schedule sub-commands.
"""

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
    r.text = ""
    return r


_ROW = {
    "id": "trg_1",
    "name": "tickets",
    "verifier": "agnes",
    "enabled": True,
    "event_filter": [],
    "rate_limit_per_hour": 60,
    "fire_url": "https://agnes.example.com/api/v1/triggers/trg_1/fire",
    "last_fired_at": None,
    "last_status": None,
}
_LIST = _resp(200, {"data": [_ROW], "has_more": False, "next_cursor": None})


def test_list_text_and_json():
    with patch("cli.commands.agent_trigger.api_get", return_value=_LIST) as m:
        result = runner.invoke(app, ["agent", "trigger", "list", "coder"])
    assert result.exit_code == 0, result.output
    assert m.call_args.args[0] == "/api/v1/agents/coder/triggers"
    assert "trg_1" in result.output and "fire_url" in result.output

    with patch("cli.commands.agent_trigger.api_get", return_value=_LIST):
        result = runner.invoke(app, ["agent", "trigger", "list", "coder", "--json"])
    assert json.loads(result.output)[0]["id"] == "trg_1"


def test_list_empty_hints_create():
    with patch("cli.commands.agent_trigger.api_get", return_value=_resp(200, {"data": []})):
        result = runner.invoke(app, ["agent", "trigger", "list", "coder"])
    assert "agnes agent trigger create" in result.output


def test_create_sends_payload_and_prints_the_secret_once():
    created = _resp(201, {**_ROW, "secret": "ab" * 32})
    with patch("cli.commands.agent_trigger.api_post", return_value=created) as m:
        result = runner.invoke(
            app,
            [
                "agent",
                "trigger",
                "create",
                "coder",
                "--name",
                "tickets",
                "--prompt-template",
                "Fix {{ payload.id }}",
                "--event",
                "Issue.create",
                "--rate-limit",
                "5",
            ],
        )
    assert result.exit_code == 0, result.output
    assert m.call_args.args[0] == "/api/v1/agents/coder/triggers"
    assert m.call_args.kwargs["json"] == {
        "name": "tickets",
        "verifier": "agnes",
        "prompt_template": "Fix {{ payload.id }}",
        "enabled": True,
        "event_filter": ["Issue.create"],
        "rate_limit_per_hour": 5,
    }
    assert "ab" * 32 in result.output


def test_create_reads_a_supplied_secret_from_stdin_never_argv():
    created = _resp(201, {**_ROW, "verifier": "linear", "secret": "lin_secret_from_provider"})
    with patch("cli.commands.agent_trigger.api_post", return_value=created) as m:
        result = runner.invoke(
            app,
            [
                "agent",
                "trigger",
                "create",
                "coder",
                "--name",
                "tickets",
                "--verifier",
                "linear",
                "--prompt-template",
                "x",
                "--secret-stdin",
            ],
            input="lin_secret_from_provider\n",
        )
    assert result.exit_code == 0, result.output
    assert m.call_args.kwargs["json"]["secret"] == "lin_secret_from_provider"


def test_create_requires_exactly_one_template_source():
    result = runner.invoke(app, ["agent", "trigger", "create", "coder", "--name", "t"])
    assert result.exit_code == 1


def test_delete_resolves_the_name():
    with (
        patch("cli.commands.agent_trigger.api_get", return_value=_LIST),
        patch("cli.commands.agent_trigger.api_delete", return_value=_resp(204)) as d,
    ):
        result = runner.invoke(app, ["agent", "trigger", "delete", "coder", "tickets", "--yes"])
    assert result.exit_code == 0, result.output
    assert d.call_args.args[0] == "/api/v1/agents/coder/triggers/trg_1"


def test_rotate_prints_the_new_secret():
    with (
        patch("cli.commands.agent_trigger.api_get", return_value=_LIST),
        patch("cli.commands.agent_trigger.api_post", return_value=_resp(200, {**_ROW, "secret": "cd" * 32})) as p,
    ):
        result = runner.invoke(app, ["agent", "trigger", "rotate", "coder", "trg_1"])
    assert result.exit_code == 0, result.output
    assert p.call_args.args[0] == "/api/v1/agents/coder/triggers/trg_1/rotate-secret"
    assert "cd" * 32 in result.output


def test_deliveries_lists_rows():
    deliveries = _resp(
        200,
        {
            "data": [
                {
                    "delivery_id": "d-1",
                    "received_at": "2026-09-23T10:00:00+00:00",
                    "status": "accepted",
                    "run_id": "run_1",
                }
            ]
        },
    )
    with patch("cli.commands.agent_trigger.api_get", side_effect=[_LIST, deliveries]) as g:
        result = runner.invoke(app, ["agent", "trigger", "deliveries", "coder", "tickets", "--limit", "10"])
    assert result.exit_code == 0, result.output
    assert g.call_args.args[0] == "/api/v1/agents/coder/triggers/trg_1/deliveries"
    assert g.call_args.kwargs["params"] == {"limit": 10}
    assert "run_1" in result.output


def test_unknown_trigger_hints_list():
    with patch("cli.commands.agent_trigger.api_get", return_value=_LIST):
        result = runner.invoke(app, ["agent", "trigger", "delete", "coder", "nope", "--yes"])
    assert result.exit_code == 1
    assert "agnes agent trigger list coder" in result.output


_CONDITIONS = [
    {"path": "data.labels[].name", "op": "contains", "value": "bot"},
    {"path": "updatedFrom.labelIds", "op": "exists"},
]


def test_create_sends_each_when_as_a_string():
    created = _resp(201, {**_ROW, "payload_filter": _CONDITIONS, "secret": "ab" * 32})
    with patch("cli.commands.agent_trigger.api_post", return_value=created) as m:
        result = runner.invoke(
            app,
            [
                "agent",
                "trigger",
                "create",
                "coder",
                "--name",
                "tickets",
                "--prompt-template",
                "x",
                "--when",
                "data.labels[].name contains bot",
                "--when",
                "updatedFrom.labelIds exists",
            ],
        )
    assert result.exit_code == 0, result.output
    assert m.call_args.kwargs["json"]["payload_filter"] == [
        "data.labels[].name contains bot",
        "updatedFrom.labelIds exists",
    ]
    assert 'data.labels[].name contains "bot"' in result.output
    assert "updatedFrom.labelIds exists" in result.output


def test_create_without_when_sends_no_payload_filter():
    created = _resp(201, {**_ROW, "secret": "ab" * 32})
    with patch("cli.commands.agent_trigger.api_post", return_value=created) as m:
        result = runner.invoke(app, ["agent", "trigger", "create", "coder", "--name", "t", "--prompt-template", "x"])
    assert result.exit_code == 0, result.output
    assert "payload_filter" not in m.call_args.kwargs["json"]
    assert "(no payload condition)" in result.output


def test_update_sends_when_strings():
    with (
        patch("cli.commands.agent_trigger.api_get", return_value=_LIST),
        patch(
            "cli.commands.agent_trigger.api_patch", return_value=_resp(200, {**_ROW, "payload_filter": _CONDITIONS})
        ) as p,
    ):
        result = runner.invoke(app, ["agent", "trigger", "update", "coder", "tickets", "--when", "action eq update"])
    assert result.exit_code == 0, result.output
    assert p.call_args.args[0] == "/api/v1/agents/coder/triggers/trg_1"
    assert p.call_args.kwargs["json"] == {"payload_filter": ["action eq update"]}


def test_update_clear_when_sends_an_empty_list():
    with (
        patch("cli.commands.agent_trigger.api_get", return_value=_LIST),
        patch("cli.commands.agent_trigger.api_patch", return_value=_resp(200, _ROW)) as p,
    ):
        result = runner.invoke(app, ["agent", "trigger", "update", "coder", "tickets", "--clear-when"])
    assert result.exit_code == 0, result.output
    assert p.call_args.kwargs["json"] == {"payload_filter": []}


def test_update_needs_a_change_and_refuses_both():
    assert runner.invoke(app, ["agent", "trigger", "update", "coder", "tickets"]).exit_code == 1
    both = runner.invoke(app, ["agent", "trigger", "update", "coder", "tickets", "--when", "a exists", "--clear-when"])
    assert both.exit_code == 1


def test_update_surfaces_a_server_refusal():
    bad = _resp(422, {"error": "invalid_payload_filter", "message": "bad op"})
    with (
        patch("cli.commands.agent_trigger.api_get", return_value=_LIST),
        patch("cli.commands.agent_trigger.api_patch", return_value=bad),
    ):
        result = runner.invoke(app, ["agent", "trigger", "update", "coder", "tickets", "--when", "a nope"])
    assert result.exit_code == 1
