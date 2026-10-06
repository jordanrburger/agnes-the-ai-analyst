"""The scheduler re-derives its job rows while it runs (#2855).

``build_jobs()`` used to run once at start, so a row whose presence or cadence
comes from runtime-editable config (``support-sync``) never appeared after a
runtime enable and a changed ``retry_interval`` was ignored until a restart.
``reconcile_jobs`` diffs a fresh ``build_jobs()`` against the live list.
"""

from __future__ import annotations

import logging

import pytest

from services.scheduler import __main__ as sched

_BODY = {"kind": "support-sync", "idempotency_key": "support-sync"}


def _row(name="support-sync", schedule="every 15m", body=None):
    return (name, schedule, "/api/jobs", "POST", 60, body if body is not None else _BODY)


@pytest.fixture(autouse=True)
def _no_disk(monkeypatch):
    """New rows are seeded from the durable file; keep the tests off the disk."""
    monkeypatch.setattr(sched, "_load_last_run", lambda names, keep_others=False: {n: None for n in names})


def _reconcile(jobs, fresh, misses=None, last_run=None):
    misses = {} if misses is None else misses
    last_run = {j[0]: "t0" for j in jobs} if last_run is None else last_run
    return sched.reconcile_jobs(jobs, fresh, misses, last_run), last_run, misses


def test_row_that_appears_is_added_and_due_immediately():
    jobs = [_row("other", "every 1h", body={})]
    result, last_run, _ = _reconcile(jobs, [*jobs, _row()])
    assert result.added == ["support-sync"]
    assert [j[0] for j in jobs] == ["other", "support-sync"]
    assert last_run["support-sync"] is None  # None == never ran == due now


def test_a_readded_row_keeps_the_last_run_it_already_had():
    jobs: list = []
    result, last_run, _ = _reconcile(jobs, [_row()], last_run={"support-sync": "2026-09-30T10:00:00+00:00"})
    assert result.added == ["support-sync"]
    assert last_run["support-sync"] == "2026-09-30T10:00:00+00:00"


def test_changed_cadence_is_rewritten_in_place_and_keeps_last_run():
    jobs = [_row("a", "every 1h", body={}), _row(schedule="every 15m")]
    fresh = [_row("a", "every 1h", body={}), _row(schedule="every 5m")]
    result, last_run, _ = _reconcile(jobs, fresh)
    assert result.updated == ["support-sync"]
    assert jobs[1][1] == "every 5m"
    assert [j[0] for j in jobs] == ["a", "support-sync"]
    assert last_run["support-sync"] == "t0"


def test_identical_rows_change_nothing():
    jobs = [_row()]
    result, _, _ = _reconcile(jobs, [_row()])
    assert (result.added, result.removed, result.updated) == ([], [], [])
    assert not result


def test_a_row_is_removed_only_after_two_consecutive_misses():
    """A vault/DB blip reads as "not configured"; one absence must not drop it."""
    jobs = [_row()]
    misses: dict = {}
    first, _, _ = _reconcile(jobs, [], misses)
    assert first.removed == [] and [j[0] for j in jobs] == ["support-sync"]
    second, _, _ = _reconcile(jobs, [], misses)
    assert second.removed == ["support-sync"] and jobs == []


def test_a_reappearing_row_resets_its_miss_count():
    jobs = [_row()]
    misses: dict = {}
    _reconcile(jobs, [], misses)
    _reconcile(jobs, [_row()], misses)  # blip over
    again, _, _ = _reconcile(jobs, [], misses)
    assert again.removed == [] and len(jobs) == 1


def test_removal_does_not_touch_the_persisted_last_run():
    jobs = [_row()]
    misses = {"support-sync": 1}
    _, last_run, _ = _reconcile(jobs, [], misses)
    assert jobs == [] and last_run["support-sync"] == "t0"


def test_reconcile_tick_keeps_the_list_when_build_jobs_raises(monkeypatch):
    def boom():
        raise RuntimeError("config unreadable")

    monkeypatch.setattr(sched, "build_jobs", boom)
    jobs = [_row()]
    state = sched._ReconcileState()
    for _ in range(3):  # would have removed the row if a failure counted as a miss
        assert not sched.reconcile_tick(jobs, {"support-sync": None}, state)
    assert [j[0] for j in jobs] == ["support-sync"]


def test_enable_then_disable_at_runtime_registers_then_removes_the_row(monkeypatch):
    """The issue's "done when", end to end through ``build_jobs``."""
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    cadence = {"value": None}
    monkeypatch.setattr(sched, "_support_sync_schedule", lambda: cadence["value"])
    jobs = sched.build_jobs()
    assert "support-sync" not in {j[0] for j in jobs}

    last_run = {j[0]: None for j in jobs}
    state = sched._ReconcileState()

    cadence["value"] = "every 15m"
    change = sched.reconcile_tick(jobs, last_run, state)
    assert change.added == ["support-sync"]
    assert next(j for j in jobs if j[0] == "support-sync")[1] == "every 15m"

    cadence["value"] = "every 5m"
    assert sched.reconcile_tick(jobs, last_run, state).updated == ["support-sync"]

    cadence["value"] = None
    assert sched.reconcile_tick(jobs, last_run, state).removed == []  # first miss
    assert sched.reconcile_tick(jobs, last_run, state).removed == ["support-sync"]
    assert "support-sync" not in {j[0] for j in jobs}


def test_repeated_warnings_from_build_jobs_are_logged_once(monkeypatch, caplog):
    """A row helper that warns on bad config would otherwise log every minute."""

    def noisy():
        sched.logger.warning("scheduler: invalid extraction schedule %r", "bogus")
        return [_row()]

    monkeypatch.setattr(sched, "build_jobs", noisy)
    jobs = [_row()]
    state = sched._ReconcileState()
    with caplog.at_level(logging.WARNING, logger=sched.logger.name):
        for _ in range(3):
            sched.reconcile_tick(jobs, {"support-sync": None}, state)
    assert sum("invalid extraction schedule" in r.getMessage() for r in caplog.records) == 1
    assert sched.logger.filters == []  # the dedup filter never outlives the call


def test_reconcile_interval_is_one_minute():
    assert sched.RECONCILE_INTERVAL_SECONDS == 60


def test_log_dedup_only_affects_the_thread_that_attached_it(caplog):
    """Pool workers log through the same logger while a reconcile runs."""
    import threading

    state = sched._ReconcileState()
    sched.logger.addFilter(state.log_once)
    try:
        done = threading.Event()
        with caplog.at_level(logging.WARNING, logger=sched.logger.name):
            sched.logger.warning("same line")  # this thread: recorded, passes once

        def worker():
            sched.logger.warning("same line")  # another thread: never filtered
            done.set()

        with caplog.at_level(logging.WARNING, logger=sched.logger.name):
            t = threading.Thread(target=worker)
            t.start()
            t.join()
    finally:
        sched.logger.removeFilter(state.log_once)
    assert sum(r.getMessage() == "same line" for r in caplog.records) == 2


def test_run_loop_picks_up_a_row_enabled_after_start(monkeypatch):
    """The wiring: ``run()`` itself reconciles and then fires the new row."""
    enabled = {"on": False}
    base = _row("base", "every 1h", body={})

    def fake_build_jobs():
        return [base, _row()] if enabled["on"] else [base]

    fired: list[str] = []
    ticks = {"n": 0}

    def fake_sleep(_):
        ticks["n"] += 1
        if ticks["n"] == 1:
            enabled["on"] = True  # an admin enables the mirror while the loop runs
        if ticks["n"] >= 4:
            monkeypatch.setattr(sched, "_running", False)

    monkeypatch.setattr(sched, "_running", True)
    monkeypatch.setattr(sched, "build_jobs", fake_build_jobs)
    monkeypatch.setattr(sched, "RECONCILE_INTERVAL_SECONDS", 0)
    monkeypatch.setattr(sched, "resolved_tick_seconds", lambda: 0)
    monkeypatch.setattr(sched, "resolved_startup_grace_seconds", lambda: 0)
    monkeypatch.setattr(sched, "resolved_bq_metadata_initial_offset_seconds", lambda: 0)
    monkeypatch.setattr(sched, "_restart_baseline", lambda: None)
    monkeypatch.setattr(sched, "_check_restart", lambda baseline: (baseline, False))
    monkeypatch.setattr(sched, "_persist_last_run", lambda last_run: None)
    monkeypatch.setattr(sched, "is_table_due", lambda schedule, last: last is None)
    monkeypatch.setattr(
        sched,
        "_call_api",
        lambda endpoint, method, timeout, json_body=None: fired.append((json_body or {}).get("kind", "base")),
    )
    monkeypatch.setattr(sched.time, "sleep", fake_sleep)
    monkeypatch.setattr(sched.signal, "signal", lambda *a, **k: None)

    sched.run()

    assert "support-sync" in fired
