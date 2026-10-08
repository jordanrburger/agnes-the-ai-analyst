from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PARENT = "0231_drop_legacy_memory_items"
_THIS = "0232_wallet_scan_failure_detail"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _columns(engine) -> dict[str, dict]:
    return {c["name"]: c for c in sa.inspect(engine).get_columns("wallets")}


def test_upgrade_adds_a_nullable_scan_failure_detail_column_and_downgrade_drops_it(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PARENT)
    assert "scan_failure_detail" not in _columns(pg_engine)
    command.upgrade(cfg, _THIS)
    assert _columns(pg_engine)["scan_failure_detail"]["nullable"] is True
    command.downgrade(cfg, _PARENT)
    assert "scan_failure_detail" not in _columns(pg_engine)
    command.upgrade(cfg, _THIS)
