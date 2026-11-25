from unittest.mock import MagicMock, patch

import pytest

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("AGNES_NO_UPDATE_CHECK", "1")
    (tmp_path / "config").mkdir()
    yield tmp_path


def _resp(status_code=200, json_data=None):
    response = MagicMock()
    response.status_code = status_code
    response.json.return_value = json_data if json_data is not None else {}
    response.text = ""
    return response


def test_end_sessions_calls_the_admin_action_and_confirms():
    with patch("cli.commands.admin_artifact_guests.api_post", return_value=_resp(200, {"epoch": 7})) as post:
        result = runner.invoke(app, ["admin", "artifact-guests", "end-sessions"])
    assert result.exit_code == 0, result.output
    post.assert_called_once_with("/api/admin/artifact-guests/end-sessions")
    assert result.output.strip()


def test_rotate_key_never_prints_anything_the_server_sent_back():
    secret_like = "whsec_should_never_be_printed"
    with patch(
        "cli.commands.admin_artifact_guests.api_post",
        return_value=_resp(200, {"rotated": True, "value": secret_like}),
    ) as post:
        result = runner.invoke(app, ["admin", "artifact-guests", "rotate-key"])
    assert result.exit_code == 0, result.output
    post.assert_called_once_with("/api/admin/artifact-guests/challenge-key/rotate")
    assert secret_like not in result.output


def test_a_refused_action_exits_non_zero():
    with patch("cli.commands.admin_artifact_guests.api_post", return_value=_resp(403, {"detail": "admin only"})):
        result = runner.invoke(app, ["admin", "artifact-guests", "end-sessions"])
    assert result.exit_code == 1
