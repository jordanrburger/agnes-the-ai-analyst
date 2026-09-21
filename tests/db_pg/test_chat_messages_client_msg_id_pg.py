"""``chat_messages.client_msg_id`` — the submit id the web client sent a user
message under (TEAG-126, Devin Review on #2701 round 6, migration 0133).

Postgres writes and reads the column; the frozen DuckDB app-state backend
accepts the keyword and drops it (the ``turn_id`` precedent, migration
``0117``) — both halves are exercised here so a change to either side is
caught in the same file.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.chat.persistence import ChatRepository
from app.chat.types import Surface
from src.db import _ensure_schema
from src.duckdb_conn import _open_duckdb

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def pg_repo(pg_engine):
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    command.upgrade(cfg, "head")

    from src.repositories.chat_messages_pg import ChatMessagePgRepository

    return ChatMessagePgRepository(pg_engine)


def test_pg_append_message_stores_client_msg_id_and_every_reader_returns_it(pg_repo):
    from src.repositories.chat_sessions_pg import ChatSessionPgRepository

    sessions = ChatSessionPgRepository(pg_repo._engine)
    session = sessions.create_session(user_email="a@test.com", surface=Surface.WEB)

    msg = pg_repo.append_message(session_id=session.id, role="user", content="hi", client_msg_id="tab-a-1")
    assert msg.client_msg_id == "tab-a-1"
    assert pg_repo.list_messages(session.id)[0].client_msg_id == "tab-a-1"
    assert pg_repo.list_recent_messages(session.id)[0].client_msg_id == "tab-a-1"


def test_pg_append_message_without_client_msg_id_is_none(pg_repo):
    """Slack, the agent API and an older web client send no id: NULL, never
    a fabricated one, so the client falls back to text for such a row."""
    from src.repositories.chat_sessions_pg import ChatSessionPgRepository

    sessions = ChatSessionPgRepository(pg_repo._engine)
    session = sessions.create_session(user_email="a@test.com", surface=Surface.WEB)

    msg = pg_repo.append_message(session_id=session.id, role="user", content="hi")
    assert msg.client_msg_id is None
    assert pg_repo.list_messages(session.id)[0].client_msg_id is None


def test_duckdb_backend_accepts_and_drops_client_msg_id():
    conn = _open_duckdb(":memory:")
    _ensure_schema(conn)
    repo = ChatRepository(conn)
    session = repo.create_session(user_email="a@test.com", surface=Surface.WEB)

    msg = repo.append_message(session_id=session.id, role="user", content="hi", client_msg_id="tab-a-1")
    assert msg.client_msg_id is None

    got = repo.list_messages(session.id)
    assert got[0].client_msg_id is None
