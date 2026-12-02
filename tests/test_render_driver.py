from __future__ import annotations

import asyncio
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
    def __init__(self, clock: _Clock, observe, hang: bool = False) -> None:
        self.clock = clock
        self.observe = observe
        self.hang = hang
        self.frozen = False
        self.evaluate_cost = 0.0
        self.shots = 0
        self.gotos = 0
        self.emit: list = []
        self.handlers: dict = {}
        self.url = "https://hub.agnes.example.com/p/s/v/1/embed"
        self.started = clock.now
        self.trace = None
        self.trace_args: list = []
        self.scripts: list = []
        self.worlds: list = []
        self.context = SimpleNamespace(new_cdp_session=self._cdp)

    async def _cdp(self, page):
        async def send(method, params=None):
            if method == "Page.getFrameTree":
                return {"frameTree": {"frame": {"id": "main"}}}
            if method == "Page.createIsolatedWorld":
                self.worlds.append(params["worldName"])
                return {"executionContextId": 7}
            self.trace_args.append(params)
            return {"result": {"value": self.trace() if self.trace else None}}

        async def detach():
            return None

        return SimpleNamespace(send=send, detach=detach)

    def on(self, name, handler) -> None:
        self.handlers[name] = handler

    async def goto(self, url, *, wait_until, timeout):
        self.clock.now += 1
        self.gotos += 1
        for name, event in self.emit:
            self.handlers[name](event)
        return SimpleNamespace(status=200)

    async def wait_for_load_state(self, *_args, timeout=0, **_kwargs) -> None:
        if self.hang:
            self.clock.now += timeout / 1000
            raise TimeoutError("network never idle")

    async def wait_for_timeout(self, ms) -> None:
        self.clock.now += ms / 1000

    async def wait_for_function(self, script, timeout, polling):
        self.clock.now += timeout / 1000
        raise TimeoutError("waiting for function")

    async def evaluate(self, script):
        self.clock.now += self.evaluate_cost
        self.scripts.append(script)
        if self.frozen:
            await asyncio.Event().wait()
        if script == driver.SETTLED_JS:
            return self.observe(self.clock.now - self.started)
        return {"horizontal_overflow": False, "text_chars": 10, "document_height": 800}

    async def screenshot(self, *, timeout, **_kwargs) -> bytes:
        self.shots += 1
        if self.hang:
            self.clock.now += timeout / 1000
            raise TimeoutError("screenshot hung")
        self.clock.now += 1
        return PNG


class _Browser:
    def __init__(self, clock: _Clock, observers: list, hang: bool = False) -> None:
        self.clock = clock
        self.observers = list(observers)
        self.hang = hang
        self.pages: list[_Page] = []
        self.init_scripts: list[str] = []
        self.frozen = False
        self.evaluate_cost = 0.0
        self.emit: list = []

    async def new_context(self, **_kwargs):
        page = _Page(self.clock, self.observers.pop(0), hang=self.hang)
        page.frozen = self.frozen
        page.evaluate_cost = self.evaluate_cost
        page.trace = getattr(self, "trace", None)
        page.emit = list(self.emit)
        self.pages.append(page)

        async def add_init_script(script):
            self.init_scripts.append(script)

        async def new_page():
            return page

        async def close():
            return None

        return SimpleNamespace(add_init_script=add_init_script, new_page=new_page, close=close)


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
    monkeypatch.setattr(driver, "_now", lambda: clock.now)
    return clock


def _spec(count: int) -> dict:
    targets = [
        {"label": f"v{i}", "width": 1280, "height": 800, "url": "https://hub/p/s/v/1/embed"} for i in range(count)
    ]
    return {"targets": targets, "capture_reserve_s": 10, "wait_ms": 15000}


def test_a_query_slower_than_the_budget_times_out_and_the_other_viewport_is_still_captured(clock):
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

    results = asyncio.run(driver.render_all(browser, _spec(2), deadline, []))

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


def test_a_page_without_the_runtime_is_unobservable_and_never_waits(clock):
    browser = _Browser(clock, [lambda elapsed: None])
    deadline = clock.now + 60

    (result,) = asyncio.run(driver.render_all(browser, _spec(1), deadline, []))

    assert result["live_data"] == {"runtime": False}
    assert clock.now - browser.pages[0].started < 3
    assert live_data.summarize(result["live_data"], applicable=True)["state"] == "unobservable"
    assert live_data.summarize(result["live_data"], applicable=False)["state"] == "not_applicable"


def test_a_generation_that_keeps_changing_is_not_taken_as_settled(clock):
    query = [{"name": "a", "state": "ready", "rows": 1, "generation": 1}]
    generations = [1, 2, 3, 4, 5, 5]
    polls: list[int] = []

    def observe(elapsed: float) -> dict:
        polls.append(generations[min(len(polls), len(generations) - 1)])
        return _state(settled=True, generation=polls[-1], queries=query)

    browser = _Browser(clock, [observe])

    (result,) = asyncio.run(driver.render_all(browser, _spec(1), clock.now + 60, []))

    assert result["live_data"]["timed_out"] is False
    assert result["live_data"]["observed"]["generation"] == 5
    assert polls[:6] == [1, 2, 3, 4, 5, 5]
    assert "unstable" not in result["live_data"]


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


def test_generations_that_never_hold_still_are_unstable_not_settled(clock):
    calls: list[int] = []
    query = [{"name": "a", "state": "ready", "rows": 1, "generation": 1}]

    def observe(elapsed: float) -> dict:
        calls.append(len(calls) + 1)
        return _state(settled=True, generation=calls[-1], queries=query)

    browser = _Browser(clock, [observe])

    (result,) = asyncio.run(driver.render_all(browser, _spec(1), clock.now + 60, []))

    assert result["live_data"]["timed_out"] is False
    assert result["live_data"]["unstable"] is True
    assert live_data.summarize(result["live_data"], applicable=True)["state"] == "unstable"


def test_a_change_between_the_last_check_and_the_screenshot_is_captured_again(clock):
    calls: list[int] = []
    query = [{"name": "a", "state": "ready", "rows": 1, "generation": 1}]

    def observe(elapsed: float) -> dict:
        calls.append(1)
        return _state(settled=True, generation=1 if len(calls) <= 2 else 2, queries=query)

    browser = _Browser(clock, [observe])

    (result,) = asyncio.run(driver.render_all(browser, _spec(1), clock.now + 60, []))

    assert browser.pages[0].shots == 2
    assert result["live_data"]["observed"]["generation"] == 2
    assert "unstable" not in result["live_data"]


def test_a_hanging_page_still_returns_its_evidence_inside_the_job_deadline(clock):
    never = [{"name": "a", "state": "pending", "rows": None, "generation": 1}]
    browser = _Browser(
        clock,
        [lambda elapsed: _state(settled=False, generation=1, queries=never)] * 2,
        hang=True,
    )
    deadline = clock.now + 60

    results = asyncio.run(driver.render_all(browser, _spec(2), deadline, []))

    assert clock.now <= deadline
    assert [r.get("skipped") for r in results] == [None, None]
    assert all(r["live_data"]["timed_out"] for r in results)


def test_the_driver_deadline_follows_the_jobs_absolute_deadline(clock, monkeypatch):
    monkeypatch.setattr(driver.time, "time", lambda: 5000.0)

    assert driver.job_deadline({"deadline_s": 55}) == clock.now + 55
    assert driver.job_deadline({"deadline_s": 55, "deadline_at": 5030.0}) == clock.now + 30 - driver.SAFETY_S


def test_tokens_are_redacted_from_console_text_and_request_urls():
    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJyZWFkZXIifQ.c2lnbmF0dXJlLXZhbHVl"

    assert jwt not in driver._clip(f"author printed {jwt}")
    assert jwt not in driver._clip(f"Authorization: Bearer {jwt}")
    assert jwt not in driver.redact(f"https://hub.agnes.example.com/p/s/{jwt}/data")
    assert jwt not in driver.redact(f"https://hub.agnes.example.com/x?token={jwt}&q=1")


def test_a_page_whose_scripts_never_answer_still_returns_its_screenshot(clock, monkeypatch):
    monkeypatch.setattr(driver, "EVALUATE_LIMIT_S", 0.05)
    browser = _Browser(clock, [lambda elapsed: None])
    browser.frozen = True
    deadline = clock.now + 60

    (result,) = asyncio.run(driver.render_all(browser, _spec(1), deadline, []))

    assert result["png_b64"]
    assert result["live_data"] == {"runtime": False}
    assert "page did not answer: script evaluation timed out" in result["page_errors"]
    assert clock.now <= deadline


def test_a_failed_manifest_stays_a_finding_even_when_a_query_answered():
    observed = {
        "has_data": True,
        "settled": True,
        "generation": 2,
        "manifest": {"state": "failed", "reason": "http_500"},
        "queries": [{"name": "a", "state": "ready", "rows": 1, "generation": 1}],
    }

    summary = live_data.summarize({"runtime": True, "observed": observed, "timed_out": False}, applicable=True)

    assert (summary["state"], summary["reason"]) == ("failed", "http_500")
    assert live_data.is_finding({"live_data": summary})


def test_a_ready_marker_that_never_appears_still_leaves_time_for_the_screenshot(clock):
    pending = [{"name": "a", "state": "pending", "rows": None, "generation": 1}]
    browser = _Browser(clock, [lambda elapsed: _state(settled=False, generation=1, queries=pending)])
    browser.evaluate_cost = 0.6
    spec = {**_spec(1), "ready_marker": True, "wait_ms": 15000}

    (result,) = asyncio.run(driver.render_all(browser, spec, clock.now + 5, []))

    assert result["ready_marker"] == "absent"
    assert result["png_b64"]
    summary = live_data.summarize(result["live_data"], applicable=True)
    assert summary["state"] in ("timed_out", "ready")
    assert summary["state"] != "unobservable"


def test_every_viewport_is_opened_and_captured_when_the_reserve_exceeds_a_short_job(clock):
    browser = _Browser(clock, [lambda elapsed: None, lambda elapsed: None])

    results = asyncio.run(driver.render_all(browser, _spec(2), clock.now + 10, []))

    assert [r.get("skipped") for r in results] == [None, None]
    assert all(r["png_b64"] for r in results)
    assert [page.gotos for page in browser.pages] == [1, 1]


@pytest.mark.parametrize("artifact_render", [True, False])
def test_only_the_runtimes_own_data_requests_of_an_artifact_render_are_left_to_live_data(clock, artifact_render):
    failed_query = [{"name": "sales", "state": "failed", "reason": "boom", "rows": None, "generation": 1}]
    browser = _Browser(clock, [lambda elapsed: _state(settled=True, generation=1, queries=failed_query)])
    runtime = {"x-agnes-runtime": "1"}

    def response(status: int, url: str, headers: dict | None = None, method: str = "GET"):
        request = SimpleNamespace(method=method, url=url, headers=headers or {})
        return ("response", SimpleNamespace(status=status, url=url, request=request))

    def console(url: str):
        text = "Failed to load resource: the server responded with a status of 409 ()"
        return ("console", SimpleNamespace(type="error", text=text, location={"url": url}))

    browser.emit = [
        response(409, "https://hub/p/s/data/sales", runtime),
        response(403, "https://hub/p/s/data/refresh", runtime, "POST"),
        response(500, "https://hub/p/s/data/x/../../data/a%2Fb", runtime),
        console("https://hub/p/s/data/sales"),
        response(404, "https://hub/p/s/data/author-fetch"),
        console("https://hub/p/s/data/author-fetch"),
        response(404, "https://hub/p/other/data/sales", runtime),
        response(404, "https://hub/p/s/v/1/asset.png"),
    ]

    spec = {**_spec(1), "live_data": artifact_render}

    (result,) = asyncio.run(driver.render_all(browser, spec, clock.now + 60, []))

    reported = sorted(item["url"] for item in result["failed_requests"])
    expected = [
        "https://hub/p/other/data/sales",
        "https://hub/p/s/data/author-fetch",
        "https://hub/p/s/v/1/asset.png",
    ]
    if not artifact_render:
        expected = sorted(
            [
                *expected,
                "https://hub/p/s/data/sales",
                "https://hub/p/s/data/refresh",
                "https://hub/p/s/data/x/../../data/a%2Fb",
            ]
        )
    assert reported == expected
    assert len(result["console_errors"]) == (1 if artifact_render else 2)
    summary = live_data.summarize(result["live_data"], applicable=True)
    assert summary["state"] == "failed" and summary["queries"][0]["reason"] == "boom"


def test_with_no_time_left_to_read_live_data_the_viewport_reports_timed_out_not_unobservable(clock):
    page = _Page(clock, lambda elapsed: _state(settled=True, generation=1, queries=[]))

    raw = asyncio.run(driver.wait_for_data(page, clock.now + 1, clock.now + 2, []))

    summary = live_data.summarize(raw, applicable=True)
    assert (summary["state"], summary["reason"]) == ("timed_out", "no_time_to_check")
    assert live_data.is_finding({"live_data": summary})


def test_a_query_that_lands_during_capture_is_reported_as_loaded_not_timed_out(clock):
    pending = [{"name": "a", "state": "pending", "rows": None, "generation": 1}]
    loaded = [{"name": "a", "state": "ready", "rows": 3, "generation": 2}]
    deadline = clock.now + 60
    until = deadline - 10

    def observe(elapsed: float) -> dict:
        if clock.now < until:
            return _state(settled=False, generation=1, queries=pending)
        return _state(settled=True, generation=2, queries=loaded)

    browser = _Browser(clock, [observe])

    (result,) = asyncio.run(driver.render_all(browser, _spec(1), deadline, []))

    live = result["live_data"]
    assert live["timed_out"] is False and "unstable" not in live
    assert live_data.summarize(live, applicable=True)["state"] == "ready"


@pytest.mark.parametrize(("seconds", "viewports"), [(10.7, 3), (3.9, 1)])
def test_a_short_render_captures_every_viewport_main_would_and_never_blames_missing_time_on_the_page(
    clock, seconds, viewports
):
    loaded = [{"name": "a", "state": "ready", "rows": 1, "generation": 1}]
    browser = _Browser(clock, [lambda elapsed: _state(settled=True, generation=1, queries=loaded)] * viewports)

    results = asyncio.run(driver.render_all(browser, _spec(viewports), clock.now + seconds, []))

    assert len(results) == viewports
    assert all(result.get("png_b64") for result in results)
    for result in results:
        summary = live_data.summarize(result["live_data"], applicable=True)
        assert summary["state"] != "unobservable"
        assert summary["state"] == "ready" or summary.get("reason") == "no_time_to_check"


def test_waiting_for_slow_data_never_starves_a_later_viewport(clock):
    pending = [{"name": "a", "state": "pending", "rows": None, "generation": 1}]
    browser = _Browser(clock, [lambda elapsed: _state(settled=False, generation=1, queries=pending)] * 3)
    deadline = clock.now + 15

    results = asyncio.run(driver.render_all(browser, _spec(3), deadline, []))

    assert [result.get("skipped") for result in results] == [None, None, None]
    assert all(result["png_b64"] for result in results)
    assert all(result["live_data"]["timed_out"] for result in results)


def test_three_viewports_with_eight_seconds_and_slow_data_all_get_their_screenshot(clock):
    pending = [{"name": "a", "state": "pending", "rows": None, "generation": 1}]
    browser = _Browser(clock, [lambda elapsed: _state(settled=False, generation=1, queries=pending)] * 3)

    results = asyncio.run(driver.render_all(browser, _spec(3), clock.now + 8, []))

    assert [result.get("skipped") for result in results] == [None, None, None]
    assert all(result["png_b64"] for result in results)


def test_a_console_line_stays_when_an_unmarked_failure_shares_the_url_of_a_marked_one(clock):
    browser = _Browser(clock, [lambda elapsed: None])
    url = "https://hub/p/s/data/sales"
    text = "Failed to load resource: the server responded with a status of 404 ()"
    browser.emit = [
        (
            "response",
            SimpleNamespace(status=409, url=url, request=SimpleNamespace(url=url, headers={"x-agnes-runtime": "1"})),
        ),
        ("response", SimpleNamespace(status=404, url=url, request=SimpleNamespace(url=url, headers={}))),
        ("console", SimpleNamespace(type="error", text=text, location={"url": url})),
    ]

    (result,) = asyncio.run(driver.render_all(browser, {**_spec(1), "live_data": True}, clock.now + 60, []))

    assert [item["url"] for item in result["failed_requests"]] == [url]
    assert len(result["console_errors"]) == 1


_CELL = {
    "selector": "#kpi",
    "query": "a",
    "result": "r1",
    "key_field": None,
    "key": None,
    "field": "value",
    "format": "number",
    "text": "5",
    "source": "component",
    "separators": ",.",
}


def _traced_spec() -> dict:
    return {**_spec(1), "trace": True, "trace_max_elements": 50, "trace_selector": "#main"}


def test_f2_the_trace_is_read_in_an_isolated_world_and_again_with_the_next_screenshot(clock):
    calls: list[int] = []
    query = [{"name": "a", "state": "ready", "rows": 1, "generation": 1}]

    def observe(elapsed: float) -> dict:
        calls.append(1)
        return _state(settled=True, generation=1 if len(calls) <= 2 else 2, queries=query)

    browser = _Browser(clock, [observe])
    browser.trace = lambda: {"scope_found": True, "elements": [_CELL], "total": 1}

    (result,) = asyncio.run(driver.render_all(browser, _traced_spec(), clock.now + 60, []))

    page = browser.pages[0]
    assert page.shots == 2 and page.worlds == [driver.TRACE_WORLD, driver.TRACE_WORLD]
    assert page.trace_args[-1]["contextId"] == 7 and '"selector": "#main"' in page.trace_args[-1]["expression"]
    assert not any("Agnes.trace" in str(script) for script in page.scripts)
    assert result["trace"]["state"] == "collected"
    assert (result["trace"]["generation_at_trace"], result["trace"]["generation_at_screenshot"]) == (2, 2)
    assert "unstable" not in result["live_data"] and "trace" not in result["live_data"]


def test_a_missing_screenshot_generation_leaves_the_trace_unstable_and_live_data_alone(clock):
    calls: list[int] = []
    query = [{"name": "a", "state": "ready", "rows": 1, "generation": 1}]

    def observe(elapsed: float) -> dict | None:
        calls.append(1)
        return None if len(calls) in (4, 8) else _state(settled=True, generation=1, queries=query)

    browser = _Browser(clock, [observe])
    browser.trace = lambda: {"scope_found": True, "elements": [_CELL], "total": 1}

    (result,) = asyncio.run(driver.render_all(browser, _traced_spec(), clock.now + 60, []))

    assert browser.pages[0].shots == 2
    assert result["trace"]["state"] == "unstable"
    assert "unstable" not in result["live_data"]


def test_a_trace_on_a_page_without_the_runtime_is_unobservable(clock):
    browser = _Browser(clock, [lambda elapsed: None])

    (result,) = asyncio.run(driver.render_all(browser, _traced_spec(), clock.now + 60, []))

    assert result["trace"] == {"state": "unobservable", "reason": "no_live_data_runtime"}


_DOM_HARNESS = r"""
const TRACE = __TRACE__;
class Node {
  constructor(tag, attrs, text, style, rect) {
    this.tagName = tag.toUpperCase(); this.attrs = attrs || {}; this.children = []; this.parentElement = null;
    this.nodeType = 1; this.innerText = text || ''; this.style = Object.assign({display: 'block', visibility: 'visible', opacity: '1'}, style || {});
    this.rect = rect || {left: 10, top: 10, width: 50, height: 20}; this.id = this.attrs.id || '';
  }
  add(child) { child.parentElement = this; this.children.push(child); return child; }
  get previousElementSibling() { const s = this.parentElement ? this.parentElement.children : []; return s[s.indexOf(this) - 1] || null; }
  getAttribute(k) { return k in this.attrs ? String(this.attrs[k]) : null; }
  hasAttribute(k) { return k in this.attrs; }
  matches(sel) { return sel.split(',').some(one => { const k = one.trim().slice(1, -1); return k in this.attrs; }); }
  closest(sel) { for (let n = this; n; n = n.parentElement) { if (n.matches(sel)) { return n; } } return null; }
  contains(o) { for (let n = o; n; n = n.parentElement) { if (n === this) { return true; } } return false; }
  querySelectorAll(sel) { const out = []; const walk = n => n.children.forEach(c => { if (c.matches(sel)) { out.push(c); } walk(c); }); walk(this); return out; }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  getClientRects() { for (let n = this; n; n = n.parentElement) { if (n.style.display === 'none') { return []; } } return [this.rect]; }
  getBoundingClientRect() { return {left: this.rect.left, top: this.rect.top, width: this.rect.width, height: this.rect.height}; }
}
const body = new Node('body');
const root = body.add(new Node('div', {id: 'k', 'data-agnes-query': 'q', 'data-agnes-source': 'component', 'data-agnes-result': 'r1'}));
root.add(new Node('div', {'data-agnes-column': 'value', 'data-agnes-format': 'number'}, '120'));
const faded = body.add(new Node('div', {}, '', {opacity: '0'}));
faded.add(new Node('span', {'data-agnes-query': 'q', 'data-agnes-column': 'value'}, '999'));
body.add(new Node('span', {'data-agnes-query': 'q', 'data-agnes-column': 'value'}, '777', {}, {left: 10, top: 5000, width: 50, height: 20}));
const still = body.add(new Node('div', {'data-agnes-dataset': 'plan', 'data-agnes-source': 'static'}));
still.add(new Node('b', {'data-agnes-column': 'target'}, '50'));
global.document = {querySelectorAll: s => body.querySelectorAll(s), querySelector: s => body.querySelector(s)};
global.window = {scrollX: 0, scrollY: 0, innerWidth: 1280, innerHeight: 800};
global.getComputedStyle = n => n.style;
global.CSS = {escape: v => v};
const out = TRACE({max_elements: 10, clip: null, selector: null});
console.log(JSON.stringify(out));
"""


def test_hidden_ancestors_and_cells_outside_the_screenshot_are_never_traced():
    import json
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed to run the trace script")
    script = _DOM_HARNESS.replace("__TRACE__", driver.TRACE_DOM_JS.replace("function (o)", "(function (o)", 1) + ")")
    run = subprocess.run([node, "-"], input=script, capture_output=True, text=True, timeout=20, check=False)
    assert run.returncode == 0, run.stderr
    out = json.loads(run.stdout.strip().splitlines()[-1])
    assert [(e["query"], e["text"], e["source"], e["result"]) for e in out["elements"]] == [
        ("q", "120", "component", "r1"),
        ("plan", "50", "static", None),
    ]
    assert out["hidden"] == 2 and out["elements"][0]["selector"] == "#k > div:nth-of-type(1)"
