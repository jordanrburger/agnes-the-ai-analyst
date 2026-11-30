from __future__ import annotations

import asyncio
from typing import Any, Literal

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.auth.dependencies import _get_db, get_current_user, require_person_or_their_agent_surface
from src.audit_helpers import log_safe
from src.repositories import agents_repo, chat_session_repo, users_repo

router = APIRouter(prefix="/api/v1/agents", tags=["agents"])

CONTENT_FIELDS = ("role", "instructions", "tone", "greeting")


class ApplyTemplateRequest(BaseModel):
    template_id: str = Field(min_length=1, max_length=300)


class TemplateProposal(BaseModel):
    kind: Literal["settings"]
    id: str
    fields: list[str]


class TemplateAppliedOut(BaseModel):
    agent_id: str
    applied: list[str]
    proposals: list[TemplateProposal]


def _err(status: int, code: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code})


def _chat_session(request: Request) -> str | None:
    state = getattr(request, "state", None)
    payload = getattr(state, "token_payload", None) or {}
    return getattr(state, "chat_session_id", None) or payload.get("chat_session_id") or None


def template_caller(request: Request, user: Any = Depends(get_current_user)) -> tuple[str, str | None]:
    from app.api.agent_topics import require_posting_session
    from app.auth.session_principal import PRINCIPAL_TYPES

    if isinstance(user, PRINCIPAL_TYPES):
        session_id, owner_id, _ = require_posting_session(request, user)
        return owner_id, session_id
    person = require_person_or_their_agent_surface(request, user)
    return str(person["id"]), _chat_session(request)


def resolve_template_id(given: str, owner: dict[str, Any]) -> str:
    from app.agent_templates import BUILTIN_PREFIX, load_builtin
    from app.api.agent_templates import list_agent_templates

    wanted = given.strip()
    if wanted.startswith(BUILTIN_PREFIX) and load_builtin(wanted[len(BUILTIN_PREFIX) :]) is not None:
        return wanted
    named = wanted.strip("\"“”„' ").casefold()
    for section in list_agent_templates({"id": str(owner["id"])})["sections"]:
        for template in section["templates"]:
            if template["id"] == wanted or str(template["name"]).casefold() == named:
                return str(template["id"])
    return wanted


def apply_template(
    agent: dict[str, Any], template_id: str, owner: dict[str, Any], conn: Any, session_id: str | None = None
) -> dict[str, Any]:
    from app.api.agent_settings_changes import AgentSettingsPatch, current_settings, plan_patch, propose_change
    from app.api.agents_admin import UpdateAgentRequest, _plain_agent_name, update_agent
    from app.api.agents_builder_shared import _template_prefill
    from src.agent_chat_setup.names import is_placeholder_name

    from src.agent_chat_setup.check_before import with_check_before
    from src.agent_chat_setup.opening import _job

    prefill = _template_prefill(template_id, owner)
    title = _plain_agent_name(prefill.get("name", ""))
    fresh = is_placeholder_name(agent.get("name")) or not _job(agent)
    held_check = current_settings(agent, str(owner["id"])).get("check_before")
    content = {key: prefill[key] for key in CONTENT_FIELDS if prefill.get(key)}
    if held_check and content.get("instructions"):
        content["instructions"] = with_check_before(content["instructions"], held_check)
    if title and is_placeholder_name(agent.get("name")):
        content["name"] = title
    applied: dict[str, Any] = content if fresh else {}
    if applied:
        asyncio.run(update_agent(str(agent["id"]), UpdateAgentRequest(**applied), owner, conn))
    agent = agents_repo().get_by_id(str(agent["id"])) or agent
    current = current_settings(agent, str(owner["id"]))
    suggested: dict[str, Any] = {} if fresh else {key: content[key] for key in CONTENT_FIELDS if key in content}
    wanted = [item for item in prefill.get("knowledge") or [] if item not in current["knowledge"]]
    if wanted:
        suggested["knowledge"] = [*current["knowledge"], *wanted]
    schedule = prefill.get("suggested_schedule")
    held = current["schedules"]
    if schedule and title and not any(row["name"] == title for row in held):
        suggested["schedules"] = [
            *(
                {
                    "name": row["name"],
                    "schedule_local": row["schedule"],
                    "prompt": row["prompt"],
                    "enabled": row["enabled"],
                }
                for row in held
            ),
            {"name": title, "schedule_local": schedule["cadence"], "prompt": schedule["prompt"], "enabled": True},
        ]
        suggested["timezone"] = "UTC"
    proposals: list[dict[str, Any]] = []
    if suggested:
        values, _ = plan_patch(AgentSettingsPatch(**suggested), current, owner, agent)
        if [key for key in values if not key.startswith("_")]:
            values["_note"] = f"The {title or 'template'} template suggests these."
            row = propose_change(
                agent=agent, owner_id=str(owner["id"]), session_id=None, values=values, current=current
            )
            proposals.append(
                {"kind": "settings", "id": str(row["id"]), "fields": sorted(k for k in values if not k.startswith("_"))}
            )
    content = applied
    return {"agent_id": str(agent["id"]), "applied": list(content), "proposals": proposals}


@router.post("/{agent_id}/apply-template", response_model=TemplateAppliedOut)
def apply_agent_template(
    agent_id: str,
    body: ApplyTemplateRequest,
    caller: tuple[str, str | None] = Depends(template_caller),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict[str, Any]:
    """Start an agent you own from a template. On an agent that has no job yet (a New agent, or one just made from the template) the template's role, instructions, tone and greeting are set at once, with its name while the agent is still called New agent (a saved check-before rule is kept); on an agent already set up they join the proposal instead. What the template suggests beyond that (data it works with, a schedule) is never applied: it becomes one settings proposal the owner confirms with Apply change on the card in the agent's conversation. From a chat only the owner's own live turn may do this (`403 human_turn_required`), and `self` names the agent of that chat. `template_id` is the template's id or its exact name (case does not matter). `404 agent_not_found` for an agent you do not own, `404 template_not_found` for a template you cannot read."""
    from app.api.agent_settings_changes import _human_turn

    owner_id, session_id = caller
    owner = users_repo().get_by_id(owner_id)
    if agent_id == "self" and session_id:
        agent_id = str(getattr(chat_session_repo().get_session(session_id), "agent_id", None) or "")
    agent = agents_repo().get_by_id(agent_id) if agent_id else None
    if (
        owner is None
        or agent is None
        or agent.get("deleted_at") is not None
        or str(agent.get("owner_user_id")) != str(owner["id"])
    ):
        raise _err(404, "agent_not_found")
    if session_id and not _human_turn(session_id, owner):
        raise _err(403, "human_turn_required")
    template_id = resolve_template_id(body.template_id, owner)
    result = apply_template(agent, template_id, owner, conn, session_id)
    log_safe(
        user_id=str(owner["id"]),
        action="agent.template_applied",
        resource=f"agent:{agent['id']}",
        params={
            "template_id": template_id,
            "applied": result["applied"],
            "proposal_ids": [proposal["id"] for proposal in result["proposals"]],
        },
    )
    return result
