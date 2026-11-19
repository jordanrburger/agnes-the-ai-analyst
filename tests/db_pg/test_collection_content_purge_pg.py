from __future__ import annotations

import json
from pathlib import Path

import pytest
import sqlalchemy as sa

CORPUS_ID = "col_test"
OTHER_ID = "col_other"


@pytest.fixture
def repos(pg_engine_at_head, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    with pg_engine_at_head.begin() as conn:
        for cid in (CORPUS_ID, OTHER_ID):
            conn.execute(
                sa.text("INSERT INTO file_corpora (id, slug, name, created_by) VALUES (:id, :slug, :name, 'u')"),
                {"id": cid, "slug": cid, "name": cid},
            )
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    import src.db_pg as db_pg

    db_pg.dispose()
    db_pg.get_engine()
    import src.repositories as factory

    return factory


def _add_file(repos, corpus_id: str, name: str, *, origin: str = "sharepoint") -> tuple[str, str]:
    from app.api.collections import _upsert_corpus_file
    from src.file_storage import store_corpus_bytes

    stored = store_corpus_bytes(corpus_id, f"{name}.md", f"text of {name}".encode())
    file_id, _, _ = _upsert_corpus_file(
        corpus_id,
        path=f"docs/{name}.md",
        stable_id=f"graph:{name}" if origin == "sharepoint" else None,
        source_doc_id=None,
        source_sha256_meta=None,
        filename=f"{name}.md",
        sha256=stored.sha256,
        file_type="md",
        size_bytes=stored.size_bytes,
        storage_path=stored.storage_path,
        sources_repo=repos.corpus_file_sources_repo(),
        sp_origin=origin,
    )
    return file_id, stored.storage_path


def _add_claim(engine, *, file_id: str, corpus_id: str, key: str) -> str:
    from src.repositories.graph_pg import GraphPgRepository

    repo = GraphPgRepository(engine)
    fact_id = repo.create_node(type="engagement")
    repo.add_alias(fact_id=fact_id, type="engagement", natural_key=key)
    repo.add_claim(fact_id=fact_id, corpus_file_id=file_id, corpus_id=corpus_id, file_sha256="x", quote="A sentence.")
    return fact_id


def _node_exists(engine, fact_id: str) -> bool:
    with engine.begin() as conn:
        return conn.execute(sa.text("SELECT 1 FROM nodes WHERE id = :i"), {"i": fact_id}).first() is not None


def test_deleting_a_collection_purges_its_text_blobs_and_graph_facts(repos, pg_engine_at_head):
    from app.api.collections import _purge_collection_content

    doomed_file, doomed_blob = _add_file(repos, CORPUS_ID, "a")
    doomed_fact = _add_claim(pg_engine_at_head, file_id=doomed_file, corpus_id=CORPUS_ID, key="engagement:a")
    kept_file, kept_blob = _add_file(repos, OTHER_ID, "b")
    kept_fact = _add_claim(pg_engine_at_head, file_id=kept_file, corpus_id=OTHER_ID, key="engagement:b")

    assert _purge_collection_content(CORPUS_ID) == 1

    files = repos.corpus_files_repo()
    assert files.get(doomed_file) is None
    assert not Path(doomed_blob).exists()
    assert not _node_exists(pg_engine_at_head, doomed_fact)
    assert files.get(kept_file) is not None
    assert Path(kept_blob).exists()
    assert _node_exists(pg_engine_at_head, kept_fact)


def test_a_sharepoint_only_purge_leaves_the_files_somebody_uploaded_by_hand(repos):
    from app.api.collections import _purge_collection_content

    synced, synced_blob = _add_file(repos, CORPUS_ID, "synced")
    manual, manual_blob = _add_file(repos, CORPUS_ID, "manual", origin="non_sharepoint")

    assert _purge_collection_content(CORPUS_ID, sharepoint_only=True) == 1

    files = repos.corpus_files_repo()
    assert files.get(synced) is None
    assert not Path(synced_blob).exists()
    assert files.get(manual) is not None
    assert Path(manual_blob).exists()


def test_removing_a_connection_purges_its_synced_text_and_keeps_a_hand_uploaded_file(repos, pg_engine_at_head):
    from src.sharepoint_access.connection_removal import _release_collections

    _add_file(repos, CORPUS_ID, "synced")
    _add_file(repos, OTHER_ID, "synced2")
    _add_file(repos, OTHER_ID, "manual", origin="non_sharepoint")
    config = {"scopes": [{"collection_id": CORPUS_ID}, {"collection_id": OTHER_ID}]}

    outcome = _release_collections("conn-gone", config)

    assert outcome["retired_collections"] == [CORPUS_ID]
    assert outcome["kept_collections"] == [OTHER_ID]
    with pg_engine_at_head.begin() as conn:
        rows = conn.execute(sa.text("SELECT payload_json FROM jobs WHERE kind = 'collections-purge'")).all()
    payloads = [json.loads(r[0]) if isinstance(r[0], str) else r[0] for r in rows]
    assert sorted(p["corpus_id"] for p in payloads) == sorted([CORPUS_ID, OTHER_ID])
    assert all(p["sharepoint_only"] and p["purge_content"] for p in payloads)
