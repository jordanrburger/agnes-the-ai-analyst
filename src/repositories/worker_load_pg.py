from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.sql_ident import quote_ident

_ROUTE_KEYS = ("minute", "replica", "method", "route")
_ROUTE_VALUES = ("requests", "wall_ms_sum", "wall_ms_max", "loop_cpu_ms_sum", "thread_cpu_ms_sum", "cpu_ms_max")
_WORKER_KEYS = ("minute", "replica")
_WORKER_VALUES = (
    "lag_samples",
    "lag_ms_sum",
    "lag_ms_max",
    "process_cpu_ms",
    "loop_thread_cpu_ms",
    "background_thread_cpu_ms",
    "pool_acquires",
    "pool_waits",
    "pool_wait_ms_sum",
    "pool_wait_ms_max",
    "pool_timeouts",
    "pool_in_use_max",
    "pool_capacity",
)


def _upsert(table: str, keys: tuple[str, ...], values: tuple[str, ...]) -> sa.TextClause:
    columns = ", ".join(quote_ident(c) for c in (*keys, *values))
    params = ", ".join(f":{c}" for c in (*keys, *values))
    conflict = ", ".join(quote_ident(c) for c in keys)
    updates = ", ".join(f"{quote_ident(c)} = excluded.{quote_ident(c)}" for c in values)
    return sa.text(
        f"insert into {quote_ident(table)} ({columns}) values ({params}) "
        f"on conflict ({conflict}) do update set {updates}"
    )


_UPSERT_ROUTES = _upsert("worker_route_minutes", _ROUTE_KEYS, _ROUTE_VALUES)
_UPSERT_WORKERS = _upsert("worker_load_minutes", _WORKER_KEYS, _WORKER_VALUES)
_ROUTE_TOTALS = sa.text(
    "select method, route, sum(requests)::bigint as requests, sum(wall_ms_sum) as wall_ms_sum, "
    "max(wall_ms_max) as wall_ms_max, sum(loop_cpu_ms_sum) as loop_cpu_ms_sum, "
    "sum(thread_cpu_ms_sum) as thread_cpu_ms_sum, max(cpu_ms_max) as cpu_ms_max "
    "from worker_route_minutes where minute >= :since and minute < :until group by method, route "
    "order by sum(loop_cpu_ms_sum) + sum(thread_cpu_ms_sum) desc, sum(wall_ms_sum) desc, method, route limit :limit"
)
_WORKER_TOTALS = sa.text(
    "select replica, count(*)::int as minutes, sum(lag_samples)::bigint as lag_samples, sum(lag_ms_sum) as lag_ms_sum, "
    "max(lag_ms_max) as lag_ms_max, sum(process_cpu_ms) as process_cpu_ms, "
    "sum(loop_thread_cpu_ms) as loop_thread_cpu_ms, "
    "sum(background_thread_cpu_ms) as background_thread_cpu_ms, sum(pool_acquires)::bigint as pool_acquires, "
    "sum(pool_waits)::bigint as pool_waits, sum(pool_wait_ms_sum) as pool_wait_ms_sum, "
    "max(pool_wait_ms_max) as pool_wait_ms_max, sum(pool_timeouts)::bigint as pool_timeouts, "
    "max(pool_in_use_max) as pool_in_use_max, "
    "case when min(pool_capacity) < 0 then -1 else max(pool_capacity) end as pool_capacity "
    "from worker_load_minutes where minute >= :since and minute < :until group by replica order by replica"
)
_ROUTE_CPU_BY_REPLICA = sa.text(
    "select replica, sum(requests)::bigint as requests, "
    "sum(loop_cpu_ms_sum) as route_loop_cpu_ms, sum(thread_cpu_ms_sum) as route_thread_cpu_ms "
    "from worker_route_minutes where minute >= :since and minute < :until group by replica"
)


class WorkerLoadPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def add(self, routes: Sequence[dict[str, Any]], workers: Sequence[dict[str, Any]]) -> None:
        if not routes and not workers:
            return
        with self._engine.begin() as conn:
            if routes:
                conn.execute(_UPSERT_ROUTES, list(routes))
            if workers:
                conn.execute(_UPSERT_WORKERS, list(workers))

    def prune_before(self, cutoff: datetime) -> int:
        with self._engine.begin() as conn:
            routes = conn.execute(sa.text("delete from worker_route_minutes where minute < :c"), {"c": cutoff})
            workers = conn.execute(sa.text("delete from worker_load_minutes where minute < :c"), {"c": cutoff})
        return int(routes.rowcount or 0) + int(workers.rowcount or 0)

    def report(self, since: datetime, until: datetime, limit: int) -> dict[str, list[dict[str, Any]]]:
        window = {"since": since, "until": until}
        with self._engine.connect() as conn:
            conn = conn.execution_options(isolation_level="REPEATABLE READ")
            with conn.begin():
                routes = [dict(row) for row in conn.execute(_ROUTE_TOTALS, {**window, "limit": limit}).mappings()]
                workers = [dict(row) for row in conn.execute(_WORKER_TOTALS, window).mappings()]
                by_replica = {
                    row["replica"]: dict(row) for row in conn.execute(_ROUTE_CPU_BY_REPLICA, window).mappings()
                }
        sampled = {worker["replica"] for worker in workers}
        for replica in sorted(set(by_replica) - sampled):
            workers.append({**dict.fromkeys(_WORKER_VALUES, 0), "replica": replica, "minutes": 0})
        for worker in workers:
            attributed = by_replica.get(worker["replica"], {})
            worker["requests"] = int(attributed.get("requests") or 0)
            worker["route_loop_cpu_ms"] = float(attributed.get("route_loop_cpu_ms") or 0)
            worker["route_thread_cpu_ms"] = float(attributed.get("route_thread_cpu_ms") or 0)
        return {"routes": routes, "workers": workers}
