"""REST endpoint tests for /api/glossary — list, get, search."""

from __future__ import annotations

from tests.helpers.read_scope import collection_scope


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
            scope=collection_scope([]),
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
    assert term["model_uuid"] == "manual/_/retail"

    blocked = _as_principal(seeded_app, _agent_principal(set()))
    assert blocked.get(f"/api/glossary/{term['id']}").status_code == 404
    assert term["id"] not in {t["id"] for t in blocked.get("/api/glossary").json()["terms"]}

    allowed = _as_principal(seeded_app, _agent_principal({"manual/_/retail"}))
    assert allowed.get(f"/api/glossary/{term['id']}").status_code == 200


def _upstream_keyed_document(name, metastore_id, term):
    import json

    return json.dumps(
        {
            "version": "0.2.0.dev0",
            "semantic_model": [
                {
                    "name": name,
                    "datasets": [{"name": "orders", "source": "db.public.orders"}],
                    "custom_extensions": [
                        {
                            "vendor_name": "AGNES",
                            "data": json.dumps(
                                {
                                    "metastore_id": metastore_id,
                                    "glossary": [{"term": term, "definition": "Defined upstream."}],
                                }
                            ),
                        }
                    ],
                }
            ],
        }
    )


def _sync_upstream_models():
    from src.semantic.importer import import_documents

    import_documents(
        {"source": "git", "source_ref": "repo1"},
        [
            _upstream_keyed_document("Retail", "uuid-retail", "Churn retail"),
            _upstream_keyed_document("People", "uuid-people", "Churn people"),
        ],
    )


def test_projection_stamps_the_stored_model_id_when_the_upstream_key_differs(seeded_app):
    from src.repositories import glossary_repo

    _sync_upstream_models()

    terms = {t["term"]: t for t in glossary_repo().list(limit=100)}
    assert terms["Churn retail"]["id"].startswith("git/repo1/uuid-retail/")
    assert terms["Churn retail"]["model_uuid"] == "git/repo1/Retail"
    assert terms["Churn people"]["model_uuid"] == "git/repo1/People"


def test_an_upstream_keyed_term_does_not_leak_to_a_principal_without_model_access(seeded_app):
    from src.repositories import glossary_repo

    _sync_upstream_models()
    ids = {t["term"]: t["id"] for t in glossary_repo().list(limit=100)}
    retail, people = ids["Churn retail"], ids["Churn people"]

    blocked = _as_principal(seeded_app, _agent_principal(set()))
    assert blocked.get("/api/glossary").json()["terms"] == []
    assert blocked.get("/api/glossary/search", params={"q": "churn"}).json()["terms"] == []
    assert blocked.get(f"/api/glossary/{retail}").status_code == 404

    allowed = _as_principal(seeded_app, _agent_principal({"git/repo1/Retail"}))
    assert {t["id"] for t in allowed.get("/api/glossary").json()["terms"]} == {retail}
    assert {t["id"] for t in allowed.get("/api/glossary/search", params={"q": "churn"}).json()["terms"]} == {retail}
    assert allowed.get(f"/api/glossary/{retail}").status_code == 200
    assert allowed.get(f"/api/glossary/{people}").status_code == 404


def test_a_legacy_projected_term_without_a_model_id_is_hidden_unless_its_model_resolves(seeded_app):
    from src.repositories import glossary_repo

    _sync_upstream_models()
    glossary_repo().create(
        id="git/repo1/Retail/legacy_term", term="Legacy churn", definition="d", source="git", source_ref="repo1"
    )
    glossary_repo().create(
        id="git/repo1/gone-uuid/orphan", term="Orphan churn", definition="d", source="git", source_ref="repo1"
    )

    client = _as_principal(seeded_app, _agent_principal({"git/repo1/Retail"}))
    listed = {t["id"] for t in client.get("/api/glossary").json()["terms"]}

    assert "git/repo1/Retail/legacy_term" in listed
    assert "git/repo1/gone-uuid/orphan" not in listed
    assert client.get("/api/glossary/git/repo1/gone-uuid/orphan").status_code == 404


def test_unified_search_hides_upstream_keyed_terms_from_a_principal_without_model_access(seeded_app):
    from app.api.glossary import glossary_term_filter
    from src.search.unified import unified_search

    _sync_upstream_models()

    def glossary_hits(principal):
        hits = unified_search(
            "churn",
            scope=collection_scope([]),
            tables=[],
            glossary_visible=glossary_term_filter(principal),
            k=50,
        )
        return {h["term"] for h in hits if h["type"] == "glossary"}

    assert glossary_hits(_agent_principal(set())) == set()
    assert glossary_hits(_agent_principal({"git/repo1/People"})) == {"Churn people"}


def _seed_hidden_then_visible(hidden=600):
    from src.repositories import glossary_repo, semantic_model_repo

    semantic_model_repo().upsert(
        id="manual/_/secret",
        slug="secret",
        name="secret",
        description="secret",
        document="version: '0.2.0.dev0'\nsemantic_model:\n  - name: secret\n    datasets: []\n",
        document_json={"semantic_model": [{"name": "secret", "datasets": []}]},
        spec_version="0.2.0.dev0",
        content_hash="h-secret",
        source="manual",
        source_ref=None,
        status="valid",
        validation_errors=None,
        validated_at=None,
    )
    for i in range(hidden):
        glossary_repo().create(
            id=f"hidden-{i:04d}",
            term=f"Aardvark churn {i:04d}",
            definition="d",
            model_uuid="manual/_/secret",
            refresh_fts=False,
        )
    glossary_repo().create(id="visible-zebra", term="Zebra churn", definition="d")
    glossary_repo().refresh_search_index()


def test_hidden_terms_cannot_crowd_a_visible_term_out_of_the_list_and_search_window(seeded_app):
    _seed_hidden_then_visible()
    client = _as_principal(seeded_app, _agent_principal(set()))

    assert [t["id"] for t in client.get("/api/glossary", params={"limit": 5}).json()["terms"]] == ["visible-zebra"]
    searched = client.get("/api/glossary/search", params={"q": "churn", "limit": 5}).json()["terms"]
    assert [t["id"] for t in searched] == ["visible-zebra"]


def test_hidden_terms_cannot_crowd_a_visible_term_out_of_unified_search(seeded_app):
    from app.api.glossary import glossary_term_filter
    from src.search.unified import unified_search

    _seed_hidden_then_visible()
    hits = unified_search(
        "churn",
        scope=collection_scope([]),
        tables=[],
        glossary_visible=glossary_term_filter(_agent_principal(set())),
        k=5,
    )

    assert [h["id"] for h in hits if h["type"] == "glossary"] == ["visible-zebra"]


def test_a_shared_upstream_key_stamps_the_model_the_projection_actually_used(seeded_app):
    from src.repositories import glossary_repo
    from src.semantic.importer import import_documents

    import_documents(
        {"source": "git", "source_ref": "repo1"},
        [
            _upstream_keyed_document("Retail", "uuid-shared", "Churn retail"),
            _upstream_keyed_document("People", "uuid-shared", "Churn people"),
        ],
    )
    import_documents(
        {"source": "git", "source_ref": "repo2"},
        [
            _upstream_keyed_document("People", "uuid-shared", "Churn people"),
            _upstream_keyed_document("Retail", "uuid-shared", "Churn retail"),
        ],
    )

    by_ref = {}
    for term in glossary_repo().list(limit=100):
        by_ref.setdefault(term["source_ref"], {})[term["term"]] = term["model_uuid"]
    assert by_ref["repo1"] == {"Churn retail": "git/repo1/Retail"}
    assert by_ref["repo2"] == {"Churn people": "git/repo2/People"}


def test_page_visible_rows_keeps_paging_past_any_number_of_hidden_pages():
    from src.search.unified import GLOSSARY_PAGE_SIZE, page_visible_rows

    hidden_pages = 80
    total = hidden_pages * GLOSSARY_PAGE_SIZE
    rows = [{"id": f"h{i}", "hidden": True} for i in range(total)] + [{"id": "visible", "hidden": False}]

    def fetch(limit, offset):
        return rows[offset : offset + limit]

    found = page_visible_rows(fetch, lambda row: not row["hidden"], 5)

    assert [row["id"] for row in found] == ["visible"]


def test_unified_search_keeps_a_term_found_only_through_a_see_also_name(seeded_app, monkeypatch):
    from src.repositories import glossary_repo
    from src.search.unified import unified_search

    monkeypatch.setattr("src.ingest.retrieval.relevance_floor_enabled", lambda: True)
    glossary_repo().create(id="t-svc", term="service", definition="A running system.", see_also=["attrition"])

    hits = unified_search("attrition", scope=collection_scope([]), tables=[], glossary_visible=None, k=10)

    assert "t-svc" in {h["id"] for h in hits if h["type"] == "glossary"}
