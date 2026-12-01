from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace

import httpx
import jwt
import pytest
import sqlalchemy as sa
import yaml
from starlette.websockets import WebSocketDisconnect

SLUG = "sales"
OTHER = "hr"
BASE = "apps.example.com"
HOST = f"{SLUG}.{BASE}"
COOKIE = "__Host-agnes_app_shot"
FORGED = "as." + "A" * 43


class _Body(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b"<html>sales</html>"

    async def aclose(self) -> None:
        pass


def _app(slug: str) -> str:
    from src.repositories import data_apps_repo

    repo = data_apps_repo()
    app_id = repo.create(slug=slug, name=slug.title(), owner_user_id="analyst1")
    repo.set_state(app_id, "running")
    repo.record_deploy(app_id, "abc123")
    repo.update(app_id, service_token_id="tok-" + slug)
    return app_id


def _deploy(app_id: str) -> str:
    from src.repositories import data_app_deployments_repo

    deployments = data_app_deployments_repo()
    started = deployments.begin(
        app_id=app_id,
        sha="abc123",
        mode="prod",
        ref="main",
        trigger="manual",
        triggered_by="",
        rollback_of=None,
        keep=20,
    )
    deployments.finish(started["id"], state="succeeded", sha="abc123")
    return str(started["id"])


@pytest.fixture
def world(state_backend, seeded_app_both, monkeypatch, tmp_path):
    import app.api.data_apps_proxy as proxy_api
    from app import instance_config
    from app.coordination.factory import reset_coordination_for_tests

    (tmp_path / "state" / "instance.yaml").write_text(
        yaml.dump({"data_apps": {"enabled": True, "subdomain_base": BASE}})
    )
    instance_config._instance_config = None
    reset_coordination_for_tests()
    upstream: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        upstream.append(request)
        headers = [
            ("content-type", "text/html"),
            ("set-cookie", f"{COOKIE}=forged; Path=/; Secure; HttpOnly"),
            ("set-cookie", "theme=dark; Path=/"),
        ]
        return httpx.Response(200, headers=headers, stream=_Body())

    monkeypatch.setattr(
        proxy_api, "_upstream_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    app_id = _app(SLUG)
    world = SimpleNamespace(
        client=seeded_app_both["client"],
        app_id=app_id,
        upstream=upstream,
        backend=state_backend,
        session=seeded_app_both["analyst_token"],
    )
    yield world
    instance_config._instance_config = None
    reset_coordination_for_tests()


@pytest.fixture
def shot(world):
    from app.render import app_screenshot_grants
    from src.repositories import data_app_screenshots_repo, data_apps_repo

    if world.backend != "pg":
        pytest.skip("app screenshots are Postgres-only (A3 ratchet)")
    deployment_id = _deploy(world.app_id)
    repo = data_app_screenshots_repo()
    repo.enqueue(world.app_id, deployment_id, "deployed", deployed_sha="abc123", deadline_s=900)
    row = repo.claim(lease_s=300, max_attempts=3)
    grant = app_screenshot_grants.mint_app_screenshot(
        row=data_apps_repo().get(world.app_id), deployment_id=deployment_id, lease_token=row["lease_token"], ttl_s=300
    )
    return SimpleNamespace(grant=grant, deployment_id=deployment_id, lease=row["lease_token"], repo=repo)


def _get(world, token: str, path: str = "/", host: str = HOST) -> httpx.Response:
    return world.client.get(path, headers={"host": host, "cookie": f"{COOKIE}={token}", "accept": "text/html"})


def _switch(monkeypatch, on: bool) -> None:
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: on if name == "data_app_screenshots" else real(name))


def _access_rows() -> int:
    from src.repositories import data_app_screenshots_repo

    with data_app_screenshots_repo().engine.connect() as conn:
        return int(conn.execute(sa.text("SELECT count(*) FROM audit_log WHERE action = 'data_app.access'")).scalar())


def test_a_grant_opens_its_app_as_a_neutral_viewer_and_leaves_no_trace_of_a_person(world, shot):
    from src.repositories import data_apps_repo

    assert shot.grant.cookie["name"] == COOKIE and shot.grant.url == f"https://{HOST}/"

    response = _get(world, shot.grant.token)

    assert response.status_code == 200, response.text
    sent = world.upstream[-1]
    assert "cookie" not in sent.headers and "x-agnes-viewer-token" not in sent.headers
    claims = jwt.decode(sent.headers["x-agnes-viewer"], options={"verify_signature": False})
    assert claims["sub"] == "agnes:screenshot" and claims["email"] == "" and claims["groups"] == []
    assert claims["via"] == "screenshot"
    cookies = response.headers.get_list("set-cookie")
    assert any(c.startswith("theme=") for c in cookies)
    assert not any(c.lower().startswith(COOKIE.lower()) for c in cookies)
    assert data_apps_repo().get(world.app_id)["last_request_at"] is None
    assert _access_rows() == 0


def test_a_grant_is_bound_to_its_app_host_and_the_app_proxy(world, shot):
    from src.repositories import data_apps_repo

    _app(OTHER)
    token = shot.grant.token

    assert _get(world, token, host=f"{OTHER}.{BASE}").status_code == 403
    assert _get(world, token, path=f"/apps/{SLUG}/", host="testserver").status_code == 403
    assert _get(world, token, path="/api/data-apps", host="testserver").status_code == 401
    assert _get(world, FORGED).status_code == 403
    with (
        pytest.raises(WebSocketDisconnect) as closed,
        world.client.websocket_connect("/ws", headers={"host": f"{OTHER}.{BASE}", "cookie": f"{COOKIE}={token}"}),
    ):
        pass
    assert closed.value.code == 4403
    assert world.upstream == []
    assert data_apps_repo().get(world.app_id)["last_request_at"] is None


def test_a_grant_stops_working_when_the_job_ends_the_switch_turns_off_or_a_new_deployment_lands(
    world, shot, monkeypatch
):
    from app.render import app_screenshot_grants

    token = shot.grant.token
    assert _get(world, token).status_code == 200

    _switch(monkeypatch, False)
    assert _get(world, token).status_code == 403
    with pytest.raises(app_screenshot_grants.AppShotRefused):
        app_screenshot_grants.mint_app_screenshot(
            row={"id": world.app_id, "slug": SLUG}, deployment_id=shot.deployment_id, lease_token=shot.lease, ttl_s=60
        )
    _switch(monkeypatch, True)
    assert _get(world, token).status_code == 200

    newer = _deploy(world.app_id)
    assert _get(world, token).status_code == 403
    assert shot.repo.enqueue(world.app_id, newer, "deployed", deployed_sha="abc123", deadline_s=900)
    assert not shot.repo.lease_holds(world.app_id, shot.deployment_id, shot.lease)

    app_screenshot_grants.revoke_app_screenshot(token)
    assert _get(world, token).status_code == 403


def test_a_grant_never_wakes_resumes_or_restarts_an_app(world, shot, monkeypatch):
    import app.api.data_apps_proxy as proxy_api
    from src.repositories import data_apps_repo

    repo = data_apps_repo()
    for state in ("sleeping", "deploying", "stopped", "error"):
        repo.set_state(world.app_id, state)
        response = _get(world, shot.grant.token)
        assert (response.status_code, response.json()["detail"]) == (503, "app_not_running"), state
        assert repo.get(world.app_id)["state"] == state

    def refused(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    monkeypatch.setattr(
        proxy_api, "_upstream_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(refused))
    )
    repo.set_state(world.app_id, "running")
    assert _get(world, shot.grant.token).status_code == 503
    after = repo.get(world.app_id)
    assert after["state"] == "running" and after["last_request_at"] is None


def test_on_duckdb_a_grant_cookie_is_refused_cleanly(world):
    if world.backend != "duckdb":
        pytest.skip("the DuckDB backend path")

    assert _get(world, FORGED).status_code == 403
    assert world.upstream == []


def _signal_registration(monkeypatch) -> threading.Event:
    from app.render import app_screenshot_grants

    real_watch = app_screenshot_grants.watch_ws
    registered = threading.Event()

    def watch(token, on_revoke):
        unwatch = real_watch(token, on_revoke)
        registered.set()
        return unwatch

    monkeypatch.setattr(app_screenshot_grants, "watch_ws", watch)
    return registered


def test_an_open_screenshot_websocket_closes_on_revoke_and_when_the_grant_stops_holding(monkeypatch):
    from app.api.data_apps_proxy import _screenshot_ws_guard
    from app.render import app_screenshot_grants

    registered = _signal_registration(monkeypatch)

    async def revoked() -> str:
        guard = asyncio.ensure_future(_screenshot_ws_guard("as.revoked-token", lambda: True, 30))
        assert await asyncio.to_thread(registered.wait, 5)
        threading.Thread(target=app_screenshot_grants.revoke_app_screenshot, args=("as.revoked-token",)).start()
        return await asyncio.wait_for(guard, timeout=5)

    checks = iter([True, False])

    async def lapsed() -> str:
        return await asyncio.wait_for(_screenshot_ws_guard("as.lapsed-token", lambda: next(checks), 0.01), timeout=5)

    assert asyncio.run(revoked()) == "screenshot_revoked"
    assert asyncio.run(lapsed()) == "screenshot_ended"
    assert app_screenshot_grants._ws_listeners == {}


class _Silent(httpx.AsyncBaseTransport):
    def __init__(self, port: int) -> None:
        self._port = port
        self._inner = httpx.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        request.url = request.url.copy_with(scheme="http", host="127.0.0.1", port=self._port)
        return await self._inner.handle_async_request(request)


def test_a_grant_request_to_an_app_that_accepts_but_never_answers_gets_503_within_the_bound(world, shot, monkeypatch):
    import socket
    from concurrent.futures import ThreadPoolExecutor

    import app.api.data_apps_proxy as proxy_api
    from src.repositories import data_apps_repo

    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(8)
    port = listener.getsockname()[1]
    monkeypatch.setattr(proxy_api, "_upstream_client", lambda: httpx.AsyncClient(transport=_Silent(port)))
    monkeypatch.setattr(proxy_api, "_screenshot_timeout", lambda: httpx.Timeout(connect=1, read=0.5, write=1, pool=1))
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        response = pool.submit(_get, world, shot.grant.token).result(timeout=10)
    finally:
        listener.close()
        pool.shutdown(wait=False, cancel_futures=True)

    assert (response.status_code, response.json()["detail"]) == (503, "app_not_running")
    after = data_apps_repo().get(world.app_id)
    assert after["state"] == "running" and after["last_request_at"] is None


def test_a_grant_refuses_methods_that_change_data_and_allows_the_ones_a_first_screen_uses(world, shot):
    headers = {"host": HOST, "cookie": f"{COOKIE}={shot.grant.token}", "accept": "text/html"}

    for method in ("PUT", "PATCH", "DELETE"):
        response = world.client.request(method, "/", headers=headers)
        assert response.status_code == 405, method
    assert world.upstream == []

    for method in ("GET", "HEAD", "POST"):
        assert world.client.request(method, "/_dash-update-component", headers=headers).status_code == 200, method
    assert len(world.upstream) == 3
    assert not {r.method for r in world.upstream} & {"PUT", "PATCH", "DELETE"}


def test_a_cookie_the_app_set_itself_under_the_grant_name_does_not_lock_visitors_out(world):
    from app.render import app_screenshot_grants

    assert not app_screenshot_grants.is_app_shot_token("app-chosen-value")
    response = world.client.get(
        "/",
        headers={
            "host": HOST,
            "cookie": f"{COOKIE}=app-chosen-value; access_token={world.session}",
            "accept": "text/html",
        },
    )

    assert response.status_code == 200, response.text
    claims = jwt.decode(world.upstream[-1].headers["x-agnes-viewer"], options={"verify_signature": False})
    assert claims["sub"] != "agnes:screenshot"


def test_a_well_formed_grant_that_is_not_valid_is_refused_even_with_a_session(world, shot):
    from app.render import app_screenshot_grants

    app_screenshot_grants.revoke_app_screenshot(shot.grant.token)
    for token in (FORGED, shot.grant.token):
        response = world.client.get(
            "/", headers={"host": HOST, "cookie": f"{COOKIE}={token}; access_token={world.session}"}
        )
        assert response.status_code == 403
    assert world.upstream == []


def test_a_grant_request_that_also_carries_a_session_is_not_recorded_as_the_person_opening_the_app(world, shot):
    response = world.client.get(
        "/",
        headers={
            "host": HOST,
            "cookie": f"{COOKIE}={shot.grant.token}; access_token={world.session}",
            "accept": "text/html",
        },
    )

    assert response.status_code == 200, response.text
    assert _access_rows() == 0


def _on_loop() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def test_screenshot_websocket_listeners_are_kept_off_the_event_loop_and_never_leak(monkeypatch):
    from app.api.data_apps_proxy import _screenshot_ws_guard
    from app.render import app_screenshot_grants

    real_watch = app_screenshot_grants.watch_ws
    calls: list[tuple[str, bool]] = []

    def watch(token, on_revoke):
        calls.append(("watch", _on_loop()))
        unwatch = real_watch(token, on_revoke)

        def tracked_unwatch() -> None:
            calls.append(("unwatch", _on_loop()))
            unwatch()

        return tracked_unwatch

    monkeypatch.setattr(app_screenshot_grants, "watch_ws", watch)
    revoked_early = threading.Event()

    async def revoked_before_it_was_watched() -> str:
        revoked_early.set()
        return await asyncio.wait_for(
            _screenshot_ws_guard("as.early-token", lambda: not revoked_early.is_set(), 30), timeout=5
        )

    async def cancelled_while_registering() -> None:
        guard = asyncio.ensure_future(_screenshot_ws_guard("as.cancelled-token", lambda: True, 30))
        await asyncio.sleep(0)
        guard.cancel()
        with pytest.raises(asyncio.CancelledError):
            await guard

    assert asyncio.run(revoked_before_it_was_watched()) == "screenshot_ended"
    asyncio.run(cancelled_while_registering())

    assert app_screenshot_grants._ws_listeners == {}
    assert calls and all(on_loop is False for _, on_loop in calls)
    assert [name for name, _ in calls].count("watch") == [name for name, _ in calls].count("unwatch")


def test_a_screenshot_request_reads_its_timeout_off_the_event_loop(world, shot, monkeypatch):
    import app.api.data_apps_proxy as proxy_api

    real_timeout = proxy_api._screenshot_timeout
    seen: list[bool] = []

    def timeout() -> httpx.Timeout:
        seen.append(_on_loop())
        return real_timeout()

    monkeypatch.setattr(proxy_api, "_screenshot_timeout", timeout)

    assert _get(world, shot.grant.token).status_code == 200
    assert seen == [False]


class _QuietUpstream:
    subprotocol = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc) -> bool:
        return False

    def __aiter__(self):
        return self

    async def __anext__(self):
        await asyncio.Event().wait()

    async def send(self, message) -> None:
        pass

    async def close(self) -> None:
        pass


class _QuietClient:
    def __init__(self) -> None:
        self.url = SimpleNamespace(query="")
        self.scope: dict = {}

    async def accept(self, subprotocol=None) -> None:
        pass

    async def receive(self) -> dict:
        await asyncio.Event().wait()
        return {"type": "websocket.disconnect"}

    async def close(self, code: int = 1000, reason: str = "") -> None:
        pass


def test_cancelling_a_screenshot_websocket_while_its_listener_registers_ends_cleanly(monkeypatch):
    import inspect

    import websockets

    from app.api.data_apps_proxy import _bridge_ws, _screenshot_ws_guard
    from app.render import app_screenshot_grants

    real_watch = app_screenshot_grants.watch_ws
    registering = threading.Event()
    release = threading.Event()

    def slow_watch(token, on_revoke):
        registering.set()
        release.wait(5)
        return real_watch(token, on_revoke)

    monkeypatch.setattr(app_screenshot_grants, "watch_ws", slow_watch)
    monkeypatch.setattr(websockets, "connect", lambda *args, **kwargs: _QuietUpstream())
    guard = _screenshot_ws_guard("as.bridge-token", lambda: True, 30)

    async def cancel_while_registering() -> None:
        bridge = asyncio.ensure_future(_bridge_ws(_QuietClient(), SLUG, "", {}, guard=guard))

        assert await asyncio.to_thread(registering.wait, 5)
        bridge.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(bridge, timeout=5)

    asyncio.run(cancel_while_registering())

    assert inspect.getcoroutinestate(guard) == inspect.CORO_CLOSED
    assert app_screenshot_grants._ws_listeners == {}


def test_cancelling_a_screenshot_websocket_leaves_no_pump_running(monkeypatch):
    import websockets

    from app.api.data_apps_proxy import _bridge_ws, _screenshot_ws_guard
    from app.render import app_screenshot_grants

    monkeypatch.setattr(websockets, "connect", lambda *args, **kwargs: _QuietUpstream())
    registered = _signal_registration(monkeypatch)

    async def cancel_while_pumping() -> list[asyncio.Task]:
        guard = _screenshot_ws_guard("as.pump-token", lambda: True, 30)
        bridge = asyncio.ensure_future(_bridge_ws(_QuietClient(), SLUG, "", {}, guard=guard))
        assert await asyncio.to_thread(registered.wait, 5)
        bridge.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(bridge, timeout=5)
        return [task for task in asyncio.all_tasks() if task is not asyncio.current_task() and not task.done()]

    assert asyncio.run(cancel_while_pumping()) == []
    assert app_screenshot_grants._ws_listeners == {}
