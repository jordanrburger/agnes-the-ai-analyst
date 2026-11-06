from __future__ import annotations

from unittest.mock import MagicMock

from cli.main import app
from tests._cli import CliRunner


def _resp(status_code: int, body: dict):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json = lambda: body
    resp.text = ""
    return resp


def test_channel_update_url_moves_the_channel_and_clears_its_header(monkeypatch):
    calls = []

    def fake_patch(path, json):
        calls.append((path, json))
        return _resp(200, {"name": "hook", "target_kind": "url", "url": json["url"], "active": True})

    monkeypatch.setattr("cli.commands.artifact_watch.api_patch", fake_patch)
    result = CliRunner().invoke(
        app,
        ["artifact", "channel", "update", "my hook", "--url", "https://hooks.example.com/moved", "--clear-header"],
    )
    assert result.exit_code == 0, result.output
    assert calls == [
        (
            "/api/me/artifact-watch-channels/my%20hook",
            {"url": "https://hooks.example.com/moved", "auth_header": None},
        )
    ]
