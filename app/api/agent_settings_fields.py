from __future__ import annotations

import asyncio
import math
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import BackgroundTasks, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from src.group_refs import AmbiguousGroup, describe, match_group
from src.repositories import (
    agent_execution_profiles_repo,
    agent_pauses_repo,
    agent_prompt_bindings_repo,
    agent_tool_approvals_repo,
    agent_triggers_repo,
    agent_voice_settings_repo,
    chat_channel_repo,
    user_preferences_repo,
    wallet_repo,
)

PROFILE_KEYS = ("sandbox_template", "egress_allow", "max_turns", "tool_timeout_s", "run_budget_usd", "max_run_minutes")
PROFILE_LIMITS = ("max_turns", "tool_timeout_s", "run_budget_usd", "max_run_minutes")
TRIGGER_KEYS = ("verifier", "prompt_template", "event_filter", "payload_filter", "rate_limit_per_hour", "enabled")
APPROVAL_LEVELS = ("ask", "except_critical", "everything")
APPROVAL_WORDS = {
    "ask": "asks before every action",
    "except_critical": "acts without asking, except critical actions",
    "everything": "acts without asking",
}
SPENDING_KEYS = ("amount_usd", "period", "task", "per_purchase_cap_usd", "expires_at")
TOKEN_CAP_MAX = 2**63 - 1
OWN_COMPUTER = "own"


class NotAvailable(Exception):
    pass


class ExecutionProfilePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sandbox_template: str | None = None
    egress_allow: list[str] | None = Field(default=None, max_length=50)
    max_turns: int | None = None
    tool_timeout_s: int | None = None
    run_budget_usd: float | None = None
    max_run_minutes: int | None = None


class VoicePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    voice_name: str | None = None
    language_hint: str | None = None
    twilio_number: str | None = None
    require_pin: bool | None = None


class TriggerPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verifier: str | None = None
    prompt_template: str | None = None
    event_filter: list[str] | None = None
    payload_filter: list[dict[str, Any]] | None = None
    rate_limit_per_hour: int | None = None
    enabled: bool | None = None


class SpendingPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount_usd: str | None = None
    period: Literal["none", "monthly"] | None = None
    task: str | None = Field(default=None, max_length=2000)
    per_purchase_cap_usd: str | None = None
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)
    revoke: bool = False


@dataclass
class Ctx:
    owner: dict[str, Any]
    conn: Any
    request: Request | None
    reveals: list[dict[str, Any]] = field(default_factory=list)
    template: dict[str, Any] = field(default_factory=dict)
    admin: bool = False


@dataclass(frozen=True)
class Setting:
    label: str
    read: Callable[[dict[str, Any]], Any]
    plan: Callable[[Any, Any, dict[str, Any]], Any]
    apply: Callable[[dict[str, Any], Any, Ctx], None]
    widens: Callable[[Any, Any], bool] = lambda new, old: False
    available: Callable[[], bool] = lambda: True
    show: Callable[[Any], Any] = lambda value: value
    parts: dict[str, str] = field(default_factory=dict)
    listed: bool = False
    undoable: bool = True
    reread: bool = False


def _refused(code: str, message: str) -> HTTPException:
    return HTTPException(status_code=422, detail={"code": code, "message": message})


def _yes_no(on: str, off: str) -> Callable[[Any], str]:
    return lambda value: on if value else off


def _merged(current: dict[str, Any], requested: dict[str, Any]) -> dict[str, Any]:
    out = dict(current or {})
    for key, value in requested.items():
        if value is None or value == []:
            out.pop(key, None)
        else:
            out[key] = value
    return out


def _switch(name: str) -> Callable[[], bool]:
    def on() -> bool:
        from app.switches import switch_value

        return bool(switch_value(name))

    return on


def _voice_enabled() -> bool:
    from src.voice.config import voice_config

    return bool(voice_config().enabled)


def _channels_enabled() -> bool:
    from src.chat_channels import config as channel_config

    return bool(channel_config.channels_enabled())


def _triggers_enabled() -> bool:
    from app.api.agent_triggers import _inbound_enabled

    return bool(_inbound_enabled())


def _bool_plan(requested: Any, current: Any, agent: dict[str, Any]) -> bool:
    return bool(requested)


def _artifact_read(agent: dict[str, Any]) -> str | None:
    return agent_prompt_bindings_repo().get(str(agent["id"])).get("artifact_id")


def _artifact_plan(requested: Any, current: Any, agent: dict[str, Any]) -> str | None:
    from app.artifacts.access import at_least, effective_level
    from app.auth.elevation import admin_reach
    from src.repositories import artifacts_repo, users_repo

    artifact_id = str(requested).strip()
    if not artifact_id:
        return None
    owner = users_repo().get_by_id(str(agent["owner_user_id"])) or {"id": str(agent["owner_user_id"])}
    viewer = {**owner, "is_admin": admin_reach(owner)}
    artifact = artifacts_repo().get(artifact_id)
    if (
        artifact is None
        or artifact.get("status") == "trashed"
        or not at_least(effective_level(viewer, artifact), "read")
    ):
        raise HTTPException(status_code=404, detail={"code": "artifact_not_found", "message": "No such artifact."})
    return artifact_id


def _artifact_show(value: Any) -> Any:
    from src.repositories import artifacts_repo

    if not value:
        return None
    return str((artifacts_repo().get(str(value)) or {}).get("title") or value)


def _artifact_apply(agent: dict[str, Any], value: str | None, ctx: Ctx) -> None:
    from app.api.agent_instructions import (
        InstructionArtifactBody,
        delete_instruction_artifact,
        put_instruction_artifact,
    )

    agent_id = str(agent["id"])
    if value:
        asyncio.run(put_instruction_artifact(agent_id, InstructionArtifactBody(artifact_id=value), ctx.owner, ctx.conn))
    else:
        asyncio.run(delete_instruction_artifact(agent_id, ctx.owner, ctx.conn))


def _channels_apply(agent: dict[str, Any], value: bool, ctx: Ctx) -> None:
    from app.api.chat_channels import ChatChannelAllowAgentBody, put_allow_in_channels

    put_allow_in_channels(str(agent["slug"]), ChatChannelAllowAgentBody(allowed=bool(value)), ctx.owner)


def _profile_read(agent: dict[str, Any]) -> dict[str, Any]:
    row = agent_execution_profiles_repo().get(str(agent["id"])) or {}
    return {key: row.get(key) for key in PROFILE_KEYS if row.get(key) not in (None, [])}


def _profile_plan(requested: Any, current: Any, agent: dict[str, Any]) -> dict[str, Any]:
    from app.agent_execution_policy import ProfileValidationError, get_execution_policy, validate_profile

    try:
        validated = validate_profile(_merged(current, requested), get_execution_policy())
    except ProfileValidationError as exc:
        raise _refused(exc.code, exc.message) from None
    return {key: value for key, value in validated.items() if value not in (None, [])}


def _profile_apply(agent: dict[str, Any], value: dict[str, Any], ctx: Ctx) -> None:
    from app.api.agent_execution_profile import save_execution_profile

    save_execution_profile(str(agent["id"]), dict(value or {}), str(ctx.owner["id"]))


def _raised(new: Any, old: Any) -> bool:
    effective_new = math.inf if new is None else new
    effective_old = math.inf if old is None else old
    return effective_new > effective_old


def _profile_widens(new: Any, old: Any) -> bool:
    new, old = new or {}, old or {}
    if set(new.get("egress_allow") or []) - set(old.get("egress_allow") or []):
        return True
    if new.get("sandbox_template") != old.get("sandbox_template"):
        return True
    return any(_raised(new.get(key), old.get(key)) for key in PROFILE_LIMITS)


def _voice_read(agent: dict[str, Any]) -> dict[str, Any]:
    row = agent_voice_settings_repo().get(str(agent["id"]))
    return {
        "enabled": bool(row.get("enabled")),
        "voice_name": row.get("voice_name"),
        "language_hint": row.get("language_hint") or "auto",
        "twilio_number": row.get("twilio_number"),
        "require_pin": bool(row.get("require_pin")),
    }


def _voice_plan(requested: Any, current: Any, agent: dict[str, Any]) -> dict[str, Any]:
    from pydantic import ValidationError

    from app.api.agent_voice import VoiceSettingsBody

    kept = {
        key: value for key, value in requested.items() if value is not None or key in ("voice_name", "twilio_number")
    }
    try:
        return VoiceSettingsBody(**{**(current or {}), **kept}).model_dump()
    except ValidationError as exc:
        raise _refused("invalid_voice_settings", str(exc.errors()[0].get("msg"))) from None


def _voice_apply(agent: dict[str, Any], value: dict[str, Any], ctx: Ctx) -> None:
    from app.api.agent_voice import VoiceSettingsBody, put_voice_settings

    asyncio.run(put_voice_settings(str(agent["id"]), VoiceSettingsBody(**value), ctx.owner, ctx.conn))


def _voice_widens(new: Any, old: Any) -> bool:
    new, old = new or {}, old or {}
    if new.get("enabled") and not old.get("enabled"):
        return True
    if old.get("require_pin") and not new.get("require_pin"):
        return True
    return new.get("twilio_number") != old.get("twilio_number")


def _paused_read(agent: dict[str, Any]) -> bool:
    return agent_pauses_repo().get(str(agent["id"])) is not None


def _paused_apply(agent: dict[str, Any], value: bool, ctx: Ctx) -> None:
    from app.agent_autonomy import autonomous_agent_enabled
    from app.api.agent_pause import pause_agent, resume_agent

    if value and not autonomous_agent_enabled():
        raise NotAvailable("paused")
    (pause_agent if value else resume_agent)(str(agent["id"]), ctx.owner, ctx.conn)


def _tools_read(agent: dict[str, Any]) -> list[str]:
    return sorted(agent_tool_approvals_repo().list_keys(str(agent["id"])))


def _tools_plan(requested: Any, current: Any, agent: dict[str, Any]) -> list[str]:
    from app.api.agent_tool_approvals import _reachable_passthrough_tools, _validate_new_key

    wanted = sorted({str(key).strip() for key in requested or [] if str(key).strip()})
    added = [key for key in wanted if key not in (current or [])]
    reachable = {t["tool_id"] for t in _reachable_passthrough_tools(agent)} if added else None
    for key in added:
        reason = _validate_new_key(key, agent, reachable, True)
        if reason is not None:
            raise _refused("invalid_grant_key", f"{key!r}: {reason}")
    return wanted


def _tools_apply(agent: dict[str, Any], value: list[str], ctx: Ctx) -> None:
    from src.audit_helpers import log_safe

    agent_id = str(agent["id"])
    repo = agent_tool_approvals_repo()
    before = set(repo.list_keys(agent_id))
    stored = repo.replace(agent_id, list(value or []), actor_id=ctx.owner["id"])
    log_safe(
        user_id=ctx.owner["id"],
        action="agent.tool_approvals.update",
        resource=f"agent:{agent_id}",
        params={
            "agent_id": agent_id,
            "added": sorted(set(stored) - before),
            "removed": sorted(before - set(stored)),
            "count": len(stored),
        },
    )


def _share_read(agent: dict[str, Any]) -> list[str]:
    from app.services.library_sharing import current_share_group_ids

    return sorted(current_share_group_ids("agent", str(agent["id"])))


def _share_targets(owner_id: str) -> list[dict[str, str]]:
    from app.auth.elevation import admin_reach
    from app.services.library_sharing import share_targets

    return [
        {"id": t.id, "name": t.name, "key": t.key or t.name}
        for t in share_targets(owner_id, is_admin=admin_reach(owner_id))
    ]


def _share_plan(requested: Any, current: Any, agent: dict[str, Any]) -> list[str]:
    refs = _share_targets(str(agent["owner_user_id"]))
    out: set[str] = set()
    for item in requested or []:
        text = str(item).strip()
        try:
            target = text if text in (current or []) else match_group(text, refs)
        except AmbiguousGroup as exc:
            raise _refused(
                "group_not_shareable",
                f"{text!r} names more than one group you can share with; use an id instead: {describe(exc.matches)}",
            ) from None
        if target is None:
            raise _refused("group_not_shareable", f"{text!r} is not a group you can share with")
        out.add(target)
    return sorted(out)


def _share_apply(agent: dict[str, Any], value: list[str], ctx: Ctx) -> None:
    from app.api.sharing import SetSharesRequest, put_share_state

    background = BackgroundTasks()
    state = asyncio.run(
        put_share_state(
            "agent",
            str(agent["id"]),
            SetSharesRequest(group_ids=list(value or [])),
            Response(),
            background,
            ctx.request,
            ctx.owner,
        )
    )
    asyncio.run(background())
    pending = state.get("pending_group_ids") if isinstance(state, dict) else getattr(state, "pending_group_ids", None)
    for group_id in pending or []:
        names = {t["id"]: t["name"] for t in _share_targets(str(ctx.owner["id"]))}
        name = names.get(group_id, group_id)
        ctx.reveals.append({"label": f"Sharing with {name} waits for an admin's approval."})


def _share_show(value: Any) -> str:
    return ", ".join(value or []) or "only you"


def _trigger_view(row: dict[str, Any]) -> dict[str, Any]:
    return {key: row.get(key) for key in TRIGGER_KEYS}


def _triggers_read(agent: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {row["name"]: _trigger_view(row) for row in agent_triggers_repo().list_for_agent(str(agent["id"]))}


def _triggers_plan(requested: Any, current: Any, agent: dict[str, Any]) -> dict[str, dict[str, Any]]:
    from app.api.agent_triggers import (
        _validate_filter,
        _validate_name,
        _validate_payload_filter,
        _validate_rate_limit,
        _validate_template,
        _validate_verifier,
    )

    out = {name: dict(spec) for name, spec in (current or {}).items()}
    for name, spec in (requested or {}).items():
        if spec is None:
            out.pop(name, None)
            continue
        base = out.get(name, {"verifier": "agnes", "enabled": True})
        merged = {**base, **{key: value for key, value in spec.items() if value is not None}}
        if name in (current or {}) and merged["verifier"] != current[name].get("verifier"):
            raise _refused("trigger_verifier_fixed", f"trigger {name!r} keeps its verifier; remove and re-add it")
        if not merged.get("prompt_template"):
            raise _refused("invalid_prompt_template", f"trigger {name!r} needs a prompt_template")
        out[_validate_name(name)] = {
            "verifier": _validate_verifier(merged["verifier"]),
            "prompt_template": _validate_template(merged["prompt_template"]),
            "event_filter": _validate_filter(merged.get("event_filter")),
            "payload_filter": _validate_payload_filter(merged.get("payload_filter")),
            "rate_limit_per_hour": _validate_rate_limit(merged.get("rate_limit_per_hour")),
            "enabled": bool(merged.get("enabled", True)),
        }
    return out


def _triggers_apply(agent: dict[str, Any], value: dict[str, dict[str, Any]], ctx: Ctx) -> None:
    from app.api.agent_triggers import (
        CreateTriggerRequest,
        UpdateTriggerRequest,
        create_trigger,
        delete_trigger,
        update_trigger,
    )

    if ctx.request is None:
        raise NotAvailable("triggers")
    slug = str(agent["slug"])
    held = {row["name"]: row for row in agent_triggers_repo().list_for_agent(str(agent["id"]))}
    for name, spec in (value or {}).items():
        row = held.get(name)
        if row is None:
            made = asyncio.run(create_trigger(slug, CreateTriggerRequest(name=name, **spec), ctx.request, ctx.owner))
            ctx.reveals.append({"label": f"Trigger {name}", "url": made["fire_url"], "secret": made["secret"]})
        elif _trigger_view(row) != spec:
            if row.get("verifier") != spec["verifier"]:
                raise _refused("trigger_verifier_fixed", f"trigger {name!r} keeps its verifier; remove and re-add it")
            fields = {key: spec[key] for key in TRIGGER_KEYS if key != "verifier"}
            asyncio.run(update_trigger(slug, row["id"], UpdateTriggerRequest(**fields), ctx.request, ctx.owner))
    for name, row in held.items():
        if name not in (value or {}):
            asyncio.run(delete_trigger(slug, ctx.request, row["id"], ctx.owner))


def _approval_read(agent: dict[str, Any]) -> str | None:
    return user_preferences_repo().get_agent_approval_level(str(agent["owner_user_id"]), str(agent["id"]))


def _approval_plan(requested: Any, current: Any, agent: dict[str, Any]) -> str | None:
    text = str(requested or "").strip()
    if text in ("", "default"):
        return None
    if text not in APPROVAL_LEVELS:
        raise _refused("invalid_approval_level", f"the level is one of {', '.join(APPROVAL_LEVELS)} or default")
    from app.chat import approval_level

    if not approval_level.within_limit(text):
        raise _refused(
            "approval_level_above_instance_limit",
            f"your admin allows at most {approval_level.instance_limit()} on this instance",
        )
    return text


def _approval_apply(agent: dict[str, Any], value: str | None, ctx: Ctx) -> None:
    from src.audit_helpers import log_safe

    level = user_preferences_repo().set_agent_approval_level(str(ctx.owner["id"]), str(agent["id"]), value)
    log_safe(
        user_id=ctx.owner["id"],
        action="user.approval_level.agent_update",
        resource=f"agent:{agent['id']}",
        params={"agent_id": agent["id"], "level": level},
    )


def _approval_widens(new: Any, old: Any) -> bool:
    if new is None:
        return old is not None
    if old is None:
        return new != APPROVAL_LEVELS[0]
    return APPROVAL_LEVELS.index(new) > APPROVAL_LEVELS.index(old)


def _standing_mandate(agent: dict[str, Any]) -> dict[str, Any] | None:
    rows = wallet_repo().list_mandates(
        funding_user_id=str(agent["owner_user_id"]), agent_id=str(agent["id"]), status="active"
    )
    return next((row for row in rows if not row.get("session_id")), None)


def _spending_read(agent: dict[str, Any]) -> dict[str, Any] | None:
    from src.wallet.mandates import mandate_view

    row = _standing_mandate(agent)
    if row is None:
        return None
    view = mandate_view(row)
    return {
        "amount_usd": view["amount_usd"],
        "period": view["period"],
        "task": view["task"],
        "per_purchase_cap_usd": view["per_purchase_cap_usd"],
        "expires_at": view["expires_at"].isoformat(),
    }


def _spending_plan(requested: Any, current: Any, agent: dict[str, Any]) -> dict[str, Any] | None:
    if requested.get("revoke"):
        return None
    merged = {
        **(current or {"period": "none", "per_purchase_cap_usd": None}),
        **{key: value for key, value in requested.items() if key in SPENDING_KEYS and value is not None},
    }
    days = requested.get("expires_in_days") or (None if merged.get("expires_at") else 30)
    if days:
        merged["expires_at"] = (datetime.now(UTC) + timedelta(days=days)).isoformat()
    if not merged.get("amount_usd") or not merged.get("task"):
        raise _refused("spending_needs_amount_and_task", "a budget needs amount_usd and the task it pays for")
    return {key: merged.get(key) for key in SPENDING_KEYS}


def _expiry(value: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(str(value["expires_at"]))


def _spending_apply(agent: dict[str, Any], value: dict[str, Any] | None, ctx: Ctx) -> None:
    from app.api.wallet_mandates import (
        MandateCreateBody,
        MandateUpdateBody,
        create_mandate,
        revoke_mandate,
        update_mandate,
    )

    held = _standing_mandate(agent)
    if value is None:
        if held is not None:
            revoke_mandate(str(held["id"]), None, ctx.owner)
        return
    terms = {
        "amount_usd": value["amount_usd"],
        "task": value["task"],
        "per_purchase_cap_usd": value.get("per_purchase_cap_usd"),
        "expires_at": _expiry(value),
    }
    if held is not None and held.get("period") == value["period"]:
        update_mandate(str(held["id"]), MandateUpdateBody(expected_revision=int(held["revision"]), **terms), ctx.owner)
        return
    if held is not None:
        revoke_mandate(str(held["id"]), None, ctx.owner)
    create_mandate(MandateCreateBody(agent_id=str(agent["id"]), period=value["period"], **terms), ctx.owner)


def _spending_show(value: Any) -> str:
    if not value:
        return "no budget"
    period = "a month" if value.get("period") == "monthly" else "once"
    cap = f", at most ${value['per_purchase_cap_usd']} a purchase" if value.get("per_purchase_cap_usd") else ""
    return f"${value['amount_usd']} {period}{cap}, until {str(value['expires_at'])[:10]}: {value['task']}"


def _token_cap_plan(requested: Any, current: Any, agent: dict[str, Any]) -> int | None:
    try:
        cap = int(requested)
    except (TypeError, ValueError):
        raise _refused("invalid_token_cap", "the monthly token cap is a whole number of tokens, 0 for no cap") from None
    if cap < 0 or cap > TOKEN_CAP_MAX:
        raise _refused("invalid_token_cap", "the monthly token cap is a whole number of tokens, 0 for no cap")
    return cap or None


def _token_cap_apply(agent: dict[str, Any], value: int | None, ctx: Ctx) -> None:
    from app.api.agents_admin import UpdateAgentRequest, update_agent

    asyncio.run(update_agent(str(agent["id"]), UpdateAgentRequest(token_budget_monthly=value), ctx.owner, ctx.conn))


def _token_cap_raised(new: Any, old: Any) -> bool:
    if old is None:
        return False
    return new is None or new > old


def _token_cap_show(value: Any) -> str:
    if value is None:
        return "no cap"
    if int(value) == 0:
        return "0 tokens a month, so every run is blocked"
    return f"{int(value):,} tokens a month"


def _no_read(agent: dict[str, Any]) -> None:
    return None


def _action_plan(requested: Any, current: Any, agent: dict[str, Any]) -> str:
    from app.instance_config import get_agent_builder_retired

    if requested == "save_as_template" and get_agent_builder_retired():
        raise _refused("templates_retired", "Agent templates are no longer available.")
    return str(requested)


def _action_apply(agent: dict[str, Any], value: str | None, ctx: Ctx) -> None:
    from app.api.agents_admin import SaveAgentTemplateRequest, delete_agent, duplicate_agent, save_agent_as_template

    agent_id = str(agent["id"])
    if value == "duplicate":
        copy = asyncio.run(duplicate_agent(agent_id, ctx.owner, ctx.conn))
        ctx.reveals.append({"label": f"Copy: {copy.name}", "url": _copy_url(str(copy.id))})
    elif value == "save_as_template":
        if ctx.request is None:
            raise NotAvailable("lifecycle")
        background = BackgroundTasks()
        asyncio.run(
            save_agent_as_template(
                agent_id, SaveAgentTemplateRequest(**ctx.template), background, ctx.request, ctx.owner, ctx.conn
            )
        )
        asyncio.run(background())
        ctx.reveals.append({"label": f"Template: {agent.get('name')}", "url": "/agents?view=templates"})
    elif value == "delete":
        asyncio.run(delete_agent(agent_id, ctx.owner, ctx.conn))


def _computers_enabled() -> bool:
    from src.computers.config import enabled

    return bool(enabled())


@contextmanager
def computer_errors() -> Iterator[None]:
    from src.computers.errors import ComputerError

    try:
        yield
    except ComputerError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc


def checked_computer(requested: str | None, owner_id: str) -> str | None:
    from app.api.agents_builder_shared import scope_item_refused
    from src.repositories import computers_repo

    if requested is None or not _computers_enabled():
        return None
    requested = requested.strip()
    if requested in ("", OWN_COMPUTER):
        return requested
    computer = computers_repo().get(requested)
    if computer is None or str(computer["owner_user_id"]) != str(owner_id):
        raise scope_item_refused("computer", requested)
    return requested


def apply_computer(agent: dict[str, Any], value: str | None, owner_id: str) -> str | None:
    from src.computers import service

    with computer_errors():
        if value == OWN_COMPUTER and not agent.get("is_default"):
            return str(service.own_computer(agent, owner_id)["id"])
        if value and value != OWN_COMPUTER:
            service.assign(str(agent["id"]), value, owner_id)
            return value
        service.unassign(str(agent["id"]), owner_id)
        return None


def _computer_read(agent: dict[str, Any]) -> str | None:
    from src.repositories import RequiresPostgresBackend, computers_repo

    try:
        link = computers_repo().assignment(str(agent["id"]))
    except RequiresPostgresBackend:
        return None
    return str(link["computer_id"]) if link is not None else None


def _computer_plan(requested: Any, current: Any, agent: dict[str, Any]) -> str | None:
    owner_id = str(agent["owner_user_id"])
    if requested is None:
        return current
    computer = checked_computer(str(requested), owner_id)
    if computer == OWN_COMPUTER:
        if agent.get("is_default"):
            return None
        from src.computers import service

        held, source = service.agent_computer(agent, owner_id)
        if held is not None and source == "own" and not held["is_default"]:
            return str(held["id"])
    return computer or None


def _computer_apply(agent: dict[str, Any], value: str | None, ctx: Ctx) -> None:
    from src.repositories import agents_repo

    apply_computer(agents_repo().get_by_id(str(agent["id"])) or agent, value, str(ctx.owner["id"]))


def _computer_show(value: Any) -> str:
    from src.repositories import RequiresPostgresBackend, computers_repo

    if not value:
        return "None"
    if value == OWN_COMPUTER:
        return "its own computer"
    try:
        computer = computers_repo().get(str(value))
    except RequiresPostgresBackend:
        computer = None
    return str((computer or {}).get("name") or value)


ACTIONS = {"duplicate": "Make a copy", "save_as_template": "Save as a template", "delete": "Delete the agent"}

SETTINGS: dict[str, Setting] = {
    "instructions_artifact": Setting(
        label="Instructions from an artifact",
        read=_artifact_read,
        plan=_artifact_plan,
        apply=_artifact_apply,
        show=_artifact_show,
    ),
    "channels_allowed": Setting(
        label="Team channels",
        read=lambda agent: bool(chat_channel_repo().agent_allows_channels(str(agent["id"]))),
        plan=_bool_plan,
        apply=_channels_apply,
        widens=lambda new, old: bool(new) and not old,
        available=_channels_enabled,
        show=_yes_no("may join team channels", "stays out of team channels"),
    ),
    "execution_profile": Setting(
        label="Run limits",
        read=_profile_read,
        plan=_profile_plan,
        apply=_profile_apply,
        widens=_profile_widens,
        parts={
            "sandbox_template": "Sandbox",
            "egress_allow": "Internet access",
            "max_turns": "Max turns",
            "tool_timeout_s": "Tool timeout (s)",
            "run_budget_usd": "Run budget (USD)",
            "max_run_minutes": "Run time (minutes)",
        },
    ),
    "voice": Setting(
        label="Voice calls",
        read=_voice_read,
        plan=_voice_plan,
        apply=_voice_apply,
        widens=_voice_widens,
        available=_voice_enabled,
        parts={
            "enabled": "Voice calls",
            "voice_name": "Voice",
            "language_hint": "Call language",
            "twilio_number": "Phone number",
            "require_pin": "Caller PIN",
        },
    ),
    "paused": Setting(
        label="Paused",
        read=_paused_read,
        plan=_bool_plan,
        apply=_paused_apply,
        widens=lambda new, old: bool(old) and not new,
        show=_yes_no("paused", "running"),
    ),
    "unattended_tools": Setting(
        label="Tools allowed in unattended runs",
        read=_tools_read,
        plan=_tools_plan,
        apply=_tools_apply,
        widens=lambda new, old: set(new or []) != set(old or []),
        listed=True,
    ),
    "sharing": Setting(
        label="Shared with",
        read=_share_read,
        plan=_share_plan,
        apply=_share_apply,
        widens=lambda new, old: bool(set(new or []) - set(old or [])),
        listed=True,
    ),
    "spending": Setting(
        label="Spending budget",
        read=_spending_read,
        plan=_spending_plan,
        apply=_spending_apply,
        widens=lambda new, old: new != old,
        available=_switch("wallet"),
        show=_spending_show,
        undoable=False,
    ),
    "triggers": Setting(
        label="Triggers",
        read=_triggers_read,
        plan=_triggers_plan,
        apply=_triggers_apply,
        widens=lambda new, old: (new or {}) != (old or {}),
        available=_triggers_enabled,
    ),
    "token_budget_monthly": Setting(
        label="Monthly token cap",
        read=lambda agent: agent.get("token_budget_monthly"),
        plan=_token_cap_plan,
        apply=_token_cap_apply,
        widens=_token_cap_raised,
        show=_token_cap_show,
    ),
    "my_approval_level": Setting(
        label="Your approvals for this agent",
        read=_approval_read,
        plan=_approval_plan,
        apply=_approval_apply,
        widens=_approval_widens,
        available=_switch("approval_levels"),
        show=lambda value: APPROVAL_WORDS.get(value, "your default"),
    ),
    "computer": Setting(
        label="Computer",
        read=_computer_read,
        plan=_computer_plan,
        apply=_computer_apply,
        available=_computers_enabled,
        show=_computer_show,
        reread=True,
    ),
    "lifecycle": Setting(
        label="Action",
        read=_no_read,
        plan=_action_plan,
        apply=_action_apply,
        widens=lambda new, old: new == "delete",
        show=lambda value: ACTIONS.get(value, "—") if value else "—",
        undoable=False,
    ),
}


def _copy_url(agent_id: str) -> str:
    from app.instance_config import get_agent_builder_retired

    return f"/agents?open={agent_id}" if get_agent_builder_retired() else f"/agents/build?open={agent_id}"
