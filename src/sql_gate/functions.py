from __future__ import annotations

from pathlib import Path
from typing import Literal

GATE_EXTENSIONS: tuple[str, ...] = ("json", "parquet", "icu")
TABLE_FUNCTION_ALLOWLIST: frozenset[str] = frozenset({"unnest", "range", "generate_series"})
_HERE = Path(__file__).parent


def _read(name: str) -> frozenset[str]:
    lines = (_HERE / name).read_text(encoding="utf-8").splitlines()
    return frozenset(line.strip().lower() for line in lines if line.strip())


ALLOWED = _read("functions_allowed.txt")
DENIED = _read("functions_denied.txt")


def inventory(conn) -> set[str]:
    rows = conn.execute(
        "SELECT DISTINCT lower(function_name) FROM duckdb_functions() "
        "WHERE function_type IN ('scalar', 'aggregate', 'macro', 'table', 'pragma', 'table_macro')"
    ).fetchall()
    return {row[0] for row in rows}


def function_allowed(name: str, kind: Literal["scalar", "table"]) -> bool:
    lowered = name.lower()
    if lowered in DENIED:
        return False
    if kind == "table":
        return lowered in TABLE_FUNCTION_ALLOWLIST
    return lowered in ALLOWED
