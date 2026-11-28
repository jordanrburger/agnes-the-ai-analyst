from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.auth.access import require_admin
from src.audit_helpers import log_safe
from src.observability import worker_load
from src.repositories import worker_load_repo

router = APIRouter(prefix="/api/admin/telemetry", tags=["admin-worker-load"])

Window = Literal["15m", "1h", "6h", "24h"]
WINDOWS: dict[str, timedelta] = {
    "15m": timedelta(minutes=15),
    "1h": timedelta(hours=1),
    "6h": timedelta(hours=6),
    "24h": timedelta(hours=24),
}
DEFAULT_ROUTES = 50
MAX_ROUTES = 500


class LoadPeriod(BaseModel):
    since: datetime
    until: datetime
    minutes: int


class RouteLoad(BaseModel):
    method: str
    route: str
    requests: int
    wall_ms_sum: float
    wall_ms_mean: float
    wall_ms_max: float
    loop_cpu_ms_sum: float
    thread_cpu_ms_sum: float
    cpu_ms_mean: float
    cpu_ms_max: float


class WorkerLoad(BaseModel):
    replica: str
    minutes: int
    requests: int
    lag_ms_mean: float
    lag_ms_max: float
    process_cpu_ms: float
    loop_thread_cpu_ms: float
    route_loop_cpu_ms: float
    route_thread_cpu_ms: float
    background_thread_cpu_ms: float
    unattributed_cpu_ms: float
    pool_acquires: int
    pool_waits: int
    pool_wait_ms_sum: float
    pool_wait_ms_max: float
    pool_timeouts: int
    pool_in_use_max: int
    pool_capacity: int


class WorkerLoadResponse(BaseModel):
    window: Window
    generated_at: datetime
    period: LoadPeriod
    routes: list[RouteLoad]
    workers: list[WorkerLoad]


def _ratio(total: float, count: int) -> float:
    return round(total / count, 3) if count else 0.0


def _route(row: dict) -> dict:
    requests = int(row["requests"])
    cpu = float(row["loop_cpu_ms_sum"]) + float(row["thread_cpu_ms_sum"])
    return {
        **row,
        "wall_ms_mean": _ratio(float(row["wall_ms_sum"]), requests),
        "cpu_ms_mean": _ratio(cpu, requests),
    }


def _worker(row: dict) -> dict:
    attributed = row["route_loop_cpu_ms"] + row["route_thread_cpu_ms"] + float(row["background_thread_cpu_ms"])
    return {
        **row,
        "lag_ms_mean": _ratio(float(row["lag_ms_sum"]), int(row["lag_samples"])),
        "unattributed_cpu_ms": round(float(row["process_cpu_ms"]) - attributed, 3),
    }


def build_report(window: str, limit: int, now: datetime | None = None) -> dict:
    at = (now or datetime.now(UTC)).astimezone(UTC)
    until = at.replace(second=0, microsecond=0) + timedelta(minutes=1)
    since = until - WINDOWS[window]
    found = worker_load_repo().report(since, until, limit)
    return {
        "window": window,
        "generated_at": at,
        "period": {"since": since, "until": until, "minutes": int(WINDOWS[window].total_seconds() // 60)},
        "routes": [_route(row) for row in found["routes"]],
        "workers": [_worker(row) for row in found["workers"]],
    }


def require_worker_load(user: dict = Depends(require_admin)) -> None:
    if not worker_load.enabled():
        raise HTTPException(status_code=404, detail={"code": "worker_load_metrics_disabled"})


@router.get("/worker-load", response_model=WorkerLoadResponse, dependencies=[Depends(require_worker_load)])
def worker_load_report(
    window: Annotated[Window, Query()] = "1h",
    limit: Annotated[int, Query(ge=1, le=MAX_ROUTES)] = DEFAULT_ROUTES,
    admin: dict = Depends(require_admin),
) -> dict:
    """API worker load for one period. `routes` lists the route templates that used the most CPU, each with its request count, wall time and the CPU time measured while handling it, split into time on the event loop (`loop_cpu_ms_sum`; a response body the framework sends from a task of its own, such as a streamed response, is not included) and time in worker threads (`thread_cpu_ms_sum`). `workers` has one entry per server process: event-loop lag, CPU of the whole process against the CPU attributed to routes and to background work (`unattributed_cpu_ms` is the rest), and the database connection pool (acquisitions, attempts that waited 1 ms or longer including timed-out ones, wait time, timeouts, connections in use against capacity, `-1` when the pool has no limit). Once a process holds 4,000 unwritten minute and route cells (all minutes together, for example while the database is unreachable), further routes are counted under `OTHER __overflow__`. `pool_capacity` is `0` when the period has no acquisition or timeout. A request is counted in the minute it ends. Answers 404 while the worker load metrics switch is off."""
    report = build_report(window, limit)
    log_safe(
        user_id=admin["id"],
        action="telemetry.worker_load.read",
        resource="telemetry:worker-load",
        params={"window": window, "limit": limit},
    )
    return report
