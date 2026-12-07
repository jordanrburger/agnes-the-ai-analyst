from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from app.worker import kinds_usage_days as job
from src.repositories.usage_days_pg import FAMILIES, UsageDaysPgRepository
from src.repositories.usage_pg import UsagePgRepository

KINDS = {"usage-days-apply": "every 1m", "usage-days-build": "every 5m", "usage-days-check": "daily 03:20"}


@pytest.fixture
def days(pg_engine_with_schema, monkeypatch) -> UsageDaysPgRepository:
    repo = UsageDaysPgRepository(pg_engine_with_schema)
    monkeypatch.setattr(job, "usage_days_repo", lambda: repo)
    monkeypatch.setattr(job, "use_pg", lambda: True)
    return repo


def _seed(engine) -> None:
    now = datetime.now(UTC) - timedelta(minutes=5)
    usage = UsagePgRepository(engine)
    for n, (user, ago) in enumerate((("u1", 0), ("u1", 3), ("u2", 12), (None, 1))):
        started = now - timedelta(days=ago)
        usage.upsert_summary(
            {
                "session_file": f"{user or 'legacy'}/{n}.jsonl",
                "session_id": str(n),
                "username": user or "legacy",
                "user_id": user,
                "started_at": started,
                "ended_at": started + timedelta(minutes=30),
                "active_seconds": 60 * (n + 1),
                "user_messages": n + 1,
                "primary_model": "claude-sonnet-5",
                "input_tokens": 100 * (n + 1),
                "output_tokens": 10,
            },
            processor_version=13,
        )
    with engine.begin() as conn:
        for n in range(6):
            conn.execute(
                sa.text(
                    "INSERT INTO usage_events (id, session_id, session_file, username, event_type, source, "
                    "occurred_at, processor_version, user_id, skill_name) "
                    "VALUES (:id, 's', 's.jsonl', 'u1', 'tool_use', 'claude_code', :at, 1, 'u1', :skill)"
                ),
                {"id": f"e{n}", "at": now - timedelta(days=n), "skill": "alpha" if n % 2 else None},
            )


def _pending(engine) -> int:
    with engine.connect() as conn:
        return int(conn.execute(sa.text("SELECT count(*) FROM usage_days_pending")).scalar() or 0)


def test_apply_job_drains_marks(pg_engine_with_schema, days):
    _seed(pg_engine_with_schema)
    assert _pending(pg_engine_with_schema) > 0
    result = job.run_usage_days_apply({})
    assert result["left"] == 0 and result["sessions"] == 4 and result["event_deltas"] == 9
    assert _pending(pg_engine_with_schema) == 0
    with pg_engine_with_schema.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM usage_session_days")).scalar() == 4


def test_build_job_completes_all_families(pg_engine_with_schema, days):
    _seed(pg_engine_with_schema)
    job.run_usage_days_apply({})
    for _ in range(3):
        job.run_usage_days_build({})
    assert all(days.ready(family) for family in FAMILIES)
    assert job.run_usage_days_build({}) == {"complete": True}


def test_check_job_marks_incomplete_on_drift(pg_engine_with_schema, days):
    _seed(pg_engine_with_schema)
    job.run_usage_days_apply({})
    for _ in range(3):
        job.run_usage_days_build({})
    assert job.run_usage_days_check({}) == dict.fromkeys(FAMILIES, "equal")
    today = datetime.now(UTC).date()
    with pg_engine_with_schema.begin() as conn:
        conn.execute(
            sa.text("UPDATE usage_activity_days SET input_tokens = input_tokens + 1 WHERE day = :d"), {"d": today}
        )
    assert job.run_usage_days_check({}) == dict.fromkeys(FAMILIES, "equal")
    with pg_engine_with_schema.begin() as conn:
        conn.execute(
            sa.text("UPDATE usage_activity_days SET input_tokens = input_tokens + 1 WHERE day = :d"),
            {"d": today - timedelta(days=3)},
        )
    checked = job.run_usage_days_check({})
    assert checked["activity"] and checked["activity"] != "equal"
    assert checked["sessions"] == checked["events"] == "equal"
    assert not days.ready("activity")
    assert days.ready("sessions") and days.ready("events")
    assert job.run_usage_days_build({}) == {"waiting": {"activity": f"failed:{today.isoformat()}"}}
    assert not days.ready("activity")


def test_jobs_skip_off_postgres(monkeypatch):
    monkeypatch.setattr(job, "use_pg", lambda: False)
    for run in (job.run_usage_days_apply, job.run_usage_days_build, job.run_usage_days_check):
        assert run({}) == {"skipped": "not_postgres"}


def test_jobs_are_registered_and_scheduled(monkeypatch):
    from app.worker import kinds
    from app.worker.registry import JOB_KINDS, LIGHT_LANE
    from services.scheduler.__main__ import _ENQUEUE_BODIES, build_jobs
    from src.audit_posture import JOB_POSTURE

    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    kinds.register_all_kinds()
    rows = {j[0]: j for j in build_jobs()}
    for kind, cadence in KINDS.items():
        assert JOB_KINDS[kind].lane == LIGHT_LANE
        assert rows[kind][1] == cadence
        assert rows[kind][5] == _ENQUEUE_BODIES[kind] == {"kind": kind, "idempotency_key": kind}
        assert JOB_POSTURE[kind] == "job.run"


def test_check_job_changes_nothing_when_only_coverage_is_missing(pg_engine_with_schema, days, monkeypatch):
    _seed(pg_engine_with_schema)
    job.run_usage_days_apply({})
    for _ in range(3):
        job.run_usage_days_build({})
    started = datetime.now(UTC) - timedelta(days=3)
    UsagePgRepository(pg_engine_with_schema).upsert_summary(
        {
            "session_file": "u1/late.jsonl",
            "session_id": "late",
            "username": "u1",
            "user_id": "u1",
            "started_at": started,
            "ended_at": started,
            "user_messages": 1,
            "primary_model": "claude-sonnet-5",
            "input_tokens": 5,
        },
        processor_version=13,
    )
    monkeypatch.setattr(days, "drain_pending", lambda: {"left": 0})
    checked = job.run_usage_days_check({})
    assert checked["activity"] == checked["sessions"] == "pending" and checked["events"] == "equal"
    assert all(days.ready(family) for family in FAMILIES)
