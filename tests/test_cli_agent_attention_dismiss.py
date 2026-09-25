"""`agnes agent runs --attention --dismiss [--schedule NAME]`.

The CLI face of `POST /api/v1/agent-runs/attention/acknowledge` — the same
"Dismiss all" and per-schedule Dismiss the Schedules page offers. A schedule
is named, not id'd, like every other schedule command; names are unique per
AGENT, so an owner-wide name can be ambiguous and must be refused with the
slugs that would settle it.
"""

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


_SCHEDULES = {
    "data": [
        {"id": "sch_1", "name": "Hourly pulse", "agent_slug": "delivery-health"},
        {"id": "sch_2", "name": "Nightly", "agent_slug": "delivery-health"},
        {"id": "sch_3", "name": "Nightly", "agent_slug": "revenue-qa"},
    ]
}


def test_dismiss_all_posts_an_empty_body():
    with patch("cli.commands.agent.api_post", return_value=_resp(200, {"acknowledged": 4, "count": 0})) as post:
        result = runner.invoke(app, ["agent", "runs", "--attention", "--dismiss"])
    assert result.exit_code == 0, result.output
    assert post.call_args.args[0] == "/api/v1/agent-runs/attention/acknowledge"
    assert post.call_args.kwargs["json"] == {}
    assert "Dismissed 4 runs" in result.output
    assert "keep their status" in result.output


def test_one_schedule_resolves_its_name_to_an_id():
    with (
        patch("cli.commands.agent.api_get", return_value=_resp(200, _SCHEDULES)),
        patch("cli.commands.agent.api_post", return_value=_resp(200, {"acknowledged": 2, "count": 1})) as post,
    ):
        result = runner.invoke(app, ["agent", "runs", "--attention", "--dismiss", "--schedule", "Hourly pulse"])
    assert result.exit_code == 0, result.output
    assert post.call_args.kwargs["json"] == {"schedule_id": "sch_1"}
    assert "1 schedule still needs you" in result.output


def test_an_ambiguous_name_is_refused_with_the_slugs():
    with (
        patch("cli.commands.agent.api_get", return_value=_resp(200, _SCHEDULES)),
        patch("cli.commands.agent.api_post") as post,
    ):
        result = runner.invoke(app, ["agent", "runs", "--attention", "--dismiss", "--schedule", "Nightly"])
    assert result.exit_code == 2
    assert "delivery-health" in result.output and "revenue-qa" in result.output
    post.assert_not_called()


def test_a_slug_settles_an_ambiguous_name():
    with (
        patch("cli.commands.agent.api_get", return_value=_resp(200, _SCHEDULES)),
        patch("cli.commands.agent.api_post", return_value=_resp(200, {"acknowledged": 1, "count": 0})) as post,
    ):
        result = runner.invoke(
            app, ["agent", "runs", "revenue-qa", "--attention", "--dismiss", "--schedule", "Nightly"]
        )
    assert result.exit_code == 0, result.output
    assert post.call_args.kwargs["json"] == {"schedule_id": "sch_3"}


def test_an_unknown_name_hints_the_next_step():
    with patch("cli.commands.agent.api_get", return_value=_resp(200, _SCHEDULES)):
        result = runner.invoke(app, ["agent", "runs", "--attention", "--dismiss", "--schedule", "Nope"])
    assert result.exit_code == 1
    assert "agnes agent schedule list" in result.output


def test_dismiss_without_attention_is_a_usage_error():
    with patch("cli.commands.agent.api_post") as post:
        result = runner.invoke(app, ["agent", "runs", "--dismiss"])
    assert result.exit_code == 2
    assert "--attention --dismiss" in result.output
    post.assert_not_called()


def test_nothing_waiting_says_so():
    with patch("cli.commands.agent.api_post", return_value=_resp(200, {"acknowledged": 0, "count": 0})):
        result = runner.invoke(app, ["agent", "runs", "--attention", "--dismiss"])
    assert result.exit_code == 0
    assert "Nothing was waiting on you." in result.output
