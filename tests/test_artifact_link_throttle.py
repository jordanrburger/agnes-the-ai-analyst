"""The slowdown in front of readable artifact links (S4): the security
property that guessing link words costs time, per client address and per
account, shared by ``/a/{words}`` and ``/api/artifacts/by-code/{words}``."""

from __future__ import annotations

import asyncio
import time

import pytest
from starlette.requests import Request


@pytest.fixture
def throttle(monkeypatch):
    from app.artifacts import link_throttle
    from app.auth.rate_limit import limiter
    from app.coordination.factory import reset_coordination_for_tests

    monkeypatch.setattr(limiter, "enabled", True)
    monkeypatch.delenv("AGNES_TRUSTED_PROXY_HOPS", raising=False)
    reset_coordination_for_tests()
    link_throttle._waiting.clear()
    yield link_throttle
    link_throttle._waiting.clear()
    reset_coordination_for_tests()


def _request(ip: str) -> Request:
    return Request({"type": "http", "method": "GET", "path": "/a/x", "headers": [], "client": (ip, 4000)})


def test_hundred_pass_then_one_waits_and_a_second_waiter_is_refused(throttle):
    async def scenario():
        request = _request("203.0.113.7")
        for _ in range(throttle.CAPACITY):
            assert await throttle.admit(request, None)
        started = time.monotonic()
        waited, refused = await asyncio.gather(throttle.admit(request, None), _later(throttle.admit(request, None)))
        return waited, refused, time.monotonic() - started

    waited, refused, elapsed = asyncio.run(scenario())
    assert waited is True
    assert refused is False
    assert elapsed >= 1.5


async def _later(coroutine):
    await asyncio.sleep(0.2)
    return await coroutine


def test_signed_in_lookups_also_spend_the_address_bucket(throttle, monkeypatch):
    monkeypatch.setattr(throttle, "CAPACITY", 2)

    async def scenario():
        request = _request("198.51.100.4")
        assert await throttle.admit(request, None)
        assert await throttle.admit(request, {"id": "u1"})
        blocker = asyncio.create_task(throttle.admit(request, {"id": "u2"}))
        await asyncio.sleep(0.2)
        refused = await throttle.admit(request, {"id": "u3"})
        blocker.cancel()
        try:
            await blocker
        except asyncio.CancelledError:
            pass
        return refused, set(throttle._waiting)

    refused, still_waiting = asyncio.run(scenario())
    assert refused is False
    assert still_waiting == set()


def test_a_cancelled_wait_frees_its_slot(throttle, monkeypatch):
    monkeypatch.setattr(throttle, "CAPACITY", 1)

    async def scenario():
        request = _request("192.0.2.9")
        assert await throttle.admit(request, None)
        waiting = asyncio.create_task(throttle.admit(request, None))
        await asyncio.sleep(0.1)
        assert throttle._waiting
        waiting.cancel()
        try:
            await waiting
        except asyncio.CancelledError:
            pass
        return set(throttle._waiting)

    assert asyncio.run(scenario()) == set()
