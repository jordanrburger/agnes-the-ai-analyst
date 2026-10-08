from __future__ import annotations

from functools import partial

from starlette._utils import create_collapsing_task_group
from starlette.responses import FileResponse
from starlette.types import Receive, Scope, Send


class DisconnectAwareFileResponse(FileResponse):
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await super().__call__(scope, receive, send)
            return
        background = self.background
        self.background = None
        try:
            async with create_collapsing_task_group() as task_group:

                async def wrap(func) -> None:
                    await func()
                    task_group.cancel_scope.cancel()

                task_group.start_soon(wrap, partial(super().__call__, scope, receive, send))
                await wrap(partial(self._listen_for_disconnect, receive))
        finally:
            self.background = background
        if background is not None:
            await background()

    @staticmethod
    async def _listen_for_disconnect(receive: Receive) -> None:
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
