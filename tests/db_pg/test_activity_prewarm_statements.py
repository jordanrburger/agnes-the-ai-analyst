from __future__ import annotations

import pytest
from sqlalchemy import event

from app import switches
from app.coordination.factory import reset_coordination_for_tests
from app.services import activity_summary as act
from app.services.activity_summary import PERIOD_DAYS_CHOICES
from src.db_pg import get_engine
from src.repositories import users_repo

INSTANCE_WIDE_READS = ("shared_keys AS", "COUNT(DISTINCT CASE WHEN source IN")


def _instance_wide_reads(period_days: int) -> list[str]:
    statements: list[str] = []
    engine = get_engine()

    def _capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(" ".join(statement.split()))

    event.listen(engine, "before_cursor_execute", _capture)
    try:
        act.build_activity_leaderboard("viewer", period_days)
        act.build_activity_skills(period_days)
    finally:
        event.remove(engine, "before_cursor_execute", _capture)
    return [s for s in statements if any(marker in s for marker in INSTANCE_WIDE_READS)]


def test_first_summary_after_one_prewarm_tick_reads_nothing_instance_wide(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("statement capture is measured on the Postgres engine")
    monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name == "activity_skills" else real(name))
    users_repo().create(id="viewer", email="viewer@test.com", name="viewer")

    reset_coordination_for_tests()
    unwarmed = _instance_wide_reads(30)
    assert len(unwarmed) >= 2

    reset_coordination_for_tests()
    act.prewarm_activity_cache()

    reads = {days: _instance_wide_reads(days) for days in PERIOD_DAYS_CHOICES}

    assert reads == {days: [] for days in PERIOD_DAYS_CHOICES}
