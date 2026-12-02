from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import sqlglot
from sqlglot import exp

from src.sql_ident import quote_ident

_SLACK = timedelta(days=2)
_MAX_IN_VALUES = 1000
_SAFE_TEXT_RE = re.compile(r"^[^\x00%]{1,500}$")
_TIME_TYPES = frozenset({"timestamp without time zone", "timestamp with time zone", "date"})
_TEXT_TYPES = frozenset({"text", "character varying"})
_UNIT_SECONDS = {
    "microsecond": (1e-6, 1e-6),
    "millisecond": (1e-3, 1e-3),
    "second": (1, 1),
    "minute": (60, 60),
    "hour": (3600, 3600),
    "day": (86400, 86400),
    "week": (7 * 86400, 7 * 86400),
    "month": (28 * 86400, 31 * 86400),
    "year": (365 * 86400, 366 * 86400),
}
_UNIT_ALIASES = {
    "us": "microsecond",
    "ms": "millisecond",
    "s": "second",
    "sec": "second",
    "m": "minute",
    "min": "minute",
    "h": "hour",
    "hr": "hour",
    "d": "day",
    "w": "week",
    "mon": "month",
    "y": "year",
    "yr": "year",
}
_INTERVAL_TEXT_RE = re.compile(r"^\s*([+-]?\d+)\s*([A-Za-z]+)?\s*$")
_NOW_FUNCTIONS = frozenset({"now", "get_current_timestamp", "transaction_timestamp", "current_localtimestamp"})
_TODAY_FUNCTIONS = frozenset({"today"})
_COMPARISONS: dict[type[exp.Expression], str] = {exp.EQ: "=", exp.GT: ">", exp.GTE: ">=", exp.LT: "<", exp.LTE: "<="}
_PLAIN_JOIN_KINDS = frozenset({"INNER", "OUTER", "CROSS"})
_FLIPPED = {"=": "=", ">": "<", ">=": "<=", "<": ">", "<=": ">="}


@dataclass(frozen=True)
class TimeBound:
    column: str
    low: datetime | None
    high: datetime | None


@dataclass(frozen=True)
class TextIn:
    column: str
    values: tuple[str, ...]


Pushed = TimeBound | TextIn


class _NotPushable(Exception):
    pass


def pushable_filters(sql: str, table_ids: Iterable[str], stripped_sql: str) -> dict[str, tuple[Pushed, ...]]:
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except (sqlglot.errors.SqlglotError, ValueError, RecursionError):
        return {}
    if tree is None or tree.find(exp.TableSample) is not None:
        return {}
    cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    tables = list(tree.find_all(exp.Table))
    columns = list(tree.find_all(exp.Column))
    found: dict[str, tuple[Pushed, ...]] = {}
    for table_id in table_ids:
        name = table_id.lower()
        if name in cte_names:
            continue
        named = [table for table in tables if table.name.lower() == name]
        if len(named) != 1:
            continue
        qualified_columns = sum(1 for column in columns if column.table.lower() == name)
        if _word_occurrences(stripped_sql, name) != 1 + qualified_columns:
            continue
        try:
            pushed = _filters_on(named[0])
        except (_NotPushable, OverflowError, ValueError):
            continue
        if pushed:
            found[table_id] = pushed
    return found


def _word_occurrences(text: str, word: str) -> int:
    return len(re.findall(rf"(?<![A-Za-z0-9_$]){re.escape(word)}(?![A-Za-z0-9_$])", text, flags=re.IGNORECASE))


def _filters_on(table: exp.Table) -> tuple[Pushed, ...]:
    if set(key for key, value in table.args.items() if value) - {"this", "alias"}:
        return ()
    alias = table.args.get("alias")
    if alias is not None and alias.args.get("columns"):
        return ()
    holder = table.parent
    select = holder.parent if isinstance(holder, (exp.From, exp.Join)) else None
    if not isinstance(select, exp.Select) or table.arg_key != "this":
        return ()
    if not all(_plain_join(join) for join in select.args.get("joins") or ()):
        return ()
    where = select.args.get("where")
    if where is None:
        return ()
    sole = isinstance(holder, exp.From) and not select.args.get("joins")
    output_names = {expression.alias.lower() for expression in select.expressions if expression.alias}
    owner = table.alias_or_name.lower()
    pushed = []
    for conjunct in _conjuncts(where.this):
        try:
            item = _pushed_conjunct(conjunct, owner, sole, output_names)
        except (_NotPushable, OverflowError, ValueError):
            continue
        if item is not None:
            pushed.append(item)
    return tuple(pushed)


def _plain_join(join: exp.Join) -> bool:
    return not join.args.get("method") and (join.args.get("kind") or "INNER").upper() in _PLAIN_JOIN_KINDS


def _conjuncts(node: exp.Expression) -> list[exp.Expression]:
    while isinstance(node, exp.Paren):
        node = node.this
    if isinstance(node, exp.And):
        return _conjuncts(node.this) + _conjuncts(node.expression)
    return [node]


def _owned_column(node: exp.Expression, owner: str, sole: bool, output_names: set[str]) -> str | None:
    if not isinstance(node, exp.Column) or node.args.get("db") or node.args.get("catalog"):
        return None
    if not isinstance(node.this, exp.Identifier):
        return None
    name = node.name.lower()
    qualifier = node.table.lower()
    if qualifier:
        return name if qualifier == owner else None
    return name if sole and name not in output_names else None


def _pushed_conjunct(node: exp.Expression, owner: str, sole: bool, output_names: set[str]) -> Pushed | None:
    if isinstance(node, exp.Between):
        column = _owned_column(node.this, owner, sole, output_names)
        if column is None:
            return None
        low, _ = _time_range(node.args["low"])
        _, high = _time_range(node.args["high"])
        return TimeBound(column, low - _SLACK, high + _SLACK)
    if isinstance(node, exp.In):
        column = _owned_column(node.this, owner, sole, output_names)
        if column is None or node.args.get("query") or node.args.get("unnest") or node.args.get("field"):
            return None
        values = node.expressions
        if not values or len(values) > _MAX_IN_VALUES:
            return None
        return TextIn(column, tuple(_text_value(value) for value in values))
    operator = _COMPARISONS.get(type(node))
    if operator is None:
        return None
    column = _owned_column(node.this, owner, sole, output_names)
    other = node.expression
    if column is None:
        column = _owned_column(node.expression, owner, sole, output_names)
        other = node.this
        operator = _FLIPPED[operator]
    if column is None:
        return None
    if operator == "=" and isinstance(other, exp.Literal) and other.is_string:
        return TextIn(column, (_text_value(other),))
    low, high = _widened(_time_range(other))
    if operator == "=":
        return TimeBound(column, low, high)
    if operator in (">", ">="):
        return TimeBound(column, low, None)
    return TimeBound(column, None, high)


def _widened(bounds: tuple[datetime, datetime]) -> tuple[datetime, datetime]:
    return bounds[0] - _SLACK, bounds[1] + _SLACK


def _text_value(node: exp.Expression) -> str:
    if not isinstance(node, exp.Literal) or not node.is_string:
        raise _NotPushable
    value = node.this
    if not _SAFE_TEXT_RE.match(value):
        raise _NotPushable
    return value


def _time_range(node: exp.Expression) -> tuple[datetime, datetime]:
    while isinstance(node, exp.Paren):
        node = node.this
    if isinstance(node, exp.Literal) and node.is_string:
        moment = _parsed_moment(node.this)
        return moment, moment
    if isinstance(node, exp.Cast) and isinstance(node.this, exp.Literal) and node.this.is_string:
        if not node.to.is_type(*exp.DataType.TEMPORAL_TYPES):
            raise _NotPushable
        moment = _parsed_moment(node.this.this)
        return moment, moment
    if isinstance(node, (exp.CurrentTimestamp, exp.CurrentDate)) or _is_call(node, _NOW_FUNCTIONS | _TODAY_FUNCTIONS):
        moment = datetime.now(UTC).replace(tzinfo=None)
        return moment, moment
    if isinstance(node, (exp.Add, exp.Sub)):
        low, high = _time_range(node.this)
        shortest, longest = _interval_span(node.expression)
        if isinstance(node, exp.Add):
            return low + shortest, high + longest
        return low - longest, high - shortest
    raise _NotPushable


def _is_call(node: exp.Expression, names: frozenset[str]) -> bool:
    return isinstance(node, exp.Anonymous) and not node.expressions and node.name.lower() in names


def _parsed_moment(text: str) -> datetime:
    moment = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    if moment.tzinfo is not None:
        moment = moment.astimezone(UTC).replace(tzinfo=None)
    return moment


def _interval_span(node: exp.Expression) -> tuple[timedelta, timedelta]:
    if not isinstance(node, exp.Interval):
        raise _NotPushable
    amount_node = node.this
    while isinstance(amount_node, exp.Paren):
        amount_node = amount_node.this
    if not isinstance(amount_node, exp.Literal):
        raise _NotPushable
    unit = node.args.get("unit")
    if unit is None:
        match = _INTERVAL_TEXT_RE.match(amount_node.this)
        if match is None or match.group(2) is None:
            raise _NotPushable
        amount, unit_name = int(match.group(1)), match.group(2)
    else:
        amount, unit_name = int(amount_node.this), unit.name
    shortest, longest = _unit_seconds(unit_name)
    ends = (timedelta(seconds=amount * shortest), timedelta(seconds=amount * longest))
    return min(ends), max(ends)


def _unit_seconds(name: str) -> tuple[float, float]:
    unit = name.lower()
    unit = _UNIT_ALIASES.get(unit, unit)
    if unit not in _UNIT_SECONDS and unit.endswith("s"):
        unit = _UNIT_ALIASES.get(unit[:-1], unit[:-1])
    if unit not in _UNIT_SECONDS:
        raise _NotPushable
    return _UNIT_SECONDS[unit]


def narrowed_where(where_clause: str, pushed: Iterable[Pushed], column_types: Mapping[str, str]) -> str:
    conditions = [condition for item in pushed if (condition := _condition(item, column_types))]
    if not conditions:
        return where_clause
    if where_clause:
        conditions.insert(0, f"({where_clause.removeprefix('WHERE ')})")
    return "WHERE " + " AND ".join(conditions)


def _condition(item: Pushed, column_types: Mapping[str, str]) -> str | None:
    column_type = column_types.get(item.column)
    column = quote_ident(item.column)
    if isinstance(item, TextIn) and column_type in _TEXT_TYPES:
        listed = ", ".join("'" + value.replace("'", "''") + "'" for value in item.values)
        return f"{column} IN ({listed})"
    if column_type not in _TIME_TYPES:
        return None
    if isinstance(item, TextIn):
        try:
            moments = [_parsed_moment(value) for value in item.values]
            item = TimeBound(item.column, min(moments) - _SLACK, max(moments) + _SLACK)
        except (ValueError, OverflowError):
            return None
    bounds = []
    if item.low is not None:
        bounds.append(f"{column} >= {_timestamp_literal(item.low)}")
    if item.high is not None:
        bounds.append(f"{column} <= {_timestamp_literal(item.high)}")
    return " AND ".join(bounds) or None


def _timestamp_literal(moment: datetime) -> str:
    return f"TIMESTAMP '{moment.isoformat(sep=' ')}'"
