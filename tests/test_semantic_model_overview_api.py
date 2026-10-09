from __future__ import annotations

import json

_SLUG = "overview_model"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _agnes_extension(**payload) -> dict:
    return {"vendor_name": "AGNES", "data": json.dumps(payload)}


def _seed(slug: str = _SLUG) -> None:
    from src.repositories import semantic_model_repo

    model = {
        "name": slug,
        "datasets": [
            {
                "name": "orders",
                "source": "db.public.orders",
                "description": "All orders",
                "fields": [{"name": "id"}, {"name": "total"}],
            },
            {"name": "customers", "source": "db.public.customers", "fields": []},
        ],
        "metrics": [
            {
                "name": "revenue",
                "description": "Total revenue",
                "expression": {"dialects": [{"dialect": "DUCKDB", "expression": "SUM(total)"}]},
                "custom_extensions": [_agnes_extension(dataset="db.public.orders")],
            },
            {"name": "signups", "expression": {"dialects": []}},
        ],
        "relationships": [
            {
                "name": "orders_to_customers",
                "from": "orders",
                "to": "ghost",
                "from_columns": ["customer_id"],
                "to_columns": ["id"],
            }
        ],
        "custom_extensions": [
            _agnes_extension(
                constraints=[
                    {"name": "revenue_positive", "rule": "revenue > 0", "severity": "error", "metrics": ["revenue"]}
                ],
                glossary=[{"term": "ARR", "definition": "Annual recurring revenue", "see_also": ["MRR"]}],
            )
        ],
    }
    semantic_model_repo().upsert(
        id=f"manual/_/{slug}",
        slug=slug,
        name=slug,
        description="Orders and customers.",
        document="# fixture",
        document_json={"semantic_model": [model]},
        spec_version="0.2.0.dev0",
        content_hash=f"hash-{slug}",
        source="manual",
        source_ref=None,
        status="valid",
        validation_errors=None,
        validated_at=None,
    )


def test_overview_shape(seeded_app):
    _seed()
    r = seeded_app["client"].get(f"/api/semantic-models/{_SLUG}/overview", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["slug"] == _SLUG
    assert body["active_tab"] == "datasets"
    assert body["is_imported"] is False
    assert body["counts"] == {"datasets": 2, "metrics": 2, "constraints": 1, "relationships": 1, "glossary": 1}
    assert [d["name"] for d in body["datasets"]] == ["orders", "customers"]
    assert body["datasets"][0]["field_count"] == 2
    revenue = body["metrics"][0]
    assert revenue["dialects"] == ["DUCKDB"]
    assert revenue["dataset"] == "db.public.orders"
    assert body["constraints"][0]["severity"] == "error"
    assert body["glossary"][0]["see_also"] == ["MRR"]
    rel = body["relationships"][0]
    assert rel["from_linkable"] is True
    assert rel["to_linkable"] is False


def test_overview_404_for_missing_and_unreadable(seeded_app):
    _seed()
    c = seeded_app["client"]
    assert c.get("/api/semantic-models/nope/overview", headers=_auth(seeded_app["admin_token"])).status_code == 404
    assert (
        c.get(f"/api/semantic-models/{_SLUG}/overview", headers=_auth(seeded_app["analyst_token"])).status_code == 404
    )


def test_overview_q_filters_metrics_by_dataset_name(seeded_app):
    _seed()
    r = seeded_app["client"].get(
        f"/api/semantic-models/{_SLUG}/overview?tab=metrics&q=orders", headers=_auth(seeded_app["admin_token"])
    )
    body = r.json()
    assert body["active_tab"] == "metrics"
    assert body["q"] == "orders"
    assert [m["name"] for m in body["metrics"]] == ["revenue"]
    assert body["counts"]["metrics"] == 2


def test_overview_unknown_tab_falls_back_to_datasets(seeded_app):
    _seed()
    r = seeded_app["client"].get(
        f"/api/semantic-models/{_SLUG}/overview?tab=bogus", headers=_auth(seeded_app["admin_token"])
    )
    assert r.json()["active_tab"] == "datasets"


def test_the_page_is_the_spa_shell(seeded_app):
    _seed()
    r = seeded_app["client"].get(
        f"/semantic-layer/{_SLUG}?tab=metrics&q=orders", headers=_auth(seeded_app["admin_token"])
    )
    assert r.status_code == 200
    assert 'id="agnes-spa"' in r.text
