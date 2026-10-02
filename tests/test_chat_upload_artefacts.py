"""Chat "+" uploads bridge to Artifacts.

A document/image dropped in chat is also persisted as a private single-file
artifact (so it shows in Artifacts and is searchable), while data files stay
workspace-only (their job is to become a queryable table). See
``app/corpus_ingest.py`` + ``app/api/chat_uploads.py``.
"""

from __future__ import annotations

import io


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _own_chat_id(seeded_app) -> str:
    """A real chat_id owned by the admin caller — the upload endpoint now
    404s a made-up one (TEAG-212's ownership check, #2869 — `chat_upload`
    used to accept any `chat_id` unverified). Written directly
    through ``ChatRepository`` rather than ``POST /api/chat/sessions``: this
    shared app has chat disabled (``chat_disabled``), which that route
    refuses regardless of RBAC, and its lifespan (which normally sets
    ``app.state.chat_repo``, per app/main.py's CHAT-INIT block) never runs
    under a bare ``TestClient`` — so this constructs the same repository the
    app would have, the first time any test needs it.
    """
    app = seeded_app["client"].app
    if not hasattr(app.state, "chat_repo"):
        from app.chat.persistence import ChatRepository
        from src.db import get_system_db
        from src.repositories import use_pg

        app.state.chat_repo = ChatRepository(None if use_pg() else get_system_db())
    from app.chat.types import Surface

    session = app.state.chat_repo.create_session(user_email="admin@test.com", surface=Surface.WEB)
    return session.id


def _chat_upload(seeded_app, filename: str, content: bytes, ctype: str, kind: str):
    return seeded_app["client"].post(
        "/api/chat/uploads",
        files={"file": (filename, io.BytesIO(content), ctype)},
        data={"kind": kind, "chat_id": _own_chat_id(seeded_app)},
        headers=_auth(seeded_app["admin_token"]),
    )


def test_chat_document_persists_as_artefact(seeded_app):
    r = _chat_upload(seeded_app, "brief.txt", b"hello world from chat", "text/plain", "document")
    assert r.status_code == 200, r.text
    body = r.json()
    slug = body.get("artefact_slug")
    assert slug, f"expected artefact_slug in response, got {body}"
    assert "Saved to your Artifacts" in body["hint"]

    # It appears in the caller's own collections…
    items = seeded_app["client"].get("/api/collections", headers=_auth(seeded_app["admin_token"])).json()["items"]
    assert any(i["slug"] == slug for i in items), "artifact not listed in /api/collections"

    # …and on the Artifacts page, presented AS the file (filename shown).
    art = seeded_app["client"].get("/library", headers=_auth(seeded_app["admin_token"])).text
    assert "brief.txt" in art


def test_chat_image_persists_as_artefact(seeded_app):
    r = _chat_upload(seeded_app, "diagram.png", b"\x89PNG\r\n\x1a\n" + b"0" * 40, "image/png", "image")
    assert r.status_code == 200, r.text
    assert r.json().get("artefact_slug"), "image should also persist as an artifact"


def test_chat_data_file_stays_workspace_only(seeded_app):
    r = _chat_upload(seeded_app, "nums.csv", b"a,b\n1,2\n", "text/csv", "data")
    assert r.status_code == 200, r.text
    # Data files are for querying, not searchable prose — no artifact created.
    assert r.json().get("artefact_slug") is None


def test_chat_svg_image_says_it_was_not_saved_to_the_library(seeded_app):
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4"></svg>'
    r = _chat_upload(seeded_app, "logo.svg", svg, "image/svg+xml", "image")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["artefact_slug"] is None
    assert "Saved to your Artifacts" not in body["hint"]
    warning = body["delivery_warning"]
    assert warning and "svg" in warning.lower() and "Library" in warning


def test_chat_legacy_doc_says_it_was_not_saved_to_the_library(seeded_app):
    r = _chat_upload(seeded_app, "old.doc", b"\xd0\xcf\x11\xe0 legacy word", "application/msword", "document")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["artefact_slug"] is None
    assert body["delivery_warning"] and "docx" in body["delivery_warning"]


def test_chat_stored_document_carries_no_library_warning(seeded_app):
    r = _chat_upload(seeded_app, "plain.txt", b"hello", "text/plain", "document")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["artefact_slug"]
    assert "Library" not in (body["delivery_warning"] or "")


def test_chat_data_upload_is_not_warned_about_the_library(seeded_app):
    r = _chat_upload(seeded_app, "legacy.xls", b"\xd0\xcf\x11\xe0 sheet", "application/vnd.ms-excel", "data")
    assert r.status_code == 200, r.text
    assert "Library" not in (r.json()["delivery_warning"] or "")


def test_collections_upload_docstring_does_not_promise_tiff():
    from app.api.collections import upload_files

    assert "tiff" not in (upload_files.__doc__ or "").lower()
