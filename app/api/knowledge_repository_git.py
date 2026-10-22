from __future__ import annotations

import json
import logging
import zlib

import anyio
from fastapi import APIRouter, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse

from app.marketplace_server.git_router import _build_cgi_env, _run_git_http_backend, token_from_basic_auth
from src.audit_helpers import log_safe
from src.knowledge_repository import lease, receive, service, settings, storage
from src.knowledge_repository.identity import resolve_git_person
from src.knowledge_repository.locks import writer_lock

logger = logging.getLogger(__name__)

router = APIRouter()

_SLACK_BYTES = 1024 * 1024


class _BadBody(Exception):
    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.reason = f"{code}\n".encode()


_FETCH_REQUEST_LIMIT = 32 * 1024 * 1024


def _text(status: int, body: bytes, **headers: str) -> Response:
    return Response(content=body, status_code=status, media_type="text/plain; charset=utf-8", headers=headers)


def _unauthorized() -> Response:
    return _text(401, b"authentication required\n", **{"WWW-Authenticate": 'Basic realm="agnes-knowledge-repository"'})


def _not_found() -> Response:
    return _text(404, b"not found\n")


def _server_error() -> Response:
    return _text(500, b"internal server error\n")


async def _read_body(request: Request, limit: int) -> bytes | bytearray:
    too_large = _BadBody(413, receive.TOO_LARGE)
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise too_large
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > limit:
            raise too_large
        body += chunk
    if (request.headers.get("content-encoding") or "").lower() in ("gzip", "x-gzip"):
        inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            inflated = inflater.decompress(bytes(body), limit + 1)
        except zlib.error as exc:
            raise _BadBody(400, receive.MALFORMED) from exc
        if len(inflated) > limit or inflater.unconsumed_tail:
            raise too_large
        return inflated
    return body


def _audit(user_id: str, action: str, result: str, params: dict) -> None:
    log_safe(
        user_id=user_id,
        action=action,
        resource=f"knowledge_repository:{user_id}",
        params=params,
        result=result,
        client_kind="git",
    )


def _refusal(verdict: receive.Verdict, push: receive.PushRequest | None) -> Response:
    if push is not None and receive.accepts_report(push.capabilities):
        return Response(
            content=receive.report_status(verdict, push.capabilities),
            status_code=200,
            media_type="application/x-git-receive-pack-result",
            headers={"Cache-Control": "no-cache"},
        )
    return Response(
        content=json.dumps({"detail": {"code": verdict.code, "message": receive.refusal_message(verdict)}}).encode(),
        status_code=verdict.status,
        media_type="application/json",
    )


def _check_push(user_id: str, local_only: list[str], body: bytes) -> tuple[receive.Verdict, receive.PushRequest | None]:
    try:
        push = receive.parse(body)
    except receive.MalformedPush:
        return receive.Verdict(code=receive.MALFORMED), None
    verdict = receive.check(
        storage.repo_path(user_id),
        push,
        local_only=local_only,
        max_blob_bytes=settings.max_blob_bytes(),
        max_repository_bytes=settings.max_repository_bytes(),
        current_size_bytes=storage.size_bytes(user_id),
    )
    return verdict, push


async def _knowledge_repository_git(path: str, request: Request):
    if not settings.feature_enabled():
        return _not_found()
    token = token_from_basic_auth(request.headers.get("authorization"))
    if not token:
        return _unauthorized()
    resolution = await run_in_threadpool(resolve_git_person, token)
    if resolution.status == 401:
        return _unauthorized()
    if resolution.user is None:
        return _not_found()
    user_id = str(resolution.user["id"])
    row = await run_in_threadpool(service.own, user_id)
    if row is None or not storage.exists(user_id):
        return _not_found()

    if request.method == "POST" and path.endswith("git-receive-pack"):
        lock = writer_lock(user_id)
        with anyio.CancelScope(shield=True):
            acquired = await run_in_threadpool(lock.acquire, False)
        if not acquired:
            return _text(409, b"repository_busy: another write to this repository is running\n")
        try:
            return await _push(request, path, resolution.user, user_id)
        finally:
            with anyio.CancelScope(shield=True):
                await run_in_threadpool(lock.release)

    try:
        body = await _read_body(request, _FETCH_REQUEST_LIMIT)
    except _BadBody as exc:
        return _text(exc.status, exc.reason)
    env = _build_cgi_env(request, path, storage.repo_path(user_id), resolution.user.get("email") or user_id, len(body))
    try:
        status_code, headers, stream = await _run_git_http_backend(env, body)
    except Exception:
        logger.exception("git http-backend failed for a knowledge repository")
        return _server_error()
    if request.method == "POST" and path.endswith("git-upload-pack"):
        _audit(user_id, "knowledge_repository.fetched", "success", {"head_sha": row.get("head_sha")})
    return StreamingResponse(stream, status_code=status_code, headers=dict(headers))


async def _push(request: Request, path: str, user: dict, user_id: str):
    row = await run_in_threadpool(service.own, user_id)
    if row is None or not storage.exists(user_id):
        return _not_found()
    try:
        body = await _read_body(request, settings.max_repository_bytes() + _SLACK_BYTES)
    except _BadBody as exc:
        _audit(user_id, "knowledge_repository.push_refused", "denied", {"code": exc.code})
        return _text(exc.status, exc.reason)
    verdict, push = await run_in_threadpool(_check_push, user_id, row["local_only_paths"], body)
    if not verdict.accepted:
        _audit(
            user_id,
            "knowledge_repository.push_refused",
            "denied",
            {"code": verdict.code, "pack_bytes": verdict.pack_bytes},
        )
        return _refusal(verdict, push)
    refused = await run_in_threadpool(
        lease.push_refusal,
        user_id,
        request.headers.get(lease.TOKEN_HEADER),
        request.headers.get(lease.GENERATION_HEADER),
    )
    if refused == lease.REPOSITORY_NOT_FOUND:
        return _not_found()
    if refused is not None:
        _audit(user_id, "knowledge_repository.push_refused", "denied", {"code": refused})
        return _refusal(receive.Verdict(code=refused, refs=verdict.refs), push)
    env = _build_cgi_env(request, path, storage.repo_path(user_id), user.get("email") or user_id, len(body))
    try:
        status_code, headers, stream = await _run_git_http_backend(env, body)
        content = b"".join([chunk async for chunk in stream])
    except Exception:
        logger.exception("git http-backend failed for a knowledge repository push")
        return _server_error()
    pushed = await run_in_threadpool(service.record_push, user_id, verdict.new_head)
    _audit(
        user_id,
        "knowledge_repository.pushed",
        "success" if pushed["landed"] else "failure",
        {
            "head_sha": pushed["head_sha"],
            "commits": verdict.commits,
            "pack_bytes": verdict.pack_bytes,
            "size_bytes": pushed["size_bytes"],
        },
    )
    return Response(content=content, status_code=status_code, headers=dict(headers))


router.add_api_route(
    "/knowledge-repository.git/{path:path}",
    _knowledge_repository_git,
    methods=["GET"],
    operation_id="knowledge_repository_git_get",
)
router.add_api_route(
    "/knowledge-repository.git/{path:path}",
    _knowledge_repository_git,
    methods=["POST"],
    operation_id="knowledge_repository_git_post",
)
