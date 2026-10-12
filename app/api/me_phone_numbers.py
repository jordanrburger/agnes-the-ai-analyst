from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from app.auth.dependencies import require_session_or_user_pat, require_session_token
from src.audit_helpers import log_safe
from src.repositories import (
    agents_repo,
    chat_session_repo,
    user_phone_numbers_repo,
    user_phone_pins_repo,
    voice_calls_repo,
)
from src.voice.config import VoiceNotConfigured
from src.voice.enrolment import EnrolmentError, start_enrolment, verify_enrolment
from src.voice.lifecycle import chat_session_id_for
from src.voice.switchboard import PIN_PATTERN, hash_pin, pin_status

router = APIRouter(prefix="/api/me", tags=["me-phone-numbers"])

current_user = require_session_or_user_pat()
session_user = require_session_token


class PhoneNumber(BaseModel):
    """A phone number verified to the caller."""

    id: str
    e164: str
    verified_at: datetime


class PhoneNumbers(BaseModel):
    """The caller's verified phone numbers."""

    numbers: list[PhoneNumber]


class EnrolmentStartBody(BaseModel):
    number: str


class EnrolmentStarted(BaseModel):
    """A verification call is on its way; the code it reads is never returned."""

    challenge_id: str
    expires_at: datetime


class EnrolmentVerifyBody(BaseModel):
    code: str


class PhoneCall(BaseModel):
    """One phone call placed from one of the caller's verified numbers."""

    id: str
    agent_id: str
    agent_name: str | None
    caller_number: str | None
    state: str
    end_reason: str | None
    started_at: datetime
    ended_at: datetime | None
    consumed_seconds: int | None
    reported_at: datetime | None


class PhoneCalls(BaseModel):
    """The caller's recent phone calls, newest first."""

    calls: list[PhoneCall]


class PhoneCallReported(BaseModel):
    """A phone call the caller says they did not make; its chat session is gone."""

    id: str
    reported_at: datetime
    session_deleted: bool


class PhonePin(BaseModel):
    """Whether the caller has a personal phone PIN and whether wrong attempts have locked it; never the PIN."""

    is_set: bool
    locked: bool
    updated_at: datetime | None = None


class PhonePinBody(BaseModel):
    pin: str = Field(pattern=PIN_PATTERN)


def _pin_response(row: dict | None) -> PhonePin:
    status = pin_status(row)
    return PhonePin(is_set=status.is_set, locked=status.locked, updated_at=status.updated_at)


def _error(exc: EnrolmentError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content=exc.body())


def _not_configured() -> JSONResponse:
    return JSONResponse(status_code=503, content={"error": "voice_not_configured"})


@router.get("/phone-numbers", response_model=PhoneNumbers)
def list_phone_numbers(user: dict = Depends(current_user)) -> PhoneNumbers:
    """The caller's verified phone numbers. A call from one of them reaches agents as the caller."""
    rows = user_phone_numbers_repo().list_for_user(user["id"])
    return PhoneNumbers(numbers=[PhoneNumber(id=r["id"], e164=r["e164"], verified_at=r["verified_at"]) for r in rows])


@router.post(
    "/phone-numbers",
    status_code=202,
    response_model=EnrolmentStarted,
    responses={409: {"description": "number_taken"}, 429: {"description": "enrolment_rate_limited"}},
)
def start_phone_number_enrolment(body: EnrolmentStartBody, user: dict = Depends(session_user)) -> Any:
    """Start verifying a phone number: Agnes calls it and reads a six-digit code three times, slowly."""
    try:
        started = start_enrolment(user, body.number)
    except EnrolmentError as exc:
        return _error(exc)
    except VoiceNotConfigured:
        return _not_configured()
    log_safe(
        user_id=user["id"],
        action="phone.enrolment.start",
        resource=started["challenge_id"],
        params={"number": started["e164"]},
    )
    return EnrolmentStarted(challenge_id=started["challenge_id"], expires_at=started["expires_at"])


@router.post(
    "/phone-numbers/{challenge_id}/verify",
    response_model=PhoneNumber,
    responses={
        400: {"description": "wrong_code"},
        409: {"description": "number_taken"},
        410: {"description": "challenge_burned or challenge_expired"},
    },
)
def verify_phone_number(challenge_id: str, body: EnrolmentVerifyBody, user: dict = Depends(session_user)) -> Any:
    """Confirm a phone number with the code the verification call read."""
    try:
        row = verify_enrolment(user, challenge_id, body.code)
    except EnrolmentError as exc:
        return _error(exc)
    return PhoneNumber(id=row["id"], e164=row["e164"], verified_at=row["verified_at"])


@router.delete("/phone-numbers/{number_id}", status_code=204, response_class=Response, responses={404: {}})
def delete_phone_number(number_id: str, user: dict = Depends(session_user)) -> Response:
    """Remove one of the caller's phone numbers. Calls from it stop reaching agents at once."""
    if not user_phone_numbers_repo().delete(user["id"], number_id):
        return JSONResponse(status_code=404, content={"error": "phone_number_not_found"})
    return Response(status_code=204)


def _agent_names(agent_ids: set[str]) -> dict[str, str]:
    repo = agents_repo()
    names: dict[str, str] = {}
    for agent_id in agent_ids:
        agent = repo.get_by_id(agent_id)
        if agent:
            names[agent_id] = str(agent.get("name") or agent.get("slug") or agent_id)
    return names


@router.get("/phone-calls", response_model=PhoneCalls)
def list_phone_calls(user: dict = Depends(current_user)) -> PhoneCalls:
    """The caller's recent phone calls, so a call they did not make can be reported."""
    rows = voice_calls_repo().recent_phone_calls(user["id"])
    names = _agent_names({r["agent_id"] for r in rows})
    return PhoneCalls(
        calls=[
            PhoneCall(
                id=r["id"],
                agent_id=r["agent_id"],
                agent_name=names.get(r["agent_id"]),
                caller_number=r.get("caller_number"),
                state=r["state"],
                end_reason=r.get("end_reason"),
                started_at=r["started_at"],
                ended_at=r.get("ended_at"),
                consumed_seconds=r.get("consumed_seconds"),
                reported_at=r.get("reported_at"),
            )
            for r in rows
        ]
    )


@router.post("/phone-calls/{call_id}/report", response_model=PhoneCallReported)
def report_phone_call(call_id: str, user: dict = Depends(current_user)) -> Any:
    """Report a phone call the caller did not make. Its transcript and chat session are deleted."""
    row = voice_calls_repo().mark_reported(call_id, user["id"])
    if row is None:
        return JSONResponse(status_code=404, content={"error": "phone_call_not_found"})
    voice_calls_repo().delete_chunks(call_id)
    session_id = row.get("chat_session_id") or chat_session_id_for(call_id)
    deleted = bool(chat_session_repo().hard_delete_session(session_id))
    log_safe(
        user_id=user["id"],
        action="phone.call.report",
        resource=call_id,
        params={"number": row.get("caller_number"), "agent_id": row["agent_id"], "session_deleted": deleted},
    )
    return PhoneCallReported(id=call_id, reported_at=row["reported_at"], session_deleted=deleted)


@router.get("/phone-pin", response_model=PhonePin)
def get_phone_pin(user: dict = Depends(current_user)) -> PhonePin:
    """Whether the caller has a personal phone PIN, used when phoning a PIN-protected agent, and whether it is locked."""
    return _pin_response(user_phone_pins_repo().get(user["id"]))


@router.put("/phone-pin", response_model=PhonePin)
def set_phone_pin(body: PhonePinBody, user: dict = Depends(session_user)) -> PhonePin:
    """Set or change the caller's personal phone PIN (4 to 6 digits). Setting it also lifts a lock."""
    return _pin_response(user_phone_pins_repo().set(user["id"], hash_pin(body.pin)))


@router.delete("/phone-pin", status_code=204, response_class=Response, responses={404: {}})
def delete_phone_pin(user: dict = Depends(session_user)) -> Response:
    """Remove the caller's personal phone PIN. PIN-protected agents then refuse their phone calls."""
    if not user_phone_pins_repo().delete(user["id"]):
        return JSONResponse(status_code=404, content={"error": "phone_pin_not_set"})
    return Response(status_code=204)
