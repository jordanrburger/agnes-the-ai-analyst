from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections import deque
from collections.abc import Callable
from functools import partial
from typing import Any

from mcp_types import CLIENT_INFO_META_KEY
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 64 * 1024
TRANSPORT_PATHS = frozenset({"/api/mcp/http", "/api/mcp/http/mcp"})
MESSAGES_SUFFIX = "/messages"
MEMO_SECONDS = 300.0
MEMO_MAX_ENTRIES = 4096
_REMEMBERED: dict[str, tuple[str, float]] = {}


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

        pending = _client_capture(scope, messages) if complete else None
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


def _client_capture(scope: Scope, messages: list[Message]) -> Callable[[], None] | None:
    try:
        payload = json.loads(b"".join(message.get("body", b"") for message in messages))
        if not isinstance(payload, dict) or not isinstance(payload.get("method"), str):
            return None
        initialize = payload["method"] == "initialize"
        params = payload.get("params")
        params = params if isinstance(params, dict) else {}
        if initialize:
            info = params.get("clientInfo")
        else:
            meta = params.get("_meta")
            info = meta.get(CLIENT_INFO_META_KEY) if isinstance(meta, dict) else None
        info = info if isinstance(info, dict) else {}
        bearer = _first_bearer(scope.get("headers", []))
        user_agent = _first_header(scope.get("headers", []), b"user-agent") or None
        name = _text(info.get("name"))
        version = _text(info.get("version"))
        if not bearer or not (name or user_agent):
            return None
        memo = _memo_key(bearer, name, version, user_agent)
        if initialize:
            return partial(_remember, bearer, name, version, user_agent, memo=memo)
        if _recently_remembered(memo):
            return None
        return partial(_remember, bearer, name, version, user_agent, fallback_only=name is None, memo=memo)
    except Exception as exc:  # noqa: BLE001
        logger.debug("MCP client name capture: could not read the request (%s)", type(exc).__name__)
        return None


def _memo_key(bearer: str, name: str | None, version: str | None, user_agent: str | None) -> tuple[str, str]:
    client = "\0".join((name or "", version or "", user_agent or ""))
    return (
        hashlib.sha256(bearer.encode("utf-8")).hexdigest(),
        hashlib.sha256(client.encode("utf-8")).hexdigest(),
    )


def _recently_remembered(memo: tuple[str, str]) -> bool:
    token, client = memo
    last = _REMEMBERED.get(token)
    return last is not None and last[0] == client and time.monotonic() - last[1] < MEMO_SECONDS


def _mark_remembered(memo: tuple[str, str]) -> None:
    token, client = memo
    if token not in _REMEMBERED and len(_REMEMBERED) >= MEMO_MAX_ENTRIES:
        _REMEMBERED.clear()
    _REMEMBERED[token] = (client, time.monotonic())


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


def _remember(
    bearer: str,
    name: str | None,
    version: str | None,
    user_agent: str | None,
    *,
    fallback_only: bool = False,
    memo: tuple[str, str] | None = None,
) -> None:
    from app.auth.pat_resolver import resolve_token_to_user
    from src.product_events import client_names
    from src.product_events.schema import normalise_client

    if not client_names.available():
        return
    user, _reason = resolve_token_to_user(None, bearer)
    if user is None:
        return
    key = client_names.credential_key_for_token(bearer)
    stored = (client_names.lookup(key) or {}).get("client_name") if fallback_only else None
    settled = True
    if not fallback_only or (normalise_client(None, user_agent) and not stored):
        settled = client_names.remember(
            credential_key=key,
            client_name=name,
            client_version=version,
            user_agent=user_agent,
        )
    if memo is not None and settled:
        _mark_remembered(memo)


async def _run_quietly(call: Callable[[], None]) -> None:
    try:
        await asyncio.to_thread(call)
    except Exception as exc:  # noqa: BLE001
        logger.warning("MCP client name capture failed (%s)", type(exc).__name__)
