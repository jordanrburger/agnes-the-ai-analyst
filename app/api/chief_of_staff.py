from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.agents_admin import MemoryCreateRequest, MemoryListResponse, MemoryRow, add_owner_note, owner_notebook
from app.api.standing_instructions import InstructionOut
from app.auth.access import require_agent_profiles_enabled
from app.auth.dependencies import require_own_person_credential
from src.chief_of_staff import provisioning

require_chief_of_staff_enabled = provisioning.require_enabled


router = APIRouter(
    prefix="/api/v1",
    tags=["chief-of-staff"],
    dependencies=[Depends(require_agent_profiles_enabled), Depends(require_chief_of_staff_enabled)],
)


class ChiefOfStaffOut(BaseModel):
    id: str
    slug: str | None = None
    name: str
    about: str | None = Field(
        default=None, description="The About section you wrote; it opens its instructions in every conversation."
    )
    instructions: str | None = None


class AboutBody(BaseModel):
    about: str = Field(min_length=1, max_length=8000)


def _out(agent: dict[str, Any]) -> dict[str, Any]:
    binding = provisioning.binding_for(str(agent.get("owner_user_id") or "")) or {}
    return {
        "id": str(agent["id"]),
        "slug": agent.get("slug"),
        "name": provisioning.display_name(agent),
        "about": binding.get("about"),
        "instructions": agent.get("system_prompt") or provisioning.instructions(),
    }


def _mine(user: dict) -> dict[str, Any]:
    agent = provisioning.ensure_chief_of_staff(str(user["id"]))
    if agent is None:
        raise HTTPException(status_code=409, detail={"code": provisioning.NOT_AVAILABLE_CODE})
    return agent


@router.get("/me/chief-of-staff", response_model=ChiefOfStaffOut)
def get_my_chief_of_staff(user: dict = Depends(require_own_person_credential)) -> dict:
    """Your Chief of Staff: your default agent, which works for you with your own context, connections and memory. The first time it is asked for, Agnes makes your default agent your Chief of Staff and merges a separate Chief of Staff or artifact agent you had into it: its conversations, notes, schedules and standing instructions move over. Run it like any agent with its `slug` (`POST /api/v1/agents/{slug}/responses`, `/sessions`). `404 chief_of_staff_disabled` when the `chief_of_staff` switch is off, `409 chief_of_staff_not_available` for a service account or a person outside the personal agent audience."""
    return _out(_mine(user))


@router.put("/me/chief-of-staff/about", response_model=ChiefOfStaffOut)
def set_my_chief_of_staff_about(body: AboutBody, user: dict = Depends(require_own_person_credential)) -> dict:
    """Replace the About section of your Chief of Staff with what you approved: who you are, how you work, your projects and the people around you, as short Markdown. It opens its instructions in every conversation; the rest of its instructions stays as it is. `agnes cos about` and the Claude Code import (`agnes cos import-guide`) use it. Refused from a chat or agent sandbox (`403 sandbox_credential_not_allowed`)."""
    from src.audit_helpers import log_safe

    agent = _mine(user)
    provisioning.set_about(str(user["id"]), body.about)
    log_safe(
        user_id=str(user["id"]),
        action="chief_of_staff.about.update",
        resource=f"agent:{agent['id']}",
        params={"agent_id": str(agent["id"]), "about_length": len(body.about)},
    )
    return _out(agent)


class RuleBody(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class RuleListOut(BaseModel):
    agent_id: str
    data: list[InstructionOut]


class RuleAddedOut(InstructionOut):
    action: Literal["add"]


@router.get("/me/chief-of-staff/rules", response_model=RuleListOut)
def list_my_chief_of_staff_rules(user: dict = Depends(require_own_person_credential)) -> dict:
    """Your standing instructions for your Chief of Staff: the rules it keeps in every conversation, as `GET /api/v1/agents/{id}/standing-instructions` lists them, readable with the token `agnes auth login` stores. `409 standing_instructions_disabled` when that feature is off."""
    from app.api.standing_instructions import require_standing_instructions_enabled
    from src.standing_instructions import service

    require_standing_instructions_enabled()
    agent = _mine(user)
    return {"agent_id": str(agent["id"]), "data": service.list_for(str(agent["id"]), str(user["id"]))}


@router.post("/me/chief-of-staff/rules", status_code=201, response_model=RuleAddedOut)
def add_my_chief_of_staff_rule(body: RuleBody, user: dict = Depends(require_own_person_credential)) -> dict:
    """Add a standing instruction for your Chief of Staff in your own words ("never nudge my manager"), as `POST /api/v1/agents/{id}/standing-instructions` does, with the token `agnes auth login` stores. `agnes cos rule` and the Claude Code import (`agnes cos import-guide`) use it. `409 too_many_instructions`, `409 instructions_too_long`, `409 standing_instructions_disabled`."""
    from app.api.standing_instructions import _guarded, require_standing_instructions_enabled
    from src.standing_instructions import service

    require_standing_instructions_enabled()
    agent = _mine(user)
    return _guarded(service.add, str(agent["id"]), str(user["id"]), body.text, source="cli")


@router.get("/me/chief-of-staff/memories", response_model=MemoryListResponse)
def list_my_chief_of_staff_memories(
    status: str | None = None, user: dict = Depends(require_own_person_credential)
) -> dict:
    """The memory notebook of your Chief of Staff, as `GET /api/v1/agents/{id}/memories` gives it, readable with your own token from the CLI. `status` filters by `active`, `pending` or `archived`."""
    return owner_notebook(_mine(user), user, status)


@router.post("/me/chief-of-staff/memories", status_code=201, response_model=MemoryRow)
def add_my_chief_of_staff_memory(
    payload: MemoryCreateRequest, user: dict = Depends(require_own_person_credential)
) -> dict:
    """Add a note you approved to the memory notebook of your Chief of Staff, with your own token; it is active at once. `agnes cos remember` and the Claude Code import (`agnes cos import-guide`) use it. Refused from a chat or agent sandbox (`403 sandbox_credential_not_allowed`); `400 empty_content`, `413 memory_too_large`."""
    return add_owner_note(_mine(user), user, payload.content)
