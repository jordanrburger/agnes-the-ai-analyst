from __future__ import annotations

import io

import pytest

from src.repositories import table_registry_repo


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def indexed_collection_table(seeded_app):
    client = seeded_app["client"]
    corpus_id = client.post(
        "/api/collections",
        json={"name": "Unregister Derived"},
        headers=_auth(seeded_app["admin_token"]),
    ).json()["id"]
    upload = client.post(
        f"/api/collections/{corpus_id}/files",
        files={"files": ("sales.csv", io.BytesIO(b"a,b\n1,2\n3,4\n"), "text/csv")},
        headers=_auth(seeded_app["admin_token"]),
    )
    assert upload.status_code == 201, upload.text
    file_id = upload.json()[0]["file_id"]
    rows = [r for r in table_registry_repo().list_by_source("collection") if r.get("bucket") == corpus_id]
    assert len(rows) == 1
    return {"corpus_id": corpus_id, "file_id": file_id, "table_id": rows[0]["id"]}


def _count(seeded_app, table_id: str):
    return seeded_app["client"].post(
        "/api/query",
        json={"sql": f'SELECT COUNT(*) FROM "{table_id}"'},
        headers=_auth(seeded_app["admin_token"]),
    )


def test_unregistering_a_collection_table_is_refused_with_a_pointer_to_the_file(seeded_app, indexed_collection_table):
    table_id = indexed_collection_table["table_id"]

    response = seeded_app["client"].delete(
        f"/api/admin/registry/{table_id}",
        headers=_auth(seeded_app["admin_token"]),
    )

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["reason"] == "collection_owned_table"
    assert detail["table_id"] == table_id
    assert detail["collection_id"] == indexed_collection_table["corpus_id"]
    assert "file" in detail["fix"]


def test_refused_unregister_leaves_registry_and_query_layer_in_agreement(seeded_app, indexed_collection_table):
    table_id = indexed_collection_table["table_id"]

    seeded_app["client"].delete(
        f"/api/admin/registry/{table_id}",
        headers=_auth(seeded_app["admin_token"]),
    )

    assert table_registry_repo().get(table_id) is not None
    assert _count(seeded_app, table_id).status_code == 200


def test_deleting_the_file_removes_the_table_from_registry_and_query_layer(seeded_app, indexed_collection_table):
    table_id = indexed_collection_table["table_id"]
    corpus_id = indexed_collection_table["corpus_id"]
    file_id = indexed_collection_table["file_id"]

    deleted = seeded_app["client"].delete(
        f"/api/collections/{corpus_id}/files/{file_id}",
        headers=_auth(seeded_app["admin_token"]),
    )

    assert deleted.status_code == 204, deleted.text
    assert table_registry_repo().get(table_id) is None
    gone = _count(seeded_app, table_id)
    never_existed = _count(seeded_app, "collection_never_registered")
    assert gone.status_code == never_existed.status_code
    assert gone.status_code != 200


def test_relabeling_a_collection_tables_source_type_is_refused(seeded_app, indexed_collection_table):
    table_id = indexed_collection_table["table_id"]
    headers = _auth(seeded_app["admin_token"])

    relabel = seeded_app["client"].put(
        f"/api/admin/registry/{table_id}", json={"source_type": "local"}, headers=headers
    )
    assert relabel.status_code == 409, relabel.text
    assert relabel.json()["detail"]["reason"] == "collection_owned_table"
    assert relabel.json()["detail"]["collection_id"] == indexed_collection_table["corpus_id"]

    assert table_registry_repo().get(table_id)["source_type"] == "collection"
    assert seeded_app["client"].delete(f"/api/admin/registry/{table_id}", headers=headers).status_code == 409
    assert _count(seeded_app, table_id).status_code == 200


def test_other_edits_on_a_collection_table_still_apply(seeded_app, indexed_collection_table):
    table_id = indexed_collection_table["table_id"]
    headers = _auth(seeded_app["admin_token"])

    edit = seeded_app["client"].put(
        f"/api/admin/registry/{table_id}",
        json={"description": "Sales uploaded by finance", "source_type": "collection"},
        headers=headers,
    )
    assert edit.status_code == 200, edit.text
    assert table_registry_repo().get(table_id)["description"] == "Sales uploaded by finance"
