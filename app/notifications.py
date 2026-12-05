"""Desktop/browser notification fan-out via the coordination pub/sub channel.

Wave-2F task 6: this replaces the old standalone `services/ws_gateway`
process (an aiohttp server on 127.0.0.1:8765 + a Unix-socket HTTP dispatch
endpoint, with notifications routed through a module-level `connections`
dict). Producers — the Telegram bot's on-demand script runner, and any
future callers — publish a notification for a user here; the GATEWAY-role
process(es) that hold a live desktop WebSocket for that user receive it via
:mod:`app.coordination` pub/sub and fan out to their local sockets (see
``app/api/notifications_ws.py`` for the consumer side).

Channel naming: one channel per user (``notify:{user}``) rather than one
global channel — a gateway process only subscribes to channels for users it
actually has a live connection for, so idle users generate no fan-out
traffic on any other gateway replica.

Memory-mode coordination backend: ``publish()`` calls every subscribed
handler synchronously in the caller's own thread/task — i.e. today's
single-process, same-call-stack delivery, unchanged. Redis-backed
coordination: ``publish()`` is a network call to Redis, and delivery reaches
every replica subscribed to the channel (cross-replica fan-out).
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from app.coordination.base import CoordinationUnavailable
from app.coordination.factory import coordination

logger = logging.getLogger(__name__)

_CHANNEL_PREFIX = "notify:"

INBOX_TITLE_MAX = 200
INBOX_BODY_MAX = 500
INBOX_KEY_MAX = 200
BELL_COUNT_CAP = 99

_REASONS: dict[str, str] = {
    "artifact_access_request": "You own this artifact",
    "artifact_access_request_declined": "You asked for access to an artifact",
    "artifact_ownership_offer": "Someone offered you an artifact",
    "artifact_ownership_answered": "You offered this artifact",
    "connection_access_request": "You are an admin on this instance",
    "connection_access_decision": "You asked for access to a connection",
    "artifact_share": "Someone shared an artifact with you",
    "artifact_mention": "You were mentioned",
    "channel_mention": "You were mentioned in a team channel",
    "collaborative_session_invitation": "You were invited to a Collaborative Session",
    "collaborative_session_message": "Another member's session wrote to your member session",
    "collaborative_session_question": "The session asked you about a use of your harness",
    "artifact_watch": "You watch this artifact",
    "personal_agent_message": "From Artifact updates",
    "personal_agent_budget": "Artifact updates ran out of budget",
    "report_action_outcome": "You ran this report action",
    "artifact_row_cap": "You own this artifact",
    "artifact_expiry": "You own or edit this artifact",
    "artifact_access_end": "You own this artifact",
    "artifact_data_approval": "An admin allowed you the numbers of an artifact",
    "artifact_data_approval_revoked": "You own this artifact",
    "artifact_public_link_admin_off": "You own this artifact",
    "workflow_task": "A workflow step is waiting for your answer",
    "workflow_message": "A workflow step sent you this message",
    "workflow_task_escalated": "A workflow question you were asked went to a second person",
    "workflow_task_not_escalated": "You own this workflow",
    "workflow_approval": "A workflow action is waiting for your approval",
    "workflow_consent_request": "A workflow asks you to lend your agent or connection",
    "artifact_code_review": "You own this artifact",
    "agent_schedule_attention": "You own this schedule",
    "agent_task_failed": "You own this agent",
    "agent_question": "An agent you can run asked you a question",
    "computer_hand_request": "An agent on your computer needs you to take over",
    "agent_question_expired": "You own this agent",
    "agent_question_late_answer": "You own this agent",
    "store_verification": "You published this item",
    "store_submission": "You submitted this item",
    "corporate_memory_pending": "You review Corporate Memory as an admin",
    "issue_support_reply": "You reported this issue",
    "issue_participant": "You take part in this report",
    "issue_awaiting_reply": "Your report waits for your reply",
    "certification_request_resolved": "You asked for or voted on this certification request",
    "data_request_resolved": "You reported that this data was missing",
    "admin_queue": "You are an admin on this instance",
    "admin_change_request": "Your chat asked to make an admin change",
    "admin_changes_made": "Your chat made admin changes",
    "sharepoint_crawl_overdue": "You are an admin on this instance",
    "service_account_token_expiry": "You are an admin on this instance",
    "service_problem": "You are an admin on this instance",
    "telemetry_identities_unowned": "You are an admin on this instance",
    "disk_guard_waiting": "You are an admin on this instance",
    "agent_share_decision": "You asked to share this agent",
    "agent_share_declined": "You asked to share this agent",
    "agent_share_changed": "You own this agent",
    "agent_transferred": "An admin made you this agent's owner",
    "data_app_transferred": "An admin made you this app's owner",
    "data_app_transferred_away": "You owned this app",
    "agent_shared_with_you": "You're in a group it was shared with",
    "template_share_decision": "You asked to share this template",
    "template_share_declined": "You asked to share this template",
    "template_shared_with_you": "You're in a group it was shared with",
    "folder_reindex": "You asked to reindex this folder",
    "memory_auto_default": "Your memory setting changed",
    "memory_capture": "You keep notes about yourself",
    "memory_sensitive_archive": "You keep notes about yourself",
    "decision_confirmation_requested": "A decision was recorded in your name",
    "decision_rejected": "You decided or recorded this decision",
    "decision_retired": "You decided or recorded this decision",
    "decision_linked": "You decide for this area",
    "decision_request_routed": "You decide for this area",
    "decision_request_draft": "Your agent drafted this decision request",
    "decision_request_resolved": "You asked for or voted on this decision",
    "metric_owner": "You own this metric",
    "certified_query_recertified": "You own artifacts that use this certified query",
    "knowledge_report": "You own or decide for this Knowledge item",
    "knowledge_report_resolved": "You reported a problem with a Knowledge item",
    "semantic_sync_prune_skipped": "You are an admin on this instance",
    "memory_curator": "You curate this memory area",
    "memory_question_ask": "You may know the answer to a question people asked",
    "memory_owner_digest": "You curate or decide for a memory area",
    "open_question_resolved": "You asked this question",
    "decision_offer_asked": "A colleague asked you to settle what Agnes knows",
    "decision_offer_answered": "You asked a colleague to settle this",
    "decision_offer_disagreed": "You curate this memory area",
    "decision_offer_fact_check": "You curate this memory area",
    "memory_curator_role": "Your group was given curation of this memory area",
    "issue_responder": "Your group responds to this report",
    "issue_responder_reply": "Your group responds to this report",
    "help_record": "Agnes asks whether an agent helped you",
    "directory_correction_decided": "You reported a correction to the directory",
    "directory_correction_confirm": "Someone reported a wrong place in the directory for a person on your team",
    "capability_evidence": "Agnes asks whether someone who did work for you helped",
    "capability_proposal": "People confirmed work you did, so Agnes proposes a Capability",
    "issue_connector_paused": "You are an admin on this instance",
    "monitoring_finding": "You pinned or follow this number",
    "chat_approval": "Your conversation is waiting for your approval",
    "chat_question": "Your conversation is waiting for your answer",
    "app_notice": "An app you own or administer sent this",
    "app_notice_needs_you": "An app you own or administer needs you",
    "agent_flag": "An agent flagged this for you or a group you are in",
}
NEEDS_YOU_KINDS: frozenset[str] = frozenset(
    {
        "admin_queue",
        "admin_change_request",
        "collaborative_session_question",
        "collaborative_session_invitation",
        "artifact_access_request",
        "artifact_ownership_offer",
        "connection_access_request",
        "agent_schedule_attention",
        "agent_task_failed",
        "agent_question",
        "computer_hand_request",
        "agent_share_declined",
        "template_share_declined",
        "artifact_expiry",
        "artifact_code_review",
        "workflow_task",
        "workflow_approval",
        "workflow_consent_request",
        "sharepoint_crawl_overdue",
        "service_account_token_expiry",
        "service_problem",
        "decision_confirmation_requested",
        "decision_request_routed",
        "decision_request_draft",
        "metric_owner",
        "knowledge_report",
        "memory_curator",
        "memory_question_ask",
        "decision_offer_asked",
        "decision_offer_disagreed",
        "decision_offer_fact_check",
        "issue_responder",
        "issue_responder_reply",
        "issue_connector_paused",
        "issue_awaiting_reply",
        "semantic_sync_prune_skipped",
        "help_record",
        "capability_evidence",
        "capability_proposal",
        "directory_correction_confirm",
        "monitoring_finding",
        "chat_approval",
        "chat_question",
        "app_notice_needs_you",
        "agent_flag",
    }
)
UPKEEP_KINDS: frozenset[str] = frozenset(
    {
        "admin_queue",
        "connection_access_request",
        "sharepoint_crawl_overdue",
        "service_account_token_expiry",
        "service_problem",
        "semantic_sync_prune_skipped",
        "issue_connector_paused",
    }
)
NOTIFICATION_SECTIONS: tuple[str, ...] = ("needs_you", "updates")
_EMPTY_BELL = {
    "unread": 0,
    "needs_you": 0,
    "needs_you_new": 0,
    "needs_you_badge": 0,
    "needs_fixing": 0,
    "updates_unread": 0,
}
_WALLET_KIND_PREFIXES = ("access.", "purchase.", "wallet.", "allowance.", "merchant.")
_DEFAULT_REASON = "Agnes sent this to you"


def notify_channel(user: str) -> str:
    """Return the coordination pub/sub channel name for ``user``."""
    return f"{_CHANNEL_PREFIX}{user}"


def inbox_reason(kind: str) -> str:
    if kind in _REASONS:
        return _REASONS[kind]
    if kind.startswith(_WALLET_KIND_PREFIXES):
        return "You receive Agent Wallet notices"
    return _DEFAULT_REASON


def _agnes_origins() -> set[str]:
    origins: set[str] = set()
    try:
        from app.artifacts.headers import main_origin

        origin = main_origin()
        if origin.startswith("https://"):
            origins.add(origin.lower())
    except Exception:
        logger.debug("inbox: main origin unavailable", exc_info=True)
    try:
        from app.instance_config import artifacts_origin

        reader_origin = artifacts_origin()
        if reader_origin:
            origins.add(reader_origin)
    except Exception:
        logger.debug("inbox: artifacts host unavailable", exc_info=True)
    return origins


def safe_inbox_url(url: Any) -> str | None:
    if not isinstance(url, str) or not url:
        return None
    if "\\" in url or any(ord(ch) < 0x21 or ord(ch) == 0x7F for ch in url):
        return None
    if url.startswith("/"):
        return None if url.startswith("//") else url
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if (
        parts.scheme not in ("https", "http")
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
    ):
        return None
    origin = f"{parts.scheme}://{parts.hostname.lower()}" + (f":{port}" if port else "")
    return url if origin in _agnes_origins() else None


def clip_text(value: Any, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    if not text:
        return None
    return text if len(text) <= limit else text[: limit - 1] + "\u2026"


def _optional_str(value: Any) -> str | None:
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        return None
    text = str(value)
    return text if text and len(text) <= INBOX_KEY_MAX else None


def inbox_envelope(payload: dict) -> dict[str, Any] | None:
    kind = payload.get("kind")
    event_key = payload.get("event_key")
    title = clip_text(payload.get("title"), INBOX_TITLE_MAX)
    if not isinstance(kind, str) or not kind or len(kind) > INBOX_KEY_MAX or not title:
        return None
    if not isinstance(event_key, str) or not event_key or len(event_key) > INBOX_KEY_MAX:
        return None
    return {
        "kind": kind,
        "title": title,
        "event_key": event_key,
        "body": clip_text(payload.get("body"), INBOX_BODY_MAX),
        "url": safe_inbox_url(payload.get("url")),
        "target_type": _optional_str(payload.get("target_type")),
        "target_id": _optional_str(payload.get("target_id")),
    }


def record_in_inbox(
    user: str,
    payload: dict,
    *,
    reopen: bool = False,
    visible_after: datetime | None = None,
    expires_at: datetime | None = None,
    quiet_repeat: bool = False,
) -> bool:
    """Store the item; False only when the inbox already held this ``event_key``
    (a repeat of something the person already has), so the caller can skip the
    live toast too. Every other outcome, including a failed write, is True."""
    envelope = inbox_envelope(payload)
    if envelope is None:
        return True
    try:
        from src.repositories import RequiresPostgresBackend, notifications_inbox_repo

        try:
            repo = notifications_inbox_repo()
        except RequiresPostgresBackend:
            return True
        if reopen:
            announced = repo.upsert_rolling(user_id=user, rearm=False, **envelope)
            return bool(announced) or not quiet_repeat
        else:
            return repo.add(user_id=user, visible_after=visible_after, expires_at=expires_at, **envelope) is not False
    except Exception:
        logger.warning("notification inbox write failed for %s (%s)", user, envelope["kind"], exc_info=True)
        from app.observability.metrics import record_notification_inbox_failure

        record_notification_inbox_failure(envelope["kind"])
    return True


def needs_you(row: dict[str, Any]) -> bool:
    return row.get("kind") in NEEDS_YOU_KINDS and row.get("resolved_at") is None


def is_upkeep(row: dict[str, Any]) -> bool:
    return row.get("kind") in UPKEEP_KINDS


def inbox_counts(user_id: str) -> dict[str, int]:
    from src.repositories import notifications_inbox_repo

    return notifications_inbox_repo().counts(user_id, sorted(NEEDS_YOU_KINDS), sorted(UPKEEP_KINDS))


def bell_counts(user_id: str) -> dict[str, int]:
    try:
        from src.repositories import RequiresPostgresBackend

        try:
            return inbox_counts(user_id)
        except RequiresPostgresBackend:
            return dict(_EMPTY_BELL)
    except Exception:
        logger.warning("notification bell counts failed for %s", user_id, exc_info=True)
        return dict(_EMPTY_BELL)


def agent_attention_count(user_id: str) -> int:
    from app.instance_config import get_agent_profiles_enabled

    if not get_agent_profiles_enabled():
        return 0
    try:
        from src.repositories import RequiresPostgresBackend, agent_runs_repo

        return int(agent_runs_repo().count_attention_for_owner(user_id))
    except RequiresPostgresBackend:
        logger.debug("agent attention count needs the Postgres backend")
        return 0
    except Exception:
        logger.warning("agent attention count failed for %s", user_id, exc_info=True)
        return 0


def admin_signal_count(user: dict | None, *, wait: bool = True) -> int:
    if not user:
        return 0
    try:
        from app.auth.access import is_admin_session

        if not is_admin_session(user):
            return 0
        from app.services.admin_dashboard import needs_fixing_if_cached, resolve_needs_fixing

        signals = resolve_needs_fixing() if wait else needs_fixing_if_cached()
    except Exception:
        logger.warning("admin signal count failed for %s", user.get("id"), exc_info=True)
        return 0
    return sum(1 for s in signals or [] if s.failed or s.count > 0)


def with_agents(counts: dict[str, int], agents: int, signals: int = 0) -> dict[str, int]:
    return {
        **counts,
        "needs_you": int(counts.get("needs_you") or 0) + agents,
        "agents_need_you": agents,
        "admin_signals": signals,
    }


def capped_count(count: int) -> str:
    return str(count) if count < BELL_COUNT_CAP + 1 else f"{BELL_COUNT_CAP}+"


def bell_label(counts: dict[str, int]) -> str:
    parts = []
    if counts.get("needs_you"):
        parts.append(f"{capped_count(counts['needs_you'])} need you")
        if counts.get("needs_you_new"):
            parts.append(f"{capped_count(counts['needs_you_new'])} new")
    if counts.get("updates_unread"):
        noun = "update" if counts["updates_unread"] == 1 else "updates"
        parts.append(f"{counts['updates_unread']} unread {noun}")
    return "Inbox — " + ", ".join(parts) if parts else "Inbox"


def admin_recipients() -> list[dict[str, Any]]:
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo
    from src.service_accounts import is_person

    group = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
    if not group:
        return []
    return [
        {"id": member["id"], "email": member.get("email")}
        for member in user_group_members_repo().list_members_for_group(group["id"])
        if member.get("active", True) is not False and is_person(member)
    ]


def resolve_notifications(event_key: str, resolution: str | None = None, *, by_user_id: str | None = None) -> None:
    try:
        from src.repositories import RequiresPostgresBackend, notifications_inbox_repo

        try:
            repo = notifications_inbox_repo()
        except RequiresPostgresBackend:
            return
        repo.resolve(event_key, clip_text(resolution, INBOX_TITLE_MAX), by_user_id)
    except Exception:
        logger.warning("notification resolve failed for %s", event_key, exc_info=True)


def reopen_notification(event_key: str, resolution: str) -> None:
    try:
        from src.repositories import RequiresPostgresBackend, notifications_inbox_repo

        try:
            repo = notifications_inbox_repo()
        except RequiresPostgresBackend:
            return
        repo.reopen(event_key, clip_text(resolution, INBOX_TITLE_MAX) or resolution)
    except Exception:
        logger.warning("notification reopen failed for %s", event_key, exc_info=True)


def resolve_target_notifications(
    kind: str,
    target_type: str,
    target_id: str | None = None,
    resolution: str | None = None,
    *,
    user_id: str | None = None,
    except_event_key: str | None = None,
    by_user_id: str | None = None,
    resolved_at: datetime | None = None,
) -> None:
    try:
        from src.repositories import RequiresPostgresBackend, notifications_inbox_repo

        try:
            repo = notifications_inbox_repo()
        except RequiresPostgresBackend:
            return
        repo.resolve_target(
            kind,
            target_type,
            target_id,
            clip_text(resolution, INBOX_TITLE_MAX),
            user_id,
            except_event_key,
            by_user_id,
            resolved_at=resolved_at,
        )
    except Exception:
        logger.warning("notification resolve failed for %s %s:%s", kind, target_type, target_id, exc_info=True)


def publish_notification(
    user: str, payload: dict, *, inbox: bool = True, reopen: bool = False, quiet_repeat: bool = False
) -> None:
    """Publish a desktop/browser notification for ``user`` and keep it in their inbox.

    ``payload`` is an arbitrary JSON-serializable dict — the WS consumer
    wraps it as ``{"type": "notification", **payload}`` before sending to
    the client (see ``app/api/notifications_ws.py::_deliver``).

    When ``payload`` carries the inbox envelope (``kind``, ``title`` and
    ``event_key``; optionally ``body``, ``url``, ``target_type`` and
    ``target_id``) and ``inbox`` is true, the item is also stored in the
    user's notification inbox. Storing is best-effort and independent of
    the live publish: neither failing stops the other, and neither raises
    into the producer. With ``reopen`` an item already stored under the same
    ``event_key`` that was handled comes back as new and not yet handled, for
    work that can come back after it was done; one that is still open is
    updated in place and keeps its read state.
    """
    from src.brain_testing.holdback import hold, holding

    if holding():
        hold(
            "notification",
            name=_optional_str(payload.get("kind")),
            recipient=user,
            title=clip_text(payload.get("title"), INBOX_TITLE_MAX),
            target_type=_optional_str(payload.get("target_type")),
            target_id=_optional_str(payload.get("target_id")),
        )
        return
    if inbox and not record_in_inbox(user, payload, reopen=reopen, quiet_repeat=quiet_repeat):
        return  # already in their inbox: a repeat must not toast twice
    try:
        message = json.dumps(payload)
        coordination().publish(notify_channel(user), message)
    except CoordinationUnavailable:
        logger.warning(
            "notification dropped for %s: coordination backend unavailable",
            user,
        )


def enqueue_push(user_id: str, intent: Any) -> int:
    from src.push.service import enqueue

    return enqueue(user_id, intent)


def enqueue_push_for_email(email: str | None, intent: Any) -> int:
    from src.push.service import enqueue_for_email

    return enqueue_for_email(email, intent)
