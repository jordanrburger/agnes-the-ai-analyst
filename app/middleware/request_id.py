from __future__ import annotations

import json
import logging
import uuid

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.logging_config import request_id_var

_MAX_RID_LEN = 64
_MAX_ERROR_BODY = 256 * 1024
_ALLOWED = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_")
_BODY_HEADERS = (
    "content-length",
    "content-encoding",
    "content-range",
    "etag",
    "content-md5",
    "digest",
    "content-digest",
)
logger = logging.getLogger(__name__)


def _sanitize(rid: str) -> str:
    cleaned = "".join(c for c in rid if c in _ALLOWED)[:_MAX_RID_LEN]
    return cleaned or uuid.uuid4().hex[:12]


def _json_error(body: bytes, rid: str) -> bytes:
    data = json.loads(body)
    if not isinstance(data, dict):
        data = {"detail": data}
    data["request_id"] = rid
    return bytes(JSONResponse(data).body)


async def _error_body(headers: MutableHeaders, body: bytes, rid: str) -> tuple[str, bytes]:
    content_type = headers.get("content-type", "")
    media_type = content_type.partition(";")[0].strip().lower()
    if body and headers.get("content-encoding", "identity") == "identity":
        if media_type == "application/json" or media_type.endswith("+json"):
            try:
                return content_type, await run_in_threadpool(_json_error, body, rid)
            except (ValueError, RecursionError):
                pass
        if media_type == "text/html":
            request_id_field = b'"request_id":' + json.dumps(rid).encode()
            if request_id_field not in body:
                reference = f"<p>Reference: {rid}</p>".encode()
                end = body.lower().rfind(b"</body>")
                body = body + reference if end == -1 else body[:end] + reference + body[end:]
            return content_type, body
        if media_type == "text/plain":
            return content_type, body + f"\nReference: {rid}\n".encode()
    return "application/json", bytes(JSONResponse({"detail": "Internal server error", "request_id": rid}).body)


class RequestIdMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        rid_header: str | None = None
        for k, v in scope.get("headers", []):
            if k == b"x-request-id":
                rid_header = v.decode("latin-1", errors="replace")
                break
        rid = _sanitize(rid_header) if rid_header else uuid.uuid4().hex[:12]
        token = request_id_var.set(rid)
        scope["agnes_request_id"] = rid

        started = False
        pending: Message | None = None
        error_body = bytearray()
        replaced = False

        async def send_error(start: Message, body: bytes) -> None:
            nonlocal started, pending, replaced
            headers = MutableHeaders(scope=start)
            content_type, content = await _error_body(headers, body, rid)
            for name in _BODY_HEADERS:
                del headers[name]
            headers["content-type"] = content_type
            headers["content-length"] = str(len(content))
            start.pop("trailers", None)
            started = replaced = True
            pending = None
            await send(start)
            await send({"type": "http.response.body", "body": content if scope["method"] != "HEAD" else b""})

        async def send_wrapper(message: Message) -> None:
            nonlocal pending, started
            kind = message["type"]
            if replaced:
                return
            if kind == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["x-request-id"] = rid
                if 500 <= message["status"] < 600:
                    if scope["method"] != "HEAD":
                        pending = message
                        return
                    del headers["content-length"]
                started = True
            elif pending is not None and kind == "http.response.body":
                chunk = message.get("body", b"")
                if len(error_body) + len(chunk) > _MAX_ERROR_BODY:
                    await send_error(pending, b"")
                else:
                    error_body.extend(chunk)
                    if not message.get("more_body", False):
                        await send_error(pending, bytes(error_body))
                return
            elif pending is not None and kind == "http.response.pathsend":
                await send_error(pending, b"")
                return
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            if not started:
                logger.exception("HTTP error response failed")
                await send_error(
                    pending
                    or {"type": "http.response.start", "status": 500, "headers": [(b"x-request-id", rid.encode())]},
                    b"",
                )
            raise
        finally:
            request_id_var.reset(token)
