from __future__ import annotations

import asyncio
import gzip
import io
import json
import tarfile
from typing import Any

from fastapi import HTTPException, Request, Response
from fastapi.responses import JSONResponse

from app.chat import channel_turns
from src.audit_helpers import hash_args, log_safe
from src.chat_channels.mcp_tools import CHANNEL_TOOLS, ToolArgumentError, build_request, channel_tool

BODY_MAX_BYTES = 262_144
BATCH_MAX_MESSAGES = 16
RESULT_MAX_CHARS = 200_000
LATEST_PROTOCOL_VERSION = "2025-06-18"
SUPPORTED_PROTOCOL_VERSIONS = frozenset({"2025-06-18", "2025-03-26", "2024-11-05"})
SERVER_NAME = "agnes-channel"
READ_ONLY_ANNOTATIONS = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602


def is_channel_seat(session: Any) -> bool:
    return bool(getattr(session, "channel_thread_id", None))


def build_channel_workspace_archive(session: Any) -> bytes:
    claude_md = channel_turns.channel_claude_md(session).encode("utf-8")
    buffer = io.BytesIO()
    with gzip.GzipFile(fileobj=buffer, mode="wb", mtime=0) as gz, tarfile.open(fileobj=gz, mode="w|") as tar:
        info = tarfile.TarInfo(name="CLAUDE.md")
        info.size = len(claude_md)
        info.mode = 0o644
        info.mtime = 0
        info.uid = info.gid = 0
        info.uname = info.gname = ""
        tar.addfile(info, io.BytesIO(claude_md))
    return buffer.getvalue()


def _error(message_id: Any, code: int, text: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": message_id, "error": {"code": code, "message": text}}


def _result(message_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": message_id, "result": result}


def _tool_text(text: str, *, is_error: bool) -> dict[str, Any]:
    if len(text) > RESULT_MAX_CHARS:
        text = text[:RESULT_MAX_CHARS] + "\n[truncated]"
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def _initialize(message_id: Any, params: Any) -> dict[str, Any]:
    requested = params.get("protocolVersion") if isinstance(params, dict) else None
    version = (
        requested
        if isinstance(requested, str) and requested in SUPPORTED_PROTOCOL_VERSIONS
        else LATEST_PROTOCOL_VERSION
    )
    return _result(
        message_id,
        {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": "1"},
        },
    )


def _tools_list(message_id: Any) -> dict[str, Any]:
    tools = [
        {
            "name": tool.name,
            "description": tool.description,
            "inputSchema": tool.input_schema,
            "annotations": READ_ONLY_ANNOTATIONS,
        }
        for tool in CHANNEL_TOOLS
    ]
    return _result(message_id, {"tools": tools})


async def _audit_call(session_id: str, name: str, arguments: Any, outcome: str) -> None:
    actor = await asyncio.to_thread(channel_turns.running_turn_actor, session_id)
    if actor is None:
        return
    await asyncio.to_thread(
        lambda: log_safe(
            user_id=actor["id"],
            action="mcp.tool_call",
            resource=f"mcp_tool:{name}",
            params={"tool": name, "args_hash": hash_args(arguments), "surface": "channel"},
            result=outcome,
            client_kind="mcp",
        )
    )


async def _call_tool(request: Request, row: dict[str, Any], message_id: Any, params: Any) -> dict[str, Any]:
    from app.api.broker import _replay

    if not isinstance(params, dict):
        return _error(message_id, INVALID_PARAMS, "params must be an object")
    name = params.get("name")
    tool = channel_tool(name)
    if tool is None:
        return _error(message_id, INVALID_PARAMS, "unknown tool")
    arguments = params.get("arguments")
    session_id = row["session_id"]
    try:
        channel_request = build_request(tool, arguments)
    except ToolArgumentError as exc:
        await _audit_call(session_id, tool.name, arguments, "error:invalid_arguments")
        return _result(message_id, _tool_text(f"invalid arguments: {exc}", is_error=True))
    try:
        response = await _replay(
            request,
            row,
            {"method": channel_request.method, "path": channel_request.path, "body": channel_request.body},
        )
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, str) else json.dumps(exc.detail, default=str)
        await _audit_call(session_id, tool.name, arguments, f"error:{exc.status_code}")
        return _result(message_id, _tool_text(f"refused: {detail}", is_error=True))
    failed = response.status_code >= 400
    await _audit_call(session_id, tool.name, arguments, f"error:{response.status_code}" if failed else "success")
    return _result(message_id, _tool_text(response.text, is_error=failed))


async def _dispatch(request: Request, row: dict[str, Any], message: Any) -> dict[str, Any] | None:
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _error(None, INVALID_REQUEST, "invalid request")
    method = message.get("method")
    if not isinstance(method, str):
        return None
    if "id" not in message:
        return None
    message_id = message["id"]
    if method == "initialize":
        return _initialize(message_id, message.get("params"))
    if method == "ping":
        return _result(message_id, {})
    if method == "tools/list":
        return _tools_list(message_id)
    if method == "tools/call":
        return await _call_tool(request, row, message_id, message.get("params"))
    return _error(message_id, METHOD_NOT_FOUND, "method not available in a team channel")


async def handle_channel_mcp(request: Request, row: dict[str, Any]) -> Response:
    raw = await request.body()
    if len(raw) > BODY_MAX_BYTES:
        return JSONResponse(_error(None, INVALID_REQUEST, "request too large"), status_code=413)
    try:
        payload = json.loads(raw)
    except ValueError:
        return JSONResponse(_error(None, PARSE_ERROR, "parse error"), status_code=400)
    batch = isinstance(payload, list)
    messages = payload if batch else [payload]
    if not messages or len(messages) > BATCH_MAX_MESSAGES:
        return JSONResponse(_error(None, INVALID_REQUEST, "invalid batch"), status_code=400)
    replies = [reply for reply in [await _dispatch(request, row, m) for m in messages] if reply is not None]
    if not replies:
        return Response(status_code=202)
    return JSONResponse(replies if batch else replies[0])
