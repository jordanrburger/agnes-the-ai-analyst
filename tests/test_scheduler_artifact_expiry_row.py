"""The ``artifacts-expiry-reminders`` enqueue row and worker kind (spec
2026-09-26 §1 "Scheduling and delivery")."""

from __future__ import annotations

_ROW = "artifacts-expiry-reminders"


def test_row_present_on_postgres_every_15_minutes(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    from services.scheduler.__main__ import _ENQUEUE_BODIES, build_jobs

    row = next(j for j in build_jobs() if j[0] == _ROW)
    assert row[1] == "every 15m"
    assert row[2] == "/api/jobs" and row[3] == "POST" and row[5] == _ENQUEUE_BODIES[_ROW]
    assert _ENQUEUE_BODIES[_ROW] == {"kind": _ROW, "idempotency_key": _ROW}


def test_row_absent_on_duckdb(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    from services.scheduler.__main__ import build_jobs

    assert _ROW not in {j[0] for j in build_jobs()}


def test_kind_is_registered_on_the_light_lane():
    from app.worker.kinds import register_all_kinds
    from app.worker.registry import JOB_KINDS, LIGHT_LANE

    register_all_kinds()
    assert JOB_KINDS[_ROW].lane == LIGHT_LANE


def test_handler_skips_on_duckdb(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    from app.worker.kinds_artifact_expiry import run_expiry_reminders

    assert run_expiry_reminders({}) == {"status": "skipped", "reason": "requires_postgres_backend"}


def test_handler_skips_with_artifacts_off(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": False})
    from app.worker.kinds_artifact_expiry import run_expiry_reminders

    assert run_expiry_reminders({}) == {"status": "skipped", "reason": "artifacts_disabled"}
