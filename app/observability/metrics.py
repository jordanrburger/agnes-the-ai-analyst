"""Prometheus `/metrics` endpoint + core HTTP request metrics.

Three-plane wave 2D (observability), tasks 1 (HTTP metrics), 2 (job-queue
+ worker runtime metrics), and 3 (coordination + readiness health). Spec:
docs/superpowers/specs/2026-07-16-three-plane-scalable-architecture.md §3.7,
plan: docs/superpowers/plans/2026-07-17-three-plane-wave2d-observability.md.

Design notes:

- `REGISTRY` is a *dedicated* `CollectorRegistry`, never the
  `prometheus_client` process-global default. Two reasons: (1) tests can spin
  up multiple `create_app()` instances / import this module repeatedly across
  a session without a third-party library's default-registry collectors
  (or a previous test's) leaking into our `/metrics` output, and (2)
  `generate_latest(REGISTRY)` only ever serializes series we defined.
- Every replica (api/gateway/worker process, per `app.roles`) exposes its own
  `/metrics` — there is no multiprocess/pushgateway aggregation. The
  `replica` label (`hostname:pid`) lets a scraper attribute a series to the
  process that emitted it; the `role` label carries the active
  `AGNES_ROLE` set for that process.
- `/metrics` itself is intentionally NOT under `/api/*` (like `/healthz` /
  `/readyz`): no auth, unauthenticated internal-scrape-only endpoint. See
  `app/api/health_probes.py` for the sibling pattern.

Job-queue + worker metrics (task 2):

- `agnes_jobs_queued` is NOT a plain `Gauge` — it's populated at SCRAPE time
  by `_QueuedJobsCollector`, a custom `Collector` registered on `REGISTRY`
  below. A background-updated gauge would either poll the DB on its own
  schedule (extra load, staleness) or need `worker_loop` to push a value
  nobody but the scraper reads; sampling `jobs_repo().list(status="queued")`
  directly inside `collect()` keeps it always-current with zero idle cost.
  The query is capped (`_QUEUED_SCAN_LIMIT`) so a huge queue can't turn every
  scrape into an unbounded table scan; `agnes_jobs_queued_capped` flips to 1
  when the cap was hit so the undercount is visible instead of silently
  wrong. `collect()` must never raise — `REGISTRY.collect()` (driven by
  `generate_latest()`) calls every registered collector's `collect()` in one
  pass, so one collector's exception would 500 the *entire* `/metrics`
  response, taking every other metric down with it. A failure here is
  caught, counted via `agnes_metrics_collector_errors_total`, and this
  collector simply yields nothing for that scrape.
- `REGISTRY` is built with `auto_describe=False` (the `CollectorRegistry()`
  default), so `REGISTRY.register(...)` never calls `collect()` — the custom
  collector's DB query only ever runs from an actual `/metrics` scrape, never
  at import/registration time.
- `agnes_jobs_running` / `agnes_worker_lane_active` are ordinary `Gauge`s
  mutated by `app/worker/runtime.py` around each handler invocation
  (`begin_job_running`/`end_job_running`) — these track live in-process
  state (a slot currently executing a handler), not something a scrape-time
  DB query could observe. Because each replica only increments/decrements
  its OWN slots, these two gauges are genuinely additive across replicas —
  `sum() by (kind)` gives the correct fleet-wide total.
- `agnes_jobs_queued` / `agnes_jobs_queued_capped` are the opposite: every
  replica's `_QueuedJobsCollector` queries the SAME shared job queue, so
  every replica reports an IDENTICAL value each scrape (a global queue
  depth, not a per-replica one) even though the series still carries a
  `replica` label (kept for consistency with every other series in this
  module, and so a scraper can attribute a given sample to the process that
  emitted it — see above). Summing these across `replica` (or `role`)
  N-counts the true depth; use `max() by (kind)` instead. See
  `docs/observability.md` for the operator-facing version of this note.
- `agnes_jobs_oldest_queued_age_seconds` (queue-lag) is computed inside the
  SAME `_QueuedJobsCollector.collect()` pass, off the SAME bounded
  `jobs_repo().list(status="queued")` rows `agnes_jobs_queued` already
  fetched — no second DB hit. Per kind: `now - min(created_at)` over that
  scan. Same global-value caveat as `agnes_jobs_queued` (identical across
  replica/role; use `max() by (kind)`, never `sum()`). One extra wrinkle:
  `list()` orders `created_at DESC`, so a capped scan's window holds the
  NEWEST rows — when `agnes_jobs_queued_capped=1`, the true oldest row(s)
  may have been scanned out of the window, so this value can UNDERSTATE the
  real oldest-queued age (uncapped, it's exact). Rows with a missing/`None`
  `created_at` are skipped for this computation (still counted toward
  `agnes_jobs_queued` itself).
- Every `record_*`/`begin_job_running`/`end_job_running` helper below
  swallows its own exceptions (log + return) — the worker loop calls these
  as pure side effects around job execution, and a metrics bug must never
  fail a job or break the claim/complete/fail lifecycle.
- Cardinality guards: `kind` is bounded to `app.worker.registry.JOB_KINDS`
  (anything else collapses to `"other"` — e.g. a job row inserted with a
  since-deregistered kind, or between-process registry drift); `lane` is
  bounded to `heavy`/`light`/`extraction`/`agent` (the caller's own value, already
  constrained by `JobKind.lane` validation in `app/worker/registry.py`); `outcome` is
  `done`/`failed`; the failure `reason` label is capped defensively
  (`_MAX_REASON_LEN`) and falls back to `"other"` for anything empty or
  implausibly long, even though in practice it's always a short exception
  class name.

Coordination + readiness metrics (task 3):

- `agnes_coordination_up`, `agnes_coordination_backend_info`, and
  `agnes_readiness` are all populated at SCRAPE time by
  `_CoordinationReadinessCollector`, a second custom `Collector` registered
  on `REGISTRY` alongside `_QueuedJobsCollector`. Same rationale as task 2:
  these are cheap, always-current state reads (an in-process bool, an
  in-process method call, an in-process ping) rather than something a
  background loop would need to push on its own schedule.
- `agnes_coordination_up` calls `coordination().ping()` on every scrape.
  When the active backend is redis this is one blocking network
  round-trip per scrape (~15s cadence in a typical Prometheus config),
  bounded by the redis client's own `socket_timeout`/
  `socket_connect_timeout` (~3s each — see
  `app.coordination.factory._REDIS_SOCKET_TIMEOUT_S`); acceptable cost for
  one PING. `CoordinationBackend.ping()` is documented to never raise for
  a plain connectivity failure (it returns `False` instead — see
  `app/coordination/base.py`), but the collector still wraps the call
  defensively: an unexpected exception (backend construction failure,
  ping() contract violation, etc.) must not 500 the whole `/metrics`
  response, only this one gauge drops to `up=0` and
  `agnes_metrics_collector_errors_total{collector="coordination"}`
  increments — same swallow-and-count pattern as `_QueuedJobsCollector`.
- `agnes_coordination_backend_info` exposes the resolved backend name
  (`memory`|`redis`, via `app.coordination.factory.resolve_backend_name`)
  as a `backend` label on a `prometheus_client` `InfoMetricFamily`.
  `InfoMetricFamily` always appends `_info` to the name passed to its
  constructor, so the family is built with base name
  `agnes_coordination_backend` to land on the series name
  `agnes_coordination_backend_info` (not a doubled
  `agnes_coordination_backend_info_info`).
- `agnes_readiness` samples the wave-1 `ReadinessState.is_ready()`
  in-process singleton (`app/api/health_probes.py`) — the same value
  `/readyz` itself reports, exported as a scrapeable time series so a
  dashboard/alert doesn't have to poll `/readyz` separately.
- Each of the three checks in `_CoordinationReadinessCollector.collect()`
  has its own try/except so one broken check can't suppress the other two
  on the same scrape (mirrors `_QueuedJobsCollector`'s single try/except,
  just split three ways since these are three independent state reads
  instead of one DB query).
"""

from __future__ import annotations

import contextlib
import logging
import os
import socket
import time
from collections.abc import Iterator, Mapping
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)
from prometheus_client.core import GaugeMetricFamily, InfoMetricFamily

logger = logging.getLogger(__name__)

# Dedicated registry — see module docstring. Every metric below is
# registered on THIS registry, never prometheus_client's global default.
# `auto_describe` defaults to False — see the module docstring's note on why
# that matters for the custom `_QueuedJobsCollector` registered below.
REGISTRY = CollectorRegistry()

# Label value used for the route-path-template when a request never matched
# a FastAPI route (e.g. a preflight OPTIONS response short-circuited by
# CORSMiddleware before routing runs). A constant, bounded-cardinality
# fallback — NEVER the raw request path, which would grow unboundedly under
# probing/scanning traffic.
UNMATCHED_PATH = "__unmatched__"

# The scrape endpoint's own path — excluded from recording so scraping
# itself doesn't grow the series it's reading (see METRICS_PATH usage in
# app/main.py's middleware).
METRICS_PATH = "/metrics"
PAGE_TEMPLATE_SCOPE_KEY = "agnes_page_template"


def path_template_of(scope: Mapping[str, Any]) -> str:
    page = scope.get(PAGE_TEMPLATE_SCOPE_KEY)
    if page is not None:
        return page
    route = scope.get("route")
    return route.path if route is not None else UNMATCHED_PATH


http_requests_total = Counter(
    "agnes_http_requests_total",
    "Total HTTP requests served.",
    ["method", "path_template", "status", "role", "replica"],
    registry=REGISTRY,
)

http_request_duration_seconds = Histogram(
    "agnes_http_request_duration_seconds",
    "HTTP request duration in seconds.",
    ["method", "path_template", "role"],
    registry=REGISTRY,
)

# ---------------------------------------------------------------------------
# Job-queue + worker runtime metrics (task 2) — see module docstring.
# ---------------------------------------------------------------------------

#: Bound on the `jobs_repo().list(status="queued")` scan the custom
#: `_QueuedJobsCollector` below runs on every `/metrics` scrape. Keeps the
#: scrape cheap and bounded regardless of true queue depth; if the scan hits
#: this cap, `agnes_jobs_queued_capped` flips to 1 so the undercount is
#: visible instead of silently wrong (see module docstring).
_QUEUED_SCAN_LIMIT = 500

#: Defensive cap on the `agnes_job_failures_total` `reason` label value. In
#: practice this is always a short exception class name (e.g.
#: `"RuntimeError"`), but nothing stops a caller from ever passing something
#: longer/emptier — collapse those to `"other"` rather than let an unbounded
#: string become a label value.
_MAX_REASON_LEN = 64
_MAX_SHAREPOINT_CONNECTION_LABELS = 20

metrics_collector_errors_total = Counter(
    "agnes_metrics_collector_errors_total",
    "Errors raised inside a scrape-time metrics Collector's collect(), caught "
    "so one broken collector can't 500 the whole /metrics endpoint.",
    ["collector"],
    registry=REGISTRY,
)

jobs_running = Gauge(
    "agnes_jobs_running",
    "Number of jobs currently executing, by kind and lane. Per-replica in-process "
    "state (unlike agnes_jobs_queued) — safe to sum() across replica/role for a "
    "fleet-wide total.",
    ["kind", "lane", "role", "replica"],
    registry=REGISTRY,
)

#: Agnes jobs range from sub-second housekeeping to multi-hour BigQuery
#: materializations and heavy Keboola syncs — the default `prometheus_client`
#: buckets (top bucket ~10s) would dump nearly everything into `+Inf`,
#: making the histogram useless for its actual workload. Explicit buckets
#: span 1s to 4h.
_JOB_DURATION_BUCKETS = (1, 5, 15, 30, 60, 300, 900, 3600, 14400, float("inf"))

job_duration_seconds = Histogram(
    "agnes_job_duration_seconds",
    "Job handler execution duration in seconds, by kind and outcome.",
    ["kind", "outcome", "role"],
    buckets=_JOB_DURATION_BUCKETS,
    registry=REGISTRY,
)

_JOB_QUEUE_WAIT_BUCKETS = (0.5, 1, 5, 15, 30, 60, 120, 300, 600, 1800, 3600, float("inf"))

job_queue_wait_seconds = Histogram(
    "agnes_job_queue_wait_seconds",
    "Seconds a job waited for a worker slot, from when it was due (run_after, else created_at) "
    "to its claim, by lane and kind.",
    ["lane", "kind", "role"],
    buckets=_JOB_QUEUE_WAIT_BUCKETS,
    registry=REGISTRY,
)

worker_lane_active = Gauge(
    "agnes_worker_lane_active",
    "Number of currently-busy concurrency slots in a worker lane.",
    ["lane", "role", "replica"],
    registry=REGISTRY,
)

job_claims_total = Counter(
    "agnes_job_claims_total",
    "Total jobs claimed off the queue by a worker lane slot, by kind.",
    ["kind", "role", "replica"],
    registry=REGISTRY,
)

job_failures_total = Counter(
    "agnes_job_failures_total",
    "Total job failures, by kind and a bounded failure-reason bucket.",
    ["kind", "reason", "role", "replica"],
    registry=REGISTRY,
)

#: Spec §3.7 metrics list ("DuckLake snapshot age"). Populated by
#: `app.worker.kinds._run_ducklake_maintenance` after each maintenance
#: pass — NOT a scrape-time Collector like `agnes_jobs_queued`, since a
#: DuckLake snapshot's age only ever changes on the maintenance job's own
#: (daily) cadence; a scrape-time query would pay a DuckLake round trip on
#: every `/metrics` poll to answer a value that is stale between
#: maintenance runs regardless. Absent entirely when `analytics.backend`
#: is not `ducklake` (the maintenance handler no-ops before ever calling
#: `record_ducklake_snapshot_age`).
ducklake_snapshot_age_seconds = Gauge(
    "agnes_ducklake_snapshot_age_seconds",
    "Age in seconds of the newest DuckLake snapshot, refreshed each time "
    "the ducklake-maintenance job runs. Absent when analytics.backend != ducklake.",
    ["role", "replica"],
    registry=REGISTRY,
)


def replica_id() -> str:
    """Stable per-process identity for multi-replica scrape disambiguation."""
    return f"{socket.gethostname()}:{os.getpid()}"


# Computed once at import — stable for the life of the process, per the
# task brief (hostname/pid never change after process start).
_REPLICA_ID = replica_id()


def role_label() -> str:
    """Current process's active AGNES_ROLE set as a single label value.

    A process can serve multiple roles at once (default `all` == every
    role); join them so the label stays a single well-formed token instead
    of trying to cram a set into one Prometheus label.
    """
    from app.roles import active_roles, is_all_in_one

    if is_all_in_one():
        return "all"
    return "+".join(sorted(r.value for r in active_roles()))


def observe_http(method: str, path_template: str, status: int, duration_s: float) -> None:
    """Record one completed HTTP request. Called by the middleware in app/main.py."""
    role = role_label()
    http_requests_total.labels(
        method=method,
        path_template=path_template,
        status=str(status),
        role=role,
        replica=_REPLICA_ID,
    ).inc()
    http_request_duration_seconds.labels(
        method=method,
        path_template=path_template,
        role=role,
    ).observe(duration_s)


def metrics_response() -> Response:
    """Render the current REGISTRY snapshot in the Prometheus text exposition format."""
    return Response(content=generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)


# ---------------------------------------------------------------------------
# Job-queue + worker runtime metrics helpers (task 2)
# ---------------------------------------------------------------------------


def _bounded_kind(kind: str) -> str:
    """Collapse an unregistered/unknown job kind to `"other"`.

    Lazily imports `app.worker.registry.JOB_KINDS` (process-wide dict of
    currently-registered kinds) rather than importing it at module level —
    same deferred-import convention `app/worker/runtime.py` already uses for
    its own registry/repo lookups, so this module carries no import-time
    dependency on the worker subsystem.
    """
    from app.worker.registry import JOB_KINDS

    return kind if kind in JOB_KINDS else "other"


def _bounded_reason(reason: str) -> str:
    """Collapse an empty/implausibly-long failure reason to `"other"`."""
    if not reason or len(reason) > _MAX_REASON_LEN:
        return "other"
    return reason


notification_inbox_write_failures_total = Counter(
    "agnes_notification_inbox_write_failures_total",
    "Notifications whose inbox write failed; the live publish still ran.",
    ["kind", "role", "replica"],
    registry=REGISTRY,
)


def record_notification_inbox_failure(kind: str) -> None:
    try:
        notification_inbox_write_failures_total.labels(
            kind=_bounded_reason(kind), role=role_label(), replica=_REPLICA_ID
        ).inc()
    except Exception:
        logger.exception("metrics: record_notification_inbox_failure failed (non-fatal)")


def record_job_claim(kind: str) -> None:
    """Record one successful `claim_next()` off the queue. Never raises."""
    try:
        job_claims_total.labels(kind=_bounded_kind(kind), role=role_label(), replica=_REPLICA_ID).inc()
    except Exception:
        logger.exception("metrics: record_job_claim failed (non-fatal)")


def record_job_failure(kind: str, reason: str) -> None:
    """Record one job failure (handler exception, or a terminal
    no-registered-handler fail). Never raises."""
    try:
        job_failures_total.labels(
            kind=_bounded_kind(kind),
            reason=_bounded_reason(reason),
            role=role_label(),
            replica=_REPLICA_ID,
        ).inc()
    except Exception:
        logger.exception("metrics: record_job_failure failed (non-fatal)")


def record_job_duration(kind: str, outcome: str, duration_s: float) -> None:
    """Observe one completed handler's execution duration. Never raises."""
    try:
        job_duration_seconds.labels(kind=_bounded_kind(kind), outcome=outcome, role=role_label()).observe(duration_s)
    except Exception:
        logger.exception("metrics: record_job_duration failed (non-fatal)")


def record_job_queue_wait(lane: str, kind: str, wait_s: float) -> None:
    try:
        job_queue_wait_seconds.labels(lane=lane, kind=_bounded_kind(kind), role=role_label()).observe(wait_s)
    except Exception:
        logger.exception("metrics: record_job_queue_wait failed (non-fatal)")


def begin_job_running(kind: str, lane: str) -> None:
    """Mark one lane slot as busy running `kind`. Pair with `end_job_running`
    around the handler invocation. Never raises."""
    try:
        role = role_label()
        jobs_running.labels(kind=_bounded_kind(kind), lane=lane, role=role, replica=_REPLICA_ID).inc()
        worker_lane_active.labels(lane=lane, role=role, replica=_REPLICA_ID).inc()
    except Exception:
        logger.exception("metrics: begin_job_running failed (non-fatal)")


def end_job_running(kind: str, lane: str) -> None:
    """Undo a matching `begin_job_running` call. Never raises."""
    try:
        role = role_label()
        jobs_running.labels(kind=_bounded_kind(kind), lane=lane, role=role, replica=_REPLICA_ID).dec()
        worker_lane_active.labels(lane=lane, role=role, replica=_REPLICA_ID).dec()
    except Exception:
        logger.exception("metrics: end_job_running failed (non-fatal)")


def record_ducklake_snapshot_age(age_seconds: float) -> None:
    """Record the current DuckLake snapshot age, in seconds — called by
    `app.worker.kinds._run_ducklake_maintenance` after a maintenance pass
    completes. Never raises — a metrics bug must never fail the
    maintenance job."""
    try:
        ducklake_snapshot_age_seconds.labels(role=role_label(), replica=_REPLICA_ID).set(age_seconds)
    except Exception:
        logger.exception("metrics: record_ducklake_snapshot_age failed (non-fatal)")


_CHAT_START_BUCKETS = (0.5, 1, 2, 3, 4, 5, 6, 8, 10, 13, 16, 20, 25, 30, 45, 60, 120, float("inf"))

_CHAT_ENGINES = frozenset({"runner"})

_CHAT_TURNS = frozenset({"first", "subsequent"})

chat_first_token_seconds = Histogram(
    "agnes_chat_first_token_seconds",
    "Seconds from a chat turn being opened to the first token of the answer.",
    ["engine", "surface", "turn", "role"],
    buckets=_CHAT_START_BUCKETS,
    registry=REGISTRY,
)

chat_model_start_seconds = Histogram(
    "agnes_chat_model_start_seconds",
    "Seconds from a chat turn being opened to the model starting to think. "
    "Reported only when the runner emits a thinking activity frame.",
    ["engine", "surface", "turn", "role"],
    buckets=_CHAT_START_BUCKETS,
    registry=REGISTRY,
)


def _bounded_chat_surface(surface: str) -> str:
    from app.chat.types import Surface

    return surface if surface in {s.value for s in Surface} else "other"


def _chat_start_labels(engine: str, surface: str, turn: str) -> dict[str, str]:
    return {
        "engine": engine if engine in _CHAT_ENGINES else "other",
        "surface": _bounded_chat_surface(surface),
        "turn": turn if turn in _CHAT_TURNS else "other",
        "role": role_label(),
    }


def record_chat_first_token(engine: str, surface: str, turn: str, seconds: float) -> None:
    try:
        chat_first_token_seconds.labels(**_chat_start_labels(engine, surface, turn)).observe(seconds)
    except Exception:
        logger.exception("metrics: record_chat_first_token failed (non-fatal)")


def record_chat_model_start(engine: str, surface: str, turn: str, seconds: float) -> None:
    try:
        chat_model_start_seconds.labels(**_chat_start_labels(engine, surface, turn)).observe(seconds)
    except Exception:
        logger.exception("metrics: record_chat_model_start failed (non-fatal)")


class _QueuedJobsCollector:
    """Scrape-time collector for `agnes_jobs_queued` (+ `_capped` sibling)
    and `agnes_jobs_oldest_queued_age_seconds`.

    See the module docstring for the full design rationale. `collect()` is
    called by `REGISTRY.collect()` (via `generate_latest()`) on every
    `/metrics` scrape — it queries `jobs_repo().list(status="queued")`
    directly, bounded by `_QUEUED_SCAN_LIMIT`, and MUST NOT raise: any
    failure here would otherwise 500 the entire `/metrics` response.

    `agnes_jobs_oldest_queued_age_seconds` reuses the SAME bounded query as
    `agnes_jobs_queued` (no second DB hit) — per kind, it's
    `now - min(created_at)` over the rows in that scan. Caveat: `list()`
    orders `created_at DESC`, so the bounded window holds the NEWEST rows;
    if the scan is capped (`agnes_jobs_queued_capped=1`), the true oldest
    row(s) may have been scanned out of the window and this value can
    UNDERSTATE the real oldest-queued age. Uncapped, it's exact.
    """

    def collect(self):
        role = role_label()
        replica = _REPLICA_ID
        try:
            from src.repositories import jobs_repo

            rows = jobs_repo().list(status="queued", limit=_QUEUED_SCAN_LIMIT + 1)
        except Exception:
            logger.exception("metrics: agnes_jobs_queued collector failed (non-fatal)")
            try:
                metrics_collector_errors_total.labels(collector="jobs_queued").inc()
            except Exception:
                logger.exception("metrics: failed to increment agnes_metrics_collector_errors_total")
            return

        capped = len(rows) > _QUEUED_SCAN_LIMIT
        rows = rows[:_QUEUED_SCAN_LIMIT]

        now = datetime.now(timezone.utc)
        counts: dict[str, int] = {}
        oldest_created_at: dict[str, datetime] = {}
        for row in rows:
            kind = _bounded_kind(row.get("kind") or "unknown")
            counts[kind] = counts.get(kind, 0) + 1

            created_at = row.get("created_at")
            if created_at is None:
                continue
            # DuckDB returns a naive TIMESTAMP (the value was written as
            # UTC — see JobsRepository.enqueue); Postgres's `DateTime
            # (timezone=True)` column returns a tz-aware one. Normalize
            # both to aware-UTC before comparing/subtracting.
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)
            else:
                created_at = created_at.astimezone(timezone.utc)
            current_oldest = oldest_created_at.get(kind)
            if current_oldest is None or created_at < current_oldest:
                oldest_created_at[kind] = created_at

        queued_family = GaugeMetricFamily(
            "agnes_jobs_queued",
            "Number of queued jobs by kind, sampled at scrape time (bounded scan — see "
            "agnes_jobs_queued_capped). Global queue depth: every replica samples the same "
            "shared queue, so this value is identical across replica/role. Use max() by (kind), "
            "never sum() — summing N-counts the true depth by the number of scraped replicas.",
            labels=["kind", "role", "replica"],
        )
        for kind, count in counts.items():
            queued_family.add_metric([kind, role, replica], count)
        yield queued_family

        capped_family = GaugeMetricFamily(
            "agnes_jobs_queued_capped",
            "1 if the last agnes_jobs_queued scrape hit the query cap "
            "(counts may undercount true queue depth), else 0. Global flag like "
            "agnes_jobs_queued — identical across replica/role; use max(), not sum().",
            labels=["role", "replica"],
        )
        capped_family.add_metric([role, replica], 1.0 if capped else 0.0)
        yield capped_family

        oldest_age_family = GaugeMetricFamily(
            "agnes_jobs_oldest_queued_age_seconds",
            "Age in seconds of the oldest queued job, by kind (now - min(created_at) over "
            "the same bounded agnes_jobs_queued scan — see agnes_jobs_queued_capped for the "
            "undercount caveat, which also means this value can UNDERSTATE the true oldest "
            "age when capped). Global queue-lag reading: every replica samples the same "
            "shared queue, so this value is identical across replica/role. Use max() by "
            "(kind), never sum() — summing is meaningless for an age value and N-counts the "
            "same reading by the number of scraped replicas.",
            labels=["kind", "role", "replica"],
        )
        for kind, created_at in oldest_created_at.items():
            oldest_age_family.add_metric([kind, role, replica], (now - created_at).total_seconds())
        yield oldest_age_family


# Registered once at import time. Safe because REGISTRY has auto_describe=False
# (the CollectorRegistry() default) — register() therefore never calls
# collect() itself, so this does NOT touch the DB at import time (only real
# /metrics scrapes do).
REGISTRY.register(_QueuedJobsCollector())


# ---------------------------------------------------------------------------
# Coordination + readiness metrics (task 3) — see module docstring.
# ---------------------------------------------------------------------------


def _bump_collector_error(collector: str) -> None:
    """Increment `agnes_metrics_collector_errors_total{collector=...}`,
    swallowing its own failure — same defensive pattern `_QueuedJobsCollector`
    inlines above, factored out here since `_CoordinationReadinessCollector`
    needs it three times (one per independent check)."""
    try:
        metrics_collector_errors_total.labels(collector=collector).inc()
    except Exception:
        logger.exception("metrics: failed to increment agnes_metrics_collector_errors_total")


class _CoordinationReadinessCollector:
    """Scrape-time collector for `agnes_coordination_up`,
    `agnes_coordination_backend_info`, and `agnes_readiness`.

    See the module docstring for the full design rationale. Like
    `_QueuedJobsCollector`, `collect()` is called by `REGISTRY.collect()` on
    every `/metrics` scrape and MUST NOT raise — each of the three checks
    below is wrapped in its own try/except so a failure in one still lets
    the other two (and every other collector on this REGISTRY) report
    normally on the same scrape.
    """

    def collect(self):
        role = role_label()
        replica = _REPLICA_ID

        # -- agnes_coordination_up -------------------------------------------
        up_family = GaugeMetricFamily(
            "agnes_coordination_up",
            "1 if coordination().ping() succeeded at this scrape, else 0. One "
            "blocking network round-trip per scrape when the backend is redis, "
            "bounded by the redis client's socket_timeout/socket_connect_timeout "
            "(see app.coordination.factory) — see module docstring.",
            labels=["role", "replica"],
        )
        try:
            from app.coordination.factory import coordination

            up = 1.0 if coordination().ping() else 0.0
        except Exception:
            logger.exception("metrics: agnes_coordination_up collector failed (non-fatal)")
            _bump_collector_error("coordination")
            up = 0.0
        up_family.add_metric([role, replica], up)
        yield up_family

        # -- agnes_coordination_backend_info ---------------------------------
        # Base name "agnes_coordination_backend" — InfoMetricFamily appends
        # "_info" itself, landing on the series name
        # "agnes_coordination_backend_info" (see module docstring).
        backend_family = InfoMetricFamily(
            "agnes_coordination_backend",
            "Resolved coordination backend name (memory|redis) — see app.coordination.factory.resolve_backend_name.",
            labels=["role", "replica"],
        )
        try:
            from app.coordination.factory import resolve_backend_name

            backend_name = resolve_backend_name()
        except Exception:
            logger.exception("metrics: agnes_coordination_backend_info collector failed (non-fatal)")
            _bump_collector_error("coordination_backend")
            backend_name = "unknown"
        backend_family.add_metric([role, replica], {"backend": backend_name})
        yield backend_family

        # -- agnes_readiness --------------------------------------------------
        readiness_family = GaugeMetricFamily(
            "agnes_readiness",
            "1 if the wave-1 readiness canary (app.api.health_probes.readiness) "
            "currently reports ready, else 0 — the same value /readyz reports, "
            "exported as a scrapeable time series.",
            labels=["role", "replica"],
        )
        try:
            from app.api.health_probes import readiness

            ready = 1.0 if readiness.is_ready() else 0.0
        except Exception:
            logger.exception("metrics: agnes_readiness collector failed (non-fatal)")
            _bump_collector_error("readiness")
            ready = 0.0
        readiness_family.add_metric([role, replica], ready)
        yield readiness_family


# Registered once at import time — see the auto_describe=False note above
# _QueuedJobsCollector's registration; the same guarantee applies here (no
# ping()/DB/readiness read happens until a real /metrics scrape).
REGISTRY.register(_CoordinationReadinessCollector())


def _oldest_sync_age_by_connection(rows: list[dict[str, Any]], column: str, now: datetime) -> dict[str, float]:
    ages: dict[str, float] = {}
    for row in rows:
        at = row.get(column)
        if at is None:
            continue
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        cid = str(row["connection_id"])
        ages[cid] = max(ages.get(cid, 0.0), (now - at).total_seconds())
    return ages


def _never_synced_by_connection(rows: list[dict[str, Any]], column: str) -> dict[str, float]:
    flags: dict[str, float] = {}
    for row in rows:
        cid = str(row["connection_id"])
        flags[cid] = max(flags.get(cid, 0.0), 1.0 if row.get(column) is None else 0.0)
    return flags


def _crawl_stalled_by_connection(runs: list[dict[str, Any]]) -> dict[str, float]:
    from app.web.source_state import crawl_liveness_status

    stalled: dict[str, float] = {}
    for run in runs:
        cid = str(run["connection_id"])
        stalled[cid] = max(stalled.get(cid, 0.0), 1.0 if crawl_liveness_status(run) == "stalled" else 0.0)
    return stalled


def _bounded_connections(values: dict[str, float]) -> dict[str, float]:
    ranked = sorted(values.items(), key=lambda item: (-item[1], item[0]))
    bounded = dict(ranked[:_MAX_SHAREPOINT_CONNECTION_LABELS])
    rest = [value for _, value in ranked[_MAX_SHAREPOINT_CONNECTION_LABELS:]]
    if rest:
        bounded["other"] = max(rest)
    return bounded


def _connection_gauge(name: str, documentation: str, values: dict[str, float]) -> GaugeMetricFamily:
    family = GaugeMetricFamily(name, documentation, labels=["connection_id"])
    for cid, value in sorted(_bounded_connections(values).items()):
        family.add_metric([cid], value)
    return family


class _SharePointSyncCollector:
    def collect(self):
        try:
            families = self._families()
        except Exception:
            logger.exception("metrics: sharepoint sync collector failed (non-fatal)")
            _bump_collector_error("sharepoint_sync")
            return
        yield from families

    def _families(self) -> list[GaugeMetricFamily]:
        from app.switches import switch_value
        from src.repositories import extraction_runs_repo, sharepoint_drive_sync_repo
        from src.sharepoint_access import read_model

        if not switch_value("sharepoint"):
            return []
        drives = sharepoint_drive_sync_repo().sync_ages()
        runs = extraction_runs_repo().list_running()
        now = datetime.now(timezone.utc)
        families = []
        if read_model.current() == "document":
            families.append(
                _connection_gauge(
                    "agnes_sharepoint_content_stale_seconds",
                    "Seconds since the least recently synced content-managed drive of a SharePoint connection "
                    "committed a content round. A healthy drive commits at least every few minutes, because the "
                    "freshness dispatch polls every managed drive. Global value: use max(), never sum().",
                    _oldest_sync_age_by_connection(drives, "content_synced_at", now),
                )
            )
            families.append(
                _connection_gauge(
                    "agnes_sharepoint_content_unsynced",
                    "1 when a content-managed drive of a SharePoint connection has not committed its first content "
                    "round yet, else 0. Normal for minutes after a drive becomes managed; hours mean the first "
                    "round is stuck.",
                    _never_synced_by_connection(drives, "content_synced_at"),
                )
            )
        families.append(
            _connection_gauge(
                "agnes_sharepoint_acl_stale_seconds",
                "Seconds since the least recently read managed drive of a SharePoint connection read its "
                "permission changes, or since its last successful permission walk when it never read them. Global value: use "
                "max(), never sum().",
                _oldest_sync_age_by_connection(
                    [{**d, "acl_read_at": d.get("acl_read_at") or d.get("delta_synced_at")} for d in drives],
                    "acl_read_at",
                    now,
                ),
            )
        )
        families.append(
            _connection_gauge(
                "agnes_sharepoint_crawl_stalled",
                "1 when a running crawl of a SharePoint connection, or one of its shards, wrote no checkpoint "
                "for longer than extraction.stall_after_s, else 0. Absent when no crawl runs.",
                _crawl_stalled_by_connection(runs),
            )
        )
        return families


REGISTRY.register(_SharePointSyncCollector())


# No auth dependency — mirrors app/api/health_probes.py's unauthenticated LB
# probes. Internal scrape only; operators must not expose this publicly (see
# docs/observability.md).
router = APIRouter(tags=["metrics"])


@router.get(METRICS_PATH)
def metrics_endpoint() -> Response:
    return metrics_response()


_PREVIEW_REASONS = frozenset({"new_version", "backfill"})
_PREVIEW_RENDER_BUCKETS = (1, 2, 5, 10, 20, 30, 60, 120, float("inf"))

preview_outcomes_total = Counter(
    "agnes_artifact_preview_outcomes_total",
    "Artifact preview queue rows the preview service closed or retried, by why the row was queued "
    "(new_version, backfill) and its outcome (rendered, a skipped_* reason, retry_*, failed_*, discarded_*).",
    ["reason", "outcome", "role", "replica"],
    registry=REGISTRY,
)

preview_render_seconds = Histogram(
    "agnes_artifact_preview_render_seconds",
    "Time one artifact preview render took in the preview container, by outcome.",
    ["outcome", "role"],
    buckets=_PREVIEW_RENDER_BUCKETS,
    registry=REGISTRY,
)

preview_recycles_total = Counter(
    "agnes_artifact_preview_recycles_total",
    "Times the long-lived preview container was thrown away, by reason (a problem such as timeout or blank, "
    "or the age, renders and config schedule).",
    ["reason", "role", "replica"],
    registry=REGISTRY,
)


def _bounded_preview_label(value: str) -> str:
    text = str(value or "unknown")
    if len(text) > 48 or not all(ch.isalnum() or ch == "_" for ch in text):
        return "other"
    return text


def record_preview_outcome(reason: str, outcome: str, render_s: float | None) -> None:
    try:
        bounded_reason = reason if reason in _PREVIEW_REASONS else "other"
        bounded_outcome = _bounded_preview_label(outcome)
        preview_outcomes_total.labels(
            reason=bounded_reason, outcome=bounded_outcome, role=role_label(), replica=_REPLICA_ID
        ).inc()
        if render_s is not None:
            preview_render_seconds.labels(outcome=bounded_outcome, role=role_label()).observe(float(render_s))
    except Exception:
        logger.exception("metrics: failed to record an artifact preview outcome")


def record_preview_recycle(reason: str) -> None:
    try:
        preview_recycles_total.labels(
            reason=_bounded_preview_label(reason), role=role_label(), replica=_REPLICA_ID
        ).inc()
    except Exception:
        logger.exception("metrics: failed to record an artifact preview recycle")


artifact_searches_total = Counter(
    "agnes_artifact_searches_total",
    "Artifact searches ranked by relevance, by how they were answered.",
    ["mode", "partial", "role", "replica"],
    registry=REGISTRY,
)

search_model_calls_total = Counter(
    "agnes_search_model_calls_total",
    "Search-time calls to the embedding and re-ranking models, by result.",
    ["endpoint", "result", "role", "replica"],
    registry=REGISTRY,
)

artifact_live_phase_seconds = Histogram(
    "agnes_artifact_live_phase_seconds",
    "Time one step of answering an artifact's live-data state took, by step, recorded only when the step "
    "ran. manifest covers viewer_cache, entitlement and fetch_gate.",
    ["phase", "role"],
    registry=REGISTRY,
)

_ARTIFACT_LIVE_PHASES = (
    "version",
    "audience",
    "hold",
    "manifest",
    "manifest_cache_hit",
    "manifest_cache_miss",
    "manifest_cache_wait",
    "manifest_validate",
    "manifest_validate_failed",
    "viewer_cache",
    "entitlement",
    "fetch_gate",
    "approvals",
    "refresh_state",
    "frame",
    "refresh_admit",
    "refresh_deps",
    "refresh_handler_wait",
    "refresh_handler",
    "refresh_thread_start",
    "refresh_setup",
    "refresh_lease_wait",
    "refresh_prepare",
    "refresh_queue_wait",
    "refresh_slot_wait",
    "refresh_ready",
    "refresh_entry_prepare",
    "refresh_query",
    "refresh_entry_finish",
    "refresh_publish",
    "refresh_pg_wait",
    "refresh_certified",
    "refresh_certified_join",
    "refresh_fetches",
    "refresh_commit",
    "refresh_keep",
    "refresh_finish",
    "refresh_total",
)

_SEARCH_MODES = ("semantic", "degraded")
_SEARCH_MODEL_ENDPOINTS = ("embeddings", "reranker")
_SEARCH_MODEL_RESULTS = ("ok", "error", "timeout", "paused")


def record_artifact_search(mode: str, partial: bool) -> None:
    try:
        artifact_searches_total.labels(
            mode=mode if mode in _SEARCH_MODES else "other",
            partial="true" if partial else "false",
            role=role_label(),
            replica=_REPLICA_ID,
        ).inc()
    except Exception:
        logger.exception("metrics: failed to record an artifact search")


def record_search_model_call(endpoint: str, result: str) -> None:
    try:
        search_model_calls_total.labels(
            endpoint=endpoint if endpoint in _SEARCH_MODEL_ENDPOINTS else "other",
            result=result if result in _SEARCH_MODEL_RESULTS else "other",
            role=role_label(),
            replica=_REPLICA_ID,
        ).inc()
    except Exception:
        logger.exception("metrics: failed to record a search model call")


class _ArtifactPreviewQueueCollector:
    def collect(self):
        try:
            from src.artifacts.previews import available

            if not available():
                return
            from src.repositories import artifact_previews_repo

            stats = artifact_previews_repo().queue_stats()
        except Exception:
            logger.exception("metrics: artifact preview queue collector failed (non-fatal)")
            _bump_collector_error("artifact_previews")
            return
        depth = GaugeMetricFamily(
            "agnes_artifact_preview_queue_depth",
            "Artifact preview queue rows waiting or rendering, by status, sampled at scrape time. Global value: "
            "use max(), never sum().",
            labels=["status"],
        )
        depth.add_metric(["queued"], float(stats["queued"]))
        depth.add_metric(["running"], float(stats["running"]))
        yield depth
        oldest = GaugeMetricFamily(
            "agnes_artifact_preview_oldest_queued_age_seconds",
            "Age in seconds of the oldest queued artifact preview row, 0 when none waits. Keeps rising while the "
            "preview service makes no progress (for example apps-runner is down). Global value: use max().",
        )
        oldest.add_metric([], float(stats["oldest_queued_age_s"] or 0.0))
        yield oldest


REGISTRY.register(_ArtifactPreviewQueueCollector())


_WORKFLOW_TICK_BUCKETS = (0.1, 0.5, 1, 2, 5, 10, 30, 60, 120, 300, float("inf"))

_WORKFLOW_TICK_RESULTS = frozenset({"done", "waiting", "abandoned", "error"})

_WORKFLOW_OPEN_STATES = ("queued", "running", "waiting_for_approval", "blocked", "outcome_unknown")

workflow_tick_duration_seconds = Histogram(
    "agnes_workflow_tick_duration_seconds",
    "Seconds one tick of a workflow run took, by result: done (the run ended), waiting (it sleeps until its "
    "next wake), abandoned (the worker lost its lease) or error (the tick raised).",
    ["result", "role"],
    buckets=_WORKFLOW_TICK_BUCKETS,
    registry=REGISTRY,
)

workflow_sweep_duration_seconds = Gauge(
    "agnes_workflow_sweep_duration_seconds",
    "Seconds the last workflow sweep took in this process (start due schedules, expire approvals and tasks, "
    "queue open runs that lost their job). The sweep runs every minute, so a value near 60 means it no longer "
    "keeps up.",
    ["role", "replica"],
    registry=REGISTRY,
)


def record_workflow_tick(result: str, seconds: float) -> None:
    try:
        workflow_tick_duration_seconds.labels(
            result=result if result in _WORKFLOW_TICK_RESULTS else "error", role=role_label()
        ).observe(seconds)
    except Exception:
        logger.exception("metrics: record_workflow_tick failed (non-fatal)")


def record_workflow_sweep(seconds: float) -> None:
    try:
        workflow_sweep_duration_seconds.labels(role=role_label(), replica=_REPLICA_ID).set(seconds)
    except Exception:
        logger.exception("metrics: record_workflow_sweep failed (non-fatal)")


class _WorkflowRunsCollector:
    def collect(self):
        try:
            from src.repositories import use_pg

            if not use_pg():
                return
            from src.repositories import workflow_engine_repo

            stats = workflow_engine_repo().open_run_stats()
        except Exception:
            logger.exception("metrics: workflow runs collector failed (non-fatal)")
            _bump_collector_error("workflow_runs")
            return
        now = datetime.now(timezone.utc)
        found = {row["state"]: row for row in stats["runs"]}
        open_runs = GaugeMetricFamily(
            "agnes_workflow_runs_open",
            "Live workflow runs that have not ended, by state, sampled at scrape time. Global value: use max(), "
            "never sum().",
            labels=["state"],
        )
        oldest = GaugeMetricFamily(
            "agnes_workflow_runs_oldest_open_age_seconds",
            "Age in seconds of the oldest live workflow run in each open state, 0 when none: from when it was "
            "created, and for blocked runs from when they became blocked. Global value: use max().",
            labels=["state"],
        )
        for state in _WORKFLOW_OPEN_STATES:
            row = found.get(state) or {}
            open_runs.add_metric([state], float(row.get("runs") or 0))
            started = row.get("oldest")
            if isinstance(started, datetime):
                if started.tzinfo is None:
                    started = started.replace(tzinfo=timezone.utc)
                oldest.add_metric([state], max((now - started).total_seconds(), 0.0))
            else:
                oldest.add_metric([state], 0.0)
        yield open_runs
        yield oldest
        unknown = GaugeMetricFamily(
            "agnes_workflow_outcomes_unknown",
            "Writes of live workflow runs whose outcome is not known and waits for a person to settle it, "
            "sampled at scrape time. Global value: use max().",
        )
        unknown.add_metric([], float(stats["unknown_outcomes"]))
        yield unknown


REGISTRY.register(_WorkflowRunsCollector())


_WORKFLOW_SKIP_REASONS = frozenset({"paused", "inactive", "open_run", "other"})

workflow_schedule_slots_skipped_total = Counter(
    "agnes_workflow_schedule_slots_skipped_total",
    "Scheduled workflow slots the sweep did not start, by reason: paused (the workflow is paused), inactive "
    "(no active version) or open_run (the previous run is still open). Each slot counts once.",
    ["reason", "role", "replica"],
    registry=REGISTRY,
)


def record_workflow_skipped_slot(reason: str) -> None:
    try:
        workflow_schedule_slots_skipped_total.labels(
            reason=reason if reason in _WORKFLOW_SKIP_REASONS else "other", role=role_label(), replica=_REPLICA_ID
        ).inc()
    except Exception:
        logger.exception("metrics: record_workflow_skipped_slot failed (non-fatal)")


def record_artifact_live_phase(phase: str, seconds: float) -> None:
    try:
        artifact_live_phase_seconds.labels(
            phase=phase if phase in _ARTIFACT_LIVE_PHASES else "other",
            role=role_label(),
        ).observe(seconds)
    except Exception:
        logger.exception("metrics: failed to record an artifact live-data phase")


@contextlib.contextmanager
def artifact_live_phase(phase: str) -> Iterator[None]:
    started = time.perf_counter()
    try:
        yield
    finally:
        record_artifact_live_phase(phase, time.perf_counter() - started)


artifact_viewer_ledger_accesses_total = Counter(
    "agnes_artifact_viewer_ledger_accesses_total",
    "Reads and writes of the per-reader live-data keys (results, ledgers, inputs, fetches), by the consumer "
    "that made them and the operation, counted per attempt including misses and failures.",
    ["consumer", "op", "role"],
    registry=REGISTRY,
)

ARTIFACT_LEDGER_CONSUMERS = (
    "reader_snapshot",
    "refresh_viewer",
    "agent_access",
    "agent_unsupported",
    "home_pins",
    "monitoring",
    "prepared_numbers",
    "numbers_page",
    "chat_grounding",
    "render_trace",
    "action_inputs",
    "certified_input",
    "unattributed",
)
_ARTIFACT_LEDGER_OPS = ("read", "write")


def record_artifact_viewer_ledger_access(consumer: str, op: str) -> None:
    try:
        artifact_viewer_ledger_accesses_total.labels(
            consumer=consumer if consumer in ARTIFACT_LEDGER_CONSUMERS else "unattributed",
            op=op if op in _ARTIFACT_LEDGER_OPS else "write",
            role=role_label(),
        ).inc()
    except Exception:
        logger.exception("metrics: failed to record an artifact ledger access")
