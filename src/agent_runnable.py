from __future__ import annotations

import unicodedata
from typing import Any

from app.resource_types import ResourceType
from src.request_memo import memoized

CANDIDATES_LIMIT = 20


def granted_agent_ids(user_id: str) -> set[str]:
    from src.repositories import resource_grants_repo

    return memoized(
        ("granted_agent_ids", user_id),
        lambda: set(resource_grants_repo().list_resource_ids_for_user(user_id, ResourceType.AGENT.value)),
    )


def runnable_agent_ids(user_id: str, agents: dict[str, dict | None]) -> set[str]:
    granted = granted_agent_ids(user_id)
    return {
        agent_id
        for agent_id, agent in agents.items()
        if agent is not None
        and agent.get("deleted_at") is None
        and (agent.get("owner_user_id") == user_id or agent_id in granted)
    }


def fold_agent_ref(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", str(text or "").lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).strip()


def usable_agents(person_id: str) -> list[dict[str, Any]]:
    from src.repositories import agents_repo

    repo = agents_repo()
    owned = [dict(a) for a in repo.list_for_user(person_id) if a.get("deleted_at") is None]
    seen = {str(a["id"]) for a in owned}
    shared = [repo.get_by_id(agent_id) for agent_id in sorted(granted_agent_ids(person_id) - seen)]
    return owned + [
        dict(a)
        for a in shared
        if a is not None and a.get("deleted_at") is None and (a.get("status") or "") not in ("draft", "scratch")
    ]


def agent_candidates(agents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"id": a.get("id"), "slug": a.get("slug"), "name": a.get("name")} for a in agents][:CANDIDATES_LIMIT]


def _ranked_matches(ref: str, pool: list[dict[str, Any]]) -> list[dict[str, Any]]:
    wanted = fold_agent_ref(ref)
    matches = [a for a in pool if wanted in (fold_agent_ref(a.get("name") or ""), fold_agent_ref(a.get("slug") or ""))]
    if not matches:
        matches = [a for a in pool if wanted and wanted in fold_agent_ref(a.get("name") or "")]
    return matches


def matching_agents(ref: str, pool: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return _ranked_matches(ref, pool)


def match_agent(ref: str, pool: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    matches = _ranked_matches(ref, pool)
    if len(matches) == 1:
        return matches[0], []
    return None, agent_candidates(matches or pool)


def resolve_runnable_agent(
    person_id: str, ref: str, *, exclude_id: str | None = None, owned_only: bool = False
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    from src.repositories import agents_repo

    value = str(ref or "").strip()
    if value:
        agent = agents_repo().get_runnable_by_slug(person_id, value)
        if agent is not None:
            return agent, []
    pool = [a for a in usable_agents(person_id) if str(a["id"]) != str(exclude_id or "")]
    if not owned_only:
        return match_agent(value, pool) if value else (None, agent_candidates(pool))
    owned = [a for a in pool if str(a.get("owner_user_id")) == str(person_id)]
    best = _ranked_matches(value, pool) if value else []
    own_best = [a for a in best if a in owned]
    if len(own_best) == 1:
        return own_best[0], []
    if own_best:
        return None, agent_candidates(own_best)
    if len(best) == 1:
        return best[0], []
    return None, agent_candidates(owned)
