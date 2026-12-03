from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any, TypeVar

from src.artifacts import provenance, reader_params
from src.artifacts.errors import ArtifactError
from src.artifacts.queries import MetricRefused, Query
from src.request_memo import memoized
from src.semantic import certified_query as binder
from src.semantic import certified_query_inputs as query_inputs
from src.semantic.certified_query import CertifiedQueryError
from src.semantic.certified_query_checks import HEALTHY, MISSING, OVERDUE_AFTER, evaluate_health

KIND = "certified_query"
CERTIFICATION_REVOKED = "certification_revoked"
DEFINITION_CHANGED = "definition_changed"
CERTIFICATION_SUPERSEDED = "certification_superseded"
PARAMETERS_INCOMPATIBLE = "parameters_incompatible"
INPUT_NEEDS_VIEWER_MODE = "input_needs_viewer_mode"
INPUTS_INVALID = "inputs_invalid"
CHECK_MISSING = "check_missing"
DATES_MOVED = "dates_moved"
DATES_MOVED_TEXT = "the dates of this entry moved to a new day and its numbers for today are not computed yet"
CHECK_MISMATCH = "check_mismatch"
CHECK_ERROR = "check_error"
CHECK_OVERDUE = "check_overdue"
DATA_TOO_OLD = "data_too_old"
ROW_CAP_EXCEEDED = "row_cap_exceeded"
INPUT_COLUMN_MISSING = query_inputs.INPUT_COLUMN_MISSING
FEATURE_DISABLED = "feature_disabled"
LOCKED_TO_EARLIER_DEFINITION = "locked_to_earlier_definition"
LOCK_REVOKED_TEXT = "the locked version was revoked, numbers are hidden; unlock to follow"
NOT_FOLLOWED_TEXT = (
    "this query was certified again; reports do not follow a new certification "
    "while metric governance is turned off on this instance"
)
INPUTS_OFF_TEXT = "MCP inputs of certified queries are turned off on this instance, so no rows are shown"

WITHHOLDING_LAPSES = frozenset(
    {
        CERTIFICATION_REVOKED,
        DEFINITION_CHANGED,
        CERTIFICATION_SUPERSEDED,
        PARAMETERS_INCOMPATIBLE,
        INPUT_NEEDS_VIEWER_MODE,
        INPUTS_INVALID,
    }
)
LAPSE_TEXT = {
    CERTIFICATION_REVOKED: "the certification of this query was revoked, so no rows are shown",
    DEFINITION_CHANGED: "this certified query changed after it was certified, so no rows are shown",
    CERTIFICATION_SUPERSEDED: (
        "this query was certified again and its new version has not been computed yet, so no rows are shown"
    ),
    PARAMETERS_INCOMPATIBLE: "the parameters stored in this report no longer fit this certified query",
    INPUT_NEEDS_VIEWER_MODE: (
        "this certified query now reads MCP inputs with each reader's own sign-in, "
        "so it needs the viewer data mode and no rows are shown"
    ),
    INPUTS_INVALID: "the MCP inputs of this certified query cannot be used on this instance",
}
_CHECK_LAPSES = {"mismatch": CHECK_MISMATCH, "error": CHECK_ERROR, "overdue": CHECK_OVERDUE}


T = TypeVar("T")
_run_scope: ContextVar[dict[Any, Any] | None] = ContextVar("certified_run_scope", default=None)


@contextmanager
def run_scope() -> Iterator[None]:
    token = _run_scope.set({})
    try:
        yield
    finally:
        _run_scope.reset(token)


def scoped(key: Any, compute: Callable[[], T]) -> T:
    store = _run_scope.get()
    if store is None:
        return memoized(key, compute)
    if key not in store:
        store[key] = compute()
    return store[key]


@dataclass(frozen=True)
class Current:
    definition: dict[str, Any] | None
    certification: dict[str, Any] | None
    lapse: str | None = None
    message: str | None = None
    sql: str | None = None
    values: dict[str, Any] | None = None
    stored: dict[str, Any] | None = None
    frozen: bool = False
    locked: bool = False
    behind: bool = False

    @property
    def has_inputs(self) -> bool:
        return bool((self.definition or {}).get("inputs"))

    @property
    def input_names(self) -> frozenset[str]:
        return query_inputs.names((self.definition or {}).get("inputs"))

    @property
    def specs(self) -> list[binder.ParamSpec]:
        return binder.normalize_parameters((self.definition or {}).get("parameters"))

    def same_as(self, certification: dict[str, Any] | None) -> bool:
        mine = self.certification
        return (
            mine is not None
            and certification is not None
            and mine["id"] == certification["id"]
            and mine["definition_hash"] == certification["definition_hash"]
        )


@dataclass(frozen=True)
class Hold:
    reason: str
    message: str


@dataclass(frozen=True)
class Resolution:
    lapse: str | None = None
    message: str | None = None
    sql: str | None = None
    query: dict[str, Any] | None = None
    certification: dict[str, Any] | None = None
    params: dict[str, Any] | None = None
    params_stored: dict[str, Any] | None = None
    certifier_email: str | None = None
    inputs_fetched_at: datetime | None = None

    @property
    def has_inputs(self) -> bool:
        return bool((self.query or {}).get("inputs"))


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


@lru_cache(maxsize=512)
def _bound(sql: str, parameters: str, params: str, input_bindings: frozenset[str]) -> binder.BoundQuery:
    return binder.bind(sql, binder.normalize_parameters(json.loads(parameters)), json.loads(params), input_bindings)


def _input_bindings(definition: dict[str, Any]) -> frozenset[str]:
    return query_inputs.bound_names(definition.get("inputs"), binder.normalize_parameters(definition["parameters"]))


def _bind(definition: dict[str, Any], params: dict[str, Any], bindings: frozenset[str]) -> binder.BoundQuery:
    return _bound(
        definition["sql"],
        json.dumps(definition["parameters"], sort_keys=True, default=str),
        json.dumps(params, sort_keys=True, default=str),
        bindings,
    )


def _relative_forms(params: dict[str, Any]) -> dict[str, Any] | None:
    stored = {name: value for name, value in params.items() if reader_params.is_relative(value)}
    return dict(params) if stored else None


def _resolved(definition: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
    dates = {spec.name for spec in binder.normalize_parameters(definition["parameters"]) if spec.type == "date"}
    day = reader_params.today()
    resolved: dict[str, Any] = {}
    for name, value in params.items():
        if name in dates:
            resolved[name] = reader_params.resolve_relative(value, name, day)
        elif isinstance(value, dict) and reader_params.is_relative(value):
            raise CertifiedQueryError(
                "invalid_parameter_value", f"parameter '{name}' is not a date, so it takes no relative date"
            )
        else:
            resolved[name] = value
    return resolved


def pin_entry(query: Query, artifact_id: str | None = None) -> tuple[Query, str, frozenset[str]]:
    from app.api.query import resolve_table_dependencies
    from app.instance_config import get_metric_governance_enabled
    from src.artifacts.mcp_fetch_admission import CertifiedInputsDisabled
    from src.repositories import artifact_certified_locks_repo, certified_queries_repo, table_registry_repo

    if not get_metric_governance_enabled():
        raise ArtifactError(
            "feature_disabled", 422, "verified numbers from certified queries are turned off on this instance"
        )
    slug = query.certified_slug
    repo = certified_queries_repo()
    definition = repo.get_by_slug(slug)
    if definition is None:
        raise MetricRefused(f"certified query {slug!r} does not exist")
    lock = None
    if artifact_id is not None and query.lock is not False:
        lock = artifact_certified_locks_repo().get(artifact_id, query.name, definition["id"])
    if lock is not None:
        definition = _overlaid(definition, lock)
        cert = repo.get_certification(lock["certification_id"])
        certified = cert is not None and cert.get("revoked_at") is None
    else:
        cert = repo.newest_active_certifications([definition["id"]]).get(definition["id"])
        certified = (
            cert is not None
            and cert["definition_hash"] == definition["definition_hash"]
            and cert["reference_owner_user_id"] == definition.get("owner_user_id")
        )
    if definition.get("inputs") and not query_inputs.enabled():
        raise CertifiedInputsDisabled()
    if cert is None or not certified:
        raise ArtifactError(
            "certified_query_not_certified",
            422,
            f"certified query {slug!r} has no current certification"
            if lock is None
            else f"the version of certified query {slug!r} this entry is locked to is no longer certified",
            hint="ask its owner or an admin to certify it, then publish again"
            if lock is None
            else 'unlock the entry, or publish it with "lock": false',
        )
    written = dict((query.certified or {}).get("params") or {})
    try:
        bound = _bind(definition, _resolved(definition, written), _input_bindings(definition))
    except CertifiedQueryError as exc:
        raise MetricRefused(exc.message) from exc
    stored = {**bound.values, **{name: value for name, value in written.items() if reader_params.is_relative(value)}}
    input_names = query_inputs.names(definition.get("inputs"))
    try:
        tables = resolve_table_dependencies(bound.sql, catalog=table_registry_repo(), skip_names=input_names)
    except Exception as exc:
        raise MetricRefused(f"the tables of certified query {slug!r} could not be resolved") from exc
    pin = {
        "certified_query_id": definition["id"],
        "certification_id": cert["id"],
        "definition_hash": cert["definition_hash"],
        "reference_owner_user_id": cert["reference_owner_user_id"],
        "tables": sorted(tables),
    }
    return replace(query, certified={"slug": slug, "params": stored}, pin=pin), bound.sql, input_names


def _overlaid(definition: dict[str, Any], lock: dict[str, Any]) -> dict[str, Any]:
    return {**definition, **{key: lock[key] for key in ("sql", "parameters", "inputs", "definition_hash")}}


def assess_locked(
    query: Query,
    lock: dict[str, Any],
    definition: dict[str, Any] | None,
    newest: dict[str, Any] | None,
    cert: dict[str, Any] | None,
) -> Current:
    if definition is None or cert is None or cert.get("revoked_at") is not None:
        shown = _overlaid(definition, lock) if definition is not None else None
        return replace(_lapsed(shown, CERTIFICATION_REVOKED, LOCK_REVOKED_TEXT), locked=True, behind=True)
    behind = (
        newest is None
        or newest["id"] != cert["id"]
        or definition["definition_hash"] != cert["definition_hash"]
        or definition.get("owner_user_id") != cert["reference_owner_user_id"]
    )
    return replace(_bound_state(query, _overlaid(definition, lock), cert), locked=True, behind=behind)


def assess(query: Query, definition: dict[str, Any] | None, cert: dict[str, Any] | None) -> Current:
    from app.instance_config import get_metric_governance_enabled

    state = _newest(query, definition, cert)
    return state if get_metric_governance_enabled() else _without_following(query, state)


def _without_following(query: Query, state: Current) -> Current:
    cert = state.certification
    if cert is None or cert["id"] == (query.pin or {}).get("certification_id"):
        return state
    return replace(state, lapse=CERTIFICATION_SUPERSEDED, message=NOT_FOLLOWED_TEXT, frozen=True)


def _newest(query: Query, definition: dict[str, Any] | None, cert: dict[str, Any] | None) -> Current:
    if definition is None or cert is None or cert.get("revoked_at") is not None:
        return _lapsed(definition, CERTIFICATION_REVOKED)
    if cert["definition_hash"] != definition["definition_hash"] or cert["reference_owner_user_id"] != definition.get(
        "owner_user_id"
    ):
        return _lapsed(definition, DEFINITION_CHANGED)
    return _bound_state(query, definition, cert)


def _bound_state(query: Query, definition: dict[str, Any], cert: dict[str, Any]) -> Current:
    try:
        bindings = _input_bindings(definition)
    except CertifiedQueryError as exc:
        text = f"{LAPSE_TEXT[INPUTS_INVALID]} ({exc.message}), so no rows are shown"
        return _lapsed(definition, INPUTS_INVALID, text)
    written = dict((query.certified or {}).get("params") or {})
    try:
        bound = _bind(definition, _resolved(definition, written), bindings)
    except CertifiedQueryError as exc:
        text = f"{LAPSE_TEXT[PARAMETERS_INCOMPATIBLE]} ({exc.message}), so no rows are shown"
        return _lapsed(definition, PARAMETERS_INCOMPATIBLE, text)
    return Current(definition, cert, sql=bound.sql, values=dict(bound.values), stored=_relative_forms(written))


def _lapsed(definition: dict[str, Any] | None, reason: str, message: str | None = None) -> Current:
    return Current(definition, None, lapse=reason, message=message or LAPSE_TEXT[reason])


def query_id(query: Query) -> str:
    return str((query.pin or {}).get("certified_query_id") or "")


def pinned(query: Query) -> dict[str, Any]:
    pin = query.pin or {}
    return {"id": pin.get("certification_id"), "definition_hash": pin.get("definition_hash")}


def current(query: Query) -> Current:
    return scoped(("certified_current", *entry_key(query)), lambda: _resolve(query, *_known_lock(query)))


def entry_key(query: Query) -> tuple[str | None, str, bool, str, str, str]:
    params = json.dumps((query.certified or {}).get("params") or {}, sort_keys=True, default=str)
    day = reader_params.today().isoformat()
    return query.artifact_id, query.name, query.lock is False, query_id(query), params, day


def fresh(query: Query) -> Current:
    from src.repositories import artifact_certified_locks_repo, certified_queries_repo

    artifact_id = _artifact_of(query)
    lock = None
    if query.lock is not False:
        lock = artifact_certified_locks_repo().get(artifact_id, query.name, query_id(query))
    return _resolve(
        query, lock, certified_queries_repo().get_certification(lock["certification_id"]) if lock is not None else None
    )


def _artifact_of(query: Query) -> str:
    if query.artifact_id is None:
        raise RuntimeError(f"certified entry {query.name!r} was resolved without its artifact")
    return query.artifact_id


LockPair = tuple[dict[str, Any] | None, dict[str, Any] | None]


def _known_lock(query: Query) -> LockPair:
    artifact_id = _artifact_of(query)
    if query.lock is False:
        return None, None
    held = scoped(("certified_locks", artifact_id), lambda: _held_locks(artifact_id))
    return held.get((query.name, query_id(query)), (None, None))


def _held_locks(artifact_id: str) -> dict[tuple[str, str], LockPair]:
    from src.repositories import artifact_certified_locks_repo, certified_queries_repo

    locks = artifact_certified_locks_repo().all(artifact_id)
    certifications = certified_queries_repo().certifications([lock["certification_id"] for lock in locks])
    return {
        (lock["query_name"], lock["certified_query_id"]): (lock, certifications.get(lock["certification_id"]))
        for lock in locks
    }


def _resolve(query: Query, lock: dict[str, Any] | None, own: dict[str, Any] | None) -> Current:
    from src.repositories import certified_queries_repo

    repo = certified_queries_repo()
    definition = repo.get(query_id(query))
    cert = repo.newest_active_certifications([definition["id"]]).get(definition["id"]) if definition else None
    return _assess_entry(query, lock, definition, cert, own)


def _assess_entry(
    query: Query,
    lock: dict[str, Any] | None,
    definition: dict[str, Any] | None,
    newest: dict[str, Any] | None,
    own: dict[str, Any] | None,
) -> Current:
    if lock is None:
        return assess(query, definition, newest)
    return assess_locked(query, lock, definition, newest, own)


def locked_current(conn: Any, queries: list[Query]) -> dict[str, Current]:
    from src.repositories import artifact_certified_locks_repo, certified_queries_repo

    if not queries:
        return {}
    repo = certified_queries_repo()
    found = repo.lock_current_in(conn, [query_id(q) for q in queries])
    following = {q.name for q in queries if q.lock is False}
    rows = artifact_certified_locks_repo().all_in(conn, _artifact_of(queries[0]))
    stored = {(r["query_name"], r["certified_query_id"]): r for r in rows if r["query_name"] not in following}
    certifications = repo.certifications_in(conn, [lock["certification_id"] for lock in stored.values()])
    states: dict[str, Current] = {}
    for query in queries:
        lock = stored.get((query.name, query_id(query)))
        own = certifications.get(lock["certification_id"]) if lock is not None else None
        definition, newest = found.get(query_id(query), (None, None))
        states[query.name] = _assess_entry(query, lock, definition, newest, own)
    return states


def version_locks(manifest: Any) -> dict[str, dict[str, Any]]:
    locks: dict[str, dict[str, Any]] = {}
    for query in getattr(manifest, "queries", None) or ():
        if getattr(query, "certified", None) is not None:
            state = current(query)
            locks[query.name] = {
                "certified_query": query.certified_slug,
                "locked": state.locked,
                "behind": state.behind,
                "revoked": state.locked and state.lapse == CERTIFICATION_REVOKED,
            }
    return locks


def reads_inputs(query: Any) -> bool:
    return getattr(query, "certified", None) is not None and current(query).has_inputs


def manifest_reads_inputs(manifest: Any) -> bool:
    return any(reads_inputs(query) for query in getattr(manifest, "queries", None) or ())


def _is_certified(evidence: Any) -> bool:
    return isinstance(evidence, dict) and evidence.get("kind") == KIND


def matches(evidence: Any, state: Current) -> bool:
    if not _is_certified(evidence) or evidence.get("lapsed") or state.lapse is not None:
        return False
    return state.same_as({"id": evidence.get("certification_id"), "definition_hash": evidence.get("definition_hash")})


def echo(values: Any) -> Any:
    return json.loads(json.dumps(values, sort_keys=True, default=str))


def dates_moved(evidence: Any, state: Current) -> bool:
    if state.stored is None or (state.lapse is not None and not state.frozen) or not _is_certified(evidence):
        return False
    if evidence.get("lapsed") or evidence.get("failed"):
        return False
    return echo(evidence.get("params_echo")) != echo(state.values)


def only_dates_moved(evidence: Any, state: Current) -> bool:
    if not _is_certified(evidence) or evidence.get("lapsed") or evidence.get("failed") or state.lapse is not None:
        return False
    if echo(evidence.get("params_stored")) != echo(state.stored):
        return False
    moving = {name for name, value in (state.stored or {}).items() if reader_params.is_relative(value)}
    recorded, now = echo(evidence.get("params_echo")) or {}, echo(state.values) or {}
    if not isinstance(recorded, dict) or set(recorded) != set(now):
        return False
    return all(recorded[name] == now[name] for name in now if name not in moving)


def servable(evidence: Any, state: Current, conn: Any = None) -> bool:
    if not state.frozen:
        return matches(evidence, state)
    newest = state.certification
    if newest is None or not _is_certified(evidence) or evidence.get("lapsed"):
        return False
    if evidence.get("definition_hash") != newest["definition_hash"]:
        return False
    if evidence.get("certification_id") == newest["id"]:
        return True
    own = _certification(str(evidence.get("certification_id") or ""), conn)
    return (
        own is not None
        and own.get("revoked_at") is None
        and own["reference_owner_user_id"] == newest["reference_owner_user_id"]
    )


def _certification(certification_id: str, conn: Any) -> dict[str, Any] | None:
    from src.repositories import certified_queries_repo

    if conn is not None:
        return certified_queries_repo().get_certification_in(conn, certification_id)
    return scoped(
        ("certification", certification_id), lambda: certified_queries_repo().get_certification(certification_id)
    )


def same_certification(first: Any, second: Any) -> bool:
    keys = ("kind", "certification_id", "definition_hash")
    a, b = (e if _is_certified(e) else {} for e in (first, second))
    return all(a.get(key) == b.get(key) for key in keys)


def carryable(query: Any, prior: Any) -> bool:
    if getattr(query, "certified", None) is None:
        return True
    if not isinstance(prior, dict):
        return False
    try:
        state = fresh(query)
    except Exception:  # noqa: BLE001
        return False
    evidence = prior.get("evidence")
    return not state.has_inputs and servable(evidence, state) and not dates_moved(evidence, state)


def moved(query: Query, certification: dict[str, Any] | None) -> Hold | None:
    state = fresh(query)
    if state.lapse is not None:
        return Hold(state.lapse, str(state.message))
    if not state.same_as(certification):
        return Hold(CERTIFICATION_SUPERSEDED, LAPSE_TEXT[CERTIFICATION_SUPERSEDED])
    return None


def hold(
    query: Query, evidence: Any, *, mode: str | None, stored: bool = False, as_recorded: bool = False
) -> Hold | None:
    return hold_of(current(query), evidence, mode=mode, stored=stored, as_recorded=as_recorded)


def hold_of(
    state: Current, evidence: Any, *, mode: str | None, stored: bool = False, as_recorded: bool = False
) -> Hold | None:
    if state.lapse is not None and not (state.frozen and servable(evidence, state)):
        return Hold(state.lapse, str(state.message))
    if state.has_inputs and mode == "shared":
        return Hold(INPUT_NEEDS_VIEWER_MODE, LAPSE_TEXT[INPUT_NEEDS_VIEWER_MODE])
    if state.has_inputs and not query_inputs.enabled():
        return Hold(FEATURE_DISABLED, INPUTS_OFF_TEXT)
    if (stored or _is_certified(evidence)) and not servable(evidence, state):
        return Hold(CERTIFICATION_SUPERSEDED, LAPSE_TEXT[CERTIFICATION_SUPERSEDED])
    if dates_moved(evidence, state) and not (as_recorded and only_dates_moved(evidence, state)):
        return Hold(DATES_MOVED, DATES_MOVED_TEXT)
    return None


def refreshable_on_open(
    query: Query,
    now: datetime,
    row: dict[str, Any] | None,
    registry_rows: list[dict[str, Any]],
    tables: Callable[[], list[str]],
) -> bool:
    from src.repositories import certified_queries_repo

    state = current(query)
    if state.lapse is not None or state.has_inputs or state.certification is None:
        return False
    evidence = (row or {}).get("evidence") or {}
    if (row or {}).get("last_error"):
        return True
    if _is_certified(evidence) and (
        evidence.get("failed") or not matches(evidence, state) or dates_moved(evidence, state)
    ):
        return True
    if state.behind or not (state.definition or {}).get("refresh_on_open"):
        return False
    check = certified_queries_repo().get_check(state.certification["id"])
    if evaluate_health(state.definition, state.certification, check, now).state != HEALTHY:
        return False
    return _source_is_newer_than_result(tables(), now, row, registry_rows)


def _source_is_newer_than_result(
    tables: list[str], now: datetime, row: dict[str, Any] | None, registry_rows: list[dict[str, Any]]
) -> bool:
    found = provenance.read_versions(tables, registry_rows)
    data_as_of, unverified = provenance.summarize(list(found.values()))
    if data_as_of is None or unverified is not None:
        return False
    if _aware(datetime.fromisoformat(data_as_of)) + OVERDUE_AFTER <= _aware(now):
        return False
    evidence = (row or {}).get("evidence")
    if not isinstance(evidence, dict) or evidence.get("kind") != KIND:
        return True
    stored = {str(d.get("table_id")): d.get("as_of") for d in evidence.get("dependencies") or []}
    return any(
        stored.get(table_id) is None
        or _aware(datetime.fromisoformat(entry["as_of"])) > _aware(datetime.fromisoformat(stored[table_id]))
        for table_id, entry in found.items()
    )


def resolve_for_run(query: Query) -> Resolution:
    return resolution_of(current(query))


def resolution_of(state: Current) -> Resolution:
    from src.repositories import users_repo

    if state.lapse is not None:
        return Resolution(lapse=state.lapse, message=state.message, query=state.definition)
    assert state.certification is not None
    certified_by = state.certification["certified_by"]
    return Resolution(
        sql=state.sql,
        query=state.definition,
        certification=state.certification,
        params=state.values,
        params_stored=state.stored,
        certifier_email=users_repo().get_by_ids([certified_by]).get(certified_by),
    )


def for_shared(resolution: Any) -> Any:
    if isinstance(resolution, Resolution) and resolution.lapse is None and resolution.has_inputs:
        return replace(resolution, lapse=INPUT_NEEDS_VIEWER_MODE, message=LAPSE_TEXT[INPUT_NEEDS_VIEWER_MODE], sql=None)
    return resolution


def _data_as_of(
    dependencies: list[dict[str, Any]], inputs_fetched_at: datetime | None
) -> tuple[str | None, str | None]:
    data_as_of, unverified = provenance.summarize(dependencies)
    if inputs_fetched_at is None:
        return data_as_of, unverified
    fetched = _aware(inputs_fetched_at)
    if not dependencies:
        return fetched.isoformat(), None
    if data_as_of is None:
        return None, unverified
    return min(_aware(datetime.fromisoformat(data_as_of)), fetched).isoformat(), unverified


def build_evidence(
    resolution: Resolution,
    dependencies: list[dict[str, Any]],
    now: datetime,
    identity_user_id: str | None,
) -> dict[str, Any]:
    assert resolution.query is not None and resolution.certification is not None
    data_as_of, unverified = _data_as_of(dependencies, resolution.inputs_fetched_at)
    expires_at = None
    if data_as_of is not None:
        expires_at = datetime.fromisoformat(data_as_of) + OVERDUE_AFTER
    evidence = {
        "kind": KIND,
        "certified_query_id": resolution.query["id"],
        "slug": resolution.query["slug"],
        "title": resolution.query["title"],
        "certification_id": resolution.certification["id"],
        "definition_hash": resolution.certification["definition_hash"],
        "certified_by_email": resolution.certifier_email,
        "identity_user_id": identity_user_id,
        "compiled_sql": resolution.sql,
        "params_echo": resolution.params,
        "dependencies": dependencies,
        "data_as_of": data_as_of,
        "expires_at": _iso(expires_at),
        "unverified": unverified,
        "computed_at": now.isoformat(),
    }
    if resolution.params_stored is not None:
        evidence["params_stored"] = resolution.params_stored
    if resolution.inputs_fetched_at is not None:
        evidence["inputs_fetched_at"] = resolution.inputs_fetched_at.isoformat()
    return evidence


def lapsed_evidence(query: Query, reason: str) -> dict[str, Any]:
    return {
        "kind": KIND,
        "slug": query.certified_slug,
        "certification_id": (query.pin or {}).get("certification_id"),
        "lapsed": reason,
    }


def attempt_evidence(resolution: Any) -> dict[str, Any] | None:
    if not isinstance(resolution, Resolution) or resolution.certification is None:
        return None
    return {
        "kind": KIND,
        "certification_id": resolution.certification["id"],
        "definition_hash": resolution.certification["definition_hash"],
        "failed": True,
    }


def missing_columns(evidence: Any) -> dict[str, list[str]] | None:
    found = evidence.get("missing_columns") if isinstance(evidence, dict) else None
    return found or None


def projection(
    query: Query | None,
    status: str,
    reason: str | None,
    now: datetime,
    evidence: dict[str, Any] | None = None,
    result_id: str | None = None,
    health: dict[str, Any] | None = None,
    state: Current | None = None,
) -> dict[str, Any]:
    evidence = evidence or {}
    health = health or {}
    return {
        "status": status,
        "reason": reason,
        "kind": KIND,
        "metric_id": None,
        "metric_name": None,
        "approved_by_email": None,
        "certified_query_slug": query.certified_slug if query is not None and query.certified else None,
        "certified_query_title": evidence.get("title"),
        "certified_by_email": evidence.get("certified_by_email"),
        "check_health": health.get("health"),
        "last_check_at": _iso(health.get("last_check_at")),
        "locked": state is not None and state.locked,
        "behind": state is not None and state.behind,
        "missing_columns": missing_columns(evidence),
        "data_as_of": evidence.get("data_as_of"),
        "expires_at": evidence.get("expires_at"),
        "checked_at": now.isoformat(),
        "result_id": result_id,
    }


def inputs_off(query: Any) -> bool:
    return reads_inputs(query) and not query_inputs.enabled()


def facts(query: Query, now: datetime) -> dict[str, Any]:
    from src.repositories import certified_queries_repo, users_repo

    state = current(query)
    definition, cert = state.definition, state.certification
    if definition is None or cert is None:
        return {}
    out = {
        "certified_query_title": definition["title"],
        "certified_by_email": users_repo().get_by_ids([cert["certified_by"]]).get(cert["certified_by"]),
    }
    if state.behind:
        return out
    check = scoped(("certified_check", cert["id"]), lambda: certified_queries_repo().get_check(cert["id"]))
    health = evaluate_health(definition, cert, check, now)
    return {
        **out,
        "check_health": health.state,
        "last_check_at": _iso(health.last_check_at),
    }


def _without_missing_columns(evidence: dict[str, Any] | None) -> dict[str, Any] | None:
    return {k: v for k, v in evidence.items() if k != "missing_columns"} if evidence else evidence


def evaluate(
    query: Query,
    *,
    row: dict[str, Any] | None,
    has_object: bool,
    now: datetime,
    mode: str | None = None,
    transient: bool = False,
) -> dict[str, Any]:
    row = row or {}
    evidence = row.get("evidence")
    if not isinstance(evidence, dict) or evidence.get("kind") != KIND:
        evidence = None
    result_id = row.get("result_id")
    state = current(query)
    if not has_object:
        evidence = _without_missing_columns(evidence)

    def shown(
        status: str,
        reason: str | None,
        known: dict[str, Any] | None = evidence,
        found_id: str | None = result_id,
        health: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return projection(query, status, reason, now, known, found_id, health, state)

    held = hold(query, evidence, mode=mode)
    if held is not None:
        unnamed = _without_missing_columns(evidence)
        return shown("unverified" if held.reason == FEATURE_DISABLED else "lapsed", held.reason, unnamed)
    if row.get("truncated"):
        return shown("unverified", ROW_CAP_EXCEEDED, None, None)
    if evidence is None or evidence.get("failed"):
        return shown("unverified", provenance.PROVENANCE_UNKNOWN, None, None)
    from app.instance_config import get_metric_governance_enabled
    from src.repositories import certified_queries_repo

    if not get_metric_governance_enabled():
        return shown("unverified", FEATURE_DISABLED)
    definition, cert = state.definition, state.certification
    assert cert is not None
    view: dict[str, Any] | None = None
    if not state.behind:
        check = scoped(("certified_check", cert["id"]), lambda: certified_queries_repo().get_check(cert["id"]))
        health = evaluate_health(definition, cert, check, now)
        view = health.as_dict()
        if health.state == MISSING:
            return shown("unverified", CHECK_MISSING, health=view)
        if health.state != HEALTHY:
            return shown("lapsed", _CHECK_LAPSES.get(health.reason or "", CHECK_ERROR), health=view)
    if not has_object or not (result_id or transient or evidence.get("inputs_fetched_at")):
        return shown("unverified", provenance.PROVENANCE_UNKNOWN, health=view)
    if evidence.get("unverified"):
        return shown("unverified", str(evidence["unverified"]), health=view)
    expires = evidence.get("expires_at")
    if not expires:
        return shown("unverified", provenance.PROVENANCE_UNKNOWN, health=view)
    if datetime.fromisoformat(expires) <= _aware(now):
        return shown("lapsed", DATA_TOO_OLD, health=view)
    if missing_columns(evidence):
        return shown("unverified", INPUT_COLUMN_MISSING, health=view)
    standing = provenance.scope_status(evidence)
    if standing is None:
        return shown("unverified", provenance.SCOPE_UNKNOWN, health=view)
    if state.behind:
        return shown("unverified", LOCKED_TO_EARLIER_DEFINITION)
    return shown(standing, None, health=view)


def detail(evidence: Any) -> dict[str, Any] | None:
    if not _is_certified(evidence) or evidence.get("lapsed") or evidence.get("failed"):
        return None
    return {
        "certification_id": evidence.get("certification_id"),
        "definition_hash": evidence.get("definition_hash"),
        "compiled_sql": evidence.get("compiled_sql"),
        "params_echo": evidence.get("params_echo"),
        "params_stored": evidence.get("params_stored"),
        "dependencies": evidence.get("dependencies") or [],
    }
