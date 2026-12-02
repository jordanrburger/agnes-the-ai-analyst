from __future__ import annotations

import asyncio
import contextlib
import contextvars
import functools
import hashlib
import json
import logging
import math
import re
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Context, Decimal
from typing import Any, Awaitable, Callable, Iterable

from src import mcp_call_timings, refresh_auth_cache
from src.artifacts import run_dispatch
from src.artifacts.queries import (
    MAX_DECIMAL_PRECISION,
    MAX_FETCH_COLUMNS,
    NAME_RE,
    decimal_type,
    is_fetch_column_type,
)
from src.request_memo import without_request_memo
from app.services.passthrough_call import (
    FORBIDDEN,
    OK,
    THROTTLED,
    TOO_LARGE,
    UNAVAILABLE,
    UPSTREAM_ERROR,
    PassthroughOutcome,
)

logger = logging.getLogger(__name__)

BUDGET_EXHAUSTED = "budget_exhausted"
DEADLINE = "deadline"
INVALID = "invalid"

COLUMN_TYPES = frozenset({"VARCHAR", "BIGINT", "DOUBLE", "BOOLEAN", "DATE", "TIMESTAMP", "JSON"})
MAX_DAYS_AGO = 36500
MAX_CONCAT_PARTS = 16
MAX_CONCAT_LENGTH = 2000
BUDGET_SCOPE = "mcp_fetch_calls"

_INT64_MIN = -(2**63)
_INT64_MAX = 2**63 - 1
_INTEGER_TEXT = re.compile(r"^[+-]?\d{1,19}$")
_DECIMAL_TEXT = re.compile(r"^[+-]?\d+(\.\d+)?$")
_DECIMAL_CONTEXT = Context(prec=MAX_DECIMAL_PRECISION + 2)
FLOAT_EXACT_DIGITS = 15
_MISSING = object()

_LIMIT_DEFAULTS = {
    "max_fetch_pages": 10,
    "max_fetch_bytes": 5 * 1024 * 1024,
    "max_fetch_run_bytes": 20 * 1024 * 1024,
    "max_fetch_rows": 10000,
    "max_fetch_calls_per_day": 20000,
    "viewer_query_concurrency_per_reader": 4,
    "max_fetch_page_concurrency": 4,
}
MAX_PAGE_CONCURRENCY = 10


class AdmissionRequired(RuntimeError):
    pass


class AdmissionRefused(Exception):
    def __init__(self, kind: str, reason: str, message: str = "") -> None:
        super().__init__(message or reason)
        self.kind = kind if kind in (FORBIDDEN, UNAVAILABLE) else FORBIDDEN
        self.reason = reason
        self.message = message or reason


class FetchSpecError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class FetchLimits:
    max_pages: int = _LIMIT_DEFAULTS["max_fetch_pages"]
    max_fetch_bytes: int = _LIMIT_DEFAULTS["max_fetch_bytes"]
    max_run_bytes: int = _LIMIT_DEFAULTS["max_fetch_run_bytes"]
    max_rows: int = _LIMIT_DEFAULTS["max_fetch_rows"]
    max_calls_per_day: int = _LIMIT_DEFAULTS["max_fetch_calls_per_day"]
    concurrency: int = _LIMIT_DEFAULTS["viewer_query_concurrency_per_reader"]
    page_concurrency: int = _LIMIT_DEFAULTS["max_fetch_page_concurrency"]


def fetch_limits(limits: dict[str, Any] | None = None) -> FetchLimits:
    if limits is None:
        from app.instance_config import artifacts_limits

        limits = artifacts_limits()

    def value(key: str) -> int:
        raw = limits.get(key)
        if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
            return _LIMIT_DEFAULTS[key]
        return raw

    return FetchLimits(
        max_pages=max(1, value("max_fetch_pages")),
        max_fetch_bytes=value("max_fetch_bytes"),
        max_run_bytes=value("max_fetch_run_bytes"),
        max_rows=value("max_fetch_rows"),
        max_calls_per_day=value("max_fetch_calls_per_day"),
        concurrency=max(1, value("viewer_query_concurrency_per_reader")),
        page_concurrency=min(MAX_PAGE_CONCURRENCY, max(1, value("max_fetch_page_concurrency"))),
    )


@dataclass(frozen=True)
class FetchResult:
    name: str
    kind: str
    columns: tuple[tuple[str, str], ...]
    rows: tuple[tuple[Any, ...], ...] = ()
    complete: bool = True
    reason: str | None = None
    message: str = ""
    pages: int = 0
    bytes: int = 0
    digest: str | None = None
    source_id: str | None = None
    retry_after: float | None = None
    present_columns: frozenset[str] = frozenset()

    @property
    def ok(self) -> bool:
        return self.kind == OK

    @property
    def row_count(self) -> int:
        return len(self.rows)


@dataclass(frozen=True)
class FetchRun:
    run_date: date
    resolved_args_digest: str
    fetches: dict[str, FetchResult] = field(default_factory=dict)
    deadline_hit: bool = False

    @property
    def ok(self) -> bool:
        return all(result.ok for result in self.fetches.values())

    @property
    def complete(self) -> bool:
        return self.ok and all(result.complete for result in self.fetches.values())


def _relative_date(spec: Any, run_date: date) -> str:
    if spec == "today":
        return run_date.isoformat()
    if not isinstance(spec, dict) or not set(spec) <= {"days_ago", "format"} or "days_ago" not in spec:
        raise FetchSpecError("fetch_arguments_invalid", '$relative_date takes "today" or {days_ago, format}')
    days = spec["days_ago"]
    if isinstance(days, bool) or not isinstance(days, int) or not 0 <= days <= MAX_DAYS_AGO:
        raise FetchSpecError("fetch_arguments_invalid", f"$relative_date days_ago must be an integer 0..{MAX_DAYS_AGO}")
    fmt = spec.get("format", "date")
    day = run_date - timedelta(days=days)
    if fmt == "date":
        return day.isoformat()
    if fmt == "datetime":
        return f"{day.isoformat()}T00:00:00Z"
    raise FetchSpecError("fetch_arguments_invalid", '$relative_date format must be "date" or "datetime"')


def _concat(parts: Any, run_date: date) -> str:
    if not isinstance(parts, list) or not 1 <= len(parts) <= MAX_CONCAT_PARTS:
        raise FetchSpecError("fetch_arguments_invalid", f"$concat takes a list of 1..{MAX_CONCAT_PARTS} parts")
    out: list[str] = []
    for part in parts:
        if isinstance(part, str):
            out.append(part)
        elif isinstance(part, dict) and set(part) == {"$relative_date"}:
            out.append(_relative_date(part["$relative_date"], run_date))
        else:
            raise FetchSpecError("fetch_arguments_invalid", "$concat parts must be strings or $relative_date markers")
    joined = "".join(out)
    if len(joined) > MAX_CONCAT_LENGTH:
        raise FetchSpecError("fetch_arguments_invalid", f"$concat result is longer than {MAX_CONCAT_LENGTH} characters")
    return joined


def resolve_arguments(value: Any, run_date: date) -> Any:
    if isinstance(value, dict):
        if len(value) == 1:
            (key,) = value
            if isinstance(key, str) and key.startswith("$"):
                if key == "$relative_date":
                    return _relative_date(value[key], run_date)
                if key == "$concat":
                    return _concat(value[key], run_date)
                raise FetchSpecError("fetch_arguments_invalid", f"unknown argument operator {key!r}")
        return {k: resolve_arguments(v, run_date) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve_arguments(v, run_date) for v in value]
    return value


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def effective_max_pages(fetch: dict[str, Any], limits: FetchLimits) -> Any:
    declared = fetch.get("max_pages")
    if fetch.get("paging") is None:
        return 1
    if declared is None:
        return limits.max_pages
    if isinstance(declared, bool) or not isinstance(declared, int):
        return declared
    return min(declared, limits.max_pages)


def _semantics(fetch: dict[str, Any], run_date: date, limits: FetchLimits) -> list[Any]:
    resolved = resolve_arguments(fetch.get("arguments") or {}, run_date)
    material = [
        fetch.get("source"),
        fetch.get("tool"),
        resolved,
        fetch.get("rows_path"),
        fetch.get("columns"),
        fetch.get("paging"),
        fetch.get("incomplete_path"),
        effective_max_pages(fetch, limits),
        fetch.get("dedupe_on"),
    ]
    if fetch.get("missing_rows_are_empty") is True:
        material.append(["missing_rows_are_empty", True])
    if fetch.get("key_column") is not None:
        material.append(["key_column", fetch.get("key_column")])
    return material


def fetch_digest(fetch: dict[str, Any], run_date: date, limits: FetchLimits | None = None) -> str:
    material = [fetch.get("name"), *_semantics(fetch, run_date, limits or FetchLimits())]
    return hashlib.sha256(_canonical(material).encode("utf-8")).hexdigest()


def _walk_key(fetch: dict[str, Any], run_date: date, limits: FetchLimits) -> str | None:
    paging = fetch.get("paging")
    if not isinstance(paging, dict) or "cursor_arg" not in paging:
        return None
    try:
        return _canonical(_semantics(fetch, run_date, limits))
    except (FetchSpecError, TypeError, ValueError):
        return None


def walk_keys(
    fetches: Iterable[dict[str, Any]], run_date: date, limits: dict[str, Any] | FetchLimits | None = None
) -> tuple[frozenset[str], bool]:
    bounds = limits if isinstance(limits, FetchLimits) else fetch_limits(limits)
    keys = [_walk_key(fetch, run_date, bounds) if isinstance(fetch, dict) else None for fetch in fetches]
    return frozenset(key for key in keys if key is not None), bool(keys) and None not in keys


def _set_digest(pairs: Iterable[tuple[str, str | None]]) -> str:
    return hashlib.sha256(_canonical(sorted(pairs, key=lambda p: str(p[0]))).encode("utf-8")).hexdigest()


def resolved_args_digest(
    fetches: list[dict[str, Any]], run_date: date, limits: dict[str, Any] | FetchLimits | None = None
) -> str:
    bounds = limits if isinstance(limits, FetchLimits) else fetch_limits(limits)
    return _set_digest((str(f.get("name")), fetch_digest(f, run_date, bounds)) for f in fetches)


def _at(value: Any, path: str) -> Any:
    current = value
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return _MISSING
        current = current[part]
    return current


def _page_rows(spec: _Spec, data: Any) -> tuple[Any, bool]:
    rows = _at(data, spec.rows_path)
    if not spec.missing_rows_are_empty or isinstance(rows, spec.rows_shape):
        return rows, False
    head, _, leaf = spec.rows_path.rpartition(".")
    parent = _at(data, head) if head else data
    if isinstance(parent, dict) and parent.get(leaf) is None:
        return spec.rows_shape(), True
    return rows, False


def _absent(data: Any, path: Any) -> bool:
    return isinstance(path, str) and bool(path) and _at(data, path) is _MISSING


def _has_binary(value: Any) -> bool:
    if isinstance(value, (bytes, bytearray, memoryview)):
        return True
    if isinstance(value, dict):
        return any(_has_binary(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(_has_binary(v) for v in value)
    return False


def _finite(number: float) -> float:
    if not math.isfinite(number):
        raise ValueError("not a finite number")
    return number


def _parse_datetime(text: str) -> datetime:
    parsed = datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text)
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC).replace(tzinfo=None)
    return parsed


def _exact_decimal(value: Any, precision: int, scale: int) -> Decimal:
    if isinstance(value, bool):
        raise ValueError("a boolean is not a decimal")
    if isinstance(value, int):
        number = Decimal(value)
    elif isinstance(value, float):
        number = Decimal(repr(_finite(value)))
        if len(number.normalize().as_tuple().digits) > FLOAT_EXACT_DIGITS:
            raise ValueError(f"a number with more than {FLOAT_EXACT_DIGITS} significant digits must be sent as text")
    elif isinstance(value, str) and _DECIMAL_TEXT.match(value.strip()):
        number = Decimal(value.strip())
    else:
        raise ValueError("not a decimal string or number")
    _, raw_digits, raw_exponent = number.as_tuple()
    digits, exponent = list(raw_digits), int(raw_exponent)
    while exponent < 0 and digits and digits[-1] == 0:
        digits.pop()
        exponent += 1
    if not any(digits):
        digits, exponent = [], 0
    if exponent < -scale:
        raise ValueError(f"more than {scale} decimals")
    if len(digits) + exponent > precision - scale:
        raise ValueError(f"more than {precision - scale} digits before the decimal point")
    return number.quantize(Decimal(1).scaleb(-scale), context=_DECIMAL_CONTEXT)


def _convert(value: Any, column_type: str) -> Any:
    if _has_binary(value):
        raise ValueError("binary values cannot be stored")
    if column_type == "JSON":
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    if column_type == "VARCHAR":
        if isinstance(value, str):
            return value
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, int):
            return str(value)
        if isinstance(value, float):
            return repr(_finite(value))
        raise ValueError("not a scalar value")
    if column_type == "BIGINT":
        if isinstance(value, bool):
            raise ValueError("a boolean is not an integer")
        if isinstance(value, int):
            number = value
        elif isinstance(value, float) and math.isfinite(value) and value.is_integer():
            number = int(value)
        elif isinstance(value, str) and _INTEGER_TEXT.match(value.strip()):
            number = int(value.strip())
        else:
            raise ValueError("not an integer")
        if not _INT64_MIN <= number <= _INT64_MAX:
            raise ValueError("integer out of range")
        return number
    if column_type == "DOUBLE":
        if isinstance(value, bool):
            raise ValueError("a boolean is not a number")
        if isinstance(value, (int, float)):
            return _finite(float(value))
        if isinstance(value, str):
            return _finite(float(value.strip()))
        raise ValueError("not a number")
    if column_type == "BOOLEAN":
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().lower() in ("true", "false"):
            return value.strip().lower() == "true"
        raise ValueError("not a boolean")
    if column_type == "DATE":
        if not isinstance(value, str):
            raise ValueError("not a date string")
        try:
            return date.fromisoformat(value)
        except ValueError:
            return _parse_datetime(value).date()
    if column_type == "TIMESTAMP":
        if not isinstance(value, str):
            raise ValueError("not a timestamp string")
        return _parse_datetime(value)
    shape = decimal_type(column_type)
    if shape is not None:
        return _exact_decimal(value, *shape)
    raise ValueError(f"unknown type {column_type}")


@dataclass(frozen=True)
class _Column:
    name: str
    path: str
    type: str
    required: bool


@dataclass(frozen=True)
class _Spec:
    name: str
    source: str
    tool: str
    arguments: dict[str, Any]
    rows_path: str
    columns: tuple[_Column, ...]
    paging: dict[str, Any] | None
    incomplete_path: str | None
    max_pages: int
    dedupe_index: int | None
    missing_rows_are_empty: bool = False
    key_column: str | None = None

    @property
    def rows_shape(self) -> type[list[Any]] | type[dict[str, Any]]:
        return list if self.key_column is None else dict

    @property
    def table_columns(self) -> tuple[tuple[str, str], ...]:
        declared = tuple((c.name, c.type) for c in self.columns)
        return declared if self.key_column is None else ((self.key_column, "VARCHAR"), *declared)


def _key_column(fetch: dict[str, Any], names: list[str]) -> str | None:
    key_column = fetch.get("key_column")
    if key_column is None:
        return None
    if not isinstance(key_column, str) or not NAME_RE.fullmatch(key_column):
        raise FetchSpecError("fetch_spec_invalid", "key_column must match ^[a-z][a-z0-9_]{0,63}$")
    if key_column in names:
        raise FetchSpecError("fetch_spec_invalid", f"key_column {key_column!r} is also a declared column")
    if len(names) + 1 > MAX_FETCH_COLUMNS:
        raise FetchSpecError(
            "fetch_spec_invalid", f"the declared columns and key_column must be at most {MAX_FETCH_COLUMNS} columns"
        )
    return key_column


def _spec(fetch: dict[str, Any], run_date: date, limits: FetchLimits) -> _Spec:
    def text(key: str) -> str:
        value = fetch.get(key)
        if not isinstance(value, str) or not value:
            raise FetchSpecError("fetch_spec_invalid", f"fetch field {key!r} must be a non-empty string")
        return value

    raw_columns = fetch.get("columns")
    if not isinstance(raw_columns, list) or not raw_columns:
        raise FetchSpecError("fetch_spec_invalid", "fetch needs a non-empty columns list")
    columns: list[_Column] = []
    for raw in raw_columns:
        if not isinstance(raw, dict):
            raise FetchSpecError("fetch_spec_invalid", "each column is an object")
        name, path, column_type = raw.get("name"), raw.get("path"), raw.get("type")
        described = isinstance(name, str) and isinstance(path, str) and bool(path)
        if not described or not isinstance(column_type, str) or not is_fetch_column_type(column_type):
            raise FetchSpecError("fetch_spec_invalid", f"column {name!r} needs a name, a path and a known type")
        columns.append(_Column(str(name), str(path), column_type, raw.get("required") is True))
    names = [c.name for c in columns]
    if len(set(names)) != len(names):
        raise FetchSpecError("fetch_spec_invalid", "column names must be unique")
    key_column = _key_column(fetch, names)
    row_names = names if key_column is None else [key_column, *names]
    dedupe_on = fetch.get("dedupe_on")
    dedupe_index = None
    if dedupe_on is not None:
        if dedupe_on not in row_names:
            raise FetchSpecError("fetch_spec_invalid", f"dedupe_on {dedupe_on!r} is not a declared column")
        dedupe_index = row_names.index(dedupe_on)
    arguments = resolve_arguments(fetch.get("arguments") or {}, run_date)
    if not isinstance(arguments, dict):
        raise FetchSpecError("fetch_arguments_invalid", "arguments must be an object")
    paging = fetch.get("paging")
    if paging is not None:
        if not isinstance(paging, dict):
            raise FetchSpecError("fetch_spec_invalid", "paging must be an object")
        if "cursor_arg" in paging:
            if not isinstance(paging.get("cursor_arg"), str) or not isinstance(paging.get("next_cursor_path"), str):
                raise FetchSpecError("fetch_spec_invalid", "cursor paging needs cursor_arg and next_cursor_path")
        elif "page_arg" in paging:
            per_page_arg = paging.get("per_page_arg")
            per_page = arguments.get(per_page_arg) if isinstance(per_page_arg, str) else None
            if isinstance(per_page, bool) or not isinstance(per_page, int) or per_page <= 0:
                raise FetchSpecError(
                    "fetch_spec_invalid", "page paging needs per_page_arg naming a positive int argument"
                )
            if paging.get("page_arg") == per_page_arg:
                raise FetchSpecError("fetch_spec_invalid", "page_arg and per_page_arg must name different arguments")
            total_path = paging.get("total_path")
            if total_path is not None and (not isinstance(total_path, str) or not total_path):
                raise FetchSpecError("fetch_spec_invalid", "paging total_path must be a non-empty dotted path")
        else:
            raise FetchSpecError("fetch_spec_invalid", "paging needs cursor_arg or page_arg")
    max_pages = fetch.get("max_pages", 1 if paging is None else limits.max_pages)
    if isinstance(max_pages, bool) or not isinstance(max_pages, int) or max_pages < 1:
        raise FetchSpecError("fetch_spec_invalid", "max_pages must be a positive integer")
    incomplete_path = fetch.get("incomplete_path")
    return _Spec(
        name=text("name"),
        source=text("source"),
        tool=text("tool"),
        arguments=arguments,
        rows_path=text("rows_path"),
        columns=tuple(columns),
        paging=paging,
        incomplete_path=incomplete_path if isinstance(incomplete_path, str) and incomplete_path else None,
        max_pages=1 if paging is None else min(max_pages, limits.max_pages),
        dedupe_index=dedupe_index,
        missing_rows_are_empty=fetch.get("missing_rows_are_empty") is True,
        key_column=key_column,
    )


def _entries(rows: list[Any] | dict[str, Any]) -> Iterable[tuple[list[Any], Any]]:
    if isinstance(rows, dict):
        return (([key], value) for key, value in rows.items())
    return (([], row) for row in rows)


def _extract(
    spec: _Spec, rows: list[Any] | dict[str, Any], offset: int
) -> tuple[list[tuple[Any, ...]], frozenset[str]]:
    out: list[tuple[Any, ...]] = []
    present: set[str] = set()
    for position, (values, row) in enumerate(_entries(rows)):
        if not isinstance(row, dict):
            raise FetchSpecError("fetch_shape_changed", f"fetch {spec.name}: row {offset + position} is not an object")
        for column in spec.columns:
            raw = _at(row, column.path)
            if raw is _MISSING:
                if column.required:
                    raise FetchSpecError(
                        "fetch_shape_changed",
                        f"fetch {spec.name}: required column {column.name} is missing in row {offset + position}",
                    )
                values.append(None)
                continue
            present.add(column.name)
            if raw is None:
                values.append(None)
                continue
            try:
                values.append(_convert(raw, column.type))
            except (ValueError, TypeError, OverflowError) as exc:
                raise FetchSpecError(
                    "fetch_type_error",
                    f"fetch {spec.name}: column {column.name} in row {offset + position} is not {column.type} ({exc})",
                ) from None
        out.append(tuple(values))
    return out, frozenset(present)


class _Failure(Exception):
    def __init__(
        self,
        kind: str,
        reason: str,
        message: str,
        *,
        source_id: str | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.reason = reason
        self.message = message
        self.source_id = source_id
        self.retry_after = retry_after


def passthrough_tool(source: dict[str, Any] | None, tool_name: str) -> dict[str, Any] | None:
    from src.repositories import tool_registry_repo
    from src.repositories.tool_registry import PASSTHROUGH

    if source is None:
        return None
    rows = refresh_auth_cache.tools_named(tool_registry_repo(), source["id"], tool_name)
    return next((tool for tool in rows if tool.get("mode") == PASSTHROUGH), None)


def resolve_tool_id(source_slug: str, tool_name: str) -> str | None:
    from src.repositories import mcp_sources_repo

    tool = passthrough_tool(refresh_auth_cache.mcp_source_by_name(mcp_sources_repo(), source_slug), tool_name)
    return tool["tool_id"] if tool is not None else None


class _BudgetSpent(Exception):
    pass


def _budget_day() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


def _bounded_statement(conn: Any, timeout_ms: int | None) -> None:
    if timeout_ms is not None:
        import sqlalchemy as sa

        conn.execute(sa.text("SELECT set_config('statement_timeout', :v, true)"), {"v": f"{max(1, timeout_ms)}ms"})


def reserve_fetch_call(budget_key: str, cap: int, *, repo: Any = None, timeout_ms: int | None = None) -> bool:
    if cap <= 0:
        return True
    if repo is None:
        from src.repositories import artifacts_repo

        repo = artifacts_repo()
    try:
        with repo.engine.begin() as conn:
            _bounded_statement(conn, timeout_ms)
            if repo.bump_counter(conn, BUDGET_SCOPE, budget_key, _budget_day()) > cap:
                raise _BudgetSpent
    except _BudgetSpent:
        return False
    return True


GLOBAL_FETCH_WORKERS = 32
WORKER_SLOT_WAIT_S = 1.0
MIN_RETRY_WAIT_S = 1.0
_GLOBAL_SLOTS = threading.BoundedSemaphore(GLOBAL_FETCH_WORKERS)


class NoWorkerSlot(Exception):
    pass


class _RunPool(ThreadPoolExecutor):
    def __init__(self, size: int, slots: threading.Semaphore, slot_wait_s: float) -> None:
        super().__init__(max_workers=size, thread_name_prefix="mcp-fetch")
        self._slots = slots
        self._slot_wait_s = slot_wait_s

    def submit(self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Future:
        return super().submit(self._in_slot, fn, *args, **kwargs)

    def _in_slot(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        if not self._slots.acquire(timeout=self._slot_wait_s):
            raise NoWorkerSlot("every fetch worker of this Agnes instance is busy")
        try:
            with without_request_memo():
                return fn(*args, **kwargs)
        finally:
            self._slots.release()


CallFn = Callable[..., Awaitable[Any]]
BudgetFn = Callable[[str, int], bool]
AdmitFn = Callable[[dict[str, Any]], Any]
Clock = Callable[[], float]
ProgressFn = Callable[[str, int, int | None, str], None]
PROGRESS_RUNNING = "running"
PROGRESS_DONE = "done"
PROGRESS_FAILED = "failed"


@dataclass(frozen=True)
class _Report:
    sink: ProgressFn | None
    name: str

    def __call__(self, pages: int, expected: int | None, state: str = PROGRESS_RUNNING) -> None:
        if self.sink is None:
            return
        try:
            self.sink(self.name, pages, expected, state)
        except Exception:
            logger.warning("mcp fetch %s: could not report progress", self.name, exc_info=True)


def _expected_pages(
    spec: _Spec, pages: int, first_page: int | None, last_hinted: int | None, last_allowed: int | None
) -> int | None:
    if not spec.paging:
        return 1
    if first_page is None or last_hinted is None or last_allowed is None:
        return None
    return max(pages, min(last_hinted, last_allowed) - first_page + 1)


@dataclass
class _RunState:
    limits: FetchLimits
    deadline: float
    pool: ThreadPoolExecutor
    clock: Clock = time.monotonic
    run_bytes: int = 0
    page_slots: asyncio.Semaphore | None = None
    sessions: Any = None
    honour_retry_after: bool = False

    def expired(self) -> bool:
        return self.clock() >= self.deadline

    def retry_wait(self, outcome: Any) -> float | None:
        if not self.honour_retry_after or outcome.kind != THROTTLED or outcome.retry_after is None:
            return None
        wait = max(MIN_RETRY_WAIT_S, float(outcome.retry_after))
        return wait if self.clock() + wait < self.deadline else None


async def _sync(state: _RunState, fn: Callable[..., Any], *args: Any) -> Any:
    context = contextvars.copy_context()
    return await asyncio.wrap_future(
        state.pool.submit(functools.partial(context.run, mcp_call_timings.offloaded(fn), *args))
    )


def _remaining_ms(state: _RunState) -> int:
    return max(1, int((state.deadline - state.clock()) * 1000))


async def reserve_before_dispatch(
    state: _RunState, budget: BudgetFn, budget_key: str, subject: str
) -> PassthroughOutcome | None:
    cap = state.limits.max_calls_per_day
    if not await _sync(state, budget, budget_key, cap):
        return PassthroughOutcome(
            BUDGET_EXHAUSTED, "budget_exhausted", f"{subject} reached its daily limit of {cap} tool calls"
        )
    if state.expired():
        return PassthroughOutcome(DEADLINE, "deadline", "the run reached its time limit")
    return None


async def _default_call(
    tool_id: str,
    arguments: dict[str, Any],
    ctx: Any,
    *,
    before_dispatch: Callable[[], Any] | None = None,
) -> Any:
    from app.services import passthrough_call

    sharing = run_dispatch.active()
    forward = {"call": sharing.forwarding(passthrough_call.call_tool_async)} if sharing is not None else {}
    return await passthrough_call.call_passthrough(tool_id, arguments, ctx, before_dispatch=before_dispatch, **forward)


def _default_context(principal: Any, attribution: Any) -> Any:
    from app.services.passthrough_call import reader_context

    return reader_context(principal, attribution)


def _check_deadline(state: _RunState) -> None:
    if state.expired():
        raise _Failure(DEADLINE, "deadline", "the run reached its time limit")


class _WhileProceeding:
    def __init__(self, admit: AdmitFn, proceed: Callable[[], bool]) -> None:
        self.admit = admit
        self.proceed = proceed

    def __call__(self, fetch: dict[str, Any]) -> None:
        if not self.proceed():
            raise _refresh_stopped()
        self.admit(fetch)


def _refresh_stopped() -> AdmissionRefused:
    return AdmissionRefused(UNAVAILABLE, "refresh_stopped", "this refresh stopped, so no further call was made")


def call_gate(watch: Any) -> Callable[[], bool] | None:
    if watch is None:
        return None
    return getattr(watch, "admits_call", None) or watch.proceed


def while_proceeding(admit: AdmitFn, proceed: Callable[[], bool] | None) -> AdmitFn:
    return admit if proceed is None else _WhileProceeding(admit, proceed)


def _admission_failure(exc: BaseException) -> _Failure:
    if isinstance(exc, AdmissionRefused):
        return _Failure(exc.kind, exc.reason, exc.message)
    code = str(getattr(exc, "code", "") or "")
    kind = getattr(exc, "kind", None)
    if kind not in (FORBIDDEN, UNAVAILABLE):
        kind = UNAVAILABLE if any(word in code for word in ("unavailable", "not_found", "disabled")) else FORBIDDEN
    return _Failure(kind, code or "not_admitted", str(exc) or code or "this fetch is not admitted")


async def _admit(state: _RunState, admit: AdmitFn, fetch: dict[str, Any]) -> None:
    try:
        await _sync(state, admit, fetch)
    except Exception as exc:
        if isinstance(exc, AdmissionRefused) or getattr(exc, "code", None) or getattr(exc, "kind", None):
            raise _admission_failure(exc) from None
        raise


@dataclass
class _Tally:
    bytes: int = 0


async def _page(
    spec: _Spec,
    fetch: dict[str, Any],
    tool_id: str,
    arguments: dict[str, Any],
    ctx: Any,
    state: _RunState,
    tally: _Tally,
    *,
    attribution: Any,
    call: CallFn,
    budget: BudgetFn,
    admit: AdmitFn,
) -> Any:
    _check_deadline(state)
    await _admit(state, admit, fetch)
    _check_deadline(state)

    def reserve() -> Awaitable[PassthroughOutcome | None]:
        return reserve_before_dispatch(state, budget, _budget_key(attribution), _subject(attribution))

    slots = state.page_slots or asyncio.Semaphore(1)
    while True:
        slot_wait_started = time.monotonic()
        async with slots:
            slot_waited = time.monotonic() - slot_wait_started
            _check_deadline(state)
            page_cap = min(
                state.limits.max_fetch_bytes,
                max(0, state.limits.max_fetch_bytes - tally.bytes),
                max(0, state.limits.max_run_bytes - state.run_bytes),
            )
            page_ctx = replace(ctx, max_response_bytes=page_cap, executor=state.pool, sessions=state.sessions)
            await run_dispatch.admit_page(tool_id, arguments, page_ctx)
            if isinstance(admit, _WhileProceeding) and not await _sync(state, admit.proceed):
                raise _admission_failure(_refresh_stopped())
            mcp_call_timings.carry("page_slot_ms", slot_waited)
            with run_dispatch.unshared() if "cursor_arg" in (spec.paging or {}) else contextlib.nullcontext():
                outcome = await call(tool_id, arguments, page_ctx, before_dispatch=reserve)
        _check_deadline(state)
        wait = state.retry_wait(outcome)
        if wait is None:
            break
        await asyncio.sleep(wait)
        _check_deadline(state)
        await _admit(state, admit, fetch)
    if outcome.kind != OK:
        raise _Failure(
            outcome.kind,
            outcome.reason,
            outcome.message,
            source_id=outcome.source_id,
            retry_after=outcome.retry_after,
        )
    size = int(getattr(outcome, "response_bytes", 0) or len((outcome.text or "").encode("utf-8")))
    if size > page_cap:
        raise _Failure(TOO_LARGE, "response_too_large", f"fetch {spec.name}: a page was {size} bytes, over the limit")
    tally.bytes += size
    state.run_bytes += size
    if tally.bytes > state.limits.max_fetch_bytes:
        raise _Failure(
            TOO_LARGE, "response_too_large", f"the pages of fetch {spec.name} returned more data than allowed"
        )
    if state.run_bytes > state.limits.max_run_bytes:
        raise _Failure(TOO_LARGE, "run_too_large", "the fetches of this run returned more data than allowed")
    return outcome.data


def _last_hinted_page(spec: _Spec, paging: dict[str, Any], data: Any, start: int, per_page: int) -> int | None:
    path = paging.get("total_path")
    if not isinstance(path, str) or not path:
        return None
    total = _at(data, path)
    if total is _MISSING:
        return None
    if isinstance(total, bool) or not isinstance(total, int) or total < 0:
        raise FetchSpecError(
            "fetch_shape_changed", f"fetch {spec.name}: {path!r} is not a non-negative whole number in the answer"
        )
    return start + -(-total // per_page) - 1


async def _settle_ahead(ahead: dict[int, asyncio.Task]) -> None:
    for task in ahead.values():
        task.cancel()
    if ahead:
        await asyncio.gather(*ahead.values(), return_exceptions=True)
    ahead.clear()


def _cursor_value(value: Any) -> str | int | None:
    if value is _MISSING or value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise FetchSpecError("fetch_paging_loop", "the next cursor is not a string or an integer")
    return value


def _flag(spec: _Spec, data: Any, path: str) -> bool:
    value = _at(data, path)
    if not isinstance(value, bool):
        raise FetchSpecError(
            "fetch_shape_changed", f"fetch {spec.name}: {path!r} is not a true/false value in the answer"
        )
    return value


async def _fetch_one(
    fetch: dict[str, Any], principal: Any, *, run_date: date, state: _RunState, **kwargs: Any
) -> FetchResult:
    sharing = run_dispatch.active()
    key = _walk_key(fetch, run_date, state.limits) if sharing is not None else None

    def walk() -> Awaitable[FetchResult]:
        return _walk(fetch, principal, run_date=run_date, state=state, **kwargs)

    if sharing is None or key is None:
        return await walk()
    return await sharing.walk(key, walk, lambda result: result.ok and result.complete)


async def _walk(
    fetch: dict[str, Any],
    principal: Any,
    *,
    run_date: date,
    state: _RunState,
    semaphore: asyncio.Semaphore,
    attribution: Any,
    call: CallFn,
    budget: BudgetFn,
    admit: AdmitFn,
    resolve_tool: Callable[[str, str], str | None],
    context_factory: Callable[[Any, Any], Any],
    report: _Report | None = None,
) -> FetchResult:
    name = str(fetch.get("name") or "")
    report = report or _Report(None, name)
    declared = _declared_columns(fetch)
    try:
        digest = fetch_digest(fetch, run_date, state.limits)
        spec = _spec(fetch, run_date, state.limits)
    except (FetchSpecError, TypeError, ValueError) as exc:
        return FetchResult(name, INVALID, declared, reason=getattr(exc, "code", "fetch_spec_invalid"), message=str(exc))
    columns = spec.table_columns
    pages = 0
    tally = _Tally()
    ahead: dict[int, asyncio.Task] = {}
    try:
        async with semaphore:
            tool_id = await _sync(state, resolve_tool, spec.source, spec.tool)
            if tool_id is None:
                raise _Failure(UNAVAILABLE, "tool_not_found", f"tool {spec.source}/{spec.tool} is not registered")
            ctx = await _sync(state, context_factory, principal, attribution)
            rows: list[tuple[Any, ...]] = []
            present_columns: frozenset[str] = frozenset()
            seen_keys: set[Any] = set()
            seen_cursors: set[Any] = set()
            complete = True
            reason: str | None = None
            arguments = dict(spec.arguments)
            paging = spec.paging or {}
            if "cursor_arg" in paging and arguments.get(paging["cursor_arg"]) not in (None, ""):
                seen_cursors.add(arguments[paging["cursor_arg"]])
            page_number = paging.get("start", 1) if "page_arg" in paging else None
            if page_number is not None:
                if isinstance(page_number, bool) or not isinstance(page_number, int):
                    raise FetchSpecError("fetch_spec_invalid", "paging start must be an integer")
                arguments[paging["page_arg"]] = page_number
            page_args = dict(arguments)
            first_page = page_number
            last_allowed = None if page_number is None else page_number + spec.max_pages - 1
            last_hinted: int | None = None
            window = state.limits.page_concurrency
            page = functools.partial(
                _page,
                spec,
                fetch,
                tool_id,
                ctx=ctx,
                state=state,
                tally=tally,
                attribution=attribution,
                call=call,
                budget=budget,
                admit=admit,
            )

            def launch(number: int) -> asyncio.Task:
                return asyncio.create_task(page({**page_args, paging["page_arg"]: number}))

            raw_count = 0
            while True:
                if page_number is None or last_allowed is None:
                    data = await page(arguments)
                else:
                    horizon = page_number
                    if last_hinted is not None:
                        horizon = max(page_number, min(last_hinted, page_number + window - 1, last_allowed))
                    for number in range(page_number, horizon + 1):
                        if number not in ahead:
                            ahead[number] = launch(number)
                    data = await ahead[page_number]
                    del ahead[page_number]
                pages += 1
                report(pages, _expected_pages(spec, pages, first_page, last_hinted, last_allowed))
                page_rows, empty_answer = _page_rows(spec, data)
                if not isinstance(page_rows, spec.rows_shape):
                    shape = "a list" if spec.key_column is None else "an object"
                    raise FetchSpecError(
                        "fetch_not_tabular", f"fetch {spec.name}: {spec.rows_path!r} is not {shape} in the answer"
                    )
                extracted, page_present = await _sync(state, _extract, spec, page_rows, raw_count)
                present_columns |= page_present
                _check_deadline(state)
                for row in extracted:
                    if spec.dedupe_index is not None:
                        key = row[spec.dedupe_index]
                        if key is not None:
                            if key in seen_keys:
                                continue
                            seen_keys.add(key)
                    rows.append(row)
                raw_count += len(page_rows)
                if len(rows) > state.limits.max_rows:
                    raise _Failure(
                        TOO_LARGE,
                        "fetch_too_large",
                        f"fetch {spec.name} returned more than {state.limits.max_rows} rows",
                    )
                if (
                    spec.incomplete_path
                    and not (empty_answer and _absent(data, spec.incomplete_path))
                    and _flag(spec, data, spec.incomplete_path)
                ):
                    complete, reason = False, "upstream_incomplete"
                if empty_answer and "cursor_arg" in paging and _absent(data, paging.get("has_more_path")):
                    break
                more, arguments = _next_page(spec, paging, data, page_rows, arguments, seen_cursors)
                if not more:
                    break
                if pages >= spec.max_pages:
                    complete, reason = False, "page_cap"
                    break
                if page_number is not None and first_page is not None:
                    if page_number == first_page:
                        last_hinted = _last_hinted_page(
                            spec, paging, data, first_page, int(page_args[paging["per_page_arg"]])
                        )
                        report(pages, _expected_pages(spec, pages, first_page, last_hinted, last_allowed))
                    page_number += 1
            _check_deadline(state)
    except run_dispatch.WalkRestart:
        state.run_bytes -= tally.bytes
        raise
    except FetchSpecError as exc:
        return FetchResult(name, INVALID, columns, reason=exc.code, message=str(exc), pages=pages, digest=digest)
    except _Failure as exc:
        return FetchResult(
            name,
            exc.kind,
            columns,
            reason=exc.reason,
            message=exc.message,
            pages=pages,
            bytes=tally.bytes,
            digest=digest,
            source_id=exc.source_id,
            retry_after=exc.retry_after,
        )
    except NoWorkerSlot as exc:
        return FetchResult(
            name,
            THROTTLED,
            columns,
            reason="workers_busy",
            message=str(exc),
            pages=pages,
            bytes=tally.bytes,
            digest=digest,
        )
    except Exception:
        logger.exception("mcp fetch %s failed inside Agnes", name)
        return FetchResult(
            name,
            UPSTREAM_ERROR,
            columns,
            reason="internal_error",
            message="Agnes could not run this fetch right now. Try again shortly.",
            pages=pages,
            bytes=tally.bytes,
            digest=digest,
        )
    finally:
        await _settle_ahead(ahead)
    return FetchResult(
        name,
        OK,
        columns,
        rows=tuple(rows),
        complete=complete,
        reason=reason,
        pages=pages,
        bytes=tally.bytes,
        digest=digest,
        present_columns=present_columns,
    )


def _next_page(
    spec: _Spec,
    paging: dict[str, Any],
    data: Any,
    page_rows: list[Any] | dict[str, Any],
    arguments: dict[str, Any],
    seen_cursors: set[Any],
) -> tuple[bool, dict[str, Any]]:
    if "cursor_arg" in paging:
        cursor = _cursor_value(_at(data, paging["next_cursor_path"]))
        has_more_path = paging.get("has_more_path")
        if isinstance(has_more_path, str) and has_more_path:
            if not _flag(spec, data, has_more_path):
                return False, arguments
            if cursor is None:
                raise FetchSpecError("fetch_paging_loop", f"fetch {spec.name}: more pages announced without a cursor")
        elif cursor is None:
            return False, arguments
        if cursor in seen_cursors:
            raise FetchSpecError("fetch_paging_loop", f"fetch {spec.name}: the upstream repeated a cursor")
        seen_cursors.add(cursor)
        return True, {**arguments, paging["cursor_arg"]: cursor}
    if "page_arg" in paging:
        per_page = arguments[paging["per_page_arg"]]
        if not page_rows or len(page_rows) < per_page:
            return False, arguments
        return True, {**arguments, paging["page_arg"]: arguments[paging["page_arg"]] + 1}
    return False, arguments


def _declared_columns(fetch: dict[str, Any]) -> tuple[tuple[str, str], ...]:
    raw = fetch.get("columns")
    key_column = fetch.get("key_column")
    key = ((key_column, "VARCHAR"),) if isinstance(key_column, str) and key_column else ()
    if not isinstance(raw, list):
        return key
    return key + tuple((str(c.get("name")), str(c.get("type"))) for c in raw if isinstance(c, dict))


def _budget_key(attribution: Any) -> str:
    return str(getattr(attribution, "budget_key", None) or "")


def _subject(attribution: Any) -> str:
    return str(getattr(attribution, "subject", None) or "this run")


def _run_sessions() -> Any:
    from connectors.mcp.run_sessions import RunSessions

    return RunSessions()


async def _tracked(fetch: dict[str, Any], principal: Any, report: _Report, **kwargs: Any) -> FetchResult:
    result = await _fetch_one(fetch, principal, report=report, **kwargs)
    if result.ok:
        report(result.pages, result.pages, PROGRESS_DONE)
    else:
        report(result.pages, None, PROGRESS_FAILED)
    return result


def _spawn(
    fetches: list[dict[str, Any]], principal: Any, progress: ProgressFn | None = None, **kwargs: Any
) -> list[asyncio.Task]:
    return [
        asyncio.create_task(_tracked(fetch, principal, _Report(progress, str(fetch.get("name") or "")), **kwargs))
        for fetch in fetches
    ]


async def run_fetches(
    fetches: list[dict[str, Any]],
    principal: Any,
    *,
    run_date: date,
    deadline: float,
    attribution: Any,
    admit: AdmitFn | None,
    limits: dict[str, Any] | FetchLimits | None = None,
    call: CallFn | None = None,
    budget: BudgetFn | None = None,
    worker_slots: threading.Semaphore | None = None,
    slot_wait_s: float = WORKER_SLOT_WAIT_S,
    clock: Clock = time.monotonic,
    resolve_tool: Callable[[str, str], str | None] | None = None,
    context_factory: Callable[[Any, Any], Any] | None = None,
    sessions: Any = None,
    progress: ProgressFn | None = None,
    honour_retry_after: bool = False,
) -> FetchRun:
    if admit is None:
        raise AdmissionRequired("run_fetches needs an admission check; it never runs fetches unchecked")
    raw_names = [fetch.get("name") if isinstance(fetch, dict) else None for fetch in fetches]
    names = [name for name in raw_names if isinstance(name, str) and name]
    if len(names) != len(fetches) or len(set(names)) != len(names):
        raise FetchSpecError("fetch_names_invalid", "every fetch needs its own non-empty name")
    bounds = limits if isinstance(limits, FetchLimits) else fetch_limits(limits)
    run_started = time.monotonic()
    pool = _RunPool(bounds.concurrency, worker_slots or _GLOBAL_SLOTS, slot_wait_s)
    state = _RunState(
        limits=bounds,
        deadline=deadline,
        pool=pool,
        clock=clock,
        page_slots=asyncio.Semaphore(bounds.page_concurrency),
        sessions=sessions if sessions is not None else _run_sessions(),
        honour_retry_after=honour_retry_after,
    )
    semaphore = asyncio.Semaphore(bounds.concurrency)
    if budget is None:

        def budget(budget_key: str, cap: int) -> bool:
            return reserve_fetch_call(budget_key, cap, timeout_ms=_remaining_ms(state))

    with without_request_memo():
        tasks = _spawn(
            fetches,
            principal,
            progress,
            run_date=run_date,
            state=state,
            semaphore=semaphore,
            attribution=attribution,
            call=call or _default_call,
            budget=budget,
            admit=admit,
            resolve_tool=resolve_tool or resolve_tool_id,
            context_factory=context_factory or _default_context,
        )
    deadline_hit = False
    try:
        if tasks:
            _, pending = await asyncio.wait(tasks, timeout=max(0.0, deadline - clock()))
            deadline_hit = bool(pending)
    finally:
        unfinished = [task for task in tasks if not task.done()]
        for task in unfinished:
            task.cancel()
        try:
            if unfinished:
                await asyncio.gather(*unfinished, return_exceptions=True)
        finally:
            closing = time.monotonic()
            try:
                await state.sessions.aclose()
            finally:
                pool.shutdown(wait=False, cancel_futures=True)
                closed = time.monotonic()
                logger.info(
                    "mcp run sessions closed",
                    extra={
                        "sessions_opened": int(getattr(state.sessions, "opened", 0) or 0),
                        "close_ms": int((closed - closing) * 1000),
                        "run_ms": int((closed - run_started) * 1000),
                    },
                )
    results: dict[str, FetchResult] = {}
    for fetch, name, task in zip(fetches, names, tasks):
        if task.cancelled():
            results[name] = FetchResult(
                name, DEADLINE, _declared_columns(fetch), reason="deadline", message="the run reached its time limit"
            )
        else:
            results[name] = task.result()
    deadline_hit = deadline_hit or any(result.kind == DEADLINE for result in results.values())
    digest = _set_digest((name, result.digest) for name, result in results.items())
    return FetchRun(run_date=run_date, resolved_args_digest=digest, fetches=results, deadline_hit=deadline_hit)
