from unittest.mock import MagicMock, patch

import pytest

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()
_API = "/api/admin/jira-secrets"


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()
    yield tmp_path


def _resp(status_code=200, json_data=None, text=""):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data if json_data is not None else {}
    r.text = text
    return r


def test_set_reads_the_value_from_a_hidden_prompt():
    with patch("cli.commands.admin_jira.api_put", return_value=_resp(204)) as put:
        result = runner.invoke(app, ["admin", "jira-secret", "set", "api_token"], input="tok-value\n")
    assert result.exit_code == 0, result.output
    put.assert_called_once_with(f"{_API}/api_token", json={"value": "tok-value"})
    assert "tok-value" not in result.output


def test_set_has_no_value_option():
    result = runner.invoke(app, ["admin", "jira-secret", "set", "api_token", "--value", "x"])
    assert result.exit_code != 0


def test_a_server_refusal_is_shown_and_exits_nonzero():
    with patch("cli.commands.admin_jira.api_put", return_value=_resp(400, {"detail": "unknown_jira_secret"})):
        result = runner.invoke(app, ["admin", "jira-secret", "set", "nope"], input="x\n")
    assert result.exit_code == 1
    assert "unknown_jira_secret" in result.output


def test_status_prints_sources():
    body = {
        "secrets": [
            {"name": "api_token", "source": "vault", "has_value": True, "usable": True},
            {"name": "webhook_secret", "source": "vault", "has_value": True, "usable": False},
        ],
        "settings": [{"name": "domain", "source": "env"}],
    }
    with patch("cli.commands.admin_jira.api_get", return_value=_resp(200, body)) as get:
        result = runner.invoke(app, ["admin", "jira-secret", "status"])
    assert result.exit_code == 0, result.output
    get.assert_called_once_with(_API)
    assert "api_token: vault" in result.output
    assert "webhook_secret: vault  (unreadable" in result.output
    assert "jira.domain: env" in result.output


def test_clear_confirms_then_deletes():
    with patch("cli.commands.admin_jira.api_delete", return_value=_resp(204)) as delete:
        result = runner.invoke(app, ["admin", "jira-secret", "clear", "webhook_secret"], input="y\n")
    assert result.exit_code == 0, result.output
    delete.assert_called_once_with(f"{_API}/webhook_secret")
