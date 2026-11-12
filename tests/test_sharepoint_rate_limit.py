import asyncio

import pytest

from app.coordination.factory import reset_coordination_for_tests
from connectors.sharepoint.access.rate_limit import ResourceUnitLimiter, ru_cost


class FakeTime:
    def __init__(self, now=1_000_000.0):
        self.now = now
        self.sleeps = []

    def clock(self):
        return self.now

    async def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture(autouse=True)
def memory_backend(monkeypatch):
    monkeypatch.setenv("AGNES_COORDINATION_BACKEND", "memory")
    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


def limiter(fake, rate=100, tenant="t", client="c"):
    return ResourceUnitLimiter(tenant, client, rate=lambda: rate, clock=fake.clock, sleep=fake.sleep)


def test_burst_above_budget_waits_for_next_minute():
    fake = FakeTime(now=60_000.0 + 10)
    lim = limiter(fake, rate=10)

    async def run():
        await lim.acquire(6)
        await lim.acquire(6)

    asyncio.run(run())
    assert fake.sleeps == [pytest.approx(50.0)]
    assert fake.now >= 60_060.0


def test_a_waiting_lower_share_caller_leaves_the_reserve_to_a_full_share_caller():
    fake = FakeTime(now=60_000.0 + 10)

    async def blocked(_seconds):
        await asyncio.Event().wait()

    walk = ResourceUnitLimiter("t", "c", rate=lambda: 100, share=0.9, clock=fake.clock, sleep=blocked)
    snapshot = ResourceUnitLimiter("t", "c", rate=lambda: 100, share=1.0, clock=fake.clock, sleep=fake.sleep)

    async def run():
        await walk.acquire(90)
        waiters = [asyncio.ensure_future(walk.acquire(5)) for _ in range(3)]
        await asyncio.sleep(0)
        await snapshot.acquire(10)
        for waiter in waiters:
            waiter.cancel()

    asyncio.run(run())
    assert fake.sleeps == []


def test_request_larger_than_budget_does_not_deadlock():
    fake = FakeTime()
    asyncio.run(limiter(fake, rate=10).acquire(50))
    assert fake.sleeps == []


def test_throttle_pause_blocks_second_instance():
    fake = FakeTime()
    limiter(fake).on_throttle(30)
    asyncio.run(limiter(fake).acquire(1))
    assert fake.sleeps and sum(fake.sleeps) == pytest.approx(30.0)


def test_budget_halves_after_throttle_and_recovers():
    fake = FakeTime(now=60_000.0)
    lim = limiter(fake, rate=100)
    lim.on_throttle(0)
    assert lim._budget() == 50
    fake.now += 11 * 60
    assert lim._budget() == 100


@pytest.mark.parametrize(
    "method,url,expected",
    [
        ("GET", "https://graph.microsoft.com/v1.0/drives/d/items/i/permissions", 5),
        ("GET", "https://graph.microsoft.com/v1.0/drives/d/root/delta?$top=999", 2),
        ("GET", "https://graph.microsoft.com/v1.0/drives/d/items/i/children", 2),
        ("POST", "https://graph.microsoft.com/v1.0/$batch", 0),
        ("GET", "https://graph.microsoft.com/v1.0/sites/s", 1),
    ],
)
def test_ru_cost(method, url, expected):
    assert ru_cost(method, url) == expected
