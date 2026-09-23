# tests/test_api_response_typing_ratchet.py
"""Shrink-only list of /api/ routes whose success response has no schema.

A typed response (`response_model=` or a Pydantic return annotation) is what
lets the SPA and other clients generate types from tests/snapshots/openapi.json.
This ratchet stops new untyped routes and forces the list to be regenerated
when a route is typed, so it never silently rots.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).parent.parent
SCRIPT = REPO / "scripts" / "list_untyped_api_routes.py"


@pytest.fixture(scope="module")
def mod():
    spec = importlib.util.spec_from_file_location("list_untyped_api_routes", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("schema", "expected"),
    [
        (None, False),  # no JSON body at all (HTML, 204, redirect) is not an API typing gap
        ({}, True),
        ({"type": "object"}, True),
        ({"type": "object", "title": "Response Foo"}, True),
        ({"type": "object", "additionalProperties": True}, True),
        ({"type": "object", "properties": {"items": {"type": "array"}}}, False),
        ({"type": "object", "additionalProperties": {"$ref": "#/components/schemas/X"}}, False),
        ({"$ref": "#/components/schemas/ConfigSurfaceResponse"}, False),
        ({"type": "array", "items": {}}, True),
        ({"type": "array", "items": {"type": "object"}}, True),
        ({"type": "array", "items": {"$ref": "#/components/schemas/X"}}, False),
        ({"anyOf": [{"$ref": "#/components/schemas/X"}, {"type": "null"}]}, False),
        ({"type": "string"}, False),
    ],
)
def test_is_untyped_schema(mod, schema, expected):
    assert mod.is_untyped_schema(schema) is expected


def test_untyped_routes_extracts_success_json_schema_only(mod):
    spec = {
        "paths": {
            "/api/a": {"get": {"responses": {"200": {"content": {"application/json": {"schema": {}}}}}}},
            "/api/b": {"post": {"responses": {"201": {"content": {"application/json": {"schema": {"$ref": "#/x"}}}}}}},
            "/api/c": {"get": {"responses": {"200": {"content": {"text/html": {"schema": {"type": "string"}}}}}}},
            "/api/d": {"delete": {"responses": {"204": {"description": "gone"}}}},
            "/home": {"get": {"responses": {"200": {"content": {"application/json": {"schema": {}}}}}}},
            "/api/e": {
                "parameters": [],
                "put": {"responses": {"200": {"content": {"application/json": {"schema": {"type": "object"}}}}}},
            },
        }
    }
    assert mod.untyped_routes(spec) == ["GET /api/a", "PUT /api/e"]


def test_snapshot_matches_openapi_snapshot(mod):
    current = mod.untyped_routes(mod.load_openapi())
    committed = mod.SNAPSHOT_PATH.read_text(encoding="utf-8").splitlines() if mod.SNAPSHOT_PATH.exists() else None
    assert committed is not None, (
        f"missing {mod.SNAPSHOT_PATH}; generate with: python scripts/list_untyped_api_routes.py --write"
    )
    new = sorted(set(current) - set(committed))
    stale = sorted(set(committed) - set(current))
    assert new == [], (
        "New /api/ routes return an untyped JSON body:\n  "
        + "\n  ".join(new)
        + "\nDeclare `response_model=` (or return a Pydantic model) so clients can generate types, "
        "then run `make update-openapi-snapshot`. Only if the route truly cannot be typed yet, "
        "run `python scripts/list_untyped_api_routes.py --write` and say why in the PR."
    )
    assert stale == [], (
        "These routes are now typed but still listed (good!) — shrink the ratchet:\n  "
        + "\n  ".join(stale)
        + "\nRun: python scripts/list_untyped_api_routes.py --write"
    )
    assert current == committed, "snapshot must be sorted and de-duplicated; run --write"
