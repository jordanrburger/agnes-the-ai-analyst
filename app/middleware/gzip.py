from __future__ import annotations

from starlette.datastructures import Headers
from starlette.middleware.gzip import GZipResponder, IdentityResponder
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.middleware.request_id import should_annotate_error

_COMPRESSIBLE_MEDIA_TYPES = frozenset(
    {
        "application/json",
        "application/javascript",
        "application/x-javascript",
        "application/ecmascript",
        "application/xml",
        "application/xhtml+xml",
        "application/x-ndjson",
        "application/ld+json",
        "application/manifest+json",
        "application/wasm",
        "image/svg+xml",
    }
)
_NEVER_COMPRESSED_MEDIA_TYPES = frozenset({"text/event-stream"})


def _media_type(content_type: str) -> str:
    return content_type.split(";", 1)[0].strip().lower()


def is_compressible_content_type(content_type: str) -> bool:
    media_type = _media_type(content_type)
    if not media_type or media_type in _NEVER_COMPRESSED_MEDIA_TYPES:
        return False
    if media_type.startswith("text/"):
        return True
    return media_type in _COMPRESSIBLE_MEDIA_TYPES or media_type.endswith(("+json", "+xml"))


def _streams_events(headers: Headers) -> bool:
    return (
        _media_type(headers.get("content-type", "")) in _NEVER_COMPRESSED_MEDIA_TYPES
        or headers.get("x-accel-buffering", "").strip().lower() == "no"
    )


async def _send_start_now(responder: IdentityResponder) -> None:
    responder.started = True
    await responder.send(responder.initial_message)


async def _sent_after_early_start(responder: IdentityResponder, message: Message) -> bool:
    if message["type"] == "http.response.pathsend" and responder.started:
        await responder.send(message)
        return True
    return False


def _start_once_before_body(responder: IdentityResponder, send: Send) -> Send:
    started = False

    async def ordered(message: Message) -> None:
        nonlocal started
        if message["type"] == "http.response.start":
            if started:
                return
            started = True
        elif not started and message["type"] in ("http.response.body", "http.response.pathsend"):
            started = True
            await send(responder.initial_message)
        await send(message)

    return ordered


class _ContentTypeGZipResponder(GZipResponder):
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        self.scope = scope
        await super().__call__(scope, receive, send)

    async def send_with_compression(self, message: Message) -> None:
        if await _sent_after_early_start(self, message):
            return
        await super().send_with_compression(message)
        if message["type"] == "http.response.start":
            headers = Headers(raw=message["headers"])
            partial_content = message.get("status") == 206 or "content-range" in headers
            self.content_type_is_excluded = (
                self.content_type_is_excluded
                or partial_content
                or should_annotate_error(self.scope, message["status"], headers)
                or not is_compressible_content_type(headers.get("content-type", ""))
                or _streams_events(headers)
            )
            if _streams_events(headers):
                await _send_start_now(self)


class _EventStreamIdentityResponder(IdentityResponder):
    async def send_with_compression(self, message: Message) -> None:
        if await _sent_after_early_start(self, message):
            return
        await super().send_with_compression(message)
        if message["type"] == "http.response.start" and _streams_events(Headers(raw=message["headers"])):
            await _send_start_now(self)


class ContentTypeGZipMiddleware:
    def __init__(self, app: ASGIApp, minimum_size: int = 1024, compresslevel: int = 6) -> None:
        self.app = app
        self.minimum_size = minimum_size
        self.compresslevel = compresslevel

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        responder: IdentityResponder
        if "gzip" in Headers(scope=scope).get("Accept-Encoding", ""):
            responder = _ContentTypeGZipResponder(self.app, self.minimum_size, compresslevel=self.compresslevel)
        else:
            responder = _EventStreamIdentityResponder(self.app, self.minimum_size)
        await responder(scope, receive, _start_once_before_body(responder, send))
