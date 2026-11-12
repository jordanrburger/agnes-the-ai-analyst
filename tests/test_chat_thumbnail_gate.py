from __future__ import annotations

import asyncio
import threading

import pytest

from app.chat.thumbnail_gate import GateSaturated, ThumbnailGate


async def _test_acquire_then_release_cycles() -> None:
    gate = ThumbnailGate(workers=1, waiters=0, timeout=0.2)
    for _ in range(2):
        await gate.acquire()
        with pytest.raises(GateSaturated):
            await gate.acquire()
        gate.release()


async def _test_times_out_when_no_permit_frees() -> None:
    gate = ThumbnailGate(workers=1, waiters=4, timeout=0.1)
    await gate.acquire()
    with pytest.raises(GateSaturated):
        await gate.acquire()


async def _test_refuses_immediately_when_waiter_queue_is_full() -> None:
    gate = ThumbnailGate(workers=1, waiters=1, timeout=1.0)
    await gate.acquire()
    first = asyncio.create_task(gate.acquire())
    await asyncio.sleep(0.05)
    with pytest.raises(GateSaturated):
        await gate.acquire()
    gate.release()
    await first


async def _test_permit_is_held_until_the_thread_finishes_even_if_caller_is_cancelled() -> None:
    gate = ThumbnailGate(workers=1, waiters=1, timeout=0.1)
    started = threading.Event()
    proceed = threading.Event()

    def job() -> str:
        started.set()
        proceed.wait(5)
        return "done"

    await gate.acquire()
    task = asyncio.create_task(gate.run_held(job))
    while not started.is_set():
        await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    with pytest.raises(GateSaturated):
        await gate.acquire()

    proceed.set()
    for _ in range(100):
        try:
            await gate.acquire()
            break
        except GateSaturated:
            await asyncio.sleep(0.02)
    else:
        pytest.fail("permit was never released after the thread finished")
    gate.release()


async def _test_permit_is_released_when_the_job_raises() -> None:
    gate = ThumbnailGate(workers=1, waiters=1, timeout=0.1)
    await gate.acquire()

    def boom() -> None:
        raise ValueError("x")

    with pytest.raises(ValueError):
        await gate.run_held(boom)
    await gate.acquire()
    gate.release()


def test_acquire_then_release_cycles() -> None:
    asyncio.run(_test_acquire_then_release_cycles())


def test_times_out_when_no_permit_frees() -> None:
    asyncio.run(_test_times_out_when_no_permit_frees())


def test_refuses_immediately_when_waiter_queue_is_full() -> None:
    asyncio.run(_test_refuses_immediately_when_waiter_queue_is_full())


def test_permit_is_held_until_the_thread_finishes_even_if_caller_is_cancelled() -> None:
    asyncio.run(_test_permit_is_held_until_the_thread_finishes_even_if_caller_is_cancelled())


def test_permit_is_released_when_the_job_raises() -> None:
    asyncio.run(_test_permit_is_released_when_the_job_raises())


async def _test_permit_is_released_when_caller_is_cancelled_before_the_job_starts() -> None:
    from concurrent.futures import ThreadPoolExecutor

    loop = asyncio.get_running_loop()
    executor = ThreadPoolExecutor(max_workers=1)
    loop.set_default_executor(executor)
    blocker = threading.Event()
    loop.run_in_executor(None, blocker.wait, 5)

    gate = ThumbnailGate(workers=1, waiters=1, timeout=0.1)
    await gate.acquire()
    task = asyncio.create_task(gate.run_held(lambda: "done"))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    blocker.set()
    for _ in range(100):
        try:
            await gate.acquire()
            break
        except GateSaturated:
            await asyncio.sleep(0.02)
    else:
        pytest.fail("permit leaked after cancelling a queued job")
    gate.release()
    executor.shutdown(wait=True)


def test_permit_is_released_when_caller_is_cancelled_before_the_job_starts() -> None:
    asyncio.run(_test_permit_is_released_when_caller_is_cancelled_before_the_job_starts())
