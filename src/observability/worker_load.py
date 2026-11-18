from __future__ import annotations

import asyncio
import contextvars
import logging
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

logger = logging.getLogger(__name__)

SWITCH = "worker_load_metrics"
FLUSH_INTERVAL_SECONDS = 10.0
LAG_SAMPLE_SECONDS = 0.25
PRUNE_INTERVAL_SECONDS = 3600.0
RETENTION_DAYS = 7
MAX_ROUTE_CELLS = 4000
POOL_WAIT_THRESHOLD_SECONDS = 0.001


class Request:
    __slots__ = ("done", "loop_cpu", "started", "thread_cpu", "token")

    def __init__(self) -> None:
        self.done = False
        self.loop_cpu = 0.0
        self.thread_cpu = 0.0
        self.started = time.monotonic()
        self.token: contextvars.Token[Request | None] | None = None


@dataclass
class _RouteCell:
    requests: int = 0
    wall_s_sum: float = 0.0
    wall_s_max: float = 0.0
    loop_cpu_s_sum: float = 0.0
    thread_cpu_s_sum: float = 0.0
    cpu_s_max: float = 0.0


@dataclass
class _WorkerCell:
    lag_samples: int = 0
    lag_s_sum: float = 0.0
    lag_s_max: float = 0.0
    process_cpu_s: float = 0.0
    loop_thread_cpu_s: float = 0.0
    background_thread_cpu_s: float = 0.0
    pool_acquires: int = 0
    pool_waits: int = 0
    pool_wait_s_sum: float = 0.0
    pool_wait_s_max: float = 0.0
    pool_timeouts: int = 0
    pool_in_use_max: int = 0
    pool_capacity: int = 0


_request: contextvars.ContextVar[Request | None] = contextvars.ContextVar("agnes_worker_load_request", default=None)
_active = False
_unsupported = False
_lock = threading.Lock()
_routes: dict[tuple[int, str, str], _RouteCell] = {}
_workers: dict[int, _WorkerCell] = {}
_last_warning = 0.0
_installed: tuple[Any, Any, Any, Any] | None = None
_LIFETIME = uuid.uuid4().hex[:8]


def active() -> bool:
    return _active


def _minute(at: float) -> int:
    return int(at // 60) * 60


def _worker_cell(minute: int) -> _WorkerCell:
    cell = _workers.get(minute)
    if cell is None:
        cell = _workers[minute] = _WorkerCell()
    return cell


def begin() -> Request:
    request = Request()
    request.token = _request.set(request)
    return request


def finish(request: Request, method: str, route: str) -> None:
    wall = time.monotonic() - request.started
    request.done = True
    if request.token is not None:
        try:
            _request.reset(request.token)
        except ValueError:
            _request.set(None)
    key = (_minute(time.time()), method, route)
    with _lock:
        cpu = request.loop_cpu + request.thread_cpu
        cell = _routes.get(key)
        if cell is None:
            if len(_routes) >= MAX_ROUTE_CELLS:
                return
            cell = _routes[key] = _RouteCell()
        cell.requests += 1
        cell.wall_s_sum += wall
        cell.wall_s_max = max(cell.wall_s_max, wall)
        cell.loop_cpu_s_sum += request.loop_cpu
        cell.thread_cpu_s_sum += request.thread_cpu
        cell.cpu_s_max = max(cell.cpu_s_max, cpu)


def current() -> Request | None:
    return _request.get()


def _charge_thread(request: Request | None, seconds: float) -> None:
    with _lock:
        if request is not None and not request.done:
            request.thread_cpu += seconds
        elif _active:
            _worker_cell(_minute(time.time())).background_thread_cpu_s += seconds


class RouteSteps:
    __slots__ = ("_request", "_steps")

    def __init__(self, handling: Any, request: Request) -> None:
        self._steps = handling.__await__()
        self._request = request

    def __await__(self) -> RouteSteps:
        return self

    def __iter__(self) -> RouteSteps:
        return self

    def __next__(self) -> Any:
        return self.send(None)

    def send(self, value: Any) -> Any:
        started = time.thread_time()
        try:
            return self._steps.send(value)
        finally:
            self._request.loop_cpu += time.thread_time() - started

    def throw(self, *args: Any) -> Any:
        started = time.thread_time()
        try:
            return self._steps.throw(*args)
        finally:
            self._request.loop_cpu += time.thread_time() - started

    def close(self) -> None:
        self._steps.close()


def _metered_in_thread(func: Callable[..., Any]) -> Callable[..., Any]:
    request = _request.get()

    def run(*args: Any, **kwargs: Any) -> Any:
        started = time.thread_time()
        try:
            return func(*args, **kwargs)
        finally:
            _charge_thread(request, time.thread_time() - started)

    return run


def _install() -> None:
    global _installed
    if _installed is not None:
        return
    import anyio.to_thread

    original_to_thread = asyncio.to_thread
    original_run_sync = anyio.to_thread.run_sync

    async def to_thread(func: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
        return await original_to_thread(_metered_in_thread(func), *args, **kwargs)

    async def run_sync(func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        return await original_run_sync(_metered_in_thread(func), *args, **kwargs)

    asyncio.to_thread = to_thread  # type: ignore[assignment]
    anyio.to_thread.run_sync = run_sync  # type: ignore[assignment]
    _installed = (original_to_thread, to_thread, original_run_sync, run_sync)


def _uninstall() -> None:
    global _installed
    if _installed is None:
        return
    import anyio.to_thread

    original_to_thread, to_thread, original_run_sync, run_sync = _installed
    _installed = None
    if asyncio.to_thread is to_thread:
        asyncio.to_thread = original_to_thread
    if anyio.to_thread.run_sync is run_sync:
        anyio.to_thread.run_sync = original_run_sync


def pool_acquired(waited_seconds: float, in_use: int, capacity: int) -> None:
    if not _active:
        return
    with _lock:
        cell = _worker_cell(_minute(time.time()))
        cell.pool_acquires += 1
        cell.pool_wait_s_sum += waited_seconds
        cell.pool_wait_s_max = max(cell.pool_wait_s_max, waited_seconds)
        if waited_seconds >= POOL_WAIT_THRESHOLD_SECONDS:
            cell.pool_waits += 1
        cell.pool_in_use_max = max(cell.pool_in_use_max, in_use)
        cell.pool_capacity = max(cell.pool_capacity, capacity)


def pool_timed_out(waited_seconds: float, in_use: int, capacity: int) -> None:
    if not _active:
        return
    with _lock:
        cell = _worker_cell(_minute(time.time()))
        cell.pool_timeouts += 1
        cell.pool_waits += 1
        cell.pool_wait_s_sum += waited_seconds
        cell.pool_wait_s_max = max(cell.pool_wait_s_max, waited_seconds)
        cell.pool_in_use_max = max(cell.pool_in_use_max, in_use)
        cell.pool_capacity = max(cell.pool_capacity, capacity)


def _sample(lag: float, process_cpu: float, loop_thread_cpu: float) -> None:
    with _lock:
        cell = _worker_cell(_minute(time.time()))
        cell.lag_samples += 1
        cell.lag_s_sum += lag
        cell.lag_s_max = max(cell.lag_s_max, lag)
        cell.process_cpu_s += process_cpu
        cell.loop_thread_cpu_s += loop_thread_cpu


def _replica() -> str:
    from app.observability.metrics import replica_id

    return f"{replica_id()}:{_LIFETIME}"


def _ms(seconds: float) -> float:
    return round(seconds * 1000, 3)


def _rows(routes: dict[tuple[int, str, str], _RouteCell], workers: dict[int, _WorkerCell]):
    replica = _replica()
    route_rows = [
        {
            "minute": datetime.fromtimestamp(minute, UTC),
            "replica": replica,
            "method": method,
            "route": route,
            "requests": cell.requests,
            "wall_ms_sum": _ms(cell.wall_s_sum),
            "wall_ms_max": _ms(cell.wall_s_max),
            "loop_cpu_ms_sum": _ms(cell.loop_cpu_s_sum),
            "thread_cpu_ms_sum": _ms(cell.thread_cpu_s_sum),
            "cpu_ms_max": _ms(cell.cpu_s_max),
        }
        for (minute, method, route), cell in routes.items()
    ]
    worker_rows = [
        {
            "minute": datetime.fromtimestamp(minute, UTC),
            "replica": replica,
            "lag_samples": cell.lag_samples,
            "lag_ms_sum": _ms(cell.lag_s_sum),
            "lag_ms_max": _ms(cell.lag_s_max),
            "process_cpu_ms": _ms(cell.process_cpu_s),
            "loop_thread_cpu_ms": _ms(cell.loop_thread_cpu_s),
            "background_thread_cpu_ms": _ms(cell.background_thread_cpu_s),
            "pool_acquires": cell.pool_acquires,
            "pool_waits": cell.pool_waits,
            "pool_wait_ms_sum": _ms(cell.pool_wait_s_sum),
            "pool_wait_ms_max": _ms(cell.pool_wait_s_max),
            "pool_timeouts": cell.pool_timeouts,
            "pool_in_use_max": cell.pool_in_use_max,
            "pool_capacity": cell.pool_capacity,
        }
        for minute, cell in workers.items()
    ]
    return route_rows, worker_rows


def _should_warn() -> bool:
    global _last_warning
    now = time.monotonic()
    if now - _last_warning > 300:
        _last_warning = now
        return True
    return False


def _forget_closed(taken_at: float, routes: dict, workers: dict) -> None:
    with _lock:
        for key in [k for k in _routes if k[0] + 60 <= taken_at and routes.get(k) == _routes[k]]:
            del _routes[key]
        for minute in [m for m in _workers if m + 60 <= taken_at and workers.get(m) == _workers[m]]:
            del _workers[minute]


def flush() -> bool:
    global _unsupported
    from src import repositories

    with _lock:
        taken_at = time.time()
        routes = {key: replace(cell) for key, cell in _routes.items()}
        workers = {minute: replace(cell) for minute, cell in _workers.items()}
    if not routes and not workers:
        return True
    try:
        route_rows, worker_rows = _rows(routes, workers)
        repositories.worker_load_repo().add(route_rows, worker_rows)
    except repositories.RequiresPostgresBackend:
        _unsupported = True
        reset()
        return False
    except Exception:
        if _should_warn():
            logger.warning("worker load metrics: flush failed; the minutes are kept for the next one", exc_info=True)
        return False
    _forget_closed(taken_at, routes, workers)
    return True


def prune(now: datetime | None = None) -> int:
    from src import repositories

    try:
        cutoff = (now or datetime.now(UTC)).replace(second=0, microsecond=0) - timedelta(days=RETENTION_DAYS)
        return repositories.worker_load_repo().prune_before(cutoff)
    except repositories.RequiresPostgresBackend:
        return 0
    except Exception:
        if _should_warn():
            logger.warning("worker load metrics: pruning old minutes failed", exc_info=True)
        return 0


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def _wanted() -> bool:
    if _unsupported:
        return False
    try:
        return enabled()
    except Exception:
        logger.debug("worker load metrics: could not read the switch", exc_info=True)
        return False


def _activate() -> None:
    global _active
    _install()
    _active = True


def _deactivate() -> None:
    global _active
    _active = False
    _uninstall()


async def _sample_forever(loop: asyncio.AbstractEventLoop) -> None:
    process_cpu = time.process_time()
    loop_thread_cpu = time.thread_time()
    while True:
        expected = loop.time() + LAG_SAMPLE_SECONDS
        await asyncio.sleep(LAG_SAMPLE_SECONDS)
        lag = max(0.0, loop.time() - expected)
        now_process, now_thread = time.process_time(), time.thread_time()
        _sample(lag, now_process - process_cpu, now_thread - loop_thread_cpu)
        process_cpu, loop_thread_cpu = now_process, now_thread


async def _stop(sampler: asyncio.Task[None] | None) -> None:
    _deactivate()
    if sampler is not None:
        sampler.cancel()
        await asyncio.gather(sampler, return_exceptions=True)
    await asyncio.to_thread(flush)
    reset()


async def run_loop(interval: float = FLUSH_INTERVAL_SECONDS) -> None:
    loop = asyncio.get_running_loop()
    sampler: asyncio.Task[None] | None = None
    last_prune: float | None = None
    try:
        while True:
            wanted = _wanted()
            if wanted and not _active:
                _activate()
                sampler = asyncio.create_task(_sample_forever(loop), name="worker-load-sampler")
            elif not wanted and _active:
                await _stop(sampler)
                sampler = None
            await asyncio.sleep(interval)
            if not _active:
                continue
            await asyncio.to_thread(flush)
            if last_prune is None or time.monotonic() - last_prune > PRUNE_INTERVAL_SECONDS:
                last_prune = time.monotonic()
                await asyncio.to_thread(prune)
    except asyncio.CancelledError:
        if _active:
            await _stop(sampler)
        raise


def reset() -> None:
    global _routes, _workers
    with _lock:
        _routes, _workers = {}, {}
