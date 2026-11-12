"""Phase 0 — Slack transport abstraction unit tests."""

from __future__ import annotations

import asyncio
import logging
import threading

import pytest

import app.main as main_mod
from tests._slack_vault import slack_vault_fixture  # noqa: F401


def test_run_logged_swallows_and_logs_exception(caplog):
    """_run_logged must not propagate; it logs the failure so a scheduled
    task crash never tears down the event loop or surfaces as an unhandled
    task exception."""
    from services.slack_bot import events as ev

    caplog.set_level(logging.ERROR, logger="services.slack_bot.events")

    async def boom():
        raise RuntimeError("dispatch blew up")

    asyncio.run(ev._run_logged(boom()))

    assert any("scheduled Slack dispatch failed" in r.message for r in caplog.records), caplog.records


def test_run_logged_returns_normally_on_success():
    from services.slack_bot import events as ev

    seen: list[int] = []

    async def ok():
        seen.append(1)

    asyncio.run(ev._run_logged(ok()))
    assert seen == [1]


def test_run_logged_invokes_on_failure_notifier_on_exception():
    """Ack-then-fail recovery contract: since we ack Slack BEFORE processing,
    a dispatch failure triggers no Slack retry — _run_logged is the only
    recovery path. It must call the best-effort on_failure notifier with the
    raised exception, while still swallowing the error."""
    from services.slack_bot import events as ev

    notified: list[BaseException] = []

    async def boom():
        raise RuntimeError("dispatch blew up")

    async def notify(exc: BaseException) -> None:
        notified.append(exc)

    asyncio.run(ev._run_logged(boom(), on_failure=notify))

    assert len(notified) == 1
    assert isinstance(notified[0], RuntimeError)
    assert str(notified[0]) == "dispatch blew up"


def test_run_logged_does_not_call_on_failure_on_success():
    from services.slack_bot import events as ev

    notified: list[BaseException] = []

    async def ok():
        return None

    async def notify(exc: BaseException) -> None:
        notified.append(exc)

    asyncio.run(ev._run_logged(ok(), on_failure=notify))
    assert notified == []


def test_run_logged_swallows_a_failing_on_failure_notifier(caplog):
    """The recovery notifier is best-effort: if it ALSO raises, _run_logged
    must still not propagate and must log."""
    from services.slack_bot import events as ev

    caplog.set_level(logging.ERROR, logger="services.slack_bot.events")

    async def boom():
        raise RuntimeError("primary failure")

    async def notify(exc: BaseException) -> None:
        raise RuntimeError("notifier also failed")

    asyncio.run(ev._run_logged(boom(), on_failure=notify))  # must not raise

    assert any("best-effort Slack failure notice failed" in r.message for r in caplog.records), caplog.records


def test_schedule_keeps_strong_reference_until_done():
    """_schedule must retain a strong ref in the module-level set while the
    task runs, and discard it on completion (no GC-cancellation, no leak)."""
    from services.slack_bot import events as ev

    started = asyncio.Event()
    release = asyncio.Event()

    async def body():
        started.set()
        await release.wait()

    async def _run():
        task = ev._schedule(body())
        await started.wait()
        assert task in ev._BACKGROUND_TASKS  # strong ref held while running
        release.set()
        await task
        await asyncio.sleep(0)  # let the done-callback fire
        assert task not in ev._BACKGROUND_TASKS  # discarded on completion

    asyncio.run(_run())


def test_slack_config_default_transport_http():
    from app.chat.config import ChatConfig, SlackConfig

    cfg = ChatConfig()
    assert isinstance(cfg.slack, SlackConfig)
    assert cfg.slack.transport == "http"


@pytest.mark.parametrize(
    "raw_transport,expected",
    [
        ("http", "http"),
        ("socket", "socket"),
        ("SOCKET", "socket"),  # case-insensitive
        ("websocket", "http"),  # unknown -> http
        ("", "http"),  # empty -> http
    ],
)
def test_load_chat_config_parses_slack_transport(tmp_path, raw_transport, expected, caplog):
    from app.chat.config import load_chat_config

    yaml_path = tmp_path / "instance.yaml"
    yaml_path.write_text(f"chat:\n  enabled: true\n  slack:\n    transport: {raw_transport!r}\n")
    caplog.set_level(logging.WARNING, logger="app.chat.config")
    cfg = load_chat_config(yaml_path)
    assert cfg.slack.transport == expected
    if raw_transport.lower() not in ("http", "socket"):
        assert any("unknown slack transport" in r.message for r in caplog.records)


def test_load_chat_config_missing_slack_block_defaults_http(tmp_path):
    from app.chat.config import load_chat_config

    yaml_path = tmp_path / "instance.yaml"
    yaml_path.write_text("chat:\n  enabled: true\n")
    cfg = load_chat_config(yaml_path)
    assert cfg.slack.transport == "http"


@pytest.mark.parametrize("scalar", ["socket", "true", "123"])
def test_load_chat_config_scalar_slack_block_defaults_http(tmp_path, scalar):
    """A non-mapping `slack:` value (operator shorthand) must not crash startup;
    it falls back to the default transport."""
    from app.chat.config import load_chat_config

    yaml_path = tmp_path / "instance.yaml"
    yaml_path.write_text(f"chat:\n  enabled: true\n  slack: {scalar}\n")
    cfg = load_chat_config(yaml_path)
    assert cfg.slack.transport == "http"


def test_get_slack_transport_env_overrides_yaml(monkeypatch):
    import app.instance_config as ic

    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: "socket")
    monkeypatch.setenv("SLACK_TRANSPORT", "http")
    assert ic.get_slack_transport() == "http"  # env wins


def test_get_slack_transport_yaml_when_env_unset(monkeypatch):
    import app.instance_config as ic

    monkeypatch.delenv("SLACK_TRANSPORT", raising=False)
    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: "socket")
    assert ic.get_slack_transport() == "socket"


def test_get_slack_transport_default_http(monkeypatch):
    import app.instance_config as ic

    monkeypatch.delenv("SLACK_TRANSPORT", raising=False)
    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: default)
    assert ic.get_slack_transport() == "http"


def test_get_slack_transport_unknown_value_falls_back_http(monkeypatch):
    import app.instance_config as ic

    monkeypatch.setenv("SLACK_TRANSPORT", "carrier-pigeon")
    assert ic.get_slack_transport() == "http"


def _stub_socket_mode_response(monkeypatch):
    import sys
    import types

    response = types.ModuleType("slack_sdk.socket_mode.response")
    response.SocketModeResponse = lambda envelope_id, payload=None: types.SimpleNamespace(
        envelope_id=envelope_id, payload=payload
    )
    monkeypatch.setitem(sys.modules, "slack_sdk", types.ModuleType("slack_sdk"))
    monkeypatch.setitem(sys.modules, "slack_sdk.socket_mode", types.ModuleType("slack_sdk.socket_mode"))
    monkeypatch.setitem(sys.modules, "slack_sdk.socket_mode.response", response)


def test_socket_dispatcher_acks_envelope_before_scheduling(monkeypatch):
    """_on_request must call send_socket_mode_response(envelope_id) BEFORE
    it schedules the dispatch, and dispatch_event must receive the exact
    payload["event"] dict (byte-identical to the HTTP extraction)."""
    _stub_socket_mode_response(monkeypatch)
    from services.slack_bot.socket_mode_client import SocketModeDispatcher

    order: list[str] = []
    dispatched: list[dict] = []

    class FakeClient:
        async def send_socket_mode_response(self, resp):
            order.append(f"ack:{resp.envelope_id}")

    class FakeReq:
        def __init__(self):
            self.type = "events_api"
            self.envelope_id = "env-1"
            self.payload = {
                "type": "event_callback",
                "event": {"type": "app_mention", "channel": "C1", "ts": "1.1", "user": "U1", "text": "<@A> hi"},
            }

    async def fake_dispatch(app, event):
        order.append("dispatch")
        dispatched.append(event)

    import services.slack_bot.socket_mode_client as smc

    monkeypatch.setattr(smc, "dispatch_event", fake_dispatch)

    app = object()
    disp = SocketModeDispatcher(app=app, app_token="xapp-x", bot_token="xoxb-y")

    async def _run():
        req = FakeReq()
        await disp._on_request(FakeClient(), req)
        import asyncio

        # two yields: one to enqueue the _schedule task, one to run the _run_logged body
        await asyncio.sleep(0)
        await asyncio.sleep(0)

    import asyncio

    asyncio.run(_run())

    assert order[0] == "ack:env-1", order  # ack happens first
    assert "dispatch" in order
    assert order.index("ack:env-1") < order.index("dispatch")
    assert dispatched == [{"type": "app_mention", "channel": "C1", "ts": "1.1", "user": "U1", "text": "<@A> hi"}]


def test_socket_dispatcher_ignores_non_event_callback(monkeypatch):
    """A non-event_callback payload (e.g. a hello) is still acked but not
    dispatched (slash/interactivity routing is a later phase)."""
    _stub_socket_mode_response(monkeypatch)
    from services.slack_bot.socket_mode_client import SocketModeDispatcher

    acked: list[str] = []
    dispatched: list[dict] = []

    class FakeClient:
        async def send_socket_mode_response(self, resp):
            acked.append(resp.envelope_id)

    class FakeReq:
        type = "events_api"
        envelope_id = "env-2"
        payload = {"type": "hello"}

    async def fake_dispatch(app, event):
        dispatched.append(event)

    import asyncio
    import services.slack_bot.socket_mode_client as smc

    monkeypatch.setattr(smc, "dispatch_event", fake_dispatch)

    disp = SocketModeDispatcher(app=object(), app_token="xapp-x", bot_token="xoxb-y")
    asyncio.run(disp._on_request(FakeClient(), FakeReq()))
    assert acked == ["env-2"]
    assert dispatched == []


def test_socket_gate_ok_when_all_conditions_met(monkeypatch):
    from services.slack_bot import socket_mode_client as smc

    monkeypatch.setattr(smc, "_slack_sdk_importable", lambda: True)
    ok, reason = smc.socket_mode_preflight(
        workers=1,
        app_token="xapp-abc",
        bot_token="xoxb-def",
        backend="memory",
    )
    assert ok is True
    assert reason == ""


@pytest.mark.parametrize(
    "workers,app_tok,bot_tok,sdk,needle",
    [
        (2, "xapp-a", "xoxb-b", True, "UVICORN_WORKERS"),  # multi-worker, memory backend
        (1, "", "xoxb-b", True, "SLACK_APP_TOKEN"),  # missing app token
        (1, "xoxb-wrong", "xoxb-b", True, "xapp-"),  # app token wrong prefix
        (1, "xapp-a", "", True, "SLACK_BOT_TOKEN"),  # missing bot token
        (1, "xapp-a", "xapp-wrong", True, "xoxb-"),  # bot token wrong prefix
        (1, "xapp-a", "xoxb-b", False, "slack-socket"),  # sdk not importable
    ],
)
def test_socket_gate_fails_closed(monkeypatch, workers, app_tok, bot_tok, sdk, needle):
    """Needs backend="memory" to hold for the multi-worker case (wave-2F
    task 7): with coordination.backend="redis", workers>1 is now safe — see
    tests/test_chat_gate_lift.py's test_socket_preflight_redis_multi_worker_ok."""
    from services.slack_bot import socket_mode_client as smc

    monkeypatch.setattr(smc, "_slack_sdk_importable", lambda: sdk)
    ok, reason = smc.socket_mode_preflight(
        workers=workers,
        app_token=app_tok,
        bot_token=bot_tok,
        backend="memory",
    )
    assert ok is False
    assert needle in reason


def test_start_slack_socket_transport_happy(monkeypatch, slack_vault):
    """The dispatcher only comes up via the slack-socket-mode leader lease
    (app/coordination/leases.py). Under the default memory backend the
    lease is always immediately acquirable, and start() fires shortly after
    _start_slack_socket_transport returns — but not necessarily by the time
    it returns: lease_acquire now runs off-loop via asyncio.to_thread (#Important-2),
    so this only polls for start() rather than asserting it synchronously."""
    from types import SimpleNamespace
    from app.coordination.factory import reset_coordination_for_tests

    reset_coordination_for_tests()
    started: list[str] = []
    start_seen = threading.Event()

    class FakeDispatcher:
        def __init__(self, *, app, app_token, bot_token):
            self.app = app

        async def start(self):
            started.append("start")
            start_seen.set()

        async def stop(self):
            started.append("stop")

    monkeypatch.setattr(main_mod, "get_slack_transport", lambda: "socket")
    monkeypatch.setattr(main_mod, "SocketModeDispatcher", FakeDispatcher)
    monkeypatch.setattr(main_mod, "socket_mode_preflight", lambda **k: (True, ""))
    monkeypatch.setattr(main_mod, "socket_mode_runtime_preflight", lambda **k: (True, ""))
    slack_vault(SLACK_APP_TOKEN="xapp-a", SLACK_BOT_TOKEN="xoxb-b")
    monkeypatch.setenv("UVICORN_WORKERS", "1")

    app = SimpleNamespace(state=SimpleNamespace())

    import asyncio
    import contextlib

    async def _run():
        await main_mod._start_slack_socket_transport(app)
        assert await asyncio.to_thread(start_seen.wait, 2)
        assert started == ["start"]
        assert isinstance(app.state.slack_socket_dispatcher, FakeDispatcher)
        # Shutdown path: cancel the lease task like the lifespan teardown
        # does — must stop the dispatcher and not raise.
        task = app.state.slack_socket_lease_task
        assert task is not None
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        assert started == ["start", "stop"]
        assert app.state.slack_socket_dispatcher is None

    asyncio.run(_run())
    reset_coordination_for_tests()


def test_slack_secret_change_restarts_socket_mode_with_fresh_tokens(monkeypatch, slack_vault):
    import time
    from types import SimpleNamespace

    from app.coordination.factory import reset_coordination_for_tests
    from services.slack_bot.secrets import announce_slack_secrets_changed

    reset_coordination_for_tests()
    seen: list[tuple[str, str]] = []

    class FakeDispatcher:
        def __init__(self, *, app, app_token, bot_token):
            self.app_token = app_token

        async def start(self):
            seen.append(("start", self.app_token))

        async def stop(self):
            seen.append(("stop", self.app_token))

    monkeypatch.setattr(main_mod, "get_slack_transport", lambda: "socket")
    monkeypatch.setattr(main_mod, "SocketModeDispatcher", FakeDispatcher)
    monkeypatch.setattr(
        main_mod,
        "socket_mode_preflight",
        lambda *, app_token, bot_token, **_: (bool(app_token and bot_token), "token missing"),
    )
    monkeypatch.setattr(main_mod, "socket_mode_runtime_preflight", lambda **k: (True, ""))
    monkeypatch.setenv("UVICORN_WORKERS", "1")

    async def fake_resolve_bot_user_id(token=None):
        return f"U-{token}" if token else None

    monkeypatch.setattr("services.slack_bot.identity.resolve_bot_user_id", fake_resolve_bot_user_id)
    app = SimpleNamespace(state=SimpleNamespace(slack_bot_user_id=None))

    async def _until(predicate):
        deadline = time.monotonic() + 5
        while not predicate():
            assert time.monotonic() < deadline, seen
            await asyncio.sleep(0)

    async def _run():
        await main_mod._start_slack_socket_transport(app)
        main_mod._follow_slack_secret_changes(app)
        await _until(lambda: app.state.slack_socket_supervisor is not None)
        assert seen == []

        slack_vault(SLACK_APP_TOKEN="xapp-first", SLACK_BOT_TOKEN="xoxb-bot")
        announce_slack_secrets_changed()
        await _until(lambda: seen == [("start", "xapp-first")])
        await _until(lambda: app.state.slack_bot_user_id == "U-xoxb-bot")

        slack_vault(SLACK_APP_TOKEN="xapp-second", SLACK_BOT_TOKEN="xoxb-bot")
        announce_slack_secrets_changed()
        await _until(lambda: seen[1:] == [("stop", "xapp-first"), ("start", "xapp-second")])

        slack_vault()
        announce_slack_secrets_changed()
        await _until(lambda: seen[3:] == [("stop", "xapp-second")])
        await _until(lambda: app.state.slack_bot_user_id is None)

        await main_mod._close_slack_socket_transport(app)
        seen_at_close = list(seen)
        slack_vault(SLACK_APP_TOKEN="xapp-third", SLACK_BOT_TOKEN="xoxb-bot")
        announce_slack_secrets_changed()
        await asyncio.sleep(0)
        assert seen == seen_at_close
        assert app.state.slack_socket_lease_task is None
        assert app.state.slack_socket_supervisor is None

    try:
        asyncio.run(_run())
    finally:
        reset_coordination_for_tests()


@pytest.mark.parametrize("changed", ["SLACK_APP_TOKEN", "SLACK_BOT_TOKEN"])
@pytest.mark.parametrize("lookup_ok", [True, False])
@pytest.mark.parametrize("identity_source", ["reconciler", "startup"])
def test_slack_token_change_preserves_resolved_bot_identity(
    monkeypatch, slack_vault, caplog, lookup_ok, identity_source, changed
):
    import contextlib
    from types import SimpleNamespace

    import httpx

    from app.coordination.factory import reset_coordination_for_tests
    from services.slack_bot.identity import resolve_bot_user_id
    from services.slack_bot.secrets import announce_slack_secrets_changed

    reset_coordination_for_tests()
    published = []

    class IdentityState(SimpleNamespace):
        def __setattr__(self, name, value):
            if name == "slack_bot_user_id":
                published.append(value)
            super().__setattr__(name, value)

    app = SimpleNamespace(state=IdentityState(slack_bot_user_id=None))

    async def run():
        refresh_started = asyncio.Event()
        release_refresh = asyncio.Event()
        first_poll_done = asyncio.Event()
        calls = 0

        class ReconcilerWake(asyncio.Event):
            async def wait(self):
                first_poll_done.set()
                return await super().wait()

        async def respond(request):
            nonlocal calls
            assert str(request.url) == "https://slack.com/api/auth.test"
            assert request.headers["Authorization"] == "Bearer xoxb-bot"
            calls += 1
            if calls > 1:
                refresh_started.set()
                await release_refresh.wait()
            return httpx.Response(200, json={"ok": calls == 1 or lookup_ok, "user_id": "U_BOT"})

        async_client = httpx.AsyncClient
        monkeypatch.setattr(
            httpx, "AsyncClient", lambda **kw: async_client(transport=httpx.MockTransport(respond), **kw)
        )

        async def until(predicate):
            async with asyncio.timeout(5):
                while not predicate():
                    await asyncio.sleep(0)

        slack_vault(SLACK_APP_TOKEN="xapp-first", SLACK_BOT_TOKEN="xoxb-bot")
        initial_identity = None
        if identity_source == "startup":
            app.state.slack_bot_user_id = await resolve_bot_user_id("xoxb-bot")
            initial_identity = ("xoxb-bot", app.state.slack_bot_user_id)
        main_mod._follow_slack_secret_changes(app, initial_identity=initial_identity)
        app.state.slack_identity_wake = ReconcilerWake()
        try:
            if identity_source == "startup":
                published.clear()
                async with asyncio.timeout(5):
                    while not first_poll_done.is_set():
                        assert app.state.slack_bot_user_id == "U_BOT"
                        await asyncio.sleep(0)
                assert calls == 1
                assert published == []
            await until(lambda: app.state.slack_bot_user_id == "U_BOT")
            published.clear()
            slack_vault(SLACK_APP_TOKEN="xapp-second", SLACK_BOT_TOKEN="xoxb-bot")
            announce_slack_secrets_changed(changed)
            await asyncio.wait_for(refresh_started.wait(), 5)
            assert app.state.slack_bot_user_id == "U_BOT"
            before_lookup = [None, "U_BOT"] if changed == "SLACK_BOT_TOKEN" else []
            assert published == before_lookup
            release_refresh.set()
            if lookup_ok:
                await until(lambda: published == [*before_lookup, "U_BOT"])
            else:
                await until(lambda: any("could not be refreshed" in record.message for record in caplog.records))
                app.state.slack_identity_wake.set()
                await until(lambda: calls >= 3)
            assert app.state.slack_bot_user_id == "U_BOT"
            assert published == [*before_lookup, *(["U_BOT"] if lookup_ok else [])]
        finally:
            app.state.slack_secrets_unsubscribe()
            app.state.slack_identity_reconciler.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await app.state.slack_identity_reconciler

    try:
        asyncio.run(run())
    finally:
        reset_coordination_for_tests()


@pytest.mark.parametrize("trigger", ["notification", "poll"])
@pytest.mark.parametrize("lookup", ["failed", "obsolete", "restored"])
def test_slack_identity_replacement_never_retains_or_republishes_old_identity(
    monkeypatch, slack_vault, caplog, trigger, lookup
):
    import contextlib
    from types import SimpleNamespace

    import httpx

    from app.coordination.factory import reset_coordination_for_tests
    from services.slack_bot.secrets import announce_slack_secrets_changed

    reset_coordination_for_tests()
    published = []

    class IdentityState(SimpleNamespace):
        def __setattr__(self, name, value):
            if name == "slack_bot_user_id" and value is not None:
                published.append(value)
            super().__setattr__(name, value)

    app = SimpleNamespace(state=IdentityState(slack_bot_user_id=None))

    async def run():
        second_started = asyncio.Event()
        release_second = asyncio.Event()
        third_started = asyncio.Event()
        release_third = asyncio.Event()

        async def respond(request):
            assert str(request.url) == "https://slack.com/api/auth.test"
            credential = request.headers["Authorization"]
            if credential == "Bearer xoxb-first":
                return httpx.Response(200, json={"ok": True, "user_id": "U_FIRST"})
            if credential == "Bearer xoxb-second":
                second_started.set()
                await release_second.wait()
                return httpx.Response(200, json={"ok": lookup == "obsolete", "user_id": "U_SECOND"})
            assert credential == "Bearer xoxb-third"
            third_started.set()
            await release_third.wait()
            return httpx.Response(200, json={"ok": True, "user_id": "U_THIRD"})

        async_client = httpx.AsyncClient
        monkeypatch.setattr(
            httpx, "AsyncClient", lambda **kw: async_client(transport=httpx.MockTransport(respond), **kw)
        )

        async def until(predicate):
            async with asyncio.timeout(5):
                while not predicate():
                    await asyncio.sleep(0)

        slack_vault(SLACK_BOT_TOKEN="xoxb-first")
        main_mod._follow_slack_secret_changes(app)
        try:
            await until(lambda: app.state.slack_bot_user_id == "U_FIRST")
            slack_vault(SLACK_BOT_TOKEN="xoxb-second")
            if trigger == "notification":
                announce_slack_secrets_changed("SLACK_BOT_TOKEN")
            else:
                app.state.slack_identity_wake.set()
            await asyncio.wait_for(second_started.wait(), 5)
            assert app.state.slack_bot_user_id is None

            if lookup != "obsolete":
                release_second.set()
                await until(lambda: any("could not be refreshed" in record.message for record in caplog.records))
                assert app.state.slack_bot_user_id is None

            if lookup == "restored":
                slack_vault(SLACK_BOT_TOKEN="xoxb-first")
                if trigger == "notification":
                    announce_slack_secrets_changed("SLACK_BOT_TOKEN")
                else:
                    app.state.slack_identity_wake.set()
                await until(lambda: app.state.slack_bot_user_id == "U_FIRST")
                assert published == ["U_FIRST", "U_FIRST"]
                return

            slack_vault(SLACK_BOT_TOKEN="xoxb-third")
            if trigger == "notification":
                announce_slack_secrets_changed("SLACK_BOT_TOKEN")
                await until(lambda: app.state.slack_socket_token_generation >= 2)
            else:
                app.state.slack_identity_wake.set()
            assert app.state.slack_bot_user_id is None
            release_second.set()
            await asyncio.wait_for(third_started.wait(), 5)
            assert app.state.slack_bot_user_id is None
            release_third.set()
            await until(lambda: app.state.slack_bot_user_id == "U_THIRD")
            assert published == ["U_FIRST", "U_THIRD"]
        finally:
            app.state.slack_secrets_unsubscribe()
            app.state.slack_identity_reconciler.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await app.state.slack_identity_reconciler

    try:
        asyncio.run(run())
    finally:
        reset_coordination_for_tests()


def test_dispatcher_stop_closes_the_sdk_client_so_it_cannot_reconnect():
    from services.slack_bot.socket_mode_client import SocketModeDispatcher

    calls: list[str] = []

    class FakeSdkClient:
        async def close(self):
            calls.append("close")

        async def disconnect(self):
            calls.append("disconnect")

    dispatcher = SocketModeDispatcher(app=object(), app_token="xapp-x", bot_token="xoxb-y")
    dispatcher._client = FakeSdkClient()
    asyncio.run(dispatcher.stop())
    assert calls == ["close"]
    assert dispatcher._client is None


def test_a_connect_that_never_finishes_is_abandoned_and_cleaned_up(monkeypatch):
    from types import SimpleNamespace

    events: list[str] = []

    class HangingDispatcher:
        def __init__(self, *, app, app_token, bot_token):
            pass

        async def start(self):
            events.append("start")
            await asyncio.Event().wait()

        async def stop(self):
            events.append("stop")

    monkeypatch.setattr(main_mod, "SocketModeDispatcher", HangingDispatcher)
    app = SimpleNamespace(state=SimpleNamespace(slack_socket_dispatcher=None))
    with pytest.raises(TimeoutError):
        asyncio.run(main_mod._connect_slack_dispatcher(app, "xapp-a", "xoxb-b", timeout_s=0.01))
    assert events == ["start", "stop"]
    assert app.state.slack_socket_dispatcher is None


def test_start_slack_socket_transport_http_is_noop(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(main_mod, "get_slack_transport", lambda: "http")
    app = SimpleNamespace(state=SimpleNamespace())
    import asyncio

    asyncio.run(main_mod._start_slack_socket_transport(app))
    assert getattr(app.state, "slack_socket_dispatcher", None) is None
    assert getattr(app.state, "slack_socket_lease_task", None) is None


def test_start_slack_socket_transport_failclosed_on_preflight(monkeypatch, slack_vault, caplog):
    import logging
    from types import SimpleNamespace

    monkeypatch.setattr(main_mod, "get_slack_transport", lambda: "socket")
    monkeypatch.setattr(main_mod, "socket_mode_runtime_preflight", lambda **k: (False, "Socket Mode requires a single worker"))
    slack_vault(SLACK_APP_TOKEN="", SLACK_BOT_TOKEN="")
    caplog.set_level(logging.ERROR, logger="app.main")
    app = SimpleNamespace(state=SimpleNamespace())
    import asyncio

    asyncio.run(main_mod._start_slack_socket_transport(app))
    assert app.state.slack_socket_dispatcher is None
    assert app.state.slack_socket_lease_task is None
    assert any("Slack Socket Mode disabled" in r.message for r in caplog.records)


def test_start_slack_socket_transport_routes_through_run_with_lease(monkeypatch, slack_vault):
    """Wiring-level check: when socket mode is enabled and preflight passes,
    setup must go through app.coordination.leases.run_with_lease rather than
    calling SocketModeDispatcher directly — this is what gives Slack socket
    mode N-replica safety under a shared (redis) coordination backend."""
    from types import SimpleNamespace

    calls: list[dict] = []

    async def fake_run_with_lease(name, holder_id, *, ttl_s, start, stop):
        calls.append({"name": name, "holder_id": holder_id, "ttl_s": ttl_s})
        await start()
        await stop()

    class FakeDispatcher:
        def __init__(self, *, app, app_token, bot_token):
            pass

        async def start(self):
            pass

        async def stop(self):
            pass

    monkeypatch.setattr(main_mod, "get_slack_transport", lambda: "socket")
    monkeypatch.setattr(main_mod, "SocketModeDispatcher", FakeDispatcher)
    monkeypatch.setattr(main_mod, "socket_mode_preflight", lambda **k: (True, ""))
    monkeypatch.setattr(main_mod, "socket_mode_runtime_preflight", lambda **k: (True, ""))
    monkeypatch.setattr("app.coordination.leases.run_with_lease", fake_run_with_lease)
    slack_vault(SLACK_APP_TOKEN="xapp-a", SLACK_BOT_TOKEN="xoxb-b")
    monkeypatch.setenv("UVICORN_WORKERS", "1")

    app = SimpleNamespace(state=SimpleNamespace())

    import asyncio

    asyncio.run(main_mod._start_slack_socket_transport(app))

    assert len(calls) == 1
    assert calls[0]["name"] == "slack-socket-mode"
    assert calls[0]["ttl_s"] == 15
    assert calls[0]["holder_id"]  # non-empty hostname:pid


def test_socket_dispatcher_routes_slash_commands(monkeypatch):
    """A slash_commands envelope is acked FIRST (with a 'working on it'
    ephemeral payload, mirroring the HTTP endpoint's sync ack body) and the
    raw payload dict — same fields as the HTTP form body — is handed to
    dispatch_command verbatim."""
    _stub_socket_mode_response(monkeypatch)
    from services.slack_bot.socket_mode_client import SocketModeDispatcher

    order: list[str] = []
    acks: list[tuple[str, object]] = []
    dispatched: list[dict] = []

    class FakeClient:
        async def send_socket_mode_response(self, resp):
            order.append(f"ack:{resp.envelope_id}")
            acks.append((resp.envelope_id, getattr(resp, "payload", None)))

    class FakeReq:
        type = "slash_commands"
        envelope_id = "env-3"
        payload = {
            "command": "/agnes-status",
            "text": "",
            "user_id": "U1",
            "channel_id": "C1",
            "response_url": "https://r/1",
        }

    async def fake_dispatch(app, cmd):
        order.append("dispatch")
        dispatched.append(cmd)

    import services.slack_bot.socket_mode_client as smc

    monkeypatch.setattr(smc, "dispatch_command", fake_dispatch)

    disp = SocketModeDispatcher(app=object(), app_token="xapp-x", bot_token="xoxb-y")

    async def _run():
        await disp._on_request(FakeClient(), FakeReq())
        import asyncio

        await asyncio.sleep(0)
        await asyncio.sleep(0)

    import asyncio

    asyncio.run(_run())

    assert order[0] == "ack:env-3", order
    assert order.index("ack:env-3") < order.index("dispatch")
    assert dispatched == [FakeReq.payload]
    # The ack carries the interim ephemeral so the user sees feedback <3s.
    assert acks[0][1] and "Working on it" in str(acks[0][1])


def test_socket_dispatcher_slash_help_answers_in_ack(monkeypatch):
    """`/agnes` with empty/help text is answered synchronously inside the
    ack payload (mirrors the HTTP endpoint) — no dispatch is scheduled."""
    _stub_socket_mode_response(monkeypatch)
    from services.slack_bot.commands import _help_body
    from services.slack_bot.socket_mode_client import SocketModeDispatcher

    acks: list[object] = []
    dispatched: list[dict] = []

    class FakeClient:
        async def send_socket_mode_response(self, resp):
            acks.append(getattr(resp, "payload", None))

    class FakeReq:
        type = "slash_commands"
        envelope_id = "env-4"
        payload = {
            "command": "/agnes",
            "text": "help",
            "user_id": "U1",
            "channel_id": "C1",
            "response_url": "https://r/2",
        }

    async def fake_dispatch(app, cmd):
        dispatched.append(cmd)

    import asyncio
    import services.slack_bot.socket_mode_client as smc

    monkeypatch.setattr(smc, "dispatch_command", fake_dispatch)

    disp = SocketModeDispatcher(app=object(), app_token="xapp-x", bot_token="xoxb-y")

    async def _run():
        await disp._on_request(FakeClient(), FakeReq())
        await asyncio.sleep(0)
        await asyncio.sleep(0)

    asyncio.run(_run())

    assert dispatched == []
    assert acks and acks[0] and acks[0]["text"] == _help_body()
