"""Alembic 0168 — expiry-reminder settings and the two outbox tables.

Spec: docs/superpowers/specs/2026-09-26-artifact-expiry-reminders-usage-telemetry-design.md
§1/§2 Data. PG-ONLY (A3 ratchet): Alembic is the only schema step, no
``_vN_to_v(N+1)`` in ``src/db.py``.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0167_artifact_user_grants"
_THIS = "0168_artifact_expiry_telemetry"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _columns(engine, table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(engine).get_columns(table)}


def _tables(engine) -> set[str]:
    return set(sa.inspect(engine).get_table_names())


def _seed_artifact(conn, artifact_id: str = "p1") -> None:
    conn.execute(sa.text("INSERT INTO users (id, email, created_at) VALUES ('u1', 'u1@example.com', now())"))
    conn.execute(
        sa.text(
            "INSERT INTO artifacts (id, share_id, owner_user_id, title, created_at, updated_at) "
            "VALUES (:id, :id, 'u1', 'T', now(), now())"
        ),
        {"id": artifact_id},
    )


def test_upgrade_downgrade_0168(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)

    artifact_cols = _columns(pg_engine, "artifacts")
    assert {
        "expiry_reminder_days",
        "expiry_remind_editors",
        "expiry_reminder_agent_id",
        "expiry_revision",
    } <= artifact_cols

    assert "artifact_expiry_notices" in _tables(pg_engine)
    notice_cols = _columns(pg_engine, "artifact_expiry_notices")
    assert {
        "id",
        "artifact_id",
        "expiry_revision",
        "phase",
        "created_at",
        "delivered_at",
        "last_error",
    } <= notice_cols

    assert "artifact_usage_events" in _tables(pg_engine)
    event_cols = _columns(pg_engine, "artifact_usage_events")
    assert {
        "id",
        "event_name",
        "artifact_id",
        "data_mode",
        "occurred_at",
        "attributes",
        "sent_at",
        "attempts",
        "next_attempt_at",
        "last_error",
    } <= event_cols

    command.downgrade(cfg, _PREV)
    assert "artifact_expiry_notices" not in _tables(pg_engine)
    assert "artifact_usage_events" not in _tables(pg_engine)
    assert "expiry_reminder_days" not in _columns(pg_engine, "artifacts")

    command.upgrade(cfg, _THIS)  # re-upgrade cleanly
    assert "artifact_expiry_notices" in _tables(pg_engine)
    assert "artifact_usage_events" in _tables(pg_engine)


def test_expiry_reminder_days_defaults_and_off(pg_engine):
    """A pre-existing artifact keeps the reminder off (NULL)."""
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        _seed_artifact(conn)
        row = conn.execute(
            sa.text(
                "SELECT expiry_reminder_days, expiry_remind_editors, expiry_reminder_agent_id, expiry_revision "
                "FROM artifacts WHERE id = 'p1'"
            )
        ).one()
    assert row.expiry_reminder_days is None
    assert row.expiry_remind_editors is False
    assert row.expiry_reminder_agent_id is None
    assert row.expiry_revision == 0


def test_expiry_reminder_days_check_constraint(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        _seed_artifact(conn)
    with pytest.raises(sa.exc.IntegrityError), pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET expiry_reminder_days = 366 WHERE id = 'p1'"))
    with pytest.raises(sa.exc.IntegrityError), pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET expiry_reminder_days = -1 WHERE id = 'p1'"))
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET expiry_reminder_days = 0 WHERE id = 'p1'"))
        conn.execute(sa.text("UPDATE artifacts SET expiry_reminder_days = 365 WHERE id = 'p1'"))


def test_expiry_notices_phase_check_and_unique(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        _seed_artifact(conn)
    with pytest.raises(sa.exc.IntegrityError), pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_expiry_notices (id, artifact_id, expiry_revision, phase) "
                "VALUES ('n1', 'p1', 0, 'weird')"
            )
        )
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_expiry_notices (id, artifact_id, expiry_revision, phase) "
                "VALUES ('n1', 'p1', 0, 'expiring')"
            )
        )
    with pytest.raises(sa.exc.IntegrityError), pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_expiry_notices (id, artifact_id, expiry_revision, phase) "
                "VALUES ('n2', 'p1', 0, 'expiring')"
            )
        )


def test_expiry_notices_cascade_on_artifact_delete(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        _seed_artifact(conn)
        conn.execute(
            sa.text(
                "INSERT INTO artifact_expiry_notices (id, artifact_id, expiry_revision, phase) "
                "VALUES ('n1', 'p1', 0, 'expiring')"
            )
        )
        conn.execute(sa.text("DELETE FROM artifacts WHERE id = 'p1'"))
        count = conn.execute(sa.text("SELECT count(*) FROM artifact_expiry_notices")).scalar()
    assert count == 0


def test_usage_events_survive_artifact_delete(pg_engine):
    """No FK on ``artifact_id`` — an event outlives the artifact it names."""
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        _seed_artifact(conn)
        conn.execute(
            sa.text(
                "INSERT INTO artifact_usage_events (id, event_name, artifact_id, data_mode, occurred_at, attempts) "
                "VALUES ('e1', 'artifact.opened', 'p1', 'none', now(), 0)"
            )
        )
        conn.execute(sa.text("DELETE FROM artifacts WHERE id = 'p1'"))
        count = conn.execute(sa.text("SELECT count(*) FROM artifact_usage_events WHERE id = 'e1'")).scalar()
    assert count == 1
