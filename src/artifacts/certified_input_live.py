from __future__ import annotations

import contextvars
import functools
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from collections.abc import Callable
from typing import Any, NamedTuple
from uuid import uuid4

from src.artifacts import (
    certified_entries,
    entry_timings,
    error_text,
    fetch_live,
    provenance,
    query_timing,
    reader_params,
    result_records,
    row_cap,
    run_dispatch,
)
from src.artifacts.errors import ArtifactError
from src.artifacts.ledger_access import attributed_to
from src.artifacts.fetch_live import (
    BUDGET_EXHAUSTED,
    BUSY,
    CHANGED,
    FORBIDDEN,
    NEEDS_CONNECTION,
    UNAVAILABLE,
    Failure,
)
from src.refresh_auth_cache import refresh_scope
from src.semantic import certified_query_inputs as query_inputs
from src.semantic.certified_query import CertifiedQueryError
from src.source_access import bq_references

log = logging.getLogger(__name__)

KEY_PREFIX = "artcert"
LEASE_PREFIX = "artcert-run"
ROWS_OF = "rows_of_run"
ROWS_PER_LINE = 64
ROWS_TTL_MARGIN_S = 60
RESULT_FORMAT = 2
LAPSED = "lapsed"
INCOMPLETE = "incomplete"
INTERNAL_KEYS = (
    "input_binding",
    "access_binding",
    "enforcement_mode",
    "run_id",
    "committed_at",
    "carry",
    *result_records.INTERNAL_FIELDS,
)
UPSTREAM_ERROR = "upstream_error"
CARRIED_KINDS = frozenset({"deadline", "throttled", BUDGET_EXHAUSTED, INCOMPLETE, BUSY})
CARRIED_UPSTREAM = frozenset({"upstream_failed", "internal_error"})
_KINDS = {
    query_inputs.INPUT_NEEDS_CONNECTION: NEEDS_CONNECTION,
    query_inputs.INPUT_FORBIDDEN: FORBIDDEN,
    query_inputs.INPUT_UNAVAILABLE: UNAVAILABLE,
    query_inputs.KIND_CODES["budget_exhausted"]: BUDGET_EXHAUSTED,
    query_inputs.INPUT_TRUNCATED: INCOMPLETE,
    **{query_inputs.KIND_CODES[kind]: kind for kind in ("throttled", "deadline", "too_large")},
}


def input_queries(manifest: Any, *, only: str | None = None) -> list[Any]:
    queries = [q for q in getattr(manifest, "queries", ()) if only is None or q.name == only]
    return [q for q in queries if certified_entries.reads_inputs(q)]


def names(manifest: Any, *, only: str | None = None) -> set[str]:
    return {q.name for q in input_queries(manifest, only=only)}


def person_id(viewer: Any) -> str | None:
    return str(viewer["id"]) if isinstance(viewer, dict) and viewer.get("id") else None


@dataclass(frozen=True)
class Bound:
    access: str
    dated: str


def access_binding(state: certified_entries.Current, user_id: str | None) -> str:
    from src.repositories import mcp_sources_repo, tool_registry_repo

    try:
        sources, tools = mcp_sources_repo(), tool_registry_repo()
        specs = query_inputs.normalize_inputs((state.definition or {}).get("inputs"))
        return fetch_live._digest(
            {
                "switch": query_inputs.enabled(),
                "user": user_id,
                "lapse": state.lapse,
                "certification": (state.certification or {}).get("id"),
                "definition": (state.definition or {}).get("definition_hash"),
                "params": state.values,
                "inputs": [fetch_live.call_revision(spec, sources, tools, user_id) for spec in specs],
            }
        )
    except Exception:
        log.warning("artifacts: could not read the binding of a certified query's inputs", exc_info=True)
        return "unknown:" + uuid4().hex


def _dated(access: str, day: str) -> str:
    return fetch_live._digest([RESULT_FORMAT, access, day])


def binding(state: certified_entries.Current, user_id: str | None) -> Bound:
    access = access_binding(state, user_id)
    return Bound(access, _dated(access, fetch_live.today().isoformat()))


def _current_binding(query: Any, user_id: str | None) -> Bound:
    key = ("certified_input_binding", *certified_entries.entry_key(query), user_id)
    return certified_entries.scoped(key, lambda: binding(certified_entries.current(query), user_id))


def _bound_now(live: Any, query: Any, entry: dict, user_id: str | None) -> bool:
    if entry.get("input_binding") == _current_binding(query, user_id).dated:
        return True
    return live.keeps_last_good() and _recorded(query, entry, user_id)


def _recorded(query: Any, entry: dict, user_id: str | None) -> bool:
    day, access, evidence = entry.get("run_date"), entry.get("access_binding"), entry.get("evidence")
    if not isinstance(day, str) or not access or day >= fetch_live.today().isoformat():
        return False
    if entry.get("input_binding") != _dated(str(access), day) or not isinstance(evidence, dict):
        return False
    state = certified_entries.current(query)
    if not certified_entries.only_dates_moved(evidence, state):
        return False
    values = evidence.get("params_echo")
    key = (
        "certified_input_recorded",
        *certified_entries.entry_key(query),
        user_id,
        json.dumps(values, sort_keys=True, default=str),
    )
    return certified_entries.scoped(key, lambda: access_binding(replace(state, values=values), user_id)) == access


def carries(failure: Failure) -> bool:
    return failure.kind in CARRIED_KINDS or (failure.kind == "failed" and failure.detail in CARRIED_UPSTREAM)


def failure_of(exc: CertifiedQueryError, state: certified_entries.Current) -> Failure:
    kind = _KINDS.get(exc.code)
    if kind is None:
        kind = "failed" if "fetch_kind" in exc.extra else FORBIDDEN
    wanted = exc.extra.get("input")
    spec = next((i for i in (state.definition or {}).get("inputs") or [] if i.get("name") == wanted), None)
    source = str(spec["source"]) if spec is not None else None
    detail = exc.extra.get("fetch_reason") if exc.extra.get("fetch_kind") == UPSTREAM_ERROR else None
    return Failure(kind, exc.code, exc.message, source=source, source_id=_source_id(source), detail=detail)


def _source_id(source: str | None) -> str | None:
    if source is None:
        return None
    from src import refresh_auth_cache
    from src.repositories import mcp_sources_repo

    row = refresh_auth_cache.mcp_source_by_name(mcp_sources_repo(), source)
    return str(row["id"]) if row else None


def gate_failure(state: certified_entries.Current, viewer: Any) -> Failure | None:
    from src.source_access.principal import is_view_as

    if not query_inputs.enabled():
        return Failure(UNAVAILABLE, certified_entries.FEATURE_DISABLED, certified_entries.INPUTS_OFF_TEXT)
    if person_id(viewer) is None or is_view_as(viewer):
        return Failure(
            FORBIDDEN, "principal_not_supported", "these numbers are fetched with a person's own sign-in only"
        )
    assert state.definition is not None and state.values is not None
    try:
        query_inputs.admit_run(state.definition, state.specs, state.values, viewer)
    except CertifiedQueryError as exc:
        return failure_of(exc, state)
    return None


def scoped_gate(query: Any, state: certified_entries.Current, viewer: Any) -> Failure | None:
    certification = (state.certification or {}).get("id")
    key = ("certified_gate", *certified_entries.entry_key(query), certification, person_id(viewer))
    return certified_entries.scoped(key, lambda: _gate(state, viewer))


def _unverifiable() -> Failure:
    return Failure(FORBIDDEN, "unverifiable", "your access to these numbers could not be verified")


def _gate(state: certified_entries.Current, viewer: Any) -> Failure | None:
    try:
        return gate_failure(state, viewer)
    except Exception:
        log.warning("artifacts: could not check access to the inputs of a certified query", exc_info=True)
        return _unverifiable()


def _lapse_failure(held: certified_entries.Hold) -> Failure:
    kind = UNAVAILABLE if held.reason == certified_entries.FEATURE_DISABLED else LAPSED
    return Failure(kind, held.reason, held.message)


def _failed(failure: Failure, attempt: str | None, run_date: str | None = None) -> dict[str, Any]:
    from src.artifacts.live_data import _viewer_carry_forward

    entry = _viewer_carry_forward(None, None, failure.message, attempt)
    entry.update(
        state=failure.kind,
        reason=failure.reason,
        source=failure.source,
        source_id=failure.source_id,
        stale=False,
        run_date=run_date,
        tables=[],
        policies={},
        completeness={"complete": False, "reason": failure.kind, "fetches": {}},
    )
    if failure.kind == NEEDS_CONNECTION and failure.source:
        entry["error_connection"] = failure.source
    if failure.reason == row_cap.CODE:
        entry.update(truncated=True, error_code=row_cap.CODE)
    return entry


def refused(entry: dict) -> bool:
    return bool(entry.get("error")) and not (entry.get("attempt") and entry.get("refreshed_at"))


def public(entry: dict) -> dict:
    shown = {k: v for k, v in entry.items() if k not in INTERNAL_KEYS}
    return shown if "rows" in entry else {**shown, ROWS_OF: entry.get("run_id")}


_encode_rows = json.JSONEncoder(allow_nan=False).encode


def _rows_lines(rows: list[list[Any]]) -> list[str]:
    return [_encode_rows(rows[at : at + ROWS_PER_LINE]) for at in range(0, len(rows), ROWS_PER_LINE)]


def _rows_key(key: str, run_id: str) -> str:
    return f"{key}:rows:{run_id}"


@attributed_to("certified_input")
def with_rows(live: Any, artifact: dict, viewer: Any, name: str, entry: dict) -> dict | None:
    base = _key(artifact, live.manifest(artifact), viewer, name)
    raw = live.cache.kv_get(_rows_key(base, str(entry[ROWS_OF])))
    if raw is None:
        if (_load(live, base) or {}).get("run_id") == entry[ROWS_OF]:
            live.cache.kv_delete(base)
        return None
    rows: list[Any] = []
    for line in raw.split("\n") if raw else ():
        rows.extend(json.loads(line))
    return {**{k: v for k, v in entry.items() if k != ROWS_OF}, "rows": rows}


def prefetch_schema_checks(queries: list[Any]) -> None:
    from src.artifacts.mcp_fetch_admission import prefetch_verdicts

    checks = []
    for query in queries:
        try:
            state = certified_entries.current(query)
            if state.lapse is not None or state.definition is None or state.values is None:
                continue
            checks.extend(query_inputs.schema_checks(state.definition, state.specs, state.values))
        except Exception:  # noqa: BLE001
            log.warning("artifacts: could not list the schema checks of certified query %s", query.name, exc_info=True)
    if len(checks) > 1:
        prefetch_verdicts(checks)


def refused_entry(query: Any, viewer: Any) -> dict | None:
    held = certified_entries.hold(query, None, mode="viewer")
    failure = _lapse_failure(held) if held is not None else scoped_gate(query, certified_entries.current(query), viewer)
    return _failed(failure, None) if failure is not None else None


def _key(artifact: dict, manifest: Any, viewer: dict, name: str) -> str:
    generation = int(artifact.get("share_generation") or 0)
    mode = artifact.get("data_mode") or "none"
    return f"{KEY_PREFIX}:{artifact['id']}:{person_id(viewer)}:g{generation}:{mode}:{manifest.hash}:{name}"


@attributed_to("certified_input")
def _load(live: Any, key: str) -> dict | None:
    raw = live.cache.kv_get(key)
    try:
        entry = json.loads(raw) if raw else None
    except ValueError:
        return None
    return entry if isinstance(entry, dict) else None


def _cached_one(live: Any, artifact: dict, manifest: Any, viewer: dict, query: Any) -> dict | None:
    entry = _load(live, _key(artifact, manifest, viewer, query.name))
    if entry is None or live.outlived(artifact, entry) or not _bound_now(live, query, entry, person_id(viewer)):
        return None
    wrapped = {"enforcement_mode": entry.get("enforcement_mode"), "results": {query.name: entry}}
    return entry if live._valid_viewer_catalog(artifact, wrapped) is not None else None


def cached(live: Any, artifact: dict, manifest: Any, viewer: Any, *, only: str | None = None) -> dict[str, dict]:
    if person_id(viewer) is None:
        return {}
    found = {q.name: _cached_one(live, artifact, manifest, viewer, q) for q in input_queries(manifest, only=only)}
    return {name: entry for name, entry in found.items() if entry is not None}


def served(live: Any, artifact: dict, query: Any, viewer: dict, entry: dict) -> dict:
    if not entry.get("rows") and entry.get("refreshed_at") is None:
        return public(entry)
    try:
        failure = _serve_failure(live, artifact, query, viewer, entry)
    except Exception:
        log.warning("artifacts: could not re-check a certified query result with inputs", exc_info=True)
        failure = _unverifiable()
    if failure is None:
        as_of = (entry.get("evidence") or {}).get("data_as_of") if entry.get("refreshed_at") else None
        return {**public(entry), **({"as_of": as_of} if as_of else {})}
    return _failed(failure, entry.get("last_attempt_at"), entry.get("run_date"))


def _serve_failure(live: Any, artifact: dict, query: Any, viewer: dict, entry: dict) -> Failure | None:
    held = live._certified_hold(artifact, query, entry, "viewer", as_recorded=live.keeps_last_good())
    if held is not None:
        return _lapse_failure(held)
    if not _bound_now(live, query, entry, person_id(viewer)):
        return Failure(
            CHANGED, "binding_changed", "the connection or the tool settings changed; refresh to see the numbers"
        )
    failure = scoped_gate(query, certified_entries.current(query), viewer)
    if failure is not None:
        return failure
    denied = live._denial(query, viewer, entry)
    return Failure(CHANGED, "access_changed", denied) if denied is not None else None


def _stamp(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value) if isinstance(value, str) and value else None
    except ValueError:
        return None
    if parsed is None:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def due_at(live: Any, artifact: dict, stored: dict | None, shown: dict | None, now: datetime) -> datetime:
    attempt = _stamp((stored or {}).get("last_attempt_at"))
    if stored is None or attempt is None:
        return now
    if stored.get("error"):
        floor = int(live.limits.get("min_refresh_interval_s", 60) or 60)
        return attempt + timedelta(seconds=floor)
    if shown is None or shown.get("error") or stored.get("run_date") != fetch_live.today().isoformat():
        return now
    return attempt + timedelta(seconds=live._interval(artifact))


def next_due(
    live: Any, artifact: dict, manifest: Any, stored: dict[str, Any], shown: dict[str, Any]
) -> datetime | None:
    now = datetime.now(UTC)
    due = [due_at(live, artifact, stored.get(name), shown.get(name), now) for name in names(manifest)]
    return min(due) if due else None


@dataclass(frozen=True)
class Run:
    live: Any
    artifact: dict
    manifest: Any
    viewer: dict
    http_request: Any
    attempt: str
    expires_at: str
    ttl_s: int
    enforcement_mode: str
    run_id: str = ""
    watch: Any = None

    def entry(self, values: dict[str, Any], bound: Bound) -> dict[str, Any]:
        return {
            **values,
            "input_binding": bound.dated,
            "access_binding": bound.access,
            "enforcement_mode": self.enforcement_mode,
            "run_id": self.run_id,
            "committed_at": datetime.now(UTC).isoformat(),
        }

    def failed(self, failure: Failure, bound: Bound, evidence: dict | None = None) -> dict[str, Any]:
        values = {**_failed(failure, self.attempt, fetch_live.today().isoformat()), "evidence": evidence}
        return self.entry({**values, "carry": carries(failure)}, bound)

    def lapsed(self, query: Any, held: certified_entries.Hold, bound: Bound) -> dict[str, Any]:
        return self.failed(_lapse_failure(held), bound, certified_entries.lapsed_evidence(query, held.reason))


def refresh(run: Run) -> dict[str, dict]:
    live, artifact, manifest, viewer = run.live, run.artifact, run.manifest, run.viewer
    queries = input_queries(manifest)
    if not queries:
        return {}
    have = cached(live, artifact, manifest, viewer)
    now = datetime.now(UTC)
    shown = {q.name: served(live, artifact, q, viewer, have[q.name]) for q in queries if q.name in have}
    due = [q for q in queries if due_at(live, artifact, have.get(q.name), shown.get(q.name), now) <= now]
    workers = min(len(due), live.viewer_query_workers())
    with refresh_scope(viewer), run_dispatch.shared_dispatch():
        plans = [_plan(artifact["id"], query) for query in due]
        if workers <= 1:
            ran = [_refresh_one(run, query, plan.timing) for query, plan in zip(due, plans, strict=True)]
        else:
            order = _order(plans, workers if run.watch is not None else len(plans))
            started = [(due[index], plans[index].timing) for index in order]
            contexts = [contextvars.copy_context() for _ in due]
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="artifact-certified-input") as pool:
                done = list(pool.map(lambda ctx, item: ctx.run(_refresh_one, run, *item), contexts, started))
            ran = [entry for _, entry in sorted(zip(order, done, strict=True), key=lambda pair: pair[0])]
    return {**have, **{query.name: entry for query, entry in zip(due, ran, strict=True)}}


class Plan(NamedTuple):
    walks: frozenset[str] = frozenset()
    only_walks: bool = False
    timing: str | None = None
    hint_s: float = 0.0


def _pages(fetch: dict[str, Any], limits: Any) -> int:
    from src.artifacts.mcp_fetch import effective_max_pages

    pages = effective_max_pages(fetch, limits)
    return pages if isinstance(pages, int) and not isinstance(pages, bool) else 1


def _plan(artifact_id: Any, query: Any) -> Plan:
    from src.artifacts.mcp_fetch import fetch_limits

    try:
        state = certified_entries.current(query)
        if state.lapse is not None or not state.has_inputs or state.definition is None:
            return Plan()
        values = state.values or {}
        fetches = query_inputs.bound_inputs(state.definition, values)
        walks, only_walks = query_inputs.walk_keys(state.definition, values)
        limits = fetch_limits()
        authored = {
            name: {"relative": value}
            for name, value in (state.stored or {}).items()
            if reader_params.is_relative(value)
        }
        keyed = query_inputs.bound_inputs(state.definition, {**values, **authored})
        timing = entry_timings.key(artifact_id, query.name, state.definition, state.certification, keyed)
        hint = entry_timings.hint_s(max((_pages(fetch, limits) for fetch in fetches), default=1))
        return Plan(walks, only_walks, timing, hint)
    except Exception:
        return Plan()


def _order(plans: list[Plan], workers: int) -> list[int]:
    expected = [entry_timings.estimate(plan.timing) or plan.hint_s for plan in plans]
    ranked = sorted(range(len(plans)), key=lambda index: -expected[index])
    claimed: set[str] = set()
    replays: dict[int, bool] = {}
    for index in ranked:
        plan = plans[index]
        replays[index] = plan.only_walks and bool(plan.walks) and plan.walks <= claimed
        claimed |= plan.walks
    leaders = [index for index in ranked if not replays[index]]
    long_run = max(1, workers - 1)
    mixed: list[int] = []
    low, high = 0, len(leaders) - 1
    while low <= high:
        for _ in range(long_run):
            if low > high:
                break
            mixed.append(leaders[low])
            low += 1
        if low <= high:
            mixed.append(leaders[high])
            high -= 1
    return mixed + [index for index in ranked if replays[index]]


STOPPED = "refresh_stopped"


def _refresh_one(run: Run, query: Any, timing: str | None = None) -> dict:
    entry = _refresh_entry(run, query, timing)
    if run.watch is not None:
        run.watch.committed(query.name)
    return entry


def _stopped(run: Run) -> dict:
    return run.failed(
        Failure(BUSY, STOPPED, "this refresh stopped before these numbers were fetched; refresh again"),
        Bound("", ""),
    )


def _refresh_entry(run: Run, query: Any, timing: str | None = None) -> dict:
    live = run.live
    key = _key(run.artifact, run.manifest, run.viewer, query.name)
    lease = f"{LEASE_PREFIX}:{fetch_live._digest(key)[:32]}"
    run = replace(run, run_id=uuid4().hex)
    timeout = fetch_live._timeout_s(live)
    deadline = fetch_live._clock() + 3 * timeout
    while not live.cache.lease_acquire(lease, run.run_id, ttl_s=4 * timeout + fetch_live.LEASE_MARGIN_S):
        owner = live.cache.lease_owner(lease)
        if owner is not None:
            fetch_live._wait_for(live.cache, lease, owner, deadline)
            other = _cached_one(live, run.artifact, run.manifest, run.viewer, query)
            if other is not None and other.get("run_id") == owner:
                return other
        if fetch_live._clock() >= deadline:
            failed = run.failed(
                Failure(BUSY, "in_flight", "these numbers were still being fetched; refresh again shortly"),
                Bound("", ""),
            )
            prior = _cached_one(live, run.artifact, run.manifest, run.viewer, query)
            kept = live.keeps_last_good() and _retainable(prior, live, run.artifact)
            return _carried(prior, failed) if kept else _without_carry(failed)
    try:
        done = _cached_one(live, run.artifact, run.manifest, run.viewer, query)
        if done is not None and str(done.get("committed_at") or "") >= run.attempt:
            return done
        if run.watch is not None and not run.watch.proceed():
            return _stopped(run)
        started = query_timing.start()
        entry, lines, seconds = _execute(run, query)
        entry = query_timing.stamped(entry, started, run.attempt)
        if entry.get("reason") == STOPPED:
            return entry
        if lines is None and run.watch is not None and not run.watch.proceed():
            return entry
        if run.watch is not None and not run.watch.holds():
            refused = run.failed(
                Failure(CHANGED, "access_changed", "your access changed while these numbers were fetched"),
                Bound("", ""),
            )
            return {**refused, **query_timing.failed_attempt(entry)}
        committed = _commit(run, query, key, entry, lines)
        if (
            timing is not None
            and seconds is not None
            and committed.get("run_id") == run.run_id
            and committed.get("error") is None
        ):
            entry_timings.record(timing, seconds)
        return committed
    finally:
        live.cache.lease_release(lease, run.run_id)
        try:
            live.cache.publish(fetch_live._done_channel(lease), run.run_id)
        except Exception:
            log.warning("artifacts: could not announce the end of a certified input run", exc_info=True)


def _retainable(entry: dict | None, live: Any, artifact: dict) -> bool:
    if not entry or not entry.get("refreshed_at") or not entry.get("run_id") or live.outlived(artifact, entry):
        return False
    evidence = entry.get("evidence")
    if not isinstance(evidence, dict) or evidence.get("failed") or evidence.get("lapsed"):
        return False
    expires = _stamp(entry.get("expires_at"))
    return expires is not None and expires > datetime.now(UTC)


def _without_carry(entry: dict) -> dict:
    return {k: v for k, v in entry.items() if k != "carry"}


def _carried(prior: dict | None, failed: dict) -> dict:
    assert prior is not None
    attempt = {"at": failed.get("last_attempt_at"), "state": failed.get("state"), "reason": failed.get("reason")}
    return {
        **_without_carry(prior),
        "error": failed.get("error"),
        "last_attempt_at": failed.get("last_attempt_at"),
        "last_attempt_duration_ms": query_timing.of(failed)["last_attempt_duration_ms"],
        "last_attempt_status": query_timing.FAILED,
        "state": failed.get("state"),
        "reason": failed.get("reason"),
        "source": failed.get("source"),
        "source_id": failed.get("source_id"),
        "stale": True,
        "attempt": attempt,
        "committed_at": datetime.now(UTC).isoformat(),
    }


def _remaining_s(entry: dict) -> int:
    expires = _stamp(entry.get("expires_at"))
    assert expires is not None
    return max(1, int((expires - datetime.now(UTC)).total_seconds()))


@attributed_to("certified_input")
def _commit(run: Run, query: Any, key: str, entry: dict, lines: list[str] | None) -> dict:
    live = run.live
    ledger_key = live._viewer_ledger_key(run.artifact, run.viewer)
    catalog_key = live._viewer_cache_key(run.artifact, run.viewer)
    ttl_s = max(1, run.ttl_s)
    carry = bool(entry.get("carry")) and live.keeps_last_good()
    entry = _without_carry(entry)
    identity = _identity(run.artifact)
    reachable = frozenset(_key(run.artifact, run.manifest, run.viewer, q.name) for q in input_queries(run.manifest))
    with live.data_repo.engine.begin() as conn:
        live.data_repo.lock_viewer_cache(conn, key)
        reserve = functools.partial(
            live.reserve_inline_result,
            reachable=reachable,
            release=functools.partial(_release, live),
            current=functools.partial(_still_current, live, run.artifact["id"], identity),
        )
        newer = _load(live, key)
        if newer is not None and str(newer.get("last_attempt_at") or "") > run.attempt:
            return newer
        if lines is not None:
            state = certified_entries.locked_current(conn, [query])[query.name]
            if not certified_entries.matches(entry["evidence"], state):
                reason = state.lapse or certified_entries.CERTIFICATION_SUPERSEDED
                held = certified_entries.Hold(reason, state.message or certified_entries.LAPSE_TEXT[reason])
                bound = Bound(entry["access_binding"], entry["input_binding"])
                lapsed = {**run.lapsed(query, held, bound), **query_timing.failed_attempt(entry)}
                entry, lines, carry = _without_carry(lapsed), None, False
        if lines is not None:
            refused = reserve(conn, ledger_key, catalog_key, key, _stored_bytes(entry, lines), ttl_s)
            if refused is not None:
                kept = Bound(entry["access_binding"], entry["input_binding"])
                evidence = {k: entry["evidence"][k] for k in ("kind", "certification_id", "definition_hash")}
                failure = Failure("too_large", refused.code, refused.message)
                failed = {
                    **run.failed(failure, kept, {**evidence, "failed": True}),
                    **query_timing.failed_attempt(entry),
                }
                entry = _without_carry(failed)
                lines, carry = None, live.keeps_last_good()
        if lines is None:
            if (
                carry
                and _retainable(newer, live, run.artifact)
                and _bound_now(live, query, newer or {}, person_id(run.viewer))
            ):
                assert newer is not None
                kept_entry = _carried(newer, entry)
                live.cache.kv_set(key, _meta_json(kept_entry), ttl_s=_remaining_s(newer))
                return kept_entry
            reserve(conn, ledger_key, catalog_key, key, 0, ttl_s)
            live.cache.kv_set(key, json.dumps(entry, allow_nan=False), ttl_s=ttl_s)
        else:
            rows_key = _rows_key(key, entry["run_id"])
            live.cache.kv_set(rows_key, "\n".join(lines), ttl_s=ttl_s + ROWS_TTL_MARGIN_S)
            live.cache.kv_set(key, _meta_json(entry), ttl_s=ttl_s)
        if newer is not None and newer.get("run_id") and newer.get("run_id") != entry.get("run_id"):
            live.cache.kv_delete(_rows_key(key, newer["run_id"]))
    return entry


def _still_current(live: Any, artifact_id: str, identity: tuple[int, str, Any], conn: Any) -> bool:
    found = live.repo.get_in(conn, artifact_id)
    return found is not None and _identity(found) == identity


def _identity(artifact: dict) -> tuple[int, str, Any]:
    return (
        int(artifact.get("share_generation") or 0),
        str(artifact.get("data_mode") or "none"),
        artifact.get("head_version"),
    )


@attributed_to("certified_input")
def _release(live: Any, key: str) -> None:
    gone = _load(live, key)
    if gone is not None and gone.get("run_id"):
        live.cache.kv_delete(_rows_key(key, str(gone["run_id"])))
    live.cache.kv_delete(key)


def _meta_json(entry: dict) -> str:
    return json.dumps({k: v for k, v in entry.items() if k != "rows"}, allow_nan=False)


def _stored_bytes(entry: dict, lines: list[str]) -> int:
    return len(_meta_json(entry)) + sum(map(len, lines))


def _execute(run: Run, query: Any) -> tuple[dict, list[str] | None, float | None]:
    state = certified_entries.current(query)
    user_id = person_id(run.viewer)
    bound = binding(state, user_id)
    if state.lapse is not None:
        return run.lapsed(query, certified_entries.Hold(state.lapse, str(state.message)), bound), None, None
    resolution = certified_entries.resolution_of(state)
    if not state.has_inputs:
        superseded = certified_entries.CERTIFICATION_SUPERSEDED
        held = certified_entries.Hold(superseded, certified_entries.LAPSE_TEXT[superseded])
        return run.lapsed(query, held, bound), None, None
    attempted = certified_entries.attempt_evidence(resolution)
    outcome = _gate(state, run.viewer) or _compute(run, query, state, resolution)
    if isinstance(outcome, Failure):
        return run.failed(outcome, bound, attempted), None, None
    values, lines, seconds = outcome
    newer = certified_entries.moved(query, state.certification)
    if newer is not None:
        return run.lapsed(query, newer, bound), None, None
    failure = fetch_live.fresh(lambda: _gate(state, run.viewer))
    if failure is None and fetch_live.fresh(lambda: binding(state, user_id)) != bound:
        failure = Failure(
            CHANGED,
            "binding_changed",
            "the connection or the tool settings changed while these numbers were fetched; refresh again",
        )
    if failure is not None:
        return run.failed(failure, bound, attempted), None, None
    return run.entry(values, bound), lines, seconds


def _tables(live: Any, artifact: dict, query: Any, state: certified_entries.Current, viewer: Any) -> dict | Failure:
    from src.table_registry_read_scope import ensure_table_registry_read_scope

    sql = str(state.sql)
    try:
        live._assert_executable_sql(sql)
        with ensure_table_registry_read_scope():
            dependencies = live._dependencies(sql, viewer, state.input_names)
            live._assert_remote_allowed(artifact, sql, dependencies["tables"], state.input_names)
    except ArtifactError as exc:
        return Failure("invalid", exc.code, exc.message)
    except Exception:
        log.warning("artifacts: could not resolve the tables of certified query %s", query.name, exc_info=True)
        return Failure(
            "invalid",
            "tables_unresolved",
            "the tables this query reads could not be verified, so its rows are not kept",
        )
    return dependencies


def _fetched(query: Any, state: certified_entries.Current, viewer: Any, proceed: Any) -> Any:
    assert state.definition is not None and state.values is not None
    try:
        fetched = query_inputs.fetch(
            state.definition,
            state.specs,
            state.values,
            viewer,
            query_inputs.RUN_ARTIFACT,
            proceed,
        )
    except CertifiedQueryError as exc:
        return failure_of(exc, state)
    except Exception:
        log.warning("artifacts: the inputs of certified query %s could not be fetched", query.name, exc_info=True)
        return Failure("failed", query_inputs.INPUT_FAILED, "the inputs of this query could not be fetched")
    if not query_inputs.enabled():
        return Failure(UNAVAILABLE, certified_entries.FEATURE_DISABLED, certified_entries.INPUTS_OFF_TEXT)
    return fetched


def _evidence(
    live: Any,
    resolution: certified_entries.Resolution,
    fetched: Any,
    before: Any,
    dependencies: dict,
    viewer: Any,
    scope: dict,
) -> dict:
    evidence = result_records.run_evidence(
        replace(resolution, inputs_fetched_at=fetched.fetched_at),
        provenance.pinned_through_run(before, live._read_versions(dependencies)),
        datetime.now(UTC),
        person_id(viewer),
        scope,
    )
    missing = {name: meta["missing_columns"] for name, meta in fetched.detail.items() if meta.get("missing_columns")}
    if missing:
        evidence["missing_columns"] = missing
    return evidence


@dataclass(frozen=True)
class Direct:
    state: certified_entries.Current
    resolution: certified_entries.Resolution
    bound: Bound
    sql: str
    dependencies: dict
    before: Any
    fetched: Any


def direct_eligible(live: Any, artifact: dict, manifest: Any) -> bool:
    if getattr(manifest, "fetches", None):
        return False
    return not (certified_entries.manifest_reads_inputs(manifest) and live._reads_passthrough_bigquery(artifact))


def direct_inputs(live: Any, artifact: dict, query: Any, viewer: Any, proceed: Any = None) -> Direct | Failure:
    state = certified_entries.current(query)
    if state.lapse is not None:
        return _lapse_failure(certified_entries.Hold(state.lapse, str(state.message)))
    if not state.has_inputs:
        superseded = certified_entries.CERTIFICATION_SUPERSEDED
        return _lapse_failure(certified_entries.Hold(superseded, certified_entries.LAPSE_TEXT[superseded]))
    resolution = certified_entries.resolution_of(state)
    bound = binding(state, person_id(viewer))
    refused = _gate(state, viewer)
    if refused is not None:
        return refused
    dependencies = _tables(live, artifact, query, state, viewer)
    if isinstance(dependencies, Failure):
        return dependencies
    before = live._read_versions(dependencies)
    fetched = _fetched(query, state, viewer, proceed)
    if isinstance(fetched, Failure):
        return fetched
    return Direct(state, resolution, bound, str(state.sql), dependencies, before, fetched)


def direct_recheck(query: Any, direct: Direct, viewer: Any) -> Failure | None:
    newer = certified_entries.moved(query, direct.state.certification)
    if newer is not None:
        return _lapse_failure(newer)
    failure = fetch_live.fresh(lambda: _gate(direct.state, viewer))
    if failure is None and fetch_live.fresh(lambda: binding(direct.state, person_id(viewer))) != direct.bound:
        failure = Failure(
            CHANGED,
            "binding_changed",
            "the connection or the tool settings changed while these numbers were fetched; open the report again",
        )
    return failure


def direct_deliverable(
    live: Any,
    artifact: dict,
    query: Any,
    direct: Direct,
    viewer: Any,
    computed_at: datetime,
    *,
    entitled: Callable[[dict], dict] | None = None,
) -> Failure | None:
    failure = direct_recheck(query, direct, viewer)
    if failure is not None:
        return failure

    def entitled_row() -> dict | None:
        row = live.repo.get(artifact["id"])
        return entitled(row) if row is not None and entitled is not None else row

    found = fetch_live.fresh(entitled_row)
    if found is None or _identity(found) != _identity(artifact):
        return Failure(
            CHANGED,
            "report_changed",
            "the report's sharing or version changed while these numbers were computed; open it again",
        )
    served = {**direct.dependencies, "computed_at": computed_at}
    denied = fetch_live.fresh(lambda: live._denial(query, viewer, served, check_expiry=False))
    return Failure(CHANGED, "access_changed", denied) if denied is not None else None


def direct_verification(live: Any, query: Any, direct: Direct, result: Any, viewer: Any) -> dict[str, Any]:
    from src.artifacts import verified_metrics

    scope = result_records.execution_scope(result.row_scope)
    evidence = _evidence(live, direct.resolution, direct.fetched, direct.before, direct.dependencies, viewer, scope)
    row = {"evidence": evidence, "truncated": bool(result.truncated)}
    return verified_metrics.evaluate(query, mode="viewer", row=row, has_object=True, now=datetime.now(UTC))


def unverifiable() -> Failure:
    return _unverifiable()


def _compute(
    run: Run, query: Any, state: certified_entries.Current, resolution: certified_entries.Resolution
) -> tuple[dict, list[str], float | None] | Failure:
    from src.artifacts.live_data import _ViewerQueryBusy
    from src.query_inputs import input_refusal
    from src.source_access.refusals import refused_connection

    live, viewer = run.live, run.viewer
    sql = str(state.sql)
    assert state.definition is not None and state.values is not None
    dependencies = _tables(live, run.artifact, query, state, viewer)
    if isinstance(dependencies, Failure):
        return dependencies
    before = live._read_versions(dependencies)
    started = time.monotonic()
    from src.artifacts.mcp_fetch import call_gate

    fetched = _fetched(query, state, viewer, call_gate(run.watch))
    if isinstance(fetched, Failure):
        return fetched
    seconds = time.monotonic() - started
    try:
        with live.viewer_query_slot(viewer), bq_references.collect_source_bases() as bases:
            if run.watch is not None and not run.watch.proceed():
                return Failure(BUSY, STOPPED, "this refresh stopped before these numbers were computed")
            sql_started = time.monotonic()
            result = live._run(query, viewer, http_request=run.http_request, sql=sql, inputs=fetched.relations)
            seconds += time.monotonic() - sql_started
        rows = [list(row) for row in result.rows]
        entry = {
            "columns": list(result.columns),
            "rows": rows,
            "row_count": len(result.rows),
            "truncated": bool(result.truncated),
            "error": None,
            "refreshed_at": run.attempt,
            "last_attempt_at": run.attempt,
        }
        lines = _rows_lines(rows)
        live.assert_result_bytes(_stored_bytes(entry, lines))
        scope = result_records.execution_scope(result.row_scope)
        evidence = _evidence(live, resolution, fetched, before, dependencies, viewer, scope)
        entry.update(
            expires_at=run.expires_at,
            source_bases=live._result_record(bases, sql, tables=dependencies["tables"]),
            execution_scope=scope,
            evidence=evidence,
            state=None,
            reason=None,
            stale=False,
            run_date=fetch_live.today().isoformat(),
            completeness={
                "complete": True,
                "reason": None,
                "fetches": {
                    name: {"complete": True, "pages": meta["pages"], "rows": meta["rows"], "reason": None}
                    for name, meta in fetched.detail.items()
                },
            },
            **dependencies,
        )
    except _ViewerQueryBusy as exc:
        return Failure(BUSY, "no_query_slot", str(exc))
    except row_cap.PartialResult as exc:
        return Failure("sql", exc.code, exc.message)
    except Exception as exc:
        refused = input_refusal(getattr(exc, "detail", None))
        message = str(refused.get("message") or refused["error"]) if refused else live._error_text(exc)
        log.warning(
            "artifacts: certified query %s of %s failed: %s", query.name, run.artifact["id"], error_text.raw_text(exc)
        )
        return Failure("sql", "query_failed", message, source=refused_connection(exc))
    return entry, lines, None if fetched.reused else seconds
