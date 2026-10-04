from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()
_API = "/api/admin/data-app-files-secrets"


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


def test_set_reads_the_value_from_a_hidden_prompt():
    with patch("cli.commands.admin_data_app_files.api_put", return_value=_resp(204)) as put:
        result = runner.invoke(app, ["admin", "data-app-files-secret", "set", "access_key"], input="AKIA-secret\n")
    assert result.exit_code == 0, result.output
    put.assert_called_once_with(f"{_API}/access_key", json={"value": "AKIA-secret"})
    assert "AKIA-secret" not in result.output


def test_set_has_no_value_option():
    result = runner.invoke(app, ["admin", "data-app-files-secret", "set", "access_key", "--value", "x"])
    assert result.exit_code != 0


def test_a_server_refusal_is_shown_and_exits_nonzero():
    with patch(
        "cli.commands.admin_data_app_files.api_put",
        return_value=_resp(400, {"detail": "unknown_data_app_files_secret"}),
    ):
        result = runner.invoke(app, ["admin", "data-app-files-secret", "set", "nope"], input="v\n")
    assert result.exit_code == 1
    assert "unknown_data_app_files_secret" in result.output


def test_clear_requires_confirmation_or_yes():
    with patch("cli.commands.admin_data_app_files.api_delete", return_value=_resp(204)) as delete:
        aborted = runner.invoke(app, ["admin", "data-app-files-secret", "clear", "secret_key"], input="n\n")
        assert aborted.exit_code != 0
        delete.assert_not_called()
        done = runner.invoke(app, ["admin", "data-app-files-secret", "clear", "secret_key", "--yes"])
    assert done.exit_code == 0, done.output
    delete.assert_called_once_with(f"{_API}/secret_key")


def test_status_prints_presence_only():
    body = {
        "secrets": [{"name": "access_key", "has_value": True}, {"name": "secret_key", "has_value": False}],
        "bucket_configured": True,
    }
    with patch("cli.commands.admin_data_app_files.api_get", return_value=_resp(200, body)):
        result = runner.invoke(app, ["admin", "data-app-files-secret", "status"])
        as_json = runner.invoke(app, ["admin", "data-app-files-secret", "status", "--json"])
    assert result.exit_code == 0, result.output
    assert "bucket: configured" in result.stdout
    assert "access_key: stored" in result.stdout
    assert "secret_key: unset" in result.stdout
    assert '"bucket_configured": true' in as_json.stdout
