"""`agnes agent schedule run <slug> <name>` — Run now from the terminal."""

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


_LIST = {"data": [{"id": "sch_1", "name": "Morning briefing"}]}


def test_it_starts_the_run_and_says_how_to_follow_it():
    with (
        patch("cli.commands.agent.api_get", return_value=_resp(200, _LIST)),
        patch("cli.commands.agent.api_post", return_value=_resp(202, {"run_id": "run_9", "job_id": "job_9"})) as post,
    ):
        result = runner.invoke(app, ["agent", "schedule", "run", "bot", "Morning briefing"])
    assert result.exit_code == 0, result.output
    assert post.call_args.args[0] == "/api/v1/agents/bot/schedules/sch_1/runs"
    assert "agnes agent run bot run_9" in result.output


def test_a_run_already_in_flight_points_at_it():
    with (
        patch("cli.commands.agent.api_get", return_value=_resp(200, _LIST)),
        patch(
            "cli.commands.agent.api_post",
            return_value=_resp(409, {"detail": {"code": "run_in_progress", "run_id": "run_1"}}),
        ),
    ):
        result = runner.invoke(app, ["agent", "schedule", "run", "bot", "Morning briefing"])
    assert result.exit_code == 1
    assert "already running" in result.output and "agnes agent run bot run_1" in result.output
