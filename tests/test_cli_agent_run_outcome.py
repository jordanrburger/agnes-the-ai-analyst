"""`agnes agent run outcome` + the `agnes agent run` group it lives in
(autonomous-coding-agents design §G).

`agnes agent run <slug> <run_id>` shipped as a single command; turning `run`
into a group must keep that spelling working (it is routed to `run show`).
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


_RUN = {
    "id": "run_1",
    "status": "succeeded",
    "trigger_kind": "webhook",
    "started_at": "2026-09-23T10:00:00+00:00",
    "usage": {},
}


def test_the_legacy_spelling_still_shows_a_run():
    with patch("cli.commands.agent.api_get", return_value=_resp(200, _RUN)) as m:
        result = runner.invoke(app, ["agent", "run", "coder", "run_1"])
    assert result.exit_code == 0, result.output
    assert m.call_args.args[0] == "/api/v1/agents/coder/runs/run_1"
    assert "run_1" in result.output


def test_run_show_shows_a_run():
    with patch("cli.commands.agent.api_get", return_value=_resp(200, _RUN)) as m:
        result = runner.invoke(app, ["agent", "run", "show", "coder", "run_1", "--json"])
    assert result.exit_code == 0, result.output
    assert m.call_args.args[0] == "/api/v1/agents/coder/runs/run_1"
    assert json.loads(result.output)["id"] == "run_1"


def test_outcome_posts_the_body_to_the_outcome_route():
    reply = {**_RUN, "outcome": {"external_outcome": {"kind": "pr_merged", "result": "success"}}, "turn_id": "t2"}
    with patch("cli.commands.agent.api_post", return_value=_resp(200, reply)) as m:
        result = runner.invoke(
            app,
            [
                "agent",
                "run",
                "outcome",
                "coder",
                "run_1",
                "--result",
                "success",
                "--kind",
                "pr_merged",
                "--url",
                "https://example.com/pr/1",
                "--note",
                "merged",
            ],
        )
    assert result.exit_code == 0, result.output
    assert m.call_args.args[0] == "/api/v1/agents/coder/runs/run_1/outcome"
    assert m.call_args.kwargs["json"] == {
        "result": "success",
        "kind": "pr_merged",
        "url": "https://example.com/pr/1",
        "note": "merged",
    }
    assert "pr_merged" in result.output


def test_outcome_omits_absent_optionals():
    with patch("cli.commands.agent.api_post", return_value=_resp(200, _RUN)) as m:
        result = runner.invoke(
            app, ["agent", "run", "outcome", "coder", "run_1", "--result", "failure", "--kind", "reverted"]
        )
    assert result.exit_code == 0, result.output
    assert m.call_args.kwargs["json"] == {"result": "failure", "kind": "reverted"}


def test_outcome_rejects_an_unknown_result_before_calling_the_server():
    with patch("cli.commands.agent.api_post") as m:
        result = runner.invoke(
            app, ["agent", "run", "outcome", "coder", "run_1", "--result", "maybe", "--kind", "pr_merged"]
        )
    assert result.exit_code != 0
    m.assert_not_called()


def test_outcome_renders_a_409_with_its_code():
    body = {"detail": {"code": "run_has_no_session", "hint": "never reached a turn"}}
    with patch("cli.commands.agent.api_post", return_value=_resp(409, body)):
        result = runner.invoke(
            app, ["agent", "run", "outcome", "coder", "run_1", "--result", "success", "--kind", "pr_merged"]
        )
    assert result.exit_code == 1
    assert "run_has_no_session" in result.output


def test_the_cli_kind_vocabulary_matches_the_server():
    from app.api import agent_runtime
    from cli.commands import agent as agent_mod

    assert agent_mod._RUN_OUTCOME_KINDS == agent_runtime.RUN_OUTCOME_KINDS
