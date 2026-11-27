from __future__ import annotations

import hashlib
import uuid
from types import SimpleNamespace

import pytest
import yaml

pytestmark = pytest.mark.pg_only


def _set_document_mode(tmp_path) -> None:
    import app.instance_config as ic

    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    (state / "instance.yaml").write_text(yaml.safe_dump({"sharepoint": {"read_model": "document"}}))
    ic.reset_cache()


def _stack_pat(user_id: str, email: str) -> str:
    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token(user_id=user_id, email=email, token_id=token_id, typ="pat")
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name="t",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        surface="stack",
    )
    return token


@pytest.fixture
def world(state_backend, seeded_app_both, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")

    from src.repositories import (
        corpus_chunks_repo,
        corpus_files_repo,
        file_corpora_repo,
        graph_ingest_runs_repo,
        graph_repo,
        users_repo,
    )

    users_repo().create(id="uploader1", email="uploader@test.com", name="Uploader")
    corpus = file_corpora_repo().create(name="Mixed Col", slug="mixed-col", description=None, created_by="admin1")
    files = corpus_files_repo()

    def add_file(filename, sp, text):
        file_id = files.add(
            corpus_id=corpus,
            filename=filename,
            sha256=f"sha-{filename}",
            file_type="md",
            size_bytes=10,
            storage_path=None,
            parent_file_id=None,
            sp_origin="sharepoint" if sp else None,
        )
        corpus_chunks_repo().add_many([{"corpus_id": corpus, "file_id": file_id, "ordinal": 0, "text": text}])
        return file_id

    sp_corpus = file_corpora_repo().create(
        name="Spcanary Library", slug="spcanary-lib", description=None, created_by="admin1"
    )
    files.add(
        corpus_id=sp_corpus,
        filename="only.md",
        sha256="sha-only",
        file_type="md",
        size_bytes=1,
        storage_path=None,
        parent_file_id=None,
        sp_origin="sharepoint",
    )
    sp_file = add_file("spcanary-report.md", True, "SPCANARY text")
    up_file = add_file("upcanary-report.md", False, "UPCANARY text")

    graph = graph_repo()
    sp_subject = graph.create_node(type="client", natural_key="spcanary-client", corpus_id=corpus)
    up_subject = graph.create_node(type="client", natural_key="upcanary-client", corpus_id=corpus)
    for file_id, subject, quote in ((sp_file, sp_subject, "SPCANARY quote"), (up_file, up_subject, "UPCANARY quote")):
        graph.add_claim(
            corpus_file_id=file_id,
            corpus_id=corpus,
            file_sha256=files.get(file_id)["sha256"],
            quote=quote,
            fact_id=subject,
        )
        graph.upsert_correction(
            subject_kind="fact",
            subject_id=subject,
            natural_keys={"aliases": ["spcanary-alias"]},
            verdict="wrong",
            reason="t",
            decided_by="admin1",
        )
    graph_ingest_runs_repo().create(
        corpus_ids=[corpus],
        caller="t",
        documents_seen=2,
        claims_written=2,
        claims_rejected=[{"row": "r", "reason": "x", "doc_id": "spcanary-doc"}],
        deferred=[],
        subjects_created=0,
        subjects_deleted=0,
        review_items=[],
    )
    graph_ingest_runs_repo().create(
        corpus_ids=[],
        caller="t",
        documents_seen=1,
        claims_written=0,
        claims_rejected=[{"row": "r", "reason": "x", "doc_id": "emptyrun-doc"}],
        deferred=[],
        subjects_created=0,
        subjects_deleted=0,
        review_items=[],
    )

    tokens = {
        "stack_admin": _stack_pat("admin1", "admin@test.com"),
        "session_admin": seeded_app_both["admin_token"],
    }
    return SimpleNamespace(
        client=seeded_app_both["client"],
        tmp_path=tmp_path,
        tokens=tokens,
        corpus=corpus,
        sp_corpus=sp_corpus,
        sp_file=sp_file,
        up_file=up_file,
        sp_subject=sp_subject,
        up_subject=up_subject,
    )


def _get(w, reader, path, method="GET", body=None):
    resp = w.client.request(method, path, json=body, headers={"Authorization": f"Bearer {w.tokens[reader]}"})
    return resp.status_code, resp.text.lower()


@pytest.mark.parametrize("reader", ["stack_admin", "session_admin"])
def test_admin_content_routes_filter_sharepoint_for_a_stack_admin(world, reader):
    _set_document_mode(world.tmp_path)
    sees_sharepoint = reader == "session_admin"

    status, search = _get(world, reader, "/api/admin/access/resources/corpus_file/search?q=canary")
    assert status == 200
    assert "upcanary-report.md" in search
    assert ("spcanary-report.md" in search) is sees_sharepoint

    status, overview = _get(world, reader, "/api/admin/access-overview")
    assert status == 200
    assert "upcanary-report.md" in overview
    assert ("spcanary-report.md" in overview) is sees_sharepoint

    status, corrections = _get(world, reader, "/api/graph/corrections")
    assert status == 200
    assert world.up_subject.lower() in corrections
    assert (world.sp_subject.lower() in corrections) is sees_sharepoint

    status, runs = _get(world, reader, "/api/graph/ingest-runs")
    assert status == 200
    assert ("spcanary-doc" in runs) is sees_sharepoint
    assert ("emptyrun-doc" in runs) is sees_sharepoint
    assert ("spcanary-alias" in corrections) is sees_sharepoint

    status, collection_search = _get(world, reader, "/api/admin/access/resources/collection/search?q=spcanary")
    assert status == 200
    assert ("spcanary library" in collection_search) is sees_sharepoint
    assert ("spcanary library" in overview) is sees_sharepoint

    dry_run = {"collection_id": world.corpus, "file_id": world.sp_file}
    status, _ = _get(world, reader, "/api/admin/ontology/dry-run", "POST", dry_run)
    assert (status != 404) is sees_sharepoint

    correction = {"verdict": "wrong", "reason": "again"}
    status, _ = _get(world, reader, f"/api/graph/corrections/fact/{world.sp_subject}", "PUT", correction)
    assert (status == 200) is sees_sharepoint
    status, put_body = _get(world, reader, f"/api/graph/corrections/fact/{world.up_subject}", "PUT", correction)
    assert status == 200
    assert ("upcanary-client" in put_body) is sees_sharepoint


def test_collection_mode_answers_follow_the_credential_surface(world):
    from app.auth.jwt import create_access_token
    from app.resource_types import ResourceType
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name="readers", description="t", created_by="test")["id"]
    user_group_members_repo().add_member("analyst1", group, source="admin")
    resource_grants_repo().ensure_grant(group, ResourceType.COLLECTION.value, world.sp_corpus, assigned_by="admin1")
    world.tokens["analyst"] = create_access_token("analyst1", "analyst@test.com")

    for reader in ("stack_admin", "session_admin"):
        full_surface = reader == "session_admin"
        status, corrections = _get(world, reader, "/api/graph/corrections")
        assert status == 200
        assert world.sp_subject.lower() in corrections
        assert ("spcanary-alias" in corrections) is full_surface
        status, runs = _get(world, reader, "/api/graph/ingest-runs")
        assert "spcanary-doc" in runs
        assert ("emptyrun-doc" in runs) is full_surface
        status, overview = _get(world, reader, "/api/admin/access-overview")
        assert "spcanary library" in overview and "spcanary-report.md" in overview
        status, search = _get(world, reader, "/api/admin/access/resources/collection/search?q=spcanary")
        assert "spcanary library" in search

    status, mine = _get(world, "analyst", "/api/me/effective-access")
    assert status == 200
    assert "spcanary library" in mine

    status, put_body = _get(
        world,
        "stack_admin",
        f"/api/graph/corrections/fact/{world.sp_subject}",
        "PUT",
        {"verdict": "wrong", "reason": "r"},
    )
    assert status == 200
    assert "spcanary-client" not in put_body


@pytest.mark.parametrize("bulk", [False, True], ids=["single", "bulk"])
def test_retired_scope_does_not_readopt_native_confluence_collection(seeded_app_both, monkeypatch, bulk):
    from unittest.mock import AsyncMock

    from app.api import admin_sharepoint
    from src.repositories import corpus_files_repo, source_connections_repo

    monkeypatch.setenv("AGNES_SHAREPOINT_ENABLED", "true")
    monkeypatch.setattr(admin_sharepoint, "_resolved_token", AsyncMock(return_value="fixture"))
    monkeypatch.setattr(admin_sharepoint, "get_item_by_path", AsyncMock(return_value={"id": "retired-item"}))
    client = seeded_app_both["client"]
    headers = {"Authorization": f"Bearer {seeded_app_both['admin_token']}"}
    connections_url = "/api/admin/source-connections"
    sharepoint = client.post(
        connections_url,
        json={
            "name": "Retired SharePoint",
            "source_type": "sharepoint",
            "config": {"tenant_id": "t", "client_id": "c"},
        },
        headers=headers,
    )
    assert sharepoint.status_code == 201, sharepoint.text
    sharepoint_id = sharepoint.json()["id"]
    scopes_url = f"/api/admin/sharepoint/connections/{sharepoint_id}/scopes"
    scope = {"source_scope_id": "retired-item", "display_path": "Retired folder", "drive_id": "drive1"}
    tick = client.post(scopes_url, json=scope, headers=headers)
    assert tick.status_code == 201, tick.text
    collection_id = tick.json()["collection_id"]
    file_id = corpus_files_repo().add(
        corpus_id=collection_id,
        filename="retained.md",
        sha256="retained-sha",
        file_type="md",
        size_bytes=9,
        storage_path=None,
    )
    untick = client.delete(scopes_url, params={"source_scope_id": "retired-item"}, headers=headers)
    assert untick.status_code == 200 and untick.json()["collection_kept"] is True, untick.text
    corpus_files_repo().delete(file_id)

    confluence = client.post(
        connections_url,
        json={
            "name": "New Confluence owner",
            "source_type": "confluence_service",
            "config": {
                "site_url": "https://example.atlassian.net",
                "cloud_id": "48c9bb16-f9a4-42ca-9640-98894a4f091b",
                "space_id": "17",
                "service_account_email": "source@example.org",
                "collection_id": collection_id,
            },
        },
        headers=headers,
    )
    assert confluence.status_code == 201, confluence.text
    request_url = f"{scopes_url}/bulk" if bulk else scopes_url
    request_body = {"paths": ["Retired folder"], "drive_id": "drive1"} if bulk else scope
    conflict = client.post(request_url, json=request_body, headers=headers)
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["detail"] == "document_source_collection_already_bound"
    saved = source_connections_repo().get(sharepoint_id)["config"]
    assert saved["scopes"] == []
    assert saved["retired_scope_collections"]["retired-item"]["collection_id"] == collection_id

    deleted = client.delete(f"{connections_url}/{confluence.json()['id']}", headers=headers)
    assert deleted.status_code == 204, deleted.text
    restored = client.post(request_url, json=request_body, headers=headers)
    assert restored.status_code == (200 if bulk else 201), restored.text
    restored_scope = restored.json()["created"][0] if bulk else restored.json()
    assert restored_scope["collection_id"] == collection_id
