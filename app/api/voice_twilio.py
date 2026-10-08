from __future__ import annotations

import asyncio
import hmac
import json
import logging
import math
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import sqlalchemy as sa
from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response
from starlette.requests import HTTPConnection

from app.auth.public_url import pinned_public_base_url
from app.coordination.base import CoordinationUnavailable
from app.coordination.factory import coordination
from app.roles import Role, role_enabled
from src.audit_helpers import log_safe
from src.repositories import RequiresPostgresBackend, voice_calls_repo
from src.voice.config import twilio_credentials
from src.voice.enrolment import normalize_e164
from src.voice.lifecycle import (
    AdmissionRefused,
    admit_call,
    finalize_call,
    lease_owner,
    new_call_id,
    request_stop,
    stream_start_refusal,
)
from src.voice.prompt import apology_text
from src.voice.session import VoiceSession, make_provider, voice_registry
from src.voice.twilio import twiml_connect_stream, twiml_say_hangup, validate_signature
from src.voice.twilio_transport import TwilioTransport

logger = logging.getLogger(__name__)

STREAM_KEY_PREFIX = "voice-stream:"
STREAM_TOKEN_TTL_SECONDS = 60
STREAM_START_TIMEOUT_S = 10.0
STREAM_PATH = "/api/voice/twilio/stream"
FAILED_ATTESTATION_PREFIX = "TN-Validation-Failed"
TWILIO_TERMINAL_STATUSES = ("completed", "busy", "failed", "no-answer", "canceled")
_HTTP_SCHEMES = {"ws": "http", "wss": "https", "http": "http", "https": "https"}
_WS_SCHEMES = {"http": "ws", "https": "wss", "ws": "ws", "wss": "wss"}
_BUSY_REASONS = dict.fromkeys(("instance_busy", "agent_busy", "caller_busy", "allowance_too_small"), "line_busy")
_SAY_LANGUAGES = {"cs": "cs-CZ", "en": "en-US"}
_TEXTS: dict[str, dict[str, str]] = {
    "unregistered_number": {
        "cs": (
            "Toto telefonní číslo zatím není zaregistrované. Přidejte si své číslo na stránce svého profilu "
            "a pak zavolejte znovu. Na shledanou."
        ),
        "en": "This phone number is not registered yet. Add your number on your profile page, then call again. Goodbye.",
    },
    "caller_id_failed": {
        "cs": "Číslo, ze kterého voláte, se nepodařilo ověřit, proto hovor nemůže pokračovat. Na shledanou.",
        "en": "The number you are calling from could not be verified, so this call cannot continue. Goodbye.",
    },
    "unknown_agent": {
        "cs": "Na tomto čísle se hovory nepřijímají. Na shledanou.",
        "en": "This number does not take calls. Goodbye.",
    },
    "agent_voice_disabled": {
        "cs": "Tento agent teď hovory nepřijímá. Na shledanou.",
        "en": "This agent does not take calls right now. Goodbye.",
    },
    "agent_not_accessible": {
        "cs": "K tomuto agentovi nemáte přístup. Na shledanou.",
        "en": "You do not have access to this agent. Goodbye.",
    },
    "instructions_not_accessible": {
        "cs": "K tomuto agentovi nemáte přístup. Na shledanou.",
        "en": "You do not have access to this agent. Goodbye.",
    },
    "line_busy": {
        "cs": "Linka je obsazená, zkuste to prosím za pár minut znovu. Na shledanou.",
        "en": "The line is busy, please try again in a few minutes. Goodbye.",
    },
}

router = APIRouter(tags=["voice"])
ws_router = APIRouter(tags=["voice"])


class TwiMLResponse(Response):
    media_type = "application/xml"


@dataclass
class _Outcome:
    twiml: str
    outcome: str
    call_id: str | None = None
    user_id: str | None = None
    agent_id: str | None = None
    audit: dict[str, Any] = field(default_factory=dict)


def _language_for(caller_number: str | None) -> str:
    return "cs" if caller_number and caller_number.startswith("+420") else "en"


def _text(code: str, language: str) -> str:
    texts = _TEXTS.get(_BUSY_REASONS.get(code, code))
    if texts is None:
        return apology_text(language)
    return texts.get(language, texts["en"])


def _say_hangup(code: str, language: str) -> str:
    return twiml_say_hangup(_text(code, language), _SAY_LANGUAGES.get(language, "en-US"))


def _public_base(conn: HTTPConnection) -> str:
    return (pinned_public_base_url() or str(conn.base_url)).rstrip("/")


def _with_scheme(base: str, schemes: Mapping[str, str]) -> str:
    parts = urlsplit(base)
    return urlunsplit(parts._replace(scheme=schemes.get(parts.scheme, parts.scheme)))


def _request_url(conn: HTTPConnection, schemes: Mapping[str, str]) -> str:
    url = _with_scheme(_public_base(conn), schemes) + conn.url.path
    return f"{url}?{conn.url.query}" if conn.url.query else url


def _stream_url(conn: HTTPConnection) -> str:
    return _with_scheme(_public_base(conn), _WS_SCHEMES) + STREAM_PATH


def _forbidden(error: str) -> JSONResponse:
    return JSONResponse(status_code=403, content={"error": error})


async def _signed_params(request: Request) -> tuple[dict[str, str], str] | JSONResponse:
    credentials = await asyncio.to_thread(twilio_credentials)
    if credentials is None:
        return _forbidden("twilio_not_configured")
    account_sid, auth_token = credentials
    form = await request.form()
    params = {key: value for key, value in form.items() if isinstance(value, str)}
    signature = request.headers.get("x-twilio-signature", "")
    if not validate_signature(_request_url(request, _HTTP_SCHEMES), params, signature, auth_token):
        return _forbidden("invalid_signature")
    if not hmac.compare_digest(params.get("AccountSid", "").encode(), account_sid.encode()):
        return _forbidden("account_mismatch")
    return params, account_sid


def _normalized(raw: str | None) -> str | None:
    try:
        return normalize_e164(raw or "")
    except ValueError:
        return None


def _issue_stream(row: dict, account_sid: str, stream_url: str) -> _Outcome:
    call_id = str(row["id"])
    language = str((row.get("config_snapshot") or {}).get("language") or "en")
    token = secrets.token_urlsafe(32)
    claims = {"call_id": call_id, "call_sid": str(row["twilio_call_sid"]), "account_sid": account_sid}
    try:
        coordination().kv_set(f"{STREAM_KEY_PREFIX}{token}", json.dumps(claims), ttl_s=STREAM_TOKEN_TTL_SECONDS)
    except CoordinationUnavailable:
        finalize_call(call_id, "failed", "coordination_unavailable")
        return _Outcome(_say_hangup("apology", language), "coordination_unavailable", call_id=call_id)
    twiml = twiml_connect_stream(
        stream_url, {"token": token}, apology_text(language), _SAY_LANGUAGES.get(language, "en-US")
    )
    return _Outcome(twiml, "connecting", call_id=call_id)


def _replay(row: dict, account_sid: str, stream_url: str, language: str) -> _Outcome:
    if row.get("state") == "ringing" and row.get("channel") == "phone":
        outcome = _issue_stream(row, account_sid, stream_url)
        outcome.outcome = f"retry_{outcome.outcome}"
        return outcome
    code = str(row.get("end_reason") or "apology") if row.get("state") == "rejected" else "apology"
    return _Outcome(_say_hangup(code, language), "retry_closed", call_id=str(row["id"]))


def _reject(
    *, agent_id: str, user_id: str | None, caller: str | None, call_sid: str, reason: str, language: str
) -> _Outcome:
    row = voice_calls_repo().record_rejected(
        call_id=new_call_id(),
        agent_id=agent_id,
        caller_user_id=user_id,
        channel="phone",
        reason=reason,
        twilio_call_sid=call_sid,
        caller_number=caller,
    )
    return _Outcome(_say_hangup(reason, language), reason, call_id=str(row["id"]))


def _decide(params: dict[str, str], account_sid: str, stream_url: str) -> _Outcome:
    from src.repositories import agent_voice_settings_repo, agents_repo, user_phone_numbers_repo, users_repo

    call_sid = params.get("CallSid", "")
    caller = _normalized(params.get("From"))
    language = _language_for(caller)
    repo = voice_calls_repo()
    existing = repo.get_by_call_sid(call_sid)
    if existing is not None:
        return _replay(existing, account_sid, stream_url, language)
    dialled = _normalized(params.get("To"))
    settings = agent_voice_settings_repo().by_twilio_number(dialled) if dialled else None
    agent = agents_repo().get_by_id(str(settings["agent_id"])) if settings else None
    if agent is None:
        return _Outcome(_say_hangup("unknown_agent", language), "unknown_agent")
    agent = dict(agent)
    agent_id = str(agent["id"])
    user_id = user_phone_numbers_repo().lookup_active_user(caller) if caller else None
    rejection = None
    if str(params.get("StirVerstat") or "").startswith(FAILED_ATTESTATION_PREFIX):
        rejection = "caller_id_failed"
    elif user_id is None:
        rejection = "unregistered_number"
    user = users_repo().get_by_id(user_id) if rejection is None and user_id else None
    if rejection is None and user is None:
        rejection = "unregistered_number"
    if rejection is not None:
        outcome = _reject(
            agent_id=agent_id, user_id=user_id, caller=caller, call_sid=call_sid, reason=rejection, language=language
        )
    else:
        assert user is not None
        try:
            row = admit_call(
                user=dict(user), agent=agent, channel="phone", twilio_call_sid=call_sid, caller_number=caller
            )
        except AdmissionRefused as exc:
            if exc.code == "line_busy":
                outcome = _Outcome(_say_hangup("line_busy", language), "line_busy")
            else:
                outcome = _reject(
                    agent_id=agent_id,
                    user_id=user_id,
                    caller=caller,
                    call_sid=call_sid,
                    reason=exc.code,
                    language=language,
                )
        else:
            outcome = _issue_stream(row, account_sid, stream_url)
    outcome.user_id = user_id
    outcome.agent_id = agent_id
    return outcome


def _decide_once(params: dict[str, str], account_sid: str, stream_url: str) -> _Outcome:
    try:
        return _decide(params, account_sid, stream_url)
    except sa.exc.IntegrityError:
        existing = voice_calls_repo().get_by_call_sid(params.get("CallSid", ""))
        if existing is None:
            raise
        language = _language_for(_normalized(params.get("From")))
        return _replay(existing, account_sid, stream_url, language)


@router.post(
    "/api/voice/twilio/incoming",
    response_class=TwiMLResponse,
    responses={
        200: {"content": {"application/xml": {}}, "description": "TwiML that answers the call"},
        403: {"description": "invalid_signature, account_mismatch or twilio_not_configured"},
        501: {"description": "requires_postgres_backend"},
    },
)
async def twilio_incoming(request: Request) -> Response:
    """Twilio voice webhook for an agent's phone number: identifies the caller by caller ID and answers with TwiML."""
    voice_calls_repo()
    signed = await _signed_params(request)
    if isinstance(signed, JSONResponse):
        return signed
    params, account_sid = signed
    call_sid = params.get("CallSid", "")
    if not call_sid:
        return JSONResponse(status_code=400, content={"error": "missing_call_sid"})
    outcome = await asyncio.to_thread(_decide_once, params, account_sid, _stream_url(request))
    log_safe(
        user_id=outcome.user_id,
        action="voice.twilio.incoming",
        resource=f"twilio_call:{call_sid}",
        params={
            "call_sid": call_sid,
            "call_id": outcome.call_id,
            "agent_id": outcome.agent_id,
            "caller_number": _normalized(params.get("From")),
            "dialled_number": _normalized(params.get("To")),
            "outcome": outcome.outcome,
        },
        result=outcome.outcome,
    )
    return TwiMLResponse(content=outcome.twiml)


def _twilio_minutes(raw: str | None) -> int | None:
    try:
        seconds = int(raw or "")
    except ValueError:
        return None
    return math.ceil(seconds / 60) if seconds >= 0 else None


def _lease_live(row: dict) -> bool:
    expires = row.get("lease_expires_at")
    return isinstance(expires, datetime) and expires > datetime.now(UTC)


def _stop_local_session(call_id: str, state: str, reason: str) -> None:
    for session in voice_registry().active():
        if session.call_id == call_id:
            session.stop(state, reason)


def _apply_status(params: dict[str, str]) -> tuple[str, str, str] | None:
    status = params.get("CallStatus", "")
    if status not in TWILIO_TERMINAL_STATUSES:
        return None
    repo = voice_calls_repo()
    row = repo.get_by_call_sid(params.get("CallSid", ""))
    if row is None:
        return None
    call_id = str(row["id"])
    live: tuple[str, str, str] | None = None
    if row.get("state") in ("ringing", "connected"):
        terminal = "ended" if status == "completed" else "failed"
        if _lease_live(row):
            live = (call_id, terminal, f"twilio_{status}")
        else:
            finalize_call(call_id, terminal, f"twilio_{status}")
    minutes = _twilio_minutes(params.get("CallDuration"))
    if minutes is not None:
        repo.set_twilio_minutes(call_id, minutes)
    return live


@router.post(
    "/api/voice/twilio/status",
    status_code=204,
    response_class=Response,
    responses={
        403: {"description": "invalid_signature, account_mismatch or twilio_not_configured"},
        501: {"description": "requires_postgres_backend"},
    },
)
async def twilio_status(request: Request) -> Response:
    """Twilio status callback for an agent's phone number: closes the call when the caller hangs up."""
    voice_calls_repo()
    signed = await _signed_params(request)
    if isinstance(signed, JSONResponse):
        return signed
    params, _ = signed
    live = await asyncio.to_thread(_apply_status, params)
    if live is not None:
        call_id, state, reason = live
        try:
            await asyncio.to_thread(request_stop, call_id, state, reason)
        except CoordinationUnavailable:
            logger.warning("voice call %s: stop request not stored", call_id, exc_info=True)
        _stop_local_session(call_id, state, reason)
    return Response(status_code=204)


def _handshake_signed(ws: WebSocket, auth_token: str) -> bool:
    signature = ws.headers.get("x-twilio-signature", "")
    return any(
        validate_signature(_request_url(ws, schemes), {}, signature, auth_token)
        for schemes in (_WS_SCHEMES, _HTTP_SCHEMES)
    )


async def _read_start(ws: WebSocket) -> dict | None:
    for _ in range(4):
        try:
            text = await asyncio.wait_for(ws.receive_text(), timeout=STREAM_START_TIMEOUT_S)
            message = json.loads(text)
        except (TimeoutError, WebSocketDisconnect, RuntimeError, KeyError, ValueError):
            return None
        if not isinstance(message, dict):
            return None
        if message.get("event") == "start":
            return message
        if message.get("event") != "connected":
            return None
    return None


def _consume_stream_token(token: str) -> dict[str, str] | None:
    if not token:
        return None
    raw = coordination().kv_delete(f"{STREAM_KEY_PREFIX}{token}")
    if raw is None:
        return None
    try:
        claims = json.loads(raw)
    except ValueError:
        return None
    keys = ("call_id", "call_sid", "account_sid")
    if not isinstance(claims, dict) or not all(isinstance(claims.get(k), str) for k in keys):
        return None
    return claims


def _ringing_phone_call(call_id: str, call_sid: str) -> dict | None:
    call = voice_calls_repo().get(call_id)
    if call is None or call.get("state") != "ringing" or call.get("channel") != "phone":
        return None
    if call.get("twilio_call_sid") != call_sid:
        return None
    return call


def _start_fields(message: dict) -> tuple[str, str, str, str]:
    raw_start = message.get("start")
    start: dict[str, Any] = raw_start if isinstance(raw_start, dict) else {}
    raw_custom = start.get("customParameters")
    custom: dict[str, Any] = raw_custom if isinstance(raw_custom, dict) else {}
    stream_sid = message.get("streamSid") or start.get("streamSid") or ""
    return (
        str(custom.get("token") or ""),
        str(start.get("callSid") or ""),
        str(start.get("accountSid") or ""),
        str(stream_sid),
    )


@ws_router.websocket(STREAM_PATH)
async def twilio_media_stream(ws: WebSocket) -> None:
    if not role_enabled(Role.GATEWAY) or voice_registry().draining:
        await ws.close(code=4503, reason="voice_gateway_unavailable")
        return
    try:
        voice_calls_repo()
    except RequiresPostgresBackend:
        await ws.close(code=4501, reason="requires_postgres_backend")
        return
    credentials = await asyncio.to_thread(twilio_credentials)
    if credentials is None or not _handshake_signed(ws, credentials[1]):
        await ws.close(code=4403, reason="forbidden")
        return
    account_sid = credentials[0]
    await ws.accept()
    start = await _read_start(ws)
    if start is None:
        await ws.close(code=4401, reason="missing_start")
        return
    token, call_sid, start_account_sid, stream_sid = _start_fields(start)
    try:
        claims = _consume_stream_token(token)
    except CoordinationUnavailable:
        await ws.close(code=4503, reason="coordination_unavailable")
        return
    if (
        claims is None
        or not stream_sid
        or claims["call_sid"] != call_sid
        or claims["account_sid"] != start_account_sid
        or start_account_sid != account_sid
    ):
        await ws.close(code=4401, reason="invalid_or_expired_token")
        return
    call = await asyncio.to_thread(_ringing_phone_call, claims["call_id"], call_sid)
    if call is None:
        await ws.close(code=4401, reason="call_not_ringing")
        return
    refusal = await asyncio.to_thread(stream_start_refusal, call)
    if refusal is not None:
        await asyncio.to_thread(finalize_call, str(call["id"]), "failed", refusal)
        await ws.close(code=4403, reason=refusal)
        return
    transport = TwilioTransport(ws, stream_sid, call_id=str(call["id"]), call_sid=call_sid)
    session = VoiceSession(call, transport, make_provider(), process_id=lease_owner())
    await session.run()
