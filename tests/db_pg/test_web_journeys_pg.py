"""``web_journey_samples`` — client-side web-chat journey timings, on Postgres.

PG-side by necessity, not by preference: this is a Postgres-only table (A3
PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"), so Postgres
is the only backend on which any of this can run at all. There is no DuckDB
sibling to parametrize against, matching ``test_llm_calls_pg.py``'s PG-only
shape.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def repo(pg_engine):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)

    from src.repositories.web_journeys_pg import WebJourneysPgRepository

    return WebJourneysPgRepository(pg_engine)


def _sample(journey="chat_load", duration_ms=100.0, long_tasks=0, long_task_ms=0.0, layout_shift=0.0):
    return {
        "journey": journey,
        "duration_ms": duration_ms,
        "long_tasks": long_tasks,
        "long_task_ms": long_task_ms,
        "layout_shift": layout_shift,
    }


def test_record_inserts_all_samples(repo):
    assert repo.record([_sample(), _sample(journey="chat_new")]) == 2
    assert repo.record([]) == 0


def test_summary_computes_percentiles_per_journey(repo):
    # 10 samples at 100..1000ms so p50/p75/p95 land on recognizable values.
    repo.record([_sample(duration_ms=float(i * 100)) for i in range(1, 11)])
    since = datetime.now(UTC) - timedelta(days=1)
    rows = repo.summary(since)
    assert len(rows) == 1
    row = rows[0]
    assert row["journey"] == "chat_load"
    assert row["n"] == 10
    assert row["low_sample"] is False
    assert row["p50_ms"] == pytest.approx(550.0)
    assert row["p95_ms"] > row["p75_ms"] > row["p50_ms"]


def test_summary_flags_low_sample_journeys_with_null_percentiles(repo):
    repo.record([_sample(journey="chat_open") for _ in range(3)])
    since = datetime.now(UTC) - timedelta(days=1)
    rows = repo.summary(since)
    assert len(rows) == 1
    row = rows[0]
    assert row["n"] == 3
    assert row["low_sample"] is True
    assert row["p50_ms"] is None
    assert row["p95_ms"] is None


def test_summary_excludes_samples_before_since(repo):
    repo.record([_sample()])
    since = datetime.now(UTC) + timedelta(minutes=1)
    assert repo.summary(since) == []


def test_summary_reports_long_task_and_layout_shift_aggregates(repo):
    repo.record(
        [
            _sample(journey="chat_first_token", long_tasks=1, long_task_ms=60.0, layout_shift=0.01),
            _sample(journey="chat_first_token", long_tasks=3, long_task_ms=200.0, layout_shift=0.05),
            _sample(journey="chat_first_token", long_tasks=2, long_task_ms=120.0, layout_shift=0.02),
            _sample(journey="chat_first_token", long_tasks=0, long_task_ms=0.0, layout_shift=0.0),
            _sample(journey="chat_first_token", long_tasks=5, long_task_ms=300.0, layout_shift=0.08),
        ]
    )
    since = datetime.now(UTC) - timedelta(days=1)
    row = repo.summary(since)[0]
    assert row["low_sample"] is False
    assert row["long_tasks_mean"] == pytest.approx((1 + 3 + 2 + 0 + 5) / 5)
    assert row["long_task_ms_p95"] > 0
    assert row["layout_shift_p75"] > 0


def test_prune_older_than(repo):
    old_cutoff = datetime.now(UTC) - timedelta(days=100)
    repo.record([_sample()])
    # Backdate the row directly since `record()` always stamps "now".
    with repo._engine.begin() as conn:
        import sqlalchemy as sa

        conn.execute(sa.text("UPDATE web_journey_samples SET recorded_at = :ts"), {"ts": old_cutoff})
    repo.record([_sample()])
    assert repo.prune_older_than(90) == 1
    since = datetime.now(UTC) - timedelta(days=365)
    total_n = sum(r["n"] for r in repo.summary(since))
    assert total_n == 1
