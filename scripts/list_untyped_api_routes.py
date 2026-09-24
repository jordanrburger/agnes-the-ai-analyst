#!/usr/bin/env python3
"""List /api/ routes whose success response carries no JSON schema.

Project: Agnes — self-hosted AI harness.
Module: scripts/list_untyped_api_routes.py
Deps:   stdlib only
Tested: tests/test_api_response_typing_ratchet.py

Key responsibilities:
- Read the committed OpenAPI snapshot (tests/snapshots/openapi.json — never the
  live app, so the result is reproducible without building it) and print one
  ``METHOD /path`` line per /api/ operation with a success response whose
  ``application/json`` schema says nothing: ``{}``, a bare
  ``{"type": "object"}`` with no ``properties`` and no typed
  ``additionalProperties``, or an array of such.
- ``--write`` stores the list in tests/snapshots/untyped_api_routes.txt; the
  ratchet test compares against it in both directions.

Design constraints:
- Every 2xx counts, not just 200/201. A ``202`` carries a body like any other
  success, and a client that receives it needs to type it; censusing only the
  first of a fixed pair left the accepted responses already in the snapshot
  untracked and let a new 202-only route through the guard.
- A response with no JSON content at all (HTML, redirect, 204) is NOT a
  typing gap — it is not an API payload. That is also why the widening needs
  no bodyless-status exclusion list: such a response declares no
  ``application/json`` content, so it contributes nothing to the census.
- ``$ref``, a NON-EMPTY ``properties``, ``enum`` and any scalar ``type``
  count as typed; the ratchet is about "says nothing", not about how good the
  type is. Emptiness is the whole point: ``properties: {}`` and
  ``additionalProperties: {}`` are present but constrain nothing, and reading
  presence alone let a route that returns an arbitrary JSON object pass as
  typed.
- A composition (``anyOf``/``oneOf``/``allOf``) is only as typed as what it
  composes — the keyword itself adds no shape. ``anyOf: [{model}, {null}]`` is
  the common Optional and is typed; ``anyOf: [{"type": "object"}, {null}]``
  says exactly as little as the bare object it wraps, so it stays in the
  census. ``null`` branches are ignored on both sides: they are how a schema
  spells "may be absent", never the payload's type.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
OPENAPI_PATH = REPO_ROOT / "tests" / "snapshots" / "openapi.json"
SNAPSHOT_PATH = REPO_ROOT / "tests" / "snapshots" / "untyped_api_routes.txt"

_METHODS = ("get", "post", "put", "patch", "delete")
#: Any success status. ``2XX`` is the OpenAPI range form; FastAPI does not
#: emit it, but the snapshot is read as an OpenAPI document, not as our own.
_SUCCESS = re.compile(r"^2(?:[0-9]{2}|XX)$", re.IGNORECASE)
_TYPED_KEYS = ("$ref", "properties", "enum")
#: Schema composition. Untyped when everything it composes is untyped.
_COMPOSITION_KEYS = ("anyOf", "oneOf", "allOf")


def is_untyped_schema(schema: dict | None) -> bool:
    """True when ``schema`` describes a JSON body but constrains it to nothing."""
    if schema is None:
        return False
    # Presence is not enough: `properties: {}` and `enum: []` are both present
    # and both say nothing, so they must not buy a route out of the census.
    if any(schema.get(key) for key in _TYPED_KEYS):
        return False
    for key in _COMPOSITION_KEYS:
        branches = [b for b in schema.get(key) or [] if isinstance(b, dict) and b.get("type") != "null"]
        if branches:
            # A union is typed when some branch types it; an intersection when
            # some member does. Both are "not every branch says nothing", so
            # one rule covers all three keywords. The `null` branches dropped
            # above are how a schema spells optionality, not a payload type.
            return all(is_untyped_schema(branch) for branch in branches)
    kind = schema.get("type")
    if kind is None:
        return True  # {} or only title/description
    if kind == "object":
        extra = schema.get("additionalProperties")
        if not isinstance(extra, dict):
            return True  # absent, or the bare `true` that permits anything
        # A dict-of-X is typed only when X is. `additionalProperties: {}`
        # is the same "any JSON value" the bare `true` spells out loud.
        return is_untyped_schema(extra)
    if kind == "array":
        return is_untyped_schema(schema.get("items", {}))
    return False  # a scalar type is a type


def _success_json_schemas(operation: dict) -> list[dict]:
    """Every success JSON body the operation declares — all of them, not the first.

    An operation that answers 200 with a model and 202 with ``{}`` has a payload
    a client cannot type; stopping at the first success status hid exactly that.
    """
    out: list[dict] = []
    for status, response in sorted(operation.get("responses", {}).items()):
        if not _SUCCESS.match(status):
            continue
        media = (response.get("content") or {}).get("application/json")
        if media is not None:
            out.append(media.get("schema", {}))
    return out


def untyped_routes(spec: dict) -> list[str]:
    out: set[str] = set()
    for path, item in spec.get("paths", {}).items():
        if not path.startswith("/api/"):
            continue
        for method in _METHODS:
            operation = item.get(method)
            if operation is None:
                continue
            if any(is_untyped_schema(schema) for schema in _success_json_schemas(operation)):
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
