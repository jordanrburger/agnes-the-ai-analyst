from __future__ import annotations

import asyncio
import contextvars
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

logger = logging.getLogger(__name__)

SWITCH = "worker_load_metrics"
OTHER_METHOD = "OTHER"
FLUSH_INTERVAL_SECONDS = 10.0
LAG_SAMPLE_SECONDS = 0.25
PRUNE_INTERVAL_SECONDS = 3600.0
RETENTION_DAYS = 7
MAX_ROUTE_CELLS = 4000
OVERFLOW_ROUTE = "__overflow__"
POOL_WAIT_THRESHOLD_SECONDS = 0.001
WRITE_TIMEOUT_MS = 5000


class Request:
    __slots__ = ("done", "generation", "loop_cpu", "started", "thread_cpu", "token")

    def __init__(self) -> None:
        self.done = False
        self.generation = _generation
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
_controller: asyncio.Task[None] | None = None
_controller_lock = threading.Lock()
_flush_lock = threading.Lock()
_generation = 0
_active_since = 0.0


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
    with _lock:
        if request.generation != _generation:
            return
        minute = _minute(time.time())
        cpu = request.loop_cpu + request.thread_cpu
        key = (minute, method, route)
        cell = _routes.get(key)
        if cell is None:
            if len(_routes) >= MAX_ROUTE_CELLS:
                key = (minute, OTHER_METHOD, OVERFLOW_ROUTE)
                cell = _routes.get(key)
            if cell is None:
                cell = _routes[key] = _RouteCell()
        cell.requests += 1
        cell.wall_s_sum += wall
        cell.wall_s_max = max(cell.wall_s_max, wall)
        cell.loop_cpu_s_sum += request.loop_cpu
        cell.thread_cpu_s_sum += request.thread_cpu
        cell.cpu_s_max = max(cell.cpu_s_max, cpu)


def current() -> Request | None:
    return _request.get()


def _charge_thread(request: Request | None, seconds: float, generation: int) -> None:
    with _lock:
        if generation != _generation:
            return
        if request is not None and not request.done:
            request.thread_cpu += seconds
        elif _active:
            _worker_cell(_minute(time.time())).background_thread_cpu_s += seconds


class RouteSteps:
    __slots__ = ("_request", "_steps")

    def __init__(self, handling: Any, request: Request) -> None:
        self._steps = handling.__await__() if hasattr(handling, "__await__") else handling
        self._request = request

    def __await__(self) -> RouteSteps:
        return self

    def __iter__(self) -> RouteSteps:
        return self

    def __next__(self) -> Any:
        return self.send(None)

    def send(self, value: Any) -> Any:
        if not _active or self._request.generation != _generation:
            return self._steps.send(value)
        started = time.thread_time()
        try:
            return self._steps.send(value)
        finally:
            self._request.loop_cpu += time.thread_time() - started

    def throw(self, *args: Any) -> Any:
        if not _active or self._request.generation != _generation:
            return self._steps.throw(*args)
        started = time.thread_time()
        try:
            return self._steps.throw(*args)
        finally:
            self._request.loop_cpu += time.thread_time() - started

    def close(self) -> None:
        self._steps.close()


def _metered_in_thread(func: Callable[..., Any], generation: int) -> Callable[..., Any]:
    request = _request.get()

    def run(*args: Any, **kwargs: Any) -> Any:
        if not _active or generation != _generation:
            return func(*args, **kwargs)
        started = time.thread_time()
        try:
            return func(*args, **kwargs)
        finally:
            _charge_thread(request, time.thread_time() - started, generation)

    return run


def _install() -> None:
    global _installed, _generation
    if _installed is not None:
        return
    import anyio.to_thread

    _generation += 1
    generation = _generation
    original_to_thread = asyncio.to_thread
    original_run_sync = anyio.to_thread.run_sync

    async def to_thread(func: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
        return await original_to_thread(_metered_in_thread(func, generation), *args, **kwargs)

    async def run_sync(func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        return await original_run_sync(_metered_in_thread(func, generation), *args, **kwargs)

    asyncio.to_thread = to_thread  # type: ignore[assignment]
    anyio.to_thread.run_sync = run_sync  # type: ignore[assignment]
    _installed = (original_to_thread, to_thread, original_run_sync, run_sync)


def _uninstall() -> None:
    global _installed, _generation
    if _installed is None:
        return
    import anyio.to_thread

    _generation += 1
    original_to_thread, to_thread, original_run_sync, run_sync = _installed
    _installed = None
    if asyncio.to_thread is to_thread:
        asyncio.to_thread = original_to_thread
    if anyio.to_thread.run_sync is run_sync:
        anyio.to_thread.run_sync = original_run_sync


def _combined_capacity(held: int, seen: int) -> int:
    if held < 0 or seen < 0:
        return -1
    return max(held, seen)


def _record_pool(asked_at: float, in_use: int, capacity: int, timed_out: bool) -> None:
    with _lock:
        if not _active:
            return
        waited = max(0.0, time.monotonic() - max(asked_at, _active_since))
        cell = _worker_cell(_minute(time.time()))
        if timed_out:
            cell.pool_timeouts += 1
        else:
            cell.pool_acquires += 1
        cell.pool_wait_s_sum += waited
        cell.pool_wait_s_max = max(cell.pool_wait_s_max, waited)
        if waited >= POOL_WAIT_THRESHOLD_SECONDS:
            cell.pool_waits += 1
        cell.pool_in_use_max = max(cell.pool_in_use_max, in_use)
        cell.pool_capacity = _combined_capacity(cell.pool_capacity, capacity)


def pool_acquired(asked_at: float, in_use: int, capacity: int) -> None:
    if _active:
        _record_pool(asked_at, in_use, capacity, timed_out=False)


def pool_timed_out(asked_at: float, in_use: int, capacity: int) -> None:
    if _active:
        _record_pool(asked_at, in_use, capacity, timed_out=True)


def _sample(lag: float | None, process_cpu: float, loop_thread_cpu: float) -> None:
    with _lock:
        cell = _worker_cell(_minute(time.time()))
        if lag is not None:
            cell.lag_samples += 1
            cell.lag_s_sum += lag
            cell.lag_s_max = max(cell.lag_s_max, lag)
        cell.process_cpu_s += process_cpu
        cell.loop_thread_cpu_s += loop_thread_cpu


def _replica() -> str:
    from src.session_telemetry.ledger import _replica as ledger_replica

    return ledger_replica()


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
    with _flush_lock:
        return _flush_serialised()


def _flush_serialised() -> bool:
    global _unsupported
    from src import repositories

    with _lock:
        taken_at = time.time()
        routes = {key: replace(cell) for key, cell in _routes.items()}
        workers = {minute: replace(cell) for minute, cell in _workers.items()}
    if not routes and not workers:
        return True
    try:
        from src.db_pg import bounded_statements

        route_rows, worker_rows = _rows(routes, workers)
        with bounded_statements(WRITE_TIMEOUT_MS):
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
        from src.db_pg import bounded_statements

        with bounded_statements(WRITE_TIMEOUT_MS):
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
    global _active, _active_since
    _install()
    with _lock:
        _active_since = time.monotonic()
        _active = True


def _deactivate() -> None:
    global _active
    with _lock:
        _active = False
    _uninstall()


class _Clocks:
    __slots__ = ("loop_thread", "process")

    def __init__(self) -> None:
        self.process = time.process_time()
        self.loop_thread = time.thread_time()

    def advance(self, lag: float | None) -> None:
        now_process, now_thread = time.process_time(), time.thread_time()
        _sample(lag, now_process - self.process, now_thread - self.loop_thread)
        self.process, self.loop_thread = now_process, now_thread


async def _sample_forever(loop: asyncio.AbstractEventLoop, clocks: _Clocks) -> None:
    while True:
        expected = loop.time() + LAG_SAMPLE_SECONDS
        await asyncio.sleep(LAG_SAMPLE_SECONDS)
        clocks.advance(max(0.0, loop.time() - expected))


async def _stop_sampler(sampler: asyncio.Task[None] | None, clocks: _Clocks | None) -> None:
    if clocks is not None:
        clocks.advance(None)
    if sampler is not None:
        sampler.cancel()
        await asyncio.gather(sampler, return_exceptions=True)


async def _flush_now() -> None:
    await asyncio.to_thread(flush)


async def _prune_now() -> None:
    await asyncio.to_thread(prune)


def _idle(task: asyncio.Task[None] | None) -> bool:
    return task is None or task.done()


def _has_pending() -> bool:
    with _lock:
        return bool(_routes or _workers)


async def _drain(tasks: list[asyncio.Task[None]]) -> None:
    from app.api.health_probes import drain_budget_s

    if tasks:
        await asyncio.wait(tasks, timeout=drain_budget_s())


async def _control(interval: float) -> None:
    if _active:
        _deactivate()
    loop = asyncio.get_running_loop()
    sampler: asyncio.Task[None] | None = None
    clocks: _Clocks | None = None
    flushing: asyncio.Task[None] | None = None
    pruning: asyncio.Task[None] | None = None
    last_prune: float | None = None
    try:
        while True:
            wanted = _wanted()
            if wanted and not _active:
                _activate()
                clocks = _Clocks()
                sampler = asyncio.create_task(_sample_forever(loop, clocks), name="worker-load-sampler")
            elif not wanted and _active:
                _deactivate()
                await _stop_sampler(sampler, clocks)
                sampler, clocks = None, None
            if _idle(flushing) and (_active or _has_pending()):
                flushing = asyncio.create_task(_flush_now(), name="worker-load-flush")
            due = last_prune is None or time.monotonic() - last_prune > PRUNE_INTERVAL_SECONDS
            if due and not _unsupported and _idle(pruning):
                last_prune = time.monotonic()
                pruning = asyncio.create_task(_prune_now(), name="worker-load-prune")
            await asyncio.sleep(interval)
    except asyncio.CancelledError:
        _deactivate()
        await _stop_sampler(sampler, clocks)
        running = [task for task in (flushing, pruning) if task is not None and not task.done()]
        await _drain(running)
        from app.api.health_probes import drain_budget_s

        if not any(not task.done() for task in running) and _has_pending() and drain_budget_s() > 0:
            await _drain([asyncio.ensure_future(_flush_now())])
        raise


def _claim(task: asyncio.Task[None]) -> bool:
    global _controller
    with _controller_lock:
        owner = _controller
        if owner is not None and not owner.done() and not owner.get_loop().is_closed():
            return False
        _controller = task
        return True


def _release(task: asyncio.Task[None]) -> None:
    global _controller
    with _controller_lock:
        if _controller is task:
            _controller = None


async def run_loop(interval: float = FLUSH_INTERVAL_SECONDS) -> None:
    task = asyncio.current_task()
    if task is None or not _claim(task):
        return
    try:
        await _control(interval)
    finally:
        _release(task)


def reset() -> None:
    global _routes, _workers
    with _lock:
        _routes, _workers = {}, {}
