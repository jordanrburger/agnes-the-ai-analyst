from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0203_artifact_writing_styles"
_THIS = "0204_cs_example_imports"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def test_upgrade_creates_the_table_and_downgrade_drops_it(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    columns = {c["name"] for c in sa.inspect(pg_engine).get_columns("content_system_example_imports")}
    assert columns == {
        "example_slug",
        "artifact_id",
        "imported_version_number",
        "content_digest",
        "imported_at",
        "imported_by",
    }
    pk = sa.inspect(pg_engine).get_pk_constraint("content_system_example_imports")
    assert pk["constrained_columns"] == ["example_slug"]
    command.downgrade(cfg, _PREV)
    assert "content_system_example_imports" not in sa.inspect(pg_engine).get_table_names()
    command.upgrade(cfg, _THIS)
