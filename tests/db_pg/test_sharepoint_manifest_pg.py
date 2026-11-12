from __future__ import annotations

import pytest
import sqlalchemy as sa

from src.sharepoint_access import dependencies, read_model
from src.sharepoint_access.dependencies import SubjectKind
from src.sharepoint_access.manifest import manifest_readable, readable_agent_memories, reader_scopes
from src.sharepoint_access.scope import read_scope_for_user
from tests.db_pg.test_graph_audience import (  # noqa: F401
    _admin_user,
    _seed_collection,
    _seed_corpus_file,
    _seed_uploader,
    pg_env,
)


@pytest.fixture
def world(pg_env):  # noqa: F811
    _seed_uploader("uploader1")
    _seed_collection(collection_id="col_a", created_by="uploader1")
    _seed_corpus_file(corpus_id="col_a", file_id="f_sp")
    _seed_corpus_file(corpus_id="col_a", file_id="f_up")
    with pg_env.begin() as conn:
        conn.execute(sa.text("UPDATE corpus_files SET sp_origin = 'sharepoint' WHERE id = 'f_sp'"))
        for kind, subject in (
            ("digest_version", "d_legacy@fp"),
            ("memory_revision", "m_legacy:1"),
            ("agent_memory", "am_legacy"),
        ):
            conn.execute(
                sa.text(
                    "INSERT INTO sp_content_dependencies (subject_kind, subject_id, record_kind) "
                    "VALUES (:k, :s, 'legacy')"
                ),
                {"k": kind, "s": subject},
            )
    dependencies.record(SubjectKind.DIGEST_VERSION, "d_none@fp", [])
    dependencies.record(SubjectKind.DIGEST_VERSION, "d_upload@fp", [("f_up", "sha1")])
    dependencies.record(SubjectKind.DIGEST_VERSION, "d_sharepoint@fp", [("f_sp", "sha1")])
    dependencies.record(SubjectKind.DIGEST_VERSION, "d_stale@fp", [("f_up", "other")])
    dependencies.record(SubjectKind.DIGEST_VERSION, "d_mixed@fp", [("f_up", "sha1"), ("f_sp", "sha1")])
    return _admin_user(pg_env)


ALL_DIGESTS = [
    "d_legacy@fp",
    "d_none@fp",
    "d_upload@fp",
    "d_sharepoint@fp",
    "d_stale@fp",
    "d_mixed@fp",
    "d_unrecorded@fp",
]


def test_document_mode_readable_by_record(world, monkeypatch):
    monkeypatch.setattr(read_model, "current", lambda: "document")
    scope = read_scope_for_user(world)

    assert manifest_readable(scope, SubjectKind.DIGEST_VERSION, ALL_DIGESTS) == {
        "d_legacy@fp",
        "d_none@fp",
        "d_upload@fp",
    }
    assert manifest_readable(scope, SubjectKind.MEMORY_REVISION, ["m_legacy:1", "m_legacy:2"]) == {"m_legacy:1"}
    assert manifest_readable(scope, SubjectKind.AGENT_MEMORY, ["am_legacy", "am_new"]) == {"am_legacy"}


def test_document_mode_hides_agent_memory_without_record(world, monkeypatch):
    monkeypatch.setattr(read_model, "current", lambda: "document")
    memories = [{"id": "am_legacy"}, {"id": "am_new"}]
    assert readable_agent_memories(reader_scopes([world["id"]]), memories) == [{"id": "am_legacy"}]


def test_collection_mode_reads_everything_without_touching_dependencies(world, monkeypatch):
    monkeypatch.setattr(read_model, "current", lambda: "collection")

    def refuse(*_args, **_kwargs):
        raise AssertionError("sp_content_dependencies read in collection mode")

    monkeypatch.setattr(dependencies, "states_for", refuse)
    scope = read_scope_for_user(world)

    assert manifest_readable(scope, SubjectKind.DIGEST_VERSION, ALL_DIGESTS) == set(ALL_DIGESTS)
    memories = [{"id": "am_new"}]
    assert readable_agent_memories(reader_scopes([world["id"]]), memories) == memories
