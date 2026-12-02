from __future__ import annotations

import asyncio
import base64
import json

import pytest

from services.apps_runner import preview_api

PNG = base64.b64encode(b"\x89PNG fake").decode()


class _Container:
    def __init__(self, name: str, client: _Client, labels: dict) -> None:
        self.name = name
        self.client = client
        self.labels = labels
        self.id = name

    def start(self) -> None:
        self.client.started.append(self.name)

    def remove(self, force: bool = False) -> None:
        self.client.removed.append(self.name)

    def exec_run(self, command, stdout=True, stderr=False, demux=True):
        self.client.execs.append(command)
        result = self.client.results.pop(0)
        return result.get("exit", 0), (json.dumps(result["body"]).encode(), None)


class _Network:
    def __init__(self, name: str, client: _Client) -> None:
        self.name = name
        self.client = client
        self.attrs = {"Labels": {}}

    def connect(self, container, aliases=None) -> None:
        pass

    def remove(self) -> None:
        self.client.removed.append(self.name)


class _Client:
    def __init__(self, results: list[dict]) -> None:
        self.results = results
        self.created: list[dict] = []
        self.started: list[str] = []
        self.removed: list[str] = []
        self.execs: list[list[str]] = []
        self.leftovers: list[_Container] = []
        outer = self

        class _Containers:
            def get(self, name):
                image = type("Image", (), {"id": "sha256:agnes"})()
                return type("Self", (), {"image": image})()

            def create(self, image, **kwargs):
                outer.created.append(kwargs)
                return _Container(kwargs["name"], outer, kwargs.get("labels") or {})

            def list(self, **kwargs):
                return list(outer.leftovers)

        class _Networks:
            def create(self, name, **kwargs):
                outer.created.append({"network": name, **kwargs})
                return _Network(name, outer)

            def list(self, **kwargs):
                return []

        self.containers = _Containers()
        self.networks = _Networks()


def _ok() -> dict:
    return {"body": {"ok": True, "results": [{"ready": True, "http_status": 200, "png_b64": PNG}]}}


def _payload(**extra) -> dict:
    return {
        "url": "https://hub.example.com/p/s/v/1/embed?g=pv.x",
        "allow_hosts": ["hub.example.com"],
        "allow_ports": [443],
        "block_private": False,
        "timeout_s": 45,
        "recycle_after_renders": 200,
        "recycle_after_minutes": 60,
        "limits": {"memory_mb": 768, "cpus": 0.5, "pids": 256, "tmp_mb": 128},
        **extra,
    }


@pytest.fixture
def runner(monkeypatch):
    from services.apps_runner import api

    def make(results: list[dict]) -> _Client:
        client = _Client(results)
        monkeypatch.setattr(api, "_check_token", lambda token: None)
        monkeypatch.setattr(api, "_docker", lambda: client)
        return client

    preview_api._session = None
    preview_api._used.clear()
    yield make
    preview_api._session = None
    preview_api._used.clear()


def _browsers(client: _Client) -> list[dict]:
    return [c for c in client.created if c.get("entrypoint") == ["sleep", "infinity"]]


def test_one_long_lived_locked_down_container_takes_shot_after_shot(runner):
    client = runner([_ok(), _ok()])

    first = preview_api.preview_shot(_payload(), x_runner_token="t")
    second = preview_api.preview_shot(_payload(), x_runner_token="t")

    assert first["ok"] and second["ok"] and first["generation"] == second["generation"]
    (browser,) = _browsers(client)
    assert browser["init"] is True and browser["read_only"] is True and browser["cap_drop"] == ["ALL"]
    assert (browser["mem_limit"], browser["pids_limit"]) == ("768m", 256)
    network = next(c for c in client.created if "network" in c and "internal" in c)
    assert network["internal"] is True
    assert len(client.execs) == 2 and all(cmd[:3] == ["timeout", "-s", "KILL"] for cmd in client.execs)
    assert client.removed == []


@pytest.mark.parametrize(
    "bad",
    [
        {"exit": 137, "body": {}},
        {"body": {"ok": False, "error": "browser_failed"}},
        {"body": {"ok": True, "results": [{"ready": True, "http_status": 401, "png_b64": PNG}]}},
    ],
)
def test_any_problem_throws_the_container_away_and_the_next_shot_gets_a_new_one(runner, bad):
    client = runner([bad, _ok()])

    failed = preview_api.preview_shot(_payload(), x_runner_token="t")
    after = preview_api.preview_shot(_payload(), x_runner_token="t")

    assert failed["recycled"] and client.removed
    assert after["ok"] and after["generation"] == failed["generation"] + 1
    assert len(_browsers(client)) == 2


def test_the_container_is_renewed_after_its_render_budget(runner):
    client = runner([_ok(), _ok()])

    preview_api.preview_shot(_payload(recycle_after_renders=1), x_runner_token="t")
    renewed = preview_api.preview_shot(_payload(recycle_after_renders=1), x_runner_token="t")

    assert renewed["recycled"] == ["renders"] and len(_browsers(client)) == 2


def test_reconcile_skips_while_a_shot_runs_and_keeps_the_current_container(runner):
    client = runner([_ok()])
    preview_api.preview_shot(_payload(), x_runner_token="t")

    assert preview_api._shot_lock.acquire(blocking=False)
    try:
        assert preview_api._reconcile_once(client) is None
    finally:
        preview_api._shot_lock.release()
    assert preview_api._reconcile_once(client) == 0
    assert preview_api._session is not None and client.removed == []


def test_a_sidecar_that_never_took_a_screenshot_never_reconciles_and_the_first_shot_clears_leftovers(
    runner, monkeypatch
):
    import asyncio

    from services.apps_runner import api

    client = runner([_ok()])
    client.leftovers = [_Container("agnes-preview-old", client, {preview_api.PREVIEW_LABEL: "1"})]
    docker_calls: list[int] = []
    monkeypatch.setattr(api, "_docker", lambda: docker_calls.append(1) or client)

    async def stop(_seconds):
        raise asyncio.CancelledError

    monkeypatch.setattr(preview_api.asyncio, "sleep", stop)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(preview_api.reconcile_loop())
    assert docker_calls == [] and client.removed == []

    preview_api.preview_shot(_payload(), x_runner_token="t")

    assert client.removed == ["agnes-preview-old"] and preview_api._used.is_set()


APP_HOST = "s.apps.example.com"
TOKEN = "as.secret-grant-value-0123456789"


def _app_payload(**extra) -> dict:
    from services.apps_runner.preview_cookies import cookie_spec

    base = {
        "url": f"https://{APP_HOST}/",
        "allow_hosts": [APP_HOST],
        "cookies": [cookie_spec(TOKEN, APP_HOST)],
        "ready_marker": True,
    }
    return _payload(**{**base, **extra})


def test_the_runner_takes_only_the_reserved_host_only_grant_cookie_for_the_target_host(runner):
    from fastapi import HTTPException

    from services.apps_runner.preview_cookies import cookie_spec

    good = cookie_spec(TOKEN, APP_HOST)
    refused = [
        "not-a-list",
        [good, good],
        [{**good, "name": "session"}],
        [{**good, "extra": "x"}],
        [{k: v for k, v in good.items() if k != "same_site"}],
        [{**good, "domain": "other.apps.example.com"}],
        [{**good, "domain": ".apps.example.com"}],
        [{**good, "path": "/admin"}],
        [{**good, "secure": False}],
        [{**good, "http_only": "yes"}],
        [{**good, "same_site": "Lax"}],
        [{**good, "value": "short"}],
        [{**good, "value": TOKEN + ";Domain=example.com"}],
        [{**good, "value": "a" * 300}],
    ]
    client = runner([_ok()])
    for cookies in refused:
        with pytest.raises(HTTPException) as caught:
            preview_api.preview_shot(_app_payload(cookies=cookies), x_runner_token="t")
        assert caught.value.detail == "bad_preview_cookies", cookies
    with pytest.raises(HTTPException) as caught:
        preview_api.preview_shot(_app_payload(url=f"http://{APP_HOST}/"), x_runner_token="t")
    assert caught.value.detail == "bad_preview_cookies"
    with pytest.raises(HTTPException) as caught:
        preview_api.preview_shot(_app_payload(ready_marker="yes"), x_runner_token="t")
    assert caught.value.detail == "bad_preview_marker"
    assert client.execs == []

    result = preview_api.preview_shot(_app_payload(), x_runner_token="t")

    assert result["accepted"] == {"cookies": 1, "ready_marker": True}
    spec = json.loads(base64.urlsafe_b64decode(client.execs[0][-1]))
    assert spec["cookies"] == [good] and spec["ready_marker"] is True
    assert TOKEN not in json.dumps(result)


class _Ctx:
    def __init__(self, page) -> None:
        self.page = page
        self.cookies: list[dict] = []

    async def add_init_script(self, script) -> None:
        pass

    async def add_cookies(self, cookies) -> None:
        self.cookies.extend(cookies)

    async def new_page(self):
        return self.page

    async def close(self) -> None:
        pass


class _Browser:
    def __init__(self, page) -> None:
        self.context = _Ctx(page)

    async def new_context(self, **kwargs):
        return self.context


class _Page:
    def __init__(self, marker: list, responses: list | None = None) -> None:
        self.marker = list(marker)
        self.responses = list(responses or [])
        self.handlers: dict = {}
        self.steps: list[str] = []
        self.marker_timeouts: list[int] = []
        self.idle_timeouts: list[int] = []
        self.url = f"https://{APP_HOST}/?t={TOKEN}"

    def on(self, name, handler) -> None:
        self.handlers[name] = handler

    async def goto(self, url, wait_until, timeout):
        from types import SimpleNamespace

        self.handlers["console"](SimpleNamespace(type="error", text=f"saw {TOKEN}"))
        self.handlers["pageerror"](f"failed with {TOKEN}")
        self.handlers["response"](SimpleNamespace(status=404, url=f"https://{APP_HOST}/x?{TOKEN}"))
        for status, url in self.responses:
            self.handlers["response"](SimpleNamespace(status=status, url=url))
        return SimpleNamespace(status=200)

    async def wait_for_function(self, script, timeout, polling) -> None:
        self.steps.append("marker")
        self.marker_timeouts.append(timeout)
        outcome = self.marker.pop(0)
        if outcome == "navigated":
            raise RuntimeError("Execution context was destroyed")
        if outcome == "absent":
            raise TimeoutError("waiting for function")

    async def wait_for_load_state(self, state, timeout) -> None:
        self.steps.append(state)
        self.idle_timeouts.append(timeout)

    async def wait_for_timeout(self, ms) -> None:
        pass

    async def evaluate(self, script) -> dict | None:
        from services.render import render_driver

        if script == render_driver.SETTLED_JS:
            return None
        return {"horizontal_overflow": False, "text_chars": 10, "document_height": 768}

    async def screenshot(self, **kwargs) -> bytes:
        return b"png"


def _shoot(page, deadline_s: float = 60, **spec_extra) -> tuple[dict, _Browser]:
    import time

    from services.apps_runner.preview_cookies import cookie_spec
    from services.render import render_driver

    browser = _Browser(page)
    target = {"label": "desktop", "width": 1024, "height": 768, "url": f"https://{APP_HOST}/"}
    spec = {"cookies": [cookie_spec(TOKEN, APP_HOST)], "wait_ms": 15000, **spec_extra}
    result = asyncio.run(render_driver.render_one(browser, target, spec, time.monotonic() + deadline_s))
    return result, browser


def test_the_grant_cookie_reaches_the_browser_context_and_never_the_diagnostics():
    result, browser = _shoot(_Page([]))

    assert browser.context.cookies == [
        {
            "name": "__Host-agnes_app_shot",
            "value": TOKEN,
            "url": f"https://{APP_HOST}/",
            "httpOnly": True,
            "secure": True,
            "sameSite": "Strict",
        }
    ]
    assert result["console_errors"] and result["page_errors"] and result["failed_requests"]
    assert TOKEN not in json.dumps(result)


def test_the_ready_marker_replaces_the_network_wait_and_its_absence_falls_back_to_it():
    seen_after_navigation, _ = _shoot(_Page(["navigated", "seen"]), ready_marker=True)
    page = _Page(["absent"])
    absent, _ = _shoot(page, ready_marker=True)

    assert seen_after_navigation["ready_marker"] == "seen"
    assert absent["ready_marker"] == "absent" and page.steps == ["marker", "networkidle"]
    assert absent["png_b64"]


def test_at_the_shortest_preview_timeout_the_ready_marker_is_still_polled():
    page = _Page(["seen"])

    result, _ = _shoot(page, deadline_s=5, ready_marker=True)

    assert result["ready_marker"] == "seen"
    assert page.steps == ["marker"] and 2000 < page.marker_timeouts[0] <= 3500


def test_a_server_error_from_the_app_is_reported_even_after_the_kept_diagnostics_are_full():
    noise = [(404, f"https://{APP_HOST}/asset{n}.png") for n in range(60)]
    late = _Page([], responses=[*noise, (502, f"https://{APP_HOST}/api/data")])
    elsewhere = _Page([], responses=[(503, "https://cdn.example.net/lib.js")])

    result, _ = _shoot(late)
    other, _ = _shoot(elsewhere)

    assert len(result["failed_requests"]) == 50
    assert result["own_host_server_error"] is True
    assert other["own_host_server_error"] is False


def test_an_app_without_the_ready_marker_gets_until_the_deadline_for_its_requests_to_finish():
    app_page = _Page(["absent"])
    _shoot(app_page, deadline_s=40, ready_marker=True)
    artifact_page = _Page([])
    _shoot(artifact_page, deadline_s=40)

    assert app_page.steps == ["marker", "networkidle"]
    assert app_page.idle_timeouts[0] > 30000
    assert artifact_page.idle_timeouts == [3000]


def test_an_app_whose_network_never_goes_quiet_still_leaves_time_to_take_the_screenshot(monkeypatch):
    from services.apps_runner.preview_cookies import cookie_spec
    from services.render import render_driver

    clock = [1000.0]
    monkeypatch.setattr(render_driver, "_now", lambda: clock[0])

    class _Busy(_Page):
        def __init__(self) -> None:
            super().__init__(["absent"])
            self.shot_timeouts: list[int] = []

        async def wait_for_load_state(self, state, timeout) -> None:
            self.steps.append(state)
            self.idle_timeouts.append(timeout)
            clock[0] += timeout / 1000
            raise TimeoutError("network never went idle")

        async def wait_for_timeout(self, ms) -> None:
            clock[0] += ms / 1000

        async def screenshot(self, **kwargs) -> bytes:
            self.shot_timeouts.append(kwargs["timeout"])
            return b"png"

    page = _Busy()
    target = {"label": "desktop", "width": 1024, "height": 768, "url": f"https://{APP_HOST}/"}
    spec = {"cookies": [cookie_spec(TOKEN, APP_HOST)], "wait_ms": 15000, "ready_marker": True}
    result = asyncio.run(render_driver.render_one(_Browser(page), target, spec, clock[0] + 40))

    assert page.steps[-1] == "networkidle"
    assert result["png_b64"]
    assert page.shot_timeouts and page.shot_timeouts[0] >= 5000


def test_an_unmarked_app_close_to_its_deadline_still_gets_the_short_network_wait():
    page = _Page(["absent"])

    _shoot(page, deadline_s=8, ready_marker=True)

    assert page.steps == ["marker", "networkidle"]
    assert page.idle_timeouts[0] >= 3000
