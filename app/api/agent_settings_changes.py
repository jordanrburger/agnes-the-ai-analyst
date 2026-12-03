from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.api import agent_settings_level as level
from app.api.agent_patch import PATCHABLE, sanitize_agent_patch
from app.api.agent_settings_change_out import (
    AgentSettingsChangeListOut,
    AgentSettingsChangeOut,
    CurrentAgentSettingsOut,
    SecretCardResponse,
)
from app.api.agent_settings_fields import (
    SETTINGS,
    Ctx,
    ExecutionProfilePatch,
    NotAvailable,
    SpendingPatch,
    TriggerPatch,
    VoicePatch,
    refuse_retired_action,
)
from app.api.agent_settings_policy import action_tool_choices, grant_key_name, policy_row
from app.api.agent_topics import require_posting_session, require_reporting_session
from app.auth.access import is_admin_session, require_agent_profiles_enabled
from app.auth.agent_surface_parity import (
    require_enabled as require_surface_parity,
)
from app.auth.agent_surface_parity import (
    require_human_credential_to_raise,
    require_person_credential_for_agents,
    require_session_or_person_credential,
)
from app.auth.dependencies import _get_db, get_current_user, require_human_credential, require_session_token
from app.chat import approval_level
from app.chat.tool_runtime import RUN_REVIEWS, RUNTIMES
from app.instance_config import with_brand
from src.agent_chat_setup.check_before import CHECK_BEFORE, check_before_of, with_check_before
from src.agent_chat_setup.switch import enabled as chat_setup_enabled
from src.agent_chat_setup.switch import require_enabled
from src.audit_helpers import log_safe
from src.human_turn import HUMAN_CHAT_SURFACES, HumanTurnRefused, verified_human_turn
from src.people import capabilities as caps
from src.people.agent_responsibilities import (
    BY_AGENT,
    CapabilityLimitReached,
    apply_capabilities,
    apply_responsibilities,
    held_capabilities,
    origins_of,
    proposed_capability_names,
    texts_of,
)
from src.people.place import place_settings
from src.repositories import (
    agent_schedules_repo,
    agent_settings_changes_repo,
    agent_settings_versions_repo,
    agents_repo,
    capabilities_repo,
    chat_session_repo,
    mcp_sources_repo,
    users_repo,
)
from src.repositories.agent_connection_sign_ins_pg import EACH_PERSON

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/agent-settings-changes",
    tags=["agents"],
    dependencies=[Depends(require_agent_profiles_enabled), Depends(require_enabled)],
)

undo_router = APIRouter(
    prefix="/api/v1/agent-settings-changes",
    tags=["agents"],
    dependencies=[Depends(require_agent_profiles_enabled)],
)

PROPOSAL_TTL = timedelta(hours=24)
MAX_PENDING_PER_AGENT = 5
AGENT_FIELDS = (*PATCHABLE, "connections", "sign_in_modes", "action_policy", "status", "runtime", "run_review")
PLACE_FIELDS = ("parent_agent_id", "unit_path", "backup_user_id", "leads_unit")
ORG_FIELDS = ("responsibilities", "capabilities")
SETTING_FIELDS = (*AGENT_FIELDS, "priorities", "schedules", "check_before", *PLACE_FIELDS, *ORG_FIELDS, *SETTINGS)
LIST_FIELDS = ("knowledge", "plugins", "connections")
MODE_FIELDS = ("plugins_mode", "connections_mode", "tables_mode", "memory_mode")
STALE_APPLYING = timedelta(minutes=5)
TEMPLATE_KEYS = ("timezone", "template_name", "template_description")
CHOICES = {
    "status": frozenset({"draft", "ready"}),
    "runtime": frozenset(RUNTIMES),
    "run_review": frozenset(RUN_REVIEWS),
}
CHANGE_FENCE = "settings_change"
OWNER_SIGN_IN_MODES = frozenset({"owner", "owner_only"})
UNATTENDED = "unattended"
PAUSES = "pauses"
WAIT_REASONS = {
    level.ASK_LEVEL: "You chose to approve every change this agent makes, so it waits for you.",
    level.ASK_DEFAULT: "Your approval level for this agent is Always ask (the default), so it waits for you.",
    level.ALWAYS: "This change always waits for you, whatever you let the agent do without asking.",
    level.CRITICAL: "This change lets the agent do more, so it waits for you unless you let this agent do everything "
    "without asking.",
    level.BROWSER_ONLY: "A trigger's address and secret are shown only in your browser, so this change waits for you.",
}
LABELS = {
    "name": "Name",
    "role": "Role",
    "instructions": "Instructions",
    "tone": "Tone",
    "greeting": "Greeting",
    "knowledge": "Knowledge",
    "plugins": "Plugins",
    "connections": "Connections",
    "surfaces": "Where it answers",
    "sign_in_modes": "Sign-in",
    "action_policy": "Allowed actions",
    "schedules": "Schedules",
    "check_before": "Check with you before",
    "priorities": "Priorities",
    "parent_agent_id": "Under",
    "unit_path": "Unit",
    "backup_user_id": "Backup",
    "leads_unit": "Leads unit",
    "responsibilities": "Responsibilities",
    "capabilities": "Capabilities",
    "status": "Status",
    "runtime": "Runtime",
    "run_review": "Review answers before delivery",
    **{key: setting.label for key, setting in SETTINGS.items()},
}
MESSAGES = {
    "agent_not_found": "This agent is not available to you.",
    "approval_level_above_instance_limit": "Your admin no longer allows this approval level on this instance.",
    "nothing_to_change": "Nothing to change: every value is already set or was not accepted.",
    "too_many_pending_changes": f"{MAX_PENDING_PER_AGENT} proposed changes already wait for the owner.",
    "change_not_found": "Settings change not found.",
    "change_not_pending": "This change is no longer waiting for a decision.",
    "change_not_applied": "Only an applied change can be undone.",
    "changed_since": "The agent's settings changed after this, so nothing was changed. Ask again.",
    "change_in_progress": "This change is being applied right now. Try again in a moment.",
    "change_not_undoable": "A copy, a template or a deleted agent cannot be undone.",
    "human_turn_required": "Only you can do this, in your own chat with the agent.",
    "undo_on_card": "Going back would widen what the agent may do, so undo it on the change's card.",
    "schedule_needs_browser": "A change to the agent's schedules is confirmed only in your browser.",
    "setting_not_available": "This setting cannot be changed from here.",
    "mcp_source_not_found": "That connection does not exist.",
    "trigger_not_found": "That trigger does not exist.",
    "unknown_git_host": "{brand} cannot store a token for that Git host.",
    "unknown_secret_kind": "{brand} cannot store that kind of secret.",
    "capability_limit": f"An agent has at most {caps.MAX_ACTIVE} active Capabilities.",
    "change_applied_use_undo": "This change was already applied. The person takes it back with Undo on its card.",
    "change_from_another_chat": "Only a change proposed in this chat can be withdrawn here.",
    "connections_not_ready": (
        "The schedule was not added: the agent cannot use these connections until you sign in to them or get access."
    ),
}


NEEDS_SIGN_IN = "sign_in_or_access"
NEEDS_ADMIN = "admin_turned_off"


def _err(status: int, code: str, **extra: Any) -> HTTPException:
    return HTTPException(
        status_code=status, detail={"code": code, "message": with_brand(MESSAGES.get(code, code)), **extra}
    )


class AgentSettingsScheduleItem(BaseModel):
    name: str
    schedule_local: str
    prompt: str
    enabled: bool = True


class AgentCapabilityItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    description: str | None = None


class AgentSettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    role: str | None = None
    instructions: str | None = None
    tone: str | None = None
    greeting: str | None = None
    knowledge: list[str] | None = Field(default=None, max_length=100)
    plugins: list[str] | None = Field(default=None, max_length=100)
    connections: list[str] | None = Field(default=None, max_length=100)
    surfaces: dict[str, bool] | None = None
    sign_in_modes: dict[str, str] | None = None
    action_policy: dict[str, dict[str, Any] | None] | None = None
    schedules: list[AgentSettingsScheduleItem] | None = None
    timezone: str | None = None
    check_before: Literal["writes", "outside", "deletes", "every_step"] | None = None
    status: Literal["draft", "ready"] | None = None
    runtime: str | None = None
    run_review: str | None = None
    instructions_artifact: str | None = None
    channels_allowed: bool | None = None
    execution_profile: ExecutionProfilePatch | None = None
    voice: VoicePatch | None = None
    paused: bool | None = None
    unattended_tools: list[str] | None = Field(default=None, max_length=200)
    sharing: list[str] | None = Field(default=None, max_length=100)
    spending: SpendingPatch | None = None
    triggers: dict[str, TriggerPatch | None] | None = None
    token_budget_monthly: int | None = Field(default=None, ge=0)
    my_approval_level: str | None = None
    computer: str | None = Field(default=None, max_length=64)
    lifecycle: Literal["duplicate", "save_as_template", "delete"] | None = None
    template_name: str | None = Field(default=None, max_length=200)
    template_description: str | None = Field(default=None, max_length=2000)
    parent_agent_id: str | None = None
    unit_path: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]] | None = (
        Field(default=None, max_length=16)
    )
    backup_user_id: str | None = None
    leads_unit: str | None = None
    responsibilities: (
        list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]] | None
    ) = Field(default=None, max_length=10)
    capabilities: list[AgentCapabilityItem] | None = Field(default=None, max_length=10)


class AgentSettingsChangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: str | None = None
    patch: AgentSettingsPatch
    reason: str | None = Field(default=None, max_length=300)


def _schedule_rows(agent_id: str) -> list[dict[str, Any]]:
    return [
        {
            "name": r["name"],
            "schedule": r["schedule"],
            "timezone": r.get("timezone"),
            "prompt": r["prompt"],
            "enabled": bool(r["enabled"]),
        }
        for r in agent_schedules_repo().list_for_agent(agent_id)
    ]


def current_settings(agent: dict[str, Any], owner_id: str) -> dict[str, Any]:
    from app.api.agents_admin import _serialize

    view = _serialize(agent, uid=owner_id, with_toolset=False)
    out = {field: view.get(field) for field in AGENT_FIELDS}
    out["instructions"] = view.get("instructions") or ""
    for field in LIST_FIELDS:
        out[field] = list(out.get(field) or [])
    for field in MODE_FIELDS:
        out[field] = view.get(field)
    out["surfaces"] = dict(out.get("surfaces") or {})
    out["sign_in_modes"] = dict(out.get("sign_in_modes") or {})
    out["action_policy"] = dict(out.get("action_policy") or {})
    out["schedules"] = _schedule_rows(str(agent["id"]))
    out["priorities"] = agent_settings_versions_repo().get_priorities(str(agent["id"]))
    out["check_before"] = check_before_of(out["instructions"])
    from src.people.switch import people_enabled

    if people_enabled():
        out.update(place_settings(str(agent["id"])))
        out.update(org_settings(str(agent["id"])))
    for key, setting in SETTINGS.items():
        if setting.available():
            out[key] = setting.read(agent)
    return out


def org_settings(agent_id: str) -> dict[str, Any]:
    from src.repositories import use_pg

    if not use_pg():
        return dict.fromkeys(ORG_FIELDS)
    return {"responsibilities": texts_of(agent_id), "capabilities": held_capabilities(agent_id)}


def _capability_key(items: Any) -> list[tuple[str, str]]:
    return sorted((str(i["name"]).lower(), str(i.get("description") or "")) for i in items or [])


def _same(field: str, left: Any, right: Any) -> bool:
    if field == "capabilities":
        return _capability_key(left) == _capability_key(right)
    if field in LIST_FIELDS:
        return sorted(left or []) == sorted(right or [])
    if field == "schedules":
        return _schedule_list(left) == _schedule_list(right)
    if field == "token_budget_monthly":
        return left == right
    return (left or None) == (right or None)


def _schedule_list(items: Any) -> list[dict[str, Any]]:
    return sorted(({"timezone": None, **item} for item in items or []), key=lambda item: item["name"])


def _merged(current: dict[str, Any], requested: dict[str, Any]) -> dict[str, Any]:
    out = dict(current)
    for key, value in requested.items():
        if value is None:
            out.pop(key, None)
        else:
            out[key] = value
    return out


def _utc_schedules(body: AgentSettingsPatch, owner_id: str, held: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    from app.api.agent_self_settings import OwnSettingsPatch, _validated_schedules

    if body.schedules is None:
        return None
    payload = OwnSettingsPatch(schedules=[item.model_dump() for item in body.schedules], timezone=body.timezone)
    return _validated_schedules(payload, owner_id, datetime.now(UTC), held)


def _planned_place(
    body: AgentSettingsPatch, agent: dict[str, Any] | None, owner_id: str, admin: bool
) -> dict[str, Any]:
    from app.api.people_gate import require_people_for_agent_route
    from src.people.place import validated_place

    asked = [key for key in PLACE_FIELDS if key in body.model_fields_set]
    if not asked:
        return {}
    require_people_for_agent_route()
    if agent is None:
        return {}
    return validated_place(agent, {key: getattr(body, key) for key in asked}, owner_id, admin=admin)


def _planned_org(body: AgentSettingsPatch, agent: dict[str, Any] | None, current: dict[str, Any]) -> dict[str, Any]:
    from app.api.capabilities import _description, _name
    from app.api.people_gate import require_people_for_agent_route

    asked = [key for key in ORG_FIELDS if key in body.model_fields_set and getattr(body, key) is not None]
    if not asked:
        return {}
    require_people_for_agent_route()
    if agent is None:
        return {}
    values: dict[str, Any] = {}
    if "responsibilities" in asked:
        values["responsibilities"] = list(dict.fromkeys(body.responsibilities or []))
    if "capabilities" in asked:
        merged = {str(i["name"]).lower(): dict(i) for i in current.get("capabilities") or []}
        for item in body.capabilities or []:
            name = _name(item.name)
            held = merged.get(name.lower())
            description = (
                _description(item.description) if item.description is not None else (held or {}).get("description")
            )
            merged[name.lower()] = {"name": name, "description": description}
        held_names = {str(i["name"]).lower() for i in current.get("capabilities") or []}
        proposed_names = {
            str(r["name"]).lower()
            for r in capabilities_repo()
            .for_holders([("agent", str(agent["id"]))], ("proposed",))
            .get(("agent", str(agent["id"])), [])
        }
        added = [key for key in merged if key not in held_names and key not in proposed_names]
        if capabilities_repo().count_active("agent", str(agent["id"])) + len(added) > caps.MAX_ACTIVE:
            raise _err(409, "capability_limit")
        values["capabilities"] = list(merged.values())
    return values


def plan_patch(
    body: AgentSettingsPatch,
    current: dict[str, Any],
    owner: dict[str, Any],
    agent: dict[str, Any],
    admin: bool = False,
) -> tuple[dict[str, Any], list[str]]:
    from app.api.agents_builder_shared import scope_item_refused
    from app.services.agent_ingredients import knowledge_sources_for

    raw = body.model_dump(exclude_unset=True)
    unavailable = [key for key in SETTINGS if key in raw and key not in current]
    builder = {key: raw[key] for key in PATCHABLE if key in raw}
    knowledge_ids = {str(k["id"]) for k in knowledge_sources_for(owner)} | set(current["knowledge"])
    for item_id in body.knowledge or []:
        if item_id not in knowledge_ids:
            raise scope_item_refused("knowledge", item_id)
    values = (
        sanitize_agent_patch(
            builder,
            knowledge_ids=knowledge_ids,
            plugin_ids=None,
            current_surfaces=current["surfaces"],
        )
        if builder
        else {}
    )
    if body.connections is not None:
        values["connections"] = [str(c) for c in dict.fromkeys(body.connections)]
    if body.sign_in_modes is not None:
        merged = _merged(current["sign_in_modes"], dict(body.sign_in_modes))
        values["sign_in_modes"] = {sid: mode for sid, mode in merged.items() if mode != EACH_PERSON}
    if body.action_policy is not None:
        values["action_policy"] = _merged(current["action_policy"], dict(body.action_policy))
    for key in ("status", "runtime", "run_review"):
        if raw.get(key) is not None and raw[key] in CHOICES[key] and _offered(key, raw[key], current.get(key)):
            values[key] = raw[key]
    for key, setting in SETTINGS.items():
        if key in raw and key in current:
            values[key] = setting.plan(raw[key], current[key], agent)
    template = {"name": body.template_name, "description": body.template_description}
    if values.get("lifecycle") == "save_as_template":
        values["_template"] = {key: value for key, value in template.items() if value}
    schedules = _utc_schedules(body, str(owner["id"]), current["schedules"])
    if schedules is not None:
        values["schedules"] = schedules
    held_check = current.get("check_before")
    if "instructions" in values and body.check_before is None and held_check:
        values["instructions"] = with_check_before(values["instructions"], held_check)
    if body.check_before is not None:
        values["check_before"] = body.check_before
        values["instructions"] = with_check_before(
            values.get("instructions", current["instructions"]), body.check_before
        )
    values.update(_planned_place(body, agent, str(owner["id"]), admin))
    values.update(_planned_org(body, agent, current))
    values = {key: value for key, value in values.items() if not _same(key, current.get(key), value)}
    ignored = sorted({key for key in raw if key not in values and key not in TEMPLATE_KEYS} | set(unavailable))
    return values, ignored


def _offered(key: str, value: str, held: Any) -> bool:
    from app.chat.tool_runtime import RUN_REVIEW_OFF, RUNTIME_TOOLS, tools_runtime_available
    from connectors.llm.routing import routing_enabled

    if value == held:
        return True
    if key == "runtime" and value == RUNTIME_TOOLS:
        return tools_runtime_available()
    if key == "run_review" and value != RUN_REVIEW_OFF:
        return routing_enabled()
    return True


def is_critical(values: dict[str, Any], current: dict[str, Any]) -> bool:
    if level.critical(values, current):
        return True
    return _widens_reach(values, current)


def _widens_reach(values: dict[str, Any], current: dict[str, Any]) -> bool:
    if values.get("_beyond_reach"):
        return True
    if any(setting.widens(values[key], current.get(key)) for key, setting in SETTINGS.items() if key in values):
        return True
    if any(key in values for key in ("runtime", "run_review")):
        return True
    modes = values.get("sign_in_modes") or {}
    if any(mode in OWNER_SIGN_IN_MODES and current["sign_in_modes"].get(sid) != mode for sid, mode in modes.items()):
        return True
    effective = values.get("sign_in_modes", current["sign_in_modes"])
    attached = set(values.get("connections") or []) - set(current["connections"])
    if any(effective.get(sid) in OWNER_SIGN_IN_MODES for sid in attached):
        return True
    policy = values.get("action_policy")
    if policy is None:
        return False
    held = current["action_policy"]
    if any(tool_id not in policy for tool_id in held):
        return True
    return any(tool_id not in held or held[tool_id] != rules for tool_id, rules in policy.items())


def _require_session_if_critical(request: Request | None, user: dict[str, Any], critical: bool) -> None:
    if critical and request is not None:
        require_session_token(request, user)


def _owner(owner_id: str) -> dict[str, Any]:
    owner = users_repo().get_by_id(owner_id)
    if owner is None or owner.get("active") is False:
        raise _err(403, "agent_not_found")
    return owner


def _shared_run_owner(authenticated: Any, agent_id: str | None) -> str | None:
    from app.auth.session_principal import AgentPrincipal

    if not isinstance(authenticated, AgentPrincipal) or not authenticated.caller_user_id:
        return None
    if str(authenticated.caller_user_id) == str(authenticated.owner_user_id):
        return None
    if agent_id and agent_id != authenticated.agent_id:
        return None
    return str(authenticated.owner_user_id)


def _shared_org_owner(authenticated: Any, body: AgentSettingsChangeRequest) -> str | None:
    owner_id = _shared_run_owner(authenticated, body.agent_id)
    if owner_id is None:
        return None
    asked = body.patch.model_fields_set
    if not asked or not set(asked) <= set(ORG_FIELDS):
        return None
    return owner_id


def _target_agent(agent_id: str, owner_id: str) -> dict[str, Any]:
    agent = agents_repo().get_by_id(agent_id) if agent_id else None
    if agent is None or agent.get("deleted_at") is not None or str(agent.get("owner_user_id")) != str(owner_id):
        raise _err(404, "agent_not_found")
    return agent


def _home_schedules(
    agent: dict[str, Any], change_id: str | None, held: list[dict[str, Any]], items: list[dict[str, Any]]
) -> None:
    from app.chat.schedule_home import home_changed_schedules, reports_in_chat

    if not change_id or not reports_in_chat(agent):
        return
    change = agent_settings_changes_repo().get(change_id.removeprefix("undo-"))
    home_changed_schedules(agent, (change or {}).get("session_id"), held, items)


def apply_values(agent: dict[str, Any], values: dict[str, Any], ctx: Ctx, change_id: str | None = None) -> None:
    ctx.template = dict(values.get("_template") or {})
    from app.api.agent_self_settings import _replace_schedules
    from app.api.agents_admin import UpdateAgentRequest, update_agent

    fields = {key: values[key] for key in (*AGENT_FIELDS, *MODE_FIELDS) if key in values}
    if fields:
        asyncio.run(update_agent(str(agent["id"]), UpdateAgentRequest(**fields), ctx.owner, ctx.conn))
    if "priorities" in values:
        agent_settings_versions_repo().set_priorities(str(agent["id"]), values["priorities"] or "")
    if "schedules" in values:
        held = agent_schedules_repo().list_for_agent(str(agent["id"]))
        _replace_schedules(agent, values["schedules"], datetime.now(UTC))
        _home_schedules(agent, change_id, held, values["schedules"])
    if any(key in values for key in PLACE_FIELDS):
        from src.people.place import apply_place

        apply_place(agent, values, str(ctx.owner["id"]), change_id)
    if any(key in values for key in ORG_FIELDS):
        from app.api.people_gate import require_people_for_agent_route

        require_people_for_agent_route()
        if "responsibilities" in values:
            apply_responsibilities(
                str(agent["id"]),
                list(values["responsibilities"] or []),
                str(ctx.owner["id"]),
                BY_AGENT if values.get("_proposed_by") == BY_AGENT else None,
                values.get("_responsibility_origins"),
            )
        if "capabilities" in values:
            try:
                promoted = apply_capabilities(
                    str(agent["id"]),
                    list(values["capabilities"] or []),
                    str(ctx.owner["id"]),
                    values.get("_proposed_capabilities") or (),
                )
            except CapabilityLimitReached:
                raise _err(409, "capability_limit") from None
            _finish_promotions(promoted, str(ctx.owner["id"]))
    for key, setting in SETTINGS.items():
        if key in values:
            try:
                setting.apply(agent, values[key], ctx)
            except NotAvailable:
                raise _err(409, "setting_not_available", field=key) from None
            if setting.reread:
                values[key] = setting.read(agent)


def _finish_promotions(promoted: list[dict[str, Any]], owner_id: str) -> None:
    from app.api.capabilities import finish_acceptance
    from app.notifications import resolve_notifications

    for row in promoted:
        finish_acceptance(row)
        resolve_notifications(f"capability_proposal:{row['id']}", "Accepted", by_user_id=owner_id)


def _restorable(values: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in values.items() if not key.startswith("_") and key != "check_before"}


def _restoring(before: dict[str, Any]) -> dict[str, Any]:
    kept = {key: before[key] for key in ("_responsibility_origins", "_proposed_capabilities") if key in before}
    return {**_restorable(before), **kept}


def _revalidated_place(agent: dict[str, Any], values: dict[str, Any], owner_id: str, admin: bool) -> dict[str, Any]:
    from src.people.place import validated_place

    asked = {key: values[key] for key in PLACE_FIELDS if key in values}
    if not asked:
        return values
    from app.api.people_gate import require_people_for_agent_route

    require_people_for_agent_route()
    return {**values, **validated_place(agent, asked, owner_id, admin=admin)}


def apply_or_restore(
    agent: dict[str, Any],
    values: dict[str, Any],
    restore: dict[str, Any],
    ctx: Ctx,
    change_id: str | None = None,
) -> None:
    values = _revalidated_place(agent, values, str(ctx.owner["id"]), ctx.admin)
    try:
        apply_values(agent, values, ctx, change_id)
    except Exception:
        try:
            apply_values(agent, _restoring(restore), ctx)
        except Exception:
            logger.exception("settings change: could not restore agent %s after a failed change", agent.get("id"))
        raise


def _connection_name(source_id: str) -> str:
    source = mcp_sources_repo().get(source_id)
    return str((source or {}).get("name") or source_id)


def _routine(item: dict[str, Any], zone: tuple[str, Any, datetime] | None = None) -> str:
    state = "" if item.get("enabled", True) else ", paused"
    if item.get("timezone"):
        from src.scheduler import describe_schedule

        return f"{item['name']} ({describe_schedule(item['schedule'], item['timezone'])}{state}): {item['prompt']}"
    if zone is None:
        return f"{item['name']} ({item['schedule']} UTC{state}): {item['prompt']}"
    from src.agent_tasks.when import ScheduleNotConvertible, schedule_to_local_exact
    from src.scheduler import describe_schedule

    name, tz, now = zone
    raw = " ".join(str(item["schedule"]).split())
    try:
        local = schedule_to_local_exact(raw, tz, now)
    except ScheduleNotConvertible:
        local = raw
    if local == raw:
        offset = now.astimezone(tz).utcoffset()
        described = describe_schedule(raw, "UTC")
        whole = not offset or offset.total_seconds() % 3600 == 0
        when = described if whole or ":" not in described else f"{raw} UTC"
    elif _steady_offset(tz, now):
        when = describe_schedule(local, name)
    else:
        here = describe_schedule(local, name)
        when = f"{describe_schedule(raw, 'UTC')}, which is {here[:1].lower()}{here[1:]} until the clocks change"
    return f"{item['name']} ({when}{state}): {item['prompt']}"


def _steady_offset(zone: Any, now: datetime) -> bool:
    start = datetime(now.year, 1, 1)  # noqa: DTZ001
    return len({zone.utcoffset(start + timedelta(days=day)) for day in range(0, 366, 7)}) == 1


def _owner_zone(owner_id: str | None) -> tuple[str, Any, datetime] | None:
    if not owner_id:
        return None
    from src.agent_tasks.when import user_timezone, zone_of

    name = user_timezone(owner_id)
    return name, zone_of(name), datetime.now(UTC)


def _place_names(field: str, ids: list[Any]) -> list[str | None]:
    if field == "leads_unit":
        return [str(v) if v else None for v in ids]
    if field == "unit_path":
        return [" / ".join(v) if v else None for v in ids]
    wanted = [str(v) for v in ids if v]
    if field == "parent_agent_id":
        found = agents_repo().get_by_ids(wanted) if wanted else {}
        names = {k: v.get("name") for k, v in found.items()}
    else:
        names = {k: v.get("name") or v.get("email") for k, v in users_repo().get_info_by_ids(wanted).items()}
    return [(names.get(str(v)) or str(v)) if v else None for v in ids]


def _names_for(values: dict[str, Any], owner_id: str) -> dict[str, str]:
    from app.services.agent_ingredients import knowledge_source_names_for

    if "knowledge" not in values:
        return {}
    try:
        return knowledge_source_names_for(users_repo().get_by_id(owner_id) or {"id": owner_id})
    except Exception:
        logger.warning("settings change: knowledge names could not be read", exc_info=True)
        return {}


def _change_rows(
    values: dict[str, Any], before: dict[str, Any], names: dict[str, str], owner_id: str | None = None
) -> list[dict[str, Any]]:
    shown = [key for key in SETTING_FIELDS if key in values]
    if "check_before" in values and values.get("_instructions_asked") is not True:
        shown = [key for key in shown if key != "instructions"]
    rows = []
    for field in shown:
        row: dict[str, Any] = {"field": field, "label": LABELS[field]}
        old, new = before.get(field), values[field]
        if field in LIST_FIELDS:
            name = _connection_name if field == "connections" else lambda item_id: names.get(item_id, item_id)
            row["added"] = [name(v) for v in new if v not in (old or [])]
            row["removed"] = [name(v) for v in (old or []) if v not in new]
        elif field == "schedules":
            zone = _owner_zone(owner_id)
            was = {_routine(item, zone) for item in old or []}
            now = {_routine(item, zone) for item in new}
            row["added"] = sorted(now - was)
            row["removed"] = sorted(was - now)
        elif field in SETTINGS:
            rows.extend(_setting_rows(field, old, new))
            continue
        elif field == "action_policy":
            rows.append(policy_row(LABELS[field], old, new))
            continue
        elif field == "surfaces":
            row["before"], row["after"] = _surfaces_shown(old), _surfaces_shown(new)
        elif field == "sign_in_modes":
            row["before"], row["after"] = _sign_ins_shown(old), _sign_ins_shown(new)
        elif field == "check_before":
            row["before"] = CHECK_BEFORE.get(old or "")
            row["after"] = CHECK_BEFORE[new]
        elif field in PLACE_FIELDS:
            row["before"], row["after"] = _place_names(field, [old, new])
        elif field == "responsibilities":
            row["before"], row["after"] = _numbered(old), _numbered(new)
        elif field == "capabilities":
            was = {_capability_identity(i): i for i in old or []}
            now = {_capability_identity(i): i for i in new or []}
            row["added"] = [_capability_line(i) for key, i in now.items() if key not in was]
            row["removed"] = [_capability_line(i) for key, i in was.items() if key not in now]
        else:
            row["before"], row["after"] = old, new
        rows.append(row)
    return rows


def _capability_identity(item: dict[str, Any]) -> tuple[str, str]:
    return str(item["name"]).lower(), str(item.get("description") or "").strip()


def _capability_line(item: dict[str, Any]) -> str:
    description = str(item.get("description") or "").strip()
    return f"{item['name']}: {description}" if description else str(item["name"])


def _numbered(items: Any) -> str | None:
    return "\n".join(f"{n}. {text}" for n, text in enumerate(items or [], 1)) or None


def _group_name(group_id: str) -> str:
    from app.auth.group_sources import group_labels
    from src.grant_scopes import EVERYONE_TARGET_ID, EVERYONE_TARGET_LABEL
    from src.repositories import user_groups_repo

    if group_id == EVERYONE_TARGET_ID:
        return EVERYONE_TARGET_LABEL
    group = user_groups_repo().get(group_id)
    return group_labels.group_label(group or {}) or group_id


def _trigger_rows(old: dict[str, Any], new: dict[str, Any]) -> list[dict[str, Any]]:
    changed = [f"{name} (changed)" for name in new if name in old and new[name] != old[name]]
    return [
        {
            "field": "triggers",
            "label": SETTINGS["triggers"].label,
            "added": sorted([name for name in new if name not in old] + changed),
            "removed": sorted(name for name in old if name not in new),
        }
    ]


def _setting_rows(field: str, old: Any, new: Any) -> list[dict[str, Any]]:
    setting = SETTINGS[field]
    if field == "triggers":
        return _trigger_rows(old or {}, new or {})
    if setting.listed:
        name = {"sharing": _group_name, "unattended_tools": grant_key_name}.get(field, str)
        return [
            {
                "field": field,
                "label": setting.label,
                "added": [name(v) for v in new or [] if v not in (old or [])],
                "removed": [name(v) for v in old or [] if v not in (new or [])],
            }
        ]
    if not setting.parts:
        return [{"field": field, "label": setting.label, "before": setting.show(old), "after": setting.show(new)}]
    old, new = old or {}, new or {}
    return [
        {"field": f"{field}.{part}", "label": label, "before": _shown(old.get(part)), "after": _shown(new.get(part))}
        for part, label in setting.parts.items()
        if old.get(part) != new.get(part)
    ]


def _sign_ins_shown(value: Any) -> str | None:
    return "; ".join(f"{_connection_name(sid)}: {mode}" for sid, mode in (value or {}).items()) or None


def _surfaces_shown(value: Any) -> str:
    return ", ".join(name for name, on in (value or {}).items() if on) or "nowhere"


def _shown(value: Any) -> Any:
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, list):
        return ", ".join(str(item) for item in value)
    return value


def undoable(values: dict[str, Any]) -> bool:
    return all(SETTINGS[key].undoable for key in values if key in SETTINGS)


def _reason(row: dict[str, Any], values: dict[str, Any]) -> str | None:
    if row["status"] != "pending":
        return None
    waits = _waiting_reason(row, values)
    note = values.get("_note")
    if not note:
        return waits
    return f"{waits} The agent's reason: {note}" if waits else f"The agent's reason: {note}"


def _waiting_reason(row: dict[str, Any], values: dict[str, Any]) -> str | None:
    if values.get("lifecycle") == "delete":
        return "Deleting an agent always waits for you."
    waits = row["patch"].get("waits")
    if waits in WAIT_REASONS:
        return WAIT_REASONS[waits]
    if row["origin"] != "person" and not row["critical"]:
        return None
    if row["critical"]:
        return "This change widens what the agent may do, so it always waits for you."
    return "Pausing stops this conversation, so it waits until you apply it."


def change_view(
    row: dict[str, Any],
    agent: dict[str, Any] | None = None,
    ignored: list[str] | None = None,
    revealed: list[dict[str, Any]] | None = None,
) -> dict:
    agent = agent if agent is not None else (agents_repo().get_by_id(row["agent_id"]) or {})
    values = row["patch"].get("values", {})
    return {
        "id": row["id"],
        "agent_id": row["agent_id"],
        "agent_name": agent.get("name"),
        "status": row["status"],
        "origin": row["origin"],
        "critical": bool(row["critical"]),
        "changes": _change_rows(
            values, row["before"], _names_for(values, str(row["owner_user_id"])), str(row["owner_user_id"])
        ),
        "ignored": ignored or [],
        "created_at": row["created_at"].isoformat(),
        "expires_at": row["expires_at"].isoformat() if row.get("expires_at") else None,
        "decided_at": row["decided_at"].isoformat() if row.get("decided_at") else None,
        "confirm_in_chat": True,
        "undoable": undoable(values) and bool(agent) and agent.get("deleted_at") is None,
        "reason": _reason(row, values),
        "revealed": revealed or [],
    }


def _audit(action: str, owner_id: str, row: dict[str, Any], result: str = "success") -> None:
    log_safe(
        user_id=owner_id,
        action=action,
        resource=f"agent:{row['agent_id']}",
        params={
            "agent_id": row["agent_id"],
            "change_id": row["id"],
            "fields": sorted(k for k in row["patch"].get("values", {}) if not k.startswith("_")),
            "counts": {k: len(v or []) for k, v in row["patch"].get("values", {}).items() if k in ORG_FIELDS},
            "origin": row["origin"],
            "critical": bool(row["critical"]),
        },
        result=result,
    )


def _with_own_agent(agent_id: str, owner: dict[str, Any]) -> bool:
    agent = agents_repo().get_by_id(agent_id) if agent_id else None
    return not agent_id or (agent is not None and str(agent.get("owner_user_id")) == str(owner["id"]))


def _human_turn(session_id: str, owner: dict[str, Any]) -> bool:
    session = chat_session_repo().get_session(session_id)
    agent_id = str(getattr(session, "agent_id", None) or "")
    if session is None or not _with_own_agent(agent_id, owner):
        return False
    try:
        verified_human_turn(owner, session_id, agent_id, HUMAN_CHAT_SURFACES)
    except HumanTurnRefused:
        return False
    return True


def _validate_reach(owner_id: str, session_id: str, authenticated: Any, values: dict, current: dict) -> None:
    from app.api.conversational_agents import _validate_scope

    session = chat_session_repo().get_session(session_id)
    source_agent_id = str(getattr(session, "agent_id", None) or "")
    added = {field: [v for v in values.get(field) or [] if v not in current[field]] for field in LIST_FIELDS}
    if source_agent_id and any(added.values()):
        _validate_scope(
            owner_id, source_agent_id, authenticated, added["knowledge"], added["plugins"], added["connections"]
        )


def _before(values: dict[str, Any], current: dict[str, Any], agent_id: str) -> dict[str, Any]:
    before = {key: current.get(key) for key in values if not key.startswith("_")}
    if "responsibilities" in values:
        before["_responsibility_origins"] = origins_of(agent_id)
    if "capabilities" in values:
        before["_proposed_capabilities"] = proposed_capability_names(agent_id)
    if any(field in values for field in LIST_FIELDS):
        before.update({field: current.get(field) for field in MODE_FIELDS})
    return before


def _record(
    *,
    agent: dict[str, Any],
    owner_id: str,
    session_id: str | None,
    values: dict[str, Any],
    current: dict[str, Any],
    applied: bool,
    human: bool,
    critical: bool,
    waits: str | None = None,
    own_setup: str | None = None,
) -> dict[str, Any]:
    marks = {"waits": waits, "own_setup": own_setup}
    row = agent_settings_changes_repo().create(
        max_pending=None if applied else MAX_PENDING_PER_AGENT,
        id=str(uuid.uuid4()),
        agent_id=str(agent["id"]),
        owner_user_id=owner_id,
        session_id=session_id,
        status="applying" if applied else "pending",
        origin="person" if human else "agent",
        critical=critical,
        patch={"values": values, **{key: mark for key, mark in marks.items() if mark}},
        before=_before(values, current, str(agent["id"])),
        expires_at=None if applied else datetime.now(UTC) + PROPOSAL_TTL,
    )
    if row is None:
        raise _err(429, "too_many_pending_changes")
    if not applied and not row.get("reused"):
        _audit("agent.settings_change.propose", owner_id, row)
        if not human:
            _tell_owner(agent, owner_id, row)
    return row


def record_owner_responsibilities(
    agent_id: str,
    owner_id: str,
    held: list[str],
    origins: dict[str, str | None],
    texts: list[str],
) -> str | None:
    if held == texts:
        return None
    repo = agent_settings_changes_repo()
    row = repo.create(
        max_pending=None,
        id=str(uuid.uuid4()),
        agent_id=agent_id,
        owner_user_id=owner_id,
        session_id=None,
        status="applying",
        origin="person",
        critical=False,
        patch={"values": {"responsibilities": texts}},
        before={"responsibilities": held, "_responsibility_origins": origins},
        expires_at=None,
    )
    if row is None:
        return None
    repo.transition(row["id"], "applying", "applied", owner_id)
    return str(row["id"])


def _tell_owner(agent: dict[str, Any], owner_id: str, row: dict[str, Any]) -> None:
    from src.repositories import agent_conversation_repo
    from src.repositories.agent_conversations_pg import AGENT_POST_KEY_PREFIX, TopicClosed

    owner = users_repo().get_by_id(owner_id) or {}
    repo = agent_conversation_repo()
    note = row["patch"].get("values", {}).get("_note")
    content = (
        f"{agent.get('name') or 'This agent'} proposes a change to its settings. Nothing changes until "
        f"you apply it.{f' Its reason: {note}' if note else ''}\n\n```{CHANGE_FENCE}\n{row['id']}\n```"
    )
    try:
        main = repo.get_main(str(owner.get("email") or ""), str(agent["id"]))
        if main is None or main.id == row.get("session_id"):
            return
        with repo.engine.begin() as conn:
            repo.lock_thread_on(conn, main.id)
            post = repo.append_agent_post(
                conn,
                session_id=main.id,
                content=content,
                client_msg_id=f"{AGENT_POST_KEY_PREFIX}settings-change-{row['id']}",
            )
    except (TopicClosed, LookupError):
        logger.info("settings change %s: the owner's conversation is closed or gone", row["id"])
        return
    if post.created:
        _announce(owner_id, main.id, str(post.message.id))


def _announce(owner_id: str, session_id: str, message_id: str) -> None:
    from urllib.parse import quote

    from app.notifications import publish_notification

    payload = {
        "kind": "agent_post",
        "title": "New message from your agent",
        "body": "",
        "event_key": f"agent_post:{message_id}",
        "url": f"/chat?session={quote(session_id, safe='')}",
    }
    try:
        publish_notification(owner_id, payload, inbox=False)
    except Exception:
        logger.warning("settings change: live notification failed", exc_info=True)


def propose_change(
    *,
    agent: dict[str, Any],
    owner_id: str,
    session_id: str | None,
    values: dict[str, Any],
    current: dict[str, Any],
    human: bool = False,
    waits: str | None = None,
    own_setup: str | None = None,
) -> dict[str, Any]:
    return _record(
        agent=agent,
        owner_id=owner_id,
        session_id=session_id,
        values=values,
        current=current,
        applied=False,
        human=human,
        critical=is_critical(values, current),
        waits=waits,
        own_setup=own_setup,
    )


def record_change(
    *,
    agent: dict[str, Any],
    owner: dict[str, Any],
    session_id: str | None,
    values: dict[str, Any],
    current: dict[str, Any],
    human: bool,
    ctx: Ctx,
) -> dict[str, Any]:
    owner_id = str(owner["id"])
    if "responsibilities" in values:
        values = {**values, "_proposed_by": BY_AGENT}
    waits = wait_reason(values, current, agent, owner, session_id, human)
    if waits is not None:
        return propose_change(
            agent=agent,
            owner_id=owner_id,
            session_id=session_id,
            values=values,
            current=current,
            human=human,
            waits=waits,
        )
    with _agent_lock(str(agent["id"])):
        fresh = current_settings(agent, owner_id)
        if not all(_same(key, fresh.get(key), current.get(key)) for key in _restorable(values)):
            raise _err(409, "changed_since")
        return _apply_now(agent, owner, session_id, values, current, ctx)


def wait_reason(
    values: dict[str, Any],
    current: dict[str, Any],
    agent: dict[str, Any],
    owner: dict[str, Any],
    session_id: str | None,
    human: bool,
) -> str | None:
    if not human:
        return UNATTENDED
    if _stops_this_turn(values, agent, session_id):
        return PAUSES
    if _names_itself(values, agent, current):
        return None
    critical = is_critical(values, current)
    waits = level.waits(values, current, level.level_for(owner, str(agent["id"])), critical)
    return level.ask_mark(owner, str(agent["id"])) if waits == level.ASK_LEVEL else waits


NAMING_FIELDS = frozenset({"name", "role", "instructions", "check_before"})


def _names_itself(values: dict[str, Any], agent: dict[str, Any], current: dict[str, Any]) -> bool:
    from src.agent_chat_setup.names import is_placeholder_name

    if not is_placeholder_name(agent.get("name")) or "name" not in values:
        return False
    if "check_before" in values and current.get("check_before"):
        return False
    return {key for key in values if not key.startswith("_")} <= NAMING_FIELDS


def _stops_this_turn(values: dict[str, Any], agent: dict[str, Any], session_id: str | None) -> bool:
    if values.get("paused") is not True or not session_id:
        return False
    session = chat_session_repo().get_session(session_id)
    return str(getattr(session, "agent_id", None) or "") == str(agent["id"])


def _apply_now(
    agent: dict[str, Any],
    owner: dict[str, Any],
    session_id: str | None,
    values: dict[str, Any],
    current: dict[str, Any],
    ctx: Ctx,
) -> dict[str, Any]:
    owner_id = str(owner["id"])
    row = _record(
        agent=agent,
        owner_id=owner_id,
        session_id=session_id,
        values=values,
        current=current,
        applied=True,
        human=True,
        critical=is_critical(values, current),
    )
    repo = agent_settings_changes_repo()
    try:
        apply_or_restore(agent, values, row["before"], ctx, str(row["id"]))
    except Exception:
        failed = repo.transition(row["id"], "applying", "failed", owner_id) or row
        _audit("agent.settings_change.apply", owner_id, failed, "failure")
        raise
    settled = {**row["patch"], "values": values}
    applied = repo.transition(row["id"], "applying", "applied", owner_id, patch=settled) or row
    _audit("agent.settings_change.apply", owner_id, applied)
    return applied


def own_setup_proposal(
    session_id: str, agent: dict[str, Any], owner_id: str, values: dict[str, Any], intent: str = "update"
) -> dict | None:
    from src.agent_chat_setup.switch import enabled

    if not enabled():
        return None
    owner = _owner(owner_id)
    human = _human_turn(session_id, owner)
    current = current_settings(agent, owner_id)
    held_check = current.get("check_before")
    if "instructions" in values and held_check:
        values = {**values, "instructions": with_check_before(values["instructions"] or "", held_check)}
    values = {key: value for key, value in values.items() if not _same(key, current.get(key), value)}
    if not values:
        return None
    waits = wait_reason(values, current, agent, owner, session_id, human)
    if waits is None:
        return None
    row = propose_change(
        agent=agent,
        owner_id=owner_id,
        session_id=session_id,
        values=values,
        current=current,
        human=human,
        waits=waits,
        own_setup=intent,
    )
    return change_view(row, agent)


@router.post("", response_model=AgentSettingsChangeOut, status_code=201)
def change_agent_settings(
    body: AgentSettingsChangeRequest,
    request: Request,
    principal: tuple[str, str, str] = Depends(require_posting_session),
    authenticated: Any = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    """Change the settings of an agent the person owns, from a chat session: name, role, instructions, tone, greeting, knowledge, plugins, connections, sign-in modes, surfaces, action policy, schedules (the full list, clock times in the owner's time zone or `timezone`; a schedule sent back with its stored cadence, or the one shown in the owner's time zone, keeps its own time zone), `check_before` (what the agent checks with the person before acting: `writes`, `outside`, `deletes`, `every_step`), `status`, `runtime`, `run_review`, `instructions_artifact` (an artifact id, `""` stops), `channels_allowed`, `execution_profile` and `voice` (both merged; `null` resets a field), `paused` and `computer` (the computer it works on: a computer id of the person's, `own` or an empty string for none). A setting switched off on this instance is returned in `ignored`. While the People section is on, `parent_agent_id` (an agent's id or its exact name among the owner's agents), `unit_path` and `backup_user_id` set where the agent sits (`400 agent_parent_invalid`, `agent_unit_follows_parent`, `agent_unit_unknown`, `agent_backup_invalid`, and `agent_unit_outside_owner_unit` when an owner who is not an admin would put the agent, or a unit it leads, outside their own unit and the units below it; `409 people_disabled` while off), and `leads_unit` makes the agent lead an agent-led unit of that name under its own unit, whose members are the agents under it (an empty string or `null` removes the unit; `400 agent_unit_name_invalid`, `agent_unit_lead_invalid` for the Personal agent or for an owner who is not an admin and has no unit in the directory, `409 agent_unit_name_taken`). `responsibilities` is the full list (at most 10 items of 1 to 300 characters) of what the agent answers for and replaces its list; `capabilities` is a list of `{name, description?}` (at most 10) added to the agent's Capabilities as declared (`400 capability_name_invalid`, `capability_description_invalid`, `409 capability_limit`; `409 people_disabled` while the People section is off). `reason` (up to 300 characters) is shown to the owner with a proposal. `agent_id` defaults to the agent of the calling session. In the owner's live human turn (web, Slack or Teams) with an agent they own the change is applied at once (`status: applied`) and can be undone; any other turn (a scheduled, triggered or delegated run) records a proposal the owner confirms (`status: pending`), and so does a critical change (a connection signed in with the owner's account, a new allowed action, allowing team channels, more internet access, a raised run limit, another sandbox or resuming a paused agent) and pausing the agent of the calling session. The owner's approval level for the agent decides in their live turn: `ask` makes every change a proposal, `except_critical` applies it at once unless it is critical, and `everything` applies it at once, critical changes and schedules too; adding or changing a schedule and changing a `check_before` that is set are critical, and deleting the agent, a looser `my_approval_level`, more `unattended_tools`, sharing with everyone and removing every allowed-action limit always wait for the owner. A turn with an agent someone else owns and shared with the person only proposes. Values are checked like `PUT /api/v1/agents/{agent_id}`; ids the person cannot use are refused (`scope_item_not_accessible`), invalid values are returned in `ignored`. A new or resumed schedule on an agent with a connection that does not work yet is refused with `409 connections_not_ready`, listing them in `connections` (`needs`: `sign_in_or_access`, or `admin_turned_off` for a connection an admin turned off), and so is confirming such a proposal; nothing changes. A connection works when the owner may use it and the agent has a credential for it at run time: the owner's sign-in, or the agent's own token for a connection that takes one. `404 agent_not_found`, `400 nothing_to_change`, `429 too_many_pending_changes`."""
    session_id, owner_id, email = principal
    session = chat_session_repo().get_session(session_id)
    shared_owner = _shared_org_owner(authenticated, body)
    if shared_owner is not None:
        owner_id = shared_owner
    else:
        body = _with_chat_zone(body, owner_id, session_id, email)
    owner = _owner(owner_id)
    agent = _target_agent(body.agent_id or str(getattr(session, "agent_id", None) or ""), owner_id)
    human = shared_owner is None and _human_turn(session_id, owner)
    if not human and "unattended_tools" in body.patch.model_fields_set:
        raise _err(403, "human_turn_required")
    current = current_settings(agent, owner_id)
    values, ignored = plan_patch(body.patch, current, owner, agent, is_admin_session(authenticated))
    if "instructions" in body.patch.model_fields_set and "instructions" in values:
        values["_instructions_asked"] = True
    if not [key for key in values if not key.startswith("_")]:
        raise _err(400, "nothing_to_change", ignored=ignored)
    if body.reason and body.reason.strip():
        values["_note"] = body.reason.strip()
    try:
        _validate_reach(owner_id, session_id, authenticated, values, current)
    except HTTPException as exc:
        if not human or not _beyond_reach(exc):
            raise
        _owner_may_add(owner, conn, values, current)
        values["_beyond_reach"] = True
    _refuse_schedule_before_connections_work(agent, owner, values, current)
    ctx = Ctx(owner=owner, conn=conn, request=request, admin=is_admin_session(authenticated))
    row = record_change(
        agent=agent,
        owner=owner,
        session_id=session_id,
        values=values,
        current=current,
        human=human,
        ctx=ctx,
    )
    return change_view(row, agent, ignored, _not_secret(ctx.reveals))


def _refuse_schedule_before_connections_work(
    agent: dict[str, Any], owner: dict[str, Any], values: dict[str, Any], current: dict[str, Any]
) -> None:
    if "schedules" not in values or agent.get("is_default"):
        return
    running = {item["name"] for item in current["schedules"] if item.get("enabled")}
    if not any(item.get("enabled") and item["name"] not in running for item in values["schedules"]):
        return
    try:
        waiting = _connections_not_working(agent, owner, values.get("connections", current["connections"]))
    except Exception:
        logger.warning("settings change: connection readiness unreadable for %s", agent.get("id"), exc_info=True)
        return
    if waiting:
        raise _err(409, "connections_not_ready", connections=waiting, message=_not_ready_message(waiting))


def _not_ready_message(waiting: list[dict]) -> str:
    signs_in = ", ".join(item["name"] for item in waiting if item["needs"] == NEEDS_SIGN_IN)
    turned_off = ", ".join(item["name"] for item in waiting if item["needs"] == NEEDS_ADMIN)
    reasons = []
    if signs_in:
        reasons.append(f"the agent cannot use {signs_in} until you sign in or get access")
    if turned_off:
        reasons.append(f"an admin turned off {turned_off}; ask them to turn it back on, or remove it from the agent")
    return "The schedule was not added: " + "; ".join(reasons) + "."


def _connections_not_working(agent: dict[str, Any], owner: dict[str, Any], source_ids: list[str]) -> list[dict]:
    from app.api.mcp_passthrough import _visible_passthrough_tools
    from app.api.mcp_policy import PerUserCredentialMissing, enforce_per_user_credential
    from app.services.mcp_member_access import member_access_source_ids_for

    reachable: set[str] | None = None
    waiting = []
    for source_id in source_ids:
        source = mcp_sources_repo().get(str(source_id))
        if source is None:
            continue
        name = str(source.get("name") or source_id)
        if source.get("enabled") is False:
            waiting.append({"source_id": str(source_id), "name": name, "needs": NEEDS_ADMIN})
            continue
        if (source.get("scope") or "shared").lower() != "per_user":
            continue
        if reachable is None:
            reachable = {str(t["source_id"]) for t in _visible_passthrough_tools(owner)}
            reachable |= {str(sid) for sid in member_access_source_ids_for(owner["id"])}
        works = str(source_id) in reachable
        if works:
            try:
                enforce_per_user_credential(source, str(owner["id"]), str(agent["id"]))
            except PerUserCredentialMissing:
                works = False
        if not works:
            waiting.append({"source_id": str(source_id), "name": name, "needs": NEEDS_SIGN_IN})
    return waiting


def _with_chat_zone(
    body: AgentSettingsChangeRequest, owner_id: str, session_id: str, email: str
) -> AgentSettingsChangeRequest:
    from app.chat.browser_zone import chat_schedule_zone

    if body.patch.schedules is None:
        return body
    zone = chat_schedule_zone(body.patch.timezone, owner_id, session_id, email)
    if zone == body.patch.timezone:
        return body
    return body.model_copy(update={"patch": body.patch.model_copy(update={"timezone": zone})})


def _owner_may_add(owner: dict[str, Any], conn: Any, values: dict[str, Any], current: dict[str, Any]) -> None:
    from app.api.agents_admin import _refuse_beyond_creator
    from app.api.agents_builder_shared import _validated_connections

    added = {field: [v for v in values.get(field) or [] if v not in current[field]] for field in LIST_FIELDS}
    if added["knowledge"] or added["plugins"]:
        _refuse_beyond_creator(owner, conn, added["knowledge"], added["plugins"])
    if added["connections"]:
        _validated_connections(added["connections"], str(owner["id"]), set(current["connections"]))


def _beyond_reach(exc: HTTPException) -> bool:
    return isinstance(exc.detail, dict) and exc.detail.get("code") == "scope_item_not_accessible"


def _not_secret(reveals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [item for item in reveals if not item.get("secret")]


def _owned_change(change_id: str, user_id: str, reap: bool = True) -> dict[str, Any]:
    repo = agent_settings_changes_repo()
    row = repo.get(change_id)
    if row is None or str(row["owner_user_id"]) != str(user_id):
        raise _err(404, "change_not_found")
    started = row.get("decided_at")
    if reap and row["status"] == "applying" and started is not None and datetime.now(UTC) - started > STALE_APPLYING:
        row = _reap_abandoned(row, str(user_id))
    return row


def _reap_abandoned(row: dict[str, Any], user_id: str) -> dict[str, Any]:
    from src.repositories.agent_settings_changes_pg import AgentLockBusy

    repo = agent_settings_changes_repo()
    try:
        with repo.agent_lock(str(row["agent_id"])):
            return repo.transition(str(row["id"]), "applying", "failed", user_id) or repo.get(str(row["id"])) or row
    except AgentLockBusy:
        return row


@contextmanager
def _agent_lock(agent_id: str) -> Iterator[None]:
    from src.repositories.agent_settings_changes_pg import AgentLockBusy

    try:
        with agent_settings_changes_repo().agent_lock(agent_id):
            yield
    except AgentLockBusy as exc:
        raise _err(409, "change_in_progress") from exc


def _unchanged_since(row: dict[str, Any], current: dict[str, Any], expected: dict[str, Any]) -> bool:
    changed = _restorable(row["patch"].get("values", {}))
    if not all(_same(key, current.get(key), expected.get(key)) for key in changed):
        return False
    modes = [field for field in MODE_FIELDS if field in row["before"]]
    if row["status"] == "pending":
        return all(current.get(field) == row["before"][field] for field in modes)
    return all(current.get(field) == "selected" for field in modes)


def _rebased_lists(
    base: dict[str, Any], target: dict[str, Any], current: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any], bool]:
    base, target, moved = dict(base), dict(target), False
    for field in LIST_FIELDS:
        if field not in base or field not in target or _same(field, current.get(field), base[field]):
            continue
        was, wanted, now = base[field] or [], target[field] or [], current.get(field) or []
        kept = [item for item in now if item in wanted or item not in was]
        target[field] = kept + [item for item in wanted if item not in was and item not in now]
        base[field] = list(now)
        moved = True
    return base, target, moved


def _undo(change_id: str, user_id: str, ctx: Ctx, reach: Any = None) -> dict[str, Any]:
    row = _owned_change(change_id, user_id)
    with _agent_lock(str(row["agent_id"])):
        return _undo_locked(_owned_change(change_id, user_id, reap=False), user_id, ctx, reach)


def _undo_locked(row: dict[str, Any], user_id: str, ctx: Ctx, reach: Any) -> dict[str, Any]:
    change_id = str(row["id"])
    if row["status"] == "applying":
        raise _err(409, "change_in_progress")
    if row["status"] != "applied":
        raise _err(409, "change_not_applied")
    values = row["patch"].get("values", {})
    if not undoable(values):
        raise _err(409, "change_not_undoable")
    agent = _target_agent(row["agent_id"], user_id)
    current = current_settings(agent, user_id)
    values, before, moved = _rebased_lists(values, row["before"], current)
    if moved and any(before[field] != current.get(field) for field in MODE_FIELDS if field in before):
        raise _err(409, "changed_since")
    if not _unchanged_since(row, current, values):
        raise _err(409, "changed_since")
    if reach is not None:
        reach(_restorable(before), current)
    repo = agent_settings_changes_repo()
    if repo.transition(change_id, "applied", "applying", user_id) is None:
        raise _err(409, "change_not_applied")
    try:
        apply_or_restore(agent, _restoring(before), values, ctx, f"undo-{change_id}")
    except Exception:
        repo.restore_status(change_id, "applied")
        raise
    done = repo.transition(change_id, "applying", "undone", user_id) or row
    _audit("agent.settings_change.undo", user_id, done)
    return change_view(done, agent, revealed=ctx.reveals)


def lifecycle_choices() -> list[str]:
    return ["duplicate", "delete"]


def _choices_for(agent: dict[str, Any], owner_id: str, request: Request, human: bool) -> dict[str, Any]:
    from app.agent_execution_policy import get_execution_policy
    from app.api.agent_settings_fields import APPROVAL_LEVELS, _share_targets
    from app.api.agent_tool_approvals import _available, _instance_uses_engine
    from app.services.agent_ingredients import knowledge_sources_for

    policy = get_execution_policy().to_dict()
    return {
        "status": sorted(CHOICES["status"]),
        "runtime": sorted(CHOICES["runtime"]),
        "run_review": sorted(CHOICES["run_review"]),
        "unattended_tools": [
            {"key": item["key"], "label": item["label"], "source": item["source"]}
            for item in _available(agent, _instance_uses_engine(request, agent))
        ],
        "action_policy": action_tool_choices(agent),
        "sharing": [{"id": t["id"], "name": t["name"]} for t in (_share_targets(owner_id) if human else [])],
        "knowledge": [
            {"id": str(item["id"]), "name": item["name"], "kind": item["kind"]}
            for item in (knowledge_sources_for(users_repo().get_by_id(owner_id) or {"id": owner_id}) if human else [])
        ],
        "execution_profile": {key: value for key, value in policy.items() if key != "egress_warnings"},
        "my_approval_level": [*(level for level in APPROVAL_LEVELS if approval_level.within_limit(level)), "default"],
        "lifecycle": lifecycle_choices(),
    }


@router.get("/current", response_model=CurrentAgentSettingsOut)
def current_agent_settings(
    request: Request,
    agent_id: str = "",
    principal: tuple[str, str, str] = Depends(require_reporting_session),
    authenticated: Any = Depends(get_current_user),
) -> dict:
    """Every setting `POST /api/v1/agent-settings-changes` can change, as the agent the person owns has it now (`settings`), and the values each one accepts (`choices`): the grant keys for `unattended_tools`, the tools and their arguments for `action_policy`, the groups for `sharing`, the bounds for `execution_profile`. The person's own knowledge and groups (`choices.knowledge`, `choices.sharing`) are listed only in their live turn. Settings switched off on this instance are left out. `agent_id` defaults to the agent of the calling session. In a conversation with an agent shared with the person, only `responsibilities` and `capabilities` are returned, so the agent can propose its own list to its owner. `404 agent_not_found`."""
    session_id, owner_id, _email = principal
    session = chat_session_repo().get_session(session_id)
    shared_owner = _shared_run_owner(authenticated, agent_id)
    if shared_owner is not None:
        agent = _target_agent(str(getattr(session, "agent_id", None) or ""), shared_owner)
        org = org_settings(str(agent["id"]))
        return {
            "agent_id": str(agent["id"]),
            "agent_name": agent.get("name"),
            "settings": {key: org[key] for key in ORG_FIELDS},
            "choices": {},
        }
    agent = _target_agent(agent_id or str(getattr(session, "agent_id", None) or ""), owner_id)
    settings = current_settings(agent, owner_id)
    settings.pop("lifecycle", None)
    return {
        "agent_id": str(agent["id"]),
        "agent_name": agent.get("name"),
        "settings": settings,
        "choices": _choices_for(agent, owner_id, request, _human_turn(session_id, _owner(owner_id))),
    }


SECRET_KINDS = ("connection", "git", "agent_token", "trigger_secret")


def _secret_target(agent: dict[str, Any], kind: str, ref: str) -> dict[str, Any]:
    from src.agent_credentials import BINDING_GIT, BINDING_MCP_SOURCE, GIT_CREDENTIAL_HOSTS
    from src.repositories import agent_credentials_repo, agent_triggers_repo

    agent_id = str(agent["id"])
    held = {(row["kind"], row["ref"]) for row in agent_credentials_repo().list_for_agent(agent_id)}
    if kind == "connection":
        source = mcp_sources_repo().get(ref)
        if source is None:
            raise _err(404, "mcp_source_not_found")
        stored = (BINDING_MCP_SOURCE, ref) in held
        return {"label": f"{source.get('name') or ref} token", "binding": BINDING_MCP_SOURCE, "stored": stored}
    if kind == "git":
        host = ref or "github.com"
        if host not in GIT_CREDENTIAL_HOSTS:
            raise _err(422, "unknown_git_host")
        return {
            "label": f"Git token for {host}",
            "binding": BINDING_GIT,
            "ref": host,
            "stored": (BINDING_GIT, host) in held,
        }
    if kind == "trigger_secret":
        trigger = agent_triggers_repo().get_by_name(agent_id, ref)
        if trigger is None:
            raise _err(404, "trigger_not_found")
        return {"label": f"Secret of trigger {ref}", "trigger_id": str(trigger["id"]), "stored": True}
    return {"label": "Agent token", "stored": False}


@router.get("/secret-card", response_model=SecretCardResponse)
def secret_card(
    kind: str,
    ref: str = "",
    agent_id: str = "",
    principal: tuple[str, str, str] = Depends(require_posting_session),
) -> dict:
    """A card for the person's chat that opens a secure form for one of the agent's secrets, so the secret never passes through the chat: `connection` (the agent's own token for the MCP source `ref`), `git` (a Git token for host `ref`, default `github.com`), `agent_token` (a new agent token, shown once) or `trigger_secret` (a new secret for the trigger named `ref`, shown once). The person types or reads the secret in the form in their browser. `agent_id` defaults to the agent of the calling session. `404 agent_not_found`, `404 mcp_source_not_found`, `404 trigger_not_found`, `422 unknown_secret_kind`, `422 unknown_git_host`."""
    session_id, owner_id, _email = principal
    if kind not in SECRET_KINDS:
        raise _err(422, "unknown_secret_kind")
    session = chat_session_repo().get_session(session_id)
    agent = _target_agent(agent_id or str(getattr(session, "agent_id", None) or ""), owner_id)
    target = _secret_target(agent, kind, ref.strip())
    return {
        "secret_card": {
            "kind": kind,
            "agent_id": str(agent["id"]),
            "agent_slug": str(agent["slug"]),
            "agent_name": agent.get("name"),
            "ref": target.pop("ref", ref.strip()),
            **target,
        }
    }


@router.get("", response_model=AgentSettingsChangeListOut, dependencies=[Depends(require_surface_parity)])
def list_settings_changes(
    agent_id: str | None = Query(default=None, min_length=1, max_length=200),
    status: Literal["pending", "applied", "declined", "undone", "expired", "failed", "withdrawn"] | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = Query(default=None, max_length=500),
    user: dict = Depends(require_person_credential_for_agents),
) -> dict:
    """Settings changes made from chat to the caller's own agents, newest first: what changed, and whether it was applied, waits for the owner (`pending`), was declined, undone, `expired` or `failed`. Narrow to one agent with `agent_id` and to one `status`; page with `cursor` from `next_cursor`. With `agent_surface_parity` on, also readable with the CLI login token and the person's Claude connector; never from an agent run. Behind `agent_surface_parity` (`404 agent_surface_parity_disabled`)."""
    from app.cursor import decode_id_cursor, encode_id_cursor, raise_invalid_cursor

    try:
        after = decode_id_cursor(cursor, scope="settings-changes")
    except ValueError:
        raise_invalid_cursor()
    rows = agent_settings_changes_repo().list_for_owner(
        str(user["id"]), agent_id=agent_id, status=status, after_id=after, limit=limit + 1
    )
    page, has_more = rows[:limit], len(rows) > limit
    log_safe(
        user_id=str(user["id"]),
        action="agent.settings_change.read",
        resource=f"agent:{agent_id}" if agent_id else "agent-settings-changes",
        params={"agent_id": agent_id, "status": status, "count": len(page)},
    )
    return {
        "data": [change_view(row) for row in page],
        "has_more": has_more,
        "next_cursor": encode_id_cursor(str(page[-1]["id"]), scope="settings-changes") if has_more else None,
    }


@router.get("/{change_id}", response_model=AgentSettingsChangeOut)
def get_settings_change(change_id: str, user: dict = Depends(require_person_credential_for_agents)) -> dict:
    """One settings change made from chat to an agent the caller owns: what changed (before and after), whether it was applied, is waiting for the owner (`pending`), was declined, undone or `expired`. Anyone but the owner gets `404 change_not_found`. With `agent_surface_parity` on, also readable with the CLI login token and the person's Claude connector."""
    return change_view(_owned_change(change_id, str(user["id"])))


@undo_router.post(
    "/{change_id}/undo",
    response_model=AgentSettingsChangeOut,
    dependencies=[Depends(require_human_credential_to_raise)],
)
def undo_settings_change(
    change_id: str,
    request: Request,
    user: dict = Depends(require_human_credential),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    """Undo an applied settings change from the owner's browser, or with `agent_surface_parity` on from their own full-surface personal token (`agnes agent settings-change undo`): the changed fields return to their values before it. `409 changed_since` when one of them was changed again afterwards, `409 change_not_applied` for a change that is pending, declined or already undone, `409 change_not_undoable` for a copy, a template or a delete. A change of the agent's schedules is undone only from the browser (`403 schedule_needs_browser`)."""
    owned = _owned_change(change_id, str(user["id"]))
    shown = {key for key in owned["patch"].get("values", {}) if not key.startswith("_")}
    if not chat_setup_enabled() and shown != {"responsibilities"}:
        require_enabled()
    _schedules_in_browser(owned, request, user)

    def reach(restore: dict[str, Any], current: dict[str, Any]) -> None:
        _require_session_if_critical(request, user, is_critical(restore, current))

    return _undo(
        change_id,
        str(user["id"]),
        Ctx(owner=_owner(str(user["id"])), conn=conn, request=request, admin=is_admin_session(user)),
        reach,
    )


@router.post("/{change_id}/undo-in-chat", response_model=AgentSettingsChangeOut)
def undo_settings_change_in_chat(
    change_id: str,
    request: Request,
    principal: tuple[str, str, str] = Depends(require_posting_session),
    authenticated: Any = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    """Undo an applied settings change from the owner's live chat, when the person asks for it in this turn: the changed fields return to their values before it. `403 human_turn_required` from a scheduled, triggered or delegated run; `409 changed_since`, `409 change_not_applied`, `409 change_not_undoable`; `409 undo_on_card` when going back would widen what the agent may do (the person undoes it on the change's card)."""
    session_id, owner_id, _email = principal
    owner = _owner(owner_id)
    if not _human_turn(session_id, owner):
        raise _err(403, "human_turn_required")

    def reach(restore: dict[str, Any], current: dict[str, Any]) -> None:
        if is_critical(restore, current):
            raise _err(409, "undo_on_card")
        _validate_reach(owner_id, session_id, authenticated, restore, current)

    done = _undo(
        change_id, owner_id, Ctx(owner=owner, conn=conn, request=request, admin=is_admin_session(authenticated)), reach
    )
    return {**done, "revealed": _not_secret(done["revealed"])}


@router.post(
    "/{change_id}/confirm",
    response_model=AgentSettingsChangeOut,
    dependencies=[Depends(require_human_credential_to_raise)],
)
def confirm_settings_change(
    change_id: str,
    request: Request,
    user: dict = Depends(require_human_credential),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    """Apply a proposed settings change, from the owner's own browser session, or with `agent_surface_parity` on from their own full-surface personal token (`agnes agent settings-change confirm`); never a CLI login token, a Claude connector or an agent run. A change of the agent's schedules is confirmed only from the browser (`403 schedule_needs_browser`). `409 changed_since` when a field it changes was changed after the proposal, `409 change_not_pending` once it was decided or expired, `400 approval_level_above_instance_limit` (with `limit`; the proposal stays pending) when it sets a `my_approval_level` above the instance limit. The agent's place is checked again as it is applied: a parent that would now make a cycle, a backup since deactivated or a unit since removed is refused with the code the proposal would have got (`400 agent_parent_invalid`, `agent_backup_invalid`, `agent_unit_unknown`, `agent_unit_outside_owner_unit` when the owner's own unit changed since, …), nothing is applied and the proposal stays pending. `revealed` carries what the owner sees once: a new trigger's address and secret, the link to a copy."""
    user_id = str(user["id"])
    row = _owned_change(change_id, user_id)
    _schedules_in_browser(row, request, user)
    ctx = Ctx(owner=_owner(user_id), conn=conn, request=request, admin=is_admin_session(user))
    with _agent_lock(str(row["agent_id"])):
        return _confirm_locked(_owned_change(change_id, user_id, reap=False), user_id, ctx)


def _keep_own_version(agent: dict[str, Any], user_id: str, intent: str | None) -> tuple[dict, dict | None] | None:
    from app.api.agent_self_settings import keep_previous_version

    return keep_previous_version(agent, user_id, intent) if intent else None


def _drop_own_version(agent: dict[str, Any], kept: tuple[dict, dict | None] | None) -> None:
    from app.api.agent_self_settings import forget_saved_version

    if kept is not None:
        forget_saved_version(str(agent["id"]), kept)


def _schedules_in_browser(row: dict[str, Any], request: Request, user: dict) -> None:
    if "schedules" not in row["patch"].get("values", {}):
        return
    try:
        require_session_token(request, user)
    except HTTPException as exc:
        raise _err(403, "schedule_needs_browser") from exc


def _confirm_locked(row: dict[str, Any], user_id: str, ctx: Ctx) -> dict:
    change_id = str(row["id"])
    if row["status"] != "pending":
        raise _err(409, "change_not_pending")
    agent = _target_agent(row["agent_id"], user_id)
    current = current_settings(agent, user_id)
    before, proposed, _ = _rebased_lists(row["before"], row["patch"].get("values", {}), current)
    refuse_retired_action(proposed.get("lifecycle"))
    row = {**row, "before": before, "patch": {**row["patch"], "values": proposed}}
    if not _unchanged_since(row, current, before):
        raise _err(409, "changed_since")
    proposed_level = proposed.get("my_approval_level")
    if proposed_level is not None and not approval_level.within_limit(proposed_level):
        raise _err(400, "approval_level_above_instance_limit", limit=approval_level.instance_limit())
    if not row["patch"].get("own_setup"):
        _refuse_schedule_before_connections_work(agent, ctx.owner, proposed, current)
    revalidated = _revalidated_place(agent, proposed, user_id, ctx.admin)
    if any(key not in proposed and not _same(key, current.get(key), revalidated[key]) for key in revalidated):
        raise _err(409, "changed_since")
    critical = bool(row["critical"]) or is_critical(row["patch"].get("values", {}), current)
    _require_session_if_critical(ctx.request, ctx.owner, critical)
    repo = agent_settings_changes_repo()
    claimed = repo.transition(change_id, "pending", "applying", user_id)
    if claimed is None:
        raise _err(409, "change_not_pending")
    values = proposed
    kept = None
    try:
        kept = _keep_own_version(agent, user_id, claimed["patch"].get("own_setup"))
        apply_or_restore(agent, values, before, ctx, change_id)
    except Exception:
        repo.restore_status(change_id, "pending")
        _drop_own_version(agent, kept)
        raise
    settled = {**claimed["patch"], "values": values}
    claimed = repo.transition(change_id, "applying", "applied", user_id, patch=settled, before=before) or claimed
    _audit("agent.settings_change.confirm", user_id, claimed)
    return change_view(claimed, agent, revealed=ctx.reveals)


@router.post(
    "/{change_id}/decline",
    response_model=AgentSettingsChangeOut,
    dependencies=[Depends(require_session_or_person_credential)],
)
def decline_settings_change(change_id: str, user: dict = Depends(require_person_credential_for_agents)) -> dict:
    """Decline a proposed settings change; nothing changes. Only the owner's own browser session, or with `agent_surface_parity` on also their CLI login token or Claude connector; never an agent run. `409 change_not_pending` once it was decided or expired."""
    user_id = str(user["id"])
    _owned_change(change_id, user_id)
    claimed = agent_settings_changes_repo().transition(change_id, "pending", "declined", user_id)
    if claimed is None:
        raise _err(409, "change_not_pending")
    _audit("agent.settings_change.decline", user_id, claimed)
    return change_view(claimed)


def _withdraw_refusal(row: dict[str, Any] | None) -> HTTPException:
    status = row["status"] if row else None
    if status == "applied":
        return _err(409, "change_applied_use_undo")
    if status == "applying":
        return _err(409, "change_in_progress")
    return _err(409, "change_not_pending")


@router.post("/{change_id}/withdraw", response_model=AgentSettingsChangeOut)
def withdraw_settings_change(
    change_id: str,
    principal: tuple[str, str, str] = Depends(require_posting_session),
) -> dict:
    """Withdraw a settings change the agent proposed in this chat and that still waits for the owner, when it was proposed by mistake: the card shows it as withdrawn and nothing changes. It only takes a proposal back and never applies anything. Only from the owner's live human turn (web, Slack or Teams) in the same chat that proposed it, with an agent they own (CLI `agnes agent settings-change withdraw`, MCP `agent_settings_withdraw`). `403 human_turn_required` from a scheduled, triggered or delegated run, a shared agent or outside a chat; `403 change_from_another_chat` for a change proposed in another chat; `404 change_not_found`; `409 change_applied_use_undo` once it was applied (the person takes it back with Undo on its card); `409 change_not_pending` once it was declined, undone, withdrawn or expired."""
    session_id, owner_id, _email = principal
    owner = _owner(owner_id)
    if not _human_turn(session_id, owner):
        raise _err(403, "human_turn_required")
    row = _owned_change(change_id, owner_id, reap=False)
    if str(row.get("session_id") or "") != session_id:
        raise _err(403, "change_from_another_chat")
    if row["status"] != "pending":
        raise _withdraw_refusal(row)
    withdrawn = agent_settings_changes_repo().transition(change_id, "pending", "withdrawn", owner_id)
    if withdrawn is None:
        raise _withdraw_refusal(agent_settings_changes_repo().get(change_id))
    _audit("agent.settings_change.withdraw", owner_id, withdrawn)
    return change_view(withdrawn)
