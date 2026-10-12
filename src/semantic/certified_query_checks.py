from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from src.semantic import certified_query as binder
from src.semantic import certified_result as results
from src.semantic.certified_query import CertifiedQueryError

logger = logging.getLogger(__name__)

JOB_KIND = "certified-queries-check"
OVERDUE_AFTER = timedelta(hours=26)
STATUS_OK = "ok"
STATUS_MISMATCH = "mismatch"
STATUS_ERROR = "error"
HEALTHY = "healthy"
MISSING = "missing"
LAPSED = "lapsed"
NOTIFICATION_KIND = "certified_query_check"
DEFAULT_CHECK_TIME = "02:30"
_CHECK_TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def normalize_check_time(value: Any) -> str:
    if not isinstance(value, str) or not _CHECK_TIME.match(value.strip()):
        raise ValueError("certified_queries.check_time must be a daily time as HH:MM (00:00 to 23:59)")
    return value.strip()


def check_schedule() -> str:
    from app.instance_config import get_value

    raw = get_value("certified_queries", "check_time", default=DEFAULT_CHECK_TIME)
    try:
        return f"daily {normalize_check_time(raw)}"
    except ValueError:
        logger.warning("certified_queries.check_time %r is not HH:MM; using %s", raw, DEFAULT_CHECK_TIME)
        return f"daily {DEFAULT_CHECK_TIME}"


def _scheduler_last_run() -> str | None:
    import json
    import os
    from pathlib import Path

    marker = Path(os.environ.get("DATA_DIR", "/data")) / "state" / "scheduler_last_run.json"
    try:
        value = json.loads(marker.read_text()).get(JOB_KIND)
    except (OSError, ValueError, AttributeError):
        return None
    return value if isinstance(value, str) and value else None


def next_scheduled_sweep(query_id: str, now: datetime) -> datetime | None:
    from src.repositories import certified_queries_repo
    from src.scheduler import next_due_at

    if query_id not in certified_queries_repo().in_use_query_ids():
        return None
    return next_due_at(check_schedule(), _scheduler_last_run(), now=_aware(now))


@dataclass(frozen=True)
class Health:
    state: str
    reason: str | None = None
    status: str | None = None
    last_check_at: datetime | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "health": self.state,
            "reason": self.reason,
            "status": self.status,
            "last_check_at": self.last_check_at,
        }


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def evaluate_health(
    query: dict[str, Any] | None,
    cert: dict[str, Any],
    check: dict[str, Any] | None,
    now: datetime,
    *,
    superseded: bool = False,
) -> Health:
    status = check["status"] if check else None
    at = check["last_check_at"] if check else None
    if cert.get("revoked_at") is not None or query is None:
        return Health(LAPSED, "revoked", status, at)
    if (
        superseded
        or cert["definition_hash"] != query["definition_hash"]
        or cert["reference_owner_user_id"] != query.get("owner_user_id")
    ):
        return Health(LAPSED, "stale", status, at)
    if check is None:
        return Health(MISSING, None, None, None)
    if status in (STATUS_MISMATCH, STATUS_ERROR):
        return Health(LAPSED, status, status, at)
    if _aware(now) - _aware(check["last_check_at"]) > OVERDUE_AFTER:
        return Health(LAPSED, "overdue", status, at)
    return Health(HEALTHY, None, status, at)


def certification_health(certification_id: str, now: datetime | None = None) -> Health:
    from src.repositories import certified_queries_repo

    repo = certified_queries_repo()
    cert = repo.get_certification(certification_id)
    if cert is None:
        return Health(MISSING)
    query = repo.get(cert["certified_query_id"])
    newest = repo.newest_active_certifications([cert["certified_query_id"]]).get(cert["certified_query_id"])
    superseded = newest is not None and newest["id"] != cert["id"]
    return evaluate_health(
        query, cert, repo.get_check(certification_id), now or datetime.now(UTC), superseded=superseded
    )


def checkable_certification_ids() -> list[str]:
    from src.repositories import certified_queries_repo

    repo = certified_queries_repo()
    query_ids = repo.in_use_query_ids()
    certs = repo.newest_active_certifications(query_ids)
    return [certs[q]["id"] for q in query_ids if q in certs]


def enqueue_check(certification_id: str) -> dict[str, Any]:
    from src.repositories import jobs_repo

    job = jobs_repo().enqueue(
        JOB_KIND,
        {"certification_id": certification_id},
        idempotency_key=f"{JOB_KIND}:{certification_id}",
    )
    return job or {}


def _error(reason: str, **extra: Any) -> tuple[str, dict[str, Any]]:
    return STATUS_ERROR, {"reason": reason, **extra}


def _execute(query: dict[str, Any], cert: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    from fastapi import HTTPException

    from app.api.certified_queries import EXECUTION_TIMEOUT_S
    from app.api.query import run_catalog_query
    from src.artifacts.queries import InvalidQueries, validate_manifest
    from src.repositories import table_registry_repo, users_repo

    owner = users_repo().get_by_id(cert["reference_owner_user_id"])
    if owner is None or owner.get("active") is False:
        return _error("owner_unavailable")
    try:
        specs = binder.normalize_parameters(query["parameters"])
        template = binder.parse_template(query["sql"])
        bound = binder.bind(query["sql"], specs, cert["reference_params"])
        expected = results.normalize_expected(cert["expected_result"])
        tolerance = results.parse_tolerance(cert["tolerance"])
    except CertifiedQueryError as exc:
        return _error("invalid_definition", code=exc.code)
    try:
        validate_manifest(
            [{"name": "certified_query", "sql": bound.sql}], remote_allowed=False, catalog=table_registry_repo()
        )
    except InvalidQueries:
        return _error("invalid_sql")
    try:
        outcome = run_catalog_query(
            bound.sql,
            user=owner,
            max_rows=results.MAX_ROWS,
            timeout_s=EXECUTION_TIMEOUT_S,
            shared_identity=False,
        )
    except HTTPException as exc:
        if exc.status_code in (401, 403):
            return _error("authorization", http_status=exc.status_code)
        return _error("execution_failed", http_status=exc.status_code)
    except Exception:
        logger.warning("certified query check: execution failed", exc_info=True)
        return _error("execution_failed")
    if outcome.truncated:
        return _error("result_too_large")
    try:
        actual = results.normalize_actual([str(c) for c in outcome.columns], outcome.rows)
        comparison = results.compare(expected, actual, ordered=template.ordered, tolerance=tolerance)
    except CertifiedQueryError as exc:
        return _error("invalid_result", code=exc.code)
    if comparison.match:
        return STATUS_OK, None
    diff = comparison.diff or {}
    return STATUS_MISMATCH, {
        key: diff[key]
        for key in ("kind", "expected_rows", "actual_rows", "mismatched_rows", "missing_count", "unexpected_count")
        if key in diff
    }


def _notify(query: dict[str, Any], cert: dict[str, Any], status: str, previous: str | None, at: datetime) -> bool:
    owner_id = query.get("owner_user_id")
    if owner_id is None:
        return False
    if status == STATUS_OK:
        if previous not in (STATUS_MISMATCH, STATUS_ERROR):
            return False
        title = f"Certified query '{query['title']}' is passing its check again"
    elif previous == status:
        return False
    else:
        verb = "no longer matches its reference result" if status == STATUS_MISMATCH else "could not be checked"
        title = f"Certified query '{query['title']}' {verb}"
    from app.notifications import publish_notification

    publish_notification(
        owner_id,
        {
            "kind": NOTIFICATION_KIND,
            "title": title,
            "event_key": f"{NOTIFICATION_KIND}:{cert['id']}:{status}:{int(at.timestamp())}",
            "target_type": "certified_query",
            "target_id": query["id"],
        },
    )
    return True


def run_check(certification_id: str, now: datetime | None = None) -> dict[str, Any]:
    from src.repositories import certified_queries_repo

    started = _aware(now or datetime.now(UTC))
    repo = certified_queries_repo()
    cert = repo.get_certification(certification_id)
    query = repo.get(cert["certified_query_id"]) if cert else None
    if cert is None or query is None:
        return {"status": "skipped", "reason": "not_current"}
    status, detail = _execute(query, cert)
    outcome = repo.record_check(certification_id, started, status, detail)
    if not outcome["recorded"]:
        return {"status": "skipped", "reason": outcome["reason"]}
    notified = False
    try:
        notified = _notify(query, cert, status, outcome["previous_status"], started)
    except Exception:
        logger.warning("certified query check: notification failed", exc_info=True)
    return {"status": status, "notified": notified}
