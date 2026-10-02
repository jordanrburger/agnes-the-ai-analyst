"""Chat user memory on Postgres: the columns, the session flag, the replacement."""

from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def migrated(pg_engine, monkeypatch):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine.url))
    import src.db_pg as db_pg

    db_pg.dispose()
    return db_pg.get_engine()


def _columns(engine, table: str) -> dict[str, dict]:
    return {c["name"]: c for c in sa.inspect(engine).get_columns(table)}


def test_the_migration_adds_the_four_columns(migrated):
    sessions = _columns(migrated, "chat_sessions")
    memories = _columns(migrated, "agent_memories")

    assert sessions["memory_off"]["nullable"] is True
    assert "false" in str(sessions["memory_off"]["default"]).lower()
    for name in ("origin", "reason", "replaces_id"):
        assert memories[name]["nullable"] is True


def test_memory_off_round_trips_on_postgres_and_defaults_to_false(migrated):
    from app.chat.types import Surface
    from src.repositories.chat_sessions_pg import ChatSessionPgRepository

    repo = ChatSessionPgRepository(migrated)
    plain = repo.create_session(user_email="a@example.com", surface=Surface.WEB)
    quiet = repo.create_session(user_email="a@example.com", surface=Surface.WEB, memory_off=True)

    assert repo.get_session(plain.id).memory_off is False
    assert repo.get_session(quiet.id).memory_off is True
