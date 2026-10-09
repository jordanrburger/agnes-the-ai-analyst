"""REST endpoint tests for /api/glossary — list, get, search."""

from __future__ import annotations


def test_list_glossary_terms(seeded_app):
    c = seeded_app["client"]
    token = seeded_app["analyst_token"]
    from src.repositories import glossary_repo

    glossary_repo().create(id="a", term="Zeta", definition="z")
    glossary_repo().create(id="b", term="Alpha", definition="a")

    r = c.get("/api/glossary", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200
    terms = [t["term"] for t in r.json()["terms"]]
    assert terms == ["Alpha", "Zeta"]


def test_list_glossary_terms_requires_auth(seeded_app):
    c = seeded_app["client"]
    r = c.get("/api/glossary")
    assert r.status_code == 401


def test_get_glossary_term_by_id(seeded_app):
    c = seeded_app["client"]
    token = seeded_app["analyst_token"]
    from src.repositories import glossary_repo

    glossary_repo().create(id="kb/m/mrr", term="MRR", definition="Monthly recurring revenue.")

    r = c.get("/api/glossary/kb/m/mrr", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200
    assert r.json()["term"] == "MRR"


def test_get_glossary_term_404(seeded_app):
    c = seeded_app["client"]
    token = seeded_app["analyst_token"]
    r = c.get("/api/glossary/does-not-exist", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 404


def test_search_glossary_terms(seeded_app):
    c = seeded_app["client"]
    token = seeded_app["analyst_token"]
    from src.repositories import glossary_repo

    glossary_repo().create(id="a", term="Churn Rate", definition="Percent of customers lost.")
    glossary_repo().create(id="b", term="Unrelated", definition="Nothing to do with the query.")

    r = c.get("/api/glossary/search", params={"q": "churn"}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200
    body = r.json()
    ids = {t["id"] for t in body["terms"]}
    assert ids == {"a"}


def _seed_scoped_terms():
    from src.repositories import glossary_repo, semantic_model_repo

    doc = "version: '0.2.0.dev0'\nsemantic_model:\n  - name: retail\n    datasets: []\n"
    for slug in ("retail", "hr"):
        semantic_model_repo().upsert(
            id=f"manual/_/{slug}",
            slug=slug,
            name=slug,
            description=slug,
            document=doc,
            document_json={"semantic_model": [{"name": slug, "datasets": []}]},
            spec_version="0.2.0.dev0",
            content_hash=f"h-{slug}",
            source="manual",
            source_ref=None,
            status="valid",
            validation_errors=None,
            validated_at=None,
        )
    glossary_repo().create(id="t-retail", term="Churn retail", definition="d", model_uuid="manual/_/retail")
    glossary_repo().create(id="t-hr", term="Churn hr", definition="d", model_uuid="manual/_/hr")
    glossary_repo().create(id="t-free", term="Churn free", definition="d")


def _agent_principal(readable_models):
    from app.auth.session_principal import AgentPrincipal

    return AgentPrincipal(
        session_id="s",
        agent_id="a",
        owner_user_id="analyst1",
        owner_email="analyst@test.com",
        intersection={"semantic_model": frozenset(readable_models)},
    )


def _as_principal(seeded_app, principal):
    from app.auth.dependencies import get_current_user

    client = seeded_app["client"]
    client.app.dependency_overrides[get_current_user] = lambda: principal
    return client


def test_a_restricted_principal_sees_only_glossary_terms_of_readable_models(seeded_app):
    _seed_scoped_terms()
    client = _as_principal(seeded_app, _agent_principal({"manual/_/retail"}))

    listed = {t["id"] for t in client.get("/api/glossary").json()["terms"]}
    searched = {t["id"] for t in client.get("/api/glossary/search", params={"q": "churn"}).json()["terms"]}

    assert listed == searched == {"t-retail", "t-free"}
    assert client.get("/api/glossary/t-retail").status_code == 200
    assert client.get("/api/glossary/t-free").status_code == 200
    assert client.get("/api/glossary/t-hr").status_code == 404


def test_a_restricted_principal_without_model_access_keeps_only_unscoped_terms(seeded_app):
    _seed_scoped_terms()
    client = _as_principal(seeded_app, _agent_principal(set()))

    assert {t["id"] for t in client.get("/api/glossary").json()["terms"]} == {"t-free"}


def test_a_normal_user_still_sees_every_glossary_term(seeded_app):
    _seed_scoped_terms()
    token = seeded_app["analyst_token"]

    listed = seeded_app["client"].get("/api/glossary", headers={"Authorization": f"Bearer {token}"})

    assert {t["id"] for t in listed.json()["terms"]} == {"t-retail", "t-hr", "t-free"}


def test_unified_search_drops_glossary_hits_the_principal_cannot_read(seeded_app):
    from app.api.glossary import glossary_term_filter
    from src.search.unified import unified_search

    _seed_scoped_terms()
    principal = _agent_principal({"manual/_/retail"})

    def hit_ids(visible):
        hits = unified_search(
            "churn",
            corpus_ids=[],
            user_groups=None,
            granted_domains=None,
            tables=[],
            glossary_visible=visible,
            k=50,
        )
        return {h["id"] for h in hits if h["type"] == "glossary"}

    assert hit_ids(None) >= {"t-hr"}
    assert "t-hr" not in hit_ids(glossary_term_filter(principal))
    assert "t-retail" in hit_ids(glossary_term_filter(principal))


def test_a_projected_term_is_scoped_to_the_model_it_was_projected_from(seeded_app):
    import json

    from src.repositories import glossary_repo, semantic_model_repo
    from src.semantic.projection import project_document

    doc = {
        "semantic_model": [
            {
                "name": "retail",
                "datasets": [],
                "custom_extensions": [
                    {
                        "vendor_name": "AGNES",
                        "data": json.dumps({"glossary": [{"term": "ARR", "definition": "Annual recurring revenue."}]}),
                    }
                ],
            }
        ]
    }
    semantic_model_repo().upsert(
        id="manual/_/retail",
        slug="retail",
        name="retail",
        description="retail",
        document="version: '0.2.0.dev0'\nsemantic_model:\n  - name: retail\n    datasets: []\n",
        document_json={"semantic_model": [{"name": "retail", "datasets": []}]},
        spec_version="0.2.0.dev0",
        content_hash="h-retail",
        source="manual",
        source_ref=None,
        status="valid",
        validation_errors=None,
        validated_at=None,
    )
    project_document(doc, source="manual", source_ref=None)
    (term,) = [t for t in glossary_repo().list(limit=100) if t["term"] == "ARR"]
    assert term.get("model_uuid") is None

    blocked = _as_principal(seeded_app, _agent_principal(set()))
    assert blocked.get(f"/api/glossary/{term['id']}").status_code == 404
    assert term["id"] not in {t["id"] for t in blocked.get("/api/glossary").json()["terms"]}

    allowed = _as_principal(seeded_app, _agent_principal({"manual/_/retail"}))
    assert allowed.get(f"/api/glossary/{term['id']}").status_code == 200
