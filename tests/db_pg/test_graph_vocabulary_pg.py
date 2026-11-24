from __future__ import annotations

import json

import pytest


@pytest.fixture
def pg_env(tmp_path, monkeypatch, pg_engine_at_head):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    import src.db_pg as db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories.graph_resolution_pg import clear_identity_cache

    clear_identity_cache()
    yield
    clear_identity_cache()


def _person_name_field() -> dict:
    return {
        "name": "name",
        "custom_extensions": [{"vendor_name": "AGNES", "data": json.dumps({"identity": "person_name"})}],
    }


def _seed_ontology(types: list[tuple[str, dict]]) -> None:
    from src.repositories import semantic_model_repo

    document = {
        "version": "0.1.0",
        "semantic_model": [
            {
                "name": "tickets",
                "datasets": [
                    {"name": name, "source": f"ontology_node_type:{name}", "fields": [field]} for name, field in types
                ],
            }
        ],
    }
    semantic_model_repo().upsert(
        id="sm_vocabulary",
        slug="vocabulary",
        name="tickets",
        description="ontology",
        document=json.dumps(document),
        document_json=document,
        spec_version="0.1.0",
        content_hash="hash-vocabulary",
        source="upload",
        source_ref=None,
        status="valid",
        validation_errors=None,
        validated_at=None,
    )


def test_default_facets_and_guidance_follow_the_instances_own_ontology(pg_env, monkeypatch):
    from app.api.graph import default_facet_types
    from src.claude_md import _graph_types
    from src.graph_vocabulary import guidance_types_line
    from src.repositories.graph_resolution_pg import clear_identity_cache

    assert default_facet_types() == []
    assert guidance_types_line() == ""

    plain = {"name": "name"}
    _seed_ontology(
        [
            ("person", _person_name_field()),
            ("ticket", plain),
            ("product", plain),
            ("patent", plain),
            ("release", plain),
            ("team", plain),
        ]
    )

    clear_identity_cache()
    assert default_facet_types() == ["ticket", "product", "patent", "release"]
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    assert _graph_types(True) == ["person", "ticket", "product", "patent", "release", "team"]
    assert _graph_types(False) == []
    line = guidance_types_line()
    assert "person, ticket, product, patent, release, team" in line
    assert "client" not in line and "industry" not in line
