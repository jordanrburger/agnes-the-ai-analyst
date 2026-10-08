"""The knowledge-digest routes publish named response schemas.

The SPA (web/) generates its TypeScript types from tests/snapshots/openapi.json,
so a route that loses its ``response_model`` silently degrades to ``unknown``
on the client. This pins the four schema names the client imports.
"""

from __future__ import annotations

PREFIX = "/api/admin/knowledge-digests"


def _ref(schema: dict) -> str:
    return schema.get("$ref", "")


def test_digest_routes_publish_named_schemas(shared_app) -> None:
    spec = shared_app.openapi()
    paths = spec["paths"]
    list_get = paths[PREFIX]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    assert _ref(list_get).endswith("/KnowledgeDigestList")

    create = paths[PREFIX]["post"]["responses"]["201"]["content"]["application/json"]["schema"]
    assert _ref(create).endswith("/KnowledgeDigestDetail")

    one = paths[PREFIX + "/{digest_id}"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    assert _ref(one).endswith("/KnowledgeDigestDetail")

    put = paths[PREFIX + "/{digest_id}"]["put"]["responses"]["200"]["content"]["application/json"]["schema"]
    refs = {_ref(s).rsplit("/", 1)[-1] for s in put.get("anyOf", [])}
    assert refs == {"KnowledgeDigestDetail", "KnowledgeDigestRef"}

    preview = spec["components"]["schemas"]["KnowledgeDigestPreview"]
    assert "output_chars" in preview["properties"]
