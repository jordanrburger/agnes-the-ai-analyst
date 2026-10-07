from __future__ import annotations

import pytest

_ROW = "wallet-catalog-sync"


def _switch(monkeypatch, on: bool) -> None:
    monkeypatch.setattr("app.switches.switch_value", lambda name: on if name == "wallet" else None)


def test_row_present_hourly_on_postgres_with_the_wallet_on(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    _switch(monkeypatch, True)
    from services.scheduler.__main__ import _ENQUEUE_BODIES, build_jobs

    row = next(j for j in build_jobs() if j[0] == _ROW)
    assert row[1] == "every 1h"
    assert row[2] == "/api/jobs" and row[3] == "POST" and row[5] == _ENQUEUE_BODIES[_ROW]
    assert _ENQUEUE_BODIES[_ROW] == {"kind": _ROW, "idempotency_key": _ROW}


@pytest.mark.parametrize(("pg", "on"), [(True, False), (False, True)])
def test_row_absent_without_postgres_or_with_the_wallet_off(monkeypatch, pg, on):
    monkeypatch.setattr("src.repositories.use_pg", lambda: pg)
    _switch(monkeypatch, on)
    from services.scheduler.__main__ import build_jobs

    assert _ROW not in {j[0] for j in build_jobs()}


def test_kind_is_registered_on_the_light_lane_without_retry():
    from app.worker.kinds import register_all_kinds
    from app.worker.registry import JOB_KINDS, LIGHT_LANE

    register_all_kinds()
    assert JOB_KINDS[_ROW].lane == LIGHT_LANE
    assert JOB_KINDS[_ROW].retry_in_seconds is None


def test_job_posture_is_declared():
    from src.audit_posture import JOB_POSTURE

    assert JOB_POSTURE[_ROW] == "job.run"


def test_handler_skips_on_duckdb(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    from app.worker.kinds_wallet_catalog_sync import run_wallet_catalog_sync

    assert run_wallet_catalog_sync({}) == {"status": "skipped", "reason": "requires_postgres_backend"}
