from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any

from src.facts.typed_values import (
    DATE,
    DATETIME,
    INTEGER,
    MAX_ITEM_CHARS,
    NUMBER,
    Declared,
    list_item,
    parse_temporal,
)

NUMBER_OPS = {"gt": ">", "gte": ">=", "lt": "<", "lte": "<="}
DATE_OPS = ("before", "after")
LIST_OPS = ("contains",)
TYPED_OPS = (*NUMBER_OPS, *DATE_OPS, *LIST_OPS)
DATE_HINT = "an ISO date such as 2024-11-18, or for a datetime attribute a time such as 2024-11-18T09:30:00Z"


@dataclass(frozen=True)
class Condition:
    op: str
    bound: Any

    def fits(self, declared: Declared | None) -> bool:
        if declared is None:
            return False
        if self.op in LIST_OPS:
            return declared.is_list
        if declared.is_list:
            return False
        if self.op in NUMBER_OPS:
            return declared.kind in (NUMBER, INTEGER)
        if declared.kind == DATE:
            return not isinstance(self.bound, datetime)
        return declared.kind == DATETIME

    def param(self, declared: Declared) -> Any:
        if self.op not in DATE_OPS or declared.kind != DATETIME or isinstance(self.bound, datetime):
            return self.bound
        start = datetime.combine(self.bound, time(), tzinfo=timezone.utc)
        return start + timedelta(days=1) if self.op == "after" else start

    def sql(self, alias: str, bind: str, declared: Declared) -> str:
        if self.op in NUMBER_OPS:
            return f"{alias}.num {NUMBER_OPS[self.op]} CAST(:{bind} AS numeric)"
        if self.op in LIST_OPS:
            return f"{alias}.item = :{bind}"
        if declared.kind == DATE:
            return f"{alias}.day {'<' if self.op == 'before' else '>'} CAST(:{bind} AS date)"
        if isinstance(self.bound, datetime):
            return f"{alias}.at {'<' if self.op == 'before' else '>'} CAST(:{bind} AS timestamptz)"
        return f"{alias}.at {'<' if self.op == 'before' else '>='} CAST(:{bind} AS timestamptz)"


def condition(op: str, value: Any) -> Condition:
    if op in NUMBER_OPS:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"`{op}` compares against a plain number")
        return Condition(op, Decimal(str(value)))
    if op in DATE_OPS:
        bound = parse_temporal(value) if isinstance(value, str) else None
        if bound is None:
            raise ValueError(f"`{op}` takes {DATE_HINT}")
        if isinstance(bound, datetime):
            bound = bound.astimezone(timezone.utc)
        return Condition(op, bound)
    if op in LIST_OPS:
        item = None if isinstance(value, bool) or not isinstance(value, (str, int, float)) else list_item(value)
        if item is None:
            raise ValueError(
                f"`contains` matches one list item: pass a string or a number of 1 to {MAX_ITEM_CHARS} characters"
            )
        return Condition(op, item)
    raise ValueError(f"filter op must be one of {', '.join(TYPED_OPS)}")


def misfit(condition: Condition, name: str, declared: Declared | None, where: str) -> str:
    if condition.op in LIST_OPS:
        return f"`contains` needs `{name}` declared `list: true` {where} in the ontology"
    if condition.op in NUMBER_OPS:
        return f"`{condition.op}` needs `{name}` declared as a number or integer {where} in the ontology"
    if declared is not None and declared.kind == DATE and not declared.is_list:
        return f"`{name}` is a date, so `{condition.op}` takes a date such as 2024-11-18, not a time"
    return f"`{condition.op}` needs `{name}` declared as a date or datetime {where} in the ontology"


def from_search_value(value: Any) -> tuple[Condition, ...] | None:
    if not isinstance(value, dict) or not value or not set(value) <= set(TYPED_OPS):
        return None
    return tuple(condition(op, bound) for op, bound in value.items())
