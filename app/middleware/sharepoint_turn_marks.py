from __future__ import annotations

import json
import logging

import anyio
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from src.sharepoint_access.turn_marks import ManagedDocumentChatUnavailable, TurnMarksUnavailable, collecting, flush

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


_MANAGED_BODY = json.dumps(
    {
        "detail": {
            "code": "managed_documents_require_direct_read",
            "message": "Open the Collection directly to read documents under your source account.",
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
                    except TurnMarksUnavailable as exc:
                        replaced = True
                        collector.clear()
                        managed = isinstance(exc, ManagedDocumentChatUnavailable)
                        body = _MANAGED_BODY if managed else _UNAVAILABLE_BODY
                        await send(
                            {
                                "type": "http.response.start",
                                "status": 403 if managed else 503,
                                "headers": [
                                    (b"content-type", b"application/json"),
                                    (b"content-length", str(len(body)).encode("ascii")),
                                ],
                            }
                        )
                        await send({"type": "http.response.body", "body": body})
                        return
                if message["type"] == "http.response.body" and not collector.empty:
                    try:
                        await anyio.to_thread.run_sync(flush, collector)
                    except TurnMarksUnavailable:
                        replaced = True
                        collector.clear()
                        logger.error(
                            "sharepoint turn marks: a streamed response was cut off because its turn could not be recorded"
                        )
                        await send({"type": "http.response.body", "body": b"", "more_body": False})
                        return
                await send(message)

            await self.app(scope, receive, send_marked)
            if not collector.empty:
                try:
                    await anyio.to_thread.run_sync(flush, collector)
                except TurnMarksUnavailable:
                    logger.error(
                        "sharepoint turn marks: marks noted after the last response chunk could not be recorded"
                    )
