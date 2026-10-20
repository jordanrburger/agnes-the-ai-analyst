from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from app.auth.dependencies import get_current_user
from app.auth.session_binding import request_chat_session_id
from app.auth.session_principal import DataAppViewerPrincipal
from app.chat import user_memory
from src.repositories import chat_session_repo, past_conversations_repo
from src.source_access.principal import resolve_passthrough_human
from src.source_access.refusals import SourceAccessRefusal

router = APIRouter(prefix="/api/me/conversations", tags=["me-conversations"])

MAX_TURN_CHARS = 1500

_NOT_A_PERSON = (
    "Past conversations are searched only for the person who asks: from your own chat, your own "
    "token or your own run of an agent. A shared conversation, a channel, an agent's own token, a "
    "data app and viewing Agnes as someone else cannot search them."
)
_MEMORY_UNAVAILABLE = "Personal memory is not turned on on this instance, so earlier conversations are not searched."
_DONT_REMEMBER = (
    "You chose Don't remember on your memory settings, so earlier conversations are not searched either."
)
_MEMORY_OFF = (
    "This conversation was started without memory, so it does not search earlier conversations either."
)
_EMPTY_HINT = (
    "Nothing in your earlier web chat conversations matched. Matching is on whole words, so try "
    "other words the person would have used; conversations started without memory are not searched."
)


class PastTurnOut(BaseModel):
    conversation_id: str
    conversation_title: str | None = None
    message_id: str
    role: str
    created_at: datetime
    text: str
    truncated: bool
    score: float


class PastConversationSearchOut(BaseModel):
    source: str = "server"
    scope: str = "your_web_chats"
    query: str
    results: list[PastTurnOut]
    searched_conversations: int
    searched_turns: int
    hint: str | None = None


def _asking_person(user: object) -> tuple[str, str]:
    if isinstance(user, DataAppViewerPrincipal):
        raise HTTPException(status_code=403, detail={"code": "not_a_person", "message": _NOT_A_PERSON})
    try:
        human = resolve_passthrough_human(user)
    except SourceAccessRefusal:
        raise HTTPException(status_code=403, detail={"code": "not_a_person", "message": _NOT_A_PERSON}) from None
    return human.user_id, human.email


@router.get("/search", response_model=PastConversationSearchOut)
def search_past_conversations(
    request: Request,
    q: str = Query(..., min_length=1, max_length=2000, description="Words to look for, at most 2,000 characters"),
    k: int = Query(8, ge=1, le=25, description="How many turns to return, best match first"),
    user=Depends(get_current_user),
) -> PastConversationSearchOut:
    """Search the asking person's own earlier web chat conversations by keyword (BM25).

    Only conversations the person typed in are searched: their own web chats, and shared
    conversations they still take part in and wrote in. Never another person's, never a Slack,
    channel or agent-API conversation, never a conversation started without memory, and never the
    conversation the call comes from. Each result is one turn, user or assistant, with its
    conversation id and time; long turns are shortened to their first 1,500 characters.

    The search follows the person's memory settings: `memory_unavailable` while the instance has
    personal memory off, `memory_off_for_user` when the person chose Don't remember, and
    `memory_off_for_session` from a conversation started without memory.
    """
    if not user_memory.chat_user_memory_available():
        raise HTTPException(status_code=404, detail={"code": "memory_unavailable", "message": _MEMORY_UNAVAILABLE})
    user_id, email = _asking_person(user)
    if user_memory.personal_mode(user_id) == "off":
        raise HTTPException(status_code=403, detail={"code": "memory_off_for_user", "message": _DONT_REMEMBER})
    current = request_chat_session_id(request, user)
    if current:
        session = chat_session_repo().get_session(current)
        if session is not None and getattr(session, "memory_off", False):
            raise HTTPException(status_code=403, detail={"code": "memory_off_for_session", "message": _MEMORY_OFF})
    found = past_conversations_repo().search(email, q, k=k, exclude_conversation_id=current)
    results = [
        PastTurnOut(
            conversation_id=turn.conversation_id,
            conversation_title=turn.conversation_title,
            message_id=turn.message_id,
            role=turn.role,
            created_at=turn.created_at,
            text=turn.text[:MAX_TURN_CHARS],
            truncated=len(turn.text) > MAX_TURN_CHARS,
            score=turn.score,
        )
        for turn in found.turns
    ]
    return PastConversationSearchOut(
        query=q,
        results=results,
        searched_conversations=found.searched_conversations,
        searched_turns=found.searched_turns,
        hint=None if results else _EMPTY_HINT,
    )
