from __future__ import annotations

from starlette.types import ASGIApp, Message, Receive, Scope, Send


class _HeadAnswered(Exception):
    pass


class HeadAsGetMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "HEAD":
            await self.app(scope, receive, send)
            return

        async def send_as_head(message: Message) -> None:
            scope["method"] = "HEAD"
            try:
                await send(message)
            finally:
                scope["method"] = "GET"

        async def send_headers_only(message: Message) -> None:
            if message["type"] in ("http.response.body", "http.response.pathsend"):
                await send_as_head({"type": "http.response.body", "body": b"", "more_body": False})
                raise _HeadAnswered()
            await send_as_head(message)

        scope["method"] = "GET"
        try:
            await self.app(scope, receive, send_headers_only)
        except* _HeadAnswered:
            pass
        finally:
            scope["method"] = "HEAD"
