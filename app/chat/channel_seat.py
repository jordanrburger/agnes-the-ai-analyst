from __future__ import annotations

import asyncio
import re
from typing import Any

_ERROR_CODE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


class ChannelSeatRefused(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ChannelBufferSink:
    supports_approvals = False

    def __init__(self, turn_id: str) -> None:
        self.turn_id = turn_id
        self.answer = ""
        self.error_code: str | None = None
        self.done = asyncio.Event()
        self.completed = False

    async def send_json(self, frame: dict[str, Any]) -> None:
        kind = frame.get("type")
        if kind not in ("assistant_message", "error", "done"):
            return
        frame_turn = frame.get("turn_id")
        if frame_turn not in (None, self.turn_id):
            return
        if kind == "assistant_message":
            content = frame.get("content")
            if isinstance(content, str) and content:
                self.answer = content
        elif kind == "error":
            code = str(frame.get("kind") or "")
            self.error_code = code if _ERROR_CODE.fullmatch(code) else "turn_error"
        else:
            self.completed = True
            self.done.set()

    async def close(self) -> None:
        self.done.set()


def is_seat_sink(sink: object) -> bool:
    return isinstance(sink, ChannelBufferSink)
