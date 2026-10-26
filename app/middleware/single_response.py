from __future__ import annotations

from starlette.types import ASGIApp, Message, Receive, Scope, Send


class SingleResponseMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = False
        dropping = False

        async def send_once(message: Message) -> None:
            nonlocal started, dropping
            if message["type"] == "http.response.start":
                if started:
                    dropping = True
                    return
                started = True
            elif dropping and message["type"] == "http.response.body":
                return
            await send(message)

        await self.app(scope, receive, send_once)
