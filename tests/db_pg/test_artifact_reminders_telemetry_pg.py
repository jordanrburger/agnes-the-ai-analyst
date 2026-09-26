"""Expiry-reminder outbox and usage-telemetry outbox — repository contract.

PG-side by necessity: every table here is Postgres-only (A3 PG-first
ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"). Pattern follows
``tests/db_pg/test_artifacts_pg.py``: a local fixture runs the Alembic
ladder to head against ``pg_engine`` and hands back the repository instance
directly.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from tests.db_pg.test_issue_reports_pg import REPO_ROOT  # same alembic bootstrap helper


def _upgrade(pg_engine) -> None:
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    command.upgrade(cfg, "head")


@pytest.fixture
def repo(pg_engine):
    _upgrade(pg_engine)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO users (id, email, created_at) VALUES ('u1', 'a@example.com', now())"),
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, created_at, updated_at) "
                "VALUES ('p1', 'p1', 'u1', 'T', now(), now())"
            )
        )

    from src.repositories.artifacts_pg import ArtifactsPgRepository

    return ArtifactsPgRepository(pg_engine)


# -- expiry notices ---------------------------------------------------


def test_insert_expiry_notice_returns_true_first_time(repo):
    with repo.engine.begin() as conn:
        inserted = repo.insert_expiry_notice(conn, "p1", 0, "expiring")
    assert inserted is True


def test_insert_expiry_notice_returns_false_on_conflict(repo):
    with repo.engine.begin() as conn:
        assert repo.insert_expiry_notice(conn, "p1", 0, "expiring") is True
    with repo.engine.begin() as conn:
        assert repo.insert_expiry_notice(conn, "p1", 0, "expiring") is False


def test_insert_expiry_notice_distinct_revision_or_phase_both_succeed(repo):
    with repo.engine.begin() as conn:
        assert repo.insert_expiry_notice(conn, "p1", 0, "expiring") is True
        assert repo.insert_expiry_notice(conn, "p1", 0, "expired") is True
        assert repo.insert_expiry_notice(conn, "p1", 1, "expiring") is True


def test_pending_expiry_notices_excludes_delivered(repo):
    with repo.engine.begin() as conn:
        repo.insert_expiry_notice(conn, "p1", 0, "expiring")
        repo.insert_expiry_notice(conn, "p1", 0, "expired")
    pending = repo.pending_expiry_notices(limit=10)
    assert {n["phase"] for n in pending} == {"expiring", "expired"}

    with repo.engine.begin() as conn:
        row = conn.execute(sa.text("SELECT id FROM artifact_expiry_notices WHERE phase = 'expiring'")).mappings().one()
        repo.mark_expiry_notice(conn, row["id"], delivered=True, error=None)

    pending = repo.pending_expiry_notices(limit=10)
    assert {n["phase"] for n in pending} == {"expired"}


def test_mark_expiry_notice_records_error_without_marking_delivered(repo):
    with repo.engine.begin() as conn:
        repo.insert_expiry_notice(conn, "p1", 0, "expiring")
        row = conn.execute(sa.text("SELECT id FROM artifact_expiry_notices WHERE phase = 'expiring'")).mappings().one()
        notice_id = row["id"]
    with repo.engine.begin() as conn:
        repo.mark_expiry_notice(conn, notice_id, delivered=False, error="smtp timeout")

    pending = repo.pending_expiry_notices(limit=10)
    assert len(pending) == 1
    assert pending[0]["last_error"] == "smtp timeout"
    assert pending[0]["delivered_at"] is None


def test_pending_expiry_notices_respects_limit(repo):
    with repo.engine.begin() as conn:
        repo.insert_expiry_notice(conn, "p1", 0, "expiring")
        repo.insert_expiry_notice(conn, "p1", 0, "expired")
    assert len(repo.pending_expiry_notices(limit=1)) == 1


# -- usage events -------------------------------------------------------


def test_append_usage_event_returns_id_and_persists(repo):
    now = datetime.now(UTC)
    event_id = repo.append_usage_event(
        None,
        event_name="artifact.opened",
        artifact_id="p1",
        data_mode="none",
        occurred_at=now,
        attributes={"role": "reader"},
    )
    assert event_id
    with repo.engine.connect() as conn:
        row = (
            conn.execute(
                sa.text(
                    "SELECT event_name, artifact_id, data_mode, attributes FROM artifact_usage_events WHERE id = :id"
                ),
                {"id": event_id},
            )
            .mappings()
            .one()
        )
    assert row["event_name"] == "artifact.opened"
    assert row["artifact_id"] == "p1"
    assert row["data_mode"] == "none"
    assert dict(row["attributes"]) == {"role": "reader"}


def test_append_usage_event_in_caller_transaction(repo):
    now = datetime.now(UTC)
    with repo.engine.begin() as conn:
        event_id = repo.append_usage_event(
            conn,
            event_name="artifact.commented",
            artifact_id="p1",
            data_mode=None,
            occurred_at=now,
            attributes=None,
        )
    with repo.engine.connect() as conn:
        count = conn.execute(
            sa.text("SELECT count(*) FROM artifact_usage_events WHERE id = :id"), {"id": event_id}
        ).scalar()
    assert count == 1


def test_due_usage_events_excludes_sent_and_deferred(repo):
    now = datetime.now(UTC)
    e1 = repo.append_usage_event(
        None, event_name="a", artifact_id="p1", data_mode=None, occurred_at=now, attributes=None
    )
    e2 = repo.append_usage_event(
        None, event_name="b", artifact_id="p1", data_mode=None, occurred_at=now, attributes=None
    )

    due = repo.due_usage_events(limit=10, now=now)
    assert {e["id"] for e in due} == {e1, e2}

    repo.mark_usage_events_sent([e1])
    due = repo.due_usage_events(limit=10, now=now)
    assert {e["id"] for e in due} == {e2}

    repo.defer_usage_events([e2], error="sink unreachable", next_at=now + timedelta(minutes=5))
    due = repo.due_usage_events(limit=10, now=now)
    assert due == []

    due_later = repo.due_usage_events(limit=10, now=now + timedelta(minutes=10))
    assert {e["id"] for e in due_later} == {e2}


def test_defer_usage_events_bumps_attempts_and_records_error(repo):
    now = datetime.now(UTC)
    e1 = repo.append_usage_event(
        None, event_name="a", artifact_id="p1", data_mode=None, occurred_at=now, attributes=None
    )
    repo.defer_usage_events([e1], error="boom", next_at=now + timedelta(minutes=1))
    with repo.engine.connect() as conn:
        row = (
            conn.execute(
                sa.text("SELECT attempts, last_error, next_attempt_at FROM artifact_usage_events WHERE id = :id"),
                {"id": e1},
            )
            .mappings()
            .one()
        )
    assert row["attempts"] == 1
    assert row["last_error"] == "boom"
    assert row["next_attempt_at"] is not None


def test_prune_usage_events_deletes_every_row_older_than_the_cutoff(repo):
    """Sent or not: an outbox a paused flush never drains must not grow
    forever, and an event past the retry window is never sent anyway."""
    now = datetime.now(UTC)
    old_sent = repo.append_usage_event(
        None, event_name="a", artifact_id="p1", data_mode=None, occurred_at=now - timedelta(days=40), attributes=None
    )
    old_unsent = repo.append_usage_event(
        None, event_name="b", artifact_id="p1", data_mode=None, occurred_at=now - timedelta(days=40), attributes=None
    )
    young = repo.append_usage_event(
        None, event_name="c", artifact_id="p1", data_mode=None, occurred_at=now, attributes=None
    )
    repo.mark_usage_events_sent([old_sent])
    assert repo.prune_usage_events(before=now - timedelta(days=30)) == 2
    with repo.engine.connect() as conn:
        ids = set(conn.execute(sa.text("SELECT id FROM artifact_usage_events")).scalars())
    assert ids == {young} and old_unsent not in ids


READ = "agnes.artifact.read"
REFRESH = "agnes.artifact.data_refresh"


def _read(repo, when, *, user=None, pid="p1", kind=None):
    kind = kind or ("user" if user else "anonymous")
    attrs = {"_user": user, "agnes.read.kind": kind} if user else {"agnes.read.kind": kind}
    return repo.append_usage_event(
        None,
        event_name=READ,
        artifact_id=pid,
        data_mode="none",
        occurred_at=when,
        attributes=attrs,
    )


def test_usage_counts_for_day_breaks_down_per_artifact(repo):
    day_start = datetime(2026, 9, 25, tzinfo=UTC)
    at = day_start + timedelta(hours=10)
    _read(repo, at, user="u1")
    _read(repo, at + timedelta(minutes=20), user="u1")
    _read(repo, at, user=None)
    _read(repo, at, kind="agent")  # an agent read: neither a user nor anonymous
    _read(repo, day_start - timedelta(seconds=1), user="u1")  # the day before: not counted
    _read(repo, day_start + timedelta(days=1), user="u1")  # the day after: not counted
    repo.append_usage_event(
        None, event_name=REFRESH, artifact_id="p1", data_mode="shared", occurred_at=at, attributes={}
    )
    with repo.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_comment_threads (id, artifact_id, version_number, body, created_at) "
                "VALUES ('t1', 'p1', 1, 'x', :at)"
            ),
            {"at": at},
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifact_comment_replies (id, thread_id, body, created_at) VALUES ('r1', 't1', 'y', :at)"
            ),
            {"at": at},
        )

    rows = repo.usage_counts_for_day(day_start.date())
    assert len(rows) == 1
    row = rows[0]
    assert row["artifact_id"] == "p1"
    assert row["opens"] == 4
    assert row["unique_users"] == 1
    assert row["anonymous_opens"] == 1
    assert row["agent_opens"] == 1
    assert row["data_refreshes"] == 1
    assert row["comments"] == 2
    assert row["versions"] == 0
    assert row["user_emails"] == ["a@example.com"]
    assert row["status"] == "draft" and row["data_mode"] == "none"


def test_usage_counts_for_day_is_a_utc_day_whatever_the_session_time_zone(repo, pg_engine):
    """``occurred_at::date`` follows the SESSION time zone; the day must be
    the UTC day regardless (controller carry from the Task 1 review)."""
    from src.repositories.artifacts_pg import ArtifactsPgRepository

    la_engine = sa.create_engine(pg_engine.url, connect_args={"options": "-c timezone=America/Los_Angeles"})
    try:
        with la_engine.connect() as conn:
            assert conn.execute(sa.text("SHOW TIME ZONE")).scalar() == "America/Los_Angeles"
        la_repo = ArtifactsPgRepository(la_engine)
        # 02:00Z on the 25th is still the 24th in Los Angeles.
        _read(la_repo, datetime(2026, 9, 25, 2, tzinfo=UTC), user="u1")
        # 23:30Z on the 25th is the 25th in both.
        _read(la_repo, datetime(2026, 9, 25, 23, 30, tzinfo=UTC), user=None)
        rows = la_repo.usage_counts_for_day(datetime(2026, 9, 25, tzinfo=UTC).date())
        assert [(r["artifact_id"], r["opens"]) for r in rows] == [("p1", 2)]
        assert la_repo.usage_counts_for_day(datetime(2026, 9, 24, tzinfo=UTC).date()) == []
    finally:
        la_engine.dispose()


def test_usage_counts_for_day_empty_day(repo):
    assert repo.usage_counts_for_day(datetime(2026, 1, 1, tzinfo=UTC).date()) == []


def test_append_usage_event_record_only_is_never_due(repo):
    now = datetime.now(UTC)
    repo.append_usage_event(
        None, event_name=READ, artifact_id="p1", data_mode=None, occurred_at=now, attributes={}, record_only=True
    )
    assert repo.due_usage_events(limit=10, now=now + timedelta(minutes=1)) == []
    assert repo.usage_events_backlog()["count"] == 0


def test_append_read_event_deduped_within_window_per_reader(repo):
    now = datetime.now(UTC)

    def read(key, when):
        return repo.append_read_event_deduped(
            reader_key=key,
            window_s=900,
            event_name=READ,
            artifact_id="p1",
            data_mode="none",
            occurred_at=when,
            attributes={},
        )

    assert read("u:u1", now) is not None
    assert read("u:u1", now + timedelta(minutes=5)) is None  # same reader, inside the window
    assert read("anon", now + timedelta(minutes=5)) is not None  # a different reader key
    assert read("u:u1", now + timedelta(minutes=16)) is not None  # the window has passed
    with repo.engine.connect() as conn:
        rows = (
            conn.execute(sa.text("SELECT attributes FROM artifact_usage_events ORDER BY occurred_at")).scalars().all()
        )
    assert len(rows) == 3
    assert all("_reader" in dict(r) for r in rows)


def test_usage_events_survive_artifact_delete(repo):
    """No FK on artifact_id — an event outlives the artifact it names."""
    now = datetime.now(UTC)
    event_id = repo.append_usage_event(
        None, event_name="artifact.opened", artifact_id="p1", data_mode=None, occurred_at=now, attributes=None
    )
    with repo.engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM artifacts WHERE id = 'p1'"))
        count = conn.execute(
            sa.text("SELECT count(*) FROM artifact_usage_events WHERE id = :id"), {"id": event_id}
        ).scalar()
    assert count == 1


# -- usage-telemetry backlog + delivery-health state (migration 0169) ---


def test_usage_events_backlog_counts_unsent_and_oldest_pending(repo):
    assert repo.usage_events_backlog() == {"count": 0, "oldest_pending_at": None}
    oldest = datetime.now(UTC) - timedelta(hours=2)
    newest = datetime.now(UTC)
    e1 = repo.append_usage_event(
        None, event_name="a", artifact_id="p1", data_mode=None, occurred_at=oldest, attributes=None
    )
    repo.append_usage_event(None, event_name="b", artifact_id="p1", data_mode=None, occurred_at=newest, attributes=None)
    backlog = repo.usage_events_backlog()
    assert backlog["count"] == 2
    assert abs(backlog["oldest_pending_at"] - oldest) < timedelta(seconds=1)

    repo.mark_usage_events_sent([e1])
    assert repo.usage_events_backlog()["count"] == 1


def test_usage_telemetry_state_defaults(repo):
    state = repo.usage_telemetry_state()
    assert state == {
        "last_success_at": None,
        "last_error": None,
        "paused": False,
        "consecutive_exhausted_batches": 0,
    }


def test_set_usage_telemetry_state_updates_only_given_fields(repo):
    now = datetime.now(UTC)
    state = repo.set_usage_telemetry_state(last_error="boom", paused=True, consecutive_exhausted_batches=3)
    assert state["last_error"] == "boom"
    assert state["paused"] is True
    assert state["consecutive_exhausted_batches"] == 3
    assert state["last_success_at"] is None

    state = repo.set_usage_telemetry_state(last_success_at=now, clear_error=True, paused=False)
    assert state["last_error"] is None
    assert state["paused"] is False
    # untouched by this call
    assert state["consecutive_exhausted_batches"] == 3
    assert abs(state["last_success_at"] - now) < timedelta(seconds=1)


def test_set_usage_telemetry_state_recreates_a_missing_singleton_row(repo):
    # A missing row (deleted by hand, restored backup) must not silently
    # drop state — the write is an upsert, not an UPDATE of nothing.
    with repo.engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM artifact_usage_telemetry_state"))
    state = repo.set_usage_telemetry_state(last_error="boom", paused=True)
    assert state["last_error"] == "boom"
    assert state["paused"] is True
    assert state["consecutive_exhausted_batches"] == 0
