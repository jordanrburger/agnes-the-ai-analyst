from __future__ import annotations

import logging
import math
import re
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import sqlalchemy as sa

from app.services.home_metric_numbers import SERIES_POINTS, _chronological, _number, _period
from src.data_apps import views_service
from src.data_apps.views import MetricDeclaration, ViewsDeclaration, ViewsError

logger = logging.getLogger(__name__)

SOURCE = "App"
MODE = "app"
COLUMNS = ["value", "previous", "target", "period", "unit", "good"]
SERIES_COLUMNS = ["period", "value", "previous", "target", "unit", "good"]
_GOOD = {"higher_is_worse": "down", "lower_is_worse": "up"}
DEFAULT_WINDOW_MINUTES = 30
MIN_WINDOW_MINUTES = 5
MAX_WINDOW_MINUTES = 1440
REFRESH_COOLDOWN_SECONDS = 60
PERIOD_MAX_CHARS = 40
UNIT_MAX_CHARS = 30
_UNIT_WORDS = {"percent": "%"}

TRANSIENT = frozenset({"app_asleep", "app_starting"})
_FLIGHTS = tuple(threading.Lock() for _ in range(64))
MESSAGES = {
    "app_asleep": "The app is asleep. Open it to refresh this number.",
    "app_starting": "The app is starting. The number shows when it is up.",
    "app_not_running": "The app is stopped. Its owner has to start it.",
    "app_failed": "The app failed to start. Its owner has to look at it.",
    "app_error": "The app answered with an error.",
    "app_not_deployed": "The app isn't deployed yet.",
    "app_unreachable": "The app didn't answer.",
    "app_timed_out": "The app took too long to answer.",
    "acting_identity_unavailable": "The account the app reads its data with is no longer active.",
    "no_access": "You can't read the data behind this number.",
    "bad_answer": "The app's answer isn't one number or a series of numbers by period, so it can't be shown here.",
    "read_failed": "Couldn't read this number.",
}


class AppNumberUnavailable(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Resolved:
    row: dict[str, Any]
    declaration: ViewsDeclaration
    metric: MetricDeclaration


@dataclass(frozen=True)
class Candidate:
    app: str
    app_name: str
    metric: MetricDeclaration


@dataclass
class Reading:
    value: float | None = None
    previous: float | None = None
    target: float | None = None
    period: str | None = None
    unit: str | None = None
    series: list[list[Any]] | None = None
    fetched_at: datetime | None = None
    error: str | None = None


def enabled() -> bool:
    from app.instance_config import feature_enabled

    return views_service.switch_enabled() and feature_enabled(
        "data_apps", "enabled", env_var="AGNES_DATA_APPS_ENABLED", default=False
    )


def window() -> timedelta:
    from app.instance_config import get_value

    raw = get_value("data_apps", "home_number_refresh_minutes", default=DEFAULT_WINDOW_MINUTES)
    try:
        minutes = int(raw)
    except (TypeError, ValueError):
        minutes = DEFAULT_WINDOW_MINUTES
    if isinstance(raw, bool) or not MIN_WINDOW_MINUTES <= minutes <= MAX_WINDOW_MINUTES:
        minutes = DEFAULT_WINDOW_MINUTES
    return timedelta(minutes=minutes)


def _apps_repo() -> Any:
    from src.repositories import data_apps_repo

    return data_apps_repo()


def _values_repo() -> Any:
    from src.repositories import home_pins_repo

    return home_pins_repo()


def label(resolved: Resolved) -> str:
    return resolved.metric.label


def app_name(row: dict[str, Any]) -> str:
    return str(row.get("name") or row["slug"])


def runnable(declaration: ViewsDeclaration, metric: MetricDeclaration) -> bool:
    if metric.view:
        view = declaration.get(metric.view)
        return view is not None and not any(p.required and p.default is None for p in view.parameters)
    if metric.action:
        action = declaration.get_action(metric.action)
        return (
            action is not None
            and action.read_only
            and not any(p.required and p.default is None for p in action.parameters)
        )
    return False


def source_key(resolved: Resolved) -> str:
    return f"{resolved.row['id']}|{resolved.metric.view}|{resolved.metric.action}"


def bind(pin_id: str, resolved: Resolved) -> None:
    _values_repo().bind(pin_id, app_id=str(resolved.row["id"]), source=source_key(resolved))


def resolve(user: Any, slug: str, metric_name: str, pin_id: str | None = None) -> Resolved:
    if not enabled():
        raise AppNumberUnavailable("app_off")
    row = _apps_repo().get_by_slug(slug)
    if row is None or row.get("trashed_at") or views_service.unsupported_row(row):
        raise AppNumberUnavailable("removed")
    if pin_id is not None:
        bound = (_values_repo().get_value(pin_id) or {}).get("app_id")
        if bound and bound != str(row["id"]):
            raise AppNumberUnavailable("removed")
    try:
        reachable = views_service.caller_can_reach_app(user, row)
    except views_service.ViewAccessError:
        reachable = False
    if not reachable:
        raise AppNumberUnavailable("no_access")
    try:
        declaration = views_service.require_agent_ready(row)
    except (views_service.ViewAccessError, ViewsError):
        raise AppNumberUnavailable("app_off") from None
    metric = next((m for m in declaration.metrics if m.name == metric_name), None)
    if metric is None or not runnable(declaration, metric):
        raise AppNumberUnavailable("metric_gone")
    return Resolved(dict(row), declaration, metric)


def offered(user: Any) -> list[Candidate]:
    if not enabled():
        return []
    from src.repositories import data_app_agent_access_repo

    access = data_app_agent_access_repo()
    out: list[Candidate] = []
    for row in _apps_repo().list(include_drafts=False):
        if views_service.unsupported_row(row) or row.get("kind") == "linked":
            continue
        stored = access.get(str(row["id"]))
        if not stored or not stored.get("enabled"):
            continue
        try:
            if not views_service.caller_can_reach_app(user, row):
                continue
            declaration = views_service.require_agent_ready(row)
        except (views_service.ViewAccessError, ViewsError):
            continue
        out.extend(
            Candidate(str(row["slug"]), app_name(row), m) for m in declaration.metrics if runnable(declaration, m)
        )
    return sorted(out, key=lambda c: (c.app_name.casefold(), c.metric.label.casefold()))


def _finite(value: Any) -> float | None:
    number = _number(value)
    return float(number) if number is not None and math.isfinite(float(number)) else None


def _text(value: Any, limit: int) -> str | None:
    if isinstance(value, (str, int)) and not isinstance(value, bool):
        text = " ".join(str(value).split())
        return text[:limit] or None
    return None


def _column(columns: list[str], name: str) -> int | None:
    return columns.index(name) if name in columns else None


def _month_start(cell: Any) -> Any:
    if isinstance(cell, str) and re.fullmatch(r"\s*\d{4}\s*", cell):
        return int(cell)
    match = re.fullmatch(r"\s*(\d{4})-?(0[1-9]|1[0-2])\s*", str(cell)) if isinstance(cell, (str, int)) else None
    return f"{match.group(1)}-{match.group(2)}-01" if match else cell


def _whole(cell: Any) -> Any:
    if isinstance(cell, str):
        match = re.fullmatch(r"\s*(\d+)\.0+\s*", cell)
        return int(match.group(1)) if match else cell
    if isinstance(cell, (float, Decimal)) and not isinstance(cell, bool) and math.isfinite(cell) and cell == int(cell):
        return int(cell)
    return cell


def _series(names: list[str], rows: list[Any]) -> dict[str, Any] | None:
    period_at, value_at = _column(names, "period"), _column(names, "value")
    if period_at is None or value_at is None:
        return None
    width = max(period_at, value_at) + 1
    points: list[tuple[str, float | None]] = []
    for row in rows:
        cells = list(row)
        if len(cells) < width:
            return None
        period = _period(_whole(cells[period_at]))
        if period is None:
            return None
        raw = cells[value_at]
        value = _finite(raw)
        if raw is not None and value is None:
            return None
        points.append((period[:PERIOD_MAX_CHARS], value))
    if len({period for period, _ in points}) != len(points):
        return None
    order = _chronological([_month_start(_whole(list(row)[period_at])) for row in rows])
    ordered = [points[i] for i in order] if order is not None else points
    last = list(rows[order[-1] if order is not None else -1])
    if ordered[-1][1] is None:
        return None
    kept = [[p, v] for p, v in ordered if v is not None][-SERIES_POINTS:]
    out: dict[str, Any] = {
        "value": kept[-1][1],
        "previous": kept[-2][1] if len(kept) > 1 else None,
        "target": None,
        "period": kept[-1][0],
        "unit": None,
        "series": kept,
    }
    for key in ("previous", "target"):
        i = _column(names, key)
        if i is not None and i < len(last) and last[i] is not None:
            number = _finite(last[i])
            if number is None:
                return None
            out[key] = number
    i = _column(names, "unit")
    if i is not None and i < len(last):
        out["unit"] = _text(last[i], UNIT_MAX_CHARS)
    return out


def parse_answer(columns: list[Any], rows: list[Any]) -> dict[str, Any] | None:
    names = [str(c) for c in columns]
    if len(rows) > 1:
        return _series(names, rows)
    if len(rows) != 1:
        return None
    row = list(rows[0])
    at = _column(names, "value")
    if at is None or at >= len(row):
        return None
    value = _finite(row[at])
    if value is None:
        return None
    out: dict[str, Any] = {
        "value": value,
        "previous": None,
        "target": None,
        "period": None,
        "unit": None,
        "series": None,
    }
    for key in ("previous", "target"):
        i = _column(names, key)
        if i is not None and i < len(row) and row[i] is not None:
            number = _finite(row[i])
            if number is None:
                return None
            out[key] = number
    for key, limit in (("period", PERIOD_MAX_CHARS), ("unit", UNIT_MAX_CHARS)):
        i = _column(names, key)
        if i is not None and i < len(row):
            out[key] = _text(row[i], limit)
    return out


def _table(answer: dict[str, Any]) -> tuple[list[Any], list[Any]] | None:
    if "table" in answer and isinstance(answer["table"], dict):
        table = answer["table"]
        if table.get("truncated"):
            return None
        return table["columns"], table["rows"]
    if "columns" in answer and "rows" in answer and not answer.get("truncated"):
        return answer["columns"], answer["rows"]
    return None


def _run(user: Any, resolved: Resolved) -> tuple[dict[str, Any] | None, str | None]:
    row, declaration, metric = resolved.row, resolved.declaration, resolved.metric
    try:
        if metric.view:
            answer, _identity = views_service.run_view(row, metric.view, {}, user, declaration=declaration)
        else:
            state = row.get("state")
            if state in ("sleeping", "deploying"):
                return None, ("app_asleep" if state == "sleeping" else "app_starting")
            if state in ("created", "building"):
                return None, "app_not_deployed"
            answer, _identity = views_service.run_action(
                row, metric.action, {}, user, declaration=declaration, require_read_only=True
            )
            if not answer.get("ok"):
                return None, "app_error"
    except views_service.ViewAccessError as exc:
        state = exc.detail.get("state")
        if exc.code == "app_not_running" and state in ("created", "building"):
            return None, "app_not_deployed"
        if exc.code == "app_not_running" and state in ("sleeping", "deploying"):
            return None, ("app_asleep" if state == "sleeping" else "app_starting")
        if exc.code == "app_not_running" and state == "error":
            return None, "app_failed"
        known = {"app_not_running", "app_unreachable", "app_timed_out", "acting_identity_unavailable"}
        return None, (exc.code if exc.code in known else ("no_access" if exc.status == 403 else "read_failed"))
    except ViewsError:
        return None, "read_failed"
    except Exception as exc:
        status = getattr(exc, "status_code", None)
        if status == 403:
            return None, "no_access"
        logger.warning("home app number read failed for %s", row.get("slug"), exc_info=True)
        return None, "read_failed"
    table = _table(answer)
    parsed = parse_answer(*table) if table is not None else None
    if parsed is None:
        return None, "bad_answer"
    return parsed, None


def _reading_of(stored: dict[str, Any] | None) -> Reading:
    if stored is None:
        return Reading()
    return Reading(
        value=stored["value"],
        previous=stored["previous"],
        target=stored["target"],
        period=stored["period"],
        unit=stored["unit"],
        series=stored.get("series"),
        fetched_at=stored["fetched_at"],
        error=stored["last_error"],
    )


def _record(pin_id: str, **fields: Any) -> None:
    try:
        _values_repo().record_attempt(pin_id, **fields)
    except sa.exc.IntegrityError:
        logger.info("home pin %s was removed while its number was read", pin_id)


def _trusted(stored: dict[str, Any] | None, key: str) -> dict[str, Any] | None:
    if stored is None or stored.get("source") not in (None, key):
        return None
    return stored


def current(
    user: Any,
    pin: dict[str, Any],
    resolved: Resolved,
    *,
    force: bool = False,
    now: datetime | None = None,
    run: bool = True,
) -> Reading:
    repo = _values_repo()
    key = source_key(resolved)
    if not run:
        return _reading_of(_trusted(repo.get_value(pin["id"]), key))
    with _FLIGHTS[hash(pin["id"]) % len(_FLIGHTS)]:
        moment = now or datetime.now(UTC)
        raw = repo.get_value(pin["id"])
        stored = _trusted(raw, key)
        foreign = raw is not None and stored is None and raw.get("source") is not None
        reading = _reading_of(stored)
        if stored is not None:
            spacing = timedelta(seconds=REFRESH_COOLDOWN_SECONDS) if force else window()
            if moment - stored["attempted_at"] < spacing:
                return reading
        parsed, error = _run(user, resolved)
        who = {"app_id": str(resolved.row["id"]), "source": key}
        if error is not None:
            if foreign and error in TRANSIENT:
                return Reading(error=error)
            if error == "no_access" or foreign:
                _record(pin["id"], now=moment, error=error, clear=True, **who)
                return Reading(error=error)
            if error not in TRANSIENT:
                _record(pin["id"], now=moment, error=error, **who)
            reading.error = error
            return reading
        assert parsed is not None
        _record(
            pin["id"],
            now=moment,
            value=parsed["value"],
            previous=parsed["previous"],
            period=parsed["period"],
            target=parsed["target"],
            unit=parsed["unit"],
            series=parsed.get("series"),
            **who,
        )
        return Reading(
            value=parsed["value"],
            previous=parsed["previous"],
            target=parsed["target"],
            period=parsed["period"],
            unit=parsed["unit"],
            series=parsed.get("series"),
            fetched_at=moment,
        )


def unit_of(resolved: Resolved) -> str | None:
    unit = resolved.metric.unit
    return _UNIT_WORDS.get(unit, unit) or None


def result(resolved: Resolved, reading: Reading, *, now: datetime | None = None) -> dict[str, Any]:
    moment = now or datetime.now(UTC)
    metric = resolved.metric
    base: dict[str, Any] = {
        "title": app_name(resolved.row),
        "name": f"{resolved.row['slug']}:{metric.name}",
        "mode": MODE,
        "description": metric.label,
        "truncated": False,
        "refreshed_at": reading.fetched_at.isoformat() if reading.fetched_at else None,
    }
    if reading.value is None:
        code = reading.error or "read_failed"
        return {
            **base,
            "columns": [],
            "rows": [],
            "row_count": 0,
            "error": MESSAGES.get(code, MESSAGES["read_failed"]),
            "refusal": {"kind": code, "source": app_name(resolved.row)},
        }
    unit = reading.unit or unit_of(resolved)
    good = _GOOD.get(metric.direction)
    if reading.series and len(reading.series) > 1:
        last = len(reading.series) - 1
        rows = [
            [p, v, reading.previous if i == last else None, reading.target, unit, good]
            for i, (p, v) in enumerate(reading.series)
        ]
        columns = SERIES_COLUMNS
    else:
        rows = [[reading.value, reading.previous, reading.target, reading.period, unit, good]]
        columns = COLUMNS
    out = {**base, "columns": columns, "rows": rows, "row_count": len(rows), "error": None}
    if reading.error is not None:
        age = int((moment - reading.fetched_at).total_seconds()) if reading.fetched_at else None
        out["stale"] = True
        out["stale_seconds"] = age
        out["refusal"] = {"kind": reading.error, "source": app_name(resolved.row)}
    return out
