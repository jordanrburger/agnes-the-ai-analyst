from __future__ import annotations

from app.instance_config import get_instance_brand_short, with_brand
import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

from app.chat.agent_conversations import topics_enabled
from src.repositories.agent_conversations_pg import AGENT_POST_KEY_PREFIX, TopicClosed

logger = logging.getLogger(__name__)

SWEEP_JOB_KIND = "agent-notify-sweep"
BATCH_LIMIT = 50
LEASE = timedelta(minutes=2)
RETRY_DELAY = timedelta(minutes=1)
MAX_ATTEMPTS = 2

NOT_CONFIGURED_NOTE = "Notice from {brand}: Slack is not set up on this instance, so you are notified in {brand} only."
NOT_LINKED_NOTE = (
    "Notice from {brand}: your Slack account is not linked, so you are notified in {brand} only. "
    "Send /agnes link in Slack to link it."
)
FAILED_NOTE = "Notice from {brand}: the Slack notification for the message above could not be delivered."
UNKNOWN_NOTE = "Notice from {brand}: the Slack notification for the message above may not have been delivered."


def link_for(session_id: str) -> str:
    return f"/chat?session={quote(session_id, safe='')}"


def _absolute(url: str | None) -> str | None:
    if not url:
        return None
    from app.auth.public_url import pinned_public_base_url, shareable_origin

    origin = shareable_origin() or pinned_public_base_url()
    return f"{origin.rstrip('/')}{url}" if origin else None


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def slack_text(row: dict[str, Any]) -> str:
    title = _escape(str(row["title"]))
    url = _absolute(row.get("url"))
    if url is None:
        return f"{title}\nOpen {get_instance_brand_short()} to read it."
    return f"{title}\n<{url}|Open in {get_instance_brand_short()}>"


def enabled() -> bool:
    from app.switches import switch_value

    return topics_enabled() and bool(switch_value("autonomous_agent"))


def enqueue_sweep() -> None:
    from src.repositories import jobs_repo

    jobs_repo().enqueue(SWEEP_JOB_KIND, {}, idempotency_key=SWEEP_JOB_KIND)


def _slack_state(user_id: str) -> tuple[str | None, str | None]:
    from src.artifacts import watches
    from src.repositories import users_repo

    user = users_repo().get_by_id(user_id)
    if user is None or user.get("active") is False:
        return None, "account_inactive"
    if not watches.slack_token():
        return None, "not_configured"
    slack_user_id = watches.slack_user_id(user_id)
    if not slack_user_id:
        return None, "not_linked"
    return slack_user_id, None


def slack_reachability(user_id: str) -> str | None:
    return _slack_state(user_id)[1]


def _append_note(conn, row: dict[str, Any], note_key: str, text: str) -> None:
    from src.repositories import agent_conversation_repo

    try:
        agent_conversation_repo().append_agent_post(
            conn,
            session_id=str(row["thread_session_id"]),
            content=with_brand(text),
            client_msg_id=f"{AGENT_POST_KEY_PREFIX}{note_key}",
        )
    except (TopicClosed, LookupError):
        logger.info("agent notify: note for %s not posted, the conversation is gone or closed", row["key"])


def _settle(
    row: dict[str, Any],
    state: str,
    *,
    error: str | None = None,
    remote_ref: str | None = None,
    retry_at: datetime | None = None,
    note: str | None = None,
    note_key: str | None = None,
) -> bool:
    from src.repositories import agent_conversation_repo, agent_notify_outbox_repo

    repo = agent_notify_outbox_repo()
    with repo.engine.begin() as conn:
        if note:
            agent_conversation_repo().lock_thread_on(conn, str(row["thread_session_id"]))
        settled = repo.settle_on(
            conn,
            str(row["key"]),
            str(row["claim_token"]),
            state=state,
            error=error,
            remote_ref=remote_ref,
            retry_at=retry_at,
            sent_at=datetime.now(UTC) if state == "sent" else None,
        )
        if settled and note:
            _append_note(conn, row, note_key or f"notify_note:{row['key']}", note)
    return settled


def _skip(row: dict[str, Any], reason: str) -> str:
    notes = {"not_configured": NOT_CONFIGURED_NOTE, "not_linked": NOT_LINKED_NOTE}
    note = notes.get(reason)
    _settle(
        row,
        "skipped",
        error=reason,
        note=note,
        note_key=f"notify_skip:{row['thread_session_id']}:{reason}" if note else None,
    )
    return "skipped"


def _deliver(row: dict[str, Any]) -> str:
    from services.slack_bot import sender

    slack_user_id, reason = _slack_state(str(row["user_id"]))
    if slack_user_id is None:
        return _skip(row, reason or "not_linked")
    try:
        result = asyncio.run(sender.send_dm_checked(slack_user_id, slack_text(row)))
    except Exception:
        logger.warning("agent notify: send for %s ended unconfirmed", row["key"], exc_info=True)
        result = sender.SlackSendResult(sender.AMBIGUOUS, error="send_crashed")
    if result.outcome == sender.SENT:
        _settle(row, "sent", remote_ref=result.ref)
        return "sent"
    if result.outcome == sender.REJECTED:
        if int(row["attempts"]) < MAX_ATTEMPTS:
            _settle(row, "pending", error=result.error, retry_at=datetime.now(UTC) + RETRY_DELAY)
            return "retry"
        _settle(row, "failed", error=result.error, note=FAILED_NOTE)
        return "failed"
    _settle(row, "unknown", error=result.error, note=UNKNOWN_NOTE)
    return "unknown"


def sweep(now: datetime | None = None) -> dict[str, int]:
    from src.repositories import agent_notify_outbox_repo

    counts: dict[str, int] = {}
    if not enabled():
        return counts
    now = now or datetime.now(UTC)
    repo = agent_notify_outbox_repo()
    for row in repo.expired_claims(limit=BATCH_LIMIT, now=now):
        if _settle(row, "unknown", error="lease_expired", note=UNKNOWN_NOTE):
            counts["unknown"] = counts.get("unknown", 0) + 1
    for _ in range(BATCH_LIMIT):
        row = repo.claim_next(lease=LEASE, now=now)
        if row is None:
            break
        outcome = _deliver(row)
        counts[outcome] = counts.get(outcome, 0) + 1
    return counts


def run_sweep_job(payload: dict) -> dict:
    return sweep()
