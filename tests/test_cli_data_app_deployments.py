from __future__ import annotations

from unittest.mock import MagicMock, patch

from cli.commands.data_apps import _DEPLOY_REQUEST_TIMEOUT_S
from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()

_ROW = {
    "id": "d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1",
    "sha": "abcdef0123456789abcdef0123456789abcdef01",
    "mode": "prod",
    "ref": "main",
    "trigger": "manual",
    "triggered_by": "owner@test.local",
    "started_at": "2026-10-04T10:00:00+00:00",
    "finished_at": "2026-10-04T10:00:09+00:00",
    "state": "succeeded",
    "error": "",
    "rollback_of": None,
}


def _resp(status_code, body=None):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = body if body is not None else {}
    r.text = str(body)
    return r


def test_ls_prints_rows_and_passes_the_limit():
    with patch("cli.commands.data_apps.api_get", return_value=_resp(200, {"deployments": [_ROW], "count": 1})) as get:
        result = runner.invoke(app, ["app", "deployments", "ls", "demo", "--limit", "5"])
    assert result.exit_code == 0, result.output
    get.assert_called_once_with("/api/data-apps/demo/deployments", params={"limit": 5})
    assert "abcdef0123" in result.stdout
    assert "succeeded" in result.stdout


def test_ls_json_and_empty_hint():
    with patch("cli.commands.data_apps.api_get", return_value=_resp(200, {"deployments": [], "count": 0})):
        empty = runner.invoke(app, ["app", "deployments", "ls", "demo"])
        as_json = runner.invoke(app, ["app", "deployments", "ls", "demo", "--json"])
    assert "agnes app deploy demo" in empty.stdout
    assert '"count": 0' in as_json.stdout


def test_show_prints_details_and_the_log():
    body = {**_ROW, "deploy_check": None, "log_tail": "listening on 8000\n"}
    with patch("cli.commands.data_apps.api_get", return_value=_resp(200, body)) as get:
        result = runner.invoke(app, ["app", "deployments", "show", "demo", _ROW["id"]])
    assert result.exit_code == 0, result.output
    get.assert_called_once_with(f"/api/data-apps/demo/deployments/{_ROW['id']}")
    assert "state: succeeded" in result.stdout
    assert "listening on 8000" in result.stdout


def test_show_log_prints_only_the_log():
    body = {**_ROW, "deploy_check": None, "log_tail": "only this"}
    with patch("cli.commands.data_apps.api_get", return_value=_resp(200, body)):
        result = runner.invoke(app, ["app", "deployments", "show", "demo", _ROW["id"], "--log"])
    assert result.stdout.strip() == "only this"


def test_show_unknown_deployment_says_so():
    with patch("cli.commands.data_apps.api_get", return_value=_resp(404, {"detail": "deployment_not_found"})):
        result = runner.invoke(app, ["app", "deployments", "show", "demo", "nope"])
    assert result.exit_code == 1
    assert "deployments ls" in result.output


def test_rollback_asks_for_confirmation():
    with patch("cli.commands.data_apps.api_post") as post:
        result = runner.invoke(app, ["app", "deployments", "rollback", "demo", _ROW["id"]], input="n\n")
    assert result.exit_code != 0
    post.assert_not_called()


def test_rollback_yes_posts_and_prints_the_sha():
    body = {"state": "running", "deployed_sha": "abc123", "tables": {"status": "skipped"}}
    with patch("cli.commands.data_apps.api_post", return_value=_resp(200, body)) as post:
        result = runner.invoke(app, ["app", "deployments", "rollback", "demo", _ROW["id"], "--yes"])
    assert result.exit_code == 0, result.output
    post.assert_called_once_with(
        f"/api/data-apps/demo/deployments/{_ROW['id']}/rollback", json={}, timeout=_DEPLOY_REQUEST_TIMEOUT_S
    )
    assert "deployed_sha=abc123" in result.stdout


def test_rollback_approve_still_starting_is_not_a_failure():
    body = {"state": "deploying", "state_label": "Deploying", "deployed_sha": "abc123", "tables": {"status": "skipped"}}
    with patch("cli.commands.data_apps.api_post", return_value=_resp(202, body)) as post:
        result = runner.invoke(app, ["app", "deployments", "rollback", "demo", _ROW["id"], "--approve", "--yes"])
    assert result.exit_code == 0, result.output
    post.assert_called_once_with(
        f"/api/data-apps/demo/deployments/{_ROW['id']}/rollback",
        json={"approve": True},
        timeout=_DEPLOY_REQUEST_TIMEOUT_S,
    )
    assert "deployed_sha=abc123" in result.stdout
    assert "agnes app readiness demo" in result.stdout


def test_rollback_sha_gone_is_explained():
    with patch("cli.commands.data_apps.api_post", return_value=_resp(409, {"detail": "rollback_sha_unavailable"})):
        result = runner.invoke(app, ["app", "deployments", "rollback", "demo", _ROW["id"], "--yes"])
    assert result.exit_code == 1
    assert "no longer in the app's git repo" in result.output
