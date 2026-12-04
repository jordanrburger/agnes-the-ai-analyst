from __future__ import annotations

import hashlib
import json
import logging
import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any
from uuid import uuid4

from src.artifacts import query_timing, row_cap
from src.artifacts.errors import ArtifactError

log = logging.getLogger(__name__)

OVER_FETCHES = "fetches"
NEEDS_CONNECTION = "needs_connection"
FORBIDDEN = "forbidden"
UNAVAILABLE = "unavailable"
BUDGET_EXHAUSTED = "budget_exhausted"
CHANGED = "changed"
BUSY = "busy"
AUTHORIZATION_KINDS = frozenset({NEEDS_CONNECTION, FORBIDDEN, UNAVAILABLE, CHANGED})
REFUSAL_KINDS = frozenset({NEEDS_CONNECTION, FORBIDDEN, UNAVAILABLE, BUDGET_EXHAUSTED})
LEASE_PREFIX = "artfetch-run"
LEASE_MARGIN_S = 30
ENTRY_MAX_TTL_S = 8 * 86400
WAIT_RECHECK_S = 1.0
SQL_TRANSIENT = frozenset(
    {"sql_timeout", "sql_resource_limit", "sql_output_too_large", "sql_isolation_unavailable", "sql_child_failed"}
)
INTERNAL_KEYS = ("fetch_binding", "run_key", "run_id", "artifact_id")
_clock = time.monotonic


def is_fetch_query(query: Any) -> bool:
    return bool(getattr(query, "over_fetches", False))


def fetch_queries(manifest: Any) -> list[Any]:
    return [q for q in manifest.queries if is_fetch_query(q)]


def today() -> date:
    return datetime.now(UTC).date()


def _digest(material: Any) -> str:
    return hashlib.sha256(
        json.dumps(material, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    ).hexdigest()


def _fetch_dicts(manifest: Any) -> list[dict[str, Any]]:
    return [f.as_dict() for f in manifest.fetches]


def _switch_on() -> bool:
    from src.artifacts import mcp_fetch_admission

    return mcp_fetch_admission.enabled()


def _row_revision(row: dict | None, keys: tuple[str, ...]) -> Any:
    if not isinstance(row, dict):
        return None
    return {key: row.get(key) for key in keys}


def _tool_row(tools_repo: Any, source: dict | None, tool_name: str) -> dict | None:
    from src.repositories.tool_registry import PASSTHROUGH

    if not isinstance(source, dict):
        return None
    from src import refresh_auth_cache

    rows = refresh_auth_cache.tools_named(tools_repo, source["id"], tool_name) or []
    return next((t for t in rows if t.get("mode") == PASSTHROUGH), rows[0] if rows else None)


def credential_identity(source: dict | None, user_id: str) -> str | None:
    if not isinstance(source, dict):
        return None
    if (source.get("auth_method") or "").lower() == "oauth":
        from src.repositories import mcp_user_oauth_tokens_repo

        row = mcp_user_oauth_tokens_repo().get(source["id"], user_id)
        if row is None:
            return None
        material: Any = ["oauth", row.get("created_at")]
    else:
        from src.repositories import per_user_secrets_repo

        stamp = per_user_secrets_repo().get_updated_at(source["id"], user_id)
        if stamp is None:
            return None
        material = ["secret", stamp]
    return _digest(material)


def call_revision(fetch: Any, sources: Any, tools: Any, user_id: str | None) -> dict[str, Any]:
    from src import refresh_auth_cache

    source = refresh_auth_cache.mcp_source_by_name(sources, fetch.source)
    tool = _tool_row(tools, source, fetch.tool)
    return {
        "name": fetch.name,
        "source": _row_revision(source, ("id", "enabled", "scope", "auth_method", "url", "updated_at")),
        "tool": _row_revision(tool, ("tool_id", "enabled", "mutating", "mode", "updated_at")),
        "credential": credential_identity(source, str(user_id)) if user_id else None,
    }


def binding(manifest: Any, user_id: str | None) -> str:
    try:
        from src.artifacts import mcp_fetch_admission
        from src.repositories import mcp_sources_repo, tool_registry_repo

        on = _switch_on()
        allowed = mcp_fetch_admission.allowed_tools()
        sources = mcp_sources_repo()
        tools = tool_registry_repo()
        parts: list[Any] = []
        for fetch in manifest.fetches:
            parts.append(
                {**call_revision(fetch, sources, tools, user_id), "allowed": fetch.tool_ref in allowed},
            )
        return _digest({"switch": on, "user": user_id, "fetches": parts})
    except Exception:
        log.warning("artifacts: could not read the binding of an artifact's fetches", exc_info=True)
        return "unknown:" + uuid4().hex


@dataclass(frozen=True)
class FetchPlan:
    run_date: date
    digest: str
    binding: str
    run_key: str

    @property
    def key_part(self) -> str:
        return _digest([self.run_date.isoformat(), self.digest, self.binding])[:32]


def plan(live: Any, artifact: dict, manifest: Any, viewer: dict | None, *, run_date: date | None = None) -> FetchPlan:
    from src.artifacts.mcp_fetch import fetch_limits, resolved_args_digest

    day = today() if run_date is None else run_date
    user_id = viewer.get("id") if isinstance(viewer, dict) else None
    digest = resolved_args_digest(_fetch_dicts(manifest), day, fetch_limits(live.limits))
    run_key = _digest([artifact["id"], user_id, manifest.hash, digest])
    return FetchPlan(run_date=day, digest=digest, binding=binding(manifest, user_id), run_key=run_key)


def current_key_part(live: Any, artifact: dict, manifest: Any, viewer: dict | None) -> str:
    from src.request_memo import memoized

    user_id = viewer.get("id") if isinstance(viewer, dict) else None
    key = ("artifact_fetch_key_part", artifact["id"], user_id, manifest.hash, today().isoformat())
    return memoized(key, lambda: plan(live, artifact, manifest, viewer).key_part)


@dataclass(frozen=True)
class Failure:
    kind: str
    reason: str
    message: str
    source: str | None = None
    source_id: str | None = None
    detail: str | None = None
    partial: bool = False

    @property
    def authorization(self) -> bool:
        return self.kind in AUTHORIZATION_KINDS


def _admission_failure(exc: ArtifactError, fetches: Any) -> Failure:
    if exc.code == "fetches_disabled":
        return Failure(UNAVAILABLE, exc.code, exc.message)
    extra = getattr(exc, "extra", None)
    findings = extra.get("findings") if isinstance(extra, dict) else None
    sources = {f.name: f.source for f in fetches}
    first = findings[0] if isinstance(findings, list) and findings and isinstance(findings[0], dict) else {}
    return Failure(FORBIDDEN, exc.code, exc.message, source=sources.get(str(first.get("name"))))


def _admitted(manifest: Any) -> list[Any] | Failure:
    from src.artifacts.mcp_fetch_admission import require_admitted

    try:
        return require_admitted(manifest.fetches)
    except ArtifactError as exc:
        return _admission_failure(exc, manifest.fetches)


def _attribution(artifact: dict, run_id: str | None = None) -> Any:
    from app.services.passthrough_call import Attribution

    return Attribution(artifact_id=str(artifact["id"]), version=artifact.get("head_version"), run_id=run_id)


def gate_failure(manifest: Any, viewer: Any, artifact: dict) -> Failure | None:
    if not _switch_on():
        return Failure(UNAVAILABLE, "fetches_disabled", "MCP tool fetches are turned off on this instance")
    from src.source_access.principal import is_view_as

    if not isinstance(viewer, dict) or not viewer.get("id") or is_view_as(viewer):
        return Failure(
            FORBIDDEN, "principal_not_supported", "these numbers are fetched with a person's own sign-in only"
        )
    admissions = _admitted(manifest)
    if isinstance(admissions, Failure):
        return admissions
    from app.services.passthrough_call import OK, check_passthrough, reader_context
    from src.artifacts.mcp_fetch_admission import first_page_arguments

    ctx = reader_context(viewer, _attribution(artifact))
    for fetch, admission in zip(manifest.fetches, admissions, strict=True):
        tool_id = (admission.tool or {}).get("tool_id")
        if not tool_id:
            return Failure(UNAVAILABLE, "tool_not_found", f"{fetch.tool_ref} is not available", source=fetch.source)
        outcome = check_passthrough(tool_id, first_page_arguments(fetch), ctx)
        if outcome.kind != OK:
            kind = outcome.kind if outcome.kind in AUTHORIZATION_KINDS else FORBIDDEN
            return Failure(kind, outcome.reason, outcome.message, source=fetch.source, source_id=outcome.source_id)
    return None


def _without_memo(fn: Callable[[], Any]) -> Any:
    from src.request_memo import without_request_memo

    with without_request_memo():
        return fn()


def fresh(fn: Callable[[], Any]) -> Any:
    from src.refresh_auth_cache import without_refresh_cache

    with without_refresh_cache():
        return _without_memo(fn)


def _json_cell(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    return str(value)


def _completeness(run: Any) -> dict[str, Any]:
    per = {
        name: {"complete": bool(r.ok and r.complete), "pages": r.pages, "rows": r.row_count, "reason": r.reason}
        for name, r in run.fetches.items()
    }
    incomplete = [p["reason"] for p in per.values() if not p["complete"]]
    return {"complete": not incomplete, "reason": incomplete[0] if incomplete else None, "fetches": per}


def _failed_completeness(failure: Failure, run: Any = None) -> dict[str, Any]:
    out = _completeness(run) if run is not None else {"fetches": {}}
    return {"complete": False, "reason": failure.kind, "fetches": out["fetches"]}


@dataclass
class Context:
    live: Any
    artifact: dict
    manifest: Any
    viewer: dict
    plan: FetchPlan
    previous: dict[str, Any]
    prior_refreshed_at: str | None
    attempt: str
    expires_at: str
    ttl_s: int = 0
    fence: int = 0
    deadline: float = 0.0
    run_id: str = field(default_factory=lambda: uuid4().hex)
    progress: Any = None
    watch: Any = None

    def meta(self) -> dict[str, Any]:
        return {
            "over": OVER_FETCHES,
            "run_date": self.plan.run_date.isoformat(),
            "fetch_binding": self.plan.binding,
            "run_key": self.plan.run_key,
            "run_id": self.run_id,
            "artifact_id": str(self.artifact["id"]),
        }

    def failed(self, failure: Failure, run: Any = None) -> dict[str, dict]:
        from src.artifacts.live_data import _viewer_carry_forward

        out: dict[str, dict] = {}
        for query in fetch_queries(self.manifest):
            prior = None if failure.authorization or failure.partial else self.previous.get(query.name)
            if isinstance(prior, dict) and prior.get("over") != OVER_FETCHES:
                prior = None
            entry = _viewer_carry_forward(prior, self.prior_refreshed_at, failure.message, self.attempt)
            carried = bool(entry.get("rows")) or entry.get("refreshed_at") is not None
            entry.update(self.meta())
            entry.update(
                tables=[],
                policies={},
                state=failure.kind,
                reason=failure.reason,
                source=failure.source,
                source_id=failure.source_id,
                stale=carried,
                completeness=(prior or {}).get("completeness") if carried else _failed_completeness(failure, run),
            )
            if carried:
                kept = prior or {}
                entry["run_date"] = kept.get("run_date")
                entry["fetch_binding"] = kept.get("fetch_binding")
            if failure.kind == NEEDS_CONNECTION and failure.source:
                entry["error_connection"] = failure.source
            if failure.partial and failure.reason == row_cap.CODE:
                entry.update(truncated=True, error_code=row_cap.CODE)
            out[query.name] = entry
        return out


def _first_failure(manifest: Any, run: Any) -> Failure | None:
    from src.artifacts.mcp_fetch import DEADLINE

    failures: list[Failure] = []
    for fetch in manifest.fetches:
        result = run.fetches.get(fetch.name)
        if result is None:
            failures.append(Failure(DEADLINE, "deadline", "the run reached its time limit"))
            continue
        if not result.ok:
            message = result.message or result.reason or result.kind
            if result.kind not in AUTHORIZATION_KINDS and fetch.name not in message:
                message = f"fetch {fetch.name}: {message}"
            failures.append(Failure(result.kind, result.reason or result.kind, message, fetch.source, result.source_id))
    return next((f for f in failures if f.authorization), failures[0] if failures else None)


def _sql(ctx: Context, run: Any) -> dict[str, dict]:
    from src.artifacts.fetch_sql import run_fetch_sql

    tables = [
        {
            "name": name,
            "columns": [{"name": c, "type": t} for c, t in result.columns],
            "rows": [list(row) for row in result.rows],
        }
        for name, result in run.fetches.items()
    ]
    queries = [{"name": q.name, "sql": q.sql, "max_rows": q.max_rows} for q in fetch_queries(ctx.manifest)]
    for query in queries:
        if query["max_rows"] is None:
            del query["max_rows"]
    return run_fetch_sql(tables, queries, deadline=ctx.deadline, limits=ctx.live.limits)


def _entries(ctx: Context, run: Any, sql_ms: dict[str, int] | None = None) -> dict[str, dict]:
    if ctx.watch is not None and not ctx.watch.proceed():
        return ctx.failed(
            Failure(BUSY, "refresh_stopped", "this refresh stopped before these numbers were computed"), run
        )
    failure = _first_failure(ctx.manifest, run)
    if failure is not None:
        return ctx.failed(failure, run)
    if _clock() >= ctx.deadline:
        return ctx.failed(Failure("deadline", "deadline", "the run reached its time limit"), run)
    try:
        results = _sql(ctx, run)
    except Exception:
        log.warning("artifacts: the SQL step over fetches of %s failed", ctx.artifact.get("id"), exc_info=True)
        results = {}
    if sql_ms is not None:
        sql_ms.update(
            {
                name: took
                for name, result in results.items()
                if isinstance(result, dict)
                and isinstance(took := result.get("duration_ms"), int)
                and not isinstance(took, bool)
                and took >= 0
            }
        )
    completeness = _completeness(run)
    out: dict[str, dict] = {}
    for query in fetch_queries(ctx.manifest):
        result = results.get(query.name) or {"error": "sql_child_failed", "message": "the SQL step failed"}
        if "error" in result:
            code = str(result["error"])
            kind = "deadline" if code == "sql_timeout" else ("sql" if code in SQL_TRANSIENT else "invalid")
            partial = code in (row_cap.CODE, row_cap.BYTES_CODE)
            message = (
                str(result.get("message") or code) if partial else f"{query.name}: {result.get('message') or code}"
            )
            failed = _single(ctx, query).failed(Failure(kind, code, message, partial=partial), run)
            out[query.name] = failed[query.name]
            continue
        entry = {
            "columns": list(result["columns"]),
            "rows": [[_json_cell(v) for v in row] for row in result["rows"]],
            "row_count": int(result["row_count"]),
            "truncated": bool(result["truncated"]),
            "error": None,
            "refreshed_at": ctx.attempt,
            "last_attempt_at": ctx.attempt,
        }
        try:
            ctx.live._assert_result_size(json.dumps(entry, allow_nan=False).encode("utf-8"))
        except ArtifactError as exc:
            failed = _single(ctx, query).failed(Failure("too_large", exc.code, exc.message), run)
            out[query.name] = failed[query.name]
            continue
        entry.update(ctx.meta())
        entry.update(
            expires_at=ctx.expires_at,
            tables=[],
            policies={},
            state=None,
            reason=None,
            stale=False,
            completeness=completeness,
        )
        out[query.name] = entry
    return out


def _single(ctx: Context, query: Any) -> Context:
    from src.artifacts.queries import Manifest

    narrowed = Manifest(queries=(query,), fetches=ctx.manifest.fetches)
    return Context(
        live=ctx.live,
        artifact=ctx.artifact,
        manifest=narrowed,
        viewer=ctx.viewer,
        plan=ctx.plan,
        previous=ctx.previous,
        prior_refreshed_at=ctx.prior_refreshed_at,
        attempt=ctx.attempt,
        expires_at=ctx.expires_at,
        ttl_s=ctx.ttl_s,
        deadline=ctx.deadline,
        run_id=ctx.run_id,
    )


def _admit_fn(manifest: Any) -> Callable[[dict[str, Any]], None]:
    from src.artifacts.mcp_fetch import AdmissionRefused

    by_name = {f.name: f for f in manifest.fetches}

    def admit(fetch: dict[str, Any]) -> None:
        declared = by_name.get(str(fetch.get("name")))
        if declared is None:
            raise AdmissionRefused(FORBIDDEN, "fetch_not_declared", "this fetch is not part of the artifact")
        result = _admitted_one(declared)
        if isinstance(result, Failure):
            raise AdmissionRefused(result.kind, result.reason, result.message)

    return admit


def _admitted_one(fetch: Any) -> list[Any] | Failure:
    from src.artifacts.mcp_fetch_admission import require_admitted

    if not _switch_on():
        return Failure(UNAVAILABLE, "fetches_disabled", "MCP tool fetches are turned off on this instance")
    try:
        return require_admitted([fetch])
    except ArtifactError as exc:
        return _admission_failure(exc, [fetch])


def _source_names(manifest: Any) -> list[tuple[str, str]]:
    names: dict[str, str] = {}
    try:
        from src.repositories import mcp_sources_repo

        sources = mcp_sources_repo()
        for fetch in manifest.fetches:
            if fetch.source not in names:
                row = sources.get_by_name(fetch.source) or {}
                names[fetch.source] = str(row.get("display_name") or fetch.source)
    except Exception:
        log.warning("artifacts: could not name the sources of a fetch run", exc_info=True)
    return [(fetch.name, names.get(fetch.source, fetch.source)) for fetch in manifest.fetches]


def _recorder(ctx: Context, lease: str | None) -> Any:
    if lease is None:
        return None
    try:
        from src.artifacts.fetch_progress import Recorder

        return Recorder(
            ctx.live.cache,
            lease,
            run_id=ctx.run_id,
            fence=ctx.fence,
            fetches=_without_memo(lambda: _source_names(ctx.manifest)),
            ttl_s=_timeout_s(ctx.live) + LEASE_MARGIN_S,
        )
    except Exception:
        log.warning("artifacts: could not start recording the progress of a fetch run", exc_info=True)
        return None


def progress_for(live: Any, artifact: dict, manifest: Any, viewer: dict) -> dict[str, Any]:
    from src.artifacts import fetch_progress

    return fetch_progress.read(live.cache, _lease_name(plan(live, artifact, manifest, viewer)))


def _execute(ctx: Context, lease: str | None = None) -> dict[str, dict]:
    from src.artifacts.mcp_fetch import call_gate, run_fetches, while_proceeding
    from src.run_async import run_async

    ctx.progress = _recorder(ctx, lease)
    recorder = ctx.progress
    started = query_timing.start()
    run = _without_memo(
        lambda: run_async(
            run_fetches(
                _fetch_dicts(ctx.manifest),
                ctx.viewer,
                run_date=ctx.plan.run_date,
                deadline=ctx.deadline,
                attribution=_attribution(ctx.artifact, ctx.run_id),
                admit=while_proceeding(_admit_fn(ctx.manifest), call_gate(ctx.watch)),
                limits=ctx.live.limits,
                clock=_clock,
                progress=recorder.update if recorder is not None else None,
                honour_retry_after=True,
            )
        )
    )
    fetch_ms = query_timing.elapsed_ms(started)
    if recorder is not None:
        recorder.computing()
    sql_ms: dict[str, int] = {}
    entries = _entries(ctx, run, sql_ms)
    return {
        name: query_timing.stamped_ms(
            entry, fetch_ms + sql_ms[name] if name in sql_ms else query_timing.elapsed_ms(started), ctx.attempt
        )
        for name, entry in entries.items()
    }


def cache_key(artifact: dict, manifest: Any, viewer: dict, key_part: str) -> str:
    generation = int(artifact.get("share_generation") or 0)
    mode = artifact.get("data_mode") or "none"
    reader = viewer.get("id") if isinstance(viewer, dict) else None
    return f"artfetch:{artifact['id']}:{reader}:g{generation}:{mode}:{manifest.hash}:{key_part}"


def cached_payload(
    live: Any, artifact: dict, manifest: Any, viewer: dict | None, key_part: str | None = None
) -> dict | None:
    if not isinstance(viewer, dict) or not viewer.get("id") or not getattr(manifest, "fetches", None):
        return None
    part = key_part or current_key_part(live, artifact, manifest, viewer)
    raw = live.cache.kv_get(cache_key(artifact, manifest, viewer, part))
    if not raw:
        return None
    try:
        payload = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), dict):
        return None
    return payload


def _lease_name(fetch_plan: FetchPlan) -> str:
    return f"{LEASE_PREFIX}:{fetch_plan.run_key}:{fetch_plan.key_part}"


def _fence_key(lease: str) -> str:
    return f"{lease}:fence"


def _fence_of(payload: dict) -> int:
    value = payload.get("fence")
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _done_channel(lease: str) -> str:
    return f"{lease}:done"


def _timeout_s(live: Any) -> int:
    return max(1, int(live.limits.get("query_timeout_s", 60)))


def _late() -> Failure:
    return Failure("deadline", "deadline", "the run reached its time limit before its results were kept")


def _completed(ctx: Context, run_id: str | None = None) -> dict[str, dict] | None:
    payload = cached_payload(ctx.live, ctx.artifact, ctx.manifest, ctx.viewer, ctx.plan.key_part) or {}
    results = payload.get("results") or {}
    if run_id is None and str(payload.get("committed_at") or "") < ctx.attempt:
        return None
    found = {q.name: results.get(q.name) for q in fetch_queries(ctx.manifest)}
    if not all(isinstance(e, dict) for e in found.values()):
        return None
    if run_id is not None and not all(e.get("run_id") == run_id for e in found.values()):
        return None
    return {name: dict(entry) for name, entry in found.items() if isinstance(entry, dict)}


class Batch:
    def __init__(
        self,
        entries: dict[str, dict],
        ctx: Context | None = None,
        *,
        store: bool = False,
        lease: str | None = None,
    ) -> None:
        self.entries = entries
        self.ctx = ctx
        self.store = store
        self.lease = lease
        self._released = threading.Event()

    def finish(self) -> dict[str, dict]:
        ctx = self.ctx
        if ctx is None:
            return self.entries
        if _clock() >= ctx.deadline:
            return self._failed(ctx, _late(), self.entries)

        def recheck() -> Failure | None:
            failure = gate_failure(ctx.manifest, ctx.viewer, ctx.artifact)
            if failure is not None:
                return failure
            if binding(ctx.manifest, ctx.viewer.get("id")) != ctx.plan.binding:
                return Failure(
                    CHANGED,
                    "binding_changed",
                    "the connection or the tool settings changed while these numbers were fetched; refresh again",
                )
            return None

        failure = fresh(recheck)
        if failure is not None:
            return self._failed(ctx, failure, self.entries)
        if _clock() >= ctx.deadline:
            return self._failed(ctx, _late(), self.entries)
        return self.entries

    @staticmethod
    def _failed(ctx: Context, failure: Failure, measured: dict[str, dict]) -> dict[str, dict]:
        return {
            name: {**entry, **query_timing.failed_attempt(measured.get(name))}
            for name, entry in ctx.failed(failure).items()
        }

    def commit(self, conn: Any, entries: dict[str, dict]) -> dict[str, dict]:
        ctx = self.ctx
        if ctx is not None and _clock() >= ctx.deadline:
            return self._failed(ctx, _late(), entries)
        if ctx is None or not self.store or self.lease is None:
            return entries
        live = ctx.live
        key = cache_key(ctx.artifact, ctx.manifest, ctx.viewer, ctx.plan.key_part)
        live.data_repo.lock_viewer_cache(conn, key)
        latest = cached_payload(live, ctx.artifact, ctx.manifest, ctx.viewer, ctx.plan.key_part) or {}
        if _fence_of(latest) > ctx.fence:
            return entries
        if str(latest.get("refreshed_at") or "") > ctx.attempt:
            return entries
        if _clock() >= ctx.deadline:
            return self._failed(ctx, _late(), entries)
        payload = {
            "refreshed_at": ctx.attempt,
            "committed_at": datetime.now(UTC).isoformat(),
            "run_id": ctx.run_id,
            "fence": ctx.fence,
            "results": entries,
        }
        live.cache.kv_set(key, json.dumps(payload, allow_nan=False), ttl_s=max(1, min(ctx.ttl_s, ENTRY_MAX_TTL_S)))
        return entries

    def release(self) -> None:
        if self.ctx is None or self.lease is None or self._released.is_set():
            return
        self._released.set()
        if self.ctx.progress is not None:
            self.ctx.progress.close()
        cache = self.ctx.live.cache
        cache.lease_release(self.lease, self.ctx.run_id)
        try:
            cache.publish(_done_channel(self.lease), self.ctx.run_id)
        except Exception:
            log.warning("artifacts: could not announce the end of a fetch run", exc_info=True)


def _busy(ctx: Context) -> Batch:
    return Batch(
        ctx.failed(Failure(BUSY, "in_flight", "these numbers were still being fetched; refresh again shortly"))
    )


def _wait_for(cache: Any, lease: str, owner: str, deadline: float) -> None:
    done = threading.Event()

    def finished(message: str) -> None:
        if message == owner:
            done.set()

    unsubscribe = None
    try:
        unsubscribe = cache.subscribe(_done_channel(lease), finished)
    except Exception:
        log.warning("artifacts: no completion channel for a fetch run; re-reading the lease", exc_info=True)
    try:
        while cache.lease_owner(lease) == owner:
            remaining = deadline - _clock()
            if remaining <= 0:
                return
            done.wait(min(WAIT_RECHECK_S, remaining))
    finally:
        if unsubscribe is not None:
            unsubscribe()


def run(
    live: Any,
    artifact: dict,
    manifest: Any,
    viewer: dict,
    fetch_plan: FetchPlan,
    *,
    previous: dict[str, Any],
    prior_refreshed_at: str | None,
    attempt: str,
    expires_at: str,
    ttl_s: int,
    watch: Any = None,
) -> Batch:
    ctx = Context(
        live=live,
        artifact=artifact,
        manifest=manifest,
        viewer=viewer,
        plan=fetch_plan,
        previous=previous,
        prior_refreshed_at=prior_refreshed_at,
        attempt=attempt,
        expires_at=expires_at,
        ttl_s=ttl_s,
        watch=watch,
    )
    if not fetch_queries(manifest):
        return Batch({})
    timeout = _timeout_s(live)
    ctx.deadline = _clock() + timeout
    failure = _without_memo(lambda: gate_failure(manifest, viewer, artifact))
    if failure is not None:
        return Batch(ctx.failed(failure))
    lease = _lease_name(fetch_plan)
    cache = live.cache
    while not cache.lease_acquire(lease, ctx.run_id, ttl_s=timeout + LEASE_MARGIN_S):
        owner = cache.lease_owner(lease)
        if owner is not None:
            _wait_for(cache, lease, owner, ctx.deadline)
            shared = _completed(ctx, owner)
            if shared is not None:
                return Batch(shared, ctx)
        if _clock() >= ctx.deadline:
            return _busy(ctx)
    batch = Batch({}, ctx, store=True, lease=lease)
    try:
        ctx.fence = int(cache.permit_add(_fence_key(lease), ttl_s=ENTRY_MAX_TTL_S + timeout + LEASE_MARGIN_S))
        done = _completed(ctx)
        if done is not None:
            batch.release()
            return Batch(done, ctx)
        batch.entries = _execute(ctx, lease)
    except BaseException:
        batch.release()
        raise
    return batch


def public(entry: dict) -> dict:
    return {k: v for k, v in entry.items() if k not in INTERNAL_KEYS}


def connect_url(source_id: str | None) -> str | None:
    if not source_id:
        return None
    from urllib.parse import quote

    from app.instance_config import get_public_url

    return f"{get_public_url()}/settings/connections?source={quote(str(source_id), safe='')}"


def reader_fields(result: dict) -> dict[str, Any]:
    if "completeness" not in result and result.get("over") != OVER_FETCHES:
        return {}
    completeness = result.get("completeness") if isinstance(result.get("completeness"), dict) else None
    attempt = result.get("attempt") if isinstance(result.get("attempt"), dict) else None
    out: dict[str, Any] = {
        **({"over": OVER_FETCHES} if result.get("over") == OVER_FETCHES else {}),
        "complete": bool(completeness and completeness.get("complete"))
        and (attempt is not None or not result.get("error")),
        "completeness": completeness,
        "stale": bool(result.get("stale")),
        "run_date": result.get("run_date"),
        **({"as_of": result["as_of"]} if result.get("as_of") else {}),
        **({"attempt": attempt} if attempt is not None else {}),
    }
    kind = result.get("state")
    if kind in REFUSAL_KINDS:
        out["refusal"] = refusal_of(kind, result.get("source"), result.get("source_id"))
    return out


def refusal_of(kind: str, source: Any, source_id: Any) -> dict[str, Any]:
    refusal: dict[str, Any] = {"kind": kind, "source": source}
    if kind == NEEDS_CONNECTION:
        refusal["source_id"] = source_id
        try:
            refusal["connect_url"] = connect_url(source_id)
        except Exception:
            refusal["connect_url"] = None
    return refusal


class ServeCheck:
    def __init__(self, live: Any, manifest: Any, viewer: dict) -> None:
        self.live = live
        self.manifest = manifest
        self.viewer = viewer
        self._gate: dict[str, Failure | None] = {}
        self._binding: str | None = None

    def _gate_for(self, artifact_id: str) -> Failure | None:
        if artifact_id not in self._gate:
            self._gate[artifact_id] = gate_failure(self.manifest, self.viewer, {"id": artifact_id})
        return self._gate[artifact_id]

    def _current_binding(self) -> str:
        if self._binding is None:
            self._binding = binding(self.manifest, self.viewer.get("id") if isinstance(self.viewer, dict) else None)
        return self._binding

    def refusal(self, result: dict) -> Failure | None:
        try:
            if result.get("over") != OVER_FETCHES:
                return Failure(CHANGED, "not_a_fetch_result", "these numbers were not computed from fetches")
            expires = result.get("expires_at")
            stamp = datetime.fromisoformat(expires) if isinstance(expires, str) and expires else None
            if stamp is not None and stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=UTC)
            if stamp is None or stamp <= datetime.now(UTC):
                return Failure(CHANGED, "expired", "these numbers expired before a refresh could replace them")
            failure = self._gate_for(str(result.get("artifact_id") or ""))
            if failure is not None:
                return failure
            if result.get("fetch_binding") != self._current_binding():
                return Failure(
                    CHANGED,
                    "binding_changed",
                    "the connection or the tool settings changed; refresh to see the numbers",
                )
        except Exception:
            log.warning("artifacts: could not re-check a fetch result", exc_info=True)
            return Failure(FORBIDDEN, "unverifiable", "your access to these numbers could not be verified")
        return None

    def withheld(self, result: dict, failure: Failure) -> dict:
        return withheld_entry(failure, result.get("last_attempt_at"), result.get("run_date"))


def withheld_entry(failure: Failure, last_attempt_at: str | None = None, run_date: str | None = None) -> dict:
    from src.artifacts.live_data import _viewer_carry_forward

    entry = _viewer_carry_forward(None, None, failure.message, last_attempt_at)
    entry.update(
        over=OVER_FETCHES,
        state=failure.kind,
        reason=failure.reason,
        source=failure.source,
        source_id=failure.source_id,
        stale=False,
        run_date=run_date,
        completeness={"complete": False, "reason": failure.kind, "fetches": {}},
    )
    if failure.kind == NEEDS_CONNECTION and failure.source:
        entry["error_connection"] = failure.source
    return entry


def refused_entry(manifest: Any, viewer: Any, artifact: dict) -> dict | None:
    try:
        failure = gate_failure(manifest, viewer, artifact)
    except Exception:
        log.warning("artifacts: could not check access to an artifact's fetches", exc_info=True)
        failure = Failure(FORBIDDEN, "unverifiable", "your access to these numbers could not be verified")
    return None if failure is None else withheld_entry(failure)


def manifest_fetches(manifest: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for fetch in manifest.fetches:
        entry: dict[str, Any] = {
            "name": fetch.name,
            "source": fetch.source,
            "tool": fetch.tool,
            "rows_path": fetch.rows_path,
            "columns": [dict(c) for c in fetch.columns],
            "max_pages": fetch.max_pages,
        }
        if fetch.paging is not None:
            entry["paging"] = dict(fetch.paging)
        if fetch.missing_rows_are_empty:
            entry["missing_rows_are_empty"] = True
        if fetch.key_column is not None:
            entry["key_column"] = fetch.key_column
        out.append(entry)
    return out
