from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0230_share_requests_owner_seen"
_THIS = "0232_admin_queue_per_item_since"


def _alembic_config(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def test_0223_adds_a_nullable_cutoff_and_keeps_existing_counts(pg_engine):
    from alembic import command

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO admin_queue_notification_state (queue_key, last_count) VALUES ('q', 4)"))

    command.upgrade(cfg, _THIS)

    with pg_engine.connect() as conn:
        row = conn.execute(
            sa.text("SELECT last_count, per_item_since FROM admin_queue_notification_state WHERE queue_key = 'q'")
        ).one()
    assert row.last_count == 4 and row.per_item_since is None

    command.downgrade(cfg, _PREV)
    with pg_engine.connect() as conn:
        columns = {c["name"] for c in sa.inspect(conn).get_columns("admin_queue_notification_state")}
    assert "per_item_since" not in columns
