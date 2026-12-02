from __future__ import annotations

import pytest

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
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    grp = user_groups_repo().get_by_name("Everyone")
    assert grp, "Everyone group must be seeded"
    members = user_group_members_repo()
    if grp["id"] not in set(members.list_groups_for_user("analyst1")):
        members.add_member("analyst1", grp["id"], source="system_seed")
    resource_grants_repo().create(
        group_id=grp["id"], resource_type="collection", resource_id=corpus_id, assigned_by="test"
    )


_LIBRARY_ROUTES = [
    pytest.param("GET", "/api/library/collections/{slug}/facts", None, id="library-collection-facts"),
    pytest.param("GET", "/api/library/collections/{slug}/files/{file}/graph", None, id="library-file-graph"),
]

_LIBRARY_PAGES = [
    pytest.param("/library/{slug}", id="library-collection-page"),
    pytest.param("/library/{slug}/f/{file}", id="library-file-page"),
]

_ROUTES = [
    *_LIBRARY_ROUTES,
    pytest.param("GET", "/api/library/folders/{id}/files", None, id="library-folder-files"),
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


def _hit_and_miss(seeded_app, col, fid, method, template, body, headers):
    c = seeded_app["client"]
    existing = template.format(slug=col["slug"], id=col["id"], file=fid)
    missing = template.format(slug=_MISSING_SLUG, id=_MISSING_ID, file=_MISSING_FILE)
    hit = c.request(method, existing, json=body, headers=headers)
    miss = c.request(method, missing, json=body, headers=headers)
    return (
        hit,
        _answer(hit, col["slug"], col["id"], fid),
        _answer(miss, _MISSING_SLUG, _MISSING_ID, _MISSING_FILE),
    )


def _page_answer(seeded_app, template, slug, file, headers):
    c = seeded_app["client"]
    path = template.format(slug=slug, file=file)
    refusal = c.get("/api/page-data/refusal", params={"path": path}, headers=headers)
    assert refusal.status_code == 200, refusal.text
    error = refusal.json()["error"]
    document = _answer(c.get(path, headers=headers, follow_redirects=False), slug, file)
    return error and {key: value for key, value in error.items() if key != "request_id"}, document


def _restrict_to_unshared_principal(seeded_app) -> None:
    from app.auth.dependencies import get_current_user
    from app.auth.session_principal import AgentPrincipal

    principal = AgentPrincipal(session_id="chat_oracle", agent_id="agent-restricted", owner_user_id="analyst1", owner_email="analyst@test.com", intersection={"collection": frozenset()})
    seeded_app["client"].app.dependency_overrides[get_current_user] = lambda: principal


@pytest.mark.parametrize("template", _LIBRARY_PAGES)
def test_library_page_does_not_tell_missing_from_unreadable(seeded_app, template):
    col, fid = _admin_collection_with_file(seeded_app)
    headers = _auth(seeded_app["analyst_token"])
    existing = _page_answer(seeded_app, template, col["slug"], fid, headers)
    missing = _page_answer(seeded_app, template, _MISSING_SLUG, _MISSING_FILE, headers)
    assert existing[0] and existing[0]["code"] == 404, existing[0]
    assert existing == missing


@pytest.mark.parametrize("template", _LIBRARY_PAGES)
def test_library_page_refusal_hides_existence_from_restricted_principal(seeded_app, template):
    col, fid = _admin_collection_with_file(seeded_app)
    _restrict_to_unshared_principal(seeded_app)
    headers = _auth(seeded_app["admin_token"])
    existing, _ = _page_answer(seeded_app, template, col["slug"], fid, headers)
    missing, _ = _page_answer(seeded_app, template, _MISSING_SLUG, _MISSING_FILE, headers)
    assert existing and existing["code"] == 404, existing
    assert existing == missing


@pytest.mark.parametrize(("method", "template", "body"), _ROUTES)
def test_non_reader_cannot_tell_missing_from_forbidden(seeded_app, method, template, body):
    col, fid = _admin_collection_with_file(seeded_app)
    headers = _auth(seeded_app["analyst_token"])
    hit, existing, missing = _hit_and_miss(seeded_app, col, fid, method, template, body, headers)
    assert hit.status_code in (403, 404), hit.text
    assert existing == missing


@pytest.mark.parametrize(
    ("method", "template", "body"),
    [*_LIBRARY_ROUTES, pytest.param("DELETE", "/api/collections/{id}", None, id="collection-delete")],
)
def test_restricted_principal_cannot_tell_missing_from_existing(seeded_app, method, template, body):
    col, fid = _admin_collection_with_file(seeded_app)
    _restrict_to_unshared_principal(seeded_app)
    headers = _auth(seeded_app["admin_token"])
    hit, existing, missing = _hit_and_miss(seeded_app, col, fid, method, template, body, headers)
    assert hit.status_code in (403, 404), hit.text
    assert existing == missing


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
