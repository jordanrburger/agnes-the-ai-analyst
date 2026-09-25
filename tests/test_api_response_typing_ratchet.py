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
        ({"type": "object", "additionalProperties": {}}, True),  # "any JSON value", spelled quietly
        ({"type": "object", "additionalProperties": {"type": "object"}}, True),  # a dict of untyped dicts
        ({"type": "object", "properties": {}}, True),  # present, says nothing
        ({"type": "object", "properties": {"items": {"type": "array"}}}, False),
        ({"type": "object", "additionalProperties": {"$ref": "#/components/schemas/X"}}, False),
        ({"type": "object", "additionalProperties": {"type": "string"}}, False),
        ({"enum": []}, True),
        ({"anyOf": []}, True),
        # A composition is only as typed as what it composes.
        ({"anyOf": [{"type": "object"}, {"type": "null"}]}, True),
        ({"anyOf": [{"$ref": "#/components/schemas/Job"}, {"type": "null"}]}, False),
        ({"oneOf": [{"type": "object"}, {"type": "object", "additionalProperties": True}]}, True),
        ({"allOf": [{"type": "object"}]}, True),
        ({"allOf": [{"type": "object"}, {"$ref": "#/components/schemas/Job"}]}, False),
        ({"anyOf": [{"type": "null"}]}, True),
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


def test_an_accepted_only_route_is_censused(mod):
    """202 is a success that carries a body. A route that only ever answers 202
    used to fall out of the census entirely, so the untyped ones already in the
    snapshot went untracked and a new one passed the guard."""
    spec = {
        "paths": {
            "/api/jobs": {"post": {"responses": {"202": {"content": {"application/json": {"schema": {}}}}}}},
            "/api/typed": {
                "post": {"responses": {"202": {"content": {"application/json": {"schema": {"$ref": "#/x"}}}}}}
            },
        }
    }
    assert mod.untyped_routes(spec) == ["POST /api/jobs"]


def test_an_untyped_success_counts_even_when_another_one_is_typed(mod):
    """The census is per-operation, but the gap is per-response: a client that
    gets the 202 cannot type it however good the 200 is. Stopping at the first
    success status hid exactly that."""
    spec = {
        "paths": {
            "/api/mixed": {
                "post": {
                    "responses": {
                        "200": {"content": {"application/json": {"schema": {"$ref": "#/x"}}}},
                        "202": {"content": {"application/json": {"schema": {"type": "object"}}}},
                    }
                }
            }
        }
    }
    assert mod.untyped_routes(spec) == ["POST /api/mixed"]


def test_bodyless_and_error_responses_are_not_typing_gaps(mod):
    """204 declares no body and 4xx/5xx are not the success payload. Neither may
    drag a route into the census — the widening is to every 2xx that carries
    JSON, not to every status."""
    spec = {
        "paths": {
            "/api/deleted": {
                "delete": {
                    "responses": {
                        "200": {"content": {"application/json": {"schema": {"$ref": "#/x"}}}},
                        "204": {"description": "gone"},
                        "422": {"content": {"application/json": {"schema": {}}}},
                    }
                }
            }
        }
    }
    assert mod.untyped_routes(spec) == []
