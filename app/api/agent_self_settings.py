from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import exc as sa_exc

from app.api.agent_schedules import (
    MAX_SCHEDULES_PER_AGENT,
    _own_serialize,
    _own_zone,
    _validate_name,
    _validate_prompt,
    _validate_schedule,
    cadence_moved,
    require_live_chat,
    shown_local,
    view_zone,
)
from app.api.agent_settings_change_out import AgentSettingsChangeOut
from app.api.agent_topics import require_posting_session, require_reporting_session
from app.auth.access import require_agent_profiles_enabled
from src.audit_helpers import log_safe
from src.repositories import agent_schedules_repo, agent_settings_versions_repo, agents_repo, chat_session_repo
from src.repositories.agent_schedules_pg import ScheduleConflict

logger = logging.getLogger(__name__)

DISABLED_CODE = "agent_self_setup_disabled"
TONE_MAX = 200
PRIORITIES_MAX = 4000
INSTRUCTIONS_MAX = 20000
SUMMARY_MAX = 600


def enabled() -> bool:
    from src.chief_of_staff.provisioning import enabled as chief_of_staff_enabled

    return chief_of_staff_enabled()


def require_agent_self_setup_enabled() -> None:
    from app.switches import switch_value
    from src.repositories import RequiresPostgresBackend, use_pg

    if not switch_value("chief_of_staff"):
        raise HTTPException(status_code=404, detail={"code": DISABLED_CODE})
    if not use_pg():
        raise RequiresPostgresBackend("an agent's own settings")


router = APIRouter(
    prefix="/api/v1/own-settings",
    tags=["agent-self-setup"],
    dependencies=[Depends(require_agent_profiles_enabled), Depends(require_agent_self_setup_enabled)],
)


def _err(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


class OwnScheduleItem(BaseModel):
    name: str
    schedule_local: str
    prompt: str
    enabled: bool = True


class OwnSettingsPatch(BaseModel):
    instructions: str | None = None
    tone: str | None = None
    priorities: str | None = None
    schedules: list[OwnScheduleItem] | None = None
    timezone: str | None = None


def _own_agent(principal: tuple[str, str, str]) -> tuple[dict[str, Any], str]:
    session_id, caller_user_id, _email = principal
    session = chat_session_repo().get_session(session_id)
    agent = agents_repo().get_by_id(session.agent_id) if session is not None and session.agent_id else None
    if agent is None or agent.get("deleted_at") is not None:
        raise _err(409, "own_settings_require_agent_session", "Only an agent's own session can read its settings")
    if str(agent["owner_user_id"]) != str(caller_user_id):
        raise _err(403, "own_settings_owner_only", "Only the agent's owner may run it to change its settings")
    return _with_priorities(agent), caller_user_id


def _with_priorities(agent: dict[str, Any]) -> dict[str, Any]:
    return {**agent, "priorities": agent_settings_versions_repo().get_priorities(str(agent["id"]))}


def _schedule_rows(agent_id: str) -> list[dict[str, Any]]:
    return agent_schedules_repo().list_for_agent(agent_id)


def _snapshot(agent: dict[str, Any]) -> dict[str, Any]:
    return {
        "instructions": agent.get("system_prompt") or "",
        "tone": agent.get("tone") or "",
        "priorities": agent.get("priorities") or "",
        "schedules": [
            {
                "name": r["name"],
                "schedule": r["schedule"],
                "timezone": r.get("timezone"),
                "prompt": r["prompt"],
                "enabled": bool(r["enabled"]),
            }
            for r in _schedule_rows(agent["id"])
        ],
    }


def _connections(agent: dict[str, Any]) -> list[dict[str, Any]]:
    try:
        from app.api.mcp_policy import agent_sign_in_modes
        from app.services import agent_share_preview as preview_svc

        built = preview_svc.build_share_preview(agent, "", "", True, show_all=True, attached_connections=True)
        modes = agent_sign_in_modes(str(agent["id"])) or {}
    except Exception:
        logger.warning("own settings: connections unreadable for agent %s", agent.get("id"), exc_info=True)
        return []
    out = []
    for item in built.get("items") or []:
        if item.get("type") != "connection":
            continue
        mode = modes.get(str(item["id"])) or ("owner" if item.get("acts_as_owner") else "caller")
        out.append({"id": str(item["id"]), "name": item.get("name") or str(item["id"]), "mode": mode})
    return out


def _standing_instructions(agent_id: str, owner_id: str) -> list[dict[str, Any]]:
    try:
        from src.standing_instructions import service as standing_service
        from src.standing_instructions import settings as standing_settings

        if not standing_settings.enabled():
            return []
        return [
            {"id": item["id"], "text": item["text"], "shared": item["shared"]}
            for item in standing_service.list_for(agent_id, owner_id)
        ]
    except Exception:
        logger.warning("own settings: standing instructions unreadable for agent %s", agent_id, exc_info=True)
        return []


def _person_connections(owner_id: str) -> dict[str, Any]:
    from src.chief_of_staff.setup import person_connections

    try:
        return person_connections(owner_id)
    except Exception:
        logger.warning("own settings: person connections unreadable for %s", owner_id, exc_info=True)
        return {"connections_page": None, "accounts": []}


def settings_view(agent: dict[str, Any], owner_id: str) -> dict[str, Any]:
    zone_name, zone = _own_zone(owner_id, None)
    now = datetime.now(UTC)
    previous = agent_settings_versions_repo().get_latest(agent["id"])
    return {
        "agent_id": agent["id"],
        "name": agent.get("name"),
        "instructions": agent.get("system_prompt") or "",
        "tone": agent.get("tone") or "",
        "priorities": agent.get("priorities") or "",
        "timezone": zone_name,
        "schedules": [_own_serialize(r, zone_name, zone, now) for r in _schedule_rows(agent["id"])],
        "connections": _connections(agent),
        "person_connections": _person_connections(owner_id),
        "standing_instructions": _standing_instructions(agent["id"], owner_id),
        "previous_version": None
        if previous is None
        else {"saved_at": str(previous["created_at"]), "reason": previous["reason"]},
    }


def _replace_schedules(agent: dict[str, Any], items: list[dict[str, Any]], now: datetime) -> None:
    from app.services.agent_attention_notify import resolve_schedule_attention

    repo = agent_schedules_repo()
    wanted = {item["name"]: item for item in items}
    for row in repo.list_for_agent(agent["id"]):
        if row["name"] in wanted:
            continue
        repo.delete(row["id"])
        resolve_schedule_attention(row["id"], "Schedule deleted")
    for name, item in wanted.items():
        existing = repo.get_by_name(agent["id"], name)
        if existing is None:
            outcome = repo.create_within_cap(
                MAX_SCHEDULES_PER_AGENT,
                id=str(uuid.uuid4()),
                agent_id=agent["id"],
                name=name,
                schedule=item["schedule"],
                prompt=item["prompt"],
                enabled=bool(item["enabled"]),
                timezone=item.get("timezone"),
            )
            if outcome != "created":
                raise ScheduleConflict(outcome)
        else:
            zone = {"timezone": item["timezone"]} if "timezone" in item else {}
            repo.update(
                existing["id"],
                reanchor_at=now if _moved(item, existing) else None,
                schedule=item["schedule"],
                prompt=item["prompt"],
                enabled=bool(item["enabled"]),
                **zone,
            )


def _moved(item: dict[str, Any], held: dict[str, Any]) -> bool:
    return cadence_moved(item["schedule"], item.get("timezone", held.get("timezone")), held)


CLEARABLE_FIELDS = ("instructions", "tone", "priorities")


def _cleared(payload: OwnSettingsPatch, name: str) -> bool:
    return name in payload.model_fields_set and getattr(payload, name) is None


def _text_field(value: str | None, *, name: str, limit: int, required: bool) -> str | None:
    if value is None:
        return None
    text = value.strip()
    if required and not text:
        raise _err(400, f"invalid_{name}", f"{name} must not be empty")
    if len(text) > limit:
        raise _err(400, f"invalid_{name}", f"{name} must be at most {limit} characters")
    return text


def _kept_cadence(
    local: str, held: dict[str, Any] | None, views: tuple[Any, ...], now: datetime
) -> dict[str, Any] | None:
    if held is None:
        return None
    asked = " ".join(local.split()).lower()
    seen = {" ".join(str(held["schedule"]).split()).lower()} | {shown_local(held, z, now).lower() for z in views}
    return {"schedule": held["schedule"], "timezone": held.get("timezone")} if asked in seen else None


def _matching_zones(held: dict[str, Any] | None, zones: tuple[Any, Any], own_zone: str | None) -> tuple[Any, ...]:
    zone, shown = zones
    view = shown if held is None else view_zone(held, "", shown)[1]
    return (view,) if own_zone is None else (view, zone)


def _cadence_of(
    item: OwnScheduleItem, held: dict[str, Any] | None, zones: tuple[Any, Any], now: datetime, own_zone: str | None
) -> dict:
    from src.agent_tasks.when import normalized_schedule, schedule_to_utc

    kept = _kept_cadence(item.schedule_local, held, _matching_zones(held, zones, own_zone), now)
    if kept is not None:
        return kept
    if own_zone is not None:
        return {"schedule": _validate_schedule(normalized_schedule(item.schedule_local, now)), "timezone": own_zone}
    return {"schedule": _validate_schedule(schedule_to_utc(item.schedule_local, zones[0], now)), "timezone": None}


def _validated_schedules(
    payload: OwnSettingsPatch, owner_id: str, now: datetime, held: list[dict[str, Any]]
) -> list[dict[str, Any]] | None:
    from src.agent_tasks.when import ScheduleNotConvertible

    if payload.schedules is None:
        return None
    if len(payload.schedules) > MAX_SCHEDULES_PER_AGENT:
        raise _err(400, "schedule_limit", f"an agent keeps at most {MAX_SCHEDULES_PER_AGENT} schedules")
    from app.chat.browser_zone import keeps_own_zone

    zone_name, zone = _own_zone(owner_id, payload.timezone)
    shown_name, shown = _own_zone(owner_id, None)
    kept_zone = zone_name if keeps_own_zone(zone_name, shown_name) else None
    stored = {row["name"]: row for row in held}
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in payload.schedules:
        name = _validate_name(item.name)
        if name in seen:
            raise _err(400, "invalid_name", f"schedule name '{name}' is given twice")
        seen.add(name)
        try:
            cadence = _cadence_of(item, stored.get(name), (zone, shown), now, kept_zone)
        except ScheduleNotConvertible as exc:
            raise _err(400, "invalid_schedule", f"schedule '{name}': {exc}") from exc
        items.append(
            {
                "name": name,
                **cadence,
                "prompt": _validate_prompt(item.prompt),
                "enabled": item.enabled,
            }
        )
    return items


def _apply(
    agent: dict[str, Any], fields: dict[str, Any], schedules: list[dict[str, Any]] | None, now: datetime
) -> None:
    fields = dict(fields)
    if "priorities" in fields:
        agent_settings_versions_repo().set_priorities(str(agent["id"]), fields.pop("priorities") or "")
    if fields:
        agents_repo().update(agent["id"], **fields)
    if schedules is not None:
        _replace_schedules(agent, schedules, now)


def _snapshot_fields(snapshot: dict[str, Any]) -> dict[str, Any]:
    return {
        "system_prompt": snapshot.get("instructions") or "",
        "tone": snapshot.get("tone") or "",
        "priorities": snapshot.get("priorities") or "",
    }


def _apply_keeping_undo(
    agent: dict[str, Any],
    owner_id: str,
    fields: dict[str, Any],
    schedules: list[dict[str, Any]] | None,
    now: datetime,
    *,
    reason: str,
) -> None:
    before = _snapshot(agent)
    version = _save_version(agent, before, owner_id, reason)
    try:
        _apply(agent, fields, schedules, now)
    except Exception as exc:
        try:
            _restore_if_unchanged(str(agent["id"]), before, fields, schedules)
        except Exception:
            logger.exception("own settings: could not restore agent %s after a failed change", agent["id"])
        forget_saved_version(str(agent["id"]), version)
        if isinstance(exc, ScheduleConflict | sa_exc.IntegrityError):
            raise _err(
                409,
                "own_settings_conflict",
                "Another change to this agent's routines ran at the same moment; read the setup again and retry",
            ) from exc
        raise


def _save_version(
    agent: dict[str, Any], snapshot: dict[str, Any], owner_id: str, reason: str
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    repo = agent_settings_versions_repo()
    kept = repo.get_latest(agent["id"])
    return repo.save(agent["id"], snapshot, by_user_id=owner_id, reason=reason), kept


def keep_previous_version(
    agent: dict[str, Any], owner_id: str, reason: str
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    return _save_version(agent, _snapshot(_with_priorities(agent)), owner_id, reason)


def forget_saved_version(agent_id: str, version: tuple[dict[str, Any], dict[str, Any] | None]) -> None:
    saved, kept = version
    try:
        agent_settings_versions_repo().restore_version_if_unchanged(agent_id, str(saved["id"]), kept)
    except Exception:
        logger.exception("own settings: could not restore the undo version of agent %s", agent_id)


def _keeping_check(agent: dict[str, Any], fields: dict[str, Any]) -> dict[str, Any]:
    from src.agent_chat_setup.check_before import check_before_of, with_check_before

    held = check_before_of(str(agent.get("system_prompt") or ""))
    if held is None or "system_prompt" not in fields:
        return fields
    return {**fields, "system_prompt": with_check_before(str(fields["system_prompt"] or ""), held)}


def _restore_if_unchanged(
    agent_id: str, before: dict[str, Any], fields: dict[str, Any], schedules: list[dict[str, Any]] | None
) -> None:
    repo = agent_settings_versions_repo()
    written = dict(fields)
    if "priorities" in written:
        repo.restore_priorities_if_unchanged(agent_id, written.pop("priorities") or "", before.get("priorities") or "")
    if written:
        repo.restore_fields_if_unchanged(agent_id, written, _snapshot_fields(before))
    if schedules is None:
        return
    was = {item["name"]: item for item in before["schedules"]}
    wanted = {item["name"]: item for item in schedules}
    for name in sorted(was.keys() | wanted.keys()):
        new, old = wanted.get(name), was.get(name)
        if not (new and old and _same_schedule(new, old)):
            repo.restore_schedule_if_unchanged(agent_id, name, new, old)


def _same_schedule(new: dict[str, Any], old: dict[str, Any]) -> bool:
    if any(new[key] != old[key] for key in ("schedule", "prompt", "enabled")):
        return False
    return "timezone" not in old or new.get("timezone", old["timezone"]) == old["timezone"]


class OwnSettingsOut(BaseModel):
    model_config = ConfigDict(extra="allow")

    agent_id: str
    name: str | None = None
    instructions: str
    tone: str
    priorities: str
    timezone: str
    schedules: list[dict[str, Any]]
    connections: list[dict[str, Any]]
    person_connections: dict[str, Any]
    standing_instructions: list[dict[str, Any]]
    previous_version: dict[str, Any] | None = None
    changed: list[str] | None = None
    restored: bool | None = None


def _proposal(
    session_id: str,
    agent: dict[str, Any],
    owner_id: str,
    fields: dict[str, Any],
    schedules: list[dict[str, Any]] | None,
    intent: str = "update",
) -> JSONResponse | None:
    from app.api.agent_settings_changes import own_setup_proposal

    values = {"instructions" if key == "system_prompt" else key: value for key, value in fields.items()}
    if schedules is not None:
        values["schedules"] = schedules
    view = own_setup_proposal(session_id, agent, owner_id, values, intent)
    return None if view is None else JSONResponse(status_code=202, content=view)


def _undo_proposal(
    session_id: str, agent: dict[str, Any], owner_id: str, snapshot: dict[str, Any]
) -> JSONResponse | None:
    return _proposal(
        session_id, agent, owner_id, _snapshot_fields(snapshot), list(snapshot.get("schedules") or []), "undo"
    )


@router.get("", response_model=OwnSettingsOut)
def get_own_settings(principal: tuple[str, str, str] = Depends(require_reporting_session)):
    """The setup of the agent the calling session belongs to, for the agent itself: instructions, tone, priorities, schedules (stored UTC cadence plus `schedule_local` in the owner's time zone), connections with the account each runs with (`mode`), the owner's standing instructions and whether a `previous_version` exists for undo. Only a session of the agent's owner (`403 own_settings_owner_only`, `409 own_settings_require_agent_session`); `404 agent_self_setup_disabled` while the switch is off."""
    agent, owner_id = _own_agent(principal)
    return settings_view(agent, owner_id)


def _with_chat_zone(payload: OwnSettingsPatch, owner_id: str, principal: tuple[str, str, str]) -> OwnSettingsPatch:
    from app.chat.browser_zone import chat_schedule_zone

    if payload.schedules is None:
        return payload
    zone = chat_schedule_zone(payload.timezone, owner_id, principal[0], principal[2])
    return payload if zone == payload.timezone else payload.model_copy(update={"timezone": zone})


@router.patch("", response_model=OwnSettingsOut, responses={202: {"model": AgentSettingsChangeOut}})
def patch_own_settings(payload: OwnSettingsPatch, principal: tuple[str, str, str] = Depends(require_posting_session)):
    """Change the setup of the agent the calling session belongs to, in one call: any of `instructions`, `tone`, `priorities` (a free text block the agent follows) and `schedules`, a full list of `{name, schedule_local, prompt, enabled}` that replaces the agent's schedules, clock times read in the owner's time zone (or `timezone`) and stored in UTC; a schedule sent back with the `schedule_local` the settings show, or its stored cadence, keeps its own time and time zone. Fields left out stay as they are; `instructions`, `tone` or `priorities` sent as JSON `null` is cleared to empty (an empty tone reads as the default tone), and the clear is kept in the settings versions like any other change. The previous version is kept for `POST /api/v1/own-settings/undo`. `400 invalid_instructions|invalid_tone|invalid_priorities|invalid_name|invalid_schedule|invalid_prompt|invalid_timezone|schedule_limit`, `400 nothing_to_change` for an empty patch. Only a session of the agent's owner (`403 own_settings_owner_only`, `409 own_settings_require_agent_session`, `409 own_setup_requires_live_chat` from an unattended run, `409 own_settings_conflict` when another change to its routines ran at the same moment). While the agent chat setup switch is on, a call outside the owner's own live turn (a scheduled, triggered or delegated run) changes nothing and answers `202` with a settings-change proposal the owner confirms (`POST /api/v1/agent-settings-changes/{change_id}/confirm`)."""
    agent, owner_id = _own_agent(principal)
    payload = _with_chat_zone(payload, owner_id, principal)
    now = datetime.now(UTC)
    fields: dict[str, Any] = {}
    instructions = _text_field(payload.instructions, name="instructions", limit=INSTRUCTIONS_MAX, required=True)
    if instructions is not None:
        fields["system_prompt"] = instructions
    tone = _text_field(payload.tone, name="tone", limit=TONE_MAX, required=True)
    if tone is not None:
        fields["tone"] = tone
    priorities = _text_field(payload.priorities, name="priorities", limit=PRIORITIES_MAX, required=False)
    if priorities is not None:
        fields["priorities"] = priorities
    for name in CLEARABLE_FIELDS:
        if _cleared(payload, name):
            fields["system_prompt" if name == "instructions" else name] = ""
    schedules = _validated_schedules(payload, owner_id, now, _schedule_rows(agent["id"]))
    if not fields and schedules is None:
        raise _err(400, "nothing_to_change", "give at least one of instructions, tone, priorities or schedules")
    fields = _keeping_check(agent, fields)
    proposal = _proposal(principal[0], agent, owner_id, fields, schedules)
    if proposal is not None:
        return proposal
    require_live_chat(principal[0])
    held = _schedule_rows(agent["id"]) if schedules is not None else []
    _apply_keeping_undo(agent, owner_id, fields, schedules, now, reason="update")
    if schedules is not None:
        from app.chat.schedule_home import home_changed_schedules

        home_changed_schedules(agent, principal[0], held, schedules)
    changed = sorted(
        {"instructions" if k == "system_prompt" else k for k in fields}
        | ({"schedules"} if schedules is not None else set())
    )
    log_safe(
        user_id=owner_id,
        action="agent.self_setup.update",
        resource=f"agent:{agent['id']}",
        params={"agent_id": agent["id"], "changed": changed},
        result="success",
    )
    fresh = _with_priorities(agents_repo().get_by_id(agent["id"]) or agent)
    return {**settings_view(fresh, owner_id), "changed": changed}


@router.post("/undo", response_model=OwnSettingsOut, responses={202: {"model": AgentSettingsChangeOut}})
def undo_own_settings(principal: tuple[str, str, str] = Depends(require_posting_session)):
    """Take the last change to the agent's setup back: instructions, tone, priorities and schedules return to the kept previous version, and the state before the undo becomes the new previous version. An undo the owner's approval level does not let through at once (it brings a schedule back, changes the check line, or the owner approves every change) changes nothing and answers `202` with a settings-change proposal the owner confirms. `404 own_settings_no_previous_version` when nothing was changed yet. Only a session of the agent's owner (`403 own_settings_owner_only`, `409 own_settings_require_agent_session`, `409 own_setup_requires_live_chat` from an unattended run, `409 own_settings_conflict` when another change to its routines ran at the same moment)."""
    agent, owner_id = _own_agent(principal)
    require_live_chat(principal[0])
    repo = agent_settings_versions_repo()
    previous = repo.get_latest(agent["id"])
    if previous is None:
        raise _err(
            404, "own_settings_no_previous_version", "There is no previous version of the settings to go back to"
        )
    now = datetime.now(UTC)
    snapshot = previous["snapshot"]
    proposal = _undo_proposal(principal[0], agent, owner_id, snapshot)
    if proposal is not None:
        return proposal
    _apply_keeping_undo(
        agent,
        owner_id,
        _keeping_check(agent, _snapshot_fields(snapshot)),
        list(snapshot.get("schedules") or []),
        now,
        reason="undo",
    )
    log_safe(
        user_id=owner_id,
        action="agent.self_setup.undo",
        resource=f"agent:{agent['id']}",
        params={"agent_id": agent["id"], "restored_from": str(previous["created_at"])},
        result="success",
    )
    fresh = _with_priorities(agents_repo().get_by_id(agent["id"]) or agent)
    return {**settings_view(fresh, owner_id), "restored": True}


def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _local_with_zone(row: dict[str, Any], zone_name: str, zone: Any, now: datetime) -> str:
    name, shown = view_zone(row, zone_name, zone)
    local = shown_local(row, shown, now)
    return local if name == zone_name else f"{local} {name}"


def own_settings_summary(agent_id: str) -> str:
    if not enabled():
        return ""
    try:
        agent = agents_repo().get_by_id(agent_id)
        if agent is None or agent.get("deleted_at") is not None:
            return ""
        agent = _with_priorities(agent)
        owner_id = str(agent.get("owner_user_id") or "")
        zone_name, zone = _own_zone(owner_id, None)
        now = datetime.now(UTC)
        schedules = [
            f"{r['name']} ({_local_with_zone(r, zone_name, zone, now)}{'' if r['enabled'] else ', paused'})"
            for r in _schedule_rows(agent_id)
        ]
        connections = [f"{c['name']} ({c['mode']})" for c in _connections(agent)]
        standing = len(_standing_instructions(agent_id, owner_id)) if owner_id else 0
    except Exception:
        logger.warning("own settings summary unavailable for agent %s", agent_id, exc_info=True)
        return ""
    parts = [
        (
            "Your current setup (read it with my_settings_get, change it with my_settings_update when your "
            "owner asks, take a change back with my_settings_undo):"
        ),
        f"Tone: {_clip(agent.get('tone') or 'concise', 80)}.",
    ]
    priorities = (agent.get("priorities") or "").strip()
    parts.append(f"Priorities: {_clip(priorities, 220)}" if priorities else "Priorities: none set.")
    parts.append(f"Schedules ({zone_name}): {_clip('; '.join(schedules), 150)}." if schedules else "Schedules: none.")
    parts.append(f"Connections: {_clip(', '.join(connections), 100)}." if connections else "Connections: none.")
    parts.append(f"Standing instructions from your owner: {standing}.")
    return _clip(" ".join(parts), SUMMARY_MAX)


def _own_instructions(agent_id: str) -> str:
    agent = agents_repo().get_by_id(agent_id) or {}
    return str(agent.get("system_prompt") or "").strip()


def own_settings_version(agent_id: str) -> str:
    summary = own_settings_summary(agent_id)
    if not summary:
        return "empty"
    material = summary + "\n" + _own_instructions(agent_id)
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]


def own_settings_turn_note(agent_id: str) -> str:
    summary = own_settings_summary(agent_id)
    if not summary:
        return ""
    note = "[Your setup changed. This replaces every earlier description of your setup.]\n" + summary + "\n"
    instructions = _own_instructions(agent_id)
    if instructions:
        note += (
            "[Your instructions now read as follows; they replace your earlier instructions.]\n" + instructions + "\n"
        )
    else:
        note += "[You have no instructions now; your earlier instructions no longer apply.]\n"
    return note


__all__ = [
    "DISABLED_CODE",
    "enabled",
    "own_settings_summary",
    "own_settings_turn_note",
    "own_settings_version",
    "router",
    "settings_view",
]
