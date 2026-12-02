"""Artifact live-data snapshots — repository contract, on Postgres.

PG-side by necessity, not by preference: ``artifact_data_snapshots`` is
Postgres-only (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend
discipline"), so Postgres is the only backend on which any of this can run.
Bootstrap follows ``tests/db_pg/test_artifacts_pg.py``.
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.db_pg.test_artifacts_pg import _mk, _upgrade


@pytest.fixture
def repos(pg_engine):
    _upgrade(pg_engine)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO users (id, email, created_at) VALUES ('u1', 'a@example.com', now()) ON CONFLICT DO NOTHING"
            )
        )

    from src.repositories.artifact_data_pg import ArtifactDataPgRepository
    from src.repositories.artifacts_pg import ArtifactsPgRepository

    pubs = ArtifactsPgRepository(pg_engine)
    return pubs, ArtifactDataPgRepository(pg_engine)


def _upsert(data, pub_id, name, **over):
    kwargs = {
        "artifact_id": pub_id,
        "query_name": name,
        "generation": 1,
        "version_number": 1,
        "queries_hash": "h1",
        "object_key": f"artifacts/{pub_id}/data/{name}.json",
        "row_count": 3,
        "bytes": 128,
        "columns": [{"name": "region", "type": "VARCHAR"}],
        "refreshed_by": "u1",
    }
    kwargs.update(over)
    with data.engine.begin() as conn:
        return data.upsert(conn, **kwargs)


def test_upsert_then_get_roundtrips_every_column(repos):
    pubs, data = repos
    pub = _mk(pubs)

    written = _upsert(data, pub["id"], "revenue")
    assert written["row_count"] == 3
    assert written["columns"] == [{"name": "region", "type": "VARCHAR"}]
    assert written["refreshed_at"] is not None

    fetched = data.get(pub["id"], "revenue")
    assert fetched["object_key"] == f"artifacts/{pub['id']}/data/revenue.json"
    assert fetched["queries_hash"] == "h1"
    assert fetched["truncated"] is False
    assert fetched["last_error"] is None


def test_get_unknown_query_is_none_not_an_error(repos):
    pubs, data = repos
    pub = _mk(pubs)
    assert data.get(pub["id"], "nope") is None


def test_upsert_overwrites_in_place_one_row_per_query(repos):
    """The object is overwritten on refresh, so the index must be too —
    a second refresh of the same query is an update, never a second row."""
    pubs, data = repos
    pub = _mk(pubs)

    _upsert(data, pub["id"], "revenue", row_count=3, generation=1)
    _upsert(data, pub["id"], "revenue", row_count=9, generation=2, truncated=True)

    rows = data.list(pub["id"])
    assert len(rows) == 1
    assert rows[0]["row_count"] == 9
    assert rows[0]["generation"] == 2
    assert rows[0]["truncated"] is True


def test_list_is_ordered_and_scoped_to_one_artifact(repos):
    pubs, data = repos
    a, b = _mk(pubs), _mk(pubs, title="Other")
    _upsert(data, a["id"], "zeta")
    _upsert(data, a["id"], "alpha")
    _upsert(data, b["id"], "elsewhere")

    assert [r["query_name"] for r in data.list(a["id"])] == ["alpha", "zeta"]
    assert [r["query_name"] for r in data.list(b["id"])] == ["elsewhere"]


def test_latest_generation_starts_at_zero_and_tracks_the_max(repos):
    pubs, data = repos
    pub = _mk(pubs)
    assert data.latest_generation(pub["id"]) == 0

    _upsert(data, pub["id"], "a", generation=1)
    _upsert(data, pub["id"], "b", generation=4)
    assert data.latest_generation(pub["id"]) == 4


def test_a_failed_refresh_keeps_the_last_rows_and_records_why(repos):
    """A refresh that fails must not blank the document: the previous
    row_count/object_key stay and last_error explains the staleness."""
    pubs, data = repos
    pub = _mk(pubs)
    good = _upsert(data, pub["id"], "revenue", row_count=5)

    _upsert(
        data,
        pub["id"],
        "revenue",
        generation=2,
        row_count=good["row_count"],
        object_key=good["object_key"],
        last_error="query timed out",
    )

    row = data.get(pub["id"], "revenue")
    assert row["row_count"] == 5
    assert row["object_key"] == good["object_key"]
    assert row["last_error"] == "query timed out"


def test_delete_for_returns_keys_for_the_outbox_and_clears_the_rows(repos):
    pubs, data = repos
    pub = _mk(pubs)
    _upsert(data, pub["id"], "a")
    _upsert(data, pub["id"], "b")

    keys = data.delete_for(pub["id"])
    assert sorted(keys) == [
        f"artifacts/{pub['id']}/data/a.json",
        f"artifacts/{pub['id']}/data/b.json",
    ]
    assert data.list(pub["id"]) == []
    assert data.delete_for(pub["id"]) == []


def test_deleting_the_artifact_cascades_its_snapshots(repos):
    pubs, data = repos
    pub = _mk(pubs)
    _upsert(data, pub["id"], "revenue")

    pubs.delete(pub["id"])
    assert data.list(pub["id"]) == []


def test_a_failed_upsert_keeps_the_last_successful_refresh_time(repos):
    pubs, data = repos
    pub = _mk(pubs)
    good = _upsert(data, pub["id"], "revenue")
    failed = _upsert(data, pub["id"], "revenue", generation=2, last_error="down", succeeded=False)
    assert failed["refreshed_at"] == good["refreshed_at"]
    assert failed["last_attempt_at"] >= good["last_attempt_at"]
    assert failed["last_error"] == "down"


def test_r8_a_failed_attempt_keeps_the_result_duration_only_while_it_keeps_the_result(repos):
    pubs, data = repos
    pub = _mk(pubs)
    timing = ("result_duration_ms", "last_attempt_duration_ms", "last_attempt_status")

    _upsert(
        data,
        pub["id"],
        "revenue",
        result_duration_ms=2000,
        last_attempt_duration_ms=2000,
        last_attempt_status="succeeded",
    )
    kept = _upsert(
        data,
        pub["id"],
        "revenue",
        succeeded=False,
        last_error="boom",
        result_duration_ms=None,
        last_attempt_duration_ms=60000,
        last_attempt_status="failed",
    )
    assert tuple(kept[k] for k in timing) == (2000, 60000, "failed")

    dropped = _upsert(
        data,
        pub["id"],
        "revenue",
        succeeded=False,
        last_error="denied",
        object_key="",
        result_duration_ms=None,
        last_attempt_duration_ms=10,
        last_attempt_status="failed",
    )
    assert tuple(dropped[k] for k in timing) == (None, 10, "failed")


def test_a_first_upsert_that_failed_has_no_refresh_time(repos):
    pubs, data = repos
    pub = _mk(pubs)
    row = _upsert(data, pub["id"], "revenue", object_key="", last_error="down", succeeded=False)
    assert row["refreshed_at"] is None and row["last_attempt_at"] is not None
