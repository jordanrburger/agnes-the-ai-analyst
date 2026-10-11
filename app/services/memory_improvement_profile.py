from __future__ import annotations

import hashlib
import logging
import uuid
from typing import Any

from src.corporate_memory.improvement_prompt import DEFAULT_POLICY, SUPERSEDED_DEFAULT_POLICY_SHA256

logger = logging.getLogger(__name__)

MEMORY_IMPROVEMENT_AGENT_SLUG = "memory-improvement"
MEMORY_IMPROVEMENT_AGENT_NAME = "Memory Improvement"
MEMORY_IMPROVEMENT_AGENT_DESCRIPTION = (
    "Editable policy for the corporate-memory improvement agent: how memory signals become proposals "
    "for review. Config only; no chat runtime spawns from this profile."
)


def _is_superseded_default(text: str | None) -> bool:
    digest = hashlib.sha256((text or "").strip().encode()).hexdigest()
    return digest in SUPERSEDED_DEFAULT_POLICY_SHA256


def ensure_memory_improvement_agent_profile() -> dict[str, Any]:
    from app.auth.system_users import ensure_memory_curator_user
    from src.repositories import agents_repo

    owner = ensure_memory_curator_user()
    repo = agents_repo()
    existing = repo.get_by_slug(owner["id"], MEMORY_IMPROVEMENT_AGENT_SLUG)
    if existing is not None:
        if _is_superseded_default(existing.get("system_prompt")):
            repo.update(existing["id"], system_prompt=DEFAULT_POLICY)
            logger.info("Upgraded the unedited memory-improvement policy to the current default")
            return repo.get_by_id(existing["id"])
        return existing
    agent_id = str(uuid.uuid4())
    repo.create(
        id=agent_id,
        owner_user_id=owner["id"],
        name=MEMORY_IMPROVEMENT_AGENT_NAME,
        slug=MEMORY_IMPROVEMENT_AGENT_SLUG,
        description=MEMORY_IMPROVEMENT_AGENT_DESCRIPTION,
        system_prompt=DEFAULT_POLICY,
        plugins_mode="selected",
        connections_mode="selected",
        tables_mode="selected",
        memory_mode="selected",
        memory_write_mode="off",
        status="ready",
    )
    logger.info("Seeded memory-improvement agent profile: %s", agent_id)
    return repo.get_by_id(agent_id)


def get_memory_improvement_policy_text() -> str:
    try:
        from app.auth.system_users import MEMORY_CURATOR_USER_EMAIL
        from src.initial_workspace import resolve_agent_prompt
        from src.repositories import agents_repo, users_repo

        owner = users_repo().get_by_email(MEMORY_CURATOR_USER_EMAIL)
        if owner:
            agent = agents_repo().get_by_slug(owner["id"], MEMORY_IMPROVEMENT_AGENT_SLUG)
            if agent:
                text = (resolve_agent_prompt(agent) or agent.get("system_prompt") or "").strip()
                if text:
                    return text
    except Exception:
        logger.warning("memory-improvement policy lookup failed; using built-in default", exc_info=True)
    return DEFAULT_POLICY
