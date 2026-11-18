"""Postgres-backed tests for ``connectors.sharepoint.state_store`` — the
backend-selection seam ``connectors/sharepoint/crawler.py`` and
``connectors/sharepoint/facts_extraction.py`` both read/write their
per-connection state through.

Needs a REAL Postgres engine (unlike ``tests/test_sharepoint_crawler.py`` /
``tests/test_facts_extraction.py``, which only ever exercise the DuckDB
fallback file store) AND a ``DATA_DIR`` (the one-time legacy-file import
reads the pre-existing JSON file from disk). Runs the full Alembic ladder
via ``pg_env`` (mirrors ``tests/db_pg/test_facts_extraction_pg.py``) so the
table exists exactly as a real deploy would create it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def pg_env(tmp_path, monkeypatch, pg_engine_at_head):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("STATE_DIR", raising=False)
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    import src.db_pg as db_pg

    db_pg.dispose()
    db_pg.get_engine()
    return pg_engine_at_head


def test_use_pg_is_true_in_this_fixture(pg_env):
    from src.repositories import use_pg

    assert use_pg() is True


def test_get_on_a_never_seen_connection_returns_none(pg_env):
    from connectors.sharepoint import state_store

    assert state_store.get("crawl", "conn-new") is None


def test_put_then_get_round_trips_through_postgres(pg_env):
    from connectors.sharepoint import state_store

    state_store.put("crawl", "conn-a", {"delta_links": {"d": "u"}})
    assert state_store.get("crawl", "conn-a") == {"delta_links": {"d": "u"}}


def test_crawl_and_facts_kinds_never_collide(pg_env):
    from connectors.sharepoint import state_store

    state_store.put("crawl", "conn-a", {"delta_links": {"x": "1"}})
    state_store.put("facts", "conn-a", {"docs": {"f1": {"status": "done"}}})
    assert state_store.get("crawl", "conn-a") == {"delta_links": {"x": "1"}}
    assert state_store.get("facts", "conn-a") == {"docs": {"f1": {"status": "done"}}}


# ---------------------------------------------------------------------------
# One-time legacy-file import
# ---------------------------------------------------------------------------


def test_a_legacy_file_is_imported_on_first_read(pg_env):
    from connectors.sharepoint import state_store

    legacy_path = state_store.file_state_path("crawl", "conn-legacy")
    legacy_path.write_text(json.dumps({"delta_links": {"drive1": "https://example/delta?token=abc"}}))

    result = state_store.get("crawl", "conn-legacy")

    assert result == {"delta_links": {"drive1": "https://example/delta?token=abc"}}
    # And it actually landed in Postgres — not just returned in-memory.
    from src.repositories import sharepoint_state_repo

    assert sharepoint_state_repo().get("conn-legacy", "crawl") == {
        "delta_links": {"drive1": "https://example/delta?token=abc"}
    }


def test_the_legacy_file_is_left_in_place_after_import(pg_env):
    """An existing instance upgrading to Postgres must not lose its file as
    a side effect of the one-time import — see the module docstring."""
    from connectors.sharepoint import state_store

    legacy_path = state_store.file_state_path("crawl", "conn-legacy")
    legacy_path.write_text(json.dumps({"delta_links": {"x": "1"}}))

    state_store.get("crawl", "conn-legacy")

    assert legacy_path.exists()
    assert json.loads(legacy_path.read_text()) == {"delta_links": {"x": "1"}}


def test_a_second_import_is_a_no_op_once_the_row_exists(pg_env):
    """Simulates the file staying on disk (it is never deleted) while
    Postgres keeps advancing — a later read must never rewind state back
    to the stale file's snapshot."""
    from connectors.sharepoint import state_store

    legacy_path = state_store.file_state_path("crawl", "conn-legacy")
    legacy_path.write_text(json.dumps({"delta_links": {"stale": "1"}}))

    state_store.get("crawl", "conn-legacy")  # first read imports
    state_store.put("crawl", "conn-legacy", {"delta_links": {"advanced": "2"}})  # a later checkpoint

    # The file on disk is still the stale snapshot (never rewritten), but a
    # read must resolve from Postgres now that a row exists.
    assert state_store.get("crawl", "conn-legacy") == {"delta_links": {"advanced": "2"}}


# ---------------------------------------------------------------------------
# facts_pass_lock through the seam
# ---------------------------------------------------------------------------


def test_facts_pass_lock_dispatches_to_postgres_and_refuses_a_second_attempt(pg_env):
    from connectors.sharepoint.state_store import FactsPassLocked, facts_pass_lock

    with facts_pass_lock("conn-a"):
        with pytest.raises(FactsPassLocked):
            with facts_pass_lock("conn-a"):
                pass


def test_facts_pass_lock_releases_after_the_block(pg_env):
    from connectors.sharepoint.state_store import any_facts_pass_running, facts_pass_lock

    with facts_pass_lock("conn-a"):
        pass
    assert any_facts_pass_running("conn-a") is False
    with facts_pass_lock("conn-a"):
        assert any_facts_pass_running("conn-a") is True


# ---------------------------------------------------------------------------
# Partitioned passes through the seam (TCRD-296 gap #67)
# ---------------------------------------------------------------------------


def test_facts_pass_lock_partitions_dispatch_to_postgres(pg_env):
    from connectors.sharepoint.state_store import FactsPassLocked, facts_pass_lock

    with facts_pass_lock("conn-a", partition=(0, 3)):
        with facts_pass_lock("conn-a", partition=(1, 3)):
            pass  # distinct partitions never contend
        with pytest.raises(FactsPassLocked):
            with facts_pass_lock("conn-a", partition=(0, 3)):
                pass  # same partition twice does


def test_any_facts_pass_running_dispatches_to_postgres(pg_env):
    from connectors.sharepoint.state_store import any_facts_pass_running, facts_pass_lock

    assert any_facts_pass_running("conn-a") is False
    with facts_pass_lock("conn-a", partition=(2, 5)):
        assert any_facts_pass_running("conn-a") is True
    assert any_facts_pass_running("conn-a") is False


def test_merge_docs_through_the_seam_dispatches_to_postgres(pg_env):
    from connectors.sharepoint.state_store import get as state_get
    from connectors.sharepoint.state_store import merge_docs

    merge_docs("facts", "conn-a", set_entries={"cf_1": {"status": "done"}}, removed=[])
    merge_docs("facts", "conn-a", set_entries={"cf_2": {"status": "done"}}, removed=[])
    docs = state_get("facts", "conn-a")["docs"]
    assert docs == {"cf_1": {"status": "done"}, "cf_2": {"status": "done"}}


def test_merge_docs_empty_call_never_touches_postgres(pg_env):
    from connectors.sharepoint.state_store import get as state_get
    from connectors.sharepoint.state_store import merge_docs

    merge_docs("facts", "conn-never-touched", set_entries={}, removed=[])
    assert state_get("facts", "conn-never-touched") is None


# ---------------------------------------------------------------------------
# End-to-end through the crawler's / facts_extraction's own load_state /
# save_state — the actual call sites, not the seam directly.
# ---------------------------------------------------------------------------


def test_crawler_load_state_imports_a_legacy_file_through_postgres(pg_env):
    from connectors.sharepoint import crawler

    legacy_path = crawler.state_path("conn-legacy")
    legacy_path.write_text(json.dumps({"delta_links": {"d": "u"}, "ctags": {"g:1": "c"}}))

    state = crawler.load_state("conn-legacy")

    assert state["delta_links"] == {"d": "u"}
    assert state["ctags"] == {"g:1": "c"}
    assert state["failed_items"] == {}  # default applied on top of the imported payload


def test_crawler_save_state_then_load_state_round_trips_through_postgres(pg_env):
    from connectors.sharepoint import crawler

    crawler.save_state("conn-a", {"delta_links": {"d": "u"}, "ctags": {"g:1": "c"}, "failed_items": {}})
    state = crawler.load_state("conn-a")
    assert state["delta_links"] == {"d": "u"}
    assert state["ctags"] == {"g:1": "c"}


def test_facts_extraction_load_state_imports_a_legacy_file_through_postgres(pg_env):
    from connectors.sharepoint import facts_extraction

    legacy_path = facts_extraction.state_path("conn-legacy")
    legacy_path.write_text(json.dumps({"version": 1, "docs": {"doc1": {"status": "done"}}}))

    state = facts_extraction.load_state("conn-legacy")

    assert state["docs"] == {"doc1": {"status": "done"}}


def test_facts_extraction_save_state_then_load_state_round_trips_through_postgres(pg_env):
    from connectors.sharepoint import facts_extraction

    facts_extraction.save_state("conn-a", {"version": 1, "docs": {"doc1": {"status": "done"}}})
    state = facts_extraction.load_state("conn-a")
    assert state["docs"] == {"doc1": {"status": "done"}}


# ---------------------------------------------------------------------------
# Per-delta-unit shard rows (2026-09-03 auto-parallel-crawl design §4.2,
# migration 0103_crawl_shards) — `kind = "crawl:<state_key>"`.
# ---------------------------------------------------------------------------


def test_a_shard_kind_round_trips_through_the_relaxed_check_constraint(pg_env):
    from connectors.sharepoint import state_store

    state_store.put("crawl:b!drive1", "conn-a", {"delta_links": {"b!drive1": "u"}, "ctags": {"g:1": "c"}})
    assert state_store.get("crawl:b!drive1", "conn-a") == {
        "delta_links": {"b!drive1": "u"},
        "ctags": {"g:1": "c"},
    }


def test_shard_kinds_never_collide_with_each_other_or_the_connection_row(pg_env):
    from connectors.sharepoint import state_store

    state_store.put("crawl", "conn-a", {"delta_links": {"legacy": "1"}})
    state_store.put("crawl:b!drive1", "conn-a", {"delta_links": {"b!drive1": "1"}})
    state_store.put("crawl:b!drive1:folder1", "conn-a", {"delta_links": {"b!drive1:folder1": "1"}})

    assert state_store.get("crawl", "conn-a") == {"delta_links": {"legacy": "1"}}
    assert state_store.get("crawl:b!drive1", "conn-a") == {"delta_links": {"b!drive1": "1"}}
    assert state_store.get("crawl:b!drive1:folder1", "conn-a") == {"delta_links": {"b!drive1:folder1": "1"}}


def test_list_kinds_finds_every_shard_row_and_nothing_else(pg_env):
    from connectors.sharepoint import state_store

    state_store.put("crawl", "conn-a", {})
    state_store.put("facts", "conn-a", {})
    state_store.put("crawl:b!drive1", "conn-a", {})
    state_store.put("crawl:b!drive2:folder1", "conn-a", {})
    state_store.put("crawl:b!drive1", "conn-b", {})  # a different connection — never listed

    assert set(state_store.list_kinds("conn-a", "crawl:")) == {"crawl:b!drive1", "crawl:b!drive2:folder1"}


def test_list_kinds_with_no_shard_rows_is_empty(pg_env):
    from connectors.sharepoint import state_store

    state_store.put("crawl", "conn-a", {})
    assert state_store.list_kinds("conn-a", "crawl:") == []


def test_an_invalid_kind_is_still_refused_by_the_relaxed_check_constraint(pg_env):
    """The relaxation is narrowly `crawl:%` — a totally unrelated kind must
    still be refused, same as before migration 0103."""
    import sqlalchemy as sa

    from src.repositories import sharepoint_state_repo

    try:
        sharepoint_state_repo().put("conn-a", "bogus", {})
    except sa.exc.IntegrityError:
        pass
    else:
        raise AssertionError("expected the CHECK constraint to still refuse an unrelated kind")


def test_crawler_state_round_trips_through_a_shard_key(pg_env):
    from connectors.sharepoint import crawler

    crawler.save_state("conn-a", {"delta_links": {"b!drive1": "u"}, "ctags": {"g:1": "c"}}, shard_key="b!drive1")
    shard_state = crawler.load_state("conn-a", shard_key="b!drive1")
    assert shard_state["delta_links"] == {"b!drive1": "u"}
    assert shard_state["ctags"] == {"g:1": "c"}

    # The connection-level row is untouched by the shard write.
    connection_state = crawler.load_state("conn-a")
    assert connection_state["delta_links"] == {}


def test_apply_resync_clears_every_shard_rows_delta_links_and_failed_items_but_keeps_ctags(pg_env):
    from connectors.sharepoint import crawler

    crawler.save_state(
        "conn-a",
        {"delta_links": {"legacy": "1"}, "ctags": {"g:legacy": "c"}, "failed_items": {"g:legacy": {}}},
    )
    crawler.save_state(
        "conn-a",
        {"delta_links": {"b!drive1": "u1"}, "ctags": {"g:1": "c1"}, "failed_items": {"g:1": {}}},
        shard_key="b!drive1",
    )
    crawler.save_state(
        "conn-a",
        {"delta_links": {"b!drive2:f1": "u2"}, "ctags": {"g:2": "c2"}, "failed_items": {"g:2": {}}},
        shard_key="b!drive2:f1",
    )

    crawler._apply_resync("conn-a")

    connection_state = crawler.load_state("conn-a")
    assert connection_state["delta_links"] == {}
    assert connection_state["failed_items"] == {}
    assert connection_state["ctags"] == {"g:legacy": "c"}

    for shard_key in ("b!drive1", "b!drive2:f1"):
        shard_state = crawler.load_state("conn-a", shard_key=shard_key)
        assert shard_state["delta_links"] == {}
        assert shard_state["failed_items"] == {}
    assert crawler.load_state("conn-a", shard_key="b!drive1")["ctags"] == {"g:1": "c1"}
    assert crawler.load_state("conn-a", shard_key="b!drive2:f1")["ctags"] == {"g:2": "c2"}


# ---------------------------------------------------------------------------
# One document's ledger entry (TEAG-237: the Library file page's status line)
# ---------------------------------------------------------------------------


def test_get_doc_entry_reads_one_entry_from_postgres(pg_env):
    from connectors.sharepoint import state_store

    state_store.put("facts", "conn-a", {"docs": {"f1": {"status": "done", "at": "t"}, "f2": {"status": "failed"}}})

    assert state_store.get_doc_entry("facts", "conn-a", "f1") == {"status": "done", "at": "t"}
    assert state_store.get_doc_entry("facts", "conn-a", "f2") == {"status": "failed"}
    assert state_store.get_doc_entry("facts", "conn-a", "missing") is None
    assert state_store.get_doc_entry("facts", "conn-never-seen", "f1") is None


def test_get_doc_entry_reads_a_not_yet_imported_legacy_file(pg_env):
    """An instance that moved to Postgres keeps its old ledger on disk until
    the next extraction pass imports it. Until then the entry must still be
    found — without importing (a page view never writes state)."""
    from connectors.sharepoint import state_store
    from src.repositories import sharepoint_state_repo

    state_store.file_state_path("facts", "conn-legacy").write_text(
        json.dumps({"docs": {"f1": {"status": "skipped-no-text"}}})
    )

    assert state_store.get_doc_entry("facts", "conn-legacy", "f1") == {"status": "skipped-no-text"}
    assert sharepoint_state_repo().get("conn-legacy", "facts") is None  # read, not imported


def test_get_doc_entry_prefers_the_postgres_row_over_a_stale_legacy_file(pg_env):
    """Once the row exists it is the ledger: a key missing from it is missing,
    even if the pre-move file on disk still mentions it."""
    from connectors.sharepoint import state_store

    state_store.file_state_path("facts", "conn-b").write_text(json.dumps({"docs": {"f1": {"status": "done"}}}))
    state_store.put("facts", "conn-b", {"docs": {"f2": {"status": "done"}}})

    assert state_store.get_doc_entry("facts", "conn-b", "f1") is None
    assert state_store.get_doc_entry("facts", "conn-b", "f2") == {"status": "done"}


def test_get_doc_entry_on_the_duckdb_file_backend(pg_env, monkeypatch):
    import src.repositories as repositories
    from connectors.sharepoint import state_store

    monkeypatch.setattr(repositories, "use_pg", lambda: False)
    state_store.file_state_path("facts", "conn-f").write_text(json.dumps({"docs": {"f1": {"status": "done"}}}))

    assert state_store.get_doc_entry("facts", "conn-f", "f1") == {"status": "done"}
    assert state_store.get_doc_entry("facts", "conn-f", "nope") is None
    assert state_store.get_doc_entry("facts", "conn-none", "f1") is None


@pytest.fixture
def ledger_rows(monkeypatch):
    import app.instance_config as ic

    def _set(enabled: bool) -> None:
        monkeypatch.setattr(ic, "_instance_config", {"extraction": {"facts": {"ledger_rows_enabled": enabled}}})

    _set(True)
    return _set


def _row_docs(engine, connection_id):
    import sqlalchemy as sa

    with engine.connect() as conn:
        return {
            key: entry
            for key, entry in conn.execute(
                sa.text("SELECT doc_key, entry FROM sharepoint_facts_docs WHERE connection_id = :c"),
                {"c": connection_id},
            )
        }


def _blob(engine, connection_id):
    import sqlalchemy as sa

    with engine.connect() as conn:
        return conn.execute(
            sa.text("SELECT payload FROM sharepoint_connection_state WHERE connection_id = :c AND kind = 'facts'"),
            {"c": connection_id},
        ).scalar()


def test_ledger_moves_to_rows_on_first_read_and_round_trips(pg_env, ledger_rows):
    from connectors.sharepoint import state_store

    ledger_rows(False)
    legacy = {"version": 1, "docs": {"a": {"status": "done"}, "b": {"status": "failed"}}, "facts_continuation_chain": 3}
    state_store.put("facts", "conn-r", legacy)
    assert "docs" in _blob(pg_env, "conn-r")

    ledger_rows(True)
    loaded = state_store.get("facts", "conn-r")
    assert loaded == legacy
    assert _row_docs(pg_env, "conn-r") == legacy["docs"]
    assert _blob(pg_env, "conn-r") == {"version": 1, "facts_continuation_chain": 3, "docs_in_rows": True}


def test_checkpoint_writes_only_changed_documents_and_stays_on_rows_when_switched_off(pg_env, ledger_rows):
    import sqlalchemy as sa
    from connectors.sharepoint import state_store

    state_store.put("facts", "conn-r", {"version": 1, "docs": {"a": {"n": 1}, "b": {"n": 1}, "c": {"n": 1}}})
    state = state_store.get("facts", "conn-r")
    with pg_env.connect() as conn:
        before = dict(conn.execute(sa.text("SELECT doc_key, xmin::text FROM sharepoint_facts_docs")).all())

    state["docs"]["b"] = {"n": 2}
    state["docs"].pop("c")
    state["docs"]["d"] = {"n": 1}
    ledger_rows(False)
    state_store.put("facts", "conn-r", state)

    assert _row_docs(pg_env, "conn-r") == {"a": {"n": 1}, "b": {"n": 2}, "d": {"n": 1}}
    with pg_env.connect() as conn:
        after = dict(conn.execute(sa.text("SELECT doc_key, xmin::text FROM sharepoint_facts_docs")).all())
    assert after["a"] == before["a"]
    assert after["b"] != before["b"]
    assert "docs" not in _blob(pg_env, "conn-r")
    assert state_store.get("facts", "conn-r")["docs"] == {"a": {"n": 1}, "b": {"n": 2}, "d": {"n": 1}}


def test_cold_put_replaces_the_whole_ledger(pg_env, ledger_rows):
    from connectors.sharepoint import state_store

    state_store.put("facts", "conn-r", {"docs": {"a": {"n": 1}, "gone": {"n": 1}}})
    state_store.put("facts", "conn-r", {"docs": {"a": {"n": 2}}})
    assert _row_docs(pg_env, "conn-r") == {"a": {"n": 2}}


def test_merge_docs_and_doc_entry_follow_the_ledger_mode(pg_env, ledger_rows):
    from connectors.sharepoint import state_store

    ledger_rows(False)
    state_store.put("facts", "conn-legacy", {"docs": {"a": {"n": 1}}})
    state_store.merge_docs("facts", "conn-legacy", set_entries={"b": {"n": 2}}, removed=["a"])
    assert _blob(pg_env, "conn-legacy")["docs"] == {"b": {"n": 2}}
    assert _row_docs(pg_env, "conn-legacy") == {}

    ledger_rows(True)
    state_store.merge_docs("facts", "conn-legacy", set_entries={"c": {"n": 3}}, removed=["b"])
    assert _row_docs(pg_env, "conn-legacy") == {"c": {"n": 3}}
    assert state_store.get_doc_entry("facts", "conn-legacy", "c") == {"n": 3}
    assert state_store.get_doc_entry("facts", "conn-legacy", "b") is None


def test_delete_drops_the_ledger_rows(pg_env, ledger_rows):
    from connectors.sharepoint import state_store

    state_store.put("facts", "conn-r", {"docs": {"a": {"n": 1}}})
    state_store.delete("facts", "conn-r")
    assert _row_docs(pg_env, "conn-r") == {}
    assert state_store.get("facts", "conn-r") is None


def test_a_stale_put_never_reverts_a_document_another_pass_merged(pg_env, ledger_rows):
    from connectors.sharepoint import state_store

    state_store.put("facts", "conn-r", {"docs": {"a": {"n": 1}, "b": {"n": 1}}})
    stale = state_store.get("facts", "conn-r")
    state_store.merge_docs("facts", "conn-r", set_entries={"a": {"n": 2}}, removed=["b"])
    state_store.get("facts", "conn-r")
    state_store.put("facts", "conn-r", stale)
    assert _row_docs(pg_env, "conn-r") == {"a": {"n": 2}}


def test_a_blob_rewritten_by_an_older_release_wins_over_earlier_rows(pg_env, ledger_rows):
    from connectors.sharepoint import state_store

    state_store.put("facts", "conn-r", {"docs": {"a": {"n": 1}, "gone": {"n": 1}}})
    state_store._pg_repo().put("conn-r", "facts", {"version": 1, "docs": {"a": {"n": 5}, "new": {"n": 1}}})
    assert state_store.get("facts", "conn-r")["docs"] == {"a": {"n": 5}, "new": {"n": 1}}
    assert _row_docs(pg_env, "conn-r") == {"a": {"n": 5}, "new": {"n": 1}}


def test_concurrent_partition_merges_lose_no_document_and_convert_once(pg_env, ledger_rows):
    from concurrent.futures import ThreadPoolExecutor

    from connectors.sharepoint import state_store

    ledger_rows(False)
    state_store.put("facts", "conn-r", {"docs": {"seed": {"n": 0}}})
    ledger_rows(True)

    def partition(index: int) -> None:
        for step in range(25):
            state_store.merge_docs("facts", "conn-r", set_entries={f"p{index}-{step}": {"n": step}}, removed=[])

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(partition, range(4)))

    docs = _row_docs(pg_env, "conn-r")
    assert len(docs) == 101
    assert docs["seed"] == {"n": 0}
    assert "docs" not in _blob(pg_env, "conn-r")


def test_concurrent_put_and_merge_on_one_connection_do_not_deadlock(pg_env, ledger_rows):
    from concurrent.futures import ThreadPoolExecutor

    from connectors.sharepoint import state_store

    state_store.put("facts", "conn-r", {"docs": {f"k{i}": {"n": 0} for i in range(300)}})
    snapshot = state_store.get("facts", "conn-r")

    def merger(index: int) -> None:
        for step in range(15):
            state_store.merge_docs(
                "facts", "conn-r", set_entries={f"k{(index * 7 + step * 3) % 300}": {"n": step + 1}}, removed=[]
            )

    def putter(_: int) -> None:
        for _step in range(10):
            state_store.put("facts", "conn-r", {**snapshot, "docs": dict(snapshot["docs"])})

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(merger, 0), pool.submit(merger, 1), pool.submit(putter, 0), pool.submit(putter, 1)]
        for future in futures:
            future.result()

    assert len(_row_docs(pg_env, "conn-r")) == 300


def test_a_first_merge_after_another_pass_converted_the_ledger_lands_in_rows(pg_env, ledger_rows):
    from connectors.sharepoint import state_store

    ledger_rows(True)
    state_store.merge_docs("facts", "conn-new", set_entries={"a": {"n": 1}}, removed=[])
    state_store._pg_repo().merge_docs("conn-new", "facts", set_entries={"late": {"n": 2}}, removed=[])
    state_store.merge_docs("facts", "conn-new", set_entries={"b": {"n": 3}}, removed=[])
    assert _row_docs(pg_env, "conn-new") == {"a": {"n": 1}, "b": {"n": 3}}
    assert "docs" not in _blob(pg_env, "conn-new")
