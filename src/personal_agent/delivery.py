from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from src.personal_agent.batches import day_start, live_reason
from src.personal_agent.owner_reads import deps_still_valid
from src.personal_agent.settings import setting

log = logging.getLogger(__name__)

DELIVER_JOB_KIND = "personal-agent-deliver"
DELIVER_BATCH_LIMIT = 100
INBOX_TITLE = "Your artifact agent"
LINK_REMOVED = "[link removed]"
_LINK = re.compile(r"(?:https?://|www\.)[^\s<>()\[\]{}\"']+", re.IGNORECASE)


def own_hosts() -> frozenset[str]:
    from app.auth.public_url import pinned_public_base_url, shareable_origin
    from app.instance_config import artifacts_config

    hosts = {_authority(f"https://{str(artifacts_config().get('host') or '').strip()}")}
    for origin in (shareable_origin(), pinned_public_base_url()):
        if origin:
            hosts.add(_authority(origin))
    hosts.discard("")
    return frozenset(hosts)


def _authority(url: str) -> str:
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    if not host:
        return ""
    try:
        port = parsed.port
    except ValueError:
        return f"{host}:invalid"
    default = 443 if parsed.scheme == "https" else 80
    return host if port in (None, default) else f"{host}:{port}"


def neutralize_foreign_links(text: str, hosts: frozenset[str]) -> str:
    def replace(match: re.Match[str]) -> str:
        found = match.group(0)
        link = found.rstrip(".,;:!?)]}'\"")
        tail = found[len(link) :]
        return found if _authority(link if "://" in link else f"https://{link}") in hosts else LINK_REMOVED + tail

    return _LINK.sub(replace, text)


def enqueue_pending(limit: int = DELIVER_BATCH_LIMIT) -> int:
    from src.repositories import jobs_repo, personal_agent_batches_repo

    ids = personal_agent_batches_repo().pending_outbox_ids(limit)
    for outbox_id in ids:
        jobs_repo().enqueue(
            DELIVER_JOB_KIND, {"outbox_id": outbox_id}, idempotency_key=f"{DELIVER_JOB_KIND}:{outbox_id}"
        )
    return len(ids)


def _skip_all(repo: Any, outbox_id: str) -> None:
    for destination in ("inbox", "slack", "telegram"):
        repo.set_destination(outbox_id, destination, "skipped")


def _blocked(repo: Any, outbox_id: str, user_id: str) -> tuple[str, str] | None:
    reason = live_reason(user_id)
    if reason in ("paused", "account_inactive"):
        return "dropped", reason
    if reason is not None:
        return "deferred", reason
    intent = repo.outbox_intent(outbox_id)
    if intent is None or not deps_still_valid(user_id, intent["deps"]):
        return "dropped", "access_changed"
    return None


def _inbox_payload(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": "personal_agent_message",
        "title": INBOX_TITLE,
        "body": row["text"],
        "event_key": f"personal_agent:{row['id']}",
        "url": row.get("url"),
    }


def _store_inbox(row: dict[str, Any]) -> bool:
    from app.notifications import inbox_envelope
    from src.repositories import notifications_inbox_repo

    envelope = inbox_envelope(_inbox_payload(row))
    if envelope is None:
        raise ValueError("inbox envelope rejected")
    return bool(notifications_inbox_repo().add(user_id=str(row["user_id"]), **envelope))


def _announce(row: dict[str, Any]) -> None:
    from app.notifications import publish_notification

    try:
        publish_notification(str(row["user_id"]), _inbox_payload(row), inbox=False)
    except Exception:
        log.warning("personal agent: live notification failed", exc_info=True)


def _external(repo: Any, row: dict[str, Any], destination: str) -> None:
    from app.artifacts import watch_delivery
    from src.artifacts import watches

    outbox_id = str(row["id"])
    user_id = str(row["user_id"])
    if row["importance"] != "high":
        repo.set_destination(outbox_id, destination, "skipped")
        return
    linked = watches.slack_user_id(user_id) if destination == "slack" else watches.telegram_chat_id(user_id)
    if not linked:
        repo.set_destination(outbox_id, destination, "skipped")
        return
    blocked = _blocked(repo, outbox_id, user_id)
    if blocked is not None:
        if blocked[0] == "dropped":
            repo.set_destination(outbox_id, destination, "skipped")
        return
    if not repo.claim_destination(outbox_id, destination, "pending", "uncertain"):
        return
    body = str(row["text"]) + (f"\n{row['url']}" if row.get("url") else "")
    text = neutralize_foreign_links(body, own_hosts())
    try:
        sender = watch_delivery.send_slack if destination == "slack" else watch_delivery.send_telegram
        confirmed = sender(user_id, text)
    except Exception:
        log.warning("personal agent: %s send unconfirmed", destination, exc_info=True)
        return
    if confirmed:
        repo.set_destination(outbox_id, destination, "sent")


def deliver(outbox_id: str) -> dict[str, Any]:
    from src.repositories import personal_agent_batches_repo

    repo = personal_agent_batches_repo()
    row = repo.get_outbox(outbox_id)
    if row is None:
        return {"skipped": "not_pending"}
    if row["inbox_state"] == "sent":
        for destination in ("slack", "telegram"):
            if row.get(f"{destination}_state") == "pending":
                _external(repo, row, destination)
        return {"resumed": outbox_id}
    if row["inbox_state"] != "pending":
        return {"skipped": "not_pending"}
    user_id = str(row["user_id"])
    blocked = _blocked(repo, outbox_id, user_id)
    if blocked is not None:
        verdict, reason = blocked
        if verdict == "dropped":
            _skip_all(repo, outbox_id)
        return {verdict: reason}
    claimed = repo.claim_inbox_within_limit(
        outbox_id, user_id, day_start(datetime.now(UTC)), int(setting("max_messages_per_day"))
    )
    if claimed == "limit":
        _skip_all(repo, outbox_id)
        return {"dropped": "daily_limit"}
    if claimed == "taken":
        return {"skipped": "claimed"}
    try:
        fresh = _store_inbox(row)
    except Exception:
        log.warning("personal agent: inbox write failed, will retry", exc_info=True)
        repo.set_destination(outbox_id, "inbox", "pending")
        return {"deferred": "inbox_unavailable"}
    repo.set_destination(outbox_id, "inbox", "sent")
    if fresh:
        _announce(row)
    for destination in ("slack", "telegram"):
        _external(repo, row, destination)
    return {"delivered": outbox_id}


def run_deliver_job(payload: dict) -> dict:
    return deliver(str(payload.get("outbox_id") or ""))
