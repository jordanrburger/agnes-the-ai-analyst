from __future__ import annotations

_ROW = "activity-prewarm"


def test_row_present_on_postgres_every_five_minutes(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    from services.scheduler.__main__ import _ENQUEUE_BODIES, build_jobs

    row = next(j for j in build_jobs() if j[0] == _ROW)
    assert row[1] == "every 5m"
    assert row[2] == "/api/jobs" and row[3] == "POST" and row[5] == _ENQUEUE_BODIES[_ROW]
    assert _ENQUEUE_BODIES[_ROW] == {"kind": _ROW, "idempotency_key": _ROW}


def test_row_absent_without_postgres(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    from services.scheduler.__main__ import build_jobs

    assert _ROW not in {j[0] for j in build_jobs()}


def test_handler_runs_the_prewarm(monkeypatch):
    from app.worker import kinds

    monkeypatch.setattr("app.services.activity_summary.prewarm_activity_cache", lambda: {"attempted": 0})
    assert kinds._run_activity_prewarm({}) == {"attempted": 0}
