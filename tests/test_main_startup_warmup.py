"""The FastAPI startup hook schedules cache warmup."""

from unittest.mock import patch


def test_health_check_succeeds_immediately(seeded_app):
    """/api/health doesn't await warmup; readiness is fire-and-forget."""
    c = seeded_app["client"]
    r = c.get("/api/health")
    assert r.status_code == 200
