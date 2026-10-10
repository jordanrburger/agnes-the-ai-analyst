from __future__ import annotations

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg


@pytest.fixture
def engine(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    return pg_engine_with_schema


def _queued(engine):
    with engine.begin() as conn:
        return conn.execute(
            sa.text("SELECT count(*) FROM jobs WHERE kind = 'corporate-memory-improve' AND status = 'queued'")
        ).scalar_one()


def test_a_second_direct_enqueue_while_one_is_queued_adds_nothing(engine):
    from app.worker.kinds_corporate_memory import enqueue_direct_improvement

    assert enqueue_direct_improvement() is True
    assert enqueue_direct_improvement() is False
    assert _queued(engine) == 1


def test_a_direct_enqueue_after_the_queued_job_ran_queues_again(engine):
    from app.worker.kinds_corporate_memory import enqueue_direct_improvement

    enqueue_direct_improvement()
    with engine.begin() as conn:
        conn.execute(sa.text("UPDATE jobs SET status = 'running' WHERE kind = 'corporate-memory-improve'"))
    enqueue_direct_improvement()
    assert _queued(engine) == 1
