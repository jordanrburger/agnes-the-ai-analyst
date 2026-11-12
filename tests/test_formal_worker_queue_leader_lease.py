"""Replay of a TLC counterexample on the real leader-lease loop.

Model: a formal TLA+ model of this loop (invariant MutualExclusion — "no
two replicas ever believe they hold the same lease at once", the promise
in app/coordination/leases.py's module docstring) is planned as a
follow-up under issue #2856 (the formal-models pilot); this file replays
its counterexample directly against the real ``run_with_lease`` code so
the fix lands with a regression test now rather than waiting on the model
PR.

Trace found by the model, on `main` before this fix (one tick = ttl_s/3,
the renew/poll interval):

  t=0  A acquires, start()             lease expires at t=3
  t=1  A's renew raises CoordinationUnavailable -> unavailable_since = 1
  t=2  A's renew raises again: 2-1 < ttl, tolerated
  t=3  lease expired on the backend; B (which CAN reach the backend)
       acquires and start()s  -> A and B both active
  t=4  A: 4-1 >= ttl -> stop()

The bug: the tolerance window was measured from the FIRST FAILED renew,
not from the last SUCCESSFUL one, so a replica cut off from the backend
kept running for up to ttl_s/3 (plus call latency) after its lease had
already expired and been handed to another replica.

Replayed here with two real ``run_with_lease`` loops sharing one real
``MemoryCoordinationBackend``; the only test double is a proxy that raises
``CoordinationUnavailable`` for replica A's calls once A is "partitioned" —
what a Redis client on a host that lost its route to Redis does, while the
other replica still reaches it. B uses a shorter ttl_s only so that its
acquire poll lands early in the window (ttl_s just sets B's poll cadence);
the overlap does not depend on it.

Fails against the pre-fix loop described above; passes now that
``run_with_lease`` stops before the lease can have expired (see
app/coordination/leases.py).
"""

from __future__ import annotations

import asyncio
import time

from app.coordination.base import CoordinationUnavailable
from app.coordination.factory import reset_coordination_for_tests
from app.coordination.memory import MemoryCoordinationBackend


class _PartitionableBackend:
    """Real memory backend; calls made on behalf of ``cut_off`` raise while
    ``partitioned`` is set."""

    def __init__(self, cut_off: str) -> None:
        self._inner = MemoryCoordinationBackend()
        self._cut_off = cut_off
        self.partitioned = False

    def _check(self, holder_id: str) -> None:
        if self.partitioned and holder_id == self._cut_off:
            raise CoordinationUnavailable("replica partitioned from the backend")

    def lease_acquire(self, name: str, holder_id: str, *, ttl_s: int) -> bool:
        self._check(holder_id)
        return self._inner.lease_acquire(name, holder_id, ttl_s=ttl_s)

    def lease_renew(self, name: str, holder_id: str, *, ttl_s: int) -> bool:
        self._check(holder_id)
        return self._inner.lease_renew(name, holder_id, ttl_s=ttl_s)

    def lease_release(self, name: str, holder_id: str) -> None:
        self._check(holder_id)
        self._inner.lease_release(name, holder_id)

    def lease_owner(self, name: str):
        return self._inner.lease_owner(name)


async def _until(predicate, timeout: float) -> bool:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate() and loop.time() < deadline:
        await asyncio.sleep(0.01)
    return predicate()


class _Consumer:
    def __init__(self, log: list[tuple[float, str, str]], name: str) -> None:
        self._log = log
        self.name = name
        self.active = False

    def start(self) -> None:
        self.active = True
        self._log.append((time.monotonic(), self.name, "start"))

    def stop(self) -> None:
        self.active = False
        self._log.append((time.monotonic(), self.name, "stop"))


def test_partitioned_holder_stops_before_another_replica_takes_the_lease(monkeypatch):
    import app.coordination.leases as leases_mod

    reset_coordination_for_tests()
    backend = _PartitionableBackend(cut_off="replica-A")
    monkeypatch.setattr(leases_mod, "coordination", lambda: backend)

    log: list[tuple[float, str, str]] = []
    a = _Consumer(log, "A")
    b = _Consumer(log, "B")
    overlaps: list[str] = []

    def b_start() -> None:
        b.start()
        if a.active:
            overlaps.append("B started while A still believed it held the lease")

    async def _run() -> None:
        ttl_a = 3
        task_a = asyncio.create_task(run(leases_mod, "singleton", "replica-A", ttl_a, a.start, a.stop))
        assert await _until(lambda: a.active, timeout=2), "A never acquired the lease"

        backend.partitioned = True
        task_b = asyncio.create_task(run(leases_mod, "singleton", "replica-B", 1, b_start, b.stop))

        await _until(lambda: b.active and not a.active, timeout=ttl_a * 2 + 1)
        for task in (task_a, task_b):
            task.cancel()
        await asyncio.gather(task_a, task_b, return_exceptions=True)

    asyncio.run(_run())
    reset_coordination_for_tests()

    # Sanity: the scenario actually played out (B took over, A stopped).
    assert any(who == "B" and what == "start" for _, who, what in log), log
    assert any(who == "A" and what == "stop" for _, who, what in log), log
    # The invariant.
    assert overlaps == [], f"two replicas held the singleton at once: {log}"


def run(leases_mod, name, holder, ttl_s, start, stop):
    return leases_mod.run_with_lease(name, holder, ttl_s=ttl_s, start=start, stop=stop)
