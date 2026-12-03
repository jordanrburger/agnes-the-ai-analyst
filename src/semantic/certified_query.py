from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, cast

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from src.semantic.metric_compiler import INT64_MAX, INT64_MIN, CompileError, literal

CANON_VERSION = 1
MAX_SQL_CHARS = 20_000
MAX_PARAMETERS = 20
HARD_MAX_PARAMETERS = 100
MAX_ALLOWED_VALUES = 100
MAX_STRING_VALUE_CHARS = 1000
PARAM_TYPES = ("string", "int", "float", "bool", "date")
LIST_TYPES = ("string[]", "int[]")
MAX_LIST_ITEMS = 100

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_PLACEHOLDER_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SPEC_KEYS = frozenset({"name", "type", "required", "default", "allowed", "min", "max", "format"})
_YEAR_MONTH = re.compile(r"^[0-9]{4}-(0[1-9]|1[0-2])$")
PARAM_FORMATS: dict[str, tuple[re.Pattern[str], str]] = {
    "year_month": (_YEAR_MONTH, "a year and month YYYY-MM with the month 01 to 12, such as 2026-01"),
}
_FORMAT_TYPES = ("string", "string[]")
_SENTINEL_PREFIX = "__cqp_"
_IS_FOLLOWS = re.compile(r"\s*IS\b", re.IGNORECASE)

_COMPARISONS = (
    exp.EQ,
    exp.NEQ,
    exp.GT,
    exp.GTE,
    exp.LT,
    exp.LTE,
    exp.NullSafeEQ,
    exp.NullSafeNEQ,
    exp.Like,
    exp.ILike,
)
_SET_RETURNING = (exp.Unnest, exp.Explode, exp.ExplodeOuter, exp.Posexplode, exp.GenerateSeries)
_TABLE_SOURCES = (exp.Table, exp.Lateral, exp.From, exp.Join)


class CertifiedQueryError(ValueError):
    def __init__(self, code: str, message: str, **extra: Any):
        self.code = code
        self.message = message
        self.extra = extra
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True)
class ParamSpec:
    name: str
    type: str
    required: bool = True
    default: Any = None
    allowed: tuple[Any, ...] | None = None
    minimum: Any = None
    maximum: Any = None
    format: str | None = None

    def as_dict(self) -> dict[str, Any]:
        out = {
            "name": self.name,
            "type": self.type,
            "required": self.required,
            "default": _json_value(self.default),
            "allowed": None if self.allowed is None else [_json_value(v) for v in self.allowed],
            "min": _json_value(self.minimum),
            "max": _json_value(self.maximum),
        }
        if self.format is not None:
            out["format"] = self.format
        return out


def _json_value(value: Any) -> Any:
    if isinstance(value, tuple):
        return [_json_value(member) for member in value]
    return value.isoformat() if type(value) is date else value


def is_list(param_type: str) -> bool:
    return param_type in LIST_TYPES


def coerce_value(param_type: str, value: Any, name: str) -> Any:
    if is_list(param_type):
        members = value if isinstance(value, (list, tuple)) else [value]
        if len(members) > MAX_LIST_ITEMS:
            raise CertifiedQueryError(
                "invalid_parameter_value", f"parameter '{name}' takes at most {MAX_LIST_ITEMS} values"
            )
        return tuple(sorted({coerce_value(param_type[:-2], member, name) for member in members}))
    if param_type == "string":
        if not isinstance(value, str):
            raise CertifiedQueryError("invalid_parameter_value", f"parameter '{name}' must be a string")
        if len(value) > MAX_STRING_VALUE_CHARS or "\x00" in value:
            raise CertifiedQueryError("invalid_parameter_value", f"parameter '{name}' is not an acceptable string")
        return value
    if param_type == "int":
        if type(value) is not int or not INT64_MIN <= value <= INT64_MAX:
            raise CertifiedQueryError("invalid_parameter_value", f"parameter '{name}' must be a 64-bit integer")
        return value
    if param_type == "float":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise CertifiedQueryError("invalid_parameter_value", f"parameter '{name}' must be a number")
        try:
            number = float(value)
        except OverflowError:
            raise CertifiedQueryError("invalid_parameter_value", f"parameter '{name}' must be finite") from None
        if not math.isfinite(number):
            raise CertifiedQueryError("invalid_parameter_value", f"parameter '{name}' must be finite")
        return number
    if param_type == "bool":
        if type(value) is not bool:
            raise CertifiedQueryError("invalid_parameter_value", f"parameter '{name}' must be true or false")
        return value
    if param_type == "date":
        if type(value) is date:
            return value
        if not isinstance(value, str) or not _ISO_DATE.match(value):
            raise CertifiedQueryError("invalid_parameter_value", f"parameter '{name}' must be an ISO date YYYY-MM-DD")
        try:
            return date.fromisoformat(value)
        except ValueError:
            raise CertifiedQueryError(
                "invalid_parameter_value", f"parameter '{name}' must be an ISO date YYYY-MM-DD"
            ) from None
    raise CertifiedQueryError("invalid_parameter_spec", f"unknown type '{param_type}'")


def check_format(spec: ParamSpec, value: Any) -> None:
    if spec.format is None:
        return
    pattern, usage = PARAM_FORMATS[spec.format]
    members = value if isinstance(value, (list, tuple)) else (value,)
    for member in members:
        if not isinstance(member, str) or pattern.fullmatch(member) is None:
            raise CertifiedQueryError("invalid_parameter_value", f"parameter '{spec.name}' must be {usage}")


def _check_constraints(spec: ParamSpec, value: Any) -> None:
    check_format(spec, value)
    if is_list(spec.type):
        if spec.allowed is not None and any(member not in spec.allowed for member in value):
            raise CertifiedQueryError(
                "parameter_not_allowed", f"parameter '{spec.name}' has a value that is not one of the allowed values"
            )
        return
    if spec.allowed is not None and value not in spec.allowed:
        raise CertifiedQueryError("parameter_not_allowed", f"parameter '{spec.name}' is not one of the allowed values")
    if spec.minimum is not None and value < spec.minimum:
        raise CertifiedQueryError("parameter_out_of_range", f"parameter '{spec.name}' is below its minimum")
    if spec.maximum is not None and value > spec.maximum:
        raise CertifiedQueryError("parameter_out_of_range", f"parameter '{spec.name}' is above its maximum")


def normalize_parameters(
    raw: Any, *, max_parameters: int = MAX_PARAMETERS, allow_lists: bool = False
) -> list[ParamSpec]:
    types = (*PARAM_TYPES, *LIST_TYPES) if allow_lists else PARAM_TYPES
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise CertifiedQueryError("invalid_parameter_spec", "parameters must be a list")
    if len(raw) > max_parameters:
        raise CertifiedQueryError("invalid_parameter_spec", f"at most {max_parameters} parameters are allowed")
    specs: list[ParamSpec] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise CertifiedQueryError("invalid_parameter_spec", "each parameter must be an object")
        unknown = set(item) - _SPEC_KEYS
        if unknown:
            raise CertifiedQueryError(
                "invalid_parameter_spec", f"unknown parameter fields: {', '.join(sorted(map(str, unknown)))}"
            )
        name = item.get("name")
        if not isinstance(name, str) or not NAME_RE.match(name):
            raise CertifiedQueryError("invalid_parameter_spec", "parameter name must match ^[a-z][a-z0-9_]{0,31}$")
        if name in seen:
            raise CertifiedQueryError("invalid_parameter_spec", f"parameter '{name}' is declared twice")
        seen.add(name)
        param_type = item.get("type")
        if not isinstance(param_type, str) or param_type not in types:
            raise CertifiedQueryError(
                "invalid_parameter_spec", f"parameter '{name}' type must be one of {', '.join(types)}"
            )
        required = item.get("required", True)
        if type(required) is not bool:
            raise CertifiedQueryError("invalid_parameter_spec", f"parameter '{name}' required must be true or false")
        allowed_raw = item.get("allowed")
        minimum_raw = item.get("min")
        maximum_raw = item.get("max")
        if param_type == "bool" and (allowed_raw is not None or minimum_raw is not None or maximum_raw is not None):
            raise CertifiedQueryError("invalid_parameter_spec", f"parameter '{name}' cannot be constrained")
        if param_type == "string" and (minimum_raw is not None or maximum_raw is not None):
            raise CertifiedQueryError("invalid_parameter_spec", f"parameter '{name}' is a string, use allowed values")
        if is_list(param_type) and (minimum_raw is not None or maximum_raw is not None):
            raise CertifiedQueryError(
                "invalid_parameter_spec", f"parameter '{name}' is a list, use allowed values instead of min and max"
            )
        param_format = item.get("format")
        if "format" in item:
            if not isinstance(param_format, str) or param_format not in PARAM_FORMATS:
                raise CertifiedQueryError(
                    "invalid_parameter_spec",
                    f"parameter '{name}' format must be one of {', '.join(sorted(PARAM_FORMATS))}",
                )
            if param_type not in _FORMAT_TYPES:
                raise CertifiedQueryError(
                    "invalid_parameter_spec",
                    f"parameter '{name}' format applies only to "
                    f"{' and '.join(t for t in _FORMAT_TYPES if t in types)} parameters",
                )
        element_type = param_type[:-2] if is_list(param_type) else param_type
        if allowed_raw is not None and (minimum_raw is not None or maximum_raw is not None):
            raise CertifiedQueryError(
                "invalid_parameter_spec", f"parameter '{name}' takes allowed values or min/max, not both"
            )
        allowed: tuple[Any, ...] | None = None
        if allowed_raw is not None:
            if not isinstance(allowed_raw, list) or not allowed_raw or len(allowed_raw) > MAX_ALLOWED_VALUES:
                raise CertifiedQueryError(
                    "invalid_parameter_spec", f"parameter '{name}' allowed must list 1-{MAX_ALLOWED_VALUES} values"
                )
            allowed = tuple(coerce_value(element_type, v, name) for v in allowed_raw)
        minimum = None if minimum_raw is None else coerce_value(param_type, minimum_raw, name)
        maximum = None if maximum_raw is None else coerce_value(param_type, maximum_raw, name)
        if minimum is not None and maximum is not None and minimum > maximum:
            raise CertifiedQueryError("invalid_parameter_spec", f"parameter '{name}' min exceeds max")
        default = None
        if item.get("default") is not None:
            if required:
                raise CertifiedQueryError(
                    "invalid_parameter_spec", f"parameter '{name}' is required and cannot have a default"
                )
            default = coerce_value(param_type, item["default"], name)
        elif not required:
            raise CertifiedQueryError("invalid_parameter_spec", f"optional parameter '{name}' needs a default")
        spec = ParamSpec(name, param_type, required, default, allowed, minimum, maximum, param_format)
        if allowed is not None:
            check_format(spec, allowed)
        if default is not None:
            _check_constraints(spec, default)
        specs.append(spec)
    return specs


@dataclass(frozen=True)
class _Span:
    start: int
    end: int
    name: str


def _skip_quoted(text: str, index: int, quote: str) -> int:
    i = index + 1
    n = len(text)
    while i < n:
        if text[i] == quote:
            if i + 1 < n and text[i + 1] == quote:
                i += 2
                continue
            return i + 1
        i += 1
    raise CertifiedQueryError("invalid_sql", "unterminated quoted string or identifier")


def _scan_placeholders(text: str) -> list[_Span]:
    spans: list[_Span] = []
    i = 0
    n = len(text)
    while i < n:
        char = text[i]
        if char == "'" or char == '"':
            i = _skip_quoted(text, i, char)
            continue
        if text.startswith("--", i) or text.startswith("/*", i):
            raise CertifiedQueryError("comments_not_allowed", "SQL comments are not allowed in a certified query")
        if char == "?":
            raise CertifiedQueryError("invalid_placeholder", "use $name placeholders, not '?'")
        if (
            char in "eE"
            and i + 1 < n
            and text[i + 1] == "'"
            and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] in "_$"))
        ):
            raise CertifiedQueryError("escape_string_not_allowed", "escape strings (E'...') are not allowed")
        if char == "$":
            if i > 0 and (text[i - 1].isalnum() or text[i - 1] in "_$"):
                raise CertifiedQueryError("invalid_placeholder", "a placeholder must stand alone")
            match = _PLACEHOLDER_NAME.match(text, i + 1)
            if match is None:
                raise CertifiedQueryError(
                    "invalid_placeholder", "use $name placeholders; $1 and dollar quotes are not allowed"
                )
            end = match.end()
            if end < n and text[end] == "$":
                raise CertifiedQueryError("invalid_placeholder", "dollar-quoted strings are not allowed")
            name = match.group(0)
            if not NAME_RE.match(name):
                raise CertifiedQueryError("invalid_placeholder", f"placeholder '${name}' must be lowercase snake_case")
            spans.append(_Span(i, end, name))
            i = end
            continue
        i += 1
    return spans


def _sentinel(name: str) -> str:
    return f"{_SENTINEL_PREFIX}{name}__"


def _is_list_position(column: exp.Column) -> bool:
    parent = column.parent
    if isinstance(parent, exp.In):
        items = parent.args.get("expressions") or []
        return (
            len(items) == 1
            and items[0] is column
            and not any(parent.args.get(key) for key in ("query", "unnest", "field"))
        )
    if isinstance(parent, exp.Is):
        return parent.this is column and isinstance(parent.expression, exp.Null)
    return False


def _is_value_position(column: exp.Column) -> bool:
    node: exp.Expression = column
    parent = node.parent
    while isinstance(parent, exp.Paren):
        node, parent = parent, parent.parent
    if parent is None:
        return False
    if isinstance(parent, _COMPARISONS):
        return True
    if isinstance(parent, exp.In):
        return any(node is item for item in parent.args.get("expressions") or [])
    if isinstance(parent, exp.Between):
        return node is parent.args.get("low") or node is parent.args.get("high")
    if isinstance(parent, exp.Func):
        if isinstance(parent, (exp.AggFunc, *_SET_RETURNING)):
            return False
        return not isinstance(parent.parent, _TABLE_SOURCES)
    return False


@dataclass(eq=False)
class ParsedTemplate:
    sql: str
    spans: list[_Span]
    tree: exp.Expression
    names: tuple[str, ...]
    ordered: bool = field(default=False)

    def canonical_sql(self) -> str:
        tree = self.tree.copy()
        for column in _sentinel_columns(tree):
            column.replace(exp.Var(this="$" + _name_of(column)))
        return tree.sql(dialect="duckdb", comments=False)


def _name_of(column: exp.Column) -> str:
    return column.name[len(_SENTINEL_PREFIX) : -2]


def _sentinel_columns(tree: exp.Expression) -> list[exp.Column]:
    return [
        c
        for c in tree.find_all(exp.Column)
        if not c.table and c.name.startswith(_SENTINEL_PREFIX) and c.name.endswith("__")
    ]


def parse_template(sql: str) -> ParsedTemplate:
    if not isinstance(sql, str) or not sql.strip():
        raise CertifiedQueryError("invalid_sql", "sql is required")
    if len(sql) > MAX_SQL_CHARS:
        raise CertifiedQueryError("invalid_sql", f"sql is longer than {MAX_SQL_CHARS} characters")
    if "\x00" in sql:
        raise CertifiedQueryError("invalid_sql", "sql contains a NUL character")
    if _SENTINEL_PREFIX in sql.lower():
        raise CertifiedQueryError("invalid_sql", f"sql may not contain '{_SENTINEL_PREFIX}'")
    spans = _scan_placeholders(sql)
    pieces: list[str] = []
    cursor = 0
    for span in spans:
        pieces.append(sql[cursor : span.start])
        pieces.append(_sentinel(span.name))
        cursor = span.end
    pieces.append(sql[cursor:])
    try:
        statements = sqlglot.parse(("".join(pieces)).strip().rstrip(";"), read="duckdb")
    except SqlglotError as exc:
        raise CertifiedQueryError("invalid_sql", f"sql does not parse: {str(exc)[:200]}") from None
    if len(statements) != 1 or statements[0] is None or not isinstance(statements[0], exp.Query):
        raise CertifiedQueryError("invalid_sql", "sql must be exactly one SELECT statement")
    tree = cast(exp.Expression, statements[0])
    columns = _sentinel_columns(tree)
    sentinel_identifiers = [
        i
        for i in tree.find_all(exp.Identifier)
        if str(i.this).startswith(_SENTINEL_PREFIX) and str(i.this).endswith("__")
    ]
    if len(columns) != len(spans) or len(sentinel_identifiers) != len(spans):
        raise CertifiedQueryError(
            "placeholder_position",
            "a placeholder may only stand for a value, never for a table, column, alias, type or function name",
        )
    for column in columns:
        if not (_is_value_position(column) or _is_list_position(column)):
            raise CertifiedQueryError(
                "placeholder_position",
                f"placeholder '${_name_of(column)}' is only allowed as a comparison operand, in an IN list, "
                "as a BETWEEN bound or as a scalar function argument",
            )
    names = tuple(dict.fromkeys(span.name for span in spans))
    return ParsedTemplate(sql, spans, tree, names, tree.args.get("order") is not None)


def check_declarations(
    parsed: ParsedTemplate, specs: list[ParamSpec], input_bindings: frozenset[str] = frozenset()
) -> None:
    declared = {s.name for s in specs}
    undeclared = [n for n in parsed.names if n not in declared]
    if undeclared:
        raise CertifiedQueryError("undeclared_parameter", f"undeclared parameter: {', '.join(undeclared)}")
    unused = sorted(declared - set(parsed.names) - input_bindings)
    if unused:
        raise CertifiedQueryError("unused_parameter", f"declared but unused parameter: {', '.join(unused)}")
    lists = {s.name for s in specs if is_list(s.type)}
    for column in _sentinel_columns(parsed.tree):
        name = _name_of(column)
        if name in lists and not _is_list_position(column):
            raise CertifiedQueryError(
                "placeholder_position",
                f"list parameter '${name}' only goes in an IN list of its own, `col IN (${name})`, "
                f"or in `${name} IS NULL`",
            )
        if name not in lists and not _is_value_position(column):
            raise CertifiedQueryError(
                "placeholder_position",
                f"placeholder '${name}' is only allowed as a comparison operand, in an IN list, "
                "as a BETWEEN bound or as a scalar function argument",
            )
    for name in sorted(lists & set(parsed.names)):
        in_tree = sum(
            1
            for column in _sentinel_columns(parsed.tree)
            if _name_of(column) == name and isinstance(column.parent, exp.Is)
        )
        in_text = sum(
            1 for span in parsed.spans if span.name == name and _IS_FOLLOWS.match(parsed.sql, span.end) is not None
        )
        if in_tree != in_text:
            raise CertifiedQueryError(
                "placeholder_position",
                f"write the null check on list parameter '${name}' as `${name} IS NULL` or `${name} IS NOT NULL`",
            )


def _is_guard(node: exp.Expression, name: str) -> bool:
    while isinstance(node, exp.Paren):
        node = node.this
    return (
        isinstance(node, exp.Is)
        and isinstance(node.this, exp.Column)
        and not node.this.table
        and node.this.name == _sentinel(name)
        and isinstance(node.expression, exp.Null)
    )


def _in_main_filter(node: exp.Expression, root: exp.Expression) -> bool:
    parent = node.parent
    while isinstance(parent, (exp.Paren, exp.And)):
        node, parent = parent, parent.parent
    return isinstance(parent, (exp.Where, exp.Having)) and isinstance(root, exp.Select) and parent.parent is root


def _guarding_ors(tree: exp.Expression, name: str) -> list[tuple[exp.Expression, exp.Expression]]:
    found: list[tuple[exp.Expression, exp.Expression]] = []
    for node in tree.find_all(exp.Or):
        if not _in_main_filter(node, tree):
            continue
        left, right = node.this, node.expression
        if _is_guard(left, name):
            found.append((left, right))
        if _is_guard(right, name):
            found.append((right, left))
    return found


def _inside(column: exp.Column, ancestor: exp.Expression) -> bool:
    return any(found is column for found in ancestor.find_all(exp.Column))


def empty_list_reads_all(parsed: ParsedTemplate, name: str) -> bool:
    occurrences = [column for column in _sentinel_columns(parsed.tree) if _name_of(column) == name]
    if not any(isinstance(column.parent, exp.In) for column in occurrences):
        return False
    guards = _guarding_ors(parsed.tree, name)
    return all(
        any(_inside(column, guard) or _inside(column, branch) for guard, branch in guards) for column in occurrences
    )


def dependency_sql(sql: str) -> str:
    parsed = parse_template(sql)
    pieces: list[str] = []
    cursor = 0
    for span in parsed.spans:
        pieces.append(sql[cursor : span.start])
        pieces.append("NULL")
        cursor = span.end
    pieces.append(sql[cursor:])
    return "".join(pieces)


@dataclass(frozen=True)
class BoundQuery:
    sql: str
    values: dict[str, Any]


def _list_replacement(value: tuple[Any, ...], in_list: bool, portable_strings: bool = False) -> str:
    if not value:
        return "NULL"
    if in_list:
        return ", ".join(_replacement(member, portable_strings) for member in value)
    return _replacement(value[0], portable_strings)


def _portable_text(value: str) -> str:
    parts: list[str] = []
    for index, chunk in enumerate(value.split("'")):
        if index:
            parts.append("CHR(39)")
        if chunk:
            parts.append(literal(chunk))
    return f"CONCAT({', '.join(parts)})"


def _replacement(value: Any, portable_strings: bool = False) -> str:
    try:
        if portable_strings and isinstance(value, str) and "'" in value:
            return _portable_text(value)
        text = literal(value)
    except CompileError as exc:
        raise CertifiedQueryError("invalid_parameter_value", exc.message) from None
    if text.startswith("-"):
        return f"({text})"
    return text


def resolve_values(specs: list[ParamSpec], values: Any) -> dict[str, Any]:
    if values is None:
        values = {}
    if not isinstance(values, dict):
        raise CertifiedQueryError("invalid_parameter_value", "params must be an object")
    by_name = {s.name: s for s in specs}
    extra = sorted(str(k) for k in values if k not in by_name)
    if extra:
        raise CertifiedQueryError("unexpected_parameter", f"unexpected parameter: {', '.join(extra)}")
    resolved: dict[str, Any] = {}
    for spec in specs:
        if spec.name in values and values[spec.name] is not None:
            value = coerce_value(spec.type, values[spec.name], spec.name)
        elif spec.default is not None:
            value = spec.default
        else:
            raise CertifiedQueryError("missing_parameter", f"missing parameter: {spec.name}")
        _check_constraints(spec, value)
        resolved[spec.name] = value
    return resolved


def _uniform_truncs(tree: exp.Expr) -> exp.Expr:
    tree = tree.copy()
    for node in reversed(list(tree.find_all(exp.DateTrunc, exp.TimestampTrunc))):
        unit = node.args.get("unit")
        extra = {key for key, value in node.args.items() if value is not None} - {"this", "unit"}
        if (
            extra
            or not isinstance(unit, (exp.Literal, exp.Var))
            or isinstance(unit, exp.Literal)
            and not unit.is_string
        ):
            continue
        node.replace(exp.TimestampTrunc(this=node.this, unit=exp.Var(this=unit.name.upper())))
    return tree


def bind(
    sql: str,
    specs: list[ParamSpec],
    values: Any,
    input_bindings: frozenset[str] = frozenset(),
    portable_strings: bool = False,
) -> BoundQuery:
    parsed = parse_template(sql)
    check_declarations(parsed, specs, input_bindings)
    resolved = resolve_values(specs, values)
    lists = {s.name for s in specs if is_list(s.type)}
    replacements = {name: _replacement(resolved[name], portable_strings) for name in parsed.names if name not in lists}

    def rendered(name: str, in_list: bool) -> str:
        if name in lists:
            return _list_replacement(resolved[name], in_list, portable_strings)
        return replacements[name]

    pieces: list[str] = []
    cursor = 0
    for span in parsed.spans:
        pieces.append(sql[cursor : span.start])
        pieces.append(rendered(span.name, _IS_FOLLOWS.match(sql, span.end) is None))
        cursor = span.end
    pieces.append(sql[cursor:])
    bound_sql = "".join(pieces)
    try:
        bound_tree = sqlglot.parse_one(bound_sql.strip().rstrip(";"), read="duckdb")
        expected = parsed.tree.copy()
        for column in _sentinel_columns(expected):
            name = _name_of(column)
            parent = column.parent
            if name in lists and isinstance(parent, exp.In):
                members = resolved[name] or (None,)
                parent.set(
                    "expressions",
                    [
                        exp.Null()
                        if member is None
                        else sqlglot.parse_one(_replacement(member, portable_strings), read="duckdb")
                        for member in members
                    ],
                )
            else:
                column.replace(sqlglot.parse_one(rendered(name, False), read="duckdb"))
    except SqlglotError:
        raise CertifiedQueryError("bind_mismatch", "the bound statement does not match the template") from None
    if _uniform_truncs(bound_tree) != _uniform_truncs(expected):
        raise CertifiedQueryError("bind_mismatch", "the bound statement does not match the template")
    return BoundQuery(bound_sql, {k: _json_value(v) for k, v in resolved.items()})


def definition_snapshot(
    canonical_sql: str,
    specs: list[ParamSpec],
    metric_id: str | None,
    inputs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    snapshot: dict[str, Any] = {
        "canon": CANON_VERSION,
        "sql": canonical_sql,
        "parameters": [s.as_dict() for s in sorted(specs, key=lambda s: s.name)],
        "metric_id": metric_id,
    }
    if inputs:
        snapshot["inputs"] = sorted(inputs, key=lambda i: i["name"])
    return snapshot


def part_hashes(definition: dict[str, Any]) -> dict[str, str]:
    parts = {
        "sql": definition.get("sql"),
        "parameters": definition.get("parameters") or [],
        "inputs": definition.get("inputs") or [],
        "metric": definition.get("metric_id"),
    }
    return {
        name: hashlib.sha256(
            json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
        ).hexdigest()
        for name, value in parts.items()
    }


def hash_snapshot(snapshot: dict[str, Any]) -> str:
    canonical = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
