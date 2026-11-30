from __future__ import annotations

import json
import re

from starlette.types import ASGIApp, Receive, Scope, Send

from app.middleware.csrf_origin import _DATA_APP_PROXY_PATH_RE
from app.middleware.view_as_readonly import _routed_path

NUL_REFUSAL = {"detail": "Text cannot contain the NUL character (U+0000).", "error": "nul_character"}


class NulCharacterRefused(Exception):
    pass


BODY_SCANNED_PATHS = frozenset(
    {
        "/auth/token",
        "/auth/password/login",
        "/auth/password/login/web",
        "/api/mcp/http/register",
        "/api/mcp/http/token",
        "/api/mcp/http/revoke",
    }
)
BODY_SCAN_LIMIT = 65536
BODY_TOO_LARGE = {"detail": "Request body is too large.", "error": "body_too_large"}
_JSON_ESCAPED_NUL = re.compile(rb"(?<!\\)(?:\\\\)*\\u0000", re.IGNORECASE)


def body_has_nul(body: bytes, content_type: str) -> bool:
    if b"\x00" in body:
        return True
    media_type = content_type.split(";", 1)[0].strip().lower()
    if media_type == "multipart/form-data":
        return False
    is_json = media_type == "application/json" or media_type.endswith("+json")
    is_urlencoded = media_type == "application/x-www-form-urlencoded"
    if not is_urlencoded and _JSON_ESCAPED_NUL.search(body) is not None:
        return True
    return not is_json and b"%00" in body


def url_has_nul(scope: Scope) -> bool:
    if scope.get("agnes_artifacts_host"):
        return False
    path = scope.get("path", "")
    proxied = _DATA_APP_PROXY_PATH_RE.match(path)
    if proxied:
        from src.data_apps.spec import RESERVED_SLUGS

        slug = proxied.group(0).split("/")[2]
        if slug not in RESERVED_SLUGS:
            return "\x00" in slug
    query = scope.get("query_string") or b""
    return "\x00" in path or b"\x00" in query or b"%00" in query


def is_nul_rejection(exc: BaseException) -> bool:
    import psycopg

    orig = getattr(exc, "orig", exc)
    if isinstance(orig, psycopg.errors.UntranslatableCharacter):
        return "\\u0000" in str(orig)
    return type(orig) is psycopg.DataError and "NUL (0x00)" in str(orig)


async def _buffer_body(receive: Receive) -> tuple[list[dict], bytes, bool]:
    messages: list[dict] = []
    chunks: list[bytes] = []
    size = 0
    while True:
        message = await receive()
        messages.append(message)
        if message["type"] == "http.disconnect":
            return messages, b"".join(chunks), False
        chunk = message.get("body", b"")
        chunks.append(chunk)
        size += len(chunk)
        if size > BODY_SCAN_LIMIT:
            return messages, b"".join(chunks), True
        if not message.get("more_body"):
            return messages, b"".join(chunks), False


def _replay(messages: list[dict], receive: Receive) -> Receive:
    async def replay() -> dict:
        if messages:
            return messages.pop(0)
        return await receive()

    return replay


async def _refuse(send: Send, status: int = 422, payload: dict = NUL_REFUSAL) -> None:
    body = json.dumps(payload).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
        }
    )
    await send({"type": "http.response.body", "body": body})


class NulCharacterMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if url_has_nul(scope):
            await _refuse(send)
            return
        if scope["method"] == "POST" and _routed_path(scope) in BODY_SCANNED_PATHS:
            messages, body, oversized = await _buffer_body(receive)
            if oversized:
                await _refuse(send, 413, BODY_TOO_LARGE)
                return
            content_type = next((v for k, v in scope["headers"] if k == b"content-type"), b"").decode("latin-1").lower()
            if body_has_nul(body, content_type):
                await _refuse(send)
                return
            receive = _replay(messages, receive)
        await self.app(scope, receive, send)
