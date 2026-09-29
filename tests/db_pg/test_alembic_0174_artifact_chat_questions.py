"""Alembic 0174 — an Editor's suggested questions for "Ask Agnes" (#2983).

PG-ONLY (A3 ratchet): Alembic is the only schema step, no ``_vN_to_v(N+1)``
in ``src/db.py``.
"""

from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0173_artifact_reader_menu_hidden"
_THIS = "0174_artifact_chat_questions"
_COLUMN = "chat_suggested_questions"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _columns(engine, table: str) -> dict[str, dict]:
    return {c["name"]: c for c in sa.inspect(engine).get_columns(table)}


def _seed_artifact(conn, artifact_id: str = "p1") -> None:
    conn.execute(sa.text("INSERT INTO users (id, email, created_at) VALUES ('u1', 'u1@example.com', now())"))
    conn.execute(
        sa.text(
            "INSERT INTO artifacts (id, share_id, owner_user_id, title, created_at, updated_at) "
            "VALUES (:id, :id, 'u1', 'T', now(), now())"
        ),
        {"id": artifact_id},
    )


def test_revision_id_fits_alembic_version(pg_engine):
    """``alembic_version.version_num`` is VARCHAR(32)."""
    assert len(_THIS) <= 32


def test_upgrade_downgrade_0174(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    assert _COLUMN not in _columns(pg_engine, "artifacts")

    command.upgrade(cfg, _THIS)
    cols = _columns(pg_engine, "artifacts")
    assert _COLUMN in cols
    assert cols[_COLUMN]["nullable"] is True
    assert isinstance(cols[_COLUMN]["type"], sa.dialects.postgresql.JSONB)

    command.downgrade(cfg, _PREV)
    assert _COLUMN not in _columns(pg_engine, "artifacts")

    command.upgrade(cfg, _THIS)  # re-upgrade cleanly
    assert _COLUMN in _columns(pg_engine, "artifacts")


def test_a_pre_existing_artifact_has_no_questions(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        _seed_artifact(conn)
        row = conn.execute(sa.text(f"SELECT {_COLUMN} FROM artifacts WHERE id = 'p1'")).one()
    assert row[0] is None


def test_upgrade_tolerates_a_column_that_already_exists(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        conn.execute(sa.text(f"ALTER TABLE artifacts ADD COLUMN {_COLUMN} JSONB"))
    command.upgrade(cfg, _THIS)
    assert _COLUMN in _columns(pg_engine, "artifacts")
    command.downgrade(cfg, _PREV)
    assert _COLUMN not in _columns(pg_engine, "artifacts")
