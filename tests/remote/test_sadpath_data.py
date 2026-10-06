from __future__ import annotations

import copy
import time

import pytest
import yaml

from src.sql_ident import quote_ident
from tests.remote import _content_collections as cc
from tests.remote import _corpus_agnes_data as data
from tests.remote import _sadpath as sadpath
from tests.remote._client import brief, error_code, json_or_none
from tests.remote._config import get_config
from tests.remote._corpus import sha256
from tests.remote._seed import GROUP_A, SeedError

pytestmark = pytest.mark.remote

SIZE = data.METRIC_SIZE
UPLOAD_MODEL = "northwind_support"
MANUAL = data.MANUAL_SOURCE
SOURCE_OWNED = "source_owned"
POSTGRES_ONLY = 501
METRIC_CATEGORY = "revenue"
TAB_013_CSV = "region,amount\nnorth,10\nsouth,20\neast,30\n"
TAB_013_CHANGED_CSV = TAB_013_CSV + "west,40\n"
TAB_013_REINGEST = "reingest"
TAB_013_REUPLOAD = "reupload"
TAB_013_ROUTES = (TAB_013_REINGEST, TAB_013_REUPLOAD)
PENDING = "pending"
SEM_018_CASES = (
    ("R1", False, "empty"),
    ("R2", False, "invalid"),
    ("R3", True, "empty"),
    ("R4", True, "invalid"),
)


def _entry() -> dict:
    return next(e for e in data.agnes_entries("semantic_model") if e["slug"] == UPLOAD_MODEL)


@pytest.fixture(scope="module")
def sample_s(admin, seeder, remote_config, personas, tmp_path_factory):
    loaded = data.load_sample(admin, seeder, remote_config, tmp_path_factory.mktemp("sadpath_data_sample"), SIZE)
    missing = sorted(k for k, t in loaded.tables.items() if t.status != "indexed" or not t.bucket)
    assert not missing, f"setup: sample {SIZE} tables not loaded: {missing}"
    data.repair_views(admin, remote_config, loaded)
    return loaded


def _document(loaded, name: str, prefix: str) -> str:
    entry = _entry()
    tables = data.semantic_tables(entry)
    document = data.render_semantic(
        entry,
        prefix=prefix,
        table_ids={t: loaded.table_ids()[t] for t in tables},
        corpus_ids={t: loaded.corpus_ids()[t] for t in tables},
    )
    document["semantic_model"][0]["name"] = name
    return yaml.safe_dump(document, sort_keys=False, allow_unicode=True)


def _invalid_document(valid: str) -> str:
    document = yaml.safe_load(valid)
    broken = copy.deepcopy(document)
    broken["semantic_model"][0]["datasets"] = "schema-invalid on purpose"
    return yaml.safe_dump(broken, sort_keys=False, allow_unicode=True)


def _glossary_id(slug: str, term: str, source: str, source_ref: str | None) -> str:
    from src.semantic.projection import _slugify

    return data.projected_id(source, source_ref, slug, _slugify(term))


def _projection_ids(slug: str, source: str, source_ref: str | None) -> list[str]:
    entry = _entry()
    metrics = [f"/api/metrics/{data.projected_id(source, source_ref, slug, m['name'])}" for m in entry["metrics"]]
    terms = [f"/api/glossary/{_glossary_id(slug, t, source, source_ref)}" for t in entry["glossary_terms"]]
    return metrics + terms


def _present(admin, paths: list[str]) -> list[str]:
    return [p for p in paths if admin.get(p).status_code == 200]


def _model_rows(admin, slug: str) -> list[dict]:
    response = admin.get("/api/admin/semantic-models")
    assert response.status_code == 200, f"list semantic models; {brief(response)}"
    body = json_or_none(response)
    rows = body.get("models") if isinstance(body, dict) else body
    return [r for r in rows or [] if isinstance(r, dict) and r.get("slug") == slug]


def _source_rows(admin, slug: str) -> list[dict]:
    return [r for r in _model_rows(admin, slug) if r.get("source") != MANUAL]


def _sync(admin, source_id: str):
    return admin.post(f"/api/admin/semantic-sources/{source_id}/sync", timeout=get_config().semantic_sync_timeout_s)


def _remove_model(admin, model_id: str) -> None:
    if admin.get(f"/api/admin/semantic-models/{model_id}").status_code != 200:
        return
    detached = admin.post(f"/api/admin/semantic-models/{model_id}/detach", json={"confirm_detach": True})
    if detached.status_code == POSTGRES_ONLY:
        raise SeedError(f"source-owned model {model_id} cannot be detached on this backend; {brief(detached)}")
    deleted = admin.delete(f"/api/admin/semantic-models/{model_id}")
    if deleted.status_code not in (204, 404):
        raise SeedError(f"delete semantic model {model_id}: {brief(deleted)}")


def _upload_source(admin, seeder, cfg, suffix: str, documents: list[str], slugs: list[str]) -> str:
    created = admin.post(
        "/api/admin/semantic-sources",
        json={
            "kind": "upload",
            "name": f"{cfg.prefix}{suffix}",
            "adapter": "native",
            "config": {"documents": documents},
            "enabled": True,
        },
    )
    assert created.status_code == 201, f"setup: create upload semantic source {suffix}; {brief(created)}"
    source_id = (json_or_none(created) or {})["id"]

    def cleanup() -> None:
        if admin.get(f"/api/admin/semantic-sources/{source_id}").status_code == 200:
            admin.put(
                f"/api/admin/semantic-sources/{source_id}",
                json={"config": {"documents": documents}, "enabled": True},
            )
            _sync(admin, source_id)
        for slug in slugs:
            for row in _source_rows(admin, slug):
                _remove_model(admin, row["id"])
        response = admin.delete(f"/api/admin/semantic-sources/{source_id}")
        if response.status_code not in (204, 404):
            raise SeedError(brief(response))

    seeder.register_cleanup(f"semantic source {suffix} ({source_id})", cleanup)
    return source_id


def _manual_model(admin, seeder, document: str, slug: str) -> None:
    seeder.register_cleanup(
        f"semantic model {slug}", data.delete_action(admin, f"/api/admin/semantic-models/{MANUAL}/_/{slug}")
    )
    response = admin.post(
        "/api/admin/semantic-models", json={"document": document, "description": "RC sad-path model, safe to delete"}
    )
    assert response.status_code == 201, f"setup: create manual semantic model {slug}; {brief(response)}"


def _package(admin, seeder, cfg, suffix: str) -> str:
    response = admin.post(
        "/api/admin/data-packages",
        json={
            "name": f"{cfg.prefix}{suffix}",
            "slug": f"{cfg.slug_prefix}{suffix}",
            "description": "RC sad-path package, safe to delete",
            "status": "prod",
        },
    )
    assert response.status_code == 201, f"setup: create data package {suffix}; {brief(response)}"
    package_id = (json_or_none(response) or {})["id"]
    seeder.register_cleanup(
        f"data package {suffix} ({package_id})", data.delete_action(admin, f"/api/admin/data-packages/{package_id}")
    )
    return package_id


def _package_table_ids(admin, package_id: str) -> set[str]:
    response = admin.get(f"/api/admin/data-packages/{package_id}")
    assert response.status_code == 200, f"read data package; {brief(response)}"
    return {str(t.get("id")) for t in (json_or_none(response) or {}).get("tables") or []}


def _wait_registered(admin, table_id: str) -> bool:
    deadline = time.monotonic() + get_config().ingest_timeout_s
    while True:
        if table_id in cc.registry_ids(admin):
            return True
        if time.monotonic() > deadline:
            return False
        time.sleep(cc.client_interval())


@pytest.mark.sadpath
@pytest.mark.parametrize("route", TAB_013_ROUTES)
def test_sp_tab_013_reingest_keeps_package_membership(route, admin, seeder, remote_config, personas):
    collection_id = cc.create_collection(admin, seeder, remote_config, f"sp-tab-013-{route}", cleanup=admin)
    sadpath.track_tables(admin, seeder, collection_id)
    path = f"sp-tab-013/{route}.csv"
    payload = TAB_013_CSV.encode()
    response = cc.upload(admin, collection_id, [(f"{route}.csv", payload)], paths=[path])
    assert response.status_code == 201, f"setup: upload the csv; {brief(response)}"
    file_id = cc.upload_rows(response)[0]["file_id"]
    row = cc.wait_settled(admin, collection_id, [file_id]).get(file_id)
    assert row and row["processing_status"] == "indexed", f"setup: csv must be indexed; {cc.status_line(row)}"
    table_id = cc.detail(row).get(cc.DERIVED_TABLE_KEY)
    assert table_id, "setup: the csv must produce a derived table"
    package_id = _package(admin, seeder, remote_config, f"sp-tab-013-{route}")
    cc.grant(admin, seeder, seeder.group_id(GROUP_A), "data_package", package_id)
    added = admin.post(f"/api/admin/data-packages/{package_id}/tables", json={"table_id": table_id})
    assert added.status_code in (200, 201), f"setup: add the table to the package; {brief(added)}"
    assert table_id in _package_table_ids(admin, package_id), "setup: the package must list the table"
    if route == TAB_013_REINGEST:
        expected = payload
        again = admin.post(f"/api/collections/{collection_id}/files/{file_id}/reingest")
        assert again.status_code == 202, f"SP-TAB-013: reingest must be accepted; {brief(again)}"
    else:
        expected = TAB_013_CHANGED_CSV.encode()
        again = cc.upload(admin, collection_id, [(f"{route}.csv", expected)], paths=[path])
        assert again.status_code == 201, f"SP-TAB-013: re-upload at the same path; {brief(again)}"
        replaced = cc.upload_rows(again)[0]
        assert replaced["file_id"] == file_id, (
            f"SP-TAB-013: changed content at the same path must update the row in place; got {replaced['file_id']}"
        )
        assert replaced.get("sha256") == sha256(expected) != row.get("sha256"), (
            f"SP-TAB-013: the re-upload must store the changed bytes; sha256 {replaced.get('sha256')}"
        )
        assert replaced.get("processing_status") == PENDING, (
            "SP-TAB-013: changed content must take the purge-and-reprocess branch, so the row must be "
            f"{PENDING!r} in the upload answer; {cc.status_line(replaced)}"
        )
    settled = cc.wait_file(admin, collection_id, file_id, lambda r: r["processing_status"] == "indexed")
    assert settled and settled["processing_status"] == "indexed", (
        f"SP-TAB-013: the file must end indexed after {route}; {cc.status_line(settled)}"
    )
    assert cc.detail(settled).get(cc.DERIVED_TABLE_KEY) == table_id, (
        f"SP-TAB-013: {route} must keep the derived table id {table_id}"
    )
    assert _wait_registered(admin, table_id), f"SP-TAB-013: the table must be registered again after {route}"
    rows = str(expected.count(b"\n") - 1)
    counted = cc.wait_query(admin, f"SELECT COUNT(*) FROM {quote_ident(table_id)}")
    assert cc.scalar(counted) == rows, (
        f"SP-TAB-013: after {route} the table must hold the {rows} rows of the last uploaded bytes; {brief(counted)}"
    )
    assert table_id in _package_table_ids(admin, package_id), (
        f"SP-TAB-013: {route} of a collection table must keep it in its data package (and so keep the package "
        "grant reaching it); the table dropped out of the package"
    )


@pytest.mark.sadpath
@pytest.mark.parametrize(("case", "safe_prune", "change"), SEM_018_CASES, ids=[c[0] for c in SEM_018_CASES])
def test_sp_sem_018_source_sync_leaves_no_orphan_projection(
    case, safe_prune, change, admin, seeder, remote_config, sample_s
):
    prefix = data.name_prefix(remote_config)
    slug = f"{prefix}_sp_sem_018_{case.lower()}"
    valid = _document(sample_s, slug, prefix)
    source_id = _upload_source(admin, seeder, remote_config, f"sp-sem-018-{case.lower()}", [valid], [slug])
    first = _sync(admin, source_id)
    assert first.status_code == 200, f"setup: first sync; {brief(first)}"
    rows = _source_rows(admin, slug)
    assert len(rows) == 1, f"setup: the first sync must store one model {slug}, got {len(rows)}"
    projection = _projection_ids(slug, rows[0]["source"], rows[0].get("source_ref"))
    assert _present(admin, projection) == projection, "setup: the synced model must project metrics and glossary"
    documents = [] if change == "empty" else [_invalid_document(valid)]
    updated = admin.put(
        f"/api/admin/semantic-sources/{source_id}",
        json={"config": {"documents": documents, "safe_prune": safe_prune}},
    )
    assert updated.status_code == 200, f"SP-SEM-018 {case}: update the source; {brief(updated)}"
    second = _sync(admin, source_id)
    assert second.status_code == 200, f"SP-SEM-018 {case}: second sync must answer; {brief(second)}"
    model_kept = any(r.get("status") == "valid" for r in _source_rows(admin, slug))
    left = _present(admin, projection)
    if safe_prune:
        assert model_kept, f"SP-SEM-018 {case}: safe_prune must retain the model when no valid document arrives"
        assert left == projection, f"SP-SEM-018 {case}: a retained model must keep its projection; missing rows"
        return
    assert model_kept or not left, (
        f"SP-SEM-018 {case}: the sync deleted model {slug} but left {len(left)} projected metric/glossary row(s) "
        f"orphaned, e.g. {left[:3]}; deleting a model must prune its projection"
    )


@pytest.mark.sadpath
def test_sp_sem_019_deleting_a_source_does_not_strand_its_models(admin, seeder, remote_config, sample_s):
    prefix = data.name_prefix(remote_config)
    slug = f"{prefix}_sp_sem_019"
    source_id = _upload_source(admin, seeder, remote_config, "sp-sem-019", [_document(sample_s, slug, prefix)], [slug])
    synced = _sync(admin, source_id)
    assert synced.status_code == 200, f"setup: sync; {brief(synced)}"
    rows = _source_rows(admin, slug)
    assert len(rows) == 1, f"setup: the sync must store one source-owned model {slug}, got {len(rows)}"
    model_id = rows[0]["id"]
    deleted = admin.delete(f"/api/admin/semantic-sources/{source_id}")
    assert deleted.status_code == 204, f"SP-SEM-019: delete the source; {brief(deleted)}"
    resync = _sync(admin, source_id)
    assert resync.status_code == 404, f"SP-SEM-019: syncing a deleted source must answer 404; {brief(resync)}"
    if admin.get(f"/api/admin/semantic-models/{model_id}").status_code == 404:
        return
    edited = admin.put(f"/api/admin/semantic-models/{model_id}", json={"description": "orphan probe"})
    removed = admin.delete(f"/api/admin/semantic-models/{model_id}")
    stuck = {
        m: brief(r)
        for m, r in (("PUT", edited), ("DELETE", removed))
        if r.status_code == 409 and error_code(r) == SOURCE_OWNED
    }
    assert not stuck, (
        f"SP-SEM-019: after its source is deleted, model {slug} must be removed with it or become editable; "
        f"it still refuses writes as source_owned: {stuck}"
    )
    assert removed.status_code == 204, f"SP-SEM-019: the orphaned model must be deletable; {brief(removed)}"


@pytest.mark.sadpath
def test_sp_sem_020_source_sync_does_not_shadow_a_manual_model(admin, seeder, remote_config, sample_s):
    prefix = data.name_prefix(remote_config)
    slug = f"{prefix}_sp_sem_020"
    document = _document(sample_s, slug, prefix)
    _manual_model(admin, seeder, document, slug)
    source_id = _upload_source(admin, seeder, remote_config, "sp-sem-020", [document], [slug])
    synced = _sync(admin, source_id)
    assert synced.status_code in (200, 409), f"SP-SEM-020: the sync must answer cleanly; {brief(synced)}"
    rows = _model_rows(admin, slug)
    assert len(rows) == 1, (
        f"SP-SEM-020: a source sync must not write a second model with the manual model's slug {slug}; "
        f"{len(rows)} rows share it ({sorted(r.get('source') for r in rows)})"
    )
    fetched = admin.get(f"/api/admin/semantic-models/{slug}")
    assert fetched.status_code == 200, f"SP-SEM-020: read the manual model by slug; {brief(fetched)}"
    assert (json_or_none(fetched) or {}).get("source") == MANUAL, "SP-SEM-020: the slug must resolve to the manual row"
    edited = admin.put(f"/api/admin/semantic-models/{slug}", json={"description": "manual edit after sync"})
    assert edited.status_code == 200, f"SP-SEM-020: the manual model must stay editable by slug; {brief(edited)}"


@pytest.mark.sadpath
def test_sp_sem_004_deleting_a_model_keeps_a_slash_named_siblings_projection(admin, seeder, remote_config, sample_s):
    prefix = data.name_prefix(remote_config)
    parent = f"{prefix}_sp_sem_004_del"
    child = f"{parent}/eu"
    _manual_model(admin, seeder, _document(sample_s, parent, prefix), parent)
    _manual_model(admin, seeder, _document(sample_s, child, prefix), child)
    child_projection = _projection_ids(child, MANUAL, None)
    assert _present(admin, child_projection) == child_projection, f"setup: {child} must project metrics and glossary"
    deleted = admin.delete(f"/api/admin/semantic-models/{MANUAL}/_/{parent}")
    assert deleted.status_code == 204, f"SP-SEM-004: delete {parent}; {brief(deleted)}"
    gone = sorted(set(child_projection) - set(_present(admin, child_projection)))
    assert not gone, (
        f"SP-SEM-004: deleting model {parent} pruned {len(gone)} projected row(s) of model {child}, e.g. {gone[:3]}; "
        "a delete must only prune its own model"
    )
    still = admin.get(f"/api/admin/semantic-models/{MANUAL}/_/{child}")
    assert still.status_code == 200, f"SP-SEM-004: model {child} must survive; {brief(still)}"


@pytest.mark.sadpath
def test_sp_sem_004_slash_named_model_can_be_linked_to_a_package(admin, seeder, remote_config, sample_s):
    prefix = data.name_prefix(remote_config)
    child = f"{prefix}_sp_sem_004_link/eu"
    _manual_model(admin, seeder, _document(sample_s, child, prefix), child)
    package_id = _package(admin, seeder, remote_config, "sp-sem-004-link")
    linked = admin.post(f"/api/admin/semantic-models/{child}/packages", json={"package_id": package_id})
    assert linked.status_code == 200, (
        f"SP-SEM-004: a model whose name contains '/' must be linkable to a package like any other; {brief(linked)}"
    )
    assert package_id in (json_or_none(linked) or {}).get("package_ids", []), "SP-SEM-004: the link must be recorded"
    unlinked = admin.delete(f"/api/admin/semantic-models/{child}/packages/{package_id}")
    assert unlinked.status_code == 200, f"SP-SEM-004: unlink; {brief(unlinked)}"


@pytest.fixture
def memory_scope(admin, seeder, remote_config):
    tag = remote_config.slug_prefix
    created: list[str] = []

    def revoke() -> None:
        if not created:
            return
        response = admin.post(
            "/api/memory/admin/batch", json={"item_ids": created, "action": "revoke", "reason": "RC sad-path cleanup"}
        )
        if response.status_code != 200:
            raise SeedError(brief(response))

    def domain(suffix: str) -> str:
        slug = data.memory_domain_slug(tag, suffix)
        response = admin.post(
            "/api/admin/memory-domains",
            json={"slug": slug, "name": f"{tag} {suffix}", "description": "RC sad-path domain, safe to delete"},
        )
        assert response.status_code == 201, f"setup: create memory domain {slug}; {brief(response)}"
        domain_id = (json_or_none(response) or {})["id"]
        seeder.register_cleanup(
            f"memory domain {slug}", data.delete_action(admin, f"/api/admin/memory-domains/{domain_id}")
        )
        return slug

    def post(client, content: str, category: str, domain_slug: str | None = None):
        body = {"title": f"{tag} sad-path fact", "content": content, "category": category}
        if domain_slug:
            body["domain"] = domain_slug
        response = client.post("/api/memory", json=body)
        payload = json_or_none(response) or {}
        if response.status_code == 201 and payload.get("id") and not payload.get("duplicate"):
            if not created:
                seeder.register_cleanup("sad-path memory items (revoke)", revoke)
            created.append(payload["id"])
        return response, payload

    return {"tag": tag, "prefix": data.name_prefix(remote_config), "domain": domain, "post": post}


def _fact(scope: dict, case: str) -> str:
    return (
        f"In the {scope['tag']} {case} warehouse, pallets above 900 kilograms must be moved with the heavy forklift "
        "and logged in the Kestrel safety register."
    )


@pytest.mark.sadpath
@pytest.mark.llm
def test_sp_mem_005_dedup_is_scoped_to_category_and_domain(memory_scope, persona_clients, admin):
    analyst = persona_clients["analyst_a"]
    first_domain = memory_scope["domain"]("sp-mem-005-d1")
    second_domain = memory_scope["domain"]("sp-mem-005-d2")
    category = f"{memory_scope['prefix']}_sp_mem_005"
    other_category = f"{memory_scope['prefix']}_sp_mem_005_other"
    content = _fact(memory_scope, "sp-mem-005")
    response, original = memory_scope["post"](analyst, content, category, first_domain)
    assert response.status_code == 201 and not original.get("duplicate"), f"setup: first fact; {brief(response)}"
    response, in_other_category = memory_scope["post"](analyst, content, other_category, first_domain)
    assert response.status_code == 201 and not in_other_category.get("duplicate"), (
        f"SP-MEM-005: the same fact in another category must be stored; {brief(response)}"
    )
    response, in_other_domain = memory_scope["post"](analyst, content, category, second_domain)
    assert response.status_code == 201, f"SP-MEM-005: post into the second domain; {brief(response)}"
    listed = data.memory_list(admin, category=category, domain=second_domain)
    assert any(item.get("content") == content for item in listed), (
        f"SP-MEM-005: posting the fact into domain {second_domain} must make it visible there; it was answered "
        f"duplicate={in_other_domain.get('duplicate')} of {in_other_domain.get('id')} and the domain lists none"
    )


@pytest.mark.sadpath
@pytest.mark.llm
def test_sp_mem_008_another_users_personal_item_does_not_swallow_a_new_fact(memory_scope, persona_clients):
    owner = persona_clients["analyst_a"]
    other = persona_clients["analyst_b"]
    category = f"{memory_scope['prefix']}_sp_mem_008"
    content = _fact(memory_scope, "sp-mem-008")
    response, first = memory_scope["post"](owner, content, category)
    assert response.status_code == 201 and not first.get("duplicate"), f"setup: analyst_a fact; {brief(response)}"
    flagged = owner.post(f"/api/memory/{first['id']}/personal", json={"is_personal": True})
    assert flagged.status_code == 200, f"setup: analyst_a flags the item personal; {brief(flagged)}"
    response, second = memory_scope["post"](other, content, category)
    assert response.status_code == 201, f"SP-MEM-008: analyst_b posts the same fact; {brief(response)}"
    assert not second.get("duplicate") and second.get("id") != first["id"], (
        "SP-MEM-008: analyst_b's fact must be stored as analyst_b's own item, not dropped as a duplicate of "
        "analyst_a's personal item"
    )
    mine = other.get("/api/memory/my-contributions")
    assert mine.status_code == 200, f"SP-MEM-008: analyst_b contributions; {brief(mine)}"
    contents = [i.get("content") for i in (json_or_none(mine) or {}).get("items") or []]
    assert content in contents, "SP-MEM-008: analyst_b's contributions must include the fact"


@pytest.mark.sadpath
def test_sp_met_007_metric_import_reports_an_invalid_entry(admin, seeder, remote_config):
    prefix = data.name_prefix(remote_config)
    names = [f"{prefix}_sp_met_007_a", f"{prefix}_sp_met_007_c"]
    ids = [f"{METRIC_CATEGORY}/{n}" for n in names]
    for metric_id in ids:
        seeder.register_cleanup(f"metric {metric_id}", data.delete_action(admin, f"/api/admin/metrics/{metric_id}"))
    metrics = [
        {"name": names[0], "category": METRIC_CATEGORY, "display_name": "SP-MET-007 A", "sql": "SELECT 1"},
        {"category": METRIC_CATEGORY, "display_name": "SP-MET-007 B without a name", "sql": "SELECT 2"},
        {"name": names[1], "category": METRIC_CATEGORY, "display_name": "SP-MET-007 C", "sql": "SELECT 3"},
    ]
    payload = yaml.safe_dump(metrics, sort_keys=False).encode()
    response = admin.post(
        "/api/admin/metrics/import", files={"file": ("sp-met-007.yml", payload, "application/x-yaml")}
    )
    assert response.status_code == 200, f"SP-MET-007: the readable metrics of the file must import; {brief(response)}"
    body = json_or_none(response) or {}
    assert body.get("unreadable"), (
        f"SP-MET-007: the entry without a name must be reported under 'unreadable', not dropped silently; {body}"
    )
    missing = [metric_id for metric_id in ids if admin.get(f"/api/metrics/{metric_id}").status_code != 200]
    assert not missing and body.get("count") == len(ids), (
        f"SP-MET-007: both named metrics must be written next to the reported entry; missing {missing}, "
        f"count {body.get('count')}"
    )
