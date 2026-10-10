from __future__ import annotations

import functools
import inspect
import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, TypeVar
from urllib.parse import quote

from starlette.concurrency import run_in_threadpool

logger = logging.getLogger(__name__)

ADMIN_QUEUE_KIND = "admin_queue"
ADMIN_QUEUE_TARGET = "admin_queue"
ITEMS_PER_QUEUE_CAP = 500
JOB_KIND = "admin-queue-notifications"
DECISION_REFRESH_LOCK = "admin-queue-notifications:decision"
_NO_QUEUED_REFRESH = "NOT EXISTS (SELECT 1 FROM jobs WHERE kind = :refresh_kind AND status = 'queued')"
DECISION_REFRESH_DELAY = timedelta(seconds=2)

_F = TypeVar("_F", bound=Callable[..., Any])
NO_BACKLOG_QUEUES = frozenset({"agent_share_requests"})

_QUEUE_NOUNS: dict[str, tuple[str, str]] = {
    "store_submissions": ("store submission", "store submissions"),
    "store_verification": ("verification request", "verification requests"),
    "agent_share_requests": ("agent share request", "agent share requests"),
    "memory_items": ("Corporate Memory item", "Corporate Memory items"),
    "studio_suggestions": ("Studio suggestion", "Studio suggestions"),
    "issue_reports": ("issue report", "issue reports"),
}

_SUBMISSION_EVENTS = {
    "blocked_llm": "Blocked by AI review",
    "blocked_inline": "Failed upload checks",
    "review_error": "Review couldn't run",
}


def queue_event_key(queue_key: str) -> str:
    return f"admin_queue:{queue_key}"


def item_event_key(queue_key: str, item_id: str) -> str:
    return f"admin_queue:{queue_key}:{item_id}"


def queue_title(count: int, blurb: str) -> str:
    return f"{count} {blurb}".rstrip(".")


def backlog_title(queue_key: str, count: int) -> str:
    one, many = _QUEUE_NOUNS[queue_key]
    return f"{count} {one if count == 1 else many} from before the Inbox"


def _join(*parts: Any, sep: str = " \u00b7 ") -> str | None:
    text = sep.join(str(p).strip() for p in parts if p is not None and str(p).strip())
    return text or None


def _humanize(slug: Any) -> str:
    return " ".join(str(slug or "").replace("-", " ").replace("_", " ").split())


def _person(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    if "@" in text:
        local = text.split("@", 1)[0]
        return " ".join(part.capitalize() for part in re.split(r"[._\-+\s]+", local) if part) or None
    return text


def _submission_card(row: dict) -> dict:
    name = _join(row.get("name"), row.get("version"), sep=" ") or "Untitled"
    event = _SUBMISSION_EVENTS.get(row.get("status"), "Blocked before publishing")
    return {
        "title": name,
        "body": _join(event, _person(row.get("submitter"))),
        "url": f"/admin/store/submissions/{quote(str(row['id']), safe='')}",
    }


def _verification_card(row: dict) -> dict:
    return {
        "title": row.get("title") or row.get("name") or "Untitled",
        "body": _join("Wants verification", _person(row.get("owner"))),
        "url": f"/marketplace/flea/{quote(str(row['id']), safe='')}?from=admin-moderation",
    }


def _share_card(row: dict) -> dict:
    group = row.get("group_name") or "a group"
    return {
        "title": row.get("resource_name") or "Agent",
        "body": _join(f"Share with {group}?", _person(row.get("requester"))),
        "url": f"/admin/agents/requests#request-{quote(str(row['id']), safe='')}",
    }


def _memory_card(row: dict) -> dict:
    who = _person(row.get("source_person")) or _humanize(row.get("category") or row.get("domain")) or None
    return {
        "title": row.get("title") or "Untitled",
        "body": _join("New memory item", who),
        "url": f"/admin/corporate-memory#item-{quote(str(row['id']), safe='')}",
    }


def _studio_card(row: dict) -> dict:
    return {
        "title": row.get("payload_name") or "Untitled",
        "body": _join(f"Suggested {_humanize(row.get('domain')) or 'item'}", _person(row.get("created_by"))),
        "url": f"/admin/studio/suggestions?suggestion={quote(str(row['id']), safe='')}",
    }


def _issue_card(row: dict) -> dict:
    kind = (_humanize(row.get("kind")) or "Issue").capitalize()
    return {
        "title": row.get("title") or "Untitled report",
        "body": _join(f"{kind} #{row['number']}", _person(row.get("reporter"))),
        "url": f"/admin/issues?report={quote(str(row['id']), safe='')}",
    }


_CARDS: dict[str, Callable[[dict], dict]] = {
    "store_submissions": _submission_card,
    "store_verification": _verification_card,
    "agent_share_requests": _share_card,
    "memory_items": _memory_card,
    "studio_suggestions": _studio_card,
    "issue_reports": _issue_card,
}


def _by(verb: str, actor: str | None) -> str:
    name = _person(actor)
    return f"{verb} by {name}" if name else verb


_OUTCOMES: dict[str, dict[str, Callable[[str | None], str]]] = {
    "store_submissions": {
        "approved": lambda actor: _by("Approved", actor),
        "overridden": lambda actor: _by("Overridden", actor),
        "deleted": lambda actor: "Deleted",
        "pending_inline": lambda actor: "Being checked again",
        "pending_llm": lambda actor: "Being reviewed again",
        "unpublished": lambda actor: "Unpublished",
    },
    "store_verification": {
        "verified": lambda actor: _by("Verified", actor),
        "changes_requested": lambda actor: _by("Changes requested", actor),
        "none": lambda actor: "Request withdrawn",
    },
    "agent_share_requests": {
        "approved": lambda actor: _by("Approved", actor),
        "rejected": lambda actor: _by("Rejected", actor),
        "withdrawn": lambda actor: _by("Withdrawn", actor),
        "pending": lambda actor: "Agent deleted",
    },
    "memory_items": {
        "approved": lambda actor: _by("Approved", actor),
        "rejected": lambda actor: _by("Rejected", actor),
        "revoked": lambda actor: "Revoked",
        "expired": lambda actor: "Expired",
    },
    "studio_suggestions": {
        "approved": lambda actor: _by("Approved", actor),
        "rejected": lambda actor: _by("Rejected", actor),
    },
    "issue_reports": {
        "resolved": lambda actor: _by("Resolved", actor),
    },
}


def outcome_text(queue_key: str, state: dict | None) -> str:
    if state is None:
        return "Deleted"
    if queue_key == "store_submissions" and state.get("state") == "approved" and state.get("model"):
        return "Approved by the automatic review"
    builder = _OUTCOMES.get(queue_key, {}).get(str(state.get("state")))
    return builder(state.get("actor")) if builder else "Handled"


def _decision_queue_keys() -> list[str]:
    from app.web.admin_signals import ZONE_NEEDS_YOU, signals_for_zone

    return [spec.key for spec in signals_for_zone(ZONE_NEEDS_YOU) if spec.severity == "action"]


def _silenced(queue_key: str) -> bool:
    if queue_key != "memory_items":
        return False
    from app.instance_config import get_value

    return not get_value("corporate_memory", "notify_on_new_items", default=True)


def _announce_backlog(inbox: Any, recipient_ids: list[str], resolved: Any, backlog: int, *, rearm: bool) -> None:
    from app.notifications import inbox_envelope, publish_notification

    payload = {
        "kind": ADMIN_QUEUE_KIND,
        "title": backlog_title(resolved.key, backlog),
        "url": resolved.signal.href,
        "event_key": queue_event_key(resolved.key),
        "target_type": ADMIN_QUEUE_TARGET,
        "target_id": resolved.key,
    }
    envelope = inbox_envelope(payload)
    if envelope is None:
        return
    for user_id in recipient_ids:
        inserted = inbox.upsert_rolling(user_id=user_id, rearm=rearm, **envelope)
        if inserted or rearm:
            publish_notification(user_id, {**payload, **envelope}, inbox=False)


def _item_payload(queue_key: str, row: dict) -> dict:
    card = _CARDS[queue_key](row)
    return {
        "kind": ADMIN_QUEUE_KIND,
        "title": card["title"],
        "body": card["body"],
        "url": card["url"],
        "event_key": item_event_key(queue_key, str(row["id"])),
        "target_type": queue_key,
        "target_id": str(row["id"]),
    }


def _announce_item(inbox: Any, queue_key: str, row: dict, user_ids: list[str]) -> None:
    from app.notifications import inbox_envelope, publish_notification

    payload = _item_payload(queue_key, row)
    envelope = inbox_envelope(payload)
    if envelope is None:
        return
    for user_id in inbox.upsert_rolling_many(user_ids=user_ids, **envelope):
        publish_notification(user_id, {**payload, **envelope}, inbox=False)


def _refresh_item_text(inbox: Any, queue_key: str, row: dict, stored: tuple, mixed: bool) -> None:
    from app.notifications import inbox_envelope

    envelope = inbox_envelope(_item_payload(queue_key, row))
    if envelope is None:
        return
    fresh = (envelope["title"], envelope["body"], envelope["url"])
    if fresh != stored or mixed:
        inbox.update_open_text(
            ADMIN_QUEUE_KIND,
            queue_key,
            str(row["id"]),
            title=envelope["title"],
            body=envelope["body"],
            url=envelope["url"],
        )


def _current_items(
    items: Any, queue_key: str, backlog_ids: set[str], recipients: set[str], open_by_item: dict[str, set[str]]
) -> list[dict]:
    covered = sorted(item_id for item_id, users in open_by_item.items() if recipients <= users)
    fresh = items.waiting_items(queue_key, exclude_ids=sorted(backlog_ids | set(covered)), limit=ITEMS_PER_QUEUE_CAP)
    open_ids = sorted(set(open_by_item) - backlog_ids)
    refreshed = (
        items.waiting_items(queue_key, exclude_ids=sorted(backlog_ids), limit=ITEMS_PER_QUEUE_CAP, only_ids=open_ids)
        if open_ids
        else []
    )
    seen = {str(row["id"]) for row in fresh}
    return fresh + [row for row in refreshed if str(row["id"]) not in seen]


def _sync_items(
    inbox: Any,
    items: Any,
    queue_key: str,
    backlog_ids: set[str],
    recipient_ids: list[str],
    open_rows: list[dict],
    *,
    announce: bool = True,
) -> None:
    recipients = set(recipient_ids)
    open_by_item: dict[str, set[str]] = {}
    stored_text: dict[str, tuple[Any, Any, Any]] = {}
    stale: dict[str, bool] = {}
    for stored in open_rows:
        item_id = str(stored["target_id"])
        open_by_item.setdefault(item_id, set()).add(str(stored["user_id"]))
        stored_text.setdefault(item_id, (stored["title"], stored["body"], stored["url"]))
        if stored_text[item_id] != (stored["title"], stored["body"], stored["url"]):
            stale[item_id] = True

    current = _current_items(items, queue_key, backlog_ids, recipients, open_by_item) if announce else []
    for row in current:
        known = open_by_item.get(str(row["id"]), set())
        missing = [user_id for user_id in recipient_ids if user_id not in known]
        if missing:
            _announce_item(inbox, queue_key, row, missing)
        if known:
            _refresh_item_text(inbox, queue_key, row, stored_text[str(row["id"])], stale.get(str(row["id"]), False))

    current_ids = {str(row["id"]) for row in current}
    candidates = sorted(set(open_by_item) - current_ids)
    states = items.states(queue_key, candidates)
    for item_id in candidates:
        state = states.get(item_id)
        if state is not None and state.get("waiting"):
            continue
        inbox.resolve_target(
            ADMIN_QUEUE_KIND,
            queue_key,
            item_id,
            outcome_text(queue_key, state),
            by_user_id=state.get("actor_id") if state else None,
        )

    if any(str(stored["user_id"]) not in recipients for stored in open_rows):
        inbox.resolve_target_except_users(ADMIN_QUEUE_KIND, queue_key, recipient_ids, "You are no longer an admin")


def _reset_queue(inbox: Any, state: Any, queue_key: str) -> None:
    inbox.resolve(queue_event_key(queue_key), "Turned off")
    inbox.resolve_target(ADMIN_QUEUE_KIND, queue_key, None, "Turned off")
    state.reset_queue(queue_key)


def _run_queue(
    inbox: Any,
    state: Any,
    items: Any,
    resolved: Any,
    queue_key: str,
    recipient_ids: list[str],
    last: int,
    rolled_out: bool,
) -> int:
    waiting_ids = items.waiting_ids(queue_key)
    if _silenced(queue_key) or (resolved is None and waiting_ids):
        _reset_queue(inbox, state, queue_key)
        return 0
    event_key = queue_event_key(queue_key)
    if not waiting_ids:
        inbox.resolve(event_key, "Queue cleared")
        if not rolled_out:
            state.start_rollout(queue_key, [])
        _sync_items(
            inbox,
            items,
            queue_key,
            set(),
            recipient_ids,
            inbox.open_target_rows(ADMIN_QUEUE_KIND, queue_key),
            announce=False,
        )
        state.remove_backlog(queue_key, sorted(state.backlog_ids(queue_key)))
        if last:
            state.set_count(queue_key, 0)
        return 0
    if not rolled_out:
        state.start_rollout(queue_key, [] if queue_key in NO_BACKLOG_QUEUES else sorted(waiting_ids))
    backlog = state.backlog_ids(queue_key)
    keep = set() if queue_key in NO_BACKLOG_QUEUES else waiting_ids
    state.remove_backlog(queue_key, sorted(backlog - keep))
    backlog &= keep
    if backlog:
        _announce_backlog(inbox, recipient_ids, resolved, len(backlog), rearm=len(backlog) > last)
        inbox.resolve_except(event_key, recipient_ids, "You are no longer an admin")
        baseline = max(len(backlog), last)
    else:
        inbox.resolve(event_key, "Split into separate items" if queue_key in NO_BACKLOG_QUEUES else "Queue cleared")
        baseline = 0
    _sync_items(
        inbox,
        items,
        queue_key,
        backlog,
        recipient_ids,
        inbox.open_target_rows(ADMIN_QUEUE_KIND, queue_key),
    )
    if baseline != last:
        state.set_count(queue_key, baseline)
    return len(waiting_ids)


def run_admin_queue_notifications(payload: dict | None = None) -> dict[str, Any]:
    from app.notifications import admin_recipients
    from app.services.admin_dashboard import resolve_waiting_decisions
    from src.repositories import (
        admin_queue_items_repo,
        admin_queue_notification_state_repo,
        notifications_inbox_repo,
        use_pg,
    )

    if not use_pg():
        return {"status": "skipped", "reason": "requires_postgres_backend"}
    inbox = notifications_inbox_repo()
    state = admin_queue_notification_state_repo()
    with state.exclusive_run() as acquired:
        if not acquired:
            return {"status": "skipped", "reason": "already_running"}
        recipient_ids = [r["id"] for r in admin_recipients()]
        if not recipient_ids:
            logger.warning("admin-queue-notifications: no admin recipients found, leaving every row as it is")
            return {"status": "skipped", "reason": "no_admin_recipients"}
        items = admin_queue_items_repo()
        previous = state.counts()
        rolled_out = set(state.cutoffs())
        waiting = {r.key: r for r in resolve_waiting_decisions()}
        report: dict[str, Any] = {}
        for queue_key in _decision_queue_keys():
            resolved = waiting.get(queue_key)
            if resolved is not None and resolved.failed:
                report[queue_key] = "unchecked"
                continue
            try:
                report[queue_key] = _run_queue(
                    inbox,
                    state,
                    items,
                    resolved,
                    queue_key,
                    recipient_ids,
                    previous.get(queue_key, 0),
                    queue_key in rolled_out,
                )
            except Exception:
                logger.exception("admin-queue-notifications: queue %s could not be updated", queue_key)
                report[queue_key] = "failed"
        return {"status": "ok", "recipients": len(recipient_ids), "queues": report}


def request_refresh() -> None:
    try:
        from app.worker.registry import job_max_attempts
        from src.repositories import jobs_repo, use_pg

        if not use_pg():
            return
        jobs_repo().enqueue(
            JOB_KIND,
            {},
            run_after=datetime.now(UTC) + DECISION_REFRESH_DELAY,
            max_attempts=job_max_attempts(JOB_KIND),
            require_sql=_NO_QUEUED_REFRESH,
            require_params={"refresh_kind": JOB_KIND},
            lock_key=DECISION_REFRESH_LOCK,
        )
    except Exception:
        logger.warning("admin-queue-notifications: could not queue a refresh after a decision", exc_info=True)


def refreshes_admin_queue(func: _F) -> _F:
    if inspect.iscoroutinefunction(func):

        @functools.wraps(func)
        async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
            result = await func(*args, **kwargs)
            await run_in_threadpool(request_refresh)
            return result

        return async_wrapper  # type: ignore[return-value]

    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        result = func(*args, **kwargs)
        request_refresh()
        return result

    return wrapper  # type: ignore[return-value]
