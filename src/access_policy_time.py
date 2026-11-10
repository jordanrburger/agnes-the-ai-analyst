"""Time bounds in table access rules.

A rule may compare ``CURRENT_TIMESTAMP`` with a zoned instant,
``CURRENT_TIMESTAMP < TIMESTAMPTZ '2026-11-12 18:00:00+00:00'``, so its answer
changes when the clock passes that instant (docs/adr/0018). The validator
accepts only that shape, and every cache or stored result asks this module
whether a bound lies between the moment its rows were computed and now.
"""

from __future__ import annotations

import functools
from datetime import UTC, datetime

import sqlglot
from sqlglot import exp

_COMPARISONS = (exp.LT, exp.LTE, exp.GT, exp.GTE)


def zoned_bound(current_timestamp: exp.Expression) -> datetime | None:
    if current_timestamp.args.get("this") is not None:
        return None
    comparison = current_timestamp.parent
    if not isinstance(comparison, _COMPARISONS):
        return None
    other = comparison.expression if comparison.this is current_timestamp else comparison.this
    if not (
        isinstance(other, exp.Cast)
        and other.to.is_type(exp.DataType.Type.TIMESTAMPTZ)
        and isinstance(other.this, exp.Literal)
        and other.this.is_string
    ):
        return None
    try:
        instant = datetime.fromisoformat(other.this.this)
    except ValueError:
        return None
    if instant.tzinfo is None:
        return None
    return instant.astimezone(UTC)


@functools.lru_cache(maxsize=256)
def _bounds(policy_sql: str) -> tuple[datetime | None, ...]:
    try:
        statement = sqlglot.parse_one(policy_sql, read="duckdb")
    except sqlglot.errors.SqlglotError:
        return (None,) if "current_timestamp" in policy_sql.lower() else ()
    return tuple(zoned_bound(node) for node in statement.find_all(exp.CurrentTimestamp))


def has_future_bound(policy_sql: str | None, now: datetime | None = None) -> bool:
    if not policy_sql:
        return False
    moment = now or datetime.now(UTC)
    return any(bound is None or bound > moment for bound in _bounds(policy_sql))


def bound_crossed(policy_sql: str | None, since: datetime | None, now: datetime | None = None) -> bool:
    if not policy_sql:
        return False
    bounds = _bounds(policy_sql)
    if not bounds:
        return False
    if since is None:
        return True
    moment = now or datetime.now(UTC)
    return any(bound is None or since < bound <= moment for bound in bounds)
