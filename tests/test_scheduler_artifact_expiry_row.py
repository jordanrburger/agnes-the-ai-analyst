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


def test_kind_is_registered_on_the_light_lane():
    from app.worker.kinds import register_all_kinds
    from app.worker.registry import JOB_KINDS, LIGHT_LANE

    register_all_kinds()
    assert JOB_KINDS[_ROW].lane == LIGHT_LANE


def test_access_ends_row_present_on_postgres_every_5_minutes(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    from services.scheduler.__main__ import _ENQUEUE_BODIES, build_jobs

    name = "artifacts-access-ends"
    row = next(j for j in build_jobs() if j[0] == name)
    assert row[1] == "every 5m"
    assert row[5] == _ENQUEUE_BODIES[name] == {"kind": name, "idempotency_key": name}


def test_access_ends_kind_is_registered_on_the_light_lane():
    from app.worker.kinds import register_all_kinds
    from app.worker.registry import JOB_KINDS, LIGHT_LANE

    register_all_kinds()
    assert JOB_KINDS["artifacts-access-ends"].lane == LIGHT_LANE
