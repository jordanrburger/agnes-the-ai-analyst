"""CLI: `agnes admin process restart|restarts` (spec 2026-09-29).

Mocked transport — asserts the request each command sends and how it renders
the answers the server gives (202, 429 cooldown, 501 on DuckDB). The routes
themselves are proven in ``tests/test_process_restart.py`` and, on Postgres,
``tests/db_pg/test_process_restart_requests_pg.py``.
"""

from __future__ import annotations

import json
import re
from unittest.mock import MagicMock

import pytest

import cli.commands.admin_process as mod
from cli.commands.admin import admin_app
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


def _created(target="scheduler", lane=None, affects=False):
    return {
        "request": {
            "id": 7,
            "target": target,
            "lane": lane,
            "requested_by": "admin1",
            "requested_at": "2026-09-29T10:00:00+00:00",
            "acks": [],
        },
        "affects_serving_process": affects,
    }


def test_restart_posts_target_and_lane(monkeypatch, runner):
    post = MagicMock(return_value=_resp(202, _created("worker", "extraction")))
    monkeypatch.setattr(mod, "api_post", post)
    result = runner.invoke(admin_app, ["process", "restart", "worker", "--lane", "extraction", "--yes"])
    assert result.exit_code == 0, result.output
    post.assert_called_once_with("/api/admin/processes/restart", json={"target": "worker", "lane": "extraction"})
    assert "Restart requested (id 7)" in _clean(result.output)


def test_restart_asks_for_confirmation(monkeypatch, runner):
    post = MagicMock(return_value=_resp(202, _created()))
    monkeypatch.setattr(mod, "api_post", post)
    result = runner.invoke(admin_app, ["process", "restart", "scheduler"], input="n\n")
    assert result.exit_code != 0
    post.assert_not_called()


def test_restart_warns_when_the_serving_process_restarts(monkeypatch, runner):
    monkeypatch.setattr(mod, "api_post", MagicMock(return_value=_resp(202, _created("api", affects=True))))
    result = runner.invoke(admin_app, ["process", "restart", "api", "--yes"])
    assert result.exit_code == 0
    assert "unavailable briefly" in _clean(result.output)


def test_restart_json(monkeypatch, runner):
    monkeypatch.setattr(mod, "api_post", MagicMock(return_value=_resp(202, _created())))
    result = runner.invoke(admin_app, ["process", "restart", "scheduler", "--yes", "--json"])
    assert json.loads(result.output)["request"]["id"] == 7


@pytest.mark.parametrize(
    "argv",
    [
        ["process", "restart", "postgres", "--yes"],
        ["process", "restart", "api", "--lane", "heavy", "--yes"],
        ["process", "restart", "worker", "--lane", "bogus", "--yes"],
    ],
)
def test_restart_rejects_bad_arguments_locally(monkeypatch, runner, argv):
    post = MagicMock()
    monkeypatch.setattr(mod, "api_post", post)
    result = runner.invoke(admin_app, argv)
    assert result.exit_code == 2
    post.assert_not_called()


def test_restart_cooldown_message(monkeypatch, runner):
    body = {
        "detail": {
            "error": "restart_cooldown",
            "message": "A restart of scheduler was requested less than 120s ago.",
            "retry_after_seconds": 42,
        }
    }
    monkeypatch.setattr(mod, "api_post", MagicMock(return_value=_resp(429, body)))
    result = runner.invoke(admin_app, ["process", "restart", "scheduler", "--yes"])
    assert result.exit_code == 1
    assert "Try again in 42s" in _clean(result.output)


def test_restart_on_duckdb_explains_the_host_alternative(monkeypatch, runner):
    body = {"detail": "process restart requires Postgres", "error": "requires_postgres_backend"}
    monkeypatch.setattr(mod, "api_post", MagicMock(return_value=_resp(501, body)))
    result = runner.invoke(admin_app, ["process", "restart", "scheduler", "--yes"])
    assert result.exit_code == 1
    assert "docker compose restart" in _clean(result.output)


def test_restarts_lists_requests_and_acks(monkeypatch, runner):
    body = {
        "requests": [
            {
                "id": 7,
                "target": "worker",
                "lane": "extraction",
                "requested_by": "admin1",
                "requested_at": "2026-09-29T10:00:00+00:00",
                "acks": [
                    {
                        "process_id": "worker-1:1",
                        "roles": ["worker"],
                        "lanes": ["extraction"],
                        "outcome": "restarting",
                        "acknowledged_at": "2026-09-29T10:00:05+00:00",
                    }
                ],
            },
            {
                "id": 6,
                "target": "scheduler",
                "lane": None,
                "requested_by": "admin1",
                "requested_at": "2026-09-29T09:00:00+00:00",
                "acks": [],
            },
        ],
        "this_process": {"process_id": "app:1", "roles": ["api"], "lanes": [], "all_in_one": False, "supervised": True},
        "targets": ["scheduler", "worker", "api", "gateway"],
        "worker_lanes": ["heavy", "light", "extraction"],
        "cooldown_seconds": 120,
    }
    get = MagicMock(return_value=_resp(200, body))
    monkeypatch.setattr(mod, "api_get", get)
    result = runner.invoke(admin_app, ["process", "restarts", "--limit", "5"])
    assert result.exit_code == 0, result.output
    get.assert_called_once_with("/api/admin/processes/restarts", params={"limit": 5})
    out = _clean(result.output)
    assert "#7  worker/extraction" in out
    assert "restarting: worker-1:1" in out
    assert "(no process has answered yet)" in out
