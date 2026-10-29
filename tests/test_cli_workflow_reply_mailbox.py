from unittest.mock import MagicMock, patch

import pytest

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()
URL = "/api/admin/workflows/reply-mailbox"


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


def test_set_sends_the_settings_and_takes_the_password_from_the_prompt_never_argv():
    with (
        patch("cli.commands.workflow_authority._read_mailbox_password", return_value="s3cret-pw"),
        patch("cli.commands.workflow_authority.api_put", return_value=_resp(204)) as put,
    ):
        result = runner.invoke(
            app,
            ["workflow", "reply-mailbox", "set", "--host", "imap.example.test", "--username", "bot", "--port", "993"],
        )
    assert result.exit_code == 0, result.output
    assert put.call_args.args[0] == URL
    assert put.call_args.kwargs["json"] == {
        "host": "imap.example.test",
        "port": 993,
        "username": "bot",
        "password": "s3cret-pw",
        "folder": "INBOX",
    }
    assert "s3cret-pw" not in result.output


def test_set_has_no_password_option():
    result = runner.invoke(
        app, ["workflow", "reply-mailbox", "set", "--host", "h", "--username", "u", "--password", "x"]
    )
    assert result.exit_code != 0


def test_check_reports_presence_only():
    with patch("cli.commands.workflow_authority.api_get", return_value=_resp(200, {"has_value": True})) as got:
        result = runner.invoke(app, ["workflow", "reply-mailbox", "check"])
    assert result.exit_code == 0, result.output
    assert got.call_args.args[0] == URL
    assert "has_value=True" in result.output


def test_clear_removes_the_credentials():
    with patch("cli.commands.workflow_authority.api_delete", return_value=_resp(204)) as gone:
        result = runner.invoke(app, ["workflow", "reply-mailbox", "clear"])
    assert result.exit_code == 0, result.output
    assert gone.call_args.args[0] == URL


def test_a_refusal_from_the_server_is_a_failed_command():
    with patch("cli.commands.workflow_authority.api_get", return_value=_resp(404, {"detail": "feature_disabled"})):
        result = runner.invoke(app, ["workflow", "reply-mailbox", "check"])
    assert result.exit_code != 0
