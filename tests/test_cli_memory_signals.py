import json

from typer.testing import CliRunner

from cli.commands import memory_admin
from cli.commands.memory_admin import memory_admin_app


class _Resp:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


PAYLOAD = {
    "signals": [
        {
            "signal_kind": "user_taught",
            "subject": "definition of bench",
            "statement": "Bench means the is_bench flag.\x1b[2J",
            "source": "chat",
            "thread_id": "c1\x1b[2J",
            "created_at": "2026-10-01T10:00:00+00:00",
        }
    ],
    "counts": {"user_taught": 1},
}


def test_signals_list_prints_one_line_per_signal_without_control_characters(monkeypatch):
    seen = {}

    def _get(path, params=None):
        seen["path"], seen["params"] = path, params
        return _Resp(200, PAYLOAD)

    monkeypatch.setattr(memory_admin, "api_get", _get)
    result = CliRunner().invoke(memory_admin_app, ["signals", "list", "--kind", "user_taught", "--limit", "5"])
    assert result.exit_code == 0, result.output
    assert seen == {"path": "/api/memory/signals", "params": {"limit": 5, "kind": "user_taught"}}
    assert "[user_taught] definition of bench" in result.output
    assert "\x1b" not in result.output


def test_signals_list_json(monkeypatch):
    monkeypatch.setattr(memory_admin, "api_get", lambda path, params=None: _Resp(200, PAYLOAD))
    result = CliRunner().invoke(memory_admin_app, ["signals", "list", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.output)["counts"] == {"user_taught": 1}
