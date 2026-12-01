from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.render import live_data

_PATH = Path(__file__).parents[1] / "services/render/render_driver.py"
_SPEC = importlib.util.spec_from_file_location("render_driver_under_test", _PATH)
assert _SPEC and _SPEC.loader
driver = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(driver)

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0


class _Page:
    def __init__(self, clock: _Clock, observe) -> None:
        self.clock = clock
        self.observe = observe
        self.url = "https://hub.agnes.example.com/p/s/v/1/embed"
        self.started = clock.now

    def on(self, *_args) -> None:
        return None

    def goto(self, url, *, wait_until, timeout):
        self.clock.now += 1
        return SimpleNamespace(status=200)

    def wait_for_load_state(self, *_args, **_kwargs) -> None:
        return None

    def wait_for_timeout(self, ms) -> None:
        self.clock.now += ms / 1000

    def evaluate(self, script):
        if script == driver.SETTLED_JS:
            return self.observe(self.clock.now - self.started)
        return {"horizontal_overflow": False, "text_chars": 10, "document_height": 800}

    def screenshot(self, **_kwargs) -> bytes:
        self.clock.now += 1
        return PNG


class _Browser:
    def __init__(self, clock: _Clock, observers: list) -> None:
        self.clock = clock
        self.observers = list(observers)
        self.pages: list[_Page] = []

    def new_context(self, **_kwargs):
        page = _Page(self.clock, self.observers.pop(0))
        self.pages.append(page)
        return SimpleNamespace(add_init_script=lambda script: None, new_page=lambda: page, close=lambda: None)


def _state(*, settled: bool, generation: int, queries: list) -> dict:
    return {
        "runtime": True,
        "has_data": True,
        "generation": generation,
        "manifest": {"state": "ready", "reason": None},
        "pending": sum(1 for q in queries if q["state"] == "pending"),
        "unpainted": 0,
        "settled": settled,
        "queries": queries,
    }


@pytest.fixture
def clock(monkeypatch) -> _Clock:
    clock = _Clock()
    monkeypatch.setattr(driver.time, "monotonic", lambda: clock.now)
    return clock


def _spec(count: int) -> dict:
    targets = [{"label": f"v{i}", "width": 1280, "height": 800, "url": "https://hub/p"} for i in range(count)]
    return {"targets": targets, "capture_reserve_s": 10, "wait_ms": 15000}


def test_r7_a_query_slower_than_the_budget_times_out_and_the_other_viewport_is_still_captured(clock):
    slow = [{"name": "fast", "state": "ready", "rows": 3, "generation": 1}]
    slow.append({"name": "slow", "state": "pending", "rows": None, "generation": 2})
    browser = _Browser(
        clock,
        [
            lambda elapsed: _state(settled=False, generation=2, queries=slow),
            lambda elapsed: _state(settled=True, generation=1, queries=[slow[0]]),
        ],
    )
    deadline = clock.now + 60

    results = driver.render_all(browser, _spec(2), deadline, [])

    first, second = results
    assert first["live_data"]["timed_out"] is True
    assert [q["state"] for q in first["live_data"]["observed"]["queries"]] == ["ready", "pending"]
    assert "skipped" not in second and second["png_b64"]
    assert second["live_data"]["timed_out"] is False
    assert clock.now <= deadline
    summary = live_data.summarize(first["live_data"], applicable=True)
    assert summary["state"] == "timed_out"
    assert summary["queries"][1] == {
        "name": "slow",
        "state": "timed_out",
        "reason": "still_running",
        "rows": None,
        "generation": 2,
    }
    assert live_data.summary_sentence(summary) == "live data did not load for 1 of 2 queries; 1 still running"


def test_r12_a_page_without_the_runtime_is_unobservable_and_never_waits(clock):
    browser = _Browser(clock, [lambda elapsed: None])
    deadline = clock.now + 60

    (result,) = driver.render_all(browser, _spec(1), deadline, [])

    assert result["live_data"] == {"runtime": False}
    assert clock.now - browser.pages[0].started < 3
    assert live_data.summarize(result["live_data"], applicable=True)["state"] == "unobservable"
    assert live_data.summarize(result["live_data"], applicable=False)["state"] == "not_applicable"


def test_r6_a_generation_that_keeps_changing_is_not_taken_as_settled(clock):
    query = [{"name": "a", "state": "ready", "rows": 1, "generation": 1}]
    generations = [1, 2, 3, 4, 5, 5, 9]
    polls: list[int] = []

    def observe(elapsed: float) -> dict:
        polls.append(generations[min(len(polls), len(generations) - 1)])
        return _state(settled=True, generation=polls[-1], queries=query)

    browser = _Browser(clock, [observe])

    (result,) = driver.render_all(browser, _spec(1), clock.now + 60, [])

    assert result["live_data"]["timed_out"] is False
    assert result["live_data"]["observed"]["generation"] == 5
    assert polls == [1, 2, 3, 4, 5, 5]


@pytest.mark.parametrize(
    ("states", "expected"),
    [
        (["ready", "not_requested"], "ready"),
        (["ready", "failed"], "partial"),
        (["refused", "refused"], "refused"),
        (["failed", "refused"], "failed"),
    ],
)
def test_a_settled_page_reports_its_worst_displayed_query(states, expected):
    queries = [{"name": f"q{i}", "state": state, "rows": 1, "generation": i} for i, state in enumerate(states)]
    raw = {"runtime": True, "observed": _state(settled=True, generation=2, queries=queries), "timed_out": False}

    summary = live_data.summarize(raw, applicable=True)

    assert summary["state"] == expected
    assert live_data.is_finding({"live_data": summary}) is (expected != "ready")
