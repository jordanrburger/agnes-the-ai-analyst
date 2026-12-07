"""Write-path tests for the ontology builder (fact-graph-over-Collections
§13.2, "Ontology builder").

PG-only, no DuckDB half to parametrize against (A3 ratchet) -- see
``docs/migrations.md`` -> "Adding a PG-only feature". Two layers, mirroring
``tests/db_pg/test_graph_ingest_pg.py``:

* Direct :class:`OntologyDraftsPgRepository` calls -- precise, fast.
* HTTP round-trips via ``build_seeded_client("pg", ...)`` -- draft CRUD,
  import, and the Save-only-write invariant end to end: section edits never
  create a semantic model; Save creates exactly one.
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# repository — direct
# ---------------------------------------------------------------------------


def _repo(pg_engine_at_head):
    from src.repositories.ontology_drafts_pg import OntologyDraftsPgRepository

    return OntologyDraftsPgRepository(pg_engine_at_head)


def test_create_get_update_delete_round_trip(pg_engine_at_head):
    repo = _repo(pg_engine_at_head)
    row = repo.create(name="my ontology", created_by="admin1")
    assert row["name"] == "my ontology"
    assert row["node_types"] == {}
    assert row["edge_types"] == {}
    assert row["saved_model_slug"] is None

    fetched = repo.get(row["id"])
    assert fetched["id"] == row["id"]

    updated = repo.update(row["id"], node_types={"client": {"attrs": {}}})
    assert updated["node_types"] == {"client": {"attrs": {}}}
    # Untouched fields survive a partial update.
    assert updated["name"] == "my ontology"

    repo.mark_saved(row["id"], saved_model_slug="my_ontology")
    assert repo.get(row["id"])["saved_model_slug"] == "my_ontology"

    assert row["id"] in [r["id"] for r in repo.list()]

    repo.delete(row["id"])
    assert repo.get(row["id"]) is None


def test_update_unknown_draft_returns_none(pg_engine_at_head):
    repo = _repo(pg_engine_at_head)
    assert repo.update("does-not-exist", name="x") is None


# ---------------------------------------------------------------------------
# HTTP round-trip
# ---------------------------------------------------------------------------


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _pg_client(tmp_path, monkeypatch, pg_engine_at_head):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine_at_head)
    return client, admin_token


def test_http_draft_crud(tmp_path, monkeypatch, pg_engine_at_head):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine_at_head)
    headers = _auth(admin_token)

    created = client.post("/api/admin/ontology/drafts", json={"name": "acme"}, headers=headers)
    assert created.status_code == 201, created.text
    draft_id = created.json()["id"]

    listed = client.get("/api/admin/ontology/drafts", headers=headers)
    assert any(d["id"] == draft_id for d in listed.json())

    got = client.get(f"/api/admin/ontology/drafts/{draft_id}", headers=headers)
    assert got.status_code == 200
    assert got.json()["name"] == "acme"

    deleted = client.delete(f"/api/admin/ontology/drafts/{draft_id}", headers=headers)
    assert deleted.status_code == 204

    missing = client.get(f"/api/admin/ontology/drafts/{draft_id}", headers=headers)
    assert missing.status_code == 404


def test_http_import_fills_draft_and_never_creates_a_semantic_model(tmp_path, monkeypatch, pg_engine_at_head):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine_at_head)
    headers = _auth(admin_token)

    draft_id = client.post("/api/admin/ontology/drafts", json={"name": "x"}, headers=headers).json()["id"]

    yaml_text = (
        "name: acme_ontology\n"
        "node_types:\n"
        "  client:\n"
        "    description: A client company.\n"
        "    attrs:\n"
        "      name: {type: string, required: true}\n"
        "edge_types: {}\n"
    )
    r = client.post(f"/api/admin/ontology/drafts/{draft_id}/import", json={"text": yaml_text}, headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert "client" in body["draft"]["node_types"]
    assert "node types" in body["report"].lower()
    assert "datasets" in body["report"].lower()

    models = client.get("/api/admin/semantic-models", headers=headers).json()
    assert not any(m.get("slug") == "acme_ontology" for m in models)


def test_http_save_only_write_editing_never_writes_until_save(tmp_path, monkeypatch, pg_engine_at_head):
    """The core invariant (spec §13.2): section edits (PUT) never touch
    semantic_models; Save creates exactly one model, exactly once."""
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine_at_head)
    headers = _auth(admin_token)

    draft_id = client.post("/api/admin/ontology/drafts", json={"name": "widgets_co"}, headers=headers).json()["id"]

    def _model_slugs():
        return {m.get("slug") for m in client.get("/api/admin/semantic-models", headers=headers).json()}

    before = _model_slugs()

    # Several section edits — none of these is a write to the live ontology.
    for i in range(3):
        r = client.put(
            f"/api/admin/ontology/drafts/{draft_id}",
            json={"node_types": {f"entity_{i}": {"attrs": {"name": {"type": "string"}}}}},
            headers=headers,
        )
        assert r.status_code == 200, r.text
        assert _model_slugs() == before

    r = client.put(
        f"/api/admin/ontology/drafts/{draft_id}",
        json={
            "node_types": {"client": {"attrs": {"name": {"type": "string"}}}},
            "edge_types": {"owned_by": {"src": "client", "dst": "client"}},
        },
        headers=headers,
    )
    assert r.status_code == 200
    assert _model_slugs() == before

    # Save — the ONE write.
    saved = client.post(f"/api/admin/ontology/drafts/{draft_id}/save", headers=headers)
    assert saved.status_code == 200, saved.text
    slug = saved.json()["model"]["slug"]
    assert slug == "widgets_co"
    assert _model_slugs() == before | {slug}

    # The draft itself records what it became.
    draft = client.get(f"/api/admin/ontology/drafts/{draft_id}", headers=headers).json()
    assert draft["saved_model_slug"] == slug

    # Saving again (Save posts once per click, but the button can be pressed
    # twice) upserts the same slug rather than creating a second row.
    saved_again = client.post(f"/api/admin/ontology/drafts/{draft_id}/save", headers=headers)
    assert saved_again.status_code == 200
    assert saved_again.json()["model"]["slug"] == slug
    all_models = client.get("/api/admin/semantic-models", headers=headers).json()
    assert sum(1 for m in all_models if m.get("slug") == slug) == 1


def test_http_save_empty_draft_is_422(tmp_path, monkeypatch, pg_engine_at_head):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine_at_head)
    headers = _auth(admin_token)
    draft_id = client.post("/api/admin/ontology/drafts", json={"name": "empty"}, headers=headers).json()["id"]

    r = client.post(f"/api/admin/ontology/drafts/{draft_id}/save", headers=headers)
    assert r.status_code == 422
    assert r.json()["detail"]["error"] == "empty_draft"


def test_http_save_relationship_description_survives_into_the_model(tmp_path, monkeypatch, pg_engine_at_head):
    """The end-to-end path for section 3's description field: draft edit ->
    Save -> the saved semantic-model document carries the relationship's own
    description, not just the entity endpoints' descriptions."""
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine_at_head)
    headers = _auth(admin_token)
    draft_id = client.post("/api/admin/ontology/drafts", json={"name": "desc_test"}, headers=headers).json()["id"]
    client.put(
        f"/api/admin/ontology/drafts/{draft_id}",
        json={
            "node_types": {"a": {"attrs": {}}, "b": {"attrs": {}}},
            "edge_types": {"linked_to": {"src": "a", "dst": "b", "description": "what this relationship represents"}},
        },
        headers=headers,
    )
    saved = client.post(f"/api/admin/ontology/drafts/{draft_id}/save", headers=headers)
    assert saved.status_code == 200, saved.text
    model = client.get(f"/api/admin/semantic-models/{saved.json()['model']['slug']}", headers=headers).json()
    assert "what this relationship represents" in model["document"]


def test_http_save_evidence_required_false_survives_into_the_model(tmp_path, monkeypatch, pg_engine_at_head):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine_at_head)
    headers = _auth(admin_token)
    draft_id = client.post("/api/admin/ontology/drafts", json={"name": "ev_test"}, headers=headers).json()["id"]
    client.put(
        f"/api/admin/ontology/drafts/{draft_id}",
        json={
            "node_types": {"a": {"attrs": {}}, "b": {"attrs": {}}},
            "edge_types": {"maybe_related": {"src": "a", "dst": "b", "evidence_required": False}},
        },
        headers=headers,
    )
    saved = client.post(f"/api/admin/ontology/drafts/{draft_id}/save", headers=headers)
    assert saved.status_code == 200, saved.text
    model = client.get(f"/api/admin/semantic-models/{saved.json()['model']['slug']}", headers=headers).json()
    document = model["document"]
    assert "NOT required" in document


def _seed_documents(texts, slug="propose-src"):
    from src.repositories import corpus_chunks_repo, corpus_files_repo, file_corpora_repo

    corpus_id = file_corpora_repo().create(name=slug, slug=slug, description=None, created_by="u1")
    for index, text in enumerate(texts):
        file_id = corpus_files_repo().add(
            corpus_id=corpus_id,
            filename=f"doc{index}.md",
            sha256=f"s{index}",
            file_type="md",
            size_bytes=len(text),
            storage_path=f"/x{index}",
        )
        corpus_files_repo().set_status(file_id, status="indexed", detail={})
        corpus_chunks_repo().add_many([{"corpus_id": corpus_id, "file_id": file_id, "ordinal": 0, "text": text}])
    return corpus_id


def test_http_propose_fills_an_empty_draft_from_a_sample_and_refuses_a_full_one(
    tmp_path, monkeypatch, pg_engine_at_head
):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine_at_head)
    headers = _auth(admin_token)
    corpus_id = _seed_documents(
        ["The billing application is owned by the payments squad.", "Runbook: restart billing."]
    )
    seen = {}

    class _FakeExtractor:
        def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, **_):
            seen.update(prompt=prompt, schema_name=schema_name)
            return {
                "name": "Company Wiki",
                "entity_types": [
                    {
                        "name": "Service",
                        "description": "A system. Signal - a named system.",
                        "synonyms": ["application"],
                    },
                    {"name": "team", "description": "Owners. Signal - a named team.", "synonyms": ["squad"]},
                ],
                "relationship_types": [
                    {"name": "owned_by", "from": "service", "to": "team", "description": "The team runs it."},
                    {"name": "related_to", "from": "service", "to": "team"},
                    {"name": "runs_in", "from": "service", "to": "nowhere"},
                ],
            }

    import app.api.ontology as ontology_mod

    monkeypatch.setattr(ontology_mod, "_make_extractor", lambda: _FakeExtractor())
    draft_id = client.post("/api/admin/ontology/drafts", json={"name": "wiki"}, headers=headers).json()["id"]

    r = client.post(
        f"/api/admin/ontology/drafts/{draft_id}/propose", json={"collection_id": corpus_id}, headers=headers
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body["node_types"]) == {"service", "team"}
    assert body["node_types"]["service"]["synonyms"] == ["application"]
    assert set(body["edge_types"]) == {"owned_by"}
    assert {s["name"] for s in body["document_sample"]} == {"doc0.md", "doc1.md"}
    assert {s["collection_id"] for s in body["document_sample"]} == {corpus_id}
    assert body["leftover_report"].startswith("Drafted by the model from 2 sampled documents")
    assert "billing application" in seen["prompt"] and seen["schema_name"] == "ontology_proposal"

    again = client.post(
        f"/api/admin/ontology/drafts/{draft_id}/propose", json={"collection_id": corpus_id}, headers=headers
    )
    assert again.status_code == 409 and again.json()["detail"]["error"] == "draft_not_empty"

    from src.repositories import ontology_drafts_repo

    class _EditedMeanwhile(_FakeExtractor):
        def extract_json(self, *args, **kwargs):
            ontology_drafts_repo().update(draft_id, node_types={"contract": {}}, edge_types={})
            return super().extract_json(*args, **kwargs)

    monkeypatch.setattr(ontology_mod, "_make_extractor", lambda: _EditedMeanwhile())
    late = client.post(
        f"/api/admin/ontology/drafts/{draft_id}/propose",
        json={"collection_id": corpus_id, "replace": True},
        headers=headers,
    )
    assert late.status_code == 409 and late.json()["detail"]["error"] == "draft_changed"
    kept = client.get(f"/api/admin/ontology/drafts/{draft_id}", headers=headers).json()
    assert kept["node_types"] == {"contract": {}}


def test_ontology_builder_cannot_sample_a_managed_document(tmp_path, monkeypatch, pg_engine_at_head):
    from datetime import timedelta

    import src.repositories as repos
    from tests.db_pg.test_exhaustive_snapshot_pg import _add

    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine_at_head)
    headers = _auth(admin_token)
    collection = repos.file_corpora_repo().create(
        name="Protected pilot", slug="private-ontology-fixture", description=None, created_by="admin1"
    )
    repos.source_connections_repo().create(id="managed-ontology", name="Managed source", source_type="test", config={})
    access = repos.document_reader_access_repo()
    assert access.reserve_collection("managed-ontology", collection)
    file_id, blob = _add(repos, collection, "protected")
    assert access.bind("managed-ontology", "admin1", collection, "subject")
    refresh = access.begin_refresh("managed-ontology", "admin1", "subject")
    assert access.publish(
        refresh, {file_id: blob.sha256}, None, verified_at=refresh.started_at, lifetime=timedelta(minutes=5)
    )
    assert access.visible_file_ids("managed-ontology", "admin1") == {file_id}

    draft = client.post("/api/admin/ontology/drafts", json={"name": "Pilot"}, headers=headers).json()["id"]
    base = "/api/admin/ontology"
    proposal = client.post(f"{base}/drafts/{draft}/propose", json={"collection_id": collection}, headers=headers)
    preview = client.post(f"{base}/dry-run", json={"collection_id": collection, "file_id": file_id}, headers=headers)
    sample = client.put(
        f"{base}/drafts/{draft}", json={"suggest_sample": {"collection_id": collection}}, headers=headers
    )
    assert proposal.status_code == preview.status_code == sample.status_code == 404
    assert proposal.json() == preview.json() == sample.json() == {"detail": "collection_not_found"}
    quoted = {
        "service": {"builder_example": {"quote": "protected text", "collection_id": collection, "file_id": file_id}}
    }
    reference = {"collection_id": collection, "file_id": file_id}
    hidden = {"node_types": quoted, "dry_run_results": {**reference, "facts": []}, "document_sample": [reference]}
    stored = client.put(f"{base}/drafts/{draft}", json=hidden, headers=headers).json()
    current = client.get(f"{base}/drafts/{draft}", headers=headers).json()
    listed = next(row for row in client.get(f"{base}/drafts", headers=headers).json() if row["id"] == draft)
    for shown in (stored, current, listed):
        assert shown["node_types"] == {"service": {}}
        assert shown["example_links"] == {}
        assert shown["dry_run_results"] is None
        assert shown["document_sample"] == []
    edited = {"service": {}, "team": {"description": "Owners."}}
    client.put(f"{base}/drafts/{draft}", json={"node_types": edited, "document_sample": []}, headers=headers)
    kept = repos.ontology_drafts_repo().get(draft)
    assert kept["node_types"]["service"] == quoted["service"]
    assert kept["node_types"]["team"] == {"description": "Owners."}
    assert kept["document_sample"] == [reference]
    renamed = {"platform": {}, "team": edited["team"]}
    body = {"node_types": renamed, "node_type_renames": {"platform": "service"}}
    shown = client.put(f"{base}/drafts/{draft}", json=body, headers=headers).json()
    assert shown["node_types"]["platform"] == {}
    kept = repos.ontology_drafts_repo().get(draft)
    assert kept["node_types"] == {"platform": quoted["service"], "team": edited["team"]}
    endpoint = f"{base}/drafts/{draft}"
    edge = {"src": "platform", "dst": "team", **quoted["service"]}
    wildcard = {"src": "*", "dst": "platform"}
    client.put(endpoint, json={"edge_types": {"owned_by": edge, "any": wildcard}}, headers=headers).raise_for_status()
    operation = "31811de5-e9cf-4e8d-b8bd-c244cfd81936"
    drop = {"drop_type": {"operation_id": operation, "kind": "entity", "name": "platform"}}
    for _ in range(2):
        result = client.put(endpoint, json=drop, headers=headers)
        result.raise_for_status()
        assert result.json()["dropped_relationships"] == 2
        assert result.json()["edge_types"] == {}
        assert "protected text" not in result.text
    edit = {
        "node_types": {"team": {"description": "Edited meanwhile"}},
        "expected_updated_at": result.json()["updated_at"],
    }
    viewed = client.put(endpoint, json=edit, headers=headers)
    viewed.raise_for_status()
    stale_edit = {"node_types": viewed.json()["node_types"], "expected_updated_at": viewed.json()["updated_at"]}
    undo = {"undo_drop": operation}
    for _ in range(2):
        result = client.put(endpoint, json=undo, headers=headers)
        result.raise_for_status()
        assert result.json()["node_types"]["team"] == {"description": "Edited meanwhile"}
        assert result.json()["skipped_relationships"] == {}
        assert result.json()["example_links"] == {}
        assert "protected text" not in result.text
    assert client.put(endpoint, json=stale_edit, headers=headers).status_code == 409
    latest = client.get(endpoint, headers=headers).json()
    fresh_edit = {"node_types": {**latest["node_types"], "team": {}}, "expected_updated_at": latest["updated_at"]}
    client.put(endpoint, json=fresh_edit, headers=headers).raise_for_status()
    kept = repos.ontology_drafts_repo().get(draft)
    assert kept["node_types"]["platform"] == quoted["service"]
    assert kept["edge_types"] == {"owned_by": edge, "any": wildcard}
    drop["drop_type"]["operation_id"] = "56325937-2fc8-4124-97a3-4f4b972ff197"
    client.put(endpoint, json=drop, headers=headers).raise_for_status()
    client.put(endpoint, json={"node_types": {}}, headers=headers).raise_for_status()
    restored = client.put(endpoint, json={"undo_drop": drop["drop_type"]["operation_id"]}, headers=headers)
    restored.raise_for_status()
    assert restored.json()["skipped_relationships"] == {"owned_by": ["team"]}
    assert restored.json()["edge_types"] == {"any": wildcard}
    assert client.put(endpoint, json=undo, headers=headers).status_code == 409
    replayed_drop = {"drop_type": {"operation_id": operation, "kind": "entity", "name": "platform"}}
    assert client.put(endpoint, json=replayed_drop, headers=headers).status_code == 409
    assert repos.ontology_drafts_repo().get(draft)["node_types"]["platform"] == quoted["service"]
    from_sample = client.post(
        f"{base}/drafts/{draft}/propose", json={"use_draft_sample": True, "replace": True}, headers=headers
    )
    assert from_sample.status_code == 422
    assert from_sample.json()["detail"]["error"] == "no_readable_documents"


def test_sample_step_says_why_a_collection_cannot_be_sampled(tmp_path, monkeypatch, pg_engine_at_head):
    from src.repositories import corpus_files_repo

    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine_at_head)
    headers = _auth(admin_token)
    draft = client.post("/api/admin/ontology/drafts", json={"name": "why"}, headers=headers).json()["id"]
    blank = _seed_documents(["   ", "\n"])
    pending = _seed_documents(["queued text"], slug="queued-src")
    for row in corpus_files_repo().list_for_corpus(pending, limit=10):
        corpus_files_repo().set_status(row["id"], status="pending", detail={})
    errors = {}
    for name, collection in {"blank": blank, "pending": pending}.items():
        response = client.put(
            f"/api/admin/ontology/drafts/{draft}",
            json={"suggest_sample": {"collection_id": collection}},
            headers=headers,
        )
        assert response.status_code == 422
        errors[name] = response.json()["detail"]["error"]
    assert errors == {"blank": "documents_without_text", "pending": "no_indexed_documents"}


def test_http_guided_flow_keeps_questions_and_sample_and_never_publishes_a_document_quote(
    tmp_path, monkeypatch, pg_engine_at_head
):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine_at_head)
    headers = _auth(admin_token)
    corpus_id = _seed_documents(
        ["The billing application is owned by the payments squad.", "Runbook: restart the ledger service."]
    )
    created = client.post(
        "/api/admin/ontology/drafts", json={"name": "guided", "questions": ["Who owns billing?"]}, headers=headers
    ).json()
    url = f"/api/admin/ontology/drafts/{created['id']}"
    client.put(url, json={"questions": ["Who owns billing?", " What runs where? "]}, headers=headers)
    assert client.get(url, headers=headers).json()["questions"] == ["Who owns billing?", "What runs where?"]

    suggested = client.put(url, json={"suggest_sample": {"collection_id": corpus_id}}, headers=headers).json()
    assert len(suggested["document_sample"]) == 2
    chosen = [entry for entry in suggested["document_sample"] if entry["name"] == "doc0.md"]
    client.put(url, json={"document_sample": chosen}, headers=headers)

    seen = {}

    class _FakeExtractor:
        def extract_json(self, prompt, **_):
            seen["prompt"] = prompt
            return {
                "entity_types": [
                    {"name": "service", "description": "A system.", "example": "billing application is owned by"},
                    {"name": "team", "description": "Owners.", "example": "a quote the document does not hold"},
                ],
                "relationship_types": [],
            }

    import app.api.ontology as ontology_mod

    monkeypatch.setattr(ontology_mod, "_make_extractor", lambda: _FakeExtractor())
    proposed = client.post(f"{url}/propose", json={"use_draft_sample": True}, headers=headers)
    assert proposed.status_code == 200, proposed.text
    body = proposed.json()
    assert "billing application" in seen["prompt"] and "ledger service" not in seen["prompt"]
    assert body["document_sample"] == chosen
    assert body["node_types"]["service"]["builder_example"]["quote"] == "billing application is owned by"
    assert "builder_example" not in body["node_types"]["team"]
    file_id = chosen[0]["file_id"]
    from src.repositories import file_corpora_repo

    slug = file_corpora_repo().get(corpus_id)["slug"]
    assert body["example_links"] == {file_id: f"/library/{slug}/f/{file_id}"}

    impact = client.get(url, params={"include_impact": True}, headers=headers).json()["impact"]
    assert impact["in_scope"] == {"documents": 2, "estimated_cost_usd": None, "cost_basis": "no_history"}
    assert impact["already_read"]["documents"] == 0

    saved = client.post(f"{url}/save", headers=headers)
    assert saved.status_code == 200, saved.text
    model = client.get(f"/api/admin/semantic-models/{saved.json()['model']['slug']}", headers=headers).json()
    assert "billing application is owned by" not in model["document"] + saved.json()["report"]
    assert "builder_" not in model["document"] + saved.json()["report"]

    types = client.get(url, headers=headers).json()["node_types"]
    types["service"]["builder_accepted"] = True
    accepted = client.put(url, json={"node_types": types}, headers=headers).json()
    assert accepted["saved_model_slug"] == saved.json()["model"]["slug"]
    types["service"]["description"] = "A changed description."
    assert client.put(url, json={"node_types": types}, headers=headers).json()["saved_model_slug"] is None


class _ProposingExtractor:
    def __init__(self, *entities, relationships=()):
        self.result = {
            "entity_types": [{"name": name, "description": f"A {name}."} for name in entities],
            "relationship_types": [{"name": n, "from": a, "to": b} for n, a, b in relationships],
        }
        self.prompts = []

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, **_):
        self.prompts.append((prompt, system))
        return self.result


def _add_document(corpus_id, name, text):
    from src.repositories import corpus_chunks_repo, corpus_files_repo

    file_id = corpus_files_repo().add(
        corpus_id=corpus_id, filename=name, sha256=name, file_type="md", size_bytes=len(text), storage_path=f"/{name}"
    )
    corpus_files_repo().set_status(file_id, status="indexed", detail={})
    corpus_chunks_repo().add_many([{"corpus_id": corpus_id, "file_id": file_id, "ordinal": 0, "text": text}])


def test_a_relationship_suggestion_is_listed_only_while_both_ends_can_be_added():
    from app.api.ontology import _addable_suggestions

    link = {"id": "r", "kind": "relationship", "name": "owned_by", "spec": {"src": "service", "dst": "team"}}
    team = {"id": "t", "kind": "entity", "name": "team", "spec": {}}
    row = {"node_types": {"service": {}}, "auto": {"suggestions": [link, team]}}
    assert _addable_suggestions(row) == [link, team]
    row["auto"]["suggestions"] = [link]
    assert _addable_suggestions(row) == []
    row["node_types"]["team"] = {}
    assert _addable_suggestions(row) == [link]
    row["node_types"] = {}
    assert _addable_suggestions(row) == []


def test_auto_proposal_fills_a_draft_then_only_suggests(tmp_path, monkeypatch, pg_engine_at_head):
    import app.instance_config as ic
    import src.ontology_auto as ontology_auto
    from src.repositories import file_corpora_repo, ontology_drafts_repo, users_repo

    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine_at_head)
    headers = _auth(admin_token)
    corpus_id = _seed_documents(["The billing service is owned by the payments team."])
    shared = client.put(
        f"/api/sharing/collection/{corpus_id}",
        json={"group_ids": ["everyone"], "confirm_broad_share": True},
        headers=headers,
    )
    assert shared.status_code == 200, shared.text
    person = users_repo().list_all()[0]["id"]
    private = file_corpora_repo().create(name="mine", slug="mine", description=None, created_by=person)
    _add_document(private, "secret.md", "Private salary notes.")

    assert ontology_auto.run() == {"skipped": "off"}
    monkeypatch.setattr(ic, "_instance_config", {"features": {"ontology_auto_proposal": True}})
    first = _ProposingExtractor("service")
    monkeypatch.setattr(ontology_auto, "make_extractor", lambda **_: first)
    assert ontology_auto.run() == {"proposed": 1}
    assert "billing service" in first.prompts[0][0] and "salary" not in first.prompts[0][0]
    assert ontology_auto.run() == {"skipped": "cooldown"}

    draft = ontology_drafts_repo().list()[0]
    ontology_drafts_repo().update(draft["id"], node_types={"service": {"description": "Edited by hand."}})

    def tick(*entities, relationships=()):
        ontology_drafts_repo().edit_auto(
            draft["id"], lambda row: {**row["auto"], "ran_at": "2026-01-01T00:00:00+00:00"}
        )
        extractor = _ProposingExtractor(*entities, relationships=relationships)
        monkeypatch.setattr(ontology_auto, "make_extractor", lambda **_: extractor)
        return ontology_auto.run()

    assert tick("team") == {"skipped": "no_new_documents"}
    _add_document(corpus_id, "contract.md", "The contract with the vendor.")
    links = [("owned_by", "service", "team"), ("sells_to", "vendor", "team")]
    assert tick("service", "team", "vendor", relationships=links) == {"suggested": 4}

    body = client.get(f"/api/admin/ontology/drafts/{draft['id']}", headers=headers).json()
    ids = {item["name"]: item["id"] for item in body["suggestions"]}
    base = f"/api/admin/ontology/drafts/{draft['id']}/suggestions"
    early = client.post(f"{base}/{ids['owned_by']}/accept", headers=headers)
    assert early.status_code == 409 and "team" in early.json()["detail"]["message"]
    renamed = client.put(
        f"/api/admin/ontology/drafts/{draft['id']}",
        json={"node_types": {"app": {"description": "Edited by hand."}}, "node_type_renames": {"app": "service"}},
        headers=headers,
    ).json()
    assert {s["spec"].get("src") for s in renamed["suggestions"] if s["name"] == "owned_by"} == {"app"}
    assert client.post(f"{base}/{ids['team']}/accept", headers=headers).status_code == 200
    assert client.post(f"{base}/{ids['owned_by']}/accept", headers=headers).status_code == 200
    after = client.post(f"{base}/{ids['vendor']}/dismiss", headers=headers).json()
    assert after["node_types"]["app"] == {"description": "Edited by hand."}
    assert set(after["node_types"]) == {"app", "team"} and set(after["edge_types"]) == {"owned_by"}
    assert after["node_types"]["team"]["builder_accepted"] is True
    assert after["suggestions"] == []
    restored = client.post(f"{base}/{ids['vendor']}/restore", headers=headers)
    assert {item["name"] for item in restored.json()["suggestions"]} == {"vendor", "sells_to"}
    assert client.post(f"{base}/{ids['vendor']}/restore", headers=headers).status_code == 409
    assert client.post(f"{base}/{ids['vendor']}/dismiss", headers=headers).json()["suggestions"] == []
    ontology_drafts_repo().edit_auto(
        draft["id"],
        lambda row: {
            **row["auto"],
            "dismissed_items": [
                {"id": "x1", "kind": "relationship", "name": "uses", "spec": {"src": "team", "dst": "app"}}
            ],
        },
    )
    ontology_drafts_repo().rename_suggested_ends(draft["id"], {"crew": "team"})
    renamed_item = ontology_drafts_repo().get(draft["id"])["auto"]["dismissed_items"][0]
    assert renamed_item["spec"]["src"] == "crew"
    ontology_drafts_repo().edit_auto(draft["id"], lambda row: {**row["auto"], "dismissed_items": []})

    _add_document(corpus_id, "invoice.md", "An invoice.")
    assert tick("vendor", relationships=[("sells_to", "vendor", "team")]) == {"suggested": 0}
    with ontology_drafts_repo().exclusive_run() as held:
        assert held and ontology_auto.run() == {"skipped": "already_running"}

    from datetime import datetime, timezone

    from src.repositories import llm_calls_repo
    from tests.db_pg.test_llm_calls_cost_since_pg import _row

    now = datetime.now(timezone.utc)
    llm_calls_repo().insert_batch([_row(workload="semantic_layer", purpose="ontology_draft", created_at=now, cost=60)])
    _add_document(corpus_id, "memo.md", "A memo.")
    assert tick("memo") == {"skipped": "spend_cap"}
    blocked = client.post(
        f"/api/admin/ontology/drafts/{draft['id']}/propose",
        json={"collection_id": corpus_id, "replace": True},
        headers=headers,
    )
    assert blocked.status_code == 429 and blocked.json()["detail"]["error"] == "spend_cap_reached"
