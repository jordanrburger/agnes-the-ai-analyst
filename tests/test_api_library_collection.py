from __future__ import annotations

from tests._page_refusal import refused_with


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _collection(slug: str) -> str:
    from src.repositories import corpus_files_repo, file_corpora_repo

    corpus_id = file_corpora_repo().create(name="Q3 reports", slug=slug, description=None, created_by="admin1")
    file_id = corpus_files_repo().add(
        corpus_id=corpus_id,
        filename="plan.pdf",
        sha256=f"sha_{slug}",
        file_type="pdf",
        size_bytes=2048,
        storage_path="/nowhere/plan.pdf",
        path="Reports/2026/plan.pdf",
    )
    corpus_files_repo().set_status(file_id, status="rejected", detail={"reason": "unsupported layout"})
    return corpus_id


def test_the_page_api_and_the_shell_follow_one_access_rule(seeded_app):
    client = seeded_app["client"]
    _collection("api-collection")
    admin = _auth(seeded_app["admin_token"])

    page = client.get("/api/library/collections/api-collection", headers=admin)
    assert page.status_code == 200, page.text
    body = page.json()
    assert body["files_total_all"] == 1
    assert {c["status"]: c["count"] for c in body["status_counts"]}["rejected"] == 1
    assert body["files"][0]["reason"] == "unsupported layout"
    assert body["files"][0]["path_segments"] == ["Reports", "2026"]
    assert body["can_manage"] is True

    assert client.get("/api/library/collections/api-collection?status=indexed", headers=admin).json()["files"] == []
    assert client.get("/api/library/collections/api-collection/facts", headers=admin).json() == {"section": None}

    shell = client.get("/library/api-collection", headers=admin)
    assert shell.status_code == 200
    assert 'id="agnes-spa"' in shell.text

    analyst = _auth(seeded_app["analyst_token"])
    assert refused_with(client, "/library/api-collection", headers=analyst) == 404
    assert client.get("/api/library/collections/api-collection", headers=analyst).status_code == 404
    assert refused_with(client, "/library/no-such-collection", headers=admin) == 404
