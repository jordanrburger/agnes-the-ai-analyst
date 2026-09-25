"""`agnes agent schedule edit <slug> <name> [--name] [--schedule] [--prompt]`.

The CLI face of the edit the web builder gained (scheduled-agents UX plan,
Task 6): only the fields passed are sent, so an edit never re-anchors a
cadence nobody changed."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from cli.main import app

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


_LIST = {"data": [{"id": "sch_1", "name": "Morning briefing", "schedule": "daily 07:00"}]}


def test_only_the_fields_passed_are_sent():
    with (
        patch("cli.commands.agent.api_get", return_value=_resp(200, _LIST)),
        patch(
            "cli.commands.agent.api_patch",
            return_value=_resp(200, {"id": "sch_1", "name": "Morning briefing", "schedule": "daily 07:00"}),
        ) as patch_,
    ):
        result = runner.invoke(app, ["agent", "schedule", "edit", "bot", "Morning briefing", "--prompt", "new words"])
    assert result.exit_code == 0, result.output
    assert patch_.call_args.args[0] == "/api/v1/agents/bot/schedules/sch_1"
    assert patch_.call_args.kwargs["json"] == {"prompt": "new words"}
    assert "Its next run" not in result.output, "no cadence change, no anchor note"


def test_a_cadence_change_says_it_counts_from_now():
    with (
        patch("cli.commands.agent.api_get", return_value=_resp(200, _LIST)),
        patch(
            "cli.commands.agent.api_patch",
            return_value=_resp(200, {"id": "sch_1", "name": "Morning briefing", "schedule": "every 2h"}),
        ) as patch_,
    ):
        result = runner.invoke(app, ["agent", "schedule", "edit", "bot", "Morning briefing", "--schedule", "every 2h"])
    assert result.exit_code == 0, result.output
    assert patch_.call_args.kwargs["json"] == {"schedule": "every 2h"}
    assert "next tick of 'every 2h' from now" in result.output


def test_nothing_to_change_is_a_usage_error_with_a_hint():
    with patch("cli.commands.agent.api_patch") as patch_:
        result = runner.invoke(app, ["agent", "schedule", "edit", "bot", "Morning briefing"])
    assert result.exit_code == 2
    assert "--prompt" in result.output
    patch_.assert_not_called()


def test_an_unknown_name_hints_the_list():
    with patch("cli.commands.agent.api_get", return_value=_resp(200, _LIST)):
        result = runner.invoke(app, ["agent", "schedule", "edit", "bot", "nope", "--prompt", "x"])
    assert result.exit_code == 1
    assert "agnes agent schedule list bot" in result.output
