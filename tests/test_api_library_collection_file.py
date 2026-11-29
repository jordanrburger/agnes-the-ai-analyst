from __future__ import annotations

from tests._page_refusal import refused_with


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _file(slug: str) -> str:
    from src.repositories import corpus_files_repo, file_corpora_repo

    corpus_id = file_corpora_repo().create(name="Q3 reports", slug=slug, description=None, created_by="admin1")
    file_id = corpus_files_repo().add(
        corpus_id=corpus_id,
        filename="notes.md",
        sha256=f"sha_{slug}",
        file_type="md",
        size_bytes=2048,
        storage_path="/nowhere/notes.md",
    )
    corpus_files_repo().set_status(file_id, status="indexed", detail={})
    return file_id


def test_the_file_page_api_and_the_shell_follow_one_access_rule(seeded_app):
    client = seeded_app["client"]
    file_id = _file("api-file-collection")
    admin = _auth(seeded_app["admin_token"])

    page = client.get(f"/api/library/collections/api-file-collection/files/{file_id}", headers=admin)
    assert page.status_code == 200, page.text
    body = page.json()
    assert body["collection_name"] == "Q3 reports"
    assert body["processing_status"] == "indexed"
    assert body["can_delete"] is True
    assert body["download_href"].endswith("/raw?download=true")
    assert body["collection_single"] is True
    assert body["via_collection"] is True
    assert body["collection_visibility"] == body["visibility"] == "private"
    assert body["folder_segments"] == []
    assert body["can_reingest"] is True
    assert client.get(f"/api/library/collections/api-file-collection/files/{file_id}/graph", headers=admin).json() == {
        "card": None
    }

    shell = client.get(f"/library/api-file-collection/f/{file_id}", headers=admin)
    assert shell.status_code == 200
    assert 'id="agnes-spa"' in shell.text

    analyst = _auth(seeded_app["analyst_token"])
    assert refused_with(client, f"/library/api-file-collection/f/{file_id}", headers=analyst) == 404
    assert (
        client.get(f"/api/library/collections/api-file-collection/files/{file_id}", headers=analyst).status_code == 404
    )
    assert refused_with(client, "/library/api-file-collection/f/no-such-file", headers=admin) == 404


def test_a_file_only_reader_sees_no_collection_groups(seeded_app):
    from src.repositories import corpus_files_repo, resource_grants_repo, user_group_members_repo, user_groups_repo

    client = seeded_app["client"]
    file_id = _file("api-file-only-reader")
    corpus_files_repo().add(
        corpus_id=corpus_files_repo().get(file_id)["corpus_id"],
        filename="other.md",
        sha256="sha_other_reader",
        file_type="md",
        size_bytes=10,
        storage_path="/nowhere/other.md",
    )
    group = user_groups_repo().create(name="File only readers test", created_by="admin1")
    user_group_members_repo().add_member("analyst1", group["id"], source="admin", added_by="admin1")
    resource_grants_repo().create(group["id"], "corpus_file", file_id, assigned_by="admin1")

    page = client.get(
        f"/api/library/collections/api-file-only-reader/files/{file_id}",
        headers=_auth(seeded_app["analyst_token"]),
    )
    assert page.status_code == 200, page.text
    assert page.json()["via_collection"] is False
    assert page.json()["collection_shared_with"] == []


def test_a_file_that_became_a_table_names_it_to_whoever_may_query_it(seeded_app):
    from src.repositories import corpus_files_repo, resource_grants_repo, table_registry_repo
    from src.repositories import user_group_members_repo, user_groups_repo

    client = seeded_app["client"]
    file_id = _file("api-file-table")
    corpus_id = corpus_files_repo().get(file_id)["corpus_id"]
    table_id = f"collection_{corpus_id}_stock_{file_id.replace('cf_', '')[:8]}"
    table_registry_repo().register(
        id=table_id,
        name=table_id,
        source_type="collection",
        bucket=corpus_id,
        source_table=table_id,
        query_mode="local",
        description="Uploaded file stock in collection Q3 reports",
        registered_by="ingest",
    )
    corpus_files_repo().set_status(
        file_id, status="indexed", detail={"kind": "tabular", "derived_table_ids": [table_id, "gone_table"]}
    )
    url = f"/api/library/collections/api-file-table/files/{file_id}"

    body = client.get(url, headers=_auth(seeded_app["admin_token"])).json()
    assert body["tables"] == [{"id": table_id, "query_name": table_id}]
    catalog = client.get("/api/catalog/tables", headers=_auth(seeded_app["admin_token"])).json()
    listed = next(t for t in catalog["tables"] if t["id"] == table_id)
    assert (listed["display_name"], listed["query_name"]) == ("stock", table_id)

    group = user_groups_repo().create(name="File table readers test", created_by="admin1")
    user_group_members_repo().add_member("analyst1", group["id"], source="admin", added_by="admin1")
    resource_grants_repo().create(group["id"], "corpus_file", file_id, assigned_by="admin1")
    page = client.get(url, headers=_auth(seeded_app["analyst_token"]))
    assert page.status_code == 200, page.text
    assert page.json()["tables"] == []
