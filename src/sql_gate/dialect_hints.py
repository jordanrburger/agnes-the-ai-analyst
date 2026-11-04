from __future__ import annotations

DUCKDB_EQUIVALENTS: dict[str, str] = {
    "iff": "if(condition, a, b) or CASE WHEN condition THEN a ELSE b END",
    "nvl": "coalesce(a, b)",
    "nvl2": "CASE WHEN a IS NOT NULL THEN b ELSE c END",
    "zeroifnull": "coalesce(x, 0)",
    "nullifzero": "nullif(x, 0)",
    "div0": "CASE WHEN b = 0 THEN 0 ELSE a / b END",
    "safe_divide": "CASE WHEN b = 0 THEN NULL ELSE a / b END",
    "to_varchar": "CAST(x AS VARCHAR), or strftime(x, format) for a date",
    "to_char": "CAST(x AS VARCHAR), or strftime(x, format) for a date",
    "format_date": "strftime(x, format)",
    "to_number": "CAST(x AS DECIMAL)",
    "to_decimal": "CAST(x AS DECIMAL)",
    "try_to_number": "TRY_CAST(x AS DECIMAL)",
    "to_date": "CAST(x AS DATE), or strptime(x, format)::DATE",
    "dateadd": "x + INTERVAL n unit, e.g. order_date + INTERVAL 3 DAY",
    "array_size": "len(x)",
    "convert_timezone": "timezone(zone, x)",
}


def duckdb_equivalent_hint(name: str) -> str:
    equivalent = DUCKDB_EQUIVALENTS.get(name.lower())
    return f" In DuckDB, use {equivalent}." if equivalent else ""
