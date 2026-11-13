from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from app.auth.dependencies import get_current_user, is_mcp_connector_credential
from app.auth.session_binding import request_chat_session_id
from app.auth.session_principal import ChannelPrincipal, DataAppViewerPrincipal
from app.cursor import MAX_OFFSET
from src.knowledge_repository import search as kr_search
from src.knowledge_repository import shared
from src.knowledge_repository.identity import is_own_person
from src.source_access.principal import is_view_as, resolve_passthrough_human
from src.source_access.refusals import SourceAccessRefusal
from src.source_access.session_audience import may_read_shared, session_not_private_for_shared_read

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/me/shared-knowledge", tags=["shared-knowledge"])

_DISABLED = {
    "code": "knowledge_repository_sharing_disabled",
    "message": "Shared Areas are not turned on on this instance (knowledge_repository_sharing switch)",
}
_NOTHING = {"code": shared.OWNER_NOT_FOUND, "message": "Nobody shares notes with you here"}


class SharedCaller(BaseModel):
    user_id: str
    session_id: str | None = None
    surface: str


class SharedFolder(BaseModel):
    folder: str
    notes: int
    shared_with: list[str]
    origin_label: str


class SharedOwner(BaseModel):
    owner_email: str
    owner_name: str
    notes: int
    folders: list[SharedFolder]


class SharedWithMeResponse(BaseModel):
    """The people whose Personal Knowledge Repositories share notes with you, the folders those notes sit in and how many there are. Never a note that is not shared with you."""

    source: str
    scope: str
    origin: str
    owners: list[SharedOwner]


class SharedSearchHit(BaseModel):
    path: str
    title: str | None = None
    section: str | None = None
    snippet: str
    type: str | None = None
    kind: str | None = None
    commit: str | None = None
    score: float
    origin: str
    origin_label: str
    owner_email: str
    owner_name: str
    shared_with: list[str]


class SharedSearchResponse(BaseModel):
    """Notes shared with you that match the query, best first, each labelled with whose repository it is and who else it is shared with."""

    source: str
    scope: str
    query: str
    retrieval_mode: str
    confidence: str
    index_pending: bool = False
    results: list[SharedSearchHit]


class SharedFileResponse(BaseModel):
    """One note shared with you, at its owner's latest commit, 20,000 characters from `offset`. Links to notes you cannot see show their text only."""

    path: str
    title: str | None = None
    commit: str | None = None
    frontmatter: dict[str, Any]
    offset: int
    text: str
    next_offset: int | None = None
    total_chars: int
    origin: str
    origin_label: str
    owner_email: str
    owner_name: str
    shared_with: list[str]


def _surface(request: Request, user: object, session_id: str | None) -> str:
    from src.audit_helpers import client_kind_from_user

    if session_id:
        return "chat"
    if request.headers.get("X-Agnes-Client") == "mcp":
        return "mcp"
    return client_kind_from_user(user)


def shared_caller(request: Request, user=Depends(get_current_user)) -> SharedCaller:
    if not shared.enabled():
        raise HTTPException(status_code=404, detail=_DISABLED)
    from src.repositories import knowledge_repository_index_repo

    knowledge_repository_index_repo()
    if (
        isinstance(user, DataAppViewerPrincipal | ChannelPrincipal)
        or is_mcp_connector_credential(request)
        or is_view_as(user)
    ):
        raise HTTPException(status_code=404, detail=_NOTHING)
    session_id = request_chat_session_id(request, user)
    if not session_id:
        if not is_own_person(user, getattr(request.state, "token_payload", None)):
            raise HTTPException(status_code=404, detail=_NOTHING)
        return SharedCaller(user_id=str(user["id"]), surface=_surface(request, user, None))
    try:
        person = resolve_passthrough_human(user)
    except SourceAccessRefusal:
        raise session_not_private_for_shared_read(session_id, None) from None
    if not may_read_shared(session_id, person.user_id):
        raise session_not_private_for_shared_read(session_id, person.user_id)
    return SharedCaller(user_id=person.user_id, session_id=session_id, surface="chat")


def caller_has_shared_notes(token: str) -> bool:
    try:
        if not shared.enabled() or not token:
            return False
        from app.auth.jwt import verify_token
        from app.auth.pat_resolver import resolve_token_to_user

        payload = verify_token(token) or {}
        if payload.get("typ") == "session" and payload.get("scope") == "mcp-oauth" and "chat_session_id" not in payload:
            return False
        user, _ = resolve_token_to_user(None, token)
        if user is None or isinstance(user, DataAppViewerPrincipal | ChannelPrincipal) or is_view_as(user):
            return False
        session_id = (
            getattr(user, "session_id", None)
            or payload.get("chat_session_id")
            or payload.get("driving_chat_session_id")
        )
        if not session_id:
            return is_own_person(user, payload) and shared.has_shared_notes(str(user["id"]))
        person = resolve_passthrough_human(user)
        return may_read_shared(str(session_id), person.user_id) and shared.has_shared_notes(person.user_id)
    except Exception:
        logger.exception("could not decide whether to list the shared-with-me tools; hiding them")
        return False


def _read_error(exc: kr_search.RepositoryReadError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"code": exc.code, "message": exc.message, **exc.extra})


@router.get("", response_model=SharedWithMeResponse)
def shared_with_me(
    owner: str | None = Query(None, max_length=320, description="Only this person: their email or user id"),
    caller: SharedCaller = Depends(shared_caller),
) -> SharedWithMeResponse:
    """The people who share notes of their Personal Knowledge Repository with you, and the folders and counts of what they share.

    Only you, on your own token or in a conversation that is yours alone (your own agent or none, nobody
    else in it, not a Slack direct message). The first answer that lists something makes that conversation
    private to you; anywhere else the answer is `403 session_not_private` and nothing is marked. A person
    who shares nothing with you answers `404 owner_not_found`, exactly like someone unknown.
    """
    try:
        found = shared.list_shared(caller.user_id, owner=owner, session_id=caller.session_id, surface=caller.surface)
    except kr_search.RepositoryReadError as exc:
        raise _read_error(exc) from exc
    return SharedWithMeResponse(**found)


@router.get("/search", response_model=SharedSearchResponse)
def search_shared_with_me(
    q: str = Query(..., min_length=1, max_length=2000, description="Words to look for"),
    owner: str | None = Query(None, max_length=320, description="Only notes this person shares: email or user id"),
    path_prefix: str | None = Query(
        None, max_length=1024, description="Only notes under this folder, such as knowledge-base/projects/"
    ),
    k: int = Query(10, ge=1, le=kr_search.MAX_K, description="How many excerpts to return, best first"),
    caller: SharedCaller = Depends(shared_caller),
) -> SharedSearchResponse:
    """Search the notes other people share with you from their Personal Knowledge Repositories.

    The same rule as listing them: only you, on your own token or in a conversation that is yours alone,
    which the first hit makes private. Every hit is labelled `<owner>'s repository, shared with you` and
    names the others it is shared with. Links in a snippet to notes you cannot see show their text only.
    Which notes you were shown is recorded for the owner, never what you searched for.
    """
    try:
        found = shared.search_shared(
            caller.user_id,
            q,
            owner=owner,
            path_prefix=path_prefix,
            k=k,
            session_id=caller.session_id,
            surface=caller.surface,
        )
    except kr_search.RepositoryReadError as exc:
        raise _read_error(exc) from exc
    return SharedSearchResponse(**found)


@router.get("/{owner}/files/{path:path}", response_model=SharedFileResponse)
def read_shared_with_me(
    owner: str,
    path: str,
    offset: int = Query(
        0, ge=0, le=MAX_OFFSET, description="Character offset of the page to read; use next_offset to continue"
    ),
    caller: SharedCaller = Depends(shared_caller),
) -> SharedFileResponse:
    """Read one note another person shares with you, 20,000 characters at a time.

    `owner` is their email or user id, `path` the note's path as search returns it, or a link to it as a note
    shows it (`design`, `design.md`, `sub/notes.md`), which opens the one note shared with you that it names.
    A name that matches more than one note shared with you answers `409 ambiguous_name`, its `candidates`
    the full paths of those notes. A note that is not shared with you answers `404 file_not_found`, whether or not it exists. Your read
    is recorded for the owner.
    """
    try:
        found = shared.read_shared(
            caller.user_id, owner, path, offset=offset, session_id=caller.session_id, surface=caller.surface
        )
    except kr_search.RepositoryReadError as exc:
        raise _read_error(exc) from exc
    return SharedFileResponse(**found)
