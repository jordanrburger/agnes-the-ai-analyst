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


@pytest.fixture(autouse=True)
def _isolated_debounce_state(monkeypatch):
    """Fresh module state per test, and every timer a test armed is cancelled
    on teardown — a stray `threading.Timer` from one test must never fire into
    the next test's spies."""
    monkeypatch.setattr(tables_service, "_last_rebuild_at", {})
    monkeypatch.setattr(tables_service, "_pending_rebuild", {})
    monkeypatch.setattr(tables_service, "_rebuild_failures", {})
    yield
    for timer in list(tables_service._pending_rebuild.values()):
        timer.cancel()
    tables_service._pending_rebuild.clear()


@pytest.fixture
def ducklake(monkeypatch):
    import src.analytics_backend as ab

    monkeypatch.setattr(ab, "analytics_backend", lambda: "ducklake")
    monkeypatch.setattr(tables_service, "_DEBOUNCE_INTERVAL_S", 0.3)


class _Spy:
    """Stand-in for `_best_effort_rebuild`: records calls, returns scripted outcomes."""

    def __init__(self, outcomes: list[bool] | None = None, target: int = 2) -> None:
        self.calls: list[tuple[str, float]] = []
        self.outcomes = list(outcomes or [])
        self.event = threading.Event()
        self.target = target

    def __call__(self, source: str, *, full_on_ducklake: bool = False) -> bool:
        self.calls.append((source, time.monotonic()))
        ok = self.outcomes.pop(0) if self.outcomes else True
        if len(self.calls) >= self.target:
            self.event.set()
        return ok


def test_first_append_rebuilds_immediately(ducklake, monkeypatch):
    spy = _Spy()
    monkeypatch.setattr(tables_service, "_best_effort_rebuild", spy)
    tables_service._maybe_schedule_rebuild_for_append("data_app_a")
    assert [c[0] for c in spy.calls] == ["data_app_a"]
    assert tables_service._pending_rebuild == {}


def test_appends_inside_the_window_still_get_one_trailing_rebuild(ducklake, monkeypatch):
    spy = _Spy()
    monkeypatch.setattr(tables_service, "_best_effort_rebuild", spy)
    t0 = time.monotonic()
    tables_service._maybe_schedule_rebuild_for_append("data_app_a")  # leading edge
    tables_service._maybe_schedule_rebuild_for_append("data_app_a")  # suppressed → arms the timer
    tables_service._maybe_schedule_rebuild_for_append("data_app_a")  # suppressed → coalesced into it
    assert len(spy.calls) == 1, "only the leading edge ran synchronously"
    assert "data_app_a" in tables_service._pending_rebuild

    assert spy.event.wait(timeout=3.0), "the trailing-edge rebuild never fired"
    time.sleep(0.05)
    assert len(spy.calls) == 2, "the two suppressed appends coalesced into exactly one deferred rebuild"
    assert spy.calls[1][1] - t0 >= 0.3 - 0.05, "the deferred rebuild waited for the window to close"
    assert "data_app_a" not in tables_service._pending_rebuild


def test_sources_are_debounced_independently(ducklake, monkeypatch):
    spy = _Spy()
    monkeypatch.setattr(tables_service, "_best_effort_rebuild", spy)
    tables_service._maybe_schedule_rebuild_for_append("data_app_a")
    tables_service._maybe_schedule_rebuild_for_append("data_app_b")
    assert sorted(c[0] for c in spy.calls) == ["data_app_a", "data_app_b"]


def test_legacy_backend_never_rebuilds_on_append(monkeypatch):
    import src.analytics_backend as ab

    monkeypatch.setattr(ab, "analytics_backend", lambda: "legacy")
    spy = _Spy()
    monkeypatch.setattr(tables_service, "_best_effort_rebuild", spy)
    tables_service._maybe_schedule_rebuild_for_append("data_app_a")
    tables_service._maybe_schedule_rebuild_for_append("data_app_a")
    assert spy.calls == []
    assert tables_service._pending_rebuild == {}


def test_a_failed_leading_rebuild_is_retried_after_the_window(ducklake, monkeypatch):
    spy = _Spy(outcomes=[False, True])  # the leading attempt fails, the retry succeeds
    monkeypatch.setattr(tables_service, "_best_effort_rebuild", spy)
    tables_service._maybe_schedule_rebuild_for_append("data_app_a")
    assert [c[0] for c in spy.calls] == ["data_app_a"], "the leading edge ran"
    assert "data_app_a" in tables_service._pending_rebuild, "the failure re-armed the trailing timer"
    assert spy.event.wait(timeout=3.0), "no automatic retry after the failed rebuild"
    time.sleep(0.05)
    assert [c[0] for c in spy.calls] == ["data_app_a", "data_app_a"]
    assert tables_service._rebuild_failures == {}
    assert tables_service._pending_rebuild == {}


def test_a_failed_deferred_rebuild_is_retried_too(ducklake, monkeypatch):
    spy = _Spy(outcomes=[True, False, True], target=3)  # leading ok, deferred fails, its retry succeeds
    monkeypatch.setattr(tables_service, "_best_effort_rebuild", spy)
    tables_service._maybe_schedule_rebuild_for_append("data_app_a")
    tables_service._maybe_schedule_rebuild_for_append("data_app_a")  # arms the deferred rebuild
    assert spy.event.wait(timeout=5.0), "the failed deferred rebuild was never retried"
    time.sleep(0.05)
    assert [c[0] for c in spy.calls] == ["data_app_a"] * 3
    assert tables_service._rebuild_failures == {}


def test_retries_give_up_after_the_cap(monkeypatch):
    import src.analytics_backend as ab

    monkeypatch.setattr(ab, "analytics_backend", lambda: "ducklake")
    monkeypatch.setattr(tables_service, "_DEBOUNCE_INTERVAL_S", 0.05)
    monkeypatch.setattr(tables_service, "_MAX_REBUILD_RETRIES", 3)
    spy = _Spy(outcomes=[False] * 10, target=99)
    monkeypatch.setattr(tables_service, "_best_effort_rebuild", spy)
    tables_service._maybe_schedule_rebuild_for_append("data_app_a")
    time.sleep(0.6)
    assert len(spy.calls) == 3, "exactly the capped number of attempts, then it stops"
    assert tables_service._pending_rebuild == {}
    assert tables_service._rebuild_failures == {}


def test_best_effort_rebuild_does_a_full_rebuild_on_ducklake_when_asked(monkeypatch):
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
    assert tables_service._best_effort_rebuild("data_app_a", full_on_ducklake=True) is True
    assert tables_service._best_effort_rebuild("data_app_a") is True
    monkeypatch.setattr(ab, "analytics_backend", lambda: "legacy")
    assert tables_service._best_effort_rebuild("data_app_a", full_on_ducklake=True) is True
    assert calls == ["rebuild", "rebuild_source:data_app_a", "rebuild_source:data_app_a"]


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
