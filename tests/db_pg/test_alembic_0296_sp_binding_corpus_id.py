from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0288_drop_empty_analyst_facets"
_THIS = "0296_sp_binding_corpus_id"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def test_upgrade_backfills_the_collection_and_follows_a_move(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO sp_drives (connection_id, drive_id, site_id, web_url) VALUES ('c', 'd', 's', 'u')")
        )
        conn.execute(
            sa.text(
                "INSERT INTO corpus_files (id, corpus_id, filename, sha256, sp_origin) "
                "VALUES ('f1', 'col_a', 'a.docx', 'x', 'sharepoint')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO sp_file_bindings (corpus_file_id, connection_id, site_id, drive_id, item_id, "
                "binding_state, binding_version) VALUES ('f1', 'c', 's', 'd', 'i1', 'verified', 1)"
            )
        )
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        assert conn.execute(sa.text("SELECT corpus_id FROM sp_file_bindings")).scalar_one() == "col_a"
        conn.execute(sa.text("UPDATE corpus_files SET corpus_id = 'col_b' WHERE id = 'f1'"))
        assert conn.execute(sa.text("SELECT corpus_id FROM sp_file_bindings")).scalar_one() == "col_b"
    command.downgrade(cfg, _PREV)
    assert "corpus_id" not in {c["name"] for c in sa.inspect(pg_engine).get_columns("sp_file_bindings")}
    command.upgrade(cfg, _THIS)
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT corpus_id FROM sp_file_bindings")).scalar_one() == "col_b"
