from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as DeadlineExceeded
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx
import jwt

from src.push.config import APNS_HOSTS

logger = logging.getLogger(__name__)

PROVIDER_TOKEN_TTL_S = 50 * 60
CONNECT_TIMEOUT_S = 5.0
REQUEST_TIMEOUT_S = 10.0
TOTAL_TIMEOUT_S = 15.0
SEND_WORKERS = 16
TITLE_MAX = 80


@dataclass(frozen=True)
class ApnsCredentials:
    environment: str
    team_id: str
    key_id: str
    signing_key: str

    def fingerprint(self) -> tuple[str, str, str, str]:
        digest = hashlib.sha256(self.signing_key.encode()).hexdigest()
        return (self.environment, self.team_id, self.key_id, digest)


@dataclass(frozen=True)
class ApnsRequest:
    device_token: str
    topic: str
    payload: dict[str, Any]
    collapse_id: str
    expiration: int
    apns_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    push_type: str = "alert"
    priority: int = 10


@dataclass(frozen=True)
class ApnsResponse:
    status: int
    reason: str | None = None
    apns_id: str | None = None
    timestamp: datetime | None = None


class ApnsCredentialsError(Exception):
    pass


def build_payload(
    *,
    title: str,
    body: str,
    thread_id: str,
    session_id: str,
    kind: str,
    registration_id: str,
    registration_generation: int,
    request_id: str | None = None,
    badge: int | None = None,
    badge_as_of: int | None = None,
    subtitle: str | None = None,
    category: str | None = None,
    interruption_level: str | None = None,
    relevance_score: float | None = None,
    deadline: int | None = None,
    notification_id: str | None = None,
    delivery_id: str | None = None,
    actions: str | None = None,
) -> dict:
    clipped = " ".join(title.split())[:TITLE_MAX] or "Agnes"
    payload: dict[str, Any] = {
        "aps": {
            "alert": {"title": clipped, "body": body},
            "sound": "default",
            "thread-id": thread_id,
            "mutable-content": 1,
        },
        "session_id": session_id,
        "kind": kind,
        "registration_id": registration_id,
        "registration_generation": registration_generation,
    }
    if delivery_id:
        payload["delivery_id"] = delivery_id
    if badge is not None:
        payload["aps"]["badge"] = badge
        if badge_as_of is not None:
            payload["agnes_badge"] = badge
            payload["agnes_badge_as_of"] = badge_as_of
    if request_id:
        payload["request_id"] = request_id
        payload["chat_id"] = session_id
    if subtitle is not None:
        payload["aps"]["alert"] = {"title": clipped, "subtitle": subtitle, "body": body}
    if category is not None:
        payload["aps"]["category"] = category
    if interruption_level is not None:
        payload["aps"]["interruption-level"] = interruption_level
    if relevance_score is not None:
        payload["aps"]["relevance-score"] = relevance_score
    if deadline is not None:
        payload["deadline"] = deadline
    if notification_id is not None:
        payload["notification_id"] = notification_id
    if actions is not None:
        payload["actions"] = actions
    return payload


def build_inbox_payload(
    *,
    title: str,
    subtitle: str,
    body: str,
    thread_id: str,
    needs_you: bool,
    category: str,
    interruption_level: str,
    relevance_score: float,
    delivery_id: str,
    notification_id: str | None,
    registration_id: str,
    registration_generation: int,
    kind: str = "inbox",
    notification_generation: int | None = None,
    badge: int | None = None,
    badge_as_of: int | None = None,
    deadline: int | None = None,
) -> dict:
    aps: dict[str, Any] = {
        "alert": {"title": " ".join(title.split())[:TITLE_MAX] or "Agnes", "subtitle": subtitle, "body": body},
        "thread-id": thread_id,
        "mutable-content": 1,
        "category": category,
        "interruption-level": interruption_level,
        "relevance-score": relevance_score,
    }
    if needs_you:
        aps["sound"] = "default"
    payload: dict[str, Any] = {
        "aps": aps,
        "delivery_id": delivery_id,
        "kind": kind,
        "registration_id": registration_id,
        "registration_generation": registration_generation,
    }
    if notification_id is not None:
        payload["notification_id"] = notification_id
        payload["notification_generation"] = notification_generation
    if badge is not None:
        aps["badge"] = badge
        if badge_as_of is not None:
            payload["agnes_badge"] = badge
            payload["agnes_badge_as_of"] = badge_as_of
    if deadline is not None:
        payload["deadline"] = deadline
    return payload


def build_inbox_retract_payload(
    *, notification_id: str, notification_generation: int | None, registration_id: str, registration_generation: int
) -> dict:
    return {
        "aps": {"content-available": 1},
        "agnes_kind": "retract",
        "kind": "retract",
        "notification_id": notification_id,
        "notification_generation": notification_generation,
        "registration_id": registration_id,
        "registration_generation": registration_generation,
    }


def inbox_thread_id(registration_id: str, registration_generation: int, area: str) -> str:
    digest = hashlib.sha256(area.encode()).hexdigest()[:16]
    return f"{registration_id}:{registration_generation}:{digest}"


def card_thread_id(session_id: str, request_id: str) -> str:
    return f"{session_id}:{request_id}"


def build_retract_payload(
    *, thread_id: str, session_id: str, request_id: str, registration_id: str, registration_generation: int
) -> dict:
    return {
        "aps": {"content-available": 1, "thread-id": thread_id},
        "agnes_kind": "retract",
        "request_id": request_id,
        "chat_id": session_id,
        "session_id": session_id,
        "kind": "retract",
        "registration_id": registration_id,
        "registration_generation": registration_generation,
    }


def collapse_id_for(bucket: str, session_id: str) -> str:
    return f"{bucket}-{hashlib.sha256(session_id.encode()).hexdigest()[:32]}"


def _parse_response(response: httpx.Response) -> ApnsResponse:
    reason: str | None = None
    timestamp: datetime | None = None
    if response.content:
        try:
            body = json.loads(response.content)
        except ValueError:
            body = None
        if isinstance(body, dict):
            raw_reason = body.get("reason")
            reason = raw_reason if isinstance(raw_reason, str) else None
            raw_ts = body.get("timestamp")
            if isinstance(raw_ts, (int, float)) and not isinstance(raw_ts, bool):
                try:
                    timestamp = datetime.fromtimestamp(raw_ts / 1000, UTC)
                except (OverflowError, OSError, ValueError):
                    timestamp = None
    return ApnsResponse(
        status=response.status_code,
        reason=reason,
        apns_id=response.headers.get("apns-id"),
        timestamp=timestamp,
    )


class _Pool:
    def __init__(self, credentials: ApnsCredentials, transport: httpx.BaseTransport | None) -> None:
        self.fingerprint = credentials.fingerprint()
        self.credentials = credentials
        self.client = httpx.Client(
            base_url=f"https://{APNS_HOSTS[credentials.environment]}",
            http2=True,
            timeout=httpx.Timeout(REQUEST_TIMEOUT_S, connect=CONNECT_TIMEOUT_S, pool=CONNECT_TIMEOUT_S),
            transport=transport,
        )
        self._token: str | None = None
        self._issued_at = 0.0
        self._lock = threading.Lock()

    def provider_token(self) -> str:
        with self._lock:
            now = time.time()
            if self._token is None or now - self._issued_at >= PROVIDER_TOKEN_TTL_S:
                try:
                    self._token = jwt.encode(
                        {"iss": self.credentials.team_id, "iat": int(now)},
                        self.credentials.signing_key,
                        algorithm="ES256",
                        headers={"kid": self.credentials.key_id},
                    )
                except (ValueError, TypeError, jwt.PyJWTError) as exc:
                    raise ApnsCredentialsError(type(exc).__name__) from None
                self._issued_at = now
            return self._token

    def drop_provider_token(self) -> None:
        with self._lock:
            self._token = None

    def close(self) -> None:
        self.client.close()


class ApnsGateway:
    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self._transport = transport
        self._pools: dict[str, _Pool] = {}
        self._lock = threading.Lock()

    def _pool_for(self, credentials: ApnsCredentials) -> _Pool:
        fingerprint = credentials.fingerprint()
        stale: _Pool | None = None
        with self._lock:
            pool = self._pools.get(credentials.environment)
            if pool is None or pool.fingerprint != fingerprint:
                stale = pool
                pool = _Pool(credentials, self._transport)
                self._pools[credentials.environment] = pool
        if stale is not None:
            stale.close()
        return pool

    def send(self, credentials: ApnsCredentials, request: ApnsRequest) -> ApnsResponse:
        pool = self._pool_for(credentials)
        try:
            token = pool.provider_token()
        except ApnsCredentialsError as exc:
            return ApnsResponse(status=0, reason=f"credentials_{exc}")
        headers = {
            "authorization": f"bearer {token}",
            "apns-topic": request.topic,
            "apns-push-type": request.push_type,
            "apns-priority": str(request.priority),
            "apns-expiration": str(request.expiration),
            "apns-id": request.apns_id,
        }
        if request.collapse_id:
            headers["apns-collapse-id"] = request.collapse_id
        future = _executor().submit(
            pool.client.post,
            f"/3/device/{request.device_token}",
            headers=headers,
            content=json.dumps(request.payload, separators=(",", ":")).encode(),
        )
        try:
            response = future.result(timeout=TOTAL_TIMEOUT_S)
        except DeadlineExceeded:
            future.cancel()
            return ApnsResponse(status=0, reason="transport_DeadlineExceeded", apns_id=request.apns_id)
        except httpx.HTTPError as exc:
            return ApnsResponse(status=0, reason=f"transport_{type(exc).__name__}", apns_id=request.apns_id)
        parsed = _parse_response(response)
        if parsed.status == 403 and parsed.reason in ("ExpiredProviderToken", "InvalidProviderToken"):
            pool.drop_provider_token()
        if parsed.apns_id is None:
            parsed = ApnsResponse(parsed.status, parsed.reason, request.apns_id, parsed.timestamp)
        return parsed

    def close(self) -> None:
        with self._lock:
            pools = list(self._pools.values())
            self._pools.clear()
        for pool in pools:
            pool.close()


_gateway: ApnsGateway | None = None
_gateway_lock = threading.Lock()


def gateway() -> ApnsGateway:
    global _gateway
    with _gateway_lock:
        if _gateway is None:
            _gateway = ApnsGateway()
        return _gateway


_send_executor: ThreadPoolExecutor | None = None
_executor_lock = threading.Lock()


def _executor() -> ThreadPoolExecutor:
    global _send_executor
    with _executor_lock:
        if _send_executor is None:
            _send_executor = ThreadPoolExecutor(max_workers=SEND_WORKERS, thread_name_prefix="apns-send")
        return _send_executor
