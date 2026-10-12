"""Cross-engine contract tests for the memory_domains repository.

Parametrises over [DuckDB impl, Postgres impl]. The same calls go to
both; the same return shapes must come back. Any divergence is a bug in
whichever side is wrong (DuckDB is the contract authority).

Follows the pattern established in ``test_data_packages_contract.py``
(Task 1D.1).
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# repo construction helpers — one per backend
# ---------------------------------------------------------------------------


def _make_duckdb_repo(tmp_path):
    from src.db import _ensure_schema
    from src.repositories.memory_domains import MemoryDomainsRepository

    conn = duckdb.connect(str(tmp_path / "duck.duckdb"))
    _ensure_schema(conn)
    return MemoryDomainsRepository(conn), conn


def _make_pg_repo(pg_engine, monkeypatch):
    """Run migrations on the per-test PG engine, then return a PG repo."""
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)

    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine.url))
    import src.db_pg as db_pg

    db_pg.dispose()
    db_pg.get_engine()

    from src.repositories.memory_domains_pg import MemoryDomainsPgRepository

    return MemoryDomainsPgRepository(db_pg.get_engine()), None


@pytest.fixture(params=["duckdb", "pg"])
def repo(request, tmp_path, pg_engine, monkeypatch):
    """Yields a memory_domains repo bound to either DuckDB or PG."""
    backend = request.param
    if backend == "duckdb":
        repo, conn = _make_duckdb_repo(tmp_path)
        yield repo
        if conn is not None:
            conn.close()
    else:
        repo, _ = _make_pg_repo(pg_engine, monkeypatch)
        yield repo


# ---------------------------------------------------------------------------
# contract tests — same calls, same answers from both engines
# ---------------------------------------------------------------------------


def test_create_then_get_consistent(repo):
    did = repo.create(
        name="Sales",
        slug="sales",
        description="d",
        icon=None,
        color=None,
        created_by="u",
    )
    row = repo.get(did)
    assert row is not None
    assert did.startswith("md_")
    assert row["id"] == did
    assert row["slug"] == "sales"
    assert row["name"] == "Sales"
    assert row["description"] == "d"
    assert row["created_by"] == "u"


def test_get_by_slug_consistent(repo):
    did = repo.create(
        name="A",
        slug="a",
        description=None,
        icon=None,
        color=None,
        created_by="u",
    )
    found = repo.get_by_slug("a")
    assert found is not None
    assert found["id"] == did
    assert repo.get_by_slug("missing") is None


def test_exists_by_slug_consistent(repo):
    repo.create(
        name="X",
        slug="x",
        description=None,
        icon=None,
        color=None,
        created_by="u",
    )
    assert repo.exists_by_slug("x") is True
    assert repo.exists_by_slug("nope") is False


def test_ensure_seed_inserts_deterministic_id_then_noops(repo):
    """``ensure_seed`` (the lifespan canonical-domain seed) inserts under the
    caller-supplied deterministic id — unlike ``create``, which generates
    ``md_<uuid12>`` — and a second call is a no-op on both engines."""
    inserted = repo.ensure_seed(domain_id="md_probe", slug="probe", name="Probe", icon="🧪", color="#eeeeee")
    assert inserted is True
    row = repo.get_by_slug("probe")
    assert row is not None
    assert row["id"] == "md_probe"
    assert row["name"] == "Probe"
    assert row["icon"] == "🧪"
    assert row["color"] == "#eeeeee"
    assert row["status"] == "prod"
    assert row["created_by"] == "system:seed"

    again = repo.ensure_seed(domain_id="md_probe", slug="probe", name="Probe", icon="🧪", color="#eeeeee")
    assert again is False


def test_ensure_seed_never_modifies_existing_row(repo):
    """Admin customizations survive the boot-time re-seed."""
    repo.ensure_seed(domain_id="md_probe", slug="probe", name="Probe", icon=None, color=None)
    repo.update("md_probe", name="Renamed by admin")

    assert repo.ensure_seed(domain_id="md_probe", slug="probe", name="Probe", icon=None, color=None) is False
    assert repo.get("md_probe")["name"] == "Renamed by admin"


def test_ensure_seed_does_not_resurrect_soft_deleted(repo):
    """An admin-deleted canonical domain stays deleted across reboots — the
    soft-deleted row still holds its slug, so the seed insert no-ops."""
    repo.ensure_seed(domain_id="md_probe", slug="probe", name="Probe", icon=None, color=None)
    repo.delete("md_probe")

    assert repo.ensure_seed(domain_id="md_probe", slug="probe", name="Probe", icon=None, color=None) is False
    assert repo.get_by_slug("probe") is None
    assert repo.get("md_probe", include_deleted=True) is not None


def test_delete_round_trip(repo):
    """Soft delete hides the row; include_deleted reveals it; restore brings it back."""
    did = repo.create(
        name="X",
        slug="ghost",
        description=None,
        icon=None,
        color=None,
        created_by="u",
    )
    repo.delete(did)
    assert repo.get(did) is None
    assert repo.get_by_slug("ghost") is None
    assert repo.get(did, include_deleted=True) is not None
    repo.restore(did)
    assert repo.get(did) is not None
