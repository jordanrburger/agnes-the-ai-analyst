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
    monkeypatch.setattr("cli.commands.artifact._resolve_ref", lambda ctx, value: value)


def _resp(status_code, json_data):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data
    r.text = ""
    return r


def _preview(applied=True, valid=True):
    return {
        "ops": [{"index": 0, "applied": applied, "reason": None if applied else "the step ghost is gone"}],
        "valid": valid,
        "errors": [],
        "definition": {"workflow": "w", "do": []},
    }


def test_update_with_ops_saves_the_previewed_definition_against_the_base_version(tmp_path):
    ops = tmp_path / "ops.json"
    ops.write_text(json.dumps([{"op": "delete", "step": "ghost"}]))
    saved = {"artifact_id": "wf1", "version_number": 4, "digest": "sha256:x", "warnings": []}
    with patch("cli.commands.workflow.api_post", side_effect=[_resp(200, _preview()), _resp(201, saved)]) as post:
        result = runner.invoke(app, ["workflow", "update", "wf1", "--ops", str(ops), "--base-version", "3"])
    assert result.exit_code == 0, result.output
    preview, save = post.call_args_list
    assert preview.args[0] == "/api/workflows/wf1/edits/preview" and preview.kwargs["json"]["base_version"] == 3
    assert save.args[0] == "/api/workflows/wf1/versions"
    assert save.kwargs["json"] == {"definition": {"workflow": "w", "do": []}, "base_version": 3}
    assert "Saved v4" in result.output


def test_update_with_an_operation_that_does_not_apply_saves_nothing(tmp_path):
    ops = tmp_path / "ops.json"
    ops.write_text(json.dumps([{"op": "delete", "step": "ghost"}]))
    with patch("cli.commands.workflow.api_post", return_value=_resp(200, _preview(applied=False))) as post:
        result = runner.invoke(app, ["workflow", "update", "wf1", "--ops", str(ops), "--base-version", "3"])
    assert result.exit_code == 1
    assert post.call_count == 1
    assert "the step ghost is gone" in result.output and "Nothing is saved" in result.output


def test_a_run_started_again_with_the_same_key_says_so():
    body = {"id": "wfr_1", "state": "running", "created": False}
    with patch("cli.commands.workflow_runs.api_post", return_value=_resp(201, body)):
        result = runner.invoke(app, ["workflow", "run", "wf1", "--key", "k1"])
    assert result.exit_code == 0, result.output
    assert "Already started with this key: run wfr_1" in result.output
