from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

PAIR_LEASE = "artifacts-prepare-pair:one-at-a-time"
PAIR_LEASE_S = 900
BUSY_RETRY_S = 60

_RESULT_KEYS = frozenset(
    {
        "status",
        "reason",
        "error_code",
        "duration_ms",
        "calls",
        "queries",
        "enqueued",
        "capacity",
        "inactive",
        "expired",
        "withdrawn",
    }
)


def allowed_result(result: dict[str, Any]) -> dict[str, Any]:
    kept: dict[str, Any] = {}
    for key, value in result.items():
        if key not in _RESULT_KEYS:
            continue
        if isinstance(value, bool) or value is None or isinstance(value, int):
            kept[key] = value
        elif isinstance(value, str) and len(value) <= 64 and value.replace("_", "").isalnum():
            kept[key] = value
    return kept


def _available() -> str | None:
    from app.instance_config import artifacts_config
    from src.repositories import use_pg

    if not use_pg():
        return "requires_postgres_backend"
    if not artifacts_config().get("enabled"):
        return "artifacts_disabled"
    return None


def run_prepare(payload: dict) -> dict:
    reason = _available()
    if reason is not None:
        return {"status": "skipped", "reason": reason}
    from src.artifacts import prepared_numbers

    return allowed_result(prepared_numbers.schedule())


def run_prepare_pair(payload: dict) -> Any:
    reason = _available()
    if reason is not None:
        return {"status": "skipped", "reason": reason}
    from src.artifacts import prepared_numbers

    try:
        generation = int(payload.get("generation"))
    except (TypeError, ValueError):
        return {"status": "skipped", "error_code": "invalid_payload"}
    artifact_id = str(payload.get("artifact_id") or "")
    user_id = str(payload.get("user_id") or "")
    day = str(payload.get("day") or "")
    if not artifact_id or not user_id or not day:
        return {"status": "skipped", "error_code": "invalid_payload"}
    inside, today, _zone = prepared_numbers.window(datetime.now(UTC))
    if not inside or today != day:
        return {"status": "skipped", "error_code": "outside_window"}
    from app.coordination.factory import coordination
    from app.worker.registry import Deferred

    store = coordination()
    holder = uuid4().hex
    if not store.lease_acquire(PAIR_LEASE, holder, ttl_s=PAIR_LEASE_S):
        return Deferred(run_after=datetime.now(UTC) + timedelta(seconds=BUSY_RETRY_S))
    try:
        return allowed_result(prepared_numbers.prepare(artifact_id, user_id, generation, day=day))
    finally:
        store.lease_release(PAIR_LEASE, holder)
