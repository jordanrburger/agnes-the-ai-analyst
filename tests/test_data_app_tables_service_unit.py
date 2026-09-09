"""Pure unit tests for `src/data_apps/tables_service.py` pieces that need no
database: the DuckLake append-refresh debounce.

On DuckLake the analytics catalog is copy-ingested, so a new parquet part is
invisible until the source is re-ingested. `append_rows` therefore asks for a
`rebuild_source`, debounced per source — and the debounce MUST be
trailing-edge as well as leading-edge: an append that lands inside the window
has to guarantee a later rebuild, or its rows stay unqueryable until unrelated
work happens to rebuild the source (Devin review on #2397).
"""

from __future__ import annotations

import threading
import time

import pytest

from src.data_apps import tables_service


@pytest.fixture
def ducklake_debounce(monkeypatch):
    """Pin the backend to DuckLake, shrink the window, spy on the rebuild."""
    import src.analytics_backend as ab

    monkeypatch.setattr(ab, "analytics_backend", lambda: "ducklake")
    monkeypatch.setattr(tables_service, "_DEBOUNCE_INTERVAL_S", 0.3)
    monkeypatch.setattr(tables_service, "_last_rebuild_at", {})
    monkeypatch.setattr(tables_service, "_pending_rebuild", {})

    calls: list[tuple[str, float]] = []
    done = threading.Event()

    def spy(source: str) -> None:
        calls.append((source, time.monotonic()))
        if len(calls) >= 2:
            done.set()

    monkeypatch.setattr(tables_service, "_best_effort_rebuild", spy)
    return calls, done


def test_first_append_rebuilds_immediately(ducklake_debounce):
    calls, _ = ducklake_debounce
    tables_service._maybe_schedule_rebuild_for_append("data_app_a")
    assert [c[0] for c in calls] == ["data_app_a"]


def test_appends_inside_the_window_still_get_one_trailing_rebuild(ducklake_debounce):
    calls, done = ducklake_debounce
    t0 = time.monotonic()
    tables_service._maybe_schedule_rebuild_for_append("data_app_a")  # leading edge
    tables_service._maybe_schedule_rebuild_for_append("data_app_a")  # suppressed → arms the timer
    tables_service._maybe_schedule_rebuild_for_append("data_app_a")  # suppressed → coalesced into it
    assert len(calls) == 1, "only the leading edge ran synchronously"
    assert "data_app_a" in tables_service._pending_rebuild

    assert done.wait(timeout=3.0), "the trailing-edge rebuild never fired"
    assert len(calls) == 2, "the two suppressed appends coalesced into exactly one deferred rebuild"
    assert calls[1][1] - t0 >= 0.3 - 0.05, "the deferred rebuild waited for the window to close"
    assert "data_app_a" not in tables_service._pending_rebuild


def test_sources_are_debounced_independently(ducklake_debounce):
    calls, _ = ducklake_debounce
    tables_service._maybe_schedule_rebuild_for_append("data_app_a")
    tables_service._maybe_schedule_rebuild_for_append("data_app_b")
    assert sorted(c[0] for c in calls) == ["data_app_a", "data_app_b"]


def test_legacy_backend_never_rebuilds_on_append(monkeypatch):
    import src.analytics_backend as ab

    monkeypatch.setattr(ab, "analytics_backend", lambda: "legacy")
    monkeypatch.setattr(tables_service, "_last_rebuild_at", {})
    monkeypatch.setattr(tables_service, "_pending_rebuild", {})
    calls: list[str] = []
    monkeypatch.setattr(tables_service, "_best_effort_rebuild", calls.append)
    tables_service._maybe_schedule_rebuild_for_append("data_app_a")
    tables_service._maybe_schedule_rebuild_for_append("data_app_a")
    assert calls == []
    assert tables_service._pending_rebuild == {}
