from __future__ import annotations

from tests.db_pg._parity_sweep_util import build_seeded_client
from tests.db_pg.test_graph_read_pg import _seed_collection, _seed_corpus_file, _seed_uploader

COL = "col_names"


def _token(user_id: str, email: str) -> dict:
    from app.auth.jwt import create_access_token

    return {"Authorization": f"Bearer {create_access_token(user_id, email)}"}


def _group(name: str, *, member: str | None) -> str:
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name=name, description="t", created_by="t")
    if member:
        user_group_members_repo().add_member(member, group["id"], source="admin", added_by="t")
    resource_grants_repo().create(group["id"], "collection", COL, "t", "required")
    return group["id"]


def test_sharers_see_every_group_and_readers_only_their_own(tmp_path, monkeypatch, pg_engine):
    client, _ = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _seed_uploader("uploader1")
    _seed_collection(collection_id=COL, created_by="admin1", shared=False)
    _seed_corpus_file(corpus_id=COL, file_id="cf_n1")
    _seed_corpus_file(corpus_id=COL, file_id="cf_n2", sha256="sha2")
    _group("Finance pg", member="analyst1")
    _group("Board pg", member=None)

    admin = client.get(f"/api/library/collections/{COL}", headers=_token("admin1", "admin@test.com"))
    assert admin.status_code == 200, admin.text
    assert admin.json()["shared_with"] == ["Board pg", "Finance pg"]

    reader_auth = _token("analyst1", "analyst@test.com")
    reader = client.get(f"/api/library/collections/{COL}", headers=reader_auth)
    assert reader.status_code == 200, reader.text
    assert reader.json()["shared_with"] == ["Finance pg"]

    file_page = client.get(f"/api/library/collections/{COL}/files/cf_n1", headers=reader_auth)
    assert file_page.status_code == 200, file_page.text
    assert file_page.json()["collection_shared_with"] == ["Finance pg"]
