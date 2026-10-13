from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.db_pg.test_artifacts_api_pg import _skip_unless_pg

pytestmark = pytest.mark.pg_only

KEY = "example-preview"


def _repo():
    from src.repositories import ui_preview_feedback_repo

    return ui_preview_feedback_repo()


def _engine():
    from src.db_pg import get_engine

    return get_engine()


def test_visit_counts_new_day_once(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    repo = _repo()
    assert repo.record_visit(KEY, "u1")["visit_days"] == 1
    assert repo.record_visit(KEY, "u1")["visit_days"] == 1
    with _engine().begin() as conn:
        conn.execute(sa.text("UPDATE ui_preview_feedback SET last_seen_at = last_seen_at - interval '2 days'"))
    assert repo.record_visit(KEY, "u1")["visit_days"] == 2
    assert repo.record_visit(KEY, "u1")["visit_days"] == 2


def test_feedback_does_not_consume_the_next_day_visit(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    repo = _repo()
    repo.record_visit(KEY, "u1")
    with _engine().begin() as conn:
        conn.execute(sa.text("UPDATE ui_preview_feedback SET last_seen_at = last_seen_at - interval '1 day'"))
    repo.set_feedback(KEY, "u1", 1, None)
    assert repo.record_visit(KEY, "u1")["visit_days"] == 2


def test_feedback_upsert_replaces_vote(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    repo = _repo()
    repo.record_visit(KEY, "u1")
    first = repo.set_feedback(KEY, "u1", 1, "nice")
    assert first["vote"] == 1 and first["comment"] == "nice"
    second = repo.set_feedback(KEY, "u1", -1, None)
    assert second["vote"] == -1 and second["comment"] is None
    assert second["visit_days"] == 1
    assert repo.get(KEY, "u1")["vote"] == -1
    assert repo.get(KEY, "nobody") is None
    with _engine().connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM ui_preview_feedback")).scalar_one() == 1


def test_admin_summary_counts_and_limit(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    repo = _repo()
    repo.record_visit(KEY, "viewer-only")
    repo.set_feedback(KEY, "admin1", 1, "first")
    repo.set_feedback(KEY, "analyst1", -1, "second")
    repo.set_feedback(KEY, "u3", 1, None)
    repo.record_visit("other-key", "u9")
    with _engine().begin() as conn:
        conn.execute(sa.text("UPDATE ui_preview_feedback SET visit_days = 3 WHERE user_id = 'admin1'"))
    summary = repo.summary(KEY)
    assert (summary["visitors"], summary["returning"], summary["up"], summary["down"]) == (4, 1, 2, 1)
    assert [c["comment"] for c in summary["comments"]] == ["second", "first"]
    assert summary["comments"][0]["name"] == "Analyst"
    assert len(repo.summary(KEY, limit=1)["comments"]) == 1
