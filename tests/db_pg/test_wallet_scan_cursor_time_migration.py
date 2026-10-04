from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]
REVISION = "0194_wallet_scan_cursor_time"
PREVIOUS = "0193_wallet_finance_controls"


def _config(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def test_upgrade_adds_nullable_scan_cursor_time_and_downgrade_drops_it(pg_engine):
    from alembic import command

    cfg = _config(str(pg_engine.url))
    command.upgrade(cfg, PREVIOUS)
    assert "scan_cursor_time" not in {c["name"] for c in sa.inspect(pg_engine).get_columns("wallets")}
    command.upgrade(cfg, REVISION)
    columns = {c["name"]: c for c in sa.inspect(pg_engine).get_columns("wallets")}
    assert columns["scan_cursor_time"]["nullable"] is True
    command.downgrade(cfg, PREVIOUS)
    assert "scan_cursor_time" not in {c["name"] for c in sa.inspect(pg_engine).get_columns("wallets")}


def test_single_alembic_head():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert len(heads) == 1
    assert REVISION in {rev.revision for rev in script.iterate_revisions(heads[0], "base")}
    assert script.get_revision(REVISION).down_revision == PREVIOUS
