from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from datetime import datetime

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

from app.auth.scoring_identity import REFUSAL_CODE as SCORING_REFUSAL_CODE
from app.auth.scoring_identity import session_id_is_scoring
from src.knowledge_repository import lease, sandbox_route
from src.knowledge_repository.service import RepositoryRefusal
from src.repositories import chat_session_repo
from src.source_access.outside_text import session_id_is_outside_text
from src.source_access.refusals import SourceAccessRefusal

_UPLOAD_PACK = "git-upload-pack"
_RECEIVE_PACK = "git-receive-pack"
_SERVICES = frozenset({_UPLOAD_PACK, _RECEIVE_PACK})
_GIT_CONTENT = {
    "application/x-git-upload-pack-advertisement": {},
    "application/x-git-receive-pack-advertisement": {},
    "application/x-git-upload-pack-result": {},
    "application/x-git-receive-pack-result": {},
}


class SandboxLeaseState(BaseModel):
    """The Repository Writer Lease as this run or conversation sees it. Never a token."""

    held_here: bool
    held: bool
    holder_kind: str | None = None
    holder_label: str | None = None
    expires_at: datetime | None = None
    generation: int


def _refused(status: int, code: str, **extra: Any) -> JSONResponse:
    return JSONResponse(status_code=status, content={"detail": {"code": code, **extra}})


def _owner(row: dict[str, Any]) -> sandbox_route.SandboxOwner:
    from src.source_access.session_audience import claim_private_for_repository

    session_id = row.get("session_id")
    session = chat_session_repo().get_session(session_id) if session_id else None
    owner = sandbox_route.resolve_owner(session)
    claim_private_for_repository(owner.session_id, owner.user_id)
    return owner


async def _resolve(row: dict[str, Any]) -> sandbox_route.SandboxOwner | JSONResponse:
    from app.api.broker import _require_scope

    _require_scope(row, "main")
    if not await asyncio.to_thread(sandbox_route.enabled):
        return _refused(404, "knowledge_repository_route_disabled")
    try:
        return await asyncio.to_thread(_owner, row)
    except sandbox_route.SandboxRefusal as exc:
        return _refused(exc.status, exc.code)
    except SourceAccessRefusal:
        return _refused(403, "session_not_private", hint="this conversation cannot be made private to its starter")


def _audit_refusal(row: dict[str, Any], service: str, refusal: JSONResponse, user_id: str | None = None) -> None:
    import json

    from src.audit_helpers import log_safe

    try:
        code = json.loads(bytes(refusal.body))["detail"]["code"]
    except (ValueError, KeyError, TypeError):
        code = "refused"
    action = "knowledge_repository.push_refused" if service == _RECEIVE_PACK else "knowledge_repository.fetched"
    log_safe(
        user_id=user_id,
        action=action,
        resource=f"knowledge_repository:{user_id}" if user_id else "knowledge_repository",
        params={"code": code, "session_id": row.get("session_id")},
        result="denied",
        client_kind="broker",
    )


def _lease_held(exc: lease.LeaseHeld) -> JSONResponse:
    holder = {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in exc.holder.items()}
    return _refused(409, lease.LEASE_HELD, holder=holder)


async def _take_lease(owner: sandbox_route.SandboxOwner) -> JSONResponse | bool:
    try:
        return await asyncio.to_thread(sandbox_route.hold, owner)
    except lease.LeaseHeld as exc:
        return _lease_held(exc)
    except RepositoryRefusal as exc:
        return _refused(exc.status, exc.code)


def build_router(require_ticket: Callable[..., dict[str, Any]]) -> APIRouter:
    router = APIRouter(prefix="/knowledge-repository")

    async def repository_lease_status(row: dict[str, Any] = Depends(require_ticket)) -> SandboxLeaseState | Response:
        """Whether this run or conversation holds its owner's Repository Writer Lease. Never a token."""
        owner = await _resolve(row)
        if isinstance(owner, JSONResponse):
            return owner
        return SandboxLeaseState(**await asyncio.to_thread(sandbox_route.status, owner))

    async def repository_lease_take(
        response: Response, row: dict[str, Any] = Depends(require_ticket)
    ) -> SandboxLeaseState | Response:
        """Take the writer lease for this run (`agnes:<run id>`) or conversation (`201`), or renew it (`200`); the server keeps it."""
        if await asyncio.to_thread(session_id_is_outside_text, row.get("session_id")):
            return _refused(403, "outside_text_run")
        if await asyncio.to_thread(session_id_is_scoring, row.get("session_id")):
            return _refused(403, SCORING_REFUSAL_CODE)
        owner = await _resolve(row)
        if isinstance(owner, JSONResponse):
            return owner
        taken = await _take_lease(owner)
        if isinstance(taken, JSONResponse):
            return taken
        response.status_code = 201 if taken else 200
        return SandboxLeaseState(**await asyncio.to_thread(sandbox_route.status, owner))

    async def repository_lease_release(row: dict[str, Any] = Depends(require_ticket)) -> Response:
        """Give back the writer lease this run or conversation holds; nothing happens when it holds none."""
        owner = await _resolve(row)
        if isinstance(owner, JSONResponse):
            return owner
        await asyncio.to_thread(sandbox_route.release, owner)
        return Response(status_code=204)

    async def repository_git(path: str, request: Request, row: dict[str, Any] = Depends(require_ticket)) -> Response:
        """Clone, fetch or push the session owner's Personal Knowledge Repository, with no credential in the sandbox."""
        from app.api.knowledge_repository_git import flush_probe, serve_fetch, serve_push

        if path == "info/refs":
            if request.method != "GET":
                return _refused(405, "git_method_not_allowed")
            service = request.query_params.get("service")
            if service not in _SERVICES:
                return _refused(400, "git_service_invalid")
        elif path in _SERVICES:
            if request.method != "POST":
                return _refused(405, "git_method_not_allowed")
            service = path
        else:
            return _refused(404, "git_path_not_supported")
        if service == _RECEIVE_PACK and await asyncio.to_thread(session_id_is_outside_text, row.get("session_id")):
            refusal = _refused(403, "outside_text_run")
            await asyncio.to_thread(_audit_refusal, row, service, refusal)
            return refusal
        if service == _RECEIVE_PACK and await asyncio.to_thread(session_id_is_scoring, row.get("session_id")):
            refusal = _refused(403, SCORING_REFUSAL_CODE)
            await asyncio.to_thread(_audit_refusal, row, service, refusal)
            return refusal
        owner = await _resolve(row)
        if isinstance(owner, JSONResponse):
            await asyncio.to_thread(_audit_refusal, row, service, owner)
            return owner
        if path == "info/refs" or service == _UPLOAD_PACK:
            return await serve_fetch(request, path, owner.user_id, owner.user_id, client_kind="broker")
        probe = await flush_probe(request, owner.user_id, client_kind="broker")
        if probe is not None:
            return probe
        taken = await _take_lease(owner)
        if isinstance(taken, JSONResponse):
            await asyncio.to_thread(_audit_refusal, row, service, taken, owner.user_id)
            return taken

        async def held_here() -> str | None:
            return await asyncio.to_thread(sandbox_route.push_refusal, owner)

        return await serve_push(request, path, owner.user_id, owner.user_id, held_here, client_kind="broker")

    router.add_api_route(
        "/lease",
        repository_lease_status,
        methods=["GET"],
        response_model=SandboxLeaseState,
        operation_id="broker_knowledge_repository_lease_get",
    )
    router.add_api_route(
        "/lease",
        repository_lease_take,
        methods=["POST"],
        response_model=SandboxLeaseState,
        status_code=201,
        responses={200: {"model": SandboxLeaseState, "description": "This run or conversation renewed the lease"}},
        operation_id="broker_knowledge_repository_lease_post",
    )
    router.add_api_route(
        "/lease",
        repository_lease_release,
        methods=["DELETE"],
        status_code=204,
        response_class=Response,
        operation_id="broker_knowledge_repository_lease_delete",
    )
    for method in ("GET", "POST"):
        router.add_api_route(
            "/{path:path}",
            repository_git,
            methods=[method],
            operation_id=f"broker_knowledge_repository_git_{method.lower()}",
            response_class=StreamingResponse,
            responses={200: {"description": "git smart-HTTP response", "content": _GIT_CONTENT}},
        )
    return router
