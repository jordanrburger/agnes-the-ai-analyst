from __future__ import annotations

import pytest

from src.sharepoint_access.scope import read_scope_for_user as _scope
from tests.db_pg import test_graph_audience as audience
from tests.db_pg.test_graph_audience import (
    _add_member,
    _admin_user,
    _dict_user,
    _grant_collection,
    _make_group,
    _seed_collection,
    _seed_corpus_file,
    _seed_uploader,
)

coverage_env = audience.pg_env

TEXT = "Owner: C. Eriksen.\n\n| Product | Material |\n| --- | --- |\n| Rain Shell | Nylon |\n| Trail Boot | Leather |\n"


def _manifest() -> dict:
    from connectors.sharepoint.facts_coverage import coverage_manifest

    nodes = [{"id": "product:rain-shell", "type": "product", "evidence": [{"quote": "| Rain Shell | Nylon |"}]}]
    edges = [
        {
            "src": "product:rain-shell",
            "type": "made_of",
            "dst": "material:nylon",
            "evidence": [{"quote": "| Rain Shell | Nylon |"}],
        }
    ]
    return coverage_manifest(TEXT, nodes, edges)


def _reader(user_id: str, *collection_ids: str) -> dict:
    from src.repositories import users_repo

    users_repo().create(id=user_id, email=f"{user_id}@test.com", name=user_id)
    gid = _make_group(f"readers-{user_id}")
    _add_member(user_id, gid)
    for cid in collection_ids:
        _grant_collection(group_id=gid, collection_id=cid)
    return _dict_user(user_id)


@pytest.fixture
def stored(coverage_env):
    from src.repositories import extraction_coverage_repo

    _seed_uploader("uploader1")
    _seed_collection(collection_id="col_open", created_by="uploader1")
    _seed_collection(collection_id="col_closed", created_by="uploader1")
    _seed_corpus_file(corpus_id="col_open", file_id="cf_open")
    _seed_corpus_file(corpus_id="col_closed", file_id="cf_closed")
    repo = extraction_coverage_repo()
    for file_id in ("cf_open", "cf_closed"):
        repo.record(connection_id="conn1", file_id=file_id, content_sha256="sha1", job_id="job1", manifest=_manifest())
    return repo


def test_a_reader_gets_offsets_and_counts_only(stored):
    row = stored.latest_for_file(_scope(_reader("carla", "col_open")), "cf_open")
    assert row is not None
    assert row["rows"] == 2 and row["rows_tied"] == 1
    assert row["flag_counts"] == {"person": 1, "table_row": 1}
    for flag in row["flags"]:
        assert set(flag) == {"kind", "start", "end", "unit", "unit_start", "unit_end", "table"}
        assert all(isinstance(flag[k], int) for k in ("start", "end", "unit", "unit_start", "unit_end"))
    assert {TEXT[f["start"] : f["end"]] for f in row["flags"]} == {"C. Eriksen", "| Trail Boot | Leather |"}


def test_a_non_admin_cannot_read_the_manifest_of_a_document_they_cannot_read(stored, pg_engine_at_head):
    carla = _scope(_reader("carla", "col_open"))
    assert stored.latest_for_file(carla, "cf_closed") is None
    assert stored.latest_for_file(_scope(_admin_user(pg_engine_at_head)), "cf_closed") is not None


def test_a_flag_carrying_text_is_refused(stored):
    from src.repositories.extraction_coverage_pg import CoverageNotOffsets

    manifest = _manifest()
    for flag in ({**manifest["flags"][0], "start": "C. Eriksen"}, {**manifest["flags"][0], "detail": "C. Eriksen"}):
        manifest["flags"] = [flag]
        with pytest.raises(CoverageNotOffsets):
            stored.record(
                connection_id="conn1", file_id="cf_open", content_sha256="sha2", job_id="job1", manifest=manifest
            )


def test_a_new_extraction_replaces_the_documents_older_manifest(stored, pg_engine_at_head):
    import sqlalchemy as sa

    stored.record(connection_id="conn1", file_id="cf_open", content_sha256="sha2", job_id="job2", manifest=_manifest())
    with pg_engine_at_head.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT job_id FROM extraction_coverage WHERE file_id = 'cf_open' AND connection_id = 'conn1'")
        ).all()
    assert [row[0] for row in rows] == ["job2"]
