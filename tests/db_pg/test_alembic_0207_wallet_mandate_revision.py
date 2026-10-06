from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0206_grant_requirement_default"
_THIS = "0207_wallet_mandate_revision"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _columns(engine) -> dict[str, dict]:
    return {c["name"]: c for c in sa.inspect(engine).get_columns("spending_mandates")}


def test_upgrade_adds_revision_with_default_one_and_downgrade_drops_it(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    assert "revision" not in _columns(pg_engine)
    command.upgrade(cfg, _THIS)
    column = _columns(pg_engine)["revision"]
    assert column["nullable"] is False
    command.downgrade(cfg, _PREV)
    assert "revision" not in _columns(pg_engine)
    command.upgrade(cfg, _THIS)
