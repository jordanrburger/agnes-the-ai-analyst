from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0190_artifact_content_systems"
_THIS = "0191_group_sync_state"
_TABLE = "group_sync_state"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def test_revision_id_fits_alembic_version():
    assert len(_THIS) <= 32


def test_upgrade_creates_the_table_and_downgrade_removes_it(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    assert _TABLE not in sa.inspect(pg_engine).get_table_names()

    command.upgrade(cfg, _THIS)
    inspector = sa.inspect(pg_engine)
    assert inspector.get_pk_constraint(_TABLE)["constrained_columns"] == ["user_id", "source"]
    indexes = {i["name"]: i for i in inspector.get_indexes(_TABLE)}
    assert indexes["uq_group_sync_state_external"]["unique"] is True
    assert "google_group_sync_state" in inspector.get_table_names()

    command.downgrade(cfg, _PREV)
    assert _TABLE not in sa.inspect(pg_engine).get_table_names()
