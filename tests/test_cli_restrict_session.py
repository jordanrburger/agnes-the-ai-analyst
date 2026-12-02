from unittest.mock import MagicMock, patch

from typer.testing import CliRunner

from cli.main import app

runner = CliRunner()


def _response(status, body=None):
    resp = MagicMock()
    resp.status_code = status
    resp.json.return_value = body or {}
    resp.headers = {"content-type": "application/json"}
    return resp


def test_hold_session_sets_and_releases_the_hold():
    with patch("cli.client.api_put", return_value=_response(200)) as put:
        result = runner.invoke(app, ["restrict-session", "--session", "abc"])
        assert result.exit_code == 0
        assert put.call_args.kwargs["json"] == {"restricted": True}
        result = runner.invoke(app, ["restrict-session", "--session", "abc", "--release"])
        assert result.exit_code == 0
        assert put.call_args.kwargs["json"] == {"restricted": False}
        result = runner.invoke(app, ["restrict-session", "--chat", "c-1"])
        assert result.exit_code == 0
        assert put.call_args.kwargs["json"] == {"restricted": True, "source": "chat"}
        put.reset_mock()
        result = runner.invoke(app, ["restrict-session", "--chat", "c-1", "--release"])
        assert result.exit_code == 2 and not put.called


def test_hold_session_explains_a_server_without_sensitivity():
    body = {"detail": {"error": "session_sensitivity_disabled"}}
    with patch("cli.client.api_put", return_value=_response(404, body)):
        result = runner.invoke(app, ["restrict-session", "--session", "abc"])
    assert result.exit_code == 1
    assert "does not check session sensitivity" in result.output
