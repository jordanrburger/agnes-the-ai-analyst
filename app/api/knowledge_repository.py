from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field

from app.auth.access import require_admin
from app.auth.dependencies import get_current_user, is_mcp_connector_credential
from app.auth.public_url import public_base_url
from app.auth.session_binding import request_chat_session_id
from app.auth.session_principal import DataAppViewerPrincipal
from app.cursor import MAX_OFFSET
from src.audit_helpers import log_safe
from src.knowledge_repository import capture, lease, service, settings
from src.knowledge_repository import paths as kr_paths
from src.knowledge_repository import search as kr_search
from src.knowledge_repository.identity import is_own_person
from src.knowledge_repository.reader import RepositoryReader
from src.source_access.principal import is_view_as, resolve_passthrough_human
from src.source_access.refusals import SourceAccessRefusal
from src.source_access.session_audience import (
    REPOSITORY_HINT,
    claim_private_for_repository,
    may_read_repository,
    repository_reads_private_notes,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/me/knowledge-repository", tags=["knowledge-repository"])
admin_router = APIRouter(prefix="/api/admin", tags=["admin-knowledge-repository"])

_NOT_FOUND = {"code": "knowledge_repository_not_found", "message": "You have no Personal Knowledge Repository"}
_DISABLED = {
    "code": "knowledge_repository_disabled",
    "message": "Personal Knowledge Repositories are not turned on on this instance (knowledge_repository switch)",
}


class RepositoryStatus(BaseModel):
    """Your own Personal Knowledge Repository: where to clone it, its size and its Local-Only Paths. `pending_server_commits` counts the commits Agnes made on top of your latest push (a removed Local-Only Path, a stopped share); pull before you write when it is not zero."""

    exists: bool
    can_create: bool
    clone_url: str
    created_at: datetime | None = None
    head_sha: str | None = None
    size_bytes: int = 0
    last_push_at: datetime | None = None
    local_only_paths: list[str] = []
    always_local_paths: list[str] = list(kr_paths.ALWAYS_LOCAL_PATHS)
    pending_server_commits: int = 0


class LocalOnlyPathsRequest(BaseModel):
    paths: list[str]


class LocalOnlyPathsResponse(BaseModel):
    """The saved list, and the files a server commit removed from the repository's main branch because they now fall under it. Older commits still hold them; only erasing and re-linking the repository removes them from history."""

    local_only_paths: list[str]
    removed_from_head: list[str]


class RepositoryMetadata(BaseModel):
    user_id: str
    created_at: datetime | None = None
    size_bytes: int = 0
    last_push_at: datetime | None = None
    indexed_sha: str | None = None


class RepositoryMetadataList(BaseModel):
    """Counts and sizes of every Personal Knowledge Repository on the instance. Never a path or a file."""

    count: int
    total_size_bytes: int
    repositories: list[RepositoryMetadata]


class LeaseState(BaseModel):
    """The Repository Writer Lease of your own repository: who holds it, until when, and whether pushes need it. Never the lease token."""

    held: bool
    expired: bool = False
    holder_kind: Literal["laptop", "agnes"] | None = None
    holder_ref: str | None = None
    holder_label: str | None = None
    generation: int = 0
    acquired_at: datetime | None = None
    expires_at: datetime | None = None
    enforced: bool = False
    enforced_at: datetime | None = None


class LeaseGrant(LeaseState):
    """The lease you now hold. Send `token` and `generation` with every push, in the X-Agnes-Lease-Token and X-Agnes-Lease-Generation headers, and renew before `expires_at`."""

    token: str
    renewed: bool = False
    took_over: bool = False


class LeaseRequest(BaseModel):
    holder_kind: Literal["laptop", "agnes"] = "laptop"
    holder_ref: str = Field(min_length=1, max_length=200)
    holder_label: str = Field(default="", max_length=200)


class CaptureProgress(BaseModel):
    """How far your Personal Knowledge Repository has been read into your own personal notes: the entity, topic, project and source pages it reads, how many of them are read at their current version, and the notes drawn from them that are saved or wait for you."""

    enabled: bool
    eligible_files: int
    captured_files: int
    remaining_files: int
    active_notes: int
    waiting_notes: int
    queued: bool = False


def own_person(request: Request, user=Depends(get_current_user)) -> dict:
    if not settings.feature_enabled():
        raise HTTPException(status_code=404, detail=_DISABLED)
    payload = getattr(request.state, "token_payload", None)
    if not is_own_person(user, payload):
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return user


def _refusal(exc: service.RepositoryRefusal) -> HTTPException:
    detail: dict = {"code": exc.code, "message": exc.message}
    if isinstance(exc, lease.LeaseHeld):
        detail["holder"] = jsonable_encoder(exc.holder)
    return HTTPException(status_code=exc.status, detail=detail)


def _status(request: Request, user_id: str, row: dict | None) -> RepositoryStatus:
    clone_url = f"{public_base_url(request=request)}/knowledge-repository.git"
    if row is None:
        return RepositoryStatus(exists=False, can_create=settings.in_rollout_audience(user_id), clone_url=clone_url)
    return RepositoryStatus(
        exists=True,
        can_create=False,
        clone_url=clone_url,
        created_at=row["created_at"],
        head_sha=row["head_sha"],
        size_bytes=row["size_bytes"],
        last_push_at=row["last_push_at"],
        local_only_paths=row["local_only_paths"],
        pending_server_commits=_pending_server_commits(user_id),
    )


def _pending_server_commits(user_id: str) -> int:
    from src.knowledge_repository import owner_shares

    try:
        return owner_shares.pending_server_commits(user_id)
    except Exception:
        logger.exception("could not count the server commits on top of the latest push")
        return 0


def _audit(user_id: str, action: str, params: dict, resource_user_id: str | None = None) -> None:
    log_safe(
        user_id=user_id,
        action=action,
        resource=f"knowledge_repository:{resource_user_id or user_id}",
        params=params,
        result="success",
    )


@router.get("", response_model=RepositoryStatus)
def get_own_repository(request: Request, user: dict = Depends(own_person)) -> RepositoryStatus:
    """Your own Personal Knowledge Repository: its clone address, size, last push and Local-Only Paths, or whether you may create one."""
    user_id = str(user["id"])
    return _status(request, user_id, service.own(user_id))


@router.post("", response_model=RepositoryStatus, status_code=201)
def create_own_repository(request: Request, user: dict = Depends(own_person)) -> RepositoryStatus:
    """Create your Personal Knowledge Repository, an empty git repository only you can fetch and push, seeded with the instance's default Local-Only Paths."""
    user_id = str(user["id"])
    try:
        row = service.create(user_id)
    except service.RepositoryRefusal as exc:
        raise _refusal(exc) from exc
    _audit(user_id, "knowledge_repository.created", {"local_only_paths": len(row["local_only_paths"])})
    return _status(request, user_id, row)


@router.delete("", status_code=204)
def delete_own_repository(user: dict = Depends(own_person)) -> Response:
    """Delete your Personal Knowledge Repository for good. The copy on your own computer is not touched."""
    user_id = str(user["id"])
    try:
        erased = service.erase_knowledge_repository(user_id)
    except service.RepositoryRefusal as exc:
        raise _refusal(exc) from exc
    if not erased["erased"]:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    _audit(user_id, "knowledge_repository.deleted", {"size_bytes": erased["size_bytes"]})
    return Response(status_code=204)


@router.put("/local-only-paths", response_model=LocalOnlyPathsResponse)
def set_local_only_paths(body: LocalOnlyPathsRequest, user: dict = Depends(own_person)) -> LocalOnlyPathsResponse:
    """Replace your Local-Only Paths: folders (ending in /) and files that never leave your computer. A push touching one is refused. Files already in the repository that the new list covers are removed from its main branch in a server commit."""
    user_id = str(user["id"])
    try:
        change = service.set_local_only_paths(user_id, list(body.paths))
    except service.RepositoryRefusal as exc:
        raise _refusal(exc) from exc
    _audit(
        user_id,
        "knowledge_repository.local_only_paths_set",
        {"local_only_paths": len(change.local_only_paths), "removed_from_head": len(change.removed_from_head)},
    )
    return LocalOnlyPathsResponse(local_only_paths=change.local_only_paths, removed_from_head=change.removed_from_head)


def _capturing_person(user: dict) -> str:
    from app.chat.session_memory import repository_capture_on

    if not repository_capture_on():
        raise HTTPException(
            status_code=404,
            detail={
                "code": "knowledge_repository_capture_disabled",
                "message": "Notes from Personal Knowledge Repositories are not turned on on this instance "
                "(knowledge_repository_capture switch)",
            },
        )
    user_id = str(user["id"])
    if service.own(user_id) is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return user_id


@router.get("/capture", response_model=CaptureProgress)
def get_capture_progress(user: dict = Depends(own_person)) -> CaptureProgress:
    """How far your repository has been read into your own personal notes, and how many notes drawn from it are saved or wait for you."""
    return CaptureProgress(**capture.progress(_capturing_person(user)))


@router.post("/capture/backfill", response_model=CaptureProgress, status_code=202)
def start_capture_backfill(user: dict = Depends(own_person)) -> CaptureProgress:
    """Start reading the pages of your repository not read yet into your own personal notes, ten pages at a time, through the same checks as after a push. Follow it with `GET /capture`. `409 personal_memory_off` while memory about you is off, `503 capture_backfill_not_queued` when it could not be queued."""
    user_id = _capturing_person(user)
    if not capture.capture_on(user_id):
        raise HTTPException(
            status_code=409,
            detail={"code": "personal_memory_off", "message": "Memory about you is off; turn it on to fill it"},
        )
    started = capture.start_backfill(user_id)
    if not started["queued"]:
        raise HTTPException(
            status_code=503,
            detail={"code": "capture_backfill_not_queued", "message": "The backfill could not be started; try again"},
        )
    _audit(user_id, "knowledge_repository.capture_backfill_started", {"remaining_files": started["remaining_files"]})
    return CaptureProgress(**started)


@router.get("/lease", response_model=LeaseState)
def get_lease(user: dict = Depends(own_person)) -> LeaseState:
    """Who holds the writer lease of your repository, until when, and whether a push without it is refused. Never the token."""
    try:
        return LeaseState(**lease.status(str(user["id"])))
    except service.RepositoryRefusal as exc:
        raise _refusal(exc) from exc


@router.post(
    "/lease",
    response_model=LeaseGrant,
    status_code=201,
    responses={200: {"model": LeaseGrant, "description": "The same holder renewed the lease it already held"}},
)
def acquire_lease(body: LeaseRequest, response: Response, user: dict = Depends(own_person)) -> LeaseGrant:
    """Take the writer lease of your repository for `lease_ttl_minutes`. Granted (`201`) when the lease is free or expired: a new token, and `generation` grows. Renewed (`200`) with a new token when the same `holder_ref` holds it, which ends the old token, so a second process of one holder reuses the first one's token; otherwise `409 repository_lease_held` names the holder. From the first lease on, every push needs the current lease."""
    user_id = str(user["id"])
    try:
        grant = lease.acquire(
            user_id, holder_kind=body.holder_kind, holder_ref=body.holder_ref, holder_label=body.holder_label
        )
    except service.RepositoryRefusal as exc:
        raise _refusal(exc) from exc
    _audit(
        user_id,
        "knowledge_repository.lease_acquired",
        {
            "holder_kind": body.holder_kind,
            "generation": grant.state["generation"],
            "renewed": grant.renewed,
            "took_over": grant.took_over,
        },
    )
    if grant.renewed:
        response.status_code = 200
    return LeaseGrant(**grant.state, token=grant.token, renewed=grant.renewed, took_over=grant.took_over)


@router.post("/lease/renew", response_model=LeaseState)
def renew_lease(
    user: dict = Depends(own_person), token: str | None = Header(default=None, alias=lease.TOKEN_HEADER)
) -> LeaseState:
    """Extend the lease you hold by `lease_ttl_minutes`; send its token in the X-Agnes-Lease-Token header. `409 repository_lease_lost` when it expired, was released or was taken over: acquire it again and fetch before writing."""
    user_id = str(user["id"])
    try:
        state = lease.renew(user_id, token)
    except service.RepositoryRefusal as exc:
        raise _refusal(exc) from exc
    _audit(user_id, "knowledge_repository.lease_renewed", {"generation": state["generation"]})
    return LeaseState(**state)


@router.delete("/lease", status_code=204)
def release_lease(
    user: dict = Depends(own_person),
    token: str | None = Header(default=None, alias=lease.TOKEN_HEADER),
    force: bool = Query(
        default=False, description="Free the lease whoever holds it; the old holder can no longer push"
    ),
) -> Response:
    """Give the lease back; send its token in the X-Agnes-Lease-Token header. With `force=true` you free a wedged lease without its token: `generation` grows, so the old holder can never push again."""
    user_id = str(user["id"])
    try:
        state = lease.release(user_id, token, force=force)
    except service.RepositoryRefusal as exc:
        raise _refusal(exc) from exc
    _audit(user_id, "knowledge_repository.lease_released", {"generation": state["generation"], "force": force})
    return Response(status_code=204)


@admin_router.get("/knowledge-repositories", response_model=RepositoryMetadataList)
def list_repositories(admin: dict = Depends(require_admin)) -> RepositoryMetadataList:
    """Every Personal Knowledge Repository on the instance with its size and last push. Admins never read a repository's content or its paths."""
    from src.repositories import knowledge_repositories_repo

    rows = [
        RepositoryMetadata(**row) for row in knowledge_repositories_repo().metadata(reader=RepositoryReader.metadata())
    ]
    _audit(str(admin["id"]), "knowledge_repository.metadata_read", {"count": len(rows)}, resource_user_id="*")
    return RepositoryMetadataList(
        count=len(rows), total_size_bytes=sum(row.size_bytes for row in rows), repositories=rows
    )


@admin_router.delete("/users/{user_id}/knowledge-repository", status_code=204)
def erase_repository(user_id: str, admin: dict = Depends(require_admin)) -> Response:
    """Erase one person's Personal Knowledge Repository for good, for offboarding or a data-subject request. Erasing never reads it."""
    try:
        erased = service.erase_knowledge_repository(user_id)
    except service.RepositoryRefusal as exc:
        raise _refusal(exc) from exc
    if not erased["erased"]:
        raise HTTPException(
            status_code=404,
            detail={"code": "knowledge_repository_not_found", "message": "That person has no repository"},
        )
    _audit(str(admin["id"]), "knowledge_repository.erased", {"size_bytes": erased["size_bytes"]}, user_id)
    return Response(status_code=204)


class RepositorySearchHit(BaseModel):
    path: str
    title: str | None = None
    section: str | None = None
    snippet: str
    type: str | None = None
    kind: str | None = None
    visibility: str | None = None
    commit: str | None = None
    score: float
    origin: str
    origin_label: str


class RepositorySearchResponse(BaseModel):
    """Notes from your own Personal Knowledge Repository that match the query, best first, each labelled your repository."""

    source: str
    scope: str
    query: str
    retrieval_mode: str
    confidence: str
    private_notes_excluded: bool = False
    index_pending: bool = False
    results: list[RepositorySearchHit]


class RepositoryFileResponse(BaseModel):
    """One file of your own repository at its latest commit: up to 20,000 characters from `offset`, its frontmatter and its privacy label."""

    path: str
    title: str | None = None
    commit: str
    blob_sha: str
    size_bytes: int
    visibility: str | None = None
    label: dict[str, Any]
    frontmatter: dict[str, Any]
    offset: int
    text: str
    next_offset: int | None = None
    total_chars: int
    origin: str
    origin_label: str


class RepositoryLinkOut(BaseModel):
    target: str
    link_text: str
    path: str | None = None


class RepositoryBacklinkOut(BaseModel):
    path: str
    title: str | None = None
    link_text: str


class RepositoryLinksResponse(BaseModel):
    """The [[wikilinks]] a note makes and the notes that link to it, in your own repository."""

    path: str
    outgoing: list[RepositoryLinkOut]
    incoming: list[RepositoryBacklinkOut]
    origin: str
    origin_label: str


def _session_not_private(user_id: str | None, session_id: str) -> SourceAccessRefusal:
    return SourceAccessRefusal(
        "session_not_private",
        connection="knowledge_repository",
        hint=REPOSITORY_HINT,
        user_id=user_id,
        session_id=session_id,
    )


def repository_content_reader(request: Request, user=Depends(get_current_user)) -> RepositoryReader:
    if not settings.feature_enabled():
        raise HTTPException(status_code=404, detail=_DISABLED)
    if isinstance(user, DataAppViewerPrincipal) or is_mcp_connector_credential(request) or is_view_as(user):
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    session_id = request_chat_session_id(request, user)
    if not session_id:
        payload = getattr(request.state, "token_payload", None)
        if not is_own_person(user, payload):
            raise HTTPException(status_code=404, detail=_NOT_FOUND)
        user_id = str(user["id"])
        if service.own(user_id) is None:
            raise HTTPException(status_code=404, detail=_NOT_FOUND)
        return RepositoryReader.owner(user_id)
    try:
        person = resolve_passthrough_human(user)
    except SourceAccessRefusal:
        raise _session_not_private(None, session_id) from None
    if service.own(person.user_id) is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    claim_private_for_repository(session_id, person.user_id)
    _drop_earlier_exports(person.user_id, session_id)
    return RepositoryReader.private_session(
        person.user_id, session_id, normal_notes_only=not repository_reads_private_notes(session_id)
    )


def _drop_earlier_exports(user_id: str, session_id: str) -> None:
    from app.chat.session_export import drop_withheld_exports
    from src.repositories import chat_session_repo

    session = chat_session_repo().get_session(session_id)
    drop_withheld_exports(user_id, [session_id, getattr(session, "delegated_from", None) or ""])


def caller_may_read_repository(token: str) -> bool:
    try:
        if not settings.feature_enabled() or not token:
            return False
        from app.auth.jwt import verify_token
        from app.auth.pat_resolver import resolve_token_to_user

        payload = verify_token(token) or {}
        if payload.get("typ") == "session" and payload.get("scope") == "mcp-oauth" and "chat_session_id" not in payload:
            return False
        user, _ = resolve_token_to_user(None, token)
        if user is None or isinstance(user, DataAppViewerPrincipal) or is_view_as(user):
            return False
        session_id = (
            getattr(user, "session_id", None)
            or payload.get("chat_session_id")
            or payload.get("driving_chat_session_id")
        )
        if not session_id:
            return is_own_person(user, payload) and service.own(str(user["id"])) is not None
        person = resolve_passthrough_human(user)
        return service.own(person.user_id) is not None and may_read_repository(str(session_id), person.user_id)
    except Exception:
        logger.exception("could not decide whether to list the knowledge repository tools; hiding them")
        return False


def _read_error(exc: kr_search.RepositoryReadError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"code": exc.code, "message": exc.message})


def _audit_read(reader: RepositoryReader, action: str, params: dict) -> None:
    log_safe(
        user_id=reader.user_id,
        action=action,
        resource=f"knowledge_repository:{reader.user_id}",
        params={**params, "in_session": reader.session_id is not None},
        result="success",
    )


@router.get("/search", response_model=RepositorySearchResponse)
def search_own_repository(
    q: str = Query(..., min_length=1, max_length=2000, description="Words to look for"),
    path_prefix: str | None = Query(
        None, max_length=1024, description="Only notes under this folder, such as knowledge-base/people/"
    ),
    type: str | None = Query(
        None, max_length=100, description="Only notes whose frontmatter `type` is this, such as person or project"
    ),
    k: int = Query(
        10,
        ge=1,
        le=kr_search.MAX_K,
        description="How many excerpts to return, best first; a long note can give several",
    ),
    reader: RepositoryReader = Depends(repository_content_reader),
) -> RepositorySearchResponse:
    """Search your own Personal Knowledge Repository by content: full text, plus meaning when the instance has embeddings.

    Only you can search it: with your own token or browser session, or inside a conversation that is
    yours alone, with no agent or with an agent you own. The first search in a conversation makes that
    conversation private to you, like a passthrough data read: nobody else can then read, join or
    drive it, and admins see that it exists but not its messages. Anywhere else the answer is
    `403 session_not_private` and nothing is marked. Private notes are included, they are yours, except in a
    Slack direct message, whose answer is posted in Slack: there they are left out of every read
    (`private_notes_excluded: true`).
    Every hit is one excerpt (a section of a note) and carries `origin: knowledge_repository` ("your
    repository"), the path, title, section, a snippet and the commit it was indexed at.
    `index_pending: true` means your latest push is still being indexed (this call queued it), so
    the newest changes may be missing. A repository you have not created answers `404`.
    """
    try:
        found = kr_search.search(reader, q, path_prefix=path_prefix, note_type=type, k=k)
    except kr_search.RepositoryReadError as exc:
        raise _read_error(exc) from exc
    _audit_read(reader, "knowledge_repository.searched", {"hits": len(found["results"])})
    return RepositorySearchResponse(**found)


@router.get("/files/{path:path}", response_model=RepositoryFileResponse)
def read_own_repository_file(
    path: str,
    offset: int = Query(
        0, ge=0, le=MAX_OFFSET, description="Character offset of the page to read; use next_offset to continue"
    ),
    reader: RepositoryReader = Depends(repository_content_reader),
) -> RepositoryFileResponse:
    """Read one file of your own Personal Knowledge Repository at its latest commit, 20,000 characters at a time.

    The same rule as search applies: only you, and inside chat only in a conversation that is yours
    alone, which this read makes private. The path is relative to the repository root, as search
    returns it; `..` and absolute paths are refused. The answer carries the file's frontmatter and its
    privacy label (`visibility`, `federation_scope`), read exactly as Scout reads them.
    """
    try:
        found = kr_search.read(reader, path, offset=offset)
    except kr_search.RepositoryReadError as exc:
        raise _read_error(exc) from exc
    _audit_read(reader, "knowledge_repository.file_read", {"chars": len(found["text"])})
    return RepositoryFileResponse(**found)


@router.get("/links", response_model=RepositoryLinksResponse)
def own_repository_links(
    path: str = Query(..., min_length=1, max_length=1024, description="The note, as a path or a [[wikilink]] target"),
    reader: RepositoryReader = Depends(repository_content_reader),
) -> RepositoryLinksResponse:
    """The [[wikilinks]] one note of your own repository makes, and the notes that link to it (its backlinks).

    The same rule as search applies: only you, and inside chat only in a conversation that is yours
    alone, which this read makes private. A bare link such as [[sam]] counts when exactly one note in
    the repository is named sam.md; an outgoing link nobody resolves has `path: null`.
    """
    try:
        found = kr_search.links(reader, path)
    except kr_search.RepositoryReadError as exc:
        raise _read_error(exc) from exc
    _audit_read(
        reader,
        "knowledge_repository.links_read",
        {"outgoing": len(found["outgoing"]), "incoming": len(found["incoming"])},
    )
    return RepositoryLinksResponse(**found)
