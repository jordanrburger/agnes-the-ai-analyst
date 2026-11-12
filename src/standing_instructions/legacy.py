from __future__ import annotations

import logging

from src.standing_instructions import settings

logger = logging.getLogger(__name__)


def personal_agent_id_of(person_user_id: str) -> str | None:
    from src.repositories import personal_agents_repo

    binding = personal_agents_repo().get(person_user_id)
    return str(binding["agent_id"]) if binding else None


def sync_personal_agent_rules(agent_id: str, person_user_id: str) -> None:
    if not settings.enabled():
        return
    try:
        if personal_agent_id_of(person_user_id) != str(agent_id):
            return
        from src.repositories import personal_agent_rules_repo, standing_instructions_repo

        standing_instructions_repo().sync_legacy(
            agent_id=str(agent_id),
            person_user_id=person_user_id,
            live_rules=personal_agent_rules_repo().live(person_user_id),
        )
    except Exception:
        logger.warning("personal agent rules could not be synced into standing instructions", exc_info=True)

