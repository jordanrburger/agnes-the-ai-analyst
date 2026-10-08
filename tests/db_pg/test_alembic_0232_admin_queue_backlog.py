from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0231_admin_queue_per_item_since"
_THIS = "0232_admin_queue_backlog"


def _alembic_config(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def test_0224_creates_the_backlog_table_and_downgrades_cleanly(pg_engine):
    from alembic import command

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO admin_queue_backlog (queue_key, item_id) VALUES ('q', 'i')"))
        conn.execute(sa.text("INSERT INTO admin_queue_backlog (queue_key, item_id) VALUES ('q', 'j')"))
    command.downgrade(cfg, _PREV)
    with pg_engine.connect() as conn:
        assert "admin_queue_backlog" not in sa.inspect(conn).get_table_names()
