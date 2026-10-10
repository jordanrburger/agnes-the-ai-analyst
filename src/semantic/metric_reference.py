from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Any

from src.repositories import metric_reference_links_repo
from src.semantic import certified_result as results
from src.semantic.certified_query import CertifiedQueryError
from src.semantic.metric_compiler import MAX_LAST_DAYS

STATE_OK = "ok"
STATE_LAPSED = "lapsed"
VALUE_COLUMN = "value"
_REQUEST_KEYS = frozenset({"from", "to", "filters", "dimensions", "grain"})


class ReferenceInvalid(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


def _iso_date(raw: Any, key: str) -> date:
    if isinstance(raw, str):
        try:
            return date.fromisoformat(raw)
        except ValueError:
            pass
    raise ReferenceInvalid("invalid_reference_request", f"'{key}' must be an ISO date")


def normalize_reference_request(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ReferenceInvalid("invalid_reference_request", "reference_request must be an object")
    unknown = sorted(set(raw) - _REQUEST_KEYS)
    if unknown:
        raise ReferenceInvalid("invalid_reference_request", f"unknown key(s): {', '.join(unknown)}")
    start = _iso_date(raw.get("from"), "from")
    end = _iso_date(raw.get("to"), "to")
    if not start < end:
        raise ReferenceInvalid("invalid_reference_request", "'from' must be before 'to'; the period is half-open")
    if (end - start).days > MAX_LAST_DAYS:
        raise ReferenceInvalid("invalid_reference_request", f"the period spans more than {MAX_LAST_DAYS} days")
    if raw.get("dimensions"):
        raise ReferenceInvalid("reference_not_scalar", "a reference compares one value; dimensions must be empty")
    if raw.get("grain") is not None:
        raise ReferenceInvalid("reference_not_scalar", "a reference compares one value; grain must be null")
    filters = raw.get("filters") or {}
    if not isinstance(filters, dict):
        raise ReferenceInvalid("invalid_reference_request", "filters must be an object")
    for name, value in filters.items():
        items = value if isinstance(value, list) else [value]
        if not items or any(isinstance(i, (dict, list)) or i is None for i in items):
            raise ReferenceInvalid("invalid_reference_request", f"filter '{name}' takes scalar values")
    return {
        "from": start.isoformat(),
        "to": end.isoformat(),
        "filters": {name: filters[name] for name in sorted(filters)},
        "dimensions": [],
        "grain": None,
    }


def request_hash(normalized: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(normalized, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def compile_request(normalized: dict[str, Any]) -> dict[str, Any]:
    return {
        "time_range": {"from": normalized["from"], "to": normalized["to"]},
        "filters": normalized["filters"],
        "dimensions": [],
        "grain": None,
    }


def _value_table(table: results.Tabular, code: str) -> results.Tabular:
    if VALUE_COLUMN not in table.columns:
        raise ReferenceInvalid(code, f"a reference result needs a '{VALUE_COLUMN}' column")
    index = table.columns.index(VALUE_COLUMN)
    return results.Tabular([VALUE_COLUMN], [[row[index]] for row in table.rows])


def compare_scalar(expected_result: Any, tolerance: Any, actual: results.Tabular) -> results.Comparison:
    try:
        expected = results.normalize_expected(expected_result)
        parsed = results.parse_tolerance(tolerance)
    except CertifiedQueryError as exc:
        raise ReferenceInvalid(exc.code, exc.message) from None
    if len(expected.rows) > 1:
        raise ReferenceInvalid("reference_not_scalar", "the certified expected result has more than one row")
    return results.compare(
        _value_table(expected, "reference_not_scalar"),
        _value_table(actual, "reference_not_scalar"),
        ordered=True,
        tolerance=parsed,
    )


def certification_is_current(query: dict[str, Any] | None, cert: dict[str, Any] | None) -> bool:
    return (
        query is not None
        and cert is not None
        and cert["definition_hash"] == query["definition_hash"]
        and cert["reference_owner_user_id"] == query.get("owner_user_id")
    )


def lapse_reason(link: dict[str, Any], inputs: dict[str, Any]) -> str | None:
    query, cert = inputs["query"], inputs["certification"]
    if query is None:
        return "query_deleted"
    if cert is None:
        return "certification_revoked"
    if not certification_is_current(query, cert):
        return "certification_stale"
    if cert.get("check_status") in ("mismatch", "error"):
        return "daily_check_failed"
    if cert["id"] != link["certification_id"]:
        return "certification_replaced"
    return None


def reference_block(metric_id: str) -> dict[str, Any] | None:
    repo = metric_reference_links_repo()
    link = repo.get(metric_id)
    if link is None:
        return None
    inputs = repo.lapse_inputs(link["certified_query_id"])
    reason = lapse_reason(link, inputs)
    query = inputs["query"]
    return {
        "state": STATE_LAPSED if reason else STATE_OK,
        "reason": reason,
        "certified_query_id": link["certified_query_id"],
        "certified_query_slug": query["slug"] if query else None,
        "certification_id": link["certification_id"],
        "reference_request": link["reference_request"],
        "last_comparison": link["last_comparison"],
        "last_compared_at": link["last_compared_at"].isoformat() if link["last_compared_at"] else None,
    }
