"""``snapshot_schema`` (bulk reflection) must equal the per-table reference path."""

from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

from tests.db_pg._schema_replay import migrate_to_head
from tests.db_pg.snapshot import _table_snapshot, snapshot_schema

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_bulk_snapshot_equals_per_table_snapshot_at_head(pg_engine):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)

    inspector = sa.inspect(pg_engine)
    tables = sorted(t for t in inspector.get_table_names(schema="public") if t != "alembic_version")
    assert len(tables) > 50, "head schema unexpectedly small; the comparison would be weak"
    reference = {t: _table_snapshot(inspector, t) for t in tables}

    assert snapshot_schema(pg_engine) == reference
