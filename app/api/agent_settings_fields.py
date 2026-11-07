from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from src.repositories import (
    agent_execution_profiles_repo,
    agent_pauses_repo,
    agent_prompt_bindings_repo,
    agent_voice_settings_repo,
    chat_channel_repo,
)

PROFILE_KEYS = ("sandbox_template", "egress_allow", "max_turns", "tool_timeout_s", "run_budget_usd", "max_run_minutes")
PROFILE_LIMITS = ("max_turns", "tool_timeout_s", "run_budget_usd", "max_run_minutes")
VOICE_KEYS = ("enabled", "voice_name", "language_hint", "twilio_number", "require_pin")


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


def _yes_no(on: str, off: str) -> Callable[[Any], str]:
    return lambda value: on if value else off


@dataclass(frozen=True)
class Setting:
    label: str
    read: Callable[[dict[str, Any]], Any]
    plan: Callable[[Any, Any], Any]
    apply: Callable[[dict[str, Any], Any, dict[str, Any], Any], None]
    widens: Callable[[Any, Any], bool] = lambda new, old: False
    available: Callable[[], bool] = lambda: True
    show: Callable[[Any], Any] = lambda value: value
    parts: dict[str, str] = field(default_factory=dict)


def _artifact_read(agent: dict[str, Any]) -> str | None:
    return agent_prompt_bindings_repo().get(str(agent["id"])).get("artifact_id")


def _artifact_plan(requested: Any, current: Any) -> str | None:
    return str(requested).strip() or None


def _artifact_apply(agent: dict[str, Any], value: str | None, owner: dict[str, Any], conn: Any) -> None:
    from app.api.agent_instructions import (
        InstructionArtifactBody,
        delete_instruction_artifact,
        put_instruction_artifact,
    )

    agent_id = str(agent["id"])
    if value:
        asyncio.run(put_instruction_artifact(agent_id, InstructionArtifactBody(artifact_id=value), owner, conn))
    else:
        asyncio.run(delete_instruction_artifact(agent_id, owner, conn))


def _voice_enabled() -> bool:
    from src.voice.config import voice_config

    return bool(voice_config().enabled)


def _channels_enabled() -> bool:
    from src.chat_channels import config as channel_config

    return bool(channel_config.channels_enabled())


def _channels_apply(agent: dict[str, Any], value: bool, owner: dict[str, Any], conn: Any) -> None:
    from app.api.chat_channels import ChatChannelAllowAgentBody, put_allow_in_channels

    put_allow_in_channels(str(agent["slug"]), ChatChannelAllowAgentBody(allowed=bool(value)), owner)


def _profile_read(agent: dict[str, Any]) -> dict[str, Any]:
    row = agent_execution_profiles_repo().get(str(agent["id"])) or {}
    return {key: row.get(key) for key in PROFILE_KEYS if row.get(key) not in (None, [])}


def _merged(current: dict[str, Any], requested: dict[str, Any]) -> dict[str, Any]:
    out = dict(current or {})
    for key, value in requested.items():
        if value is None or value == []:
            out.pop(key, None)
        else:
            out[key] = value
    return out


def _profile_plan(requested: Any, current: Any) -> dict[str, Any]:
    from app.agent_execution_policy import ProfileValidationError, get_execution_policy, validate_profile

    merged = _merged(current, requested)
    try:
        validated = validate_profile(merged, get_execution_policy())
    except ProfileValidationError as exc:
        raise HTTPException(status_code=422, detail={"code": exc.code, "message": exc.message}) from None
    return {key: value for key, value in validated.items() if value not in (None, [])}


def _profile_apply(agent: dict[str, Any], value: dict[str, Any], owner: dict[str, Any], conn: Any) -> None:
    from app.api.agent_execution_profile import save_execution_profile

    save_execution_profile(str(agent["id"]), dict(value or {}), str(owner["id"]))


def _raised(new: Any, old: Any) -> bool:
    if new == old:
        return False
    return new is None or old is None or new > old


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


def _voice_plan(requested: Any, current: Any) -> dict[str, Any]:
    from app.api.agent_voice import VoiceSettingsBody

    merged = {**(current or {}), **requested}
    return VoiceSettingsBody(**merged).model_dump()


def _voice_apply(agent: dict[str, Any], value: dict[str, Any], owner: dict[str, Any], conn: Any) -> None:
    from app.api.agent_voice import VoiceSettingsBody, put_voice_settings

    asyncio.run(put_voice_settings(str(agent["id"]), VoiceSettingsBody(**value), owner, conn))


def _paused_read(agent: dict[str, Any]) -> bool:
    return agent_pauses_repo().get(str(agent["id"])) is not None


def _paused_apply(agent: dict[str, Any], value: bool, owner: dict[str, Any], conn: Any) -> None:
    from app.agent_autonomy import autonomous_agent_enabled
    from app.api.agent_pause import pause_agent, resume_agent

    if value and not autonomous_agent_enabled():
        raise NotAvailable("paused")
    (pause_agent if value else resume_agent)(str(agent["id"]), owner, conn)


def _bool_plan(requested: Any, current: Any) -> bool:
    return bool(requested)


SETTINGS: dict[str, Setting] = {
    "instructions_artifact": Setting(
        label="Instructions from an artifact",
        read=_artifact_read,
        plan=_artifact_plan,
        apply=_artifact_apply,
        available=_voice_enabled,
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
        show=_yes_no("paused", "running"),
    ),
}
