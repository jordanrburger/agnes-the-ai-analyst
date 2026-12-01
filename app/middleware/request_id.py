from __future__ import annotations

import json
import logging
import uuid

from anyio import BrokenWorkerProcess, to_process
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.logging_config import request_id_var

_MAX_RID_LEN = 64
_THREAD_JSON_LIMIT = 1024 * 1024
PRESERVE_ERROR_BODY = "agnes_preserve_error_body"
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


def forward_request_id(headers: dict[str, str]) -> None:
    rid = request_id_var.get()
    if rid:
        headers["x-request-id"] = rid


def preserve_error_body(scope: Scope, response: Response) -> Response:
    if 500 <= response.status_code < 600:
        scope.setdefault("state", {})[PRESERVE_ERROR_BODY] = True
    return response


def should_annotate_error(scope: Scope, status: int, headers: Headers) -> bool:
    return (
        500 <= status < 600
        and not scope.get("state", {}).get(PRESERVE_ERROR_BODY)
        and headers.get("content-type", "").partition(";")[0].strip().lower() != "application/scim+json"
    )


def _sanitize(rid: str) -> str:
    cleaned = "".join(c for c in rid if c in _ALLOWED)[:_MAX_RID_LEN]
    return cleaned or uuid.uuid4().hex[:12]


def _json_error(body: bytes, rid: str) -> bytes:
    data = json.loads(body)
    if not isinstance(data, dict):
        data = {"detail": data}
    data["request_id"] = rid
    return bytes(JSONResponse(data).body)


async def _rewrite_json_error(body: bytes, rid: str) -> bytes:
    if len(body) > _THREAD_JSON_LIMIT:
        try:
            return await to_process.run_sync(_json_error, body, rid, cancellable=True)
        except (BrokenWorkerProcess, OSError):
            logger.warning("JSON error response worker unavailable", exc_info=True)
    return await run_in_threadpool(_json_error, body, rid)


async def _error_body(headers: MutableHeaders, body: bytes, rid: str, status: int) -> tuple[str, bytes]:
    content_type = headers.get("content-type", "")
    media_type = content_type.partition(";")[0].strip().lower()
    if body and headers.get("content-encoding", "identity") == "identity":
        if media_type == "application/json" or media_type.endswith("+json"):
            try:
                return content_type, await _rewrite_json_error(body, rid)
            except (ValueError, RecursionError):
                pass
        if media_type == "text/html":
            reference = f"<p>Reference: {rid}</p>".encode()
            end = body.lower().rfind(b"</body>")
            return content_type, body + reference if end == -1 else body[:end] + reference + body[end:]
        if media_type == "text/plain":
            return content_type, body + f"\nReference: {rid}\n".encode()
    detail = "Internal server error" if status == 500 else "Server error"
    return "application/json", bytes(JSONResponse({"detail": detail, "request_id": rid}).body)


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
        scope.setdefault("state", {})

        started = False
        pending: Message | None = None
        error_body = bytearray()
        declared_length = 0
        replaced = False

        async def send_error(start: Message, body: bytes) -> None:
            nonlocal started, pending, replaced
            headers = MutableHeaders(scope=start)
            content_type, content = await _error_body(headers, body, rid, start["status"])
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
            nonlocal declared_length, pending, started
            kind = message["type"]
            if replaced:
                return
            if kind == "http.response.start":
                message.setdefault("headers", [])
                headers = MutableHeaders(scope=message)
                headers["x-request-id"] = rid
                if should_annotate_error(scope, message["status"], headers):
                    if scope["method"] != "HEAD":
                        pending = message
                        try:
                            declared_length = int(headers.get("content-length", "0"))
                        except ValueError:
                            declared_length = 0
                        return
                    del headers["content-length"]
                started = True
            elif pending is not None and kind == "http.response.body":
                chunk = message.get("body", b"")
                if not message.get("more_body", False):
                    if error_body:
                        error_body.extend(chunk)
                        chunk = error_body
                    await send_error(pending, bytes(chunk))
                elif declared_length and len(error_body) + len(chunk) <= declared_length:
                    error_body.extend(chunk)
                else:
                    await send_error(pending, b"")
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
