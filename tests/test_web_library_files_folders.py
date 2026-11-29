"""Library Files section: collections as folders, per-file pages, drag-to-move.

Every file format (images, documents, anything else) shares ONE top-level
"Files" section, with multi-file collections nested inside it as folders:

  - a single-file artifact IS its file — a loose row, draggable into a folder;
  - a multi-file collection is a folder row: a drop target that expands to its
    files, each of which has its own detail page AND its own sharing;
  - non-file kinds (skills, data packages, memory, …) stay separate top-level
    sections and are never drop targets.

Drag-and-drop is `POST /api/collections/{src}/files/{fid}/move`.
"""

from __future__ import annotations

import io

import pytest

from tests._page_refusal import refused_with


@pytest.fixture(autouse=True)
def _rail_layout(monkeypatch):
    """This file exercises the RAIL redesign's unified /library. Topnav keeps
    the legacy collections page (the /catalog pattern) — guarded by
    tests/test_ui_layout_theme.py::TestDefaultContentParity."""
    monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _collection(seeded_app, name: str, token: str) -> dict:
    r = seeded_app["client"].post("/api/collections", json={"name": name}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _upload(
    seeded_app,
    cid: str,
    filename: str,
    token: str,
    content: bytes = b"# doc\n" + b"x" * 300,
    ctype: str = "text/markdown",
):
    return seeded_app["client"].post(
        f"/api/collections/{cid}/files",
        files={"files": (filename, io.BytesIO(content), ctype)},
        headers=_auth(token),
    )


def _files(seeded_app, cid: str, token: str) -> list:
    r = seeded_app["client"].get(f"/api/collections/{cid}/files", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["files"]


def _folder(seeded_app, name: str, token: str, names=("a.md", "b.md")) -> dict:
    col = _collection(seeded_app, name, token)
    for n in names:
        assert _upload(seeded_app, col["id"], n, token).status_code in (200, 201)
    return col


# ---------------------------------------------------------------------------
# Structure
# ---------------------------------------------------------------------------


def test_sharing_vocabulary_has_one_source():
    """One set of words for who-can-see-this, owned by the server.

    The card used to keep its own map ("Only you" / "Specific groups" /
    "Everyone") against the table's ("Private" / "Shared" / "Workspace"), so most
    rows called their own state something different depending on the view — and
    because that map only knew the three scope keys, a skill pending review
    (correctly "In review" on its row) printed "Only you" on its card, which was
    not a wording difference but a false statement.

    The card now prints `data-sharing` — whatever the server rendered — so review
    states arrive without being enumerated client-side and the views cannot drift.
    """
    from app.services.artefact_access import VISIBILITY_LABELS

    assert VISIBILITY_LABELS == {
        "private": "Private",
        "shared": "Specific groups",
        # "Everyone", never "Workspace": `workspace` is the internal key, and the
        # product calls that scope the organization everywhere it addresses a user.
        "workspace": "Everyone",
    }


# ---------------------------------------------------------------------------
# Per-file detail page + per-file sharing
# ---------------------------------------------------------------------------


def test_file_detail_404s_for_wrong_collection_and_unknown_file(seeded_app):
    tok = seeded_app["admin_token"]
    col = _folder(seeded_app, "Guard Folder", tok)
    other = _folder(seeded_app, "Other Folder", tok)
    fid = _files(seeded_app, col["id"], tok)[0]["file_id"]

    c = seeded_app["client"]
    assert refused_with(c, f"/library/{other['slug']}/f/{fid}", headers=_auth(tok)) == 404
    assert refused_with(c, f"/library/{col['slug']}/f/cf_nope", headers=_auth(tok)) == 404
    # Someone with no access to the parent gets 404, not 403.
    assert refused_with(c, f"/library/{col['slug']}/f/{fid}", headers=_auth(seeded_app["analyst_token"])) == 404


def test_a_single_file_can_be_shared_without_its_folder(seeded_app):
    """The point of per-file sharing: one file goes out, the folder stays put."""
    tok = seeded_app["admin_token"]
    col = _folder(seeded_app, "Mixed Folder", tok)
    fid = _files(seeded_app, col["id"], tok)[0]["file_id"]

    c = seeded_app["client"]
    gs = c.get("/api/sharing/groups", headers=_auth(tok)).json()
    everyone = next(g for g in gs if g["is_everyone"])
    r = c.put(f"/api/sharing/corpus_file/{fid}", json={"group_ids": [everyone["id"]]}, headers=_auth(tok))
    assert r.status_code == 200, r.text
    assert r.json()["visibility"] == "workspace"
    assert c.get(f"/api/sharing/collection/{col['id']}", headers=_auth(tok)).json()["visibility"] == "private"


def test_sharing_badge_is_a_read_out_when_the_caller_cannot_reshare(seeded_app):
    """A badge that opens a dialog whose save would 404 is worse than a plain
    read-out, so the control is only rendered for a caller who owns the item.
    An admin-owned collection granted to the analyst's group is readable by
    them — and re-shareable by nobody but its owner."""
    from src.db import get_system_db
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    tok = seeded_app["admin_token"]
    col = _folder(seeded_app, "Granted Folder", tok)

    conn = get_system_db()
    groups = UserGroupsRepository(conn)
    grp = groups.get_by_name("readers-badge") or groups.create(
        name="readers-badge", description="t", created_by="admin1"
    )
    UserGroupMembersRepository(conn).add_member("analyst1", grp["id"], source="admin", added_by="admin1")
    ResourceGrantsRepository(conn).create(
        group_id=grp["id"], resource_type="collection", resource_id=col["id"], assigned_by="admin1"
    )

    r = seeded_app["client"].get(f"/api/library/collections/{col['slug']}", headers=_auth(seeded_app["analyst_token"]))
    assert r.status_code == 200, r.text
    assert r.json()["visibility"], "the reader still learns who can see this"
    assert r.json()["can_share"] is False


def test_per_file_sharing_is_owner_scoped(seeded_app):
    """A non-owner can neither read nor change a file's sharing (404)."""
    col = _folder(seeded_app, "Owned Folder", seeded_app["admin_token"])
    fid = _files(seeded_app, col["id"], seeded_app["admin_token"])[0]["file_id"]
    other = _auth(seeded_app["analyst_token"])
    c = seeded_app["client"]
    assert c.get(f"/api/sharing/corpus_file/{fid}", headers=other).status_code == 404
    assert c.put(f"/api/sharing/corpus_file/{fid}", json={"group_ids": []}, headers=other).status_code == 404


# ---------------------------------------------------------------------------
# Drag-and-drop move
# ---------------------------------------------------------------------------


def test_move_between_folders_keeps_both(seeded_app):
    tok = seeded_app["admin_token"]
    src = _folder(seeded_app, "Src Folder", tok, names=("p.md", "q.md"))
    dst = _folder(seeded_app, "Dst Folder", tok, names=("r.md", "s.md"))
    fid = _files(seeded_app, src["id"], tok)[0]["file_id"]

    r = seeded_app["client"].post(
        f"/api/collections/{src['id']}/files/{fid}/move",
        json={"target_collection_id": dst["id"]},
        headers=_auth(tok),
    )
    assert r.status_code == 200, r.text
    assert r.json()["source_emptied"] is False
    assert len(_files(seeded_app, src["id"], tok)) == 1
    assert len(_files(seeded_app, dst["id"], tok)) == 3


@pytest.mark.parametrize("explicit", [True, False], ids=["new-folder", "existing-folder"])
def test_named_folder_keeps_its_identity_when_the_only_file_moves_in_and_out(seeded_app, explicit):
    client = seeded_app["client"]
    token = seeded_app["admin_token"]
    headers = _auth(token)
    src = _folder(seeded_app, "Incoming files", token)
    fid = _files(seeded_app, src["id"], token)[0]["file_id"]
    created = client.post("/api/collections", json={"name": "Invoices", "is_folder": explicit}, headers=headers)
    assert created.status_code == 201, created.text
    dst = created.json()
    detail = f"/api/library/collections/{dst['slug']}"
    assert client.get(detail, headers=headers).json()["is_folder"] is explicit

    def move(source, target, file_id):
        response = client.post(
            f"/api/collections/{source['id']}/files/{file_id}/move",
            json={"target_collection_id": target["id"], "target_is_folder": not explicit},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        assert response.json()["source_emptied"] is False

    move(src, dst, fid)
    assert [f["file_id"] for f in _files(seeded_app, dst["id"], token)] == [fid]
    assert fid not in [f["file_id"] for f in _files(seeded_app, src["id"], token)]
    assert client.get(detail, headers=headers).json()["opens_as_file"] is False
    assert client.get(f"{detail}/files/{fid}", headers=headers).json()["collection_single"] is False
    result = client.get("/api/library/page", headers=headers)
    assert result.status_code == 200, result.text
    entries = {r["id"]: r for section in result.json()["sections"] for r in section["rows"]}
    assert entries[dst["id"]]["page"]["is_folder"] is True
    assert entries[dst["id"]]["detail_path"] == f"/library/{dst['slug']}"
    assert entries[src["id"]]["page"]["is_folder"] is True

    last = _files(seeded_app, src["id"], token)[0]["file_id"]
    move(src, dst, last)
    assert _files(seeded_app, src["id"], token) == []
    assert client.get(f"/api/library/collections/{src['slug']}", headers=headers).json()["is_folder"] is True
    move(dst, src, last)
    move(dst, src, fid)
    assert _files(seeded_app, dst["id"], token) == []
    assert fid in [f["file_id"] for f in _files(seeded_app, src["id"], token)]
    assert client.get(detail, headers=headers).json()["is_folder"] is True


@pytest.mark.parametrize(("added", "status"), [("notes.md", 201), ("program.exe", 422)])
def test_folder_upload_with_replacement_then_addition_keeps_the_folder(seeded_app, added, status):
    client = seeded_app["client"]
    headers = _auth(seeded_app["admin_token"])
    col = _collection(seeded_app, "Old folder", seeded_app["admin_token"])
    upload = f"/api/collections/{col['id']}/files"
    detail = f"/api/library/collections/{col['slug']}"

    def send(names, content, into_folder):
        return client.post(
            upload,
            params={"target_is_folder": into_folder},
            data={"paths": names},
            files=[("files", (name, content, "application/octet-stream")) for name in names],
            headers=headers,
        )

    first = send(["budget.md"], b"original", False)
    assert first.status_code == 201, first.text
    original_id = first.json()[0]["file_id"]
    replaced = send(["budget.md"], b"revision", True)
    assert replaced.status_code == 201, replaced.text
    assert replaced.json()[0]["file_id"] == original_id
    assert client.get(detail, headers=headers).json()["opens_as_file"] is True

    batch = send(["budget.md", added], b"updated", True)
    assert batch.status_code == status, batch.text
    original, new = batch.json()
    assert original["file_id"] == original_id
    removed = client.delete(f"{upload}/{new['file_id']}", headers=headers)
    assert removed.is_success, removed.text
    assert client.get(detail, headers=headers).json()["opens_as_file"] is False


def test_move_rejects_same_collection_and_unknown_target(seeded_app):
    tok = seeded_app["admin_token"]
    col = _folder(seeded_app, "Reject Folder", tok)
    fid = _files(seeded_app, col["id"], tok)[0]["file_id"]
    c = seeded_app["client"]

    r = c.post(
        f"/api/collections/{col['id']}/files/{fid}/move", json={"target_collection_id": col["id"]}, headers=_auth(tok)
    )
    assert r.status_code == 400
    assert r.json()["detail"] == "same_collection"

    r = c.post(
        f"/api/collections/{col['id']}/files/{fid}/move", json={"target_collection_id": "col_nope"}, headers=_auth(tok)
    )
    assert r.status_code == 404
    assert r.json()["detail"] == "target_not_found"


def test_move_requires_access_to_the_target(seeded_app):
    """Both ends are gated — a caller can't push a file into a collection they
    can't reach (and gets 404, never a hint that it exists)."""
    admin, analyst = seeded_app["admin_token"], seeded_app["analyst_token"]
    mine = _folder(seeded_app, "Analyst Folder", analyst)
    theirs = _collection(seeded_app, "Admin Only", admin)
    fid = _files(seeded_app, mine["id"], analyst)[0]["file_id"]

    r = seeded_app["client"].post(
        f"/api/collections/{mine['id']}/files/{fid}/move",
        json={"target_collection_id": theirs["id"]},
        headers=_auth(analyst),
    )
    assert r.status_code == 404
    assert r.json()["detail"] == "target_not_found"


# ---------------------------------------------------------------------------
# Drop one file on another: propose a new collection
# ---------------------------------------------------------------------------
