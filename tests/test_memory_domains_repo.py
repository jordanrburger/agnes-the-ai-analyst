"""Repository tests for ``memory_domains`` (v49).

The schema migration seeds six canonical rows (md_finance, md_engineering, …)
so a freshly-migrated DB starts non-empty. Each test explicitly wipes the
seeded rows when it needs a clean slate; otherwise it relies on them.
"""

import duckdb
import pytest

from src.repositories.memory_domains import MemoryDomainsRepository
from tests._system_db import migrated_system_db


@pytest.fixture
def repo():
    conn = migrated_system_db()
    return MemoryDomainsRepository(conn)


@pytest.fixture
def clean_repo(repo):
    """Drop seeded canonical domains for tests that need a known-empty table."""
    repo.conn.execute("DELETE FROM knowledge_item_domains")
    repo.conn.execute("DELETE FROM memory_domains")
    return repo


class TestCreateAndRead:
    def test_create_assigns_md_prefix_id(self, clean_repo):
        did = clean_repo.create(
            name="Sales coaching", slug="sales-coaching",
            description=None, icon="🎯", color="#abc", created_by="admin",
        )
        assert did.startswith("md_")

    def test_get(self, clean_repo):
        did = clean_repo.create(
            name="Sales coaching", slug="sales-coaching",
            description=None, icon=None, color=None, created_by="admin",
        )
        d = clean_repo.get(did)
        assert d["slug"] == "sales-coaching"
        assert d["name"] == "Sales coaching"

    def test_get_returns_none_for_unknown(self, clean_repo):
        assert clean_repo.get("md_nope") is None

    def test_get_by_slug(self, clean_repo):
        clean_repo.create(
            name="Sales coaching", slug="sales-coaching",
            description=None, icon=None, color=None, created_by="admin",
        )
        d = clean_repo.get_by_slug("sales-coaching")
        assert d is not None
        assert d["name"] == "Sales coaching"

    def test_exists_by_slug(self, clean_repo):
        clean_repo.create(
            name="Sales coaching", slug="sales-coaching",
            description=None, icon=None, color=None, created_by="admin",
        )
        assert clean_repo.exists_by_slug("sales-coaching") is True
        assert clean_repo.exists_by_slug("missing") is False


class TestSeededCanonicalDomains:
    """v49 migration seeds six canonical rows — the repo should surface them."""

    def test_canonical_slugs_present(self, repo):
        slugs = {d["slug"] for d in repo.list()}
        assert {"finance", "engineering", "product", "data",
                "operations", "infrastructure"}.issubset(slugs)


class TestUpdate:
    def test_update_metadata(self, clean_repo):
        did = clean_repo.create(
            name="Finance", slug="finance",
            description="old", icon=None, color=None, created_by="admin",
        )
        clean_repo.update(did, name="Finance+", description="new",
                          icon="💰", color="#dcfce7")
        d = clean_repo.get(did)
        assert d["name"] == "Finance+"
        assert d["description"] == "new"
        assert d["icon"] == "💰"
        assert d["color"] == "#dcfce7"

    def test_update_partial_keeps_other_fields(self, clean_repo):
        did = clean_repo.create(
            name="Finance", slug="finance", description="desc",
            icon="💰", color="#abc", created_by="admin",
        )
        clean_repo.update(did, name="Finance+")
        d = clean_repo.get(did)
        assert d["description"] == "desc"
        assert d["icon"] == "💰"


class TestDelete:
    def test_delete_hides_row_from_get(self, clean_repo):
        # v54: delete() is now a soft delete (sets deleted_at).
        did = clean_repo.create(
            name="Finance", slug="finance", description=None,
            icon=None, color=None, created_by="admin",
        )
        clean_repo.delete(did)
        assert clean_repo.get(did) is None
        assert clean_repo.get(did, include_deleted=True) is not None

    def test_restore_brings_row_back(self, clean_repo):
        did = clean_repo.create(
            name="Finance", slug="finance", description=None,
            icon=None, color=None, created_by="admin",
        )
        clean_repo.delete(did)
        assert clean_repo.get(did) is None
        clean_repo.restore(did)
        assert clean_repo.get(did) is not None

    def test_hard_delete_removes_the_row(self, clean_repo):
        did = clean_repo.create(
            name="Finance", slug="finance", description=None,
            icon=None, color=None, created_by="admin",
        )
        clean_repo.hard_delete(did)
        assert clean_repo.get(did, include_deleted=True) is None


class TestSlugUniqueness:
    def test_duplicate_slug_raises(self, clean_repo):
        clean_repo.create(
            name="Finance", slug="finance", description=None,
            icon=None, color=None, created_by="admin",
        )
        with pytest.raises(duckdb.ConstraintException):
            clean_repo.create(
                name="Finance B", slug="finance", description=None,
                icon=None, color=None, created_by="admin",
            )
