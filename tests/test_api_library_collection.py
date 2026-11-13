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


def test_the_page_browses_by_folder_and_starts_below_a_lone_root(seeded_app):
    from src.repositories import corpus_files_repo

    client = seeded_app["client"]
    corpus_id = _collection("api-folders")
    for name, path in (("a.md", "Reports/2026/a.md"), ("b.md", "Reports/2025/b.md"), ("c.md", "Reports/2025/q4/c.md")):
        corpus_files_repo().add(
            corpus_id=corpus_id,
            filename=name,
            sha256=f"sha_{name}",
            file_type="md",
            size_bytes=1,
            storage_path=None,
            path=path,
        )
    admin = _auth(seeded_app["admin_token"])

    start = client.get("/api/library/collections/api-folders", headers=admin).json()
    assert start["folder"] == "Reports"
    assert start["folder_root"] == "Reports"
    assert start["files"] == []
    assert [(f["name"], f["path"], f["files"]) for f in start["subfolders"]] == [
        ("2025", "Reports/2025", 2),
        ("2026", "Reports/2026", 2),
    ]

    inside = client.get("/api/library/collections/api-folders?folder=Reports/2025", headers=admin).json()
    assert [f["filename"] for f in inside["files"]] == ["b.md"]
    assert [f["name"] for f in inside["subfolders"]] == ["q4"]
    assert inside["files"][0]["created_at"]

    searched = client.get("/api/library/collections/api-folders?q=.md", headers=admin).json()
    assert searched["folder"] is None
    assert searched["subfolders"] == []
    assert searched["files_total"] == 3
    assert start["opens_as_file"] is False


def test_the_page_names_share_groups_only_to_sharers_and_a_readers_own_groups(seeded_app):
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    client = seeded_app["client"]
    corpus_id = _collection("api-shared-names")
    finance = user_groups_repo().create(name="Finance names test", created_by="admin1")
    board = user_groups_repo().create(name="Board names test", created_by="admin1")
    user_group_members_repo().add_member("analyst1", finance["id"], source="admin", added_by="admin1")
    for group in (finance, board):
        resource_grants_repo().create(group["id"], "collection", corpus_id, assigned_by="admin1")

    admin = client.get("/api/library/collections/api-shared-names", headers=_auth(seeded_app["admin_token"]))
    assert admin.json()["shared_with"] == ["Board names test", "Finance names test"]

    reader = client.get("/api/library/collections/api-shared-names", headers=_auth(seeded_app["analyst_token"]))
    assert reader.status_code == 200
    assert reader.json()["can_share"] is False
    assert reader.json()["shared_with"] == ["Finance names test"]


def test_a_reader_of_a_collection_shared_with_everyone_is_not_told_a_group(seeded_app):
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    client = seeded_app["client"]
    corpus_id = _collection("api-shared-everyone")
    everyone = user_groups_repo().get_by_name("Everyone")
    finance = user_groups_repo().create(name="Finance everyone test", created_by="admin1")
    user_group_members_repo().add_member("analyst1", finance["id"], source="admin", added_by="admin1")
    user_group_members_repo().add_member("analyst1", everyone["id"], source="system_seed", added_by="admin1")
    for group in (everyone, finance):
        resource_grants_repo().create(group["id"], "collection", corpus_id, assigned_by="admin1")

    admin = client.get("/api/library/collections/api-shared-everyone", headers=_auth(seeded_app["admin_token"]))
    assert admin.json()["visibility"] == "workspace"
    assert admin.json()["shared_with"] == ["Finance everyone test"]

    reader = client.get("/api/library/collections/api-shared-everyone", headers=_auth(seeded_app["analyst_token"]))
    assert reader.status_code == 200
    assert reader.json()["shared_with"] == []


def test_the_page_says_when_a_folder_level_holds_more_folders_than_it_lists(seeded_app, monkeypatch):
    from app.web import library_state
    from src.repositories import corpus_files_repo

    monkeypatch.setattr(library_state, "SUBFOLDER_LIMIT", 2)
    client = seeded_app["client"]
    corpus_id = _collection("api-many-folders")
    for name in ("a", "b", "c"):
        corpus_files_repo().add(
            corpus_id=corpus_id,
            filename=f"{name}.md",
            sha256=f"sha_many_{name}",
            file_type="md",
            size_bytes=1,
            storage_path=None,
            path=f"{name}/{name}.md",
        )
    page = client.get("/api/library/collections/api-many-folders", headers=_auth(seeded_app["admin_token"])).json()
    assert len(page["subfolders"]) == 2
    assert page["subfolders_more"] is True
