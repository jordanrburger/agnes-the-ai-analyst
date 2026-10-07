from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0221_agent_run_dispatch_identity"
_THIS = "0222_agent_scope_plugin_ids"


def _alembic_config(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _marketplace(conn, slug: str) -> None:
    conn.execute(
        sa.text("INSERT INTO marketplace_registry (id, name, url) VALUES (:id, :id, 'https://example.com/m.git')"),
        {"id": slug},
    )


def _entity(conn, entity_id: str) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO store_entities (id, owner_user_id, owner_username, type, name, version) "
            "VALUES (:id, 'u1', 'u1', 'skill', :id, '1')"
        ),
        {"id": entity_id},
    )


def _scope(conn, agent_id: str, item_type: str, item_id: str) -> None:
    conn.execute(
        sa.text("INSERT INTO agent_scope (agent_id, item_type, item_id) VALUES (:a, :t, :i)"),
        {"a": agent_id, "t": item_type, "i": item_id},
    )


def _rows(conn) -> set[tuple[str, str, str]]:
    return {tuple(r) for r in conn.execute(sa.text("SELECT agent_id, item_type, item_id FROM agent_scope")).all()}


def test_0222_rewrites_unambiguous_listing_ids_and_leaves_the_rest(pg_engine):
    from alembic import command

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        _marketplace(conn, "team")
        _marketplace(conn, "both")
        _marketplace(conn, "curated-both")
        _entity(conn, "e1")
        _entity(conn, "e2")
        _scope(conn, "a1", "plugin", "flea-e1")
        _scope(conn, "a1", "plugin", "curated-team/p1")
        _scope(conn, "a1", "plugin", "curated-both/p1")
        _scope(conn, "a1", "plugin", "curated-ghost/p1")
        _scope(conn, "a1", "plugin", "flea-unknown")
        _scope(conn, "a1", "plugin", "team/p2")
        _scope(conn, "a1", "plugin", "curated-team/")
        _scope(conn, "a1", "connection", "flea-e1")
        _scope(conn, "a2", "plugin", "flea-e2")
        _scope(conn, "a2", "plugin", "e2")
        _scope(conn, "a2", "plugin", "curated-team/p1")
        _scope(conn, "a2", "plugin", "team/p1")

    command.upgrade(cfg, _THIS)

    with pg_engine.connect() as conn:
        rows = _rows(conn)
    assert rows == {
        ("a1", "plugin", "e1"),
        ("a1", "plugin", "team/p1"),
        ("a1", "plugin", "curated-both/p1"),
        ("a1", "plugin", "curated-ghost/p1"),
        ("a1", "plugin", "flea-unknown"),
        ("a1", "plugin", "team/p2"),
        ("a1", "plugin", "curated-team/"),
        ("a1", "connection", "flea-e1"),
        ("a2", "plugin", "e2"),
        ("a2", "plugin", "team/p1"),
    }
