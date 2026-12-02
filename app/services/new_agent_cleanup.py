from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException

logger = logging.getLogger(__name__)

UNTOUCHED_FOR = timedelta(hours=24)
PLACEHOLDERS_SINCE = datetime(2026, 11, 30, tzinfo=UTC)


def remove_untouched_new_agents(now: datetime | None = None) -> list[str]:
    from app.api.conversational_agents import delete_unused_agent
    from src.agent_chat_setup import switch as chat_setup
    from src.repositories import agents_repo, use_pg, users_repo

    if not use_pg() or not chat_setup.available():
        return []
    cutoff = (now or datetime.now(UTC)) - UNTOUCHED_FOR
    removed: list[str] = []
    for agent in agents_repo().list():
        if not _created_before(agent.get("created_at"), cutoff) or not untouched_placeholder(agent):
            continue
        if _created_before(agent.get("created_at"), PLACEHOLDERS_SINCE):
            continue
        owner = users_repo().get_by_id(str(agent.get("owner_user_id") or ""))
        if owner is None:
            continue
        try:
            delete_unused_agent(
                str(agent["id"]), owner, {"removed_via": "untouched_new_agent"}, still_eligible=untouched_placeholder
            )
        except HTTPException:
            continue
        except Exception:
            logger.exception("new agent cleanup: agent %s could not be removed", agent.get("id"))
            continue
        removed.append(str(agent["id"]))
    return removed


def untouched_placeholder(agent: dict[str, Any]) -> bool:
    from src.agent_chat_setup.names import is_placeholder_name

    return (
        not agent.get("is_default")
        and is_placeholder_name(agent.get("name"))
        and not _set_up(agent)
        and _made_with_plus(agent)
    )


def _made_with_plus(agent: dict[str, Any]) -> bool:
    from src.repositories import audit_repo

    rows = audit_repo().query_for_resources([f"agent:{agent['id']}"], limit=1, actions=["agent.create"])
    if not rows:
        return False
    params = rows[0].get("params")
    if isinstance(params, str):
        try:
            params = json.loads(params)
        except ValueError:
            return False
    return isinstance(params, dict) and params.get("created_via") == "agents_plus"


def _set_up(agent: dict[str, Any]) -> bool:
    from src.agent_chat_setup.opening import _job
    from src.repositories import agent_schedules_repo, agent_triggers_repo, agents_repo, resource_grants_repo

    agent_id = str(agent["id"])
    return bool(
        _job(agent)
        or str(agent.get("role") or "").strip()
        or str(agent.get("description") or "").strip()
        or agents_repo().get_scope(agent_id)
        or agent_schedules_repo().list_for_agent(agent_id)
        or agent_triggers_repo().list_for_agent(agent_id)
        or resource_grants_repo().list_all(resource_type="agent", resource_id=agent_id)
    )


def _created_before(created_at: Any, cutoff: datetime) -> bool:
    if not isinstance(created_at, datetime):
        return False
    moment = created_at if created_at.tzinfo else created_at.replace(tzinfo=UTC)
    return moment < cutoff
