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
