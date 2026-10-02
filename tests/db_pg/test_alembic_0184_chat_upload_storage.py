from __future__ import annotations

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from tests.db_pg.test_alembic_0182_artifact_search_links import _cfg

_PREV = "0183_artifact_search_reindex"
_THIS = "0184_chat_upload_storage"


def _insert(conn, upload_id, chat_id, filename="data.csv"):
    conn.execute(
        sa.text(
            "INSERT INTO chat_uploads (id, owner_email, owner_chat_id, filename, visible_chat_ids) "
            "VALUES (:id, 'a@x.com', :chat, :filename, '[]'::jsonb)"
        ),
        {"id": upload_id, "chat": chat_id, "filename": filename},
    )


def test_revision_id_fits_alembic_version():
    assert len(_THIS) <= 32


def test_existing_rows_keep_the_flat_layout(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        _insert(conn, "cup_old", "chat-A")
    command.upgrade(cfg, _THIS)
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT storage FROM chat_uploads WHERE id = 'cup_old'")).scalar_one() == "flat"


def test_the_same_name_is_unique_per_owning_chat_not_per_user(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        _insert(conn, "cup_a", "chat-A")
        _insert(conn, "cup_b", "chat-B")
    with pytest.raises(IntegrityError), pg_engine.begin() as conn:
        _insert(conn, "cup_c", "chat-A")


def test_downgrade_keeps_the_newest_upload_of_a_name(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        _insert(conn, "cup_a", "chat-A")
        _insert(conn, "cup_b", "chat-B")
    command.downgrade(cfg, _PREV)
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM chat_uploads")).scalar_one() == 1


def test_downgrade_refuses_while_by_id_uploads_exist(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO chat_uploads (id, owner_email, owner_chat_id, filename, visible_chat_ids, storage) "
                "VALUES ('cup_byid', 'a@x.com', 'chat-A', 'data.csv', '[]'::jsonb, 'by_id')"
            )
        )
    with pytest.raises(RuntimeError, match="stored by id"):
        command.downgrade(cfg, _PREV)
    with pg_engine.connect() as conn:
        assert "storage" in {c["name"] for c in sa.inspect(conn).get_columns("chat_uploads")}
        assert conn.execute(sa.text("SELECT count(*) FROM chat_uploads")).scalar_one() == 1
