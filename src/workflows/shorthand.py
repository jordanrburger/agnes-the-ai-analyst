from __future__ import annotations

from typing import Any

from src.workflows.dsl import MAX_SHORTHAND_DEPTH, MAX_SHORTHAND_PROPERTIES

_TYPE_TOKENS: dict[str, dict[str, Any]] = {
    "string": {"type": "string"},
    "int": {"type": "integer"},
    "integer": {"type": "integer"},
    "number": {"type": "number"},
    "bool": {"type": "boolean"},
    "boolean": {"type": "boolean"},
    "date": {"type": "string", "format": "date"},
    "any": {},
}


class ShorthandError(ValueError):
    pass


def compile_shorthand(spec: Any, depth: int = 0) -> dict[str, Any]:
    if depth > MAX_SHORTHAND_DEPTH:
        raise ShorthandError("the output schema nests too deeply")
    if isinstance(spec, str):
        token = spec.strip()
        if token in _TYPE_TOKENS:
            return dict(_TYPE_TOKENS[token])
        raise ShorthandError(f"{spec!r} is not a type; use string, int, number, bool, date, any, a list or an object")
    if isinstance(spec, list):
        if not spec:
            raise ShorthandError("a list type needs one element type, or two or more enum values")
        if len(spec) == 1 and (isinstance(spec[0], (dict, list)) or spec[0] in _TYPE_TOKENS):
            return {"type": "array", "items": compile_shorthand(spec[0], depth + 1)}
        if not all(isinstance(v, str) and v for v in spec):
            raise ShorthandError("enum values are non-empty strings")
        if len(set(spec)) != len(spec):
            raise ShorthandError("enum values must be distinct")
        return {"type": "string", "enum": list(spec)}
    if isinstance(spec, dict):
        if not spec:
            raise ShorthandError("an object type needs at least one field")
        if len(spec) > MAX_SHORTHAND_PROPERTIES:
            raise ShorthandError(f"an object type has at most {MAX_SHORTHAND_PROPERTIES} fields")
        properties: dict[str, Any] = {}
        required: list[str] = []
        for key, value in spec.items():
            if not isinstance(key, str) or not key:
                raise ShorthandError("field names are non-empty strings")
            optional = key.endswith("?")
            name = key[:-1] if optional else key
            if not name:
                raise ShorthandError("field names are non-empty strings")
            properties[name] = compile_shorthand(value, depth + 1)
            if not optional:
                required.append(name)
        return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}
    raise ShorthandError(f"{spec!r} is not a type")
