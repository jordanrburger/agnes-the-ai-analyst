from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException

logger = logging.getLogger(__name__)

UNTOUCHED_FOR = timedelta(hours=24)


def remove_untouched_new_agents(now: datetime | None = None) -> list[str]:
    from app.api.conversational_agents import delete_unused_agent
    from src.agent_chat_setup.names import is_placeholder_name
    from src.repositories import agents_repo, use_pg, users_repo

    if not use_pg():
        return []
    cutoff = (now or datetime.now(UTC)) - UNTOUCHED_FOR
    removed: list[str] = []
    for agent in agents_repo().list():
        if agent.get("is_default") or not is_placeholder_name(agent.get("name")):
            continue
        if not _created_before(agent.get("created_at"), cutoff):
            continue
        owner = users_repo().get_by_id(str(agent.get("owner_user_id") or ""))
        if owner is None:
            continue
        try:
            delete_unused_agent(str(agent["id"]), owner, {"removed_via": "untouched_new_agent"})
        except HTTPException:
            continue
        except Exception:
            logger.exception("new agent cleanup: agent %s could not be removed", agent.get("id"))
            continue
        removed.append(str(agent["id"]))
    return removed


def _created_before(created_at: Any, cutoff: datetime) -> bool:
    if not isinstance(created_at, datetime):
        return False
    moment = created_at if created_at.tzinfo else created_at.replace(tzinfo=UTC)
    return moment < cutoff
