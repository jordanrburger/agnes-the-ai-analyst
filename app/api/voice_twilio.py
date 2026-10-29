from __future__ import annotations

import asyncio
import hmac
import json
import logging
import math
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode, urlsplit, urlunsplit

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
    call_language,
    caller_may_run_agent,
    finalize_call,
    lease_owner,
    new_call_id,
    request_stop,
    stream_start_refusal,
)
from src.voice.prompt import apology_text
from src.voice.session import VoiceSession, make_provider, voice_registry
from src.voice.switchboard import (
    EXTENSION_DIGITS,
    GATHER_TIMEOUT_S,
    ROUTING_MAX_SECONDS,
    extension_limit_reached,
    parse_extension,
    record_wrong_extension,
    record_wrong_pin,
    switchboard_number,
    verify_pin,
)
from src.voice.twilio import twiml_connect_stream, twiml_gather, twiml_say_hangup, validate_signature
from src.voice.twilio_transport import TwilioTransport

logger = logging.getLogger(__name__)

STREAM_KEY_PREFIX = "voice-stream:"
STREAM_TOKEN_TTL_SECONDS = 60
STREAM_START_TIMEOUT_S = 10.0
STREAM_PATH = "/api/voice/twilio/stream"
OPENING_PATH = "/api/voice/twilio/outbound/opening"
OPENING_HEARD_MAX_CHARS = 200
EXTENSION_PATH = "/api/voice/twilio/extension"
PIN_PATH = "/api/voice/twilio/pin"
MAX_GATHERS = 20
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
    "agent_owner_deactivated": {
        "cs": "Tento agent je pozastavený, protože účet jeho vlastníka je deaktivovaný. Na shledanou.",
        "en": "This agent is paused because its owner's account is deactivated. Goodbye.",
    },
    "agent_paused": {
        "cs": "Tento agent je pozastavený. Na shledanou.",
        "en": "This agent is paused. Goodbye.",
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
    "switchboard_prompt": {
        "cs": "Zadejte prosím čtyřmístný kód agenta.",
        "en": "Please enter the agent's four-digit code.",
    },
    "extension_not_found": {
        "cs": "Agent s tímto kódem nebyl nalezen.",
        "en": "No agent was found for this code.",
    },
    "too_many_codes": {
        "cs": "Příliš mnoho neplatných pokusů. Na shledanou.",
        "en": "Too many invalid attempts. Goodbye.",
    },
    "goodbye": {"cs": "Na shledanou.", "en": "Goodbye."},
    "pin_prompt": {
        "cs": "Zadejte svůj osobní PIN a mřížku.",
        "en": "Enter your personal PIN followed by the hash key.",
    },
    "pin_wrong": {"cs": "PIN není správný.", "en": "That PIN is not correct."},
    "pin_failed": {
        "cs": "Příliš mnoho chybných PINů. Na shledanou.",
        "en": "Too many wrong PINs. Goodbye.",
    },
    "pin_not_set": {
        "cs": (
            "Tento agent vyžaduje osobní PIN. Nastavte si ho na stránce svého profilu a pak zavolejte znovu. "
            "Na shledanou."
        ),
        "en": "This agent requires a personal PIN. Set one on your profile page, then call again. Goodbye.",
    },
    "pin_locked": {
        "cs": (
            "Telefonický přístup k agentům chráněným PINem je zablokovaný. Nastavte si nový PIN na stránce "
            "svého profilu. Na shledanou."
        ),
        "en": "Phone access to PIN-protected agents is locked. Set a new PIN on your profile page. Goodbye.",
    },
}

router = APIRouter(tags=["voice"])
ws_router = APIRouter(tags=["voice"])


class TwiMLResponse(Response):
    media_type = "application/xml"


@dataclass(frozen=True)
class _Ctx:
    params: dict[str, str]
    account_sid: str
    stream_url: str
    action_base: str
    query: dict[str, str]

    @property
    def call_sid(self) -> str:
        return self.params.get("CallSid", "")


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


def _caller_identity(params: dict[str, str]) -> tuple[str | None, str | None, dict | None, str | None]:
    from src.repositories import user_phone_numbers_repo, users_repo

    caller = _normalized(params.get("From"))
    user_id = user_phone_numbers_repo().lookup_active_user(caller) if caller else None
    if str(params.get("StirVerstat") or "").startswith(FAILED_ATTESTATION_PREFIX):
        return caller, user_id, None, "caller_id_failed"
    user = users_repo().get_by_id(user_id) if user_id else None
    if user is None:
        return caller, user_id, None, "unregistered_number"
    return caller, user_id, dict(user), None


def _gather(
    ctx: _Ctx,
    path: str,
    query: dict[str, str | int],
    language: str,
    texts: tuple[str, ...],
    *,
    num_digits: int | None = None,
    finish_on_key: str | None = None,
) -> str:
    return twiml_gather(
        f"{ctx.action_base}{path}?{urlencode(query)}",
        timeout_s=GATHER_TIMEOUT_S,
        language=_SAY_LANGUAGES.get(language, "en-US"),
        texts=texts,
        num_digits=num_digits,
        finish_on_key=finish_on_key,
    )


def _gather_extension(
    ctx: _Ctx, *, started: int, seq: int, language: str, texts: tuple[str, ...], reprompted: bool = True
) -> str:
    query: dict[str, str | int] = {"t": started, "g": seq, "p": int(reprompted)}
    return _gather(ctx, EXTENSION_PATH, query, language, texts, num_digits=EXTENSION_DIGITS)


def _gather_pin(
    ctx: _Ctx,
    *,
    agent_id: str,
    started: int,
    seq: int,
    language: str,
    texts: tuple[str, ...],
    reprompted: bool = True,
) -> str:
    query: dict[str, str | int] = {"agent": agent_id, "t": started, "g": seq, "p": int(reprompted)}
    return _gather(ctx, PIN_PATH, query, language, texts, finish_on_key="#")


def _goodbye(code: str, language: str, *lead: str) -> str:
    return twiml_say_hangup(
        " ".join((*(_text(c, language) for c in lead), _text(code, language))),
        _SAY_LANGUAGES.get(language, "en-US"),
    )


def _admit(ctx: _Ctx, user: dict, agent: dict, caller: str | None, language: str) -> _Outcome:
    try:
        row = admit_call(user=user, agent=agent, channel="phone", twilio_call_sid=ctx.call_sid, caller_number=caller)
    except AdmissionRefused as exc:
        if exc.code == "line_busy":
            return _Outcome(_say_hangup("line_busy", language), "line_busy")
        return _reject(
            agent_id=str(agent["id"]),
            user_id=str(user["id"]),
            caller=caller,
            call_sid=ctx.call_sid,
            reason=exc.code,
            language=language,
        )
    return _issue_stream(row, ctx.account_sid, ctx.stream_url)


def _pin_gate(
    ctx: _Ctx,
    user: dict,
    agent: dict,
    settings: dict,
    caller: str | None,
    *,
    started: int,
    seq: int = 1,
    texts: tuple[str, ...] = (),
) -> _Outcome:
    from src.repositories import user_phone_pins_repo

    language = call_language(settings.get("language_hint"), None, caller)
    pin_row = user_phone_pins_repo().get(str(user["id"]))
    reason = "pin_not_set" if pin_row is None else "pin_locked" if pin_row.get("locked_at") is not None else None
    if reason is not None:
        return _reject(
            agent_id=str(agent["id"]),
            user_id=str(user["id"]),
            caller=caller,
            call_sid=ctx.call_sid,
            reason=reason,
            language=language,
        )
    reprompted = bool(texts)
    if not texts:
        texts = (_text("pin_prompt", language),)
    twiml = _gather_pin(
        ctx,
        agent_id=str(agent["id"]),
        started=started,
        seq=seq,
        language=language,
        texts=texts,
        reprompted=reprompted,
    )
    return _Outcome(twiml, "pin_requested")


def _admit_or_pin(ctx: _Ctx, user: dict, agent: dict, caller: str | None, language: str, *, started: int) -> _Outcome:
    from src.repositories import agent_voice_settings_repo

    settings = agent_voice_settings_repo().get(str(agent["id"]))
    if settings.get("require_pin") and settings.get("enabled") and caller_may_run_agent(user, agent):
        return _pin_gate(ctx, user, agent, settings, caller, started=started)
    return _admit(ctx, user, agent, caller, language)


def _switchboard(ctx: _Ctx) -> _Outcome:
    caller, user_id, user, rejection = _caller_identity(ctx.params)
    language = call_language(None, None, caller)
    if rejection is not None or user is None:
        code = rejection or "unregistered_number"
        return _Outcome(_say_hangup(code, language), code, user_id=user_id)
    now = datetime.now(UTC)
    if extension_limit_reached(ctx.call_sid, caller, now):
        return _Outcome(_goodbye("too_many_codes", language), "too_many_codes", user_id=user_id)
    prompt = (_text("switchboard_prompt", language),)
    twiml = _gather_extension(
        ctx, started=int(now.timestamp()), seq=1, language=language, texts=prompt, reprompted=False
    )
    return _Outcome(twiml, "switchboard", user_id=user_id)


def _decide(ctx: _Ctx) -> _Outcome:
    from src.repositories import agent_voice_settings_repo, agents_repo

    caller = _normalized(ctx.params.get("From"))
    language = _language_for(caller)
    existing = voice_calls_repo().get_by_call_sid(ctx.call_sid)
    if existing is not None:
        return _replay(existing, ctx.account_sid, ctx.stream_url, language)
    dialled = _normalized(ctx.params.get("To"))
    settings = agent_voice_settings_repo().by_twilio_number(dialled) if dialled else None
    if settings is None and dialled is not None and dialled == switchboard_number():
        return _switchboard(ctx)
    agent = agents_repo().get_by_id(str(settings["agent_id"])) if settings else None
    if agent is None:
        return _Outcome(_say_hangup("unknown_agent", language), "unknown_agent")
    agent = dict(agent)
    agent_id = str(agent["id"])
    caller, user_id, user, rejection = _caller_identity(ctx.params)
    if rejection is not None or user is None:
        outcome = _reject(
            agent_id=agent_id,
            user_id=user_id,
            caller=caller,
            call_sid=ctx.call_sid,
            reason=rejection or "unregistered_number",
            language=language,
        )
    else:
        outcome = _admit_or_pin(ctx, user, agent, caller, language, started=int(datetime.now(UTC).timestamp()))
    outcome.user_id = user_id
    outcome.agent_id = agent_id
    return outcome


def _routing_state(ctx: _Ctx) -> tuple[int, int, bool] | None:
    try:
        started = int(ctx.query.get("t", ""))
        seq = int(ctx.query.get("g", ""))
    except ValueError:
        return None
    if not 1 <= seq <= MAX_GATHERS or ctx.query.get("p") not in ("0", "1"):
        return None
    return started, seq, ctx.query.get("p") == "1"


def _routing_expired(started: int) -> bool:
    return datetime.now(UTC).timestamp() - started > ROUTING_MAX_SECONDS


def _routable_agent(digits: str, user: dict) -> dict | None:
    from src.repositories import agent_voice_extensions_repo, agent_voice_settings_repo, agents_repo

    extension = parse_extension(digits)
    agent_id = agent_voice_extensions_repo().agent_for(extension) if extension is not None else None
    agent = agents_repo().get_by_id(agent_id) if agent_id else None
    if agent is None or agent.get("deleted_at") is not None:
        return None
    if not agent_voice_settings_repo().get(agent_id).get("enabled"):
        return None
    agent = dict(agent)
    return agent if caller_may_run_agent(user, agent) else None


def _replay_or_none(ctx: _Ctx) -> _Outcome | None:
    existing = voice_calls_repo().get_by_call_sid(ctx.call_sid)
    if existing is None:
        return None
    language = _language_for(_normalized(ctx.params.get("From")))
    return _replay(existing, ctx.account_sid, ctx.stream_url, language)


def _unidentified(rejection: str | None, user_id: str | None, language: str) -> _Outcome:
    code = rejection or "unregistered_number"
    return _Outcome(_say_hangup(code, language), code, user_id=user_id)


def _route_extension(ctx: _Ctx) -> _Outcome:
    replayed = _replay_or_none(ctx)
    if replayed is not None:
        return replayed
    caller, user_id, user, rejection = _caller_identity(ctx.params)
    language = call_language(None, None, caller)
    if rejection is not None or user is None:
        return _unidentified(rejection, user_id, language)
    state = _routing_state(ctx)
    if state is None or _routing_expired(state[0]):
        return _Outcome(_goodbye("goodbye", language), "routing_ended", user_id=user_id)
    started, seq, prompted = state
    digits = ctx.params.get("Digits", "")
    if not digits:
        if prompted:
            return _Outcome(_goodbye("goodbye", language), "no_extension", user_id=user_id)
        prompt = (_text("switchboard_prompt", language),)
        twiml = _gather_extension(ctx, started=started, seq=seq + 1, language=language, texts=prompt)
        return _Outcome(twiml, "extension_prompt", user_id=user_id)
    if extension_limit_reached(ctx.call_sid, caller, datetime.now(UTC)):
        return _Outcome(_goodbye("too_many_codes", language), "extension_limit", user_id=user_id)
    agent = _routable_agent(digits, user)
    if agent is None:
        record_wrong_extension(call_sid=ctx.call_sid, seq=seq, caller=caller, user_id=user_id)
        if extension_limit_reached(ctx.call_sid, caller, datetime.now(UTC)):
            twiml = _goodbye("too_many_codes", language, "extension_not_found")
            return _Outcome(twiml, "extension_limit", user_id=user_id)
        texts = (_text("extension_not_found", language), _text("switchboard_prompt", language))
        twiml = _gather_extension(ctx, started=started, seq=seq + 1, language=language, texts=texts)
        return _Outcome(twiml, "extension_not_found", user_id=user_id)
    outcome = _admit_or_pin(ctx, user, agent, caller, _language_for(caller), started=started)
    outcome.user_id = user_id
    outcome.agent_id = str(agent["id"])
    return outcome


def _wrong_pin(
    ctx: _Ctx, user: dict, agent: dict, settings: dict, caller: str | None, pin_row: dict, *, started: int, seq: int
) -> _Outcome:
    user_id = str(user["id"])
    agent_id = str(agent["id"])
    language = call_language(settings.get("language_hint"), None, caller)
    verdict = record_wrong_pin(
        call_sid=ctx.call_sid, seq=seq, caller=caller, user_id=user_id, agent_id=agent_id, pin_row=pin_row
    )
    if verdict == "pin_locked":
        log_safe(
            user_id=user_id,
            action="phone.pin.locked",
            resource=f"user:{user_id}",
            params={"call_sid": ctx.call_sid, "agent_id": agent_id},
            result="denied",
        )
    if verdict is not None:
        return _reject(
            agent_id=agent_id, user_id=user_id, caller=caller, call_sid=ctx.call_sid, reason=verdict, language=language
        )
    texts = (_text("pin_wrong", language), _text("pin_prompt", language))
    outcome = _pin_gate(ctx, user, agent, settings, caller, started=started, seq=seq + 1, texts=texts)
    outcome.outcome = "pin_wrong"
    return outcome


def _check_pin(ctx: _Ctx) -> _Outcome:
    from src.repositories import agent_voice_settings_repo, agents_repo, user_phone_pins_repo

    replayed = _replay_or_none(ctx)
    if replayed is not None:
        return replayed
    caller, user_id, user, rejection = _caller_identity(ctx.params)
    language = call_language(None, None, caller)
    if rejection is not None or user is None:
        return _unidentified(rejection, user_id, language)
    agent_id = ctx.query.get("agent", "")
    found = agents_repo().get_by_id(agent_id) if agent_id else None
    agent = dict(found) if found else None
    if agent is None or not caller_may_run_agent(user, agent):
        return _Outcome(_goodbye("goodbye", language, "extension_not_found"), "pin_agent_gone", user_id=user_id)
    settings = agent_voice_settings_repo().get(agent_id)
    language = call_language(settings.get("language_hint"), None, caller)
    state = _routing_state(ctx)
    pin_row = user_phone_pins_repo().get(str(user["id"]))
    digits = ctx.params.get("Digits", "")
    if state is None or _routing_expired(state[0]):
        outcome = _Outcome(_goodbye("goodbye", language), "routing_ended")
    elif pin_row is None or pin_row.get("locked_at") is not None:
        outcome = _pin_gate(ctx, user, agent, settings, caller, started=state[0])
    elif not digits and state[2]:
        outcome = _Outcome(_goodbye("goodbye", language), "no_pin")
    elif not digits:
        prompt = (_text("pin_prompt", language),)
        outcome = _pin_gate(ctx, user, agent, settings, caller, started=state[0], seq=state[1] + 1, texts=prompt)
    elif verify_pin(str(pin_row["pin_hash"]), digits):
        outcome = _admit(ctx, user, agent, caller, _language_for(caller))
    else:
        outcome = _wrong_pin(ctx, user, agent, settings, caller, pin_row, started=state[0], seq=state[1])
    outcome.user_id = user_id
    outcome.agent_id = agent_id
    return outcome


def _once(decide: Callable[[_Ctx], _Outcome], ctx: _Ctx) -> _Outcome:
    try:
        return decide(ctx)
    except sa.exc.IntegrityError:
        replayed = _replay_or_none(ctx)
        if replayed is None:
            raise
        return replayed


async def _answer(request: Request, decide: Callable[[_Ctx], _Outcome], action: str) -> Response:
    voice_calls_repo()
    signed = await _signed_params(request)
    if isinstance(signed, JSONResponse):
        return signed
    params, account_sid = signed
    call_sid = params.get("CallSid", "")
    if not call_sid:
        return JSONResponse(status_code=400, content={"error": "missing_call_sid"})
    ctx = _Ctx(
        params=params,
        account_sid=account_sid,
        stream_url=_stream_url(request),
        action_base=_with_scheme(_public_base(request), _HTTP_SCHEMES),
        query=dict(request.query_params),
    )
    outcome = await asyncio.to_thread(_once, decide, ctx)
    log_safe(
        user_id=outcome.user_id,
        action=action,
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


_TWIML_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {"content": {"application/xml": {}}, "description": "TwiML that answers the call"},
    403: {"description": "invalid_signature, account_mismatch or twilio_not_configured"},
    501: {"description": "requires_postgres_backend"},
}


@router.post("/api/voice/twilio/incoming", response_class=TwiMLResponse, responses=_TWIML_RESPONSES)
async def twilio_incoming(request: Request) -> Response:
    """Twilio voice webhook for an agent's phone number or the switchboard: identifies the caller by caller ID and answers with TwiML."""
    return await _answer(request, _decide, "voice.twilio.incoming")


@router.post(EXTENSION_PATH, response_class=TwiMLResponse, responses=_TWIML_RESPONSES)
async def twilio_extension(request: Request) -> Response:
    """Twilio Gather callback on the switchboard: routes the call by the agent extension the caller typed."""
    return await _answer(request, _route_extension, "voice.twilio.extension")


@router.post(PIN_PATH, response_class=TwiMLResponse, responses=_TWIML_RESPONSES)
async def twilio_pin(request: Request) -> Response:
    """Twilio Gather callback for a PIN-protected agent: checks the caller's personal phone PIN before connecting."""
    return await _answer(request, _check_pin, "voice.twilio.pin")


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


def _handle_status(correlation: str | None, params: dict[str, str]) -> tuple[str, str, str] | None:
    from src.voice.outbound import is_outbound_sid, on_status

    if correlation or is_outbound_sid(params.get("CallSid", "")):
        try:
            if on_status(correlation or "", params) == "quarantined":
                return None
        except Exception:
            logger.exception("voice call %s: the outbound call status was not applied", params.get("CallSid"))
            return None
    return _apply_status(params)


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
    live = await asyncio.to_thread(_handle_status, request.query_params.get("oc"), params)
    if live is not None:
        call_id, state, reason = live
        try:
            await asyncio.to_thread(request_stop, call_id, state, reason)
        except CoordinationUnavailable:
            logger.warning("voice call %s: stop request not stored", call_id, exc_info=True)
        _stop_local_session(call_id, state, reason)
    return Response(status_code=204)


def _handle_opening(correlation: str | None, params: dict[str, str], stage: str = "") -> str:
    from src.voice.outbound import on_opening

    return on_opening(correlation or "", params, stage)


def _known_correlation(correlation: str) -> bool:
    from src.voice.outbound import _repo

    return _repo().get_by_correlation(correlation) is not None


async def _quarantine_rejected(request: Request, rejection: JSONResponse) -> None:
    from src.voice.outbound import quarantine

    try:
        error = json.loads(bytes(rejection.body)).get("error")
    except ValueError:
        return
    if error not in ("invalid_signature", "account_mismatch"):
        return
    correlation = request.query_params.get("oc") or ""
    if not correlation or not await asyncio.to_thread(_known_correlation, correlation):
        return
    form = await request.form()
    params = {key: value for key, value in form.items() if isinstance(value, str)}
    await asyncio.to_thread(quarantine, "bad_signature", params)


@router.post(
    OPENING_PATH,
    response_class=TwiMLResponse,
    responses=_TWIML_RESPONSES,
)
async def twilio_outbound_opening(request: Request) -> Response:
    """Twilio Gather callback of a workflow phone call: answers with the opening and the stream."""
    voice_calls_repo()
    signed = await _signed_params(request)
    if isinstance(signed, JSONResponse):
        await _quarantine_rejected(request, signed)
        return signed
    params, _ = signed
    twiml = await asyncio.to_thread(
        _handle_opening, request.query_params.get("oc"), params, request.query_params.get("stage") or ""
    )
    return TwiMLResponse(content=twiml)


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


OUTBOUND_BIND_ATTEMPTS = 20
OUTBOUND_BIND_POLL_S = 0.25


async def _outbound_stream_call(call_id: str, call_sid: str) -> dict | None:
    from src.voice.outbound import bind_stream

    for attempt in range(OUTBOUND_BIND_ATTEMPTS):
        call = await asyncio.to_thread(bind_stream, call_id, call_sid)
        if call is not None:
            return call
        if attempt + 1 < OUTBOUND_BIND_ATTEMPTS:
            await asyncio.sleep(OUTBOUND_BIND_POLL_S)
    return None


def _ringing_phone_call(call_id: str, call_sid: str) -> dict | None:
    call = voice_calls_repo().get(call_id)
    if call is None or call.get("state") != "ringing" or call.get("channel") != "phone":
        return None
    if call.get("twilio_call_sid") != call_sid:
        return None
    return call


def _opening_facts(message: dict) -> tuple[str, str, bool]:
    raw_start = message.get("start")
    start: dict[str, Any] = raw_start if isinstance(raw_start, dict) else {}
    raw_custom = start.get("customParameters")
    custom: dict[str, Any] = raw_custom if isinstance(raw_custom, dict) else {}
    return (
        str(custom.get("heard") or "")[:OPENING_HEARD_MAX_CHARS],
        str(custom.get("answer") or "")[:OPENING_HEARD_MAX_CHARS],
        str(custom.get("silent") or "") == "true",
    )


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
        or not call_sid
        or (claims["call_sid"] and claims["call_sid"] != call_sid)
        or claims["account_sid"] != start_account_sid
        or start_account_sid != account_sid
    ):
        await ws.close(code=4401, reason="invalid_or_expired_token")
        return
    if claims["call_sid"]:
        call = await asyncio.to_thread(_ringing_phone_call, claims["call_id"], call_sid)
    else:
        call = await _outbound_stream_call(claims["call_id"], call_sid)
    if call is None:
        await ws.close(code=4401, reason="call_not_ringing")
        return
    refusal = await asyncio.to_thread(stream_start_refusal, call)
    if refusal is not None:
        await asyncio.to_thread(finalize_call, str(call["id"]), "failed", refusal)
        await ws.close(code=4403, reason=refusal)
        return
    transport = TwilioTransport(ws, stream_sid, call_id=str(call["id"]), call_sid=call_sid)
    heard, answer, silent = _opening_facts(start) if not claims["call_sid"] else ("", "", False)
    session = VoiceSession(
        call, transport, make_provider(), process_id=lease_owner(), heard=heard, answer=answer, silent=silent
    )
    await session.run()
