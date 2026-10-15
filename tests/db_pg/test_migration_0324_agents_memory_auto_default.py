from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]
_THIS = "0324_agents_memory_auto_default"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _previous(cfg) -> str:
    from alembic.script import ScriptDirectory

    down = ScriptDirectory.from_config(cfg).get_revision(_THIS).down_revision
    assert isinstance(down, str)
    return down


def _agent(conn, agent_id: str, *, mode: str, is_default: bool, deleted: bool = False) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO agents (id, owner_user_id, name, slug, memory_write_mode, is_default, deleted_at) "
            "VALUES (:id, :owner, :id, :id, :mode, :is_default, CASE WHEN :deleted THEN now() END)"
        ),
        {"id": agent_id, "owner": f"owner_{agent_id}", "mode": mode, "is_default": is_default, "deleted": deleted},
    )


def test_upgrade_switches_only_default_agents_still_on_propose_and_marks_them(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _previous(cfg))
    with pg_engine.begin() as conn:
        _agent(conn, "default_propose", mode="propose", is_default=True)
        _agent(conn, "deleted_default_propose", mode="propose", is_default=True, deleted=True)
        _agent(conn, "default_off", mode="off", is_default=True)
        _agent(conn, "default_auto", mode="auto", is_default=True)
        _agent(conn, "named_propose", mode="propose", is_default=False)
    command.upgrade(cfg, _THIS)
    with pg_engine.connect() as conn:
        rows = {
            r.id: (r.memory_write_mode, r.memory_auto_notice_at is not None)
            for r in conn.execute(sa.text("SELECT id, memory_write_mode, memory_auto_notice_at FROM agents"))
        }
    assert rows == {
        "default_propose": ("auto", True),
        "deleted_default_propose": ("auto", True),
        "default_off": ("off", False),
        "default_auto": ("auto", False),
        "named_propose": ("propose", False),
    }
    command.downgrade(cfg, _previous(cfg))
    with pg_engine.connect() as conn:
        columns = {c["name"] for c in sa.inspect(conn).get_columns("agents")}
    assert "memory_auto_notice_at" not in columns
