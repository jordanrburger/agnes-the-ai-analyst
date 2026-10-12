from __future__ import annotations

import json
from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]
_PREV = "0274_agent_memory_client_session"
_THIS = "0276_memory_audience_group_ids"

AUDIENCES = {
    "named": ("group:Finance", "group:g_fin"),
    "already_an_id": ("group:g_fin", "group:g_fin"),
    "name_equal_to_another_id": ("group:Sales", "group:g_ops"),
    "unknown": ("group:Gone", "group:Gone"),
    "everyone": ("all", "all"),
}


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _seed(conn) -> None:
    conn.execute(
        sa.text("INSERT INTO user_groups (id, name) VALUES ('g_fin', 'Finance'), ('g_ops', 'Sales'), ('Sales', 'Ops')")
    )
    for key, (before, _) in AUDIENCES.items():
        conn.execute(
            sa.text("INSERT INTO memory_items (id, current_revision, provenance) VALUES (:id, 1, 'review')"),
            {"id": key},
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_item_revisions (id, item_id, revision, title, statement, audience)"
                " VALUES (:id, :id, 1, 't', 's', :audience)"
            ),
            {"id": key, "audience": before},
        )
        conn.execute(
            sa.text(
                "INSERT INTO improvement_proposals (id, action, status, subject, payload)"
                " VALUES (:id, 'create', 'drafted', 's', CAST(:payload AS JSONB))"
            ),
            {"id": key, "payload": json.dumps({"statement": "s", "audience": before})},
        )


def _audiences(conn) -> tuple[dict, dict]:
    revisions = dict(conn.execute(sa.text("SELECT item_id, audience FROM memory_item_revisions")).all())
    proposals = dict(conn.execute(sa.text("SELECT id, payload->>'audience' FROM improvement_proposals")).all())
    return revisions, proposals


def test_upgrade_resolves_group_names_to_ids_and_leaves_ids_and_unknowns(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        _seed(conn)
    command.upgrade(cfg, _THIS)
    expected = {key: after for key, (_, after) in AUDIENCES.items()}
    with pg_engine.connect() as conn:
        assert _audiences(conn) == (expected, expected)
