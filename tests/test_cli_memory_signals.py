import json

from cli.commands import memory_admin
from cli.commands.memory_admin import memory_admin_app
from tests._cli import CliRunner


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
    assert "[user_taught] session_analysis definition of bench" in result.output
    assert "\x1b" not in result.output


def test_signals_list_json(monkeypatch):
    monkeypatch.setattr(memory_admin, "api_get", lambda path, params=None: _Resp(200, PAYLOAD))
    result = CliRunner().invoke(memory_admin_app, ["signals", "list", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.output)["counts"] == {"user_taught": 1}


def test_signals_list_marks_a_suggestion_and_its_unconfirmed_state(monkeypatch):
    payload = {
        "signals": [
            {
                "signal_kind": "user_taught",
                "subject": "fiscal year",
                "statement": "Our fiscal year starts in July.",
                "source": "chat",
                "thread_id": "c2",
                "origin": "explicit_capture",
                "confirmed_by_user": False,
            },
            {
                "signal_kind": "user_taught",
                "subject": "active customer",
                "statement": "Active means a purchase in 90 days.",
                "source": "chat",
                "thread_id": "c3",
                "origin": "explicit_capture",
                "confirmed_by_user": True,
            },
            {
                "signal_kind": "user_taught",
                "subject": "bench",
                "statement": "Bench means is_bench.",
                "source": "chat",
                "thread_id": "c1",
                "origin": "session_analysis",
                "confirmed_by_user": None,
            },
        ],
        "counts": {"user_taught": 3},
    }
    monkeypatch.setattr(memory_admin, "api_get", lambda path, params=None: _Resp(200, payload))
    result = CliRunner().invoke(memory_admin_app, ["signals", "list"])
    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert "explicit" in lines[0] and "(unconfirmed)" in lines[0]
    assert "explicit" in lines[1] and "(unconfirmed)" not in lines[1]
    assert "session_analysis" in lines[2] and "explicit" not in lines[2]
