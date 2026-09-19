"""Search results say how to open them (spec §5.9).

Every `GET /api/knowledge/search` hit carries `open`, exactly one of
`native` (the desktop's own Library destination) or `path` (a browser
route) — never both, never neither. Only `plugin` hits are a
`LIBRARY_DISPATCH` kind today, so they are the one type that routes
`native`; every other result type in the endpoint's own taxonomy
(`chunk`, `knowledge`, `table`, `metric`, `glossary`) routes `path`.
"""

from __future__ import annotations

import io

import app.api.knowledge_search as ks
from app.library_model import LIBRARY_DISPATCH

MARKETPLACE = "open-route-mp"
PLUGIN = "open-route-plugin"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _seed_plugin_granted_to_everyone() -> None:
    """Register a plugin and grant it to Everyone.

    ``seeded_app`` only seeds ``admin1`` into a group; the other three test
    users have no implicit "everyone is in Everyone" membership, so the
    analyst needs an explicit membership row before a group grant reaches
    them (mirrors ``tests/test_knowledge_search_plugin_visibility.py``).
    """
    from src.db import get_system_db
    from src.repositories import (
        marketplace_plugins_repo,
        marketplace_registry_repo,
        resource_grants_repo,
        user_groups_repo,
    )
    from src.repositories.user_group_members import UserGroupMembersRepository

    conn = get_system_db()
    try:
        marketplace_registry_repo().register(
            id=MARKETPLACE, name=MARKETPLACE, url=f"https://example.test/{MARKETPLACE}.git"
        )
        marketplace_plugins_repo().replace_for_marketplace(
            MARKETPLACE,
            [{"name": PLUGIN, "version": "1.0", "description": "open route probe plugin"}],
        )
        everyone = user_groups_repo().get_by_name("Everyone")
        assert everyone is not None, "system groups are seeded by _ensure_schema"
        try:
            UserGroupMembersRepository(conn).add_member("analyst1", everyone["id"], source="test")
        except Exception:
            pass  # already a member
        resource_grants_repo().create(
            group_id=everyone["id"],
            resource_type="marketplace_plugin",
            resource_id=f"{MARKETPLACE}/{PLUGIN}",
            requirement="available",
        )
    finally:
        conn.close()


def test_every_result_carries_exactly_one_open_route(seeded_app, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    c = seeded_app["client"]
    admin = seeded_app["admin_token"]

    col = c.post("/api/collections", json={"name": "Open Route Col"}, headers=_auth(admin)).json()
    up = c.post(
        f"/api/collections/{col['id']}/files",
        files={"files": ("open-route.md", io.BytesIO(b"# Open Route\n\nProbe content for routing."), "text/markdown")},
        headers=_auth(admin),
    )
    assert up.status_code == 201, up.text

    resp = c.get("/api/knowledge/search", params={"q": "open route probe", "k": 20}, headers=_auth(admin))
    assert resp.status_code == 200, resp.text
    results = resp.json()["results"]
    assert results, "the seeded chunk should match a broad query"
    for hit in results:
        assert "open" in hit
        assert ("native" in hit["open"]) != ("path" in hit["open"]), "exactly one of native/path"


def test_a_plugin_hit_opens_natively_with_its_library_row_key(seeded_app, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    _seed_plugin_granted_to_everyone()
    c = seeded_app["client"]

    resp = c.get(
        "/api/knowledge/search",
        params={"q": "open route probe", "k": 20},
        headers=_auth(seeded_app["analyst_token"]),
    )
    assert resp.status_code == 200, resp.text
    results = resp.json()["results"]
    plugin_hits = [h for h in results if h["type"] == "plugin"]
    assert plugin_hits, "the granted plugin should match by name/description"
    for hit in plugin_hits:
        kind, _, item_id = hit["open"]["native"]["key"].partition(":")
        assert kind in LIBRARY_DISPATCH
        assert kind == "plugin"
        assert item_id == hit["id"] == f"{MARKETPLACE}/{PLUGIN}"
        assert hit["open"]["native"]["destination"] == "library"
        assert "path" not in hit["open"]


def test_a_plugin_hits_native_key_matches_the_same_row_on_get_api_library(seeded_app, monkeypatch, tmp_path):
    """M3: the invariant the desktop actually depends on is not "the id we
    happened to seed", but "this `key` is the same `key` the Library row
    carries" — checked here against the live `GET /api/library` row rather
    than a literal, so a change to `_wire_kind_for`, `LIBRARY_DISPATCH`'s
    plugin key, or `granted_plugins`'s id shape would fail this test even if
    it left the seeded literal technically matching."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    _seed_plugin_granted_to_everyone()
    c = seeded_app["client"]
    analyst = seeded_app["analyst_token"]

    search_resp = c.get(
        "/api/knowledge/search",
        params={"q": "open route probe", "k": 20},
        headers=_auth(analyst),
    )
    assert search_resp.status_code == 200, search_resp.text
    plugin_hits = [h for h in search_resp.json()["results"] if h["type"] == "plugin"]
    assert plugin_hits, "the granted plugin should match by name/description"

    library_resp = c.get("/api/library", headers=_auth(analyst))
    assert library_resp.status_code == 200, library_resp.text
    library_rows = [
        row for tab in library_resp.json()["tabs"] for section in tab["sections"] for row in section["rows"]
    ]
    plugin_row = next(r for r in library_rows if r["kind"] == "plugin" and r["key"].endswith(PLUGIN))

    for hit in plugin_hits:
        assert hit["open"]["native"]["key"] == plugin_row["key"]


def test_a_chunk_hit_routes_to_its_own_library_file_page(seeded_app, monkeypatch, tmp_path):
    """I2: a document passage routes to ITS OWN file page
    (`/library/{slug}/f/{file_id}`, spec §5.9's own example), not the bare
    Library index — resolved via the ONE shared path builder
    (`app.library_model.library_file_href`)."""
    from app.library_model import library_file_href

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    c = seeded_app["client"]
    admin = seeded_app["admin_token"]

    col = c.post("/api/collections", json={"name": "Chunk Route Col"}, headers=_auth(admin)).json()
    up = c.post(
        f"/api/collections/{col['id']}/files",
        files={
            "files": (
                "chunk-route.md",
                io.BytesIO(b"# Chunk Route\n\nDistinctive chunk routing text."),
                "text/markdown",
            )
        },
        headers=_auth(admin),
    )
    assert up.status_code == 201, up.text

    resp = c.get("/api/knowledge/search", params={"q": "distinctive chunk routing", "k": 20}, headers=_auth(admin))
    assert resp.status_code == 200, resp.text
    chunk_hits = [h for h in resp.json()["results"] if h["type"] == "chunk"]
    assert chunk_hits, "expected the uploaded chunk to match"
    for hit in chunk_hits:
        assert hit["open"] == {"path": library_file_href(col["slug"], hit["file_id"])}
        assert hit["open"]["path"] != "/library", "must not degrade to the bare Library index"


def test_a_chunk_hit_falls_back_to_the_library_index_when_its_corpus_cannot_be_resolved():
    """A chunk hit whose corpus is missing from the batched slug map (already
    deleted, or simply absent) falls back to the Library index rather than
    building a broken `/library/None/f/...` path."""
    route = ks._open_route(
        {"type": "chunk", "corpus_id": "col_unresolvable", "file_id": "cf_1"},
        corpus_slugs={},
    )
    assert route == {"path": "/library"}


def test_a_table_hit_routes_to_its_catalog_page(seeded_app, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src.repositories import table_registry_repo

    table_id = "open_route_probe_table"
    table_registry_repo().register(
        id=table_id,
        name=table_id,
        description="table used to probe open routing",
        source_type="keboola",
        query_mode="materialized",
    )

    c = seeded_app["client"]
    resp = c.get(
        "/api/knowledge/search",
        params={"q": "open_route_probe_table", "k": 20},
        headers=_auth(seeded_app["admin_token"]),
    )
    assert resp.status_code == 200, resp.text
    table_hits = [h for h in resp.json()["results"] if h["type"] == "table"]
    assert table_hits, "expected the registered table to match by name"
    for hit in table_hits:
        assert hit["open"] == {"path": f"/catalog/t/{table_id}"}


def test_a_metric_hit_routes_to_the_semantic_layer_metrics_tab(seeded_app, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src.repositories import metric_repo

    metric_repo().create(
        id="open_route_probe_metric",
        name="open_route_probe_metric",
        display_name="Open Route Probe Metric",
        description="metric used to probe open routing",
        sql="SELECT 1",
        category="test",
        source="test",
    )

    c = seeded_app["client"]
    resp = c.get(
        "/api/knowledge/search",
        params={"q": "open route probe metric", "k": 20},
        headers=_auth(seeded_app["admin_token"]),
    )
    assert resp.status_code == 200, resp.text
    metric_hits = [h for h in resp.json()["results"] if h["type"] == "metric"]
    assert metric_hits, "expected the created metric to match"
    for hit in metric_hits:
        assert hit["open"] == {"path": "/semantic-layer?tab=all_metrics"}


def test_a_glossary_hit_routes_to_the_semantic_layer_glossary_tab(seeded_app, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src.repositories import glossary_repo

    glossary_repo().create(
        id="open_route_probe_term",
        term="OpenRouteProbeTerm",
        definition="A glossary term used to probe open routing.",
    )

    c = seeded_app["client"]
    resp = c.get(
        "/api/knowledge/search",
        params={"q": "OpenRouteProbeTerm", "k": 20},
        headers=_auth(seeded_app["admin_token"]),
    )
    assert resp.status_code == 200, resp.text
    glossary_hits = [h for h in resp.json()["results"] if h["type"] == "glossary"]
    assert glossary_hits, "expected the created glossary term to match"
    for hit in glossary_hits:
        assert hit["open"] == {"path": "/semantic-layer?tab=all_glossary"}


def test_a_knowledge_hit_routes_to_corporate_memory(seeded_app, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src.repositories import knowledge_repo

    knowledge_repo().create(
        id="open_route_probe_note",
        title="Open Route Probe Note",
        content="A corporate memory note used to probe open routing.",
        category="fixture",
    )

    c = seeded_app["client"]
    resp = c.get(
        "/api/knowledge/search",
        params={"q": "open route probe note", "k": 20},
        headers=_auth(seeded_app["admin_token"]),
    )
    assert resp.status_code == 200, resp.text
    knowledge_hits = [h for h in resp.json()["results"] if h["type"] == "knowledge"]
    assert knowledge_hits, "expected the created knowledge note to match"
    for hit in knowledge_hits:
        assert hit["open"] == {"path": "/corporate-memory"}


# ---------------------------------------------------------------------------
# Unit-level coverage of `_open_route` / `_result_web_path` directly — cheaper
# than a full request for the branches below, and the only way to exercise a
# mapping shape (I1) that has no second member in production today.
# ---------------------------------------------------------------------------


def test_i1_native_check_is_keyed_on_the_search_type_not_the_mapped_library_kind(monkeypatch):
    """I1: `_NATIVE_SEARCH_KINDS` is built from the mapping's KEYS (search
    types); `_open_route` must test `result_type` against it, never the
    mapped `library_kind` (the mapping's VALUE) — the two happen to be equal
    strings for `plugin` today, which is exactly what let the wrong
    comparison hide. This monkeypatches in a NON-identity entry (mirroring
    the docstring's own extension example) and proves the hit still routes
    native: with the bug, `library_kind = "agent_template"` is not a member
    of a frozenset built from the search-side key `"agent"`, and the hit
    would silently degrade to `{"path": "/library"}`.
    """
    mapping = dict(ks._SEARCH_KIND_TO_LIBRARY_KIND)
    mapping["agent"] = "agent_template"
    monkeypatch.setattr(ks, "_SEARCH_KIND_TO_LIBRARY_KIND", mapping)
    monkeypatch.setattr(
        ks,
        "_NATIVE_SEARCH_KINDS",
        frozenset(k for k, v in mapping.items() if v in LIBRARY_DISPATCH),
    )
    assert "agent_template" in LIBRARY_DISPATCH, "the example kind must be real, or this test proves nothing"

    route = ks._open_route({"type": "agent", "id": "some-agent-template-id"})
    assert route == {"native": {"destination": "library", "key": "agent_template:some-agent-template-id"}}


def test_m1_table_id_is_url_encoded_like_hreffor(seeded_app, monkeypatch, tmp_path):
    """M1: `hrefFor`'s table branch encodes with `encodeURIComponent`; the
    Python mirror must do the same so a registered id containing `/`, `?` or
    `#` cannot produce a path that resolves elsewhere or 404s."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src.repositories import table_registry_repo

    table_id = "open/route#weird?table"
    table_registry_repo().register(
        id=table_id,
        name="open_route_encoded_table",
        description="table id with characters that must survive encoding",
        source_type="keboola",
        query_mode="materialized",
    )

    c = seeded_app["client"]
    resp = c.get(
        "/api/knowledge/search",
        params={"q": "open_route_encoded_table", "k": 20},
        headers=_auth(seeded_app["admin_token"]),
    )
    assert resp.status_code == 200, resp.text
    table_hits = [h for h in resp.json()["results"] if h["type"] == "table"]
    assert table_hits, "expected the registered table to match by name"
    from urllib.parse import quote

    for hit in table_hits:
        assert hit["open"] == {"path": f"/catalog/t/{quote(table_id, safe='')}"}


def test_m2_plugin_browser_fallback_matches_hreffor(monkeypatch):
    """M2: if a plugin hit ever reaches `_result_web_path` (unreachable in
    production today — `_open_route` routes every plugin hit native — but
    exercised here directly so the fallback cannot silently drift from
    `hrefFor`'s own plugin branch), it must resolve the plugin's own
    marketplace page, or the section-scoped Library fallback when no
    marketplace/name pair is available — never the bare Library index."""
    with_marketplace = ks._result_web_path({"type": "plugin", "marketplace_id": "curated-mp", "name": "billing-helper"})
    assert with_marketplace == "/marketplace/curated/curated-mp/billing-helper"

    without_marketplace = ks._result_web_path({"type": "plugin", "name": "billing-helper"})
    assert without_marketplace == "/library?section=plugin"


def test_m5_open_less_native_fallback_prints_nothing(monkeypatch):
    """M5: `_open_suffix`'s third branch — `open` present but neither
    `native` nor `path` — and a malformed `open_route` result stay silent
    rather than raising or printing garbage."""
    from cli.commands.search import _open_suffix

    assert _open_suffix({"open": {}}) == ""
    assert _open_suffix({"open": {"unexpected": "shape"}}) == ""


def test_m4_envelope_keys_are_exactly_query_results_retrieval(seeded_app, monkeypatch, tmp_path):
    """M4: the `{query, results, retrieval}` envelope is unchanged by the
    `open` field's addition — pinned explicitly so a future change to the
    in-place mutation loop cannot silently add/drop a top-level key without
    a test noticing. Seeds a real (public, no-RBAC) glossary hit so this is
    the NORMAL, non-empty response shape — an empty result additively
    carries `searched_collections`/`searched_tables`/`hint`, which is a
    different, already-covered contract."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src.repositories import glossary_repo

    glossary_repo().create(
        id="open_route_envelope_term",
        term="OpenRouteEnvelopeTerm",
        definition="A glossary term used to probe the envelope shape.",
    )

    c = seeded_app["client"]
    resp = c.get(
        "/api/knowledge/search",
        params={"q": "OpenRouteEnvelopeTerm", "k": 20},
        headers=_auth(seeded_app["admin_token"]),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["results"], "expected the seeded glossary term to match"
    assert set(body) == {"query", "results", "retrieval"}
