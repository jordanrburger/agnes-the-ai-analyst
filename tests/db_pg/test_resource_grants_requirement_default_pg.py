from __future__ import annotations

import uuid
from pathlib import Path

import pytest
import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]
BEFORE_REVISION = "0205_cs_example_imports"
AFTER_REVISION = "0206_grant_requirement_default"


@pytest.fixture(autouse=True)
def _auto_membership_mode(monkeypatch):
    monkeypatch.setenv("AGNES_STACK_AUTO_MEMBERSHIP", "1")


def _alembic_config(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def test_0206_backfills_a_grant_written_without_a_requirement(pg_engine):
    from alembic import command

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, BEFORE_REVISION)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO user_groups (id, name, is_system, created_by) VALUES ('g1', 'Team', FALSE, 'a')")
        )
        conn.execute(
            sa.text(
                "INSERT INTO resource_grants (id, group_id, resource_type, resource_id) "
                "VALUES ('r-null', 'g1', 'marketplace_plugin', 'mkt/one')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO resource_grants (id, group_id, resource_type, resource_id, requirement) "
                "VALUES ('r-req', 'g1', 'marketplace_plugin', 'mkt/two', 'required')"
            )
        )
        assert conn.execute(sa.text("SELECT requirement FROM resource_grants WHERE id = 'r-null'")).scalar() is None

    command.upgrade(cfg, AFTER_REVISION)

    with pg_engine.begin() as conn:
        rows = dict(conn.execute(sa.text("SELECT id, requirement FROM resource_grants")).all())
        assert rows == {"r-null": "available", "r-req": "required"}
        conn.execute(
            sa.text(
                "INSERT INTO resource_grants (id, group_id, resource_type, resource_id) "
                "VALUES ('r-new', 'g1', 'marketplace_plugin', 'mkt/three')"
            )
        )
        assert conn.execute(sa.text("SELECT requirement FROM resource_grants WHERE id = 'r-new'")).scalar() == (
            "available"
        )

    command.downgrade(cfg, BEFORE_REVISION)


def test_grant_created_without_a_requirement_reaches_the_members_stack(seeded_app_both):
    from app.resource_types import ResourceType
    from app.services.stack_resolver import StackResolver
    from src.repositories import (
        data_packages_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
    )

    gid = user_groups_repo().create(name="Company", description="x")["id"]
    user_group_members_repo().add_member("analyst1", gid, source="admin")
    created = data_packages_repo().create(
        name="CRM", slug="crm", description="d", icon="x", color="#abc", created_by="a"
    )
    ensured = data_packages_repo().create(
        name="Jira", slug="jira", description="d", icon="x", color="#abc", created_by="a"
    )
    resource_grants_repo().create(
        group_id=gid, resource_type="data_package", resource_id=created, assigned_by="a", source="access_page"
    )
    resource_grants_repo().ensure_grant(group_id=gid, resource_type="data_package", resource_id=ensured)

    rows = resource_grants_repo().list_for_groups([gid], "data_package")
    assert {r["requirement"] for r in rows} == {"available"}

    resolver = StackResolver()
    assert {e.id for e in resolver.browse("analyst1", ResourceType.DATA_PACKAGE)} >= {created, ensured}
    assert {e.id for e in resolver.stack("analyst1", ResourceType.DATA_PACKAGE)} >= {created, ensured}


def test_substitute_default_materialises_a_string_literal():
    from scripts.migrate_duckdb_to_pg.tasks import _substitute_default

    assert _substitute_default(None, "'available'") == "available"
    assert _substitute_default(None, "'available'::character varying") == "available"
    assert _substitute_default(None, "'it''s'") == "it's"
    assert _substitute_default("required", "'available'") == "required"


def test_cutover_from_a_pre_0206_source_carries_a_null_tier_as_available(pg_engine):
    from alembic import command

    from scripts.db_state_migrator import alembic_upgrade_head, copy_pg_to_pg

    source_db = f"src_{uuid.uuid4().hex[:12]}"
    admin = pg_engine.execution_options(isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(sa.text(f'CREATE DATABASE "{source_db}"'))
    source_url = pg_engine.url.set(database=source_db)
    source = sa.create_engine(source_url)
    try:
        command.upgrade(_alembic_config(source_url.render_as_string(hide_password=False)), "heads")
        with source.begin() as conn:
            conn.execute(sa.text("ALTER TABLE resource_grants ALTER COLUMN requirement DROP DEFAULT"))
            conn.execute(sa.text("ALTER TABLE resource_grants ALTER COLUMN requirement DROP NOT NULL"))
            conn.execute(
                sa.text(
                    "INSERT INTO user_groups (id, name, is_system, created_by) VALUES ('g1', 'Team', FALSE, 'a')"
                )
            )
            conn.execute(
                sa.text(
                    "INSERT INTO resource_grants (id, group_id, resource_type, resource_id) "
                    "VALUES ('r-null', 'g1', 'marketplace_plugin', 'mkt/one')"
                )
            )

        target_url = pg_engine.url.render_as_string(hide_password=False)
        alembic_upgrade_head(target_url)
        copy_pg_to_pg(source_url.render_as_string(hide_password=False), target_url)

        with pg_engine.connect() as conn:
            assert (
                conn.execute(sa.text("SELECT requirement FROM resource_grants WHERE id = 'r-null'")).scalar()
                == "available"
            )
    finally:
        source.dispose()
        with admin.connect() as conn:
            conn.execute(sa.text(f'DROP DATABASE IF EXISTS "{source_db}" WITH (FORCE)'))
