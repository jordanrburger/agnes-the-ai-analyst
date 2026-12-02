from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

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

    from app.switches import switch_value
    from src.repositories import RequiresPostgresBackend, use_pg

    if not switch_value(SWITCH):
        raise HTTPException(status_code=404, detail={"code": DISABLED_CODE})
    if not use_pg():
        raise RequiresPostgresBackend("the default agent's own setup")


def instructions() -> str:
    return INSTRUCTIONS_PATH.read_text(encoding="utf-8").strip()


def display_name(agent: dict[str, Any]) -> str:
    if agent.get("is_default"):
        from app.instance_config import get_instance_brand

        return get_instance_brand() or NAME
    return str(agent.get("name") or NAME)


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


def _artifact_defaults() -> frozenset[str]:
    from src.personal_agent.provisioning import AGENT_INSTRUCTIONS, PREVIOUS_AGENT_INSTRUCTIONS

    return frozenset({AGENT_INSTRUCTIONS, *PREVIOUS_AGENT_INSTRUCTIONS})


def _edited_instructions(agent: dict[str, Any]) -> str | None:
    prompt = str(agent.get("system_prompt") or "").strip()
    if not prompt or prompt == instructions() or prompt in _artifact_defaults():
        return None
    return prompt


def merge_into_default(
    conn: Any, owner: dict[str, Any], retired: dict[str, Any], default: dict[str, Any]
) -> dict[str, int]:
    from src.repositories import (
        agent_credentials_repo,
        memory_notes_repo,
        personal_agents_repo,
        standing_instructions_repo,
    )

    user_id = str(owner["id"])
    counts = personal_agents_repo().merge_agent_on(
        conn,
        user_id=user_id,
        owner_email=str(owner.get("email") or ""),
        from_agent_id=str(retired["id"]),
        into_agent=default,
    )
    credentials = agent_credentials_repo().move_agent_on(
        conn, from_agent_id=str(retired["id"]), into_agent_id=str(default["id"])
    )
    if credentials:
        counts["agent_credentials"] = credentials
    notes = memory_notes_repo().move_agent_notes_on(conn, agent_id=str(retired["id"]), user_id=user_id)
    counts.update({f"notes_{key}": value for key, value in notes.items() if value})
    edited = _edited_instructions(retired)
    if edited is not None:
        standing_instructions_repo().add_moved_on(
            conn, agent_id=str(default["id"]), person_user_id=user_id, text=edited
        )
        counts["instructions_moved"] = 1
    return counts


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
    agents = agents_repo()
    default = agents.get_or_create_default(user_id)
    binding = binding_for(user_id)
    if binding is not None and str(binding["agent_id"]) == str(default["id"]):
        return default
    bindings = personal_agents_repo()
    action: str | None = None
    params: dict[str, Any] = {}
    with bindings.engine.begin() as conn:
        bindings.lock_user(conn, user_id)
        binding = bindings.get_in(conn, user_id)
        previous = bindings.bound_agent_in(conn, str(binding["agent_id"])) if binding else None
        if binding is None:
            bindings.insert(conn, user_id, str(default["id"]))
            action = "chief_of_staff.bound"
        elif str(binding["agent_id"]) == str(default["id"]):
            pass
        elif previous is not None and _live_owned(previous, user_id) and not previous.get("is_default"):
            action = "chief_of_staff.merged"
            moved = merge_into_default(conn, owner, previous, default)
            params = {
                "merged_agent_id": str(previous["id"]),
                "retired_agent_id": str(previous["id"]) if moved.pop("retired", 0) else None,
                "moved": moved,
            }
        else:
            bindings.rebind(conn, user_id, str(default["id"]))
            action = "chief_of_staff.bound"
            params = {"replaced_agent_id": str(binding["agent_id"])}
        if action == "chief_of_staff.bound":
            bindings.pin_home_on(conn, owner_email=str(owner.get("email") or ""), agent_id=str(default["id"]))
    if action is not None:
        _audit(user_id, action, str(default["id"]), params)
    return agents.get_by_id(str(default["id"])) or default


def ensure_if_enabled(user_id: str) -> dict[str, Any] | None:
    if not enabled():
        return None
    try:
        return ensure_chief_of_staff(user_id)
    except Exception:
        log.warning("chief of staff: could not ensure one for %s", user_id, exc_info=True)
        return None


def _operator_home_route() -> bool:
    from app.instance_config import home_route_configured

    return home_route_configured()


def home_route(user_id: str) -> str | None:
    agent = ensure_if_enabled(user_id)
    if agent is None or _operator_home_route():
        return None
    if not _chat_runtime_on():
        return None
    from src.personal_agent.conversation import link, resolve_main

    session_id = resolve_main(str(user_id))
    return link(session_id) if session_id else None


def _chat_runtime_on() -> bool:
    try:
        from app.chat.config import load_chat_config
        from app.secrets import _state_dir

        return bool(load_chat_config(_state_dir() / "instance.yaml").enabled)
    except Exception:
        log.warning("default agent: could not read whether chat is on", exc_info=True)
        return False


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
        f"Nothing yet. {first} fills this in with `agnes cos about` or the Claude Code import "
        "(`agnes cos import-guide`). Until then, learn it from your memory notes and the conversation."
    )
    return (
        f"You are the Chief of Staff of {who}. You work for {first} and act as {first}, with {first}'s own "
        f"accounts, data access and memory. Below, {first} is the person who owns you.\n\n"
        f"## About {name}\n\n{about}\n\n"
    )


def default_craft(agent: dict[str, Any] | None) -> str:
    if not agent or not agent.get("is_default") or agent.get("deleted_at") is not None:
        return ""
    try:
        if not is_chief_of_staff(agent):
            return ""
        from src.chief_of_staff.making import making_section
        from src.chief_of_staff.setup import guide_section

        intro = owner_section(agent)
        guide = guide_section(agent)
        making = making_section(agent)
    except Exception:
        log.warning("chief of staff: craft unavailable for %s", agent.get("id"), exc_info=True)
        return ""
    tone = str(agent.get("tone") or "").strip() or "concise"
    return f"# Your role: Chief of Staff\n\n{intro}{instructions()}\n\nTone: {tone}.\n{guide}{making}"


def _audit(user_id: str, action: str, agent_id: str, params: dict[str, Any]) -> None:
    try:
        from src.audit_helpers import log_safe

        log_safe(user_id=user_id, action=action, resource=f"agent:{agent_id}", params=params)
    except Exception:
        log.warning("chief of staff: audit %s failed", action, exc_info=True)
