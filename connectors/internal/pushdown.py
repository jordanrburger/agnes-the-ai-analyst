from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import sqlglot
from sqlglot import exp

from src.sql_ident import quote_ident, quote_literal

# A now()-relative lower bound on a timestamptz column is the same instant here and in DuckDB, which evaluates
# now() later, so minutes cover the clock gap; literals, current_date and naive or date columns are read in a
# session time zone this code does not know, and a now()-relative upper bound moves with the copy's duration.
_SLACK = timedelta(days=2)
_NOW_SLACK = timedelta(minutes=5)
_DST_SHIFT = timedelta(hours=1)
_CALENDAR_UNITS = frozenset({"day", "week", "month", "year"})
_TIMESTAMPTZ = "timestamp with time zone"
_MAX_IN_VALUES = 1000
_SAFE_TEXT_RE = re.compile(r"^[^\x00%\\]{1,500}$")
_TIME_TYPES = frozenset({"timestamp without time zone", _TIMESTAMPTZ, "date"})
_TEXT_TYPES = frozenset({"text", "character varying"})
_NULL_CHECK_TYPES = _TEXT_TYPES | _TIME_TYPES | {"boolean"}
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
_NOW_FUNCTIONS = frozenset({"now", "get_current_timestamp", "transaction_timestamp"})
_COMPARISONS: dict[type[exp.Expr], str] = {exp.EQ: "=", exp.GT: ">", exp.GTE: ">=", exp.LT: "<", exp.LTE: "<="}
_PLAIN_JOIN_KINDS = frozenset({"INNER", "OUTER", "CROSS"})
_FLIPPED = {">": "<", ">=": "<=", "<": ">", "<=": ">="}


@dataclass(frozen=True)
class TimeBound:
    column: str
    low: datetime | None
    high: datetime | None
    low_from_now: bool = False


@dataclass(frozen=True)
class TextIn:
    column: str
    values: tuple[str, ...]


@dataclass(frozen=True)
class NullCheck:
    column: str
    is_null: bool


@dataclass(frozen=True)
class BoolIs:
    column: str
    value: bool


Pushed = TimeBound | TextIn | NullCheck | BoolIs


class _NotPushable(Exception):
    pass


_UNPUSHABLE = (_NotPushable, OverflowError, ValueError, RecursionError)


def pushable_filters(sql: str, table_ids: Iterable[str], stripped_sql: str) -> dict[str, tuple[Pushed, ...]]:
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except (sqlglot.errors.SqlglotError, ValueError, RecursionError):
        return {}
    if tree.find(exp.TableSample) is not None:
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
        pushed = _filters_on(named[0])
        if pushed:
            found[table_id] = pushed
    return found


def _word_occurrences(text: str, word: str) -> int:
    return len(re.findall(rf"(?<![A-Za-z0-9_$]){re.escape(word)}(?![A-Za-z0-9_$])", text, flags=re.IGNORECASE))


def _filters_on(table: exp.Table) -> tuple[Pushed, ...]:
    if any(value for key, value in table.args.items() if key not in ("this", "alias")):
        return ()
    alias = table.args.get("alias")
    if alias is not None and alias.args.get("columns"):
        return ()
    holder = table.parent
    select = holder.parent if isinstance(holder, (exp.From, exp.Join)) else None
    if not isinstance(select, exp.Select) or table.arg_key != "this":
        return ()
    joins = select.args.get("joins") or ()
    if not all(_plain_join(join) for join in joins):
        return ()
    where = select.args.get("where")
    if where is None:
        return ()
    sole = isinstance(holder, exp.From) and not joins
    outer = any(join.args.get("side") for join in joins)
    output_names = {expression.alias.lower() for expression in select.expressions if expression.alias}
    owner = table.alias_or_name.lower()
    pushed = []
    for conjunct in _conjuncts(where.this):
        try:
            pushed.append(_pushed_conjunct(conjunct, owner, sole, output_names))
        except _UNPUSHABLE:
            continue
    if outer:
        pushed = [item for item in pushed if not (isinstance(item, NullCheck) and item.is_null)]
    return tuple(dict.fromkeys(pushed))


def _plain_join(join: exp.Join) -> bool:
    return not join.args.get("method") and (join.args.get("kind") or "INNER").upper() in _PLAIN_JOIN_KINDS


def _conjuncts(node: exp.Expr) -> list[exp.Expr]:
    pending, found = [node], []
    while pending:
        node = pending.pop().unnest()
        if isinstance(node, exp.And):
            pending += [node.expression, node.this]
        else:
            found.append(node)
    return found


def _owned_column(node: exp.Expr, owner: str, sole: bool, output_names: set[str]) -> str | None:
    if not isinstance(node, exp.Column) or node.args.get("db") or node.args.get("catalog"):
        return None
    if not isinstance(node.this, exp.Identifier):
        return None
    name = node.name.lower()
    qualifier = node.table.lower()
    if qualifier:
        return name if qualifier == owner else None
    return name if sole and name not in output_names else None


def _required_column(node: exp.Expr, owner: str, sole: bool, output_names: set[str]) -> str:
    column = _owned_column(node, owner, sole, output_names)
    if column is None:
        raise _NotPushable
    return column


def _pushed_conjunct(node: exp.Expr, owner: str, sole: bool, output_names: set[str]) -> Pushed:
    negated = isinstance(node, exp.Not)
    tested = node.this.unnest() if negated else node
    if isinstance(tested, exp.Is) and isinstance(tested.expression, exp.Null):
        return NullCheck(_required_column(tested.this, owner, sole, output_names), is_null=not negated)
    if isinstance(tested, exp.Column):
        return BoolIs(_required_column(tested, owner, sole, output_names), not negated)
    if negated:
        raise _NotPushable
    if isinstance(node, exp.Is) and isinstance(node.expression, exp.Boolean):
        return BoolIs(_required_column(node.this, owner, sole, output_names), node.expression.this)
    if isinstance(node, exp.Between):
        if node.args.get("symmetric"):
            raise _NotPushable
        low, _, low_from_now = _time_range(node.args["low"])
        _, high, _ = _time_range(node.args["high"])
        return TimeBound(_required_column(node.this, owner, sole, output_names), low, high, low_from_now)
    if isinstance(node, exp.In):
        if node.args.get("query") or node.args.get("unnest") or node.args.get("field"):
            raise _NotPushable
        values = node.expressions
        if not values or len(values) > _MAX_IN_VALUES:
            raise _NotPushable
        return TextIn(
            _required_column(node.this, owner, sole, output_names), tuple(_text_value(value) for value in values)
        )
    operator = _COMPARISONS.get(type(node))
    if operator is None:
        raise _NotPushable
    column = _owned_column(node.this, owner, sole, output_names)
    other = node.expression
    if column is None:
        column = _owned_column(node.expression, owner, sole, output_names)
        other = node.this
        operator = _FLIPPED.get(operator, operator)
    if column is None:
        raise _NotPushable
    if operator == "=" and isinstance(other, exp.Literal) and other.is_string:
        return TextIn(column, (_text_value(other),))
    if operator == "=" and isinstance(other, exp.Boolean):
        return BoolIs(column, other.this)
    low, high, from_now = _time_range(other)
    if operator == "=":
        return TimeBound(column, low, high, from_now)
    if operator in (">", ">="):
        return TimeBound(column, low, None, from_now)
    return TimeBound(column, None, high)


def _text_value(node: exp.Expr) -> str:
    if not isinstance(node, exp.Literal) or not node.is_string:
        raise _NotPushable
    value = node.this
    if not _SAFE_TEXT_RE.match(value):
        raise _NotPushable
    return value


def _time_range(node: exp.Expr) -> tuple[datetime, datetime, bool]:
    node = node.unnest()
    if isinstance(node, exp.Cast) and isinstance(node.this, exp.Literal) and node.this.is_string:
        if not node.to.is_type(*exp.DataType.TEMPORAL_TYPES):
            raise _NotPushable
        node = node.this
    if isinstance(node, exp.Literal) and node.is_string:
        moment = _parsed_moment(node.this)
        return moment, moment, False
    if isinstance(node, (exp.CurrentTimestamp, exp.CurrentDate)) or _is_now_call(node):
        moment = datetime.now(UTC).replace(tzinfo=None)
        return moment, moment, not isinstance(node, exp.CurrentDate)
    if isinstance(node, (exp.Add, exp.Sub)):
        low, high, from_now = _time_range(node.this)
        shortest, longest = _interval_span(node.expression)
        if isinstance(node, exp.Add):
            return low + shortest, high + longest, from_now
        return low - longest, high - shortest, from_now
    raise _NotPushable


def _is_now_call(node: exp.Expr) -> bool:
    return isinstance(node, exp.Anonymous) and not node.expressions and node.name.lower() in _NOW_FUNCTIONS


def _parsed_moment(text: str) -> datetime:
    moment = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    if moment.tzinfo is not None:
        moment = moment.astimezone(UTC).replace(tzinfo=None)
    return moment


def _interval_span(node: exp.Expr) -> tuple[timedelta, timedelta]:
    if not isinstance(node, exp.Interval):
        raise _NotPushable
    amount_node = node.this.unnest()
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
    unit = _unit(unit_name)
    shortest, longest = _UNIT_SECONDS[unit]
    ends = (timedelta(seconds=amount * shortest), timedelta(seconds=amount * longest))
    shift = _DST_SHIFT if unit in _CALENDAR_UNITS else timedelta(0)
    return min(ends) - shift, max(ends) + shift


def _unit(name: str) -> str:
    unit = name.lower()
    unit = _UNIT_ALIASES.get(unit, unit)
    if unit not in _UNIT_SECONDS and unit.endswith("s"):
        unit = _UNIT_ALIASES.get(unit[:-1], unit[:-1])
    if unit not in _UNIT_SECONDS:
        raise _NotPushable
    return unit


def narrowed_where(where_clause: str, pushed: Iterable[Pushed], column_types: Mapping[str, str]) -> str:
    conditions = [condition for item in pushed if (condition := _condition(item, column_types))]
    if not conditions:
        return where_clause
    if where_clause:
        conditions.insert(0, f"({where_clause.removeprefix('WHERE ')})")
    return "WHERE " + " AND ".join(conditions)


def _condition(item: Pushed, column_types: Mapping[str, str]) -> str | None:
    column_type = column_types.get(item.column)
    if column_type is None:
        return None
    column = quote_ident(item.column)
    if isinstance(item, NullCheck):
        if column_type not in _NULL_CHECK_TYPES:
            return None
        return f"{column} IS NULL" if item.is_null else f"{column} IS NOT NULL"
    if isinstance(item, BoolIs):
        return f"{column} = {'TRUE' if item.value else 'FALSE'}" if column_type == "boolean" else None
    if isinstance(item, TextIn) and column_type in _TEXT_TYPES:
        listed = ", ".join(quote_literal(value) for value in item.values)
        return f"{column} IN ({listed})"
    if column_type not in _TIME_TYPES:
        return None
    try:
        return _time_condition(column, item, column_type)
    except (ValueError, OverflowError):
        return None


def _time_condition(column: str, item: TimeBound | TextIn, column_type: str) -> str:
    if isinstance(item, TextIn):
        moments = [_parsed_moment(value) for value in item.values]
        item = TimeBound(item.column, min(moments), max(moments))
    instant = column_type == _TIMESTAMPTZ
    low_slack = _NOW_SLACK if item.low_from_now and instant else _SLACK
    bounds = []
    if item.low is not None:
        bounds.append(f"{column} >= {_timestamp_literal(item.low - low_slack, instant)}")
    if item.high is not None:
        bounds.append(f"{column} <= {_timestamp_literal(item.high + _SLACK, instant)}")
    return " AND ".join(bounds)


def _timestamp_literal(moment: datetime, instant: bool) -> str:
    if instant:
        return f"TIMESTAMP WITH TIME ZONE {quote_literal(moment.isoformat(sep=' ') + '+00:00')}"
    return f"TIMESTAMP {quote_literal(moment.isoformat(sep=' '))}"
