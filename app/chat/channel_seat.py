from __future__ import annotations

import asyncio
import re
from typing import Any

_ERROR_CODE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
SCRATCH_NOTE_MAX_CHARS = 120
_SCRATCH_LEAD_IN = re.compile(
    r"^(let me|let's|i'll|i will|i'm going to|i am going to|i need to|first,|now,|next,|checking|looking|searching|"
    r"fetching|querying|pulling|running|reading|opening|trying)\b",
    re.IGNORECASE,
)


def scratch_filter_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("channel_answer_scratch_filter"))


def is_scratch_note(text: str) -> bool:
    return (
        bool(text)
        and "\n" not in text
        and len(text) <= SCRATCH_NOTE_MAX_CHARS
        and _SCRATCH_LEAD_IN.match(text) is not None
    )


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
        self._segment = ""
        self._scratch: list[str] = []

    async def send_json(self, frame: dict[str, Any]) -> None:
        kind = frame.get("type")
        frame_turn = frame.get("turn_id")
        if frame_turn not in (None, self.turn_id):
            return
        if kind == "token":
            self._segment += str(frame.get("text") or "")
            return
        if kind == "tool_call":
            note = self._segment.strip()
            if is_scratch_note(note) and scratch_filter_enabled():
                self._scratch.append(note)
            self._segment = ""
            return
        if kind not in ("assistant_message", "error", "done"):
            return
        if kind == "assistant_message":
            content = frame.get("content")
            if isinstance(content, str) and content:
                self.answer = self._without_scratch(content)
        elif kind == "error":
            code = str(frame.get("kind") or "")
            self.error_code = code if _ERROR_CODE.fullmatch(code) else "turn_error"
        else:
            self.completed = True
            self.done.set()

    def _without_scratch(self, content: str) -> str:
        kept = content
        for note in self._scratch:
            for joined in (note + "\n\n", "\n\n" + note):
                if joined in kept:
                    kept = kept.replace(joined, "", 1)
                    break
        return kept.strip() or content

    async def close(self) -> None:
        self.done.set()


def is_seat_sink(sink: object) -> bool:
    return isinstance(sink, ChannelBufferSink)
