from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg_only

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0618_directory_person_read_error"
_THIS = "0620_remove_maintainer_ops"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _seed(conn) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO data_packages (id, name, slug, created_by) VALUES "
            "('pkg-ops', 'Agnes Ops', 'agnes-ops', 'system_seed'), ('pkg-other', 'Other', 'other', 'admin')"
        ),
    )
    conn.execute(
        sa.text(
            "INSERT INTO user_groups (id, name, is_system, created_by) VALUES "
            "('g-maint', 'Maintainer', TRUE, 'system:seed'), ('g-other', 'Analysts', FALSE, 'admin')"
        ),
    )
    conn.execute(
        sa.text(
            "INSERT INTO user_group_members (user_id, group_id, source) VALUES "
            "('u1', 'g-maint', 'admin'), ('u2', 'g-other', 'admin')"
        )
    )
    conn.execute(
        sa.text(
            "INSERT INTO resource_grants (id, group_id, resource_type, resource_id, resource_id_data_package) VALUES "
            "('rg-ops', 'g-maint', 'data_package', 'pkg-ops', 'pkg-ops'), "
            "('rg-other', 'g-other', 'data_package', 'pkg-other', 'pkg-other')"
        )
    )


def _names(engine, table: str, column: str) -> set[str]:
    with engine.connect() as conn:
        return {r[0] for r in conn.execute(sa.text(f"SELECT {column} FROM {table}"))}


def test_the_seeded_ops_package_group_and_grant_are_removed_and_nothing_else(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        _seed(conn)
    command.upgrade(cfg, _THIS)
    assert _names(pg_engine, "data_packages", "slug") == {"other"}
    groups = _names(pg_engine, "user_groups", "name")
    assert "Analysts" in groups
    assert "Maintainer" not in groups
    assert _names(pg_engine, "user_group_members", "user_id") == {"u2"}
    assert _names(pg_engine, "resource_grants", "id") == {"rg-other"}
    command.downgrade(cfg, _PREV)
    command.upgrade(cfg, _THIS)


def test_a_maintainer_group_with_other_grants_is_kept_and_stops_being_a_system_group(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        _seed(conn)
        conn.execute(
            sa.text(
                "INSERT INTO resource_grants (id, group_id, resource_type, resource_id, resource_id_data_package) "
                "VALUES ('rg-extra', 'g-maint', 'data_package', 'pkg-other', 'pkg-other')"
            )
        )
    command.upgrade(cfg, _THIS)
    with pg_engine.connect() as conn:
        is_system = conn.execute(sa.text("SELECT is_system FROM user_groups WHERE name = 'Maintainer'")).scalar()
    assert is_system is False
    assert _names(pg_engine, "user_group_members", "user_id") == {"u1", "u2"}
    assert _names(pg_engine, "resource_grants", "id") == {"rg-other", "rg-extra"}
