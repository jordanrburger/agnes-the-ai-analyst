"""``chat_message_feedback`` — the chat turn thumbs signal, on Postgres.

PG-side by necessity: ``chat_message_feedback`` is a Postgres-only table (A3
PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"), matching
``tests/db_pg/test_semantic_feedback_pg.py``'s PG-only shape.

Design: ``docs/superpowers/specs/2026-09-08-llm-observability-design.md``
§3.5, §3.7; plan: ``docs/superpowers/plans/2026-09-08-llm-observability.md``
Task 6.
"""

from __future__ import annotations

from datetime import UTC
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

    # `chat_message_feedback.session_id` is a real FK since migration 0130
    # (ON DELETE CASCADE — a rating must not outlive its conversation), so
    # the session these rows hang off has to exist. It did not before, which
    # only worked because nothing enforced the reference.
    import sqlalchemy as sa

    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO chat_sessions (id, user_email, surface, started_at, message_count, archived) "
                "VALUES ('s1', 'u@x.com', 'web', now(), 0, FALSE) ON CONFLICT (id) DO NOTHING"
            )
        )

    from src.repositories.chat_message_feedback_pg import ChatMessageFeedbackPgRepository

    return ChatMessageFeedbackPgRepository(pg_engine)


def test_upsert_is_one_row_per_turn_and_user(repo):
    a = repo.upsert(session_id="s1", turn_id="t1", user_id="u1", verdict="down", comment="wrong number")
    b = repo.upsert(session_id="s1", turn_id="t1", user_id="u1", verdict="up", comment=None)
    assert a["id"] == b["id"] and b["verdict"] == "up" and b["comment"] is None
    assert b["updated_at"] >= a["created_at"]
    repo.upsert(session_id="s1", turn_id="t1", user_id="u2", verdict="down")
    assert len(repo.list_feedback()) == 2
    assert [r["user_id"] for r in repo.list_feedback(verdict="down")] == ["u2"]
    assert repo.get("t1", "u1")["verdict"] == "up" and repo.get("t1", "nobody") is None


def test_upsert_stores_the_message_id(repo):
    row = repo.upsert(session_id="s1", turn_id="t1", user_id="u1", verdict="up", message_id="msg_1")
    assert row["message_id"] == "msg_1"


def test_list_feedback_since_filters_by_created_at(repo):
    from datetime import datetime, timedelta

    repo.upsert(session_id="s1", turn_id="t1", user_id="u1", verdict="up")
    future = datetime.now(UTC) + timedelta(minutes=1)
    assert repo.list_feedback(since=future) == []


def test_prune_older_than(repo):
    from datetime import datetime, timedelta

    import sqlalchemy as sa

    repo.upsert(session_id="s1", turn_id="t1", user_id="u1", verdict="up")
    old = datetime.now(UTC) - timedelta(days=40)
    with repo._engine.begin() as conn:
        conn.execute(sa.text("UPDATE chat_message_feedback SET created_at = :old, updated_at = :old"), {"old": old})
    assert repo.prune_older_than(30) == 1
    assert repo.list_feedback() == []


def test_a_verdict_revised_today_survives_retention_and_shows_in_the_recent_window(repo):
    """Review finding: `upsert` keeps the original `created_at` when someone
    changes their mind, so a clock on `created_at` would delete a comment
    written today because the FIRST thumb on that turn was old -- and the
    recent-feedback window would never show the revision."""
    from datetime import datetime, timedelta

    import sqlalchemy as sa

    repo.upsert(session_id="s1", turn_id="t1", user_id="u1", verdict="up")
    old = datetime.now(UTC) - timedelta(days=40)
    with repo._engine.begin() as conn:
        conn.execute(sa.text("UPDATE chat_message_feedback SET created_at = :old, updated_at = :old"), {"old": old})

    # Same (turn, user): an UPDATE, keeping created_at and refreshing updated_at.
    repo.upsert(session_id="s1", turn_id="t1", user_id="u1", verdict="down", comment="actually wrong")

    assert repo.prune_older_than(30) == 0, "a comment revised today is not 40 days old"
    recent = repo.list_feedback(since=datetime.now(UTC) - timedelta(days=1))
    assert [r["verdict"] for r in recent] == ["down"]


def test_a_thumb_defaults_to_the_user_source(repo):
    row = repo.upsert(session_id="s1", turn_id="t1", user_id="u1", verdict="up")
    assert row["source"] == "user"
    assert row["external_ref"] is None


def test_an_external_outcome_is_labelled_and_idempotent_per_kind(repo):
    """Migration 0152: the outcome endpoint files one row per (turn, kind)
    under ``user_id='external:<kind>'``; a re-report updates it."""
    a = repo.upsert(
        session_id="s1",
        turn_id="t1",
        user_id="external:pr_merged",
        verdict="up",
        comment="https://example.com/pr/1",
        source="external_outcome",
        external_ref="https://example.com/pr/1",
    )
    b = repo.upsert(
        session_id="s1",
        turn_id="t1",
        user_id="external:pr_merged",
        verdict="up",
        comment="merged",
        source="external_outcome",
        external_ref="https://example.com/pr/1",
    )
    assert a["id"] == b["id"]
    assert b["source"] == "external_outcome" and b["external_ref"] == "https://example.com/pr/1"
    # The admin feedback queue labels it rather than hiding it.
    queued = repo.list_feedback()
    assert [(r["user_id"], r["source"]) for r in queued] == [("external:pr_merged", "external_outcome")]
    assert repo.list_for_sessions(["s1"])["s1"][0]["source"] == "external_outcome"


def test_an_unknown_source_is_refused(repo):
    with pytest.raises(ValueError):
        repo.upsert(session_id="s1", turn_id="t1", user_id="u1", verdict="up", source="robot")


def test_the_database_itself_refuses_an_unknown_source(repo, pg_engine):
    import sqlalchemy as sa

    with pytest.raises(sa.exc.IntegrityError), pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO chat_message_feedback (id, session_id, turn_id, user_id, verdict, source) "
                "VALUES ('f1', 's1', 't1', 'u1', 'up', 'robot')"
            )
        )
