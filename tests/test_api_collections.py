"""Tests for /api/collections — Collections Slice 2 (Upload).

Covers:
- Admin creates a collection (201); non-admin gets 403.
- Unauthenticated request gets 401.
- Admin GET list returns the collection; non-member analyst gets empty list.
- RBAC-granted member can GET collection detail; non-member gets 403.
- Member uploads a tier1 file → 200, processing_status='pending'.
- Member uploads a .dwg file → 422, processing_status='rejected'.
- Non-member file upload → 403.
- GET /files for collection lists the uploaded file with correct status.
- Admin soft-deletes collection → 204; then 404 on GET.
"""

from __future__ import annotations

import asyncio
import io
import re
import threading
from datetime import UTC

import httpx
import pytest

import app.api.collections as collections_api
from src.db import get_system_db
from tests._wait import wait_until


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _seed_everyone_membership(user_id: str) -> None:
    """Put ``user_id`` in Everyone so an Everyone-scoped grant reaches them.

    Membership is never implicit (see ``_seed_collection_grant``), and the
    fixture only seeds the admin's — so a test that shares *to* Everyone and
    then reads *as* the analyst has to add the row itself.
    """
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    conn = get_system_db()
    grp = UserGroupsRepository(conn).get_by_name("Everyone")
    assert grp, "Everyone group must be seeded"
    members = UserGroupMembersRepository(conn)
    if grp["id"] not in set(members.list_groups_for_user(user_id)):
        members.add_member(user_id, grp["id"], source="system_seed")
    conn.close()


def _seed_collection_grant(corpus_id: str, user_id: str) -> None:
    """Give ``user_id`` access to the collection.

    Group membership is no longer implicit — ``_user_group_ids``
    (app/auth/access.py) returns only concrete ``user_group_members`` rows, so
    a user is in Everyone only if a real membership row exists (in production
    that row comes from google_sync/system_seed). The seeded_app fixture only
    seeds the admin's membership, so we must add ``user_id`` to Everyone here
    before the Everyone→collection grant has any effect.
    """
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    conn = get_system_db()
    groups = UserGroupsRepository(conn)
    grp = groups.get_by_name("Everyone")
    assert grp, "Everyone group must be seeded"
    members = UserGroupMembersRepository(conn)
    if grp["id"] not in set(members.list_groups_for_user(user_id)):
        members.add_member(user_id, grp["id"], source="system_seed")
    grants = ResourceGrantsRepository(conn)
    if not grants.has_grant([grp["id"]], "collection", corpus_id):
        grants.create(
            group_id=grp["id"],
            resource_type="collection",
            resource_id=corpus_id,
            assigned_by="test",
        )
    conn.close()


def _seed_files_direct(
    corpus_id: str,
    filenames: list[str],
    *,
    status: str = "indexed",
    path_prefix: str | None = None,
) -> list[str]:
    """Insert ``corpus_files`` rows directly through the repo factory,
    bypassing upload/ingest — fast seeding for pagination/search tests that
    don't care about file bytes or background processing.

    ``add()`` always inserts at ``processing_status='pending'``; ``status``
    is applied afterwards via ``set_status`` (skipped when ``"pending"`` is
    asked for, which is the insert default already).
    """
    from src.repositories import corpus_files_repo

    repo = corpus_files_repo()
    ids = []
    for i, name in enumerate(filenames):
        fid = repo.add(
            corpus_id=corpus_id,
            filename=name,
            sha256=f"sha_{corpus_id}_{i}",
            file_type="text/plain",
            size_bytes=10,
            storage_path=None,
            path=f"{path_prefix}/{name}" if path_prefix else None,
        )
        if status != "pending":
            repo.set_status(fid, status=status)
        ids.append(fid)
    return ids


class TestCreateCollection:
    def test_admin_creates_collection(self, seeded_app):
        c = seeded_app["client"]
        resp = c.post(
            "/api/collections",
            json={"name": "Test Corp", "description": "test corpus"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert "id" in body
        assert body["name"] == "Test Corp"
        assert body["id"].startswith("col_")

    def test_any_user_creates_private_upload(self, seeded_app):
        # Uploads are private per-user resources: any authenticated user can
        # create their own (owned by them), not just admins.
        c = seeded_app["client"]
        resp = c.post(
            "/api/collections",
            json={"name": "My Private Upload"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["name"] == "My Private Upload"
        assert body["id"].startswith("col_")

    def test_owner_accesses_own_upload_without_grant(self, seeded_app):
        # The creator can read/manage their own upload with no resource_grant —
        # ownership is access. A different non-member still gets 404/403.
        c = seeded_app["client"]
        created = c.post(
            "/api/collections",
            json={"name": "Owner Only"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert created.status_code == 201, created.text
        cid = created.json()["id"]
        # Owner reads it back without any grant.
        own = c.get(f"/api/collections/{cid}", headers=_auth(seeded_app["analyst_token"]))
        assert own.status_code == 200, own.text
        # It does NOT leak into another user's list (privacy).
        # (admin still sees everything via god-mode; that's covered elsewhere.)

    def test_unauthenticated_create_returns_401(self, seeded_app):
        c = seeded_app["client"]
        resp = c.post("/api/collections", json={"name": "Anon"})
        assert resp.status_code == 401

    def test_slug_collision_returns_409(self, seeded_app):
        c = seeded_app["client"]
        c.post(
            "/api/collections",
            json={"name": "Dupe", "slug": "dupe-slug"},
            headers=_auth(seeded_app["admin_token"]),
        )
        resp = c.post(
            "/api/collections",
            json={"name": "Dupe Again", "slug": "dupe-slug"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 409

    def test_auto_slug_generated_from_name(self, seeded_app):
        c = seeded_app["client"]
        resp = c.post(
            "/api/collections",
            json={"name": "My Auto Slug Collection"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 201
        body = resp.json()
        assert "slug" in body
        assert body["slug"]  # non-empty

    def test_whitespace_only_slug_falls_back_to_auto_slug(self, seeded_app):
        # A whitespace-only explicit slug is truthy; it must not survive as an
        # empty slug (unreachable via /library/{slug} + bogus 409 collisions).
        c = seeded_app["client"]
        resp = c.post(
            "/api/collections",
            json={"name": "Whitespace Slug", "slug": "   "},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 201, resp.text
        slug = resp.json()["slug"]
        assert slug.strip()  # non-empty, non-whitespace
        assert slug == "whitespace-slug"

    def test_explicit_slug_normalised_to_url_safe(self, seeded_app):
        # An admin-provided slug with URL-unsafe chars must be normalised so it
        # resolves via /library/{slug} (path params don't consume "/").
        c = seeded_app["client"]
        resp = c.post(
            "/api/collections",
            json={"name": "Has Slashes", "slug": "my/collection path"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 201, resp.text
        assert resp.json()["slug"] == "my-collection-path"

    def test_auto_slug_no_trailing_hyphen_after_truncation(self):
        # The [:100] cap runs after strip("-"); a name whose 100th char lands on
        # a word boundary would otherwise leave a trailing hyphen.
        from app.api.collections import _auto_slug

        slug = _auto_slug("a" * 99 + " " + "b" * 50)
        assert len(slug) <= 100
        assert not slug.endswith("-")
        assert slug == "a" * 99


class TestListCollections:
    def test_list_enumerates_corpora_once(self, seeded_app, monkeypatch):
        """Regression: N+1 collapse — the handler must enumerate the corpora
        exactly once per request (previously once inside
        ``_accessible_corpus_ids`` and once more in the handler).

        Counts *both* enumerating methods rather than one by name: the handler
        reads ``list_all()`` (``list()`` defaults to ``limit=200``, which
        truncated the listing), and a future second enumeration through either
        method is the regression this guards.
        """
        import app.api.collections as collections_mod
        from src.repositories import file_corpora_repo as real_file_corpora_repo

        calls = {"n": 0}
        real_repo = real_file_corpora_repo()
        real_list, real_list_all = real_repo.list, real_repo.list_all

        def counting_list(**kwargs):
            calls["n"] += 1
            return real_list(**kwargs)

        def counting_list_all():
            calls["n"] += 1
            return real_list_all()

        monkeypatch.setattr(real_repo, "list", counting_list)
        monkeypatch.setattr(real_repo, "list_all", counting_list_all)
        monkeypatch.setattr(collections_mod, "file_corpora_repo", lambda: real_repo)

        c = seeded_app["client"]
        resp = c.get("/api/collections", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200
        assert calls["n"] == 1, f"expected the corpora enumerated once, got {calls['n']}"

    def test_admin_sees_all_collections(self, seeded_app):
        c = seeded_app["client"]
        analysts = c.post(
            "/api/collections",
            json={"name": "Visible Col"},
            headers=_auth(seeded_app["analyst_token"]),
        ).json()["id"]
        resp = c.get("/api/collections", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200
        ids = [col["id"] for col in resp.json()["items"]]
        assert analysts in ids

    def test_non_member_analyst_sees_empty_list(self, seeded_app):
        """Analyst with no grants sees zero collections (fail-closed)."""
        c = seeded_app["client"]
        c.post(
            "/api/collections",
            json={"name": "Hidden"},
            headers=_auth(seeded_app["admin_token"]),
        )
        resp = c.get("/api/collections", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200
        # analyst1 has no grant — list must be empty (RBAC-filtered)
        assert resp.json()["items"] == []

    def test_granted_member_sees_collection(self, seeded_app):
        c = seeded_app["client"]
        create_resp = c.post(
            "/api/collections",
            json={"name": "Granted Col"},
            headers=_auth(seeded_app["admin_token"]),
        )
        corpus_id = create_resp.json()["id"]
        _seed_collection_grant(corpus_id, "analyst1")

        resp = c.get("/api/collections", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200
        ids = [col["id"] for col in resp.json()["items"]]
        assert corpus_id in ids

    def test_unauthenticated_list_returns_401(self, seeded_app):
        resp = seeded_app["client"].get("/api/collections")
        assert resp.status_code == 401


class TestGetCollection:
    def test_admin_gets_collection_detail(self, seeded_app):
        c = seeded_app["client"]
        cr = c.post(
            "/api/collections",
            json={"name": "Detail Test"},
            headers=_auth(seeded_app["admin_token"]),
        )
        corpus_id = cr.json()["id"]
        resp = c.get(
            f"/api/collections/{corpus_id}",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["id"] == corpus_id
        assert "files" in body

    def test_non_member_gets_403(self, seeded_app):
        c = seeded_app["client"]
        cr = c.post(
            "/api/collections",
            json={"name": "Members Only"},
            headers=_auth(seeded_app["admin_token"]),
        )
        corpus_id = cr.json()["id"]
        resp = c.get(
            f"/api/collections/{corpus_id}",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 403

    def test_granted_member_gets_detail(self, seeded_app):
        c = seeded_app["client"]
        cr = c.post(
            "/api/collections",
            json={"name": "Member Detail"},
            headers=_auth(seeded_app["admin_token"]),
        )
        corpus_id = cr.json()["id"]
        _seed_collection_grant(corpus_id, "analyst1")

        resp = c.get(
            f"/api/collections/{corpus_id}",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200
        assert resp.json()["id"] == corpus_id

    def test_missing_collection_returns_404(self, seeded_app):
        resp = seeded_app["client"].get(
            "/api/collections/col_doesnotexist",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 404


class TestUpdateCollection:
    """PATCH /api/collections/{id} — the editable metadata (name, slug,
    description). Owner-or-admin, deliberately NOT every grant-holder: a
    grant conveys reading, and renaming somebody's collection out from under
    them is not a read."""

    def _own(self, seeded_app, name="Analyst Upload", description=None):
        """A collection OWNED by the analyst (created with their own token)."""
        c = seeded_app["client"]
        body = {"name": name}
        if description is not None:
            body["description"] = description
        cr = c.post("/api/collections", json=body, headers=_auth(seeded_app["analyst_token"]))
        assert cr.status_code == 201, cr.text
        return cr.json()["id"]

    def test_owner_renames_own_collection(self, seeded_app):
        c = seeded_app["client"]
        cid = self._own(seeded_app, name="Old Name")
        resp = c.patch(
            f"/api/collections/{cid}",
            json={"name": "Q3 Supplier Contracts"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["name"] == "Q3 Supplier Contracts"
        # …and it stuck.
        reread = c.get(f"/api/collections/{cid}", headers=_auth(seeded_app["analyst_token"])).json()
        assert reread["name"] == "Q3 Supplier Contracts"

    def test_rename_does_not_move_the_slug(self, seeded_app):
        """The slug is this collection's URL. Re-deriving it from a new name
        would break every /library/{slug} link already handed out, so a rename
        alone leaves it alone."""
        c = seeded_app["client"]
        cid = self._own(seeded_app, name="Keeps Its Url")
        before = c.get(f"/api/collections/{cid}", headers=_auth(seeded_app["analyst_token"])).json()["slug"]
        resp = c.patch(
            f"/api/collections/{cid}",
            json={"name": "Totally Different"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["slug"] == before

    def test_admin_may_edit_someone_elses_collection(self, seeded_app):
        c = seeded_app["client"]
        cid = self._own(seeded_app, name="Analyst Owned")
        resp = c.patch(
            f"/api/collections/{cid}",
            json={"description": "Curated by an admin."},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["description"] == "Curated by an admin."

    def test_a_mere_grant_holder_gets_403(self, seeded_app):
        """The regression this gate exists for: read access is not write
        access. The caller here can open the collection and search it."""
        c = seeded_app["client"]
        cr = c.post(
            "/api/collections",
            json={"name": "Shared Not Owned"},
            headers=_auth(seeded_app["admin_token"]),
        )
        cid = cr.json()["id"]
        _seed_collection_grant(cid, "analyst1")
        # Precondition: the grant really does convey reading.
        assert c.get(f"/api/collections/{cid}", headers=_auth(seeded_app["analyst_token"])).status_code == 200
        resp = c.patch(
            f"/api/collections/{cid}",
            json={"name": "Renamed By A Grantee"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 403
        assert resp.json()["detail"] == "collection_not_owned"

    @pytest.mark.parametrize(
        "description",
        [pytest.param(None, id="null"), pytest.param("   ", id="whitespace")],
    )
    def test_blank_description_clears_it(self, seeded_app, description):
        c = seeded_app["client"]
        cid = self._own(seeded_app, name="Has Desc", description="something")
        resp = c.patch(
            f"/api/collections/{cid}",
            json={"description": description},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["description"] is None

    def test_omitted_description_survives_a_rename(self, seeded_app):
        c = seeded_app["client"]
        cid = self._own(seeded_app, name="Keep Desc", description="keep me")
        resp = c.patch(
            f"/api/collections/{cid}",
            json={"name": "Renamed Only"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["description"] == "keep me"

    def test_slug_is_normalised(self, seeded_app):
        c = seeded_app["client"]
        cid = self._own(seeded_app, name="Slug Patch")
        resp = c.patch(
            f"/api/collections/{cid}",
            json={"slug": "My New Slug!"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["slug"] == "my-new-slug"

    def test_slug_collision_is_409(self, seeded_app):
        c = seeded_app["client"]
        first = self._own(seeded_app, name="Slug Taken")
        taken = c.get(f"/api/collections/{first}", headers=_auth(seeded_app["analyst_token"])).json()["slug"]
        second = self._own(seeded_app, name="Wants That Slug")
        resp = c.patch(
            f"/api/collections/{second}",
            json={"slug": taken},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 409
        assert resp.json()["detail"].startswith("collection_slug_conflict:")

    def test_no_known_field_is_400(self, seeded_app):
        """A client that meant to change something and named nothing has a
        bug; answering 200 would hide it."""
        c = seeded_app["client"]
        cid = self._own(seeded_app, name="Nothing To Do")
        for body in ({}, {"origin": "generated"}):
            resp = c.patch(
                f"/api/collections/{cid}",
                json=body,
                headers=_auth(seeded_app["analyst_token"]),
            )
            assert resp.status_code == 400, resp.text
            assert "collection_nothing_to_update" in resp.json()["detail"]

    def test_a_collection_cannot_be_left_nameless(self, seeded_app):
        c = seeded_app["client"]
        cid = self._own(seeded_app, name="Named")
        blank = c.patch(
            f"/api/collections/{cid}",
            json={"name": "   "},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert blank.status_code == 400
        assert "collection_name_empty" in blank.json()["detail"]
        # An explicit null is the same mistake in JSON clothing.
        nulled = c.patch(
            f"/api/collections/{cid}",
            json={"name": None},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert nulled.status_code == 400

    def test_missing_collection_is_404(self, seeded_app):
        resp = seeded_app["client"].patch(
            "/api/collections/col_does_not_exist",
            json={"name": "Ghost"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 404

    def test_deleted_collection_is_404(self, seeded_app):
        c = seeded_app["client"]
        cid = self._own(seeded_app, name="Deleted Then Edited")
        assert c.delete(f"/api/collections/{cid}", headers=_auth(seeded_app["analyst_token"])).status_code == 204
        resp = c.patch(
            f"/api/collections/{cid}",
            json={"name": "Resurrected"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 404

    def test_unauthenticated_is_401(self, seeded_app):
        resp = seeded_app["client"].patch("/api/collections/col_x", json={"name": "N"})
        assert resp.status_code == 401


class TestDeleteCollection:
    def test_admin_soft_deletes(self, seeded_app):
        c = seeded_app["client"]
        cr = c.post(
            "/api/collections",
            json={"name": "To Delete"},
            headers=_auth(seeded_app["admin_token"]),
        )
        corpus_id = cr.json()["id"]
        del_resp = c.delete(
            f"/api/collections/{corpus_id}",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert del_resp.status_code == 204
        # Subsequent GET returns 404
        get_resp = c.get(
            f"/api/collections/{corpus_id}",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert get_resp.status_code == 404

    def test_non_reader_delete_returns_404(self, seeded_app):
        c = seeded_app["client"]
        cr = c.post(
            "/api/collections",
            json={"name": "Protected"},
            headers=_auth(seeded_app["admin_token"]),
        )
        corpus_id = cr.json()["id"]
        resp = c.delete(
            f"/api/collections/{corpus_id}",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 404


class TestFileUpload:
    def _create_and_grant(self, seeded_app, name: str = "Upload Target"):
        c = seeded_app["client"]
        cr = c.post(
            "/api/collections",
            json={"name": name},
            headers=_auth(seeded_app["analyst_token"]),
        )
        corpus_id = cr.json()["id"]
        _seed_collection_grant(corpus_id, "analyst1")
        return corpus_id

    def test_member_uploads_tier1_file(self, seeded_app):
        c = seeded_app["client"]
        corpus_id = self._create_and_grant(seeded_app, "Tier1 Upload")

        resp = c.post(
            f"/api/collections/{corpus_id}/files",
            files={"files": ("notes.txt", io.BytesIO(b"hello world"), "text/plain")},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 201, resp.text
        results = resp.json()
        assert len(results) == 1
        assert results[0]["processing_status"] == "pending"
        assert results[0]["filename"] == "notes.txt"
        assert "file_id" in results[0]

    def test_upload_triggers_background_ingestion(self, seeded_app):
        """A tabular upload kicks off ingestion; a follow-up GET shows it
        indexed (TestClient runs BackgroundTasks before the POST returns)."""
        c = seeded_app["client"]
        corpus_id = self._create_and_grant(seeded_app, "Ingest Trigger")
        up = c.post(
            f"/api/collections/{corpus_id}/files",
            files={"files": ("metrics.csv", io.BytesIO(b"a,b\n1,2\n3,4\n"), "text/csv")},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert up.status_code == 201, up.text
        listing = c.get(
            f"/api/collections/{corpus_id}/files",
            headers=_auth(seeded_app["analyst_token"]),
        )
        files = listing.json()["files"]
        assert files[0]["processing_status"] == "indexed"
        assert files[0]["processing_detail"]["kind"] == "tabular"

    def test_member_uploads_unsupported_type_returns_422_rejected(self, seeded_app):
        """DWG file → 422 response but file row persisted with status='rejected'."""
        c = seeded_app["client"]
        corpus_id = self._create_and_grant(seeded_app, "Reject Upload")

        resp = c.post(
            f"/api/collections/{corpus_id}/files",
            files={"files": ("blueprint.dwg", io.BytesIO(b"binary data"), "application/octet-stream")},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 422, resp.text
        results = resp.json()
        assert len(results) == 1
        assert results[0]["processing_status"] == "rejected"
        assert results[0]["filename"] == "blueprint.dwg"

    def test_non_member_upload_returns_403(self, seeded_app):
        c = seeded_app["client"]
        cr = c.post(
            "/api/collections",
            json={"name": "No Access"},
            headers=_auth(seeded_app["admin_token"]),
        )
        corpus_id = cr.json()["id"]
        # analyst1 has NO grant on this collection
        resp = c.post(
            f"/api/collections/{corpus_id}/files",
            files={"files": ("doc.pdf", io.BytesIO(b"pdf bytes"), "application/pdf")},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 403

    def test_unauthenticated_upload_returns_401(self, seeded_app):
        c = seeded_app["client"]
        cr = c.post(
            "/api/collections",
            json={"name": "Anon Upload"},
            headers=_auth(seeded_app["admin_token"]),
        )
        corpus_id = cr.json()["id"]
        resp = c.post(
            f"/api/collections/{corpus_id}/files",
            files={"files": ("doc.txt", io.BytesIO(b"data"), "text/plain")},
        )
        assert resp.status_code == 401

    def test_mixed_upload_returns_422_with_all_results(self, seeded_app):
        """One valid + one rejected file in a single multipart request."""
        c = seeded_app["client"]
        corpus_id = self._create_and_grant(seeded_app, "Mixed Upload")

        resp = c.post(
            f"/api/collections/{corpus_id}/files",
            files=[
                ("files", ("valid.pdf", io.BytesIO(b"pdf content"), "application/pdf")),
                ("files", ("bad.exe", io.BytesIO(b"exe bytes"), "application/octet-stream")),
            ],
            headers=_auth(seeded_app["analyst_token"]),
        )
        # Any rejected file → 422 for the whole request
        assert resp.status_code == 422
        results = resp.json()
        assert len(results) == 2
        statuses = {r["filename"]: r["processing_status"] for r in results}
        assert statuses["valid.pdf"] == "pending"
        assert statuses["bad.exe"] == "rejected"


class TestListFiles:
    def test_member_lists_uploaded_files(self, seeded_app):
        c = seeded_app["client"]
        cr = c.post(
            "/api/collections",
            json={"name": "List Files"},
            headers=_auth(seeded_app["admin_token"]),
        )
        corpus_id = cr.json()["id"]
        _seed_collection_grant(corpus_id, "analyst1")

        # Upload a file first
        c.post(
            f"/api/collections/{corpus_id}/files",
            files={"files": ("data.csv", io.BytesIO(b"a,b\n1,2"), "text/csv")},
            headers=_auth(seeded_app["admin_token"]),
        )

        resp = c.get(
            f"/api/collections/{corpus_id}/files",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200
        files = resp.json()["files"]
        assert len(files) >= 1
        assert any(f["filename"] == "data.csv" for f in files)

    def test_non_member_list_files_returns_403(self, seeded_app):
        c = seeded_app["client"]
        cr = c.post(
            "/api/collections",
            json={"name": "File List Guard"},
            headers=_auth(seeded_app["admin_token"]),
        )
        corpus_id = cr.json()["id"]
        resp = c.get(
            f"/api/collections/{corpus_id}/files",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 403


def _admin_stack_pat() -> str:
    import hashlib
    import uuid

    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    jwt_token = create_access_token(user_id="admin1", email="admin@test.com", token_id=token_id, typ="pat")
    access_token_repo().create(
        id=token_id,
        user_id="admin1",
        name="stack-surface-pat",
        token_hash=hashlib.sha256(jwt_token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        surface="stack",
    )
    return jwt_token


class TestNarrowedAdminCredential:
    def test_stack_surface_admin_cannot_read_another_persons_private_upload(self, seeded_app):
        c = seeded_app["client"]
        analyst = _auth(seeded_app["analyst_token"])
        cid = c.post("/api/collections", json={"name": "Analyst Private"}, headers=analyst).json()["id"]
        up = c.post(
            f"/api/collections/{cid}/files",
            files={"files": ("private.csv", io.BytesIO(b"id,secret\n1,analyst-private-value\n"), "text/csv")},
            headers=analyst,
        )
        assert up.status_code == 201, up.text
        fid = up.json()[0]["file_id"]

        stack = _auth(_admin_stack_pat())
        listed = c.get("/api/collections", headers=stack)
        assert listed.status_code == 200
        assert cid not in {x["id"] for x in listed.json()["items"]}
        assert c.get(f"/api/collections/{cid}", headers=stack).status_code == 403
        assert c.get(f"/api/collections/{cid}/files", headers=stack).status_code == 403
        preview = c.get(f"/api/collections/{cid}/files/{fid}/preview", headers=stack)
        assert preview.status_code == 404
        raw = c.get(f"/api/collections/{cid}/files/{fid}/raw", headers=stack)
        assert raw.status_code == 404
        assert b"analyst-private-value" not in raw.content

        assert c.patch(f"/api/collections/{cid}", json={"name": "Renamed"}, headers=stack).status_code == 404
        assert c.delete(f"/api/collections/{cid}", headers=stack).status_code == 404

        full = _auth(seeded_app["admin_token"])
        assert cid in {x["id"] for x in c.get("/api/collections", headers=full).json()["items"]}
        assert c.get(f"/api/collections/{cid}/files/{fid}/raw", headers=full).status_code == 404

    def test_stack_surface_admin_keeps_own_upload(self, seeded_app):
        c = seeded_app["client"]
        stack = _auth(_admin_stack_pat())
        cid = c.post("/api/collections", json={"name": "Admin Own Upload"}, headers=stack).json()["id"]
        assert cid in {x["id"] for x in c.get("/api/collections", headers=stack).json()["items"]}
        assert c.get(f"/api/collections/{cid}", headers=stack).status_code == 200

    def test_stack_surface_admin_gets_no_admin_controls_on_a_granted_collection(self, seeded_app):
        from app.resource_types import ResourceType
        from src.repositories import file_corpora_repo, resource_grants_repo, user_group_members_repo, user_groups_repo

        c = seeded_app["client"]
        cid = file_corpora_repo().create(
            name="Analyst Granted", slug="analyst-granted", description=None, created_by="analyst1"
        )
        group = user_groups_repo().create(name="Granted Readers", description="test", created_by="test")
        user_group_members_repo().add_member(user_id="admin1", group_id=group["id"], source="admin", added_by="test")
        resource_grants_repo().create(
            group_id=group["id"], resource_type=ResourceType.COLLECTION.value, resource_id=cid, assigned_by="test"
        )

        narrowed = c.get("/api/library/collections/analyst-granted", headers=_auth(_admin_stack_pat()))
        assert narrowed.status_code == 200, narrowed.text
        body = narrowed.json()
        assert (body["can_share"], body["can_manage"], body["is_admin"]) == (False, False, False)

        full = c.get("/api/library/collections/analyst-granted", headers=_auth(seeded_app["admin_token"])).json()
        assert (full["can_share"], full["can_manage"], full["is_admin"]) == (True, True, True)

    def test_sandbox_prompt_names_only_the_collections_the_sandbox_credential_reaches(self, seeded_app):
        from app.chat.workspace_prompt import render_sandbox_workspace_prompt
        from src.repositories import file_corpora_repo

        file_corpora_repo().create(
            name="Zephyr Analyst Private", slug="zephyr-analyst-private", description=None, created_by="analyst1"
        )
        file_corpora_repo().create(
            name="Quokka Admin Own", slug="quokka-admin-own", description=None, created_by="admin1"
        )

        prompt = render_sandbox_workspace_prompt("admin@test.com", server_url="http://agnes.test")
        assert prompt is not None
        assert "Quokka Admin Own" in prompt
        assert "Zephyr Analyst Private" not in prompt

    def test_stack_surface_admin_access_lists_omit_another_persons_private_collection(self, seeded_app):
        c = seeded_app["client"]
        analyst = _auth(seeded_app["analyst_token"])
        cid = c.post("/api/collections", json={"name": "Zephyr Hidden"}, headers=analyst).json()["id"]
        up = c.post(
            f"/api/collections/{cid}/files",
            files={"files": ("zephyr-hidden.csv", io.BytesIO(b"id\n1\n"), "text/csv")},
            headers=analyst,
        )
        assert up.status_code == 201, up.text
        fid = up.json()[0]["file_id"]

        def listed(headers):
            cols = c.get("/api/admin/access/resources/collection/search?q=Zephyr", headers=headers).json()
            files = c.get("/api/admin/access/resources/corpus_file/search?q=zephyr-hidden", headers=headers).json()
            overview = c.get("/api/admin/access-overview", headers=headers).json()
            blocks = {r["type_key"]: r["blocks"] for r in overview["resources"]}
            overview_ids = {
                item["resource_id"]
                for key in ("collection", "corpus_file")
                for block in blocks.get(key, [])
                for item in block["items"]
            }
            return (
                cid in {x["resource_id"] for x in cols},
                fid in {x["resource_id"] for x in files},
                cid in overview_ids,
                fid in overview_ids,
            )

        assert listed(_auth(_admin_stack_pat())) == (False, False, False, False)
        assert listed(_auth(seeded_app["admin_token"])) == (True, False, True, False)


class TestDeleteFile:
    def test_reader_member_cannot_change_files(self, seeded_app):
        c = seeded_app["client"]
        cr = c.post(
            "/api/collections",
            json={"name": "File Del"},
            headers=_auth(seeded_app["admin_token"]),
        )
        corpus_id = cr.json()["id"]
        _seed_collection_grant(corpus_id, "analyst1")
        upload_resp = c.post(
            f"/api/collections/{corpus_id}/files",
            files={"files": ("to_del.txt", io.BytesIO(b"bye"), "text/plain")},
            headers=_auth(seeded_app["admin_token"]),
        )
        file_id = upload_resp.json()[0]["file_id"]
        reader = _auth(seeded_app["analyst_token"])

        assert c.get(f"/api/collections/{corpus_id}/files", headers=reader).status_code == 200
        refused = [
            c.post(
                f"/api/collections/{corpus_id}/files",
                files={"files": ("to_del.txt", io.BytesIO(b"replaced"), "text/plain")},
                headers=reader,
            ),
            c.delete(f"/api/collections/{corpus_id}/files/{file_id}", headers=reader),
            c.post(f"/api/collections/{corpus_id}/files/{file_id}/reingest", json={}, headers=reader),
        ]
        for resp in refused:
            assert resp.status_code == 403, resp.text
            assert resp.json()["detail"]["reason"] == "collection_edit_required"

        del_resp = c.delete(
            f"/api/collections/{corpus_id}/files/{file_id}",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert del_resp.status_code == 204

    def test_non_member_file_delete_returns_403(self, seeded_app):
        c = seeded_app["client"]
        cr = c.post(
            "/api/collections",
            json={"name": "File Del Guard"},
            headers=_auth(seeded_app["admin_token"]),
        )
        corpus_id = cr.json()["id"]
        resp = c.delete(
            f"/api/collections/{corpus_id}/files/cf_fakeid",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 403


def test_list_collections_session_principal_filters_without_crash(seeded_app):
    """Regression: an ``AgentPrincipal`` caller must not crash on
    ``user['id']`` (it is not subscriptable) and must be RBAC-filtered to its
    intersection — not see every collection.
    """

    from fastapi import Response

    from app.api.collections import list_collections
    from app.auth.session_principal import AgentPrincipal
    from src.repositories import file_corpora_repo

    repo = file_corpora_repo()
    granted = repo.create(name="SP Granted", slug="sp-granted", description=None, created_by="admin1")
    other = repo.create(name="SP Other", slug="sp-other", description=None, created_by="admin1")

    principal = AgentPrincipal(
        session_id="chat_sp",
        agent_id="agent-restricted",
        owner_user_id="analyst1",
        owner_email="analyst@test.com",
        intersection={"collection": frozenset({granted})},
    )
    result = list_collections(response=Response(), user=principal)
    ids = {c["id"] for c in result["items"]}
    assert granted in ids
    assert other not in ids


class TestSearch:
    def _seed_corpus_with_chunk(self, seeded_app, name, text, *, grant):
        c = seeded_app["client"]
        cr = c.post(
            "/api/collections",
            json={"name": name},
            headers=_auth(seeded_app["admin_token"]),
        )
        corpus_id = cr.json()["id"]
        if grant:
            _seed_collection_grant(corpus_id, "analyst1")
        from src.repositories import corpus_chunks_repo, corpus_files_repo

        fid = corpus_files_repo().add(
            corpus_id=corpus_id,
            filename="d.txt",
            sha256="s",
            file_type="txt",
            size_bytes=1,
            storage_path="/x",
        )
        corpus_chunks_repo().add_many([{"corpus_id": corpus_id, "file_id": fid, "ordinal": 0, "text": text}])
        return corpus_id

    def test_member_searches_accessible_collection(self, seeded_app):
        c = seeded_app["client"]
        self._seed_corpus_with_chunk(seeded_app, "Searchable", "the magic keyword appears here", grant=True)
        resp = c.get(
            "/api/collections/search",
            params={"q": "magic keyword"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200, resp.text
        results = resp.json()["results"]
        assert any("magic" in (r.get("text") or "") for r in results)
        assert results[0]["filename"] == "d.txt"

    def test_search_results_carry_confidence(self, seeded_app):
        """#756: the calibrated confidence label from retrieval.search()
        must pass through the API response unchanged."""
        c = seeded_app["client"]
        self._seed_corpus_with_chunk(seeded_app, "Confident", "the magic keyword appears here", grant=True)
        resp = c.get(
            "/api/collections/search",
            params={"q": "magic keyword"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200, resp.text
        results = resp.json()["results"]
        assert results
        assert results[0]["confidence"] in ("high", "medium", "low")

    def test_search_response_labels_lexical_only_retrieval(self, seeded_app, monkeypatch):
        """#898: without the embeddings extra the ranking silently degrades to
        lexical-only — the response must say so instead of leaving clients to
        read server logs."""
        from src.ingest import retrieval

        monkeypatch.setattr(retrieval, "embedding_capability", lambda: False)
        c = seeded_app["client"]
        self._seed_corpus_with_chunk(seeded_app, "Degraded", "the magic keyword appears here", grant=True)
        resp = c.get(
            "/api/collections/search",
            params={"q": "magic keyword"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["retrieval"] == "lexical_only"

    def test_search_response_labels_hybrid_retrieval(self, seeded_app, monkeypatch):
        """#898: with an embedding model available the response labels the
        ranking as hybrid."""
        from src.ingest import retrieval

        monkeypatch.setattr(retrieval, "embedding_capability", lambda: True)
        # Keep ranking deterministic without a real model — the label reflects
        # capability; the blend handles a None query vector as lexical scores.
        monkeypatch.setattr(retrieval, "embed_query", lambda _q: None)
        c = seeded_app["client"]
        self._seed_corpus_with_chunk(seeded_app, "Hybrid", "the magic keyword appears here", grant=True)
        resp = c.get(
            "/api/collections/search",
            params={"q": "magic keyword"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["retrieval"] == "hybrid"

    def test_search_response_carries_candidates_capped_when_the_bound_is_hit(self, seeded_app, monkeypatch):
        """P0 OOM fix, 2026-09: an additive `candidates_capped: true` on the
        response when the bounded candidate scan hit its configured limit —
        never present (and never `false`) when it did not."""
        from src.ingest import retrieval

        c = seeded_app["client"]
        cid = self._seed_corpus_with_chunk(seeded_app, "CapOne", "widget revenue widget revenue", grant=True)
        from src.repositories import corpus_chunks_repo, corpus_files_repo

        fid2 = corpus_files_repo().add(
            corpus_id=cid, filename="d2.txt", sha256="s2", file_type="txt", size_bytes=1, storage_path="/x"
        )
        corpus_chunks_repo().add_many(
            [{"corpus_id": cid, "file_id": fid2, "ordinal": 0, "text": "widget revenue widget revenue"}]
        )

        monkeypatch.setattr(retrieval, "_max_candidate_chunks", lambda: 1)
        resp = c.get(
            "/api/collections/search",
            params={"q": "widget"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200, resp.text
        assert resp.json().get("candidates_capped") is True

        monkeypatch.setattr(retrieval, "_max_candidate_chunks", lambda: 100)
        resp = c.get(
            "/api/collections/search",
            params={"q": "widget"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200, resp.text
        assert "candidates_capped" not in resp.json()

    def test_search_fail_closed_excludes_ungranted(self, seeded_app):
        c = seeded_app["client"]
        # Collection is NOT granted to analyst1.
        self._seed_corpus_with_chunk(seeded_app, "Private", "the magic keyword appears here", grant=False)
        resp = c.get(
            "/api/collections/search",
            params={"q": "magic keyword"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200, resp.text
        # Fail-closed: an analyst with no grant sees nothing from it.
        assert resp.json()["results"] == []

    def test_admin_search_sees_all(self, seeded_app):
        c = seeded_app["client"]
        self._seed_corpus_with_chunk(seeded_app, "AdminSee", "the magic keyword appears here", grant=False)
        resp = c.get(
            "/api/collections/search",
            params={"q": "magic keyword"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200
        assert any("magic" in (r.get("text") or "") for r in resp.json()["results"])


def test_delete_file_removes_its_chunks(seeded_app):
    """Regression: deleting a file must also remove its corpus_chunks, so they
    don't linger in search results with a null filename."""
    from src.repositories import corpus_chunks_repo, corpus_files_repo

    c = seeded_app["client"]
    cid = c.post("/api/collections", json={"name": "Del Chunks"}, headers=_auth(seeded_app["admin_token"])).json()["id"]
    fid = corpus_files_repo().add(
        corpus_id=cid,
        filename="d.txt",
        sha256="s",
        file_type="txt",
        size_bytes=1,
        storage_path=None,
    )
    corpus_chunks_repo().add_many([{"corpus_id": cid, "file_id": fid, "ordinal": 0, "text": "hello world"}])
    assert len(corpus_chunks_repo().list_for_file(fid)) == 1

    r = c.delete(f"/api/collections/{cid}/files/{fid}", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 204, r.text
    assert corpus_chunks_repo().list_for_file(fid) == []


def test_move_file_rehomes_its_chunks_for_search(seeded_app):
    """Moving a file must carry its body chunks to the target collection.

    Body search scopes candidates on ``corpus_chunks.corpus_id``, not on the
    file row's current collection — so a moved file whose chunks stayed
    behind kept answering under the SOURCE collection: readable to a reader
    granted only the collection the file just left, and invisible under the
    target. Asserted from both sides, and the leak side as a non-admin
    reader who was granted the source only.
    """
    from src.repositories import corpus_chunks_repo, corpus_files_repo

    c = seeded_app["client"]
    admin = _auth(seeded_app["admin_token"])
    src_id = c.post("/api/collections", json={"name": "Move Src Chunks"}, headers=admin).json()["id"]
    dst_id = c.post("/api/collections", json={"name": "Move Dst Chunks"}, headers=admin).json()["id"]
    _seed_collection_grant(src_id, "analyst1")  # the analyst can read the SOURCE only
    fid = corpus_files_repo().add(
        corpus_id=src_id,
        filename="moved.txt",
        sha256="s",
        file_type="txt",
        size_bytes=1,
        storage_path=None,
    )
    corpus_chunks_repo().add_many(
        [{"corpus_id": src_id, "file_id": fid, "ordinal": 0, "text": "the quokka sentence lives here"}]
    )
    # A second file keeps the source alive after the move (a single-file
    # source is soft-deleted, which would take it out of the searchable set
    # and make the source-side assertions below vacuous).
    _seed_files_direct(src_id, ["stays.txt"])

    r = c.post(
        f"/api/collections/{src_id}/files/{fid}/move",
        json={"target_collection_id": dst_id},
        headers=admin,
    )
    assert r.status_code == 200, r.text
    assert r.json()["source_emptied"] is False

    def _hits(token: str, corpus_id: str | None = None) -> list[str]:
        params = {"q": "quokka sentence"}
        if corpus_id:
            params["corpus_id"] = corpus_id
        resp = c.get("/api/collections/search", params=params, headers=_auth(token))
        assert resp.status_code == 200, resp.text
        return [res["file_id"] for res in resp.json()["results"]]

    # Under the target: found. Under the source: gone — for the admin
    # narrowing to it, and for the reader who holds the source grant only.
    assert fid in _hits(seeded_app["admin_token"], dst_id)
    assert fid not in _hits(seeded_app["admin_token"], src_id)
    assert _hits(seeded_app["analyst_token"]) == []
    # And the chunk rows themselves now point at the target.
    assert [ch["corpus_id"] for ch in corpus_chunks_repo().list_for_file(fid)] == [dst_id]


def test_move_file_chunk_failure_leaves_nothing_behind_in_the_source(seeded_app, monkeypatch):
    """A failure re-homing the chunks must never leave the file moved with its
    body still answering under the source.

    The two writes commit separately (different repositories, and on the
    frozen DuckDB backend different connections), so one can land without the
    other. The chunks move FIRST for that reason: a failure then stops the
    move before the file row is touched, so the content is never stranded in
    the collection the caller is taking it OUT of — the exact leak this
    endpoint is being fixed for. The half-done state is also replayable: the
    file row still sits in the source, so the same request retries cleanly.
    """
    from src.repositories import corpus_chunks_repo, corpus_files_repo

    c = seeded_app["client"]
    admin = _auth(seeded_app["admin_token"])
    src_id = c.post("/api/collections", json={"name": "Fail Src"}, headers=admin).json()["id"]
    dst_id = c.post("/api/collections", json={"name": "Fail Dst"}, headers=admin).json()["id"]
    fid = corpus_files_repo().add(
        corpus_id=src_id,
        filename="halfway.txt",
        sha256="s",
        file_type="txt",
        size_bytes=1,
        storage_path=None,
    )
    corpus_chunks_repo().add_many([{"corpus_id": src_id, "file_id": fid, "ordinal": 0, "text": "half moved body"}])

    real_chunks_repo = corpus_chunks_repo
    faulty = {"on": True}

    def _maybe_exploding_chunks_repo():
        repo = real_chunks_repo()
        if not faulty["on"]:
            return repo

        class _Boom:
            def __getattr__(self, name):
                if name == "reassign_file_corpus":
                    raise RuntimeError("simulated chunk re-home failure")
                return getattr(repo, name)

        return _Boom()

    monkeypatch.setattr("app.api.collections.corpus_chunks_repo", _maybe_exploding_chunks_repo)
    with pytest.raises(RuntimeError, match="simulated chunk re-home failure"):
        c.post(
            f"/api/collections/{src_id}/files/{fid}/move",
            json={"target_collection_id": dst_id},
            headers=admin,
        )

    # The file did not move, so its body is not stranded under a collection
    # the file has left — file and chunks are both still in the source.
    assert corpus_files_repo().get(fid)["corpus_id"] == src_id
    assert [ch["corpus_id"] for ch in corpus_chunks_repo().list_for_file(fid)] == [src_id]

    # And the same request replays to completion once the fault clears.
    # (Clearing the fault by flag, not `monkeypatch.undo()` — that would also
    # revert the fixture's own patches and log the caller out.)
    faulty["on"] = False
    r = c.post(
        f"/api/collections/{src_id}/files/{fid}/move",
        json={"target_collection_id": dst_id},
        headers=admin,
    )
    assert r.status_code == 200, r.text
    assert corpus_files_repo().get(fid)["corpus_id"] == dst_id
    assert [ch["corpus_id"] for ch in corpus_chunks_repo().list_for_file(fid)] == [dst_id]


def test_move_file_file_row_failure_puts_the_content_back(seeded_app, monkeypatch):
    """The mirror of the test above: when the FILE-ROW write is the one that
    fails, the already-committed content move is compensated back.

    Re-homing the content first is what keeps a failure from stranding the
    body in the collection the file is leaving, but on its own it left the
    opposite split: content under the target, file still in the source. That
    is the benign direction — the caller has proven access to the target and
    the request replays — but it is still a split nobody asked for, so the
    endpoint undoes it before surfacing the error.
    """
    from src.repositories import corpus_chunks_repo, corpus_files_repo

    c = seeded_app["client"]
    admin = _auth(seeded_app["admin_token"])
    src_id = c.post("/api/collections", json={"name": "Undo Src"}, headers=admin).json()["id"]
    dst_id = c.post("/api/collections", json={"name": "Undo Dst"}, headers=admin).json()["id"]
    fid = corpus_files_repo().add(
        corpus_id=src_id,
        filename="rolled-back.txt",
        sha256="s",
        file_type="txt",
        size_bytes=1,
        storage_path=None,
    )
    corpus_chunks_repo().add_many([{"corpus_id": src_id, "file_id": fid, "ordinal": 0, "text": "rolled back body"}])

    real_files_repo = corpus_files_repo
    faulty = {"on": True}

    def _maybe_exploding_files_repo():
        repo = real_files_repo()
        if not faulty["on"]:
            return repo

        class _Boom:
            def __getattr__(self, name):
                if name == "move_to_corpus":
                    raise RuntimeError("simulated file-row move failure")
                return getattr(repo, name)

        return _Boom()

    monkeypatch.setattr("app.api.collections.corpus_files_repo", _maybe_exploding_files_repo)
    with pytest.raises(RuntimeError, match="simulated file-row move failure"):
        c.post(
            f"/api/collections/{src_id}/files/{fid}/move",
            json={"target_collection_id": dst_id},
            headers=admin,
        )

    # Compensated: the content is back with the file it belongs to, and the
    # target never keeps the body of a file that did not arrive.
    assert corpus_files_repo().get(fid)["corpus_id"] == src_id
    assert [ch["corpus_id"] for ch in corpus_chunks_repo().list_for_file(fid)] == [src_id]
    assert corpus_chunks_repo().list_for_corpus(dst_id) == []

    faulty["on"] = False
    r = c.post(
        f"/api/collections/{src_id}/files/{fid}/move",
        json={"target_collection_id": dst_id},
        headers=admin,
    )
    assert r.status_code == 200, r.text
    assert [ch["corpus_id"] for ch in corpus_chunks_repo().list_for_file(fid)] == [dst_id]


def _two_collections_with_csv(seeded_app):
    from src.db import _get_data_dir
    from src.repositories import corpus_files_repo

    c = seeded_app["client"]
    admin = _auth(seeded_app["admin_token"])
    src_id = c.post("/api/collections", json={"name": "Table Move Src"}, headers=admin).json()["id"]
    dst_id = c.post("/api/collections", json={"name": "Table Move Dst"}, headers=admin).json()["id"]
    _seed_collection_grant(src_id, "analyst1")
    up = _upload_csv(seeded_app, src_id, "sales.csv", b"a,b\n1,2\n3,4\n", token_key="admin_token")
    assert up.status_code == 201, up.text
    _seed_files_direct(src_id, ["stays.txt"])
    file_id = up.json()[0]["file_id"]
    assert corpus_files_repo().get(file_id)["corpus_id"] == src_id
    return src_id, dst_id, file_id, _derived_row(src_id)["id"], _get_data_dir() / "extracts"


def _count_rows(table_id: str) -> int:
    from src.db import get_analytics_db_readonly
    from src.sql_ident import quote_ident

    conn = get_analytics_db_readonly()
    try:
        return conn.execute(f"SELECT COUNT(*) FROM {quote_ident(table_id)}").fetchone()[0]
    finally:
        conn.close()


def _move(seeded_app, from_id: str, to_id: str, file_id: str):
    return seeded_app["client"].post(
        f"/api/collections/{from_id}/files/{file_id}/move",
        json={"target_collection_id": to_id},
        headers=_auth(seeded_app["admin_token"]),
    )


def test_move_file_refiles_its_derived_table_under_the_target_collection(seeded_app):
    from src.rbac import can_access_table
    from src.repositories import table_registry_repo

    src_id, dst_id, file_id, table_id, _ = _two_collections_with_csv(seeded_app)
    analyst = {"id": "analyst1"}
    assert can_access_table(analyst, table_id)

    assert _move(seeded_app, src_id, dst_id, file_id).status_code == 200

    assert table_registry_repo().get(table_id)["bucket"] == dst_id
    assert not can_access_table(analyst, table_id)
    assert _count_rows(table_id) == 2
    _seed_collection_grant(dst_id, "analyst1")
    assert can_access_table(analyst, table_id)

    assert _move(seeded_app, dst_id, src_id, file_id).status_code == 200
    assert table_registry_repo().get(table_id)["bucket"] == src_id
    assert _count_rows(table_id) == 2


def test_purging_the_source_keeps_a_moved_table_and_purging_the_target_removes_its_files(seeded_app):
    from src.repositories import table_registry_repo

    c = seeded_app["client"]
    admin = _auth(seeded_app["admin_token"])
    src_id, dst_id, file_id, table_id, extracts = _two_collections_with_csv(seeded_app)
    assert _move(seeded_app, src_id, dst_id, file_id).status_code == 200

    assert c.delete(f"/api/collections/{src_id}", headers=admin).status_code == 204
    assert table_registry_repo().get(table_id)["bucket"] == dst_id
    assert _count_rows(table_id) == 2

    assert c.delete(f"/api/collections/{dst_id}", headers=admin).status_code == 204
    assert table_registry_repo().get(table_id) is None
    assert list(extracts.glob(f"collection_*/data/{table_id}.parquet")) == []


def test_deleting_a_moved_file_removes_its_table_and_files(seeded_app):
    from src.repositories import table_registry_repo

    c = seeded_app["client"]
    src_id, dst_id, file_id, table_id, extracts = _two_collections_with_csv(seeded_app)
    assert _move(seeded_app, src_id, dst_id, file_id).status_code == 200

    deleted = c.delete(f"/api/collections/{dst_id}/files/{file_id}", headers=_auth(seeded_app["admin_token"]))

    assert deleted.status_code == 204, deleted.text
    assert table_registry_repo().get(table_id) is None
    assert list(extracts.glob(f"collection_*/data/{table_id}.parquet")) == []


def test_move_file_failure_leaves_the_derived_table_where_it_was(seeded_app, monkeypatch):
    from src.repositories import corpus_files_repo, table_registry_repo

    c = seeded_app["client"]
    src_id, dst_id, file_id, table_id, _ = _two_collections_with_csv(seeded_app)

    real_files_repo = corpus_files_repo

    def _exploding_files_repo():
        repo = real_files_repo()

        class _Boom:
            def __getattr__(self, name):
                if name == "move_to_corpus":
                    raise RuntimeError("simulated file-row move failure")
                return getattr(repo, name)

        return _Boom()

    monkeypatch.setattr("app.api.collections.corpus_files_repo", _exploding_files_repo)
    with pytest.raises(RuntimeError, match="simulated file-row move failure"):
        c.post(
            f"/api/collections/{src_id}/files/{file_id}/move",
            json={"target_collection_id": dst_id},
            headers=_auth(seeded_app["admin_token"]),
        )

    assert table_registry_repo().get(table_id)["bucket"] == src_id


def test_move_file_rollback_never_undoes_a_concurrent_successful_move(seeded_app, monkeypatch):
    """A failed move's compensation must not drag back content that a
    concurrent, SUCCESSFUL move of the same file has since claimed.

    Two moves of one file overlap: ours re-homes the content, then its
    file-row write fails; in that window the other request completes to a
    different collection. Putting the content back unconditionally would
    leave the file under the winner with its body under our source — the
    exact leak this endpoint exists to close, produced by the cleanup for it.
    The compensation is a compare-and-set: it reverts only rows still under
    the target of the attempt that failed.
    """
    from src.repositories import corpus_chunks_repo, corpus_files_repo

    c = seeded_app["client"]
    admin = _auth(seeded_app["admin_token"])
    src_id = c.post("/api/collections", json={"name": "Race Src"}, headers=admin).json()["id"]
    mine_id = c.post("/api/collections", json={"name": "Race Mine"}, headers=admin).json()["id"]
    winner_id = c.post("/api/collections", json={"name": "Race Winner"}, headers=admin).json()["id"]
    fid = corpus_files_repo().add(
        corpus_id=src_id,
        filename="contested.txt",
        sha256="s",
        file_type="txt",
        size_bytes=1,
        storage_path=None,
    )
    corpus_chunks_repo().add_many([{"corpus_id": src_id, "file_id": fid, "ordinal": 0, "text": "contested body"}])

    real_files_repo = corpus_files_repo

    def _losing_files_repo():
        repo = real_files_repo()

        class _Boom:
            def __getattr__(self, name):
                if name == "move_to_corpus":

                    def _fail(*_a, **_kw):
                        # The competing request completes while we are here.
                        corpus_chunks_repo().reassign_file_corpus(fid, winner_id)
                        repo.move_to_corpus(fid, winner_id)
                        raise RuntimeError("simulated file-row move failure")

                    return _fail
                return getattr(repo, name)

        return _Boom()

    monkeypatch.setattr("app.api.collections.corpus_files_repo", _losing_files_repo)
    with pytest.raises(RuntimeError, match="simulated file-row move failure"):
        c.post(
            f"/api/collections/{src_id}/files/{fid}/move",
            json={"target_collection_id": mine_id},
            headers=admin,
        )

    # The winner's move stands whole — file and body together, nothing of it
    # left under the source our failed attempt started from.
    assert corpus_files_repo().get(fid)["corpus_id"] == winner_id
    assert [ch["corpus_id"] for ch in corpus_chunks_repo().list_for_file(fid)] == [winner_id]
    assert corpus_chunks_repo().list_for_corpus(src_id) == []


def test_two_concurrent_moves_leave_the_file_and_its_body_together(seeded_app, monkeypatch):
    """Two moves of one file to DIFFERENT collections must not split it.

    Both requests validate the source before writing, so both reach the
    file-row write. Without a guard the later one silently overwrites the
    earlier, while the loser's body sits at ITS target — file in one
    collection, content in another, which is the split this whole endpoint
    exists to prevent. The file-row write is a compare-and-set on the source
    the caller validated: the loser is refused, and its content is moved to
    wherever the file actually ended up rather than back to a source the file
    has left.
    """
    from src.repositories import corpus_chunks_repo, corpus_files_repo

    c = seeded_app["client"]
    admin = _auth(seeded_app["admin_token"])
    src_id = c.post("/api/collections", json={"name": "Both Src"}, headers=admin).json()["id"]
    mine_id = c.post("/api/collections", json={"name": "Both Mine"}, headers=admin).json()["id"]
    other_id = c.post("/api/collections", json={"name": "Both Other"}, headers=admin).json()["id"]
    fid = corpus_files_repo().add(
        corpus_id=src_id,
        filename="raced.txt",
        sha256="s",
        file_type="txt",
        size_bytes=1,
        storage_path=None,
    )
    corpus_chunks_repo().add_many([{"corpus_id": src_id, "file_id": fid, "ordinal": 0, "text": "raced body"}])

    real_files_repo = corpus_files_repo
    other_done = {"yet": False}

    def _interleaving_files_repo():
        repo = real_files_repo()

        class _Interleave:
            def __getattr__(self, name):
                if name == "move_to_corpus":

                    def _with_a_competitor(*args, **kwargs):
                        # The competing move completes in full — content and
                        # file row — just before ours writes its file row.
                        if not other_done["yet"]:
                            other_done["yet"] = True
                            corpus_chunks_repo().reassign_file_corpus(fid, other_id)
                            repo.move_to_corpus(fid, other_id)
                        return repo.move_to_corpus(*args, **kwargs)

                    return _with_a_competitor
                return getattr(repo, name)

        return _Interleave()

    monkeypatch.setattr("app.api.collections.corpus_files_repo", _interleaving_files_repo)
    r = c.post(
        f"/api/collections/{src_id}/files/{fid}/move",
        json={"target_collection_id": mine_id},
        headers=admin,
    )

    # Our move lost the race and says so, rather than reporting a success it
    # did not achieve.
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["error"] == "move_conflict"

    # Whoever won, the file and its body are in the SAME collection, and it is
    # not the source they both left.
    row = corpus_files_repo().get(fid)
    chunk_homes = {ch["corpus_id"] for ch in corpus_chunks_repo().list_for_file(fid)}
    assert chunk_homes == {row["corpus_id"]}, "the file and its body must not be split"
    assert row["corpus_id"] == other_id
    assert corpus_chunks_repo().list_for_corpus(src_id) == []


def test_create_collection_non_alphanumeric_name_gets_fallback_slug(seeded_app):
    """A name with no alphanumerics must not yield an empty slug."""
    c = seeded_app["client"]
    r = c.post("/api/collections", json={"name": "!!!"}, headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 201, r.text
    assert r.json()["slug"]  # non-empty (falls back to "collection")


def test_collection_description_is_capped_at_2000_characters(seeded_app):
    c = seeded_app["client"]
    h = _auth(seeded_app["admin_token"])
    too_long = "d" * 2001

    r = c.post("/api/collections", json={"name": "Desc Cap", "description": too_long}, headers=h)
    assert r.status_code == 422, r.text

    cr = c.post("/api/collections", json={"name": "Desc Cap", "description": "d" * 2000}, headers=h)
    assert cr.status_code == 201, cr.text
    cid = cr.json()["id"]

    r = c.patch(f"/api/collections/{cid}", json={"description": too_long}, headers=h)
    assert r.status_code == 422, r.text
    assert c.get(f"/api/collections/{cid}", headers=h).json()["description"] == "d" * 2000


def test_delete_tabular_file_purges_table_registry_row(seeded_app):
    """Deleting a tabular file must remove its derived table_registry row so
    it no longer appears in agnes catalog."""
    import io

    from src.repositories import table_registry_repo

    c = seeded_app["client"]
    cr = c.post(
        "/api/collections",
        json={"name": "Tabular Purge"},
        headers=_auth(seeded_app["analyst_token"]),
    )
    corpus_id = cr.json()["id"]
    _seed_collection_grant(corpus_id, "analyst1")

    up = c.post(
        f"/api/collections/{corpus_id}/files",
        files={"files": ("data.csv", io.BytesIO(b"x,y\n1,2\n3,4\n"), "text/csv")},
        headers=_auth(seeded_app["analyst_token"]),
    )
    assert up.status_code == 201, up.text
    file_id = up.json()[0]["file_id"]

    # After ingestion the table_registry must contain a derived row for this corpus.
    rows_before = table_registry_repo().list_by_source("collection")
    corpus_rows_before = [r for r in rows_before if r.get("bucket") == corpus_id]
    assert len(corpus_rows_before) == 1, "Expected one derived table_registry row after tabular ingest"

    # Delete the file — must cascade to the derived table_registry row.
    del_resp = c.delete(
        f"/api/collections/{corpus_id}/files/{file_id}",
        headers=_auth(seeded_app["analyst_token"]),
    )
    assert del_resp.status_code == 204, del_resp.text

    rows_after = table_registry_repo().list_by_source("collection")
    corpus_rows_after = [r for r in rows_after if r.get("bucket") == corpus_id]
    assert corpus_rows_after == [], "Derived table_registry row must be purged on file delete"


def test_delete_collection_purges_all_derived_table_registry_rows(seeded_app):
    """Soft-deleting a collection must also purge all derived table_registry
    rows so the tables no longer appear in agnes catalog."""
    import io

    from src.repositories import table_registry_repo

    c = seeded_app["client"]
    cr = c.post(
        "/api/collections",
        json={"name": "Collection Cascade Purge"},
        headers=_auth(seeded_app["analyst_token"]),
    )
    corpus_id = cr.json()["id"]
    _seed_collection_grant(corpus_id, "analyst1")

    # Upload two tabular files so we get two derived registry rows.
    for name, content in [("a.csv", b"a,b\n1,2"), ("b.csv", b"c,d\n3,4")]:
        up = c.post(
            f"/api/collections/{corpus_id}/files",
            files={"files": (name, io.BytesIO(content), "text/csv")},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert up.status_code == 201, up.text

    rows_before = [r for r in table_registry_repo().list_by_source("collection") if r.get("bucket") == corpus_id]
    assert len(rows_before) == 2, f"Expected 2 derived rows, got {len(rows_before)}"

    # Delete the collection — cascade must purge all derived rows.
    del_resp = c.delete(
        f"/api/collections/{corpus_id}",
        headers=_auth(seeded_app["admin_token"]),
    )
    assert del_resp.status_code == 204, del_resp.text

    rows_after = [r for r in table_registry_repo().list_by_source("collection") if r.get("bucket") == corpus_id]
    assert rows_after == [], "All derived table_registry rows must be purged on collection delete"


def _signal_when_move_reaches_its_lock(monkeypatch, entered):
    reached = threading.Event()
    real_check = collections_api._require_sp_readable_file

    def _signalling_check(file_id, user):
        real_check(file_id, user)
        if entered.is_set():
            reached.set()

    monkeypatch.setattr(collections_api, "_require_sp_readable_file", _signalling_check)
    return reached


class _ObservedLock:
    def __init__(self):
        self._lock = threading.Lock()
        self.contended = threading.Event()

    def __enter__(self):
        if not self._lock.acquire(blocking=False):
            self.contended.set()
            self._lock.acquire()
        return self

    def __exit__(self, *_exc):
        self._lock.release()


async def _during_held_step(c, entered, released, held_request, overlapping_request, settled):
    transport = httpx.ASGITransport(app=c.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        held = asyncio.create_task(held_request(client))
        overlapping = None
        try:
            assert await asyncio.to_thread(entered.wait, 30)
            overlapping = asyncio.create_task(overlapping_request(client))
            assert await settled(overlapping)
            health = await asyncio.wait_for(client.get("/api/health"), timeout=10)
        finally:
            released.set()
        return await asyncio.wait_for(held, 60), await asyncio.wait_for(overlapping, 60), health


def test_move_during_a_file_delete_does_not_report_success_for_a_deleted_file(seeded_app, monkeypatch):
    from src.orchestrator import SyncOrchestrator
    from src.repositories import corpus_files_repo

    c = seeded_app["client"]
    admin = _auth(seeded_app["admin_token"])
    src_id = c.post("/api/collections", json={"name": "Delete Race Src"}, headers=admin).json()["id"]
    target_id = c.post("/api/collections", json={"name": "Delete Race Target"}, headers=admin).json()["id"]
    up = c.post(
        f"/api/collections/{src_id}/files",
        files={"files": ("a.csv", io.BytesIO(b"a,b\n1,2"), "text/csv")},
        headers=admin,
    )
    assert up.status_code == 201, up.text
    fid = up.json()[0]["file_id"]

    entered, released = threading.Event(), threading.Event()

    real_rebuild = SyncOrchestrator.rebuild_source

    def _held_rebuild(self, source_name):
        entered.set()
        assert released.wait(60)
        return real_rebuild(self, source_name)

    monkeypatch.setattr(SyncOrchestrator, "rebuild_source", _held_rebuild)
    reached = _signal_when_move_reaches_its_lock(monkeypatch, entered)

    deleted, moved, health = asyncio.run(
        _during_held_step(
            c,
            entered,
            released,
            lambda client: client.delete(f"/api/collections/{src_id}/files/{fid}", headers=admin),
            lambda client: client.post(
                f"/api/collections/{src_id}/files/{fid}/move",
                json={"target_collection_id": target_id},
                headers=admin,
            ),
            lambda _move: asyncio.to_thread(reached.wait, 30),
        )
    )

    assert deleted.status_code == 204, deleted.text
    assert corpus_files_repo().get(fid) is None
    assert moved.status_code == 404, moved.text
    assert health.status_code == 200


def _single_file_move_and_upload(seeded_app, name):
    from src.repositories import corpus_files_repo

    c = seeded_app["client"]
    admin = _auth(seeded_app["admin_token"])
    src_id = c.post("/api/collections", json={"name": f"{name} Src"}, headers=admin).json()["id"]
    target_id = c.post("/api/collections", json={"name": f"{name} Target"}, headers=admin).json()["id"]
    fid = corpus_files_repo().add(
        corpus_id=src_id,
        filename="only.txt",
        sha256="s",
        file_type="txt",
        size_bytes=1,
        storage_path=None,
    )

    def move(client):
        return client.post(
            f"/api/collections/{src_id}/files/{fid}/move",
            json={"target_collection_id": target_id},
            headers=admin,
        )

    def upload(client):
        return client.post(
            f"/api/collections/{src_id}/files",
            files={"files": ("late.csv", io.BytesIO(b"a,b\n1,2"), "text/csv")},
            headers=admin,
        )

    return c, src_id, move, upload


def test_move_does_not_retire_a_source_an_upload_is_writing_into(seeded_app, monkeypatch):
    from src.repositories import corpus_files_repo, file_corpora_repo

    c, src_id, move, upload = _single_file_move_and_upload(seeded_app, "Upserting")
    entered, released = threading.Event(), threading.Event()
    real_upsert = collections_api._write_corpus_file

    def _held_upsert(*args, **kwargs):
        entered.set()
        assert released.wait(60)
        return real_upsert(*args, **kwargs)

    monkeypatch.setattr(collections_api, "_write_corpus_file", _held_upsert)
    lock = _ObservedLock()
    monkeypatch.setattr(collections_api, "_corpus_file_write_lock", lock)

    def _move_blocked_or_done(moving):
        return asyncio.to_thread(wait_until, lambda: lock.contended.is_set() or moving.done(), 30)

    uploaded, moved, health = asyncio.run(_during_held_step(c, entered, released, upload, move, _move_blocked_or_done))

    assert uploaded.status_code == 201, uploaded.text
    assert moved.status_code == 200, moved.text
    assert moved.json()["source_emptied"] is False
    assert health.status_code == 200
    assert file_corpora_repo().get(src_id) is not None
    assert [row["filename"] for row in corpus_files_repo().list_for_corpus(src_id)] == ["late.csv"]


def test_upload_past_its_check_is_refused_once_the_source_is_retired(seeded_app, monkeypatch):
    from src.repositories import corpus_files_repo, file_corpora_repo

    c, src_id, move, upload = _single_file_move_and_upload(seeded_app, "Retired")
    entered, released = threading.Event(), threading.Event()
    real_store = collections_api.store_corpus_file

    async def _held_store(*args, **kwargs):
        entered.set()
        assert await asyncio.to_thread(released.wait, 60)
        return await real_store(*args, **kwargs)

    monkeypatch.setattr(collections_api, "store_corpus_file", _held_store)

    uploaded, moved, health = asyncio.run(
        _during_held_step(
            c, entered, released, upload, move, lambda move_task: asyncio.wait_for(asyncio.shield(move_task), 30)
        )
    )

    assert moved.status_code == 200, moved.text
    assert moved.json()["source_emptied"] is True
    assert uploaded.status_code == 404, uploaded.text
    assert health.status_code == 200
    assert file_corpora_repo().get(src_id) is None
    assert corpus_files_repo().list_for_corpus(src_id) == []


def test_delete_collection_cleans_extract_attached_by_a_reader(seeded_app):
    import io
    from pathlib import Path

    import duckdb

    c = seeded_app["client"]
    corpus_id = c.post(
        "/api/collections",
        json={"name": "Attached During Delete"},
        headers=_auth(seeded_app["analyst_token"]),
    ).json()["id"]
    _seed_collection_grant(corpus_id, "analyst1")
    up = c.post(
        f"/api/collections/{corpus_id}/files",
        files={"files": ("a.csv", io.BytesIO(b"a,b\n1,2"), "text/csv")},
        headers=_auth(seeded_app["analyst_token"]),
    )
    assert up.status_code == 201, up.text

    source_dir = Path(seeded_app["env"]["data_dir"]) / "extracts" / f"collection_{corpus_id}"
    reader = duckdb.connect(":memory:")
    reader.execute(f"ATTACH '{source_dir / 'extract.duckdb'}' AS held (READ_ONLY)")
    try:
        resp = c.delete(f"/api/collections/{corpus_id}", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 204, resp.text
    finally:
        reader.close()

    assert not source_dir.exists()


def test_an_ingest_after_its_collection_was_deleted_writes_nothing(seeded_app, tmp_path):
    from pathlib import Path

    import pytest

    from src.ingest import tabular
    from src.repositories import table_registry_repo

    c = seeded_app["client"]
    admin = _auth(seeded_app["admin_token"])
    corpus_id = c.post("/api/collections", json={"name": "Deleted Mid Ingest"}, headers=admin).json()["id"]
    up = _upload_csv(seeded_app, corpus_id, "a.csv", b"a,b\n1,2\n", token_key="admin_token")
    assert up.status_code == 201, up.text
    assert c.delete(f"/api/collections/{corpus_id}", headers=admin).status_code == 204

    late_member = tmp_path / "member.csv"
    late_member.write_text("a,b\n3,4\n")
    with pytest.raises(tabular.CollectionDeleted):
        tabular.ingest_tabular(corpus_id, "cf_late00000001", str(late_member), "csv", filename="member.csv")

    assert not (Path(seeded_app["env"]["data_dir"]) / "extracts" / f"collection_{corpus_id}").exists()
    assert not [r for r in table_registry_repo().list_by_source("collection") if r.get("bucket") == corpus_id]


def test_ingest_reingest_and_replace_succeed_while_a_reader_holds_the_extract(seeded_app):
    from pathlib import Path

    import duckdb

    from src.repositories import corpus_files_repo

    c = seeded_app["client"]
    corpus_id = c.post(
        "/api/collections", json={"name": "Attached During Ingest"}, headers=_auth(seeded_app["analyst_token"])
    ).json()["id"]
    _seed_collection_grant(corpus_id, "analyst1")

    def upload(name: str, body: bytes) -> str:
        resp = _upload_csv(seeded_app, corpus_id, name, body, paths=f"data/{name}")
        assert resp.status_code == 201, resp.text
        return resp.json()[0]["file_id"]

    first = upload("a.csv", b"a,b\n1,2")
    extract = Path(seeded_app["env"]["data_dir"]) / "extracts" / f"collection_{corpus_id}" / "extract.duckdb"
    held = duckdb.connect(":memory:")
    held.execute(f"ATTACH '{extract}' AS held (READ_ONLY)")
    try:
        second = upload("b.csv", b"a,b\n1,2\n3,4")
        reingest = c.post(
            f"/api/collections/{corpus_id}/files/{first}/reingest", headers=_auth(seeded_app["admin_token"])
        )
        assert reingest.status_code == 202, reingest.text
        assert upload("a.csv", b"a,b\n1,2\n3,4\n5,6") == first
    finally:
        held.close()

    tables = {}
    for file_id in (first, second):
        row = corpus_files_repo().get(file_id)
        assert row["processing_status"] == "indexed", row.get("processing_detail")
        tables[file_id] = row["processing_detail"]["derived_table_id"]
    reader = duckdb.connect(":memory:")
    reader.execute(f"ATTACH '{extract}' AS fresh (READ_ONLY)")
    meta = dict(reader.execute("SELECT table_name, rows FROM fresh._meta").fetchall())
    reader.close()
    assert meta == {tables[first]: 3, tables[second]: 2}


def test_reingest_keeps_the_schema_of_a_preexisting_workbook(seeded_app, tmp_path, monkeypatch):
    from src.ingest.spreadsheet import XLSX_SCHEMAS_KEY, open_xlsx
    from src.repositories import corpus_files_repo
    from tests.spreadsheet_fixtures import write_late_text_workbook

    client = seeded_app["client"]
    headers = _auth(seeded_app["admin_token"])
    collection = client.post("/api/collections", json={"name": "Legacy workbook"}, headers=headers).json()
    corpus_id = collection["id"]
    book = write_late_text_workbook(tmp_path / "operations.xlsx")
    with monkeypatch.context() as legacy:
        legacy.setattr(
            "src.ingest.tabular.open_xlsx", lambda conn, path, *, sheet: open_xlsx(conn, path, sheet=sheet, legacy=True)
        )
        uploaded = client.post(
            f"/api/collections/{corpus_id}/files",
            headers=headers,
            files={
                "files": (
                    book.name,
                    book.read_bytes(),
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
        )
    assert uploaded.status_code == 201, uploaded.text
    file_id = uploaded.json()[0]["file_id"]
    repo = corpus_files_repo()
    detail = repo.get(file_id)["processing_detail"]
    table_id = detail["derived_table_id"]
    assert detail.pop(XLSX_SCHEMAS_KEY)[table_id]["column_types"] == {"id": "VARCHAR", "note": "VARCHAR"}
    repo.set_status(file_id, status="indexed", detail=detail)

    reingest = client.post(f"/api/collections/{corpus_id}/files/{file_id}/reingest", headers=headers)
    assert reingest.status_code == 202, reingest.text
    row = repo.get(file_id)
    assert row["processing_status"] == "indexed"
    assert row["processing_detail"][XLSX_SCHEMAS_KEY][table_id]["column_types"] == {"id": "VARCHAR", "note": "VARCHAR"}


def test_incompatible_xlsx_replacement_keeps_the_existing_table(seeded_app, tmp_path):
    from openpyxl import Workbook

    from src.repositories import corpus_files_repo

    client = seeded_app["client"]
    headers = _auth(seeded_app["admin_token"])
    collection = client.post("/api/collections", json={"name": "Replacement workbook"}, headers=headers).json()
    corpus_id = collection["id"]
    book = tmp_path / "amounts.xlsx"

    def upload(value):
        workbook = Workbook()
        workbook.active.append(["amount"])
        workbook.active.append([value])
        workbook.save(book)
        response = client.post(
            f"/api/collections/{corpus_id}/files",
            headers=headers,
            files={
                "files": (
                    book.name,
                    book.read_bytes(),
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
            data={"paths": book.name},
        )
        assert response.status_code == 201, response.text
        return response.json()[0]["file_id"]

    file_id = upload(12)
    detail = corpus_files_repo().get(file_id)["processing_detail"]
    table_id = detail["derived_table_id"]
    assert upload("n/a") == file_id
    row = corpus_files_repo().get(file_id)
    assert row["processing_status"] == "needs_review"
    assert (
        "Column 'amount' contains a value that does not fit its existing DOUBLE type"
        in row["processing_detail"]["reason"]
    )
    assert "The previous table is still available" in row["processing_detail"]["reason"]
    assert row["processing_detail"]["derived_table_ids"] == [table_id]
    query = client.post("/api/query", json={"sql": f"SELECT sum(amount) FROM {table_id}"}, headers=headers)
    assert query.status_code == 200, query.text
    assert query.json()["rows"] == [[12]]


def test_reingest_resets_status_and_reruns(seeded_app, tmp_path):
    """needs_review file + fixed content -> reingest -> indexed."""
    from src.repositories import corpus_files_repo, file_corpora_repo

    col_id = file_corpora_repo().create(name="ri", slug="ri", description=None, created_by="u1")
    csv = tmp_path / "d.csv"
    csv.write_text("a,b\n", encoding="utf-8")  # header-only -> needs_review
    fid = corpus_files_repo().add(
        corpus_id=col_id,
        filename="d.csv",
        sha256="s",
        file_type="csv",
        size_bytes=csv.stat().st_size,
        storage_path=str(csv),
    )
    from src.ingest.runner import ingest_file

    assert ingest_file(fid) == "needs_review"

    csv.write_text("a,b\n1,2\n", encoding="utf-8")  # operator fixes the file
    c = seeded_app["client"]
    r = c.post(
        f"/api/collections/{col_id}/files/{fid}/reingest",
        headers=_auth(seeded_app["admin_token"]),
    )
    assert r.status_code == 202, r.text
    assert r.json()["processing_status"] == "pending"

    # TestClient runs BackgroundTasks synchronously after the response — by now ingest re-ran.
    assert corpus_files_repo().get(fid)["processing_status"] == "indexed"


def test_reingest_404_on_missing_file(seeded_app):
    from src.repositories import file_corpora_repo

    col_a = file_corpora_repo().create(name="ria", slug="ria", description=None, created_by="u1")
    c = seeded_app["client"]
    r = c.post(
        f"/api/collections/{col_a}/files/cf_nonexistent/reingest",
        headers=_auth(seeded_app["admin_token"]),
    )
    assert r.status_code == 404


def test_reingest_404_when_file_belongs_to_other_collection(seeded_app):
    """A file that exists but belongs to a different collection must 404,
    not be re-ingested through the wrong collection's endpoint."""
    from src.repositories import corpus_files_repo, file_corpora_repo

    col_a = file_corpora_repo().create(name="ria2", slug="ria2", description=None, created_by="u1")
    col_b = file_corpora_repo().create(name="rib2", slug="rib2", description=None, created_by="u1")
    fid = corpus_files_repo().add(
        corpus_id=col_a,
        filename="x.csv",
        sha256="s",
        file_type="csv",
        size_bytes=1,
        storage_path=None,
    )
    c = seeded_app["client"]
    r = c.post(
        f"/api/collections/{col_b}/files/{fid}/reingest",
        headers=_auth(seeded_app["admin_token"]),
    )
    assert r.status_code == 404


def test_reingest_409_while_run_in_flight(seeded_app):
    """A file already in 'processing' must reject reingest with 409 and keep
    its status untouched (no purge/reset) — guards against duplicate racing
    ingest runs from a second admin tab or a direct API caller."""
    from src.repositories import corpus_files_repo, file_corpora_repo

    col_id = file_corpora_repo().create(name="ric", slug="ric", description=None, created_by="u1")
    fid = corpus_files_repo().add(
        corpus_id=col_id,
        filename="busy.csv",
        sha256="s",
        file_type="csv",
        size_bytes=1,
        storage_path=None,
    )
    corpus_files_repo().set_status(fid, status="processing", detail={"reason": "ingest running"})

    c = seeded_app["client"]
    r = c.post(
        f"/api/collections/{col_id}/files/{fid}/reingest",
        headers=_auth(seeded_app["admin_token"]),
    )
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "reingest_in_progress"

    row = corpus_files_repo().get(fid)
    assert row["processing_status"] == "processing"  # no reset happened
    assert row["processing_detail"] == {"reason": "ingest running"}  # detail untouched


def test_reingest_stale_processing_is_recoverable(seeded_app, tmp_path):
    """A 'processing' row whose updated_at predates the staleness threshold
    must be treated as crash-abandoned, not in-flight, so reingest proceeds
    (202) instead of 409 — otherwise a crash mid-ingest would permanently
    block the only recovery path for the stuck row."""
    from datetime import datetime, timedelta

    from app.api.collections import REINGEST_STALE_PROCESSING_MINUTES
    from src.repositories import corpus_files_repo, file_corpora_repo

    col_id = file_corpora_repo().create(name="ris", slug="ris", description=None, created_by="u1")
    csv = tmp_path / "s.csv"
    csv.write_text("a,b\n1,2\n", encoding="utf-8")
    fid = corpus_files_repo().add(
        corpus_id=col_id,
        filename="s.csv",
        sha256="s",
        file_type="csv",
        size_bytes=csv.stat().st_size,
        storage_path=str(csv),
    )
    corpus_files_repo().set_status(fid, status="processing", detail={"reason": "ingest running"})

    # Backdate updated_at past the threshold — simulates a crash mid-ingest,
    # where the row never got a chance to move past 'processing'.
    stale_at = datetime.now(UTC) - timedelta(minutes=REINGEST_STALE_PROCESSING_MINUTES + 5)
    conn = get_system_db()
    conn.execute(
        "UPDATE corpus_files SET updated_at = ? WHERE id = ?",
        [stale_at.replace(tzinfo=None), fid],
    )
    conn.close()

    c = seeded_app["client"]
    r = c.post(
        f"/api/collections/{col_id}/files/{fid}/reingest",
        headers=_auth(seeded_app["admin_token"]),
    )
    assert r.status_code == 202, r.text
    assert r.json()["processing_status"] == "pending"

    # TestClient runs BackgroundTasks synchronously after the response — by now ingest re-ran.
    assert corpus_files_repo().get(fid)["processing_status"] == "indexed"


class TestBundleUpload:
    """K1 — zip upload unpacks into ingested child rows."""

    def _create_and_grant(self, seeded_app, name: str = "Bundle Target"):
        c = seeded_app["client"]
        cr = c.post(
            "/api/collections",
            json={"name": name},
            headers=_auth(seeded_app["analyst_token"]),
        )
        corpus_id = cr.json()["id"]
        _seed_collection_grant(corpus_id, "analyst1")
        return corpus_id

    def test_upload_zip_bundle_end_to_end(self, seeded_app):
        import zipfile

        c = seeded_app["client"]
        corpus_id = self._create_and_grant(seeded_app)

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("notes.md", "# Notes\n\nBundle ingestion works end to end.")
            zf.writestr("junk.dwg", "binary")
        buf.seek(0)

        resp = c.post(
            f"/api/collections/{corpus_id}/files",
            files={"files": ("dump.zip", buf, "application/zip")},
            headers=_auth(seeded_app["analyst_token"]),
        )
        # zip itself accepted; member-level rejection ≠ upload rejection.
        assert resp.status_code == 201, resp.text

        listing = c.get(
            f"/api/collections/{corpus_id}/files",
            headers=_auth(seeded_app["analyst_token"]),
        )
        by_name = {f["filename"]: f for f in listing.json()["files"]}
        archive = by_name["dump.zip"]
        assert archive["processing_status"] == "indexed"
        assert archive["parent_file_id"] is None
        assert archive["processing_detail"]["kind"] == "bundle"
        assert archive["processing_detail"]["children"] == 2
        assert by_name["notes.md"]["processing_status"] == "indexed"
        assert by_name["notes.md"]["parent_file_id"] == archive["file_id"]
        assert by_name["junk.dwg"]["processing_status"] == "rejected"

        # Bundle content is searchable like any directly-uploaded document.
        hits = c.get(
            "/api/collections/search",
            params={"q": "bundle ingestion works", "corpus_id": corpus_id},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert hits.status_code == 200
        assert any("notes.md" in str(h) for h in hits.json()["results"])


class TestFileUpsert:
    """Upsert-on-upload: `paths` form field gives a file a logical identity so
    re-uploading the same (corpus_id, path) replaces instead of duplicating."""

    def _create_and_grant(self, seeded_app, name: str = "Upsert Target"):
        c = seeded_app["client"]
        cr = c.post(
            "/api/collections",
            json={"name": name},
            headers=_auth(seeded_app["analyst_token"]),
        )
        corpus_id = cr.json()["id"]
        _seed_collection_grant(corpus_id, "analyst1")
        return corpus_id

    def test_reupload_same_path_preserves_row_id(self, seeded_app):
        """fact-graph-over-Collections §6: ANY match through this code path
        preserves the existing row id — content is updated in place, not
        delete+insert — so anything anchored to that id (a future claim)
        survives a re-upload."""
        c = seeded_app["client"]
        corpus_id = self._create_and_grant(seeded_app, "Upsert Replace")

        first = c.post(
            f"/api/collections/{corpus_id}/files",
            files={"files": ("a.md", io.BytesIO(b"alpha"), "text/markdown")},
            data={"paths": "docs/a.md"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert first.status_code == 201, first.text
        fid1 = first.json()[0]["file_id"]
        assert first.json()[0]["path"] == "docs/a.md"

        second = c.post(
            f"/api/collections/{corpus_id}/files",
            files={"files": ("a.md", io.BytesIO(b"bravo beta gamma"), "text/markdown")},
            data={"paths": "docs/a.md"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert second.status_code == 201, second.text
        fid2 = second.json()[0]["file_id"]
        assert fid2 == fid1  # updated in place, id preserved

        listing = c.get(
            f"/api/collections/{corpus_id}/files",
            headers=_auth(seeded_app["analyst_token"]),
        )
        files = listing.json()["files"]
        # Exactly one row survives for that path — the same row, refreshed.
        assert len(files) == 1
        assert files[0]["file_id"] == fid1
        assert files[0]["path"] == "docs/a.md"
        assert files[0]["size_bytes"] == len(b"bravo beta gamma")

    def test_reupload_same_path_unchanged_content_skips_reprocessing(self, seeded_app):
        """Unchanged sha256 short-circuits: no chunk purge, no status reset —
        a byte-identical re-upload (or a pure rename) leaves the row's
        processing state exactly as it was."""
        c = seeded_app["client"]
        corpus_id = self._create_and_grant(seeded_app, "Upsert Short Circuit")

        first = c.post(
            f"/api/collections/{corpus_id}/files",
            files={"files": ("a.md", io.BytesIO(b"same bytes"), "text/markdown")},
            data={"paths": "docs/a.md"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert first.status_code == 201, first.text
        fid1 = first.json()[0]["file_id"]

        from src.repositories import corpus_files_repo

        corpus_files_repo().set_status(fid1, status="indexed", detail={"chunk_count": 3})

        second = c.post(
            f"/api/collections/{corpus_id}/files",
            files={"files": ("a.md", io.BytesIO(b"same bytes"), "text/markdown")},
            data={"paths": "docs/a.md"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert second.status_code == 201, second.text
        assert second.json()[0]["file_id"] == fid1
        # processing_status untouched — the short-circuit never reset it.
        assert second.json()[0]["processing_status"] == "indexed"
        assert second.json()[0]["processing_detail"]["chunk_count"] == 3

    def test_reupload_unchanged_markdown_indexed_before_sections_is_cut_into_sections(self, seeded_app):
        c = seeded_app["client"]
        corpus_id = self._create_and_grant(seeded_app, "Upsert Sections")
        body = b"# Page\n\nIntro.\n\n## Key requirements\n\nMust start a job.\n\n## Out of scope\n\nNo retries.\n"

        def upload():
            return c.post(
                f"/api/collections/{corpus_id}/files",
                files={"files": ("a.md", io.BytesIO(body), "text/markdown")},
                data={"paths": "docs/a.md"},
                headers=_auth(seeded_app["analyst_token"]),
            )

        first = upload()
        assert first.status_code == 201, first.text
        file_id = first.json()[0]["file_id"]

        from src.ingest.markdown_sections import SECTION_VERSION
        from src.repositories import corpus_chunks_repo, corpus_files_repo

        files = corpus_files_repo()
        files.set_status(file_id, status="indexed", detail={"tier": 1, "kind": "document", "chunk_count": 1})

        assert upload().status_code == 201
        detail = files.get(file_id)["processing_detail"]
        assert detail["sections"] == SECTION_VERSION
        paths = {chunk["section_path"] for chunk in corpus_chunks_repo().list_for_file(file_id)}
        assert "Page > Key requirements" in paths and "Page > Out of scope" in paths

        assert upload().status_code == 201
        assert files.get(file_id)["processing_detail"] == detail

    def test_reupload_same_path_unchanged_content_retries_a_failed_row(self, seeded_app):
        """The unchanged-sha256 short-circuit must not strand a row whose
        ingest never completed. Re-uploading the identical bytes is the
        obvious way a user retries a `rejected` file (an extractor was
        missing, a dependency was installed since), so an unchanged match on
        a NON-`indexed` row still resets to `pending` and re-schedules
        ingestion — only `indexed` means "derived data is present and
        current" (Devin Review on #1655)."""
        c = seeded_app["client"]
        corpus_id = self._create_and_grant(seeded_app, "Upsert Failed Retry")

        first = c.post(
            f"/api/collections/{corpus_id}/files",
            files={"files": ("a.md", io.BytesIO(b"retry me"), "text/markdown")},
            data={"paths": "docs/a.md"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert first.status_code == 201, first.text
        fid1 = first.json()[0]["file_id"]

        from src.repositories import corpus_files_repo

        # Simulate a prior ingest that failed and left the row unusable.
        corpus_files_repo().set_status(fid1, status="rejected", detail={"reason": "ingest_error: boom"})

        second = c.post(
            f"/api/collections/{corpus_id}/files",
            files={"files": ("a.md", io.BytesIO(b"retry me"), "text/markdown")},
            data={"paths": "docs/a.md"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert second.status_code == 201, second.text
        assert second.json()[0]["file_id"] == fid1
        # The response tells the caller a retry was accepted, not that the
        # row is still rejected.
        assert second.json()[0]["processing_status"] == "pending"
        # ...and the ingest really re-ran (TestClient drains BackgroundTasks).
        row = corpus_files_repo().get(fid1)
        assert row["processing_status"] != "rejected"

    def test_reupload_same_path_unchanged_content_retries_a_pending_row(self, seeded_app):
        """Same rule for a row the runner deliberately parked in `pending`
        (a tier-2 image left "awaiting vision (no model/key)"): once the
        model is configured, re-uploading the same bytes must pick it up."""
        c = seeded_app["client"]
        corpus_id = self._create_and_grant(seeded_app, "Upsert Pending Retry")

        first = c.post(
            f"/api/collections/{corpus_id}/files",
            files={"files": ("a.md", io.BytesIO(b"park me"), "text/markdown")},
            data={"paths": "docs/a.md"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert first.status_code == 201, first.text
        fid1 = first.json()[0]["file_id"]

        from src.repositories import corpus_files_repo

        corpus_files_repo().set_status(fid1, status="pending", detail={"note": "awaiting vision (no model/key)"})

        called: list[str] = []
        import src.ingest.runner as _runner

        real_ingest = _runner.ingest_file

        def _spy(file_id, **kwargs):
            called.append(file_id)
            return real_ingest(file_id)

        _runner.ingest_file = _spy
        try:
            second = c.post(
                f"/api/collections/{corpus_id}/files",
                files={"files": ("a.md", io.BytesIO(b"park me"), "text/markdown")},
                data={"paths": "docs/a.md"},
                headers=_auth(seeded_app["analyst_token"]),
            )
        finally:
            _runner.ingest_file = real_ingest
        assert second.status_code == 201, second.text
        assert second.json()[0]["file_id"] == fid1
        assert called == [fid1], "unchanged re-upload of a non-indexed row must re-schedule ingest"

    def test_uploads_without_path_do_not_upsert(self, seeded_app):
        c = seeded_app["client"]
        corpus_id = self._create_and_grant(seeded_app, "No Path No Upsert")
        for _ in range(2):
            r = c.post(
                f"/api/collections/{corpus_id}/files",
                files={"files": ("same.md", io.BytesIO(b"x"), "text/markdown")},
                headers=_auth(seeded_app["analyst_token"]),
            )
            assert r.status_code == 201, r.text
            assert r.json()[0]["path"] is None
        listing = c.get(
            f"/api/collections/{corpus_id}/files",
            headers=_auth(seeded_app["analyst_token"]),
        )
        # Legacy behavior: two rows, no replacement.
        assert len(listing.json()["files"]) == 2

    def test_distinct_paths_coexist(self, seeded_app):
        c = seeded_app["client"]
        corpus_id = self._create_and_grant(seeded_app, "Distinct Paths")
        for p in ("apis/x.md", "concepts/x.md"):
            r = c.post(
                f"/api/collections/{corpus_id}/files",
                files={"files": ("x.md", io.BytesIO(b"data"), "text/markdown")},
                data={"paths": p},
                headers=_auth(seeded_app["analyst_token"]),
            )
            assert r.status_code == 201, r.text
        listing = c.get(
            f"/api/collections/{corpus_id}/files",
            headers=_auth(seeded_app["analyst_token"]),
        )
        # Same basename, different logical path → both kept (no collision).
        paths = {f["path"] for f in listing.json()["files"]}
        assert paths == {"apis/x.md", "concepts/x.md"}

    def test_reupload_bundle_same_path_purges_old_children(self, seeded_app):
        """Re-uploading a zip at the same path must not orphan the previous
        archive's extracted member rows."""
        import zipfile

        c = seeded_app["client"]
        corpus_id = self._create_and_grant(seeded_app, "Bundle Upsert")

        def _zip(members: dict[str, str]) -> io.BytesIO:
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                for name, body in members.items():
                    zf.writestr(name, body)
            buf.seek(0)
            return buf

        first = c.post(
            f"/api/collections/{corpus_id}/files",
            files={"files": ("dump.zip", _zip({"a.md": "# A", "b.md": "# B"}), "application/zip")},
            data={"paths": "bundles/dump.zip"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert first.status_code == 201, first.text
        listing = c.get(
            f"/api/collections/{corpus_id}/files",
            headers=_auth(seeded_app["analyst_token"]),
        ).json()["files"]
        # archive + 2 members
        assert len(listing) == 3

        # Re-upload a different archive (one member) at the same logical path.
        second = c.post(
            f"/api/collections/{corpus_id}/files",
            files={"files": ("dump.zip", _zip({"c.md": "# C"}), "application/zip")},
            data={"paths": "bundles/dump.zip"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert second.status_code == 201, second.text

        files = c.get(
            f"/api/collections/{corpus_id}/files",
            headers=_auth(seeded_app["analyst_token"]),
        ).json()["files"]
        # Old archive + its 2 members purged; new archive + 1 member remain.
        assert len(files) == 2, [f["filename"] for f in files]
        by_name = {f["filename"]: f for f in files}
        assert set(by_name) == {"dump.zip", "c.md"}
        # No orphaned member points at a vanished archive.
        ids = {f["file_id"] for f in files}
        for f in files:
            if f["parent_file_id"] is not None:
                assert f["parent_file_id"] in ids

    def test_replace_keeps_blob_shared_with_another_file(self, seeded_app):
        """A content-addressed blob shared by two files (different paths, same
        bytes) survives when one of them is replaced."""
        import os

        from src.repositories import corpus_files_repo

        c = seeded_app["client"]
        corpus_id = self._create_and_grant(seeded_app, "Shared Blob")
        shared = b"identical shared bytes"

        for p in ("a.md", "b.md"):
            r = c.post(
                f"/api/collections/{corpus_id}/files",
                files={"files": (p, io.BytesIO(shared), "text/markdown")},
                data={"paths": p},
                headers=_auth(seeded_app["analyst_token"]),
            )
            assert r.status_code == 201, r.text

        row_b = corpus_files_repo().get_by_path(corpus_id, "b.md")
        blob_b = row_b["storage_path"]
        assert blob_b and os.path.exists(blob_b)

        # Replace a.md with different content — must not wipe the shared blob.
        r = c.post(
            f"/api/collections/{corpus_id}/files",
            files={"files": ("a.md", io.BytesIO(b"now different"), "text/markdown")},
            data={"paths": "a.md"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert r.status_code == 201, r.text

        # b.md still points at the (still-present) shared blob.
        assert os.path.exists(blob_b)
        assert corpus_files_repo().get_by_path(corpus_id, "b.md")["storage_path"] == blob_b

    def test_paths_length_mismatch_rejected(self, seeded_app):
        """`paths` must pair 1:1 with `files`; a misaligned list is a 400."""
        c = seeded_app["client"]
        corpus_id = self._create_and_grant(seeded_app, "Paths Mismatch")
        resp = c.post(
            f"/api/collections/{corpus_id}/files",
            files=[
                ("files", ("a.md", io.BytesIO(b"a"), "text/markdown")),
                ("files", ("b.md", io.BytesIO(b"b"), "text/markdown")),
            ],
            data={"paths": "docs/only-one.md"},  # 1 path for 2 files
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 400, resp.text
        assert "paths_length_mismatch" in resp.text
        # Nothing was created.
        listing = c.get(
            f"/api/collections/{corpus_id}/files",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert listing.json()["files"] == []

    def test_duplicate_path_in_same_batch_rejected(self, seeded_app):
        """Two files in one request sharing a path would have the second
        purge the first's already-queued row mid-request — reject up front
        instead of silently dropping a file (Devin Review on #1004)."""
        c = seeded_app["client"]
        corpus_id = self._create_and_grant(seeded_app, "Duplicate Path Batch")
        resp = c.post(
            f"/api/collections/{corpus_id}/files",
            files=[
                ("files", ("a.md", io.BytesIO(b"a"), "text/markdown")),
                ("files", ("b.md", io.BytesIO(b"b"), "text/markdown")),
            ],
            data={"paths": ["docs/same.md", "docs/same.md"]},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 400, resp.text
        assert "duplicate_path_in_batch" in resp.text
        # Nothing was created.
        listing = c.get(
            f"/api/collections/{corpus_id}/files",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert listing.json()["files"] == []


class TestSourceAnchoredUpsert:
    """`source_stable_ids` (+ optional `source_doc_ids`, `source_sha256s`,
    `document_dates`) — the crawler-anchor upsert prerequisite for the
    fact-graph-over-Collections design (§6). The mapping table is
    Postgres-only; these tests exercise the DuckDB-backed default app, where
    every one of these fields is either omitted (byte-identical to today) or
    triggers the typed 501 before any file is touched. End-to-end PG-backed
    behavior (stable-id matching, mapping upserts) lives in
    tests/db_pg/test_collections_upsert_pg.py."""

    @pytest.fixture(autouse=True)
    def _pin_duckdb_backend(self, duckdb_backend_pinned):
        """Resolve DuckDB regardless of a `tests/db_pg/` test having run
        earlier in this worker process (issue #1658)."""

    def _create_and_grant(self, seeded_app, name: str = "Source Upsert Target"):
        c = seeded_app["client"]
        cr = c.post(
            "/api/collections",
            json={"name": name},
            headers=_auth(seeded_app["analyst_token"]),
        )
        corpus_id = cr.json()["id"]
        _seed_collection_grant(corpus_id, "analyst1")
        return corpus_id

    @pytest.mark.parametrize(
        ("names", "data", "field"),
        [
            pytest.param(["a", "b"], {"source_stable_ids": "graph:only-one"}, "source_stable_ids", id="stable_ids"),
            pytest.param(
                ["a", "b"],
                {"source_stable_ids": ["graph:a", "graph:b"], "source_doc_ids": ["doc-a"]},
                "source_doc_ids",
                id="doc_ids",
            ),
            pytest.param(["a"], {"source_sha256s": ["sha-a", "sha-b"]}, "source_sha256s", id="sha256s"),
            pytest.param(
                ["a"], {"document_dates": ["2026-01-01", "2026-01-02"]}, "document_dates", id="document_dates"
            ),
        ],
    )
    def test_parallel_list_length_mismatch_rejected(self, seeded_app, names, data, field):
        c = seeded_app["client"]
        corpus_id = self._create_and_grant(seeded_app)
        resp = c.post(
            f"/api/collections/{corpus_id}/files",
            files=[("files", (f"{n}.md", io.BytesIO(n.encode()), "text/markdown")) for n in names],
            data=data,
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 400, resp.text
        assert f"{field}_length_mismatch" in resp.text

    def test_source_stable_ids_on_duckdb_backend_yields_typed_501(self, seeded_app):
        """The mapping table is PG-only — supplying `source_stable_ids` on a
        DuckDB-backed instance must fail clean (typed 501), before any file
        is written, never a raw 500 or a silent partial upload."""
        c = seeded_app["client"]
        corpus_id = self._create_and_grant(seeded_app)
        resp = c.post(
            f"/api/collections/{corpus_id}/files",
            files={"files": ("a.md", io.BytesIO(b"content"), "text/markdown")},
            data={"source_stable_ids": "graph:abc123"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 501, resp.text
        body = resp.json()
        assert body["error"] == "requires_postgres_backend"

        # Nothing was created — the 501 fired before any file was touched.
        listing = c.get(
            f"/api/collections/{corpus_id}/files",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert listing.json()["files"] == []

    def test_duplicate_source_stable_id_in_same_batch_rejected(self, seeded_app):
        """Two files in one request sharing a `source_stable_id` would have
        the second resolve to — and update in place — the first's row: the
        first file's bytes are lost and both response entries carry the same
        `file_id`. Same failure mode as `duplicate_path_in_batch`, so the
        same up-front 400 (Devin Review on #1655).

        Runs on the DuckDB-backed app on purpose: the guard is request
        validation and fires BEFORE the PG-only mapping repo is resolved, so
        a malformed batch is rejected identically on either backend.
        """
        c = seeded_app["client"]
        corpus_id = self._create_and_grant(seeded_app, "Duplicate Stable Id Batch")
        resp = c.post(
            f"/api/collections/{corpus_id}/files",
            files=[
                ("files", ("a.md", io.BytesIO(b"a"), "text/markdown")),
                ("files", ("b.md", io.BytesIO(b"b"), "text/markdown")),
            ],
            data={"source_stable_ids": ["graph:same", "graph:same"]},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 400, resp.text
        assert "duplicate_source_stable_id_in_batch" in resp.text
        # Nothing was created — the guard fires before any file is stored.
        listing = c.get(
            f"/api/collections/{corpus_id}/files",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert listing.json()["files"] == []

    def test_distinct_and_blank_source_stable_ids_are_not_duplicates(self, seeded_app):
        """Only NON-BLANK stable ids collide — several files may legitimately
        carry no stable id at all in the same batch (mirrors the `paths`
        guard, which ignores blanks). Reaching the PG-only 501 proves the
        duplicate guard did not fire."""
        c = seeded_app["client"]
        corpus_id = self._create_and_grant(seeded_app, "Blank Stable Ids Batch")
        resp = c.post(
            f"/api/collections/{corpus_id}/files",
            files=[
                ("files", ("a.md", io.BytesIO(b"a"), "text/markdown")),
                ("files", ("b.md", io.BytesIO(b"b"), "text/markdown")),
                ("files", ("c.md", io.BytesIO(b"c"), "text/markdown")),
            ],
            data={"source_stable_ids": ["graph:a", "", "  "]},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 501, resp.text
        assert resp.json()["error"] == "requires_postgres_backend"

    def test_omitting_source_stable_ids_is_byte_identical_to_today(self, seeded_app):
        """Omitting the field entirely never resolves the PG-only repo — the
        plain `paths` upsert flow keeps working on a DuckDB-backed instance."""
        c = seeded_app["client"]
        corpus_id = self._create_and_grant(seeded_app)
        resp = c.post(
            f"/api/collections/{corpus_id}/files",
            files={"files": ("a.md", io.BytesIO(b"content"), "text/markdown")},
            data={"paths": "docs/a.md"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 201, resp.text
        assert resp.json()[0]["path"] == "docs/a.md"


# ---------------------------------------------------------------------------
# Preview — GET …/files/{file_id}/preview  +  …/raw
# ---------------------------------------------------------------------------


class TestFilePreview:
    """The Library's file-preview contract.

    One JSON endpoint tells the client what to show (`kind`), and a separate
    raw endpoint streams only the formats a browser can safely draw itself.
    The split is the security boundary: uploads accept `.html`, so what is
    streamed inline can never be decided by the uploader.
    """

    def _collection(self, seeded_app, name: str) -> str:
        r = seeded_app["client"].post("/api/collections", json={"name": name}, headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def _upload(self, seeded_app, cid: str, filename: str, body: bytes, ctype: str) -> str:
        r = seeded_app["client"].post(
            f"/api/collections/{cid}/files",
            files={"files": (filename, io.BytesIO(body), ctype)},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert r.status_code in (200, 201, 422), r.text
        return r.json()[0]["file_id"]

    def test_textual_file_previews_its_own_bytes(self, seeded_app):
        cid = self._collection(seeded_app, "Preview Text")
        fid = self._upload(seeded_app, cid, "notes.md", b"# Title\n\nbody text", "text/markdown")

        r = seeded_app["client"].get(
            f"/api/collections/{cid}/files/{fid}/preview", headers=_auth(seeded_app["admin_token"])
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["kind"] == "text"
        assert body["source"] == "file"
        assert "# Title" in body["text"]
        assert body["truncated"] is False
        assert body["filename"] == "notes.md"

    def test_textual_row_with_no_blob_explains_itself_instead_of_erroring(self, seeded_app):
        """A textual row can legitimately have no bytes on disk, and the modal
        must still say why rather than fail.

        An oversize or empty upload is recorded `rejected` with
        `storage_path=None` but keeps the extension derived from its filename —
        so the row looks textual while having nothing to read. Resolving the
        blob fatally here returned 404 `file_blob_missing`, which the modal
        renders as its generic "The preview could not be loaded.", burying the
        one useful answer: that ingestion rejected the file. Non-textual
        formats already degraded correctly; this makes the textual branch
        behave the same.
        """
        from pathlib import Path

        from src.repositories import corpus_files_repo

        cid = self._collection(seeded_app, "Preview No Blob")
        fid = self._upload(seeded_app, cid, "notes.md", b"real bytes", "text/markdown")
        # A stored path can outlive its bytes; the row keeps its textual
        # extension either way, which is the state under test.
        stored = corpus_files_repo().get(fid).get("storage_path")
        assert stored, "upload should have stored a blob for this fixture to remove"
        Path(stored).unlink()

        r = seeded_app["client"].get(
            f"/api/collections/{cid}/files/{fid}/preview", headers=_auth(seeded_app["admin_token"])
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["filename"] == "notes.md"
        # Whichever graceful shape applies — never the 404 that the modal turns
        # into "The preview could not be loaded."
        assert body["kind"] in {"text", "none"}, body
        # Crucially not `source: "file"`: there is no file left to have read.
        assert body["source"] != "file", body
        if body["kind"] == "text":
            # Already ingested, so the extracted text is the better answer than
            # a status sentence — that is the point of falling through.
            assert body["source"] == "extracted"
            assert body["text"]
        else:
            assert body["reason"], "a kind='none' preview must say why"

    def test_long_text_is_truncated_not_streamed_whole(self, seeded_app):
        """A preview is a glance: a big file comes back capped, and says so."""
        from app.api.collections import _PREVIEW_MAX_CHARS

        cid = self._collection(seeded_app, "Preview Long")
        fid = self._upload(seeded_app, cid, "big.txt", b"x" * (_PREVIEW_MAX_CHARS + 5000), "text/plain")

        body = (
            seeded_app["client"]
            .get(f"/api/collections/{cid}/files/{fid}/preview", headers=_auth(seeded_app["admin_token"]))
            .json()
        )
        assert body["kind"] == "text"
        assert body["truncated"] is True
        assert len(body["text"]) == _PREVIEW_MAX_CHARS
        # The glance is a page, not a wall: the response says where the next
        # one starts and how much text there is in all.
        assert body["offset"] == 0
        assert body["next_offset"] == _PREVIEW_MAX_CHARS
        assert body["total_chars"] == _PREVIEW_MAX_CHARS + 5000

    def test_find_moves_the_page_to_the_passage_and_marks_it(self, seeded_app):
        from app.api.collections import _PREVIEW_MAX_CHARS

        cid = self._collection(seeded_app, "Preview Find")
        body_text = ("filler line\n" * 3000) + "The renewal fee is\n  40 000 EUR per year.\n" + ("tail\n" * 50)
        fid = self._upload(seeded_app, cid, "sow.md", body_text.encode(), "text/markdown")

        body = (
            seeded_app["client"]
            .get(
                f"/api/collections/{cid}/files/{fid}/preview",
                params={"find": "the RENEWAL fee is 40 000 eur"},
                headers=_auth(seeded_app["admin_token"]),
            )
            .json()
        )
        assert body["offset"] > 0
        assert len(body["text"]) <= _PREVIEW_MAX_CHARS
        match = body["match"]
        assert body["text"][match["start"] : match["end"]].startswith("The renewal fee is")
        assert body["text"][match["start"] : match["end"]].endswith("40 000 EUR")
        assert match["start"] > 0

    def test_find_counts_the_match_in_utf16_and_respects_a_small_limit(self, seeded_app):
        cid = self._collection(seeded_app, "Preview Find Emoji")
        body_text = "Intro 😀😀 line\n" + ("pad\n" * 200) + "The renewal fee is 40 000 EUR.\n"
        fid = self._upload(seeded_app, cid, "emoji.md", body_text.encode(), "text/markdown")

        def preview(**params):
            return (
                seeded_app["client"]
                .get(
                    f"/api/collections/{cid}/files/{fid}/preview",
                    params={"find": "renewal fee is 40 000 EUR", **params},
                    headers=_auth(seeded_app["admin_token"]),
                )
                .json()
            )

        whole = preview(limit=50_000)
        units = whole["text"].encode("utf-16-le")
        match = whole["match"]
        assert units[match["start"] * 2 : match["end"] * 2].decode("utf-16-le") == "renewal fee is 40 000 EUR"

        small = preview(limit=40)
        assert small["match"]["start"] <= small["match"]["end"] <= len(small["text"])

    def test_find_highlights_a_passage_whose_spacing_crosses_a_search_window(self, seeded_app):
        from app.api.collections import _LOCATE_WINDOW_CHARS

        cid = self._collection(seeded_app, "Preview Find Window Edge")
        lead = "x" * (_LOCATE_WINDOW_CHARS - 20)
        body_text = lead + "Renewal fee" + " " * 1660 + "applies.\nRenewal fee applies again.\n" + "tail\n" * 50
        fid = self._upload(seeded_app, cid, "report.txt", body_text.encode(), "text/plain")

        body = (
            seeded_app["client"]
            .get(
                f"/api/collections/{cid}/files/{fid}/preview",
                params={"find": "renewal fee applies"},
                headers=_auth(seeded_app["admin_token"]),
            )
            .json()
        )
        match = body["match"]
        marked = body["text"][match["start"] : match["end"]]
        assert marked.startswith("Renewal fee")
        assert marked.endswith("applies")
        assert body["offset"] + match["start"] == len(lead)

    def test_find_in_html_falls_back_to_the_indexed_text(self, seeded_app):
        cid = self._collection(seeded_app, "Preview Find Html")
        page = b"<html><body><p>Intro.</p><p>The <strong>renewal</strong> fee is due Friday.</p></body></html>"
        fid = self._upload(seeded_app, cid, "terms.html", page, "text/html")
        from app.api.collections import _extracted_text

        found = re.search(r"The\W+renewal.*?Friday\.", _extracted_text(fid), re.DOTALL)
        assert found
        indexed = found.group(0)
        assert indexed not in page.decode()

        body = (
            seeded_app["client"]
            .get(
                f"/api/collections/{cid}/files/{fid}/preview",
                params={"find": indexed},
                headers=_auth(seeded_app["admin_token"]),
            )
            .json()
        )
        assert body["source"] == "extracted"
        match = body["match"]
        assert body["text"][match["start"] : match["end"]] == indexed

    def test_find_that_is_not_there_changes_nothing(self, seeded_app):
        cid = self._collection(seeded_app, "Preview Find Miss")
        fid = self._upload(seeded_app, cid, "notes.md", b"short body", "text/markdown")

        body = (
            seeded_app["client"]
            .get(
                f"/api/collections/{cid}/files/{fid}/preview",
                params={"find": "nowhere in this file"},
                headers=_auth(seeded_app["admin_token"]),
            )
            .json()
        )
        assert body["text"] == "short body"
        assert body["offset"] == 0
        assert "match" not in body

    def test_preview_without_params_is_the_modal_contract(self, seeded_app):
        """The modal sends no query string and must see exactly what it
        always saw — plus the paging fields, which it ignores."""
        cid = self._collection(seeded_app, "Preview Default")
        fid = self._upload(seeded_app, cid, "notes.md", b"short body", "text/markdown")

        body = (
            seeded_app["client"]
            .get(f"/api/collections/{cid}/files/{fid}/preview", headers=_auth(seeded_app["admin_token"]))
            .json()
        )
        assert body["text"] == "short body"
        assert body["truncated"] is False
        assert body["offset"] == 0
        assert body["next_offset"] is None
        assert body["total_chars"] == len("short body")

    def test_textual_file_pages_within_the_byte_window(self, seeded_app, monkeypatch):
        """A textual file is read off disk up to `_PREVIEW_READ_MAX_BYTES`.
        Pages walk that window; when the file continues past it the last
        page still says `truncated: true` — with no `next_offset`, because
        the endpoint cannot reach further — and `total_chars` counts only
        what is reachable. A byte cap that paging silently hid would turn a
        prefix into "the file"."""
        monkeypatch.setattr("app.api.collections._PREVIEW_READ_MAX_BYTES", 64)
        cid = self._collection(seeded_app, "Preview Window")
        fid = self._upload(seeded_app, cid, "big.log", b"a" * 200, "text/plain")
        url = f"/api/collections/{cid}/files/{fid}/preview"
        tok = _auth(seeded_app["admin_token"])

        first = seeded_app["client"].get(url, params={"limit": 50}, headers=tok).json()
        assert first["text"] == "a" * 50
        assert first["next_offset"] == 50
        assert first["truncated"] is True
        assert first["total_chars"] == 64

        last = seeded_app["client"].get(url, params={"offset": 50, "limit": 50}, headers=tok).json()
        assert last["text"] == "a" * 14
        assert last["next_offset"] is None, "nothing past the byte window is reachable here"
        assert last["truncated"] is True, "…but the file DOES continue, and the response must say so"
        assert last["total_chars"] == 64

    def test_textual_file_inside_the_byte_window_ends_cleanly(self, seeded_app, monkeypatch):
        monkeypatch.setattr("app.api.collections._PREVIEW_READ_MAX_BYTES", 64)
        cid = self._collection(seeded_app, "Preview Window Fits")
        fid = self._upload(seeded_app, cid, "small.log", b"b" * 60, "text/plain")

        body = (
            seeded_app["client"]
            .get(
                f"/api/collections/{cid}/files/{fid}/preview",
                params={"offset": 50},
                headers=_auth(seeded_app["admin_token"]),
            )
            .json()
        )
        assert body["text"] == "b" * 10
        assert body["next_offset"] is None
        assert body["truncated"] is False
        assert body["total_chars"] == 60

    def test_a_textless_preview_still_carries_the_paging_fields(self, seeded_app):
        """One shape for every `kind`, so a paging client never branches on
        whether the fields exist."""
        cid = self._collection(seeded_app, "Preview None Paging")
        fid = self._upload(seeded_app, cid, "deck.pptx", b"PK\x03\x04 fake", "application/octet-stream")

        body = (
            seeded_app["client"]
            .get(f"/api/collections/{cid}/files/{fid}/preview", headers=_auth(seeded_app["admin_token"]))
            .json()
        )
        assert body["kind"] == "none"
        assert body["offset"] == 0
        assert body["next_offset"] is None
        assert body["total_chars"] == 0

    def test_image_previews_through_the_raw_endpoint(self, seeded_app):
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 40
        cid = self._collection(seeded_app, "Preview Image")
        fid = self._upload(seeded_app, cid, "shot.png", png, "image/png")

        c = seeded_app["client"]
        body = c.get(f"/api/collections/{cid}/files/{fid}/preview", headers=_auth(seeded_app["admin_token"])).json()
        assert body["kind"] == "image"
        assert body["raw_url"] == f"/api/collections/{cid}/files/{fid}/raw"

        raw = c.get(body["raw_url"], headers=_auth(seeded_app["admin_token"]))
        assert raw.status_code == 200, raw.text
        assert raw.headers["content-type"] == "image/png"
        assert raw.headers["content-disposition"].startswith("inline")
        assert raw.headers["x-content-type-options"] == "nosniff"
        assert raw.content == png

    def test_pdf_previews_inline(self, seeded_app):
        cid = self._collection(seeded_app, "Preview Pdf")
        fid = self._upload(seeded_app, cid, "deck.pdf", b"%PDF-1.4 body", "application/pdf")

        c = seeded_app["client"]
        body = c.get(f"/api/collections/{cid}/files/{fid}/preview", headers=_auth(seeded_app["admin_token"])).json()
        assert body["kind"] == "pdf"
        raw = c.get(body["raw_url"], headers=_auth(seeded_app["admin_token"]))
        assert raw.headers["content-type"] == "application/pdf"
        # The modal draws a PDF in a same-origin iframe, so this one response
        # must narrow the app-wide DENY / frame-ancestors 'none' defaults to
        # SELF — otherwise the viewer is blocked by our own security headers.
        assert raw.headers["x-frame-options"] == "SAMEORIGIN"
        assert "frame-ancestors 'self'" in raw.headers["content-security-policy"]
        assert raw.headers["x-content-type-options"] == "nosniff"

    def test_uploaded_html_is_never_streamed_inline(self, seeded_app):
        """The XSS boundary: an uploaded .html previews as SOURCE TEXT, and the
        raw endpoint only ever hands it back as an octet-stream attachment —
        serving it inline from our origin would run the uploader's script
        against every viewer."""
        cid = self._collection(seeded_app, "Preview Html")
        fid = self._upload(seeded_app, cid, "evil.html", b"<script>alert(document.cookie)</script>", "text/html")

        c = seeded_app["client"]
        body = c.get(f"/api/collections/{cid}/files/{fid}/preview", headers=_auth(seeded_app["admin_token"])).json()
        assert body["kind"] == "text"  # shown as source in a <pre>, never rendered
        assert body["raw_url"] is None
        assert "<script>" in body["text"]

        raw = c.get(f"/api/collections/{cid}/files/{fid}/raw", headers=_auth(seeded_app["admin_token"]))
        assert raw.status_code == 200, raw.text
        assert raw.headers["content-disposition"].startswith("attachment")
        assert raw.headers["content-type"] == "application/octet-stream"
        assert raw.headers["x-content-type-options"] == "nosniff"
        assert raw.content == b"<script>alert(document.cookie)</script>"

    @pytest.mark.parametrize(
        "filename,body,ctype,expected_type",
        [
            ("policy.docx", b"PK\x03\x04 docx bytes", "application/octet-stream", None),
            ("data.csv", b"a,b\n1,2\n", "text/csv", "text/csv"),
            ("notes.json", b'{"a": 1}', "application/json", "application/json"),
            ("mail.eml", b"Subject: hi\r\n\r\nbody", "message/rfc822", "message/rfc822"),
        ],
    )
    def test_original_bytes_can_be_downloaded(self, seeded_app, filename, body, ctype, expected_type):
        cid = self._collection(seeded_app, f"Download {filename}")
        fid = self._upload(seeded_app, cid, filename, body, ctype)

        raw = seeded_app["client"].get(
            f"/api/collections/{cid}/files/{fid}/raw", headers=_auth(seeded_app["admin_token"])
        )
        assert raw.status_code == 200, raw.text
        assert raw.content == body
        assert raw.headers["content-disposition"] == f'attachment; filename="{filename}"'
        assert raw.headers["x-content-type-options"] == "nosniff"
        if expected_type:
            assert raw.headers["content-type"].startswith(expected_type)

    @pytest.mark.parametrize("filename,file_type", [("report.xlsx", "xlsx"), ("deck.pptx", "pptx")])
    def test_office_formats_download_their_stored_bytes(self, seeded_app, filename, file_type):
        from src.db import _get_data_dir
        from src.repositories import corpus_files_repo

        cid = self._collection(seeded_app, f"Download {file_type}")
        blob = _get_data_dir() / "file_corpora" / f"{file_type}-blob.{file_type}"
        blob.parent.mkdir(parents=True, exist_ok=True)
        body = b"PK\x03\x04 office bytes"
        blob.write_bytes(body)
        fid = corpus_files_repo().add(
            corpus_id=cid,
            filename=filename,
            sha256="s",
            file_type=file_type,
            size_bytes=len(body),
            storage_path=str(blob),
        )

        raw = seeded_app["client"].get(
            f"/api/collections/{cid}/files/{fid}/raw", headers=_auth(seeded_app["admin_token"])
        )
        assert raw.status_code == 200, raw.text
        assert raw.content == body
        assert raw.headers["content-disposition"] == f'attachment; filename="{filename}"'
        assert raw.headers["x-content-type-options"] == "nosniff"

    def test_an_archive_downloads_as_the_original_zip(self, seeded_app):
        import zipfile

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("inner.txt", "inside")
        body = buf.getvalue()
        cid = self._collection(seeded_app, "Download Zip")
        fid = self._upload(seeded_app, cid, "bundle.zip", body, "application/zip")

        raw = seeded_app["client"].get(
            f"/api/collections/{cid}/files/{fid}/raw", headers=_auth(seeded_app["admin_token"])
        )
        assert raw.status_code == 200, raw.text
        assert raw.content == body
        assert raw.headers["content-disposition"].startswith("attachment")

    def test_download_flag_turns_an_inline_image_into_an_attachment(self, seeded_app):
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 40
        cid = self._collection(seeded_app, "Download Image")
        fid = self._upload(seeded_app, cid, "shot.png", png, "image/png")

        c = seeded_app["client"]
        tok = _auth(seeded_app["admin_token"])
        inline = c.get(f"/api/collections/{cid}/files/{fid}/raw", headers=tok)
        assert inline.headers["content-disposition"].startswith("inline")

        attached = c.get(f"/api/collections/{cid}/files/{fid}/raw", params={"download": "true"}, headers=tok)
        assert attached.status_code == 200, attached.text
        assert attached.content == png
        assert attached.headers["content-disposition"] == 'attachment; filename="shot.png"'
        assert attached.headers["content-type"] == "image/png"
        assert attached.headers["x-content-type-options"] == "nosniff"

    def test_download_is_denied_exactly_like_the_preview(self, seeded_app):
        cid = self._collection(seeded_app, "Download Private")
        fid = self._upload(seeded_app, cid, "secret.docx", b"PK\x03\x04 classified", "application/octet-stream")

        c = seeded_app["client"]
        other = _auth(seeded_app["analyst_token"])
        assert c.get(f"/api/collections/{cid}/files/{fid}/preview", headers=other).status_code == 404
        denied = c.get(f"/api/collections/{cid}/files/{fid}/raw", headers=other)
        assert denied.status_code == 404
        assert denied.json()["detail"] == "file_not_found"
        assert b"classified" not in denied.content

    def test_download_without_a_blob_is_a_404(self, seeded_app):
        from src.repositories import corpus_files_repo

        cid = self._collection(seeded_app, "Download No Blob")
        fid = corpus_files_repo().add(
            corpus_id=cid,
            filename="gone.docx",
            sha256="s",
            file_type="docx",
            size_bytes=10,
            storage_path=None,
        )

        raw = seeded_app["client"].get(
            f"/api/collections/{cid}/files/{fid}/raw", headers=_auth(seeded_app["admin_token"])
        )
        assert raw.status_code == 404
        assert raw.json()["detail"] == "file_blob_missing"

    def test_a_hostile_filename_cannot_shape_the_content_disposition(self, seeded_app):
        from src.repositories import corpus_files_repo

        cid = self._collection(seeded_app, "Download Hostile Name")
        original = self._upload(seeded_app, cid, "plain.docx", b"PK\x03\x04 body", "application/octet-stream")
        fid = corpus_files_repo().add(
            corpus_id=cid,
            filename='../../etc/pass"wd\r\nSet-Cookie: x=1.docx',
            sha256="s",
            file_type="docx",
            size_bytes=10,
            storage_path=corpus_files_repo().get(original)["storage_path"],
        )

        raw = seeded_app["client"].get(
            f"/api/collections/{cid}/files/{fid}/raw", headers=_auth(seeded_app["admin_token"])
        )
        assert raw.status_code == 200, raw.text
        disposition = raw.headers["content-disposition"]
        assert disposition.startswith("attachment; filename")
        assert "\r" not in disposition and "\n" not in disposition
        assert "/" not in disposition
        assert "set-cookie" not in {k.lower() for k in raw.headers}

    def test_a_unicode_filename_survives_in_an_rfc5987_header(self, seeded_app):
        cid = self._collection(seeded_app, "Download Unicode")
        fid = self._upload(seeded_app, cid, "smlouva-č.docx", b"PK\x03\x04 body", "application/octet-stream")

        raw = seeded_app["client"].get(
            f"/api/collections/{cid}/files/{fid}/raw", headers=_auth(seeded_app["admin_token"])
        )
        assert raw.status_code == 200, raw.text
        assert raw.headers["content-disposition"] == "attachment; filename*=utf-8''smlouva-%C4%8D.docx"
        assert raw.content == b"PK\x03\x04 body"

    def test_binary_format_previews_its_extracted_text(self, seeded_app):
        """A .docx has no readable bytes — its preview is the text ingestion
        already extracted, labelled as such."""
        from src.repositories import corpus_chunks_repo, corpus_files_repo

        cid = self._collection(seeded_app, "Preview Extracted")
        fid = corpus_files_repo().add(
            corpus_id=cid,
            filename="report.docx",
            sha256="s",
            file_type="docx",
            size_bytes=10,
            storage_path=None,
        )
        corpus_chunks_repo().add_many(
            [{"corpus_id": cid, "file_id": fid, "ordinal": 0, "text": "quarterly revenue grew"}]
        )

        body = (
            seeded_app["client"]
            .get(f"/api/collections/{cid}/files/{fid}/preview", headers=_auth(seeded_app["admin_token"]))
            .json()
        )
        assert body["kind"] == "text"
        assert body["source"] == "extracted"
        assert "quarterly revenue grew" in body["text"]

    def test_unpreviewable_file_says_why(self, seeded_app):
        """No bytes we can draw and no extracted text yet → an explicit reason,
        in the words the modal shows, not an empty box."""
        from src.repositories import corpus_files_repo

        cid = self._collection(seeded_app, "Preview None")
        fid = corpus_files_repo().add(
            corpus_id=cid,
            filename="archive.zip",
            sha256="s",
            file_type="zip",
            size_bytes=10,
            storage_path=None,
        )

        body = (
            seeded_app["client"]
            .get(f"/api/collections/{cid}/files/{fid}/preview", headers=_auth(seeded_app["admin_token"]))
            .json()
        )
        assert body["kind"] == "none"
        assert body["reason"]
        assert "indexed" in body["reason"]

    def test_preview_404s_for_wrong_collection_and_unknown_file(self, seeded_app):
        cid = self._collection(seeded_app, "Preview Guard A")
        other = self._collection(seeded_app, "Preview Guard B")
        fid = self._upload(seeded_app, cid, "n.txt", b"hi", "text/plain")

        c = seeded_app["client"]
        tok = _auth(seeded_app["admin_token"])
        assert c.get(f"/api/collections/{other}/files/{fid}/preview", headers=tok).status_code == 404
        assert c.get(f"/api/collections/{cid}/files/cf_nope/preview", headers=tok).status_code == 404
        assert c.get(f"/api/collections/{other}/files/{fid}/raw", headers=tok).status_code == 404

    def test_preview_404s_without_access(self, seeded_app):
        """404, not 403 — an outsider can't tell the file exists."""
        cid = self._collection(seeded_app, "Preview Private")
        fid = self._upload(seeded_app, cid, "secret.txt", b"classified", "text/plain")

        c = seeded_app["client"]
        other = _auth(seeded_app["analyst_token"])
        assert c.get(f"/api/collections/{cid}/files/{fid}/preview", headers=other).status_code == 404
        assert c.get(f"/api/collections/{cid}/files/{fid}/raw", headers=other).status_code == 404

    def test_a_file_shared_out_of_its_folder_is_previewable(self, seeded_app):
        """Per-file sharing has to carry the preview with it: the recipient holds
        no grant on the parent collection, so a collection-only rule would share
        a file nobody but its owner can open."""
        cid = self._collection(seeded_app, "Preview Shared File")
        fid = self._upload(seeded_app, cid, "shared.txt", b"for you", "text/plain")

        c = seeded_app["client"]
        gs = c.get("/api/sharing/groups", headers=_auth(seeded_app["admin_token"])).json()
        everyone = next(g for g in gs if g["is_everyone"])
        r = c.put(
            f"/api/sharing/corpus_file/{fid}",
            json={"group_ids": [everyone["id"]]},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert r.status_code == 200, r.text

        _seed_everyone_membership("analyst1")
        body = c.get(f"/api/collections/{cid}/files/{fid}/preview", headers=_auth(seeded_app["analyst_token"]))
        assert body.status_code == 200, body.text
        assert body.json()["text"] == "for you"

    def test_restricted_principal_is_held_to_its_intersection(self, seeded_app):
        """A co-session caller is not a user dict — ``user['id']`` would crash it
        (the /api/collections list regression above) — and its authority is its
        intersection, so a collection outside that set previews as 404 even
        though the underlying owner is an admin."""
        import pytest
        from fastapi import HTTPException as _HTTPException

        from app.api.collections import preview_file
        from app.auth.session_principal import AgentPrincipal
        from src.repositories import corpus_files_repo, file_corpora_repo

        repo = file_corpora_repo()
        inside = repo.create(name="SP Preview In", slug="sp-preview-in", description=None, created_by="admin1")
        outside = repo.create(name="SP Preview Out", slug="sp-preview-out", description=None, created_by="admin1")
        fid_in = corpus_files_repo().add(
            corpus_id=inside, filename="in.txt", sha256="s", file_type="txt", size_bytes=1, storage_path=None
        )
        fid_out = corpus_files_repo().add(
            corpus_id=outside, filename="out.txt", sha256="s", file_type="txt", size_bytes=1, storage_path=None
        )
        principal = AgentPrincipal(
            session_id="chat_sp_preview",
            agent_id="agent-restricted",
            owner_user_id="analyst1",
            owner_email="analyst@test.com",
            intersection={"collection": frozenset({inside})},
        )

        # Inside the intersection: reached. These rows carry no blob, and a
        # textual row without one degrades to the explanatory shape rather than
        # erroring, so "the access gate let it through" now shows up as a real
        # response instead of as the next check's 404.
        inside_body = asyncio.run(preview_file(collection_id=inside, file_id=fid_in, user=principal))
        assert inside_body["kind"] == "none"
        assert inside_body["reason"]

        # Outside it: indistinguishable from "no such file".
        with pytest.raises(_HTTPException) as outside_err:
            asyncio.run(preview_file(collection_id=outside, file_id=fid_out, user=principal))
        assert outside_err.value.detail == "file_not_found"


class TestTieredAudienceDocumentText:
    """SharePoint ACL-mirroring Slice 4c (2026-08-30 plan, Task 11): a
    TIERED collection's document TEXT — raw bytes, text preview, and
    chunk-backed search snippets — is narrowed to the caller holding the
    scope's top audience class (or an admin); collection *reachability* is
    unaffected. See ``app.api.collections._document_text_visible``.
    """

    def _tiered_collection(self, seeded_app, name: str) -> tuple[str, str]:
        """A collection reachable by both ``analyst1`` and ``km_admin1``
        (Everyone grant) whose SharePoint scope carries two audience classes
        — ``full`` (most-privileged, held by ``analyst1`` alone via a
        dedicated group) and ``redacted`` (nobody). Same ``config.scopes``
        shape ``app/api/admin_sharepoint.py::confirm_scope`` persists (Task
        8), matching ``tests/test_audience_classes.py``'s seeding idiom.
        """
        import uuid

        from src.repositories import source_connections_repo, user_group_members_repo, user_groups_repo

        c = seeded_app["client"]
        r = c.post("/api/collections", json={"name": name}, headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 201, r.text
        cid = r.json()["id"]
        _seed_collection_grant(cid, "analyst1")
        _seed_collection_grant(cid, "km_admin1")

        top_group = user_groups_repo().create(name=f"top-{uuid.uuid4().hex[:8]}")["id"]
        user_group_members_repo().add_member("analyst1", top_group, source="admin", added_by="test")

        source_connections_repo().create(
            id=uuid.uuid4().hex,
            name=f"sp-{cid}",
            source_type="sharepoint",
            config={
                "scopes": [
                    {
                        "source_scope_id": f"drive:{cid}",
                        "display_path": name,
                        "collection_id": cid,
                        "audience_classes": [
                            {"name": "full", "group_ids": [top_group]},
                            {"name": "redacted", "group_ids": []},
                        ],
                    }
                ]
            },
        )
        return cid, top_group

    def _upload(self, seeded_app, cid: str, filename: str, body: bytes, ctype: str) -> str:
        """A scope-managed collection (`_tiered_collection` references it
        from `config.scopes`) accepts documents ONLY through the in-process
        pipeline — an interactive upload is 409 `collection_source_managed`
        by design, and the external producer's HTTP credential no longer
        exists. Simulate the pipeline by suspending the integrity rule for
        this one request; the refusal itself is covered by
        `test_upload_into_source_managed_collection_is_409`."""
        from unittest import mock

        with mock.patch("app.api.collections.source_managing_connection", return_value=None):
            r = seeded_app["client"].post(
                f"/api/collections/{cid}/files",
                files={"files": (filename, io.BytesIO(body), ctype)},
                headers=_auth(seeded_app["admin_token"]),
            )
        assert r.status_code in (200, 201, 422), r.text
        return r.json()[0]["file_id"]

    def test_scoped_chunk_reads_neighbors_and_respects_text_visibility(self, seeded_app):
        from src.repositories import corpus_chunks_repo, corpus_files_repo

        cid, _ = self._tiered_collection(seeded_app, "Design notes")
        fid = self._upload(seeded_app, cid, "notes.md", b"Original notes", "text/markdown")
        repo = corpus_chunks_repo()
        repo.delete_for_file(fid)
        repo.add_many(
            [
                {"corpus_id": cid, "file_id": fid, "ordinal": i, "text": t, "section_path": f"Section {i}"}
                for i, t in enumerate(("Other topic", "Workspace exchange", "Applies only when configured", "End"))
            ]
        )
        corpus_files_repo().set_status(fid, status="indexed")
        hit = repo.list_for_file(fid)[1]["id"]
        url = f"/api/collections/{cid}/files/{fid}/preview"
        r = seeded_app["client"].get(url, params={"chunk_id": hit}, headers=_auth(seeded_app["analyst_token"]))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["chunk_id"] == hit and body["source"] == "chunk"
        assert [p["section_path"] for p in body["chunks"]] == ["Section 0", "Section 1", "Section 2"]
        assert body["text"] == "Other topic\n\nWorkspace exchange\n\nApplies only when configured"
        denied = seeded_app["client"].get(url, params={"chunk_id": hit}, headers=_auth(seeded_app["km_admin_token"]))
        assert denied.status_code == 200 and denied.json()["text"] is None
        assert "chunks" not in denied.json()
        repo.delete_for_file(fid)
        stale = seeded_app["client"].get(url, params={"chunk_id": hit}, headers=_auth(seeded_app["analyst_token"]))
        assert stale.status_code == 404 and stale.json()["detail"] == "chunk_not_found"

    def test_top_class_caller_gets_raw_and_preview(self, seeded_app):
        cid, _top_group = self._tiered_collection(seeded_app, "Tiered Top")
        text_fid = self._upload(seeded_app, cid, "notes.md", b"# Title\n\ntop secret body", "text/markdown")
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 40
        img_fid = self._upload(seeded_app, cid, "shot.png", png, "image/png")

        c = seeded_app["client"]
        tok = _auth(seeded_app["analyst_token"])

        preview = c.get(f"/api/collections/{cid}/files/{text_fid}/preview", headers=tok)
        assert preview.status_code == 200, preview.text
        assert preview.json()["kind"] == "text"
        assert "top secret body" in preview.json()["text"]

        raw = c.get(f"/api/collections/{cid}/files/{img_fid}/raw", headers=tok)
        assert raw.status_code == 200, raw.text
        assert raw.content == png

    def test_lower_class_caller_gets_404_raw_and_no_text_preview(self, seeded_app):
        cid, _top_group = self._tiered_collection(seeded_app, "Tiered Lower")
        text_fid = self._upload(seeded_app, cid, "notes.md", b"# Title\n\ntop secret body", "text/markdown")
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 40
        img_fid = self._upload(seeded_app, cid, "shot.png", png, "image/png")

        c = seeded_app["client"]
        # km_admin1 holds the collection grant (reachable) but no audience class.
        tok = _auth(seeded_app["km_admin_token"])

        preview = c.get(f"/api/collections/{cid}/files/{text_fid}/preview", headers=tok)
        assert preview.status_code == 200, preview.text
        body = preview.json()
        assert body["kind"] == "none"
        assert body["reason"]
        assert body.get("text") is None

        raw = c.get(f"/api/collections/{cid}/files/{img_fid}/raw", headers=tok)
        assert raw.status_code == 404, raw.text
        assert raw.json()["detail"] == "file_not_found"

    def test_admin_sees_regardless_of_audience_class(self, seeded_app):
        cid, _top_group = self._tiered_collection(seeded_app, "Tiered Admin")
        text_fid = self._upload(seeded_app, cid, "notes.md", b"# Title\n\ntop secret body", "text/markdown")
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 40
        img_fid = self._upload(seeded_app, cid, "shot.png", png, "image/png")

        c = seeded_app["client"]
        tok = _auth(seeded_app["admin_token"])

        preview = c.get(f"/api/collections/{cid}/files/{text_fid}/preview", headers=tok)
        assert preview.status_code == 200, preview.text
        assert preview.json()["kind"] == "text"
        assert "top secret body" in preview.json()["text"]

        raw = c.get(f"/api/collections/{cid}/files/{img_fid}/raw", headers=tok)
        assert raw.status_code == 200, raw.text
        assert raw.content == png

    def test_search_excludes_tiered_chunks_below_top_class_admin_sees_all(self, seeded_app):
        cid, _top_group = self._tiered_collection(seeded_app, "Tiered Search")
        from src.repositories import corpus_chunks_repo, corpus_files_repo

        fid = corpus_files_repo().add(
            corpus_id=cid, filename="d.txt", sha256="s", file_type="txt", size_bytes=1, storage_path="/x"
        )
        corpus_chunks_repo().add_many(
            [{"corpus_id": cid, "file_id": fid, "ordinal": 0, "text": "the confidential keyword appears here"}]
        )

        c = seeded_app["client"]

        top = c.get(
            "/api/collections/search",
            params={"q": "confidential keyword"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert top.status_code == 200, top.text
        assert any("confidential" in (r.get("text") or "") for r in top.json()["results"])

        lower = c.get(
            "/api/collections/search",
            params={"q": "confidential keyword"},
            headers=_auth(seeded_app["km_admin_token"]),
        )
        assert lower.status_code == 200, lower.text
        # The collection is still reachable (Everyone grant) — the chunk is
        # silently excluded, not turned into an access-denied hint.
        assert lower.json()["results"] == []

        admin = c.get(
            "/api/collections/search",
            params={"q": "confidential keyword"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert admin.status_code == 200, admin.text
        assert any("confidential" in (r.get("text") or "") for r in admin.json()["results"])

    def test_plain_collection_regression_unchanged(self, seeded_app):
        """Non-tiered collection: raw/preview/search behave exactly as before
        Task 11 — ``top_class_for`` has no entry, so ``_document_text_visible``
        is always True and this is byte-for-byte the pre-existing behavior."""
        c = seeded_app["client"]
        r = c.post("/api/collections", json={"name": "Plain Regression"}, headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 201, r.text
        cid = r.json()["id"]
        _seed_collection_grant(cid, "analyst1")
        fid = self._upload(seeded_app, cid, "notes.md", b"plain text body", "text/markdown")

        tok = _auth(seeded_app["analyst_token"])
        preview = c.get(f"/api/collections/{cid}/files/{fid}/preview", headers=tok)
        assert preview.status_code == 200, preview.text
        assert preview.json()["kind"] == "text"
        assert "plain text body" in preview.json()["text"]


class TestListingPastTheRepoCap:
    """A 201st collection is still listed and still authorized.

    ``file_corpora_repo().list()`` defaults to ``limit=200``. Two surfaces read
    it for "every live corpus": the listing itself, and
    ``accessible_collection_ids``, which builds the *owned* half of an
    authorization decision from it. Truncation there fails closed — the owner
    of the 201st collection is told they have no access — which reads as a
    broken grant rather than as a cut-off list.

    Filler names sort before the target so the target is exactly the row an
    ``ORDER BY name LIMIT 200`` drops.
    """

    _FILLER = 200
    _TARGET_NAME = "zzz-owned-by-analyst"

    def _seed(self, owner: str) -> str:
        from src.repositories import file_corpora_repo

        repo = file_corpora_repo()
        for i in range(self._FILLER):
            repo.create(name=f"coll-{i:03d}", slug=f"coll-{i:03d}", description=None, created_by="somebody-else")
        return repo.create(
            name=self._TARGET_NAME,
            slug="zzz-owned-by-analyst",
            description=None,
            created_by=owner,
        )

    def test_owner_of_201st_collection_is_granted_access(self, seeded_app):
        """The authorization input must see past the cap."""
        from app.auth.access import accessible_collection_ids

        target = self._seed(owner="analyst1")
        allowed = accessible_collection_ids({"id": "analyst1", "email": "analyst@test.com"})
        assert allowed is not None, "analyst is not admin — expected a concrete set"
        assert target in allowed

    def test_owner_sees_201st_collection_in_listing(self, seeded_app):
        c = seeded_app["client"]
        target = self._seed(owner="analyst1")
        resp = c.get("/api/collections", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200, resp.text
        assert target in {item["id"] for item in resp.json()["items"]}

    def test_admin_listing_is_not_truncated(self, seeded_app):
        c = seeded_app["client"]
        target = self._seed(owner="somebody-else")
        resp = c.get("/api/collections", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200, resp.text
        items = resp.json()["items"]
        assert len(items) == self._FILLER + 1
        assert target in {item["id"] for item in items}


class TestSourceManagedCollections:
    """A collection referenced by a source connection's confirmed scope is
    fed by that source's pipeline — an interactive upload into it is refused
    with a typed 409 (`collection_source_managed`), for ADMINS TOO: this is
    an integrity rule, not an access rule, and the likeliest accidental
    uploader is the admin who confirmed the scope. A hand-added file would
    pollute the crawled corpus and, on an anonymize-marked scope, bypass the
    anonymizer entirely (the facts-ingest declaration gate never sees plain
    file uploads). The producer's own scoped credential keeps working, and a
    collection orphaned by unticking its scope becomes an ordinary editable
    collection again."""

    def _seed_managed(self, seeded_app, *, corpus_name: str, connection_id: str, connection_name="Corp SharePoint"):
        from src.repositories import source_connections_repo

        c = seeded_app["client"]
        cr = c.post("/api/collections", json={"name": corpus_name}, headers=_auth(seeded_app["admin_token"]))
        assert cr.status_code == 201, cr.text
        corpus_id = cr.json()["id"]
        source_connections_repo().create(
            id=connection_id,
            name=connection_name,
            source_type="sharepoint",
            config={
                "tenant_id": "tenant-1",
                "client_id": "client-1",
                "scopes": [
                    {
                        "source_scope_id": "site,abc,def",
                        "display_path": "Corp Site",
                        "anonymize": False,
                        "collection_id": corpus_id,
                    }
                ],
            },
        )
        return corpus_id

    def _upload(self, seeded_app, corpus_id: str, token: str):
        return seeded_app["client"].post(
            f"/api/collections/{corpus_id}/files",
            files={"files": ("notes.txt", io.BytesIO(b"hello world"), "text/plain")},
            headers=_auth(token),
        )

    def test_admin_upload_into_source_managed_collection_is_409(self, seeded_app):
        corpus_id = self._seed_managed(seeded_app, corpus_name="Managed Admin", connection_id="conn-sm-1")
        resp = self._upload(seeded_app, corpus_id, seeded_app["admin_token"])
        assert resp.status_code == 409, resp.text
        detail = resp.json()["detail"]
        assert detail["error"] == "collection_source_managed"
        assert detail["connection"] == "Corp SharePoint"

    def test_admin_edit_of_a_source_managed_collection_is_409(self, seeded_app):
        """Same integrity rule as the upload above, one step further: the name
        and description are derived from the source scope, so an edit here
        would be reverted by the next sync rather than kept."""
        corpus_id = self._seed_managed(seeded_app, corpus_name="Managed Rename", connection_id="conn-sm-edit")
        resp = seeded_app["client"].patch(
            f"/api/collections/{corpus_id}",
            json={"name": "Renamed By Hand"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 409, resp.text
        detail = resp.json()["detail"]
        assert detail["error"] == "collection_source_managed"
        assert detail["connection"] == "Corp SharePoint"
        # The message explains the EDIT, not an upload nobody attempted.
        assert "sync" in detail["message"]

    def test_orphaned_collection_is_editable_again(self, seeded_app):
        """Unticking the scope orphans the collection — from then on it is an
        ordinary collection and manual uploads work, which is also what makes
        the wizard's 409 hint ('unselect the scope first') honest."""
        from src.repositories import source_connections_repo

        corpus_id = self._seed_managed(seeded_app, corpus_name="Managed Orphan", connection_id="conn-sm-4")
        repo = source_connections_repo()
        row = repo.get("conn-sm-4")
        repo.update("conn-sm-4", config={**row["config"], "scopes": []})
        resp = self._upload(seeded_app, corpus_id, seeded_app["admin_token"])
        assert resp.status_code == 201, resp.text

    def test_unreadable_connections_table_refuses_the_write_not_waves_it_through(self, seeded_app, monkeypatch):
        """CWE-703 (Devin Review on #2577): the guard's read of the
        connections table fails CLOSED. Before, a repository failure raised
        and the upload never ran; a fail-soft shared read would have turned
        that into "no managing connection" and let the upload through. The
        answer is a typed 503, never a 201 — and never a raw 500 either."""
        corpus_id = self._seed_managed(seeded_app, corpus_name="Managed Unreadable", connection_id="conn-sm-503")

        class _BrokenRepo:
            def list(self, *a, **k):
                raise RuntimeError("relation source_connections does not exist")

        monkeypatch.setattr("src.repositories.source_connections_repo", lambda: _BrokenRepo())
        resp = self._upload(seeded_app, corpus_id, seeded_app["admin_token"])
        assert resp.status_code == 503, resp.text
        assert resp.json()["detail"]["error"] == "collection_source_unavailable"
        # The read side stays soft: the same broken table costs the listing
        # its labels, not its 200.
        listed = seeded_app["client"].get("/api/collections", headers=_auth(seeded_app["admin_token"]))
        assert listed.status_code == 200, listed.text
        assert all(i["source"] is None for i in listed.json()["items"])

    def test_move_into_source_managed_collection_is_409(self, seeded_app):
        c = seeded_app["client"]
        managed_id = self._seed_managed(seeded_app, corpus_name="Managed Move Target", connection_id="conn-sm-5")
        cr = c.post("/api/collections", json={"name": "Move Source"}, headers=_auth(seeded_app["admin_token"]))
        source_id = cr.json()["id"]
        up = self._upload(seeded_app, source_id, seeded_app["admin_token"])
        file_id = up.json()[0]["file_id"]
        resp = c.post(
            f"/api/collections/{source_id}/files/{file_id}/move",
            json={"target_collection_id": managed_id},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"]["error"] == "collection_source_managed"


# ---------------------------------------------------------------------------
# SharePoint source-ACL ingest gate (2026-08-31 plan, Task 5 —
# connectors/sharepoint/ingest_gate.py) wired into this upload endpoint —
# refuses (before any byte is stored) a file whose `paths` entry sits under a
# SharePoint connection's excluded subtree.
# ---------------------------------------------------------------------------


def _seed_sharepoint_scope(corpus_id: str, *, connection_id: str) -> None:
    from src.repositories import source_connections_repo

    source_connections_repo().create(
        id=connection_id,
        name=f"SP Gate {connection_id}",
        source_type="sharepoint",
        config={
            "tenant_id": "tenant-1",
            "client_id": "client-1",
            "scopes": [
                {
                    "source_scope_id": "root-1",
                    "display_path": "Site/Documents",
                    "anonymize": False,
                    "collection_id": corpus_id,
                    "drive_id": "d1",
                    "access_mode": "mirrored",
                    "excluded_subtrees": [
                        {
                            "item_id": "X",
                            "path": "Secret",
                            "rel_path": "Secret",
                            "kind": "folder",
                            "detected_at": "2026-08-31T00:00:00+00:00",
                        }
                    ],
                }
            ],
        },
    )


class TestSharePointIngestGateUpload:
    """The exclusion gate's real caller is the in-process pipeline — since
    the source-managed gate (`TestSourceManagedCollections` above), an
    interactive upload into a scope-referenced collection is refused
    outright with 409, and the external producer's HTTP credential no
    longer exists. Each upload here suspends the source-managed integrity
    rule (mock) to reach the exclusion gate, exactly like the pipeline's
    own in-process path does by never going over HTTP."""

    @staticmethod
    def _gate_upload(client, corpus_id: str, **kwargs):
        from unittest import mock

        with mock.patch("app.api.collections.source_managing_connection", return_value=None):
            return client.post(f"/api/collections/{corpus_id}/files", **kwargs)

    def test_upload_under_excluded_subtree_is_refused_and_stores_nothing(self, seeded_app, monkeypatch):
        monkeypatch.setenv("AGNES_SHAREPOINT_ENABLED", "true")
        c = seeded_app["client"]
        cr = c.post("/api/collections", json={"name": "SP Gate Upload"}, headers=_auth(seeded_app["admin_token"]))
        corpus_id = cr.json()["id"]
        _seed_sharepoint_scope(corpus_id, connection_id="conn-gate-1")

        from src.repositories import audit_repo

        before, _ = audit_repo().query(action="sharepoint_acl.ingest_rejected", limit=1000)

        resp = self._gate_upload(
            c,
            corpus_id,
            files=[
                ("files", ("doc.docx", io.BytesIO(b"secret bytes"), "application/octet-stream")),
                ("files", ("ok.md", io.BytesIO(b"fine"), "text/markdown")),
            ],
            data={"paths": ["Secret/doc.docx", "open/ok.md"]},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 403, resp.text
        detail = resp.json()["detail"]
        assert detail["error"] == "source_acl_excluded_paths"
        assert detail["items"] == [{"index": 0, "path": "Secret/doc.docx", "reason": "source_acl_excluded"}]

        # Nothing was stored — the whole batch is refused before any byte lands.
        listing = c.get(f"/api/collections/{corpus_id}/files", headers=_auth(seeded_app["admin_token"]))
        assert listing.json()["files"] == []

        after, _ = audit_repo().query(action="sharepoint_acl.ingest_rejected", limit=1000)
        assert len(after) - len(before) == 1

    def test_upload_outside_excluded_subtree_is_unaffected(self, seeded_app, monkeypatch):
        monkeypatch.setenv("AGNES_SHAREPOINT_ENABLED", "true")
        c = seeded_app["client"]
        cr = c.post("/api/collections", json={"name": "SP Gate Clean Upload"}, headers=_auth(seeded_app["admin_token"]))
        corpus_id = cr.json()["id"]
        _seed_sharepoint_scope(corpus_id, connection_id="conn-gate-2")

        resp = self._gate_upload(
            c,
            corpus_id,
            files={"files": ("ok.md", io.BytesIO(b"fine"), "text/markdown")},
            data={"paths": "open/ok.md"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 201, resp.text

    def test_gate_is_a_noop_when_sharepoint_is_off(self, seeded_app):
        """Same excluded-subtree config, but the feature flag stays off — the
        upload must be byte-identical to a plain collection (strict no-op:
        `source_acl_index_for_collection` returns `None`)."""
        c = seeded_app["client"]
        cr = c.post("/api/collections", json={"name": "SP Gate Flag Off"}, headers=_auth(seeded_app["admin_token"]))
        corpus_id = cr.json()["id"]
        _seed_sharepoint_scope(corpus_id, connection_id="conn-gate-3")

        resp = self._gate_upload(
            c,
            corpus_id,
            files={"files": ("doc.docx", io.BytesIO(b"secret bytes"), "application/octet-stream")},
            data={"paths": "Secret/doc.docx"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 201, resp.text


class TestFileListPagination:
    """GET /api/collections/{id}/files — limit/offset/q/status/order.

    Builds directly on Task A's ``corpus_files_repo().list_for_corpus`` /
    ``count_for_corpus`` (see ``_seed_files_direct``); these tests cover the
    HTTP-layer contract: default limit, real clamping (never 422), the
    blank-param-means-no-filter trap, and that ``total`` reflects the
    filtered count rather than the whole collection.
    """

    def _collection(self, seeded_app, name: str = "Pagination Target") -> str:
        c = seeded_app["client"]
        cr = c.post("/api/collections", json={"name": name}, headers=_auth(seeded_app["admin_token"]))
        assert cr.status_code == 201, cr.text
        return cr.json()["id"]

    def test_default_limit_is_25(self, seeded_app):
        c = seeded_app["client"]
        corpus_id = self._collection(seeded_app)
        _seed_files_direct(corpus_id, [f"file_{i:03d}.txt" for i in range(30)])

        resp = c.get(f"/api/collections/{corpus_id}/files", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert len(body["files"]) == 25
        assert body["total"] == 30
        assert body["limit"] == 25
        assert body["offset"] == 0

    def test_paging_covers_everything_without_overlap(self, seeded_app):
        c = seeded_app["client"]
        corpus_id = self._collection(seeded_app)
        names = [f"file_{i:03d}.txt" for i in range(23)]
        _seed_files_direct(corpus_id, names)

        seen: list[str] = []
        offset = 0
        limit = 10
        while True:
            resp = c.get(
                f"/api/collections/{corpus_id}/files",
                params={"limit": limit, "offset": offset, "order": "name"},
                headers=_auth(seeded_app["admin_token"]),
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["total"] == 23
            page_names = [f["filename"] for f in body["files"]]
            seen.extend(page_names)
            if len(page_names) < limit:
                break
            offset += limit
        # 'name' order is LOWER(filename) ASC; our zero-padded names already
        # sort lexically the same as numerically, so this also proves no
        # page repeated or skipped a row (the ", id ASC" tie-break at work).
        assert seen == sorted(names)
        assert len(seen) == len(set(seen)) == 23

    def test_total_reflects_q_filter(self, seeded_app):
        c = seeded_app["client"]
        corpus_id = self._collection(seeded_app)
        _seed_files_direct(corpus_id, ["report_jan.txt", "report_feb.txt", "notes.txt"])

        resp = c.get(
            f"/api/collections/{corpus_id}/files",
            params={"q": "report"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["total"] == 2
        assert {f["filename"] for f in body["files"]} == {"report_jan.txt", "report_feb.txt"}

    def test_total_reflects_status_filter(self, seeded_app):
        c = seeded_app["client"]
        corpus_id = self._collection(seeded_app)
        ids = _seed_files_direct(corpus_id, ["a.txt", "b.txt", "c.txt"], status="pending")
        from src.repositories import corpus_files_repo

        corpus_files_repo().set_status(ids[0], status="indexed")

        resp = c.get(
            f"/api/collections/{corpus_id}/files",
            params={"status": "indexed"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["total"] == 1
        assert body["files"][0]["file_id"] == ids[0]

    def test_blank_q_and_status_mean_no_filter(self, seeded_app):
        """``?q=&status=`` (what every HTML form sends for an unset optional)
        must behave as "no filter" — the exact live-bug pattern the
        ``?corpus_id=`` comment on ``search_collections`` documents, one
        query parameter over."""
        c = seeded_app["client"]
        corpus_id = self._collection(seeded_app)
        _seed_files_direct(corpus_id, ["one.txt", "two.txt"])

        resp = c.get(
            f"/api/collections/{corpus_id}/files",
            params={"q": "", "status": ""},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["total"] == 2
        assert len(body["files"]) == 2

    def test_q_matches_path_too(self, seeded_app):
        c = seeded_app["client"]
        corpus_id = self._collection(seeded_app)
        _seed_files_direct(corpus_id, ["a.txt"], path_prefix="Contracts/2026")
        _seed_files_direct(corpus_id, ["b.txt"], path_prefix="Notes")

        resp = c.get(
            f"/api/collections/{corpus_id}/files",
            params={"q": "contracts"},  # case-insensitive, matches the path not the filename
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["total"] == 1
        assert body["files"][0]["filename"] == "a.txt"

    def test_limit_zero_clamps_to_one(self, seeded_app):
        c = seeded_app["client"]
        corpus_id = self._collection(seeded_app)
        _seed_files_direct(corpus_id, ["a.txt", "b.txt", "c.txt"])

        resp = c.get(
            f"/api/collections/{corpus_id}/files",
            params={"limit": 0},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["limit"] == 1
        assert len(body["files"]) == 1
        assert body["total"] == 3

    def test_limit_huge_clamps_to_200(self, seeded_app):
        c = seeded_app["client"]
        corpus_id = self._collection(seeded_app)
        _seed_files_direct(corpus_id, ["a.txt", "b.txt"])

        resp = c.get(
            f"/api/collections/{corpus_id}/files",
            params={"limit": 99999},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["limit"] == 200
        assert len(body["files"]) == 2  # clamped, but there's nowhere near 200 rows to return

    def test_offset_negative_clamps_to_zero(self, seeded_app):
        c = seeded_app["client"]
        corpus_id = self._collection(seeded_app)
        _seed_files_direct(corpus_id, ["a.txt", "b.txt"])

        resp = c.get(
            f"/api/collections/{corpus_id}/files",
            params={"offset": -5},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["offset"] == 0
        assert len(body["files"]) == 2

    def test_unknown_order_falls_back_without_erroring(self, seeded_app):
        c = seeded_app["client"]
        corpus_id = self._collection(seeded_app)
        _seed_files_direct(corpus_id, ["a.txt", "b.txt"])

        resp = c.get(
            f"/api/collections/{corpus_id}/files",
            params={"order": "not_a_real_order; DROP TABLE corpus_files"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200, resp.text
        assert len(resp.json()["files"]) == 2

    def test_non_member_still_denied_not_a_paged_list(self, seeded_app):
        """RBAC is unaffected by pagination: a caller with no grant is denied
        exactly as before — never handed a (possibly empty) paged listing."""
        corpus_id = self._collection(seeded_app, "Paged RBAC Guard")
        resp = seeded_app["client"].get(
            f"/api/collections/{corpus_id}/files",
            params={"limit": 5, "q": "anything"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 403


class TestGetCollectionFilesPreview:
    """GET /api/collections/{id} — the inline ``files`` list is now bounded
    to the same default limit (25) as the dedicated files endpoint, with
    ``files_total`` / ``files_truncated`` telling the caller whether it's
    looking at the whole collection or a preview of it.
    """

    def _collection(self, seeded_app, name: str = "Preview Target") -> str:
        c = seeded_app["client"]
        cr = c.post("/api/collections", json={"name": name}, headers=_auth(seeded_app["admin_token"]))
        assert cr.status_code == 201, cr.text
        return cr.json()["id"]

    def test_small_collection_is_not_truncated(self, seeded_app):
        c = seeded_app["client"]
        corpus_id = self._collection(seeded_app)
        _seed_files_direct(corpus_id, ["a.txt", "b.txt"])

        resp = c.get(f"/api/collections/{corpus_id}", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert len(body["files"]) == 2
        assert body["files_total"] == 2
        assert body["files_truncated"] is False

    def test_large_collection_is_truncated_to_25(self, seeded_app):
        c = seeded_app["client"]
        corpus_id = self._collection(seeded_app)
        _seed_files_direct(corpus_id, [f"file_{i:03d}.txt" for i in range(30)])

        resp = c.get(f"/api/collections/{corpus_id}", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert len(body["files"]) == 25
        assert body["files_total"] == 30
        assert body["files_truncated"] is True

    def test_empty_collection_is_not_truncated(self, seeded_app):
        c = seeded_app["client"]
        corpus_id = self._collection(seeded_app)

        resp = c.get(f"/api/collections/{corpus_id}", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["files"] == []
        assert body["files_total"] == 0
        assert body["files_truncated"] is False


# ---------------------------------------------------------------------------
# Access-policy protection of derived tabular rows (#2147)
#
# A derived collection table is a normal `table_registry` row, so an admin can
# attach a SQL access policy to it. Re-ingesting the file behind it PURGES that
# row (policy included) and re-registers a fresh, unpolicied, distributable one
# -- from `require_collection_access`, i.e. an ORDINARY collection member.
# These tests pin that the re-ingest doors fail closed instead.
# ---------------------------------------------------------------------------

_DERIVED_POLICY = "SELECT * EXCLUDE (b) FROM t"


def _upload_csv(seeded_app, corpus_id: str, name: str, content: bytes, *, token_key="analyst_token", **form):
    c = seeded_app["client"]
    return c.post(
        f"/api/collections/{corpus_id}/files",
        files={"files": (name, io.BytesIO(content), "text/csv")},
        data=form or None,
        headers=_auth(seeded_app[token_key]),
    )


def _derived_row(corpus_id: str) -> dict:
    from src.repositories import table_registry_repo

    rows = [r for r in table_registry_repo().list_by_source("collection") if r.get("bucket") == corpus_id]
    assert len(rows) == 1, f"expected exactly one derived row, got {[r['id'] for r in rows]}"
    return rows[0]


def _policy_the_derived_row(corpus_id: str) -> str:
    """Make the collection's derived table undistributed + policied, exactly
    as an admin would through /admin/tables."""
    from src.repositories import table_registry_repo

    repo = table_registry_repo()
    row = _derived_row(corpus_id)
    repo.register(
        id=row["id"],
        name=row["name"],
        source_type="collection",
        bucket=corpus_id,
        source_table=row["source_table"],
        query_mode="local",
        server_only=True,
    )
    repo.set_access_policy(row["id"], sql=_DERIVED_POLICY, note="pii", updated_by="admin@example.com")
    return row["id"]


def test_reingest_refused_while_derived_row_carries_an_access_policy(seeded_app):
    """The escalation: an ordinary collection member re-ingests the file and
    the admin's access policy is stripped off the derived table (and the table
    becomes `agnes pull`-distributable again). Must be refused."""
    from src.repositories import corpus_files_repo, table_registry_repo

    c = seeded_app["client"]
    corpus_id = c.post(
        "/api/collections",
        json={"name": "Policied Derived Reingest"},
        headers=_auth(seeded_app["analyst_token"]),
    ).json()["id"]
    _seed_collection_grant(corpus_id, "analyst1")

    up = _upload_csv(seeded_app, corpus_id, "sales.csv", b"a,b\n1,2\n")
    assert up.status_code == 201, up.text
    file_id = up.json()[0]["file_id"]
    table_id = _policy_the_derived_row(corpus_id)

    r = c.post(
        f"/api/collections/{corpus_id}/files/{file_id}/reingest",
        headers=_auth(seeded_app["analyst_token"]),
    )
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "access_policy_protected_row"
    assert detail["table_id"] == table_id
    assert detail["fix"]

    # Nothing was purged, nothing was reset.
    row = table_registry_repo().get(table_id)
    assert row is not None
    assert row["access_policy_sql"] == _DERIVED_POLICY
    assert bool(row["server_only"]) is True
    assert corpus_files_repo().get(file_id)["processing_status"] == "indexed"


def test_reingest_of_an_unpolicied_derived_row_still_works(seeded_app):
    """Control: same shape, no policy -- the re-ingest path is untouched."""
    from src.repositories import corpus_files_repo

    c = seeded_app["client"]
    corpus_id = c.post(
        "/api/collections",
        json={"name": "Plain Derived Reingest"},
        headers=_auth(seeded_app["analyst_token"]),
    ).json()["id"]
    _seed_collection_grant(corpus_id, "analyst1")

    up = _upload_csv(seeded_app, corpus_id, "sales.csv", b"a,b\n1,2\n")
    assert up.status_code == 201, up.text
    file_id = up.json()[0]["file_id"]

    r = c.post(
        f"/api/collections/{corpus_id}/files/{file_id}/reingest",
        headers=_auth(seeded_app["analyst_token"]),
    )
    assert r.status_code == 202, r.text
    assert corpus_files_repo().get(file_id)["processing_status"] == "indexed"
    assert _derived_row(corpus_id)["id"]  # rebuilt


def test_reupload_over_a_policied_derived_row_is_refused(seeded_app):
    """The same strip, through the other door: re-uploading changed content at
    the same logical `path` updates the row IN PLACE, purging + re-registering
    the very same deterministic table_id."""
    from src.repositories import table_registry_repo

    c = seeded_app["client"]
    corpus_id = c.post(
        "/api/collections",
        json={"name": "Policied Derived Reupload"},
        headers=_auth(seeded_app["analyst_token"]),
    ).json()["id"]
    _seed_collection_grant(corpus_id, "analyst1")

    up = _upload_csv(seeded_app, corpus_id, "sales.csv", b"a,b\n1,2\n", paths="data/sales.csv")
    assert up.status_code == 201, up.text
    table_id = _policy_the_derived_row(corpus_id)

    again = _upload_csv(seeded_app, corpus_id, "sales.csv", b"a,b\n9,9\n", paths="data/sales.csv")
    assert again.status_code == 409, again.text
    assert again.json()["detail"]["reason"] == "access_policy_protected_row"

    row = table_registry_repo().get(table_id)
    assert row is not None and row["access_policy_sql"] == _DERIVED_POLICY


def test_reupload_of_unchanged_content_over_a_policied_row_is_allowed(seeded_app):
    """Byte-identical re-upload of an already-indexed file purges nothing, so
    there is nothing to refuse -- the guard must not turn a no-op resync into
    an error."""
    c = seeded_app["client"]
    corpus_id = c.post(
        "/api/collections",
        json={"name": "Policied Derived Resync"},
        headers=_auth(seeded_app["analyst_token"]),
    ).json()["id"]
    _seed_collection_grant(corpus_id, "analyst1")

    assert _upload_csv(seeded_app, corpus_id, "sales.csv", b"a,b\n1,2\n", paths="data/sales.csv").status_code == 201
    _policy_the_derived_row(corpus_id)

    again = _upload_csv(seeded_app, corpus_id, "sales.csv", b"a,b\n1,2\n", paths="data/sales.csv")
    assert again.status_code == 201, again.text


class TestCollectionSourceProjection:
    """``source`` on every collection projection — the connected system a
    collection MIRRORS, derived from the connection's scope pointer
    (``src/collection_sources.py``), never stored on the row.

    TEAG-21: an agent asked for "the SOW in SharePoint" looked for a mount
    and a connector CLI, found none and said it had no SharePoint access —
    while the mirror sat in a collection whose wire shape never said where
    it came from. This field is that missing tie, on the list AND the
    detail (the MCP ``collections_list`` / ``collection_get`` tools read
    exactly these two responses)."""

    def _seed(self, seeded_app, *, name: str, connection_id: str, connection_name: str, paths: list[str]) -> str:
        from src.repositories import source_connections_repo

        c = seeded_app["client"]
        cr = c.post("/api/collections", json={"name": name}, headers=_auth(seeded_app["admin_token"]))
        assert cr.status_code == 201, cr.text
        corpus_id = cr.json()["id"]
        source_connections_repo().create(
            id=connection_id,
            name=connection_name,
            source_type="sharepoint",
            config={
                "tenant_id": "tenant-1",
                "client_id": "client-1",
                "scopes": [
                    {"source_scope_id": f"scope-{i}", "display_path": p, "anonymize": False, "collection_id": corpus_id}
                    for i, p in enumerate(paths)
                ],
            },
        )
        return corpus_id

    def test_list_names_the_mirrored_system_and_folder(self, seeded_app):
        c = seeded_app["client"]
        managed = self._seed(
            seeded_app,
            name="00_Customers",
            connection_id="conn-src-1",
            connection_name="Corp SharePoint",
            paths=["Shared Documents/00_Customers"],
        )
        plain = c.post("/api/collections", json={"name": "Hand Uploads"}, headers=_auth(seeded_app["admin_token"]))
        assert plain.status_code == 201
        items = {
            i["id"]: i for i in c.get("/api/collections", headers=_auth(seeded_app["admin_token"])).json()["items"]
        }
        src = items[managed]["source"]
        assert src["type"] == "sharepoint"
        assert src["type_label"] == "SharePoint"
        assert src["connection_name"] == "Corp SharePoint"
        assert src["paths"] == ["Shared Documents/00_Customers"]
        assert src["label"] == "SharePoint · Corp SharePoint · Shared Documents/00_Customers"
        # An ordinary collection carries the key with a null, never a missing
        # key — a client branches on `source is None`, not on `"source" in`.
        assert "source" in items[plain.json()["id"]]
        assert items[plain.json()["id"]]["source"] is None

    def test_detail_carries_the_same_descriptor(self, seeded_app):
        c = seeded_app["client"]
        managed = self._seed(
            seeded_app,
            name="Contracts Mirror",
            connection_id="conn-src-2",
            connection_name="Corp SharePoint 2",
            paths=["Clients/Beta", "Clients/Acme"],
        )
        detail = c.get(f"/api/collections/{managed}", headers=_auth(seeded_app["admin_token"])).json()
        assert detail["source"]["type"] == "sharepoint"
        assert detail["source"]["paths"] == ["Clients/Acme", "Clients/Beta"]
        listed = next(
            i
            for i in c.get("/api/collections", headers=_auth(seeded_app["admin_token"])).json()["items"]
            if i["id"] == managed
        )
        assert listed["source"] == detail["source"]

    def test_granted_member_sees_the_source_too(self, seeded_app):
        """Not an admin-only fact: the analyst whose agent has to answer
        "is this in SharePoint?" is exactly who needs it."""
        c = seeded_app["client"]
        managed = self._seed(
            seeded_app, name="Member Mirror", connection_id="conn-src-3", connection_name="Corp SP", paths=["Docs"]
        )
        _seed_collection_grant(managed, "analyst1")
        items = c.get("/api/collections", headers=_auth(seeded_app["analyst_token"])).json()["items"]
        mine = next(i for i in items if i["id"] == managed)
        assert mine["source"]["label"] == "SharePoint · Corp SP · Docs"

    def test_orphaned_collection_loses_its_source(self, seeded_app):
        """Same rule as the 409 protection: unticking the scope makes it an
        ordinary collection again, and the projection must say so at once."""
        from src.repositories import source_connections_repo

        c = seeded_app["client"]
        managed = self._seed(
            seeded_app, name="Orphan Mirror", connection_id="conn-src-4", connection_name="Corp SP", paths=["Docs"]
        )
        repo = source_connections_repo()
        row = repo.get("conn-src-4")
        repo.update("conn-src-4", config={**row["config"], "scopes": []})
        detail = c.get(f"/api/collections/{managed}", headers=_auth(seeded_app["admin_token"])).json()
        assert detail["source"] is None

    def test_created_and_patched_projections_carry_the_key(self, seeded_app):
        c = seeded_app["client"]
        created = c.post("/api/collections", json={"name": "Fresh"}, headers=_auth(seeded_app["admin_token"]))
        assert created.status_code == 201
        assert created.json()["source"] is None
        patched = c.patch(
            f"/api/collections/{created.json()['id']}",
            json={"description": "now described"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["source"] is None


def _count_collection_rebuilds(monkeypatch, corpus_id: str) -> list[str]:
    from src.orchestrator import SyncOrchestrator

    calls: list[str] = []
    original = SyncOrchestrator.rebuild_source

    def counting(self, source_name):
        if source_name == f"collection_{corpus_id}":
            calls.append(source_name)
        return original(self, source_name)

    monkeypatch.setattr(SyncOrchestrator, "rebuild_source", counting)
    return calls


def _run_queued(kind: str) -> int:
    from app.worker import kinds as kinds_mod
    from src.repositories import jobs_repo

    handler = {
        "collections-purge": kinds_mod._run_collections_purge,
        "collections-rebuild": kinds_mod._run_collections_rebuild,
    }[kind]
    jobs = sorted(jobs_repo().list(kind=kind, status="queued", limit=500), key=lambda j: j["created_at"])
    for job in jobs:
        handler(job["payload_json"])
        jobs_repo().cancel(job["id"], error="ran_in_test")
    return len(jobs)


def _tabular_collection(seeded_app, name: str) -> str:
    corpus_id = (
        seeded_app["client"]
        .post("/api/collections", json={"name": name}, headers=_auth(seeded_app["analyst_token"]))
        .json()["id"]
    )
    _seed_collection_grant(corpus_id, "analyst1")
    return corpus_id


def _statuses(file_ids: list[str]) -> list[str]:
    from src.repositories import corpus_files_repo

    return [corpus_files_repo().get(fid)["processing_status"] for fid in file_ids]


def test_tabular_burst_in_one_request_rebuilds_once_single_box(seeded_app, monkeypatch):
    corpus_id = _tabular_collection(seeded_app, "Burst Single Box")
    rebuilds = _count_collection_rebuilds(monkeypatch, corpus_id)

    up = seeded_app["client"].post(
        f"/api/collections/{corpus_id}/files",
        files=[("files", (f"t{i}.csv", io.BytesIO(f"a,b\n{i},2\n".encode()), "text/csv")) for i in range(5)],
        headers=_auth(seeded_app["analyst_token"]),
    )

    assert up.status_code == 201, up.text
    assert _statuses([f["file_id"] for f in up.json()]) == ["indexed"] * 5
    assert len(rebuilds) == 1


def test_tabular_burst_rebuilds_once_role_split(seeded_app, monkeypatch):
    from app.roles import Role

    corpus_id = _tabular_collection(seeded_app, "Burst Role Split")
    monkeypatch.setattr("app.roles.role_enabled", lambda r: r != Role.WORKER)
    rebuilds = _count_collection_rebuilds(monkeypatch, corpus_id)

    file_ids = []
    for i in range(5):
        resp = _upload_csv(seeded_app, corpus_id, f"t{i}.csv", f"a,b\n{i},2\n".encode())
        assert resp.status_code == 201, resp.text
        file_ids.append(resp.json()[0]["file_id"])

    assert _run_queued("collections-purge") == 5
    assert _statuses(file_ids) == ["processing"] * 5
    assert rebuilds == []
    assert _run_queued("collections-rebuild") == 1
    assert _statuses(file_ids) == ["indexed"] * 5
    assert len(rebuilds) == 1


def test_reingest_of_a_tabular_file_rebuilds_once(seeded_app, monkeypatch):
    from app.roles import Role

    corpus_id = _tabular_collection(seeded_app, "Reingest Once")
    file_id = _upload_csv(seeded_app, corpus_id, "r.csv", b"a,b\n1,2\n").json()[0]["file_id"]
    assert _statuses([file_id]) == ["indexed"]
    monkeypatch.setattr("app.roles.role_enabled", lambda r: r != Role.WORKER)
    rebuilds = _count_collection_rebuilds(monkeypatch, corpus_id)

    r = seeded_app["client"].post(
        f"/api/collections/{corpus_id}/files/{file_id}/reingest", headers=_auth(seeded_app["admin_token"])
    )
    assert r.status_code == 202, r.text
    _run_queued("collections-purge")
    _run_queued("collections-rebuild")

    assert _statuses([file_id]) == ["indexed"]
    assert len(rebuilds) == 1


def test_failed_reingest_after_purge_still_rebuilds_the_source(seeded_app, monkeypatch):
    from app.roles import Role
    from src.ingest.collection_lock import master_view_answers
    from src.repositories import corpus_files_repo

    corpus_id = _tabular_collection(seeded_app, "Reingest Fails")
    file_id = _upload_csv(seeded_app, corpus_id, "f.csv", b"a,b\n1,2\n").json()[0]["file_id"]
    table_id = corpus_files_repo().get(file_id)["processing_detail"]["derived_table_id"]
    assert master_view_answers(table_id)
    monkeypatch.setattr("app.roles.role_enabled", lambda r: r != Role.WORKER)
    monkeypatch.setattr(
        "src.ingest.runner.ingest_tabular_detailed", lambda *a, **k: (_ for _ in ()).throw(OSError("disk"))
    )
    rebuilds = _count_collection_rebuilds(monkeypatch, corpus_id)

    r = seeded_app["client"].post(
        f"/api/collections/{corpus_id}/files/{file_id}/reingest", headers=_auth(seeded_app["admin_token"])
    )
    assert r.status_code == 202, r.text
    _run_queued("collections-purge")
    assert _statuses([file_id]) == ["rejected"]
    _run_queued("collections-rebuild")

    assert len(rebuilds) == 1
    assert not master_view_answers(table_id)


def test_a_file_waiting_on_a_queued_rebuild_is_not_read_as_a_crashed_ingest(seeded_app):
    from datetime import datetime, timedelta

    from app.api.collections import REINGEST_STALE_PROCESSING_MINUTES
    from src.ingest.collection_rebuild import schedule_collection_rebuild
    from src.repositories import corpus_files_repo, jobs_repo

    corpus_id = _tabular_collection(seeded_app, "Long Wait")
    file_id = _upload_csv(seeded_app, corpus_id, "w.csv", b"a,b\n1,2\n", paths="w.csv").json()[0]["file_id"]
    detail = corpus_files_repo().get(file_id)["processing_detail"]
    corpus_files_repo().set_status(file_id, status="processing", detail={**detail, "awaiting_rebuild": True})

    def backdate() -> None:
        stale_at = datetime.now(UTC) - timedelta(minutes=REINGEST_STALE_PROCESSING_MINUTES + 5)
        conn = get_system_db()
        conn.execute("UPDATE corpus_files SET updated_at = ? WHERE id = ?", [stale_at.replace(tzinfo=None), file_id])
        conn.close()

    schedule_collection_rebuild(corpus_id)
    url = f"/api/collections/{corpus_id}/files/{file_id}/reingest"
    c = seeded_app["client"]

    backdate()
    waiting = c.post(url, headers=_auth(seeded_app["admin_token"]))
    reupload = _upload_csv(seeded_app, corpus_id, "w.csv", b"a,b\n1,2\n", paths="w.csv")
    for job in jobs_repo().list(kind="collections-rebuild", status="queued", limit=500):
        jobs_repo().cancel(job["id"], error="rebuild_job_lost")
    backdate()
    recovered = c.post(url, headers=_auth(seeded_app["admin_token"]))

    assert waiting.status_code == 409, waiting.text
    assert reupload.status_code == 201 and reupload.json()[0]["processing_status"] == "processing"
    assert recovered.status_code == 202, recovered.text
    assert _statuses([file_id]) == ["indexed"]


def test_a_rebuild_requested_while_one_runs_queues_a_follow_up(seeded_app, monkeypatch):
    from datetime import timedelta

    from src.ingest import collection_rebuild
    from src.ingest.collection_rebuild import collection_rebuild_live, rebuild_job_key, schedule_collection_rebuild
    from src.repositories import jobs_repo

    corpus_id = _tabular_collection(seeded_app, "Rebuild Follow Up")
    monkeypatch.setattr(collection_rebuild, "BURST_WINDOW", timedelta(0))
    schedule_collection_rebuild(corpus_id)
    claimed = jobs_repo().claim_next(kinds=[collection_rebuild.REBUILD_JOB_KIND], worker_id="test-worker")
    assert claimed["idempotency_key"] == rebuild_job_key(corpus_id)

    schedule_collection_rebuild(corpus_id)
    schedule_collection_rebuild(corpus_id)

    live = jobs_repo().list_by_idempotency_prefix(rebuild_job_key(corpus_id), statuses=("queued", "running"))
    assert sorted(job["status"] for job in live) == ["queued", "running"]
    assert collection_rebuild_live(corpus_id)


def test_an_unchanged_retry_of_a_policied_file_keeps_the_policy(seeded_app):
    from src.repositories import corpus_files_repo, table_registry_repo

    corpus_id = _tabular_collection(seeded_app, "Policy Retry")
    file_id = _upload_csv(seeded_app, corpus_id, "c.csv", b"x,y\n1,2\n", paths="c.csv").json()[0]["file_id"]
    table_id = _policy_the_derived_row(corpus_id)
    corpus_files_repo().set_status(file_id, status="needs_review", detail={"reason": "view missing"})

    r = _upload_csv(seeded_app, corpus_id, "c.csv", b"x,y\n1,2\n", paths="c.csv")

    assert r.status_code == 201, r.text
    row = corpus_files_repo().get(file_id)
    assert row["processing_status"] == "needs_review"
    assert row["processing_detail"]["reason"].startswith("access_policy_protected_row")
    assert table_registry_repo().get(table_id)["access_policy_sql"]
