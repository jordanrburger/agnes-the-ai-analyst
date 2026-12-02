from __future__ import annotations

import math
import re
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

SWITCH = "home_semantic_metric_numbers"
SOURCE = "Metric"
MAX_ROWS = 1000
SERIES_POINTS = 12
QUERY_TIMEOUT_SECONDS = 60
NOT_ONE_NUMBER = "It gives several numbers at once, so it can’t be one number on Home."
TOO_MANY_ROWS = f"It returns more than {MAX_ROWS} rows, so it can’t be one number on Home."
LATEST_MISSING = "Its latest period has no value yet, so there’s no current number to show."
NO_ACCESS = "It reads data you don’t have access to, so it can’t be a number for you."
TOO_SLOW = "It takes too long to compute, so it can’t be a number on Home."
CANNOT_RUN = "Its definition can’t run as a query here, so it can’t be a number on Home."


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def label(metric: dict) -> str:
    return str(metric.get("display_name") or metric.get("name") or metric["id"])


def description(metric: dict) -> str:
    from app.api.metrics import plain_description

    return plain_description(metric)


def _allowed(user: Any) -> set[str] | None:
    from src.rbac import get_accessible_tables

    ids = get_accessible_tables(user, None)
    return None if ids is None else set(ids)


def _readable(metric: dict, allowed: set[str] | None) -> bool:
    from app.api.metrics import _first_inaccessible_table

    return bool(str(metric.get("sql") or "").strip()) and _first_inaccessible_table(metric, allowed) is None


def find(metric_id: str) -> dict | None:
    from src.repositories import metric_repo

    return metric_repo().get(metric_id)


def may_read(user: Any, metric: dict) -> bool:
    return _readable(metric, _allowed(user))


def offered(user: Any) -> list[dict]:
    if not enabled():
        return []
    from src.repositories import metric_repo

    allowed = _allowed(user)
    return sorted((m for m in metric_repo().list() if _readable(m, allowed)), key=lambda m: label(m).casefold())


def _number(value: Any) -> float | int | None:
    if isinstance(value, str):
        if (
            len(value) > 128
            or re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value) is None
        ):
            return None
        value = Decimal(value)
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Decimal):
        if not value.is_finite():
            return None
        number = float(value)
        return number if math.isfinite(number) else None
    return None


def _period(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.date().isoformat() if value.time() == datetime.min.time() else value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return None


def _instant(cell: Any) -> datetime | None:
    if isinstance(cell, datetime):
        moment = cell
    elif isinstance(cell, date):
        moment = datetime(cell.year, cell.month, cell.day, tzinfo=UTC)
    elif isinstance(cell, int) and not isinstance(cell, bool) and 1000 <= cell <= 9999:
        moment = datetime(cell, 1, 1, tzinfo=UTC)
    elif isinstance(cell, (str, int)) and not isinstance(cell, bool):
        try:
            moment = datetime.fromisoformat(str(cell).strip())
        except ValueError:
            return None
    else:
        return None
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def _chronological(cells: list[Any]) -> list[int] | None:
    instants = [_instant(c) for c in cells]
    moments = [moment for moment in instants if moment is not None]
    if len(moments) != len(cells):
        return None
    return sorted(range(len(cells)), key=moments.__getitem__)


def shape(rows: list[list[Any]], width: int, unit: str | None) -> tuple[list[str], list[list[Any]]] | str:
    if len(rows) == 1 and width == 1:
        value = _number(rows[0][0])
        return (["value", "unit"], [[value, unit]]) if value is not None else NOT_ONE_NUMBER
    if width != 2 or not rows:
        return NOT_ONE_NUMBER
    points: list[tuple[str, float | int | None]] = []
    for period_cell, value_cell in rows:
        period = _period(period_cell)
        if period is None:
            return NOT_ONE_NUMBER
        points.append((period, _number(value_cell)))
    order = _chronological([row[0] for row in rows])
    ordered = [points[i] for i in order] if order is not None else points
    if ordered[-1][1] is None:
        return LATEST_MISSING
    kept = [(p, v) for p, v in ordered if v is not None]
    return ["period", "value", "unit"], [[p, v, unit] for p, v in kept[-SERIES_POINTS:]]


def _result(metric: dict, columns: list[str], rows: list[list[Any]], error: str | None = None) -> dict[str, Any]:
    return {
        "title": metric.get("category") or SOURCE,
        "name": metric["id"],
        "mode": "metric",
        "description": label(metric),
        "columns": columns,
        "rows": rows,
        "row_count": len(rows),
        "truncated": False,
        "refreshed_at": datetime.now(UTC).isoformat(),
        "error": error,
    }


def _refusal(exc: Any) -> str:
    if exc.status_code == 403:
        return NO_ACCESS
    if "timed out" in str(exc.detail):
        return TOO_SLOW
    return CANNOT_RUN


def value(user: Any, user_id: str, metric: dict, request: Any = None) -> dict[str, Any]:
    from fastapi import HTTPException

    from app.api.query import run_catalog_query

    try:
        result = run_catalog_query(
            str(metric["sql"]).strip().rstrip(";"),
            user=user,
            max_rows=MAX_ROWS,
            timeout_s=QUERY_TIMEOUT_SECONDS,
            http_request=request,
        )
    except HTTPException as exc:
        if exc.status_code >= 429:
            raise
        return _result(metric, [], [], _refusal(exc))
    if result.truncated:
        return _result(metric, [], [], TOO_MANY_ROWS)
    rows = [list(row) for row in result.rows]
    shaped = shape(rows, len(result.columns), metric.get("unit"))
    if isinstance(shaped, str):
        return _result(metric, [], [], shaped)
    return _result(metric, *shaped)
