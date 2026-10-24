from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.artifact_working_copies import _person, _wc
from app.artifacts import access as pub_access
from src.artifacts import editor_assistant
from src.artifacts.errors import ArtifactError
from src.artifacts.working_copies import WorkingCopies
from src.audit_helpers import log_safe

router = APIRouter(
    prefix="/api/artifacts/working-copies",
    tags=["artifacts"],
    dependencies=[Depends(pub_access.require_artifacts_enabled)],
)


class AssistSelection(BaseModel):
    markdown: str = Field(
        max_length=editor_assistant.MAX_SELECTION_CHARS,
        description="The selected text as Markdown, with images already replaced by a placeholder.",
    )
    context: str = Field(
        default="",
        max_length=editor_assistant.MAX_CONTEXT_CHARS,
        description="The text around the selection, for tone only.",
    )


class AssistRequest(BaseModel):
    action: Literal["rewrite", "shorten", "formal", "comment"] | None = Field(
        default=None,
        description="A quick action. Send either this or message. comment needs comment_id.",
    )
    comment_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=100,
        description="An open comment thread of this document, with action comment. Its text is read on the server.",
    )
    message: str | None = Field(
        default=None,
        max_length=editor_assistant.MAX_MESSAGE_CHARS,
        description="A free-text request. Send either this or action.",
    )
    selection: AssistSelection
    base_revision: int = Field(ge=1, description="The working copy revision the editor holds.")


class AssistOperation(BaseModel):
    kind: Literal["replace"]
    markdown: str


class AssistComment(BaseModel):
    body: str = Field(description="The comment text exactly as it was sent to the model, after truncation.")
    truncated: bool


class AssistTurnOut(BaseModel):
    turn_id: str
    reply: str = Field(description="Plain text. Never rendered as Markdown or HTML.")
    operation: AssistOperation | None = Field(
        default=None, description="The proposed replacement of the selection. Null when the model only answered."
    )
    base_revision: int
    comment: AssistComment | None = Field(default=None, description="Set when the turn answered a comment.")
    charged: Literal["settled", "unknown"] = Field(
        description="unknown: the cost could not be confirmed and the turn is held at its worst-case amount."
    )


def _audit(user_id: str, working_copy_id: str, body: AssistRequest, turn_id: str, outcome: str, model: Any) -> None:
    log_safe(
        user_id=user_id,
        action="artifact.working_copy.assist",
        resource=working_copy_id,
        params={
            "turn_id": turn_id,
            "action": body.action or "message",
            "outcome": outcome,
            "model": model,
            "comment": body.comment_id is not None,
        },
    )


@router.post("/{working_copy_id}/assist", response_model=AssistTurnOut)
def assist_working_copy(
    working_copy_id: str,
    body: AssistRequest,
    who: tuple[Any, str] = Depends(_person),
    svc: WorkingCopies = Depends(_wc),
) -> dict:
    """Ask the editor assistant for a proposal for the selected text.

    Nothing is written: the proposal comes back for the person to accept in
    the editor. Every request that reaches the model is held against the
    person's daily limit at its worst-case cost until it settles.
    """
    _user, user_id = who
    try:
        result = editor_assistant.assist(
            svc,
            user_id=user_id,
            working_copy_id=working_copy_id,
            action=body.action,
            message=body.message,
            selection_markdown=body.selection.markdown,
            context=body.selection.context,
            base_revision=body.base_revision,
            comment_id=body.comment_id,
        )
    except ArtifactError as exc:
        turn_id = exc.extra.get("turn_id")
        if turn_id:
            _audit(user_id, working_copy_id, body, str(turn_id), exc.code, getattr(exc, "model", None))
        raise HTTPException(status_code=exc.status, detail=exc.as_dict()) from exc
    _audit(
        user_id,
        working_copy_id,
        body,
        result["turn_id"],
        "proposal" if result["operation"] else "reply",
        result["model"],
    )
    return result
