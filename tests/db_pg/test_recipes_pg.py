"""Integration tests for RecipesPgRepository.

PG-side smoke. Cross-engine parity covered in Task 1D.4 contract test.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def repo(pg_engine):
    """Per-test repo bound to a freshly-migrated PG schema."""
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)

    from src.repositories.recipes_pg import RecipesPgRepository
    return RecipesPgRepository(pg_engine)


def test_update_partial_with_related_table_ids_jsonb(repo):
    rid = repo.create(
        slug="x",
        title="X",
        description="old",
        icon=None,
        color=None,
        sql_template=None,
        related_table_ids=None,
        created_by="u",
    )
    repo.update(rid, description="new", related_table_ids=["orders"])
    row = repo.get(rid)
    assert row["description"] == "new"
    assert row["related_table_ids"] == ["orders"]
