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


def test_a_chunk_hit_routes_to_the_browser_library_path(seeded_app, monkeypatch, tmp_path):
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
        assert hit["open"] == {"path": "/library"}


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
