from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

from src.repositories.data_app_agent_access_pg import DataAppAgentAccessPgRepository
from src.repositories.data_apps_pg import DataAppsPgRepository
from src.repositories.users_pg import UsersPgRepository

REPO_ROOT = Path(__file__).resolve().parents[2]
_PREV = "0601_artifact_reader_drafts"
_THIS = "0626_data_app_agent_access"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _app(engine) -> str:
    UsersPgRepository(engine).create(id="owner1", email="owner1@test.local", name="Owner")
    return DataAppsPgRepository(engine).create(slug="demo", name="Demo", owner_user_id="owner1")


def test_migration_upgrades_and_downgrades(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    assert "data_app_agent_access" not in sa.inspect(pg_engine).get_table_names()
    command.upgrade(cfg, _THIS)
    assert "data_app_agent_access" in sa.inspect(pg_engine).get_table_names()
    command.downgrade(cfg, _PREV)
    assert "data_app_agent_access" not in sa.inspect(pg_engine).get_table_names()


def test_enabling_and_syncing_upsert_one_row(pg_engine_at_head):
    app_id = _app(pg_engine_at_head)
    repo = DataAppAgentAccessPgRepository(pg_engine_at_head)
    assert repo.get(app_id) is None
    repo.mark_synced(app_id, "sha1", "owner1")
    row = repo.get(app_id)
    assert row["enabled"] is False and row["manifest_sha"] == "sha1" and row["synced_at"] is not None
    repo.set_enabled(app_id, True, "owner1")
    row = repo.get(app_id)
    assert row["enabled"] is True and row["manifest_sha"] == "sha1"
    repo.mark_synced(app_id, "sha2", "owner1")
    row = repo.get(app_id)
    assert row["enabled"] is True and row["manifest_sha"] == "sha2" and row["synced_by"] == "owner1"
    repo.set_enabled(app_id, False, "owner1")
    assert repo.get(app_id)["enabled"] is False


def test_the_row_goes_with_its_app(pg_engine_at_head):
    app_id = _app(pg_engine_at_head)
    repo = DataAppAgentAccessPgRepository(pg_engine_at_head)
    repo.set_enabled(app_id, True, "owner1")
    assert DataAppsPgRepository(pg_engine_at_head).delete(app_id) is True
    assert repo.get(app_id) is None
