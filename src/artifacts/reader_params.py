from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from src.artifacts.errors import ArtifactError
from src.semantic.certified_query import (
    HARD_MAX_PARAMETERS,
    CertifiedQueryError,
    ParamSpec,
    bind,
    check_declarations,
    dependency_sql,
    empty_list_reads_all,
    is_list,
    normalize_parameters,
    parse_template,
)

RANGE_NAMES = ("from", "to")
MAX_DAYS_AGO = 36_500
MAX_ENCODED_BYTES = 4096
_RELATIVE_KEYS = ("default", "min", "max")
_TEXT_TYPES = ("string", "string[]")


def today() -> date:
    return datetime.now(UTC).date()


RELATIVE_BOUNDS = {
    "days_ago": (0, MAX_DAYS_AGO),
    "months_ago": (-12, 1200),
    "month_end_ago": (-12, 1200),
    "year_start": (-2, 100),
}
RELATIVE_USAGE = (
    'a date YYYY-MM-DD, "today", {"days_ago": 0..36500}, {"months_ago": -12..1200}, '
    '{"month_end_ago": -12..1200} or {"year_start": -2..100}'
)


def is_relative(value: Any) -> bool:
    return value == "today" or (isinstance(value, dict) and len(value) == 1 and set(value) <= set(RELATIVE_BOUNDS))


def _month_start(day: date, months_back: int) -> date:
    index = day.year * 12 + day.month - 1 - months_back
    return date(index // 12, index % 12 + 1, 1)


def resolve_relative(value: Any, name: str, day: date) -> Any:
    if value == "today":
        return day.isoformat()
    if not isinstance(value, dict):
        return value
    key = next(iter(value)) if len(value) == 1 else None
    bounds = RELATIVE_BOUNDS.get(key) if isinstance(key, str) else None
    offset = value.get(key) if bounds is not None else None
    if bounds is None or type(offset) is not int or not bounds[0] <= offset <= bounds[1]:
        raise CertifiedQueryError("invalid_parameter_value", f"parameter '{name}' takes {RELATIVE_USAGE}")
    if key == "days_ago":
        return (day - timedelta(days=offset)).isoformat()
    if key == "months_ago":
        return _month_start(day, offset).isoformat()
    if key == "month_end_ago":
        return (_month_start(day, offset - 1) - timedelta(days=1)).isoformat()
    return date(day.year - offset, 1, 1).isoformat()


def declared_cap() -> int:
    from app.instance_config import artifacts_limits

    return max(1, min(int(artifacts_limits()["max_parameters_per_query"]), HARD_MAX_PARAMETERS))


def specs(raw: Any, day: date | None = None, *, max_parameters: int = HARD_MAX_PARAMETERS) -> list[ParamSpec]:
    if not isinstance(raw, list):
        raise CertifiedQueryError("invalid_parameter_spec", "parameters must be a list")
    resolved_day = day or today()
    items: list[Any] = []
    for item in raw:
        if isinstance(item, dict):
            item = dict(item)
            if item.get("type") == "date":
                name = str(item.get("name"))
                for key in _RELATIVE_KEYS:
                    if item.get(key) is not None:
                        item[key] = resolve_relative(item[key], name, resolved_day)
            if item.get("default") is not None and "required" not in item:
                item["required"] = False
        items.append(item)
    return normalize_parameters(items, max_parameters=max_parameters, allow_lists=True)


def _members(value: Any) -> tuple[Any, ...]:
    return tuple(value) if isinstance(value, (list, tuple)) else (value,)


def _sendable(spec: ParamSpec, values: tuple[Any, ...]) -> None:
    if spec.type not in _TEXT_TYPES:
        return
    for value in values:
        if isinstance(value, str) and any(char == "\\" or ord(char) < 0x20 or ord(char) == 0x7F for char in value):
            raise CertifiedQueryError(
                "invalid_parameter_value",
                f"parameter '{spec.name}' contains a character readers cannot send: backslash or control character",
            )


def declaration_error(sql: str, raw: Any) -> str | None:
    cap = declared_cap()
    if isinstance(raw, list) and len(raw) > cap:
        return (
            f"at most {cap} parameters are allowed on this instance; an admin can raise "
            f"artifacts.limits.max_parameters_per_query up to {HARD_MAX_PARAMETERS}"
        )
    try:
        declared = specs(raw, max_parameters=cap)
        if not declared:
            return "parameters must declare at least one parameter"
        check_declarations(parse_template(sql), declared)
    except CertifiedQueryError as exc:
        return exc.message
    by_name = {spec.name: spec for spec in declared}
    for spec in declared:
        try:
            _sendable(spec, (*_members(spec.default), *(spec.allowed or ())))
        except CertifiedQueryError as exc:
            return exc.message
        if spec.required:
            return f"parameter '{spec.name}' needs a default, so the published snapshot can run without a reader"
        if spec.type == "date" and spec.minimum is None:
            return f"date parameter '{spec.name}' needs a min, so a reader's range has a lower bound"
    if any(name in by_name for name in RANGE_NAMES) and not all(
        name in by_name and by_name[name].type == "date" for name in RANGE_NAMES
    ):
        return "parameters 'from' and 'to' go together and are both dates"
    if all(name in by_name for name in RANGE_NAMES) and by_name["from"].default > by_name["to"].default:
        return "the default of 'from' is after the default of 'to'"
    return None


def decode(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise _refuse("invalid_parameter_value", "params must be an object of parameter name -> value")
    if len(raw) > HARD_MAX_PARAMETERS:
        raise _refuse("invalid_parameter_value", f"params take at most {HARD_MAX_PARAMETERS} values")
    try:
        encoded = json.dumps(raw, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError):
        raise _refuse("invalid_parameter_value", "params must be JSON values") from None
    if len(encoded.encode("utf-8")) > MAX_ENCODED_BYTES:
        raise _refuse("invalid_parameter_value", f"params are larger than {MAX_ENCODED_BYTES} bytes")
    for key, value in raw.items():
        nested = isinstance(value, list) and any(isinstance(member, (list, dict)) for member in value)
        if nested or (isinstance(value, dict) and not is_relative(value)):
            raise _refuse("invalid_parameter_value", f"parameter '{key}' takes a single value or a flat list")
    return dict(raw)


def _refuse(code: str, message: str) -> ArtifactError:
    return ArtifactError(
        code,
        422,
        message,
        hint="send params as {name: value}; a list parameter takes a JSON array, [] for none; "
        "a date is a YYYY-MM-DD string within the parameter's min and max",
    )


@dataclass(frozen=True)
class Bound:
    sql: str
    values: dict[str, Any]


def bind_entry(query: Any, values: dict[str, Any] | None = None, day: date | None = None) -> Bound:
    resolved_day = day or today()
    try:
        declared = specs(list(query.parameters), resolved_day)
        dates = {spec.name for spec in declared if spec.type == "date"}
        chosen = {
            name: resolve_relative(value, name, resolved_day) if name in dates else value
            for name, value in (values or {}).items()
        }
        bound = bind(query.sql, declared, chosen, portable_strings=True)
        for spec in declared:
            if spec.name in chosen:
                _sendable(spec, _members(bound.values[spec.name]))
    except CertifiedQueryError as exc:
        raise _refuse(exc.code, exc.message) from exc
    if all(name in bound.values for name in RANGE_NAMES) and bound.values["from"] > bound.values["to"]:
        raise _refuse("parameter_out_of_range", "'from' must not be after 'to'")
    return Bound(bound.sql, bound.values)


def default_sql(query: Any) -> str:
    return bind_entry(query).sql


def table_sql(query: Any) -> str:
    return dependency_sql(query.sql)


def projection(query: Any, day: date | None = None) -> list[dict[str, Any]] | None:
    try:
        declared = specs(list(query.parameters), day)
        parsed = parse_template(query.sql)
    except CertifiedQueryError:
        return None
    projected: list[dict[str, Any]] = []
    for spec in declared:
        item = {key: value for key, value in spec.as_dict().items() if key != "required" and value is not None}
        if is_list(spec.type):
            item["all"] = empty_list_reads_all(parsed, spec.name)
        projected.append(item)
    return projected


__all__ = [
    "RANGE_NAMES",
    "Bound",
    "bind_entry",
    "declaration_error",
    "declared_cap",
    "decode",
    "default_sql",
    "projection",
    "specs",
    "table_sql",
]
