"""Alembic 0167 — the ``artifact_user_grants`` table and ``artifacts.expires_at``.

Direct, per-user sharing grants (spec §1 Data) live alongside the existing
per-group ``artifact_grants`` table, plus the plain ``artifacts.expires_at``
column status bars need (spec §2 Data). PG-ONLY (A3 ratchet): Alembic is the
only schema step, no ``_vN_to_v(N+1)`` in ``src/db.py``.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0166_merge_upload_graphrename"
_THIS = "0167_artifact_user_grants"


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


def test_upgrade_downgrade_0167(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)

    assert "artifact_user_grants" in _tables(pg_engine)
    cols = _columns(pg_engine, "artifact_user_grants")
    assert {"artifact_id", "user_id", "level", "assigned_by", "assigned_at", "seen_at"} <= cols
    assert "expires_at" in _columns(pg_engine, "artifacts")
    assert "presentation" in _columns(pg_engine, "artifacts")

    command.downgrade(cfg, _PREV)
    assert "artifact_user_grants" not in _tables(pg_engine)
    assert "expires_at" not in _columns(pg_engine, "artifacts")
    assert "presentation" not in _columns(pg_engine, "artifacts")

    command.upgrade(cfg, _THIS)  # re-upgrade cleanly
    assert "artifact_user_grants" in _tables(pg_engine)
    assert "presentation" in _columns(pg_engine, "artifacts")


def test_presentation_defaults_to_available(pg_engine):
    """A pre-existing artifact (and one created with no explicit value)
    keeps today's behaviour: the reader menu offers Present and no route
    auto-enters presentation mode."""
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email, created_at) VALUES ('u1', 'u1@example.com', now())"))
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, created_at, updated_at) "
                "VALUES ('p1', 'p1', 'u1', 'T', now(), now())"
            )
        )
        value = conn.execute(sa.text("SELECT presentation FROM artifacts WHERE id = 'p1'")).scalar()
    assert value == "available"


def test_presentation_check_constraint_rejects_unknown_value(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email, created_at) VALUES ('u1', 'u1@example.com', now())"))
    with pytest.raises(sa.exc.IntegrityError), pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, presentation, created_at, updated_at) "
                "VALUES ('p1', 'p1', 'u1', 'T', 'weird', now(), now())"
            )
        )


def test_cascade_on_artifact_delete(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email, created_at) VALUES ('u1', 'u1@example.com', now())"))
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, created_at, updated_at) "
                "VALUES ('p1', 'p1', 'u1', 'T', now(), now())"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifact_user_grants (artifact_id, user_id, level, assigned_by, assigned_at) "
                "VALUES ('p1', 'u1', 'read', 'u1', now())"
            )
        )
        conn.execute(sa.text("DELETE FROM artifacts WHERE id = 'p1'"))
        count = conn.execute(sa.text("SELECT count(*) FROM artifact_user_grants")).scalar()
    assert count == 0


def test_cascade_on_user_delete(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email, created_at) VALUES ('u1', 'u1@example.com', now())"))
        conn.execute(sa.text("INSERT INTO users (id, email, created_at) VALUES ('u2', 'u2@example.com', now())"))
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, created_at, updated_at) "
                "VALUES ('p1', 'p1', 'u1', 'T', now(), now())"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifact_user_grants (artifact_id, user_id, level, assigned_by, assigned_at) "
                "VALUES ('p1', 'u2', 'read', 'u1', now())"
            )
        )
        conn.execute(sa.text("DELETE FROM users WHERE id = 'u2'"))
        count = conn.execute(sa.text("SELECT count(*) FROM artifact_user_grants")).scalar()
    assert count == 0


def test_level_check_constraint(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email, created_at) VALUES ('u1', 'u1@example.com', now())"))
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, created_at, updated_at) "
                "VALUES ('p1', 'p1', 'u1', 'T', now(), now())"
            )
        )
    with pytest.raises(sa.exc.IntegrityError), pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_user_grants (artifact_id, user_id, level, assigned_by, assigned_at) "
                "VALUES ('p1', 'u1', 'owner', 'u1', now())"
            )
        )


def test_seen_at_starts_null(pg_engine):
    """A brand-new grant starts unread (fix round 1) — the "New" badge is
    keyed on this column, not on `artifact_reads`, which is only written
    when `readership_enabled` is on."""
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email, created_at) VALUES ('u1', 'u1@example.com', now())"))
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, created_at, updated_at) "
                "VALUES ('p1', 'p1', 'u1', 'T', now(), now())"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifact_user_grants (artifact_id, user_id, level, assigned_by, assigned_at) "
                "VALUES ('p1', 'u1', 'read', 'u1', now())"
            )
        )
        seen_at = conn.execute(
            sa.text("SELECT seen_at FROM artifact_user_grants WHERE artifact_id = 'p1' AND user_id = 'u1'")
        ).scalar()
    assert seen_at is None
