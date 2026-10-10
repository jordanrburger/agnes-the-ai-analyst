"""Tests for the Alembic skeleton: env loads, baseline runs cleanly,
upgrade head from an empty DB only creates alembic_version.

These tests are RED before the migrations/ directory + alembic.ini exist;
they go GREEN once Phase B is wired.
"""

from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa


REPO_ROOT = Path(__file__).resolve().parents[2]


def _alembic_config(db_url: str):
    """Build an Alembic Config pointed at the repo's migrations/ dir.

    URL is passed via ``cfg.attributes`` rather than
    ``cfg.set_main_option("sqlalchemy.url", ...)`` because configparser
    interpolates ``%`` characters, which breaks pgserver/Cloud SQL Unix-
    socket URLs that contain percent-encoded paths.
    """
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def test_baseline_upgrade_creates_only_alembic_version(pg_engine):
    """With ONLY the baseline (empty) revision in the chain, the DB should
    have exactly one table: ``alembic_version``. This forces step 4 of
    the TDD plan — if someone accidentally adds DDL to the baseline, this
    test fires red.
    """
    from alembic import command

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, "base+1")  # baseline only (one step above empty)

    inspector = sa.inspect(pg_engine)
    user_tables = [t for t in inspector.get_table_names(schema="public") if not t.startswith("pg_")]
    # The baseline is allowed to create exactly one table: alembic_version.
    assert user_tables == ["alembic_version"], f"baseline must not create user tables; found: {user_tables}"
