from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

from src.workflows.canonical import canonical_json
from src.workflows.dsl import NAME_PATTERN
from src.workflows.expressions import references_in
from src.workflows.shorthand import ShorthandError, compile_shorthand

MAX_PARAMS = 20
MAX_DEPTH = 3
MAX_HELP_CHARS = 300
MAX_STRING_CHARS = 4000
MAX_CHOICE_CHARS = 200
MAX_VALUES_BYTES = 16 * 1024
ENV_PREFIX = "AGNES_JOB_PARAM_"
FILE_ENV = "AGNES_JOB_PARAMS_FILE"
FILE_NAME = "params.json"
FILE_PATH = f"/data/{FILE_NAME}"

_NAME = re.compile(NAME_PATTERN)
_LONG_FORM = frozenset({"type", "help"})
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_FORMATS = FormatChecker(formats=("date",))


def _long_form(value: Any) -> bool:
    return isinstance(value, dict) and "type" in value and set(value) <= _LONG_FORM


def _shape_problem(schema: Mapping[str, Any], depth: int) -> str | None:
    if not schema:
        return "a param has a type: any is not allowed"
    kind = schema.get("type")
    if kind == "array":
        if depth >= MAX_DEPTH:
            return f"a param nests at most {MAX_DEPTH} levels"
        return _shape_problem(schema["items"], depth + 1)
    if kind == "object":
        if depth >= MAX_DEPTH:
            return f"a param nests at most {MAX_DEPTH} levels"
        for name, inner in schema["properties"].items():
            if _NAME.match(name) is None:
                return f"{name!r} is not a field name: lowercase letters, digits and _, at most 32"
            problem = _shape_problem(inner, depth + 1)
            if problem is not None:
                return problem
        return None
    words = schema.get("enum")
    if words is not None:
        if any(word != word.strip() or len(word) > MAX_CHOICE_CHARS or _CONTROL.search(word) for word in words):
            return f"a choice is a list of words of at most {MAX_CHOICE_CHARS} characters, no spaces at either end"
    return None


def _with_string_limits(schema: dict[str, Any]) -> dict[str, Any]:
    kind = schema.get("type")
    if kind == "string" and "enum" not in schema and "format" not in schema:
        return {**schema, "maxLength": MAX_STRING_CHARS}
    if kind == "array":
        return {**schema, "items": _with_string_limits(schema["items"])}
    if kind == "object":
        return {**schema, "properties": {k: _with_string_limits(v) for k, v in schema["properties"].items()}}
    return schema


def _help_problem(text: Any) -> str | None:
    if not isinstance(text, str) or not text.strip():
        return "help is a non-empty text"
    if len(text) > MAX_HELP_CHARS:
        return f"help has at most {MAX_HELP_CHARS} characters"
    if _CONTROL.search(text):
        return "help is one line of text without control characters"
    return None


def compile_params(spec: Any) -> tuple[dict[str, Any] | None, list[tuple[str, str]]]:
    if not isinstance(spec, dict) or not spec:
        return None, [("", "params is a map of param name to type, with at least one param")]
    if len(spec) > MAX_PARAMS:
        return None, [("", f"a job has at most {MAX_PARAMS} params")]
    properties: dict[str, Any] = {}
    required: list[str] = []
    problems: list[tuple[str, str]] = []
    for key, value in spec.items():
        optional = isinstance(key, str) and key.endswith("?")
        name = key[:-1] if optional else key
        if not isinstance(name, str) or _NAME.match(name) is None:
            problems.append((str(name), f"{name!r} is not a param name: lowercase letters, digits and _, at most 32"))
            continue
        if name in properties:
            problems.append((name, f"the param {name!r} appears twice"))
            continue
        help_text = None
        if _long_form(value):
            help_text = value.get("help")
            if "help" in value:
                problem = _help_problem(help_text)
                if problem is not None:
                    problems.append((name, problem))
                    continue
            value = value["type"]
        try:
            compiled = compile_shorthand(value)
        except ShorthandError as exc:
            problems.append((name, str(exc)))
            continue
        problem = _shape_problem(compiled, 0)
        if problem is not None:
            problems.append((name, problem))
            continue
        compiled = _with_string_limits(compiled)
        if help_text is not None:
            compiled["description"] = help_text.strip()
        properties[name] = compiled
        if not optional:
            required.append(name)
    if problems:
        return None, problems
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}, []


def declared(schema: Mapping[str, Any] | None) -> dict[str, Any]:
    return dict((schema or {}).get("properties") or {})


def _problem_text(error: Any) -> str:
    where = ".".join(str(p) for p in error.absolute_path)
    if error.validator == "required":
        missing = str(error.message).split("'")[1] if "'" in str(error.message) else ""
        name = f"{where}.{missing}" if where and missing else missing or where
        return f"{name}: the job needs this param"
    if error.validator == "format":
        return f"{where}: is not a date (YYYY-MM-DD)"
    return f"{where or '$'}: {error.message}"[:200]


def _schema_problems(schema: Mapping[str, Any], values: Mapping[str, Any]) -> list[str]:
    validator = Draft202012Validator(dict(schema), format_checker=_FORMATS)
    errors = sorted(validator.iter_errors(dict(values)), key=lambda e: [str(p) for p in e.absolute_path])
    return [_problem_text(e) for e in errors][:10]


def check_values(schema: Mapping[str, Any] | None, raw: Any) -> tuple[dict[str, Any] | None, list[str]]:
    if raw is None:
        raw = {}
    if not isinstance(raw, Mapping):
        return None, ["params must be an object of param name to value"]
    values = {str(k): v for k, v in raw.items() if v is not None}
    if len(canonical_json(values).encode("utf-8")) > MAX_VALUES_BYTES:
        return None, [f"the params are larger than {MAX_VALUES_BYTES // 1024} KB"]
    known = declared(schema)
    unknown = sorted(str(name) for name in raw if str(name) not in known)
    if unknown:
        offered = ", ".join(sorted(known)) or "none"
        return None, [f"{name}: the job declares no such param (it takes: {offered})" for name in unknown]
    if schema is None:
        return {}, []
    problems = _schema_problems(schema, values)
    return (values, []) if not problems else (None, problems)


MISSING = "missing"
UNKNOWN = "unknown"
WRONG = "wrong"


def literal_problems(schema: Mapping[str, Any] | None, raw: Any) -> list[tuple[str, str, str]]:
    if isinstance(raw, str) and references_in(raw):
        return []
    if raw is not None and not isinstance(raw, Mapping):
        return [("", "params is a map of param name to value", WRONG)]
    values = {str(k): v for k, v in (raw or {}).items()}
    known = declared(schema)
    offered = ", ".join(sorted(known)) or "none"
    found = [
        (name, f"the job declares no param {name!r} (it takes: {offered})", UNKNOWN)
        for name in sorted(values)
        if name not in known
    ]
    for name in (schema or {}).get("required") or []:
        if values.get(name) is None:
            found.append(("", f"the job needs the param {name!r}", MISSING))
    literal = {k: v for k, v in values.items() if k in known and not references_in(v) and v is not None}
    if schema is not None and literal:
        trimmed = {**dict(schema), "required": []}
        for text in _schema_problems(trimmed, literal):
            name, _, message = text.partition(": ")
            found.append((name.split(".")[0], f"{name}: {message}", WRONG))
    return found


def env_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def env_for(values: Mapping[str, Any]) -> dict[str, str]:
    return {f"{ENV_PREFIX}{name.upper()}": env_value(value) for name, value in sorted(values.items())}


def file_text(values: Mapping[str, Any]) -> str:
    return json.dumps(dict(values), ensure_ascii=False, sort_keys=True, indent=2) + "\n"
