from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

from src.repositories.data_app_agent_access_pg import DataAppAgentAccessPgRepository
from src.repositories.data_apps_pg import DataAppsPgRepository
from src.repositories.users_pg import UsersPgRepository

REPO_ROOT = Path(__file__).resolve().parents[2]
_PREV = "0601_artifact_reader_drafts"
_THIS = "0631_data_app_agent_access"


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


def test_the_write_list_is_separate_and_one_agent_is_added_once(pg_engine_at_head):
    from src.repositories.data_app_agent_access_pg import add_append_agent_on, append_agent_held_on

    app_id = _app(pg_engine_at_head)
    repo = DataAppAgentAccessPgRepository(pg_engine_at_head)
    read = repo.set_access(app_id, enabled=True, agent_ids=["a1"], set_agents=True, updated_by="owner1")
    assert read["allowed_agent_ids"] == ["a1"] and read["append_agent_ids"] is None
    with pg_engine_at_head.begin() as conn:
        assert append_agent_held_on(conn, app_id, "a1") is False
        assert add_append_agent_on(conn, app_id, "a1", "owner1") is True
        assert add_append_agent_on(conn, app_id, "a1", "owner1") is False
        assert add_append_agent_on(conn, app_id, "a2", "owner1") is True
        assert append_agent_held_on(conn, app_id, "a1") is True
    row = repo.get(app_id)
    assert row["append_agent_ids"] == ["a1", "a2"] and row["allowed_agent_ids"] == ["a1"] and row["enabled"] is True
    cleared = repo.set_access(
        app_id,
        enabled=None,
        agent_ids=None,
        set_agents=False,
        updated_by="owner1",
        append_agent_ids=[],
        set_append=True,
    )
    assert cleared["append_agent_ids"] == [] and cleared["allowed_agent_ids"] == ["a1"]


def test_a_change_to_the_write_list_applies_to_the_list_as_it_is_stored(pg_engine_at_head):
    app_id = _app(pg_engine_at_head)
    repo = DataAppAgentAccessPgRepository(pg_engine_at_head)
    kwargs = {"enabled": None, "agent_ids": None, "set_agents": False, "updated_by": "owner1"}
    first = repo.set_access(app_id, append_add=["a1", "a2"], **kwargs)
    assert first["append_agent_ids"] == ["a1", "a2"]
    with pg_engine_at_head.begin() as conn:
        from src.repositories.data_app_agent_access_pg import add_append_agent_on

        add_append_agent_on(conn, app_id, "b1", "other")
    changed = repo.set_access(app_id, append_add=["a3", "a1"], append_remove=["a2"], **kwargs)
    assert changed["append_agent_ids"] == ["a1", "b1", "a3"]
    assert repo.set_access(app_id, append_remove=["zz"], **kwargs)["append_agent_ids"] == ["a1", "b1", "a3"]
    assert repo.set_access(app_id, **kwargs)["append_agent_ids"] == ["a1", "b1", "a3"]


def test_a_replacement_cannot_bring_back_a_grant_revoked_after_it_was_read(pg_engine_at_head):
    app_id = _app(pg_engine_at_head)
    repo = DataAppAgentAccessPgRepository(pg_engine_at_head)
    kwargs = {"enabled": None, "agent_ids": None, "set_agents": False, "updated_by": "owner1"}
    repo.set_access(app_id, append_add=["a1", "p1"], **kwargs)
    repo.set_access(app_id, append_remove=["p1"], **kwargs)
    replaced = repo.set_access(
        app_id, append_agent_ids=["a1", "p1", "n1"], set_append=True, append_keep=["a1", "p1"], **kwargs
    )
    assert replaced["append_agent_ids"] == ["a1", "n1"]
    second = _other_app(pg_engine_at_head)
    fresh = repo.set_access(second, append_agent_ids=["p1", "n1"], set_append=True, append_keep=["p1"], **kwargs)
    assert fresh["append_agent_ids"] == ["n1"]


def _other_app(engine) -> str:
    return DataAppsPgRepository(engine).create(slug="demo2", name="Demo 2", owner_user_id="owner1")
