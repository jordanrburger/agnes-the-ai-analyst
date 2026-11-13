from __future__ import annotations

import uuid
from pathlib import Path

import pytest
import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0544_semantic_dataset_links"
_THIS = "0545_mcp_source_everyone_scope"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _group(conn, name: str) -> str:
    gid = uuid.uuid4().hex
    conn.execute(
        sa.text("INSERT INTO user_groups (id, name, is_system, created_by) VALUES (:id, :n, :s, 'test')"),
        {"id": gid, "n": name, "s": name == "Everyone"},
    )
    return gid


def _user(conn, uid: str, kind: str, *groups: str) -> None:
    conn.execute(
        sa.text("INSERT INTO users (id, email, name, kind) VALUES (:id, :e, :id, :k)"),
        {"id": uid, "e": f"{uid}@example.com", "k": kind},
    )
    for gid in groups:
        conn.execute(
            sa.text(
                "INSERT INTO user_group_members (user_id, group_id, source, added_by) "
                "VALUES (:u, :g, 'system_seed', 'test')"
            ),
            {"u": uid, "g": gid},
        )


def _grant(conn, group_id: str, resource_type: str, resource_id: str) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO resource_grants (id, group_id, resource_type, resource_id, source) "
            "VALUES (:id, :g, :rt, :ri, 'mcp_member_access')"
        ),
        {"id": uuid.uuid4().hex, "g": group_id, "rt": resource_type, "ri": resource_id},
    )


def _reach(conn) -> set[tuple[str, str, str]]:
    rows = conn.execute(
        sa.text(
            "SELECT m.user_id, rg.resource_type, rg.resource_id FROM resource_grants rg "
            "JOIN user_group_members m ON m.group_id = rg.group_id "
            "UNION "
            "SELECT u.id, rg.resource_type, rg.resource_id FROM resource_grants rg "
            "JOIN users u ON u.kind = 'human' WHERE rg.scope = 'everyone'"
        )
    ).all()
    return {tuple(r) for r in rows}


@pytest.mark.parametrize("group_holds_everyone", [True, False], ids=["group-holds-everyone", "group-is-a-subset"])
def test_mcp_source_grants_on_everyone_reach_every_person(pg_engine, group_holds_everyone):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        everyone = _group(conn, "Everyone")
        ops = _group(conn, "Ops")
        _user(conn, "u_in", "human", everyone, ops)
        _user(conn, "u_out", "human", *([everyone] if group_holds_everyone else []))
        _user(conn, "svc", "service")
        _grant(conn, everyone, "mcp_source", "src_everyone")
        _grant(conn, ops, "mcp_source", "src_ops")
        _grant(conn, everyone, "marketplace_plugin", "mp/plugin")
        before = _reach(conn)

    command.upgrade(cfg, _THIS)

    with pg_engine.connect() as conn:
        after = _reach(conn)
        scopes = dict(conn.execute(sa.text("SELECT resource_id, scope FROM resource_grants")).all())
    assert scopes == {"src_everyone": "everyone", "src_ops": None, "mp/plugin": None}
    gained = {("u_out", "mcp_source", "src_everyone")} - before
    assert after - before == gained
    assert before - after == set()
    assert not any(user == "svc" for user, _, _ in after)
    command.downgrade(cfg, _PREV)
    with pg_engine.connect() as conn:
        restored = conn.execute(
            sa.text("SELECT scope FROM resource_grants WHERE resource_id = 'src_everyone'")
        ).scalar()
    assert restored is None
    command.upgrade(cfg, _THIS)
