from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

CANON_VERSION = 1
COMPILER_VERSION = 1

SUPPORTED_TIMEZONE = "UTC"
ALLOWED_GRAINS: tuple[str, ...] = ("day", "week", "month")
RESERVED_OUTPUT_NAMES = frozenset({"period", "value"})

MAX_EXPRESSION_CHARS = 2000
MAX_PREDICATES = 20
MAX_DIMENSIONS = 50
MAX_IDENTIFIER_CHARS = 128

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_CONTRACT_KEYS = frozenset(
    {
        "table",
        "aggregate",
        "required_predicates",
        "time_column",
        "time_column_cast",
        "timezone",
        "dimensions",
        "grains",
    }
)
TIME_COLUMN_CASTS: tuple[str, ...] = ("DATE", "TIMESTAMP")

_AGGREGATES: tuple[type[exp.Expression], ...] = (exp.Sum, exp.Count, exp.Avg, exp.Min, exp.Max)

_ARITHMETIC: tuple[type[exp.Expression], ...] = (exp.Add, exp.Sub, exp.Mul, exp.Div, exp.Mod, exp.Neg, exp.Paren)

_SCALAR_NODES: tuple[type[exp.Expression], ...] = (
    exp.Column,
    exp.Identifier,
    exp.Literal,
    exp.Null,
    exp.Boolean,
    exp.Case,
    exp.If,
    exp.Coalesce,
    exp.Nullif,
    exp.Cast,
    exp.DataType,
    *_ARITHMETIC,
)

_PREDICATE_NODES: tuple[type[exp.Expression], ...] = (
    exp.EQ,
    exp.NEQ,
    exp.GT,
    exp.GTE,
    exp.LT,
    exp.LTE,
    exp.Is,
    exp.In,
    exp.Between,
    exp.And,
    exp.Or,
    exp.Not,
    exp.Tuple,
)

_ALLOWED_CAST_TYPES = frozenset(
    {
        exp.DataType.Type.BOOLEAN,
        exp.DataType.Type.TINYINT,
        exp.DataType.Type.SMALLINT,
        exp.DataType.Type.INT,
        exp.DataType.Type.BIGINT,
        exp.DataType.Type.FLOAT,
        exp.DataType.Type.DOUBLE,
        exp.DataType.Type.DECIMAL,
        exp.DataType.Type.VARCHAR,
        exp.DataType.Type.TEXT,
        exp.DataType.Type.DATE,
        exp.DataType.Type.TIMESTAMP,
    }
)


@dataclass(frozen=True)
class Finding:
    path: str
    code: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return {"path": self.path, "code": self.code, "message": self.message}


class ContractInvalid(ValueError):
    def __init__(self, findings: list[Finding]):
        self.findings = findings
        super().__init__("; ".join(f"{f.path}: {f.code}" for f in findings))


def _parse_single(text: str, path: str) -> exp.Expression:
    if not isinstance(text, str) or not text.strip():
        raise ContractInvalid([Finding(path, "empty_expression", "expression must be a non-empty string")])
    if len(text) > MAX_EXPRESSION_CHARS:
        raise ContractInvalid(
            [Finding(path, "expression_too_long", f"expression exceeds {MAX_EXPRESSION_CHARS} characters")]
        )
    if "\x00" in text:
        raise ContractInvalid([Finding(path, "nul_character", "expression contains a NUL character")])
    try:
        statements = sqlglot.parse(text, read="duckdb")
    except (SqlglotError, RecursionError) as e:
        raise ContractInvalid([Finding(path, "unparseable", f"expression does not parse: {str(e)[:200]}")]) from None
    if len(statements) != 1 or statements[0] is None:
        raise ContractInvalid([Finding(path, "single_expression_required", "exactly one expression is allowed")])
    return statements[0]  # type: ignore[return-value]


def _check_nodes(
    node: exp.Expression,
    path: str,
    allowed: tuple[type[exp.Expression], ...],
    *,
    in_aggregate: bool,
    allow_aggregates: bool,
    findings: list[Finding],
) -> None:
    if isinstance(node, _AGGREGATES):
        if not allow_aggregates:
            findings.append(
                Finding(path, "aggregate_not_allowed", f"{type(node).__name__.upper()} is not allowed here")
            )
            return
        if in_aggregate:
            findings.append(Finding(path, "nested_aggregate", "aggregate functions cannot be nested"))
            return
        _check_aggregate(node, path, findings)
        return
    if isinstance(node, exp.Column):
        if not in_aggregate and allow_aggregates:
            findings.append(
                Finding(path, "column_outside_aggregate", f"column '{node.name}' must appear inside an aggregate")
            )
            return
        _check_column(node, path, findings)
        return
    if isinstance(node, exp.Literal):
        if node.is_string and "\x00" in node.this:
            findings.append(Finding(path, "nul_character", "string literal contains a NUL character"))
        return
    if isinstance(node, exp.Cast):
        _check_cast(node, path, findings)
    if isinstance(node, exp.In) and (
        node.args.get("query") is not None or node.args.get("unnest") is not None or node.args.get("field")
    ):
        findings.append(Finding(path, "in_subquery", "IN accepts a literal list only"))
        return
    if isinstance(node, exp.DataType):
        return
    if not isinstance(node, allowed):
        findings.append(Finding(path, "construct_not_allowed", f"{type(node).__name__} is not allowed"))
        return
    for child in node.iter_expressions():
        if isinstance(child, exp.DataType):
            continue
        _check_nodes(
            child,
            path,
            allowed,
            in_aggregate=in_aggregate,
            allow_aggregates=allow_aggregates,
            findings=findings,
        )


def _check_aggregate(node: exp.Expression, path: str, findings: list[Finding]) -> None:
    argument = node.this
    if isinstance(node, exp.Count):
        if isinstance(argument, exp.Star):
            if node.args.get("expressions") or set(node.args) - {"this", "expressions", "big_int"}:
                findings.append(Finding(path, "aggregate_modifier", "COUNT(*) takes no other arguments"))
            return
        if isinstance(argument, exp.Distinct):
            expressions = argument.expressions
            if len(expressions) != 1:
                findings.append(
                    Finding(path, "count_distinct_arity", "COUNT(DISTINCT ...) takes exactly one expression")
                )
                return
            argument = expressions[0]
    if argument is None or isinstance(argument, (exp.Star, exp.Distinct)):
        findings.append(Finding(path, "aggregate_argument", "aggregate argument must be a scalar expression"))
        return
    if node.args.get("expressions") or set(node.args) - {"this", "expressions", "big_int"}:
        findings.append(Finding(path, "aggregate_modifier", "aggregate modifiers are not allowed"))
        return
    _check_nodes(
        argument,
        path,
        _SCALAR_NODES + _PREDICATE_NODES,
        in_aggregate=True,
        allow_aggregates=True,
        findings=findings,
    )


def _check_column(node: exp.Column, path: str, findings: list[Finding]) -> None:
    if node.table or node.args.get("db") or node.args.get("catalog"):
        findings.append(Finding(path, "qualified_column", f"column '{node.sql()}' must not be qualified"))
        return
    name = node.name
    if not _IDENTIFIER.match(name) or len(name) > MAX_IDENTIFIER_CHARS:
        findings.append(Finding(path, "invalid_identifier", f"column '{name}' is not a plain identifier"))


def _cast_params_within_bounds(kind: Any, values: list[int]) -> bool:
    if kind == exp.DataType.Type.DECIMAL:
        precision = values[0]
        scale = values[1] if len(values) == 2 else 0
        return len(values) <= 2 and 1 <= precision <= 38 and 0 <= scale <= precision
    return False


def _check_cast(node: exp.Cast, path: str, findings: list[Finding]) -> None:
    target = node.args.get("to")
    if not isinstance(target, exp.DataType) or target.this not in _ALLOWED_CAST_TYPES:
        findings.append(Finding(path, "cast_type_not_allowed", "CAST target type is not allowed"))
        return
    if target.args.get("nested") or target.args.get("kind"):
        findings.append(Finding(path, "cast_type_not_allowed", "nested CAST types are not allowed"))
        return
    values: list[int] = []
    for param in target.expressions:
        if not (
            isinstance(param, exp.DataTypeParam)
            and isinstance(param.this, exp.Literal)
            and not param.this.is_string
            and param.this.this.isdigit()
        ):
            findings.append(Finding(path, "cast_type_not_allowed", "CAST type parameters must be integers"))
            return
        values.append(int(param.this.this))
    if values and not _cast_params_within_bounds(target.this, values):
        findings.append(Finding(path, "cast_type_not_allowed", "CAST type parameters are out of range"))
        return
    if node.args.get("format") is not None:
        findings.append(Finding(path, "cast_format_not_allowed", "CAST formats are not allowed"))


def _canonical_sql(node: exp.Expression) -> str:
    return node.sql(dialect="duckdb", comments=False)


def _count_aggregates(node: exp.Expression) -> int:
    return sum(1 for _ in node.find_all(*_AGGREGATES))


def canonical_aggregate(text: str, path: str = "aggregate") -> str:
    node = _parse_single(text, path)
    findings: list[Finding] = []
    _check_nodes(
        node,
        path,
        _SCALAR_NODES + _PREDICATE_NODES,
        in_aggregate=False,
        allow_aggregates=True,
        findings=findings,
    )
    if not findings and _count_aggregates(node) == 0:
        findings.append(Finding(path, "aggregate_required", "expression must contain an aggregate function"))
    if findings:
        raise ContractInvalid(findings)
    return _canonical_sql(node)


def canonical_predicate(text: str, path: str) -> str:
    node = _parse_single(text, path)
    findings: list[Finding] = []
    _check_nodes(
        node,
        path,
        _SCALAR_NODES + _PREDICATE_NODES,
        in_aggregate=False,
        allow_aggregates=False,
        findings=findings,
    )
    inner = node
    while isinstance(inner, exp.Paren):
        inner = inner.this
    if not findings and not isinstance(inner, _PREDICATE_NODES + (exp.Boolean,)):
        findings.append(Finding(path, "not_a_predicate", "expression must be a boolean predicate"))
    if findings:
        raise ContractInvalid(findings)
    return _canonical_sql(node)


def _identifier_findings(value: Any, path: str) -> list[Finding]:
    if not isinstance(value, str) or not _IDENTIFIER.match(value) or len(value) > MAX_IDENTIFIER_CHARS:
        return [Finding(path, "invalid_identifier", "must be a plain identifier ([A-Za-z_][A-Za-z0-9_]*)")]
    return []


def normalize_contract(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ContractInvalid([Finding("contract", "not_an_object", "contract must be an object")])
    findings: list[Finding] = []
    for key in sorted(set(raw) - _CONTRACT_KEYS):
        findings.append(Finding(key, "unknown_key", f"unknown contract key '{key}'"))

    table = raw.get("table")
    if not isinstance(table, str) or not table.strip() or len(table) > 256 or "\x00" in table:
        findings.append(Finding("table", "invalid_table", "table must be a registered table id"))

    timezone = raw.get("timezone", SUPPORTED_TIMEZONE)
    if timezone != SUPPORTED_TIMEZONE:
        findings.append(Finding("timezone", "unsupported_timezone", f"only '{SUPPORTED_TIMEZONE}' is supported"))

    time_column = raw.get("time_column")
    findings.extend(_identifier_findings(time_column, "time_column"))

    time_column_cast = raw.get("time_column_cast")
    if time_column_cast is not None and time_column_cast not in TIME_COLUMN_CASTS:
        findings.append(
            Finding("time_column_cast", "invalid_time_column_cast", f"must be one of {list(TIME_COLUMN_CASTS)}")
        )

    aggregate = ""
    try:
        aggregate = canonical_aggregate(raw.get("aggregate") or "", "aggregate")
    except ContractInvalid as e:
        findings.extend(e.findings)

    predicates: list[str] = []
    raw_predicates = raw.get("required_predicates", [])
    if not isinstance(raw_predicates, list) or len(raw_predicates) > MAX_PREDICATES:
        findings.append(
            Finding("required_predicates", "invalid_predicates", f"must be a list of at most {MAX_PREDICATES} items")
        )
    else:
        for index, item in enumerate(raw_predicates):
            try:
                predicates.append(canonical_predicate(item, f"required_predicates[{index}]"))
            except ContractInvalid as e:
                findings.extend(e.findings)

    dimensions: list[str] = []
    raw_dimensions = raw.get("dimensions", [])
    if not isinstance(raw_dimensions, list) or len(raw_dimensions) > MAX_DIMENSIONS:
        findings.append(
            Finding("dimensions", "invalid_dimensions", f"must be a list of at most {MAX_DIMENSIONS} names")
        )
    else:
        for index, item in enumerate(raw_dimensions):
            item_findings = _identifier_findings(item, f"dimensions[{index}]")
            if not item_findings and item.lower() in RESERVED_OUTPUT_NAMES:
                item_findings = [
                    Finding(f"dimensions[{index}]", "reserved_name", f"'{item}' is a reserved output name")
                ]
            findings.extend(item_findings)
            if not item_findings:
                dimensions.append(item)
        if len({d.lower() for d in dimensions}) != len(dimensions):
            findings.append(Finding("dimensions", "duplicate_dimension", "dimensions must be unique"))

    grains: list[str] = []
    raw_grains = raw.get("grains", [])
    if not isinstance(raw_grains, list) or any(g not in ALLOWED_GRAINS for g in raw_grains):
        findings.append(Finding("grains", "invalid_grains", f"must be a subset of {list(ALLOWED_GRAINS)}"))
    else:
        grains = [g for g in ALLOWED_GRAINS if g in raw_grains]

    if findings:
        raise ContractInvalid(findings)
    normalized: dict[str, Any] = {
        "table": str(table).strip(),
        "aggregate": aggregate,
        "required_predicates": sorted(set(predicates)),
        "time_column": time_column,
        "timezone": SUPPORTED_TIMEZONE,
        "dimensions": sorted(dimensions, key=str.lower),
        "grains": grains,
    }
    if time_column_cast is not None:
        normalized["time_column_cast"] = time_column_cast
    return normalized


_HASHED_METRIC_FIELDS: tuple[str, ...] = (
    "id",
    "source",
    "source_ref",
    "table_name",
    "tables",
    "expression",
    "sql",
    "sql_variants",
    "validation",
    "filters",
    "dimensions",
    "time_column",
    "grain",
    "type",
    "unit",
)


def _plain(value: Any) -> Any:
    if isinstance(value, tuple):
        return [_plain(v) for v in value]
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    return value


def definition_snapshot(metric: dict[str, Any], contract: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "canon": CANON_VERSION,
        "compiler": COMPILER_VERSION,
        "metric": {field: _plain(metric.get(field)) for field in _HASHED_METRIC_FIELDS},
        "contract": _plain(contract),
    }


def hash_snapshot(snapshot: dict[str, Any]) -> str:
    canonical = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def definition_hash(metric: dict[str, Any], contract: dict[str, Any] | None) -> str:
    return hash_snapshot(definition_snapshot(metric, contract))


def prefill_contract(
    metric: dict[str, Any], table_id: str | None, time_column_cast: str | None = None
) -> dict[str, Any]:
    time_column = metric.get("time_column")
    prefilled: dict[str, Any] = {
        "table": table_id or "",
        "aggregate": metric.get("expression") or "",
        "required_predicates": list(metric.get("filters") or []),
        "time_column": time_column or "",
        "timezone": SUPPORTED_TIMEZONE,
        "dimensions": list(metric.get("dimensions") or []),
        "grains": [],
    }
    if time_column_cast is not None:
        prefilled["time_column_cast"] = time_column_cast
    return prefilled
