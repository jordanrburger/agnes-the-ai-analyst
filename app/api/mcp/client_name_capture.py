from __future__ import annotations

import asyncio
import json
import logging
from collections import deque
from collections.abc import Callable
from functools import partial
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 64 * 1024
TRANSPORT_PATHS = frozenset({"/api/mcp/http", "/api/mcp/http/mcp"})
MESSAGES_SUFFIX = "/messages"

_pending_captures: set[asyncio.Task[None]] = set()


class McpClientNameCapture:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        state = getattr(app, "state", None)
        if state is not None:
            self.state = state

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") != "POST" or not _is_transport_path(scope):
            await self.app(scope, receive, send)
            return

        messages, complete = await _read_prefix(receive)
        replay = deque(messages)

        async def replayed() -> Message:
            if replay:
                return replay.popleft()
            return await receive()

        pending = _initialize_capture(scope, messages) if complete else None
        if pending is None:
            await self.app(scope, replayed, send)
            return

        async def send_once_accepted(message: Message) -> None:
            nonlocal pending
            if message["type"] == "http.response.start" and pending is not None:
                capture, pending = pending, None
                if message["status"] < 400:
                    _schedule(capture)
            await send(message)

        await self.app(scope, replayed, send_once_accepted)


def _is_transport_path(scope: Scope) -> bool:
    path = str(scope.get("path") or "").rstrip("/")
    return path in TRANSPORT_PATHS or path.endswith(MESSAGES_SUFFIX)


async def _read_prefix(receive: Receive) -> tuple[list[Message], bool]:
    messages: list[Message] = []
    size = 0
    while True:
        message = await receive()
        messages.append(message)
        if message["type"] == "http.disconnect":
            return messages, False
        size += len(message.get("body", b""))
        if not message.get("more_body", False):
            return messages, size <= MAX_BODY_BYTES
        if size > MAX_BODY_BYTES:
            return messages, False


def _initialize_capture(scope: Scope, messages: list[Message]) -> Callable[[], None] | None:
    try:
        body = b"".join(message.get("body", b"") for message in messages)
        if b"initialize" not in body:
            return None
        payload = json.loads(body)
        if not isinstance(payload, dict) or payload.get("method") != "initialize":
            return None
        params = payload.get("params")
        info = params.get("clientInfo") if isinstance(params, dict) else None
        info = info if isinstance(info, dict) else {}
        bearer = _first_bearer(scope.get("headers", []))
        user_agent = _first_header(scope.get("headers", []), b"user-agent") or None
        name = _text(info.get("name"))
        if not bearer or not (name or user_agent):
            return None
        return partial(_remember, bearer, name, _text(info.get("version")), user_agent)
    except Exception as exc:  # noqa: BLE001
        logger.debug("MCP client name capture: could not read the initialize request (%s)", type(exc).__name__)
        return None


def _first_header(headers: Any, name: bytes) -> str:
    for key, value in headers:
        if key.lower() == name:
            return value.decode("latin-1")
    return ""


def _first_bearer(headers: Any) -> str | None:
    text = _first_header(headers, b"authorization").strip()
    if text.lower().startswith("bearer "):
        return text[7:].strip() or None
    return None


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _remember(bearer: str, name: str | None, version: str | None, user_agent: str | None) -> None:
    from app.auth.pat_resolver import resolve_token_to_user
    from src.product_events import client_names, emit

    if not emit.enabled():
        return
    user, _reason = resolve_token_to_user(None, bearer)
    if user is None:
        return
    client_names.remember(
        credential_key=client_names.credential_key_for_token(bearer),
        client_name=name,
        client_version=version,
        user_agent=user_agent,
    )


def _schedule(call: Callable[[], None]) -> None:
    task = asyncio.ensure_future(_run_quietly(call))
    _pending_captures.add(task)
    task.add_done_callback(_pending_captures.discard)


async def _run_quietly(call: Callable[[], None]) -> None:
    try:
        await asyncio.to_thread(call)
    except Exception as exc:  # noqa: BLE001
        logger.warning("MCP client name capture failed (%s)", type(exc).__name__)
