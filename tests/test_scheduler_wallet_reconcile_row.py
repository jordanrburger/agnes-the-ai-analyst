from __future__ import annotations

_ROW = "wallet-reconcile"


def test_row_present_on_postgres_every_minute(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    from services.scheduler.__main__ import _ENQUEUE_BODIES, build_jobs

    row = next(j for j in build_jobs() if j[0] == _ROW)
    assert row[1] == "every 1m"
    assert row[2] == "/api/jobs" and row[3] == "POST" and row[5] == _ENQUEUE_BODIES[_ROW]
    assert _ENQUEUE_BODIES[_ROW] == {"kind": _ROW, "idempotency_key": _ROW}


def test_row_absent_on_duckdb(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    from services.scheduler.__main__ import build_jobs

    assert _ROW not in {j[0] for j in build_jobs()}


def test_kind_is_registered_on_the_light_lane_without_retry():
    from app.worker.kinds import register_all_kinds
    from app.worker.registry import JOB_KINDS, LIGHT_LANE

    register_all_kinds()
    assert JOB_KINDS[_ROW].lane == LIGHT_LANE
    assert JOB_KINDS[_ROW].retry_in_seconds is None


def test_handler_skips_on_duckdb(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    from app.worker.kinds_wallet_reconcile import run_wallet_reconcile

    assert run_wallet_reconcile({}) == {"status": "skipped", "reason": "requires_postgres_backend"}
