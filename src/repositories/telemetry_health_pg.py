from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

HISTOGRAM_BUCKETS = 8
PROCESSING_OUTCOMES = ("processed", "processing_undecodable", "processing_failed")
PROJECTION_KIND = "client-session-projection"
REPROJECTION_KIND = "client-session-reprojection"

_WAIT_HISTOGRAM = tuple(f"wait_h{i}" for i in range(HISTOGRAM_BUCKETS))
_INGEST_HISTOGRAM = tuple(f"ingest_h{i}" for i in range(HISTOGRAM_BUCKETS))
_SUMMED = ("requests", "wait_ms_sum", "busy_ms_sum", "ingest_ms_sum", *_WAIT_HISTOGRAM, *_INGEST_HISTOGRAM)
_MAXED = ("wait_ms_max", "ingest_ms_max")
_KEYS = ("minute", "replica", "signal", "outcome")
_COLUMNS = (*_KEYS, *_SUMMED, *_MAXED)


def _upsert_outcomes() -> sa.TextClause:
    table = "otlp_outcome_minutes"
    updates = [f"{c} = excluded.{c}" for c in (*_SUMMED, *_MAXED)]
    return sa.text(
        f"insert into {table} ({', '.join(_COLUMNS)}) values ({', '.join(':' + c for c in _COLUMNS)}) "
        f"on conflict ({', '.join(_KEYS)}) do update set {', '.join(updates)}"
    )


_UPSERT_OUTCOMES = _upsert_outcomes()
_UPSERT_REJECTED = sa.text(
    "insert into otlp_rejected_token_minutes "
    "(minute, replica, token_id, user_id, reason, scheme, user_agent, requests) "
    "values (:minute, :replica, :token_id, :user_id, :reason, :scheme, :user_agent, :requests) "
    "on conflict (minute, replica, token_id, user_id, reason, scheme, user_agent) "
    "do update set requests = excluded.requests"
)
_UPSERT_LOCK_WAITS = sa.text(
    "insert into otlp_lock_wait_minutes (minute, replica, waiters_max, longest_ms_max) "
    "values (:minute, :replica, :waiters_max, :longest_ms_max) "
    "on conflict (minute, replica) do update set "
    "waiters_max = greatest(otlp_lock_wait_minutes.waiters_max, excluded.waiters_max), "
    "longest_ms_max = greatest(otlp_lock_wait_minutes.longest_ms_max, excluded.longest_ms_max)"
)
_REJECTED_GROUPS = sa.text(
    "with per_agent as (select token_id, user_id, reason, scheme, user_agent, sum(requests)::bigint as requests, "
    "min(minute) as first_minute, max(minute) as last_minute from otlp_rejected_token_minutes "
    "where minute >= :since and minute < :until group by token_id, user_id, reason, scheme, user_agent) "
    "select token_id, user_id, reason, scheme, "
    "(array_agg(user_agent order by requests desc, user_agent))[1] as user_agent, count(*)::int as user_agents, "
    "sum(requests)::bigint as requests, min(first_minute) as first_minute, max(last_minute) as last_minute "
    "from per_agent group by token_id, user_id, reason, scheme, "
    "case when token_id = '' and user_id = '' then user_agent else '' end "
    "order by requests desc, last_minute desc limit :limit"
)
_HISTOGRAM_SUMS = ", ".join(f"coalesce(sum({c}), 0) as {c}" for c in (*_WAIT_HISTOGRAM, *_INGEST_HISTOGRAM))


class TelemetryHealthPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def add(
        self,
        outcomes: Sequence[dict[str, Any]],
        rejected_tokens: Sequence[dict[str, Any]],
        lock_waits: Sequence[dict[str, Any]] = (),
    ) -> None:
        if not outcomes and not rejected_tokens and not lock_waits:
            return
        with self._engine.begin() as conn:
            if outcomes:
                conn.execute(_UPSERT_OUTCOMES, list(outcomes))
            if rejected_tokens:
                conn.execute(_UPSERT_REJECTED, list(rejected_tokens))
            if lock_waits:
                conn.execute(_UPSERT_LOCK_WAITS, list(lock_waits))

    def sample_lock_waits(self) -> dict[str, int]:
        with self._engine.connect() as conn:
            waits_since = "query_start"
            if int(conn.execute(sa.text("select current_setting('server_version_num')")).scalar_one()) >= 140000:
                waits_since = "coalesce((select min(l.waitstart) from pg_locks l where l.pid = a.pid and not l.granted), a.query_start)"
            row = (
                conn.execute(
                    sa.text(
                        "select count(*) as waiters, "
                        f"coalesce(max(extract(epoch from (now() - {waits_since})) * 1000), 0)::bigint as longest_ms "
                        "from pg_stat_activity a where a.datname = current_database() "
                        "and a.wait_event_type = 'Lock' and a.pid <> pg_backend_pid()"
                    )
                )
                .mappings()
                .one()
            )
        return {"waiters": int(row["waiters"]), "longest_ms": int(row["longest_ms"])}

    def lock_wait_minutes(self, since: datetime, until: datetime) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "select minute, max(waiters_max) as waiters, max(longest_ms_max) as longest_ms "
                    "from otlp_lock_wait_minutes where minute >= :since and minute < :until "
                    "group by minute order by minute"
                ),
                {"since": since, "until": until},
            ).mappings()
            return [dict(row) for row in rows]

    def prune_before(self, cutoff: datetime) -> int:
        with self._engine.begin() as conn:
            outcomes = conn.execute(sa.text("delete from otlp_outcome_minutes where minute < :c"), {"c": cutoff})
            tokens = conn.execute(sa.text("delete from otlp_rejected_token_minutes where minute < :c"), {"c": cutoff})
            locks = conn.execute(sa.text("delete from otlp_lock_wait_minutes where minute < :c"), {"c": cutoff})
        return int(outcomes.rowcount or 0) + int(tokens.rowcount or 0) + int(locks.rowcount or 0)

    def first_minute(self) -> datetime | None:
        with self._engine.connect() as conn:
            return conn.execute(sa.text("select min(minute) from otlp_outcome_minutes")).scalar()

    def outcome_totals(self, since: datetime, until: datetime) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "select signal, outcome, sum(requests)::bigint as requests from otlp_outcome_minutes "
                    "where minute >= :since and minute < :until and outcome <> all(:processing) "
                    "group by signal, outcome"
                ),
                {"since": since, "until": until, "processing": list(PROCESSING_OUTCOMES)},
            ).mappings()
            return [dict(row) for row in rows]

    def outcome_series(self, since: datetime, until: datetime, step_seconds: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "select to_timestamp(floor(extract(epoch from minute) / :step) * :step) as bucket, outcome, "
                    "sum(requests)::bigint as requests from otlp_outcome_minutes "
                    "where minute >= :since and minute < :until and outcome <> all(:processing) group by 1, 2 order by 1"
                ),
                {"since": since, "until": until, "step": step_seconds, "processing": list(PROCESSING_OUTCOMES)},
            ).mappings()
            return [dict(row) for row in rows]

    def minute_load(self, since: datetime, until: datetime) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "select minute, replica, sum(requests)::bigint as requests, sum(busy_ms_sum)::bigint as busy_ms, "
                    "max(wait_ms_max) as wait_ms_max, max(ingest_ms_max) as ingest_ms_max "
                    "from otlp_outcome_minutes where minute >= :since and minute < :until and outcome <> all(:processing) "
                    "group by minute, replica order by minute"
                ),
                {"since": since, "until": until, "processing": list(PROCESSING_OUTCOMES)},
            ).mappings()
            return [dict(row) for row in rows]

    def timing_totals(self, since: datetime, until: datetime) -> dict[str, Any]:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "select coalesce(sum(wait_ms_sum), 0)::bigint as wait_ms_sum, "
                        "coalesce(sum(ingest_ms_sum), 0)::bigint as ingest_ms_sum, "
                        f"{_HISTOGRAM_SUMS} from otlp_outcome_minutes where minute >= :since and minute < :until "
                        "and outcome <> all(:processing)"
                    ),
                    {"since": since, "until": until, "processing": list(PROCESSING_OUTCOMES)},
                )
                .mappings()
                .one()
            )
        return {
            "wait_ms_sum": int(row["wait_ms_sum"]),
            "ingest_ms_sum": int(row["ingest_ms_sum"]),
            "wait_histogram": [int(row[c]) for c in _WAIT_HISTOGRAM],
            "ingest_histogram": [int(row[c]) for c in _INGEST_HISTOGRAM],
        }

    def rejected_tokens(self, since: datetime, until: datetime, limit: int) -> dict[str, Any]:
        window = {"since": since, "until": until}
        with self._engine.connect() as conn:
            rows = conn.execute(
                _REJECTED_GROUPS,
                {**window, "limit": limit},
            ).mappings()
            tokens = [dict(row) for row in rows]
            totals = (
                conn.execute(
                    sa.text(
                        "select reason, sum(requests)::bigint as requests, coalesce(sum(requests) "
                        "filter (where token_id <> '' or user_id <> ''), 0)::bigint as identified "
                        "from otlp_rejected_token_minutes where minute >= :since and minute < :until "
                        "group by reason order by requests desc, reason"
                    ),
                    window,
                )
                .mappings()
                .all()
            )
        by_reason = [{"reason": row["reason"], "requests": int(row["requests"])} for row in totals]
        identified = sum(int(row["identified"]) for row in totals)
        return {
            "tokens": tokens,
            "by_reason": by_reason,
            "identified_requests": identified,
            "anonymous_requests": sum(row["requests"] for row in by_reason) - identified,
        }

    def projection_jobs(self, since: datetime, until: datetime, now: datetime) -> dict[str, Any]:
        with self._engine.connect() as conn:
            waiting = (
                conn.execute(
                    sa.text(
                        "select count(*) filter (where status = 'queued') as queued, "
                        "count(*) filter (where status = 'running') as running, "
                        "min(run_after) filter (where status = 'queued' and run_after <= :now) as oldest_due "
                        "from jobs where kind = :kind and status in ('queued', 'running')"
                    ),
                    {"kind": PROJECTION_KIND, "now": now},
                )
                .mappings()
                .one()
            )
            failed = conn.execute(
                sa.text(
                    "select count(*) from jobs where kind = :kind and status = 'failed' "
                    "and finished_at >= :since and finished_at < :until"
                ),
                {"kind": PROJECTION_KIND, "since": since, "until": until},
            ).scalar_one()
            reprojecting = conn.execute(
                sa.text("select exists(select 1 from jobs where kind = :kind and status in ('queued', 'running'))"),
                {"kind": REPROJECTION_KIND},
            ).scalar_one()
        return {
            "queued": int(waiting["queued"]),
            "running": int(waiting["running"]),
            "oldest_due_at": waiting["oldest_due"],
            "failed_in_period": int(failed),
            "reprojecting": reprojecting,
        }
