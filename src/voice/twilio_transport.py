from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import json
import logging
from collections.abc import Callable
from typing import Any

from starlette.websockets import WebSocket, WebSocketDisconnect

from src.voice.audio import PhoneDownlink, PhoneUplink

logger = logging.getLogger(__name__)

MAX_STREAM_MESSAGE_BYTES = 64 * 1024


def hangup_call(call_sid: str) -> bool:
    from src.voice.config import twilio_credentials
    from src.voice.twilio import TwilioClient

    credentials = twilio_credentials()
    if credentials is None:
        return False
    return TwilioClient(*credentials).hangup(call_sid)


def _mark_id(message: dict[str, Any]) -> int | None:
    mark = message.get("mark")
    name = mark.get("name") if isinstance(mark, dict) else None
    if not isinstance(name, str) or not name.isdigit():
        return None
    return int(name)


class TwilioTransport:
    def __init__(self, ws: WebSocket, stream_sid: str, *, call_id: str, call_sid: str) -> None:
        self._ws = ws
        self._stream_sid = stream_sid
        self._call_id = call_id
        self._call_sid = call_sid
        self._uplink = PhoneUplink()
        self._downlink = PhoneDownlink()
        self._sent: set[int] = set()
        self._played: set[int] = set()
        self._cleared: set[int] = set()
        self._reason = "hangup"
        self._stopped = False
        self._fallback = False
        self._closed = False
        self._lock = asyncio.Lock()
        self.on_mark: Callable[[], None] | None = None

    async def receive_audio(self) -> bytes | None:
        while not self._closed:
            try:
                message = await self._ws.receive()
            except (WebSocketDisconnect, RuntimeError):
                return None
            if message.get("type") == "websocket.disconnect":
                return None
            text = message.get("text")
            if text is None:
                continue
            if len(text) > MAX_STREAM_MESSAGE_BYTES:
                self._reason = "frame_too_large"
                return None
            audio = self._on_message(text)
            if self._stopped:
                return None
            if audio:
                return audio
        return None

    def _on_message(self, text: str) -> bytes | None:
        try:
            message = json.loads(text)
        except ValueError:
            return None
        if not isinstance(message, dict):
            return None
        event = message.get("event")
        if event == "media":
            media = message.get("media")
            payload = media.get("payload") if isinstance(media, dict) else None
            if not isinstance(payload, str):
                return None
            try:
                ulaw = base64.b64decode(payload, validate=True)
            except (binascii.Error, ValueError):
                return None
            return self._uplink.process(ulaw)
        if event == "mark":
            mark = _mark_id(message)
            if mark is None:
                return None
            if mark in self._cleared:
                self._cleared.discard(mark)
            else:
                self._played.add(mark)
                if self.on_mark is not None:
                    self.on_mark()
            return None
        if event == "stop":
            self._stopped = True
            self._reason = "hangup"
        return None

    async def _send(self, message: dict[str, Any]) -> None:
        if self._closed:
            return
        async with self._lock:
            try:
                await self._ws.send_text(json.dumps(message))
            except (WebSocketDisconnect, RuntimeError, OSError):
                self._closed = True

    async def _send_frames(self, frames: list[bytes]) -> None:
        for frame in frames:
            await self._send(
                {
                    "event": "media",
                    "streamSid": self._stream_sid,
                    "media": {"payload": base64.b64encode(frame).decode("ascii")},
                }
            )

    async def play(self, pcm24k: bytes, mark: int) -> None:
        self._downlink.push(pcm24k)
        await self._send_frames(self._downlink.pop_frames())
        self._sent.add(mark)
        await self._send({"event": "mark", "streamSid": self._stream_sid, "mark": {"name": str(mark)}})

    async def end_turn(self) -> None:
        await self._send_frames(self._downlink.finish())

    async def flush(self) -> None:
        self._downlink.clear()
        self._cleared |= self._sent - self._played
        await self._send({"event": "clear", "streamSid": self._stream_sid})

    def played_marks(self) -> set[int]:
        return set(self._played)

    async def send_state(self, state: str, reason: str | None = None) -> None:
        return None

    def end_reason(self) -> str:
        return self._reason

    async def say_and_close(self, text: str) -> None:
        self._fallback = True
        await self._close_socket()

    async def close(self) -> None:
        await self.end_turn()
        if not (self._fallback or self._stopped):
            await self._hang_up()
        await self._close_socket()

    async def _hang_up(self) -> None:
        try:
            done = await asyncio.to_thread(hangup_call, self._call_sid)
        except Exception:
            logger.warning("voice call %s: Twilio hang-up failed", self._call_id, exc_info=True)
            done = False
        if done:
            return
        from src.repositories import voice_calls_repo

        with contextlib.suppress(Exception):
            await asyncio.to_thread(voice_calls_repo().set_hangup_pending, self._call_id, True)

    async def _close_socket(self) -> None:
        if self._closed:
            return
        self._closed = True
        with contextlib.suppress(Exception):
            await self._ws.close(code=1000)
