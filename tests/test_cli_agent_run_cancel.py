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


def _body(state, **payments):
    empty = {"count": 0, "amount_usd": None}
    return {
        "state": state,
        "run": {
            "id": "run_1",
            "status": "running",
            "session_id": "chat_1",
            "dispatched": True,
            "confirmed": False,
            "completion_verified": False,
        },
        "payments": {
            "paid": payments.get("paid", empty),
            "remaining_exposure": payments.get("remaining_exposure", empty),
            "reserved": payments.get("reserved", empty),
            "refused": payments.get("refused", 0),
            "amounts_visible": True,
        },
    }


def test_cancel_posts_to_the_run_and_says_a_running_run_is_only_requested():
    with patch("cli.commands.agent.api_post", return_value=_resp(202, _body("requested"))) as m:
        result = runner.invoke(app, ["agent", "run", "cancel", "run_1"])
    assert result.exit_code == 0, result.output
    assert m.call_args.args[0] == "/api/v1/agent-runs/run_1/cancel"
    assert "Stop requested for run run_1" in result.output
    assert "Purchases" not in result.output


def test_cancel_lists_what_the_run_bought():
    body = _body(
        "stopped", paid={"count": 1, "amount_usd": "0.50"}, remaining_exposure={"count": 2, "amount_usd": None}
    )
    with patch("cli.commands.agent.api_post", return_value=_resp(200, body)):
        result = runner.invoke(app, ["agent", "run", "cancel", "run_1"])
    assert result.exit_code == 0, result.output
    assert "Stopped run run_1" in result.output
    assert "paid: 1 ($0.50)" in result.output
    assert "signed, not yet settled: 2" in result.output


def test_cancel_json_prints_the_body():
    with patch("cli.commands.agent.api_post", return_value=_resp(200, _body("already_cancelled"))):
        result = runner.invoke(app, ["agent", "run", "cancel", "run_1", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["state"] == "already_cancelled"


@pytest.mark.parametrize(
    ("status", "code"),
    [(404, "run_not_found"), (409, "run_already_finished"), (409, "feature_disabled")],
)
def test_cancel_refusals_exit_non_zero_with_the_code(status, code):
    with patch("cli.commands.agent.api_post", return_value=_resp(status, {"detail": {"code": code}})):
        result = runner.invoke(app, ["agent", "run", "cancel", "run_1"])
    assert result.exit_code != 0
    assert code in result.output


def test_a_path_shaped_run_id_is_refused_before_any_request():
    with patch("cli.commands.agent.api_post") as m:
        result = runner.invoke(app, ["agent", "run", "cancel", "../x"])
    assert result.exit_code == 2
    m.assert_not_called()
