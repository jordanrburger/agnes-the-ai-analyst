from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api.knowledge_repository import repository_content_reader
from app.api.shared_knowledge import _surface
from app.auth.dependencies import get_current_user
from app.auth.session_binding import request_chat_session_id
from app.auth.session_principal import ChannelPrincipal
from app.instance_config import with_brand_deep
from src.audit_helpers import log_safe
from src.knowledge_repository import owner_shares, shared
from src.knowledge_repository.identity import is_own_person
from src.knowledge_repository.reader import RepositoryReader

router = APIRouter(prefix="/api/v1/me/knowledge-repository", tags=["knowledge-repository"])

_DISABLED = {
    "code": "knowledge_repository_sharing_disabled",
    "message": "Shared Areas are not turned on on this instance (knowledge_repository_sharing switch)",
}
_NOT_FOUND = {"code": "knowledge_repository_not_found", "message": "You have no Personal Knowledge Repository"}
_WIDEN = {
    "code": owner_shares.SHARE_WIDEN,
    "message": "{brand} can only stop a share. Share a folder or a note, or add a person, with scoutctl kb share "
    "in your vault",
}


class ShareOwner(BaseModel):
    user_id: str
    session_id: str | None = None
    surface: str
    credential: str


class GroupMember(BaseModel):
    name: str
    email: str


class SharePrincipal(BaseModel):
    principal: str
    kind: Literal["person", "group", "other"]
    name: str | None = None
    email: str | None = None
    known: bool
    members: list[GroupMember] | None = None


class ShareStop(BaseModel):
    stop_id: str
    glob: str
    principal: str | None = None
    surface: str
    write_back: Literal["pending", "written", "not_mirrored", "not_requested", "skipped"]
    written_sha: str | None = None
    created_at: datetime
    cleared_at: datetime | None = None


class Share(BaseModel):
    glob: str
    kind: Literal["folder", "note"]
    notes: int
    private_excluded: int
    principals: list[SharePrincipal]
    stops: list[ShareStop]


class SharesResponse(BaseModel):
    """What you share from your Personal Knowledge Repository, read from its latest commit: each folder or note, the people and groups it names (groups with their current members), how many notes it shares and how many under it are left out as private, and the stops you made in Agnes. A stop stays in force until you share again with scoutctl kb share; `stops_not_listed` holds stops whose glob the vault no longer lists, and `cleared_stops` those cleared in the last 30 days, with `cleared_at`."""

    federation_enabled: bool
    head: str | None = None
    mirrors_config: bool
    pending_server_commits: int
    shares: list[Share]
    stops_not_listed: list[ShareStop] = []
    cleared_stops: list[ShareStop] = []


class ShareRead(BaseModel):
    at: datetime
    reader_name: str
    reader_email: str
    surface: str
    path: str
    how: Literal["read", "shown_in_search"]
    admitted_by: str | None = None
    commit: str | None = None
    joined_after_share: bool


class ShareReadsResponse(BaseModel):
    """Who was shown which of your shared notes, when and through which surface, newest first: read in full, or shown as a snippet in a search result. Never what they searched for."""

    reads: list[ShareRead]
    truncated: bool
    next_cursor: str | None = None


class ShareStopRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    glob: str = Field(min_length=1, max_length=1024)
    person: str | None = Field(default=None, max_length=320)
    write_back: bool = True


class ShareStopResponse(BaseModel):
    """The stop now in force. Every read from now on leaves the share out for the people it names, before any sync."""

    stop: ShareStop
    created: bool


class ClearStopRequest(BaseModel):
    stop_id: str = Field(min_length=1, max_length=64)


class ClearStopResponse(BaseModel):
    """The stop you cleared. What your vault shares applies again from the next read."""

    stop: ShareStop


def _enabled() -> None:
    if not shared.enabled():
        raise HTTPException(status_code=404, detail=_DISABLED)
    from src.repositories import knowledge_repository_share_stops_repo

    knowledge_repository_share_stops_repo()


def share_owner(request: Request, user=Depends(get_current_user)) -> ShareOwner:
    _enabled()
    if isinstance(user, ChannelPrincipal):
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    reader: RepositoryReader = repository_content_reader(request, user)
    session_id = reader.session_id
    return ShareOwner(
        user_id=str(reader.user_id),
        session_id=session_id,
        surface="chat" if session_id else _surface(request, user, None),
        credential=_credential(request, session_id),
    )


def _credential(request: Request, session_id: str | None) -> str:
    if session_id:
        return "chat_session"
    payload = getattr(request.state, "token_payload", None) or {}
    kind = str(payload.get("typ") or "session")
    return "mcp" if request.headers.get("X-Agnes-Client") == "mcp" else kind


def keyboard_owner(request: Request, user=Depends(get_current_user)) -> ShareOwner:
    _enabled()
    from src.knowledge_repository import service

    payload = getattr(request.state, "token_payload", None)
    if (
        isinstance(user, ChannelPrincipal)
        or request_chat_session_id(request, user)
        or request.headers.get("X-Agnes-Client") == "mcp"
        or not is_own_person(user, payload)
        or not _bearer_pat(request, payload)
    ):
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    user_id = str(user["id"])
    if service.own(user_id) is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return ShareOwner(user_id=user_id, surface=_surface(request, user, None), credential=_credential(request, None))


def _bearer_pat(request: Request, payload: dict | None) -> bool:
    header = request.headers.get("Authorization") or ""
    return payload is not None and payload.get("typ") == "pat" and header[:7].lower() == "bearer "


def _refusal(exc: owner_shares.ShareRefusal) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"code": exc.code, "message": exc.message})


@router.get("/shares", response_model=SharesResponse)
def my_shares(owner: ShareOwner = Depends(share_owner)) -> SharesResponse:
    """What you share from your own Personal Knowledge Repository, and with whom.

    Only you: on your own token or browser session, or in a conversation that is yours alone, which this
    makes private. Read from the privacy policy and labels of your repository's latest commit. Each share
    lists its stops; a stop made in Agnes stays in force, even though your vault still lists the share,
    until you share it again with `scoutctl kb share` at your keyboard. `pending_server_commits` counts
    the commits Agnes made on top of your latest push, which your Scout pulls before it writes.
    """
    found = owner_shares.current_shares(owner.user_id)
    return SharesResponse(**found, pending_server_commits=owner_shares.pending_server_commits(owner.user_id))


@router.get("/share-reads", response_model=ShareReadsResponse)
def my_share_reads(
    since: datetime | None = Query(None, description="Only reads at or after this time (ISO 8601)"),
    cursor: str | None = Query(None, max_length=200, description="The next_cursor of the previous page, to page back"),
    person: str | None = Query(None, max_length=320, description="Only this reader, by email or user id"),
    limit: int = Query(100, ge=1, le=owner_shares.MAX_READS, description="How many audit rows to read, newest first"),
    owner: ShareOwner = Depends(share_owner),
) -> ShareReadsResponse:
    """Who was shown which of your shared notes, when, and through which surface.

    Each row is one note: `read` when it was opened, `shown_in_search` when its snippet was in a search
    result. What the reader searched for is never shown. `joined_after_share` marks a read admitted through
    a group the reader joined after you shared with that group. Only you, as for `GET /shares`.
    """
    try:
        found = owner_shares.share_reads(owner.user_id, since=since, cursor=cursor, person=person, limit=limit)
    except owner_shares.ShareRefusal as exc:
        raise _refusal(exc) from exc
    return ShareReadsResponse(**found)


@router.post("/shares/stop", response_model=ShareStopResponse, status_code=201)
def my_share_stop(body: ShareStopRequest, owner: ShareOwner = Depends(share_owner)) -> ShareStopResponse:
    """Stop a share, or stop it for one person or group, from the next read on, before any sync.

    `glob` is a share exactly as `GET /shares` lists it; `person` is an email the share admits (directly or through a group it names) or a `group:<id>` it names.
    Without `person` nobody reads the share any more. Agnes only narrows: a body that would add a folder,
    a person or a wider scope answers `422 share_widen_in_vault_only`, and anything `GET /shares` does not
    list answers `404 share_not_found`. When your vault carries `scout-config.yaml`, Agnes also writes the
    narrowing into its `privacy:` block in a commit of its own (`write_back: false` leaves the vault to you).
    Only you, as for `GET /shares`.
    """
    if body.model_extra:
        raise HTTPException(status_code=422, detail=with_brand_deep(_WIDEN))
    try:
        stopped, created = owner_shares.stop(
            owner.user_id,
            glob=body.glob,
            person=body.person,
            write_back=body.write_back,
            surface=owner.surface,
        )
    except owner_shares.ShareRefusal as exc:
        raise _refusal(exc) from exc
    log_safe(
        user_id=owner.user_id,
        action="knowledge_repository.share_stopped",
        resource=f"knowledge_repository:{owner.user_id}",
        params={
            "stop_id": stopped["stop_id"],
            "glob": stopped["glob"],
            "principal": stopped["principal"],
            "surface": owner.surface,
            "credential": owner.credential,
            "session_id": owner.session_id,
            "write_back": stopped["write_back"],
            "created": created,
        },
        result="success",
    )
    return ShareStopResponse(stop=ShareStop(**stopped), created=created)


@router.post("/shares/clear-stop", response_model=ClearStopResponse)
def clear_share_stop(body: ClearStopRequest, owner: ShareOwner = Depends(keyboard_owner)) -> ClearStopResponse:
    """Clear one stop, so what your vault shares applies again from the next read.

    This widens what is shared, so Agnes never offers it: `scoutctl kb share` calls it when you share
    again at your keyboard. Only your own personal access token sent as a bearer, outside any
    conversation; a browser session, an agent's token, a chat session, a connector and an admin viewing as
    you get `404`.
    """
    try:
        cleared = owner_shares.clear_stop(owner.user_id, body.stop_id)
    except owner_shares.ShareRefusal as exc:
        raise _refusal(exc) from exc
    log_safe(
        user_id=owner.user_id,
        action="knowledge_repository.share_stop_cleared",
        resource=f"knowledge_repository:{owner.user_id}",
        params={
            "stop_id": cleared["stop_id"],
            "glob": cleared["glob"],
            "principal": cleared["principal"],
            "surface": owner.surface,
            "credential": owner.credential,
        },
        result="success",
    )
    return ClearStopResponse(stop=ShareStop(**cleared))
