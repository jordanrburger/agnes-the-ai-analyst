from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0257_artifact_verified_numbers"
_THIS = "0258_memory_explicit_capture"


def _alembic_config(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def test_downgrade_archives_suggested_notes_and_keeps_the_others(pg_engine):
    from alembic import command

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        for note_id, status in (("n_suggested", "suggested"), ("n_pending", "pending"), ("n_active", "active")):
            conn.execute(
                sa.text(
                    "INSERT INTO agent_memories (id, agent_id, owner_user_id, content, status) "
                    "VALUES (:id, 'a1', 'u1', 'x', :status)"
                ),
                {"id": note_id, "status": status},
            )
    command.downgrade(cfg, _PREV)
    with pg_engine.connect() as conn:
        rows = dict(conn.execute(sa.text("SELECT id, status FROM agent_memories")).all())
    assert rows == {"n_suggested": "archived", "n_pending": "pending", "n_active": "active"}
