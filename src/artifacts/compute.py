from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from src.artifacts import certified_entries, error_text, refresh_timing, result_records, verified_metrics
from src.artifacts.errors import ArtifactError
from src.artifacts.live_data import (
    _LAPSE_TEXT,
    _VIEWER_QUERY_SLOTS,
    _EntryLapsed,
    _is_authorization_failure,
    _viewer_query_concurrency,
    _ViewerQueryBusy,
    _ViewerQueryCancelled,
)
from src.semantic.metric_compiler import CompileError

log = logging.getLogger(__name__)

PURPOSES = frozenset({"open", "filter", "check", "agent", "pin", "monitor", "chat", "render"})
LANES = frozenset({"interactive", "background"})
OPEN_LANES = frozenset({"interactive"})
DIRECT_OPENS_COUNTER = "direct_opens"
DIRECT_VARIANTS_COUNTER = "direct_variants"
DIRECT_ROWS_PER_CHUNK = 200
DIRECT_EXTRA_ITEMS = 8
BUFFERED_LINES_PER_SLOT = 2
STALL_CHECK_S = 0.5
_DIRECT_VARIANT_FIELDS = ("params", "filters", "time_range")
_DIRECT_ROOM_RECHECK_S = 0.5
_LAPSED_CODES = frozenset({"metric_lapsed", "certified_query_lapsed"})
READER_HOST = "reader_host"
IN_PROCESS = "in_process"
AGENT_API = "agent_api"

END = object()
_ADMISSIONS: dict[str, str] = {}
_ADMISSIONS_LOCK = threading.Lock()
_clock: Callable[[], float] = time.monotonic


_SEAL = object()


@dataclass(frozen=True)
class HttpOrigin:
    request: Any

    def __post_init__(self) -> None:
        if self.request is None:
            raise ValueError("an HTTP origin needs the request it came with")


@dataclass(frozen=True)
class SessionOrigin:
    chat_session_id: str

    def __post_init__(self) -> None:
        if not isinstance(self.chat_session_id, str) or not self.chat_session_id:
            raise ValueError("a session origin needs the id of its chat session")


@dataclass(frozen=True)
class PersonOrigin:
    user_id: str
    _seal: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._seal is not _SEAL or not isinstance(self.user_id, str) or not self.user_id:
            raise TypeError("a person origin is built with PersonOrigin.for_user")

    @classmethod
    def for_user(cls, user: Any) -> PersonOrigin:
        if not _plain_person(user):
            raise TypeError("only a signed-in person without a session or delegation has a person origin")
        return cls(user_id=str(user["id"]), _seal=_SEAL)


Origin = HttpOrigin | SessionOrigin | PersonOrigin


@dataclass(frozen=True)
class ComputeContext:
    artifact: dict
    user: Any
    level: str | None
    claims: dict
    current_version: int | None
    origin: Origin
    surface: str = READER_HOST
    _seal: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._seal is not _SEAL:
            raise TypeError(
                "build a ComputeContext with ComputeContext.for_reader, ComputeContext.for_agent "
                "or ComputeContext.in_process"
            )
        if not isinstance(self.origin, (HttpOrigin, SessionOrigin, PersonOrigin)):
            raise TypeError("a ComputeContext needs the origin of its caller")

    @classmethod
    def for_reader(cls, data_context: Any, request: Any) -> ComputeContext:
        from app.artifacts.reader_auth import DataContext

        if type(data_context) is not DataContext:
            raise TypeError("for_reader takes the DataContext a verified data token produced")
        return cls(
            artifact=data_context.artifact,
            user=data_context.user,
            level=str(data_context.level),
            claims=dict(data_context.claims or {}),
            current_version=data_context.current_version,
            origin=HttpOrigin(request),
            surface=READER_HOST,
            _seal=_SEAL,
        )

    @classmethod
    def for_agent(
        cls, served: dict, user: Any, *, level: str, request: Any, current_version: int | None = None
    ) -> ComputeContext:
        if not _plain_person(user):
            raise ArtifactError(
                "principal_not_supported",
                403,
                "this action needs a person's own credential, not an agent or shared-session one",
            )
        if not isinstance(level, str) or not level:
            raise TypeError("an agent read states the access level its caller was resolved to")
        version = served.get("head_version")
        return cls(
            artifact=served,
            user=user,
            level=level,
            claims={"ver": version},
            current_version=current_version if current_version is not None else version,
            origin=HttpOrigin(request),
            surface=AGENT_API,
            _seal=_SEAL,
        )

    @classmethod
    def in_process(
        cls, artifact: dict, user: Any, *, origin: SessionOrigin | PersonOrigin, level: str | None = None
    ) -> ComputeContext:
        if not isinstance(origin, (SessionOrigin, PersonOrigin)):
            raise TypeError("an in-process caller states a session or a person origin")
        version = artifact.get("head_version")
        return cls(
            artifact=artifact,
            user=user,
            level=level,
            claims={"ver": version},
            current_version=version,
            origin=origin,
            surface=IN_PROCESS,
            _seal=_SEAL,
        )

    @property
    def user_id(self) -> str:
        from app.artifacts.access import human_id

        return human_id(self.user)

    def entitled(self, row: dict) -> dict:
        from src.artifacts.code_review import as_seen_at, reader_view

        if self.surface == READER_HOST:
            return reader_view(row)
        if self.surface == AGENT_API or self.level is not None:
            return as_seen_at(row, self.level)
        return row

    @property
    def rendered_version(self) -> Any:
        return self.claims.get("ver")

    @property
    def http_request(self) -> Any:
        if isinstance(self.origin, HttpOrigin):
            return self.origin.request
        if isinstance(self.origin, SessionOrigin):
            from app.auth.session_binding import session_context

            return session_context(self.origin.chat_session_id)
        return None


class ComputeAvailability:
    def __init__(self, context: ComputeContext, request: Any, seal: object = None) -> None:
        if seal is not _SEAL:
            raise TypeError("only the compute core decides that a request may run")
        self._context = context
        self._request = request
        self._lock = threading.Lock()
        self._spent = False

    def spend(self, context: ComputeContext) -> bool:
        origin = context.origin
        if not isinstance(origin, HttpOrigin) or self._context is not context or self._request is not origin.request:
            return False
        with self._lock:
            if self._spent:
                return False
            self._spent = True
            return True


class ComputeCancelled(ArtifactError):
    def __init__(self, *, executed: bool) -> None:
        super().__init__("compute_cancelled", 409, "the computation stopped before it answered")
        self.executed = executed


@dataclass(frozen=True)
class DirectItem:
    query: Any
    item: int | None = None
    plan: Any = None
    refusal: ArtifactError | None = None
    also: tuple[int | None, ...] = ()


@dataclass(frozen=True)
class ComputeMeta:
    purpose: str
    lane: str
    computed_at: str
    timing: dict[str, int]
    definition: dict[str, Any]
    verification: dict[str, str | None]
    projection: dict[str, Any] | None = None
    run_date: str | None = None
    refused: bool = False
    executed: bool | None = None
    filters: dict[str, Any] | None = None


@dataclass(frozen=True)
class ComputeLine:
    wire: Any
    meta: ComputeMeta | None = None


@dataclass(frozen=True)
class ComputeResult:
    answer: dict[str, Any]
    meta: ComputeMeta | None


@dataclass
class _Trace:
    sql: str | None = None
    resolution: Any = None
    timing: dict[str, int] = field(default_factory=dict)
    verification: dict[str, str | None] | None = None
    deliverable: Callable[[], dict[str, Any] | None] | None = None
    run_date: str | None = None
    executed: bool = False
    filters: dict[str, Any] | None = None


def admit(reader_id: str) -> str:
    from app.artifacts.viewer_refresh_runs import MAX_ACTIVE, MAX_ACTIVE_PER_READER

    with _ADMISSIONS_LOCK:
        mine = sum(1 for reader in _ADMISSIONS.values() if reader == reader_id)
        if len(_ADMISSIONS) >= MAX_ACTIVE or mine >= MAX_ACTIVE_PER_READER:
            raise ArtifactError(
                "direct_open_busy",
                429,
                "too many live-data opens are running right now, so this one did not start",
                hint="reload the report in a moment",
            )
        admission = uuid4().hex
        _ADMISSIONS[admission] = reader_id
        return admission


def release(admission: str) -> None:
    with _ADMISSIONS_LOCK:
        _ADMISSIONS.pop(admission, None)


def admitted() -> int:
    with _ADMISSIONS_LOCK:
        return len(_ADMISSIONS)


def buffered_lines(workers: int) -> int:
    return max(1, workers) * BUFFERED_LINES_PER_SLOT


class ArtifactCompute:
    def __init__(self, live: Any) -> None:
        self._live = live

    def refuse_unavailable(self, context: ComputeContext) -> ComputeAvailability:
        from app.artifacts.access import at_least
        from app.artifacts.reader_auth import render_bound
        from src.artifacts import manifest_cache

        _require_context(context)
        artifact = context.artifact
        if (artifact.get("data_mode") or "none") != "viewer" or context.user is None or not manifest_cache.enabled():
            raise _direct_unavailable()
        if render_bound(context.claims or {}):
            raise _direct_unavailable()
        if not at_least(_access_level(context), "read"):
            raise ArtifactError("not_found", 404, "no such artifact")
        if not isinstance(context.origin, HttpOrigin):
            from src.artifacts import audience

            audience.require_audience(artifact, reader=context.user, status_code=403)
        request = context.origin.request if isinstance(context.origin, HttpOrigin) else None
        return ComputeAvailability(context, request, _SEAL)

    def compute(
        self,
        context: ComputeContext,
        requests: Any,
        *,
        generation: Any,
        purpose: str,
        lane: str = "interactive",
        emit: Callable[[Any], None],
        timing: Any = None,
        entered: float = 0.0,
        cancel: threading.Event | None = None,
        available: ComputeAvailability | None = None,
    ) -> ComputeRun:
        _require_call(context, purpose, lane)
        asked = time.monotonic()
        try:
            if not (isinstance(available, ComputeAvailability) and available.spend(context)):
                self.refuse_unavailable(context)
            items, admission = self._compute_admit(context, requests, generation, schedule=purpose != "chat")
        except Exception as exc:
            refresh_timing.admitted(timing, entered)
            refresh_timing.finish(timing, status="refused", error_type=refresh_timing.error_code(exc))
            raise
        refresh_timing.admitted(timing, entered)
        return ComputeRun(
            self,
            context,
            items,
            generation=generation,
            purpose=purpose,
            lane=lane,
            emit=emit,
            timing=timing,
            admission=admission,
            buffered=buffered_lines(self._live.viewer_query_workers()),
            stall_s=float(max(1, int(self._live.limits.get("query_timeout_s", 60)))),
            cancel=cancel,
            admission_ms=_ms(time.monotonic() - asked),
        )

    def compute_one(
        self,
        context: ComputeContext,
        request: Any,
        *,
        purpose: str,
        lane: str = "interactive",
        cancel: threading.Event | None = None,
        available: ComputeAvailability | None = None,
    ) -> ComputeResult:
        lines: list[ComputeLine] = []
        runs: list[ComputeRun] = []

        def collect(item: Any) -> None:
            run = runs[0]
            run.taken(item)
            if item is END:
                run.close("done")
                return
            lines.append(item)

        run = self.compute(
            context,
            [request],
            generation=0,
            purpose=purpose,
            lane=lane,
            emit=collect,
            cancel=cancel,
            available=available,
        )
        runs.append(run)
        run.start()
        assert run.producer is not None
        run.producer.join()
        if not lines:
            raise ComputeCancelled(executed=run.executed.is_set())
        line = lines[0]
        return ComputeResult(answer=json.loads(line.wire), meta=line.meta)

    def _compute_admit(
        self, context: ComputeContext, requests: Any, generation: Any, *, schedule: bool = True
    ) -> tuple[list[DirectItem], str]:
        if isinstance(generation, bool) or not isinstance(generation, int) or not 0 <= generation <= 2**31:
            raise ArtifactError("invalid_body", 400, "generation must be a whole number")
        hold = self._compute_hold(context) if schedule else self._compute_hold_read_only(context)
        if hold:
            from src.artifacts.code_review import hold_error

            raise hold_error(hold)
        self._live.refuse_view_as_passthrough(context.artifact, context.user)
        self._compute_session_rule(context)
        items = self._compute_items(context.artifact, context.user, requests)
        variants = sum(1 for query in items if query.plan is not None)
        opens = int(any(query.plan is None and query.refusal is None for query in items))
        admission = admit(context.user_id)
        try:
            self._compute_charge(context.artifact, context.user, opens=opens, variants=variants)
        except BaseException:
            release(admission)
            raise
        return items, admission

    @staticmethod
    def _compute_hold(context: ComputeContext) -> dict | None:
        from src.artifacts.code_review import request_current_review, viewer_hold

        request_current_review(context.artifact, context.current_version)
        return viewer_hold(context.artifact, context.rendered_version)

    @staticmethod
    def _compute_hold_read_only(context: ComputeContext) -> dict | None:
        from src.artifacts.code_review import viewer_hold

        return viewer_hold(context.artifact, context.rendered_version, schedule=False)

    def _compute_session_rule(self, context: ComputeContext) -> None:
        origin = context.origin
        if isinstance(origin, HttpOrigin):
            self._live.require_person_session(context.artifact, context.user, origin.request)
            return
        if isinstance(origin, PersonOrigin):
            if not _plain_person(context.user) or str(context.user.get("id")) != origin.user_id:
                from src.source_access.refusals import SourceAccessRefusal

                raise SourceAccessRefusal("principal_unresolvable")
            return
        if not isinstance(origin, SessionOrigin):
            raise TypeError("compute needs the origin of its caller")
        from app.auth.session_binding import request_chat_session_id, session_context

        session_id = request_chat_session_id(session_context(origin.chat_session_id), context.user)
        live = self._live
        if live._has_fetches(context.artifact) or live._reads_passthrough_bigquery(context.artifact):
            from src.source_access.session_origin import assert_session_id_reads_as_person

            assert_session_id_reads_as_person(session_id or origin.chat_session_id, context.user)

    def _compute_items(self, artifact: dict, viewer: dict | None, raw: Any) -> list[DirectItem]:
        if not isinstance(raw, list) or not raw:
            raise ArtifactError("invalid_body", 400, "queries must be a non-empty list of query names")
        known = {query.name: query for query in self._live.manifest(artifact).queries}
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

                    runs = FilteredRuns(self._live)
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

    def _compute_charge(self, artifact: dict, viewer: dict, *, opens: int = 1, variants: int = 0) -> None:
        live = self._live
        cap = int(live.limits.get("max_refreshes_per_day", 0) or 0)
        per_identity = int(live.limits.get("max_filtered_runs_per_identity_per_hour", 300) or 0)
        if not (cap and (opens or variants)) and not (per_identity and variants):
            return
        now = datetime.now(UTC)
        key = f"{artifact['id']}:{live._viewer_id(viewer)}"
        day, hour = now.strftime("%Y-%m-%d"), now.strftime("%Y-%m-%dT%H")
        with live.repo.engine.begin() as conn:
            if cap and opens and live.repo.bump_counter(conn, DIRECT_OPENS_COUNTER, key, day, amount=opens) > cap:
                raise ArtifactError(
                    "direct_open_quota_exhausted",
                    429,
                    f"you opened this report's numbers {cap} times today, the daily limit",
                    hint="try again tomorrow, or raise artifacts.limits.max_refreshes_per_day",
                )
            if (
                cap
                and variants
                and live.repo.bump_counter(conn, DIRECT_VARIANTS_COUNTER, key, day, amount=variants) > cap
            ):
                raise ArtifactError(
                    "filtered_runs_quota_exhausted",
                    429,
                    f"you filtered this report's numbers {cap} times today, the daily limit",
                    hint="try again tomorrow, or raise artifacts.limits.max_refreshes_per_day",
                )
            reader = str(viewer["id"])
            if per_identity and variants:
                used = live.repo.bump_counter(conn, "filtered_runs_identity", reader, hour, amount=variants)
            else:
                used = 0
            if used > per_identity:
                raise ArtifactError(
                    "filtered_runs_quota_exhausted",
                    429,
                    f"this account reached its hourly limit of {per_identity} filtered runs",
                    hint="try again next hour, or raise artifacts.limits.max_filtered_runs_per_identity_per_hour",
                )

    def _compute_executable(self, query: Any, plan: Any, now: datetime) -> tuple[str, Any, dict[str, Any] | None, str]:
        live = self._live
        if plan is None:
            if query.parameters and query.metric is None and query.certified is None:
                from src.artifacts import reader_params

                return reader_params.bind_entry(query, day=now.date()).sql, None, None, now.date().isoformat()
            sql, resolution = live._resolve_executable(query, now)
            return sql, resolution, None, now.date().isoformat()
        if plan.kind == "params":
            live._assert_executable_sql(plan.sql)
            return plan.sql, None, {"params": plan.param_echo}, str(plan.run_date or now.date().isoformat())
        try:
            resolution = verified_metrics.resolve_for_run(plan.query, now, plan.empty_keys)
        except CompileError as exc:
            raise ArtifactError("invalid_filters", 422, exc.message) from exc
        if resolution.lapse is not None:
            raise ArtifactError("metric_lapsed", 409, _LAPSE_TEXT[resolution.lapse])
        compiled = resolution.compiled
        if compiled is None:
            raise ArtifactError("invalid_filters", 422, "this metric could not be computed with these filters")
        live._assert_executable_sql(compiled.sql)
        echo = compiled.params_echo
        return (
            compiled.sql,
            resolution,
            {"filters": echo.get("filters"), "time_range": echo.get("time_range")},
            now.date().isoformat(),
        )

    def _compute_entry(
        self,
        query: Any,
        *,
        artifact: dict,
        viewer: dict,
        http_request: Any = None,
        plan: Any = None,
        trace: _Trace | None = None,
        proceed: Callable[[], bool] | None = None,
        entitled: Callable[[dict], dict] | None = None,
    ) -> dict[str, Any]:
        live = self._live
        if getattr(query, "over_fetches", False):
            return {"error": _direct_error(_direct_unsupported())}
        if certified_entries.reads_inputs(query):
            from src.artifacts import certified_input_live

            if plan is not None or not certified_input_live.direct_eligible(live, artifact, live.manifest(artifact)):
                return {"error": _direct_error(_direct_unsupported())}
            return self._compute_inputs_entry(
                query,
                artifact=artifact,
                viewer=viewer,
                http_request=http_request,
                trace=trace,
                proceed=proceed,
                entitled=entitled,
            )
        started = time.monotonic()
        begun = datetime.now(UTC)
        ran = plan.query if plan is not None else query
        with refresh_timing.entry():
            try:
                sql, resolution, echo, run_date = self._compute_executable(query, plan, begun)
            except ArtifactError as exc:
                return {"error": _direct_error(exc)}
            if trace is not None:
                trace.sql, trace.resolution, trace.run_date, trace.filters = sql, resolution, run_date, echo
            try:
                dependencies = live._dependencies(sql, viewer)
            except Exception:
                log.warning(
                    "artifacts: could not resolve the tables of direct query %s of %s", query.name, artifact["id"]
                )
                return {"error": _direct_error(_tables_unverified())}
            try:
                live.assert_remote_at_run(artifact, ran, sql, dependencies["tables"])
                before = live._read_versions(dependencies) if resolution is not None else None
                if proceed is not None and not proceed():
                    raise _ViewerQueryCancelled()
                with refresh_timing.runner():
                    if trace is not None:
                        trace.executed = True
                    result = live._run(ran, viewer, http_request=http_request, sql=sql)
                evidence = live._viewer_evidence(
                    resolution,
                    dependencies,
                    before,
                    viewer,
                    result_records.execution_scope(result.row_scope),
                    lambda check_sql: live._run(ran, viewer, http_request=http_request, sql=check_sql),
                )
            except _ViewerQueryCancelled:
                raise
            except Exception as exc:
                from src.source_access.refusals import refused_connection

                log.warning(
                    "artifacts: direct query %s of %s failed: %s", query.name, artifact["id"], error_text.raw_text(exc)
                )
                connection = refused_connection(exc)
                return {
                    "error": {
                        **_direct_error(exc, live._error_text(exc)),
                        **({"connection": connection} if connection else {}),
                    }
                }
            if query.certified is not None and resolution is not None:
                held = certified_entries.moved(query, resolution.certification)
                if held is not None:
                    if trace is not None:
                        trace.verification = {"status": "lapsed", "reason": held.reason}
                    return {"error": _direct_error(_EntryLapsed(held.reason, held.message))}
            withheld = self._compute_withheld(query, plan, viewer, {**dependencies, "computed_at": begun})
            if withheld is not None:
                return {"error": _direct_error(withheld)}
            entry = {
                "columns": list(result.columns),
                "rows": [list(row) for row in result.rows],
                "row_count": len(result.rows),
                "truncated": bool(result.truncated),
                "refreshed_at": datetime.now(UTC).isoformat(),
                "ms": int(round((time.monotonic() - started) * 1000)),
                **({"filters": echo} if echo is not None else {}),
            }
            return _labelled(query, entry, _transient_verification(query, evidence, result), trace)

    def _compute_inputs_entry(
        self,
        query: Any,
        *,
        artifact: dict,
        viewer: dict,
        http_request: Any,
        trace: _Trace | None,
        proceed: Callable[[], bool] | None,
        entitled: Callable[[dict], dict] | None = None,
    ) -> dict[str, Any]:
        from src.artifacts import certified_input_live

        live = self._live
        started = time.monotonic()
        begun = datetime.now(UTC)
        with refresh_timing.entry():
            try:
                prepared = certified_input_live.direct_inputs(live, artifact, query, viewer, proceed)
            except Exception:
                log.warning("artifacts: the inputs of direct query %s could not be prepared", query.name, exc_info=True)
                prepared = certified_input_live.unverifiable()
            if not isinstance(prepared, certified_input_live.Direct):
                return {"error": _input_error(prepared)}
            if trace is not None:
                trace.sql, trace.resolution = prepared.sql, prepared.resolution
                trace.run_date = begun.date().isoformat()
            if proceed is not None and not proceed():
                raise _ViewerQueryCancelled()
            try:
                with refresh_timing.runner():
                    if trace is not None:
                        trace.executed = True
                    result = live._run(
                        query, viewer, http_request=http_request, sql=prepared.sql, inputs=prepared.fetched.relations
                    )
            except Exception as exc:
                from src.source_access.refusals import refused_connection

                log.warning(
                    "artifacts: direct query %s of %s failed: %s", query.name, artifact["id"], error_text.raw_text(exc)
                )
                connection = refused_connection(exc)
                return {
                    "error": {
                        **_direct_error(exc, live._error_text(exc)),
                        **({"connection": connection} if connection else {}),
                    }
                }

            def deliverable() -> dict[str, Any] | None:
                try:
                    failure = certified_input_live.direct_deliverable(
                        live, artifact, query, prepared, viewer, begun, entitled=entitled
                    )
                except Exception:
                    log.warning("artifacts: could not re-check direct query %s", query.name, exc_info=True)
                    failure = certified_input_live.unverifiable()
                return _input_error(failure) if failure is not None else None

            if trace is not None:
                trace.deliverable = deliverable
            else:
                refused = deliverable()
                if refused is not None:
                    return {"error": refused}
            entry = {
                "columns": list(result.columns),
                "rows": [list(row) for row in result.rows],
                "row_count": len(result.rows),
                "truncated": bool(result.truncated),
                "refreshed_at": datetime.now(UTC).isoformat(),
                "ms": int(round((time.monotonic() - started) * 1000)),
            }
            return _labelled(query, entry, _input_verification(live, query, prepared, result, viewer), trace)

    def _compute_withheld(
        self, query: Any, plan: Any, viewer: dict, dependencies: dict[str, Any]
    ) -> ArtifactError | None:
        from src.artifacts import fetch_live

        return fetch_live.fresh(lambda: self._compute_recheck(query, plan, viewer, dependencies))

    def _compute_recheck(
        self, query: Any, plan: Any, viewer: dict, dependencies: dict[str, Any]
    ) -> ArtifactError | None:
        live = self._live
        try:
            denial = live._denial(query, viewer, dependencies, check_expiry=False)
            if denial is not None:
                return ArtifactError("access_denied", 403, denial)
            if plan is None or plan.kind == "params":
                return None
            from src.artifacts.filtered_runs import FilteredRuns

            approval, metric = verified_metrics.load_pinned(query)
            if verified_metrics.lapse_reason(query, approval, metric) is not None:
                return ArtifactError("metric_lapsed", 409, "the approval of this metric no longer holds")
            _approval, allowed, allow_range = FilteredRuns(live)._policy(query)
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

    def _compute_line(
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
            self._live.assert_result_bytes(size)
            rows = entry["rows"]
            for start in range(0, len(rows), DIRECT_ROWS_PER_CHUNK):
                chunk = _compact_json(rows[start : start + DIRECT_ROWS_PER_CHUNK])[1:-1]
                pieces.append(b"," + chunk if start else chunk)
                size += len(pieces[-1])
                self._live.assert_result_bytes(size)
                time.sleep(0)
        except ArtifactError as exc:
            return self._compute_line(name, generation, {"error": _direct_error(exc)}, item, items)
        except (TypeError, ValueError):
            log.warning("artifacts: the direct result of %s could not be encoded", name, exc_info=True)
            return self._compute_line(name, generation, {"error": _direct_failed()}, item, items)
        pieces.append(b"]}\n")
        return b"".join(pieces)

    def _compute_run_all(
        self,
        context: ComputeContext,
        items: list[DirectItem],
        *,
        generation: int,
        emit: Callable[[Any], None],
        cancelled: threading.Event,
        room: threading.Semaphore,
        stalled: Callable[[], bool] | None = None,
        outcomes: dict[int, str] | None = None,
        executed: threading.Event | None = None,
        purpose: str = "open",
        lane: str = "interactive",
        admission_ms: int = 0,
    ) -> None:
        from src.refresh_auth_cache import refresh_scope

        live = self._live
        artifact, viewer, http_request = context.artifact, context.user, context.http_request
        viewer_id = str(live._viewer_id(viewer))
        wait_s = max(0, int(live.limits.get("query_timeout_s", 60)))
        per_reader, _ = _viewer_query_concurrency()
        refresh_timing.put("queries", len(items))
        refresh_timing.put("slots_total_held", _VIEWER_QUERY_SLOTS.total_held())

        def lines(asked_for: DirectItem, entry: dict[str, Any]) -> bytes:
            name = asked_for.query.name
            if not asked_for.also:
                return self._compute_line(name, generation, entry, asked_for.item)
            return self._compute_line(name, generation, entry, asked_for.item, [asked_for.item, *asked_for.also])

        def one(position: int, asked_for: DirectItem, queued: float) -> ComputeLine | None:
            query = asked_for.query
            refresh_timing.span("queue_wait", queued)
            trace = _Trace(timing={"admission_ms": admission_ms, "queue_ms": _ms(refresh_timing.clock() - queued)})
            waited = time.monotonic()
            if not _took_room(room, cancelled, stalled):
                return None
            began = time.monotonic()
            trace.timing["buffer_ms"] = _ms(began - waited)
            line = None
            try:
                if asked_for.refusal is not None:
                    entry: dict[str, Any] = {"error": _direct_error(asked_for.refusal)}
                    line = lines(asked_for, entry)
                    return _projected(line, context, asked_for, entry, trace, purpose, lane)
                asked = refresh_timing.clock()
                try:
                    with _VIEWER_QUERY_SLOTS.hold(viewer_id, _viewer_query_concurrency, wait_s, cancelled.is_set):
                        refresh_timing.span("slot_wait", asked)
                        slotted = time.monotonic()
                        if cancelled.is_set():
                            return None
                        try:
                            entry = self._compute_entry(
                                query,
                                artifact=artifact,
                                viewer=viewer,
                                http_request=http_request,
                                plan=asked_for.plan,
                                trace=trace,
                                proceed=proceeding,
                                entitled=context.entitled,
                            )
                        except _ViewerQueryCancelled:
                            raise
                        except Exception:
                            log.exception("artifacts: direct query %s failed unexpectedly", query.name)
                            entry = {"error": _direct_failed()}
                        finally:
                            if trace.executed and executed is not None:
                                executed.set()
                        trace.timing.update(slot_ms=_ms(slotted - began), run_ms=_ms(time.monotonic() - slotted))
                except _ViewerQueryCancelled:
                    return None
                except _ViewerQueryBusy as exc:
                    refresh_timing.span("slot_wait", asked)
                    refresh_timing.count("busy_count")
                    entry = {"error": {"code": "query_slots_busy", "status": 503, "message": str(exc)}}
                line = lines(asked_for, entry)
                if trace.deliverable is not None and _served(line, entry):
                    refused = trace.deliverable()
                    if refused is not None:
                        trace.verification = None
                        entry = {"error": refused}
                        line = lines(asked_for, entry)
                if outcomes is not None:
                    outcomes[position] = "ready" if _served(line, entry) else "failed"
                return _projected(line, context, asked_for, entry, trace, purpose, lane)
            finally:
                if line is None:
                    room.release()

        def proceeding() -> bool:
            return not cancelled.is_set()

        workers = max(1, min(len(items), per_reader))
        with (
            certified_entries.run_scope(),
            live.remote_gate_batch(),
            refresh_scope(viewer),
            _input_dispatch(items),
        ):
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


class ComputeRun:
    def __init__(
        self,
        core: ArtifactCompute,
        context: ComputeContext,
        items: list[DirectItem],
        *,
        generation: int,
        purpose: str,
        lane: str,
        emit: Callable[[Any], None],
        timing: Any,
        admission: str,
        buffered: int,
        stall_s: float,
        cancel: threading.Event | None = None,
        admission_ms: int = 0,
    ) -> None:
        self.core = core
        self.admission_ms = admission_ms
        self.context = context
        self.items = items
        self.generation = generation
        self.purpose = purpose
        self.lane = lane
        self.timing = timing
        self.admission = admission
        self.stall_s = stall_s
        self.cancelled = cancel if cancel is not None else threading.Event()
        self.consumed = threading.Event()
        self.executed = threading.Event()
        self.room = threading.Semaphore(buffered)
        self.status = "not_delivered"
        self.producer: threading.Thread | None = None
        self._emit = emit
        self._handoff = threading.Lock()
        self._pending = 0
        self._waiting_since: float | None = None

    def start(self) -> None:
        try:
            self.producer = threading.Thread(
                target=contextvars.copy_context().run,
                args=(self._produce,),
                name="artifact-direct-open",
                daemon=True,
            )
            self.producer.start()
        except BaseException:
            release(self.admission)
            raise

    def taken(self, item: Any) -> None:
        if item is not END:
            self.room.release()
        with self._handoff:
            self._pending = max(0, self._pending - 1)
            self._waiting_since = _clock() if self._pending else None

    def close(self, status: str) -> None:
        self.status = status
        self.cancelled.set()
        self.consumed.set()

    def stalled(self) -> bool:
        with self._handoff:
            since = self._waiting_since
        return since is not None and _clock() - since >= self.stall_s

    def _put(self, item: Any) -> None:
        with self._handoff:
            self._pending += 1
            if self._pending == 1:
                self._waiting_since = _clock()
        try:
            self._emit(item)
        except Exception:
            log.warning("artifacts: a live-data answer could not be handed over; stopping", exc_info=True)
            self.cancelled.set()
            self.consumed.set()

    def _await_consumer(self) -> None:
        while not self.consumed.wait(min(STALL_CHECK_S, self.stall_s)):
            if self.stalled():
                self.cancelled.set()
                return

    def _produce(self) -> None:
        from src.request_memo import without_request_memo

        outcomes: dict[int, str] = {}
        try:
            with refresh_timing.active(self.timing), without_request_memo():
                self.core._compute_run_all(
                    self.context,
                    self.items,
                    generation=self.generation,
                    emit=self._put,
                    cancelled=self.cancelled,
                    room=self.room,
                    stalled=self.stalled,
                    outcomes=outcomes,
                    executed=self.executed,
                    purpose=self.purpose,
                    lane=self.lane,
                    admission_ms=self.admission_ms,
                )
        except Exception:
            log.exception("artifacts: a direct live-data open failed")
            self.cancelled.set()
        finally:
            self._put(END)
            try:
                self._await_consumer()
            finally:
                release(self.admission)
                refresh_timing.finish(self.timing, status=self.status, error_type=None)
                _audit_variants(self.context, self.items, outcomes)


def _audit_variants(context: ComputeContext, items: list[DirectItem], outcomes: dict[int, str]) -> None:
    import contextlib

    from src.audit_context import without_write_tracking
    from src.audit_helpers import log_safe

    share_id = str(context.artifact.get("share_id") or "")
    surface = context.surface
    for position, query in enumerate(items):
        plan = getattr(query, "plan", None)
        if plan is None:
            continue
        with contextlib.nullcontext() if surface == AGENT_API else without_write_tracking():
            log_safe(
                user_id=context.user_id,
                action="artifact.data.filtered_run",
                resource=f"artifact:{share_id}",
                params={
                    "query": plan.query.name,
                    "filter_keys": list(plan.filter_keys),
                    "time_range": plan.used_range,
                    "param_names": list(plan.param_names),
                    "status": outcomes.get(position, "not_run"),
                    "surface": surface,
                    "mode": "direct",
                },
            )


def _require_call(context: ComputeContext, purpose: str, lane: str) -> None:
    if purpose not in PURPOSES:
        raise ValueError(f"unknown compute purpose {purpose!r}")
    if lane not in LANES:
        raise ValueError(f"unknown compute lane {lane!r}")
    if lane not in OPEN_LANES:
        raise ValueError(f"the {lane} lane does not compute yet")
    _require_context(context)


def _require_context(context: Any) -> None:
    if type(context) is not ComputeContext or context._seal is not _SEAL:
        raise TypeError("compute needs a ComputeContext built from an authenticated principal")
    if not isinstance(context.origin, (HttpOrigin, SessionOrigin, PersonOrigin)):
        raise TypeError("compute needs the origin of its caller")


def _plain_person(user: Any) -> bool:
    from app.auth.session_principal import PRINCIPAL_TYPES

    return (
        isinstance(user, dict)
        and not isinstance(user, PRINCIPAL_TYPES)
        and isinstance(user.get("id"), str)
        and bool(user.get("id"))
    )


def _access_level(context: ComputeContext) -> str | None:
    if isinstance(context.origin, HttpOrigin):
        return context.level
    from app.artifacts import reader_auth

    return reader_auth.reader_level(context.user, context.artifact)


def _served(line: Any, entry: dict[str, Any]) -> bool:
    return "error" not in entry and isinstance(line, bytes) and line.endswith(b"]}\n")


def _projected(
    line: Any,
    context: ComputeContext,
    asked_for: DirectItem,
    entry: dict[str, Any],
    trace: _Trace,
    purpose: str,
    lane: str,
) -> ComputeLine:
    try:
        effective = entry if _served(line, entry) or "error" in entry else {"error": _wire_error(line)}
        return ComputeLine(line, _meta(context, asked_for, effective, trace, purpose, lane))
    except Exception:
        log.warning("artifacts: no definition could be kept for direct query %s", asked_for.query.name, exc_info=True)
        return ComputeLine(line, _bare_meta(purpose, lane))


def _wire_error(line: Any) -> dict[str, Any]:
    if isinstance(line, bytes):
        error = json.loads(line).get("error")
        if isinstance(error, dict):
            return error
    return _direct_failed()


def _bare_meta(purpose: str, lane: str) -> ComputeMeta:
    return ComputeMeta(
        purpose=purpose,
        lane=lane,
        computed_at=datetime.now(UTC).isoformat(),
        timing={},
        definition={},
        verification={"status": "unverified", "reason": "no_definition"},
    )


def _meta(
    context: ComputeContext, asked_for: DirectItem, entry: dict[str, Any], trace: _Trace, purpose: str, lane: str
) -> ComputeMeta:
    query, plan = asked_for.query, asked_for.plan
    label = _verification(trace, entry)
    return ComputeMeta(
        purpose=purpose,
        lane=lane,
        computed_at=str(entry.get("refreshed_at") or datetime.now(UTC).isoformat()),
        timing=dict(trace.timing),
        definition={
            "artifact_id": context.artifact.get("id"),
            "version": context.rendered_version,
            "query": query.name,
            "variant": plan.run_key if plan is not None else None,
            "sql_sha256": hashlib.sha256(trace.sql.encode("utf-8")).hexdigest() if trace.sql else None,
            "certified": _certified_ref(query, trace.resolution),
        },
        verification=label,
        projection=_projection(query, entry, label),
        run_date=trace.run_date if "error" not in entry else None,
        refused=asked_for.refusal is not None,
        executed=trace.executed,
        filters=trace.filters,
    )


def _projection(query: Any, entry: dict[str, Any], label: dict[str, str | None]) -> dict[str, Any]:
    shown = entry.get("verification")
    if isinstance(shown, dict) and "error" not in entry:
        return dict(shown)
    now = datetime.now(UTC)
    return {**verified_metrics.labelled(query, str(label["status"]), label.get("reason"), now), "data_mode": "viewer"}


def _certified_ref(query: Any, resolution: Any) -> dict[str, Any] | None:
    if resolution is None:
        return None
    certification = getattr(resolution, "certification", None)
    if isinstance(certification, dict):
        return {
            "kind": "certified_query",
            "id": certification.get("id"),
            "revision": certification.get("definition_hash"),
        }
    approval = getattr(resolution, "approval", None)
    if isinstance(approval, dict):
        return {"kind": "metric", "id": getattr(query, "metric_id", None), "revision": approval.get("id")}
    return None


def _verification(trace: _Trace, entry: dict[str, Any]) -> dict[str, str | None]:
    error = entry.get("error")
    shown = trace.verification
    if isinstance(error, dict) and error.get("code") in _LAPSED_CODES:
        if shown is not None and shown["status"] == "lapsed":
            return dict(shown)
        return {"status": "lapsed", "reason": str(error.get("reason") or error["code"])}
    if error is not None:
        return {"status": "unverified", "reason": "refused"}
    if shown is not None:
        return dict(shown)
    return {"status": "unverified", "reason": "provenance_unknown"}


def _labelled(query: Any, entry: dict[str, Any], verification: dict[str, Any], trace: _Trace | None) -> dict[str, Any]:
    if trace is not None:
        trace.verification = {"status": str(verification["status"]), "reason": verification.get("reason")}
    if verified_metrics.withholds_rows(verification):
        reason = str(verification["reason"])
        message = _LAPSE_TEXT.get(reason, "this number lapsed, so no rows are shown")
        if getattr(query, "certified", None) is not None:
            return {"error": {**_direct_error(_EntryLapsed(reason, message)), "reason": reason}}
        return {"error": {**_direct_error(ArtifactError("metric_lapsed", 409, message)), "reason": reason}}
    if getattr(query, "certified", None) is None and getattr(query, "metric", None) is None:
        return entry
    return {**entry, "verification": verification}


def _transient_verification(query: Any, evidence: Any, result: Any) -> dict[str, Any]:
    now = datetime.now(UTC)
    row = {"evidence": evidence, "truncated": bool(result.truncated)}
    try:
        with certified_entries.run_scope():
            current = None
            if getattr(query, "certified", None) is None and getattr(query, "metric", None) is not None:
                current = verified_metrics.load_current(query)
            return verified_metrics.evaluate(
                query, mode="viewer", row=row, has_object=True, now=now, loaded=current, transient=True
            )
    except Exception:
        log.warning("artifacts: could not evaluate the verification of direct query %s", query.name, exc_info=True)
        return {**verified_metrics.unavailable(query, now), "data_mode": "viewer"}


def _input_dispatch(items: list[DirectItem]) -> Any:
    import contextlib

    from src.artifacts import run_dispatch

    if not any(item.plan is None and certified_entries.reads_inputs(item.query) for item in items):
        return contextlib.nullcontext()
    return run_dispatch.shared_dispatch()


def _input_verification(live: Any, query: Any, prepared: Any, result: Any, viewer: dict) -> dict[str, Any]:
    from src.artifacts import certified_input_live

    try:
        with certified_entries.run_scope():
            return certified_input_live.direct_verification(live, query, prepared, result, viewer)
    except Exception:
        log.warning("artifacts: could not evaluate the verification of direct query %s", query.name, exc_info=True)
        return {**verified_metrics.unavailable(query, datetime.now(UTC)), "data_mode": "viewer"}


_INPUT_STATUSES = {
    "forbidden": 403,
    "needs_connection": 403,
    "changed": 409,
    "lapsed": 409,
    "invalid": 422,
    "too_large": 413,
    "budget_exhausted": 429,
    "throttled": 429,
    "unavailable": 503,
    "busy": 503,
    "deadline": 504,
}


def _input_error(failure: Any) -> dict[str, Any]:
    from src.artifacts.certified_input_live import LAPSED
    from src.artifacts.fetch_live import NEEDS_CONNECTION, REFUSAL_KINDS, refusal_of

    status = _INPUT_STATUSES.get(failure.kind, 502)
    if failure.kind == LAPSED:
        return {
            "code": "certified_query_lapsed",
            "status": status,
            "message": failure.message,
            "reason": failure.reason,
        }
    return {
        "code": failure.reason,
        "status": status,
        "message": failure.message,
        **({"connection": failure.source} if failure.kind == NEEDS_CONNECTION and failure.source else {}),
        **(
            {"refusal": refusal_of(failure.kind, failure.source, failure.source_id)}
            if failure.kind in REFUSAL_KINDS
            else {}
        ),
    }


def _ms(seconds: float) -> int:
    return max(0, int(round(seconds * 1000)))


def _direct_unavailable() -> ArtifactError:
    return ArtifactError(
        "direct_unavailable", 404, "this report does not open its numbers in one request; use a refresh instead"
    )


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


__all__ = [
    "END",
    "ArtifactCompute",
    "ComputeAvailability",
    "ComputeCancelled",
    "ComputeContext",
    "ComputeLine",
    "ComputeMeta",
    "ComputeResult",
    "ComputeRun",
    "HttpOrigin",
    "PersonOrigin",
    "SessionOrigin",
    "admitted",
]
