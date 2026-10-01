from __future__ import annotations

import sqlalchemy as sa

from tests.db_pg.test_alembic_0182_artifact_search_links import _cfg

_PREV = "0182_artifact_search_links"
_THIS = "0183_artifact_search_reindex"


def test_revision_id_fits_alembic_version():
    assert len(_THIS) <= 32


def test_existing_search_rows_become_stale(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email, created_at) VALUES ('u1', 'u1@example.com', now())"))
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, head_version, created_at, updated_at) "
                "VALUES ('a1', 'a1', 'u1', 'T', 2, now(), now())"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifact_search_index (artifact_id, version_number, body, tsv) "
                "VALUES ('a1', 2, 'x', to_tsvector('simple', 'x'))"
            )
        )
    command.upgrade(cfg, _THIS)
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT indexed_at = 'epoch'::timestamptz FROM artifact_search_index")).scalar_one()
