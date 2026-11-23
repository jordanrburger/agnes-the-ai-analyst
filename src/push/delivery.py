from __future__ import annotations

import logging
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from app.worker.registry import Deferred
from src.push import apns, presence
from src.push import statuses as ledger
from src.push.config import ApnsConfig, apns_config, signing_key
from src.push.service import (
    CARD_KINDS,
    COALESCE_S,
    KIND_ANSWER,
    KIND_RETRACT,
    MAX_ATTEMPTS,
    RATE_LIMIT_RETRY_S,
    SERVER_RETRY_S,
    enqueue_retract,
)

logger = logging.getLogger(__name__)

BODIES = {
    "answer": "Answered",
    "approval": "Needs your approval",
    "question": "Needs your answer",
    "hand": "Needs you to take over its computer",
}
BAD_TOKEN_REASONS = frozenset({"BadDeviceToken", "DeviceTokenNotForTopic"})
RETRYABLE_AUTH_REASONS = frozenset({"ExpiredProviderToken", "InvalidProviderToken"})
DEFAULT_TITLE = "Agnes"
CONVERSATION_TITLE_MAX = 80
BODY_SEPARATOR = " \u00b7 "
UNTITLED = frozenset({"untitled chat", "new chat"})


@dataclass(frozen=True)
class Verdict:
    status: str
    reason: str


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _preflight(
    row: dict[str, Any], config: ApnsConfig, now: datetime
) -> tuple[Verdict | None, dict | None, dict | None]:
    from app.auth.pat_resolver import pat_is_expired
    from src.repositories import access_token_repo, chat_session_repo, push_devices_repo, users_repo
    from src.service_accounts import is_person

    device = push_devices_repo().get(row["device_id"])
    if device is None or device["disabled_at"] is not None:
        return Verdict(ledger.STALE, "device_disabled"), device, None
    if device["binding_generation"] != row["binding_generation"] or device["user_id"] != row["user_id"]:
        return Verdict(ledger.STALE, "binding_changed"), device, None
    if not config.enabled or not config.team_id or not config.key_ids.get(device["environment"]):
        return Verdict(ledger.UNAVAILABLE, "not_configured"), device, None
    if not signing_key(device["environment"]):
        return Verdict(ledger.UNAVAILABLE, "no_signing_key"), device, None
    user = users_repo().get_by_id(row["user_id"])
    if not user or not bool(user.get("active", True)) or not is_person(user):
        return Verdict(ledger.STALE, "user_inactive"), device, None
    token = access_token_repo().get_by_id(device["token_jti"])
    if (
        not token
        or token.get("revoked_at") is not None
        or token.get("user_id") != row["user_id"]
        or pat_is_expired(token)
    ):
        push_devices_repo().disable_binding(device["id"], device["binding_generation"], "token_invalid")
        return Verdict(ledger.STALE, "token_invalid"), device, user
    email = user.get("email") or ""
    if row["session_id"] not in chat_session_repo().openable_session_ids([row["session_id"]], email):
        return Verdict(ledger.STALE, "no_session_access"), device, user
    expires_at = _aware(row.get("expires_at"))
    if expires_at is not None and now >= expires_at:
        return Verdict(ledger.EXPIRED, "expired"), device, user
    if row["kind"] == KIND_RETRACT:
        return None, device, user
    if row["kind"] in CARD_KINDS and not presence.is_card_pending(row["session_id"], row["target_id"] or ""):
        return Verdict(ledger.SUPPRESSED_RESOLVED, "not_pending"), device, user
    if presence.is_present(row["session_id"], email):
        return Verdict(ledger.SUPPRESSED_PRESENT, "present"), device, user
    return None, device, user


def _clip(text: str, limit: int) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) <= limit:
        return collapsed
    cut = collapsed[: limit - 1]
    if " " in cut and collapsed[limit - 1] != " ":
        cut = cut.rsplit(" ", 1)[0]
    else:
        cut = collapsed[: _grapheme_end(collapsed, limit - 1)]
    cut = cut.rstrip()
    return cut + "\u2026" if cut else ""


def _extends_grapheme(ch: str) -> bool:
    code = ord(ch)
    return (
        unicodedata.category(ch) in ("Mn", "Mc", "Me")
        or code == 0x200D
        or 0xFE00 <= code <= 0xFE0F
        or 0x1F3FB <= code <= 0x1F3FF
        or 0xE0020 <= code <= 0xE007F
        or 0xE0100 <= code <= 0xE01EF
    )


def _is_regional_indicator(ch: str) -> bool:
    return 0x1F1E6 <= ord(ch) <= 0x1F1FF


def _grapheme_end(text: str, end: int) -> int:
    while 0 < end < len(text) and (_extends_grapheme(text[end]) or text[end - 1] == "\u200d"):
        end -= 1
    if 0 < end < len(text) and _is_regional_indicator(text[end]):
        run = 0
        while end - run > 0 and _is_regional_indicator(text[end - run - 1]):
            run += 1
        if run % 2:
            end -= 1
    return end


def _conversation_title(session: Any) -> str:
    title = _clip(str(getattr(session, "title", None) or ""), CONVERSATION_TITLE_MAX)
    if not title or title.casefold() in UNTITLED:
        return ""
    return title


def _alert_text(user: dict[str, Any], session_id: str, kind: str) -> tuple[str, str]:
    from app.chat.agent_display import resolve_agent_display
    from src.repositories import chat_session_repo

    title, body = DEFAULT_TITLE, BODIES[kind]
    try:
        session = chat_session_repo().get_session(session_id)
    except Exception:
        logger.warning("push session lookup failed for session %s", session_id, exc_info=True)
        return title, body
    conversation = _conversation_title(session)
    if conversation:
        body = f"{body}{BODY_SEPARATOR}{conversation}"
    try:
        agent_id = getattr(session, "agent_id", None)
        if agent_id:
            display = resolve_agent_display(str(user["id"]), [agent_id]).get(agent_id)
            if display is not None and not display.is_default and display.name:
                title = display.name
    except Exception:
        logger.warning("push title lookup failed for session %s", session_id, exc_info=True)
    return title, body


def _badge(user_id: str) -> tuple[int, int] | None:
    from app.notifications import inbox_counts

    try:
        counts = inbox_counts(user_id)
        return max(0, int(counts["needs_you_new"])), int(counts["needs_you_new_as_of"])
    except Exception:
        logger.warning("push badge count failed for user %s", user_id, exc_info=True)
        return None


def _credentials(config: ApnsConfig, environment: str) -> apns.ApnsCredentials:
    return apns.ApnsCredentials(
        environment=environment,
        team_id=config.team_id,
        key_id=config.key_ids[environment],
        signing_key=signing_key(environment) or "",
    )


def _log(row: dict[str, Any], attempt: int, status: str, reason: str | None, apns_id: str | None) -> None:
    logger.info(
        "push delivery event=%s device=%s attempt=%d status=%s reason=%s apns_id=%s",
        row["event_key"],
        row["device_id"],
        attempt,
        status,
        reason or "-",
        apns_id or "-",
    )


def _retry_or_expire(scope: Any, now: datetime, delay_s: int, response: apns.ApnsResponse) -> Deferred | dict:
    row = scope.row
    expires_at = _aware(row.get("expires_at"))
    run_after = now + timedelta(seconds=delay_s)
    if expires_at is not None and run_after >= expires_at:
        scope.settle(ledger.EXPIRED, last_status=response.status, last_reason=response.reason)
        return {"status": ledger.EXPIRED}
    if row["attempts"] >= MAX_ATTEMPTS:
        scope.settle(ledger.FAILED, last_status=response.status, last_reason=response.reason)
        return {"status": ledger.FAILED}
    scope.settle(ledger.RETRY, last_status=response.status, last_reason=response.reason, apns_id=response.apns_id)
    return Deferred(run_after=run_after)


def _handle_response(scope: Any, response: apns.ApnsResponse, now: datetime) -> Deferred | dict:
    status = response.status
    if status == 200:
        scope.settle(ledger.SENT, last_status=status, last_reason=response.reason, apns_id=response.apns_id)
        return {"status": ledger.SENT}
    if status == 410:
        scope.disable_device("apns_unregistered", invalid_since=response.timestamp)
        scope.settle(ledger.FAILED, last_status=status, last_reason=response.reason)
        return {"status": ledger.FAILED}
    if status == 400 and response.reason in BAD_TOKEN_REASONS:
        scope.disable_device("apns_bad_token")
        scope.settle(ledger.FAILED, last_status=status, last_reason=response.reason)
        return {"status": ledger.FAILED}
    if status == 429:
        return _retry_or_expire(scope, now, RATE_LIMIT_RETRY_S, response)
    if status == 403 and response.reason in RETRYABLE_AUTH_REASONS:
        return _retry_or_expire(scope, now, RATE_LIMIT_RETRY_S, response)
    if status == 0 and response.reason and response.reason.startswith("credentials_"):
        scope.settle(ledger.UNAVAILABLE, last_status=status, last_reason=response.reason)
        return {"status": ledger.UNAVAILABLE}
    if status == 0 or status >= 500:
        return _retry_or_expire(scope, now, SERVER_RETRY_S, response)
    scope.settle(ledger.FAILED, last_status=status, last_reason=response.reason)
    return {"status": ledger.FAILED}


def run_push_deliver(payload: dict) -> Deferred | dict:
    delivery_id = payload.get("delivery_id")
    if not delivery_id:
        return {"status": "skipped", "reason": "missing_delivery_id"}
    from src.repositories import RequiresPostgresBackend, push_deliveries_repo

    try:
        deliveries = push_deliveries_repo()
    except RequiresPostgresBackend:
        return {"status": "skipped", "reason": "requires_postgres_backend"}
    arm_generation = int(payload.get("arm_generation") or 0)
    row = deliveries.get(delivery_id)
    now = datetime.now(UTC)
    if row is None:
        return {"status": "skipped", "reason": "missing"}
    if row["arm_generation"] != arm_generation:
        return {"status": "skipped", "reason": "superseded"}
    if not ledger.is_claimable(row["status"], row["claimed_at"], now):
        return {"status": "skipped", "reason": "not_pending"}
    config = apns_config()
    verdict, _device, user = _preflight(row, config, now)
    if verdict is not None:
        deliveries.settle(row["id"], verdict.status, arm_generation=arm_generation, last_reason=verdict.reason)
        _log(row, row["attempts"], verdict.status, verdict.reason, None)
        return {"status": verdict.status, "reason": verdict.reason}
    title, body = ("", "") if row["kind"] == KIND_RETRACT else _alert_text(user or {}, row["session_id"], row["kind"])
    badge = None if row["kind"] == KIND_RETRACT else _badge(row["user_id"])
    with deliveries.send_scope(delivery_id, arm_generation=arm_generation, coalesce_seconds=COALESCE_S) as scope:
        if scope.outcome != ledger.CLAIMED:
            return {"status": scope.outcome}
        try:
            result = _send_claimed(scope, config, title, body, badge)
        except Exception:
            logger.exception(
                "push delivery event=%s device=%s failed unexpectedly", scope.row["event_key"], scope.row["device_id"]
            )
            scope.settle(ledger.FAILED, last_reason="internal_error")
            return {"status": ledger.FAILED}
    if (
        isinstance(result, dict)
        and result.get("status") == ledger.SENT
        and row["kind"] in CARD_KINDS
        and not presence.is_card_pending(row["session_id"], row["target_id"] or "")
    ):
        enqueue_retract(row["session_id"], row["target_id"] or "")
    return result


def _send_claimed(
    scope: Any, config: ApnsConfig, title: str, body: str, badge: tuple[int, int] | None
) -> Deferred | dict:
    claimed, device = scope.row, scope.device
    count, as_of = badge if badge is not None else (None, None)
    kind = claimed["kind"]
    expiration = int(_aware(claimed["expires_at"]).timestamp()) if claimed.get("expires_at") else 0
    if kind == KIND_RETRACT:
        request = apns.ApnsRequest(
            device_token=device["device_token"],
            topic=device["topic"],
            payload=apns.build_retract_payload(
                thread_id=apns.card_thread_id(claimed["session_id"], claimed["target_id"] or ""),
                session_id=claimed["session_id"],
                request_id=claimed["target_id"] or "",
                registration_id=device["id"],
                registration_generation=device["binding_generation"],
            ),
            collapse_id="",
            expiration=expiration,
            push_type="background",
            priority=5,
        )
        response = apns.gateway().send(_credentials(config, device["environment"]), request)
        _log(claimed, claimed["attempts"], str(response.status), response.reason, response.apns_id)
        return _handle_response(scope, response, datetime.now(UTC))
    card = kind in CARD_KINDS
    thread_id = (
        apns.card_thread_id(claimed["session_id"], claimed["target_id"] or "") if card else claimed["session_id"]
    )
    request = apns.ApnsRequest(
        device_token=device["device_token"],
        topic=device["topic"],
        payload=apns.build_payload(
            title=title,
            body=body or BODIES[kind],
            thread_id=thread_id,
            session_id=claimed["session_id"],
            kind=kind,
            registration_id=device["id"],
            registration_generation=device["binding_generation"],
            request_id=claimed["target_id"] if card else None,
            badge=count,
            badge_as_of=as_of,
        ),
        collapse_id=apns.collapse_id_for("card", thread_id)
        if card
        else apns.collapse_id_for("ans" if kind == KIND_ANSWER else "card", claimed["session_id"]),
        expiration=expiration,
    )
    response = apns.gateway().send(_credentials(config, device["environment"]), request)
    _log(claimed, claimed["attempts"], str(response.status), response.reason, response.apns_id)
    return _handle_response(scope, response, datetime.now(UTC))
