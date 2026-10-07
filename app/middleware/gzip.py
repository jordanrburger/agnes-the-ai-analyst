from __future__ import annotations

from starlette.datastructures import Headers
from starlette.middleware.gzip import GZipResponder, IdentityResponder
from starlette.types import ASGIApp, Message, Receive, Scope, Send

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


def is_compressible_content_type(content_type: str) -> bool:
    media_type = content_type.split(";", 1)[0].strip().lower()
    if not media_type or media_type in _NEVER_COMPRESSED_MEDIA_TYPES:
        return False
    if media_type.startswith("text/"):
        return True
    return media_type in _COMPRESSIBLE_MEDIA_TYPES or media_type.endswith(("+json", "+xml"))


class _ContentTypeGZipResponder(GZipResponder):
    async def send_with_compression(self, message: Message) -> None:
        await super().send_with_compression(message)
        if message["type"] == "http.response.start":
            headers = Headers(raw=message["headers"])
            partial_content = message.get("status") == 206 or "content-range" in headers
            self.content_type_is_excluded = (
                self.content_type_is_excluded
                or partial_content
                or not is_compressible_content_type(headers.get("content-type", ""))
            )


class ContentTypeGZipMiddleware:
    def __init__(self, app: ASGIApp, minimum_size: int = 1024, compresslevel: int = 6) -> None:
        self.app = app
        self.minimum_size = minimum_size
        self.compresslevel = compresslevel

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        responder: ASGIApp
        if "gzip" in Headers(scope=scope).get("Accept-Encoding", ""):
            responder = _ContentTypeGZipResponder(self.app, self.minimum_size, compresslevel=self.compresslevel)
        else:
            responder = IdentityResponder(self.app, self.minimum_size)
        await responder(scope, receive, send)
