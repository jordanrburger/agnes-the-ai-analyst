from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from src.artifacts.errors import ArtifactError
from src.artifacts.queries import Query
from src.semantic.metric_compiler import (
    INT64_MAX,
    INT64_MIN,
    MAX_FILTER_VALUES,
    MAX_STRING_LITERAL_CHARS,
    CompileError,
    _resolve_time_range,
)

MAX_FILTER_KEYS = 8
MAX_ENCODED_BYTES = 4096
MAX_KEY_CHARS = 128
RANGE_KEYS = frozenset({"from", "to", "last_days"})


def _refuse(code: str, message: str, status: int = 422) -> ArtifactError:
    return ArtifactError(
        code, status, message, hint='send typed values: strings, numbers, booleans or {"date": "YYYY-MM-DD"}'
    )


def _decode_value(raw: Any, key: str) -> tuple[str, Any]:
    if raw is None:
        raise _refuse("invalid_filters", f"filter '{key}' must not contain null")
    if isinstance(raw, bool):
        return "bool", raw
    if isinstance(raw, int):
        if not INT64_MIN <= raw <= INT64_MAX:
            raise _refuse("invalid_filters", f"filter '{key}' holds an integer outside the 64-bit range")
        return "int", raw
    if isinstance(raw, float):
        if not math.isfinite(raw):
            raise _refuse("invalid_filters", f"filter '{key}' holds a number that is not finite")
        return "float", raw
    if isinstance(raw, str):
        if "\x00" in raw or len(raw) > MAX_STRING_LITERAL_CHARS:
            raise _refuse("invalid_filters", f"filter '{key}' holds a string that is too long or not text")
        return "str", raw
    if isinstance(raw, dict) and set(raw) == {"date"} and isinstance(raw["date"], str):
        try:
            return "date", date.fromisoformat(raw["date"])
        except ValueError:
            raise _refuse("invalid_filters", f"filter '{key}' holds a date that is not YYYY-MM-DD") from None
    raise _refuse("invalid_filters", f"filter '{key}' holds a value of an unsupported type")


def decode_filters(raw: Any) -> dict[str, tuple[str, list[Any]]]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise _refuse("invalid_filters", "filters must be an object of dimension -> value(s)")
    if len(raw) > MAX_FILTER_KEYS:
        raise _refuse("invalid_filters", f"filters take at most {MAX_FILTER_KEYS} dimensions")
    try:
        encoded = json.dumps(raw, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError):
        raise _refuse("invalid_filters", "filters must be JSON values") from None
    if len(encoded.encode("utf-8")) > MAX_ENCODED_BYTES:
        raise _refuse("invalid_filters", f"filters are larger than {MAX_ENCODED_BYTES} bytes")
    out: dict[str, tuple[str, list[Any]]] = {}
    for key in sorted(raw):
        if not isinstance(key, str) or not key or len(key) > MAX_KEY_CHARS:
            raise _refuse("invalid_filters", "a filter key must be a dimension name")
        value = raw[key]
        items = value if isinstance(value, list) else [value]
        if not 1 <= len(items) <= MAX_FILTER_VALUES:
            raise _refuse("invalid_filters", f"filter '{key}' takes 1 to {MAX_FILTER_VALUES} values")
        decoded = [_decode_value(item, key) for item in items]
        kinds = {kind for kind, _ in decoded}
        if len(kinds) != 1:
            raise _refuse("invalid_filters", f"filter '{key}' mixes value types")
        values = sorted((v for _, v in decoded))
        if len(set(values)) != len(values):
            raise _refuse("invalid_filters", f"filter '{key}' repeats a value")
        out[key] = (kinds.pop(), values)
    return out


def decode_time_range(raw: Any) -> tuple[date, date] | None:
    if raw is None:
        return None
    if not isinstance(raw, dict) or not raw or not set(raw) <= RANGE_KEYS:
        raise _refuse("invalid_time_range", "time_range takes {from, to} or {last_days}")
    try:
        return _resolve_time_range(raw, _today())
    except CompileError as exc:
        raise _refuse("invalid_time_range", exc.message) from exc


def _today() -> date:
    from datetime import UTC, datetime

    return datetime.now(UTC).date()


def _typed_fixed(values: Any) -> set[tuple[str, Any]]:
    items = values if isinstance(values, list) else [values]
    out: set[tuple[str, Any]] = set()
    for item in items:
        if isinstance(item, bool):
            out.add(("bool", item))
        elif isinstance(item, int):
            out.add(("int", item))
        elif isinstance(item, float):
            out.add(("float", item))
        elif isinstance(item, str):
            out.add(("str", item))
    return out


@dataclass(frozen=True)
class Effective:
    query: Query
    empty_keys: tuple[str, ...]
    material: dict[str, Any]


def _material_value(kind: str, value: Any) -> list[Any]:
    return [kind, value.isoformat() if kind == "date" else value]


def apply(
    query: Query,
    filters: dict[str, tuple[str, list[Any]]],
    reader_range: tuple[date, date] | None,
    *,
    allowed_keys: frozenset[str],
    allow_range: bool,
) -> Effective:
    metric = dict(query.metric or {})
    unknown = sorted(set(filters) - allowed_keys)
    if unknown:
        raise ArtifactError(
            "filter_not_allowed",
            403,
            f"readers may not filter this entry by: {', '.join(unknown)}",
            hint="allowed: " + (", ".join(sorted(allowed_keys)) or "nothing"),
        )
    if reader_range is not None and not allow_range:
        raise ArtifactError("time_range_not_allowed", 403, "readers may not change the time range of this entry")
    fixed = dict(metric.get("filters") or {})
    merged = dict(fixed)
    empty: list[str] = []
    material_filters: dict[str, Any] = {}
    for key, (kind, values) in filters.items():
        if key in fixed:
            allowed = _typed_fixed(fixed[key])
            values = [v for v in values if (kind, v) in allowed]
        if not values:
            empty.append(key)
            merged.pop(key, None)
            material_filters[key] = []
        else:
            merged[key] = list(values)
            material_filters[key] = [_material_value(kind, v) for v in values]
    try:
        entry_start, entry_end = _resolve_time_range(metric.get("time_range"), _today())
    except CompileError as exc:
        raise _refuse("invalid_time_range", exc.message) from exc
    start, end = entry_start, entry_end
    if reader_range is not None:
        start, end = reader_range
        if start < entry_start or end > entry_end:
            raise ArtifactError(
                "time_range_outside_entry",
                422,
                f"the range must lie within {entry_start.isoformat()} and {entry_end.isoformat()}",
            )
    time_range = {"from": start.isoformat(), "to": end.isoformat()}
    derived = replace(query, metric={**metric, "filters": merged, "time_range": time_range})
    return Effective(
        derived,
        tuple(sorted(empty)),
        {"filters": material_filters, "time_range": time_range},
    )


def run_key(parts: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()
