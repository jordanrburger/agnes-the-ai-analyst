from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, localcontext
from typing import Any

from src.semantic.certified_query import CertifiedQueryError

MAX_ROWS = 1000
MAX_COLUMNS = 100
MAX_BYTES = 1024 * 1024
DIFF_LIMIT = 10
CELL_PREVIEW_CHARS = 100

_NUMBER = re.compile(r"^[+-]?\d+(\.\d+)?([eE][+-]?\d+)?$")
_MAX_NUMBER_CHARS = 64
_MAX_TOLERANCE_EXPONENT = 30
_PRECISION = 120


@dataclass(frozen=True)
class Tabular:
    columns: list[str]
    rows: list[list[Any]]


@dataclass(frozen=True)
class Tolerance:
    absolute: Decimal = Decimal(0)
    relative: Decimal = Decimal(0)

    @property
    def is_zero(self) -> bool:
        return self.absolute == 0 and self.relative == 0

    def as_dict(self) -> dict[str, str]:
        return {"abs": format(self.absolute, "f"), "rel": format(self.relative, "f")}


@dataclass(frozen=True)
class Comparison:
    match: bool
    diff: dict[str, Any] | None = None


def parse_tolerance(raw: Any) -> Tolerance:
    if raw is None:
        return Tolerance()
    if not isinstance(raw, dict) or set(raw) - {"abs", "rel"}:
        raise CertifiedQueryError("invalid_tolerance", "tolerance must be an object with 'abs' and/or 'rel'")
    parts: dict[str, Decimal] = {}
    for key in ("abs", "rel"):
        value = raw.get(key, 0)
        if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
            raise CertifiedQueryError("invalid_tolerance", f"tolerance.{key} must be a number")
        text = str(value)
        if len(text) > _MAX_NUMBER_CHARS:
            raise CertifiedQueryError("invalid_tolerance", f"tolerance.{key} is too long")
        try:
            number = Decimal(text)
        except InvalidOperation:
            raise CertifiedQueryError("invalid_tolerance", f"tolerance.{key} must be a number") from None
        if not number.is_finite() or number < 0:
            raise CertifiedQueryError("invalid_tolerance", f"tolerance.{key} must be finite and not negative")
        if number != 0 and abs(number.adjusted()) > _MAX_TOLERANCE_EXPONENT:
            raise CertifiedQueryError("invalid_tolerance", f"tolerance.{key} is out of range")
        parts[key] = number if number != 0 else Decimal(0)
    return Tolerance(parts["abs"], parts["rel"])


def _json_size(value: Any) -> int:
    return len(json.dumps(value, allow_nan=False, separators=(",", ":")).encode("utf-8"))


def normalize_expected(raw: Any) -> Tabular:
    if not isinstance(raw, dict) or set(raw) != {"columns", "rows"}:
        raise CertifiedQueryError("invalid_expected_result", "expected_result must be {columns: [...], rows: [...]}")
    return _tabular(raw["columns"], raw["rows"], "invalid_expected_result", "expected_result_too_large")


def normalize_actual(columns: Any, rows: Any) -> Tabular:
    return _tabular(list(columns), [list(r) for r in rows], "invalid_actual_result", "actual_result_too_large")


def _tabular(columns: Any, rows: Any, invalid: str, too_large: str) -> Tabular:
    if not isinstance(columns, list) or not columns or len(columns) > MAX_COLUMNS:
        raise CertifiedQueryError(invalid, f"columns must be a list of 1-{MAX_COLUMNS} names")
    if not all(isinstance(c, str) and c for c in columns):
        raise CertifiedQueryError(invalid, "column names must be non-empty strings")
    if len(set(columns)) != len(columns):
        raise CertifiedQueryError(
            "duplicate_columns" if invalid == "invalid_actual_result" else invalid, "column names must be unique"
        )
    if not isinstance(rows, list):
        raise CertifiedQueryError(invalid, "rows must be a list")
    if len(rows) > MAX_ROWS:
        raise CertifiedQueryError(too_large, f"the result has more than {MAX_ROWS} rows")
    for row in rows:
        if not isinstance(row, list) or len(row) != len(columns):
            raise CertifiedQueryError(invalid, "every row must be a list with one cell per column")
    try:
        size = _json_size({"columns": columns, "rows": rows})
    except (TypeError, ValueError):
        raise CertifiedQueryError(invalid, "cells must be JSON values without NaN or infinity") from None
    if size > MAX_BYTES:
        raise CertifiedQueryError(too_large, f"the result is larger than {MAX_BYTES} bytes")
    return Tabular(columns, rows)


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        number = Decimal(repr(value))
        return number if number.is_finite() else None
    if isinstance(value, str) and len(value) <= _MAX_NUMBER_CHARS and _NUMBER.match(value):
        return Decimal(value)
    return None


def _numeric_columns(expected: Tabular, actual: Tabular) -> list[bool]:
    flags = []
    for index in range(len(expected.columns)):
        flags.append(
            all(
                row[index] is None or _decimal(row[index]) is not None
                for table in (expected, actual)
                for row in table.rows
            )
        )
    return flags


def _exact(value: Any) -> str:
    return json.dumps(value, sort_keys=True, allow_nan=True)


def _cell_key(value: Any, numeric: bool) -> Any:
    if value is None:
        return None
    if numeric:
        return ("n", _decimal(value))
    return ("e", _exact(value))


def _row_key(row: list[Any], numeric: list[bool]) -> tuple:
    return tuple(_cell_key(v, n) for v, n in zip(row, numeric))


def _cells_equal(expected: Any, actual: Any, numeric: bool, tolerance: Tolerance) -> bool:
    if expected is None or actual is None:
        return expected is None and actual is None
    if not numeric:
        return _exact(expected) == _exact(actual)
    e, a = _decimal(expected), _decimal(actual)
    if e is None or a is None:
        return False
    with localcontext() as ctx:
        ctx.prec = _PRECISION
        return abs(a - e) <= max(tolerance.absolute, tolerance.relative * abs(e))


def _preview(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    text = value if isinstance(value, str) else _exact(value)
    return text if len(text) <= CELL_PREVIEW_CHARS else text[:CELL_PREVIEW_CHARS] + "..."


def _row_preview(row: list[Any]) -> list[Any]:
    return [_preview(v) for v in row]


def compare(expected: Tabular, actual: Tabular, *, ordered: bool, tolerance: Tolerance) -> Comparison:
    if expected.columns != actual.columns:
        return Comparison(
            False,
            {
                "kind": "columns",
                "expected_columns": expected.columns[:MAX_COLUMNS],
                "actual_columns": actual.columns[:MAX_COLUMNS],
            },
        )
    numeric = _numeric_columns(expected, actual)
    counts = {"expected_rows": len(expected.rows), "actual_rows": len(actual.rows)}
    if ordered or (len(expected.rows) <= 1 and len(actual.rows) <= 1):
        return _compare_ordered(expected, actual, numeric, tolerance, counts)
    if not tolerance.is_zero:
        if len(expected.rows) != len(actual.rows):
            return Comparison(False, {"kind": "row_count", **counts, "differences": []})
        raise CertifiedQueryError(
            "order_by_required", "a tolerance on a result of several rows needs an outermost ORDER BY"
        )
    return _compare_unordered(expected, actual, numeric, counts)


def _compare_ordered(
    expected: Tabular, actual: Tabular, numeric: list[bool], tolerance: Tolerance, counts: dict[str, int]
) -> Comparison:
    differences: list[dict[str, Any]] = []
    mismatched_rows = 0
    for index, (erow, arow) in enumerate(zip(expected.rows, actual.rows)):
        row_differs = False
        for col, (e, a) in enumerate(zip(erow, arow)):
            if not _cells_equal(e, a, numeric[col], tolerance):
                row_differs = True
                if len(differences) < DIFF_LIMIT:
                    differences.append(
                        {"row": index, "column": expected.columns[col], "expected": _preview(e), "actual": _preview(a)}
                    )
        mismatched_rows += row_differs
    if counts["expected_rows"] == counts["actual_rows"] and not mismatched_rows:
        return Comparison(True)
    kind = "row_count" if counts["expected_rows"] != counts["actual_rows"] else "cells"
    return Comparison(False, {"kind": kind, **counts, "mismatched_rows": mismatched_rows, "differences": differences})


def _compare_unordered(expected: Tabular, actual: Tabular, numeric: list[bool], counts: dict[str, int]) -> Comparison:
    want: Counter = Counter()
    have: Counter = Counter()
    sample: dict[tuple, list[Any]] = {}
    for row in expected.rows:
        key = _row_key(row, numeric)
        want[key] += 1
        sample.setdefault(key, row)
    for row in actual.rows:
        key = _row_key(row, numeric)
        have[key] += 1
        sample.setdefault(key, row)
    if want == have:
        return Comparison(True)
    missing = want - have
    unexpected = have - want
    kind = "row_count" if counts["expected_rows"] != counts["actual_rows"] else "rows"
    return Comparison(
        False,
        {
            "kind": kind,
            **counts,
            "missing_rows": [_row_preview(sample[k]) for k in list(missing)[:DIFF_LIMIT]],
            "unexpected_rows": [_row_preview(sample[k]) for k in list(unexpected)[:DIFF_LIMIT]],
            "missing_count": sum(missing.values()),
            "unexpected_count": sum(unexpected.values()),
        },
    )


def require_order_for_tolerance(expected: Tabular, tolerance: Tolerance, ordered: bool) -> None:
    if not ordered and not tolerance.is_zero and len(expected.rows) > 1:
        raise CertifiedQueryError(
            "order_by_required", "a tolerance on a result of several rows needs an outermost ORDER BY"
        )
