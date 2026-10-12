from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0274_agent_memory_client_session"
_THIS = "0275_agent_action_policy"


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
    columns = {c["name"] for c in sa.inspect(pg_engine).get_columns("agent_action_tools")}
    assert columns == {"agent_id", "tool_id", "arg_constraints", "set_at", "set_by"}
    assert sa.inspect(pg_engine).get_pk_constraint("agent_action_tools")["constrained_columns"] == [
        "agent_id",
        "tool_id",
    ]
    command.downgrade(cfg, _PREV)
    assert "agent_action_tools" not in sa.inspect(pg_engine).get_table_names()
    command.upgrade(cfg, _THIS)
