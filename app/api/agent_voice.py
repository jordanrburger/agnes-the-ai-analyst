from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

import duckdb
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.agents_admin import _load_agent
from app.auth.access import is_user_admin, require_agent_profiles_enabled, require_voice_calls_enabled
from app.auth.dependencies import _get_db, require_session_or_user_pat
from app.auth.super_admin import admin_reaches_item
from src.repositories import agent_voice_extensions_repo, agent_voice_settings_repo, agents_repo, voice_calls_repo
from src.repositories.agent_voice_extensions_pg import ExtensionsExhausted
from src.repositories.agent_voice_settings_pg import TwilioNumberTaken
from src.voice.lifecycle import admission_limits_summary, current_call
from src.voice.switchboard import dial_string, switchboard_number

router = APIRouter(tags=["voice"])

E164_PATTERN = r"^\+[1-9][0-9]{6,14}$"
VOICE_NAME_PATTERN = r"^[A-Za-z][A-Za-z0-9_-]{0,63}$"


class CurrentCallResponse(BaseModel):
    """The caller's own call that is ringing or connected right now."""

    call_id: str
    agent_id: str
    agent_slug: str | None = None
    agent_name: str | None = None
    channel: str
    state: str
    started_at: datetime | None = None
    connected_at: datetime | None = None


class VoiceUsage(BaseModel):
    """This month's calls to the agent, counted without naming any caller."""

    calls_this_month: int
    minutes_this_month: int
    active_calls: int


class VoiceLimits(BaseModel):
    """The instance-wide voice limits applied to this agent."""

    max_concurrent_calls: int
    monthly_minutes: int
    max_call_minutes: int


class VoiceSettingsResponse(BaseModel):
    """Whether the agent takes calls, how it sounds, which phone number and switchboard extension reach it, and its usage."""

    agent_id: str
    enabled: bool
    voice_name: str | None = None
    language_hint: str
    twilio_number: str | None = None
    require_pin: bool = False
    extension: int | None = None
    switchboard_number: str | None = None
    dial_string: str | None = None
    updated_at: datetime | None = None
    usage: VoiceUsage
    limits: VoiceLimits


class VoiceSettingsBody(BaseModel):
    enabled: bool
    voice_name: str | None = Field(default=None, pattern=VOICE_NAME_PATTERN)
    language_hint: Literal["auto", "cs", "en"] = "auto"
    twilio_number: str | None = Field(default=None, pattern=E164_PATTERN)
    require_pin: bool | None = None


def _err(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"error": code, "message": message})


def _settings_response(agent_id: str) -> VoiceSettingsResponse:
    settings = agent_voice_settings_repo().get(agent_id)
    usage = voice_calls_repo().usage_for_agent(agent_id, datetime.now(UTC))
    extension = agent_voice_extensions_repo().get(agent_id)
    switchboard = switchboard_number()
    return VoiceSettingsResponse(
        agent_id=agent_id,
        enabled=bool(settings.get("enabled")),
        voice_name=settings.get("voice_name"),
        language_hint=settings.get("language_hint") or "auto",
        twilio_number=settings.get("twilio_number"),
        require_pin=bool(settings.get("require_pin")),
        extension=extension,
        switchboard_number=switchboard,
        dial_string=dial_string(switchboard, extension),
        updated_at=settings.get("updated_at"),
        usage=VoiceUsage(**usage),
        limits=VoiceLimits(**admission_limits_summary()),
    )


@router.get(
    "/api/v1/voice/calls/current",
    response_model=CurrentCallResponse | None,
    dependencies=[Depends(require_voice_calls_enabled)],
)
def get_current_call(
    user: Annotated[dict, Depends(require_session_or_user_pat())],
) -> CurrentCallResponse | None:
    """The caller's own active call, so a reloaded page can show it again; null when there is none."""
    call = current_call(user)
    if call is None:
        return None
    agent: dict[str, Any] = agents_repo().get_by_id(call["agent_id"]) or {}
    return CurrentCallResponse(
        call_id=str(call["id"]),
        agent_id=str(call["agent_id"]),
        agent_slug=agent.get("slug"),
        agent_name=agent.get("name"),
        channel=str(call["channel"]),
        state=str(call["state"]),
        started_at=call.get("started_at"),
        connected_at=call.get("connected_at"),
    )


@router.get(
    "/api/v1/agents/{agent_id}/voice-settings",
    response_model=VoiceSettingsResponse,
    dependencies=[Depends(require_agent_profiles_enabled), Depends(require_voice_calls_enabled)],
)
async def get_voice_settings(
    agent_id: str,
    user: Annotated[dict, Depends(require_session_or_user_pat())],
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> VoiceSettingsResponse:
    """The agent's call settings and this month's call usage (owner or admin)."""
    _load_agent(agent_id, user, conn, require_owner=False, allow_grantee=False)
    return _settings_response(agent_id)


@router.put(
    "/api/v1/agents/{agent_id}/voice-settings",
    response_model=VoiceSettingsResponse,
    dependencies=[Depends(require_agent_profiles_enabled), Depends(require_voice_calls_enabled)],
    responses={409: {"description": "twilio_number_taken, twilio_number_is_switchboard or agent_extensions_exhausted"}},
)
async def put_voice_settings(
    agent_id: str,
    body: VoiceSettingsBody,
    user: Annotated[dict, Depends(require_session_or_user_pat())],
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> VoiceSettingsResponse:
    """Turn calls to the agent on or off, pick its voice and language, set the phone number that reaches it, and require the caller's phone PIN.

    Turning calls on for the first time gives the agent its permanent switchboard extension.
    """
    admin = bool(is_user_admin(user["id"], conn))
    row = _load_agent(agent_id, user, conn, require_owner=not admin)
    if not admin_reaches_item(row["owner_user_id"], user["id"], conn) and row["owner_user_id"] != user["id"]:
        raise _err(404, "agent_not_found", "Agent not found")
    if body.twilio_number is not None and body.twilio_number == switchboard_number():
        raise _err(409, "twilio_number_is_switchboard", "This phone number is the switchboard number.")
    settings_repo = agent_voice_settings_repo()
    previous = settings_repo.get(agent_id)
    try:
        settings_repo.upsert(
            agent_id,
            enabled=body.enabled,
            voice_name=body.voice_name,
            language_hint=body.language_hint,
            twilio_number=body.twilio_number,
            updated_by=user["id"],
            require_pin=body.require_pin,
        )
    except TwilioNumberTaken as exc:
        raise _err(409, "twilio_number_taken", "Another agent already answers this phone number.") from exc
    if body.enabled:
        try:
            agent_voice_extensions_repo().ensure(agent_id)
        except ExtensionsExhausted as exc:
            settings_repo.upsert(
                agent_id,
                enabled=bool(previous.get("enabled")),
                voice_name=previous.get("voice_name"),
                language_hint=previous.get("language_hint") or "auto",
                twilio_number=previous.get("twilio_number"),
                updated_by=user["id"],
                require_pin=bool(previous.get("require_pin")),
            )
            raise _err(409, "agent_extensions_exhausted", "Every agent extension is in use.") from exc
    return _settings_response(agent_id)
