from __future__ import annotations

import hashlib
import re
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from src.repositories import user_phone_numbers_repo
from src.repositories.user_phone_numbers_pg import MAX_ATTEMPTS, VerifyResult
from src.voice.config import require_voice_ready
from src.voice.twilio import TwilioClient, TwilioError, twiml_say_hangup

CHALLENGE_TTL_SECONDS = 600
MAX_CHALLENGES_PER_DAY = 3
_E164 = re.compile(r"^\+[1-9]\d{7,14}$")
_SEPARATORS = re.compile(r"[\s\-]")


class EnrolmentError(Exception):
    def __init__(self, status_code: int, error: str, **extra: Any) -> None:
        super().__init__(error)
        self.status_code = status_code
        self.error = error
        self.extra = extra

    def body(self) -> dict[str, Any]:
        return {"error": self.error, **self.extra}


def normalize_e164(raw: str) -> str:
    number = _SEPARATORS.sub("", raw or "")
    if not _E164.fullmatch(number):
        raise ValueError("invalid_phone_number")
    return number


def code_hash(challenge_id: str, code: str) -> str:
    return hashlib.sha256(f"{challenge_id}:{code}".encode()).hexdigest()


def _code_message(code: str, e164: str) -> tuple[str, str]:
    spoken = ", ".join(code)
    if e164.startswith("+420"):
        return f"Váš ověřovací kód pro Agnes je {spoken}. Opakuji: {spoken}.", "cs-CZ"
    return f"Your Agnes verification code is {spoken}. Again: {spoken}.", "en-US"


def start_enrolment(user: dict, raw_number: str, *, twilio: TwilioClient | None = None) -> dict:
    try:
        e164 = normalize_e164(raw_number)
    except ValueError as exc:
        raise EnrolmentError(400, "invalid_phone_number") from exc
    config, credentials = require_voice_ready(phone=True)
    if not config.enrolment_from_number:
        raise EnrolmentError(503, "voice_enrolment_not_configured")
    repo = user_phone_numbers_repo()
    if repo.number_owner(e164) is not None:
        raise EnrolmentError(409, "number_taken")
    now = datetime.now(UTC)
    if repo.challenges_since(user["id"], now - timedelta(days=1)) >= MAX_CHALLENGES_PER_DAY:
        raise EnrolmentError(429, "enrolment_rate_limited")
    challenge_id = str(uuid.uuid4())
    code = f"{secrets.randbelow(10**6):06d}"
    challenge = repo.create_challenge(
        challenge_id=challenge_id,
        user_id=user["id"],
        e164=e164,
        code_hash=code_hash(challenge_id, code),
        expires_at=now + timedelta(seconds=CHALLENGE_TTL_SECONDS),
    )
    client = twilio or TwilioClient(str(credentials.twilio_account_sid), str(credentials.twilio_auth_token))
    text, language = _code_message(code, e164)
    try:
        client.create_call(to=e164, from_=config.enrolment_from_number, twiml=twiml_say_hangup(text, language))
    except TwilioError as exc:
        raise EnrolmentError(502, "enrolment_call_failed") from exc
    return {"challenge_id": challenge["id"], "expires_at": challenge["expires_at"], "e164": e164}


def verify_enrolment(user: dict, challenge_id: str, code: str) -> dict:
    repo = user_phone_numbers_repo()
    challenge = repo.get_challenge(challenge_id, user["id"])
    if challenge is None:
        raise EnrolmentError(410, "challenge_expired")
    result = repo.verify(
        challenge_id,
        user["id"],
        lambda candidate: code_hash(challenge_id, candidate),
        (code or "").strip(),
        datetime.now(UTC),
    )
    if result is VerifyResult.WRONG_CODE:
        current = repo.get_challenge(challenge_id, user["id"])
        attempts = int(current["attempts"]) if current else MAX_ATTEMPTS
        raise EnrolmentError(400, "wrong_code", attempts_left=max(MAX_ATTEMPTS - attempts, 0))
    if result is VerifyResult.BURNED:
        raise EnrolmentError(410, "challenge_burned")
    if result is VerifyResult.EXPIRED:
        raise EnrolmentError(410, "challenge_expired")
    if result is VerifyResult.TAKEN:
        raise EnrolmentError(409, "number_taken")
    for row in repo.list_for_user(user["id"]):
        if row["e164"] == challenge["e164"]:
            return row
    raise EnrolmentError(409, "number_taken")
