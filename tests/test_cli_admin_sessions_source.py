from __future__ import annotations

import re

from tests._cli import CliRunner

runner = CliRunner()


class _Resp:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


def _plain(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def _row(**over):
    row = {
        "started_at": "2026-10-06T10:00:00+00:00",
        "username": None,
        "identity": "unassigned",
        "source": "telemetry",
        "client": "claude_code",
        "active_seconds": 60,
        "tool_calls": 1,
        "tool_errors": 0,
        "total_tokens": 10,
        "primary_model": "m",
        "session_file": "d/f.jsonl",
    }
    row.update(over)
    return row


def test_list_passes_source_and_prints_source_and_unassigned(monkeypatch):
    from cli.commands.admin_sessions import sessions_app

    captured = {}

    def fake_get(path, params=None, **kwargs):
        captured.update(params or {})
        return _Resp({"rows": [_row()], "total": 1, "next_offset": None})

    monkeypatch.setattr("cli.commands.admin_sessions.api_get", fake_get)
    result = runner.invoke(sessions_app, ["list", "--source", "telemetry"])
    out = _plain(result.output)
    assert result.exit_code == 0, out
    assert captured["source"] == "telemetry"
    assert "Source" in out
    assert "telemetry" in out
    assert "(unassigned)" in out


def test_help_names_upload_and_telemetry():
    from cli.commands.admin_sessions import sessions_app

    for command in ("list", "search", "kpis"):
        out = _plain(runner.invoke(sessions_app, [command, "--help"]).output)
        assert "upload" in out and "telemetry" in out
