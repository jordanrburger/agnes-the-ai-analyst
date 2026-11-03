from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from src.artifacts.errors import ArtifactError, InvalidContent
from src.artifacts.pages import HOME_ALIAS, PageRef, home_page_id, resolve_page


def home_ref(artifact: dict | str) -> PageRef:
    artifact_id = artifact if isinstance(artifact, str) else str(artifact["id"])
    return PageRef("home", home_page_id(artifact_id), None)


def target_ref(artifact: dict, page_id: Any) -> PageRef:
    if not isinstance(page_id, str) or not page_id.strip():
        raise InvalidContent("page_id must be a page id or 'home'", hint="omit it to mean the home page")
    if page_id != HOME_ALIAS:
        from app.artifacts.knowledge import enabled

        if not enabled():
            raise ArtifactError("artifact_knowledge_spaces_disabled", 404, "Artifact knowledge spaces are disabled")
    return resolve_page(artifact, page_id)


def stored_ref(artifact_id: str, stored: str | None) -> PageRef:
    if stored is None or stored == home_page_id(artifact_id):
        return home_ref(artifact_id)
    return PageRef("page", stored, stored)


def public_page_id(artifact_id: str, stored: str | None) -> str:
    if stored is None or stored == home_page_id(artifact_id):
        return HOME_ALIAS
    return stored


def stored_page_id(ref: PageRef) -> str:
    return ref.canonical_id


def revision_available(
    conn: Connection,
    artifact_id: str,
    ref: PageRef,
    number: int,
    *,
    allow_trashed_page: bool = False,
    require_published: bool = False,
) -> bool:
    if ref.is_home:
        state = conn.execute(
            sa.text("SELECT state FROM artifact_versions WHERE artifact_id = :a AND number = :n"),
            {"a": artifact_id, "n": number},
        ).scalar()
        return state is not None and state != "reserved"
    row = conn.execute(
        sa.text(
            "SELECT v.state, p.trashed_at, p.head_version FROM artifact_page_versions v "
            "JOIN artifact_pages p ON p.id = v.page_id "
            "WHERE p.artifact_id = :a AND p.id = :p AND p.kind = 'page' AND v.number = :n"
        ),
        {"a": artifact_id, "p": ref.storage_page_id, "n": number},
    ).first()
    if row is None or row[0] != "live":
        return False
    if require_published and row[2] is None:
        return False
    return allow_trashed_page or row[1] is None
