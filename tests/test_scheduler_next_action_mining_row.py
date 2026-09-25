"""The ``next-action-mining`` enqueue row exists on Postgres only."""

from __future__ import annotations

_ROW = "next-action-mining"


def test_row_present_on_postgres(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    from services.scheduler.__main__ import _ENQUEUE_BODIES, _next_action_mining_schedule, build_jobs

    assert _next_action_mining_schedule() == "every 24h"
    row = next(j for j in build_jobs() if j[0] == _ROW)
    assert row[2] == "/api/jobs" and row[3] == "POST" and row[5] == _ENQUEUE_BODIES[_ROW]
    assert _ENQUEUE_BODIES[_ROW] == {"kind": _ROW, "idempotency_key": _ROW}


def test_row_absent_on_duckdb(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    from services.scheduler.__main__ import _next_action_mining_schedule, build_jobs

    assert _next_action_mining_schedule() is None
    assert _ROW not in {j[0] for j in build_jobs()}


def test_env_override_changes_the_cadence(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setenv("SCHEDULER_NEXT_ACTION_MINING_INTERVAL", "3600")
    from services.scheduler.__main__ import _next_action_mining_schedule

    assert _next_action_mining_schedule() == "every 1h"
