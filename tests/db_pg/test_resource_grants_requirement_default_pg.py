from __future__ import annotations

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
