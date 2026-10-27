from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from src.agent_instruction_history import RevisionMeta

log = logging.getLogger(__name__)

SWITCH = "chief_of_staff"
DISABLED_CODE = "chief_of_staff_disabled"
NOT_AVAILABLE_CODE = "chief_of_staff_not_available"
UNDELETABLE_CODE = "chief_of_staff_undeletable"
SLUG = "chief-of-staff"
NAME = "Chief of Staff"
INSTRUCTIONS_PATH = Path(__file__).with_name("instructions.md")
CHIEF_OF_STAFF_TOOLS: tuple[str, ...] = (
    "task_wait",
    "my_task_start",
    "my_schedules_list",
    "my_schedule_set",
    "my_schedule_delete",
)
PRESETS: dict[str, Any] = {
    "sources": ["slack", "google-calendar", "google-chat", "asana", "github", "linear", "exa"],
    "connection_mode": "owner",
    "schedules": [],
}
GREETING = (
    "I am your Chief of Staff. Ask me about your data, your work and the people around you. "
    "Tell me how you want me to work, and I keep it."
)


def enabled() -> bool:
    from app.switches import switch_value
    from src.repositories import use_pg

    return use_pg() and bool(switch_value(SWITCH))


def require_enabled() -> None:
    from fastapi import HTTPException

    if not enabled():
        raise HTTPException(status_code=404, detail={"code": DISABLED_CODE})


def instructions() -> str:
    return INSTRUCTIONS_PATH.read_text(encoding="utf-8").strip()


def owner_label(owner: dict[str, Any]) -> str:
    return str(owner.get("name") or "").strip() or str(owner.get("email") or "this person")


def description_for(owner: dict[str, Any]) -> str:
    return f"{owner_label(owner)}'s personal agent: works for them with their context, connections and memory."


def _live_owned(agent: dict[str, Any] | None, user_id: str) -> bool:
    return agent is not None and agent.get("deleted_at") is None and str(agent.get("owner_user_id")) == str(user_id)


def _eligible(owner: dict[str, Any] | None) -> bool:
    if owner is None or owner.get("active") is False:
        return False
    from src.personal_agent.audience import in_audience

    return in_audience(str(owner["id"]))[0]


def _free_slug(owner_user_id: str) -> str:
    from src.repositories import agents_repo

    agents = agents_repo()
    index = 1
    while True:
        slug = SLUG if index == 1 else f"{SLUG}-{index}"
        if agents.get_by_slug(owner_user_id, slug, include_deleted=True) is None:
            return slug
        index += 1


def _create(owner: dict[str, Any]) -> dict[str, Any] | None:
    from app.agent_avatar import new_agent_id
    from src.repositories import agents_repo

    user_id = str(owner["id"])
    repo = agents_repo()
    named = [a for a in repo.list_for_admin() if not a.get("is_default")]
    agent_id = new_agent_id(
        (a["id"] for a in named if str(a["owner_user_id"]) == user_id),
        (a["id"] for a in named if str(a["owner_user_id"]) != user_id),
    )
    repo.create(
        id=agent_id,
        owner_user_id=user_id,
        name=NAME,
        slug=_free_slug(user_id),
        description=description_for(owner),
        system_prompt=instructions(),
        tone="concise",
        greeting=GREETING,
        status="ready",
        revision=RevisionMeta(source="import"),
    )
    apply_presets(agent_id, user_id)
    return repo.get_by_id(agent_id)


def apply_presets(agent_id: str, owner_user_id: str) -> list[dict[str, Any]]:
    from app.agent_template_presets import plan_presets
    from src.repositories import agent_connection_sign_ins_repo

    try:
        plan = plan_presets(PRESETS, owner_user_id)
        if plan["sign_in_modes"]:
            repo = agent_connection_sign_ins_repo()
            current = {str(k): v for k, v in (repo.modes_for_agent(agent_id) or {}).items()}
            repo.replace(agent_id, {**plan["sign_in_modes"], **current}, owner_user_id)
    except Exception:
        log.warning("chief of staff: presets not applied to %s", agent_id, exc_info=True)
        return []
    return list(plan["applied"])


def _artifact_defaults() -> tuple[str, frozenset[str]]:
    from src.personal_agent.provisioning import AGENT_INSTRUCTIONS, AGENT_NAME, PREVIOUS_AGENT_INSTRUCTIONS

    return AGENT_NAME, frozenset({AGENT_INSTRUCTIONS, *PREVIOUS_AGENT_INSTRUCTIONS})


def _upgrade(agent: dict[str, Any], owner: dict[str, Any]) -> dict[str, Any]:
    from src.repositories import agents_repo

    artifact_name, artifact_prompts = _artifact_defaults()
    fields: dict[str, Any] = {}
    if agent.get("name") == artifact_name:
        fields["name"] = NAME
        fields["description"] = description_for(owner)
        fields["greeting"] = GREETING
    prompt = str(agent.get("system_prompt") or "").strip()
    if not prompt or prompt in artifact_prompts:
        fields["system_prompt"] = instructions()
    if agent.get("memory_write_mode") == "off":
        fields["memory_write_mode"] = "propose"
    if not fields:
        return agent
    revision = RevisionMeta(source="import") if "system_prompt" in fields else None
    agents_repo().update(str(agent["id"]), revision=revision, **fields)
    if "name" in fields:
        apply_presets(str(agent["id"]), str(owner["id"]))
    return agents_repo().get_by_id(str(agent["id"])) or agent


def bound_agent(user_id: str) -> dict[str, Any] | None:
    from src.repositories import RequiresPostgresBackend, agents_repo, personal_agents_repo

    try:
        binding = personal_agents_repo().get(str(user_id))
    except RequiresPostgresBackend:
        return None
    if binding is None:
        return None
    agent = agents_repo().get_by_id(str(binding["agent_id"]))
    return agent if _live_owned(agent, str(user_id)) else None


def binding_for(user_id: str) -> dict[str, Any] | None:
    from src.repositories import RequiresPostgresBackend, personal_agents_repo

    try:
        return personal_agents_repo().get(str(user_id))
    except RequiresPostgresBackend:
        return None


def ensure_chief_of_staff(user_id: str) -> dict[str, Any] | None:
    from src.repositories import agents_repo, personal_agents_repo, users_repo

    user_id = str(user_id)
    owner = users_repo().get_by_id(user_id)
    if not _eligible(owner):
        return None
    assert owner is not None
    bound = bound_agent(user_id)
    if bound is not None:
        return _upgrade(bound, owner)
    bindings = personal_agents_repo()
    created = False
    with bindings.engine.begin() as conn:
        bindings.lock_user(conn, user_id)
        binding = bindings.get_in(conn, user_id)
        agent = agents_repo().get_by_id(str(binding["agent_id"])) if binding else None
        if not _live_owned(agent, user_id):
            agent = _create(owner)
            if agent is None:
                return None
            created = True
            if binding is None:
                bindings.insert(conn, user_id, str(agent["id"]))
            else:
                bindings.rebind(conn, user_id, str(agent["id"]))
    assert agent is not None
    if created:
        _audit(
            user_id,
            "chief_of_staff.bound",
            str(agent["id"]),
            {"replaced_agent_id": str(binding["agent_id"]) if binding else None},
        )
        return agent
    return _upgrade(agent, owner)


def ensure_if_enabled(user_id: str) -> dict[str, Any] | None:
    if not enabled():
        return None
    try:
        return ensure_chief_of_staff(user_id)
    except Exception:
        log.warning("chief of staff: could not ensure one for %s", user_id, exc_info=True)
        return None


def _operator_home_route() -> bool:
    from app.instance_config import get_value

    return bool(os.environ.get("AGNES_HOME_ROUTE") or get_value("instance", "home_route", default=None))


def home_route(user_id: str) -> str | None:
    if not enabled() or _operator_home_route():
        return None
    from urllib.parse import quote

    agent = ensure_if_enabled(user_id)
    return f"/agents?open={quote(str(agent['id']), safe='')}" if agent else None


def is_chief_of_staff(agent: dict[str, Any]) -> bool:
    owner_id = str(agent.get("owner_user_id") or "")
    if not owner_id or not enabled():
        return False
    binding = binding_for(owner_id)
    return binding is not None and str(binding["agent_id"]) == str(agent.get("id"))


def set_about(user_id: str, about: str) -> None:
    from src.repositories import personal_agents_repo

    personal_agents_repo().set_about(str(user_id), about.strip())


def owner_section(agent: dict[str, Any]) -> str:
    try:
        if not is_chief_of_staff(agent):
            return ""
        from src.repositories import users_repo

        owner = users_repo().get_by_id(str(agent["owner_user_id"])) or {}
        binding = binding_for(str(agent["owner_user_id"])) or {}
    except Exception:
        log.warning("chief of staff: owner section unavailable for %s", agent.get("id"), exc_info=True)
        return ""
    name = owner_label(owner)
    first = name.split()[0] if " " in name else name
    email = str(owner.get("email") or "").strip()
    who = f"{name} ({email})" if email and email != name else name
    about = str(binding.get("about") or "").strip() or (
        f"Nothing yet. {first} fills this in with `agnes cos about` or the `/chief-of-staff-import` "
        "command in Claude Code. Until then, learn it from your memory notes and the conversation."
    )
    return (
        f"You are the Chief of Staff of {who}. You work for {first} and act as {first}, with {first}'s own "
        f"accounts, data access and memory. Below, {first} is the person who owns you.\n\n"
        f"## About {name}\n\n{about}\n\n"
    )


def _audit(user_id: str, action: str, agent_id: str, params: dict[str, Any]) -> None:
    try:
        from src.audit_helpers import log_safe

        log_safe(user_id=user_id, action=action, resource=f"agent:{agent_id}", params=params)
    except Exception:
        log.warning("chief of staff: audit %s failed", action, exc_info=True)
