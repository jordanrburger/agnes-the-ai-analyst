from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

import sqlglot
from sqlglot import exp

from src.semantic.metric_contract import normalize_contract
from src.sql_ident import quote_ident

TABLE_ALIAS = "t"
MAX_FILTER_VALUES = 100
MAX_LAST_DAYS = 3660
MAX_STRING_LITERAL_CHARS = 1000
INT64_MIN = -(2**63)
INT64_MAX = 2**63 - 1

_REQUEST_KEYS = frozenset({"dimensions", "filters", "time_range", "grain"})


class CompileError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True)
class CompiledQuery:
    sql: str
    params_echo: dict[str, Any] = field(default_factory=dict)


def literal(value: Any) -> str:
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        if not INT64_MIN <= value <= INT64_MAX:
            raise CompileError("literal_out_of_range", "integer literal is outside the 64-bit range")
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise CompileError("literal_not_finite", "float literal must be finite")
        return repr(value)
    if type(value) is date:
        return f"DATE '{value.isoformat()}'"
    if isinstance(value, str):
        if "\x00" in value:
            raise CompileError("literal_nul", "string literal contains a NUL character")
        if len(value) > MAX_STRING_LITERAL_CHARS:
            raise CompileError("literal_too_long", f"string literal exceeds {MAX_STRING_LITERAL_CHARS} characters")
        return "'" + value.replace("'", "''") + "'"
    raise CompileError("literal_type", f"unsupported literal type {type(value).__name__}")


def _qualified_sql(text: str) -> str:
    node = sqlglot.parse_one(text, read="duckdb")
    for column in node.find_all(exp.Column):
        column.set("table", exp.to_identifier(TABLE_ALIAS))
    return node.sql(dialect="duckdb", identify=True, comments=False)


def _time_expression(contract: dict[str, Any]) -> str:
    column = f"{TABLE_ALIAS}.{quote_ident(contract['time_column'])}"
    cast = contract.get("time_column_cast")
    if cast:
        return f"TRY_CAST({column} AS {cast})"
    return column


def compile_invalid_time_check(
    contract: dict[str, Any], *, relation: str | None = None, filters: dict[str, list[Any]] | None = None
) -> str | None:
    contract = normalize_contract(contract)
    cast = contract.get("time_column_cast")
    if not cast:
        return None
    column = f"{TABLE_ALIAS}.{quote_ident(contract['time_column'])}"
    conditions = [f"({_qualified_sql(predicate)})" for predicate in contract["required_predicates"]]
    allowed = set(contract["dimensions"])
    given = filters or {}
    for name, values in _compile_filters({k: v for k, v in given.items() if v} or None, allowed):
        target = f"{TABLE_ALIAS}.{quote_ident(name)}"
        if len(values) == 1:
            conditions.append(f"{target} = {literal(values[0])}")
        else:
            conditions.append(f"{target} IN ({', '.join(literal(v) for v in values)})")
    if any(not values for values in given.values()):
        conditions.append("FALSE")
    conditions.append(f"{column} IS NOT NULL")
    conditions.append(f"TRY_CAST({column} AS {cast}) IS NULL")
    source = quote_ident(relation if relation is not None else contract["table"])
    return f"SELECT COUNT(*) AS {quote_ident('value')} FROM {source} AS {TABLE_ALIAS} WHERE {' AND '.join(conditions)}"


def _as_date(value: Any, key: str) -> date:
    if type(value) is date:
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise CompileError("invalid_time_range", f"time_range.{key} must be an ISO date")


def _resolve_time_range(raw: Any, today: date) -> tuple[date, date]:
    if not isinstance(raw, dict) or not raw:
        raise CompileError("time_range_required", "time_range is required")
    keys = set(raw)
    if keys == {"last_days"}:
        days = raw["last_days"]
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= MAX_LAST_DAYS:
            raise CompileError("invalid_time_range", f"last_days must be an integer from 1 to {MAX_LAST_DAYS}")
        return today - timedelta(days=days), today
    if keys == {"from", "to"}:
        start = _as_date(raw["from"], "from")
        end = _as_date(raw["to"], "to")
        if not start < end:
            raise CompileError("invalid_time_range", "time_range.from must be before time_range.to")
        if (end - start).days > MAX_LAST_DAYS:
            raise CompileError("invalid_time_range", f"time_range spans more than {MAX_LAST_DAYS} days")
        return start, end
    raise CompileError("invalid_time_range", "time_range takes either {from, to} or {last_days}")


def _compile_filters(raw: Any, allowed: set[str]) -> list[tuple[str, list[Any]]]:
    if raw is None:
        return []
    if not isinstance(raw, dict):
        raise CompileError("invalid_filters", "filters must be an object")
    out: list[tuple[str, list[Any]]] = []
    for key in sorted(raw):
        if key not in allowed:
            raise CompileError("filter_not_allowed", f"'{key}' is not a filterable dimension of this metric")
        value = raw[key]
        values = value if isinstance(value, list) else [value]
        if not 1 <= len(values) <= MAX_FILTER_VALUES:
            raise CompileError("invalid_filter_values", f"filter '{key}' takes 1 to {MAX_FILTER_VALUES} values")
        for item in values:
            literal(item)
        out.append((key, values))
    return out


def _echo_value(value: Any) -> Any:
    return value.isoformat() if type(value) is date else value


def compile_metric_request(
    contract: dict[str, Any],
    request: dict[str, Any],
    *,
    today: date,
    relation: str | None = None,
    empty_filter_keys: tuple[str, ...] = (),
) -> CompiledQuery:
    if not isinstance(request, dict):
        raise CompileError("invalid_request", "request must be an object")
    unknown = sorted(set(request) - _REQUEST_KEYS)
    if unknown:
        raise CompileError("unknown_request_key", f"unknown request key(s): {', '.join(unknown)}")

    contract = normalize_contract(contract)
    allowed_dimensions = set(contract["dimensions"])

    dimensions = request.get("dimensions") or []
    if not isinstance(dimensions, list) or any(not isinstance(d, str) for d in dimensions):
        raise CompileError("invalid_dimensions", "dimensions must be a list of names")
    if len(set(dimensions)) != len(dimensions):
        raise CompileError("invalid_dimensions", "dimensions must be unique")
    for name in dimensions:
        if name not in allowed_dimensions:
            raise CompileError("dimension_not_allowed", f"'{name}' is not a breakdown dimension of this metric")

    filters = _compile_filters(request.get("filters"), allowed_dimensions)
    for key in empty_filter_keys:
        if key not in allowed_dimensions:
            raise CompileError("filter_not_allowed", f"'{key}' is not a filterable dimension of this metric")

    grain = request.get("grain")
    if grain is not None and grain not in contract["grains"]:
        raise CompileError("grain_not_allowed", f"grain {grain!r} is not allowed for this metric")

    start, end = _resolve_time_range(request.get("time_range"), today)

    time_column = _time_expression(contract)
    select: list[str] = []
    if grain is not None:
        select.append(f"date_trunc('{grain}', {time_column}) AS {quote_ident('period')}")
    for name in dimensions:
        select.append(f"{TABLE_ALIAS}.{quote_ident(name)} AS {quote_ident(name)}")
    select.append(f"({_qualified_sql(contract['aggregate'])}) AS {quote_ident('value')}")

    conditions = [f"({_qualified_sql(predicate)})" for predicate in contract["required_predicates"]]
    for name, values in filters:
        column = f"{TABLE_ALIAS}.{quote_ident(name)}"
        if len(values) == 1:
            conditions.append(f"{column} = {literal(values[0])}")
        else:
            conditions.append(f"{column} IN ({', '.join(literal(v) for v in values)})")
    if empty_filter_keys:
        conditions.append("FALSE")
    conditions.append(f"{time_column} >= {literal(start)}")
    conditions.append(f"{time_column} < {literal(end)}")

    source = quote_ident(relation if relation is not None else contract["table"])
    sql = f"SELECT {', '.join(select)} FROM {source} AS {TABLE_ALIAS} WHERE {' AND '.join(conditions)}"
    group_count = len(select) - 1
    if group_count:
        positions = ", ".join(str(i) for i in range(1, group_count + 1))
        sql += f" GROUP BY {positions} ORDER BY {positions}"
    elif empty_filter_keys:
        sql += " HAVING FALSE"

    echo = {
        "table": contract["table"],
        "dimensions": list(dimensions),
        "filters": {
            **{name: [_echo_value(v) for v in values] for name, values in filters},
            **{key: [] for key in empty_filter_keys},
        },
        "time_range": {"from": start.isoformat(), "to": end.isoformat()},
        "grain": grain,
    }
    return CompiledQuery(sql=sql, params_echo=echo)
