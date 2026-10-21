from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field

from app.auth.access import require_admin
from app.auth.dependencies import get_current_user
from app.auth.public_url import public_base_url
from src.audit_helpers import log_safe
from src.knowledge_repository import lease, service, settings
from src.knowledge_repository import paths as kr_paths
from src.knowledge_repository.identity import is_own_person
from src.knowledge_repository.reader import RepositoryReader

router = APIRouter(prefix="/api/me/knowledge-repository", tags=["knowledge-repository"])
admin_router = APIRouter(prefix="/api/admin", tags=["admin-knowledge-repository"])

_NOT_FOUND = {"code": "knowledge_repository_not_found", "message": "You have no Personal Knowledge Repository"}


class RepositoryStatus(BaseModel):
    """Your own Personal Knowledge Repository: where to clone it, its size and its Local-Only Paths."""

    exists: bool
    can_create: bool
    clone_url: str
    created_at: datetime | None = None
    head_sha: str | None = None
    size_bytes: int = 0
    last_push_at: datetime | None = None
    local_only_paths: list[str] = []
    always_local_paths: list[str] = list(kr_paths.ALWAYS_LOCAL_PATHS)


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


def own_person(request: Request, user=Depends(get_current_user)) -> dict:
    if not settings.feature_enabled():
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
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
    )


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
    force: bool = Query(default=False, description="Free the lease whoever holds it; the old holder can no longer push"),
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
