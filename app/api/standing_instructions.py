from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.api.agent_topics import require_posting_session
from app.auth.dependencies import get_current_user, require_human_credential
from src.repositories import agents_repo
from src.standing_instructions import capture, service, settings

router = APIRouter(prefix="/api/v1", tags=["standing-instructions"])


def require_standing_instructions_enabled(user: dict = Depends(get_current_user)) -> None:
    if not settings.enabled():
        raise HTTPException(status_code=409, detail={"code": "standing_instructions_disabled"})


class InstructionOut(BaseModel):
    id: str
    text: str
    revision_id: str
    source: str
    shared: bool
    shared_outdated: bool
    created_at: datetime
    updated_at: datetime


class SharedWithYouOut(BaseModel):
    id: str
    text: str


class LimitsOut(BaseModel):
    max_count: int
    max_chars: int
    count: int
    chars: int


class InstructionListOut(BaseModel):
    source: Literal["server"] = "server"
    data: list[InstructionOut]
    shared_with_you: list[SharedWithYouOut]
    limits: LimitsOut
    is_agent_owner: bool


class InstructionBody(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class InstructionEditBody(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    expected_revision_id: str | None = Field(
        default=None,
        description="The revision the edit was made against. `409 revision_superseded` when the instruction changed since.",
    )
    source_session_id: str | None = Field(
        default=None, description="The chat the edit was made from, with `source_message_id`."
    )
    source_message_id: str | None = Field(
        default=None, description="The message of that chat the instruction came from."
    )


class RemovedOut(BaseModel):
    instruction_id: str
    revision_id: str
    text: str


class UndoOut(BaseModel):
    instruction_id: str
    status: Literal["active", "removed"]
    text: str | None = None


class CaptureBody(BaseModel):
    message_id: str | None = None


class CaptureChangeOut(BaseModel):
    status: str
    action: str
    agent_id: str | None = None
    message_id: str | None = None
    turn_id: str | None = None
    instruction_id: str | None = None
    revision_id: str | None = None
    text: str | None = None
    reason: str | None = None


class CaptureOut(BaseModel):
    status: str
    changes: list[CaptureChangeOut]


def _refuse(exc: service.InstructionRefused) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"code": exc.code})


def _edit_with_source(
    agent_id: str, person_id: str, instruction_id: str, body: InstructionEditBody, source: str
) -> dict:
    service.verify_chat_source(agent_id, person_id, body.source_session_id, body.source_message_id)
    return service.edit(
        agent_id,
        person_id,
        instruction_id,
        body.text,
        source=source,
        source_session_id=body.source_session_id,
        source_message_id=body.source_message_id,
        expected_revision_id=body.expected_revision_id,
    )


def _person_agent(agent_id: str, user: dict = Depends(require_human_credential)) -> tuple[dict, dict]:
    agent = agents_repo().get_runnable_by_slug(user["id"], agent_id)
    if agent is None or agent.get("deleted_at") is not None:
        raise HTTPException(status_code=404, detail={"code": "agent_not_found"})
    return user, agent


def _source(request: Request) -> str:
    payload = getattr(request.state, "token_payload", None) or {}
    return "cli" if payload.get("typ") == "pat" else "web"


def _guarded(call, *args, **kwargs):
    try:
        return call(*args, **kwargs)
    except service.InstructionRefused as exc:
        raise _refuse(exc) from exc


@router.get(
    "/agents/{agent_id}/standing-instructions",
    response_model=InstructionListOut,
    dependencies=[Depends(require_standing_instructions_enabled)],
)
def list_standing_instructions(resolved: tuple[dict, dict] = Depends(_person_agent)) -> dict:
    """The caller's own standing instructions for this agent, with the limits they live under and, when the caller is not the agent's owner, the ones the owner shared with everyone who uses it. Another person's instructions are never listed."""
    from src.repositories import standing_instructions_repo

    user, agent = resolved
    items = service.list_for(agent["id"], user["id"])
    owner = str(agent.get("owner_user_id") or "")
    is_owner = owner == str(user["id"])
    shared = [] if is_owner or not owner else standing_instructions_repo().shared_by_owner(agent["id"], owner)
    return {
        "source": "server",
        "data": items,
        "shared_with_you": [{"id": row["id"], "text": row["text"]} for row in shared],
        "limits": {**service.limits(), "count": len(items), "chars": sum(len(item["text"]) for item in items)},
        "is_agent_owner": is_owner,
    }


@router.post(
    "/agents/{agent_id}/standing-instructions",
    response_model=InstructionOut,
    status_code=201,
    dependencies=[Depends(require_standing_instructions_enabled)],
)
def add_standing_instruction(
    body: InstructionBody, request: Request, resolved: tuple[dict, dict] = Depends(_person_agent)
) -> dict:
    """Add a standing instruction for the caller on this agent, in the caller's own words. `409 too_many_instructions` and `409 instructions_too_long` when the limits are reached."""
    user, agent = resolved
    return _guarded(service.add, agent["id"], user["id"], body.text, source=_source(request))


@router.patch(
    "/agents/{agent_id}/standing-instructions/{instruction_id}",
    response_model=InstructionOut,
    dependencies=[Depends(require_standing_instructions_enabled)],
)
def edit_standing_instruction(
    instruction_id: str,
    body: InstructionEditBody,
    request: Request,
    resolved: tuple[dict, dict] = Depends(_person_agent),
) -> dict:
    """Replace the text of one of the caller's standing instructions; the earlier text stays in its history. `404 instruction_not_found` for an instruction that is not the caller's."""
    user, agent = resolved
    return _guarded(
        _edit_with_source,
        agent["id"],
        user["id"],
        instruction_id,
        body,
        _source(request),
    )


@router.delete(
    "/agents/{agent_id}/standing-instructions/{instruction_id}",
    response_model=RemovedOut,
    dependencies=[Depends(require_standing_instructions_enabled)],
)
def remove_standing_instruction(
    instruction_id: str, request: Request, resolved: tuple[dict, dict] = Depends(_person_agent)
) -> dict:
    """Remove one of the caller's standing instructions. The answer names the revision to undo the removal with."""
    user, agent = resolved
    return _guarded(service.remove, agent["id"], user["id"], instruction_id, source=_source(request))


@router.post(
    "/agents/{agent_id}/standing-instruction-revisions/{revision_id}/undo",
    response_model=UndoOut,
    dependencies=[Depends(require_standing_instructions_enabled)],
)
def undo_standing_instruction(revision_id: str, resolved: tuple[dict, dict] = Depends(_person_agent)) -> dict:
    """Undo one change to the caller's standing instructions: an addition is removed, an edit is reverted, a removal is restored. `409 undo_superseded` when a later change exists and `409 already_undone` when it was undone before."""
    user, agent = resolved
    return _guarded(service.undo, agent["id"], user["id"], revision_id)


@router.put(
    "/agents/{agent_id}/standing-instructions/{instruction_id}/sharing",
    response_model=InstructionOut,
    dependencies=[Depends(require_standing_instructions_enabled)],
)
def share_standing_instruction(instruction_id: str, resolved: tuple[dict, dict] = Depends(_person_agent)) -> dict:
    """Share the agent owner's own instruction, in its current wording, with everyone who uses the agent. A later edit is not shared until it is shared again. `403 only_the_agent_owner_shares` for anyone else."""
    user, agent = resolved
    return _guarded(service.set_sharing, agent["id"], user["id"], instruction_id, shared=True)


@router.delete(
    "/agents/{agent_id}/standing-instructions/{instruction_id}/sharing",
    status_code=204,
    dependencies=[Depends(require_standing_instructions_enabled)],
)
def unshare_standing_instruction(instruction_id: str, resolved: tuple[dict, dict] = Depends(_person_agent)) -> Response:
    """Stop sharing one of the agent owner's instructions."""
    user, agent = resolved
    _guarded(service.set_sharing, agent["id"], user["id"], instruction_id, shared=False)
    return Response(status_code=204)


@router.post(
    "/standing-instruction-captures",
    response_model=CaptureOut,
    dependencies=[Depends(require_standing_instructions_enabled)],
)
def capture_standing_instruction(
    body: CaptureBody,
    principal: tuple[str, str, str] = Depends(require_posting_session),
) -> dict:
    """Have the server record the standing instruction the person just gave in the turn the agent is answering. The server reads only the person's own message of that turn, never text the agent supplies, and stores the person's words as written. Works only inside a live chat the person is typing in themselves; schedules, triggers, Run now, delegation, API runs, shared chats and artifact companions are refused with `403 capture_not_allowed_here`. `message_id`, when given, must be that message."""
    session_id, caller_user_id, _email = principal
    try:
        context, session = capture.load_context(session_id, caller_user_id)
        if body.message_id and body.message_id != context.message_id:
            raise capture.CaptureRefused("capture_not_allowed_here")
        return capture.capture_from_turn(context, session)
    except capture.CaptureRefused as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code}) from exc
