"""CLI: `agnes admin telemetry web-journeys` (#2951 phase 1).

Mirrors ``tests/test_cli_admin_usage_llm.py``'s split: a purely mocked
``get_client()`` asserts the request shape and rendering, the typed-501
Postgres hint mirrors what the server actually returns for a DuckDB-backed
instance (``tests/test_admin_llm_cost_api.py::TestWebJourneysGating``). The
percentile math itself is proven against real Postgres in
``tests/db_pg/test_web_journeys_pg.py``.
"""

from __future__ import annotations

import json
import re
from unittest.mock import MagicMock

import pytest

import cli.commands.admin_usage as mod
from tests._cli import CliRunner

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _clean(s: str) -> str:
    return _ANSI_RE.sub("", s)


def _resp(status_code: int, body: dict):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = body
    r.text = json.dumps(body)
    return r


@pytest.fixture
def runner():
    return CliRunner()


class TestWebJourneys:
    def test_requests_the_right_path_and_params(self, monkeypatch, runner):
        client = MagicMock()
        client.get.return_value = _resp(
            200,
            {
                "window": "30d",
                "journeys": [
                    {
                        "journey": "chat_load",
                        "n": 42,
                        "p50_ms": 100.0,
                        "p75_ms": 150.0,
                        "p95_ms": 300.0,
                        "long_tasks_mean": 0.5,
                        "long_task_ms_p95": 80.0,
                        "layout_shift_p75": 0.02,
                    }
                ],
                "notes": [],
            },
        )
        monkeypatch.setattr(mod, "get_client", lambda timeout=60: client)

        result = runner.invoke(mod.app, ["web-journeys", "--window", "30d"])
        assert result.exit_code == 0, _clean(result.output)
        client.get.assert_called_once_with("/api/admin/telemetry/web-journeys", params={"window": "30d"})
        out = _clean(result.output)
        assert "chat_load" in out
        assert "100.0" in out

    def test_json_flag_emits_raw_json(self, monkeypatch, runner):
        client = MagicMock()
        payload = {"window": "7d", "journeys": [], "notes": []}
        client.get.return_value = _resp(200, payload)
        monkeypatch.setattr(mod, "get_client", lambda timeout=60: client)

        result = runner.invoke(mod.app, ["web-journeys", "--json"])
        assert result.exit_code == 0, _clean(result.output)
        assert json.loads(_clean(result.output)) == payload

    def test_empty_journeys_prints_a_placeholder(self, monkeypatch, runner):
        client = MagicMock()
        client.get.return_value = _resp(200, {"window": "7d", "journeys": [], "notes": []})
        monkeypatch.setattr(mod, "get_client", lambda timeout=60: client)
        result = runner.invoke(mod.app, ["web-journeys"])
        assert result.exit_code == 0, _clean(result.output)
        assert "no web-journey samples" in _clean(result.output).lower()

    def test_low_sample_note_is_printed(self, monkeypatch, runner):
        client = MagicMock()
        client.get.return_value = _resp(
            200,
            {
                "window": "7d",
                "journeys": [{"journey": "chat_open", "n": 3}],
                "notes": ["chat_open: fewer than 5 samples"],
            },
        )
        monkeypatch.setattr(mod, "get_client", lambda timeout=60: client)
        result = runner.invoke(mod.app, ["web-journeys"])
        assert result.exit_code == 0, _clean(result.output)
        assert "fewer than 5 samples" in _clean(result.output)

    def test_bad_window_is_refused_client_side(self, monkeypatch, runner):
        client = MagicMock()
        monkeypatch.setattr(mod, "get_client", lambda timeout=60: client)
        result = runner.invoke(mod.app, ["web-journeys", "--window", "forever"])
        assert result.exit_code != 0
        client.get.assert_not_called()

    def test_501_prints_the_postgres_hint(self, monkeypatch, runner):
        client = MagicMock()
        client.get.return_value = _resp(501, {"error": "requires_postgres_backend"})
        monkeypatch.setattr(mod, "get_client", lambda timeout=60: client)
        result = runner.invoke(mod.app, ["web-journeys"])
        assert result.exit_code != 0
        assert "postgres" in _clean(result.output).lower()
