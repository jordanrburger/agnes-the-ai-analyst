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


class McpClientNameCapture:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        state = getattr(app, "state", None)
        if state is not None:
            self.state = state

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") != "POST":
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
                    await _run_quietly(capture)
            await send(message)

        await self.app(scope, replayed, send_once_accepted)


async def _read_prefix(receive: Receive) -> tuple[list[Message], bool]:
    messages: list[Message] = []
    size = 0
    while True:
        message = await receive()
        messages.append(message)
        if message["type"] != "http.request":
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
        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        bearer = _bearer(headers.get(b"authorization", b""))
        user_agent = headers.get(b"user-agent", b"").decode("latin-1") or None
        name = _text(info.get("name"))
        if not bearer or not (name or user_agent):
            return None
        return partial(_remember, bearer, name, _text(info.get("version")), user_agent)
    except Exception as exc:
        logger.debug("MCP client name capture: could not read the initialize request (%s)", type(exc).__name__)
        return None


def _bearer(header: bytes) -> str | None:
    text = header.decode("latin-1").strip()
    if text.lower().startswith("bearer "):
        return text[7:].strip() or None
    return None


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _remember(bearer: str, name: str | None, version: str | None, user_agent: str | None) -> None:
    from src.product_events import client_names

    client_names.remember(
        credential_key=client_names.credential_key_for_token(bearer),
        client_name=name,
        client_version=version,
        user_agent=user_agent,
    )


async def _run_quietly(call: Callable[[], None]) -> None:
    try:
        await asyncio.to_thread(call)
    except Exception as exc:
        logger.warning("MCP client name capture failed (%s)", type(exc).__name__)
