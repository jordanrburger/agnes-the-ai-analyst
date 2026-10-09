"""The FastAPI startup hook schedules cache warmup."""

from unittest.mock import patch

import pytest


@pytest.mark.parametrize(
    ("worker_enabled", "expected_calls"),
    [
        pytest.param(True, 1, id="worker_role"),
        pytest.param(False, 0, id="web_only_role"),
    ],
)
def test_startup_handler_calls_warmup_scheduler(seeded_app_fresh, monkeypatch, worker_enabled, expected_calls):
    from app.roles import Role

    monkeypatch.setattr("app.roles.role_enabled", lambda role: worker_enabled or role is not Role.WORKER)
    with patch("app.api.cache_warmup.maybe_schedule_startup_warmup") as spy, seeded_app_fresh["client"]:
        pass
    assert spy.call_count == expected_calls


def test_health_check_succeeds_immediately(seeded_app):
    """/api/health doesn't await warmup; readiness is fire-and-forget."""
    c = seeded_app["client"]
    r = c.get("/api/health")
    assert r.status_code == 200
