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


def _scope(conn, agent_id: str, item_type: str, item_id: str, granted_by: str | None = None) -> None:
    conn.execute(
        sa.text("INSERT INTO agent_scope (agent_id, item_type, item_id, granted_by) VALUES (:a, :t, :i, :g)"),
        {"a": agent_id, "t": item_type, "i": item_id, "g": granted_by},
    )


def _agent(conn, agent_id: str, owner: str) -> None:
    conn.execute(
        sa.text("INSERT INTO agents (id, owner_user_id, name, slug) VALUES (:id, :owner, :id, :id)"),
        {"id": agent_id, "owner": owner},
    )


def _admin(conn, user_id: str) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO user_groups (id, name, is_system) VALUES ('g-admin', 'Admin', TRUE) ON CONFLICT DO NOTHING"
        )
    )
    group_id = conn.execute(sa.text("SELECT id FROM user_groups WHERE name = 'Admin'")).scalar_one()
    conn.execute(
        sa.text("INSERT INTO user_group_members (user_id, group_id, source) VALUES (:u, :g, 'admin')"),
        {"u": user_id, "g": group_id},
    )


def _rows(conn, agents: tuple[str, ...] = ("a1", "a2")) -> set[tuple]:
    return {
        tuple(r)
        for r in conn.execute(
            sa.text("SELECT agent_id, item_type, item_id FROM agent_scope WHERE agent_id = ANY(:ids)"),
            {"ids": list(agents)},
        ).all()
    }


def _grants(conn, agents: tuple[str, ...]) -> set[tuple]:
    return {
        tuple(r)
        for r in conn.execute(
            sa.text("SELECT agent_id, item_id, granted_by FROM agent_scope WHERE agent_id = ANY(:ids)"),
            {"ids": list(agents)},
        ).all()
    }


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


def test_0222_collision_keeps_the_stronger_grant_in_either_order(pg_engine):
    from alembic import command

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        _marketplace(conn, "team")
        _entity(conn, "e1")
        _admin(conn, "adm")
        _admin(conn, "owner-admin")
        for agent_id, owner in (
            ("c1", "owner"),
            ("c2", "owner"),
            ("c3", "owner"),
            ("c4", "owner"),
            ("c5", "owner-admin"),
        ):
            _agent(conn, agent_id, owner)
        _scope(conn, "c1", "plugin", "flea-e1", "adm")
        _scope(conn, "c1", "plugin", "e1", "owner")
        _scope(conn, "c2", "plugin", "flea-e1", "owner")
        _scope(conn, "c2", "plugin", "e1", "adm")
        _scope(conn, "c3", "plugin", "curated-team/p1", "adm")
        _scope(conn, "c3", "plugin", "team/p1", None)
        _scope(conn, "c4", "plugin", "curated-team/p1", "bob")
        _scope(conn, "c4", "plugin", "team/p1", "owner")
        _scope(conn, "c5", "plugin", "flea-e1", "owner-admin")
        _scope(conn, "c5", "plugin", "e1", "bob")

    command.upgrade(cfg, _THIS)

    with pg_engine.connect() as conn:
        grants = _grants(conn, ("c1", "c2", "c3", "c4", "c5"))
    assert grants == {
        ("c1", "e1", "adm"),
        ("c2", "e1", "adm"),
        ("c3", "team/p1", "adm"),
        ("c4", "team/p1", "owner"),
        ("c5", "e1", "bob"),
    }
