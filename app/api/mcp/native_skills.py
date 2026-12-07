from __future__ import annotations

import hashlib
import hmac
from collections.abc import Callable
from typing import Any

from mcp import types
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.context import CallNext, HandlerResult, ServerRequestContext
from mcp.server.mcpserver import MCPServer
from mcp.shared.exceptions import MCPError
from mcp.types.version import MODERN_PROTOCOL_VERSIONS
from pydantic import Field
from starlette.concurrency import run_in_threadpool

from app.api.mcp.native_skill_catalog import SKILL_URI_PREFIX, NativeSkill, resolve_native_skills
from app.switches import switch_value
from src.audit_helpers import log_safe

EXTENSION = "io.modelcontextprotocol/skills"
PAGE_SIZE = 25
TTL_MS = 15_000
MAX_URI_LENGTH = 2048


class _ListParams(types.RequestParams):
    cursor: str | None = Field(default=None, max_length=100)


class _GetParams(types.RequestParams):
    uri: str = Field(max_length=MAX_URI_LENGTH)


def _entry(skill: NativeSkill) -> dict[str, Any]:
    return {
        "uri": skill.uri,
        "frontmatter": skill.frontmatter,
        "resources": [{"uri": file.uri, "digest": file.digest, "size": file.size} for file in skill.files],
    }


def _result(**fields: Any) -> dict[str, Any]:
    return {"resultType": "complete", "cacheScope": "private", "ttlMs": TTL_MS, **fields}


def _cursor(token: str, skills: tuple[NativeSkill, ...], start: int) -> str:
    snapshot = "\n".join(skill.uri for skill in skills)
    signature = hmac.new(token.encode(), f"{start}\n{snapshot}".encode(), hashlib.sha256).hexdigest()
    return f"{start}.{signature}"


def _start_at(cursor: str | None, token: str, skills: tuple[NativeSkill, ...]) -> int:
    if cursor is None:
        return 0
    offset, _, _ = cursor.partition(".")
    if cursor.isascii() and offset.isdigit():
        start = int(offset)
        if 0 < start < len(skills) and hmac.compare_digest(cursor, _cursor(token, skills, start)):
            return start
    raise MCPError(code=types.INVALID_PARAMS, message="Skills catalog changed or cursor is invalid. List skills again.")


def register_native_skills(mcp: MCPServer, client_allowed: Callable[[], bool]) -> None:
    low = mcp._lowlevel_server
    default_read = low.get_request_handler("resources/read")
    if default_read is None:
        raise RuntimeError("The MCP server must support resources/read to serve skills")

    async def enabled(ctx: ServerRequestContext) -> bool:
        return (
            ctx.protocol_version in MODERN_PROTOCOL_VERSIONS
            and client_allowed()
            and await run_in_threadpool(switch_value, "mcp_native_skills")
        )

    async def token_for(ctx: ServerRequestContext) -> str:
        access = get_access_token()
        if access is None or not access.token or not await enabled(ctx):
            raise MCPError(code=types.METHOD_NOT_FOUND, message="Native skills are unavailable")
        return access.token

    async def list_skills(ctx: ServerRequestContext, params: _ListParams) -> dict[str, Any]:
        token = await token_for(ctx)
        _, skills = await run_in_threadpool(resolve_native_skills, token)
        start = _start_at(params.cursor, token, skills)
        end = start + PAGE_SIZE
        result = _result(skills=[_entry(skill) for skill in skills[start:end]])
        if end < len(skills):
            result["nextCursor"] = _cursor(token, skills, end)
        return result

    async def get_skill(ctx: ServerRequestContext, params: _GetParams) -> dict[str, Any]:
        token = await token_for(ctx)
        _, skills = await run_in_threadpool(resolve_native_skills, token, uri=params.uri)
        for skill in skills:
            if skill.uri == params.uri:
                return _result(skill=_entry(skill))
        raise MCPError(code=types.INVALID_PARAMS, message="Skill not found")

    async def read_resource(ctx: ServerRequestContext, params: types.ReadResourceRequestParams) -> HandlerResult:
        if not params.uri.startswith(SKILL_URI_PREFIX):
            return await default_read.handler(ctx, params)
        access = get_access_token()
        if access is None or not access.token or not await enabled(ctx) or len(params.uri) > MAX_URI_LENGTH:
            raise MCPError(code=types.INVALID_PARAMS, message="Resource not found")
        actor, skills = await run_in_threadpool(resolve_native_skills, access.token, uri=params.uri)
        for skill in skills:
            for file in skill.files:
                if file.uri == params.uri:
                    await run_in_threadpool(
                        log_safe,
                        user_id=actor,
                        action="marketplace.skill.read",
                        resource=skill.uri,
                        params={"content_hash": file.digest, "size": file.size},
                        result="success",
                        client_kind="mcp",
                    )
                    return _result(contents=[{"uri": file.uri, "mimeType": "text/markdown", "text": file.text}])
        raise MCPError(code=types.INVALID_PARAMS, message="Resource not found")

    async def discover(ctx: ServerRequestContext, call_next: CallNext) -> HandlerResult:
        result = await call_next(ctx)
        if ctx.method != "server/discover" or not isinstance(result, dict):
            return result
        result = {**result, "cacheScope": "private", "ttlMs": TTL_MS}
        if get_access_token() is not None and await enabled(ctx):
            capabilities = result["capabilities"]
            extensions = {**capabilities.get("extensions", {}), EXTENSION: {}}
            result["capabilities"] = {**capabilities, "extensions": extensions}
        return result

    low.add_request_handler("skills/list", _ListParams, list_skills)
    low.add_request_handler("skills/get", _GetParams, get_skill)
    low.add_request_handler("resources/read", types.ReadResourceRequestParams, read_resource)
    mcp.middleware.append(discover)
