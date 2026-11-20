from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0617_directory_main_source"
_THIS = "0618_directory_person_read_error"
_COLUMNS = {"person_error", "person_error_detail", "person_error_at"}


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _columns(engine) -> set[str]:
    with engine.connect() as conn:
        return {
            r[0]
            for r in conn.execute(
                sa.text("SELECT column_name FROM information_schema.columns WHERE table_name = 'org_sources'")
            )
        }


def test_the_person_read_error_columns_leave_on_a_downgrade_and_come_back_on_the_upgrade(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    assert _COLUMNS <= _columns(pg_engine)
    command.downgrade(cfg, _PREV)
    assert not _COLUMNS & _columns(pg_engine)
    command.upgrade(cfg, _THIS)
    assert _COLUMNS <= _columns(pg_engine)
