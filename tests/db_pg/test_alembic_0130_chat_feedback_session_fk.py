"""Alembic 0130 — `chat_message_feedback.session_id` FK, ON DELETE CASCADE.

The permanent delete and a concurrent feedback write are two statements
against two snapshots under READ COMMITTED, so a rating inserted after the
session row was deleted used to survive it (Devin Review on #2529, round 20).
Only the database can refuse that row.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0129_sync_state_key_kind"
_THIS = "0130_chat_feedback_session_fk"


def _alembic_config(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _session(conn, session_id: str) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO chat_sessions (id, user_email, surface, started_at, message_count, archived) "
            "VALUES (:id, 'u@x.com', 'web', now(), 0, FALSE)"
        ),
        {"id": session_id},
    )


def _feedback(conn, session_id: str, *, fid: str | None = None) -> str:
    fid = fid or f"fb_{uuid.uuid4().hex[:8]}"
    conn.execute(
        sa.text(
            "INSERT INTO chat_message_feedback (id, session_id, turn_id, user_id, verdict) "
            "VALUES (:id, :sid, :turn, 'u1', 'up')"
        ),
        {"id": fid, "sid": session_id, "turn": f"t_{uuid.uuid4().hex[:8]}"},
    )
    return fid


def test_deleting_a_session_cascades_to_its_feedback(pg_engine):
    from alembic import command

    command.upgrade(_alembic_config(str(pg_engine.url)), _THIS)
    sid = f"chat_{uuid.uuid4().hex[:8]}"
    with pg_engine.begin() as conn:
        _session(conn, sid)
        _feedback(conn, sid)
        conn.execute(sa.text("DELETE FROM chat_sessions WHERE id = :id"), {"id": sid})
    with pg_engine.connect() as conn:
        left = conn.execute(
            sa.text("SELECT COUNT(*) FROM chat_message_feedback WHERE session_id = :id"), {"id": sid}
        ).scalar()
    assert left == 0


def test_feedback_for_a_deleted_session_is_refused(pg_engine):
    """The race itself: the insert arrives after the session is gone. Before
    the FK nothing rejected it and the orphan stayed for good."""
    from alembic import command

    command.upgrade(_alembic_config(str(pg_engine.url)), _THIS)
    sid = f"chat_{uuid.uuid4().hex[:8]}"
    with pg_engine.begin() as conn:
        _session(conn, sid)
        conn.execute(sa.text("DELETE FROM chat_sessions WHERE id = :id"), {"id": sid})
    with pytest.raises(sa.exc.IntegrityError):
        with pg_engine.begin() as conn:
            _feedback(conn, sid)


def test_pre_existing_orphans_are_cleared_by_the_migration(pg_engine):
    from alembic import command

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    sid = f"chat_{uuid.uuid4().hex[:8]}"
    with pg_engine.begin() as conn:
        # An orphan the old code could produce: no session row at all.
        _feedback(conn, sid, fid="fb_orphan")

    command.upgrade(cfg, _THIS)

    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT COUNT(*) FROM chat_message_feedback")).scalar() == 0


def test_the_migration_is_reversible_and_idempotent(pg_engine):
    from alembic import command

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    command.downgrade(cfg, _PREV)
    with pg_engine.connect() as conn:
        fks = {fk["name"] for fk in sa.inspect(conn).get_foreign_keys("chat_message_feedback")}
    assert "fk_chat_message_feedback_session" not in fks

    command.upgrade(cfg, _THIS)
    with pg_engine.connect() as conn:
        fks = {fk["name"] for fk in sa.inspect(conn).get_foreign_keys("chat_message_feedback")}
    assert "fk_chat_message_feedback_session" in fks
