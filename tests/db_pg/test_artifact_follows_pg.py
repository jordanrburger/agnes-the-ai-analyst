from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from tests.db_pg.test_artifacts_pg import _mk, _upgrade

NOW = datetime(2026, 10, 13, 8, 0, tzinfo=UTC)


@pytest.fixture
def follows(pg_engine):
    _upgrade(pg_engine)
    with pg_engine.begin() as conn:
        for uid in ("u1", "u2"):
            conn.execute(
                sa.text("INSERT INTO users (id, email, created_at) VALUES (:id, :e, now()) ON CONFLICT DO NOTHING"),
                {"id": uid, "e": f"{uid}@example.com"},
            )
    from src.repositories.artifact_follows_pg import ArtifactFollowsPgRepository
    from src.repositories.artifacts_pg import ArtifactsPgRepository

    artifact = _mk(ArtifactsPgRepository(pg_engine))
    return ArtifactFollowsPgRepository(pg_engine), artifact["id"], pg_engine


def _upsert(repo, engine, artifact_id, source, *, now=NOW, expires_at=None, user_id="u2", state="active"):
    with engine.begin() as conn:
        return repo.upsert(
            conn,
            user_id=user_id,
            artifact_id=artifact_id,
            source=source,
            expires_at=expires_at,
            now=now,
            state=state,
        )


def test_follow_upsert_keeps_strongest_source_and_clears_open_expiry(follows):
    repo, artifact_id, engine = follows
    opened = _upsert(repo, engine, artifact_id, "open", expires_at=NOW + timedelta(days=14))
    assert opened["source"] == "open" and opened["expires_at"] == NOW + timedelta(days=14)

    commented = _upsert(repo, engine, artifact_id, "comment", now=NOW + timedelta(hours=1))
    assert commented["source"] == "comment" and commented["expires_at"] is None

    reopened = _upsert(
        repo, engine, artifact_id, "open", now=NOW + timedelta(hours=2), expires_at=NOW + timedelta(days=15)
    )
    assert reopened["source"] == "comment" and reopened["expires_at"] is None


def test_suppressed_follow_is_not_recreated(follows):
    repo, artifact_id, engine = follows
    _upsert(repo, engine, artifact_id, "comment")
    with engine.begin() as conn:
        assert repo.set_state(conn, user_id="u2", artifact_id=artifact_id, state="suppressed", now=NOW)

    again = _upsert(repo, engine, artifact_id, "reply", now=NOW + timedelta(hours=1))
    assert again["state"] == "suppressed" and again["source"] == "comment"
    with engine.connect() as conn:
        assert repo.count_active(conn, "u2", NOW + timedelta(hours=1)) == 0


def test_manual_follow_clears_suppression(follows):
    repo, artifact_id, engine = follows
    _upsert(repo, engine, artifact_id, "comment")
    with engine.begin() as conn:
        repo.set_state(conn, user_id="u2", artifact_id=artifact_id, state="suppressed", now=NOW)

    later = NOW + timedelta(hours=1)
    manual = _upsert(repo, engine, artifact_id, "manual", now=later)
    assert manual["state"] == "active" and manual["source"] == "manual"
    assert manual["created_at"] == later
    assert [row["artifact_id"] for row in repo.list_for_user("u2", now=later, states=("active",))] == [artifact_id]
