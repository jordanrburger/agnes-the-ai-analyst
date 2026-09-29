"""Alembic 0170 — the per-artifact "Ask Agnes" chat settings.

Spec: docs/superpowers/specs/2026-09-27-ask-agnes-in-artifacts-design.md
§5.2. PG-ONLY (A3 ratchet): Alembic is the only schema step, no
``_vN_to_v(N+1)`` in ``src/db.py``.
"""

from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0169_usage_telemetry_state"
_THIS = "0170_artifact_chat"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _columns(engine, table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(engine).get_columns(table)}


def _seed_artifact(conn, artifact_id: str = "p1") -> None:
    conn.execute(sa.text("INSERT INTO users (id, email, created_at) VALUES ('u1', 'u1@example.com', now())"))
    conn.execute(
        sa.text(
            "INSERT INTO artifacts (id, share_id, owner_user_id, title, created_at, updated_at) "
            "VALUES (:id, :id, 'u1', 'T', now(), now())"
        ),
        {"id": artifact_id},
    )


def test_upgrade_downgrade_0170(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    assert "chat_enabled" not in _columns(pg_engine, "artifacts")
    assert "chat_agent_id" not in _columns(pg_engine, "artifacts")

    command.upgrade(cfg, _THIS)
    assert {"chat_enabled", "chat_agent_id"} <= _columns(pg_engine, "artifacts")

    command.downgrade(cfg, _PREV)
    assert "chat_enabled" not in _columns(pg_engine, "artifacts")
    assert "chat_agent_id" not in _columns(pg_engine, "artifacts")

    command.upgrade(cfg, _THIS)  # re-upgrade cleanly
    assert {"chat_enabled", "chat_agent_id"} <= _columns(pg_engine, "artifacts")


def test_a_pre_existing_artifact_has_chat_off_and_no_agent(pg_engine):
    """The new columns keep every hand-written INSERT working: chat is off
    (``NOT NULL DEFAULT FALSE``) and no agent is pinned (``NULL``)."""
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        _seed_artifact(conn)
        row = conn.execute(sa.text("SELECT chat_enabled, chat_agent_id FROM artifacts WHERE id = 'p1'")).one()
    assert row.chat_enabled is False
    assert row.chat_agent_id is None


def test_chat_agent_id_carries_no_foreign_key(pg_engine):
    """Like ``expiry_reminder_agent_id``: the pin is FK-less, so a soft-deleted
    agent (the only kind of agent delete) never blocks on it and the cascade
    in ``app/api/agents_admin.py`` is what clears it."""
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    fks = sa.inspect(pg_engine).get_foreign_keys("artifacts")
    assert not [fk for fk in fks if "chat_agent_id" in fk["constrained_columns"]]
    with pg_engine.begin() as conn:
        _seed_artifact(conn)
        conn.execute(sa.text("UPDATE artifacts SET chat_agent_id = 'no-such-agent' WHERE id = 'p1'"))


def test_upgrade_tolerates_columns_that_already_exist(pg_engine):
    """The inspector guard: a column that is already there (a replayed
    upgrade, a hand-applied hotfix) is left alone rather than failing the
    whole chain on a duplicate-column error."""
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("ALTER TABLE artifacts ADD COLUMN chat_enabled BOOLEAN NOT NULL DEFAULT FALSE"))
    command.upgrade(cfg, _THIS)
    assert {"chat_enabled", "chat_agent_id"} <= _columns(pg_engine, "artifacts")
    command.downgrade(cfg, _PREV)
    assert "chat_enabled" not in _columns(pg_engine, "artifacts")
