from __future__ import annotations

from typing import Any


def may_address_sections(artifacts: Any, actor: Any, artifact: dict | None, page_ref: Any, page: Any = None) -> bool:
    from app.artifacts.access import at_least
    from app.artifacts.knowledge import enabled
    from src.artifacts.content_access import ArtifactContentAccess

    if artifact is None or actor is None or not enabled():
        return False
    level = artifacts._level(actor, artifact)
    if page_ref.is_home:
        return at_least(level, "manage") or ArtifactContentAccess(artifacts).may_edit(actor, artifact)
    if not at_least(level, "read"):
        return False
    if page is None:
        from src.repositories import artifact_pages_repo

        page = artifact_pages_repo().get(str(artifact["id"]), page_ref.storage_page_id or page_ref.canonical_id)
    return (
        bool(page)
        and page.get("artifact_id") == artifact["id"]
        and page.get("id") in (page_ref.canonical_id, page_ref.storage_page_id)
        and page.get("trashed_at") is None
        and page.get("head_version") is not None
    )
