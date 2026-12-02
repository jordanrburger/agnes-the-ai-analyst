from unittest.mock import MagicMock, patch

from typer.testing import CliRunner

from cli.main import app

runner = CliRunner()

ESTIMATE = {"sessions": 12, "chunks_estimate": 30, "estimated_usd": 0.42, "provider": "builtin"}


def _response(status, body):
    resp = MagicMock()
    resp.status_code = status
    resp.json.return_value = body
    resp.headers = {"content-type": "application/json"}
    return resp


def test_backfill_shows_the_estimate_and_runs_only_after_yes():
    args = ["admin", "sensitivity-backfill", "--from", "2026-01-01", "--to", "2026-02-01"]
    with patch("cli.client.api_post", return_value=_response(200, ESTIMATE)) as post:
        result = runner.invoke(app, args, input="n\n")
    assert result.exit_code == 1
    assert "12 sessions" in result.output
    assert [call.args[0] for call in post.call_args_list] == [
        "/api/admin/session-analysis/sensitivity/backfill/estimate"
    ]
    responses = [_response(200, ESTIMATE), _response(200, {"status": "enqueued", "job_id": "j1"})]
    with patch("cli.client.api_post", side_effect=responses) as post:
        result = runner.invoke(app, [*args, "--yes"])
    assert result.exit_code == 0, result.output
    assert post.call_args_list[1].args[0] == "/api/admin/session-analysis/sensitivity/backfill"
    assert post.call_args_list[1].kwargs["json"] == {"from": "2026-01-01", "to": "2026-02-01"}
