from __future__ import annotations

import io

import pytest

from tests.db_pg.conftest import (  # noqa: F401
    _pg_engine_session,
    _pg_url,
    pg_backend,
    pg_engine,
    seeded_app_both,
    state_backend,
)


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _collection(client, admin: dict, name: str) -> str:
    resp = client.post("/api/collections", json={"name": name}, headers=admin)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _upload(client, collection_id: str, headers: dict, name: str = "notes.txt"):
    return client.post(
        f"/api/collections/{collection_id}/files",
        files={"files": (name, io.BytesIO(b"hello"), "text/plain")},
        headers=headers,
    )


def _grant(client, admin: dict, group_id: str, collection_id: str, **extra) -> dict:
    resp = client.post(
        "/api/admin/grants",
        json={"group_id": group_id, "resource_type": "collection", "resource_id": collection_id, **extra},
        headers=admin,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _readers_group() -> str:
    from src.repositories import user_group_members_repo, user_groups_repo

    group_id = user_groups_repo().create(name="Collection readers")["id"]
    user_group_members_repo().add_member("analyst1", group_id, source="admin")
    return group_id


def test_a_read_grant_cannot_change_files_until_it_is_raised_to_edit(seeded_app_both, state_backend):  # noqa: F811
    client = seeded_app_both["client"]
    admin = _h(seeded_app_both["admin_token"])
    member = _h(seeded_app_both["analyst_token"])
    source = _collection(client, admin, "Shared insights")
    target = _collection(client, admin, "Shared archive")
    group_id = _readers_group()
    if state_backend != "pg":
        refused = client.post(
            "/api/admin/grants",
            json={"group_id": group_id, "resource_type": "collection", "resource_id": source, "access_level": "edit"},
            headers=admin,
        )
        assert refused.status_code == 501, refused.text
        grant = _grant(client, admin, group_id, source)
        assert grant["access_level"] == "read"
        raise_it = client.put(f"/api/admin/grants/{grant['id']}", json={"access_level": "edit"}, headers=admin)
        assert raise_it.status_code == 501, raise_it.text
        shared = client.put(
            f"/api/sharing/collection/{source}", json={"levels": {group_id: "edit"}}, headers=admin
        )
        assert shared.status_code == 501, shared.text
        return

    grant = _grant(client, admin, group_id, source)
    assert grant["access_level"] == "read"
    _grant(client, admin, group_id, target)
    file_id = _upload(client, source, admin).json()[0]["file_id"]

    assert client.get(f"/api/collections/{source}/files", headers=member).status_code == 200
    for resp in (
        _upload(client, source, member),
        client.delete(f"/api/collections/{source}/files/{file_id}", headers=member),
        client.post(f"/api/collections/{source}/files/{file_id}/reingest", json={}, headers=member),
        client.post(
            f"/api/collections/{source}/files/{file_id}/move",
            json={"target_collection_id": target},
            headers=member,
        ),
    ):
        assert resp.status_code == 403, resp.text
        assert resp.json()["detail"]["reason"] == "collection_edit_required"

    raised = client.put(f"/api/admin/grants/{grant['id']}", json={"access_level": "editor"}, headers=admin)
    assert raised.status_code == 200, raised.text
    assert raised.json()["access_level"] == "edit"

    assert _upload(client, source, member, "mine.txt").status_code == 201
    into_read_only_target = client.post(
        f"/api/collections/{source}/files/{file_id}/move",
        json={"target_collection_id": target},
        headers=member,
    )
    assert into_read_only_target.status_code == 403, into_read_only_target.text
    assert into_read_only_target.json()["detail"]["collection_id"] == target
    assert client.delete(f"/api/collections/{source}/files/{file_id}", headers=member).status_code == 204


def test_the_owner_hands_a_group_editor_in_the_share_dialog(seeded_app_both, state_backend):  # noqa: F811
    if state_backend != "pg":
        return
    client = seeded_app_both["client"]
    owner = _h(seeded_app_both["admin_token"])
    collection_id = _collection(client, owner, "Team folder")
    group_id = _readers_group()
    from src.repositories import user_group_members_repo

    user_group_members_repo().add_member("admin1", group_id, source="admin")

    shared = client.put(
        f"/api/sharing/collection/{collection_id}",
        json={"group_ids": [group_id], "levels": {group_id: "edit"}},
        headers=owner,
    )
    assert shared.status_code == 200, shared.text
    assert shared.json()["levels"] == {group_id: "edit"}
    assert _upload(client, collection_id, _h(seeded_app_both["analyst_token"])).status_code == 201

    everyone = client.put(
        f"/api/sharing/collection/{collection_id}",
        json={"group_ids": [group_id, "everyone"], "levels": {"everyone": "edit"}},
        headers=owner,
    )
    assert everyone.status_code == 422, everyone.text


def _granted_collections() -> set[str]:
    from src.repositories import resource_grants_repo

    return {grant["resource_id"] for grant in resource_grants_repo().list_all(resource_type="collection")}


def test_an_editor_emptying_a_collection_leaves_it_with_its_owner(seeded_app_both, state_backend):  # noqa: F811
    if state_backend != "pg":
        return
    client = seeded_app_both["client"]
    admin = _h(seeded_app_both["admin_token"])
    member = _h(seeded_app_both["analyst_token"])
    source = _collection(client, admin, "Owner keeps this")
    target = _collection(client, member, "Editor's own")
    _grant(client, admin, _readers_group(), source, access_level="edit")
    file_id = _upload(client, source, admin).json()[0]["file_id"]

    moved = client.post(
        f"/api/collections/{source}/files/{file_id}/move", json={"target_collection_id": target}, headers=member
    )

    assert moved.status_code == 200, moved.text
    assert moved.json()["source_emptied"] is False
    assert client.get(f"/api/collections/{source}", headers=admin).status_code == 200
    assert client.get(f"/api/collections/{source}", headers=member).status_code == 200
    assert source in _granted_collections()


def test_the_owner_emptying_a_collection_retires_it_with_its_grants(seeded_app_both, state_backend):  # noqa: F811
    if state_backend != "pg":
        return
    client = seeded_app_both["client"]
    admin = _h(seeded_app_both["admin_token"])
    member = _h(seeded_app_both["analyst_token"])
    source = _collection(client, member, "Single file artifact")
    target = _collection(client, member, "A folder")
    from src.repositories import resource_grants_repo

    resource_grants_repo().create(_readers_group(), "collection", source, "t", None, None, None, "edit")
    file_id = _upload(client, source, member).json()[0]["file_id"]

    moved = client.post(
        f"/api/collections/{source}/files/{file_id}/move", json={"target_collection_id": target}, headers=member
    )

    assert moved.status_code == 200, moved.text
    assert moved.json()["source_emptied"] is True
    assert client.get(f"/api/collections/{source}", headers=admin).status_code == 404
    assert source not in _granted_collections()


@pytest.mark.parametrize("config_key", ["scopes", "acl_zones"])
def test_the_owner_emptying_a_source_fed_collection_keeps_it(seeded_app_both, state_backend, config_key):  # noqa: F811
    if state_backend != "pg":
        return
    from src.repositories import corpus_files_repo, source_connections_repo

    client = seeded_app_both["client"]
    admin = _h(seeded_app_both["admin_token"])
    source = _collection(client, admin, "Mirrored folder")
    target = _collection(client, admin, "Pulled out of the mirror")
    file_id = corpus_files_repo().add(
        corpus_id=source, filename="mirrored.txt", sha256="s", file_type="txt", size_bytes=1, storage_path=None
    )
    source_connections_repo().create(
        id="conn-move-emptied",
        name="Corp SharePoint",
        source_type="sharepoint",
        config={"tenant_id": "t", "client_id": "c", config_key: [{"status": "active", "collection_id": source}]},
    )

    moved = client.post(
        f"/api/collections/{source}/files/{file_id}/move", json={"target_collection_id": target}, headers=admin
    )

    assert moved.status_code == 200, moved.text
    assert moved.json()["source_emptied"] is False
    assert client.get(f"/api/collections/{source}", headers=admin).status_code == 200
