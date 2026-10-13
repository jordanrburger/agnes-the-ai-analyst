from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]
CORPUS_ID = "col_sp"
OTHER_CORPUS_ID = "col_other"


@pytest.fixture
def repos(pg_engine, monkeypatch):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)
    with pg_engine.begin() as conn:
        for corpus_id in (CORPUS_ID, OTHER_CORPUS_ID):
            conn.execute(
                sa.text("INSERT INTO file_corpora (id, slug, name, created_by) VALUES (:id, :slug, :name, 'u')"),
                {"id": corpus_id, "slug": corpus_id, "name": corpus_id},
            )
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine.url))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    import src.repositories as factory

    return factory


def _upsert(repos, *, path, stable_id, sha256, sp_origin=None, corpus_id=CORPUS_ID):
    from app.api.collections import _upsert_corpus_file

    file_id, _, _ = _upsert_corpus_file(
        corpus_id,
        path=path,
        stable_id=stable_id,
        source_doc_id="doc",
        source_sha256_meta=sha256,
        filename="a.md",
        sha256=sha256,
        file_type="md",
        size_bytes=1,
        storage_path=f"/blobs/{sha256}.md",
        sources_repo=repos.corpus_file_sources_repo(),
        sp_origin=sp_origin,
    )
    return file_id


def _origin(repos, file_id):
    return repos.corpus_files_repo().get(file_id)["sp_origin"]


def _run_job():
    from app.worker.kinds_sharepoint_origin import run_sharepoint_origin_classify

    return run_sharepoint_origin_classify({"requested": True})


def test_crawl_write_marks_sharepoint_and_upload_does_not(repos):
    crawled = _upsert(repos, path="a.md", stable_id="graph:1", sha256="s1", sp_origin="sharepoint")
    uploaded = _upsert(repos, path="b.md", stable_id=None, sha256="s2")
    assert _origin(repos, crawled) == "sharepoint"
    assert _origin(repos, uploaded) == "non_sharepoint"


def test_upload_replacing_sharepoint_file_stays_sharepoint_and_crawl_claims_uploaded_row(repos):
    crawled = _upsert(repos, path="a.md", stable_id="graph:1", sha256="s1", sp_origin="sharepoint")
    replaced = _upsert(repos, path="a.md", stable_id=None, sha256="s2")
    assert replaced == crawled
    assert _origin(repos, crawled) == "sharepoint"

    uploaded = _upsert(repos, path="b.md", stable_id=None, sha256="s3")
    reclaimed = _upsert(repos, path="b.md", stable_id="graph:2", sha256="s4", sp_origin="sharepoint")
    assert reclaimed == uploaded
    assert _origin(repos, uploaded) == "sharepoint"


def test_job_classifies_spoofed_graph_id_in_any_collection(repos):
    spoofed = _upsert(repos, path="x.md", stable_id="graph:fake", sha256="s1")
    moved = _upsert(repos, path="y.md", stable_id="graph:real", sha256="s2", sp_origin="sharepoint")
    repos.corpus_files_repo().move_to_corpus(moved, OTHER_CORPUS_ID)
    plain = _upsert(repos, path="z.md", stable_id="manual:1", sha256="s3")
    from src.sharepoint_access.origin import classification_pending

    assert classification_pending() == 1
    assert _run_job() == {"status": "ok", "classified": 1}
    assert _origin(repos, spoofed) == "sharepoint"
    assert _origin(repos, moved) == "sharepoint"
    assert _origin(repos, plain) == "non_sharepoint"
    assert classification_pending() == 0
    assert _run_job() == {"status": "ok", "classified": 0}


def test_job_classifies_nested_children_of_sharepoint_archive(repos):
    cf = repos.corpus_files_repo()
    archive = _upsert(repos, path="a.zip", stable_id="graph:zip", sha256="s1", sp_origin="sharepoint")
    child = cf.add(
        corpus_id=CORPUS_ID,
        filename="c",
        sha256="c1",
        file_type="md",
        size_bytes=1,
        storage_path=None,
        parent_file_id=archive,
    )
    grandchild = cf.add(
        corpus_id=CORPUS_ID,
        filename="g",
        sha256="g1",
        file_type="md",
        size_bytes=1,
        storage_path=None,
        parent_file_id=child,
    )
    inherited = cf.add(
        corpus_id=CORPUS_ID,
        filename="i",
        sha256="i1",
        file_type="md",
        size_bytes=1,
        storage_path=None,
        parent_file_id=archive,
        sp_origin="sharepoint",
    )
    assert _run_job() == {"status": "ok", "classified": 2}
    assert _run_job() == {"status": "ok", "classified": 0}
    assert _origin(repos, child) == "sharepoint"
    assert _origin(repos, grandchild) == "sharepoint"
    assert _origin(repos, inherited) == "sharepoint"


def test_dependency_store_records_and_reads_states(repos):
    from src.sharepoint_access.dependencies import SubjectKind, record, states_for

    record(SubjectKind.DIGEST_VERSION, "d1@abc", [("cf_1", "h1"), ("cf_2", "h2")])
    record(SubjectKind.AGENT_MEMORY, "am_1", [])
    states = states_for(SubjectKind.DIGEST_VERSION, ["d1@abc", "missing"])
    assert [(s["corpus_file_id"], s["sha256"]) for s in states["d1@abc"]] == [("cf_1", "h1"), ("cf_2", "h2")]
    assert "missing" not in states
    assert states_for(SubjectKind.AGENT_MEMORY, ["am_1"])["am_1"][0]["record_kind"] == "none"
    record(SubjectKind.DIGEST_VERSION, "d1@abc", [("cf_3", "h3")])
    assert [s["corpus_file_id"] for s in states_for(SubjectKind.DIGEST_VERSION, ["d1@abc"])["d1@abc"]] == ["cf_3"]


def test_job_classifies_files_of_a_sharepoint_scope_collection_without_graph_id(repos):
    repos.source_connections_repo().create(
        id="sc_1",
        name="site",
        source_type="sharepoint",
        config={"scopes": [{"collection_id": CORPUS_ID}]},
        token_env=None,
        is_default=False,
        created_by="u",
    )
    in_scope = _upsert(repos, path="a.md", stable_id=None, sha256="s1")
    elsewhere = _upsert(repos, path="b.md", stable_id=None, sha256="s2", corpus_id=OTHER_CORPUS_ID)
    from src.sharepoint_access.origin import classification_pending

    assert classification_pending() == 1
    assert _run_job() == {"status": "ok", "classified": 1}
    assert _origin(repos, in_scope) == "sharepoint"
    assert _origin(repos, elsewhere) == "non_sharepoint"


def test_job_does_nothing_in_collection_mode_unless_requested(repos):
    spoofed = _upsert(repos, path="x.md", stable_id="graph:fake", sha256="s1")
    from app.worker.kinds_sharepoint_origin import run_sharepoint_origin_classify

    result = run_sharepoint_origin_classify({})
    assert result["status"] == "skipped"
    assert _origin(repos, spoofed) == "non_sharepoint"


def test_job_classifies_unanchored_files_of_a_collection_that_once_held_sharepoint_content(repos):
    cf = repos.corpus_files_repo()
    _upsert(repos, path="a.md", stable_id="graph:1", sha256="s1", sp_origin="sharepoint")
    old = cf.add(corpus_id=CORPUS_ID, filename="old", sha256="o1", file_type="md", size_bytes=1, storage_path=None)
    elsewhere = cf.add(
        corpus_id=OTHER_CORPUS_ID, filename="up", sha256="u1", file_type="md", size_bytes=1, storage_path=None
    )
    anchored_upload = _upsert(repos, path="m.md", stable_id="manual:1", sha256="s2", corpus_id=OTHER_CORPUS_ID)
    assert _run_job() == {"status": "ok", "classified": 1}
    assert _origin(repos, old) == "sharepoint"
    assert _origin(repos, elsewhere) == "non_sharepoint"
    assert _origin(repos, anchored_upload) == "non_sharepoint"


def test_move_of_a_sharepoint_file_into_an_ordinary_collection_does_not_hide_its_uploads(repos):
    cf = repos.corpus_files_repo()
    moved = _upsert(repos, path="a.md", stable_id="graph:1", sha256="s1", sp_origin="sharepoint")
    cf.move_to_corpus(moved, OTHER_CORPUS_ID)
    upload = cf.add(
        corpus_id=OTHER_CORPUS_ID, filename="up", sha256="u1", file_type="md", size_bytes=1, storage_path=None
    )
    assert _run_job() == {"status": "ok", "classified": 0}
    assert _origin(repos, upload) == "non_sharepoint"
