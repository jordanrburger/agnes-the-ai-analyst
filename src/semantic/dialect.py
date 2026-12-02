"""Pick the SQL a DuckDB-backed instance can actually run.

The vendored, pinned Ossie schema's ``$defs.Dialect`` enum only accepts
``ANSI_SQL``, ``SNOWFLAKE``, ``MDX``, ``TABLEAU``, ``DATABRICKS``, ``MAQL``,
``BIGQUERY`` — there is no ``DUCKDB`` value, so no document can actually
declare ``dialect: DUCKDB`` today (it would fail schema validation). ANSI_SQL
is therefore the only dialect that is both authorable and locally runnable.

``_PREFERRED`` still lists DUCKDB ahead of ANSI_SQL as a dormant preference:
cheap forward-compat for if/when the vendored schema grows a DUCKDB value, at
zero cost today since it can never match. See
``tests/test_semantic_dialect.py::test_vendored_schema_does_not_offer_duckdb_as_a_dialect``
for the pin that flags the day this needs conscious re-activation.

Anything not locally runnable is reported as unusable WITH ITS REASON rather
than spliced into a query: a warehouse-specific fragment that happens to parse
is more dangerous than one that fails.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

_PREFERRED = ("DUCKDB", "ANSI_SQL")  # DUCKDB is dormant — see module docstring
OSSIE_SQL_DIALECT = "OSSIE_SQL_2026"


def expression_dialects(expression: Any) -> list[dict]:
    if not isinstance(expression, dict):
        return []
    declared = [d for d in expression.get("dialects") or [] if isinstance(d, dict)]
    sql = expression.get("sql")
    if isinstance(sql, str) and sql:
        declared = [
            {"dialect": OSSIE_SQL_DIALECT, "expression": sql},
            *(d for d in declared if d.get("dialect") != OSSIE_SQL_DIALECT),
        ]
    return declared


def resolve_expression(expression: dict) -> tuple[str | None, str | None]:
    dialects = expression_dialects(expression)
    by_name = {
        d.get("dialect"): d.get("expression")
        for d in dialects
        if d.get("expression") and isinstance(d.get("dialect"), str)
    }

    for name in _PREFERRED:
        if by_name.get(name):
            return by_name[name], None

    if not by_name:
        return None, "no expression in any usable dialect"
    offered = ", ".join(sorted(by_name))
    return None, f"only warehouse-specific dialects offered ({offered}); no DUCKDB or ANSI_SQL"


def resolve_expression_any(expression: dict) -> tuple[str | None, str | None, bool]:
    """Resolve one metric expression the way :func:`resolve_expression` does,
    but instead of reporting a warehouse-only expression as unusable, fall
    back to it — so a caller (the projector) can still store the raw SQL
    rather than dropping the metric.

    Returns ``(sql, dialect, locally_runnable)``:

    - a local dialect (DUCKDB, then ANSI_SQL) is offered: its SQL, its name,
      ``True`` — identical precedence and value to :func:`resolve_expression`.
    - only warehouse-specific dialect(s) offered: the first one declared (by
      document order — not alphabetical, not arbitrary dict order), its name,
      ``False``. The raw expression is warehouse-flavour SQL, not something
      this instance can run locally; the caller is responsible for saying so.
    - no expression in any dialect: ``(None, None, False)``.
    """
    dialects = expression_dialects(expression)
    by_name = {
        d.get("dialect"): d.get("expression")
        for d in dialects
        if d.get("expression") and isinstance(d.get("dialect"), str)
    }

    for name in _PREFERRED:
        if by_name.get(name):
            return by_name[name], name, True

    for d in dialects:
        name = d.get("dialect")
        sql = d.get("expression")
        if sql and isinstance(name, str):
            return sql, name, False

    return None, None, False


_SQLGLOT_READERS = {"SNOWFLAKE": "snowflake", "BIGQUERY": "bigquery"}


@dataclass(frozen=True)
class LocalExpression:
    sql: str | None
    dialect: str | None
    locally_runnable: bool
    translated_from: str | None = None
    original: str | None = None


def passes_local_gate(fragment: str) -> bool:
    from src.sql_gate.functions import function_allowed
    from src.sql_gate.parse import Refusal, parse_sql
    from src.sql_length import max_inspected_sql_bytes

    parsed = parse_sql(f"SELECT {fragment}", max_bytes=max_inspected_sql_bytes())
    if isinstance(parsed, Refusal) or parsed.catalog_listing:
        return False
    return all(function_allowed(f.name, f.kind) for f in parsed.functions)


def passes_portable_gate(fragment: str) -> bool:
    import sqlglot
    from sqlglot import exp
    from sqlglot.errors import SqlglotError

    from src.sql_gate.parse import Refusal, parse_sql
    from src.sql_length import max_inspected_sql_bytes

    if not passes_local_gate(fragment):
        return False
    parsed = parse_sql(f"SELECT {fragment}", max_bytes=max_inspected_sql_bytes())
    if isinstance(parsed, Refusal) or parsed.relations:
        return False
    try:
        statements = sqlglot.parse(f"SELECT {fragment}", read="duckdb")
    except SqlglotError:
        return False
    if len(statements) != 1 or not isinstance(statements[0], exp.Select):
        return False
    select = statements[0]
    extra = {key for key, value in select.args.items() if value and key != "expressions"}
    return len(select.expressions) == 1 and not extra and "--" not in fragment and "/*" not in fragment


def translate_to_duckdb(fragment: str, dialect: str | None) -> str | None:
    reader = _SQLGLOT_READERS.get(dialect or "")
    if reader is None:
        return None
    import sqlglot
    from sqlglot.errors import ErrorLevel, SqlglotError

    try:
        statements = sqlglot.parse(fragment, read=reader, error_level=ErrorLevel.RAISE)
        if len(statements) != 1 or statements[0] is None:
            return None
        translated = statements[0].sql(dialect="duckdb", unsupported_level=ErrorLevel.RAISE, comments=False)
    except SqlglotError:
        return None
    return translated if translated and passes_local_gate(translated) else None


UNKNOWN_WAREHOUSE_DIALECT = "warehouse (unknown dialect)"
UNKNOWN_DIALECT_METRICS_KEY = "unknown_dialect_metrics"


def resolve_unknown_dialect_expression(sql: str | None) -> LocalExpression:
    if not sql:
        return LocalExpression(None, None, False)
    if passes_local_gate(sql):
        return LocalExpression(sql, "ANSI_SQL", True)
    return LocalExpression(sql, UNKNOWN_WAREHOUSE_DIALECT, False)


SERVER_SIDE_NOTE_MARKER = "not locally runnable; run server-side"
UNKNOWN_DIALECT_NOTE = f"{UNKNOWN_WAREHOUSE_DIALECT} expression — {SERVER_SIDE_NOTE_MARKER} on the source warehouse."


def _agnes_data(ext: Any) -> dict:
    if not isinstance(ext, dict) or str(ext.get("vendor_name") or "").casefold() != "agnes":
        return {}
    raw = ext.get("data")
    if isinstance(raw, dict):
        return raw
    try:
        data = json.loads(raw or "")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def unknown_dialect_metrics(model: dict) -> list[dict]:
    entries: list[dict] = []
    for ext in model.get("custom_extensions") or []:
        stored = _agnes_data(ext).get(UNKNOWN_DIALECT_METRICS_KEY)
        if isinstance(stored, list):
            entries.extend(entry for entry in stored if isinstance(entry, dict))
    return entries


def model_metrics(model: dict) -> list[dict]:
    declared = [metric for metric in model.get("metrics") or [] if isinstance(metric, dict)]
    return declared + unknown_dialect_metrics(model)


def is_unknown_dialect_metric(metric: dict) -> bool:
    return "expression" not in metric and isinstance(metric.get("sql"), str)


def unknown_dialect_view(entry: dict) -> dict:
    return {
        **entry,
        "dialect": UNKNOWN_WAREHOUSE_DIALECT,
        "local_expression": {"dialect": None, "expression": None, "reason": UNKNOWN_DIALECT_NOTE},
    }


def _warehouse_variants(expression: dict) -> list[tuple[str, str]]:
    return [
        (d["dialect"], d["expression"])
        for d in expression_dialects(expression)
        if d.get("expression") and isinstance(d.get("dialect"), str)
    ]


def resolve_local_expression(expression: dict) -> LocalExpression:
    sql, dialect, locally_runnable = resolve_expression_any(expression)
    if sql is None or locally_runnable:
        return LocalExpression(sql, dialect, locally_runnable)
    portable = next(
        (d.get("expression") for d in expression_dialects(expression) if d.get("dialect") == OSSIE_SQL_DIALECT),
        None,
    )
    if isinstance(portable, str) and portable and passes_portable_gate(portable):
        return LocalExpression(portable, "ANSI_SQL", True)
    for variant_dialect, variant_sql in _warehouse_variants(expression):
        translated = translate_to_duckdb(variant_sql, variant_dialect)
        if translated is not None:
            return LocalExpression(translated, "DUCKDB", True, translated_from=variant_dialect, original=variant_sql)
    return LocalExpression(sql, dialect, False)


DESCRIPTIVE_ONLY_DIALECTS = frozenset({"DAX", "MDX", "TABLEAU", "MAQL"})
PLACEHOLDER_EXPRESSIONS = frozenset({"null", "blank()"})
DEFINITION_ONLY_NOTE_MARKER = "definition only"


def definition_only_note(dialect: str | None) -> str:
    return (
        f"{dialect or 'This'} expression — {DEFINITION_ONLY_NOTE_MARKER}: Agnes cannot run it anywhere. "
        "Show the definition and say it cannot be calculated; never present a number, 0 or an empty result for it."
    )


def is_placeholder_expression(text: Any) -> bool:
    if not isinstance(text, str):
        return False
    flattened = "".join(text.split()).casefold()
    while flattened.startswith("(") and flattened.endswith(")"):
        flattened = flattened[1:-1]
    return flattened in PLACEHOLDER_EXPRESSIONS


def definition_only_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("semantic_ossie_0_3"))


def definition_only_dialect(expression: Any) -> str | None:
    if not isinstance(expression, dict):
        return None
    resolved = resolve_local_expression(expression)
    if resolved.sql is None or resolved.locally_runnable:
        return None
    allowed = (DESCRIPTIVE_ONLY_DIALECTS if definition_only_enabled() else frozenset({"DAX"})) | {OSSIE_SQL_DIALECT}
    if any(name not in allowed for name, _ in _warehouse_variants(expression)):
        return None
    return resolved.dialect


def count_definition_only_metrics(metrics: list) -> int:
    return sum(
        1 for metric in metrics or [] if isinstance(metric, dict) and definition_only_dialect(metric.get("expression"))
    )


def count_warehouse_only_metrics(
    metrics: list,
    unknown_dialect_metrics: list | None = None,
    projected_server_side: dict[str, bool] | None = None,
) -> int:
    projected = projected_server_side or {}
    candidates = [
        (metric.get("name"), resolve_local_expression(metric.get("expression") or {}))
        for metric in metrics or []
        if isinstance(metric, dict) and not definition_only_dialect(metric.get("expression"))
    ] + [
        (metric.get("name"), resolve_unknown_dialect_expression(metric.get("sql")))
        for metric in unknown_dialect_metrics or []
        if isinstance(metric, dict)
    ]
    return sum(
        1
        for name, resolved in candidates
        if projected.get(name, resolved.sql is not None and not resolved.locally_runnable)
    )
