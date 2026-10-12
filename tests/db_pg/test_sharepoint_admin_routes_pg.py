from __future__ import annotations

import hashlib
import json
import uuid
from types import SimpleNamespace

import pytest
import yaml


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
    if state_backend != "pg":
        pytest.skip("SharePoint read scope is Postgres-only (A3)")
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
    corpus = file_corpora_repo().create(name="Mixed Col", slug="mixed-col", description=None, created_by="uploader1")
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
            natural_keys={"aliases": []},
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

    tokens = {
        "stack_admin": _stack_pat("admin1", "admin@test.com"),
        "session_admin": seeded_app_both["admin_token"],
    }
    return SimpleNamespace(
        client=seeded_app_both["client"],
        tmp_path=tmp_path,
        tokens=tokens,
        corpus=corpus,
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

    dry_run = {"collection_id": world.corpus, "file_id": world.sp_file}
    status, _ = _get(world, reader, "/api/admin/ontology/dry-run", "POST", dry_run)
    assert (status != 404) is sees_sharepoint

    correction = {"verdict": "wrong", "reason": "again"}
    status, _ = _get(world, reader, f"/api/graph/corrections/fact/{world.sp_subject}", "PUT", correction)
    assert (status == 200) is sees_sharepoint
    status, _ = _get(world, reader, f"/api/graph/corrections/fact/{world.up_subject}", "PUT", correction)
    assert status == 200
