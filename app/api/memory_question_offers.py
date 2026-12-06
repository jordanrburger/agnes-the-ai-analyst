from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.auth.access import require_chat_access
from app.auth.dependencies import require_person_credential
from src.audit_helpers import log_safe
from src.corporate_memory.open_questions import OpenQuestionError
from src.corporate_memory.question_asks import (
    ANSWER_MAX,
    Offer,
    answer_ask,
    decline_ask,
    offer_after_turn,
    offer_for_chat,
    offers_on,
)

router = APIRouter(tags=["memory"])

WEB_ORIGIN = "session"


class QuestionOfferOut(BaseModel):
    """An open knowledge question offered under a finished answer. Only the question's text is shown, never who
    asked it or where."""

    ask_id: str
    question: str
    turn_id: str | None = Field(None, description="The turn the offer was made after.")
    outcome: Literal["answered", "not_me", "dismissed", "expired"] | None = None


class QuestionOfferEnvelope(BaseModel):
    offer: QuestionOfferOut | None = None


class QuestionOfferRequest(BaseModel):
    turn_id: str = Field(min_length=1, max_length=128)


class QuestionOfferAnswerIn(BaseModel):
    answer: str = Field(min_length=1, max_length=ANSWER_MAX)


def _out(offer: Offer | None) -> QuestionOfferEnvelope:
    if offer is None:
        return QuestionOfferEnvelope()
    return QuestionOfferEnvelope(
        offer=QuestionOfferOut(
            ask_id=offer.ask_id,
            question=offer.subject,
            turn_id=offer.turn_id,
            outcome=offer.outcome,  # type: ignore[arg-type]
        )
    )


def _require_on() -> None:
    if not offers_on():
        raise HTTPException(status_code=404, detail={"error": "question_offers_disabled"})


def _own_session(request: Request, chat_id: str, user: dict) -> Any:
    from app.chat.types import validate_chat_session_id
    from src.source_access import session_audience

    try:
        validate_chat_session_id(chat_id)
    except ValueError:
        raise HTTPException(status_code=404) from None
    repo = getattr(request.app.state, "chat_repo", None)
    if repo is None:
        raise HTTPException(status_code=404)
    session = repo.get_session(chat_id)
    if (
        session is None
        or session.user_email != user.get("email")
        or session_audience.hidden_under_view_as(session, user)
    ):
        raise HTTPException(status_code=404)
    return repo, session


def _interactive(session: Any) -> bool:
    from src.source_access.session_origin import effective_origin

    surface = getattr(getattr(session, "surface", None), "value", getattr(session, "surface", None))
    return bool(
        surface == "web"
        and effective_origin(session) == WEB_ORIGIN
        and not session.ephemeral
        and not session.archived
        and not session.memory_off
        and session.private_since is None
        and not session.profile
        and not session.delegated_from
        and not session.agent_thread
        and not session.channel_thread_id
    )


def _finished_turn_text(repo: Any, session_id: str, turn_id: str) -> str | None:
    from app.chat.artifact_selection import question_of

    if repo.latest_turn_id(session_id) != turn_id:
        return None
    messages = repo.list_messages_for_turn(session_id, turn_id)
    if not messages or messages[-1].role != "assistant":
        return None
    asked = next((m for m in messages if m.role == "user"), None)
    return question_of(asked.content) if asked is not None and asked.content else None


def _error(exc: OpenQuestionError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"error": exc.code})


@router.get("/api/chat/{chat_id}/question-offer", response_model=QuestionOfferEnvelope)
def get_question_offer(
    chat_id: str,
    request: Request,
    user: dict = Depends(require_person_credential),
    _chat: dict = Depends(require_chat_access),
) -> QuestionOfferEnvelope:
    """The open knowledge question offered in the caller's own conversation, if one was. `offer` is null when none
    was. Needs corporate memory (`corporate_memory_v2`) on and chat user memory available
    (`404 question_offers_disabled` otherwise)."""
    _require_on()
    _own_session(request, chat_id, user)
    return _out(offer_for_chat(chat_id, user))


@router.post("/api/chat/{chat_id}/question-offer", response_model=QuestionOfferEnvelope)
def make_question_offer(
    chat_id: str,
    body: QuestionOfferRequest,
    request: Request,
    user: dict = Depends(require_person_credential),
    _chat: dict = Depends(require_chat_access),
) -> QuestionOfferEnvelope:
    """After a turn finished in the caller's own web conversation, offer one open knowledge question it is on the
    topic of, if any.

    The turn must be the conversation's latest and have ended with an answer. A conversation gets one offer at most;
    asking again returns the same one. Nothing is offered in a conversation that is shared, in a channel, private,
    started without memory, delegated or created by an agent run or an API caller, to a person who turned offers off,
    or past three asks in seven days. A question is offered only to someone it is meant for: not its own askers, inside
    their memory domains, and for a team's question a member of a group one of its askers is in. The question matches
    when the conversation's Conversation Topic is the question's, or its wording is close to the person's message.
    `offer` is null when nothing was offered."""
    _require_on()
    repo, session = _own_session(request, chat_id, user)
    if not _interactive(session):
        return QuestionOfferEnvelope()
    text = _finished_turn_text(repo, chat_id, body.turn_id)
    if text is None:
        return _out(offer_for_chat(chat_id, user))
    offer = offer_after_turn(user, chat_id=chat_id, turn_id=body.turn_id, text=text)
    made = offer is not None and offer.turn_id == body.turn_id and offer.outcome is None
    log_safe(
        user_id=user["id"],
        action="memory.question_offer_requested",
        resource=f"chat_session:{chat_id}",
        params={"offered": made, "ask_id": offer.ask_id if made and offer else None},
        result="success",
    )
    return _out(offer)


@router.post("/api/question-offers/{ask_id}/answer", response_model=QuestionOfferEnvelope)
def answer_question_offer(
    ask_id: str, body: QuestionOfferAnswerIn, user: dict = Depends(require_person_credential)
) -> QuestionOfferEnvelope:
    """Answer an open knowledge question offered to the caller. The answer is recorded as a taught memory signal
    tied to the question and goes through proposal, check and approval; nothing is written to memory here.
    `404 ask_not_found` for an offer that is not the caller's, `409 ask_settled` once it was answered or declined,
    `409 question_decided` when someone else answered the question first."""
    _require_on()
    try:
        offer = answer_ask(ask_id, user=user, answer=body.answer)
    except OpenQuestionError as exc:
        raise _error(exc) from exc
    log_safe(
        user_id=user["id"],
        action="memory.question_offer_answered",
        resource=f"memory_open_question:{offer.question_id}",
        params={"ask_id": ask_id},
        result="success",
    )
    return _out(offer)


@router.post("/api/question-offers/{ask_id}/not-me", response_model=QuestionOfferEnvelope)
def decline_question_offer(ask_id: str, user: dict = Depends(require_person_credential)) -> QuestionOfferEnvelope:
    """Say an offered open knowledge question is not for the caller. It is never offered to them again."""
    _require_on()
    try:
        offer = decline_ask(ask_id, user_id=str(user["id"]))
    except OpenQuestionError as exc:
        raise _error(exc) from exc
    log_safe(
        user_id=user["id"],
        action="memory.question_offer_declined",
        resource=f"memory_open_question:{offer.question_id}",
        params={"ask_id": ask_id},
        result="success",
    )
    return _out(offer)
