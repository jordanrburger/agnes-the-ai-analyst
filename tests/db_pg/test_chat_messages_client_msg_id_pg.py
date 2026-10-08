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
from app.chat.types import DuplicateClientMessage, Surface
from src.db import _ensure_schema
from src.duckdb_conn import _open_duckdb
from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def pg_repo(pg_engine):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)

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


def test_pg_a_second_row_with_the_same_submit_id_in_one_session_is_refused(pg_repo):
    """Devin Review on #2701, round 9: the partial unique index makes "a
    resend never lands twice" durable — the coordination claim forgets a
    submit id after an hour, a "Not sent" bubble does not. Same id in
    another session is a different submit; rows without an id are outside
    the index; the refused insert leaves the session's rollup untouched."""
    from src.repositories.chat_sessions_pg import ChatSessionPgRepository

    sessions = ChatSessionPgRepository(pg_repo._engine)
    s1 = sessions.create_session(user_email="a@test.com", surface=Surface.WEB)
    s2 = sessions.create_session(user_email="a@test.com", surface=Surface.WEB)

    pg_repo.append_message(session_id=s1.id, role="user", content="hi", client_msg_id="tab-a-1")
    with pytest.raises(DuplicateClientMessage) as refused:
        pg_repo.append_message(session_id=s1.id, role="user", content="hi again", client_msg_id="tab-a-1")
    assert (refused.value.session_id, refused.value.client_msg_id) == (s1.id, "tab-a-1")

    pg_repo.append_message(session_id=s2.id, role="user", content="hi", client_msg_id="tab-a-1")
    pg_repo.append_message(session_id=s1.id, role="user", content="no id")
    pg_repo.append_message(session_id=s1.id, role="user", content="no id either")
    assert [m.content for m in pg_repo.list_messages(s1.id)] == ["hi", "no id", "no id either"]
    assert sessions.get_session(s1.id).message_count == 3, "the refused insert did not bump the rollup"


def test_pg_lookup_by_submit_id_returns_the_row_or_none(pg_repo):
    """Round 10: what tells a confirmed duplicate (the row exists) from a
    claim merely held by a producer still mid-insert (no row yet)."""
    from src.repositories.chat_sessions_pg import ChatSessionPgRepository

    sessions = ChatSessionPgRepository(pg_repo._engine)
    session = sessions.create_session(user_email="a@test.com", surface=Surface.WEB)
    assert pg_repo.get_message_by_client_msg_id(session.id, "tab-a-1") is None
    msg = pg_repo.append_message(session_id=session.id, role="user", content="hi", client_msg_id="tab-a-1")
    found = pg_repo.get_message_by_client_msg_id(session.id, "tab-a-1")
    assert found is not None and (found.id, found.client_msg_id, found.content) == (msg.id, "tab-a-1", "hi")
    other = sessions.create_session(user_email="a@test.com", surface=Surface.WEB)
    assert pg_repo.get_message_by_client_msg_id(other.id, "tab-a-1") is None


def test_duckdb_backend_cannot_look_a_submit_id_up():
    conn = _open_duckdb(":memory:")
    _ensure_schema(conn)
    repo = ChatRepository(conn)
    session = repo.create_session(user_email="a@test.com", surface=Surface.WEB)
    repo.append_message(session_id=session.id, role="user", content="hi", client_msg_id="tab-a-1")
    assert repo.get_message_by_client_msg_id(session.id, "tab-a-1") is None, "no column: not confirmed, never a guess"
