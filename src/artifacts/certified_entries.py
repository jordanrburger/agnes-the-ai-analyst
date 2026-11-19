from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from src.artifacts import provenance
from src.artifacts.errors import ArtifactError
from src.artifacts.queries import MetricRefused, Query
from src.semantic import certified_query as binder
from src.semantic.certified_query import CertifiedQueryError
from src.semantic.certified_query_checks import HEALTHY, MISSING, OVERDUE_AFTER, evaluate_health

KIND = "certified_query"
CERTIFICATION_REVOKED = "certification_revoked"
DEFINITION_CHANGED = "definition_changed"
CERTIFICATION_SUPERSEDED = "certification_superseded"
CHECK_MISSING = "check_missing"
CHECK_MISMATCH = "check_mismatch"
CHECK_ERROR = "check_error"
CHECK_OVERDUE = "check_overdue"
DATA_TOO_OLD = "data_too_old"
TRUNCATED = "truncated"
FEATURE_DISABLED = "feature_disabled"
INPUTS_NOT_SUPPORTED = "certified_query_inputs_not_supported"

WITHHOLDING_LAPSES = frozenset({CERTIFICATION_REVOKED, DEFINITION_CHANGED})
LAPSE_TEXT = {
    CERTIFICATION_REVOKED: "the certification of this query was revoked, so no rows are shown",
    DEFINITION_CHANGED: "this certified query changed after it was certified, so no rows are shown",
    CERTIFICATION_SUPERSEDED: "this query was certified again; publish a new version to pin the new certification",
}
_CHECK_LAPSES = {"mismatch": CHECK_MISMATCH, "error": CHECK_ERROR, "overdue": CHECK_OVERDUE}


@dataclass(frozen=True)
class Resolution:
    lapse: str | None = None
    sql: str | None = None
    query: dict[str, Any] | None = None
    certification: dict[str, Any] | None = None
    params: dict[str, Any] | None = None
    certifier_email: str | None = None


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _bind(definition: dict[str, Any], params: dict[str, Any]) -> binder.BoundQuery:
    specs = binder.normalize_parameters(definition["parameters"])
    return binder.bind(definition["sql"], specs, params)


def pin_entry(query: Query) -> tuple[Query, str]:
    from app.api.query import resolve_table_dependencies
    from app.instance_config import get_metric_governance_enabled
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
    if definition.get("inputs"):
        raise ArtifactError(
            INPUTS_NOT_SUPPORTED,
            422,
            f"certified query {slug!r} reads MCP inputs, which an artifact cannot run yet",
            hint="use a certified query without inputs in this artifact",
        )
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
        bound = _bind(definition, (query.certified or {}).get("params") or {})
    except CertifiedQueryError as exc:
        raise MetricRefused(exc.message) from exc
    try:
        tables = resolve_table_dependencies(bound.sql, catalog=table_registry_repo())
    except Exception as exc:
        raise MetricRefused(f"the tables of certified query {slug!r} could not be resolved") from exc
    pin = {
        "certified_query_id": definition["id"],
        "certification_id": cert["id"],
        "definition_hash": cert["definition_hash"],
        "reference_owner_user_id": cert["reference_owner_user_id"],
        "tables": sorted(tables),
    }
    return replace(query, certified={"slug": slug, "params": bound.values}, pin=pin), bound.sql


def lapse_reason(query: Query, definition: dict[str, Any] | None, cert: dict[str, Any] | None) -> str | None:
    if cert is None or cert.get("revoked_at") is not None or definition is None:
        return CERTIFICATION_REVOKED
    pin = query.pin or {}
    if (
        cert["definition_hash"] != definition["definition_hash"]
        or cert["definition_hash"] != pin.get("definition_hash")
        or cert["reference_owner_user_id"] != definition.get("owner_user_id")
        or cert["reference_owner_user_id"] != pin.get("reference_owner_user_id")
        or definition["id"] != pin.get("certified_query_id")
    ):
        return DEFINITION_CHANGED
    return None


def _load(query: Query) -> tuple[dict[str, Any] | None, dict[str, Any] | None, dict[str, Any] | None, bool]:
    from src.repositories import certified_queries_repo

    repo = certified_queries_repo()
    pin = query.pin or {}
    cert = repo.get_certification(str(pin.get("certification_id") or ""))
    definition = repo.get(str(pin.get("certified_query_id") or ""))
    newest = repo.newest_active_certifications([definition["id"]]).get(definition["id"]) if definition else None
    superseded = newest is not None and cert is not None and newest["id"] != cert["id"]
    check = repo.get_check(cert["id"]) if cert else None
    return definition, cert, check, superseded


def _lapse(
    query: Query, definition: dict[str, Any] | None, cert: dict[str, Any] | None, superseded: bool
) -> str | None:
    reason = lapse_reason(query, definition, cert)
    if reason is None and superseded:
        return CERTIFICATION_SUPERSEDED
    return reason


def refreshable_on_open(
    query: Query, now: datetime, row: dict[str, Any] | None, registry_rows: list[dict[str, Any]]
) -> bool:
    from src.repositories import certified_queries_repo

    definition = certified_queries_repo().get(str((query.pin or {}).get("certified_query_id") or ""))
    if definition is None or not definition.get("refresh_on_open"):
        return False
    definition, cert, check, superseded = _load(query)
    if cert is None or _lapse(query, definition, cert, superseded) is not None:
        return False
    if evaluate_health(definition, cert, check, now).state != HEALTHY:
        return False
    return _source_is_newer_than_result(query, now, row, registry_rows)


def _source_is_newer_than_result(
    query: Query, now: datetime, row: dict[str, Any] | None, registry_rows: list[dict[str, Any]]
) -> bool:
    current = provenance.read_versions(query.pinned_tables, registry_rows)
    data_as_of, unverified = provenance.summarize(list(current.values()))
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
        for table_id, entry in current.items()
    )


def resolve_for_run(query: Query) -> Resolution:
    from src.repositories import users_repo

    definition, cert, _check, superseded = _load(query)
    reason = _lapse(query, definition, cert, superseded)
    if reason is not None:
        return Resolution(lapse=reason)
    assert definition is not None and cert is not None
    params = dict((query.certified or {}).get("params") or {})
    try:
        bound = _bind(definition, params)
    except CertifiedQueryError:
        return Resolution(lapse=DEFINITION_CHANGED)
    emails = users_repo().get_by_ids([cert["certified_by"]])
    return Resolution(
        sql=bound.sql,
        query=definition,
        certification=cert,
        params=bound.values,
        certifier_email=emails.get(cert["certified_by"]),
    )


def build_evidence(
    resolution: Resolution,
    dependencies: list[dict[str, Any]],
    now: datetime,
    identity_user_id: str | None,
) -> dict[str, Any]:
    assert resolution.query is not None and resolution.certification is not None
    data_as_of, unverified = provenance.summarize(dependencies)
    expires_at = None
    if data_as_of is not None:
        expires_at = datetime.fromisoformat(data_as_of) + OVERDUE_AFTER
    return {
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


def lapsed_evidence(query: Query, reason: str) -> dict[str, Any]:
    return {
        "kind": KIND,
        "slug": query.certified_slug,
        "certification_id": (query.pin or {}).get("certification_id"),
        "lapsed": reason,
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


def evaluate(
    query: Query,
    *,
    row: dict[str, Any] | None,
    has_object: bool,
    now: datetime,
) -> dict[str, Any]:
    row = row or {}
    evidence = row.get("evidence")
    if not isinstance(evidence, dict) or evidence.get("kind") != KIND:
        return projection(query, "unverified", provenance.PROVENANCE_UNKNOWN, now)
    result_id = row.get("result_id")
    if evidence.get("lapsed"):
        return projection(query, "lapsed", str(evidence["lapsed"]), now, evidence)
    definition, cert, check, superseded = _load(query)
    reason = _lapse(query, definition, cert, superseded)
    if reason is not None:
        return projection(query, "lapsed", reason, now, evidence, result_id)
    from app.instance_config import get_metric_governance_enabled

    if not get_metric_governance_enabled():
        return projection(query, "unverified", FEATURE_DISABLED, now, evidence, result_id)
    assert cert is not None
    health = evaluate_health(definition, cert, check, now)
    view = health.as_dict()
    if health.state == MISSING:
        return projection(query, "unverified", CHECK_MISSING, now, evidence, result_id, view)
    if health.state != HEALTHY:
        return projection(
            query, "lapsed", _CHECK_LAPSES.get(health.reason or "", CHECK_ERROR), now, evidence, result_id, view
        )
    if not has_object or not result_id:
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


def detail(evidence: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(evidence, dict) or evidence.get("kind") != KIND or evidence.get("lapsed"):
        return None
    return {
        "certification_id": evidence.get("certification_id"),
        "definition_hash": evidence.get("definition_hash"),
        "compiled_sql": evidence.get("compiled_sql"),
        "params_echo": evidence.get("params_echo"),
        "dependencies": evidence.get("dependencies") or [],
    }
