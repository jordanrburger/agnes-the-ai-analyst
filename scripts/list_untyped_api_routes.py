#!/usr/bin/env python3
"""List /api/ routes whose success response carries no JSON schema.

Project: Agnes — self-hosted AI harness.
Module: scripts/list_untyped_api_routes.py
Deps:   stdlib only
Tested: tests/test_api_response_typing_ratchet.py

Key responsibilities:
- Read the committed OpenAPI snapshot (tests/snapshots/openapi.json — never the
  live app, so the result is reproducible without building it) and print one
  ``METHOD /path`` line per /api/ operation whose first success response
  (200 or 201) has an ``application/json`` schema that says nothing:
  ``{}``, a bare ``{"type": "object"}`` with no ``properties`` and no typed
  ``additionalProperties``, or an array of such.
- ``--write`` stores the list in tests/snapshots/untyped_api_routes.txt; the
  ratchet test compares against it in both directions.

Design constraints:
- A response with no JSON content at all (HTML, redirect, 204) is NOT a
  typing gap — it is not an API payload.
- ``$ref``, ``properties``, ``anyOf``/``oneOf``/``allOf``, ``enum`` and any
  scalar ``type`` count as typed; the ratchet is about "says nothing", not
  about how good the type is.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
OPENAPI_PATH = REPO_ROOT / "tests" / "snapshots" / "openapi.json"
SNAPSHOT_PATH = REPO_ROOT / "tests" / "snapshots" / "untyped_api_routes.txt"

_METHODS = ("get", "post", "put", "patch", "delete")
_SUCCESS = ("200", "201")
_TYPED_KEYS = ("$ref", "properties", "anyOf", "oneOf", "allOf", "enum")


def is_untyped_schema(schema: dict | None) -> bool:
    """True when ``schema`` describes a JSON body but constrains it to nothing."""
    if schema is None:
        return False
    if any(key in schema for key in _TYPED_KEYS):
        return False
    kind = schema.get("type")
    if kind is None:
        return True  # {} or only title/description
    if kind == "object":
        extra = schema.get("additionalProperties")
        return not isinstance(extra, dict)
    if kind == "array":
        return is_untyped_schema(schema.get("items", {}))
    return False  # a scalar type is a type


def _success_json_schema(operation: dict) -> dict | None:
    responses = operation.get("responses", {})
    for status in _SUCCESS:
        if status in responses:
            content = responses[status].get("content", {})
            media = content.get("application/json")
            return None if media is None else media.get("schema", {})
    return None


def untyped_routes(spec: dict) -> list[str]:
    out: set[str] = set()
    for path, item in spec.get("paths", {}).items():
        if not path.startswith("/api/"):
            continue
        for method in _METHODS:
            operation = item.get(method)
            if operation is None:
                continue
            if is_untyped_schema(_success_json_schema(operation)):
                out.add(f"{method.upper()} {path}")
    return sorted(out)


def load_openapi() -> dict:
    return json.loads(OPENAPI_PATH.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true", help="store the list in the ratchet snapshot")
    args = parser.parse_args(argv)
    routes = untyped_routes(load_openapi())
    if args.write:
        SNAPSHOT_PATH.write_text("\n".join(routes) + ("\n" if routes else ""), encoding="utf-8")
        print(f"wrote {len(routes)} routes to {SNAPSHOT_PATH.relative_to(REPO_ROOT)}")
        return 0
    sys.stdout.write("\n".join(routes) + ("\n" if routes else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
