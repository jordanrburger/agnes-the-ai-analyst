from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

from src.artifacts import certified_entries, verified_metrics

FILTERED_INDEX_PREFIX = "artfr-r"
VIEWER_INDEX_PREFIX = "artvr-r"
INTERNAL_FIELDS = ("evidence", "binding", "execution_scope")


def new_result_id() -> str:
    return uuid4().hex


def execution_scope(row_scope: Any) -> dict[str, Any]:
    tables = list(row_scope.get("policied_tables") or []) if isinstance(row_scope, dict) else []
    return {"scoped": bool(tables), "tables": tables}


def credential_scope(user: dict | None) -> str:
    keys = ("token_type", "pat_kind", "pat_scope")
    material = json.dumps([str((user or {}).get(k) or "") for k in keys])
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]


def invalid_time_count(resolution: Any, run: Callable[[str], Any]) -> int | None:
    if isinstance(resolution, certified_entries.Resolution):
        return 0
    return verified_metrics.invalid_time_value_count(resolution, run)


def run_evidence(
    resolution: Any,
    dependencies: list[dict[str, Any]],
    clock: datetime,
    identity_user_id: str | None,
    scope: dict[str, Any] | None,
    invalid_time_count: int | None = 0,
) -> dict[str, Any]:
    if isinstance(resolution, certified_entries.Resolution):
        evidence = certified_entries.build_evidence(resolution, dependencies, clock, identity_user_id)
    else:
        evidence = verified_metrics.build_evidence(resolution, dependencies, clock, invalid_time_count)
    evidence["execution_scope"] = scope
    return evidence


def result_core(
    result: Any,
    *,
    clock: datetime,
    ttl_s: int,
    evidence: dict[str, Any] | None,
    scope: dict[str, Any],
) -> dict[str, Any]:
    return {
        "columns": list(result.columns),
        "rows": [list(row) for row in result.rows],
        "row_count": len(result.rows),
        "truncated": bool(result.truncated),
        "computed_at": clock.isoformat(),
        "expires_at": (clock + timedelta(seconds=ttl_s)).isoformat(),
        "result_id": new_result_id(),
        "evidence": evidence,
        "execution_scope": scope,
    }


class ResultIndex:
    def __init__(self, cache: Any, prefix: str) -> None:
        self.cache = cache
        self.prefix = prefix

    def _key(self, result_id: str) -> str:
        return f"{self.prefix}:{result_id}"

    def put(self, result_id: str, locator: str, ttl_s: int) -> None:
        self.cache.kv_set(self._key(result_id), locator, ttl_s=max(1, int(ttl_s)))

    def get(self, result_id: str) -> str | None:
        return self.cache.kv_get(self._key(str(result_id)))


def public_entry(entry: Any) -> Any:
    if not isinstance(entry, dict):
        return entry
    return {k: v for k, v in entry.items() if k not in INTERNAL_FIELDS}
