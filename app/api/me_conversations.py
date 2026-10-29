from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from app.auth.access import can_access
from app.auth.dependencies import (
    get_current_user,
    is_mcp_connector_credential,
    is_person_token_payload,
    require_session_or_user_pat,
)
from app.auth.session_binding import request_chat_session_id
from app.auth.session_principal import DataAppViewerPrincipal
from app.chat import user_memory
from app.chat.types import Surface
from app.resource_types import ResourceType
from src.repositories import agents_repo, chat_session_repo, past_conversations_repo
from src.source_access.principal import resolve_passthrough_human
from src.source_access.refusals import SourceAccessRefusal
from src.source_access.session_origin import assert_session_reads_as_person, effective_origin

router = APIRouter(prefix="/api/me/conversations", tags=["me-conversations"])

_session_or_user_pat = require_session_or_user_pat(allow_stack_surface=True)

MAX_TURN_CHARS = 1500

_NOT_A_PERSON = (
    "Past conversations are searched only for the person who asks, from their own plain web chat or "
    "their own token. A shared conversation, a channel or Slack conversation, a scheduled or "
    "agent-API run, a conversation with an agent, an agent's own token, a connector token, a data app "
    "and viewing Agnes as someone else cannot search them."
)
_NO_CHAT = "You have no chat access, so there are no earlier conversations to search."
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


def _not_a_person() -> HTTPException:
    return HTTPException(status_code=403, detail={"code": "not_a_person", "message": _NOT_A_PERSON})


def _same_person(a: str | None, b: str | None) -> bool:
    return bool(a) and bool(b) and a.strip().lower() == b.strip().lower()


def _asking_person(request: Request, user: object) -> tuple[str, str]:
    if isinstance(user, DataAppViewerPrincipal) or is_mcp_connector_credential(request):
        raise _not_a_person()
    payload = getattr(request.state, "token_payload", None) or {}
    if not request_chat_session_id(request, user) and not is_person_token_payload(payload):
        raise _not_a_person()
    try:
        _session_or_user_pat(request, user)
        human = resolve_passthrough_human(user)
        assert_session_reads_as_person(request, user)
    except (HTTPException, SourceAccessRefusal):
        raise _not_a_person() from None
    return human.user_id, human.email


def _calling_conversation(request: Request, user: object, user_id: str, email: str) -> tuple[str | None, bool, bool]:
    current = request_chat_session_id(request, user)
    if not current:
        return None, False, False
    session = chat_session_repo().get_session(current)
    if (
        session is None
        or not _same_person(session.user_email, email)
        or getattr(session, "surface", None) != Surface.WEB
        or effective_origin(session) != "session"
    ):
        raise _not_a_person()
    agent_id = getattr(session, "agent_id", None)
    agent = agents_repo().get_by_id(agent_id) if agent_id else None
    if not user_memory.session_agent_in_scope(session, agent, user_id):
        raise _not_a_person()
    if getattr(session, "memory_off", False):
        raise HTTPException(status_code=403, detail={"code": "memory_off_for_session", "message": _MEMORY_OFF})
    return (
        current,
        getattr(session, "private_since", None) is not None,
        getattr(session, "knowledge_repository_touched_at", None) is not None,
    )


@router.get("/search", response_model=PastConversationSearchOut)
def search_past_conversations(
    request: Request,
    q: str = Query(..., min_length=1, max_length=2000, description="Words to look for, at most 2,000 characters"),
    k: int = Query(8, ge=1, le=25, description="How many turns to return, best match first"),
    user=Depends(get_current_user),
) -> PastConversationSearchOut:
    """Search the asking person's own earlier web chat conversations by keyword (BM25).

    Searched: the person's own plain web chats, the ones with their default agent. Never another
    person's, never a shared conversation, a Slack, channel or agent-API conversation, a
    conversation with any other agent, a conversation started without memory or archived, the
    conversation the call comes from, or a conversation that became private by reading data as the
    person, unless the call comes from one of their own private conversations. Only the person's
    most recent 5,000 turns are searched, and only the first 20,000 characters of each. Each result
    is one turn, user or assistant, with its conversation id and time; long turns are shortened to
    their first 1,500 characters.

    The call must come from the person alone: their own session or personal access token, or their
    own plain web chat. Anything else is `not_a_person`: a shared conversation, a channel or Slack
    conversation, a scheduled or agent-API run, a conversation with any other agent, an agent's own
    token, a connector token, a data app or viewing Agnes as someone else. `chat_not_granted` when
    the person has no chat access. The search follows the person's memory settings:
    `memory_unavailable` while the instance has personal memory off, `memory_off_for_user` when the
    person chose Don't remember, and `memory_off_for_session` from a conversation started without
    memory.
    """
    if not user_memory.chat_user_memory_available():
        raise HTTPException(status_code=404, detail={"code": "memory_unavailable", "message": _MEMORY_UNAVAILABLE})
    user_id, email = _asking_person(request, user)
    if not can_access(user_id, ResourceType.CHAT.value, "chat", None):
        raise HTTPException(status_code=403, detail={"code": "chat_not_granted", "message": _NO_CHAT})
    if user_memory.personal_mode(user_id) == "off":
        raise HTTPException(status_code=403, detail={"code": "memory_off_for_user", "message": _DONT_REMEMBER})
    current, from_private, from_repository = _calling_conversation(request, user, user_id, email)
    found = past_conversations_repo().search(
        email,
        user_id,
        q,
        k=k,
        exclude_conversation_id=current,
        include_private=from_private,
        include_repository=from_repository,
    )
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
