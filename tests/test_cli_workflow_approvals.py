from unittest.mock import MagicMock, patch

import pytest

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()


def _resp(status_code=200, json_data=None):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data if json_data is not None else {}
    r.text = ""
    return r


def test_a_reader_link_is_resolved_to_the_workflow_id_before_filtering_approvals():
    with (
        patch("cli.commands.artifact.api_get", return_value=_resp(200, {"id": "wfa_123"})),
        patch("cli.commands.workflow.api_get", return_value=_resp(200, {"data": []})) as listed,
    ):
        result = runner.invoke(app, ["workflow", "approvals", "--workflow", "https://reader.example.test/p/share_abc"])
    assert result.exit_code == 0, result.output
    assert "artifact_id=wfa_123" in listed.call_args.args[0]


def test_run_show_prints_a_reduced_run_without_crashing():
    reduced = {
        "reduced": True,
        "run": {"id": "r1", "mode": "live", "state": "outcome_unknown", "error": None},
        "runs": [],
        "steps": [],
        "invocations": [
            {
                "id": "i1",
                "run_id": "r1",
                "contract_name": "slack.post_message",
                "state": "outcome_unknown",
                "attempts": [],
                "can_reconcile": True,
            }
        ],
        "paths": {},
    }
    with patch("cli.commands.workflow_runs.api_get", return_value=_resp(200, reduced)):
        result = runner.invoke(app, ["workflow", "run-show", "r1"])
    assert result.exit_code == 0, result.output
    assert "slack.post_message" in result.output and "agnes workflow reconcile r1 i1" in result.output
