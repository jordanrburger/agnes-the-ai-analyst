from __future__ import annotations

import hashlib
import hmac
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

MAX_BODY_BYTES = 256 * 1024
TOLERANCE = timedelta(minutes=5)
TIMESTAMP_HEADER = "x-personio-webhook-timestamp"
SIGNATURE_HEADER = "x-personio-webhook-signature"
KEY_IDS_HEADER = "x-personio-webhook-signature-key-ids"
ID_PATTERN = re.compile(r"^(?!\.+$)[A-Za-z0-9_.:-]{1,64}$")
HEX_PATTERN = re.compile(r"^[0-9a-f]{64}$")
REFRESH_EVENTS = frozenset(
    {
        "person.created",
        "person.updated",
        "person.deleted",
        "employment.created",
        "employment.updated",
        "employment.updated.cost-centers",
        "employment.deleted",
        "employment.started",
        "employment.terminated",
    }
)


class EventRejected(Exception):
    def __init__(self, status: int, reason: str) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason


@dataclass(frozen=True)
class ParsedEvent:
    event_name: str
    occurred_at: datetime | None
    person_ref: str | None
    body_sha256: str
    key_ids: str | None


def expected_signature(secret: str, timestamp: str, raw_body: bytes) -> str:
    return hmac.new(secret.encode(), timestamp.encode() + b"." + raw_body, hashlib.sha256).hexdigest()


def timestamp_fresh(value: str, now: datetime | None = None) -> bool:
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    if stamp.tzinfo is None:
        return False
    return abs((now or datetime.now(UTC)) - stamp) <= TOLERANCE


def signature_valid(secret: str, timestamp: str, raw_body: bytes, header: str) -> bool:
    expected = expected_signature(secret, timestamp, raw_body).encode()
    matched = False
    for entry in header.split(","):
        candidate = entry.strip().lower()
        if HEX_PATTERN.match(candidate) and hmac.compare_digest(candidate.encode(), expected):
            matched = True
    return matched


def verify(secret: str, headers: dict[str, str], raw_body: bytes, now: datetime | None = None) -> str | None:
    timestamp = headers.get(TIMESTAMP_HEADER, "")
    signature = headers.get(SIGNATURE_HEADER, "")
    if not timestamp or not signature:
        raise EventRejected(401, "missing_signature")
    if not timestamp_fresh(timestamp, now):
        raise EventRejected(401, "stale_timestamp")
    if not signature_valid(secret, timestamp, raw_body, signature):
        raise EventRejected(401, "bad_signature")
    return headers.get(KEY_IDS_HEADER) or None


def parse(raw_body: bytes, company_id: str | None, key_ids: str | None) -> ParsedEvent:
    try:
        data = json.loads(raw_body)
    except ValueError as exc:
        raise EventRejected(400, "malformed_body") from exc
    if not isinstance(data, dict):
        raise EventRejected(400, "malformed_body")
    for required in ("company_id", "occurred_at", "event_name", "payload"):
        if required not in data:
            raise EventRejected(400, "malformed_body")
    if company_id is not None and str(data["company_id"]) != str(company_id):
        raise EventRejected(401, "wrong_company")
    name = data["event_name"]
    payload = data["payload"]
    if not isinstance(name, str) or not isinstance(payload, dict) or len(name) > 80:
        raise EventRejected(400, "malformed_body")
    person_ref = None
    if name.startswith("person."):
        person_ref = (payload.get("person") or {}).get("id") if isinstance(payload.get("person"), dict) else None
    elif name.startswith("employment."):
        employment = payload.get("employment")
        person_ref = employment.get("person_id") if isinstance(employment, dict) else None
    if person_ref is not None:
        person_ref = str(person_ref)
        if not ID_PATTERN.match(person_ref):
            raise EventRejected(400, "malformed_body")
    try:
        occurred = datetime.fromisoformat(str(data["occurred_at"]).replace("Z", "+00:00"))
    except ValueError:
        occurred = None
    return ParsedEvent(
        event_name=name,
        occurred_at=occurred,
        person_ref=person_ref,
        body_sha256=hashlib.sha256(raw_body).hexdigest(),
        key_ids=(key_ids or "")[:300] or None,
    )
