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
import pytest

import io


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




















def test_nested_files_use_the_plain_row_with_a_connector(seeded_app):
    """Nesting is carried by indentation + a connector rail, not a tinted band:
    a child row is the same white row as any other, and the last child is marked
    so its rail can stop at the elbow.

    Child rows are never pre-rendered on the index (round 2 of the incident
    fix) — they are fetched lazily from `/library/{slug}/peek` the first time
    the reader expands the folder, so that is what this asserts against."""
    import re

    tok = seeded_app["admin_token"]
    col = _folder(seeded_app, "Connector Folder", tok, names=("c1.md", "c2.md"))

    text = seeded_app["client"].get(f"/library/{col['slug']}/peek", headers=_auth(tok)).text
    kids = re.findall(r'<tr class="lib-row lib-row--file lib-row--child[^"]*"', text)
    assert len(kids) >= 2
    assert any("lib-row--lastchild" in k for k in kids), "last child not marked"
    # Exactly one last-child per folder.
    assert sum(1 for k in kids if "lib-row--lastchild" in k) == 1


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
    from pathlib import Path

    from app.services.artefact_access import VISIBILITY_LABELS

    assert VISIBILITY_LABELS == {
        "private": "Private",
        "shared": "Specific groups",
        # "Everyone", never "Workspace": `workspace` is the internal key, and the
        # product calls that scope the organization everywhere it addresses a user.
        "workspace": "Everyone",
    }

    library = Path("app/web/templates/library.html").read_text(encoding="utf-8")
    # The competing card-side maps are gone for good.
    assert "ACCESS_LABEL" not in library
    assert "ACCESS_TITLE" not in library
    # The card reads the server's word off the row…
    assert "row.dataset.sharing" in library
    # …and a saved share change refreshes that attribute, or the card (and the
    # Sharing column's sort, which reads the same attribute) would go stale.
    upd = library.split("function updateRowVisibility(", 1)[1].split("\n  }", 1)[0]
    assert "row.dataset.sharing = label" in upd




# ---------------------------------------------------------------------------
# Per-file detail page + per-file sharing
# ---------------------------------------------------------------------------


def test_file_detail_404s_for_wrong_collection_and_unknown_file(seeded_app):
    tok = seeded_app["admin_token"]
    col = _folder(seeded_app, "Guard Folder", tok)
    other = _folder(seeded_app, "Other Folder", tok)
    fid = _files(seeded_app, col["id"], tok)[0]["file_id"]

    c = seeded_app["client"]
    assert c.get(f"/library/{other['slug']}/f/{fid}", headers=_auth(tok)).status_code == 404
    assert c.get(f"/library/{col['slug']}/f/cf_nope", headers=_auth(tok)).status_code == 404
    # Someone with no access to the parent gets 404, not 403.
    assert c.get(f"/library/{col['slug']}/f/{fid}", headers=_auth(seeded_app["analyst_token"])).status_code == 404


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
    # The folder itself is untouched.
    assert c.get(f"/api/sharing/collection/{col['id']}", headers=_auth(tok)).json()["visibility"] == "private"
    # And the Library shows the file's own state — on its peek row, fetched
    # lazily on expand rather than pre-rendered on the index (round 2 of the
    # incident fix: a folder's files are never listed at index-render time).
    text = c.get(f"/library/{col['slug']}/peek", headers=_auth(tok)).text
    assert 'data-share-type="corpus_file"' in text


def test_sharing_badge_is_a_read_out_when_the_caller_cannot_reshare(seeded_app, monkeypatch):
    """A badge that opens a dialog whose save would 404 is worse than a plain
    read-out, so the control is only rendered for a caller who owns the item.
    An admin-owned collection granted to the analyst's group is readable by
    them — and re-shareable by nobody but its owner."""
    import re

    monkeypatch.setenv("AGNES_INSTANCE_THEME", "paper")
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

    text = seeded_app["client"].get(f"/_legacy/library/{col['slug']}", headers=_auth(seeded_app["analyst_token"])).text
    # A plain read-out (`<span>`), not the control (`<button>`) — matched on the
    # markup, since the scaffold's stylesheet always carries the editable rule.
    chip = re.search(r'<(span|button)[^>]*class="detail-vis[^"]*"', text)
    assert chip, "the reader still learns who can see this"
    assert chip.group(1) == "span"
    assert "detail-vis--editable" not in chip.group(0)
    assert "data-share-open" not in text
    # Nothing to open, so the dialog is not shipped either.
    assert "js/components/share_dialog.js" not in text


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








