from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def engine(pg_engine):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)
    return pg_engine


def _suggestion(engine, sid, status="pending", age_days=0):
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO authoring_suggestions (id, domain, payload, status, created_at) "
                "VALUES (:id, 'marketplace', CAST('{\"name\": \"n\"}' AS JSONB), :st, now() - make_interval(days => :d))"
            ),
            {"id": sid, "st": status, "d": age_days},
        )


def test_waiting_since_returns_newest_first_within_the_limit(engine):
    from src.repositories.admin_queue_items_pg import AdminQueueItemsPgRepository

    repo = AdminQueueItemsPgRepository(engine)
    _suggestion(engine, "old", age_days=10)
    _suggestion(engine, "mid", age_days=2)
    _suggestion(engine, "new", age_days=0)
    _suggestion(engine, "done", status="approved")
    since = datetime.now(UTC) - timedelta(days=5)
    rows = repo.waiting_since("studio_suggestions", since, limit=10)
    assert [r["id"] for r in rows] == ["new", "mid"]
    assert [r["id"] for r in repo.waiting_since("studio_suggestions", since, limit=1)] == ["new"]
    assert repo.waiting_before("studio_suggestions", since) == 1


def test_states_reports_whether_each_item_still_waits(engine):
    from src.repositories.admin_queue_items_pg import AdminQueueItemsPgRepository

    repo = AdminQueueItemsPgRepository(engine)
    _suggestion(engine, "a")
    _suggestion(engine, "b", status="rejected")
    states = repo.states("studio_suggestions", ["a", "b", "missing"])
    assert states["a"]["waiting"] is True
    assert states["b"]["waiting"] is False and states["b"]["state"] == "rejected"
    assert "missing" not in states
    assert repo.states("studio_suggestions", []) == {}


def test_an_unknown_queue_is_refused(engine):
    from src.repositories.admin_queue_items_pg import AdminQueueItemsPgRepository

    with pytest.raises(ValueError):
        AdminQueueItemsPgRepository(engine).waiting_before("nope", datetime.now(UTC))


def test_the_cutoff_is_set_on_first_call_and_never_moves(engine):
    from src.repositories.admin_queue_notification_state_pg import AdminQueueNotificationStatePgRepository

    repo = AdminQueueNotificationStatePgRepository(engine)
    assert repo.cutoffs() == {}
    first = repo.ensure_cutoff("memory_items")
    assert repo.ensure_cutoff("memory_items") == first
    repo.set_count("memory_items", 4)
    assert repo.cutoffs() == {"memory_items": first}
    assert repo.counts() == {"memory_items": 4}


def test_a_queue_with_an_existing_count_gets_its_cutoff_without_losing_the_count(engine):
    from src.repositories.admin_queue_notification_state_pg import AdminQueueNotificationStatePgRepository

    repo = AdminQueueNotificationStatePgRepository(engine)
    repo.set_count("issue_reports", 7)
    repo.ensure_cutoff("issue_reports")
    assert repo.counts() == {"issue_reports": 7}
    assert "issue_reports" in repo.cutoffs()
