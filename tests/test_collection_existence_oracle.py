"""A caller who cannot open a collection gets the same answer whether or not it
exists, on every route that names one (TEAG-1048). Slugs are built from names,
so a differing answer confirms that a collection with a given name exists."""

from __future__ import annotations

import pytest

from src.db import get_system_db

_MISSING_ID = "col_doesnotexist"
_MISSING_SLUG = "no-such-collection"
_MISSING_FILE = "file_doesnotexist"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _admin_collection_with_file(seeded_app) -> tuple[dict, str]:
    from src.repositories import corpus_files_repo

    r = seeded_app["client"].post(
        "/api/collections", json={"name": "Private Client Folder"}, headers=_auth(seeded_app["admin_token"])
    )
    assert r.status_code == 201, r.text
    col = r.json()
    fid = corpus_files_repo().add(
        corpus_id=col["id"],
        filename="notes.md",
        sha256="sha_oracle",
        file_type="text/markdown",
        size_bytes=10,
        storage_path=None,
    )
    return col, fid


def _grant_to_analyst(corpus_id: str) -> None:
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    conn = get_system_db()
    grp = UserGroupsRepository(conn).get_by_name("Everyone")
    assert grp, "Everyone group must be seeded"
    members = UserGroupMembersRepository(conn)
    if grp["id"] not in set(members.list_groups_for_user("analyst1")):
        members.add_member("analyst1", grp["id"], source="system_seed")
    ResourceGrantsRepository(conn).create(
        group_id=grp["id"], resource_type="collection", resource_id=corpus_id, assigned_by="test"
    )
    conn.close()


_ROUTES = [
    pytest.param("GET", "/library/{slug}/f/{file}", None, id="library-file-page"),
    pytest.param("GET", "/api/collections/{id}/files/{file}/preview", None, id="file-preview"),
    pytest.param("GET", "/api/collections/{id}/files/{file}/raw", None, id="file-raw"),
    pytest.param("POST", "/api/collections/{id}/files/{file}/publish", {}, id="file-publish"),
    pytest.param("PATCH", "/api/collections/{id}", {"name": "Renamed"}, id="collection-patch"),
    pytest.param("DELETE", "/api/collections/{id}", None, id="collection-delete"),
    pytest.param("POST", "/api/stack/artefacts/{id}", None, id="stack-add"),
    pytest.param("GET", "/api/collections/{id}", None, id="collection-detail"),
    pytest.param("GET", "/api/collections/{id}/files", None, id="collection-files"),
]


def _answer(resp, *echoed: str) -> tuple[int, str]:
    text = resp.text
    for value in echoed:
        text = text.replace(value, "<input>")
    return resp.status_code, text


@pytest.mark.parametrize(("method", "template", "body"), _ROUTES)
def test_non_reader_cannot_tell_missing_from_forbidden(seeded_app, method, template, body):
    col, fid = _admin_collection_with_file(seeded_app)
    c = seeded_app["client"]
    headers = _auth(seeded_app["analyst_token"])

    existing = template.format(slug=col["slug"], id=col["id"], file=fid)
    missing = template.format(slug=_MISSING_SLUG, id=_MISSING_ID, file=_MISSING_FILE)
    hit = c.request(method, existing, json=body, headers=headers)
    miss = c.request(method, missing, json=body, headers=headers)

    assert hit.status_code in (403, 404), hit.text
    assert _answer(hit, col["slug"], col["id"], fid) == _answer(miss, _MISSING_SLUG, _MISSING_ID, _MISSING_FILE)


@pytest.mark.parametrize("method", ["PATCH", "DELETE"])
def test_reader_who_is_not_owner_keeps_403(seeded_app, method):
    col, _ = _admin_collection_with_file(seeded_app)
    _grant_to_analyst(col["id"])
    resp = seeded_app["client"].request(
        method,
        f"/api/collections/{col['id']}",
        json={"name": "Renamed"} if method == "PATCH" else None,
        headers=_auth(seeded_app["analyst_token"]),
    )
    assert resp.status_code == 403
    assert resp.json()["detail"] == "collection_not_owned"


def test_restricted_principal_delete_cannot_tell_missing_from_existing(seeded_app):
    import asyncio

    from fastapi import HTTPException

    from app.api.collections import delete_collection
    from app.auth.session_principal import SessionPrincipal

    col, _ = _admin_collection_with_file(seeded_app)
    principal = SessionPrincipal("chat_oracle", ["analyst1"], ["analyst@test.com"], {"collection": frozenset()})
    answers = []
    for cid in (col["id"], _MISSING_ID):
        with pytest.raises(HTTPException) as err:
            asyncio.run(delete_collection(collection_id=cid, user=principal))
        answers.append((err.value.status_code, err.value.detail))
    assert answers[0] == answers[1]
