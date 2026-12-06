from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from app.worker.registry import Deferred
from src.inbox_roll_up import asks_person
from src.push import apns, presence
from src.push import statuses as ledger
from src.push.config import ApnsConfig, apns_config, inbox_burst_limit, signing_key
from src.push.inbox_projection import InboxProjection, project
from src.push.service import (
    CARD_KINDS,
    COALESCE_S,
    KIND_ANSWER,
    KIND_APPROVAL,
    KIND_INBOX,
    KIND_INBOX_SUMMARY,
    KIND_RETRACT,
    MAX_ATTEMPTS,
    RATE_LIMIT_RETRY_S,
    SERVER_RETRY_S,
    enqueue_retract,
)
from src.push.text import clip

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
CARD_SUMMARY_MAX = 120
BODY_SEPARATOR = " \u00b7 "
UNTITLED = frozenset({"untitled chat", "new chat"})
CATEGORY_NEEDS_YOU = "AGNES_NEEDS_YOU"
CATEGORY_APPROVAL = "AGNES_APPROVAL"
ACTIONS_DECIDE = "decide"
CATEGORY_UPDATE = "AGNES_UPDATE"
RELEVANCE_DEADLINE = 1.0
RELEVANCE_NEEDS_YOU = 0.75
RELEVANCE_UPDATE = 0.25
STRUCTURED_BODIES = {
    "answer": "Open the conversation to read it.",
    "approval": "Open the conversation to decide.",
    "question": "Open the conversation to answer.",
    "hand": "Open the conversation to continue.",
}


@dataclass(frozen=True)
class Verdict:
    status: str
    reason: str


@dataclass(frozen=True)
class Alert:
    title: str
    body: str
    subtitle: str | None = None
    category: str | None = None
    interruption_level: str | None = None
    relevance_score: float | None = None
    deadline: int | None = None
    area: str = ""
    notification_id: str | None = None
    needs_you: bool = True
    actions: str | None = None


EMPTY_ALERT = Alert("", "")
RENDER_FRESH_S = 1.0
MAX_RENDERS = 3


def _structured(device: dict[str, Any]) -> bool:
    return ledger.CAPABILITY_STRUCTURED in (device.get("capabilities") or [])


def _approval_actions(device: dict[str, Any]) -> bool:
    return _structured(device) and ledger.CAPABILITY_APPROVAL_ACTIONS in (device.get("capabilities") or [])


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _preflight(
    row: dict[str, Any], config: ApnsConfig, now: datetime
) -> tuple[Verdict | None, dict | None, dict | None]:
    from app.auth.pat_resolver import pat_is_expired
    from src.repositories import (
        access_token_repo,
        chat_session_repo,
        notifications_inbox_repo,
        push_devices_repo,
        users_repo,
    )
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
    if row["kind"] == KIND_INBOX_SUMMARY:
        return _summary_preflight(row, device, now), device, user
    if row["notification_id"] is not None:
        item = notifications_inbox_repo().push_view(row["user_id"], row["notification_id"])
        return _inbox_preflight(row, device, now, item), device, user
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
    if row["kind"] == KIND_ANSWER and device["alert_level"] == ledger.ALERT_NEEDS_YOU:
        return Verdict(ledger.SUPPRESSED_PREFERENCE, "needs_you_only"), device, user
    if presence.is_present(row["session_id"], email):
        return Verdict(ledger.SUPPRESSED_PRESENT, "present"), device, user
    return None, device, user


def _inbox_preflight(
    row: dict[str, Any], device: dict[str, Any], now: datetime, item: dict[str, Any] | None
) -> Verdict | None:
    from app.notifications import NEEDS_YOU_KINDS

    expires_at = _aware(row.get("expires_at"))
    if expires_at is not None and now >= expires_at:
        return Verdict(ledger.EXPIRED, "expired")
    live = item is not None and item["read_at"] is None and item["resolved_at"] is None
    if row["kind"] == KIND_RETRACT:
        return Verdict(ledger.SUPPRESSED_RESOLVED, "open_again") if live else None
    if not _structured(device):
        return Verdict(ledger.SUPPRESSED_PREFERENCE, "no_capability")
    if item is None:
        return Verdict(ledger.SUPPRESSED_RESOLVED, "notification_gone")
    if not live or not item["shown"]:
        return Verdict(ledger.SUPPRESSED_RESOLVED, "not_waiting")
    if item["push_generation"] != row["generation"]:
        return Verdict(ledger.SUPPRESSED_RESOLVED, "superseded")
    if item["kind"] in ledger.INBOX_EXCLUDED_KINDS:
        return Verdict(ledger.SUPPRESSED_RESOLVED, "excluded_kind")
    if device["alert_level"] == ledger.ALERT_NEEDS_YOU and not asks_person(item, NEEDS_YOU_KINDS):
        return Verdict(ledger.SUPPRESSED_PREFERENCE, "needs_you_only")
    return None


def _summary_preflight(row: dict[str, Any], device: dict[str, Any], now: datetime) -> Verdict | None:
    expires_at = _aware(row.get("expires_at"))
    if expires_at is not None and now >= expires_at:
        return Verdict(ledger.EXPIRED, "expired")
    if not _structured(device):
        return Verdict(ledger.SUPPRESSED_PREFERENCE, "no_capability")
    return None


def _summary_alert(asks: int, total: int) -> Alert | Verdict:
    if not total:
        return Verdict(ledger.SUPPRESSED_RESOLVED, "nothing_waiting")
    return Alert(
        title=DEFAULT_TITLE,
        subtitle="Several things need you" if asks else "Several updates",
        body=f"{total} new notification{'' if total == 1 else 's'}",
        category=CATEGORY_UPDATE,
        interruption_level="active" if asks else "passive",
        relevance_score=RELEVANCE_NEEDS_YOU if asks else RELEVANCE_UPDATE,
        area=DEFAULT_TITLE,
        needs_you=bool(asks),
    )


def _render(row: dict[str, Any], user: dict[str, Any], device: dict[str, Any]) -> Alert | Verdict:
    if row["kind"] in (KIND_RETRACT, KIND_INBOX_SUMMARY):
        return EMPTY_ALERT
    if row["kind"] == KIND_INBOX:
        return _inbox_alert(row, user)
    return _chat_alert(row, user, _structured(device), _approval_actions(device))


def _inbox_alert(row: dict[str, Any], user: dict[str, Any]) -> Alert | Verdict:
    from src.repositories import notifications_inbox_repo

    item = notifications_inbox_repo().push_view(row["user_id"], row["notification_id"])
    if item is None:
        return Verdict(ledger.SUPPRESSED_RESOLVED, "notification_gone")
    shown: InboxProjection | None = project(item, user)
    if shown is None:
        return Verdict(ledger.STALE, "no_target_access")
    deadline = _epoch(item.get("expires_at"))
    if not shown.needs_you:
        relevance = RELEVANCE_UPDATE
    else:
        relevance = RELEVANCE_NEEDS_YOU if deadline is None else RELEVANCE_DEADLINE
    return Alert(
        title=shown.title,
        subtitle=shown.subtitle,
        body=shown.body,
        category=CATEGORY_NEEDS_YOU if shown.needs_you else CATEGORY_UPDATE,
        interruption_level="active" if shown.needs_you else "passive",
        relevance_score=relevance,
        deadline=deadline,
        area=shown.title,
        needs_you=shown.needs_you,
    )


def _epoch(value: datetime | None) -> int | None:
    moment = _aware(value)
    return None if moment is None else int(moment.timestamp())


def _card_item(row: dict[str, Any]) -> tuple[str | None, int | None]:
    if row["kind"] not in CARD_KINDS:
        return None, None
    from app.chat.card_inbox import card_event_key
    from src.repositories import notifications_inbox_repo

    try:
        key = card_event_key(row["session_id"], row["kind"], row["target_id"] or "")
        item = notifications_inbox_repo().by_event_key(row["user_id"], key)
        return (str(item["id"]), _epoch(item["expires_at"])) if item else (None, None)
    except Exception:
        logger.warning("push card deadline lookup failed for session %s", row["session_id"], exc_info=True)
        return None, None


def _chat_alert(row: dict[str, Any], user: dict[str, Any], structured: bool, deciding: bool = False) -> Alert:
    kind = row["kind"]
    title, conversation = _alert_parts(user, row["session_id"])
    if not structured:
        return Alert(title, f"{BODIES[kind]}{BODY_SEPARATOR}{conversation}" if conversation else BODIES[kind])
    approval = deciding and kind == KIND_APPROVAL
    summary = clip(str(row.get("card_summary") or ""), CARD_SUMMARY_MAX) if approval else ""
    decide = approval and bool(row.get("decide"))
    body = summary or conversation or STRUCTURED_BODIES[kind]
    if kind == KIND_ANSWER:
        return Alert(
            title,
            body,
            subtitle=BODIES[kind],
            category=CATEGORY_UPDATE,
            relevance_score=RELEVANCE_UPDATE,
            needs_you=False,
        )
    notification_id, deadline = _card_item(row)
    return Alert(
        title,
        body,
        subtitle=BODIES[kind],
        category=CATEGORY_APPROVAL if decide else CATEGORY_NEEDS_YOU,
        interruption_level="active",
        relevance_score=RELEVANCE_NEEDS_YOU if deadline is None else RELEVANCE_DEADLINE,
        deadline=deadline,
        notification_id=notification_id,
        actions=ACTIONS_DECIDE if decide else None,
    )


def _conversation_title(session: Any) -> str:
    if getattr(session, "knowledge_repository_touched_at", None) is not None:
        return ""
    title = clip(str(getattr(session, "title", None) or ""), CONVERSATION_TITLE_MAX)
    if not title or title.casefold() in UNTITLED:
        return ""
    return title


def _alert_parts(user: dict[str, Any], session_id: str) -> tuple[str, str]:
    from app.chat.agent_display import resolve_agent_display
    from src.repositories import chat_session_repo

    title = DEFAULT_TITLE
    try:
        session = chat_session_repo().get_session(session_id)
    except Exception:
        logger.warning("push session lookup failed for session %s", session_id, exc_info=True)
        return title, ""
    conversation = _conversation_title(session)
    try:
        agent_id = getattr(session, "agent_id", None)
        if agent_id:
            display = resolve_agent_display(str(user["id"]), [agent_id]).get(agent_id)
            if display is not None and not display.is_default and display.name:
                title = display.name
    except Exception:
        logger.warning("push title lookup failed for session %s", session_id, exc_info=True)
    return title, conversation


def _badge(user_id: str) -> tuple[int, int] | None:
    from app.notifications import inbox_counts

    try:
        counts = inbox_counts(user_id)
        return max(0, int(counts["needs_you_badge"])), int(counts["needs_you_new_as_of"])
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
    attempt = 0
    while True:
        attempt += 1
        prepared = _prepare(row, config, datetime.now(UTC))
        if isinstance(prepared, Verdict):
            deliveries.settle(row["id"], prepared.status, arm_generation=arm_generation, last_reason=prepared.reason)
            _log(row, row["attempts"], prepared.status, prepared.reason, None)
            return {"status": prepared.status, "reason": prepared.reason}
        rendered_at = time.monotonic()
        try:
            with deliveries.send_scope(
                delivery_id, arm_generation=arm_generation, coalesce_seconds=COALESCE_S
            ) as scope:
                if scope.outcome != ledger.CLAIMED:
                    return {"status": scope.outcome}
                if attempt < MAX_RENDERS and time.monotonic() - rendered_at > RENDER_FRESH_S:
                    raise _StaleRender
                result = _send_checked(scope, prepared)
        except _StaleRender:
            continue
        _follow_up(row, result)
        return result


class _StaleRender(Exception):
    pass


@dataclass(frozen=True)
class Prepared:
    alert: Alert
    badge: tuple[int, int] | None
    credentials: apns.ApnsCredentials
    burst_limit: int


def _prepare(row: dict[str, Any], config: ApnsConfig, now: datetime) -> Verdict | Prepared:
    verdict, device, user = _preflight(row, config, now)
    if verdict is not None:
        return verdict
    device = device or {}
    rendered = _render(row, user or {}, device)
    if isinstance(rendered, Verdict):
        return rendered
    return Prepared(
        alert=rendered,
        badge=None if row["kind"] == KIND_RETRACT else _badge(row["user_id"]),
        credentials=_credentials(config, device["environment"]),
        burst_limit=inbox_burst_limit(),
    )


def _send_checked(scope: Any, prepared: Prepared) -> Deferred | dict:
    try:
        counted: list[str] = []
        checked: Alert | Verdict = _recheck(scope, prepared) or prepared.alert
        if checked is prepared.alert and scope.row["kind"] == KIND_INBOX_SUMMARY:
            checked, counted = _scoped_summary(scope)
        if isinstance(checked, Verdict):
            scope.settle(checked.status, last_reason=checked.reason)
            _log(scope.row, scope.row["attempts"], checked.status, checked.reason, None)
            return {"status": checked.status, "reason": checked.reason}
        result = _send_claimed(scope, prepared.credentials, checked, prepared.badge)
        if counted and isinstance(result, dict) and result.get("status") == ledger.SENT:
            scope.mark_summarized(counted)
        return result
    except Exception:
        logger.exception(
            "push delivery event=%s device=%s failed unexpectedly", scope.row["event_key"], scope.row["device_id"]
        )
        scope.settle(ledger.FAILED, last_reason="internal_error")
        return {"status": ledger.FAILED}


def _scoped_summary(scope: Any) -> tuple[Alert | Verdict, list[str]]:
    from app.notifications import NEEDS_YOU_KINDS

    counted, asks = scope.open_burst(sorted(NEEDS_YOU_KINDS))
    return _summary_alert(asks, len(counted)), counted


def _recheck(scope: Any, prepared: Prepared) -> Verdict | None:
    from src.repositories import notifications_inbox_repo

    row, device, now = scope.row, scope.device, datetime.now(UTC)
    if row["kind"] == KIND_INBOX_SUMMARY:
        return _summary_preflight(row, device, now)
    if row["notification_id"] is not None:
        item = notifications_inbox_repo().push_view_on(scope.connection, row["user_id"], row["notification_id"])
        verdict = _inbox_preflight(row, device, now, item)
        if verdict is None and row["kind"] == KIND_INBOX and scope.recent_inbox_sends() >= prepared.burst_limit:
            return Verdict(ledger.SUPPRESSED_BURST, "burst")
        return verdict
    if row["kind"] == KIND_ANSWER and device["alert_level"] == ledger.ALERT_NEEDS_YOU:
        return Verdict(ledger.SUPPRESSED_PREFERENCE, "needs_you_only")
    return None


def _follow_up(row: dict[str, Any], result: Deferred | dict) -> None:
    if (
        isinstance(result, dict)
        and result.get("status") == ledger.SENT
        and row["kind"] in CARD_KINDS
        and not presence.is_card_pending(row["session_id"], row["target_id"] or "")
    ):
        enqueue_retract(row["session_id"], row["target_id"] or "")


def _retract_payload(claimed: dict[str, Any], device: dict[str, Any]) -> dict[str, Any]:
    if claimed["notification_id"] is not None:
        return apns.build_inbox_retract_payload(
            notification_id=claimed["notification_id"],
            notification_generation=claimed["generation"],
            registration_id=device["id"],
            registration_generation=device["binding_generation"],
        )
    return apns.build_retract_payload(
        thread_id=apns.card_thread_id(claimed["session_id"], claimed["target_id"] or ""),
        session_id=claimed["session_id"],
        request_id=claimed["target_id"] or "",
        registration_id=device["id"],
        registration_generation=device["binding_generation"],
    )


def _send_claimed(
    scope: Any, credentials: apns.ApnsCredentials, alert: Alert, badge: tuple[int, int] | None
) -> Deferred | dict:
    claimed, device = scope.row, scope.device
    count, as_of = badge if badge is not None else (None, None)
    kind = claimed["kind"]
    expiration = _epoch(claimed.get("expires_at")) or 0
    if kind == KIND_RETRACT:
        request = apns.ApnsRequest(
            device_token=device["device_token"],
            topic=device["topic"],
            payload=_retract_payload(claimed, device),
            collapse_id="",
            expiration=expiration,
            push_type="background",
            priority=5,
        )
        response = apns.gateway().send(credentials, request)
        _log(claimed, claimed["attempts"], str(response.status), response.reason, response.apns_id)
        return _handle_response(scope, response, datetime.now(UTC))
    if kind in (KIND_INBOX, KIND_INBOX_SUMMARY):
        request = apns.ApnsRequest(
            device_token=device["device_token"],
            topic=device["topic"],
            payload=apns.build_inbox_payload(
                title=alert.title,
                subtitle=alert.subtitle or "",
                body=alert.body,
                thread_id=apns.inbox_thread_id(device["id"], device["binding_generation"], alert.area),
                needs_you=alert.needs_you,
                category=alert.category or CATEGORY_UPDATE,
                interruption_level=alert.interruption_level or "passive",
                relevance_score=alert.relevance_score or 0.0,
                delivery_id=claimed["id"],
                notification_id=claimed["notification_id"],
                registration_id=device["id"],
                registration_generation=device["binding_generation"],
                kind=kind,
                notification_generation=claimed["generation"],
                badge=count,
                badge_as_of=as_of,
                deadline=alert.deadline,
            ),
            collapse_id=apns.collapse_id_for("inbox", claimed["notification_id"])
            if kind == KIND_INBOX
            else apns.collapse_id_for("summary", device["id"]),
            expiration=expiration,
        )
        response = apns.gateway().send(credentials, request)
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
            title=alert.title,
            body=alert.body or BODIES[kind],
            thread_id=thread_id,
            session_id=claimed["session_id"],
            kind=kind,
            registration_id=device["id"],
            registration_generation=device["binding_generation"],
            request_id=claimed["target_id"] if card else None,
            badge=count,
            badge_as_of=as_of,
            subtitle=alert.subtitle,
            category=alert.category,
            interruption_level=alert.interruption_level,
            relevance_score=alert.relevance_score,
            deadline=alert.deadline,
            notification_id=alert.notification_id,
            delivery_id=claimed["id"],
            actions=alert.actions,
        ),
        collapse_id=apns.collapse_id_for("card", thread_id)
        if card
        else apns.collapse_id_for("ans" if kind == KIND_ANSWER else "card", claimed["session_id"]),
        expiration=expiration,
    )
    response = apns.gateway().send(credentials, request)
    _log(claimed, claimed["attempts"], str(response.status), response.reason, response.apns_id)
    return _handle_response(scope, response, datetime.now(UTC))
