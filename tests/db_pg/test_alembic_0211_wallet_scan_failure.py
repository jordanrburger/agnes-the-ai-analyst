from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PARENTS = ("0210_notifications", "0201_bigquery_enforcement_epoch")
_THIS = "0211_wallet_scan_failure"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _columns(engine) -> dict[str, dict]:
    return {c["name"]: c for c in sa.inspect(engine).get_columns("wallets")}


def test_upgrade_adds_nullable_scan_failure_columns_and_downgrade_drops_them(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    for parent in _PARENTS:
        command.upgrade(cfg, parent)
    assert "scan_failure" not in _columns(pg_engine)
    command.upgrade(cfg, _THIS)
    columns = _columns(pg_engine)
    assert columns["scan_failure"]["nullable"] is True
    assert columns["scan_failed_at"]["nullable"] is True
    command.downgrade(cfg, _PARENTS[0])
    assert "scan_failure" not in _columns(pg_engine)
    assert "scan_failed_at" not in _columns(pg_engine)
    command.upgrade(cfg, _THIS)
