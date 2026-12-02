from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.standing_instructions import InstructionOut
from app.auth.access import require_agent_profiles_enabled
from app.auth.dependencies import require_own_person_credential
from src.chief_of_staff import provisioning

require_chief_of_staff_enabled = provisioning.require_enabled


router = APIRouter(
    prefix="/api/me/agent",
    tags=["my-agent"],
    dependencies=[Depends(require_agent_profiles_enabled), Depends(require_chief_of_staff_enabled)],
)


class MyAgentOut(BaseModel):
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


@router.get("", response_model=MyAgentOut)
def get_my_agent(user: dict = Depends(require_own_person_credential)) -> dict:
    """Your Default agent, shown under the product brand: it works for you with your own context, connections and memory. The first time it is asked for, Agnes binds your Default agent to you and merges a separate agent of yours from before into it: its conversations, notes, schedules and standing instructions move over. Run it like any agent with its `slug` (`POST /api/v1/agents/{slug}/responses`, `/sessions`). `404 agent_setup_disabled` when the `chief_of_staff` switch is off, `409 agent_not_available` for a service account or a person outside the audience."""
    return _out(_mine(user))


@router.put("/about", response_model=MyAgentOut)
def set_my_agent_about(body: AboutBody, user: dict = Depends(require_own_person_credential)) -> dict:
    """Replace the About section of your Default agent with what you approved: who you are, how you work, your projects and the people around you, as short Markdown. It opens its instructions in every conversation; the rest of its instructions stays as it is. `agnes my-agent about` and the Claude Code import (`agnes my-agent import-guide`) use it. Refused from a chat or agent sandbox (`403 sandbox_credential_not_allowed`)."""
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


class MyAgentInstructionBody(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class MyAgentInstructionListOut(BaseModel):
    agent_id: str
    data: list[InstructionOut]


class MyAgentInstructionAddedOut(InstructionOut):
    action: Literal["add"]


@router.get("/instructions", response_model=MyAgentInstructionListOut)
def list_my_agent_instructions(user: dict = Depends(require_own_person_credential)) -> dict:
    """Your Standing Instructions for your Default agent: what it keeps in every conversation, as `GET /api/v1/agents/{id}/standing-instructions` lists them, readable with the token `agnes auth login` stores. `409 standing_instructions_disabled` when that feature is off."""
    from app.api.standing_instructions import require_standing_instructions_enabled
    from src.standing_instructions import service

    require_standing_instructions_enabled()
    agent = _mine(user)
    return {"agent_id": str(agent["id"]), "data": service.list_for(str(agent["id"]), str(user["id"]))}


@router.post("/instructions", status_code=201, response_model=MyAgentInstructionAddedOut)
def add_my_agent_instruction(body: MyAgentInstructionBody, user: dict = Depends(require_own_person_credential)) -> dict:
    """Add a Standing Instruction for your Default agent in your own words ("never nudge my manager"), as `POST /api/v1/agents/{id}/standing-instructions` does, with the token `agnes auth login` stores. `agnes my-agent instruction` and the Claude Code import (`agnes my-agent import-guide`) use it. `409 too_many_instructions`, `409 instructions_too_long`, `409 standing_instructions_disabled`."""
    from app.api.standing_instructions import _guarded, require_standing_instructions_enabled
    from src.standing_instructions import service

    require_standing_instructions_enabled()
    agent = _mine(user)
    return _guarded(service.add, str(agent["id"]), str(user["id"]), body.text, source="cli")
