"""Alembic 0171 — ``chat_sessions.profile_context`` (JSONB, nullable), the
server-owned binding of an ``artifact-companion`` session (Ask Agnes phase 2,
spec §5.4): ``{"artifact_id", "version", "agent_id"}``.

PG-ONLY (A3 ratchet): Alembic is the only schema step, no ``_vN_to_v(N+1)``
in ``src/db.py``; the frozen DuckDB app-state backend has no column and the
persistence facade refuses to store a companion binding there.
"""

from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0170_artifact_chat"
_THIS = "0171_chat_profile_context"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _columns(engine, table: str) -> dict[str, dict]:
    return {c["name"]: c for c in sa.inspect(engine).get_columns(table)}


def test_upgrade_downgrade_0171(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    assert "profile_context" not in _columns(pg_engine, "chat_sessions")

    command.upgrade(cfg, _THIS)
    cols = _columns(pg_engine, "chat_sessions")
    assert "profile_context" in cols
    assert cols["profile_context"]["nullable"] is True
    assert isinstance(cols["profile_context"]["type"], sa.dialects.postgresql.JSONB)

    command.downgrade(cfg, _PREV)
    assert "profile_context" not in _columns(pg_engine, "chat_sessions")

    command.upgrade(cfg, _THIS)  # re-upgrade cleanly
    assert "profile_context" in _columns(pg_engine, "chat_sessions")


def test_a_pre_existing_session_has_no_binding(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO chat_sessions (id, user_email, surface, started_at) "
                "VALUES ('s1', 'u@example.com', 'web', now())"
            )
        )
        row = conn.execute(sa.text("SELECT profile_context FROM chat_sessions WHERE id = 's1'")).one()
    assert row.profile_context is None


def test_the_binding_round_trips_as_json(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO chat_sessions (id, user_email, surface, started_at, profile, profile_context) "
                "VALUES ('s2', 'u@example.com', 'web', now(), 'artifact-companion', "
                "CAST(:ctx AS jsonb))"
            ),
            {"ctx": '{"artifact_id": "shr_1", "version": 3, "agent_id": null}'},
        )
        row = conn.execute(sa.text("SELECT profile_context FROM chat_sessions WHERE id = 's2'")).one()
    assert row.profile_context == {"artifact_id": "shr_1", "version": 3, "agent_id": None}


def test_upgrade_tolerates_a_column_that_already_exists(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("ALTER TABLE chat_sessions ADD COLUMN profile_context JSONB"))
    command.upgrade(cfg, _THIS)
    assert "profile_context" in _columns(pg_engine, "chat_sessions")
    command.downgrade(cfg, _PREV)
    assert "profile_context" not in _columns(pg_engine, "chat_sessions")
