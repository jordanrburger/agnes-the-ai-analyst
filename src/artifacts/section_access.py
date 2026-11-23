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


def _subject(actor: Any) -> Any:
    if isinstance(actor, dict) and actor.get("principal") is not None:
        return actor["principal"]
    if isinstance(actor, dict):
        user_id = actor.get("id") or actor.get("user_id")
        return {**actor, "id": user_id} if user_id else None
    return actor


def _page_live(artifact: dict, ref: Any, page: Any) -> bool:
    return (
        bool(page)
        and page.get("artifact_id") == artifact["id"]
        and page.get("id") in (ref.canonical_id, ref.storage_page_id)
        and page.get("trashed_at") is None
        and page.get("head_version") is not None
    )


def may_address_many(artifacts: Any, actor: Any, targets: list[tuple[dict, Any, Any]]) -> list[bool]:
    from app.artifacts.access import at_least, effective_levels
    from app.artifacts.knowledge import enabled
    from app.auth.elevation import admin_reach
    from app.auth.session_principal import PRINCIPAL_TYPES, AgentPrincipal

    subject = _subject(actor)
    if subject is None or not targets or not enabled():
        return [False] * len(targets)
    levels = effective_levels(subject, {str(artifact["id"]): artifact for artifact, _, _ in targets})
    pending = [
        str(artifact["id"])
        for artifact, ref, _ in targets
        if ref.is_home and not at_least(levels.get(str(artifact["id"])), "manage")
    ]
    reach = bool(pending) and not isinstance(subject, PRINCIPAL_TYPES) and admin_reach(subject, rolling_out=True)
    grants: dict[str, str] = {}
    if pending and isinstance(subject, AgentPrincipal):
        from src.repositories import artifact_agent_content_grants_repo

        scope = subject.intersection.get("artifact", frozenset())
        grants = artifact_agent_content_grants_repo().granted_by_many(
            [artifact_id for artifact_id in pending if artifact_id in scope], str(subject.agent_id)
        )
    out = []
    for artifact, ref, page in targets:
        level = levels.get(str(artifact["id"]))
        if ref.is_home:
            granted = grants.get(str(artifact["id"]))
            out.append(
                at_least(level, "manage")
                or reach
                or (
                    granted is not None and granted == artifact["owner_user_id"] and artifact.get("status") != "trashed"
                )
            )
        else:
            out.append(at_least(level, "read") and _page_live(artifact, ref, page))
    return out
