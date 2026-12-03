"""Live data for an artifact: run its queries, cache or store the results.

Spec: ``docs/superpowers/specs/2026-09-22-artifacts-wave2-design.md`` §2.
This is the service the reader host's ``/data`` routes and the worker
refresh job both call; it owns three decisions and nothing else owns them:

**Whose authority runs the SQL.** ``shared`` runs every query under the
artifact's ``data_identity_user_id`` — an admin-managed service account —
and the result is ONE snapshot every reader sees. ``viewer`` runs them as
the person looking, so the table access policies bind to that person, and
the result is cached for that person alone and never stored. The two modes
are different products (a dashboard vs. a per-rep report) and the difference
is entirely which user dict reaches
:meth:`src.artifacts.query_runner.CatalogRunner.run`, which is why that dict
is resolved here, once, per mode.

**When a refresh may happen at all.** The author sets
``refresh_min_interval_s``; an earlier request is not an error but an answer
— the last result plus ``next_allowed_at`` — because the caller is a
document rendering a panel, and "429" would just make it show nothing.

**What a failure does.** A transient one keeps the previous snapshot and
records ``last_error``. A refresh that blanked the dashboard because the
warehouse was briefly down would be worse than stale data honestly labelled,
and the trusted reader chrome (never the author's own script) is what shows
the label. An AUTHORIZATION failure is the opposite case: the identity may no
longer read what the query reads, so its previous rows are exactly what must
stop being served — they are dropped, and the reason is recorded instead.
An access-policy failure counts as one: the query layer refuses rather than
read unfiltered, so the rows the policy would now allow are unknown.
Cached viewer rows are also re-checked every time they are served, not only
when they are refreshed: against the viewer's current access to every table
the statement reads (registry ids resolved by the query path's own matchers
and stored with the result) and against the access-policy revision the rows
were produced under. Rows a failed refresh carries forward keep their
original expiry. An empty result is a SUCCESS: zero rows is an answer.

Ordering, as everywhere in this subsystem: objects first, rows second, and
the rows go in ONE transaction guarded by a fencing check
(``generation > latest`` and the head version has not moved), so a slow
refresh whose run was superseded writes nothing rather than resurrecting a
stale result over a newer one.
"""

from __future__ import annotations

import contextlib
import contextvars
import functools
import hashlib
import json
import logging
import math
import secrets
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from src.access_policy_time import bound_crossed
from src.artifacts import (
    certified_entries,
    certified_input_live,
    error_text,
    fetch_live,
    manifest_cache,
    provenance,
    query_timing,
    reader_params,
    refresh_timing,
    result_records,
    row_cap,
    row_cap_notify,
    verified_metrics,
)
from src.artifacts.audience import COMPUTE
from src.artifacts.data_reads import read_fresh, read_once_per_request
from src.artifacts.errors import ArtifactError
from src.artifacts.queries import HARD_MAX_ROWS, Manifest, parse_manifest, validate_manifest
from src.job_priority import PERSON_STARTED
from src.product_events import emit as product_events
from src.request_memo import active as request_memo_active
from src.request_memo import memoized
from src.result_rows import max_result_bytes
from src.semantic.metric_compiler import CompileError
from src.source_access import bq_references
from src.table_registry_read_scope import ensure_table_registry_read_scope

log = logging.getLogger(__name__)

MANIFEST_PREFETCH_WORKERS = 4
_MANIFEST_READS = ThreadPoolExecutor(max_workers=MANIFEST_PREFETCH_WORKERS, thread_name_prefix="artifact-manifest")
_MANIFEST_READ_SLOTS = threading.BoundedSemaphore(MANIFEST_PREFETCH_WORKERS)


def _prefetch_manifest_bytes(store: Any, key: str) -> Future:
    _MANIFEST_READ_SLOTS.acquire()
    try:
        future = _MANIFEST_READS.submit(store.get_bytes, key)
    except BaseException:
        _MANIFEST_READ_SLOTS.release()
        raise
    future.add_done_callback(lambda _: _MANIFEST_READ_SLOTS.release())
    return future


VIEWER_RUN_LEASE_PREFIX = "artview-run"
VIEWER_RUN_LEASE_TIMEOUTS = 2
VIEWER_RUN_LEASE_MARGIN_S = 30
VIEWER_RUN_JOIN_TIMEOUTS = 3


class _ViewerRunGuard:
    def __init__(self, cache: Any, name: str, ttl_s: int) -> None:
        self.cache = cache
        self.name = name
        self.ttl_s = ttl_s
        self.holder = uuid4().hex
        self.held = False
        self._stop = threading.Event()

    def claim(self, *, wait_s: float, seen: str | None) -> bool:
        from app.coordination.base import CoordinationUnavailable

        deadline = fetch_live._clock() + wait_s
        try:
            while not self.cache.lease_acquire(self.name, self.holder, ttl_s=self.ttl_s):
                owner = self.cache.lease_owner(self.name)
                if owner is not None:
                    fetch_live._wait_for(self.cache, self.name, owner, deadline)
                    if self._finished_since(seen):
                        refresh_timing.put("lease_outcome", "joined_finished")
                        return False
                if fetch_live._clock() >= deadline:
                    refresh_timing.put("lease_outcome", "timed_out")
                    return False
        except CoordinationUnavailable:
            log.warning("artifacts: viewer refresh %s runs unguarded, coordination is unavailable", self.name)
            refresh_timing.put("lease_outcome", "unguarded")
            return True
        self.held = True
        try:
            if self._finished_since(seen):
                self.release()
                refresh_timing.put("lease_outcome", "joined_finished")
                return False
            threading.Thread(target=self._keep, name="artifact-viewer-run-lease", daemon=True).start()
        except BaseException:
            self.release()
            raise
        refresh_timing.put("lease_outcome", "acquired")
        return True

    def last_finished(self) -> str | None:
        try:
            raw = self.cache.kv_get(self._finished_key())
            run = json.loads(raw).get("run") if raw else ""
        except Exception:
            log.warning("artifacts: could not read the end of viewer refresh %s", self.name, exc_info=True)
            return None
        return run if isinstance(run, str) else None

    def finished(self) -> None:
        if not self.held:
            return
        try:
            self.cache.kv_set(self._finished_key(), json.dumps({"run": self.holder}), ttl_s=self.ttl_s)
        except Exception:
            log.warning("artifacts: could not record the end of viewer refresh %s", self.name, exc_info=True)

    def _finished_key(self) -> str:
        return f"{self.name}:finished"

    def _finished_since(self, seen: str | None) -> bool:
        if seen is None:
            return False
        current = self.last_finished()
        return bool(current) and current != seen

    def _keep(self) -> None:
        from app.coordination.base import CoordinationUnavailable

        while not self._stop.wait(max(1.0, self.ttl_s / 3)):
            try:
                if not self.cache.lease_renew(self.name, self.holder, ttl_s=self.ttl_s):
                    log.warning("artifacts: viewer refresh %s lost its lease before it finished", self.name)
                    return
            except CoordinationUnavailable:
                log.warning("artifacts: viewer refresh %s could not renew its lease", self.name)

    def release(self) -> None:
        self._stop.set()
        if not self.held:
            return
        try:
            self.cache.lease_release(self.name, self.holder)
            self.cache.publish(fetch_live._done_channel(self.name), self.holder)
        except Exception:
            log.warning("artifacts: could not announce the end of viewer refresh %s", self.name, exc_info=True)


#: Worker job kind Task 4 implements; named here because
#: :meth:`LiveDataService.enqueue_refresh` is what puts rows on the queue.
REFRESH_JOB_KIND = "artifacts-refresh"

_TIME_BOUND_TEXT = (
    "the access rule on this data has a time limit that passed after these rows were computed; "
    "refresh to see what it allows now"
)

_LAPSE_TEXT = {
    verified_metrics.APPROVAL_REVOKED: "the approval of this metric was revoked, so no rows are shown",
    verified_metrics.DEFINITION_CHANGED: (
        "this metric changed after it was approved; publish a new version to use the updated definition"
    ),
    **certified_entries.LAPSE_TEXT,
}


class _EntryLapsed(ArtifactError):
    def __init__(self, reason: str, message: str) -> None:
        super().__init__("certified_query_lapsed", 409, message)
        self.reason = reason


def _certified_run_scope(fn: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(fn)
    def run(*args: Any, **kwargs: Any) -> Any:
        with certified_entries.run_scope():
            return fn(*args, **kwargs)

    return run


def _answered_in_fresh_scope(fn: Callable[..., Callable[[], dict]]) -> Callable[..., dict]:
    @functools.wraps(fn)
    def run(*args: Any, **kwargs: Any) -> dict:
        with certified_entries.run_scope():
            answer = fn(*args, **kwargs)
        with certified_entries.run_scope():
            return read_once_per_request(answer)()

    return run


class _CatalogOnce:
    def __init__(self, read: Callable[[], Any]) -> None:
        self._read = read
        self._lock = threading.Lock()
        self._rows: list[dict[str, Any]] | None = None

    def list_all(self) -> list[dict[str, Any]]:
        from src.artifacts.queries import remote_catalog_snapshot

        with self._lock:
            if self._rows is None:
                self._rows = remote_catalog_snapshot(self._read())[0]
            return self._rows


_REMOTE_GATE: contextvars.ContextVar[_CatalogOnce | None] = contextvars.ContextVar("artifact_remote_gate", default=None)


def _remote_gate_scope(fn: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(fn)
    def scoped(self: LiveDataService, *args: Any, **kwargs: Any) -> Any:
        with self.remote_gate_batch():
            return fn(self, *args, **kwargs)

    return scoped


def _lapse_message(resolution: Any) -> str:
    return getattr(resolution, "message", None) or _LAPSE_TEXT[resolution.lapse]


def _aware(value: Any) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _soonest_due(groups: dict[str, datetime]) -> datetime | None:
    nxt = min(groups.values()) if groups else None
    return nxt if nxt is not None and nxt > datetime.now(UTC) else None


def _settings_fingerprint(artifact: dict) -> tuple:
    """What a shared refresh ran under: a change to any of it between the
    run's start and its commit fences the run (see ``refresh_shared``).
    ``data_generation`` moves whenever the producer (mode, account,
    ``remote_allowed``) changes; the explicit fields keep the fence honest
    even if a writer forgot to bump it. A sharing change does not fence the
    run: it changes who may read, not what the run produces."""
    return (
        int(artifact.get("data_generation") or 0),
        artifact.get("data_mode") or "none",
        artifact.get("data_identity_user_id"),
        bool(artifact.get("remote_allowed")),
    )


class LiveDataService:
    """Live data for one instance's artifacts.

    Every collaborator is injected: the two repositories, the object store,
    the query runner, the coordination cache and the limits dict. Tests
    drive a fake runner and an in-memory cache — a real run needs an
    analytics DuckDB, a table registry and a bucket, none of which say
    anything about the cadence, fencing and failure rules this class exists
    to get right.
    """

    def __init__(
        self,
        *,
        repo: Any,
        data_repo: Any,
        store: Any,
        runner: Any,
        cache: Any,
        limits: dict,
        users_repo: Any = None,
        jobs_repo: Any = None,
        catalog_repo: Any = None,
        audience_check: Callable[[dict], bool] | None = None,
        table_access: Callable[[dict, str], bool] | None = None,
        dependency_resolver: Callable[[str], list[str]] | None = None,
        policy_fingerprint: Callable[[str, dict], str | None] | None = None,
        viewer_gate: Callable[[dict, Any], dict | None] | None = None,
    ) -> None:
        self.repo = repo
        self.data_repo = data_repo
        self.store = store
        self.runner = runner
        self.cache = cache
        self.limits = limits
        self._users = users_repo
        self._jobs = jobs_repo
        self._catalog = catalog_repo
        #: ``artifact -> bool`` — the audience rule; defaults to
        #: :func:`src.artifacts.audience.audience_covers`.
        self._audience_check = audience_check
        #: ``(user, table_id) -> bool`` — defaults to
        #: :func:`src.rbac.can_access_table`, the check the query path runs.
        self._table_access = table_access
        #: ``sql -> [registry id]`` — the tables a statement reads, raising
        #: when any reference cannot be resolved; defaults to
        #: :func:`app.api.query.resolve_table_dependencies` over
        #: :attr:`catalog`, the execution path's own matchers.
        self._dependency_resolver = dependency_resolver
        #: ``(table_id, user) -> str | None`` — the access-policy revision a
        #: viewer's rows of that table were filtered under; defaults to
        #: :func:`src.access_policy.policy_fingerprint`.
        self._policy_fingerprint = policy_fingerprint
        self._viewer_gate = viewer_gate

    # -- collaborators resolved lazily so the service is constructible in a
    # test with no repository factory wired up -------------------------------

    @property
    def users(self) -> Any:
        if self._users is None:
            from src.repositories import users_repo

            self._users = users_repo()
        return self._users

    @property
    def jobs(self) -> Any:
        if self._jobs is None:
            from src.repositories import jobs_repo

            self._jobs = jobs_repo()
        return self._jobs

    @property
    def catalog(self) -> Any:
        if self._catalog is None:
            from src.repositories import table_registry_repo

            return table_registry_repo()
        from src.table_registry_read_scope import within_read_scope

        return within_read_scope(self._catalog)

    # ------------------------------------------------------------------
    # reading
    # ------------------------------------------------------------------

    def manifest(self, artifact: dict) -> Manifest:
        """The head version's validated query manifest.

        Re-validated here, not trusted from publish time: a table can turn
        ``remote`` and ``remote_allowed`` can be switched off while the
        bundle — immutable by design — keeps saying what it said.
        """
        key = ("artifact_manifest", artifact["id"], artifact.get("head_version"), bool(artifact.get("remote_allowed")))
        return memoized(key, lambda: self._current_manifest(artifact), on=self.repo)

    def _current_manifest(self, artifact: dict) -> Manifest:
        generation = manifest_cache.admit()
        if generation is None:
            return self._load_manifest(artifact)
        remote_allowed = bool(artifact.get("remote_allowed"))
        try:
            catalog = self.catalog
            namespace = manifest_cache.identity(catalog)
            version = self._manifest_version(artifact)
            rows, fingerprint = (
                ([], None)
                if remote_allowed
                else manifest_cache.remote_snapshot(namespace, catalog.list_all, generation)
            )
            key = (version, namespace, fingerprint, manifest_cache.settings_key())
        except Exception:
            log.warning("artifacts: no kept manifest for %s; validating it now", artifact.get("id"), exc_info=True)
            return manifest_cache.uncached(lambda: self._load_manifest(artifact))
        return manifest_cache.lookup(key, generation, lambda: self._load_manifest(artifact, catalog=rows))

    def _manifest_version(self, artifact: dict) -> tuple[Any, ...]:
        return (
            manifest_cache.identity(self.repo),
            manifest_cache.identity(self.store),
            artifact["id"],
            artifact.get("head_version"),
            bool(artifact.get("remote_allowed")),
        )

    @contextlib.contextmanager
    def prefetch_manifests(self, artifacts: Sequence[dict]) -> Iterator[None]:
        if len(artifacts) > MANIFEST_PREFETCH_WORKERS:
            raise ValueError("a manifest prefetch batch exceeds the read limit")
        if not request_memo_active():
            yield
            return
        pending = memoized(("artifact_manifest_prefetch",), dict)
        created: dict[str, Future] = {}
        try:
            for artifact in artifacts:
                version = self._head_version(artifact)
                key = (version or {}).get("queries_key")
                if not key:
                    continue
                if key not in pending:
                    created[key] = pending[key] = _prefetch_manifest_bytes(self.store, key)
            yield
        finally:
            for key, future in created.items():
                pending.pop(key, None)
                future.cancel()

    def _load_manifest(self, artifact: dict, *, catalog: Any = None) -> Manifest:
        raw = self._stored_manifest(artifact)
        if raw is None:
            from src.artifacts.queries import EMPTY

            return EMPTY
        return validate_manifest(
            raw,
            remote_allowed=bool(artifact.get("remote_allowed")),
            catalog=self.catalog if catalog is None else catalog,
            trusted=True,
        ).bound_to(artifact["id"])

    def _reader_capability(self, query: Any) -> dict[str, Any]:
        from app.instance_config import get_metric_governance_enabled

        if query.parameters:
            declared = reader_params.projection(query)
            return {"parameters": declared} if declared is not None else {}
        if not get_metric_governance_enabled():
            return {}
        capability: dict[str, Any] = {"reader_filters": [], "reader_time_range": False}
        if query.metric is None:
            return capability
        from src.artifacts.filtered_runs import FilteredRuns

        runs = FilteredRuns(self)
        try:
            _approval, allowed, allow_range = runs._policy(query)
            reasons = runs.policy_reasons(query)
        except Exception:
            return capability
        return {"reader_filters": sorted(allowed), "reader_time_range": allow_range, **reasons}

    def manifest_for(self, artifact: dict, *, viewer: dict | None = None) -> dict:
        """What ``GET /p/{s}/data`` answers: queries, mode and freshness."""
        from app.instance_config import get_metric_governance_enabled
        from app.observability.metrics import artifact_live_phase

        mode = artifact.get("data_mode") or "none"
        manifest = self.manifest(artifact) if mode != "none" else parse_manifest(None)
        rows = self._current_rows(artifact, manifest) if mode == "shared" else {}
        withheld = mode == "shared" and bool(rows) and self._shared_bigquery_refused(artifact)
        stale = self._stale_shared_rows(manifest, rows) if mode == "shared" and rows and not withheld else set()
        cached = None
        if mode == "viewer" and viewer:
            with artifact_live_phase("viewer_cache"):
                cached = self._viewer_cached(artifact, viewer)
        stored_results = (cached or {}).get("results") or {}
        entitled: dict[str, Any] = {}
        if cached is not None and viewer:
            with artifact_live_phase("entitlement"):
                entitled = self._entitled(artifact, manifest, viewer, stored_results)
        groups = (
            self._viewer_groups(artifact, manifest, viewer, cached, entitled) if mode == "viewer" and viewer else None
        )
        if cached is not None and viewer:
            cached = {**cached, "results": entitled}
        if mode == "viewer" and viewer:
            cached = self._with_refused_inputs(manifest, viewer, cached)
        missing = [
            q.name
            for q in manifest.queries
            if getattr(q, "over_fetches", False) and q.name not in ((cached or {}).get("results") or {})
        ]
        if mode == "viewer" and viewer and missing:
            from src.artifacts import fetch_live

            with artifact_live_phase("fetch_gate"):
                refused = fetch_live.refused_entry(manifest, viewer, artifact)
            if refused is not None:
                cached = cached or {"refreshed_at": None}
                cached = {**cached, "results": {**(cached.get("results") or {}), **{n: refused for n in missing}}}
        now = datetime.now(UTC)
        due = self._auto_refresh_due(artifact, manifest, rows, now) if mode == "shared" and not withheld else set()
        if not get_metric_governance_enabled():
            due = set()
        queries = []
        for query in manifest.queries:
            entry: dict[str, Any] = {
                "name": query.name,
                "description": query.description,
                "max_rows": query.max_rows,
                "refreshed_at": None,
                "stale_seconds": None,
                "row_count": None,
                "truncated": False,
                "last_error": None,
                # When a refresh last TRIED this query — differs from
                # `refreshed_at` exactly when the latest attempt failed.
                "last_attempt_at": None,
                **query_timing.of(None),
                "auto_refresh_due": query.name in due,
            }
            entry.update(self._reader_capability(query))
            if getattr(query, "over_fetches", False):
                entry["over"] = "fetches"
            if mode == "viewer" and certified_entries.reads_inputs(query):
                entry["own_sign_in"] = True
            served_row: dict | None = None
            if mode == "shared" and query.name in rows:
                row = rows[query.name]
                refreshed = _aware(row.get("refreshed_at"))
                held = self._certified_hold(artifact, query, row, "shared")
                unverified = None
                if not withheld and held is None:
                    timed_out = self._shared_time_withheld(query, row)
                    unverified = _TIME_BOUND_TEXT if timed_out else self._withholding_reason(query, row, now)
                hidden = withheld or query.name in stale or held is not None or unverified is not None
                served_row = None if hidden else row
                reason = held.message if held is not None else unverified
                entry.update(
                    result_generation=int(row.get("generation") or 0),
                    refreshed_at=_iso(refreshed),
                    stale_seconds=int((now - refreshed).total_seconds()) if refreshed else None,
                    row_count=None if hidden else row.get("row_count"),
                    truncated=False if hidden else bool(row.get("truncated")),
                    last_error=reason if hidden else row.get("last_error"),
                    last_attempt_at=_iso(_aware(row.get("last_attempt_at"))),
                    **query_timing.of(None if hidden else row),
                )
                if hidden:
                    entry["withheld"] = True
            elif cached is not None:
                result = (cached.get("results") or {}).get(query.name) or {}
                served_row = result
                own = mode == "viewer" and certified_entries.reads_inputs(query)
                stamp = result.get("refreshed_at") if own or not result else _viewer_refreshed_at(cached, result)
                refreshed = _aware_iso(stamp)
                entry.update(
                    refreshed_at=stamp,
                    stale_seconds=int((now - refreshed).total_seconds()) if refreshed else None,
                    row_count=result.get("row_count"),
                    truncated=bool(result.get("truncated")),
                    last_error=result.get("error"),
                    last_attempt_at=result.get("last_attempt_at") or (cached.get("refreshed_at") if result else None),
                    **query_timing.of(result),
                )
                if result.get("withheld"):
                    entry.update(withheld=True, **query_timing.of(None))
                from src.artifacts import fetch_live

                if result.get("run_date"):
                    entry["run_date"] = result["run_date"]
                entry.update(fetch_live.reader_fields(result))
                kept = stored_results.get(query.name) or {}
                verifies = query.metric is not None or query.certified is not None
                absent_columns = certified_entries.missing_columns(kept.get("evidence"))
                if viewer and (absent_columns or (verifies and result)):
                    verification = self._viewer_verification(query, viewer, kept, result, now)
                    if absent_columns and verification["missing_columns"]:
                        entry["missing_columns"] = verification["missing_columns"]
                    if verifies and result.get("refreshed_at") and verified_metrics.withholds_rows(verification):
                        entry.update(
                            row_count=None,
                            truncated=False,
                            last_error=result.get("error") or verification["reason"],
                            withheld=True,
                            **query_timing.of(None),
                        )
            refusal = row_cap.stored_refusal(query.name, served_row)
            if refusal is not None:
                entry.update(
                    refreshed_at=None,
                    stale_seconds=None,
                    row_count=None,
                    truncated=False,
                    last_error=refusal.message,
                    error_code=row_cap.CODE,
                    result_duration_ms=None,
                )
            queries.append(entry)
        next_at = _soonest_due(groups) if groups is not None else self.next_allowed_at(artifact, viewer)
        return {
            "mode": mode,
            "queries": queries,
            "generation": self.data_repo.latest_generation(artifact["id"]) if mode == "shared" else 0,
            "refresh_min_interval_s": self._interval(artifact),
            "can_refresh": mode != "none" and next_at is None,
            "next_allowed_at": _iso(next_at),
        }

    def _timed_row(self, artifact: dict, query: Any, row: dict, now: datetime) -> dict | None:
        if self._certified_hold(artifact, query, row, "shared") is not None:
            return None
        return None if self._withholding_reason(query, row, now) is not None else row

    @staticmethod
    def _withholding_reason(query: Any, row: dict, now: datetime) -> str | None:
        if query is None or (query.metric is None and query.certified is None):
            return None
        if query.metric is not None and row.get("truncated"):
            return verified_metrics.lapse_reason(query, *verified_metrics.load_pinned(query))
        verification = verified_metrics.evaluate(query, mode="shared", row=row, has_object=True, now=now)
        if not verified_metrics.withholds_rows(verification):
            return None
        return str(verification.get("reason") or "the numbers of this query are withheld")

    def snapshot(
        self, artifact: dict, name: str, *, viewer: dict | None = None, include_rows: bool = True
    ) -> dict | None:
        """One query's current result, or ``None`` when there is not one yet.

        ``shared`` reads the stored object; ``viewer`` reads that viewer's
        own cache entry and nothing else — there is no shared fallback in
        ``viewer`` mode by design (§2.1), because the whole point of the mode
        is that one reader's rows are not another's.
        """
        mode = artifact.get("data_mode") or "none"
        now = datetime.now(UTC)
        # Only a name in the HEAD version's manifest is servable. A row (or a
        # cache entry) for a query the author has since removed is still in
        # the table until something deletes it, and "the token is valid for
        # this artifact" must not mean "every result this artifact ever
        # stored" -- a removed query is often removed because it showed too
        # much.
        manifest = self.manifest(artifact) if mode != "none" else parse_manifest(None)
        if name not in manifest.names:
            raise ArtifactError(
                "no_such_query",
                404,
                f"this artifact has no query named {name!r}",
                hint="GET /p/{share_id}/data lists the queries this artifact publishes",
            )
        if mode == "viewer" and viewer is not None:
            self.refuse_view_as_passthrough(artifact, viewer)
        if mode == "viewer":
            return self._viewer_snapshots(artifact, manifest, viewer, [name], include_rows, now)[name]
        self._refuse_shared_bigquery_in_passthrough(artifact)
        rows = self._current_rows(artifact, manifest)
        row = rows.get(name)
        if row is None:
            return None
        if name in self._stale_shared_rows(manifest, {name: row}):
            from src.source_access.refusals import SourceAccessRefusal
            from src.source_access.stored_results import stored_result_hint

            tables = self._tables_of(manifest.get(name))
            raise SourceAccessRefusal(
                "passthrough_path_unsupported",
                hint=stored_result_hint(row.get("source_bases"), self._table_rows(tables or [])),
            )
        refreshed = _aware(row.get("refreshed_at"))
        query = manifest.get(name)
        if self._shared_time_withheld(query, row):
            return {
                "columns": [],
                **({"rows": []} if include_rows else {}),
                "row_count": None,
                "truncated": False,
                "refreshed_at": _iso(refreshed),
                "stale_seconds": int((now - refreshed).total_seconds()) if refreshed else None,
                "generation": row.get("generation") or 0,
                **query_timing.of(None),
                "last_error": _TIME_BOUND_TEXT,
                "verification": verified_metrics.evaluate(query, mode="shared", row=row, has_object=False, now=now),
            }
        refusal = row_cap.stored_refusal(name, row)
        if refusal is not None:
            return _cap_refused_snapshot(
                refusal,
                include_rows=include_rows,
                generation=row.get("generation"),
                verification=verified_metrics.evaluate(query, mode="shared", row=row, has_object=False, now=now),
                extra={**query_timing.of(self._timed_row(artifact, query, row, now)), "result_duration_ms": None},
            )
        if include_rows or query is not None and (query.metric is not None or query.certified is not None):
            payload = self._read_object(row.get("object_key"))
            readable = isinstance((payload or {}).get("rows"), list)
            has_object = readable and (
                row.get("result_id") is None or (payload or {}).get("result_id") == row.get("result_id")
            )
        else:
            payload = None
            readable = has_object = self._object_exists(row.get("object_key"))
        if row.get("object_key") and not readable:
            # The row says there is a result, but its object is missing,
            # unreadable or malformed. Serving ``rows=[]`` next to the row's
            # successful ``row_count`` would pass corrupted data off as a
            # valid empty answer, so say it is unavailable instead — no rows,
            # no count — and let the reader chrome show the error.
            return {
                "columns": [],
                "row_count": None,
                "truncated": False,
                "refreshed_at": _iso(refreshed),
                "stale_seconds": int((now - refreshed).total_seconds()) if refreshed else None,
                "generation": row.get("generation") or 0,
                **query_timing.of(self._timed_row(artifact, query, row, now)),
                "last_error": "snapshot_unavailable",
                "verification": verified_metrics.evaluate(
                    query,
                    mode="shared",
                    row=row,
                    has_object=False,
                    now=now,
                ),
            }
        verification = verified_metrics.evaluate(
            query,
            mode="shared",
            row=row,
            has_object=has_object,
            now=now,
        )
        held = self._certified_hold(artifact, query, row, "shared")
        if held is not None and held.reason not in (verification["reason"], certified_entries.FEATURE_DISABLED):
            lock: dict[str, Any] = {key: verification[key] for key in ("locked", "behind") if key in verification}
            verification = {**verified_metrics.unavailable(query, now), "data_mode": "shared", **lock}
        withheld = held is not None or verified_metrics.withholds_rows(verification)
        reason = held.message if held is not None else verification["reason"]
        return {
            "columns": [] if withheld else row.get("columns") or (payload or {}).get("columns") or [],
            **({"rows": [] if withheld else (payload or {}).get("rows") or []} if include_rows else {}),
            "row_count": None if withheld else row.get("row_count") or 0,
            "truncated": False if withheld else bool(row.get("truncated")),
            "refreshed_at": _iso(refreshed),
            "stale_seconds": int((now - refreshed).total_seconds()) if refreshed else None,
            "generation": row.get("generation") or 0,
            **query_timing.of(None if withheld else row),
            "last_error": (
                reason if held is not None else row.get("last_error") or reason if withheld else row.get("last_error")
            ),
            "result_id": None if withheld else row.get("result_id"),
            "verification": verification,
        }

    # ------------------------------------------------------------------
    # cadence
    # ------------------------------------------------------------------

    def next_allowed_at(self, artifact: dict, viewer: dict | None = None) -> datetime | None:
        """When the next refresh may run, or ``None`` when one may run now."""
        mode = artifact.get("data_mode") or "none"
        interval = self._interval(artifact)
        last: datetime | None = None
        # The cadence only throttles a manifest that is WHOLE. When any
        # current query has no successful result, or its last attempt failed,
        # a refresh may run now: otherwise one succeeding sibling would stamp
        # the artifact fresh and hold the failed query empty or stale for a
        # full interval. Such retries stay bounded by the daily refresh cap
        # (``_charge_daily``), which every run is charged against.
        if mode == "shared":
            manifest = self.manifest(artifact)
            rows = self._current_rows(artifact, manifest)
            if any(rows.get(name) is None for name in manifest.names):
                return None
            attempts = [
                _aware(rows[name].get("last_attempt_at")) or _aware(rows[name].get("refreshed_at"))
                for name in manifest.names
            ]
            if any(stamp is None for stamp in attempts):
                return None
            if any(self._shared_time_withheld(manifest.get(name), rows[name]) for name in manifest.names):
                return None
            if any(self._superseded(manifest.get(name), rows[name]) for name in manifest.names):
                return None
            last = min(attempts) if attempts else None
        elif mode == "viewer" and viewer:
            # Judged on what the viewer may be SERVED: a cached result that
            # was withheld (access revoked, policy changed, rows expired) is
            # as good as a failed one and must not hold the refresh back.
            return _soonest_due(self._viewer_group_due(artifact, viewer))
        if last is None:
            return None
        planned = last + timedelta(seconds=interval)
        return planned if planned > datetime.now(UTC) else None

    def _viewer_group_due(self, artifact: dict, viewer: dict) -> dict[str, datetime]:
        manifest = self.manifest(artifact)
        cached = self._viewer_cached(artifact, viewer)
        stored = (cached or {}).get("results") or {}
        results = self._entitled(artifact, manifest, viewer, stored) if cached else {}
        return self._viewer_groups(artifact, manifest, viewer, cached, results)

    def _viewer_groups(
        self, artifact: dict, manifest: Manifest, viewer: dict, cached: dict | None, results: dict[str, Any]
    ) -> dict[str, datetime]:
        now = datetime.now(UTC)
        interval = timedelta(seconds=self._interval(artifact))
        stored = (cached or {}).get("results") or {}
        input_names = certified_input_live.names(manifest)
        fetches = [q.name for q in manifest.queries if getattr(q, "over_fetches", False)]
        catalog = [name for name in manifest.names if name not in input_names and name not in fetches]

        def due(names: list[str], stamp: Any) -> datetime:
            if any((res := results.get(name)) is None or res.get("error") or _earlier_day(res) for name in names):
                return now
            last = _aware_iso(stamp)
            return now if last is None else last + interval

        groups: dict[str, datetime] = {}
        if catalog:
            groups["catalog"] = due(catalog, (cached or {}).get("refreshed_at"))
            if cached and self._viewer_records_missing(artifact, viewer, stored):
                groups["catalog"] = now
        if fetches:
            groups["fetches"] = due(fetches, (cached or {}).get("fetch_refreshed_at"))
        inputs = certified_input_live.next_due(self, artifact, manifest, stored, results)
        if inputs is not None:
            groups["inputs"] = inputs
        return groups

    def can_refresh(self, artifact: dict, viewer: dict | None = None) -> bool:
        if (artifact.get("data_mode") or "none") == "none":
            return False
        return self.next_allowed_at(artifact, viewer) is None

    # ------------------------------------------------------------------
    # refreshing
    # ------------------------------------------------------------------

    def _auto_refresh_due(self, artifact: dict, manifest: Manifest, rows: dict[str, dict], now: datetime) -> set[str]:
        from src.repositories import RequiresPostgresBackend, metric_execution_policies_repo

        metric_queries = [q for q in manifest.queries if q.metric is not None]
        certified_queries = [q for q in manifest.queries if q.certified is not None]
        if not metric_queries and not certified_queries:
            return set()
        try:
            allowed = (
                metric_execution_policies_repo().refresh_on_open_ids([q.metric_id for q in metric_queries])
                if metric_queries
                else set()
            )
            floor = timedelta(seconds=self._interval(artifact))
            due: set[str] = set()
            for query in metric_queries:
                if query.metric_id not in allowed:
                    continue
                approval, metric = verified_metrics.load_pinned(query)
                if verified_metrics.lapse_reason(query, approval, metric) is not None:
                    continue
                if self._older_than(rows.get(query.name), now, floor):
                    due.add(query.name)
            registry_rows = self.catalog.list_all() if certified_queries else []
            for query in certified_queries:
                row = rows.get(query.name)
                moved = row is not None and certified_entries.dates_moved(
                    row.get("evidence"), certified_entries.current(query)
                )
                if (moved or self._older_than(row, now, floor)) and self._refreshable_on_open(
                    query, now, row, registry_rows
                ):
                    due.add(query.name)
        except RequiresPostgresBackend:
            return set()
        return due

    def _refreshable_on_open(self, query: Any, now: datetime, row: dict | None, registry_rows: list[dict]) -> bool:
        tables = self._tables_of(query)
        if tables is None:
            return False
        return certified_entries.refreshable_on_open(query, now, row, registry_rows, lambda: tables)

    @staticmethod
    def _older_than(row: dict | None, now: datetime, floor: timedelta) -> bool:
        row = row or {}
        stamps = [
            stamp
            for stamp in (_aware(row.get("refreshed_at")), _aware(row.get("last_attempt_at")))
            if stamp is not None
        ]
        return not stamps or now - max(stamps) >= floor

    def auto_refresh_candidates(self, artifact: dict) -> list[str]:
        if (artifact.get("data_mode") or "none") != "shared":
            return []
        manifest = self.manifest(artifact)
        rows = self._current_rows(artifact, manifest)
        if rows and self._shared_bigquery_refused(artifact):
            return []
        due = self._auto_refresh_due(artifact, manifest, rows, datetime.now(UTC))
        return [q.name for q in manifest.queries if q.name in due]

    @read_fresh
    @_answered_in_fresh_scope
    @_remote_gate_scope
    def refresh_shared(
        self,
        artifact: dict,
        *,
        actor_user_id: str | None,
        by_principal: bool = False,
        only: Sequence[str] | None = None,
        auto: bool = False,
    ) -> Callable[[], dict]:
        """Run every query under the artifact's data identity and store it.

        ``by_principal``: the refresh was requested by a restricted principal
        (agent / data-app viewer), not by the person behind it —
        the usage event then carries no personal identity."""
        run_started = time.perf_counter()
        self._require_mode(artifact, "shared")
        pid = artifact["id"]
        pending = self.next_allowed_at(artifact) if only is None else None
        if pending is not None:
            return lambda: self._unchanged(artifact, pending)

        identity = self._identity(artifact)
        # The audience rule is re-checked here, not only by the routes that
        # enqueue a refresh: the job runs later, after the sharing, the
        # owner's memberships or the account's audience may have moved.
        self._require_audience(artifact, reader=COMPUTE)
        manifest = self.manifest(artifact)
        queries = list(manifest.queries)
        if only is not None:
            names = set(only)
            if auto:
                names &= set(self.auto_refresh_candidates(artifact))
            queries = [q for q in queries if q.name in names]
            if not queries:
                return lambda: self._unchanged(artifact, None)
            queries = queries[: self._reserve_daily(pid, len(queries))]
        elif queries:
            # An empty manifest runs nothing, so it is not charged. Both
            # routes refuse to enqueue that case (``shared_refresh_pending``);
            # this covers a job queued before the head lost its queries,
            # which still goes through the fence below like any other run.
            self._charge_daily(pid)
        head = artifact.get("head_version")
        settings_at_start = _settings_fingerprint(artifact)
        generation = self.data_repo.latest_generation(pid) + 1
        # Only a prior snapshot of the SAME query set may be carried over a
        # failure: rows from an earlier head ran different SQL.
        previous = self._current_rows(artifact, manifest)
        # The run's start time rides in its keys so the reconcile pass can
        # tell a run still uploading from one whose commit failed long ago
        # (:func:`src.artifacts.gc.data_key_sweepable`).
        run = f"{int(time.time()):x}.{secrets.token_hex(4)}"

        writes: list[dict[str, Any]] = []
        results: dict[str, Any] = {}
        took: dict[str, int] = {}
        clock = datetime.now(UTC)
        for query in queries:
            started = query_timing.start()
            key = self._object_key(pid, query.name, generation=generation, run=run)
            prior = previous.get(query.name)
            resolution = None
            tables: list[str] | None = None
            read: list[str] | None = None
            try:
                sql = reader_params.default_sql(query) if query.parameters else query.sql
                if query.metric is not None or query.certified is not None:
                    resolution = certified_entries.for_shared(self._resolve_entry(query, clock))
                    if resolution.lapse is not None:
                        message = _lapse_message(resolution)
                        if query.certified is not None and certified_entries.carryable(query, prior):
                            raise _EntryLapsed(resolution.lapse, message)
                        results[query.name] = {"error": message, "row_count": 0}
                        writes.append(self._lapsed_write(query, resolution.lapse, message))
                        took[query.name] = query_timing.elapsed_ms(started)
                        continue
                    assert resolution.sql is not None
                    sql = resolution.sql
                    self._assert_executable_sql(sql)
                    tables = self._query_tables(sql)
                    if query.certified is not None:
                        self._assert_remote_allowed(artifact, sql, tables)
                    registry_rows = self.catalog.list_all()
                    before = provenance.read_versions(tables, registry_rows)
                read = tables if tables is not None else self._sql_tables(sql)
                if query.certified is None:
                    self.assert_remote_at_run(artifact, query, sql, read)
                with bq_references.collect_source_bases() as bases:
                    result = self._run(query, identity, shared_identity=True, sql=sql)
                result_id = uuid4().hex
                payload = self._payload(query.name, result, generation, result_id)
                self._assert_result_size(payload)
                evidence = None
                if resolution is not None and tables is not None:
                    invalid_time = result_records.invalid_time_count(
                        resolution,
                        lambda check_sql, q=query: self._run(q, identity, shared_identity=True, sql=check_sql),
                    )
                    after = provenance.read_versions(tables, registry_rows)
                    dependencies = provenance.pinned_through_run(before, after)
                    evidence = result_records.run_evidence(
                        resolution,
                        dependencies,
                        clock,
                        artifact.get("data_identity_user_id"),
                        result_records.execution_scope(result.row_scope),
                        invalid_time,
                    )
            except Exception as exc:  # one failing query never fails the rest
                message = self._error_text(exc)
                log.warning("artifacts: query %s of %s failed: %s", query.name, pid, error_text.raw_text(exc))
                if _is_authorization_failure(exc):
                    # The account may no longer read what this query reads:
                    # its last rows are exactly what it is no longer allowed
                    # to hand out, so they are dropped, not carried forward.
                    prior = None
                over_cap = _over_cap(exc)
                if isinstance(exc, row_cap.PartialResult) or not certified_entries.carryable(query, prior):
                    prior = None
                results[query.name] = {
                    "error": message,
                    "row_count": (prior or {}).get("row_count") or 0,
                    **({"error_code": row_cap.CODE} if over_cap else {}),
                }
                evidence = certified_entries.attempt_evidence(resolution) if prior is None else prior.get("evidence")
                write = self._carried_write(query, prior, message, evidence)
                if isinstance(exc, row_cap.PartialResult):
                    write = {**write, "truncated": over_cap, "source_tables": read}
                elif prior is None and isinstance(exc, ArtifactError) and exc.code == "result_too_large":
                    write = {**write, "source_tables": read}
                writes.append(write)
                took[query.name] = query_timing.elapsed_ms(started)
                continue
            took[query.name] = query_timing.elapsed_ms(started)
            self.store.put_bytes(key, payload, hashlib.md5(payload, usedforsecurity=False).hexdigest())
            results[query.name] = {
                "row_count": len(result.rows),
                "truncated": bool(result.truncated),
                "error": None,
            }
            writes.append(
                {
                    "query_name": query.name,
                    "object_key": key,
                    "row_count": len(result.rows),
                    "bytes": len(payload),
                    "columns": list(result.columns),
                    "truncated": bool(result.truncated),
                    "last_error": None,
                    "succeeded": True,
                    "source_bases": self._result_record(bases, sql, tables=tables),
                    "result_id": result_id,
                    "evidence": evidence,
                    "source_tables": read,
                }
            )

        # The objects above are immutable and qualified by THIS run, so a
        # run that loses the fence below has written only keys nothing will
        # ever reference; the reconcile pass sweeps them
        # (:func:`src.artifacts.gc.data_key_sweepable`).
        with self.data_repo.engine.begin() as conn:
            # The lock makes the fence below a real one: without it two runs
            # that claimed the same generation both read the old maximum
            # and the later upsert replaces the earlier at that generation.
            self.data_repo.lock_commit(conn, pid)
            # Row-locked: a data-settings or sharing change (both UPDATE this
            # row) cannot land between this fence and the upserts below.
            current = self.repo.get_in(conn, pid, for_update=True)
            superseded = (
                current is None
                or current.get("head_version") != head
                # A data-settings change (mode, identity, remote_allowed ...)
                # bumps share_generation without moving the head; results
                # computed under the OLD identity must not become current.
                or _settings_fingerprint(current) != settings_at_start
                or self.data_repo.latest_generation(pid, conn=conn) >= generation
                # The backing account was checked before the queries ran; a
                # deactivation during the run moves neither the head nor the
                # settings, so re-read it here. Results computed under an
                # authority that has since been revoked must not publish.
                or not self._identity_still_active(current)
            )
            head_moved = current is not None and current.get("head_version") != head
            if superseded:
                # A newer run already landed (or the head moved under us).
                # Its data is by definition at least as fresh as ours, so the
                # right move is to write nothing at all.
                log.info("artifacts: refresh of %s at generation %s was superseded; discarding", pid, generation)
            else:
                writes = self._recheck_pins(conn, manifest, writes, results, previous)
                for write in writes:
                    self.data_repo.upsert(
                        conn,
                        artifact_id=pid,
                        generation=generation,
                        version_number=head,
                        queries_hash=manifest.hash,
                        refreshed_by=artifact.get("data_identity_user_id"),
                        # The authority this run answers for; the fence above
                        # proved it is still the artifact's current one.
                        data_generation=settings_at_start[0],
                        **write,
                        **_shared_timing(write, took.get(write["query_name"])),
                    )
        if superseded:
            moved = {"head_moved_to": current.get("head_version")} if head_moved else {}
            return lambda: {
                **self._unchanged(artifact, self.next_allowed_at(artifact), superseded=True),
                **moved,
            }
        row_cap_notify.announce(
            current,
            [
                name
                for name, result in results.items()
                if result.get("error_code") == row_cap.CODE and row_cap.stored_refusal(name, previous.get(name)) is None
            ],
            head,
        )
        # A principal-requested run is marked as such, so the usage event
        # never exports the person behind an agent as the one who acted.
        refresh_actor: dict | None = None
        if actor_user_id:
            refresh_actor = {"id": actor_user_id, **({"principal": "requested_by_principal"} if by_principal else {})}
        _emit_refresh(
            artifact,
            "shared",
            results,
            actor=refresh_actor,
            duration_ms=int((time.perf_counter() - run_started) * 1000),
            auto=auto,
        )
        return lambda: {
            "generation": generation,
            "results": results,
            "next_allowed_at": _iso(self.next_allowed_at(artifact)),
            "refreshed": True,
        }

    def viewer_snapshots(self, artifact: dict, *, viewer: dict, names: Any = None) -> dict[str, dict | None]:
        self._require_mode(artifact, "viewer")
        self.refuse_view_as_passthrough(artifact, viewer)
        manifest = self.manifest(artifact)
        wanted = None if names is None else set(names)
        names = [query.name for query in manifest.queries if wanted is None or query.name in wanted]
        if not names:
            return {}
        return self._viewer_snapshots(artifact, manifest, viewer, names, True, datetime.now(UTC))

    def _viewer_snapshots(
        self,
        artifact: dict,
        manifest: Manifest,
        viewer: dict | None,
        names: list[str],
        include_rows: bool,
        now: datetime,
    ) -> dict[str, dict | None]:
        from src.artifacts import fetch_live

        over_fetches = {n for n in names if getattr(manifest.get(n), "over_fetches", False)}
        over_inputs = {n for n in names if certified_entries.reads_inputs(manifest.get(n))}
        cached = self._viewer_cached_catalog(artifact, viewer) if viewer else None
        if over_fetches:
            cached = self._with_fetched(artifact, viewer, cached)
        if over_inputs:
            only = names[0] if len(names) == 1 else None
            cached = self._with_inputs(artifact, viewer, cached, only=only)
        served: dict[str, dict | None] = {name: None for name in names}
        kept: dict[str, Any] = {}
        stores: dict[str, tuple[dict, dict]] = {}
        for name in names:
            base = cached
            result = ((base or {}).get("results") or {}).get(name)
            if result is None and viewer is not None and name in over_fetches:
                result = fetch_live.refused_entry(manifest, viewer, artifact)
                base = base or {}
            if result is None and viewer is not None and name in over_inputs:
                result = certified_input_live.refused_entry(manifest.get(name), viewer)
                base = base or {}
            if base is None or viewer is None or result is None:
                continue
            query = manifest.get(name)
            if name not in over_inputs and query is not None:
                held = self._certified_hold(artifact, query, result, "viewer")
                superseded = held is not None and held.reason in (
                    certified_entries.CERTIFICATION_SUPERSEDED,
                    certified_entries.DATES_MOVED,
                )
                if superseded and not certified_entries.current(query).frozen:
                    continue
            if self._failed_run_due(artifact, result, now, name in over_inputs):
                continue
            kept[name] = result
            stores[name] = (base, result)
        if not kept or viewer is None:
            return served
        entitled = self._entitled(artifact, manifest, viewer, kept)
        if include_rows:
            entitled = self._with_rows(artifact, viewer, entitled)
        interval = timedelta(seconds=self._interval(artifact))
        for name, result in entitled.items():
            if result is None:
                continue
            base, stored = stores[name]
            refusal = row_cap.stored_refusal(name, result)
            if refusal is not None:
                served[name] = _cap_refused_snapshot(
                    refusal,
                    include_rows=include_rows,
                    generation=0,
                    verification=verified_metrics.evaluate(
                        manifest.get(name), mode="viewer", row=stored, has_object=True, now=now
                    ),
                    extra={**fetch_live.reader_fields(result), **query_timing.of(result), "result_duration_ms": None},
                )
                continue
            stamp = _viewer_refreshed_at(base, result)
            refreshed = _aware_iso(stamp)
            verification = self._viewer_verification(manifest.get(name), viewer, stored, result, now)
            withheld = verified_metrics.withholds_rows(verification)
            connection = result.get("error_connection") if result.get("error") else None
            due = _result_due(result, refreshed, now, interval)
            served[name] = {
                **({"run_date": result["run_date"]} if result.get("run_date") else {}),
                **({"due": due} if refreshed is not None else {}),
                **fetch_live.reader_fields(result),
                **({"error_connection": connection} if connection else {}),
                "columns": [] if withheld else result.get("columns") or [],
                **({"rows": [] if withheld else result.get("rows") or []} if include_rows else {}),
                "row_count": None if withheld else result.get("row_count") or 0,
                "truncated": False if withheld else bool(result.get("truncated")),
                "refreshed_at": stamp,
                "stale_seconds": int((now - refreshed).total_seconds()) if refreshed else None,
                "generation": 0,
                **query_timing.of(None if withheld else result),
                "last_error": (result.get("error") or verification["reason"]) if withheld else result.get("error"),
                "result_id": result.get("result_id"),
                "verification": verification,
            }
        return served

    @read_fresh
    @_answered_in_fresh_scope
    @_remote_gate_scope
    def refresh_viewer(
        self,
        artifact: dict,
        *,
        viewer: dict,
        http_request: Any = None,
        include_fetches: bool = True,
        join_running: bool = True,
        watch: Any = None,
    ) -> Callable[[], dict]:
        run_started = time.perf_counter()
        entered = refresh_timing.clock()
        refresh_timing.put("slots_total_held", _VIEWER_QUERY_SLOTS.total_held())
        self._require_mode(artifact, "viewer")
        self.refuse_view_as_passthrough(artifact, viewer)
        self.require_person_session(artifact, viewer, http_request)
        if not self.manifest(artifact).queries:
            raise _no_queries()
        manifest = self.manifest(artifact)
        fetching = include_fetches and bool(manifest.fetches)
        input_names = certified_input_live.names(manifest)
        if (fetching or (include_fetches and input_names)) and not (isinstance(viewer, dict) and viewer.get("id")):
            raise ArtifactError(
                "principal_not_supported",
                403,
                "this report fetches its numbers with each person's own sign-in, so it needs a signed-in person",
            )
        guard = None
        if join_running:
            fetch_part = fetch_live.current_key_part(self, artifact, manifest, viewer) if fetching else ""
            guard = _ViewerRunGuard(
                self.cache,
                self._viewer_run_lease(artifact, viewer, include_fetches, fetch_part),
                self._viewer_run_lease_ttl_s(),
            )
        seen = guard.last_finished() if guard is not None else None
        pending = self.next_allowed_at(artifact, viewer)
        refresh_timing.took("setup_ms", entered)
        if pending is not None:
            refresh_timing.put("served", "cadence")
            return self._viewer_last_answer(artifact, manifest, viewer, pending)
        if guard is None:
            refresh_timing.put("lease_outcome", "none")
            return self._run_viewer_refresh(
                artifact,
                viewer,
                manifest,
                http_request=http_request,
                include_fetches=include_fetches,
                fetching=fetching,
                input_names=input_names,
                run_started=run_started,
                watch=watch,
            )
        claiming = refresh_timing.clock()
        claimed = guard.claim(wait_s=VIEWER_RUN_JOIN_TIMEOUTS * fetch_live._timeout_s(self), seen=seen)
        refresh_timing.took("lease_wait_ms", claiming)
        if not claimed:
            refresh_timing.put("served", "last_answer")
            return self._viewer_last_answer(artifact, manifest, viewer, self.next_allowed_at(artifact, viewer))
        try:
            answer = self._run_viewer_refresh(
                artifact,
                viewer,
                manifest,
                http_request=http_request,
                include_fetches=include_fetches,
                fetching=fetching,
                input_names=input_names,
                run_started=run_started,
                watch=watch,
            )
            if watch is None or not watch.stopped():
                guard.finished()
            return answer
        finally:
            guard.release()

    def _viewer_last_answer(
        self, artifact: dict, manifest: Manifest, viewer: dict, next_allowed: datetime | None
    ) -> Callable[[], dict]:
        def last() -> dict:
            cached = self._viewer_cached(artifact, viewer) or {}
            return {
                "generation": 0,
                "results": self._served_results(artifact, manifest, viewer, cached.get("results") or {}),
                "refreshed_at": cached.get("refreshed_at"),
                "next_allowed_at": _iso(next_allowed),
                "refreshed": False,
            }

        return last

    def _viewer_run_lease(
        self, artifact: dict, viewer: dict, include_fetches: bool = True, fetch_part: str = ""
    ) -> str:
        kind = "all" if include_fetches else "catalog"
        key = f"{self._viewer_cache_key(artifact, viewer)}:{kind}:{fetch_part}"
        return f"{VIEWER_RUN_LEASE_PREFIX}:{hashlib.sha256(key.encode('utf-8')).hexdigest()[:32]}"

    def _viewer_run_lease_ttl_s(self) -> int:
        return VIEWER_RUN_LEASE_TIMEOUTS * fetch_live._timeout_s(self) + VIEWER_RUN_LEASE_MARGIN_S

    def _run_viewer_refresh(
        self,
        artifact: dict,
        viewer: dict,
        manifest: Manifest,
        *,
        http_request: Any,
        include_fetches: bool,
        fetching: bool,
        input_names: Any,
        run_started: float,
        watch: Any = None,
    ) -> Callable[[], dict]:
        preparing = refresh_timing.clock()
        refresh_timing.put("served", "ran")
        pid = artifact["id"]
        groups = self._viewer_group_due(artifact, viewer) if input_names else {}
        due_groups = {name for name, at in groups.items() if at <= datetime.now(UTC)}
        catalog_due = not input_names or "catalog" in due_groups
        fetching = fetching and (not input_names or "fetches" in due_groups)
        self._charge_daily(pid)
        enforcement_mode = self._enforcement_mode(artifact)
        # The cache key carries the manifest hash, so this is always a prior
        # run of the SAME query set -- the only kind that may be carried
        # over a failure (same rule as shared mode's ``_current_rows``).
        fetch_plan = None
        prior_fetches: dict = {}
        if fetching:
            from src.artifacts import fetch_live

            fetch_plan = fetch_live.plan(self, artifact, manifest, viewer)
            with _viewer_cache_reachable():
                prior_fetches = fetch_live.cached_payload(self, artifact, manifest, viewer, fetch_plan.key_part) or {}
        prior_cache = self._viewer_cached(artifact, viewer) or {}
        previous = {
            name: entry
            for name, entry in (prior_cache.get("results") or {}).items()
            if not (isinstance(entry, dict) and self.outlived(artifact, entry))
        }
        started = datetime.now(UTC)
        attempt = started.isoformat()
        # Rows are servable for as long as the cache entry that first held
        # them. A failed refresh that carries them forward keeps THIS stamp,
        # never a new one, so repeated failures cannot stretch their life.
        ttl_s = _VIEWER_CACHE_CADENCES * self._interval(artifact)
        expires_at = (started + timedelta(seconds=ttl_s)).isoformat()
        retained_s = self.viewer_retention_s(artifact)
        run = functools.partial(
            _timed_viewer_entry,
            self._viewer_entry,
            artifact=artifact,
            manifest=manifest,
            viewer=viewer,
            http_request=http_request,
            previous=previous,
            prior_cache=prior_cache,
            attempt=attempt,
            expires_at=expires_at,
            retained_expires_at=(started + timedelta(seconds=retained_s)).isoformat(),
            enforcement_mode=enforcement_mode,
        )
        busy = functools.partial(
            self._viewer_busy_entry, pid=pid, previous=previous, prior_cache=prior_cache, attempt=attempt
        )
        published: dict[str, str] = {}
        publish = None
        if watch is not None:
            publish = functools.partial(
                self._publish_viewer_entry,
                artifact=artifact,
                manifest=manifest,
                viewer=viewer,
                watch=watch,
                published=published,
                lock=threading.Lock(),
                previous=previous,
                prior_refreshed_at=prior_cache.get("refreshed_at"),
                attempt=attempt,
                enforcement_mode=enforcement_mode,
                ttl_s=ttl_s,
            )
        queries = [
            query
            for query in manifest.queries
            if catalog_due and not getattr(query, "over_fetches", False) and query.name not in input_names
        ]
        certified_run = certified_input_live.Run(
            live=self,
            artifact=artifact,
            manifest=manifest,
            viewer=viewer,
            http_request=http_request,
            attempt=attempt,
            expires_at=(started + timedelta(seconds=retained_s)).isoformat(),
            ttl_s=retained_s,
            enforcement_mode=enforcement_mode,
            watch=watch,
        )
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="artifact-certified-phase") as phase:
            refreshing = (
                phase.submit(
                    contextvars.copy_context().run,
                    refresh_timing.timed("certified_ms", certified_input_live.refresh),
                    certified_run,
                )
                if include_fetches
                else None
            )
            from src.refresh_auth_cache import refresh_scope

            refresh_timing.took("prepare_ms", preparing)
            refresh_timing.put("queries", len(queries))
            with refresh_scope(viewer):
                entries = self._run_viewer_queries(run, queries, str(self._viewer_id(viewer)), busy, publish)
            refresh_timing.mark("queries_done_ms")
            ran = {query.name: entry for query, entry in zip(queries, entries, strict=True) if entry is not None}
            refresh_timing.put("ran", len(ran))
            skipped = [query.name for query, entry in zip(queries, entries, strict=True) if entry is None]
            for name in skipped:
                kept = previous.get(name)
                if isinstance(kept, dict):
                    ran[name] = kept
                    if kept.get("result_id"):
                        published[name] = str(kept["result_id"])
            joining = refresh_timing.clock()
            with _viewer_cache_reachable():
                inputs = (
                    refreshing.result()
                    if refreshing is not None
                    else certified_input_live.cached(self, artifact, manifest, viewer)
                )
            if refreshing is not None:
                refresh_timing.took("certified_join_ms", joining)
        batch = None
        if fetch_plan is not None and (watch is None or watch.proceed()):
            from src.artifacts import fetch_live

            from src.refresh_auth_cache import refresh_scope

            with refresh_scope(viewer), refresh_timing.phase("fetches_ms"):
                batch = fetch_live.run(
                    self,
                    artifact,
                    manifest,
                    viewer,
                    fetch_plan,
                    previous=prior_fetches.get("results") or {},
                    prior_refreshed_at=prior_fetches.get("refreshed_at"),
                    attempt=attempt,
                    expires_at=expires_at,
                    ttl_s=ttl_s,
                    watch=watch,
                )
        try:
            if watch is not None and not watch.confirm():
                raise _refresh_stopped()
            with refresh_timing.phase("commit_ms"):
                return self._commit_viewer_refresh(
                    artifact,
                    manifest,
                    viewer,
                    ran,
                    batch,
                    attempt,
                    enforcement_mode,
                    ttl_s,
                    run_started,
                    previous=previous,
                    prior_refreshed_at=prior_cache.get("refreshed_at"),
                    inputs=inputs,
                    catalog_due=catalog_due,
                    published=published,
                    complete=not skipped,
                )
        finally:
            if batch is not None:
                batch.release()

    @_certified_run_scope
    def _commit_viewer_refresh(
        self,
        artifact: dict,
        manifest: Manifest,
        viewer: dict,
        ran: dict[str, Any],
        batch: Any,
        attempt: str,
        enforcement_mode: str,
        ttl_s: int,
        run_started: float,
        *,
        previous: dict[str, Any],
        prior_refreshed_at: str | None,
        inputs: dict[str, dict],
        catalog_due: bool = True,
        published: dict[str, str] | None = None,
        complete: bool = True,
    ) -> Callable[[], dict]:
        results = {query.name: ran[query.name] for query in manifest.queries if query.name in ran}
        kept = {
            query.name: previous[query.name]
            for query in manifest.queries
            if query.name in previous and not catalog_due and query.name not in inputs
        }
        key = self._viewer_cache_key(artifact, viewer)
        finished = batch.finish() if batch is not None else {}
        retain = functools.partial(
            self._retain_unpublished,
            published=published or {},
            artifact=artifact,
            viewer=viewer,
            enforcement_mode=enforcement_mode,
            ttl_s=ttl_s,
            previous=previous,
            prior_refreshed_at=prior_refreshed_at,
        )
        # A slower run that started earlier must not replace a newer one that
        # finished first: keep whichever run STARTED later (ISO-8601 UTC
        # stamps compare correctly as strings). The comparison and the write
        # are ONE step: every viewer commit for this cache key holds the same
        # transaction-scoped Postgres advisory lock across both, so no other
        # run -- another tab, another worker -- can write between them. The
        # lock is released by the commit (or the connection's death), never
        # by a timer, so a stalled holder cannot lose it mid-write.
        with _viewer_cache_reachable(), self.data_repo.engine.begin() as conn:
            self.data_repo.lock_viewer_cache(conn, key)
            newer = self._viewer_entry_at(key)
            catalog_newer = catalog_due and str((newer or {}).get("refreshed_at") or "") > attempt
            # Cached, never stored: a viewer-mode result belongs to one
            # reader, and an object in the bucket is one bug away from
            # belonging to all of them. Kept for two cadences, not one: the
            # entry must still exist when the next refresh becomes due, or a
            # failure then would have no last-good rows to carry forward.
            # Freshness never reads the TTL -- cadence and ``stale_seconds``
            # both come from the stored stamps.
            if catalog_due and not catalog_newer:
                later = str((newer or {}).get("progressive_attempt") or "")
                ahead = {
                    name: entry
                    for name, entry in ((newer or {}).get("results") or {}).items()
                    if later > attempt and isinstance(entry, dict) and str(entry.get("last_attempt_at") or "") > attempt
                }
                results = {name: entry for name, entry in results.items() if name not in ahead}
                results = self._recheck_viewer(conn, manifest, results, previous, prior_refreshed_at, attempt)
                held = {str(entry["result_id"]) for entry in ahead.values() if entry.get("result_id")}
                results = {**retain(conn, results=results, protected=held), **ahead}
                catalog = {name: _catalog_entry(entry) for name, entry in results.items()}
                payload = {
                    "refreshed_at": attempt if complete else prior_refreshed_at,
                    "enforcement_mode": enforcement_mode,
                    "results": catalog,
                }
                if ahead or not complete:
                    payload["progressive_attempt"] = later if ahead else attempt
                self.cache.kv_set(key, json.dumps(payload, allow_nan=False), ttl_s=_catalog_life_s(results, ttl_s))
            fetched = batch.commit(conn, finished) if batch is not None else {}
        current = (self._valid_viewer_catalog(artifact, newer) if catalog_newer else None) or {}
        deferred = bool(current)
        if deferred and batch is None:
            current = self._with_fetched(artifact, viewer, current) or current
        if catalog_newer and not deferred:
            with _viewer_cache_reachable(), self.data_repo.engine.begin() as conn:
                self.data_repo.lock_viewer_cache(conn, key)
                published = (self._viewer_entry_at(key) or {}).get("results") or {}
                protected = {
                    str(entry["result_id"])
                    for entry in published.values()
                    if isinstance(entry, dict) and entry.get("result_id")
                }
                results = self._recheck_viewer(conn, manifest, results, previous, prior_refreshed_at, attempt)
                results = retain(conn, results=results, protected=protected)
        if deferred and batch is None:
            return lambda: {
                "generation": 0,
                "results": self._served_results(
                    artifact, manifest, viewer, {**(current.get("results") or {}), **inputs}
                ),
                "refreshed_at": current.get("refreshed_at"),
                "next_allowed_at": _iso(self.next_allowed_at(artifact, viewer)),
                "refreshed": False,
            }
        if deferred:
            results = {
                name: entry
                for name, entry in (current.get("results") or {}).items()
                if not getattr(manifest.get(name), "over_fetches", False)
            }
        if catalog_due and inputs and batch is None:
            kept = {
                name: entry for name, entry in previous.items() if getattr(manifest.get(name), "over_fetches", False)
            }
        latest = {**kept, **results, **inputs, **fetched}
        results = {query.name: latest[query.name] for query in manifest.queries if query.name in latest}
        _emit_refresh(
            artifact,
            "viewer",
            results,
            actor=viewer,
            duration_ms=int((time.perf_counter() - run_started) * 1000),
        )
        return lambda: {
            "generation": 0,
            # Carried-forward rows pass the same serve-time check as cached
            # ones: a failed refresh is not a way around it.
            "results": self._served_results(artifact, manifest, viewer, results),
            "refreshed_at": current.get("refreshed_at") if deferred else attempt if catalog_due else prior_refreshed_at,
            "next_allowed_at": _iso(self.next_allowed_at(artifact, viewer)),
            "refreshed": not catalog_newer,
        }

    def _viewer_entry(
        self,
        query: Any,
        *,
        artifact: dict,
        manifest: Manifest,
        viewer: dict,
        http_request: Any,
        previous: dict[str, Any],
        prior_cache: dict,
        attempt: str,
        expires_at: str,
        retained_expires_at: str | None = None,
        enforcement_mode: str = "service",
    ) -> dict[str, Any]:
        pid = artifact["id"]
        if getattr(query, "over_fetches", False):
            refusal = _fetch_execution_refusal()
            return {**_viewer_carry_forward(None, None, refusal.message, attempt), "error_code": refusal.code}
        try:
            sql, resolution = self._resolve_executable(query)
        except ArtifactError as exc:
            kept = previous.get(query.name) if isinstance(exc, _EntryLapsed) else None
            if not certified_entries.carryable(query, kept):
                kept = None
            entry = _viewer_carry_forward(kept, prior_cache.get("refreshed_at"), exc.message, attempt)
            if isinstance(exc, _EntryLapsed) and entry.get("evidence") is None:
                entry["evidence"] = certified_entries.lapsed_evidence(query, exc.reason)
            return entry
        attempted = certified_entries.attempt_evidence(resolution)
        try:
            dependencies = self._dependencies(sql, viewer)
        except Exception:
            log.warning("artifacts: could not resolve the tables of viewer query %s of %s", query.name, pid)
            return {
                **_viewer_carry_forward(
                    None,
                    None,
                    "the tables this query reads could not be verified, so its rows are not kept",
                    attempt,
                ),
                **({"evidence": attempted} if attempted else {}),
            }
        try:
            self.assert_remote_at_run(artifact, query, sql, dependencies["tables"])
            versions_before = self._read_versions(dependencies) if resolution is not None else None
            run_date = reader_params.today().isoformat()
            with bq_references.collect_source_bases() as bases, refresh_timing.runner():
                result = self._run(query, viewer, http_request=http_request, sql=sql)
            entry = {
                "columns": list(result.columns),
                "rows": [list(r) for r in result.rows],
                "row_count": len(result.rows),
                "truncated": bool(result.truncated),
                "error": None,
                "refreshed_at": attempt,
                "last_attempt_at": attempt,
            }
            self._assert_result_size(json.dumps(entry, allow_nan=False).encode("utf-8"))
            scope = result_records.execution_scope(result.row_scope)
            lasting = retained_expires_at is not None and _keeps_last_good_rows(enforcement_mode, dependencies, scope)
            entry.update(
                expires_at=retained_expires_at if lasting else expires_at,
                run_date=run_date,
                source_bases=self._result_record(bases, sql, tables=dependencies.get("tables")),
                result_id=result_records.new_result_id(),
                execution_scope=scope,
                evidence=self._viewer_evidence(
                    resolution,
                    dependencies,
                    versions_before,
                    viewer,
                    scope,
                    lambda check_sql, q=query: self._run(q, viewer, http_request=http_request, sql=check_sql),
                ),
                binding=self._result_binding(artifact, manifest, query.name, viewer),
                **dependencies,
            )
        except Exception as exc:
            from src.source_access.refusals import refused_connection

            message = self._error_text(exc)
            log.warning("artifacts: viewer query %s of %s failed: %s", query.name, pid, error_text.raw_text(exc))
            dropped = _is_authorization_failure(exc) or isinstance(exc, row_cap.PartialResult)
            carried = None if dropped else previous.get(query.name)
            if not certified_entries.carryable(query, carried):
                carried = None
            entry = _viewer_carry_forward(carried, prior_cache.get("refreshed_at"), message, attempt)
            if _over_cap(exc):
                entry.update(truncated=True, error_code=row_cap.CODE)
            if attempted is not None and entry.get("evidence") is None:
                entry["evidence"] = attempted
            connection = refused_connection(exc)
            return {**entry, "error_connection": connection} if connection else entry
        if query.certified is not None:
            held = certified_entries.moved(query, resolution.certification)
            if held is not None:
                prior = previous.get(query.name)
                kept = prior if certified_entries.carryable(query, prior) else None
                return self._viewer_superseded(query, held, kept, prior_cache.get("refreshed_at"), attempt)
        return entry

    @staticmethod
    def _viewer_busy_entry(
        query: Any,
        busy: _ViewerQueryBusy,
        *,
        pid: str,
        previous: dict[str, Any],
        prior_cache: dict,
        attempt: str,
    ) -> dict[str, Any]:
        log.warning("artifacts: viewer query %s of %s got no query slot: %s", query.name, pid, busy)
        carried = previous.get(query.name)
        if not certified_entries.carryable(query, carried):
            carried = None
        return _viewer_carry_forward(carried, prior_cache.get("refreshed_at"), str(busy), attempt)

    def _run_viewer_queries(
        self,
        run: Callable[[Any], dict[str, Any]],
        queries: list[Any],
        viewer_id: str,
        busy: Callable[[Any, _ViewerQueryBusy], dict[str, Any]],
        publish: Callable[..., dict[str, Any]] | None = None,
    ) -> list[Any]:
        per_reader, _ = _viewer_query_concurrency()
        wait_s = max(0, int(self.limits.get("query_timeout_s", 60)))

        def ran(query: Any, ready: Callable[[], bool] | None = None) -> dict[str, Any] | None:
            asked = refresh_timing.clock()
            try:
                with _VIEWER_QUERY_SLOTS.hold(viewer_id, _viewer_query_concurrency, wait_s):
                    refresh_timing.span("slot_wait", asked)
                    if ready is not None:
                        with refresh_timing.spanned("ready"):
                            proceed = ready()
                        if not proceed:
                            return None
                    return run(query)
            except _ViewerQueryBusy as exc:
                refresh_timing.span("slot_wait", asked)
                refresh_timing.count("busy_count")
                return busy(query, exc)

        def held(query: Any, queued: float | None = None) -> dict[str, Any] | None:
            if queued is not None:
                refresh_timing.span("queue_wait", queued)
            return ran(query) if publish is None else publish(query, ran)

        workers = min(len(queries), per_reader)
        if workers <= 1:
            return [held(query) for query in queries]
        contexts = [contextvars.copy_context() for _ in queries]
        queued = refresh_timing.clock()
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="artifact-viewer-query") as pool:
            return list(pool.map(lambda ctx, query: ctx.run(held, query, queued), contexts, queries))

    def direct_items(self, artifact: dict, viewer: dict | None, raw: Any) -> list[DirectItem]:
        if not isinstance(raw, list) or not raw:
            raise ArtifactError("invalid_body", 400, "queries must be a non-empty list of query names")
        known = {query.name: query for query in self.manifest(artifact).queries}
        most = len(known) + DIRECT_EXTRA_ITEMS
        if len(raw) > most:
            raise ArtifactError("invalid_body", 400, f"name at most {most} queries in one request")
        asked = [_direct_request(index, entry) for index, entry in enumerate(raw)]
        unknown = sorted(name for name, _variant, _keyed in asked if name not in known)
        if unknown:
            raise ArtifactError("no_such_query", 400, f"this artifact publishes no query named {unknown[0]!r}")
        runs = None
        items: list[DirectItem] = []
        found: dict[tuple[str, str], int] = {}
        for index, (name, variant, keyed) in enumerate(asked):
            plan = None
            if _variant_given(variant):
                if runs is None:
                    from src.artifacts.filtered_runs import FilteredRuns

                    runs = FilteredRuns(self)
                try:
                    runs._require_enabled(artifact, name)
                    plan = runs.plan(
                        artifact, name, variant.get("filters"), variant.get("time_range"), viewer, variant.get("params")
                    )
                except ArtifactError as exc:
                    items.append(DirectItem(query=known[name], item=index, refusal=exc))
                    continue
            identity = (name, plan.run_key if plan is not None else "")
            first = found.get(identity)
            if first is None:
                found[identity] = len(items)
                items.append(DirectItem(query=known[name], item=index if keyed else None, plan=plan))
                continue
            kept = items[first]
            if not keyed and kept.item is None and not kept.also:
                raise ArtifactError("invalid_body", 400, "each query may be named once")
            items[first] = replace(kept, also=(*kept.also, index if keyed else None))
        return items

    def charge_direct_open(self, artifact: dict, viewer: dict, *, opens: int = 1, variants: int = 0) -> None:
        cap = int(self.limits.get("max_refreshes_per_day", 0) or 0)
        per_identity = int(self.limits.get("max_filtered_runs_per_identity_per_hour", 300) or 0)
        if not (cap and (opens or variants)) and not (per_identity and variants):
            return
        now = datetime.now(UTC)
        key = f"{artifact['id']}:{self._viewer_id(viewer)}"
        day, hour = now.strftime("%Y-%m-%d"), now.strftime("%Y-%m-%dT%H")
        with self.repo.engine.begin() as conn:
            if cap and opens and self.repo.bump_counter(conn, DIRECT_OPENS_COUNTER, key, day, amount=opens) > cap:
                raise ArtifactError(
                    "direct_open_quota_exhausted",
                    429,
                    f"you opened this report's numbers {cap} times today, the daily limit",
                    hint="try again tomorrow, or raise artifacts.limits.max_refreshes_per_day",
                )
            if (
                cap
                and variants
                and self.repo.bump_counter(conn, DIRECT_VARIANTS_COUNTER, key, day, amount=variants) > cap
            ):
                raise ArtifactError(
                    "filtered_runs_quota_exhausted",
                    429,
                    f"you filtered this report's numbers {cap} times today, the daily limit",
                    hint="try again tomorrow, or raise artifacts.limits.max_refreshes_per_day",
                )
            reader = str(viewer["id"])
            if per_identity and variants:
                used = self.repo.bump_counter(conn, "filtered_runs_identity", reader, hour, amount=variants)
            else:
                used = 0
            if used > per_identity:
                raise ArtifactError(
                    "filtered_runs_quota_exhausted",
                    429,
                    f"this account reached its hourly limit of {per_identity} filtered runs",
                    hint="try again next hour, or raise artifacts.limits.max_filtered_runs_per_identity_per_hour",
                )

    def _direct_executable(self, query: Any, plan: Any) -> tuple[str, Any, dict[str, Any] | None]:
        if plan is None:
            sql, resolution = self._resolve_executable(query)
            return sql, resolution, None
        if plan.kind == "params":
            self._assert_executable_sql(plan.sql)
            return plan.sql, None, {"params": plan.param_echo}
        try:
            resolution = verified_metrics.resolve_for_run(plan.query, datetime.now(UTC), plan.empty_keys)
        except CompileError as exc:
            raise ArtifactError("invalid_filters", 422, exc.message) from exc
        if resolution.lapse is not None:
            raise ArtifactError("metric_lapsed", 409, _LAPSE_TEXT[resolution.lapse])
        compiled = resolution.compiled
        if compiled is None:
            raise ArtifactError("invalid_filters", 422, "this metric could not be computed with these filters")
        self._assert_executable_sql(compiled.sql)
        echo = compiled.params_echo
        return compiled.sql, resolution, {"filters": echo.get("filters"), "time_range": echo.get("time_range")}

    def direct_entry(
        self, query: Any, *, artifact: dict, viewer: dict, http_request: Any = None, plan: Any = None
    ) -> dict[str, Any]:
        if getattr(query, "over_fetches", False) or certified_entries.reads_inputs(query):
            return {"error": _direct_error(_direct_unsupported())}
        started = time.monotonic()
        begun = datetime.now(UTC)
        ran = plan.query if plan is not None else query
        with refresh_timing.entry():
            try:
                sql, resolution, echo = self._direct_executable(query, plan)
            except ArtifactError as exc:
                return {"error": _direct_error(exc)}
            try:
                dependencies = self._dependencies(sql, viewer)
            except Exception:
                log.warning(
                    "artifacts: could not resolve the tables of direct query %s of %s", query.name, artifact["id"]
                )
                return {"error": _direct_error(_tables_unverified())}
            try:
                self.assert_remote_at_run(artifact, ran, sql, dependencies["tables"])
                with refresh_timing.runner():
                    result = self._run(ran, viewer, http_request=http_request, sql=sql)
            except Exception as exc:
                from src.source_access.refusals import refused_connection

                log.warning(
                    "artifacts: direct query %s of %s failed: %s", query.name, artifact["id"], error_text.raw_text(exc)
                )
                connection = refused_connection(exc)
                return {
                    "error": {
                        **_direct_error(exc, self._error_text(exc)),
                        **({"connection": connection} if connection else {}),
                    }
                }
            if query.certified is not None and resolution is not None:
                held = certified_entries.moved(query, resolution.certification)
                if held is not None:
                    return {"error": _direct_error(_EntryLapsed(held.reason, held.message))}
            if plan is not None:
                withheld = self._variant_withheld(query, plan, viewer, {**dependencies, "computed_at": begun})
                if withheld is not None:
                    return {"error": _direct_error(withheld)}
        return {
            "columns": list(result.columns),
            "rows": [list(row) for row in result.rows],
            "row_count": len(result.rows),
            "truncated": bool(result.truncated),
            "refreshed_at": datetime.now(UTC).isoformat(),
            "ms": int(round((time.monotonic() - started) * 1000)),
            **({"filters": echo} if echo is not None else {}),
        }

    def _variant_withheld(
        self, query: Any, plan: Any, viewer: dict, dependencies: dict[str, Any]
    ) -> ArtifactError | None:
        try:
            denial = self._denial(query, viewer, dependencies, check_expiry=False)
            if denial is not None:
                return ArtifactError("access_denied", 403, denial)
            if plan.kind == "params":
                return None
            from src.artifacts.filtered_runs import FilteredRuns

            approval, metric = verified_metrics.load_pinned(query)
            if verified_metrics.lapse_reason(query, approval, metric) is not None:
                return ArtifactError("metric_lapsed", 409, "the approval of this metric no longer holds")
            _approval, allowed, allow_range = FilteredRuns(self)._policy(query)
            if not set(plan.filter_keys) <= allowed or (plan.used_range and not allow_range):
                return ArtifactError(
                    "filter_not_allowed", 403, "the owner of this metric no longer lets readers filter it this way"
                )
            return None
        except ArtifactError as exc:
            return exc
        except Exception:
            log.warning("artifacts: could not re-check a direct variant of %s", query.name, exc_info=True)
            return ArtifactError("access_denied", 403, "your access to this query's tables could not be verified")

    def direct_line(
        self,
        name: str,
        generation: int,
        entry: dict[str, Any],
        item: int | None = None,
        items: list[int | None] | None = None,
    ) -> bytes:
        head = {
            "name": name,
            "generation": generation,
            **({"item": item} if item is not None else {}),
            **({"items": items} if items is not None else {}),
            **{k: v for k, v in entry.items() if k != "rows"},
        }
        try:
            encoded = _compact_json(head)
            if "rows" not in entry:
                return encoded + b"\n"
            pieces = [encoded[:-1] + b',"rows":[']
            size = len(pieces[0]) + 2
            self.assert_result_bytes(size)
            rows = entry["rows"]
            for start in range(0, len(rows), DIRECT_ROWS_PER_CHUNK):
                chunk = _compact_json(rows[start : start + DIRECT_ROWS_PER_CHUNK])[1:-1]
                pieces.append(b"," + chunk if start else chunk)
                size += len(pieces[-1])
                self.assert_result_bytes(size)
                time.sleep(0)
        except ArtifactError as exc:
            return self.direct_line(name, generation, {"error": _direct_error(exc)}, item, items)
        except (TypeError, ValueError):
            log.warning("artifacts: the direct result of %s could not be encoded", name, exc_info=True)
            return self.direct_line(name, generation, {"error": _direct_failed()}, item, items)
        pieces.append(b"]}\n")
        return b"".join(pieces)

    def run_direct(
        self,
        artifact: dict,
        viewer: dict,
        queries: list[Any],
        *,
        generation: int,
        emit: Callable[[bytes], None],
        cancelled: threading.Event,
        room: threading.Semaphore,
        http_request: Any = None,
        stalled: Callable[[], bool] | None = None,
        outcomes: dict[int, str] | None = None,
    ) -> None:
        from src.refresh_auth_cache import refresh_scope

        items = [query if isinstance(query, DirectItem) else DirectItem(query=query) for query in queries]
        viewer_id = str(self._viewer_id(viewer))
        wait_s = max(0, int(self.limits.get("query_timeout_s", 60)))
        per_reader, _ = _viewer_query_concurrency()
        refresh_timing.put("queries", len(items))
        refresh_timing.put("slots_total_held", _VIEWER_QUERY_SLOTS.total_held())

        def lines(asked_for: DirectItem, entry: dict[str, Any]) -> bytes:
            name = asked_for.query.name
            if not asked_for.also:
                return self.direct_line(name, generation, entry, asked_for.item)
            return self.direct_line(name, generation, entry, asked_for.item, [asked_for.item, *asked_for.also])

        def one(position: int, asked_for: DirectItem, queued: float) -> bytes | None:
            query = asked_for.query
            refresh_timing.span("queue_wait", queued)
            if not _took_room(room, cancelled, stalled):
                return None
            line = None
            try:
                if asked_for.refusal is not None:
                    line = lines(asked_for, {"error": _direct_error(asked_for.refusal)})
                    return line
                asked = refresh_timing.clock()
                try:
                    with _VIEWER_QUERY_SLOTS.hold(viewer_id, _viewer_query_concurrency, wait_s, cancelled.is_set):
                        refresh_timing.span("slot_wait", asked)
                        if cancelled.is_set():
                            return None
                        try:
                            entry = self.direct_entry(
                                query,
                                artifact=artifact,
                                viewer=viewer,
                                http_request=http_request,
                                plan=asked_for.plan,
                            )
                        except Exception:
                            log.exception("artifacts: direct query %s failed unexpectedly", query.name)
                            entry = {"error": _direct_failed()}
                except _ViewerQueryCancelled:
                    return None
                except _ViewerQueryBusy as exc:
                    refresh_timing.span("slot_wait", asked)
                    refresh_timing.count("busy_count")
                    entry = {"error": {"code": "query_slots_busy", "status": 503, "message": str(exc)}}
                line = lines(asked_for, entry)
                if outcomes is not None:
                    served = "error" not in entry and line.endswith(b"]}\n")
                    outcomes[position] = "ready" if served else "failed"
                return line
            finally:
                if line is None:
                    room.release()

        workers = max(1, min(len(items), per_reader))
        with certified_entries.run_scope(), self.remote_gate_batch(), refresh_scope(viewer):
            pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="artifact-direct-query")
            try:
                queued = refresh_timing.clock()
                futures = {
                    pool.submit(contextvars.copy_context().run, one, position, item, queued): item.query
                    for position, item in enumerate(items)
                }
                ran = 0
                for future in as_completed(futures):
                    query = futures.pop(future)
                    try:
                        line = future.result()
                    except Exception:
                        log.exception("artifacts: direct query %s could not be answered", query.name)
                        line = None
                    del future
                    if line is None:
                        continue
                    ran += 1
                    if ran == 1:
                        refresh_timing.mark("first_result_ms")
                    emit(line)
                    del line
                refresh_timing.put("ran", ran)
                refresh_timing.mark("queries_done_ms")
            finally:
                pool.shutdown(wait=True, cancel_futures=True)

    def _publish_viewer_entry(
        self,
        query: Any,
        ran: Callable[..., dict[str, Any] | None],
        *,
        artifact: dict,
        manifest: Manifest,
        viewer: dict,
        watch: Any,
        published: dict[str, str],
        lock: threading.Lock,
        previous: dict[str, Any],
        prior_refreshed_at: str | None,
        attempt: str,
        enforcement_mode: str,
        ttl_s: int,
    ) -> dict[str, Any] | None:
        entry = ran(query, watch.proceed)
        if entry is None:
            return None
        with refresh_timing.spanned("publish"):
            if not watch.holds():
                return entry
            key = self._viewer_cache_key(artifact, viewer)
            with certified_entries.run_scope(), _viewer_cache_reachable(), self.data_repo.engine.begin() as conn:
                self.data_repo.lock_viewer_cache(conn, key)
                current = self._viewer_entry_at(key) or {}
                newest = max(str(current.get("refreshed_at") or ""), str(current.get("progressive_attempt") or ""))
                if newest > attempt:
                    return entry
                base = (current.get("results") or {}) if current.get("enforcement_mode") == enforcement_mode else {}
                checked = self._recheck_viewer(
                    conn, manifest, {query.name: entry}, previous, prior_refreshed_at, attempt
                )
                referenced = {
                    str(stored["result_id"])
                    for name, stored in base.items()
                    if name != query.name and isinstance(stored, dict) and stored.get("result_id")
                }
                with lock:
                    protected = frozenset(published.values()) | referenced
                entry = self._retain_viewer_results(
                    conn,
                    artifact=artifact,
                    viewer=viewer,
                    results=checked,
                    enforcement_mode=enforcement_mode,
                    ttl_s=ttl_s,
                    previous=previous,
                    prior_refreshed_at=prior_refreshed_at,
                    protected=protected,
                )[query.name]
                if entry.get("error") and not checked[query.name].get("error"):
                    return checked[query.name]
                payload = {
                    "refreshed_at": current.get("refreshed_at") if base else None,
                    "progressive_attempt": attempt,
                    "enforcement_mode": enforcement_mode,
                    "results": {**base, query.name: _catalog_entry(entry)},
                }
                life = _catalog_life_s(payload["results"], ttl_s)
                self.cache.kv_set(key, json.dumps(payload, allow_nan=False), ttl_s=life)
            if entry.get("result_id") and not entry.get("error") and entry.get("binding"):
                with lock:
                    published[query.name] = str(entry["result_id"])
            watch.committed(query.name)
            return entry

    def _retain_unpublished(
        self,
        conn: Any,
        *,
        published: dict[str, str],
        results: dict[str, Any],
        protected: set[str] | frozenset[str] = frozenset(),
        **kwargs: Any,
    ) -> dict[str, Any]:
        rest = {
            name: entry
            for name, entry in results.items()
            if not (entry.get("result_id") and published.get(name) == str(entry["result_id"]))
        }
        held = frozenset(protected) | frozenset(published.values())
        return {**results, **self._retain_viewer_results(conn, results=rest, protected=held, **kwargs)}

    def _retain_viewer_results(
        self,
        conn: Any,
        *,
        artifact: dict,
        viewer: dict,
        results: dict[str, Any],
        enforcement_mode: str,
        ttl_s: int,
        previous: dict[str, Any],
        prior_refreshed_at: str | None,
        protected: set[str] | frozenset[str] = frozenset(),
    ) -> dict[str, Any]:
        prefix = result_records.VIEWER_INDEX_PREFIX
        ledger_key = self._viewer_ledger_key(artifact, viewer)
        keep = min(50, max(1, int(self.limits.get("viewer_results_per_query", 5) or 5)))
        cap = self._viewer_cache_cap()
        self.data_repo.lock_viewer_cache(conn, ledger_key)
        ledger, inline = self._viewer_ledger(ledger_key)
        now = datetime.now(UTC)
        stored = {item["id"]: item for item in ledger if item["expires"] > now.timestamp()}
        dropped = [item["id"] for item in ledger if item["id"] not in stored]
        held = {rid for rid in protected if rid in stored}
        retained = dict(results)
        for name, entry in results.items():
            rid = entry.get("result_id")
            if rid and entry.get("error"):
                if rid in stored:
                    held.add(rid)
                else:
                    retained[name] = {
                        **_viewer_carry_forward(None, None, entry["error"], entry.get("last_attempt_at")),
                        **query_timing.of(entry),
                        "result_duration_ms": None,
                    }
        used = sum(_ledger_bytes(stored[rid]) for rid in held) + sum(map(_ledger_bytes, inline.values()))
        written: list[tuple[str, str, dict]] = []
        for name, entry in results.items():
            if not (entry.get("result_id") and not entry.get("error") and entry.get("binding")):
                continue
            raw = json.dumps({**entry, "enforcement_mode": enforcement_mode}, allow_nan=False)
            if cap and used and used + len(raw) > cap:
                refusal = _viewer_cache_full(used + len(raw), cap)
                prior = previous.get(name) or {}
                if not certified_entries.same_certification(prior.get("evidence"), entry.get("evidence")):
                    prior = {}
                prior_id = str(prior.get("result_id") or "")
                carry = prior_id in held
                if not carry and prior_id in stored and used + _ledger_bytes(stored[prior_id]) <= cap:
                    held.add(prior_id)
                    used += _ledger_bytes(stored[prior_id])
                    carry = True
                retained[name] = {
                    **_viewer_carry_forward(
                        prior if carry else None, prior_refreshed_at, refusal.message, entry.get("last_attempt_at")
                    ),
                    **query_timing.failed_attempt(entry),
                }
                continue
            used += len(raw)
            life = _life_s(entry, ttl_s)
            item = {
                "id": entry["result_id"],
                "query": entry["binding"]["query"],
                "expires": (now + timedelta(seconds=life)).timestamp(),
                "bytes": len(raw),
            }
            written.append((entry["result_id"], raw, item))
        per_query: dict[str, int] = {}
        for query in [item["query"] for _, _, item in written] + [stored[rid]["query"] for rid in held]:
            per_query[query] = per_query.get(query, 0) + 1
        kept: list[dict] = []
        for item in reversed(list(stored.values())):
            size = _ledger_bytes(item)
            seen = per_query.get(item["query"], 0)
            if item["id"] in held:
                kept.append(item)
            elif seen < keep and (not cap or used + size <= cap):
                per_query[item["query"]] = seen + 1
                used += size
                kept.append(item)
            else:
                dropped.append(item["id"])
        kept.reverse()
        for rid in dropped:
            self.cache.kv_delete(f"{prefix}:{rid}")
        index = result_records.ResultIndex(self.cache, prefix)
        for rid, raw, item in written:
            index.put(rid, raw, max(1, int(item["expires"] - now.timestamp())))
        items = [*kept, *(item for _, _, item in written)]
        self._save_viewer_ledger(ledger_key, items, inline, ttl_s)
        return retained

    def _viewer_cache_cap(self) -> int:
        cap = max(0, int(self.limits.get("max_viewer_cache_bytes_per_reader", VIEWER_CACHE_BYTES_DEFAULT) or 0))
        return max(cap, int(self.limits.get("max_result_bytes", 0) or 0)) if cap else 0

    def _viewer_ledger(self, ledger_key: str) -> tuple[list[dict], dict[str, dict]]:
        try:
            ledger = json.loads(self.cache.kv_get(ledger_key) or "{}")
        except ValueError:
            ledger = {}
        now = datetime.now(UTC).timestamp()
        inline = {k: v for k, v in (ledger.get("inline") or {}).items() if v["expires"] > now}
        return ledger.get("items") or [], inline

    def _save_viewer_ledger(self, ledger_key: str, items: list[dict], inline: dict[str, dict], ttl_s: int) -> None:
        now = datetime.now(UTC).timestamp()
        held = [*inline.values(), *items]
        longest = max([ttl_s, *(int(v["expires"] - now) + 1 for v in held)])
        body = {"items": items, **({"inline": inline} if inline else {})}
        self.cache.kv_set(ledger_key, json.dumps(body), ttl_s=longest)

    def reserve_inline_result(
        self,
        conn: Any,
        ledger_key: str,
        catalog_key: str,
        key: str,
        size: int,
        ttl_s: int,
        *,
        reachable: frozenset[str] | None = None,
        release: Callable[[str], None] | None = None,
        current: Callable[[Any], bool] | None = None,
    ) -> ArtifactError | None:
        self.data_repo.lock_viewer_cache(conn, ledger_key)
        ledger, inline = self._viewer_ledger(ledger_key)
        if reachable is not None and (current is None or current(conn)):
            for gone in [k for k in inline if k != key and k not in reachable]:
                inline.pop(gone)
                if release is not None:
                    release(gone)
        held = inline.pop(key, None)
        now = datetime.now(UTC).timestamp()
        items = [item for item in ledger if item["expires"] > now]
        catalog = (self._viewer_entry_at(catalog_key) or {}).get("results") or {}
        shown = {str(e["result_id"]) for e in catalog.values() if isinstance(e, dict) and e.get("result_id")}
        used = sum(map(_ledger_bytes, inline.values())) + sum(_ledger_bytes(i) for i in items if i["id"] in shown)
        cap = self._viewer_cache_cap()
        refused = None
        if size and cap and used and used + size > cap:
            refused = _viewer_cache_full(used + size, cap)
            if held is not None:
                inline[key] = held
                used += held["bytes"]
        elif size:
            inline[key] = {"bytes": size, "expires": now + ttl_s}
            used += size
        kept: list[dict] = []
        for item in reversed(items):
            extra = 0 if item["id"] in shown else _ledger_bytes(item)
            if item["id"] in shown or not cap or used + extra <= cap:
                used += extra
                kept.append(item)
            else:
                self.cache.kv_delete(f"{result_records.VIEWER_INDEX_PREFIX}:{item['id']}")
        kept.reverse()
        self._save_viewer_ledger(ledger_key, kept, inline, ttl_s)
        return refused

    def _read_versions(self, dependencies: dict[str, Any]) -> dict[str, Any]:
        tables = dependencies["tables"]
        try:
            return provenance.read_versions(tables, self.catalog.list_all())
        except Exception:
            log.warning("artifacts: could not read the data versions of a viewer run", exc_info=True)
            return provenance.unknown_versions(tables)

    def _viewer_evidence(
        self,
        resolution: Any,
        dependencies: dict[str, Any],
        before: Any,
        viewer: dict,
        scope: dict,
        run_check: Any,
    ) -> dict | None:
        if resolution is None or before is None:
            return None
        invalid_time = result_records.invalid_time_count(resolution, run_check)
        after = self._read_versions(dependencies)
        return result_records.run_evidence(
            resolution,
            provenance.pinned_through_run(before, after),
            datetime.now(UTC),
            self._viewer_id(viewer),
            scope,
            invalid_time,
        )

    def _viewer_principal(self, artifact: dict, viewer: dict) -> str:
        return f"viewer:{self._viewer_id(viewer)}:g{int(artifact.get('share_generation') or 0)}"

    def _result_binding(self, artifact: dict, manifest: Manifest, name: str, viewer: dict) -> dict[str, Any]:
        return {
            "artifact_id": artifact["id"],
            "query": name,
            "manifest_hash": manifest.hash,
            "principal": self._viewer_principal(artifact, viewer),
            "reader": self._viewer_id(viewer),
            "credential": result_records.credential_scope(viewer),
            "mode": "viewer",
            "data_generation": int(artifact.get("data_generation") or 0),
            "share_generation": int(artifact.get("share_generation") or 0),
        }

    def viewer_inspection_gate(
        self, artifact: dict, user: dict | None, http_request: Any = None, rendered_version: Any = None
    ) -> str | None:
        if (artifact.get("data_mode") or "none") != "viewer" or not isinstance(user, dict):
            raise _result_unavailable()
        self.refuse_view_as_passthrough(artifact, user)
        self.require_person_session(artifact, user, http_request)
        hold = self._viewer_hold(artifact, rendered_version)
        if hold is None:
            return None
        return str(hold.get("message") or "per-reader data is held for this report")

    def viewer_inspection_hold(self, artifact: dict, user: dict | None, http_request: Any = None) -> bool:
        from src.source_access.refusals import SourceAccessRefusal

        try:
            return self.viewer_inspection_gate(artifact, user, http_request) is not None
        except (ArtifactError, SourceAccessRefusal):
            return True

    def owned_viewer_result_query(
        self, artifact: dict, result_id: str, user: dict | None, http_request: Any = None
    ) -> str | None:
        from src.source_access.refusals import SourceAccessRefusal

        try:
            found = self.get_viewer_result(artifact, result_id, user, http_request=http_request)
        except (ArtifactError, SourceAccessRefusal):
            return None
        if found.get("state") != "ready":
            return None
        return str(found.get("query") or "") or None

    def get_viewer_result(
        self,
        artifact: dict,
        result_id: str,
        user: dict | None,
        *,
        http_request: Any = None,
        rendered_version: Any = None,
    ) -> dict[str, Any]:
        if (artifact.get("data_mode") or "none") != "viewer" or not isinstance(user, dict):
            raise _result_unavailable()
        entry = self._viewer_record(result_id)
        binding = (entry or {}).get("binding")
        name = binding.get("query") if isinstance(binding, dict) else None
        if (
            entry is None
            or not isinstance(binding, dict)
            or entry.get("result_id") != result_id
            or binding.get("artifact_id") != artifact["id"]
            or binding.get("mode") != "viewer"
            or binding.get("reader") != self._viewer_id(user)
            or binding.get("credential") != result_records.credential_scope(user)
        ):
            raise _result_unavailable()
        self.refuse_view_as_passthrough(artifact, user)
        self.require_person_session(artifact, user, http_request)
        manifest = self.manifest(artifact)
        base = {"result_id": result_id, "query": name}
        withheld = self._result_withheld(artifact, manifest, binding, entry, user, rendered_version)
        if withheld is not None:
            return {**base, "state": "withheld", "reason": withheld}
        expires = _aware_iso(entry.get("expires_at"))
        if expires is None or expires <= datetime.now(UTC) or self.outlived(artifact, entry):
            return {**base, "state": "expired", "reason": "this result expired and is not recomputed"}
        refusal = row_cap.stored_refusal(str(name), entry)
        if refusal is not None:
            return {**base, "state": "withheld", "reason": refusal.message, "error_code": row_cap.CODE}
        return {
            **base,
            "state": "ready",
            "columns": entry.get("columns") or [],
            "rows": entry.get("rows") or [],
            "row_count": entry.get("row_count") or 0,
            "truncated": bool(entry.get("truncated")),
            "computed_at": entry.get("refreshed_at"),
            "expires_at": entry.get("expires_at"),
            "evidence": entry.get("evidence"),
            "execution_scope": entry.get("execution_scope"),
        }

    def _result_withheld(self, *args: Any) -> str | None:
        try:
            return self._result_withheld_checks(*args)
        except Exception:
            log.warning("artifacts: could not re-check a viewer result", exc_info=True)
            return "your access to this result could not be verified"

    def _result_withheld_checks(
        self, artifact: dict, manifest: Manifest, binding: dict, entry: dict, user: dict, rendered_version: Any
    ) -> str | None:
        if (
            binding.get("manifest_hash") != manifest.hash
            or binding.get("data_generation") != int(artifact.get("data_generation") or 0)
            or binding.get("principal") != self._viewer_principal(artifact, user)
        ):
            return "the report or its data settings changed after this result was computed"
        query = manifest.get(str(binding.get("query")))
        if query is None:
            return "the query this result came from is no longer part of the report"
        if getattr(query, "over_fetches", False):
            return "numbers fetched from MCP tools are not kept as results"
        held = self._certified_hold(artifact, query, entry, "viewer")
        if held is not None:
            return held.message
        if entry.get("enforcement_mode") != "passthrough" and self._enforcement_mode(artifact) == "passthrough":
            return "the source of these rows now answers per person; refresh to see what it allows you"
        if self._stale_viewer_results({str(binding.get("query")): entry}):
            return "these numbers read data that can no longer be served from a stored result"
        hold = self._viewer_hold(artifact, rendered_version)
        if hold is not None:
            return str(hold.get("message") or "per-reader data is held for this report")
        try:
            denial = self._denial(query, user, entry, check_expiry=False)
        except Exception:
            log.warning("artifacts: could not re-check a viewer result", exc_info=True)
            return "your access to this query's tables could not be verified"
        return denial

    def _viewer_hold(self, artifact: dict, rendered_version: Any = None) -> dict | None:
        version = artifact.get("head_version") if rendered_version is None else rendered_version
        gate = self._viewer_gate
        if gate is not None:
            return gate(artifact, version)
        from src.artifacts.code_review import viewer_hold

        return viewer_hold(artifact, version, schedule=False)

    def refuse_view_as_passthrough(self, artifact: dict, viewer: Any) -> None:
        from src.source_access.principal import is_view_as, refuse_view_as

        if is_view_as(viewer) and (self._has_fetches(artifact) or self._reads_passthrough_bigquery(artifact)):
            raise refuse_view_as(viewer)

    def require_person_session(self, artifact: dict, viewer: Any, http_request: Any) -> None:
        if http_request is None:
            return
        from app.auth.session_binding import request_chat_session_id
        from src.source_access.session_origin import assert_session_reads_as_person

        if request_chat_session_id(http_request, viewer) is None:
            return
        if self._has_fetches(artifact) or self._reads_passthrough_bigquery(artifact):
            assert_session_reads_as_person(http_request, viewer)

    def _has_fetches(self, artifact: dict) -> bool:
        if (artifact.get("data_mode") or "none") == "none":
            return False
        manifest = self.manifest(artifact)
        if getattr(manifest, "fetches", None):
            return True
        return artifact.get("data_mode") == "viewer" and certified_entries.manifest_reads_inputs(manifest)

    def _shared_bigquery_refused(self, artifact: dict) -> bool:
        return self._reads_passthrough_bigquery(artifact)

    def _refuse_shared_bigquery_in_passthrough(self, artifact: dict) -> None:
        from src.source_access.refusals import SHARED_IDENTITY_HINT, SourceAccessRefusal

        if self._shared_bigquery_refused(artifact):
            raise SourceAccessRefusal("passthrough_path_unsupported", hint=SHARED_IDENTITY_HINT)

    def _reads_passthrough_bigquery(self, artifact: dict) -> bool:
        return bool(self.passthrough_query_names(artifact))

    def _enforcement_mode(self, artifact: dict) -> str:
        return "passthrough" if self._reads_passthrough_bigquery(artifact) else "service"

    def passthrough_query_names(self, artifact: dict) -> set[str]:
        from src.source_access import modes

        manifest = self.manifest(artifact)
        if manifest is None or not manifest.queries:
            return set()
        candidates = [
            row
            for row in self.catalog.list_all()
            if row.get("source_type") == "bigquery" and row.get("query_mode") in ("remote", "materialized")
        ]
        if not candidates:
            return set()
        resolver = modes.ModeResolver()
        passthrough = {str(row.get("id") or "") for row in candidates if resolver.is_protected(row)}
        if not passthrough:
            return set()
        names: set[str] = set()
        for query in manifest.queries:
            try:
                tables = self._query_table_ids(query)
            except Exception:  # noqa: BLE001
                names.add(query.name)
                continue
            if any(table in passthrough for table in tables):
                names.add(query.name)
        return names

    def enqueue_auto_refresh(self, artifact_id: str, actor_user_id: str | None, names: Sequence[str]) -> str:
        row = self.jobs.enqueue(
            REFRESH_JOB_KIND,
            {
                "artifact_id": artifact_id,
                "requested_by": actor_user_id,
                "generation": self.data_repo.latest_generation(artifact_id) + 1,
                "auto": True,
                "only": sorted(names),
            },
            priority=PERSON_STARTED,
            idempotency_key=f"{REFRESH_JOB_KIND}:auto:{artifact_id}",
        )
        return str(row["id"])

    def enqueue_refresh(
        self,
        artifact_id: str,
        actor_user_id: str | None,
        *,
        by_principal: bool = False,
        for_head: int | None = None,
    ) -> str:
        """Queue ONE shared refresh for this artifact; return the job id.

        Deduplicated on the artifact, not on the caller: ten readers hitting
        Refresh want one query run, and the job's idempotency key collapses
        them onto the row already queued or running. Task 4 implements the
        worker side; the payload is the contract between them.
        """
        row = self.jobs.enqueue(
            REFRESH_JOB_KIND,
            {
                "artifact_id": artifact_id,
                "requested_by": actor_user_id,
                # A restricted principal asked (see ``refresh_shared``).
                "requested_by_principal": bool(by_principal),
                "generation": self.data_repo.latest_generation(artifact_id) + 1,
            },
            priority=PERSON_STARTED,
            idempotency_key=f"{REFRESH_JOB_KIND}:{artifact_id}" + (f":head{for_head}" if for_head is not None else ""),
        )
        return str(row["id"])

    def enqueue_initial_run(
        self,
        artifact: dict,
        actor_user_id: str | None = None,
        *,
        by_principal: bool = False,
        for_head: int | None = None,
    ) -> str | None:
        if (artifact.get("data_mode") or "none") != "shared" or not artifact.get("data_identity_user_id"):
            return None
        manifest = self.manifest(artifact)
        if not manifest.queries:
            return None
        current = self._current_rows(artifact, manifest)
        if all(
            query.name in current and not self._superseded(query, current[query.name]) for query in manifest.queries
        ):
            return None
        try:
            self._require_audience(artifact, reader=COMPUTE)
        except ArtifactError:
            return None
        return self.enqueue_refresh(str(artifact["id"]), actor_user_id, by_principal=by_principal, for_head=for_head)

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------

    @staticmethod
    def _superseded(query: Any, row: dict[str, Any]) -> bool:
        if query.certified is None:
            return False
        state = certified_entries.current(query)
        if state.lapse is not None or state.has_inputs:
            return False
        evidence = row.get("evidence")
        return not certified_entries.servable(evidence, state) or certified_entries.dates_moved(evidence, state)

    @staticmethod
    def _resolve_entry(query: Any, clock: datetime) -> Any:
        if query.certified is not None:
            return certified_entries.resolve_for_run(query)
        return verified_metrics.resolve_for_run(query, clock)

    def tables_unreadable_by(self, identity_user_id: str, manifest: Manifest | None) -> list[str]:
        from app.auth.elevation import run_unnarrowed

        return run_unnarrowed(lambda: self._tables_unreadable_by(identity_user_id, manifest))

    def _tables_unreadable_by(self, identity_user_id: str, manifest: Manifest | None) -> list[str]:
        from app.api.query import UnresolvedTableDependency

        identity = self.users.get_by_id(identity_user_id) or {"id": identity_user_id}
        missing: list[str] = []
        for query in manifest.queries if manifest is not None else ():
            try:
                tables = self._query_table_ids(query, registered=True)
            except UnresolvedTableDependency as exc:
                missing.append(f"{exc.reference} (not in the table catalog)")
                continue
            except Exception:  # noqa: BLE001
                missing.append(f"{query.name} (its tables could not be resolved)")
                continue
            for table_id in tables:
                if table_id not in missing and not self._can_read(identity, table_id):
                    missing.append(table_id)
        return missing

    def dependencies_of(self, manifest: Manifest | None) -> dict[str, list[str]]:
        tables: list[str] = []
        metrics: list[str] = []
        for query in manifest.queries if manifest is not None else ():
            tables.extend(self._query_table_ids(query))
            if query.metric is not None:
                metrics.append(query.metric_id)
        return {"tables": tables, "metrics": metrics}

    def _query_table_ids(self, query: Any, *, registered: bool = False) -> list[str]:
        if getattr(query, "over_fetches", False):
            return []
        if query.certified is not None:
            return self._certified_tables(query, registered=registered)
        if query.metric is not None:
            tables = query.pinned_tables
            if not tables:
                raise ValueError("a pinned query without a pin names no table")
            if registered:
                self._require_registered_ids(tables)
            return tables
        return self._query_tables(
            reader_params.table_sql(query) if query.parameters else query.sql, frozenset(), registered
        )

    def _require_registered_ids(self, table_ids: list[str]) -> None:
        from app.api.query import UnresolvedTableDependency

        known = {str(r.get("id") or "") for r in self.catalog.list_all()}
        missing = next((t for t in table_ids if t not in known), None)
        if missing is not None:
            raise UnresolvedTableDependency(missing)

    def _certified_tables(self, query: Any, *, registered: bool = False) -> list[str]:
        state = certified_entries.current(query)
        if state.sql is None:
            return []
        sql = state.sql
        key = ("certified_tables", sql, state.input_names, registered)
        return list(memoized(key, lambda: self._query_tables(sql, state.input_names, registered)))

    def _certified_hold(
        self, artifact: dict, query: Any, row: dict | None, mode: str, *, as_recorded: bool = False
    ) -> certified_entries.Hold | None:
        if getattr(query, "certified", None) is None:
            return None
        row = row or {}
        stored = any(row.get(key) for key in ("object_key", "rows", "row_count", "result_id"))
        held = certified_entries.hold(query, row.get("evidence"), mode=mode, stored=stored, as_recorded=as_recorded)
        if held is not None or not stored:
            return held
        try:
            state = certified_entries.current(query)
            self._assert_remote_allowed(artifact, str(state.sql), self._certified_tables(query), state.input_names)
        except ArtifactError as exc:
            return certified_entries.Hold(provenance.REMOTE_TABLE, exc.message)
        except Exception:
            log.warning("artifacts: could not resolve the tables of certified entry %s", query.name, exc_info=True)
            return certified_entries.Hold(
                provenance.PROVENANCE_UNKNOWN, "the tables this query reads could not be verified"
            )
        return None

    @contextlib.contextmanager
    def remote_gate_batch(self) -> Iterator[None]:
        if _REMOTE_GATE.get() is not None or not manifest_cache.enabled():
            yield
            return
        token = _REMOTE_GATE.set(_CatalogOnce(lambda: self.catalog.list_all()))
        try:
            yield
        finally:
            _REMOTE_GATE.reset(token)

    def assert_remote_at_run(self, artifact: dict, query: Any, sql: str, tables: Sequence[str] | None) -> None:
        if query.certified is not None:
            self._assert_remote_allowed(artifact, sql, list(tables or ()))
            return
        if not manifest_cache.enabled():
            return
        self._assert_remote_allowed(artifact, sql, list(tables or ()), batch=_REMOTE_GATE.get())

    def _assert_remote_allowed(
        self,
        artifact: dict,
        sql: str,
        tables: Sequence[str],
        input_names: frozenset[str] = frozenset(),
        batch: Any = None,
    ) -> None:
        if artifact.get("remote_allowed"):
            return
        from src.artifacts.queries import remote_refusal

        catalog = self.catalog if batch is None else batch
        if input_names:
            from src.semantic.certified_query_inputs import InputSkippingCatalog

            catalog = InputSkippingCatalog(catalog, input_names)
        refused = remote_refusal(sql, list(tables), catalog)
        if refused is not None:
            raise ArtifactError(
                "invalid_queries",
                422,
                f"{refused}, and remote tables are not allowed in this artifact",
                hint="allow remote tables in the artifact's data settings",
            )

    def _tables_of(self, query: Any) -> list[str] | None:
        if query is None:
            return None
        try:
            return list(self._query_table_ids(query))
        except Exception:  # noqa: BLE001
            return None

    def _executable_sql(self, query: Any) -> str:
        return self._resolve_executable(query)[0]

    @read_fresh
    def row_check_identity(self, identity_user_id: str | None, artifact: dict | None = None) -> dict:
        from app.auth.elevation import run_unnarrowed

        if artifact is not None:
            run_unnarrowed(lambda: self._require_audience(artifact, reader=COMPUTE))
        return self._identity({"data_identity_user_id": identity_user_id})

    @read_fresh
    def check_row_cap(self, query: Any, identity: dict, *, timeout_s: int, artifact: dict | None = None) -> None:
        from app.auth.elevation import run_unnarrowed

        def run() -> None:
            with certified_entries.run_scope():
                sql = self._executable_sql(query)
                if artifact is not None and manifest_cache.enabled():
                    self._assert_remote_allowed(artifact, sql, self._tables_of(query) or [])
                self._run(query, identity, shared_identity=True, sql=sql, timeout_s=timeout_s)

        run_unnarrowed(run)

    def _resolve_executable(self, query: Any) -> tuple[str, Any]:
        if getattr(query, "over_fetches", False):
            raise _fetch_execution_refusal()
        if query.metric is None and query.certified is None:
            return (reader_params.default_sql(query) if query.parameters else query.sql), None
        try:
            resolution = self._resolve_entry(query, datetime.now(UTC))
        except CompileError as exc:
            raise ArtifactError("invalid_queries", 422, exc.message) from exc
        if resolution.lapse is not None:
            if query.certified is not None:
                raise _EntryLapsed(resolution.lapse, _lapse_message(resolution))
            raise ArtifactError("metric_lapsed", 409, _LAPSE_TEXT[resolution.lapse])
        if query.certified is not None and resolution.has_inputs:
            superseded = certified_entries.CERTIFICATION_SUPERSEDED
            raise _EntryLapsed(superseded, certified_entries.LAPSE_TEXT[superseded])
        assert resolution.sql is not None
        sql = resolution.sql
        self._assert_executable_sql(sql)
        return sql, resolution

    @staticmethod
    def _assert_executable_sql(sql: str) -> None:
        from src.artifacts.queries import _sql_error

        error = _sql_error(sql)
        if error is not None:
            raise ArtifactError("invalid_queries", 422, error)

    @staticmethod
    def _lapsed_write(query: Any, reason: str, message: str) -> dict[str, Any]:
        return {
            "query_name": query.name,
            "object_key": "",
            "row_count": 0,
            "bytes": 0,
            "columns": None,
            "truncated": False,
            "last_error": message,
            "succeeded": False,
            "source_bases": None,
            "result_id": None,
            "evidence": (
                certified_entries.lapsed_evidence(query, reason)
                if query.certified is not None
                else verified_metrics.lapsed_evidence(query, reason)
            ),
        }

    @staticmethod
    def _carried_write(query: Any, prior: dict | None, message: str, evidence: Any) -> dict[str, Any]:
        kept = prior or {}
        return {
            "query_name": query.name,
            "object_key": kept.get("object_key") or "",
            "row_count": kept.get("row_count") or 0,
            "bytes": kept.get("bytes") or 0,
            "columns": kept.get("columns"),
            "truncated": bool(kept.get("truncated")) and bool(kept.get("object_key")),
            "last_error": message,
            "succeeded": False,
            "source_bases": kept.get("source_bases"),
            "result_id": kept.get("result_id"),
            "evidence": evidence,
            "source_tables": kept.get("source_tables"),
        }

    def _recheck_pins(
        self,
        conn: Any,
        manifest: Manifest,
        writes: list[dict[str, Any]],
        results: dict[str, Any],
        previous: dict[str, dict],
    ) -> list[dict[str, Any]]:
        from src.repositories.metric_approvals_pg import lock_metrics

        metric_queries = {q.name: q for q in manifest.queries if q.metric is not None}
        pinned = [w for w in writes if w["succeeded"] and w["query_name"] in metric_queries]
        if not pinned:
            return self._recheck_certified(conn, manifest, writes, results, previous)
        lock_metrics(conn, [metric_queries[w["query_name"]].metric_id for w in pinned])
        checked: list[dict[str, Any]] = []
        for write in writes:
            query = metric_queries.get(write["query_name"])
            if query is None or not write["succeeded"]:
                checked.append(write)
                continue
            approval, metric = verified_metrics.load_pinned(query, conn)
            reason = verified_metrics.lapse_reason(query, approval, metric)
            if reason is None:
                checked.append(write)
                continue
            message = _LAPSE_TEXT[reason]
            results[query.name] = {"error": message, "row_count": 0}
            checked.append(self._lapsed_write(query, reason, message))
        return self._recheck_certified(conn, manifest, checked, results, previous)

    def _recheck_certified(
        self,
        conn: Any,
        manifest: Manifest,
        writes: list[dict[str, Any]],
        results: dict[str, Any],
        previous: dict[str, dict],
    ) -> list[dict[str, Any]]:
        held = {w["query_name"] for w in writes if w["object_key"]}
        queries = {q.name: q for q in manifest.queries if q.certified is not None and q.name in held}
        if not queries:
            return writes
        states = certified_entries.locked_current(conn, list(queries.values()))
        checked: list[dict[str, Any]] = []
        for write in writes:
            query = queries.get(write["query_name"])
            state = states[query.name] if query is not None else None
            if query is None or state is None:
                checked.append(write)
                continue
            if (
                certified_entries.matches(write["evidence"], state)
                if write["succeeded"]
                else certified_entries.servable(write["evidence"], state, conn)
            ):
                checked.append(write)
                continue
            reason = state.lapse or certified_entries.CERTIFICATION_SUPERSEDED
            message = state.message or _LAPSE_TEXT[reason]
            prior = previous.get(query.name) if write["succeeded"] else None
            if prior and prior.get("object_key") and certified_entries.servable(prior["evidence"], state, conn):
                results[query.name] = {"error": message, "row_count": prior.get("row_count") or 0}
                checked.append(self._carried_write(query, prior, message, prior["evidence"]))
                continue
            results[query.name] = {"error": message, "row_count": 0}
            checked.append(self._lapsed_write(query, reason, message))
        return checked

    @staticmethod
    def _viewer_superseded(
        query: Any, held: certified_entries.Hold, kept: dict | None, prior_refreshed_at: str | None, attempt: str
    ) -> dict[str, Any]:
        entry = _viewer_carry_forward(kept, prior_refreshed_at, held.message, attempt)
        if entry.get("evidence") is None:
            entry["evidence"] = certified_entries.lapsed_evidence(query, held.reason)
        return entry

    def _recheck_viewer(
        self,
        conn: Any,
        manifest: Manifest,
        results: dict[str, Any],
        previous: dict[str, Any],
        prior_refreshed_at: str | None,
        attempt: str,
    ) -> dict[str, Any]:
        queries = [
            q
            for q in manifest.queries
            if q.certified is not None and (results.get(q.name) or {}).get("refreshed_at") == attempt
        ]
        if not queries:
            return results
        states = certified_entries.locked_current(conn, queries)
        checked = dict(results)
        for query in queries:
            state = states[query.name]
            if certified_entries.matches(results[query.name]["evidence"], state):
                continue
            reason = state.lapse or certified_entries.CERTIFICATION_SUPERSEDED
            held = certified_entries.Hold(reason, state.message or _LAPSE_TEXT[reason])
            prior = previous.get(query.name)
            servable = not state.has_inputs and certified_entries.servable((prior or {}).get("evidence"), state, conn)
            kept = prior if servable else None
            superseded = self._viewer_superseded(query, held, kept, prior_refreshed_at, attempt)
            checked[query.name] = {**superseded, **query_timing.failed_attempt(results[query.name])}
        return checked

    def _viewer_verification(
        self, query: Any, viewer: dict, stored: dict[str, Any], shown: dict[str, Any], now: datetime
    ) -> dict[str, Any]:
        emptied = bool(stored.get("refreshed_at")) and not shown.get("refreshed_at")
        row = stored if shown.get("result_id") == stored.get("result_id") and not emptied else shown
        verification = verified_metrics.evaluate(query, mode="viewer", row=row, has_object=True, now=now)
        if certified_entries.reads_inputs(query) and certified_input_live.refused(shown):
            return self._refused_input_verification(query, viewer, shown, verification, now)
        return verification

    def _refused_input_verification(
        self, query: Any, viewer: dict, result: dict, verification: dict[str, Any], now: datetime
    ) -> dict[str, Any]:
        out = dict(verification)
        if out["reason"] == provenance.PROVENANCE_UNKNOWN and result.get("reason"):
            out["reason"] = result["reason"]
        tables = self._tables_of(query)
        if tables is None or not all(self._can_read(viewer, table) for table in tables):
            return out
        return {**out, **certified_entries.facts(query, now)}

    def _failed_run_due(self, artifact: dict, entry: dict, now: datetime, over_inputs: bool) -> bool:
        if not (entry.get("evidence") or {}).get("failed") or entry.get("refreshed_at"):
            return False
        if over_inputs:
            return certified_input_live.due_at(self, artifact, entry, entry, now) <= now
        attempted = _aware_iso(entry.get("last_attempt_at"))
        return attempted is None or now - attempted >= timedelta(seconds=self._interval(artifact))

    def verification_detail(self, artifact: dict, name: str, user: dict | None, result_id: str | None) -> dict | None:
        manifest = self.manifest(artifact)
        query = manifest.get(name)
        if query is None or (query.metric is None and query.certified is None) or user is None:
            return None
        if artifact.get("data_mode") == "viewer" and certified_entries.reads_inputs(query):
            return self._input_detail(artifact, query, user) if not result_id else None
        if not result_id:
            return None
        if (artifact.get("data_mode") or "none") == "viewer":
            cached = self._viewer_cached(artifact, user) or {}
            row = (cached.get("results") or {}).get(name)
        else:
            row = self._current_rows(artifact, manifest).get(name)
        if (row or {}).get("result_id") != result_id:
            return None
        return self.evidence_detail((row or {}).get("evidence"), user)

    def _input_detail(self, artifact: dict, query: Any, user: dict) -> dict | None:
        with _viewer_cache_reachable():
            entry = certified_input_live.cached(self, artifact, self.manifest(artifact), user).get(query.name)
        if entry is None or not entry.get("refreshed_at"):
            return None
        if certified_input_live.refused(certified_input_live.served(self, artifact, query, user, entry)):
            return None
        return self.evidence_detail(entry.get("evidence"), user, tables_required=False)

    def evidence_detail(self, evidence: Any, user: dict | None, *, tables_required: bool = True) -> dict | None:
        detail = verified_metrics.detail(evidence)
        if detail is None or user is None:
            return None
        tables = [str(d.get("table_id")) for d in detail["dependencies"]]
        if (tables_required and not tables) or not all(self._can_read(user, table) for table in tables):
            return None
        return detail

    def _row_cap(self, query: Any) -> int:
        instance_cap = min(int(self.limits.get("max_rows_per_query") or HARD_MAX_ROWS), HARD_MAX_ROWS)
        declared = query.max_rows
        return instance_cap if declared is None else min(int(declared), instance_cap)

    def _run(
        self,
        query: Any,
        user: dict,
        *,
        shared_identity: bool = False,
        http_request: Any = None,
        sql: str | None = None,
        inputs: Any = None,
        timeout_s: int | None = None,
    ) -> Any:
        if getattr(query, "over_fetches", False):
            raise _fetch_execution_refusal()
        cap = self._row_cap(query)
        limit_s = int(self.limits.get("query_timeout_s", 60))
        result = self.runner.run(
            query.sql if sql is None else sql,
            user=user,
            max_rows=cap,
            timeout_s=limit_s if timeout_s is None else min(limit_s, int(timeout_s)),
            shared_identity=shared_identity,
            http_request=http_request,
            **({"inputs": inputs} if inputs is not None else {}),
        )
        if result.truncated:
            reason = getattr(result, "truncated_reason", None)
            limit = getattr(result, "truncated_limit", None)
            if reason == "size_cap" and limit is not None:
                raise row_cap.cut_by_bytes(query.name, limit)
            if reason in ("limit", "row_ceiling") and limit is not None:
                raise row_cap.exceeded(query.name, limit)
            row_cap.check(query.name, len(result.rows), True, min(cap, _catalog_row_ceiling()), max_result_bytes())
        # Normalized ONCE, here, so the size check, the stored object, the
        # viewer cache and the reader's JSON response all encode the same
        # values. The runner is a protocol: the catalog runner already
        # returns JSON-safe cells, but a date, Decimal or UUID from any other
        # runner would otherwise reach ``json.dumps`` raw.
        return SimpleNamespace(
            columns=list(result.columns),
            rows=[[_json_cell(v) for v in row] for row in result.rows],
            truncated=bool(result.truncated),
            row_scope=getattr(result, "row_scope", None),
        )

    def _payload(self, name: str, result: Any, generation: int, result_id: str | None = None) -> bytes:
        return json.dumps(
            {
                "name": name,
                "result_id": result_id,
                "generation": generation,
                "columns": list(result.columns),
                "rows": [list(row) for row in result.rows],
                "truncated": bool(result.truncated),
                "refreshed_at": datetime.now(UTC).isoformat(),
            },
            allow_nan=False,
        ).encode("utf-8")

    def _assert_result_size(self, payload: bytes) -> None:
        self.assert_result_bytes(len(payload))

    def assert_result_bytes(self, size: int) -> None:
        cap = int(self.limits.get("max_result_bytes", 0) or 0)
        if cap and size > cap:
            raise ArtifactError(
                "result_too_large",
                413,
                f"the result is {size} bytes, over the {cap} byte limit",
                hint="narrow the query (fewer columns, a filter) or lower its max_rows",
            )

    def _unchanged(self, artifact: dict, pending: datetime | None, *, superseded: bool = False) -> dict:
        # Only what is servable now: a row from an earlier authority or query
        # set says nothing about this artifact's data.
        manifest = self.manifest(artifact)
        current = self._current_rows(artifact, manifest)
        withheld = bool(current) and self._shared_bigquery_refused(artifact)
        hidden = set(current) if withheld else self._stale_shared_rows(manifest, current) if current else set()
        held = {
            name: hold.message
            for name, row in current.items()
            if (hold := self._certified_hold(artifact, manifest.get(name), row, "shared")) is not None
        }
        refused = {name: refusal for name, r in current.items() if (refusal := row_cap.stored_refusal(name, r))}
        return {
            "generation": self.data_repo.latest_generation(artifact["id"]),
            "results": {
                name: (
                    {"row_count": None, "truncated": False, "error": held.get(name)}
                    if name in hidden or name in held
                    else {
                        "row_count": None,
                        "truncated": False,
                        "error": refused[name].message,
                        "error_code": row_cap.CODE,
                    }
                    if name in refused
                    else {
                        "row_count": r.get("row_count") or 0,
                        "truncated": bool(r.get("truncated")),
                        "error": r.get("last_error"),
                    }
                )
                for name, r in current.items()
            },
            "next_allowed_at": _iso(pending),
            "refreshed": False,
            **({"superseded": True} if superseded else {}),
        }

    def _require_mode(self, artifact: dict, expected: str) -> None:
        mode = artifact.get("data_mode") or "none"
        if mode != expected:
            raise ArtifactError(
                "data_mode_mismatch",
                409,
                f"this artifact's data mode is {mode!r}, not {expected!r}",
                hint="change the artifact's data settings, or call the route for its actual mode",
            )

    def _identity(self, artifact: dict) -> dict:
        """The service account a ``shared`` refresh runs as.

        Refused — never silently downgraded to the caller — when the account
        is gone or deactivated: running somebody else's dashboard under the
        person who happened to press Refresh is exactly the confused-deputy
        the mode exists to avoid.
        """
        user_id = artifact.get("data_identity_user_id")
        user = self.users.get_by_id(user_id) if user_id else None
        if not user or not user.get("active", True):
            raise ArtifactError(
                "data_identity_unavailable",
                409,
                "the account this artifact's data runs under is not available",
                hint="pick an active backing account in the artifact's data settings",
            )
        return dict(user)

    def _require_audience(self, artifact: dict, *, reader: Any) -> None:
        """Refuse a ``shared`` run the audience rule no longer allows — the
        same ``audience_exceeded`` the data routes answer."""
        check = self._audience_check
        if check is None:
            from src.artifacts.audience import require_audience

            require_audience(artifact, reader=reader)
            return
        if not check(artifact):
            raise ArtifactError(
                "audience_exceeded",
                409,
                "this artifact is shared beyond what its backing account may serve",
                hint="narrow the sharing, or ask an admin to widen the account's artifact audience "
                "(it must also cover the artifact's owner)",
            )

    def _query_tables(self, sql: str, skip_names: frozenset[str] = frozenset(), registered: bool = False) -> list[str]:
        """The registry ids a statement reads, resolved with the execution
        path's own matchers (bare names, internal tables, ``bq``/``sf``/
        ``kbc``/Databricks paths). Raises when a reference cannot be
        resolved — which every caller treats as "not allowed", never as
        "no dependencies"."""
        resolver = self._dependency_resolver
        if resolver is not None:
            return list(resolver(sql))
        from app.api.query import resolve_table_dependencies

        return resolve_table_dependencies(
            sql, catalog=self.catalog, require_registered=registered, skip_names=skip_names
        )

    def _can_read(self, viewer: dict, table_id: str) -> bool:
        check = self._table_access
        if check is None:
            from src.rbac import can_access_table

            check = can_access_table
        return bool(check(viewer, table_id))

    def _policy_revision(self, table_id: str, viewer: dict) -> str | None:
        """The access-policy revision ``viewer``'s rows of ``table_id`` are
        filtered under: a hash of the table's policy SQL and the identity it
        binds (email, live groups), ``None`` when no policy applies.

        Any change to the policy body, or to the viewer's groups or email,
        changes it — which is what retires rows a narrower policy (or a
        narrower membership) would no longer produce.
        """
        if self._policy_fingerprint is not None:
            return self._policy_fingerprint(table_id, viewer)
        from connectors.internal.access import is_internal_table

        if is_internal_table(table_id):
            from app.api.query import internal_scope_revision

            return internal_scope_revision(viewer, table_id, None)
        row = next((r for r in self.catalog.list_all() if str(r.get("id") or "") == table_id), None)
        if row is None or not row.get("access_policy_sql"):
            # No policy on the table (an internal table is not a registry row
            # and carries none): nothing narrows the rows but the grant.
            return None
        from src.access_policy import policy_fingerprint

        return policy_fingerprint(table_id, viewer)

    def _dependencies(self, sql: str, viewer: dict, skip_names: frozenset[str] = frozenset()) -> dict[str, Any]:
        """What a viewer result's validity is bound to, taken BEFORE the query
        runs: the tables it reads and the policy revision of each. Taken
        before, not after, so a policy edited while the query ran leaves the
        entry stamped with the OLD revision and the next serve refuses it."""
        with ensure_table_registry_read_scope():
            tables = self._query_tables(sql, skip_names)
            return {"tables": tables, "policies": {t: self._policy_revision(t, viewer) for t in tables}}

    def _denial(self, query: Any, viewer: dict, result: dict, *, check_expiry: bool = True) -> str | None:
        """Why ``result`` (cached for ``viewer``) may not be served now, or
        ``None`` when it may.

        Checked on every serve: the tables resolved now AND the ones stored
        at refresh (a registry edit must not shrink the set) must all still be
        readable, the policy revision of each must be the one the rows were
        produced under, and the rows must not be past their own expiry. An
        entry with no stored dependencies, a statement whose tables cannot be
        resolved, or a check that raises, all deny.
        """
        if check_expiry:
            expires = _aware_iso(result.get("expires_at"))
            if expires is None or expires <= datetime.now(UTC):
                return "these rows expired before a refresh could replace them"
        stored = result.get("tables")
        if not isinstance(stored, list):
            return "your access to this query's tables could not be verified"
        tables = list(dict.fromkeys([*stored, *self._query_table_ids(query)]))
        for table_id in tables:
            if not self._can_read(viewer, table_id):
                from src.rbac import table_not_in_stack_message

                return table_not_in_stack_message(table_id, viewer)
        policies = result.get("policies") or {}
        for table_id in tables:
            if table_id not in policies or policies[table_id] != self._policy_revision(table_id, viewer):
                return "the access policy on this query's data changed; refresh to see what it allows now"
        if self._time_bound_passed(tables, result.get("computed_at") or result.get("refreshed_at")):
            return _TIME_BOUND_TEXT
        return None

    def manifest_tables(self, manifest: Manifest) -> list[str] | None:
        tables: set[str] = set()
        for name in manifest.names:
            found = self._tables_of(manifest.get(name))
            if found is None:
                return None
            tables.update(str(t) for t in found)
        return sorted(tables)

    def _shared_time_withheld(self, query: Any, row: dict) -> bool:
        if not row.get("object_key"):
            return False
        tables = self._tables_of(query)
        if tables is None:
            tables = [str(r.get("id") or "") for r in self.catalog.list_all()]
        return self._time_bound_passed(tables, _aware(row.get("refreshed_at")))

    def _time_bound_passed(self, tables: Sequence[str], computed_at: Any) -> bool:
        rules = {str(r.get("id") or ""): r.get("access_policy_sql") for r in self.catalog.list_all()}
        since = computed_at if isinstance(computed_at, datetime) else _aware_iso(computed_at)
        return any(bound_crossed(rules.get(str(t)), since) for t in tables)

    def _stored_dependencies(self, artifact: dict, query_name: str, found: dict, viewer: dict, runs: Any) -> tuple:
        result_id = found.get("result_id")
        entry = None
        if result_id:
            entry = self._viewer_record(result_id)
            if not isinstance(entry, dict) and runs is not None:
                return runs.stored_dependencies(str(result_id))
        if not isinstance(entry, dict):
            cached = self._viewer_cached(artifact, viewer)
            entry = ((cached or {}).get("results") or {}).get(query_name)
        if not isinstance(entry, dict):
            return None, None
        return entry.get("tables"), entry.get("policies")

    def entitlement_bindings(
        self, artifact: dict, query_name: str, found: dict, viewer: dict, runs: Any = None
    ) -> dict[str, Any]:
        stored_tables, stored_policies = self._stored_dependencies(artifact, query_name, found, viewer, runs)
        if not isinstance(stored_tables, list) or not isinstance(stored_policies, dict):
            raise ValueError("the result carries no record of the policy it was computed under")
        query = self.manifest(artifact).get(query_name)
        resolved = self._query_table_ids(query) if query is not None else []
        tables = list(dict.fromkeys([*stored_tables, *resolved]))
        for table_id in tables:
            if table_id not in stored_policies or stored_policies[table_id] != self._policy_revision(table_id, viewer):
                raise ValueError("the access policy changed after this result was computed")
        computed_at = found.get("computed_at") or found.get("refreshed_at")
        if self._time_bound_passed(tables, computed_at):
            raise ValueError(_TIME_BOUND_TEXT)
        return {"tables": tables, "policies": {t: stored_policies[t] for t in tables}, "computed_at": computed_at}

    def certified_binding(self, artifact: dict, query_name: str, found: dict, viewer: dict) -> dict[str, Any] | None:
        manifest = self.manifest(artifact)
        query = manifest.get(query_name)
        if query is None or query.certified is None:
            return None
        result_id = found.get("result_id")
        entry: dict | None = None
        if artifact.get("data_mode") == "shared":
            entry = self._current_rows(artifact, manifest).get(query_name)
            same = (entry or {}).get("result_id") == result_id
        elif result_id:
            entry = self._viewer_record(result_id)
            same = entry is not None
        else:
            entry = certified_input_live.cached(self, artifact, manifest, viewer).get(query_name)
            same = (entry or {}).get("refreshed_at") == found.get("computed_at")
        evidence = (entry or {}).get("evidence") or {}
        state = certified_entries.fresh(query)
        if not same or not isinstance(entry, dict) or not certified_entries.servable(evidence, state):
            raise ValueError("the result carries no record of the certification it was computed under")
        if certified_entries.dates_moved(evidence, state):
            raise ValueError(certified_entries.DATES_MOVED_TEXT)
        if state.has_inputs and not entry.get("access_binding"):
            raise ValueError("the result carries no record of the sign-in it was computed with")
        return {
            "certification_id": evidence["certification_id"],
            "definition_hash": evidence["definition_hash"],
            "access_binding": entry.get("access_binding"),
            "params_echo": certified_entries.echo(evidence.get("params_echo")),
        }

    def certified_denial(self, artifact: dict, query: Any, viewer: dict, recorded: Any) -> str | None:
        if getattr(query, "certified", None) is None:
            return None
        if not isinstance(recorded, dict):
            return "the certification behind these numbers could not be verified"
        state = certified_entries.fresh(query)
        evidence = {
            "kind": certified_entries.KIND,
            "certification_id": recorded.get("certification_id"),
            "definition_hash": recorded.get("definition_hash"),
            "params_echo": recorded.get("params_echo"),
        }
        held = certified_entries.hold_of(state, evidence, mode=artifact.get("data_mode"), stored=True)
        if held is not None:
            return held.message
        if not state.has_inputs:
            return None
        current = certified_input_live.access_binding(state, certified_input_live.person_id(viewer))
        if recorded.get("access_binding") != current:
            return "the connection or the tool settings behind these numbers changed"
        failure = certified_input_live.gate_failure(state, viewer)
        return failure.message if failure is not None else None

    def certified_fingerprint(self, query: Any, principal: dict | None, *, inputs: bool) -> dict[str, Any]:
        state = certified_entries.current(query)
        out: dict[str, Any] = {
            "lapse": state.lapse,
            "certification": (state.certification or {}).get("id"),
            "definition": (state.definition or {}).get("definition_hash"),
        }
        if state.behind:
            out["behind"] = True
        if state.sql is None:
            return out
        if principal is not None:
            try:
                out["tables"] = self._dependencies(str(state.sql), principal, state.input_names)
            except Exception:
                log.warning("artifacts: could not resolve the tables of certified entry %s", query.name, exc_info=True)
                out["tables"] = None
        if state.has_inputs and inputs:
            refused = certified_input_live.scoped_gate(query, state, principal)
            out["inputs"] = certified_input_live.access_binding(state, certified_input_live.person_id(principal))
            out["refused"] = refused.reason if refused is not None else None
        return out

    def entitlement_denial(self, viewer: dict, binding: Any) -> str | None:
        try:
            tables = binding["tables"]
            policies = binding["policies"]
            for table_id in tables:
                if not self._can_read(viewer, table_id):
                    from src.rbac import table_not_in_stack_message

                    return table_not_in_stack_message(table_id, viewer)
            for table_id in tables:
                if table_id not in policies or policies[table_id] != self._policy_revision(table_id, viewer):
                    return "the access policy on this data changed"
            if self._time_bound_passed(tables, binding.get("computed_at")):
                return _TIME_BOUND_TEXT
        except Exception:
            log.warning("artifacts: could not re-check an action input", exc_info=True)
            return "your access to this data could not be verified"
        return None

    def _entitled(
        self, artifact: dict, manifest: Manifest, viewer: dict, results: dict[str, Any], *, prepared: bool = False
    ) -> dict[str, Any]:
        """``results`` with every query the viewer may no longer be served emptied.

        Cached viewer rows were produced while the viewer could read the
        tables under a given access policy; re-checking both at serve time
        (:meth:`_denial`) is what keeps a revoked grant, a table leaving the
        viewer's stack, or a narrowed policy from being answered out of the
        cache until it expires. A query that passes is unchanged; a denied
        one keeps only the reason. A check that raises denies — an
        unknowable entitlement serves nothing. A result that already holds no
        rows (a query that never succeeded) has nothing to withhold and passes
        through with its own error.
        """
        checked: dict[str, Any] = {}
        fetch_check = None
        for name, result in results.items():
            query = manifest.get(name)
            if query is None or not isinstance(result, dict):
                checked[name] = result
                continue
            if getattr(query, "over_fetches", False):
                from src.artifacts import fetch_live

                if not result.get("rows") and result.get("refreshed_at") is None:
                    checked[name] = fetch_live.public(result)
                    continue
                if fetch_check is None:
                    fetch_check = fetch_live.ServeCheck(self, manifest, viewer)
                failure = fetch_check.refusal(result)
                checked[name] = fetch_live.public(result if failure is None else fetch_check.withheld(result, failure))
                continue
            if certified_entries.reads_inputs(query):
                checked[name] = certified_input_live.served(self, artifact, query, viewer, result)
                continue
            if not result.get("rows") and not result.get("result_id") and result.get("refreshed_at") is None:
                checked[name] = result_records.public_entry(result)
                continue
            if not prepared and self.outlived(artifact, result):
                continue
            if not prepared and _earlier_day(result) and not self.keeps_last_good():
                if result.get("error") and _attempted_today(result):
                    checked[name] = _viewer_carry_forward(None, None, result["error"], result.get("last_attempt_at"))
                continue
            try:
                held = self._certified_hold(artifact, query, result, "viewer")
                denied = held.message if held is not None else self._denial(query, viewer, result)
            except Exception:
                log.warning("artifacts: could not re-check table access for query %s", name, exc_info=True)
                denied = "your access to this query's tables could not be verified"
            if denied is None:
                checked[name] = result_records.public_entry(result)
            else:
                withheld = _viewer_carry_forward(None, None, denied, result.get("last_attempt_at"))
                checked[name] = {**withheld, "withheld": True}
        return checked

    def _identity_still_active(self, artifact: dict) -> bool:
        """Commit-time re-check of :meth:`_identity`: ``False`` when the
        backing account is gone or deactivated. A lookup that raises
        propagates out of the commit transaction, which rolls back — so an
        unknowable authority publishes nothing either."""
        try:
            self._identity(artifact)
        except ArtifactError:
            return False
        return True

    def _reserve_daily(self, artifact_id: str, wanted: int) -> int:
        cap = int(self.limits.get("max_refreshes_per_day", 0) or 0)
        if not cap:
            return wanted
        day = datetime.now(UTC).strftime("%Y-%m-%d")
        with self.repo.engine.begin() as conn:
            used = self.repo.bump_counter(conn, "refreshes", artifact_id, day, amount=wanted)
            over = max(0, used - cap)
            granted = wanted - over
            if granted <= 0:
                raise ArtifactError(
                    "refresh_quota_exhausted",
                    429,
                    f"this artifact reached its daily refresh limit ({cap})",
                    hint="try again tomorrow, or raise artifacts.limits.max_refreshes_per_day",
                )
            if over:
                self.repo.bump_counter(conn, "refreshes", artifact_id, day, amount=-over)
        return granted

    def _charge_daily(self, artifact_id: str) -> None:
        """Charge one run against the artifact's daily refresh cap.

        Keyed per ARTIFACT, not per actor: a ``shared`` refresh runs as the
        backing account whoever pressed Refresh, so a per-actor key would hand
        every new reader a fresh budget on somebody else's warehouse bill.
        """
        day = datetime.now(UTC).strftime("%Y-%m-%d")
        cap = int(self.limits.get("max_refreshes_per_day", 0) or 0)
        if not cap:
            return
        with self.repo.engine.begin() as conn:
            used = self.repo.bump_counter(conn, "refreshes", artifact_id, day)
            if used > cap:
                # Raising rolls the bump back, so the counter rests AT the cap
                # — same discipline as the version counter in the service.
                raise ArtifactError(
                    "refresh_quota_exhausted",
                    429,
                    f"this artifact reached its daily refresh limit ({cap})",
                    hint="try again tomorrow, or raise artifacts.limits.max_refreshes_per_day",
                )

    def _interval(self, artifact: dict) -> int:
        floor = int(self.limits.get("min_refresh_interval_s", 60) or 60)
        default = int(self.limits.get("default_refresh_interval_s", 3600) or 3600)
        return max(floor, int(artifact.get("refresh_min_interval_s") or default))

    def outlived(self, artifact: dict, entry: dict) -> bool:
        if _expired(entry):
            return True
        refreshed = _aware_iso(entry.get("refreshed_at"))
        life = timedelta(seconds=self.viewer_retention_s(artifact))
        return refreshed is not None and datetime.now(UTC) >= refreshed + life

    def keeps_last_good(self) -> bool:
        return int(self.limits.get("viewer_result_retention_s", VIEWER_RETENTION_DEFAULT_S) or 0) > 0

    def viewer_retention_s(self, artifact: dict) -> int:
        cadences = _VIEWER_CACHE_CADENCES * self._interval(artifact)
        retained = int(self.limits.get("viewer_result_retention_s", VIEWER_RETENTION_DEFAULT_S) or 0)
        return max(cadences, retained)

    def _object_key(self, artifact_id: str, name: str, *, generation: int, run: str) -> str:
        """Immutable, run-qualified: ``artifacts/{id}/data/g{gen}.{run}/{name}.json``,
        where ``run`` is ``{start_hex}.{nonce}``.

        Two overlapping refreshes can claim the same generation, so the
        generation alone would not keep one from overwriting the other's
        object; the run nonce does. Only the fenced transaction publishes a
        key (by pointing the row at it).
        """
        return f"artifacts/{artifact_id}/data/g{int(generation)}.{run}/{name}.json"

    def _current_rows(self, artifact: dict, manifest: Manifest | None = None) -> dict[str, dict]:
        """This artifact's stored snapshots that belong to the head's query set
        AND to its current authority.

        A row written under another ``queries_hash`` ran different SQL (or a
        query the head no longer has), and one written under another backing
        account or ``data_generation`` answers for an authority the artifact
        no longer has; neither is served nor counted for the cadence.
        """
        if manifest is None:
            manifest = self.manifest(artifact)
        names = set(manifest.names)
        generation = int(artifact.get("data_generation") or 0)
        identity = artifact.get("data_identity_user_id")
        return {
            r["query_name"]: r
            for r in self.data_repo.list(artifact["id"])
            if r["query_name"] in names
            and r.get("queries_hash") == manifest.hash
            # Bound to the authority that produced it: the backing account
            # and the data generation it ran under. A change of producer
            # (mode, account, remote_allowed) moves data_generation and
            # retires the row in that same write -- no delete to forget or
            # race -- so the previous account's rows never reach the audience
            # the NEW settings allow. Sharing, link rotation and trash do NOT
            # move it: they change who may read, which the audience rule
            # checks on every serve, and must not blank a dashboard.
            and int(r.get("data_generation") or 0) == generation
            and identity is not None
            and r.get("refreshed_by") == identity
        }

    def _object_exists(self, key: str | None) -> bool:
        if not key:
            return False
        try:
            return self.store.last_modified(key) is not None
        except Exception:
            log.warning("artifacts: snapshot object %s could not be checked", key)
            return False

    def _read_object(self, key: str | None) -> dict | None:
        if not key:
            return None
        try:
            raw = self.store.get_bytes(key)
        except Exception:
            log.warning("artifacts: snapshot object %s could not be read", key)
            return None
        if not raw:
            return None
        try:
            return json.loads(raw)
        except ValueError:
            log.warning("artifacts: snapshot object %s is not valid JSON", key)
            return None

    def _stored_manifest(self, artifact: dict) -> Any:
        version = self._head_version(artifact)
        key = (version or {}).get("queries_key")
        if not key:
            return None
        pending = memoized(("artifact_manifest_prefetch",), dict).get(key)
        raw = pending.result() if pending is not None else self.store.get_bytes(key)
        if not raw:
            return None
        try:
            return json.loads(raw)
        except ValueError as exc:
            raise ArtifactError(
                "invalid_queries",
                422,
                "this version's queries.json could not be read",
                hint="publish a new version with a valid queries.json",
            ) from exc

    def _head_version(self, artifact: dict) -> dict | None:
        number = artifact.get("head_version")
        if number is None:
            return None
        return memoized(
            ("artifact_head_version", artifact["id"], number),
            lambda: self.repo.get_version(artifact["id"], number),
            on=self.repo,
        )

    def _viewer_id(self, viewer: dict | None) -> str | None:
        if not isinstance(viewer, dict):
            return None
        return viewer.get("id") or viewer.get("email")

    def _viewer_cache_key(self, artifact: dict, viewer: dict) -> str:
        # ``share_generation`` and the mode are part of the key because a
        # data-settings write bumps the generation to retire every data
        # token minted before it; a cache keyed on the manifest alone would
        # hand the reader's NEW token their pre-change rows. A fresh key per
        # generation retires them too, with no delete to forget.
        manifest = self.manifest(artifact)
        generation = int(artifact.get("share_generation") or 0)
        mode = artifact.get("data_mode") or "none"
        return f"artdata:{artifact['id']}:{self._viewer_id(viewer)}:g{generation}:{mode}:{manifest.hash}:v2"

    def _viewer_cached(self, artifact: dict, viewer: dict | None) -> dict | None:
        catalog = self._viewer_cached_catalog(artifact, viewer)
        return self._with_inputs(artifact, viewer, self._with_fetched(artifact, viewer, catalog))

    def _with_inputs(
        self, artifact: dict, viewer: dict | None, cached: dict | None, *, only: str | None = None
    ) -> dict | None:
        if not viewer or (artifact.get("data_mode") or "none") != "viewer":
            return cached
        manifest = self.manifest(artifact)
        names = certified_input_live.names(manifest, only=only)
        if not names:
            return cached
        with _viewer_cache_reachable():
            found = certified_input_live.cached(self, artifact, manifest, viewer, only=only)
        if cached is None and not found:
            return None
        base = cached or {"refreshed_at": None}
        kept = {name: entry for name, entry in (base.get("results") or {}).items() if name not in names}
        return {**base, "results": {**kept, **found}}

    @staticmethod
    def _with_refused_inputs(manifest: Manifest, viewer: dict, cached: dict | None) -> dict | None:
        present = (cached or {}).get("results") or {}
        missing = [q for q in certified_input_live.input_queries(manifest) if q.name not in present]
        certified_input_live.prefetch_schema_checks(missing)
        refused = {q.name: certified_input_live.refused_entry(q, viewer) for q in missing}
        refused = {name: entry for name, entry in refused.items() if entry is not None}
        if not refused:
            return cached
        return {**(cached or {"refreshed_at": None}), "results": {**present, **refused}}

    @staticmethod
    def viewer_query_workers() -> int:
        return _viewer_query_concurrency()[0]

    def viewer_query_slot(self, viewer: dict) -> contextlib.AbstractContextManager[None]:
        wait_s = max(0, int(self.limits.get("query_timeout_s", 60)))
        return _VIEWER_QUERY_SLOTS.hold(str(self._viewer_id(viewer)), _viewer_query_concurrency, wait_s)

    def _with_fetched(self, artifact: dict, viewer: dict | None, cached: dict | None) -> dict | None:
        manifest = self.manifest(artifact)
        if not viewer or not getattr(manifest, "fetches", None):
            return cached
        from src.artifacts import fetch_live

        with _viewer_cache_reachable():
            fetched = fetch_live.cached_payload(self, artifact, manifest, viewer)
        if fetched is None:
            return cached
        base = cached or {"refreshed_at": None}
        return {
            **base,
            "fetch_refreshed_at": fetched.get("refreshed_at"),
            "results": {**(base.get("results") or {}), **fetched["results"]},
        }

    def _viewer_entry_at(self, key: str) -> dict | None:
        with _viewer_cache_reachable():
            raw = self.cache.kv_get(key)
        if not raw:
            return None
        try:
            cached = json.loads(raw)
        except ValueError:
            return None
        return cached if isinstance(cached, dict) else None

    def _viewer_record(self, result_id: Any) -> dict | None:
        with _viewer_cache_reachable():
            raw = result_records.ResultIndex(self.cache, result_records.VIEWER_INDEX_PREFIX).get(str(result_id))
        try:
            record = json.loads(raw) if raw else None
        except ValueError:
            return None
        return record if isinstance(record, dict) else None

    def _viewer_ledger_key(self, artifact: dict, viewer: dict | None) -> str:
        return f"artvr-ledger:{artifact['id']}:{self._viewer_id(viewer)}"

    def _viewer_records_missing(self, artifact: dict, viewer: dict | None, results: dict[str, Any]) -> bool:
        wanted = {
            str(entry["result_id"])
            for entry in results.values()
            if isinstance(entry, dict) and entry.get("result_id") and "rows" not in entry
        }
        if not wanted:
            return False
        with _viewer_cache_reachable():
            raw = self.cache.kv_get(self._viewer_ledger_key(artifact, viewer))
        try:
            items = json.loads(raw or "{}").get("items") or []
        except (ValueError, AttributeError):
            return True
        now = datetime.now(UTC).timestamp()
        held = {
            str(item.get("id"))
            for item in items
            if isinstance(item, dict) and isinstance(item.get("expires"), (int, float)) and item["expires"] > now
        }
        return not wanted <= held

    def _viewer_rows(self, artifact: dict, viewer: dict | None, entry: dict) -> list | None:
        record = self._viewer_record(entry["result_id"])
        binding = (record or {}).get("binding")
        if (
            record is None
            or record.get("result_id") != entry["result_id"]
            or not isinstance(binding, dict)
            or binding.get("artifact_id") != artifact["id"]
            or binding.get("reader") != self._viewer_id(viewer)
            or not isinstance(record.get("rows"), list)
        ):
            return None
        return record["rows"]

    def _with_rows(self, artifact: dict, viewer: dict | None, results: dict[str, Any]) -> dict[str, Any]:
        filled: dict[str, Any] = {}
        for name, entry in results.items():
            if isinstance(entry, dict) and certified_input_live.ROWS_OF in entry:
                with _viewer_cache_reachable():
                    entry = certified_input_live.with_rows(self, artifact, viewer, name, entry)
            elif isinstance(entry, dict) and "rows" not in entry and entry.get("result_id"):
                rows = self._viewer_rows(artifact, viewer, entry)
                entry = None if rows is None else {**entry, "rows": rows}
            filled[name] = entry
        return filled

    def _served_results(
        self, artifact: dict, manifest: Manifest, viewer: dict, results: dict[str, Any], *, prepared: bool = False
    ) -> dict[str, Any]:
        filled = self._with_rows(
            artifact, viewer, self._entitled(artifact, manifest, viewer, results, prepared=prepared)
        )
        now = datetime.now(UTC)
        served: dict[str, Any] = {}
        interval = timedelta(seconds=self._interval(artifact))
        for name, entry in filled.items():
            stored = results.get(name) or {}
            if entry is None:
                entry = _viewer_carry_forward(None, None, _ROWS_GONE, stored.get("last_attempt_at"))
            refusal = row_cap.stored_refusal(name, entry)
            if refusal is not None:
                entry = _cap_refused_entry(entry, refusal)
            query = manifest.get(name)
            if certified_entries.reads_inputs(query):
                entry = {**entry, "verification": self._viewer_verification(query, viewer, stored, entry, now)}
            refreshed = _aware_iso(entry.get("refreshed_at"))
            if refreshed is not None:
                entry = {**entry, "due": _result_due(entry, refreshed, now, interval)}
            served[name] = entry
        return served

    def _viewer_cached_catalog(self, artifact: dict, viewer: dict | None) -> dict | None:
        if not viewer:
            return None
        return self._valid_viewer_catalog(artifact, self._viewer_entry_at(self._viewer_cache_key(artifact, viewer)))

    def _valid_viewer_catalog(self, artifact: dict, cached: dict | None) -> dict | None:
        if cached is None:
            return None
        if cached.get("enforcement_mode") != "passthrough":
            if self._enforcement_mode(artifact) == "passthrough":
                return None
            if self._stale_viewer_results(cached.get("results") or {}):
                return None
        return cached

    def _stored_gate(self) -> Any:
        from src.source_access.modes import current_snapshot, is_bigquery_row
        from src.source_access.stored_results import StoredResultGate

        if not any(is_bigquery_row(r) for r in self.catalog.list_all()):
            return StoredResultGate([])
        return current_snapshot().stored_gate()

    def _reads_bigquery(self, tables: Any) -> bool:
        if not isinstance(tables, list):
            return True
        from src.source_access.modes import is_bigquery_row

        rows = {str(r.get("id") or ""): r for r in self.catalog.list_all()}
        return any(is_bigquery_row(rows.get(str(t))) for t in tables)

    def _sql_tables(self, sql: str) -> list[str] | None:
        try:
            return list(self._query_tables(sql))
        except Exception:  # noqa: BLE001
            return None

    def _table_rows(self, tables: list[str]) -> list[dict]:
        wanted = {str(t) for t in tables}
        return [r for r in self.catalog.list_all() if str(r.get("id") or "") in wanted]

    def _result_record(self, bases: Any, sql: str, *, tables: Any = None) -> Any:
        from src.source_access.stored_results import result_record

        if not isinstance(tables, list):
            tables = self._sql_tables(sql)
        if tables is None:
            return None
        return result_record(bases, self._table_rows(tables))

    def _stored_withheld(self, gate: Any, record: Any, tables: Any) -> bool:
        if not isinstance(tables, list):
            return gate.withholds(record, bigquery_sourced=True)
        if gate.withholds(record, bigquery_sourced=self._reads_bigquery(tables)):
            return True
        return any(gate.materialized_input_withheld(row) for row in self._table_rows(tables))

    def _stale_shared_rows(self, manifest: Manifest, rows: dict[str, dict]) -> set[str]:
        gate = self._stored_gate()
        if not gate.active:
            return set()
        return {
            name
            for name, row in rows.items()
            if self._stored_withheld(gate, row.get("source_bases"), self._tables_of(manifest.get(name)))
        }

    def _stale_viewer_results(self, results: dict[str, Any]) -> bool:
        gate = self._stored_gate()
        if not gate.active:
            return False
        return any(
            isinstance(result, dict)
            and (result.get("rows") or result.get("row_count"))
            and self._stored_withheld(gate, result.get("source_bases"), result.get("tables"))
            for result in results.values()
        )

    @staticmethod
    def _error_text(exc: BaseException) -> str:
        if isinstance(exc, ArtifactError):
            return error_text.one_line(exc.message)
        reason = _policy_reason(exc)
        if reason is not None:
            return f"an access policy on this query's data could not be applied ({reason}), so no rows are shown"
        return error_text.reader_text(exc)


def _emit_refresh(
    artifact: dict,
    mode: str,
    results: dict[str, Any],
    *,
    actor: Any,
    duration_ms: int | None = None,
    error_type: str | None = None,
    auto: bool = False,
) -> None:
    """One ``agnes.artifact.data_refresh`` usage event for a completed run
    (spec §2): the mode and whether every query succeeded — never a query,
    a row or an error text. Never raises."""
    try:
        from src.artifacts import usage_telemetry

        ok = error_type is None and all(not (r or {}).get("error") for r in results.values())
        usage_telemetry.emit(
            usage_telemetry.EVENT_DATA_REFRESH,
            artifact,
            actor=actor,
            attributes={"agnes.data.mode": mode, "agnes.data.ok": ok},
        )
        artifact_id = artifact["id"]
        attempt = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
        data_generation = artifact.get("data_generation")
        by_principal = isinstance(actor, dict) and bool(actor.get("principal"))
        product_events.record(
            "artifact.data_refreshed",
            actor=None if by_principal else actor,
            actor_kind="agent" if by_principal else ("schedule" if auto and actor is None else None),
            object_id=artifact_id,
            ok=ok,
            error_type=error_type,
            duration_ms=duration_ms,
            client_kind="scheduler" if auto else ("agent" if by_principal else None),
            source_ref=("artifact_refresh", f"{artifact_id}:{data_generation}:{attempt}"),
            attrs={"data_mode": mode, "auto": auto},
        )
    except Exception:
        log.warning("artifacts: usage telemetry for the refresh of %s failed", artifact.get("id"), exc_info=True)


def shared_refresh_pending(live: Any, artifact: dict) -> str | None:
    """The refresh gate both surfaces share — the reader host's
    ``POST /p/{s}/data/refresh`` and the main-origin
    ``POST /api/artifacts/{id}/data/refresh`` (CLI, MCP).

    Refuses an artifact with no ``shared`` data outright (``409
    data_disabled`` / ``data_mode_mismatch``) and otherwise answers the
    author-set cadence: ``None`` when a refresh may be enqueued now, else the
    ISO time of the next allowed one. The caller shapes the "not yet" answer
    for its audience — the reader host a ``200`` with the last result, the
    script-facing route a ``429``. The audience rule is checked before this
    (:func:`src.artifacts.audience.require_audience`), not here.
    """
    mode = artifact.get("data_mode") or "none"
    if mode == "none":
        raise ArtifactError("data_disabled", 409, "this artifact does not have live data")
    if mode != "shared":
        raise ArtifactError(
            "data_mode_mismatch",
            409,
            f"this artifact's data mode is {mode!r}, not 'shared'",
            hint="a viewer-mode refresh runs as the reader, from the document itself",
        )
    # An empty manifest stores no result, so the cadence below never engages
    # and every request would enqueue another run that does nothing.
    if not live.manifest(artifact).queries:
        raise _no_queries()
    pending = live.next_allowed_at(artifact)
    return pending.isoformat() if pending is not None else None


def _fetch_execution_refusal() -> ArtifactError:
    from src.artifacts.mcp_fetch_admission import enabled

    if not enabled():
        return ArtifactError(
            "fetches_disabled", 409, "MCP tool fetches in artifact live data are turned off on this instance"
        )
    return ArtifactError(
        "fetch_execution_unavailable",
        409,
        "queries over MCP tool fetches run only for each reader in viewer mode",
    )


def _no_queries() -> ArtifactError:
    """Refresh refused: the head version publishes no queries.

    ``data_disabled`` rather than a new code — to a caller it is the same
    situation (there is no live data to refresh), and the reader helper and
    CLI already know how to present it.
    """
    return ArtifactError(
        "data_disabled",
        409,
        "this artifact's current version publishes no queries",
        hint="publish a version with a queries.json to enable refresh",
    )


def _policy_reason(exc: BaseException) -> str | None:
    """The query layer's access-policy refusal reason, if ``exc`` is one.

    Those arrive as ``HTTPException(detail={"reason": "policy_…", …})`` —
    ``policy_error`` and ``policy_mapping_empty`` with status 500, because
    the layer fails CLOSED rather than read the table unfiltered.
    """
    detail = getattr(exc, "detail", None)
    reason = detail.get("reason") if isinstance(detail, dict) else None
    return reason if isinstance(reason, str) and reason.startswith("policy_") else None


def _catalog_row_ceiling() -> int:
    from app.api.query import _max_query_rows

    return _max_query_rows()


def _over_cap(exc: BaseException) -> bool:
    return isinstance(exc, row_cap.PartialResult) and exc.code == row_cap.CODE


def _cap_refused_entry(entry: dict, refusal: ArtifactError) -> dict:
    return {
        **({"over": entry["over"]} if entry.get("over") else {}),
        **_viewer_carry_forward(None, None, refusal.message, entry.get("last_attempt_at")),
        "error_code": row_cap.CODE,
    }


def _cap_refused_snapshot(
    refusal: ArtifactError, *, include_rows: bool, generation: Any, verification: dict, extra: dict | None = None
) -> dict:
    return {
        **(extra or {}),
        "columns": [],
        **({"rows": []} if include_rows else {}),
        "row_count": None,
        "truncated": False,
        "refreshed_at": None,
        "stale_seconds": None,
        "generation": generation or 0,
        "last_error": refusal.message,
        "error_code": row_cap.CODE,
        "hint": refusal.hint,
        "verification": verification,
    }


def _is_authorization_failure(exc: BaseException) -> bool:
    """Whether a query failed because the identity may not read its data.

    The query path reports a denial as an HTTP 401/403 (a table outside the
    caller's stack, an unresolvable access-policy identity); an
    :class:`ArtifactError` carries the same status. An access-policy failure
    (``policy_error``, ``policy_mapping_empty`` — a 500) is one too: the
    rows the policy would now produce are unknown, so the previous ones are
    exactly what must not keep being served. Everything else — a warehouse
    outage, a timeout, a size cap — is transient for this purpose.
    """
    if isinstance(exc, PermissionError):
        return True
    if _policy_reason(exc) is not None:
        return True
    status = getattr(exc, "status_code", None)
    if status is None and isinstance(exc, ArtifactError):
        status = exc.status
    return status in (401, 403)


def _aware_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


#: How many refresh cadences a viewer's cache entry outlives its write by.
#: One would expire it exactly when the next refresh becomes due, leaving a
#: failure at that moment nothing to carry forward.
_VIEWER_CACHE_CADENCES = 2
VIEWER_RETENTION_DEFAULT_S = 259200


def _viewer_query_concurrency() -> tuple[int, int]:
    from app.api.v2_quota import _build_quota_tracker
    from app.instance_config import artifacts_limits

    limits = artifacts_limits()
    scan_slots = _build_quota_tracker().max_concurrent_per_user
    per_reader = max(1, min(int(limits["viewer_query_concurrency_per_reader"]), scan_slots - 1))
    return per_reader, max(1, int(limits["viewer_query_concurrency_total"]))


class _ViewerQueryBusy(Exception):
    def __init__(self, total: int, wait_s: int) -> None:
        super().__init__(
            f"the server was already running its {total} live-data queries for readers for {wait_s}s, "
            "so this query did not run; refresh the report again in a moment"
        )


class _ViewerQueryCancelled(Exception):
    pass


_VIEWER_SLOT_RECHECK_S = 1.0
DIRECT_OPENS_COUNTER = "direct_opens"
DIRECT_VARIANTS_COUNTER = "direct_variants"
DIRECT_ROWS_PER_CHUNK = 200
DIRECT_EXTRA_ITEMS = 8
_DIRECT_VARIANT_FIELDS = ("params", "filters", "time_range")


@dataclass(frozen=True)
class DirectItem:
    query: Any
    item: int | None = None
    plan: Any = None
    refusal: ArtifactError | None = None
    also: tuple[int | None, ...] = ()


def _direct_request(index: int, entry: Any) -> tuple[str, dict[str, Any], bool]:
    if isinstance(entry, str):
        return entry, {}, False
    if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
        raise ArtifactError("invalid_body", 400, f"query {index} must be a name or an object with a name")
    extra = sorted(set(entry) - {"name", *_DIRECT_VARIANT_FIELDS})
    if extra:
        raise ArtifactError("invalid_body", 400, f"query {index} has an unknown field {extra[0]!r}")
    return entry["name"], {key: entry[key] for key in _DIRECT_VARIANT_FIELDS if key in entry}, True


def _variant_given(variant: dict[str, Any]) -> bool:
    return any(value is not None and value != {} for value in variant.values())


def _compact_json(value: Any) -> bytes:
    return json.dumps(value, allow_nan=False, separators=(",", ":")).encode("utf-8")


_DIRECT_ROOM_RECHECK_S = 0.5


def _took_room(
    room: threading.Semaphore, cancelled: threading.Event, stalled: Callable[[], bool] | None = None
) -> bool:
    while not room.acquire(timeout=_DIRECT_ROOM_RECHECK_S):
        if cancelled.is_set():
            return False
        if stalled is not None and stalled():
            log.warning("artifacts: a direct open stopped because its reader stopped taking answers")
            cancelled.set()
            return False
    if cancelled.is_set():
        room.release()
        return False
    return True


def _direct_unsupported() -> ArtifactError:
    return ArtifactError(
        "direct_unsupported", 409, "this query is computed by a refresh of the report, not when it opens"
    )


def _direct_failed() -> dict[str, Any]:
    return {"code": "query_failed", "status": 502, "message": "this query failed; refresh the report to try again"}


def _tables_unverified() -> ArtifactError:
    return ArtifactError(
        "tables_unverified", 502, "the tables this query reads could not be verified, so no rows are shown"
    )


def _direct_error(exc: BaseException, text: str | None = None) -> dict[str, Any]:
    if isinstance(exc, ArtifactError):
        return {
            "code": exc.code,
            "status": exc.status,
            "message": exc.message,
            **({"hint": exc.hint} if exc.hint else {}),
        }
    message = text or error_text.reader_text(exc)
    if _is_authorization_failure(exc):
        return {"code": "access_denied", "status": 403, "message": message}
    return {"code": "query_failed", "status": 502, "message": message}


class _ViewerQuerySlots:
    def __init__(self) -> None:
        self._held: dict[str, int] = {}
        self._total = 0
        self._changed = threading.Condition()

    def total_held(self) -> int:
        return self._total

    @contextlib.contextmanager
    def hold(
        self,
        viewer_id: str,
        limits: Callable[[], tuple[int, int]],
        wait_s: int,
        cancelled: Callable[[], bool] | None = None,
    ) -> Iterator[None]:
        current = {"total": 1}

        def free() -> bool:
            per_reader, total = limits()
            current["total"] = total
            return self._held.get(viewer_id, 0) < per_reader and self._total < total

        deadline = time.monotonic() + wait_s
        with self._changed:
            while not free():
                if cancelled is not None and cancelled():
                    raise _ViewerQueryCancelled()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise _ViewerQueryBusy(current["total"], wait_s)
                self._changed.wait(min(remaining, _VIEWER_SLOT_RECHECK_S))
            self._held[viewer_id] = self._held.get(viewer_id, 0) + 1
            self._total += 1
        try:
            yield
        finally:
            with self._changed:
                self._total -= 1
                remaining = self._held[viewer_id] - 1
                if remaining:
                    self._held[viewer_id] = remaining
                else:
                    del self._held[viewer_id]
                self._changed.notify_all()


_VIEWER_QUERY_SLOTS = _ViewerQuerySlots()


def _viewer_refreshed_at(cached: dict, result: dict) -> str | None:
    """When ONE viewer query last succeeded.

    Per-query since a failed query carries its prior rows forward; an entry
    cached before that has only the run-level stamp.
    """
    if "refreshed_at" in result:
        return result.get("refreshed_at")
    return cached.get("refreshed_at")


def _keeps_last_good_rows(enforcement_mode: str, dependencies: dict[str, Any], scope: dict[str, Any]) -> bool:
    if enforcement_mode == "passthrough" or scope.get("scoped"):
        return False
    policies = dependencies.get("policies")
    tables = dependencies.get("tables")
    if not isinstance(policies, dict) or not isinstance(tables, list):
        return False
    return all(table in policies and policies[table] is None for table in tables)


def _earlier_day(entry: Any) -> bool:
    if not isinstance(entry, dict) or not entry.get("refreshed_at"):
        return False
    day = entry.get("run_date")
    return isinstance(day, str) and day < reader_params.today().isoformat()


def _expired(entry: dict) -> bool:
    if entry.get("expires_at") is None:
        return False
    expires = _aware_iso(entry.get("expires_at"))
    return expires is not None and expires <= datetime.now(UTC)


def _result_due(entry: dict, refreshed: datetime | None, now: datetime, interval: timedelta) -> bool:
    shown = _aware_iso(entry.get("as_of")) or refreshed
    if shown is None:
        return False
    return _earlier_day(entry) or now - shown > interval


def _attempted_today(entry: dict) -> bool:
    attempted = _aware_iso(entry.get("last_attempt_at"))
    return attempted is not None and attempted.date() >= reader_params.today()


def _life_s(entry: dict, fallback: int) -> int:
    expires = _aware_iso(entry.get("expires_at"))
    if expires is None:
        return max(1, int(fallback))
    return max(1, math.ceil((expires - datetime.now(UTC)).total_seconds()))


def _catalog_life_s(results: dict[str, Any], fallback: int) -> int:
    lives = [_life_s(e, fallback) for e in results.values() if isinstance(e, dict) and e.get("expires_at")]
    return max(lives) if lives else max(1, int(fallback))


def _result_unavailable() -> ArtifactError:
    return ArtifactError("result_unavailable", 404, "no such result, or it is not available to you")


VIEWER_CACHE_BYTES_DEFAULT = 33554432


def _refresh_stopped() -> ArtifactError:
    return ArtifactError(
        "refresh_stopped",
        403,
        "your access to this report changed while it refreshed, so its results were not kept",
        hint="reload the report",
    )


_ROWS_GONE = "the cached rows of this query are no longer available; refresh to compute them again"


def _catalog_entry(entry: Any) -> Any:
    if not isinstance(entry, dict):
        return entry
    return {key: value for key, value in entry.items() if key != "rows"}


def _ledger_bytes(item: dict) -> int:
    try:
        return max(0, int(item.get("bytes") or 0))
    except (TypeError, ValueError):
        return 0


def _viewer_cache_full(total: int, cap: int) -> ArtifactError:
    return ArtifactError(
        "result_too_large",
        413,
        f"your results of this report would hold {total} bytes in the cache, over the {cap} byte limit per reader",
        hint=(
            "narrow the query (fewer columns, a filter) or lower its max_rows, "
            "or raise artifacts.limits.max_viewer_cache_bytes_per_reader"
        ),
    )


def _viewer_cache_unavailable() -> ArtifactError:
    return ArtifactError(
        "viewer_data_unavailable",
        503,
        "per-reader data is kept in the coordination backend, which did not answer",
        hint="try again in a moment",
    )


@contextlib.contextmanager
def _viewer_cache_reachable() -> Iterator[None]:
    from app.coordination.base import CoordinationUnavailable

    try:
        yield
    except CoordinationUnavailable as exc:
        raise _viewer_cache_unavailable() from exc


def _json_cell(value: Any) -> Any:
    """One result cell as ``POST /api/query`` returns it: JSON-safe.

    Primitives pass through and everything else (date, datetime, Decimal,
    UUID, bytes) becomes ``str()`` -- the query API's own rule, so an artifact
    shows the same value an analyst running the SQL sees. A non-finite float
    has no JSON form, so it becomes null rather than an unparseable ``NaN``.
    """
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    return str(value)


def _viewer_carry_forward(
    prior: dict | None, prior_refreshed_at: str | None, message: str, attempt: str | None
) -> dict:
    """One failed viewer query: its prior cached result (if any) plus the error.

    The prior rows keep what bound them — their tables, policy revisions and
    ORIGINAL ``expires_at`` — so a failed refresh neither extends their life
    nor detaches them from the serve-time re-check. Rows already past that
    expiry are not carried at all.
    """
    expires = _aware_iso((prior or {}).get("expires_at"))
    if prior and (expires is None or expires <= datetime.now(UTC)):
        prior = None
    if not prior:
        return {
            "columns": [],
            "rows": [],
            "row_count": 0,
            "truncated": False,
            "error": message,
            "refreshed_at": None,
            "last_attempt_at": attempt,
            "result_duration_ms": None,
        }
    if "refreshed_at" in prior:
        refreshed_at = prior.get("refreshed_at")
    else:
        # Cached before per-query stamps existed: the run-level time is its
        # success time, unless that entry was itself an error.
        refreshed_at = None if prior.get("error") else prior_refreshed_at
    return {
        "columns": prior.get("columns") or [],
        **({"rows": prior.get("rows") or []} if "rows" in prior else {}),
        "row_count": prior.get("row_count") or 0,
        "truncated": bool(prior.get("truncated")),
        "error": message,
        "refreshed_at": refreshed_at,
        "last_attempt_at": attempt,
        "expires_at": prior.get("expires_at"),
        "tables": prior.get("tables"),
        "policies": prior.get("policies"),
        "source_bases": prior.get("source_bases"),
        "result_id": prior.get("result_id"),
        "evidence": prior.get("evidence"),
        "execution_scope": prior.get("execution_scope"),
        "binding": prior.get("binding"),
        "result_duration_ms": query_timing.of(prior)["result_duration_ms"],
        **({"run_date": prior["run_date"]} if prior.get("run_date") else {}),
    }


def _timed_viewer_entry(run: Callable[..., dict[str, Any]], query: Any, *, attempt: str, **kwargs: Any) -> dict:
    started = query_timing.start()
    with refresh_timing.entry():
        entry = run(query, attempt=attempt, **kwargs)
    return query_timing.stamped(entry, started, attempt)


def _shared_timing(write: dict, took: int | None) -> dict[str, Any]:
    ok = bool(write.get("succeeded"))
    return {
        "result_duration_ms": took if ok else None,
        "last_attempt_duration_ms": took,
        "last_attempt_status": query_timing.SUCCEEDED if ok else query_timing.FAILED,
    }


def live_data_service() -> LiveDataService:
    """Build the real service (Task 4) — the worker refresh job and the
    ``/api/artifacts/{id}/data*`` routes call this, never the constructor
    directly, so both get the same wiring: the real catalog query runner
    (``app.api.query.run_catalog_query``), the real object store, and the
    instance coordination backend as the viewer-mode cache.

    Not cached — ``artifacts_limits()`` is editable in
    ``/admin/server-config`` and a service pinned at import time would keep
    serving yesterday's limits, same rationale as
    :func:`src.artifacts.service.service`.
    """
    from app.coordination.factory import coordination
    from app.instance_config import artifacts_limits
    from src.artifacts.query_runner import CatalogRunner
    from src.artifacts.store import artifacts_object_store
    from src.repositories import artifact_data_repo, artifacts_repo

    return LiveDataService(
        repo=artifacts_repo(),
        data_repo=artifact_data_repo(),
        store=artifacts_object_store(),
        runner=CatalogRunner(),
        cache=coordination(),
        limits=artifacts_limits(),
    )


__all__ = ["REFRESH_JOB_KIND", "LiveDataService", "live_data_service"]
