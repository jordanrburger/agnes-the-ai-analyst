from __future__ import annotations

from pathlib import Path

from src.sql_ident import quote_ident

DECIMAL_MAX_DIGITS = 38
_CANDIDATE_TYPES = ("BIGINT", "DOUBLE")
_WHOLE_NUMBER = "[+-]?[0-9]+"


def _options(delim: str | None) -> str:
    return f", delim={_quote_literal(delim)}" if delim is not None else ""


def _quote_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def exact_integer_types(conn, path: Path | str, *, delim: str | None = None) -> dict[str, str]:
    options = _options(delim)
    described = conn.execute(f"DESCRIBE SELECT * FROM read_csv_auto(?{options})", [str(path)]).fetchall()
    candidates = [row[0] for row in described if row[1] in _CANDIDATE_TYPES]
    if not candidates:
        return {}
    text = f"read_csv_auto(?{options}, all_varchar=true)"
    if [row[0] for row in conn.execute(f"DESCRIBE SELECT * FROM {text}", [str(path)]).fetchall()] != [
        row[0] for row in described
    ]:
        return {}
    cells = ", ".join(f"NULLIF(trim({quote_ident(name)}), '') AS v{i}" for i, name in enumerate(candidates))
    stats = ", ".join(
        f"count(v{i}) FILTER (WHERE NOT regexp_full_match(v{i}, '{_WHOLE_NUMBER}')), "
        f"count(v{i}) FILTER (WHERE TRY_CAST(v{i} AS BIGINT) IS NULL), "
        f"max(length(regexp_replace(v{i}, '^[+-]?0*', '')))"
        for i in range(len(candidates))
    )
    row = conn.execute(f"SELECT {stats} FROM (SELECT {cells} FROM {text})", [str(path)]).fetchone()
    types: dict[str, str] = {}
    for i, name in enumerate(candidates):
        not_whole, beyond_bigint, digits = row[3 * i : 3 * i + 3]
        if not_whole == 0 and beyond_bigint > 0:
            types[name] = "VARCHAR" if digits > DECIMAL_MAX_DIGITS else f"DECIMAL({DECIMAL_MAX_DIGITS},0)"
    return types


def csv_relation(conn, path: Path | str, *, delim: str | None = None) -> tuple[str, list]:
    types = exact_integer_types(conn, path, delim=delim)
    options = _options(delim)
    if not types:
        return f"read_csv_auto(?{options})", [str(path)]
    return f"read_csv_auto(?{options}, types=?)", [str(path), types]
