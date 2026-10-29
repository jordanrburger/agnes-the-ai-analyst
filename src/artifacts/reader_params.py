from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from src.artifacts.errors import ArtifactError
from src.semantic.certified_query import (
    MAX_PARAMETERS,
    CertifiedQueryError,
    ParamSpec,
    bind,
    check_declarations,
    dependency_sql,
    normalize_parameters,
    parse_template,
)

SWITCH = "artifact_reader_parameters"
RANGE_NAMES = ("from", "to")
MAX_DAYS_AGO = 36_500
MAX_ENCODED_BYTES = 4096
_RELATIVE_KEYS = ("default", "min", "max")


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def require_enabled(status: int = 422) -> None:
    if not enabled():
        raise ArtifactError(
            "feature_disabled", status, "reader parameters for artifact queries are turned off on this instance"
        )


def today() -> date:
    return datetime.now(UTC).date()


def _resolve_relative(value: Any, name: str, day: date) -> Any:
    if value == "today":
        return day.isoformat()
    if isinstance(value, dict):
        offset = value.get("days_ago") if set(value) == {"days_ago"} else None
        if type(offset) is not int or not 0 <= offset <= MAX_DAYS_AGO:
            raise CertifiedQueryError(
                "invalid_parameter_spec",
                f'parameter \'{name}\' takes a date, "today" or {{"days_ago": 0-{MAX_DAYS_AGO}}}',
            )
        return (day - timedelta(days=offset)).isoformat()
    return value


def specs(raw: Any, day: date | None = None) -> list[ParamSpec]:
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
                        item[key] = _resolve_relative(item[key], name, resolved_day)
            if item.get("default") is not None and "required" not in item:
                item["required"] = False
        items.append(item)
    return normalize_parameters(items)


def declaration_error(sql: str, raw: Any) -> str | None:
    try:
        declared = specs(raw)
        if not declared:
            return "parameters must declare at least one parameter"
        check_declarations(parse_template(sql), declared)
    except CertifiedQueryError as exc:
        return exc.message
    by_name = {spec.name: spec for spec in declared}
    for spec in declared:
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
    if len(raw) > MAX_PARAMETERS:
        raise _refuse("invalid_parameter_value", f"params take at most {MAX_PARAMETERS} values")
    try:
        encoded = json.dumps(raw, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError):
        raise _refuse("invalid_parameter_value", "params must be JSON values") from None
    if len(encoded.encode("utf-8")) > MAX_ENCODED_BYTES:
        raise _refuse("invalid_parameter_value", f"params are larger than {MAX_ENCODED_BYTES} bytes")
    for key, value in raw.items():
        if isinstance(value, list) or (isinstance(value, dict) and set(value) != {"days_ago"}):
            raise _refuse("invalid_parameter_value", f"parameter '{key}' takes a single value")
    return dict(raw)


def _refuse(code: str, message: str) -> ArtifactError:
    return ArtifactError(
        code,
        422,
        message,
        hint="send params as {name: value}; a date is a YYYY-MM-DD string within the parameter's min and max",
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
            name: _resolve_relative(value, name, resolved_day) if name in dates else value
            for name, value in (values or {}).items()
        }
        bound = bind(query.sql, declared, chosen)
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
    except CertifiedQueryError:
        return None
    return [
        {key: value for key, value in spec.as_dict().items() if key != "required" and value is not None}
        for spec in declared
    ]


__all__ = [
    "RANGE_NAMES",
    "SWITCH",
    "Bound",
    "bind_entry",
    "declaration_error",
    "decode",
    "default_sql",
    "enabled",
    "projection",
    "require_enabled",
    "specs",
    "table_sql",
]
