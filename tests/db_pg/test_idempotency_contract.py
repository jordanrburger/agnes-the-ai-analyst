"""Cross-engine contract tests for the ``idempotency_keys`` repository.

Parametrises over [DuckDB impl, Postgres impl] — same calls, same answers.
Follows the pattern established in ``test_agents_contract.py`` /
``test_jobs_contract.py``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_duckdb_repo(tmp_path):
    from src.db import _ensure_schema
    from src.duckdb_conn import _open_duckdb
    from src.repositories.idempotency import IdempotencyRepository

    conn = _open_duckdb(str(tmp_path / "duck.duckdb"))
    _ensure_schema(conn)
    return IdempotencyRepository(conn), conn


def _make_pg_repo(pg_engine_at_head, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    import src.db_pg as db_pg

    db_pg.dispose()
    db_pg.get_engine()

    from src.repositories.idempotency_pg import IdempotencyPgRepository

    return IdempotencyPgRepository(db_pg.get_engine()), None


@pytest.fixture(params=["duckdb", "pg"])
def repo(request, tmp_path, monkeypatch):
    if request.param == "duckdb":
        r, conn = _make_duckdb_repo(tmp_path)
        yield r
        conn.close()
    else:
        pg_engine_at_head = request.getfixturevalue("pg_engine_at_head")
        r, _ = _make_pg_repo(pg_engine_at_head, monkeypatch)
        yield r


# ---------------------------------------------------------------------------
# contract tests
# ---------------------------------------------------------------------------


def test_get_miss_returns_none(repo):
    assert repo.get("nope", "owner-1", "agent-1") is None


def test_put_then_get_roundtrip(repo):
    repo.put("key-1", "owner-1", "agent-1", "hash-abc", '{"answer": "hi"}', 200, ttl_s=3600)
    row = repo.get("key-1", "owner-1", "agent-1")
    assert row is not None
    assert row["request_hash"] == "hash-abc"
    assert row["response_body"] == '{"answer": "hi"}'
    assert row["status_code"] == 200


def test_scoped_by_owner_and_agent(repo):
    """Same key string under a DIFFERENT owner or agent is a distinct row —
    no cross-tenant / cross-agent collision."""
    repo.put("shared-key", "owner-1", "agent-1", "hash-a", "body-a", 200, ttl_s=3600)
    repo.put("shared-key", "owner-2", "agent-1", "hash-b", "body-b", 200, ttl_s=3600)
    repo.put("shared-key", "owner-1", "agent-2", "hash-c", "body-c", 200, ttl_s=3600)

    assert repo.get("shared-key", "owner-1", "agent-1")["response_body"] == "body-a"
    assert repo.get("shared-key", "owner-2", "agent-1")["response_body"] == "body-b"
    assert repo.get("shared-key", "owner-1", "agent-2")["response_body"] == "body-c"


def test_hash_mismatch_is_visible_to_caller(repo):
    """``get`` doesn't itself enforce the hash match — it just returns the
    stored row so the caller (the API handler) can compare ``request_hash``
    against the incoming request's own hash and decide 200-replay vs.
    409-reuse."""
    repo.put("key-2", "owner-1", "agent-1", "hash-original", "body", 200, ttl_s=3600)
    row = repo.get("key-2", "owner-1", "agent-1")
    assert row["request_hash"] == "hash-original"
    assert row["request_hash"] != "hash-different"


def test_put_overwrites_existing_row_for_same_triple(repo):
    repo.put("key-3", "owner-1", "agent-1", "hash-1", "body-1", 200, ttl_s=3600)
    repo.put("key-3", "owner-1", "agent-1", "hash-2", "body-2", 201, ttl_s=3600)
    row = repo.get("key-3", "owner-1", "agent-1")
    assert row["request_hash"] == "hash-2"
    assert row["response_body"] == "body-2"
    assert row["status_code"] == 201


def test_get_expired_row_returns_none(repo):
    repo.put("key-4", "owner-1", "agent-1", "hash", "body", 200, ttl_s=-1)
    assert repo.get("key-4", "owner-1", "agent-1") is None


def test_purge_expired_removes_only_expired_rows(repo):
    repo.put("expired-1", "owner-1", "agent-1", "hash", "body", 200, ttl_s=-1)
    repo.put("expired-2", "owner-1", "agent-1", "hash", "body", 200, ttl_s=-1)
    repo.put("fresh-1", "owner-1", "agent-1", "hash", "body", 200, ttl_s=3600)

    removed = repo.purge_expired()
    assert removed == 2
    assert repo.get("fresh-1", "owner-1", "agent-1") is not None


def test_purge_expired_noop_when_nothing_expired(repo):
    repo.put("fresh-2", "owner-1", "agent-1", "hash", "body", 200, ttl_s=3600)
    assert repo.purge_expired() == 0


def test_creation_record_names_the_agent_that_made_it_while_the_record_lives(repo):
    repo.put("conversational-agent:op-1", "owner-1", "maker", "hash", '{"agent_id": "made"}', 201, ttl_s=3600)
    repo.put("conversational-agent:op-2", "owner-1", "maker", "hash", '{"agent_id": "old"}', 201, ttl_s=-1)
    repo.put("other:op-3", "owner-1", "maker", "hash", '{"agent_id": "elsewhere"}', 201, ttl_s=3600)

    record = repo.creation_record("owner-1", "made")
    assert record is not None and record["source_agent_id"] == "maker" and record["created_at"] is not None
    assert repo.creation_record("owner-2", "made") is None
    assert repo.creation_record("owner-1", "another") is None
    assert repo.creation_record("owner-1", "old") is None
    assert repo.creation_record("owner-1", "elsewhere") is None


# ---------------------------------------------------------------------------
# in-flight reservation (review carry-over): reserve/conflict/fulfill/stale
# ---------------------------------------------------------------------------


def _patch_reservation_ttl(monkeypatch, seconds: int) -> None:
    """`RESERVATION_TTL_S` is imported by value into
    `src.repositories.idempotency_pg` (`from src.repositories.idempotency
    import RESERVATION_TTL_S`), so patching the DuckDB module's copy alone
    does not affect the PG repo's already-bound name — patch both
    unconditionally; the PG module always exists regardless of which repo
    parametrization the current test is running."""
    import src.repositories.idempotency as idempotency_module
    import src.repositories.idempotency_pg as idempotency_pg_module

    monkeypatch.setattr(idempotency_module, "RESERVATION_TTL_S", seconds)
    monkeypatch.setattr(idempotency_pg_module, "RESERVATION_TTL_S", seconds)


def test_reserve_fresh_key_succeeds(repo):
    assert repo.reserve("res-1", "owner-1", "agent-1", "hash-a") is True
    row = repo.get("res-1", "owner-1", "agent-1")
    assert row is not None
    assert row["response_body"] is None
    assert row["status_code"] is None
    assert row["request_hash"] == "hash-a"


def test_reserve_conflicts_with_live_reservation(repo):
    """A second `reserve()` for the same triple, while the first
    reservation is still live (unfulfilled, within `RESERVATION_TTL_S`),
    must fail — this is the double-execution race the fix closes."""
    assert repo.reserve("res-2", "owner-1", "agent-1", "hash-a") is True
    assert repo.reserve("res-2", "owner-1", "agent-1", "hash-a") is False
    assert repo.reserve("res-2", "owner-1", "agent-1", "hash-b") is False  # different hash too


def test_reserve_conflicts_with_live_fulfilled_row(repo):
    """A `reserve()` racing a row that was already fulfilled a moment ago
    (still within its full TTL) is also a conflict — the caller (`get()`
    ran first in the real call site) would normally have already served
    the replay, but `reserve()` itself must still refuse to clobber a live
    row regardless of which state it's in."""
    repo.put("res-3", "owner-1", "agent-1", "hash-a", "body", 200, ttl_s=3600)
    assert repo.reserve("res-3", "owner-1", "agent-1", "hash-a") is False


def test_fulfill_populates_row_visible_via_get(repo):
    assert repo.reserve("res-4", "owner-1", "agent-1", "hash-a") is True
    repo.fulfill("res-4", "owner-1", "agent-1", "hash-a", '{"answer": "hi"}', 200, ttl_s=3600)

    row = repo.get("res-4", "owner-1", "agent-1")
    assert row is not None
    assert row["response_body"] == '{"answer": "hi"}'
    assert row["status_code"] == 200
    assert row["request_hash"] == "hash-a"


def test_stale_reservation_allows_overwrite(repo, monkeypatch):
    """An unfulfilled reservation past `RESERVATION_TTL_S` is stale — a
    fresh `reserve()` for the same triple must succeed (overwrite it)
    rather than conflict forever because the owning request crashed."""
    _patch_reservation_ttl(monkeypatch, -1)
    assert repo.reserve("res-5", "owner-1", "agent-1", "hash-a") is True

    # get() independently treats the stale reservation as a miss too.
    assert repo.get("res-5", "owner-1", "agent-1") is None

    # Restore a normal reservation window before overwriting — the new row
    # must be a genuinely LIVE reservation, not immediately stale itself
    # (which patching TTL back to 0 here would otherwise cause).
    _patch_reservation_ttl(monkeypatch, 900)
    assert repo.reserve("res-5", "owner-1", "agent-1", "hash-b") is True
    row = repo.get("res-5", "owner-1", "agent-1")
    assert row is not None
    assert row["request_hash"] == "hash-b"
    assert row["response_body"] is None


def test_stale_fulfilled_row_also_allows_reserve_overwrite(repo):
    """The same staleness test applies to an expired FULFILLED (replay)
    row, not just an unfulfilled reservation — `reserve()` uses the exact
    same expiry check `get()` does."""
    repo.put("res-6", "owner-1", "agent-1", "hash-old", "old body", 200, ttl_s=-1)

    assert repo.reserve("res-6", "owner-1", "agent-1", "hash-new") is True
    row = repo.get("res-6", "owner-1", "agent-1")
    assert row is not None
    assert row["request_hash"] == "hash-new"
    assert row["response_body"] is None


def test_fulfill_is_equivalent_to_put(repo):
    """`fulfill()` is documented as delegating to `put()` — same
    insert-or-replace semantics, including overwriting a prior row for the
    same triple regardless of its previous state."""
    repo.put("res-7", "owner-1", "agent-1", "hash-1", "body-1", 200, ttl_s=3600)
    repo.fulfill("res-7", "owner-1", "agent-1", "hash-2", "body-2", 201, ttl_s=3600)
    row = repo.get("res-7", "owner-1", "agent-1")
    assert row["request_hash"] == "hash-2"
    assert row["response_body"] == "body-2"
    assert row["status_code"] == 201


def test_reserve_operation_admits_one_writer_until_released_or_expired(repo):
    args = ("op-1", "owner-1", "agent-1", "hash-1")
    first = repo.reserve_operation(*args, '{"claim": "a"}', '{"claim": "recovered"}', 120)
    assert first["claimed"] and first["response_body"] == '{"claim": "a"}'
    overlapping = repo.reserve_operation(*args, '{"claim": "b"}', '{"claim": "recovered"}', 120)
    assert not overlapping["claimed"] and overlapping["response_body"] == '{"claim": "a"}'
    other_terms = repo.reserve_operation("op-1", "owner-1", "agent-1", "hash-2", "{}", "{}", 120)
    assert not other_terms["claimed"] and other_terms["request_hash"] == "hash-1"
    repo.release_operation("op-1", "owner-1", "agent-1", first["claim"])
    resumed = repo.reserve_operation(*args, '{"claim": "c"}', '{"claim": "recovered"}', 120)
    assert resumed["claimed"] and resumed["response_body"] == '{"claim": "a"}'
    assert repo.renew_operation("op-1", "owner-1", "agent-1", first["claim"], 120) is None
    renewed = repo.renew_operation("op-1", "owner-1", "agent-1", resumed["claim"], 120, '{"claim": "written"}')
    assert renewed is not None
    assert repo.reserve_operation(*args, "{}", "{}", 120)["response_body"] == '{"claim": "written"}'
    resumed = {**resumed, "claim": renewed}
    repo.release_operation("op-1", "owner-1", "agent-1", first["claim"])
    assert not repo.reserve_operation(*args, "{}", "{}", 120)["claimed"]
    stale = repo.reserve_operation("op-2", "owner-1", "agent-1", "hash-1", "{}", "{}", -1)
    taken_over = repo.reserve_operation("op-2", "owner-1", "agent-1", "hash-1", "{}", "{}", 120)
    assert taken_over["claimed"]
    repo.release_operation("op-2", "owner-1", "agent-1", stale["claim"])
    assert not repo.reserve_operation("op-2", "owner-1", "agent-1", "hash-1", "{}", "{}", 120)["claimed"]
    repo.fulfill(*args, '{"done": true}', 201, 3600)
    repo.release_operation("op-1", "owner-1", "agent-1", resumed["claim"])
    done = repo.reserve_operation(*args, "{}", "{}", 120)
    assert not done["claimed"] and done["status_code"] == 201 and done["response_body"] == '{"done": true}'
