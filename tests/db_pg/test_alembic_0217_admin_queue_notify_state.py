from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0216_notifications_resolved"
_THIS = "0217_admin_queue_notify_state"


def _alembic_config(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _notify(conn, *, id: str, kind: str, event_key: str) -> None:
    conn.execute(
        sa.text("INSERT INTO notifications (id, user_id, kind, title, event_key) VALUES (:id, 'u1', :kind, 'T', :ek)"),
        {"id": id, "kind": kind, "ek": event_key},
    )


def test_0217_marks_the_old_corporate_memory_notifications_handled(pg_engine):
    from alembic import command

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email, name) VALUES ('u1', 'u1@test.com', 'U1')"))
        _notify(conn, id="old", kind="corporate_memory_pending", event_key="corporate_memory_pending:2026-10-01")
        _notify(conn, id="other", kind="artifact_mention", event_key="mention:m1")

    command.upgrade(cfg, _THIS)

    with pg_engine.connect() as conn:
        rows = dict(conn.execute(sa.text("SELECT id, resolved_at IS NOT NULL FROM notifications")).all())
        tables = set(sa.inspect(conn).get_table_names())
    assert rows == {"old": True, "other": False}
    assert "admin_queue_notification_state" in tables
