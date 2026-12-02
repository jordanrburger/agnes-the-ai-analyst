from __future__ import annotations

import asyncio

import pytest
from starlette.requests import Request

from app.coordination.base import CoordinationUnavailable
from app.coordination.memory import MemoryCoordinationBackend


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []

    def time(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        await asyncio.sleep(0)
        self.now += seconds


async def _inline(function, *args):
    return function(*args)


@pytest.fixture
def throttle(monkeypatch):
    from app.artifacts import link_throttle
    from app.auth.rate_limit import limiter

    clock = _Clock()
    backend = MemoryCoordinationBackend()
    monkeypatch.setattr(backend, "_now", clock.time)
    monkeypatch.setattr("app.coordination.factory.coordination", lambda: backend)
    monkeypatch.setattr(link_throttle, "_clock", clock.time)
    monkeypatch.setattr(link_throttle, "_sleep", clock.sleep)
    monkeypatch.setattr(link_throttle, "run_in_threadpool", _inline)
    monkeypatch.setattr(limiter, "enabled", True)
    monkeypatch.delenv("AGNES_TRUSTED_PROXY_HOPS", raising=False)
    link_throttle._waiting.clear()
    yield link_throttle, clock, backend
    link_throttle._waiting.clear()


def _request(ip: str) -> Request:
    return Request({"type": "http", "method": "GET", "path": "/a/x", "headers": [], "client": (ip, 4000)})


def _limits(monkeypatch, module, **over) -> None:
    monkeypatch.setattr(module, "limits", lambda: {**module.DEFAULTS, **over})


def test_burst_passes_then_one_waits_for_its_token_and_a_second_waiter_is_refused(throttle, monkeypatch):
    module, clock, _backend = throttle
    _limits(monkeypatch, module)
    request = _request("203.0.113.7")

    async def scenario():
        admitted = [await module.admit(request, None) for _ in range(module.DEFAULTS["burst"])]
        waited, refused = await asyncio.gather(module.admit(request, None), module.admit(request, None))
        return admitted, waited, refused

    admitted, waited, refused = asyncio.run(scenario())
    assert admitted.count(True) == 100
    assert waited is True and refused is False
    assert clock.slept == [pytest.approx(2.0)]


def test_a_signed_in_lookup_spends_the_shared_address_bucket(throttle, monkeypatch):
    module, clock, _backend = throttle
    _limits(monkeypatch, module, burst=2, max_wait_seconds=1)
    request = _request("198.51.100.4")

    async def scenario():
        return [
            await module.admit(request, None),
            await module.admit(request, {"id": "u1"}),
            await module.admit(request, {"id": "u2"}),
        ]

    assert asyncio.run(scenario()) == [True, True, False]
    assert clock.slept == []


def test_an_agent_principal_is_keyed_by_the_person_behind_it(throttle, monkeypatch):
    from app.auth.session_principal import AgentPrincipal

    module, _clock, backend = throttle
    _limits(monkeypatch, module, burst=1, max_wait_seconds=1)
    agent = AgentPrincipal(
        session_id="s",
        agent_id="agt",
        owner_user_id="u9",
        owner_email="u9@x.com",
        intersection={},
        caller_user_id="u9",
        caller_email="u9@x.com",
    )

    async def scenario():
        first = await module.admit(_request("192.0.2.1"), agent)
        second = await module.admit(_request("192.0.2.2"), {"id": "u9"})
        return first, second

    assert asyncio.run(scenario()) == (True, False)
    assert backend.kv_get("artifact-link:user:u9") is not None


def test_a_cancelled_wait_frees_its_slot(throttle, monkeypatch):
    module, clock, _backend = throttle
    _limits(monkeypatch, module, burst=1)
    request = _request("192.0.2.9")

    async def scenario():
        assert await module.admit(request, None)
        blocked = asyncio.Event()

        async def stuck(seconds: float) -> None:
            await blocked.wait()

        monkeypatch.setattr(module, "_sleep", stuck)
        waiting = asyncio.create_task(module.admit(request, None))
        while not module._waiting:
            await asyncio.sleep(0)
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        return set(module._waiting)

    assert asyncio.run(scenario()) == set()


def test_an_unreachable_backend_refuses_the_lookup(throttle, monkeypatch):
    module, _clock, backend = throttle
    _limits(monkeypatch, module)

    def down(*_args, **_kwargs):
        raise CoordinationUnavailable("redis down")

    monkeypatch.setattr(backend, "bucket_take", down)
    assert asyncio.run(module.admit(_request("192.0.2.10"), None)) is False


def test_a_chat_source_is_not_resolved_once_the_bucket_is_empty(throttle, monkeypatch):
    from app.artifacts import access
    from app.chat.artifact_sources import _ref_token

    module, _clock, _backend = throttle
    _limits(monkeypatch, module, burst=1)
    access._resolved_words.clear()
    looked_up: list[str] = []

    class _Repo:
        def get_by_link_words(self, words):
            looked_up.append(words)
            return None

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _Repo())
    monkeypatch.setattr("app.auth.public_url.shareable_origin", lambda: "https://agnes.example.com")
    user = {"id": "u7"}
    ref = "https://agnes.example.com/a/acorn-acorn-acorn-acorn"

    assert _ref_token(ref, user) is None
    assert _ref_token(ref, user) is None
    assert looked_up == ["acorn-acorn-acorn-acorn"]
