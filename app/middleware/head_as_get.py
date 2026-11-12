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

        inner = dict(scope)
        inner["method"] = "GET"
        inner["agnes_head"] = True

        def publish() -> None:
            scope.update({key: value for key, value in inner.items() if key != "method"})

        async def send_headers_only(message: Message) -> None:
            publish()
            if message["type"] in ("http.response.body", "http.response.pathsend"):
                await send({"type": "http.response.body", "body": b"", "more_body": False})
                raise _HeadAnswered()
            await send(message)

        try:
            await self.app(inner, receive, send_headers_only)
        except* _HeadAnswered:
            pass
        finally:
            publish()
