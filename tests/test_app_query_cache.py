from __future__ import annotations

import threading

from app.api import app_query_cache
from app.api.app_query_cache import AppQueryCache, analyse_statement, app_scope, run_for_app, table_versions
from app.auth.session_principal import DataAppViewerPrincipal
from tests._wait import wait_until


class _Result:
    def __init__(self, rows):
        self.rows = rows


def _viewer(viewer_id: str, tables: frozenset[str]) -> DataAppViewerPrincipal:
    return DataAppViewerPrincipal(
        slug="crm",
        app_id="app_1",
        owner_user_id="owner",
        owner_email="owner@example.com",
        viewer_user_id=viewer_id,
        viewer_email=f"{viewer_id}@example.com",
        intersection={"table": tables},
    )


def test_concurrent_identical_queries_share_one_execution():
    cache = AppQueryCache()
    calls = []
    gate = threading.Event()

    def compute():
        calls.append(1)
        gate.wait(2)
        return _Result([(1,)])

    results = []
    threads = [threading.Thread(target=lambda: results.append(cache.run(("k",), 60, True, compute))) for _ in range(4)]
    threads[0].start()
    wait_until(lambda: len(calls) == 1)
    for t in threads[1:]:
        t.start()
    gate.set()
    for t in threads:
        t.join()
    assert len(calls) == 1
    assert len(results) == 4


def test_result_is_reused_until_the_version_in_the_key_changes():
    cache = AppQueryCache()
    calls = []

    def compute():
        calls.append(1)
        return _Result([(len(calls),)])

    first = cache.run(("q", "v1"), 60, True, compute)
    assert cache.run(("q", "v1"), 60, True, compute) is first
    assert cache.run(("q", "v2"), 60, True, compute) is not first
    assert len(calls) == 2


def test_a_reader_never_gets_another_readers_result():
    alice = app_scope(_viewer("alice", frozenset({"a"})), None)
    bob = app_scope(_viewer("bob", frozenset({"a"})), None)
    alice_narrower = app_scope(_viewer("alice", frozenset()), None)
    assert len({alice, bob, alice_narrower}) == 3

    cache = AppQueryCache()
    assert cache.run((alice, "q"), 60, True, lambda: _Result([("alice",)])).rows == [("alice",)]
    assert cache.run((bob, "q"), 60, True, lambda: _Result([("bob",)])).rows == [("bob",)]


def test_a_failed_query_is_not_cached():
    cache = AppQueryCache()

    def fail():
        raise RuntimeError("boom")

    for _ in range(2):
        try:
            cache.run(("q",), 60, True, fail)
        except RuntimeError:
            pass
    assert cache.run(("q",), 60, True, lambda: _Result([(1,)])).rows == [(1,)]


def test_an_app_table_version_changes_when_a_part_is_appended(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src.data_apps import tables
    from src.repositories import table_registry_repo

    app_id = "app_abc123def456"
    view = "app_crm_leads"
    table_registry_repo().register(
        id=view,
        name=view,
        source_type="data_app",
        bucket=app_id,
        source_table="leads",
        query_mode="local",
        server_only=True,
    )
    table_dir = tmp_path / "extracts" / tables.source_name_for(app_id) / "data" / view
    table_dir.mkdir(parents=True)
    (table_dir / "part-1.parquet").write_bytes(b"one")

    tables = frozenset({view})
    before = table_versions(tables)
    assert before is not None and before[0][0] == view
    assert table_versions(tables) == before
    (table_dir / "part-2.parquet").write_bytes(b"two")
    assert table_versions(tables) != before
    assert table_versions(frozenset({"not_registered"})) is None
    assert table_versions(frozenset()) is None


def test_a_statement_is_only_reused_when_it_is_deterministic_and_reads_plain_tables():
    assert analyse_statement("SELECT a FROM leads WHERE a > 1") == (True, frozenset({"leads"}))
    assert analyse_statement("WITH c AS (SELECT * FROM leads) SELECT * FROM c") == (True, frozenset({"leads"}))
    assert analyse_statement("SELECT now(), a FROM leads")[0] is False
    assert analyse_statement("SELECT random() FROM leads")[0] is False
    assert analyse_statement("SELECT current_date, a FROM leads")[0] is False
    assert analyse_statement("SELECT * FROM read_parquet('x.parquet')")[1] is None
    assert analyse_statement("SELECT * FROM bq.ds.leads")[1] is None
    assert analyse_statement("SELECT 1; SELECT 2") == (False, None)


def test_a_table_whose_rule_has_a_future_time_bound_is_never_served_from_the_cache(monkeypatch):
    rule = "SELECT * FROM leads WHERE CURRENT_TIMESTAMP < TIMESTAMPTZ '2999-01-01 00:00:00+00:00'"
    monkeypatch.setattr(app_query_cache, "app_query_cache", AppQueryCache())
    monkeypatch.setattr(app_query_cache, "table_versions", lambda tables: (("leads", "v1"),))
    monkeypatch.setattr(app_query_cache, "_registry_by_name", lambda: {"leads": {"access_policy_sql": rule}})
    calls = []

    def compute():
        calls.append(1)
        return _Result([(len(calls),)])

    run_for_app("SELECT * FROM leads", 10, "owner:x", compute)
    run_for_app("SELECT * FROM leads", 10, "owner:x", compute)
    assert len(calls) == 2


def test_a_changed_rule_is_not_answered_from_the_cache(monkeypatch):
    registry = {"leads": {"access_policy_sql": "SELECT * FROM leads WHERE unit = 'a'"}}
    monkeypatch.setattr(app_query_cache, "app_query_cache", AppQueryCache())
    monkeypatch.setattr(app_query_cache, "table_versions", lambda tables: (("leads", "v1"),))
    monkeypatch.setattr(app_query_cache, "_registry_by_name", lambda: registry)
    calls = []

    def compute():
        calls.append(1)
        return _Result([(len(calls),)])

    run_for_app("SELECT * FROM leads", 10, "owner:x", compute)
    run_for_app("SELECT * FROM leads", 10, "owner:x", compute)
    registry["leads"] = {"access_policy_sql": "SELECT * FROM leads WHERE unit = 'b'"}
    run_for_app("SELECT * FROM leads", 10, "owner:x", compute)
    assert len(calls) == 2
