"""In-process BigQuery rebuilds: skip the ones nothing asked for, coalesce the rest.

Every PUT on a BigQuery registry row used to schedule a full registry-wide
rebuild (``rebuild_from_registry`` + ``SyncOrchestrator.rebuild``) as its own
BackgroundTask — even a description-only edit, and with no coalescing, so ten
edits in a minute ran ten back-to-back rebuilds of minutes each. The register
timeout path also scheduled a second rebuild behind the daemon thread that was
still running the first. These tests pin the three fixes:

- ``_bq_extract_affected`` gates the PUT on fields the rebuild actually reads,
  and a static guard keeps that field list honest against the extractor;
- ``_SingleFlightRebuild`` runs at most one rebuild plus one follow-up pass for
  any burst of requests;
- the register timeout path schedules no second rebuild.
"""

from __future__ import annotations

import ast
import threading
import time
from pathlib import Path

import pytest
from fastapi import BackgroundTasks

import app.api.admin as admin_mod

_REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def fresh_slot(monkeypatch):
    """A private coalescer per test, so a daemon thread left running by one
    test can never make another test's rebuild look coalesced."""
    slot = admin_mod._SingleFlightRebuild()
    monkeypatch.setattr(admin_mod, "_BQ_REBUILD", slot)
    monkeypatch.setattr("app.roles.role_enabled", lambda r: True)
    return slot


def _wait_idle(slot, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if slot.is_idle():
            return
        time.sleep(0.01)
    raise AssertionError("rebuild slot never went idle")


# --- (1) which edits reach the extract ---------------------------------------


def _row(**kw):
    base = {
        "id": "orders",
        "name": "orders",
        "source_type": "bigquery",
        "query_mode": "remote",
        "bucket": "analytics",
        "source_table": "orders",
        "bq_fqn": None,
        "description": "old",
        "sync_schedule": None,
    }
    base.update(kw)
    return base


@pytest.mark.parametrize(
    "change",
    [
        {"description": "new words"},
        {"sync_schedule": "every 1h"},
        {"server_only": True},
        {"access_policy_sql": "SELECT 1"},
        {"bq_fqn": ""},  # None and "" both mean "use bucket + source_table"
    ],
)
def test_metadata_only_edit_does_not_affect_the_extract(change):
    assert admin_mod._bq_extract_affected(_row(), _row(**change)) is False


@pytest.mark.parametrize(
    "change",
    [
        {"name": "orders_v2"},
        {"bucket": "analytics_eu"},
        {"source_table": "orders_2026"},
        {"bq_fqn": "proj.analytics.orders"},
        {"query_mode": "materialized"},
        {"source_type": "keboola"},  # moved OFF BigQuery: must drop out of the extract
    ],
)
def test_extract_relevant_edit_affects_the_extract(change):
    assert admin_mod._bq_extract_affected(_row(), _row(**change)) is True


def test_row_moved_onto_bigquery_affects_the_extract():
    assert admin_mod._bq_extract_affected(_row(source_type="keboola"), _row()) is True


def test_non_bigquery_row_never_affects_the_extract():
    before = _row(source_type="keboola")
    assert admin_mod._bq_extract_affected(before, _row(source_type="keboola", bucket="x")) is False


def _keys_read_from_row_dicts(func: ast.FunctionDef, names: set[str]) -> set[str]:
    """String keys read as ``<name>.get("k")`` / ``<name>["k"]`` for ``<name>`` in ``names``."""
    keys: set[str] = set()
    for node in ast.walk(func):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "get"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in names
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            keys.add(node.args[0].value)
        elif (
            isinstance(node, ast.Subscript)
            and isinstance(node.value, ast.Name)
            and node.value.id in names
            and isinstance(node.slice, ast.Constant)
            and isinstance(node.slice.value, str)
        ):
            keys.add(node.slice.value)
    return keys


def test_extract_field_list_covers_every_registry_key_the_extractor_reads():
    """`_BQ_EXTRACT_FIELDS` is the reason a PUT may skip the rebuild. If the
    extractor starts reading another registry column, an edit to that column
    would silently stop reaching the extract — so fail here instead."""
    tree = ast.parse((_REPO_ROOT / "connectors/bigquery/extractor.py").read_text())
    funcs = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    read: set[str] = set()
    for fname in ("_init_extract_locked", "_rebuild_from_registry_locked"):
        assert fname in funcs, f"{fname} moved — point this guard at the function that reads registry rows"
        read |= _keys_read_from_row_dicts(funcs[fname], {"tc", "t"})
    assert read, "guard found no registry reads — its AST pattern no longer matches the extractor"

    # `id` cannot change on a PUT; `description` lands in `_meta.description`,
    # which nothing reads back for this source (see `_BQ_EXTRACT_FIELDS`).
    unobservable = {"id", "description"}
    missing = read - set(admin_mod._BQ_EXTRACT_FIELDS) - unobservable
    assert not missing, (
        f"connectors/bigquery/extractor.py reads registry key(s) {sorted(missing)} that "
        "app/api/admin.py::_BQ_EXTRACT_FIELDS does not list — a PUT changing them would skip "
        "the rebuild. Add them to _BQ_EXTRACT_FIELDS."
    )


# --- (2) coalescing -----------------------------------------------------------


def test_burst_of_background_rebuilds_runs_one_plus_one_follow_up(fresh_slot, monkeypatch):
    first_started = threading.Event()
    release = threading.Event()
    calls = {"n": 0}

    def fake_materialize():
        calls["n"] += 1
        if calls["n"] == 1:
            first_started.set()
            assert release.wait(5)
        return {"errors": []}

    monkeypatch.setattr(admin_mod, "_materialize_bigquery_extract", fake_materialize)

    runner = threading.Thread(target=admin_mod._materialize_bigquery_extract_bg)
    runner.start()
    assert first_started.wait(5)

    # Ten more requests while the first rebuild runs: each returns at once.
    for _ in range(10):
        t0 = time.monotonic()
        admin_mod._materialize_bigquery_extract_bg()
        assert time.monotonic() - t0 < 1.0

    release.set()
    runner.join(5)
    _wait_idle(fresh_slot)
    assert calls["n"] == 2, "a burst must collapse into the running rebuild + ONE follow-up pass"


def test_sequential_background_rebuilds_each_run(fresh_slot, monkeypatch):
    """No burst, no coalescing: a request after the last rebuild finished runs its own."""
    calls = {"n": 0}
    monkeypatch.setattr(admin_mod, "_materialize_bigquery_extract", lambda: calls.update(n=calls["n"] + 1) or {})
    for _ in range(3):
        admin_mod._materialize_bigquery_extract_bg()
    assert calls["n"] == 3
    assert fresh_slot.is_idle()


def test_crashing_rebuild_releases_the_slot(fresh_slot, monkeypatch):
    def boom():
        raise RuntimeError("bq down")

    monkeypatch.setattr(admin_mod, "_materialize_bigquery_extract", boom)
    admin_mod._materialize_bigquery_extract_bg()
    assert fresh_slot.is_idle(), "a failed rebuild must not wedge every later one"


def test_sync_register_path_releases_slot_before_answering(fresh_slot, monkeypatch):
    monkeypatch.setattr(admin_mod, "_materialize_bigquery_extract", lambda: {"errors": []})
    bg = BackgroundTasks()
    assert admin_mod._run_bigquery_materialize_with_timeout(bg) == {"status": "ok"}
    # Idle the moment the request answers — a client's next register must not
    # find the slot still held by this thread's epilogue and get a 202.
    assert fresh_slot.is_idle()
    assert admin_mod._run_bigquery_materialize_with_timeout(bg) == {"status": "ok"}


def test_sync_register_during_running_rebuild_rides_its_follow_up(fresh_slot, monkeypatch):
    first_started = threading.Event()
    release = threading.Event()
    calls = {"n": 0}

    def fake_materialize():
        calls["n"] += 1
        if calls["n"] == 1:
            first_started.set()
            assert release.wait(5)
        return {"errors": []}

    monkeypatch.setattr(admin_mod, "_materialize_bigquery_extract", fake_materialize)
    runner = threading.Thread(target=admin_mod._materialize_bigquery_extract_bg)
    runner.start()
    assert first_started.wait(5)

    bg = BackgroundTasks()
    outcome = admin_mod._run_bigquery_materialize_with_timeout(bg)
    assert outcome == {"status": "timeout"}
    assert bg.tasks == []

    release.set()
    runner.join(5)
    _wait_idle(fresh_slot)
    assert calls["n"] == 2, "the running rebuild must do one more pass covering the register's write"


# --- (3) register timeout path: no second rebuild -----------------------------


def test_register_timeout_does_not_schedule_a_second_rebuild(fresh_slot, monkeypatch, caplog):
    import logging

    from tests._wait import wait_until

    calls = {"n": 0}
    release = threading.Event()

    def slow_materialize():
        calls["n"] += 1
        release.wait(5)
        return {"errors": [{"table": "x", "error": "slow-rebuild failure"}]}

    monkeypatch.setattr(admin_mod, "_materialize_bigquery_extract", slow_materialize)
    monkeypatch.setattr(admin_mod, "_BQ_SYNC_REGISTER_TIMEOUT_S", 0.02)

    bg = BackgroundTasks()
    with caplog.at_level(logging.ERROR, logger="app.api.admin"):
        outcome = admin_mod._run_bigquery_materialize_with_timeout(bg)
        assert outcome == {"status": "timeout"}
        assert bg.tasks == [], "the daemon's pass already covers this write; no BackgroundTask rebuild behind it"
        # Nobody waits on the daemon's result any more, so it logs its own errors.
        release.set()
        wait_until(
            lambda: any("slow-rebuild failure" in r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR)
        )
        _wait_idle(fresh_slot)

    assert any("slow-rebuild failure" in r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR)
    assert calls["n"] == 1


def test_thread_start_failure_releases_the_slot(fresh_slot, monkeypatch):
    """Thread exhaustion must not strand the slot: a claimed slot with no runner
    would turn every later rebuild in the process into a silent no-op."""
    calls = {"n": 0}
    monkeypatch.setattr(admin_mod, "_materialize_bigquery_extract", lambda: calls.update(n=calls["n"] + 1) or {})

    def refuse_start(self):
        raise RuntimeError("can't start new thread")

    real_start = threading.Thread.start
    monkeypatch.setattr(threading.Thread, "start", refuse_start)
    bg = BackgroundTasks()
    assert admin_mod._run_bigquery_materialize_with_timeout(bg) == {"status": "timeout"}
    assert fresh_slot.is_idle()
    monkeypatch.setattr(threading.Thread, "start", real_start)

    # The fallback BackgroundTask acquires the slot and runs the rebuild.
    assert len(bg.tasks) == 1
    bg.tasks[0].func()
    assert calls["n"] == 1
    assert fresh_slot.is_idle()
