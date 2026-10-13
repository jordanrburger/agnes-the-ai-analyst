from __future__ import annotations

import json
import logging

import anyio
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from src.sharepoint_access.turn_marks import TurnMarksUnavailable, collecting, flush

logger = logging.getLogger(__name__)

_UNAVAILABLE_BODY = json.dumps(
    {
        "detail": {
            "code": "turn_marks_unavailable",
            "message": "SharePoint content could not be recorded for this chat turn, so it is not returned.",
            "hint": "Try again in a moment; if it keeps failing, ask an admin to check the server.",
        }
    }
).encode("utf-8")


class SharePointTurnMarksMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        state = scope.setdefault("state", {})
        with collecting(state=state) as collector:
            replaced = False

            async def send_marked(message: Message) -> None:
                nonlocal replaced
                if replaced:
                    return
                if message["type"] == "http.response.start" and not collector.empty:
                    try:
                        await anyio.to_thread.run_sync(flush, collector)
                    except TurnMarksUnavailable:
                        replaced = True
                        collector.clear()
                        await send(
                            {
                                "type": "http.response.start",
                                "status": 503,
                                "headers": [
                                    (b"content-type", b"application/json"),
                                    (b"content-length", str(len(_UNAVAILABLE_BODY)).encode("ascii")),
                                ],
                            }
                        )
                        await send({"type": "http.response.body", "body": _UNAVAILABLE_BODY})
                        return
                await send(message)

            await self.app(scope, receive, send_marked)
            if not collector.empty:
                try:
                    await anyio.to_thread.run_sync(flush, collector)
                except TurnMarksUnavailable:
                    logger.error("sharepoint turn marks: content streamed before its turn could be recorded")
