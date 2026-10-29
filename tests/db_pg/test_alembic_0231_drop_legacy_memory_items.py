from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0230_ingest_runs_corpus_gin"
_THIS = "0231_drop_legacy_memory_items"


def _alembic_config(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _item(conn, item_id: str, provenance: str) -> None:
    conn.execute(
        sa.text("INSERT INTO memory_items (id, current_revision, provenance) VALUES (:id, 1, :provenance)"),
        {"id": item_id, "provenance": provenance},
    )
    conn.execute(
        sa.text(
            "INSERT INTO memory_item_revisions (id, item_id, revision, title, statement) "
            "VALUES (:rid, :id, 1, 'Bench', 'Bench means the is_bench flag.')"
        ),
        {"rid": f"rev_{item_id}", "id": item_id},
    )


def test_0231_removes_imported_legacy_items_and_keeps_reviewed_ones(pg_engine):
    from alembic import command

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        _item(conn, "kv_legacy", "legacy")
        _item(conn, "mem_reviewed", "proposal")

    command.upgrade(cfg, _THIS)

    with pg_engine.connect() as conn:
        items = set(conn.execute(sa.text("SELECT id FROM memory_items")).scalars())
        revisions = set(conn.execute(sa.text("SELECT item_id FROM memory_item_revisions")).scalars())
    assert items == {"mem_reviewed"}
    assert revisions == {"mem_reviewed"}


def test_0231_keeps_an_imported_item_a_reviewer_has_since_revised(pg_engine):
    from alembic import command

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        _item(conn, "kv_reviewed", "legacy")
        conn.execute(
            sa.text(
                "INSERT INTO memory_item_revisions (id, item_id, revision, title, statement, proposal_id) "
                "VALUES ('rev_kv_reviewed_2', 'kv_reviewed', 2, 'Bench', 'Bench is the is_bench flag.', 'prop_1')"
            )
        )
        conn.execute(sa.text("UPDATE memory_items SET current_revision = 2 WHERE id = 'kv_reviewed'"))

    command.upgrade(cfg, _THIS)

    with pg_engine.connect() as conn:
        revisions = (
            conn.execute(
                sa.text("SELECT revision FROM memory_item_revisions WHERE item_id = 'kv_reviewed' ORDER BY revision")
            )
            .scalars()
            .all()
        )
    assert revisions == [1, 2]
