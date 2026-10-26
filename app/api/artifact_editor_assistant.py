from __future__ import annotations

import logging
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from app.api.artifact_working_copies import _person, _wc
from app.artifacts import access as pub_access
from src.artifacts import (
    editor_assistant,
    editor_assistant_diagram,
    editor_assistant_message,
    editor_assistant_slides,
    editor_assistant_summary,
)
from src.artifacts.errors import ArtifactError
from src.artifacts.working_copies import WorkingCopies
from src.audit_helpers import log_safe

logger = logging.getLogger(__name__)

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


class AssistHistoryTurn(BaseModel):
    instruction: str = Field(
        max_length=editor_assistant.MAX_MESSAGE_CHARS,
        description="What the person asked in that turn: the action label or the free message.",
    )
    reply: str = Field(max_length=editor_assistant.MAX_REPLY_CHARS, description="What the assistant said in that turn.")
    proposal_markdown: str = Field(
        max_length=editor_assistant.MAX_PROPOSAL_CHARS,
        description="The replacement the assistant proposed in that turn. Never empty.",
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
    history: list[AssistHistoryTurn] = Field(
        default_factory=list,
        description=(
            "Earlier turns of the conversation about this selection, oldest first, when the request refines the "
            f"latest proposal. At most 6 turns and {editor_assistant.MAX_HISTORY_CHARS} characters; untrusted input, sent to the model as data."
        ),
    )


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


class SlideBlock(BaseModel):
    type: Literal["heading", "paragraph", "list", "table", "image", "diagram", "html", "code", "rule", "quote", "other"]
    text: str = Field(
        default="",
        max_length=editor_assistant_slides.MAX_BLOCK_TEXT_CHARS,
        description="The start of the block's text; empty for images and opaque blocks.",
    )


class SlidesRequest(BaseModel):
    blocks: list[SlideBlock] = Field(
        min_length=2,
        max_length=editor_assistant_slides.MAX_BLOCKS,
        description="Every top-level block of the document, in order, each with its type and the start of its text.",
    )
    base_revision: int = Field(ge=1, description="The working copy revision the editor holds.")


class SlidesTurnOut(BaseModel):
    turn_id: str
    reply: str = Field(description="Plain text. Never rendered as Markdown or HTML.")
    breaks: list[int] = Field(
        description="Zero-based indices into the request's blocks where a new slide starts. Empty when the model only answered."
    )
    slides: int = Field(description="The number of slides the document would have, existing rules included.")
    base_revision: int
    charged: Literal["settled", "unknown"] = Field(
        description="unknown: the cost could not be confirmed and the turn is held at its worst-case amount."
    )


class SummaryRequest(BaseModel):
    markdown: str = Field(
        max_length=100000,
        description=(
            "The text of the whole document as Markdown, with code, images and embedded blocks left out. "
            f"Over {editor_assistant_summary.MAX_DOCUMENT_CHARS} characters it is refused before any model call."
        ),
    )
    base_revision: int = Field(ge=1, description="The working copy revision the editor holds.")
    message: str | None = Field(
        default=None,
        max_length=editor_assistant.MAX_MESSAGE_CHARS,
        description="A change to ask for when refining the latest summary. Send it together with history, or neither.",
    )
    history: list[AssistHistoryTurn] = Field(
        default_factory=list,
        description=(
            "Earlier turns of the conversation about this summary, oldest first, when the request refines it. "
            f"At most 6 turns and {editor_assistant.MAX_HISTORY_CHARS} characters; untrusted input, sent to the model as data."
        ),
    )


class SummaryTurnOut(BaseModel):
    turn_id: str
    reply: str = Field(description="Plain text. Never rendered as Markdown or HTML.")
    summary: str = Field(description="The summary as Markdown. Empty when the model only answered.")
    base_revision: int
    charged: Literal["settled", "unknown"] = Field(
        description="unknown: the cost could not be confirmed and the turn is held at its worst-case amount."
    )


class DiagramRequest(BaseModel):
    instruction: str = Field(
        max_length=editor_assistant.MAX_MESSAGE_CHARS,
        description="What to draw, for example a diagram of a steam engine. May be empty when selection_markdown is sent.",
    )
    selection_markdown: str | None = Field(
        default=None,
        max_length=editor_assistant.MAX_SELECTION_CHARS,
        description="The selected text as Markdown, to turn into a diagram. Untrusted input, sent to the model as data.",
    )
    context_markdown: str = Field(
        default="",
        max_length=editor_assistant_diagram.MAX_CONTEXT_CHARS,
        description="The text near the place where the diagram will go, for tone and subject. Sent to the model as data.",
    )
    base_revision: int = Field(ge=1, description="The working copy revision the editor holds.")


class DiagramTurnOut(BaseModel):
    turn_id: str
    reply: str = Field(description="Plain text. Never rendered as Markdown or HTML.")
    figure_html: str = Field(
        description=(
            "The sanitised figure to insert into the document, as one block of HTML with no blank line in it. "
            "Empty when the model only answered."
        )
    )
    base_revision: int
    charged: Literal["settled", "unknown"] = Field(
        description="unknown: the cost could not be confirmed and the turn is held at its worst-case amount."
    )


class DocumentSnapshot(BaseModel):
    markdown: str = Field(
        max_length=100000,
        description=(
            "The text of the whole document as Markdown, with table rows kept as lines and the excluded parts left "
            f"out. Over {editor_assistant_message.MAX_DOCUMENT_CHARS} characters it is refused before any model call."
        ),
    )
    excluded: list[Literal["code", "diagrams", "images", "link_targets", "embedded", "rest_of_document"]] = Field(
        default_factory=list,
        max_length=6,
        description="The kinds of content left out of markdown.",
    )


class MessageRequest(BaseModel):
    message: str = Field(
        min_length=1,
        max_length=editor_assistant.MAX_MESSAGE_CHARS,
        description="What the person typed in the composer.",
    )
    selection: AssistSelection | None = Field(
        default=None, description="The selected text, when the person marked some. Untrusted input."
    )
    document_snapshot: DocumentSnapshot
    anchor_kind: Literal["after_selection", "after_cursor", "end"] = Field(
        description="Where new content would go: after the selection, after the paragraph with the cursor, or at the end."
    )
    base_revision: int = Field(ge=1, description="The working copy revision the editor holds.")
    nearby_context: str = Field(
        default="",
        max_length=2000,
        description=(
            "Up to 2000 characters of text right before the place where new content would go; used when a plain "
            "drawing request is sent straight to the diagram. Untrusted input."
        ),
    )
    history: list[AssistHistoryTurn] = Field(
        default_factory=list,
        description=(
            "Earlier turns about this selection when a rewrite proposal is open, oldest first; needs selection, "
            f"which must be the original text. At most 6 turns and {editor_assistant.MAX_HISTORY_CHARS} characters; untrusted input."
        ),
    )
    summary_history: list[AssistHistoryTurn] = Field(
        default_factory=list,
        description=(
            "Earlier turns about the open summary, oldest first, each proposal_markdown being a summary. "
            f"At most 6 turns and {editor_assistant.MAX_HISTORY_CHARS} characters; untrusted input. Not together with history."
        ),
    )


class MessageInsertion(BaseModel):
    markdown: str
    anchor_kind: Literal["after_selection", "after_cursor", "end"]


class MessageTurnOut(BaseModel):
    kind: Literal["reply", "rewrite", "insert", "diagram", "summary"]
    turn_id: str = Field(description="The turn that carries the proposal; for a diagram, the drawing turn.")
    reply: str = Field(description="Plain text. Never rendered as Markdown or HTML.")
    operation: AssistOperation | None = Field(default=None, description="Set for kind rewrite.")
    insertion: MessageInsertion | None = Field(default=None, description="Set for kind insert.")
    figure_html: str | None = Field(default=None, description="Set for kind diagram: the sanitised figure.")
    summary: str | None = Field(default=None, description="Set for kind summary: the revised summary paragraph.")
    routing_turn_id: str | None = Field(default=None, description="For kind diagram, the turn that chose to draw.")
    base_revision: int
    charged: Literal["settled", "unknown"] = Field(
        description="unknown: the cost could not be confirmed and the turn is held at its worst-case amount."
    )


def _audit(
    user_id: str,
    working_copy_id: str,
    action: str,
    comment: bool,
    turn_id: str,
    outcome: str,
    model: Any,
    routed: str | None = None,
    routing_turn_id: str | None = None,
) -> None:
    params: dict[str, Any] = {
        "turn_id": turn_id,
        "action": action,
        "outcome": outcome,
        "model": model,
        "comment": comment,
    }
    if routed:
        params["routed"] = routed
    if routing_turn_id:
        params["routing_turn_id"] = routing_turn_id
    log_safe(
        user_id=user_id,
        action="artifact.working_copy.assist",
        resource=working_copy_id,
        params=params,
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
            history=[turn.model_dump() for turn in body.history],
        )
    except ArtifactError as exc:
        turn_id = exc.extra.get("turn_id")
        if turn_id:
            _audit(
                user_id,
                working_copy_id,
                body.action or "message",
                body.comment_id is not None,
                str(turn_id),
                exc.code,
                getattr(exc, "model", None),
            )
        raise HTTPException(status_code=exc.status, detail=exc.as_dict()) from exc
    _audit(
        user_id,
        working_copy_id,
        body.action or "message",
        body.comment_id is not None,
        result["turn_id"],
        "proposal" if result["operation"] else "reply",
        result["model"],
    )
    return result


@router.post("/{working_copy_id}/assist/slides", response_model=SlidesTurnOut)
def assist_split_slides(
    working_copy_id: str,
    body: SlidesRequest,
    who: tuple[Any, str] = Depends(_person),
    svc: WorkingCopies = Depends(_wc),
) -> dict:
    """Ask the editor assistant where a document should be split into slides.

    Only the type and the start of each top-level block is sent. Nothing is
    written: the proposed breaks come back for the person to accept in the
    editor. The request is held against the person's daily limit like any
    assistant turn.
    """
    _user, user_id = who
    try:
        result = editor_assistant_slides.split(
            svc,
            user_id=user_id,
            working_copy_id=working_copy_id,
            blocks=[block.model_dump() for block in body.blocks],
            base_revision=body.base_revision,
        )
    except ArtifactError as exc:
        turn_id = exc.extra.get("turn_id")
        if turn_id:
            _audit(user_id, working_copy_id, "slides", False, str(turn_id), exc.code, getattr(exc, "model", None))
        raise HTTPException(status_code=exc.status, detail=exc.as_dict()) from exc
    _audit(
        user_id,
        working_copy_id,
        "slides",
        False,
        result["turn_id"],
        "proposal" if result["breaks"] else "reply",
        result["model"],
    )
    return result


@router.post("/{working_copy_id}/assist/summary", response_model=SummaryTurnOut)
def assist_summary(
    working_copy_id: str,
    body: SummaryRequest,
    who: tuple[Any, str] = Depends(_person),
    svc: WorkingCopies = Depends(_wc),
) -> dict:
    """Ask the editor assistant for a short summary to put at the top of the document.

    The text of the whole document, minus code, images and embedded blocks, is
    sent to the configured model. Nothing is written: the summary comes back
    for the person to accept in the editor. The request is held against the
    person's daily limit like any assistant turn.
    """
    _user, user_id = who
    try:
        result = editor_assistant_summary.summarize(
            svc,
            user_id=user_id,
            working_copy_id=working_copy_id,
            markdown=body.markdown,
            base_revision=body.base_revision,
            message=body.message,
            history=[turn.model_dump() for turn in body.history],
        )
    except ArtifactError as exc:
        turn_id = exc.extra.get("turn_id")
        if turn_id:
            _audit(user_id, working_copy_id, "summary", False, str(turn_id), exc.code, getattr(exc, "model", None))
        raise HTTPException(status_code=exc.status, detail=exc.as_dict()) from exc
    _audit(
        user_id,
        working_copy_id,
        "summary",
        False,
        result["turn_id"],
        "proposal" if result["summary"] else "reply",
        result["model"],
    )
    return result


@router.post("/{working_copy_id}/assist/diagram", response_model=DiagramTurnOut)
def assist_diagram(
    working_copy_id: str,
    body: DiagramRequest,
    who: tuple[Any, str] = Depends(_person),
    svc: WorkingCopies = Depends(_wc),
) -> dict:
    """Ask the editor assistant to draw a diagram to insert into the document.

    The request, the selected text if any, and up to 2000 characters of nearby
    text are sent to the configured model. The drawing it returns is checked
    on the server against a strict allowlist and rebuilt from the parsed tree,
    never passed through. Nothing is written: the figure comes back for the
    person to accept in the editor.
    The request is held against the person's daily limit like any assistant turn.
    """
    _user, user_id = who
    try:
        result = editor_assistant_diagram.generate(
            svc,
            user_id=user_id,
            working_copy_id=working_copy_id,
            base_revision=body.base_revision,
            instruction=body.instruction,
            selection_markdown=body.selection_markdown,
            context_markdown=body.context_markdown,
        )
    except ArtifactError as exc:
        turn_id = exc.extra.get("turn_id")
        if turn_id:
            _audit(user_id, working_copy_id, "diagram", False, str(turn_id), exc.code, getattr(exc, "model", None))
        raise HTTPException(status_code=exc.status, detail=exc.as_dict()) from exc
    _audit(
        user_id,
        working_copy_id,
        "diagram",
        False,
        result["turn_id"],
        "proposal" if result["figure_html"] else "reply",
        result["model"],
    )
    return result


@router.post("/{working_copy_id}/assist/message", response_model=MessageTurnOut)
def assist_message(
    working_copy_id: str,
    body: MessageRequest,
    who: tuple[Any, str] = Depends(_person),
    svc: WorkingCopies = Depends(_wc),
) -> dict:
    """Send what the person typed in the composer and let Agnes decide what to do with it.

    The message, the text of the whole document without code, diagrams, link
    targets and image contents, and the selection if any are sent to the
    configured model. The answer is a reply, a rewrite of the selection, new
    text to insert, or a diagram. Nothing is written: the proposal comes back
    for the person to accept in the editor. A diagram costs a second turn.
    Held against the person's daily limit like any assistant turn.
    """
    _user, user_id = who
    try:
        result = editor_assistant_message.route(
            svc,
            user_id=user_id,
            working_copy_id=working_copy_id,
            base_revision=body.base_revision,
            message=body.message,
            selection_markdown=body.selection.markdown if body.selection else None,
            selection_context=body.selection.context if body.selection else "",
            document_markdown=body.document_snapshot.markdown,
            excluded=list(body.document_snapshot.excluded),
            anchor_kind=body.anchor_kind,
            history=[turn.model_dump() for turn in body.history],
            summary_history=[turn.model_dump() for turn in body.summary_history],
            nearby_context=body.nearby_context,
        )
    except ArtifactError as exc:
        turn_id = exc.extra.get("turn_id")
        routing_turn = exc.extra.get("routing_turn_id")
        if getattr(exc, "fast", False):
            if turn_id:
                _audit(
                    user_id,
                    working_copy_id,
                    "diagram",
                    False,
                    str(turn_id),
                    exc.code,
                    getattr(exc, "model", None),
                    "fast",
                )
        elif routing_turn:
            _audit(user_id, working_copy_id, "message", False, str(routing_turn), "routed", None, "diagram")
            if turn_id:
                _audit(
                    user_id,
                    working_copy_id,
                    "diagram",
                    False,
                    str(turn_id),
                    exc.code,
                    getattr(exc, "model", None),
                    routing_turn_id=str(routing_turn),
                )
        elif turn_id:
            _audit(user_id, working_copy_id, "message", False, str(turn_id), exc.code, getattr(exc, "model", None))
        raise HTTPException(status_code=exc.status, detail=exc.as_dict()) from exc
    kind = result["kind"]
    if kind == "diagram" and result["routing_turn_id"] is None:
        _audit(
            user_id,
            working_copy_id,
            "diagram",
            False,
            result["turn_id"],
            "proposal" if result["figure_html"] else "reply",
            result["model"],
            "fast",
        )
    elif kind == "diagram":
        _audit(user_id, working_copy_id, "message", False, result["routing_turn_id"], "routed", None, "diagram")
        _audit(
            user_id,
            working_copy_id,
            "diagram",
            False,
            result["turn_id"],
            "proposal" if result["figure_html"] else "reply",
            result["model"],
            routing_turn_id=result["routing_turn_id"],
        )
    else:
        _audit(
            user_id,
            working_copy_id,
            "message",
            False,
            result["turn_id"],
            "reply" if kind == "reply" else "proposal",
            result["model"],
            kind,
        )
    return result


class AssistOutcomeRequest(BaseModel):
    outcome: Literal["accepted", "rejected"] = Field(
        description="What the person did with the proposal. The first outcome sent for a turn wins."
    )


@router.post("/{working_copy_id}/assist/{turn_id}/outcome", status_code=204, response_class=Response)
def record_assist_outcome(
    working_copy_id: str,
    turn_id: str,
    body: AssistOutcomeRequest,
    who: tuple[Any, str] = Depends(_person),
    svc: WorkingCopies = Depends(_wc),
) -> Response:
    """Record whether the person accepted or rejected an assistant proposal.

    Measurement only: the first outcome of a turn wins and later calls change
    nothing. The turn must be the caller's, belong to this working copy and
    have produced a proposal.
    """
    _user, user_id = who

    column = {"recorded": "success", "unchanged": "success", "refused": "denied", "failed": "error"}

    def audit(result: str, code: str | None = None) -> None:
        params: dict[str, Any] = {"turn_id": turn_id, "outcome": body.outcome, "result": result}
        if code:
            params["code"] = code
        log_safe(
            user_id=user_id,
            action="artifact.working_copy.assist_outcome",
            resource=working_copy_id,
            params=params,
            result=column[result],
        )

    try:
        recorded = editor_assistant.record_outcome(
            svc, user_id=user_id, working_copy_id=working_copy_id, turn_id=turn_id, outcome=body.outcome
        )
    except ArtifactError as exc:
        audit("refused", exc.code)
        raise HTTPException(status_code=exc.status, detail=exc.as_dict()) from exc
    except Exception as exc:
        logger.warning("editor assistant: outcome of %s not recorded", turn_id, exc_info=True)
        audit("failed", "outcome_not_recorded")
        raise HTTPException(status_code=500, detail={"code": "outcome_not_recorded"}) from exc
    audit("recorded" if recorded else "unchanged")
    return Response(status_code=204)
