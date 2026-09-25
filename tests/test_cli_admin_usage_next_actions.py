"""CLI: `agnes admin telemetry next-actions` — request shape and rendering, mocked client."""

from __future__ import annotations

import json
import re
from unittest.mock import MagicMock

import pytest
from typer.testing import CliRunner

import cli.commands.admin_usage as mod

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _clean(s: str) -> str:
    return _ANSI_RE.sub("", s)


def _resp(status_code: int, body: dict):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = body
    r.text = json.dumps(body)
    return r


_BODY = {
    "window": "30d",
    "offered": {"model": 10, "memory": 2},
    "accepted": {"model": 3, "memory": 1},
    "edited": {"model": 1, "memory": 0},
    "acceptance_rate": {"model": 0.3, "memory": 0.5},
    "top_accepted": [{"text": "Break it down by country", "source": "model", "users": 2, "count": 3}],
    "notes": ["a note"],
}


@pytest.fixture
def runner():
    return CliRunner()


def test_requests_the_right_path_and_renders_a_table(monkeypatch, runner):
    client = MagicMock()
    client.get.return_value = _resp(200, _BODY)
    monkeypatch.setattr(mod, "get_client", lambda **kw: client)
    result = runner.invoke(mod.app, ["next-actions", "--window", "30d"])
    assert result.exit_code == 0, result.output
    client.get.assert_called_once_with("/api/admin/telemetry/next-actions", params={"window": "30d"})
    out = _clean(result.output)
    assert "model" in out and "30.0%" in out and "Break it down by country" in out and "a note" in out


def test_json_flag_emits_raw_payload(monkeypatch, runner):
    client = MagicMock()
    client.get.return_value = _resp(200, _BODY)
    monkeypatch.setattr(mod, "get_client", lambda **kw: client)
    result = runner.invoke(mod.app, ["next-actions", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.output)["accepted"] == {"model": 3, "memory": 1}


def test_typed_501_prints_the_postgres_hint(monkeypatch, runner):
    client = MagicMock()
    client.get.return_value = _resp(
        501, {"detail": "x", "error": "requires_postgres_backend", "feature": "next-action telemetry"}
    )
    monkeypatch.setattr(mod, "get_client", lambda **kw: client)
    result = runner.invoke(mod.app, ["next-actions"])
    assert result.exit_code == 1
    assert "Postgres" in _clean(result.output)


def test_bad_window_is_rejected_locally(runner):
    result = runner.invoke(mod.app, ["next-actions", "--window", "2w"])
    assert result.exit_code == 1
