from __future__ import annotations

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


def test_waiting_items_returns_newest_first_within_the_limit_and_skips_excluded(engine):
    from src.repositories.admin_queue_items_pg import AdminQueueItemsPgRepository

    repo = AdminQueueItemsPgRepository(engine)
    _suggestion(engine, "old", age_days=10)
    _suggestion(engine, "mid", age_days=2)
    _suggestion(engine, "new", age_days=0)
    _suggestion(engine, "done", status="approved")
    assert repo.waiting_ids("studio_suggestions") == {"old", "mid", "new"}
    rows = repo.waiting_items("studio_suggestions", exclude_ids=["old"], limit=10)
    assert [r["id"] for r in rows] == ["new", "mid"]
    assert [r["id"] for r in repo.waiting_items("studio_suggestions", exclude_ids=[], limit=1)] == ["new"]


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
        AdminQueueItemsPgRepository(engine).waiting_ids("nope")


def test_a_rollout_records_the_marker_and_backlog_once_and_a_reset_forgets_both(engine):
    from src.repositories.admin_queue_notification_state_pg import AdminQueueNotificationStatePgRepository

    repo = AdminQueueNotificationStatePgRepository(engine)
    assert repo.cutoffs() == {}
    repo.start_rollout("studio_suggestions", ["a", "b"])
    marker = repo.cutoffs()["studio_suggestions"]
    repo.start_rollout("studio_suggestions", ["c"])
    assert repo.cutoffs()["studio_suggestions"] == marker
    assert repo.backlog_ids("studio_suggestions") == {"c"}
    repo.start_rollout("studio_suggestions", ["a", "b"])
    repo.remove_backlog("studio_suggestions", ["a"])
    assert repo.backlog_ids("studio_suggestions") == {"b"}
    repo.reset_queue("studio_suggestions")
    assert repo.cutoffs() == {} and repo.backlog_ids("studio_suggestions") == set()


def test_a_queue_with_an_existing_count_keeps_it_through_a_rollout(engine):
    from src.repositories.admin_queue_notification_state_pg import AdminQueueNotificationStatePgRepository

    repo = AdminQueueNotificationStatePgRepository(engine)
    repo.set_count("issue_reports", 7)
    repo.start_rollout("issue_reports", [])
    assert repo.counts() == {"issue_reports": 7}
    assert "issue_reports" in repo.cutoffs()


def test_only_one_run_holds_the_lock_at_a_time(engine):
    from src.repositories.admin_queue_notification_state_pg import AdminQueueNotificationStatePgRepository

    repo = AdminQueueNotificationStatePgRepository(engine)
    with repo.exclusive_run() as first:
        assert first is True
        with repo.exclusive_run() as second:
            assert second is False
    with repo.exclusive_run() as again:
        assert again is True
