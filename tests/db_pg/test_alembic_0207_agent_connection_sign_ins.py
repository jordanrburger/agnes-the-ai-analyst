from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0206_grant_requirement_default"
_THIS = "0207_agent_connection_sign_ins"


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
    columns = {c["name"] for c in sa.inspect(pg_engine).get_columns("agent_connection_sign_ins")}
    assert columns == {"agent_id", "source_id", "mode", "set_at", "set_by"}
    pk = sa.inspect(pg_engine).get_pk_constraint("agent_connection_sign_ins")
    assert pk["constrained_columns"] == ["agent_id", "source_id"]
    command.downgrade(cfg, _PREV)
    assert "agent_connection_sign_ins" not in sa.inspect(pg_engine).get_table_names()
    command.upgrade(cfg, _THIS)
