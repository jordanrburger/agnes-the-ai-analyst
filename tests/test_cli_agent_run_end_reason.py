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


def _show(body, *extra):
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"id": "run_1", "status": "succeeded", "trigger_kind": "manual", **body}
    with (
        patch("cli.commands.agent._resolve_runtime_ref", return_value="ag_1"),
        patch("cli.commands.agent.api_get", return_value=resp),
    ):
        return runner.invoke(app, ["agent", "run", "show", "research", "run_1", *extra])


def test_shows_why_the_run_ended_and_the_compaction_count():
    result = _show(
        {
            "end_reason": "background_wait",
            "compactions": 3,
            "end_detail": {"stop_reason": "end_turn", "num_turns": 31, "compactions_complete": True},
        }
    )
    assert result.exit_code == 0
    assert "ended:       background_wait (stop end_turn, 31 turns)" in result.output
    assert "compactions: 3" in result.output


def test_a_count_from_an_incomplete_end_reads_at_least():
    result = _show(
        {"end_reason": "error", "compactions": 2, "end_detail": {"compactions_complete": False, "stop_reason": None}}
    )
    assert "ended:       error" in result.output
    assert "compactions: at least 2" in result.output


def test_a_count_the_engine_never_reported_reads_unknown_and_zero_reads_zero():
    unknown = _show({"end_reason": "completed", "compactions": None, "end_detail": None})
    assert "compactions: unknown" in unknown.output
    zero = _show({"end_reason": "completed", "compactions": 0, "end_detail": {"compactions_complete": True}})
    assert "compactions: 0" in zero.output


def test_a_run_still_in_progress_has_no_ended_line():
    result = _show({"status": "running", "end_reason": None, "compactions": 1, "end_detail": None})
    assert "ended:" not in result.output
    assert "compactions: 1" in result.output


def test_json_passes_the_fields_through():
    result = _show({"end_reason": "completed", "compactions": 0, "end_detail": {"engine": "kai-agent"}}, "--json")
    body = json.loads(result.output)
    assert body["end_reason"] == "completed"
    assert body["compactions"] == 0
    assert body["end_detail"] == {"engine": "kai-agent"}
