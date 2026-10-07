from __future__ import annotations

import json

import pytest

from cli.main import app
from tests._cli import CliRunner


class _Resp:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body
        self.text = json.dumps(body)

    def json(self):
        return self._body


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()


_SUMMARY = {
    "visitors": 4,
    "returning": 1,
    "up": 2,
    "down": 1,
    "comments": [{"user_id": "u1", "name": "Ann", "vote": -1, "comment": "too busy", "voted_at": None}],
}


def test_feedback_prints_summary(monkeypatch):
    seen = {}

    def fake_get(path, **kw):
        seen["path"], seen["params"] = path, kw.get("params")
        return _Resp(200, _SUMMARY)

    monkeypatch.setattr("cli.commands.admin_ui_preview.api_get", fake_get)
    result = CliRunner().invoke(app, ["admin", "ui-preview", "feedback", "artifacts-list"])
    assert result.exit_code == 0, result.output
    assert seen["path"] == "/api/admin/ui-previews/artifacts-list/feedback"
    assert "4 visitors" in result.output and "too busy" in result.output


def test_feedback_json(monkeypatch):
    monkeypatch.setattr("cli.commands.admin_ui_preview.api_get", lambda path, **kw: _Resp(200, _SUMMARY))
    result = CliRunner().invoke(app, ["admin", "ui-preview", "feedback", "artifacts-list", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == _SUMMARY


def test_feedback_501_names_postgres(monkeypatch):
    monkeypatch.setattr(
        "cli.commands.admin_ui_preview.api_get",
        lambda path, **kw: _Resp(501, {"error": "requires_postgres_backend"}),
    )
    result = CliRunner().invoke(app, ["admin", "ui-preview", "feedback", "artifacts-list"])
    assert result.exit_code == 1
    assert "Postgres" in result.output
