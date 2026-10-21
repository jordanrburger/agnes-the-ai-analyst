"""The wall-clock deadline never interrupts a statement it does not own.

``threading.Timer.cancel()`` does not wait for a callback that has already
started, and DuckLake hands out cursors over one long-lived connection -- so
a late ``interrupt()`` would abort whichever query runs next on it.
"""

from __future__ import annotations

import threading
import time

import pytest
from fastapi import HTTPException

from src.query_deadline import arm_query_deadline
from tests._wait import wait_until


class _AcquireRecordingLock:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.acquirers: list[threading.Thread] = []

    def __enter__(self) -> None:
        self.acquirers.append(threading.current_thread())
        self._lock.acquire()

    def __exit__(self, *exc: object) -> None:
        self._lock.release()


class _Target:
    def __init__(self) -> None:
        self.calls: list[float] = []

    def interrupt(self) -> None:
        self.calls.append(time.monotonic())


def test_no_deadline_without_a_positive_timeout():
    assert arm_query_deadline(_Target(), None) is None
    assert arm_query_deadline(_Target(), 0) is None
    assert arm_query_deadline(_Target(), -1) is None


def test_an_expired_deadline_interrupts_its_target():
    target = _Target()
    deadline = arm_query_deadline(target, 0.01)
    assert deadline is not None
    wait_until(lambda: target.calls, timeout=5)
    assert len(target.calls) == 1
    deadline.cancel()


def test_a_cancelled_deadline_never_fires():
    target = _Target()
    deadline = arm_query_deadline(target, 0.05)
    assert deadline is not None
    deadline.cancel()
    deadline._timer.join(5)
    assert not deadline._timer.is_alive()
    assert target.calls == []


def test_cancel_racing_a_started_callback_never_interrupts_after_it_returns():
    """The callback has already begun when the query finishes and cancels.

    Either the interrupt lands before ``cancel()`` returns (it belonged to
    the statement still in flight) or it never lands -- never after.
    """
    entered = threading.Event()
    release = threading.Event()

    target = _Target()
    deadline = arm_query_deadline(target, 1000)
    assert deadline is not None
    lock = _AcquireRecordingLock()
    deadline._lock = lock

    # Drive the callback by hand, paused between "timer thread started" and
    # "interrupt reached", which is exactly the window Timer.cancel() misses.
    original_guard = deadline._before_interrupt

    def _pause() -> None:
        entered.set()
        release.wait(2)
        original_guard()

    deadline._before_interrupt = _pause
    fire = threading.Thread(target=deadline._fire)
    fire.start()
    assert entered.wait(2)

    cancelled_at: list[float] = []

    def _cancel() -> None:
        deadline.cancel()
        cancelled_at.append(time.monotonic())

    canceller = threading.Thread(target=_cancel)
    canceller.start()
    wait_until(lambda: canceller in lock.acquirers, timeout=5)
    release.set()
    fire.join(2)
    canceller.join(2)

    assert cancelled_at, "cancel() must return"
    assert len(target.calls) == 1
    assert all(call <= cancelled_at[0] for call in target.calls)


def test_cancel_first_then_a_late_callback_is_a_no_op():
    target = _Target()
    deadline = arm_query_deadline(target, 1000)
    assert deadline is not None
    deadline.cancel()
    deadline._fire()
    assert target.calls == []


def test_query_api_timeout_changes_without_restart(seeded_app, monkeypatch):
    from app import instance_config

    settings = {"query": {"timeout_s": 0.5}}
    monkeypatch.setattr(instance_config, "_instance_config", settings)
    client = seeded_app["client"]
    headers = {"Authorization": f"Bearer {seeded_app['admin_token']}"}
    response = client.post("/api/query", json={"sql": "SELECT 1 AS answer"}, headers=headers)
    assert response.status_code == 200, response.text
    response = client.post(
        "/api/query",
        json={"sql": "SELECT SUM(sin(i)) FROM range(1000000000) AS t(i)"},
        headers=headers,
    )
    assert response.status_code == 400, response.text
    assert "timed out" in response.json()["detail"]
    settings["query"]["timeout_s"] = 600
    response = client.post("/api/query", json={"sql": "SELECT SUM(i) FROM range(10000) AS t(i)"}, headers=headers)
    assert response.status_code == 200, response.text


def test_remote_query_budget_preserves_subsecond_limits(monkeypatch):
    from app.api.query import _remaining_deadline

    monkeypatch.setattr(time, "monotonic", lambda: 10.25)
    assert _remaining_deadline(0.5, 10.0) == 0.25
    assert _remaining_deadline(None, 10.0) is None
    with pytest.raises(HTTPException) as error:
        _remaining_deadline(0.25, 10.0)
    assert error.value.status_code == 400
