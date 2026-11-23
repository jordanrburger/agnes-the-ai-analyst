from __future__ import annotations

import hashlib
import re
from decimal import Decimal
from typing import Any

from src.workflows.approval_policy import parse_policy
from src.workflows.canonical import canonical_json
from src.workflows.dsl import NAME_PATTERN
from src.workflows.shorthand import ShorthandError, compile_shorthand

MAX_FIELDS = 20
MAX_SUBMITTERS = 20
MAX_STRING_CHARS = 4000
MAX_INPUT_BYTES = 16 * 1024
MAX_IDEMPOTENCY_KEY_CHARS = 128
USER_OPEN_RUNS = 3
USER_RUNS_PER_HOUR = 20
WORKFLOW_OPEN_RUNS = 10
WORKFLOW_RUNS_PER_HOUR = 60
RETRY_AFTER_SECONDS = 60

_NAME = re.compile(NAME_PATTERN)
_BINDING = re.compile(r"^\$bindings\.([a-z][a-z0-9_]*)$")
_SCALAR_TYPES = frozenset({"string", "integer", "number", "boolean"})
IDEMPOTENCY_KEY = re.compile(r"\A[\x21-\x7e]{1,128}\Z")


def form_spec(definition: dict[str, Any] | None) -> dict[str, Any] | None:
    trigger = (definition or {}).get("trigger")
    spec = trigger.get("form") if isinstance(trigger, dict) else None
    return spec if isinstance(spec, dict) else None


def declares_form(definition: dict[str, Any] | None) -> bool:
    return form_spec(definition) is not None


def submitter_bindings(spec: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for ref in spec.get("by") or []:
        match = _BINDING.match(ref) if isinstance(ref, str) else None
        if match is not None:
            names.append(match.group(1))
    return names


def approver_bindings(definition: Any) -> set[str]:
    found: set[str] = set()

    def steps(items: Any) -> None:
        if not isinstance(items, list):
            return
        for item in items:
            if isinstance(item, dict):
                for body in item.values():
                    visit(body)

    def visit(body: Any) -> None:
        if not isinstance(body, dict):
            return
        for stage in parse_policy(body.get("approval")):
            if stage.mode == "person" and stage.binding:
                found.add(stage.binding)
            if stage.or_binding:
                found.add(stage.or_binding)
        steps(body.get("do"))
        cases = body.get("switch")
        for case in cases if isinstance(cases, list) else []:
            if isinstance(case, dict):
                steps(case.get("do"))
                steps(case.get("default"))
        branches = body.get("fork")
        for branch in branches.values() if isinstance(branches, dict) else []:
            visit(branch)
        for key in ("for", "rework"):
            inner = body.get(key)
            if isinstance(inner, dict):
                steps(inner.get("do"))

    steps((definition or {}).get("do") if isinstance(definition, dict) else None)
    return found


def _looks_like_json_schema(fields: dict[str, Any]) -> bool:
    return fields.get("type") in ("object", "array") or isinstance(fields.get("properties"), dict) or "$ref" in fields


def _unsubmittable(text: str) -> bool:
    from app.api.workflow_triggers import payload_problem

    return payload_problem(text) is not None or any(ord(c) < 32 or ord(c) == 127 for c in text)


def compile_fields(fields: Any) -> tuple[dict[str, Any] | None, list[tuple[str, str]]]:
    if not isinstance(fields, dict) or not fields:
        return None, [("trigger.form.fields", "a form has fields: a map of field name to type")]
    if len(fields) > MAX_FIELDS:
        return None, [("trigger.form.fields", f"a form has at most {MAX_FIELDS} fields")]
    if _looks_like_json_schema(fields):
        return None, [
            (
                "trigger.form.fields",
                "a form takes the shorthand field map (name: string, count: integer, level: [low, high]), not JSON Schema",
            )
        ]
    properties: dict[str, Any] = {}
    required: list[str] = []
    problems: list[tuple[str, str]] = []
    for key, value in fields.items():
        optional = isinstance(key, str) and key.endswith("?")
        name = key[:-1] if optional else key
        path = f"trigger.form.fields.{name}"
        if not isinstance(name, str) or _NAME.match(name) is None:
            problems.append((path, f"{name!r} is not a field name: lowercase letters, digits and _, at most 32"))
            continue
        if name in properties:
            problems.append((path, f"the field {name!r} appears twice"))
            continue
        try:
            compiled = compile_shorthand(value)
        except ShorthandError as exc:
            problems.append((path, str(exc)))
            continue
        if compiled.get("type") not in _SCALAR_TYPES or "format" in compiled:
            problems.append(
                (path, "a form field is a string, number, integer, boolean or a list of allowed words; nothing nested")
            )
            continue
        if "enum" in compiled and any(len(option) > MAX_STRING_CHARS for option in compiled["enum"]):
            problems.append((path, f"a list of allowed words has words of at most {MAX_STRING_CHARS} characters"))
            continue
        if "enum" in compiled and any(option != option.strip() or not option for option in compiled["enum"]):
            problems.append((path, "a list of allowed words has an empty word or one with spaces at either end"))
            continue
        if "enum" in compiled and any(_unsubmittable(option) for option in compiled["enum"]):
            problems.append((path, "a list of allowed words has a word with a control character or invalid text"))
            continue
        if compiled["type"] == "string" and "enum" not in compiled:
            compiled["maxLength"] = MAX_STRING_CHARS
            if not optional:
                compiled["minLength"] = 1
        properties[name] = compiled
        if not optional:
            required.append(name)
    if problems:
        return None, problems
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}, []


def schema_for(definition: dict[str, Any] | None) -> dict[str, Any] | None:
    spec = form_spec(definition)
    if spec is None:
        return None
    schema, problems = compile_fields(spec.get("fields"))
    return schema if not problems else None


def schema_digest(schema: dict[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(schema).encode("utf-8")).hexdigest()


def _as_stored(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        exact = Decimal(repr(value))
        return int(exact) if exact == exact.to_integral_value() else value
    if isinstance(value, dict):
        return {k: _as_stored(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_as_stored(v) for v in value]
    return value


def input_digest(value: dict[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(_as_stored(value)).encode("utf-8")).hexdigest()


def clean_input(schema: dict[str, Any], raw: Any) -> tuple[dict[str, Any] | None, list[str]]:
    from app.api.workflow_triggers import payload_problem
    from src.workflows.engine.evaluate import json_schema_problems

    if not isinstance(raw, dict):
        return None, ["the input must be an object"]
    problem = payload_problem(raw)
    if problem is not None:
        return None, [f"the input has {problem}"]
    if len(canonical_json(raw).encode("utf-8")) > MAX_INPUT_BYTES:
        return None, [f"the input is larger than {MAX_INPUT_BYTES // 1024} KB"]
    declared = set((schema.get("properties") or {}).keys())
    unknown = sorted(str(k) for k in raw if k not in declared)
    if unknown:
        return None, [f"{unknown[0]}: is not a field of this form"]
    required = set(schema.get("required") or [])
    cleaned = {k: v for k, v in raw.items() if not (isinstance(v, str) and v == "" and k not in required)}
    problems = [text[:200] for text in json_schema_problems(schema, cleaned)]
    return (cleaned, []) if not problems else (None, problems)
