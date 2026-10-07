"""Unit tests for ClaudeMdTemplateRepository."""

import pytest

from src.repositories.claude_md_template import ClaudeMdTemplateRepository
from tests._system_db import migrated_system_db


@pytest.fixture
def conn(tmp_path):
    db_path = tmp_path / "system.duckdb"
    c = migrated_system_db(str(db_path))
    yield c
    c.close()


def test_get_returns_none_on_fresh_install(conn):
    repo = ClaudeMdTemplateRepository(conn)
    row = repo.get()
    assert row is not None
    assert row["content"] is None  # default sentinel


def test_set_stores_content(conn):
    repo = ClaudeMdTemplateRepository(conn)
    repo.set("# {{ instance.name }}", updated_by="admin@example.com")
    row = repo.get()
    assert row["content"] == "# {{ instance.name }}"
    assert row["updated_by"] == "admin@example.com"
    assert row["updated_at"] is not None


def test_reset_clears_content(conn):
    repo = ClaudeMdTemplateRepository(conn)
    repo.set("custom template", updated_by="admin@example.com")
    repo.reset(updated_by="admin@example.com")
    row = repo.get()
    assert row["content"] is None
