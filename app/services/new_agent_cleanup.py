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
        or _row_changed(agent)
        or agents_repo().get_scope(agent_id)
        or agent_schedules_repo().list_for_agent(agent_id)
        or agent_triggers_repo().list_for_agent(agent_id)
        or resource_grants_repo().list_all(resource_type="agent", resource_id=agent_id)
        or _stored_elsewhere(agent)
    )


_FRESH_ROW = {
    "plugins_mode": "selected",
    "connections_mode": "selected",
    "tables_mode": "selected",
    "memory_mode": "selected",
    "memory_write_mode": "propose",
    "graph_mode": "all",
    "runtime": "sandbox",
    "run_review": "off",
}


def _row_changed(agent: dict[str, Any]) -> bool:
    if any(agent.get(column) not in (None, fresh) for column, fresh in _FRESH_ROW.items()):
        return True
    if str(agent.get("tone") or "concise").strip() not in ("", "concise") or str(agent.get("greeting") or "").strip():
        return True
    if agent.get("model") or agent.get("token_budget_monthly") is not None or agent.get("parent_agent_id"):
        return True
    return any(_filled(agent.get(column)) for column in ("knowledge", "plugins", "surfaces", "unit_path"))


def _filled(value: Any) -> bool:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return bool(value.strip())
    return bool(value)


def _stored_elsewhere(agent: dict[str, Any]) -> bool:
    from src.repositories import (
        agent_action_policy_repo,
        agent_connection_sign_ins_repo,
        agent_credentials_repo,
        agent_execution_profiles_repo,
        agent_pauses_repo,
        agent_prompt_bindings_repo,
        agent_questions_repo,
        agent_responsibilities_repo,
        agent_tool_approvals_repo,
        agent_units_repo,
        agent_voice_settings_repo,
        chat_channel_repo,
        user_preferences_repo,
        wallet_repo,
    )

    agent_id = str(agent["id"])
    owner_id = str(agent.get("owner_user_id") or "")
    voice = agent_voice_settings_repo().get(agent_id)
    return bool(
        voice.get("enabled")
        or voice.get("voice_name")
        or voice.get("twilio_number")
        or voice.get("require_pin")
        or voice.get("language_hint") not in (None, "auto")
        or agent_responsibilities_repo().for_agents([agent_id])
        or agent_units_repo().for_leads([agent_id])
        or agent_questions_repo().list_contacts(agent_id)
        or agent_action_policy_repo().policy_for_agent(agent_id)
        or agent_connection_sign_ins_repo().modes_for_agent(agent_id)
        or agent_credentials_repo().list_for_agent(agent_id)
        or agent_tool_approvals_repo().list_keys(agent_id)
        or agent_execution_profiles_repo().get(agent_id)
        or agent_prompt_bindings_repo().get(agent_id).get("source_mode") not in (None, "editor")
        or agent_pauses_repo().get(agent_id) is not None
        or chat_channel_repo().agent_allows_channels(agent_id)
        or wallet_repo().list_mandates(agent_id=agent_id)
        or user_preferences_repo().get_agent_approval_level(owner_id, agent_id) is not None
        or user_preferences_repo().get_agent_admin_tools(owner_id, agent_id) is not None
    )


def _created_before(created_at: Any, cutoff: datetime) -> bool:
    if not isinstance(created_at, datetime):
        return False
    moment = created_at if created_at.tzinfo else created_at.replace(tzinfo=UTC)
    return moment < cutoff
