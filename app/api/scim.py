"""SCIM 2.0 server for a SCIM directory source, under ``/scim/v2``.

An identity provider pushes people to Agnes with a bearer token that an admin
issued for one source (scope ``directory-scim:<source>``); the source comes from
the token, so the URL carries no source name. The token authenticates nothing
else: the generic resolver refuses its scope on every other surface. Requests
and bodies are untrusted input. Writes go through the same per-source row store
as imports and HR systems, so source order, admin edits and Review apply.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response

from app.auth.jwt import verify_token
from app.auth.pat_resolver import resolve_token_to_user
from src.audit_helpers import log_safe
from src.directory import scim, scim_ops
from src.directory.scim import ScimError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/scim/v2", tags=["scim"], include_in_schema=False)

MAX_BODY_BYTES = 1024 * 1024


class ScimJson(JSONResponse):
    media_type = scim.MEDIA_TYPE


class Caller:
    def __init__(self, source: str, user: dict, token_id: str) -> None:
        self.source = source
        self.user = user
        self.token_id = token_id


def _error_response(error: ScimError) -> ScimJson:
    headers = {"Retry-After": str(error.retry_after)} if error.retry_after else None
    if error.status == 401:
        headers = {**(headers or {}), "WWW-Authenticate": 'Bearer realm="agnes-scim"'}
    return ScimJson(scim.error_body(error), status_code=error.status, headers=headers)


async def scim_error_handler(request: Request, error: ScimError) -> Response:
    return _error_response(error)


def _authenticate(request: Request) -> Caller:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise ScimError(401, "A bearer token is required.")
    token = token.strip()
    user, reason = resolve_token_to_user(None, token, request, allow_directory_scim_scope=True)
    payload = verify_token(token) or {}
    scope = str(payload.get("scope") or "")
    if user is None or not scope.startswith(scim.SCOPE_PREFIX):
        raise ScimError(401, "The token is not valid for SCIM.")
    source = scope[len(scim.SCOPE_PREFIX) :]
    from src.directory.sources.hr import hr_settings
    from src.people.switch import people_enabled
    from src.repositories import use_pg

    if not use_pg():
        raise ScimError(401, "The token is not valid for SCIM.")
    if not people_enabled():
        raise ScimError(503, "The People section is switched off on this instance.")
    settings = hr_settings(source)
    if settings is None or settings.kind != "scim":
        raise ScimError(401, "The token is not valid for SCIM.")
    return Caller(source, user, str(payload.get("jti") or source))


def _limit(caller: Caller) -> None:
    from app.instance_config import get_value

    configured = get_value("directory", "sources", caller.source, "rate_limit_per_minute", default=None)
    limit = (
        configured
        if isinstance(configured, int) and not isinstance(configured, bool) and configured > 0
        else scim.DEFAULT_RATE_LIMIT
    )
    scim.charge(caller.token_id, limit)


def _pre_limit(request: Request) -> None:
    host = request.client.host if request.client else "unknown"
    scim.charge(f"ip:{host}", scim.PRE_AUTH_LIMIT)


async def caller_of(request: Request) -> Caller:
    await run_in_threadpool(_pre_limit, request)
    caller = await run_in_threadpool(_authenticate, request)
    await run_in_threadpool(_limit, caller)
    return caller


def _base(request: Request) -> str:
    return str(request.base_url).rstrip("/") + "/scim/v2"


async def _json(request: Request) -> Any:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise ScimError(413, "The body is too large.", "tooMany")
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY_BYTES:
            raise ScimError(413, "The body is too large.", "tooMany")
        chunks.append(chunk)
    raw = b"".join(chunks)
    import json

    try:
        return json.loads(raw)
    except ValueError as exc:
        raise ScimError(400, "The body is not valid JSON.", "invalidSyntax") from exc


def _audit(caller: Caller, operation: str, count: int = 1) -> None:
    log_safe(
        user_id=caller.user.get("id"),
        action="directory.scim_write",
        resource=f"directory:{caller.source}",
        params={"source": caller.source, "operation": operation, "count": count},
        client_kind="scim",
    )


async def _guarded(work):
    try:
        return await run_in_threadpool(work)
    except ScimError as error:
        return _error_response(error)
    except Exception:
        logger.exception("scim request failed")
        return _error_response(ScimError(500, "The request could not be processed."))


@router.get("/ServiceProviderConfig")
async def service_provider_config(request: Request, caller: Caller = Depends(caller_of)) -> Response:
    return ScimJson(scim.service_provider_config(_base(request)))


@router.get("/Schemas")
async def list_schemas(request: Request, caller: Caller = Depends(caller_of)) -> Response:
    items = scim.schemas(_base(request))
    return ScimJson(scim.list_response(items, len(items), 1))


@router.get("/Schemas/{schema_id}")
async def get_schema(schema_id: str, request: Request, caller: Caller = Depends(caller_of)) -> Response:
    for item in scim.schemas(_base(request)):
        if item["id"] == schema_id:
            return ScimJson(item)
    return _error_response(ScimError(404, f"Schema {schema_id} not found."))


@router.get("/ResourceTypes")
async def list_resource_types(request: Request, caller: Caller = Depends(caller_of)) -> Response:
    items = scim.resource_types(_base(request))
    return ScimJson(scim.list_response(items, len(items), 1))


@router.get("/ResourceTypes/{type_id}")
async def get_resource_type(type_id: str, request: Request, caller: Caller = Depends(caller_of)) -> Response:
    for item in scim.resource_types(_base(request)):
        if item["id"] == type_id:
            return ScimJson(item)
    return _error_response(ScimError(404, f"ResourceType {type_id} not found."))


@router.get("/Users")
async def list_users(
    request: Request,
    caller: Caller = Depends(caller_of),
    filter: str | None = None,
    startIndex: str | None = None,
    count: str | None = None,
) -> Response:
    base = _base(request)

    def work() -> Response:
        start, size = scim.paging(startIndex, count)
        total, rows = scim_ops.list_users(caller.source, filter, start, size)
        return ScimJson(scim.list_response([scim.resource(r, base) for r in rows], total, start))

    return await _guarded(work)


@router.get("/Users/{scim_id}")
async def get_user(scim_id: str, request: Request, caller: Caller = Depends(caller_of)) -> Response:
    base = _base(request)
    return await _guarded(lambda: ScimJson(scim.resource(scim_ops.get_user(caller.source, scim_id), base)))


@router.post("/Users", status_code=201)
async def create_user(request: Request, caller: Caller = Depends(caller_of)) -> Response:
    base = _base(request)
    try:
        body = await _json(request)
    except ScimError as error:
        return _error_response(error)

    def work() -> Response:
        row = scim_ops.create_user(caller.source, body)
        _audit(caller, "create")
        return ScimJson(
            scim.resource(row, base), status_code=201, headers={"Location": f"{base}/Users/{row['scim_id']}"}
        )

    return await _guarded(work)


@router.put("/Users/{scim_id}")
async def replace_user(scim_id: str, request: Request, caller: Caller = Depends(caller_of)) -> Response:
    base = _base(request)
    try:
        body = await _json(request)
    except ScimError as error:
        return _error_response(error)

    def work() -> Response:
        row = scim_ops.replace_user(caller.source, scim_id, body)
        _audit(caller, "replace")
        return ScimJson(scim.resource(row, base))

    return await _guarded(work)


@router.patch("/Users/{scim_id}")
async def patch_user(scim_id: str, request: Request, caller: Caller = Depends(caller_of)) -> Response:
    base = _base(request)
    try:
        body = await _json(request)
    except ScimError as error:
        return _error_response(error)

    def work() -> Response:
        row = scim_ops.patch_user(caller.source, scim_id, body)
        _audit(caller, "patch", len(body.get("Operations") or []) if isinstance(body, dict) else 1)
        return ScimJson(scim.resource(row, base))

    return await _guarded(work)


@router.delete("/Users/{scim_id}", status_code=204)
async def delete_user(scim_id: str, request: Request, caller: Caller = Depends(caller_of)) -> Response:
    def work() -> Response:
        scim_ops.delete_user(caller.source, scim_id)
        _audit(caller, "delete")
        return Response(status_code=204)

    return await _guarded(work)


@router.get("/Groups")
async def list_groups(caller: Caller = Depends(caller_of)) -> Response:
    return ScimJson(scim.list_response([], 0, 1))


@router.api_route("/Groups", methods=["POST"])
@router.api_route("/Groups/{group_id}", methods=["GET", "PUT", "PATCH", "DELETE"])
async def groups_unsupported(
    request: Request, caller: Caller = Depends(caller_of), group_id: str | None = None
) -> Response:
    return _error_response(
        ScimError(501, "Groups are not provisioned; provision users only.", None)
        if request.method != "GET"
        else ScimError(404, f"Group {group_id} not found.")
    )
