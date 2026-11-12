from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
import struct
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.api.agent_runtime import AgentRuntimePrincipal, require_agent_runtime_principal
from app.auth.access import require_agent_profiles_enabled
from app.auth.public_url import pinned_public_base_url
from app.coordination.base import CoordinationUnavailable
from app.coordination.factory import coordination
from app.roles import Role, role_enabled
from src.repositories import voice_calls_repo
from src.voice.lifecycle import AdmissionRefused, admit_call, caller_may_run_agent, finalize_call, lease_owner
from src.voice.session import VoiceSession, make_provider, voice_registry

logger = logging.getLogger(__name__)

TICKET_KEY_PREFIX = "voice-ticket:"
TICKET_TTL_SECONDS = 60
MAX_UP_FRAME_BYTES = 32 * 1024
AUTH_TIMEOUT_S = 5.0
MAX_AUTH_FRAME_CHARS = 1024
_WS_SCHEMES = {"ws": "http", "wss": "https"}
_REFUSAL_STATUS = {
    "voice_not_configured": 503,
    "instructions_unavailable": 503,
    "instructions_not_accessible": 403,
    "agent_not_accessible": 403,
    "agent_owner_deactivated": 403,
    "agent_paused": 403,
    "agent_voice_disabled": 409,
    "instructions_too_long": 409,
    "chat_session_not_found": 404,
    "chat_session_agent_mismatch": 409,
    "chat_session_not_attachable": 409,
    "line_busy": 409,
}
_REFUSAL_MESSAGES = {
    "voice_not_configured": "Voice calls are not available on this instance.",
    "instructions_unavailable": "This agent's instructions are unavailable right now.",
    "instructions_not_accessible": "You do not have access to this agent's instructions.",
    "agent_not_accessible": "You do not have access to this agent.",
    "agent_owner_deactivated": "This agent is paused: its owner's account is deactivated.",
    "agent_paused": "This agent is paused.",
    "agent_voice_disabled": "This agent does not take calls.",
    "instructions_too_long": "This agent's instructions are too long for a call.",
    "chat_session_not_found": "That chat does not exist or is not yours.",
    "chat_session_agent_mismatch": "That chat is with a different agent.",
    "chat_session_not_attachable": "A call cannot join a chat that has other participants.",
    "line_busy": "The line is busy, try again in a few minutes.",
}

router = APIRouter(prefix="/api/v1", tags=["voice"], dependencies=[Depends(require_agent_profiles_enabled)])
ws_router = APIRouter(tags=["voice"])


class VoiceTicketBody(BaseModel):
    lang: str | None = Field(default=None, max_length=35)
    chat_session_id: str | None = Field(default=None, max_length=64)


class VoiceTicketAgent(BaseModel):
    id: str
    slug: str | None = None
    name: str | None = None


class VoiceTicketResponse(BaseModel):
    """A one-shot, 60-second ticket; the call's audio WebSocket at `ws_url` sends it as its first message."""

    call_id: str
    ticket: str
    ws_url: str
    allowance_seconds: int
    agent: VoiceTicketAgent


def _refusal(exc: AdmissionRefused) -> JSONResponse:
    code = exc.code
    return JSONResponse(
        status_code=_REFUSAL_STATUS.get(code, 409),
        content={"error": code, "message": _REFUSAL_MESSAGES.get(code, "The call cannot start.")},
    )


@router.post(
    "/agents/{slug}/voice/ticket",
    status_code=201,
    response_model=VoiceTicketResponse,
    responses={
        403: {"description": "agent_not_accessible, agent_owner_deactivated or instructions_not_accessible"},
        404: {"description": "chat_session_not_found"},
        409: {
            "description": "line_busy, agent_voice_disabled, instructions_too_long, chat_session_agent_mismatch or chat_session_not_attachable"
        },
        501: {"description": "requires_postgres_backend"},
        503: {"description": "voice_not_configured or instructions_unavailable"},
    },
)
async def issue_voice_ticket(
    slug: str,
    body: VoiceTicketBody | None = None,
    principal: AgentRuntimePrincipal = Depends(require_agent_runtime_principal),
) -> Any:
    """Start a browser call to the agent: admit the call and mint the ticket that opens its audio socket.

    With `chat_session_id` (an open chat of the caller with the same agent) the call's transcript is written into
    that chat and the voice agent hears its recent messages."""
    voice_calls_repo()
    lang = body.lang if body is not None else None
    attach_session_id = body.chat_session_id if body is not None else None
    try:
        call = await asyncio.to_thread(
            admit_call,
            user=principal.user,
            agent=principal.agent,
            channel="browser",
            lang=lang,
            attach_session_id=attach_session_id,
        )
    except AdmissionRefused as exc:
        return _refusal(exc)
    ticket = secrets.token_urlsafe(32)
    payload = {"call_id": str(call["id"]), "user_id": str(principal.user["id"]), "slug": slug}
    try:
        coordination().kv_set(f"{TICKET_KEY_PREFIX}{ticket}", json.dumps(payload), ttl_s=TICKET_TTL_SECONDS)
    except CoordinationUnavailable:
        await asyncio.to_thread(finalize_call, str(call["id"]), "failed", "coordination_unavailable")
        return JSONResponse(status_code=503, content={"error": "coordination_unavailable"})
    agent = principal.agent
    return VoiceTicketResponse(
        call_id=str(call["id"]),
        ticket=ticket,
        ws_url=f"/api/v1/agents/{slug}/voice",
        allowance_seconds=int(call.get("allowance_seconds") or 0),
        agent=VoiceTicketAgent(id=str(agent["id"]), slug=agent.get("slug"), name=agent.get("name")),
    )


class BrowserTransport:
    def __init__(self, ws: WebSocket) -> None:
        self._ws = ws
        self._played: set[int] = set()
        self._reason = "client_disconnected"
        self._closed = False
        self._lock = asyncio.Lock()

    async def receive_audio(self) -> bytes | None:
        while not self._closed:
            try:
                message = await self._ws.receive()
            except (WebSocketDisconnect, RuntimeError):
                return None
            if message.get("type") == "websocket.disconnect":
                return None
            data = message.get("bytes")
            if data is not None:
                if len(data) > MAX_UP_FRAME_BYTES:
                    self._reason = "frame_too_large"
                    await self._close(1009)
                    return None
                return data
            if self._on_text(message.get("text")):
                return None
        return None

    def _on_text(self, text: str | None) -> bool:
        if not text:
            return False
        try:
            frame = json.loads(text)
        except ValueError:
            return False
        if not isinstance(frame, dict):
            return False
        if frame.get("type") == "hangup":
            self._reason = "hangup"
            return True
        mark = frame.get("mark")
        if frame.get("type") == "ack" and isinstance(mark, int) and not isinstance(mark, bool):
            self._played.add(mark)
        return False

    async def _send(self, message: dict[str, Any]) -> None:
        if self._closed:
            return
        async with self._lock:
            try:
                await self._ws.send(message)
            except (WebSocketDisconnect, RuntimeError, OSError):
                self._closed = True

    async def play(self, pcm24k: bytes, mark: int) -> None:
        await self._send({"type": "websocket.send", "bytes": struct.pack(">I", mark & 0xFFFFFFFF) + pcm24k})

    async def end_turn(self) -> None:
        return None

    async def flush(self) -> None:
        await self._send({"type": "websocket.send", "text": json.dumps({"type": "flush"})})

    def played_marks(self) -> set[int]:
        return set(self._played)

    async def send_state(self, state: str, reason: str | None = None) -> None:
        frame: dict[str, Any] = {"type": "state", "state": state}
        if reason is not None:
            frame["reason"] = reason
        await self._send({"type": "websocket.send", "text": json.dumps(frame)})

    def end_reason(self) -> str:
        return self._reason

    async def say_and_close(self, text: str) -> None:
        frame = {"type": "error", "error": "call_failed", "message": text}
        await self._send({"type": "websocket.send", "text": json.dumps(frame)})
        await self.close()

    async def close(self) -> None:
        await self._close(1000)

    async def _close(self, code: int) -> None:
        if self._closed:
            return
        self._closed = True
        with contextlib.suppress(Exception):
            await self._ws.close(code=code)


def _consume_ticket(ticket: str) -> dict[str, str] | None:
    raw = coordination().kv_delete(f"{TICKET_KEY_PREFIX}{ticket}")
    if raw is None:
        return None
    try:
        claims = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(claims, dict) or not all(isinstance(claims.get(k), str) for k in ("call_id", "user_id", "slug")):
        return None
    return claims


def _expected_origin(ws: WebSocket) -> str:
    parts = urlsplit(pinned_public_base_url() or str(ws.base_url))
    scheme = _WS_SCHEMES.get(parts.scheme, parts.scheme)
    return f"{scheme}://{parts.netloc}".lower()


def _origin_allowed(ws: WebSocket) -> bool:
    origin = (ws.headers.get("origin") or "").strip().rstrip("/").lower()
    return bool(origin) and origin == _expected_origin(ws)


def _ringing_call(call_id: str, user_id: str) -> dict | None:
    call = voice_calls_repo().get(call_id)
    if call is None or call.get("state") != "ringing" or str(call.get("caller_user_id")) != user_id:
        return None
    if call.get("channel") != "browser":
        return None
    return call


def _caller_still_allowed(call: dict) -> bool:
    from src.repositories import agents_repo, users_repo

    user = users_repo().get_by_id(str(call["caller_user_id"]))
    agent = agents_repo().get_by_id(str(call["agent_id"]))
    if user is None or agent is None:
        return False
    return caller_may_run_agent(dict(user), dict(agent))


async def _read_auth_ticket(ws: WebSocket) -> str | None:
    try:
        message = await asyncio.wait_for(ws.receive(), timeout=AUTH_TIMEOUT_S)
    except (TimeoutError, WebSocketDisconnect, RuntimeError):
        return None
    text = message.get("text")
    if not text or len(text) > MAX_AUTH_FRAME_CHARS:
        return None
    try:
        frame = json.loads(text)
    except ValueError:
        return None
    if not isinstance(frame, dict) or frame.get("type") != "auth":
        return None
    ticket = frame.get("ticket")
    return ticket if isinstance(ticket, str) and ticket else None


async def _close(ws: WebSocket, code: int, reason: str) -> None:
    with contextlib.suppress(Exception):
        await ws.close(code=code, reason=reason)


@ws_router.websocket("/api/v1/agents/{slug}/voice")
async def voice_call_socket(ws: WebSocket, slug: str) -> None:
    if not role_enabled(Role.GATEWAY) or voice_registry().draining:
        await ws.close(code=4503, reason="voice_gateway_unavailable")
        return
    await ws.accept()
    ticket = await _read_auth_ticket(ws)
    if ticket is None:
        await _close(ws, 4401, "missing_or_invalid_auth")
        return
    try:
        claims = _consume_ticket(ticket)
    except CoordinationUnavailable:
        await _close(ws, 4503, "coordination_unavailable")
        return
    if claims is None:
        await _close(ws, 4401, "invalid_or_expired_ticket")
        return
    call_id = claims["call_id"]
    if claims["slug"] != slug or not _origin_allowed(ws):
        await asyncio.to_thread(finalize_call, call_id, "failed", "ticket_refused")
        await _close(ws, 4403, "forbidden")
        return
    call = await asyncio.to_thread(_ringing_call, call_id, claims["user_id"])
    if call is None:
        await _close(ws, 4403, "call_not_ringing")
        return
    if not await asyncio.to_thread(_caller_still_allowed, call):
        await asyncio.to_thread(finalize_call, call_id, "failed", "agent_not_accessible")
        await _close(ws, 4403, "agent_not_accessible")
        return
    session = VoiceSession(call, BrowserTransport(ws), make_provider(), process_id=lease_owner())
    await session.run()
