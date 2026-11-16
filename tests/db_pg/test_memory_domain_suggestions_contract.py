"""Cross-engine contract tests for the memory_domain_suggestions repository.

Parametrises over [DuckDB impl, Postgres impl]. The same calls go to
both; the same return shapes must come back. Any divergence is a bug in
whichever side is wrong (DuckDB is the contract authority).

Follows the pattern established in ``test_memory_domains_contract.py``
(Task 1D.2). No ``knowledge_items`` seeding here — suggestions are
standalone (no bridge table), audit-only stamping of
``created_domain_id`` is a plain scalar with no FK.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from tests._system_db import migrated_system_db

REPO_ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# repo construction helpers — one per backend
# ---------------------------------------------------------------------------

def _make_duckdb_repo(tmp_path):
    from src.repositories.memory_domain_suggestions import (
        MemoryDomainSuggestionsRepository,
    )

    conn = migrated_system_db(str(tmp_path / "duck.duckdb"))
    return MemoryDomainSuggestionsRepository(conn), conn


def _make_pg_repo(pg_engine_at_head, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    import src.db_pg as db_pg
    db_pg.dispose()
    db_pg.get_engine()

    from src.repositories.memory_domain_suggestions_pg import (
        MemoryDomainSuggestionsPgRepository,
    )
    return MemoryDomainSuggestionsPgRepository(db_pg.get_engine()), None


@pytest.fixture(params=["duckdb", "pg"])
def repo(request, tmp_path, monkeypatch):
    """Yields a memory_domain_suggestions repo bound to either DuckDB or PG."""
    backend = request.param
    if backend == "duckdb":
        repo, conn = _make_duckdb_repo(tmp_path)
        yield repo
        if conn is not None:
            conn.close()
    else:
        pg_engine_at_head = request.getfixturevalue("pg_engine_at_head")
        repo, _ = _make_pg_repo(pg_engine_at_head, monkeypatch)
        yield repo


# ---------------------------------------------------------------------------
# contract tests — same calls, same answers from both engines
# ---------------------------------------------------------------------------

def test_create_then_get(repo):
    sid = repo.create(
        name="Finance",
        description="Finance domain proposal",
        rationale="We have lots of finance facts",
        created_by="alice@example.com",
    )
    row = repo.get(sid)
    assert row is not None
    assert sid.startswith("sug_")
    assert row["id"] == sid
    assert row["name"] == "Finance"
    assert row["status"] == "pending"
    assert row["created_by"] == "alice@example.com"
    assert row["resolved_at"] is None
    assert row["created_domain_id"] is None


def test_pending_deduplicated_per_requester(repo):
    def suggest(_):
        return repo.create_or_get_pending(name="Finance", created_by="alice")

    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(suggest, range(4)))
    assert len({sid for sid, _ in results}) == 1
    assert sorted(created for _, created in results) == [False, False, False, True]
    other_id, created = repo.create_or_get_pending(name="Finance", created_by="bob")
    assert created is True
    assert other_id != results[0][0]
    repo.resolve(results[0][0], status="rejected", resolved_by="admin")
    new_id, created = repo.create_or_get_pending(name="Finance", created_by="alice")
    assert created is True
    assert new_id != results[0][0]


@pytest.mark.parametrize("requester", [{}, {"created_by": None}])
def test_pending_deduplicated_without_requester(repo, requester):
    def suggest(_):
        return repo.create_or_get_pending(name="Ops", **requester)

    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(suggest, range(4)))
    assert len({sid for sid, _ in results}) == 1
    assert sorted(created for _, created in results) == [False, False, False, True]
    again, created = repo.create_or_get_pending(name="Ops", created_by=None)
    assert (again, created) == (results[0][0], False)
    assert len([r for r in repo.list() if r["name"] == "Ops"]) == 1


def test_count_pending(repo):
    repo.create(name="A", description=None, rationale=None, created_by="u")
    repo.create(name="B", description=None, rationale=None, created_by="u")
    assert repo.count_pending() == 2


def test_resolve_to_approved(repo):
    sid = repo.create(
        name="X", description=None, rationale=None, created_by="u",
    )
    ok = repo.resolve(
        sid,
        status="approved",
        resolved_by="admin@example.com",
        created_domain_id="md_abc",
    )
    assert ok is True
    row = repo.get(sid)
    assert row["status"] == "approved"
    assert row["created_domain_id"] == "md_abc"
    assert row["resolved_at"] is not None
    assert row["resolved_by"] == "admin@example.com"


def test_list_filtered_by_status(repo):
    a = repo.create(name="A", description=None, rationale=None, created_by="u")
    b = repo.create(name="B", description=None, rationale=None, created_by="u")
    repo.resolve(
        a,
        status="approved",
        resolved_by="admin@example.com",
        created_domain_id="md_x",
    )
    pending = repo.list(status="pending")
    assert len(pending) == 1
    assert pending[0]["id"] == b
