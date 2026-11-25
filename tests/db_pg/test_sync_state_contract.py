"""Cross-engine contract tests for the sync_state repository.

Targets: sync_state_repo (DuckDB + Postgres). Parametrises over both
backends; identical inputs must produce identical outputs.

Follows the fixture pattern in test_rbac_contract.py: DuckDB via
_ensure_schema, Postgres via alembic upgrade -> head.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from tests._system_db import migrated_system_db


def _make_duckdb_repo(tmp_path):
    from src.repositories.sync_state import SyncStateRepository

    conn = migrated_system_db(str(tmp_path / "duck.duckdb"))
    return SyncStateRepository(conn), conn


def _make_pg_repo(pg_engine_at_head, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    import src.db_pg as db_pg

    db_pg.dispose()
    engine = db_pg.get_engine()

    from src.repositories.sync_state_pg import SyncStatePgRepository

    return SyncStatePgRepository(engine), None


@pytest.fixture(params=["duckdb", "pg"])
def sync_repo(request, tmp_path, monkeypatch):
    """Yields ``(repo, raw_conn_or_None, backend)`` for both backends."""
    backend = request.param
    if backend == "duckdb":
        repo, conn = _make_duckdb_repo(tmp_path)
        yield repo, conn, backend
        if conn is not None:
            conn.close()
    else:
        pg_engine_at_head = request.getfixturevalue("pg_engine_at_head")
        repo, _ = _make_pg_repo(pg_engine_at_head, monkeypatch)
        yield repo, None, backend


# ---------------------------------------------------------------------------
# contract tests
# ---------------------------------------------------------------------------


def test_clear_for_table_removes_state_and_history(sync_repo):
    repo, _, _ = sync_repo

    # Seed via the existing update_sync(): writes both sync_state and
    # sync_history in one call.
    repo.update_sync(
        table_id="bucket.orders",
        rows=42,
        file_size_bytes=1024,
        hash="abc123",
        duration_ms=99,
    )

    assert repo.get_table_state("bucket.orders") is not None
    assert repo.get_sync_history("bucket.orders") != []

    removed = repo.clear_for_table("bucket.orders")
    assert removed == 1

    assert repo.get_table_state("bucket.orders") is None
    assert repo.get_sync_history("bucket.orders") == []


def test_clear_for_table_no_rows_returns_zero(sync_repo):
    repo, _, _ = sync_repo
    assert repo.clear_for_table("never.synced") == 0


def test_clear_for_table_only_targets_named_table(sync_repo):
    repo, _, _ = sync_repo

    repo.update_sync(table_id="t.keep", rows=1, file_size_bytes=10, hash="h1")
    repo.update_sync(table_id="t.drop", rows=2, file_size_bytes=20, hash="h2")

    removed = repo.clear_for_table("t.drop")
    assert removed == 1

    assert repo.get_table_state("t.drop") is None
    assert repo.get_sync_history("t.drop") == []
    # Untouched sibling survives.
    assert repo.get_table_state("t.keep") is not None
    assert repo.get_sync_history("t.keep") != []


# ---------------------------------------------------------------------------
# set_skipped (#754) — per-table skip reason, mirrors set_error's shape.
# ---------------------------------------------------------------------------


def test_set_skipped_creates_row_with_reason(sync_repo):
    repo, _, _ = sync_repo

    repo.set_skipped("bucket.orders", "in_flight")

    state = repo.get_table_state("bucket.orders")
    assert state["status"] == "skipped"
    assert state["error"] == "in_flight"
    # First-ever skip (no prior sync) must not claim a sync happened.
    assert state["last_sync"] is None


def test_set_skipped_preserves_prior_sync_fields(sync_repo):
    repo, _, _ = sync_repo

    repo.update_sync(table_id="bucket.orders", rows=42, file_size_bytes=1024, hash="abc123")
    repo.set_skipped("bucket.orders", "source_filter")

    state = repo.get_table_state("bucket.orders")
    assert state["status"] == "skipped"
    assert state["error"] == "source_filter"
    # Untouched — the last successful sync's data stays visible to the
    # manifest / `agnes pull` while this run's skip reason is recorded.
    assert state["rows"] == 42
    assert state["hash"] == "abc123"
    assert state["last_sync"] is not None


def test_skip_with_wait_args_is_accepted_and_pg_clears_it_on_the_next_write(sync_repo):
    repo, _, backend = sync_repo
    wait_until = datetime.now(timezone.utc) + timedelta(minutes=5)

    repo.update_sync(table_id="bucket.orders", rows=1, file_size_bytes=10, hash="h1")
    repo.set_skipped("bucket.orders", "disk_wait", wait_until=wait_until, wait_state={"attempt": 1})

    state = repo.get_table_state("bucket.orders")
    assert state["status"] == "skipped"
    assert state["error"] == "disk_wait"
    assert state["hash"] == "h1"
    if backend != "pg":
        return

    assert state["wait_until"] == wait_until
    assert state["wait_state"] == {"attempt": 1}

    repo.update_sync(table_id="bucket.orders", rows=1, file_size_bytes=10, hash="h2")
    state = repo.get_table_state("bucket.orders")
    assert state["wait_until"] is None
    assert state["wait_state"] is None

    repo.set_skipped("bucket.orders", "disk_wait", wait_until=wait_until, wait_state={"attempt": 2})
    repo.set_error("bucket.orders", "boom")
    state = repo.get_table_state("bucket.orders")
    assert state["wait_until"] is None
    assert state["wait_state"] is None

    repo.set_skipped("bucket.orders", "disk_wait", wait_until=wait_until, wait_state={"attempt": 3})
    repo.set_skipped("bucket.orders", "source_filter")
    state = repo.get_table_state("bucket.orders")
    assert state["wait_until"] is None
    assert state["wait_state"] is None


def test_update_sync_can_preserve_last_sync(sync_repo):
    """`bump_last_sync=False` records fresh rows/hash and clears a prior
    error WITHOUT touching last_sync — the filesystem-fallback publish path
    for materialized rows needs exactly this so the daily schedule gate
    stays open (a bumped last_sync would starve same-day retries)."""
    repo, _, _ = sync_repo

    repo.update_sync(table_id="mat.orders", rows=1, file_size_bytes=10, hash="a" * 32)
    before = repo.get_table_state("mat.orders")["last_sync"]
    assert before is not None
    repo.set_error("mat.orders", "killed mid-run")

    repo.update_sync(table_id="mat.orders", rows=7, file_size_bytes=70, hash="b" * 32, bump_last_sync=False)

    state = repo.get_table_state("mat.orders")
    assert state["last_sync"] == before, "bump_last_sync=False must preserve last_sync"
    assert state["rows"] == 7
    assert state["hash"] == "b" * 32
    assert state["status"] == "ok"
    assert state["error"] in (None, "")


def test_update_sync_preserve_on_fresh_row_leaves_last_sync_null(sync_repo):
    """First-ever write with bump_last_sync=False must not fabricate a
    last_sync — NULL keeps the row 'due' and the manifest honest."""
    repo, _, _ = sync_repo

    repo.update_sync(table_id="mat.fresh", rows=3, file_size_bytes=30, hash="c" * 32, bump_last_sync=False)

    state = repo.get_table_state("mat.fresh")
    assert state is not None
    assert state["last_sync"] is None
    assert state["rows"] == 3
    assert state["status"] == "ok"


def test_update_sync_clears_a_prior_skip(sync_repo):
    """A table that gets skipped one run and materializes successfully the
    next must flip back to status='ok' — mirrors `update_sync` already
    clearing a prior `set_error`."""
    repo, _, _ = sync_repo

    repo.set_skipped("bucket.orders", "not_in_target")
    repo.update_sync(table_id="bucket.orders", rows=1, file_size_bytes=10, hash="h1")

    state = repo.get_table_state("bucket.orders")
    assert state["status"] == "ok"
    assert state["error"] in (None, "")


# ---------------------------------------------------------------------------
# status_counts_since — Activity Center health-pulse "sync_24h" field
# ---------------------------------------------------------------------------


def test_status_counts_since_groups_by_status(sync_repo):
    repo, _, _ = sync_repo

    repo.update_sync(table_id="t.ok1", rows=1, file_size_bytes=10, hash="h1", status="ok")
    repo.update_sync(table_id="t.ok2", rows=1, file_size_bytes=10, hash="h2", status="ok")
    repo.update_sync(table_id="t.err", rows=0, file_size_bytes=0, hash="h3", status="error", error="boom")

    since = datetime.now(timezone.utc) - timedelta(hours=1)
    counts = repo.status_counts_since(since)
    assert counts == {"ok": 2, "error": 1}


def test_status_counts_since_empty_window_returns_empty_dict(sync_repo):
    repo, _, _ = sync_repo
    repo.update_sync(table_id="t.ok1", rows=1, file_size_bytes=10, hash="h1")

    since = datetime.now(timezone.utc) + timedelta(hours=1)
    assert repo.status_counts_since(since) == {}


# ---------------------------------------------------------------------------
# parts[] — per-partition manifest for partitioned tables (partitioned
# distribution). A partitioned table stores its per-part {path,hash,size}
# list; single-file tables carry parts=None. Must round-trip type-identical
# on both backends (DuckDB JSON string vs PG JSONB object).
# ---------------------------------------------------------------------------


def test_update_sync_round_trips_parts(sync_repo):
    repo, _, _ = sync_repo

    parts = [
        {"path": "month=2026-06/data.parquet", "hash": "aa11", "size_bytes": 100},
        {"path": "month=2026-07/data.parquet", "hash": "bb22", "size_bytes": 250},
    ]
    repo.update_sync(
        table_id="jira.issues",
        rows=5,
        file_size_bytes=350,
        hash="rollup",
        parts=parts,
    )

    state = repo.get_table_state("jira.issues")
    assert state["parts"] == parts


def test_update_sync_without_parts_is_none(sync_repo):
    """Single-file tables never carry parts — the column stays NULL so the
    manifest treats them as single-file (backward compatible)."""
    repo, _, _ = sync_repo

    repo.update_sync(table_id="kbc.account", rows=9, file_size_bytes=90, hash="h")

    state = repo.get_table_state("kbc.account")
    assert state["parts"] is None


def test_set_skipped_preserves_parts(sync_repo):
    """A skip must not wipe a partitioned table's parts — analysts keep
    serving the last-good part set while this run's skip reason is recorded."""
    repo, _, _ = sync_repo

    parts = [{"path": "month=2026-06/data.parquet", "hash": "aa11", "size_bytes": 100}]
    repo.update_sync(table_id="jira.comments", rows=1, file_size_bytes=100, hash="r", parts=parts)
    repo.set_skipped("jira.comments", "in_flight")

    state = repo.get_table_state("jira.comments")
    assert state["status"] == "skipped"
    assert state["parts"] == parts


def test_get_all_states_deserializes_parts(sync_repo):
    """get_all_states must deserialize parts identically to get_table_state."""
    repo, _, _ = sync_repo

    parts = [{"path": "2025_11.parquet", "hash": "cc33", "size_bytes": 42}]
    repo.update_sync(table_id="kbc.partitioned", rows=1, file_size_bytes=42, hash="r", parts=parts)

    all_states = {s["table_id"]: s for s in repo.get_all_states()}
    assert all_states["kbc.partitioned"]["parts"] == parts


# ---------------------------------------------------------------------------
# Track E3 Slice 1: prune_history_older_than — opt-in sync_history retention
# ---------------------------------------------------------------------------


def _backdate_sync_history(sync_repo_tuple, history_id: str, ts: datetime) -> None:
    """Rewrite one sync_history row's `synced_at` directly — `update_sync`
    always stamps `now()`, so the prune tests need an implementation-specific
    path to plant an old row (same reasoning as test_audit_contract.py's
    `_backdate` helper)."""
    repo, conn, backend = sync_repo_tuple
    if backend == "duckdb":
        conn.execute("UPDATE sync_history SET synced_at = ? WHERE id = ?", [ts, history_id])
    else:
        import sqlalchemy as sa

        with repo._engine.begin() as c:
            c.execute(
                sa.text("UPDATE sync_history SET synced_at = :ts WHERE id = :id"),
                {"ts": ts, "id": history_id},
            )


def test_prune_history_older_than_deletes_only_old_rows(sync_repo):
    repo, _, _ = sync_repo
    repo.update_sync(table_id="t.old", rows=1, file_size_bytes=10, hash="h1")
    repo.update_sync(table_id="t.new", rows=1, file_size_bytes=10, hash="h2")

    old_hist = repo.get_sync_history("t.old")[0]
    _backdate_sync_history(sync_repo, old_hist["id"], datetime.now(timezone.utc) - timedelta(days=400))

    pruned = repo.prune_history_older_than(365)

    assert pruned == 1
    assert repo.get_sync_history("t.old") == []
    assert repo.get_sync_history("t.new") != []


def test_prune_history_older_than_returns_zero_when_nothing_qualifies(sync_repo):
    repo, _, _ = sync_repo
    repo.update_sync(table_id="t.recent", rows=1, file_size_bytes=10, hash="h1")

    pruned = repo.prune_history_older_than(365)

    assert pruned == 0
    assert repo.get_sync_history("t.recent") != []


def test_prune_history_older_than_never_touches_sync_state(sync_repo):
    """The current-state row (sync_state) must survive even when its entire
    sync_history is pruned — a table that hasn't synced in over a year
    should still report its last-known state to the manifest / registry UI,
    just with no history rows to browse."""
    repo, _, _ = sync_repo
    repo.update_sync(table_id="t.old", rows=42, file_size_bytes=1024, hash="abc123")
    old_hist = repo.get_sync_history("t.old")[0]
    _backdate_sync_history(sync_repo, old_hist["id"], datetime.now(timezone.utc) - timedelta(days=400))

    pruned = repo.prune_history_older_than(365)

    assert pruned == 1
    assert repo.get_sync_history("t.old") == []
    state = repo.get_table_state("t.old")
    assert state is not None
    assert state["rows"] == 42
    assert state["hash"] == "abc123"


# ---------------------------------------------------------------------------
# key_kind (#2606) — a DELIBERATELY asymmetric contract
#
# `sync_state.key_kind` is the provenance of `table_id`: which of its two
# meanings (a `table_registry.id` or a bare table name) a writer stored. It is
# Postgres-only under the A3 ratchet — `sync_state` predates the freeze, but
# the freeze applies to the TABLE, not the repository (docs/migrations.md ->
# "Extending an EXISTING (frozen pre-A3) pair"). So the two backends agree on
# the SIGNATURE and diverge on the storage, and that divergence is a contract
# in its own right: every reader must keep working against a row that carries
# no key at all, because that is what the DuckDB backend always returns.
# ---------------------------------------------------------------------------


def test_update_sync_records_key_kind_on_pg_and_omits_it_on_duckdb(sync_repo):
    repo, _, backend = sync_repo
    from src.sync_state_key import KEY_KIND_ID

    repo.update_sync(table_id="orders", rows=1, file_size_bytes=1, hash="h", key_kind=KEY_KIND_ID)
    state = repo.get_table_state("orders")

    if backend == "pg":
        assert state["key_kind"] == KEY_KIND_ID
    else:
        assert "key_kind" not in state


def test_update_sync_defaults_key_kind_to_unknown_rather_than_claiming_one(sync_repo):
    """A writer that has not been taught to thread provenance must leave the
    row UNRESOLVED, never assert a kind it did not determine — `'unknown'`
    reads back as the legacy id-first/name-second resolution."""
    repo, _, backend = sync_repo
    from src.sync_state_key import KEY_KIND_UNKNOWN

    repo.update_sync(table_id="orders", rows=1, file_size_bytes=1, hash="h")

    if backend == "pg":
        assert repo.get_table_state("orders")["key_kind"] == KEY_KIND_UNKNOWN
    else:
        state = repo.get_table_state("orders")
        assert state["hash"] == "h"
        assert "key_kind" not in state


def test_update_sync_rewrites_key_kind_on_conflict(sync_repo):
    """The self-healing path: a row left `'unknown'` by the backfill becomes
    authoritative at its next real sync."""
    repo, _, backend = sync_repo
    from src.sync_state_key import KEY_KIND_ID, KEY_KIND_NAME

    repo.update_sync(table_id="orders", rows=1, file_size_bytes=1, hash="h", key_kind=KEY_KIND_NAME)
    repo.update_sync(table_id="orders", rows=2, file_size_bytes=2, hash="h2", key_kind=KEY_KIND_ID)

    if backend == "pg":
        assert repo.get_table_state("orders")["key_kind"] == KEY_KIND_ID
    else:
        state = repo.get_table_state("orders")
        assert (state["rows"], state["hash"]) == (2, "h2")
        assert "key_kind" not in state


def test_set_error_stamps_key_kind_on_the_row_it_creates(sync_repo):
    """`set_error` can be the first write a table ever gets (a first-ever
    materialize that failed), so the row it creates carries provenance."""
    repo, _, backend = sync_repo
    from src.sync_state_key import KEY_KIND_ID

    repo.set_error("orders", "boom", key_kind=KEY_KIND_ID)
    state = repo.get_table_state("orders")
    assert state["status"] == "error"

    if backend == "pg":
        assert state["key_kind"] == KEY_KIND_ID


def test_key_kind_is_never_downgraded_from_id_to_name(sync_repo):
    """`'id'` is a proof — a resolver found the registry row. `'name'` is the
    absence of one, so a writer whose lookup missed must not overwrite a
    claim someone did prove."""
    repo, _, backend = sync_repo
    from src.sync_state_key import KEY_KIND_ID, KEY_KIND_NAME

    repo.update_sync(table_id="orders", rows=1, file_size_bytes=1, hash="h", key_kind=KEY_KIND_ID)
    repo.set_error("orders", "boom", key_kind=KEY_KIND_NAME)
    repo.set_skipped("orders", "in_flight", key_kind=KEY_KIND_NAME)
    repo.update_sync(table_id="orders", rows=2, file_size_bytes=2, hash="h2", key_kind=KEY_KIND_NAME)

    if backend == "pg":
        assert repo.get_table_state("orders")["key_kind"] == KEY_KIND_ID
    else:
        assert repo.get_sync_history("orders")
        assert "key_kind" not in repo.get_table_state("orders")


def test_set_error_upgrades_a_name_keyed_row_to_the_callers_proof(sync_repo):
    """The other direction, and why the rule cannot simply be "never touch
    it": a live table's FIRST failure can land on a key an orphan already
    holds. The caller resolved this table's registry row, so it passes
    `'id'`; leaving the row `'name'` makes every provenance-aware reader
    refuse it and the failure is invisible — the table reads "pending" after
    failing."""
    repo, _, backend = sync_repo
    from src.sync_state_key import KEY_KIND_ID, KEY_KIND_NAME

    repo.update_sync(table_id="sales", rows=9, file_size_bytes=9, hash="orphan", key_kind=KEY_KIND_NAME)
    repo.set_error("sales", "first materialize failed", key_kind=KEY_KIND_ID)

    state = repo.get_table_state("sales")
    assert state["error"] == "first materialize failed"
    if backend == "pg":
        assert state["key_kind"] == KEY_KIND_ID


def test_key_kind_is_never_downgraded_to_unknown(sync_repo):
    """A writer that has not been taught to thread provenance leaves an
    established claim alone rather than erasing it."""
    repo, _, backend = sync_repo
    from src.sync_state_key import KEY_KIND_ID, KEY_KIND_NAME

    for established in (KEY_KIND_ID, KEY_KIND_NAME):
        repo.clear_for_table("orders")
        repo.update_sync(table_id="orders", rows=1, file_size_bytes=1, hash="h", key_kind=established)
        repo.update_sync(table_id="orders", rows=2, file_size_bytes=2, hash="h2")
        repo.set_error("orders", "boom")

        if backend == "pg":
            assert repo.get_table_state("orders")["key_kind"] == established
        else:
            state = repo.get_table_state("orders")
            assert (state["hash"], state["status"]) == ("h2", "error")
            assert "key_kind" not in state


def test_set_skipped_stamps_key_kind_on_the_row_it_creates(sync_repo):
    repo, _, backend = sync_repo
    from src.sync_state_key import KEY_KIND_ID

    repo.set_skipped("orders", "source_filter", key_kind=KEY_KIND_ID)
    state = repo.get_table_state("orders")
    assert state["status"] == "skipped"

    if backend == "pg":
        assert state["key_kind"] == KEY_KIND_ID


def test_a_reassigned_row_carries_none_of_the_previous_tables_data(sync_repo):
    """A `'name'` -> `'id'` upgrade is an identity REPLACEMENT, not a status
    update. Preserving the snapshot is right while the row stays one table's
    — an analyst keeps serving the last good parquet while the operator fixes
    the source — but on a reassignment every one of those fields belongs to
    someone else, and handing them to the new owner is the mis-advertisement
    #2606 exists to stop (Devin Review on #2633)."""
    repo, _, backend = sync_repo
    from src.sync_state_key import KEY_KIND_ID, KEY_KIND_NAME

    repo.update_sync(
        table_id="sales",
        rows=99,
        file_size_bytes=4242,
        uncompressed_size_bytes=9999,
        columns=7,
        hash="orphanhash",
        parts=[{"path": "p1", "hash": "x", "size_bytes": 1}],
        key_kind=KEY_KIND_NAME,
    )
    assert repo.get_table_state("sales")["hash"] == "orphanhash"

    repo.set_error("sales", "first materialize failed", key_kind=KEY_KIND_ID)
    state = repo.get_table_state("sales")

    assert state["status"] == "error"
    assert state["error"] == "first materialize failed"
    if backend == "pg":
        assert state["key_kind"] == KEY_KIND_ID
        assert state["hash"] is None
        assert state["rows"] is None
        assert state["file_size_bytes"] is None
        assert state["uncompressed_size_bytes"] is None
        assert state["columns"] is None
        assert state["parts"] is None
        assert state["last_sync"] is None


def test_set_skipped_clears_a_reassigned_rows_snapshot_too(sync_repo):
    repo, _, backend = sync_repo
    from src.sync_state_key import KEY_KIND_ID, KEY_KIND_NAME

    repo.update_sync(table_id="sales", rows=99, file_size_bytes=1, hash="orphanhash", key_kind=KEY_KIND_NAME)
    repo.set_skipped("sales", "in_flight", key_kind=KEY_KIND_ID)

    state = repo.get_table_state("sales")
    assert state["status"] == "skipped"
    if backend == "pg":
        assert state["hash"] is None and state["last_sync"] is None


def test_a_status_write_still_preserves_the_same_tables_snapshot(sync_repo):
    """The carve-out is narrow: an ordinary failure on a table's own row must
    still leave the last good parquet's hash and timestamp in place."""
    repo, _, _ = sync_repo
    from src.sync_state_key import KEY_KIND_ID

    repo.update_sync(table_id="orders", rows=5, file_size_bytes=10, hash="good", key_kind=KEY_KIND_ID)
    before = repo.get_table_state("orders")
    repo.set_error("orders", "upstream down", key_kind=KEY_KIND_ID)

    after = repo.get_table_state("orders")
    assert after["hash"] == "good"
    assert after["rows"] == 5
    assert after["last_sync"] == before["last_sync"]


def test_update_sync_reassignment_keeps_its_own_timestamp_not_the_orphans(sync_repo):
    """`bump_last_sync=True` on a reassignment records THIS sync's time; the
    previous owner's must not survive either way."""
    repo, _, backend = sync_repo
    from src.sync_state_key import KEY_KIND_ID, KEY_KIND_NAME

    repo.update_sync(table_id="sales", rows=99, file_size_bytes=1, hash="orphanhash", key_kind=KEY_KIND_NAME)
    orphan_ts = repo.get_table_state("sales")["last_sync"]
    assert orphan_ts is not None

    repo.update_sync(table_id="sales", rows=1, file_size_bytes=1, hash="mine", key_kind=KEY_KIND_ID)
    assert repo.get_table_state("sales")["last_sync"] != orphan_ts


def test_update_sync_reassignment_without_a_bump_drops_the_orphans_timestamp(sync_repo):
    repo, _, backend = sync_repo
    from src.sync_state_key import KEY_KIND_ID, KEY_KIND_NAME

    repo.update_sync(table_id="sales", rows=99, file_size_bytes=1, hash="orphanhash", key_kind=KEY_KIND_NAME)
    repo.update_sync(
        table_id="sales", rows=1, file_size_bytes=1, hash="mine", bump_last_sync=False, key_kind=KEY_KIND_ID
    )

    if backend == "pg":
        assert repo.get_table_state("sales")["last_sync"] is None
    else:
        state = repo.get_table_state("sales")
        assert (state["rows"], state["hash"]) == (1, "mine")
        assert "key_kind" not in state


def test_a_name_keyed_write_cannot_touch_an_id_keyed_row(sync_repo):
    """The mirror of the reassignment. A fallback writer is on the `'name'`
    branch precisely because no registry row carried that name, so when the
    key it lands on is already some table's resolved `'id'`, the write is not
    that table's. `key_kind_upsert_sql` keeps the `'id'`, but everything else
    would still land — and readers cannot tell, because the provenance they
    check still says `'id'` (Devin Review on #2633)."""
    repo, _, backend = sync_repo
    from src.sync_state_key import KEY_KIND_ID, KEY_KIND_NAME

    repo.update_sync(table_id="sales", rows=5, file_size_bytes=5, hash="live", key_kind=KEY_KIND_ID)
    live = repo.get_table_state("sales")

    repo.update_sync(table_id="sales", rows=99, file_size_bytes=99, hash="orphan", key_kind=KEY_KIND_NAME)
    repo.set_error("sales", "orphan blew up", key_kind=KEY_KIND_NAME)
    repo.set_skipped("sales", "orphan skipped", key_kind=KEY_KIND_NAME)

    after = repo.get_table_state("sales")
    if backend == "pg":
        assert after["hash"] == "live"
        assert after["rows"] == 5
        assert after["status"] == "ok"
        assert not after["error"]
        assert after["last_sync"] == live["last_sync"]
    else:
        assert repo.get_sync_history("sales")
        assert "key_kind" not in after


def test_a_refused_write_records_no_history_event_either(sync_repo):
    """If the run was not this table's to record, neither is its history
    event — otherwise the misattribution just moves one table down."""
    repo, _, backend = sync_repo
    from src.sync_state_key import KEY_KIND_ID, KEY_KIND_NAME

    repo.update_sync(table_id="sales", rows=5, file_size_bytes=5, hash="live", key_kind=KEY_KIND_ID)
    repo.update_sync(table_id="sales", rows=99, file_size_bytes=99, hash="orphan", key_kind=KEY_KIND_NAME)

    if backend == "pg":
        assert len(repo.get_sync_history("sales")) == 1
    else:
        assert repo.get_sync_history("sales")
        assert "key_kind" not in repo.get_table_state("sales")


def test_a_reassigned_row_does_not_inherit_the_previous_tables_history(sync_repo):
    """`sync_history` carries no provenance of its own, so a trail left under
    a reassigned key would show the previous table's runs as the new owner's
    — in the Activity Center and in `get_sync_history` alike."""
    repo, _, backend = sync_repo
    from src.sync_state_key import KEY_KIND_ID, KEY_KIND_NAME

    for i in range(3):
        repo.update_sync(table_id="sales", rows=i, file_size_bytes=1, hash=f"h{i}", key_kind=KEY_KIND_NAME)
    assert len(repo.get_sync_history("sales")) == 3

    repo.set_error("sales", "first materialize failed", key_kind=KEY_KIND_ID)

    if backend == "pg":
        # `set_error` records no history event of its own, so the new owner
        # starts with an empty trail rather than the orphan's three successes.
        assert repo.get_sync_history("sales") == []


def test_a_reassigning_sync_keeps_only_its_own_history_event(sync_repo):
    repo, _, backend = sync_repo
    from src.sync_state_key import KEY_KIND_ID, KEY_KIND_NAME

    for i in range(3):
        repo.update_sync(table_id="sales", rows=i, file_size_bytes=1, hash=f"h{i}", key_kind=KEY_KIND_NAME)
    repo.update_sync(table_id="sales", rows=1, file_size_bytes=1, hash="mine", key_kind=KEY_KIND_ID)

    if backend == "pg":
        history = repo.get_sync_history("sales")
        assert len(history) == 1
        assert history[0]["rows"] == 1
    else:
        state = repo.get_table_state("sales")
        assert (state["rows"], state["hash"]) == (1, "mine")
        assert "key_kind" not in state


def test_two_concurrent_first_writes_cannot_mix_two_tables_data(pg_engine_at_head, monkeypatch):
    """`FOR UPDATE` locks a row that EXISTS. On a key neither writer has
    created yet it locks nothing, so a resolved `'id'` writer and a fallback
    `'name'` writer both passed the verdict, and Postgres then serialized
    them at the primary key with no second check — the upsert kept the
    `'id'` and took the name writer's snapshot (Devin Review on #2633).

    Whichever order they land in, the row must end up wholly the id writer's:
    either the name writer went first and was reassigned away, or it went
    second and was refused.
    """
    import threading

    repo, _ = _make_pg_repo(pg_engine_at_head, monkeypatch)
    from src.sync_state_key import KEY_KIND_ID, KEY_KIND_NAME

    start = threading.Barrier(2)
    errors: list[BaseException] = []

    def _write(kind: str, hash_: str, rows: int):
        try:
            start.wait(timeout=10)
            repo.update_sync(table_id="sales", rows=rows, file_size_bytes=rows, hash=hash_, key_kind=kind)
        except BaseException as e:  # noqa: BLE001 — surfaced by the assert below
            errors.append(e)

    threads = [
        threading.Thread(target=_write, args=(KEY_KIND_ID, "live", 5)),
        threading.Thread(target=_write, args=(KEY_KIND_NAME, "orphan", 99)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert not errors, errors
    state = repo.get_table_state("sales")
    assert state["key_kind"] == KEY_KIND_ID
    # The decisive part: never the name writer's payload under the id's
    # provenance, which is what the unserialized version produced.
    assert state["hash"] == "live"
    assert state["rows"] == 5
    assert len(repo.get_sync_history("sales")) == 1


def test_merge_wait_state_stamps_a_waiting_row_and_never_undoes_a_sync(sync_repo):
    repo, _, backend = sync_repo
    wait_until = datetime.now(timezone.utc) + timedelta(minutes=5)

    repo.set_skipped("bucket.orders", "waiting_for_disk: x", wait_until=wait_until, wait_state={"step": 0})
    repo.update_sync(table_id="bucket.items", rows=1, file_size_bytes=10, hash="h1")
    repo.merge_wait_state(["bucket.orders", "bucket.items"], {"alerted_at": "2026-11-12T10:00:00+00:00"})
    if backend != "pg":
        return

    waiting = repo.get_table_state("bucket.orders")
    assert waiting["wait_state"] == {"step": 0, "alerted_at": "2026-11-12T10:00:00+00:00"}
    assert waiting["status"] == "skipped" and waiting["error"] == "waiting_for_disk: x"
    synced = repo.get_table_state("bucket.items")
    assert synced["status"] == "ok" and synced["wait_state"] is None


def test_set_scratch_peak_updates_an_existing_row_and_survives_the_next_sync(sync_repo):
    repo, _, backend = sync_repo
    repo.update_sync(table_id="bucket.orders", rows=1, file_size_bytes=10, hash="h1")
    repo.set_scratch_peak("bucket.orders", 7 * 2**30)
    repo.set_scratch_peak("bucket.never_synced", 5)
    repo.update_sync(table_id="bucket.orders", rows=2, file_size_bytes=20, hash="h2")
    if backend != "pg":
        return

    assert repo.get_table_state("bucket.orders")["scratch_peak_bytes"] == 7 * 2**30
    assert repo.get_table_state("bucket.never_synced") is None
