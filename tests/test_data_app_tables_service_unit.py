"""Pure unit tests for `src/data_apps/tables_service.py` pieces that need no
database: the DuckLake append-refresh debounce, the rebuild helper, and the
config-driven limits.

On DuckLake the analytics catalog is copy-ingested, so a new parquet part is
invisible until the source is re-ingested. `append_rows` therefore asks for a
`rebuild_source`, debounced per source — and the debounce MUST be
trailing-edge as well as leading-edge (an append inside the window has to
guarantee a later rebuild), and a FAILED rebuild must be retried rather than
counted as done (Devin review on #2397, rounds 1 and 4).
"""

from __future__ import annotations

import threading
import time

import pytest

from src.data_apps import tables_service


def _settled(predicate, timeout: float = 3.0) -> bool:
    """Wait until ``predicate()`` holds, polling, for at most ``timeout`` seconds.

    The spy's event fires INSIDE ``_best_effort_rebuild``, before the caller
    (``_rebuild_for_append``) takes the debounce lock and updates
    ``_rebuild_failures`` / ``_pending_rebuild``. A fixed ``sleep(0.05)`` after
    the event was enough on an idle machine and not on a loaded CI runner —
    the merge queue saw ``_rebuild_failures == {'data_app_a': 1}`` 50 ms after
    the retry had already run. Wait for the state itself instead of guessing
    how long the caller needs.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


@pytest.fixture(autouse=True)
def _isolated_debounce_state(monkeypatch, tmp_path):
    """Fresh module state per test, and every timer a test armed is cancelled
    on teardown — a stray `threading.Timer` from one test must never fire into
    the next test's spies."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr(tables_service, "_last_rebuild_at", {})
    monkeypatch.setattr(tables_service, "_pending_rebuild", {})
    monkeypatch.setattr(tables_service, "_rebuild_failures", {})
    monkeypatch.setattr(tables_service, "_appended_tables", {})
    yield
    for timer in list(tables_service._pending_rebuild.values()):
        timer.cancel()
    tables_service._pending_rebuild.clear()
    for thread in threading.enumerate():
        if isinstance(thread, threading.Timer) and thread.function is tables_service._run_deferred_rebuild:
            thread.cancel()
            thread.join(timeout=5)


@pytest.fixture
def ducklake(monkeypatch):
    import src.analytics_backend as ab

    monkeypatch.setattr(ab, "analytics_backend", lambda: "ducklake")
    # 2.0s (not 0.3s) — a loaded CI runner has starved the test thread for
    # 1.7s between two "back-to-back" calls, which is long enough to make the
    # second call land as a NEW leading edge instead of a suppressed one
    # inside the window. A wider window buys headroom against scheduling
    # jitter; every wait/timeout/assertion below is scaled to match.
    monkeypatch.setattr(tables_service, "_DEBOUNCE_INTERVAL_S", 2.0)


class _Spy:
    """Stand-in for `_best_effort_rebuild`: records calls, returns scripted outcomes."""

    def __init__(self, outcomes: list[bool] | None = None, target: int = 2) -> None:
        self.calls: list[tuple[str, float]] = []
        self.outcomes = list(outcomes or [])
        self.event = threading.Event()
        self.target = target

    def __call__(self, source: str, *, full: bool = False) -> bool:
        self.calls.append((source, time.monotonic()))
        ok = self.outcomes.pop(0) if self.outcomes else True
        if len(self.calls) >= self.target:
            self.event.set()
        return ok


def test_appends_inside_the_window_still_get_one_trailing_rebuild(ducklake, monkeypatch):
    spy = _Spy()
    monkeypatch.setattr(tables_service, "_best_effort_rebuild", spy)
    tables_service._maybe_schedule_rebuild_for_append("data_app_a")
    assert _settled(lambda: len(spy.calls) == 1 and "data_app_a" not in tables_service._pending_rebuild)
    t0 = spy.calls[0][1]
    tables_service._maybe_schedule_rebuild_for_append("data_app_a")
    tables_service._maybe_schedule_rebuild_for_append("data_app_a")
    assert "data_app_a" in tables_service._pending_rebuild

    assert spy.event.wait(timeout=5.0), "the trailing-edge rebuild never fired"
    assert _settled(lambda: "data_app_a" not in tables_service._pending_rebuild)
    assert len(spy.calls) == 2, "the two suppressed appends coalesced into exactly one deferred rebuild"
    assert spy.calls[1][1] - t0 >= 2.0 - 0.05, "the deferred rebuild waited for the window to close"


def test_sources_are_debounced_independently(ducklake, monkeypatch):
    spy = _Spy()
    monkeypatch.setattr(tables_service, "_best_effort_rebuild", spy)
    tables_service._maybe_schedule_rebuild_for_append("data_app_a")
    tables_service._maybe_schedule_rebuild_for_append("data_app_b")
    assert spy.event.wait(timeout=1.0), "each source got its own leading-edge rebuild"
    assert sorted(c[0] for c in spy.calls) == ["data_app_a", "data_app_b"]


def test_a_failed_leading_rebuild_is_retried_after_the_window(ducklake, monkeypatch):
    spy = _Spy(outcomes=[False, True])  # the leading attempt fails, the retry succeeds
    monkeypatch.setattr(tables_service, "_best_effort_rebuild", spy)
    tables_service._maybe_schedule_rebuild_for_append("data_app_a")
    assert spy.event.wait(timeout=5.0), "no automatic retry after the failed rebuild"
    assert _settled(lambda: tables_service._rebuild_failures == {} and tables_service._pending_rebuild == {})
    assert [c[0] for c in spy.calls] == ["data_app_a", "data_app_a"]


def test_a_failed_deferred_rebuild_is_retried_too(ducklake, monkeypatch):
    spy = _Spy(outcomes=[True, False, True], target=3)  # leading ok, deferred fails, its retry succeeds
    monkeypatch.setattr(tables_service, "_best_effort_rebuild", spy)
    tables_service._maybe_schedule_rebuild_for_append("data_app_a")
    assert _settled(lambda: len(spy.calls) == 1 and "data_app_a" not in tables_service._pending_rebuild)
    tables_service._maybe_schedule_rebuild_for_append("data_app_a")
    # Two window closes are needed here (deferred rebuild, then its retry
    # after the deferred one fails), so the timeout scales to more than
    # 2x the debounce window plus headroom.
    assert spy.event.wait(timeout=8.0), "the failed deferred rebuild was never retried"
    assert _settled(lambda: tables_service._rebuild_failures == {})
    assert [c[0] for c in spy.calls] == ["data_app_a"] * 3


def test_retries_give_up_after_the_cap(monkeypatch):
    import src.analytics_backend as ab

    monkeypatch.setattr(ab, "analytics_backend", lambda: "ducklake")
    monkeypatch.setattr(tables_service, "_DEBOUNCE_INTERVAL_S", 0.05)
    monkeypatch.setattr(tables_service, "_MAX_REBUILD_RETRIES", 3)
    spy = _Spy(outcomes=[False] * 10, target=99)
    monkeypatch.setattr(tables_service, "_best_effort_rebuild", spy)
    tables_service._maybe_schedule_rebuild_for_append("data_app_a")
    assert _settled(lambda: tables_service._pending_rebuild == {} and tables_service._rebuild_failures == {})
    assert len(spy.calls) == 3, "exactly the capped number of attempts, then it stops"


def test_best_effort_rebuild_does_a_full_rebuild_when_asked_on_both_backends(monkeypatch):
    import src.analytics_backend as ab
    import src.orchestrator as orch

    calls: list[str] = []

    class _Orch:
        def rebuild(self):
            calls.append("rebuild")

        def rebuild_source(self, source):
            calls.append(f"rebuild_source:{source}")

    monkeypatch.setattr(orch, "SyncOrchestrator", _Orch)
    monkeypatch.setattr(ab, "analytics_backend", lambda: "ducklake")
    assert tables_service._best_effort_rebuild("data_app_a", full=True) is True
    assert tables_service._best_effort_rebuild("data_app_a") is True
    monkeypatch.setattr(ab, "analytics_backend", lambda: "legacy")
    assert tables_service._best_effort_rebuild("data_app_a", full=True) is True
    assert calls == ["rebuild", "rebuild_source:data_app_a", "rebuild"]


def test_best_effort_rebuild_reports_failure(monkeypatch):
    import src.orchestrator as orch

    class _Boom:
        def rebuild_source(self, source):
            raise RuntimeError("lake unavailable")

        def rebuild(self):
            raise RuntimeError("lake unavailable")

    monkeypatch.setattr(orch, "SyncOrchestrator", _Boom)
    assert tables_service._best_effort_rebuild("data_app_a") is False


def test_table_limits_coerce_and_fall_back_on_bad_config():
    defaults = tables_service.TableLimits()
    limits = tables_service.TableLimits.from_config(
        {
            "tables_max_rows_per_request": "250",  # numeric string → coerced
            "tables_max_request_bytes": -5,  # negative → default
            "tables_max_tables_per_app": "twenty",  # garbage → default
            "tables_compact_after_hours": 0,  # zero → default
            "tables_max_bytes_per_app": True,  # bool → default
            "tables_inline_compact_threshold": 300,
            "tables_max_parts_per_table": 100,  # below the threshold → raised to it
        }
    )
    assert limits.max_rows_per_request == 250
    assert limits.max_request_bytes == defaults.max_request_bytes
    assert limits.max_tables_per_app == defaults.max_tables_per_app
    assert limits.compact_after_hours == defaults.compact_after_hours
    assert limits.max_bytes_per_app == defaults.max_bytes_per_app
    assert limits.inline_compact_threshold == 300
    assert limits.max_parts_per_table == 300
    assert tables_service.TableLimits.from_config({}) == defaults


# --------------------------------------------------------------------------
# Durable "rebuild owed" markers (Devin review on #2397, round 6)
# --------------------------------------------------------------------------


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return tmp_path


def test_a_failed_rebuild_leaves_a_durable_marker_and_a_success_clears_it(data_dir, monkeypatch):
    spy = _Spy(outcomes=[False, True], target=99)
    monkeypatch.setattr(tables_service, "_best_effort_rebuild", spy)

    assert tables_service._rebuild_and_track("data_app_a") is False
    assert tables_service.rebuild_pending("data_app_a") is True
    assert tables_service.pending_rebuild_sources() == ["data_app_a"]
    marker = data_dir / "extracts" / tables_service._PENDING_DIR_NAME / "data_app_a"
    assert marker.is_file(), "the marker must be a FILE — it has to survive a process restart"

    assert tables_service._rebuild_and_track("data_app_a") is True
    assert tables_service.pending_rebuild_sources() == []


def test_a_change_owed_while_a_rebuild_runs_stays_owed_after_it(data_dir, monkeypatch):
    def rebuild_that_races_a_declaration(source, *, full=False):
        tables_service._stamp_rebuild_owed(source)
        return True

    monkeypatch.setattr(tables_service, "_best_effort_rebuild", rebuild_that_races_a_declaration)
    tables_service._stamp_rebuild_owed("data_app_a")

    assert tables_service._rebuild_and_track("data_app_a") is True
    assert tables_service.pending_rebuild_sources() == ["data_app_a"]


def test_a_delete_marker_stays_full_until_a_rebuild_clears_it(data_dir, monkeypatch):
    spy = _Spy(outcomes=[False, True], target=99)
    seen: list[bool] = []

    def recording(source, *, full=False):
        seen.append(full)
        return spy(source, full=full)

    monkeypatch.setattr(tables_service, "_best_effort_rebuild", recording)
    tables_service._stamp_rebuild_owed("data_app_a", full=True)
    tables_service._stamp_rebuild_owed("data_app_a")

    with pytest.raises(RuntimeError):
        tables_service.run_owed_rebuild("data_app_a")
    tables_service.run_owed_rebuild("data_app_a")
    tables_service.run_owed_rebuild("data_app_a")
    assert seen == [True, True]
    assert tables_service.pending_rebuild_sources() == []


def test_a_per_source_rebuild_clears_only_its_own_marker(data_dir, monkeypatch):
    monkeypatch.setattr(tables_service, "_best_effort_rebuild", _Spy(target=99))
    tables_service._mark_rebuild_pending("data_app_a")
    tables_service._mark_rebuild_pending("data_app_b")

    assert tables_service._rebuild_and_track("data_app_a") is True
    assert tables_service.pending_rebuild_sources() == ["data_app_b"]


def test_the_append_scheduler_picks_up_a_marker_left_by_a_previous_process(data_dir, ducklake, monkeypatch):
    """A worker restart discards the in-memory trailing-edge timer; the marker
    on disk is what lets the NEXT append (on any app) re-arm the rebuild."""
    spy = _Spy(target=2)
    monkeypatch.setattr(tables_service, "_best_effort_rebuild", spy)
    tables_service._mark_rebuild_pending("data_app_restarted")  # "left behind" by the dead process

    tables_service._maybe_schedule_rebuild_for_append("data_app_a")
    assert "data_app_restarted" in tables_service._pending_rebuild, "the orphaned marker got a timer"
    assert spy.event.wait(timeout=5.0), "the recovered source was never rebuilt"
    assert _settled(lambda: tables_service.pending_rebuild_sources() == [])
    assert sorted(c[0] for c in spy.calls) == ["data_app_a", "data_app_restarted"]


def test_giving_up_on_retries_keeps_the_marker_for_the_nightly_sweep(data_dir, monkeypatch):
    import src.analytics_backend as ab

    monkeypatch.setattr(ab, "analytics_backend", lambda: "ducklake")
    monkeypatch.setattr(tables_service, "_DEBOUNCE_INTERVAL_S", 0.05)
    monkeypatch.setattr(tables_service, "_MAX_REBUILD_RETRIES", 2)
    monkeypatch.setattr(tables_service, "_best_effort_rebuild", _Spy(outcomes=[False] * 10, target=99))
    tables_service._maybe_schedule_rebuild_for_append("data_app_a")
    assert _settled(lambda: tables_service._pending_rebuild == {} and tables_service._rebuild_failures == {}), (
        "the in-process retries stopped at the cap"
    )
    assert tables_service.pending_rebuild_sources() == ["data_app_a"], "…but the owed rebuild is still recorded"


def test_rebuild_if_owed_runs_one_full_rebuild_and_clears_the_markers(data_dir, monkeypatch):
    import src.orchestrator as orch

    calls: list[str] = []

    class _Orch:
        def rebuild(self):
            calls.append("rebuild")

    monkeypatch.setattr(orch, "SyncOrchestrator", _Orch)

    assert tables_service.rebuild_if_owed() is False, "nothing owed → no rebuild"
    assert calls == []

    tables_service._mark_rebuild_pending("data_app_old")
    assert tables_service.rebuild_if_owed(["data_app_compacted"]) is True
    assert calls == ["rebuild"], "one full rebuild covers every owed source"
    assert tables_service.pending_rebuild_sources() == []


def test_rebuild_if_owed_keeps_the_markers_when_the_rebuild_fails(data_dir, monkeypatch):
    import src.orchestrator as orch

    class _Boom:
        def rebuild(self):
            raise RuntimeError("lake unavailable")

    monkeypatch.setattr(orch, "SyncOrchestrator", _Boom)
    assert tables_service.rebuild_if_owed(["data_app_compacted"]) is False
    assert tables_service.pending_rebuild_sources() == ["data_app_compacted"], (
        "a touched source is recorded BEFORE the rebuild runs, so a failure cannot lose it"
    )


def _write_extract(data_dir, source, table):
    import duckdb

    source_dir = data_dir / "extracts" / source
    (source_dir / "data").mkdir(parents=True)
    duckdb.connect().execute(
        f"COPY (SELECT 1 AS q1) TO '{source_dir / 'data' / (table + '.parquet')}' (FORMAT PARQUET)"
    )
    ext = duckdb.connect(str(source_dir / "extract.duckdb"))
    ext.execute(
        "CREATE TABLE _meta (table_name VARCHAR, description VARCHAR, rows BIGINT, size_bytes BIGINT, "
        "extracted_at TIMESTAMP, query_mode VARCHAR)"
    )
    ext.execute(f"INSERT INTO _meta VALUES ('{table}', '', 1, 10, now(), 'local')")
    ext.close()


def test_an_append_stamps_its_own_table_and_leaves_other_tables_last_sync_alone(data_dir):
    from src.repositories import sync_state_repo

    _write_extract(data_dir, "data_app_a", "app_answers")
    _write_extract(data_dir, "keboola", "orders")
    repo = sync_state_repo()
    repo.update_sync("orders", rows=1, file_size_bytes=10, hash="h")
    before = repo.get_table_state("orders")["last_sync"]

    tables_service._maybe_schedule_rebuild_for_append("data_app_a", "app_answers")

    assert _settled(lambda: tables_service.pending_rebuild_sources() == [])
    stamped = repo.get_table_state("app_answers")
    assert stamped is not None and stamped["hash"]
    assert repo.get_table_state("orders")["last_sync"] == before


def test_a_failed_append_refresh_leaves_a_marker_that_a_successful_retry_clears(data_dir):
    from src.repositories import sync_state_repo

    assert tables_service._refresh_after_append("data_app_a") is False
    assert tables_service.pending_rebuild_sources() == ["data_app_a"]

    _write_extract(data_dir, "data_app_a", "app_answers")
    assert tables_service._refresh_after_append("data_app_a") is True
    assert tables_service.pending_rebuild_sources() == []
    assert sync_state_repo().get_table_state("app_answers") is not None


def test_an_append_refresh_leaves_sibling_tables_of_the_same_app_unstamped(data_dir):
    import duckdb

    from src.repositories import sync_state_repo

    _write_extract(data_dir, "data_app_a", "app_answers")
    ext = duckdb.connect(str(data_dir / "extracts" / "data_app_a" / "extract.duckdb"))
    ext.execute("INSERT INTO _meta VALUES ('app_other', '', 1, 10, now(), 'local')")
    ext.close()

    tables_service._maybe_schedule_rebuild_for_append("data_app_a", "app_answers")

    assert _settled(lambda: tables_service.pending_rebuild_sources() == [])
    assert sync_state_repo().get_table_state("app_answers") is not None
    assert sync_state_repo().get_table_state("app_other") is None


def test_a_successful_append_refresh_keeps_a_marker_left_by_a_failed_delete_rebuild(data_dir):
    _write_extract(data_dir, "data_app_a", "app_answers")
    tables_service._mark_rebuild_pending("data_app_a")

    assert tables_service._refresh_after_append("data_app_a") is True
    assert tables_service.pending_rebuild_sources() == ["data_app_a"]
