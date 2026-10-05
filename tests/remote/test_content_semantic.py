from __future__ import annotations

from dataclasses import dataclass

import pytest

from tests.remote import _corpus_agnes_data as data
from tests.remote._client import brief, error_code, json_or_none
from tests.remote._seed import SeedError

pytestmark = pytest.mark.remote

MODELS = data.agnes_entries("semantic_model")
MODEL_IDS = [e["slug"] for e in MODELS]
SIZE = data.METRIC_SIZE
UPLOAD_MODEL = "northwind_support"
DENIED = (403, 404)


@dataclass
class Created:
    entry: dict
    slug: str
    text: str
    status: int
    brief: str
    table_ids: dict[str, str]


@pytest.fixture(scope="module")
def sample_s(admin, seeder, remote_config, personas, tmp_path_factory):
    loaded = data.load_sample(admin, seeder, remote_config, tmp_path_factory.mktemp("content_semantic_sample"), SIZE)
    data.repair_views(admin, remote_config, loaded)
    return loaded


def _render(entry, prefix, loaded):
    tables = data.semantic_tables(entry)
    table_ids = {t: loaded.table_ids()[t] for t in tables}
    corpus_ids = {t: loaded.corpus_ids()[t] for t in tables}
    return table_ids, data.render_semantic_document(entry, prefix=prefix, table_ids=table_ids, corpus_ids=corpus_ids)


@pytest.fixture(scope="module")
def manual_models(admin, seeder, remote_config, sample_s) -> dict[str, Created]:
    prefix = data.name_prefix(remote_config)
    created: dict[str, Created] = {}
    for entry in MODELS:
        slug = data.semantic_slug(entry, prefix)
        missing = data.missing_tables(sample_s, data.semantic_tables(entry))
        if missing:
            created[entry["slug"]] = Created(entry, slug, "", 0, f"sample {SIZE} tables not loaded: {missing}", {})
            continue
        table_ids, text = _render(entry, prefix, sample_s)
        seeder.register_cleanup(
            f"semantic model {slug}", data.delete_action(admin, f"/api/admin/semantic-models/{slug}")
        )
        response = admin.post(
            "/api/admin/semantic-models", json={"document": text, "description": "RC corpus model, safe to delete"}
        )
        created[entry["slug"]] = Created(entry, slug, text, response.status_code, brief(response), table_ids)
    return created


def _created(manual_models, slug) -> Created:
    item = manual_models[slug]
    assert item.status == 201, f"{slug}: create semantic model; {item.brief}"
    return item


def _metric_row(admin, metric_id):
    response = admin.get(f"/api/metrics/{metric_id}")
    return response, json_or_none(response) or {}


def _glossary_id(slug, term, source="manual", source_ref=None):
    from src.semantic.projection import _slugify

    return data.projected_id(source, source_ref, slug, _slugify(term))


@pytest.mark.parametrize("slug", MODEL_IDS)
def test_model_reads_back(slug, manual_models, admin):
    item = _created(manual_models, slug)
    response = admin.get(f"/api/admin/semantic-models/{item.slug}")
    assert response.status_code == 200, f"{slug}: read back; {brief(response)}"
    row = json_or_none(response) or {}
    assert row.get("source") == data.MANUAL_SOURCE, f"{slug}: a REST-created model must be source=manual"
    assert row.get("status") == "valid", f"{slug}: stored status {row.get('status')!r}"
    model = ((row.get("document_json") or {}).get("semantic_model") or [{}])[0]
    assert model.get("name") == item.slug, f"{slug}: stored model name differs"
    sources = [d.get("source") for d in model.get("datasets") or []]
    assert sources == [item.table_ids[d["table"]] for d in item.entry["datasets"]], f"{slug}: dataset bindings differ"
    listing = admin.get("/api/admin/semantic-models")
    body = json_or_none(listing)
    rows = body.get("models") if isinstance(body, dict) else body
    assert item.slug in {r.get("slug") for r in rows or [] if isinstance(r, dict)}, f"{slug}: model not listed"


@pytest.mark.parametrize("slug", MODEL_IDS)
def test_model_projects_metrics(slug, manual_models, admin, sample_s):
    item = _created(manual_models, slug)
    views = sample_s.table_ids()
    listed = {m.get("id") for m in (json_or_none(admin.get("/api/metrics")) or {}).get("metrics") or []}
    problems = []
    for metric in item.entry["metrics"]:
        metric_id = data.projected_id(data.MANUAL_SOURCE, None, item.slug, metric["name"])
        response, row = _metric_row(admin, metric_id)
        if response.status_code != 200:
            problems.append(f"{metric['name']}: {brief(response)}")
            continue
        if row.get("table_name") != views[metric["table"]]:
            problems.append(f"{metric['name']}: bound to {row.get('table_name')!r}")
        if metric_id not in listed:
            problems.append(f"{metric['name']}: not in GET /api/metrics")
    assert not problems, f"{slug}: projected metrics wrong: {problems}"


@pytest.mark.parametrize("slug", MODEL_IDS)
def test_projected_metric_values_match_manifest(slug, manual_models, admin):
    item = _created(manual_models, slug)
    wrong = []
    for metric in item.entry["metrics"]:
        response, row = _metric_row(admin, data.projected_id(data.MANUAL_SOURCE, None, item.slug, metric["name"]))
        assert response.status_code == 200, f"{slug}/{metric['name']}: projected metric missing; {brief(response)}"
        answer = data.query(admin, row.get("sql") or "")
        expected = metric["expect"][SIZE]
        if answer.status_code != 200:
            wrong.append((metric["name"], brief(answer)))
        elif not data.same_value(data.first_value(answer), expected):
            wrong.append((metric["name"], data.first_value(answer), expected))
    assert not wrong, f"{slug}: projected metric SQL does not answer the manifest values: {wrong}"


@pytest.mark.parametrize("slug", MODEL_IDS)
def test_model_projects_glossary(slug, manual_models, admin):
    item = _created(manual_models, slug)
    missing = []
    for term in item.entry["glossary_terms"]:
        response = admin.get(f"/api/glossary/{_glossary_id(item.slug, term)}")
        if response.status_code != 200 or (json_or_none(response) or {}).get("term") != term:
            missing.append(term)
    assert not missing, f"{slug}: {len(missing)} glossary term(s) not projected: {missing}"
    for planted in item.entry["planted"]:
        found = admin.get("/api/glossary/search", params={"q": planted["token"], "limit": 100})
        assert found.status_code == 200, f"{slug}: glossary search; {brief(found)}"
        terms = [
            t
            for t in (json_or_none(found) or {}).get("terms") or []
            if t.get("id") == _glossary_id(item.slug, planted["term"])
        ]
        assert terms, f"{slug}: glossary search for {planted['token']} does not return {planted['term']!r}"
        assert planted["token"] in (terms[0].get("definition") or ""), f"{slug}: definition lost {planted['token']}"


@pytest.mark.parametrize("slug", MODEL_IDS)
def test_model_projects_columns(slug, manual_models, admin):
    item = _created(manual_models, slug)
    missing = {}
    for table_id, fields in data.semantic_fields(item.text).items():
        response = admin.get(f"/api/admin/metadata/{table_id}")
        assert response.status_code == 200, f"{slug}: column metadata; {brief(response)}"
        present = {c.get("column_name") for c in (json_or_none(response) or {}).get("columns") or []}
        if fields - present:
            missing[table_id] = sorted(fields - present)
    assert not missing, f"{slug}: projected columns missing: {missing}"


@pytest.mark.parametrize("slug", MODEL_IDS)
def test_model_links_to_package_and_gates_readers(slug, manual_models, admin, seeder, remote_config, persona_clients):
    item = _created(manual_models, slug)
    package_id = data.granted_package(admin, seeder, remote_config, sorted(item.table_ids.values()))
    linked = admin.post(f"/api/admin/semantic-models/{item.slug}/packages", json={"package_id": package_id})
    try:
        assert linked.status_code == 200, f"{slug}: link package; {brief(linked)}"
        assert package_id in (json_or_none(linked) or {}).get("package_ids", []), f"{slug}: link not recorded"
        granted = persona_clients["analyst_a"].get(f"/api/semantic-models/{item.slug}.yaml")
        assert granted.status_code == 200, f"{slug}: analyst_a export through the granted package; {brief(granted)}"
        assert item.slug in granted.text, f"{slug}: exported document does not name the model"
        denied = persona_clients["analyst_b"].get(f"/api/semantic-models/{item.slug}.yaml")
        assert denied.status_code in DENIED, f"{slug}: analyst_b export must be refused; {brief(denied)}"
    finally:
        unlinked = admin.delete(f"/api/admin/semantic-models/{item.slug}/packages/{package_id}")
    assert unlinked.status_code == 200, f"{slug}: unlink; {brief(unlinked)}"
    assert package_id not in (json_or_none(unlinked) or {}).get("package_ids", []), f"{slug}: unlink not recorded"


@pytest.fixture(scope="module")
def upload_source(admin, seeder, remote_config, sample_s):
    entry = data.first_loaded_model(MODELS, sample_s, UPLOAD_MODEL)
    assert entry, f"no semantic model has all its sample {SIZE} tables loaded"
    prefix = f"{data.name_prefix(remote_config)}_up"
    _, text = _render(entry, prefix, sample_s)
    slug = data.semantic_slug(entry, prefix)
    created = admin.post(
        "/api/admin/semantic-sources",
        json={
            "kind": "upload",
            "name": f"{remote_config.prefix}upload",
            "adapter": "native",
            "config": {"documents": [text]},
            "enabled": True,
        },
    )
    assert created.status_code == 201, f"create upload semantic source; {brief(created)}"
    source_id = (json_or_none(created) or {})["id"]

    def cleanup() -> None:
        detached = admin.post(f"/api/admin/semantic-models/{slug}/detach", json={"confirm_detach": True})
        if detached.status_code in (200, 409):
            steps = [admin.delete(f"/api/admin/semantic-models/{slug}")]
        else:
            steps = [
                admin.put(f"/api/admin/semantic-sources/{source_id}", json={"config": {"documents": []}}),
                admin.post(
                    f"/api/admin/semantic-sources/{source_id}/sync", timeout=remote_config.semantic_sync_timeout_s
                ),
            ]
        model = admin.get(f"/api/admin/semantic-models/{slug}")
        response = admin.delete(f"/api/admin/semantic-sources/{source_id}")
        errors = [] if model.status_code == 404 else [f"model {slug} still present after {[brief(r) for r in steps]}"]
        if response.status_code not in (204, 404):
            errors.append(brief(response))
        if errors:
            raise SeedError("; ".join(errors))

    seeder.register_cleanup(f"semantic source {source_id}", cleanup)
    synced = admin.post(f"/api/admin/semantic-sources/{source_id}/sync", timeout=remote_config.semantic_sync_timeout_s)
    return {"entry": entry, "slug": slug, "text": text, "source_id": source_id, "sync": synced}


def test_upload_source_sync_imports_model(upload_source, admin):
    sync = upload_source["sync"]
    assert sync.status_code == 200, f"sync upload source; {brief(sync)}"
    report = json_or_none(sync) or {}
    assert report.get("models_written") == 1, f"sync must write one model, report says {report.get('models_written')}"
    assert not report.get("invalid"), "sync reported the rendered document invalid"
    row = json_or_none(admin.get(f"/api/admin/semantic-models/{upload_source['slug']}")) or {}
    assert row.get("source") not in (None, data.MANUAL_SOURCE), "a synced model must be owned by its source"
    entry = upload_source["entry"]
    missing = []
    for metric in entry["metrics"]:
        metric_id = data.projected_id(row["source"], row.get("source_ref"), upload_source["slug"], metric["name"])
        if admin.get(f"/api/metrics/{metric_id}").status_code != 200:
            missing.append(metric["name"])
    assert not missing, f"synced model did not project metrics {missing}"
    term = entry["planted"][0]["term"]
    glossary = admin.get(
        f"/api/glossary/{_glossary_id(upload_source['slug'], term, row['source'], row.get('source_ref'))}"
    )
    assert glossary.status_code == 200, f"synced model did not project glossary term {term!r}; {brief(glossary)}"


def test_source_owned_model_refuses_edits(upload_source, admin):
    assert upload_source["sync"].status_code == 200, "upload source did not sync"
    slug = upload_source["slug"]
    attempts = {
        "PUT": admin.put(f"/api/admin/semantic-models/{slug}", json={"description": "manual edit"}),
        "DELETE": admin.delete(f"/api/admin/semantic-models/{slug}"),
        "POST": admin.post("/api/admin/semantic-models", json={"document": upload_source["text"]}),
    }
    wrong = {m: brief(r) for m, r in attempts.items() if r.status_code != 409 or error_code(r) != "source_owned"}
    assert not wrong, f"a source-owned model must refuse manual writes with 409 source_owned: {wrong}"
    still = admin.get(f"/api/admin/semantic-models/{slug}")
    assert still.status_code == 200, f"source-owned model must survive the refused delete; {brief(still)}"


def test_delete_models_prunes_projection(manual_models, admin):
    ready = [item for item in manual_models.values() if item.status == 201]
    assert ready, "no semantic model was created"
    leftovers = []
    for item in ready:
        response = admin.delete(f"/api/admin/semantic-models/{item.slug}")
        assert response.status_code == 204, f"{item.entry['slug']}: delete; {brief(response)}"
        assert admin.get(f"/api/admin/semantic-models/{item.slug}").status_code == 404, "deleted model still readable"
        for metric in item.entry["metrics"]:
            metric_id = data.projected_id(data.MANUAL_SOURCE, None, item.slug, metric["name"])
            if admin.get(f"/api/metrics/{metric_id}").status_code != 404:
                leftovers.append(metric_id)
        for term in item.entry["glossary_terms"]:
            if admin.get(f"/api/glossary/{_glossary_id(item.slug, term)}").status_code != 404:
                leftovers.append(term)
    assert not leftovers, f"deleting models left {len(leftovers)} projected row(s) behind: {leftovers[:5]}"
