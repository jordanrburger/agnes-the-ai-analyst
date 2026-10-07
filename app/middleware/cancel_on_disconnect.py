from __future__ import annotations

from collections import deque

import anyio
from starlette._utils import create_collapsing_task_group
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_DISCONNECT: Message = {"type": "http.disconnect"}


class CancelOnDisconnectMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        inbound: deque[Message] = deque()
        arrived = anyio.Event()
        disconnected = False
        response_started = False
        response_complete = False

        async def guarded_send(message: Message) -> None:
            nonlocal response_started, response_complete
            message_type = message["type"]
            if message_type == "http.response.start":
                response_started = True
            elif (
                message_type == "http.response.pathsend"
                or message_type == "http.response.body"
                and not message.get("more_body", False)
            ):
                response_complete = True
            await send(message)

        async def forwarded_receive() -> Message:
            nonlocal arrived
            while not inbound:
                if disconnected:
                    return dict(_DISCONNECT)
                await arrived.wait()
                arrived = anyio.Event()
            return inbound.popleft()

        async with create_collapsing_task_group() as task_group:

            async def watch() -> None:
                nonlocal disconnected
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        disconnected = True
                        arrived.set()
                        if response_started and not response_complete:
                            task_group.cancel_scope.cancel()
                        return
                    inbound.append(message)
                    arrived.set()

            task_group.start_soon(watch)
            try:
                await self.app(scope, forwarded_receive, guarded_send)
            finally:
                task_group.cancel_scope.cancel()
