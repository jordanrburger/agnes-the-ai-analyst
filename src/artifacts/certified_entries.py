from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any, TypeVar

from src.artifacts import provenance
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
CHECK_MISMATCH = "check_mismatch"
CHECK_ERROR = "check_error"
CHECK_OVERDUE = "check_overdue"
DATA_TOO_OLD = "data_too_old"
TRUNCATED = "truncated"
FEATURE_DISABLED = "feature_disabled"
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
    frozen: bool = False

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


def pin_entry(query: Query) -> tuple[Query, str, frozenset[str]]:
    from app.api.query import resolve_table_dependencies
    from app.instance_config import get_metric_governance_enabled
    from src.artifacts.mcp_fetch_admission import CertifiedInputsDisabled
    from src.repositories import certified_queries_repo, table_registry_repo

    if not get_metric_governance_enabled():
        raise ArtifactError(
            "feature_disabled", 422, "verified numbers from certified queries are turned off on this instance"
        )
    slug = query.certified_slug
    repo = certified_queries_repo()
    definition = repo.get_by_slug(slug)
    if definition is None:
        raise MetricRefused(f"certified query {slug!r} does not exist")
    if definition.get("inputs") and not query_inputs.enabled():
        raise CertifiedInputsDisabled()
    cert = repo.newest_active_certifications([definition["id"]]).get(definition["id"])
    if (
        cert is None
        or cert["definition_hash"] != definition["definition_hash"]
        or cert["reference_owner_user_id"] != definition.get("owner_user_id")
    ):
        raise ArtifactError(
            "certified_query_not_certified",
            422,
            f"certified query {slug!r} has no current certification",
            hint="ask its owner or an admin to certify it, then publish again",
        )
    try:
        bound = _bind(definition, (query.certified or {}).get("params") or {}, _input_bindings(definition))
    except CertifiedQueryError as exc:
        raise MetricRefused(exc.message) from exc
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
    return replace(query, certified={"slug": slug, "params": dict(bound.values)}, pin=pin), bound.sql, input_names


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
    try:
        bindings = _input_bindings(definition)
    except CertifiedQueryError as exc:
        text = f"{LAPSE_TEXT[INPUTS_INVALID]} ({exc.message}), so no rows are shown"
        return _lapsed(definition, INPUTS_INVALID, text)
    try:
        bound = _bind(definition, dict((query.certified or {}).get("params") or {}), bindings)
    except CertifiedQueryError as exc:
        text = f"{LAPSE_TEXT[PARAMETERS_INCOMPATIBLE]} ({exc.message}), so no rows are shown"
        return _lapsed(definition, PARAMETERS_INCOMPATIBLE, text)
    return Current(definition, cert, sql=bound.sql, values=dict(bound.values))


def _lapsed(definition: dict[str, Any] | None, reason: str, message: str | None = None) -> Current:
    return Current(definition, None, lapse=reason, message=message or LAPSE_TEXT[reason])


def query_id(query: Query) -> str:
    return str((query.pin or {}).get("certified_query_id") or "")


def current(query: Query) -> Current:
    return scoped(("certified_current", *entry_key(query)), lambda: fresh(query))


def entry_key(query: Query) -> tuple[str, str]:
    return query_id(query), json.dumps((query.certified or {}).get("params") or {}, sort_keys=True, default=str)


def fresh(query: Query) -> Current:
    from src.repositories import certified_queries_repo

    repo = certified_queries_repo()
    definition = repo.get(query_id(query))
    cert = repo.newest_active_certifications([definition["id"]]).get(definition["id"]) if definition else None
    return assess(query, definition, cert)


def locked_current(conn: Any, queries: list[Query]) -> dict[str, Current]:
    from src.repositories import certified_queries_repo

    found = certified_queries_repo().lock_current_in(conn, [query_id(q) for q in queries])
    return {q.name: assess(q, *found.get(query_id(q), (None, None))) for q in queries}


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
    return not state.has_inputs and servable(prior.get("evidence"), state)


def moved(query: Query, certification: dict[str, Any] | None) -> Hold | None:
    state = fresh(query)
    if state.lapse is not None:
        return Hold(state.lapse, str(state.message))
    if not state.same_as(certification):
        return Hold(CERTIFICATION_SUPERSEDED, LAPSE_TEXT[CERTIFICATION_SUPERSEDED])
    return None


def hold(query: Query, evidence: Any, *, mode: str | None, stored: bool = False) -> Hold | None:
    return hold_of(current(query), evidence, mode=mode, stored=stored)


def hold_of(state: Current, evidence: Any, *, mode: str | None, stored: bool = False) -> Hold | None:
    if state.lapse is not None and not (state.frozen and servable(evidence, state)):
        return Hold(state.lapse, str(state.message))
    if state.has_inputs and mode == "shared":
        return Hold(INPUT_NEEDS_VIEWER_MODE, LAPSE_TEXT[INPUT_NEEDS_VIEWER_MODE])
    if state.has_inputs and not query_inputs.enabled():
        return Hold(FEATURE_DISABLED, INPUTS_OFF_TEXT)
    if (stored or _is_certified(evidence)) and not servable(evidence, state):
        return Hold(CERTIFICATION_SUPERSEDED, LAPSE_TEXT[CERTIFICATION_SUPERSEDED])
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
    if _is_certified(evidence) and (evidence.get("failed") or not matches(evidence, state)):
        return True
    if not (state.definition or {}).get("refresh_on_open"):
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


def projection(
    query: Query | None,
    status: str,
    reason: str | None,
    now: datetime,
    evidence: dict[str, Any] | None = None,
    result_id: str | None = None,
    health: dict[str, Any] | None = None,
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
    check = scoped(("certified_check", cert["id"]), lambda: certified_queries_repo().get_check(cert["id"]))
    health = evaluate_health(definition, cert, check, now)
    return {
        "certified_query_title": definition["title"],
        "certified_by_email": users_repo().get_by_ids([cert["certified_by"]]).get(cert["certified_by"]),
        "check_health": health.state,
        "last_check_at": _iso(health.last_check_at),
    }


def evaluate(
    query: Query,
    *,
    row: dict[str, Any] | None,
    has_object: bool,
    now: datetime,
    mode: str | None = None,
) -> dict[str, Any]:
    row = row or {}
    evidence = row.get("evidence")
    if not isinstance(evidence, dict) or evidence.get("kind") != KIND:
        evidence = None
    result_id = row.get("result_id")
    held = hold(query, evidence, mode=mode)
    if held is not None:
        status = "unverified" if held.reason == FEATURE_DISABLED else "lapsed"
        return projection(query, status, held.reason, now, evidence, result_id)
    if evidence is None or evidence.get("failed"):
        return projection(query, "unverified", provenance.PROVENANCE_UNKNOWN, now)
    from app.instance_config import get_metric_governance_enabled
    from src.repositories import certified_queries_repo

    if not get_metric_governance_enabled():
        return projection(query, "unverified", FEATURE_DISABLED, now, evidence, result_id)
    state = current(query)
    definition, cert = state.definition, state.certification
    assert cert is not None
    check = scoped(("certified_check", cert["id"]), lambda: certified_queries_repo().get_check(cert["id"]))
    health = evaluate_health(definition, cert, check, now)
    view = health.as_dict()
    if health.state == MISSING:
        return projection(query, "unverified", CHECK_MISSING, now, evidence, result_id, view)
    if health.state != HEALTHY:
        return projection(
            query, "lapsed", _CHECK_LAPSES.get(health.reason or "", CHECK_ERROR), now, evidence, result_id, view
        )
    if not has_object or not (result_id or evidence.get("inputs_fetched_at")):
        return projection(query, "unverified", provenance.PROVENANCE_UNKNOWN, now, evidence, result_id, view)
    if evidence.get("unverified"):
        return projection(query, "unverified", str(evidence["unverified"]), now, evidence, result_id, view)
    if row.get("truncated"):
        return projection(query, "unverified", TRUNCATED, now, evidence, result_id, view)
    expires = evidence.get("expires_at")
    if not expires:
        return projection(query, "unverified", provenance.PROVENANCE_UNKNOWN, now, evidence, result_id, view)
    if datetime.fromisoformat(expires) <= _aware(now):
        return projection(query, "lapsed", DATA_TOO_OLD, now, evidence, result_id, view)
    standing = provenance.scope_status(evidence)
    if standing is None:
        return projection(query, "unverified", provenance.SCOPE_UNKNOWN, now, evidence, result_id, view)
    return projection(query, standing, None, now, evidence, result_id, view)


def detail(evidence: Any) -> dict[str, Any] | None:
    if not _is_certified(evidence) or evidence.get("lapsed") or evidence.get("failed"):
        return None
    return {
        "certification_id": evidence.get("certification_id"),
        "definition_hash": evidence.get("definition_hash"),
        "compiled_sql": evidence.get("compiled_sql"),
        "params_echo": evidence.get("params_echo"),
        "dependencies": evidence.get("dependencies") or [],
    }
