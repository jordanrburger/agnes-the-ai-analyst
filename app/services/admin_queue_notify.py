from __future__ import annotations

import functools
import inspect
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, TypeVar
from urllib.parse import quote

from starlette.concurrency import run_in_threadpool

from app.services.memory_queue_counts import invalidate_counts
from src.models.issue_reports import issue_ref
from src.store_naming import TITLE_ACRONYMS

logger = logging.getLogger(__name__)

ADMIN_QUEUE_KIND = "admin_queue"
ADMIN_QUEUE_TARGET = "admin_queue"
ITEMS_PER_QUEUE_CAP = 500
JOB_KIND = "admin-queue-notifications"
DECISION_REFRESH_LOCK = "admin-queue-notifications:decision"
_NO_QUEUED_REFRESH = "NOT EXISTS (SELECT 1 FROM jobs WHERE kind = :refresh_kind AND status = 'queued')"
DECISION_REFRESH_DELAY = timedelta(seconds=2)

_F = TypeVar("_F", bound=Callable[..., Any])
NO_BACKLOG_QUEUES = frozenset({"agent_share_requests", "data_requests", "directory_corrections", "orphaned_agents"})

_QUEUE_NOUNS: dict[str, tuple[str, str]] = {
    "store_submissions": ("store submission", "store submissions"),
    "store_verification": ("verification request", "verification requests"),
    "agent_share_requests": ("agent share request", "agent share requests"),
    "studio_suggestions": ("Studio suggestion", "Studio suggestions"),
    "issue_reports": ("issue report", "issue reports"),
    "semantic_findings": ("semantic finding", "semantic findings"),
    "semantic_reports": ("wrong-answer report", "wrong-answer reports"),
    "certification_requests": ("certification request", "certification requests"),
    "data_requests": ("data request", "data requests"),
    "directory_corrections": ("directory correction", "directory corrections"),
    "orphaned_agents": ("agent without an active owner", "agents without an active owner"),
    "memory_review": ("proposal to review", "proposals to review"),
    "open_questions": ("open question", "open questions"),
    "source_gaps": ("source gap", "source gaps"),
}


@dataclass(frozen=True)
class RolledUpQueue:
    count: Callable[[], int | None]
    title: Callable[[int], str]
    url: str
    name: str | None = None
    body: Callable[[int], str] | None = None

    def text(self, count: int) -> tuple[str, str | None]:
        if self.name and self.body:
            return self.name, self.body(count)
        return self.title(count), None


def memory_enabled() -> bool:
    from src.corporate_memory.delivery import delivery_enabled

    return delivery_enabled()


def _open_proposals(target_kind: str) -> Callable[[], int | None]:
    def count() -> int | None:
        if not memory_enabled():
            return None
        from src.corporate_memory.scope import MemoryReader
        from src.repositories import improvement_proposals_repo

        return improvement_proposals_repo().count_open(target_kind, reader=MemoryReader.organisation(), own_only=True)

    return count


def _memory_review_count() -> int | None:
    from app.services.improvement_waiting import review_waiting

    waiting = review_waiting()
    return None if waiting is None else waiting.total


def _unrouted_source_gaps() -> int | None:
    total = _open_proposals("source_gap")()
    if total is None:
        return None
    from src.repositories import admin_queue_items_repo
    from src.semantic.metric_owner_routes import owner_readable_domains

    return max(0, total - admin_queue_items_repo().routed_fix_gap_count(owner_readable_domains()))


def _open_questions() -> int | None:
    if not memory_enabled():
        return None
    from src.corporate_memory.open_questions import count_open_questions
    from src.corporate_memory.question_routing import asks_on

    if asks_on():
        from src.corporate_memory.question_inbox import unasked_open_question_count

        return unasked_open_question_count()
    return count_open_questions()


def _membership_tracking_attention() -> int | None:
    from src.sharepoint_access.membership_tracking import connections_needing_attention

    return connections_needing_attention(datetime.now(UTC))


def _counted(one: str, many: str) -> Callable[[int], str]:
    return lambda count: f"{count} {one if count == 1 else many}"


ROLLED_UP_QUEUES: dict[str, RolledUpQueue] = {
    "source_gaps": RolledUpQueue(
        count=_unrouted_source_gaps,
        title=_counted("source gap found in conversations", "source gaps found in conversations"),
        url="/admin/improvement/source-gaps",
        name="Source gaps",
        body=lambda count: f"{count} found in conversations",
    ),
    "open_questions": RolledUpQueue(
        count=_open_questions,
        title=_counted("open question nobody has answered", "open questions nobody has answered"),
        url="/admin/improvement/questions",
        name="Open questions",
        body=lambda count: f"{count} nobody has answered",
    ),
    "memory_review": RolledUpQueue(
        count=_memory_review_count,
        title=lambda count: f"Memory review: {count} waiting",
        url="/admin/improvement",
        name="Proposals to review",
        body=lambda count: f"{count} waiting",
    ),
    "membership_change_tracking": RolledUpQueue(
        count=_membership_tracking_attention,
        title=lambda count: (
            f"Membership Change Tracking needs attention on {count} {'connection' if count == 1 else 'connections'}"
        ),
        url="/admin/data-sources",
    ),
}
ROLLED_UP_QUEUE_KEYS = frozenset(ROLLED_UP_QUEUES)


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


def waiting_phrase(queue_key: str, count: int, title: str) -> str:
    one, many = _QUEUE_NOUNS.get(queue_key, (title.lower(), title.lower()))
    return f"{count} {one if count == 1 else many}"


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


def keep_acronyms(text: str) -> str:
    def canonical(match: re.Match[str]) -> str:
        word = match.group(0)
        if word != word.lower() and word != word.capitalize():
            return word
        return TITLE_ACRONYMS.get(word.lower(), word)

    return re.sub(r"[A-Za-z][A-Za-z0-9]*", canonical, text)


def display_name(name: Any) -> str:
    text = re.sub(r"__archived__\d+$", "", str(name or "")).strip()
    if re.fullmatch(r"[a-z0-9]+(?:[-_][a-z0-9]+)*", text):
        words = keep_acronyms(_humanize(text))
        return words[:1].upper() + words[1:]
    return text


def _readable_version(version: Any) -> str | None:
    text = str(version or "").strip()
    return None if not text or re.fullmatch(r"[0-9a-f]{12,}", text, re.IGNORECASE) else text


def _submission_card(row: dict) -> dict:
    name = _join(row.get("title") or display_name(row.get("name")), _readable_version(row.get("version")), sep=" ")
    name = name or "Untitled"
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
    from app.auth.group_sources import group_labels

    name = group_labels.group_label(row.get("group_name"))
    group = "a group" if not name else name if name == "Everyone" else f"“{name}”"
    template = row.get("resource_type") == "store_entity"
    return {
        "title": row.get("resource_name") or ("Template" if template else "Agent"),
        "body": _join(f"Share {'template ' if template else ''}with {group}?", _person(row.get("requester"))),
        "url": f"/admin/agents/requests#request-{quote(str(row['id']), safe='')}",
    }


def _studio_card(row: dict) -> dict:
    return {
        "title": row.get("payload_name") or "Untitled",
        "body": _join(f"Suggested {_humanize(row.get('domain')) or 'item'}", _person(row.get("created_by"))),
        "url": f"/admin/studio/suggestions?suggestion={quote(str(row['id']), safe='')}",
    }


def _issue_card(row: dict) -> dict:
    return {
        "title": row.get("title") or "Untitled report",
        "body": _join(issue_ref(row, prefix="Report #"), _person(row.get("reporter"))),
        "url": f"/admin/issues?report={quote(str(row['id']), safe='')}",
    }


def _shorten(text: Any, limit: int = 80) -> str:
    clean = " ".join(str(text or "").split())
    return clean if len(clean) <= limit else clean[: limit - 1].rstrip() + "\u2026"


def _semantic_object(address: Any) -> str | None:
    path = str(address or "").partition("#")[2]
    names = [segment.partition(":")[2] or segment for segment in path.split("/")[:-1]]
    return ".".join(name for name in names if name) or None


def _finding_card(row: dict) -> dict:
    return {
        "title": _semantic_object(row.get("address")) or _shorten(row.get("subject")) or "Semantic finding",
        "body": _join("Proposed change", _person(row.get("finder"))),
        "url": f"/admin/improvement/proposals/{quote(str(row['id']), safe='')}",
    }


def _semantic_report_card(row: dict) -> dict:
    return {
        "title": _shorten(row.get("question")) or "Untitled report",
        "body": _join("Answer looked wrong", _person(row.get("reporter"))),
        "url": "/admin/semantic-layer?tab=feedback",
    }


def _certification_card(row: dict) -> dict:
    votes = int(row.get("votes") or 0)
    return {
        "title": _shorten(row.get("question")) or "Untitled request",
        "body": _join("Wants a certified number", f"{votes} {'vote' if votes == 1 else 'votes'}" if votes else None),
        "url": "/metric-catalog/requests",
    }


def _hint_place(row: dict) -> str | None:
    hint = row.get("source_hint")
    if not isinstance(hint, dict):
        return None
    from app.api.cant_answer import hints_enabled

    if not hints_enabled():
        return None
    place = " / ".join(str(hint.get(key)) for key in ("system", "location") if hint.get(key))
    report = str(hint.get("report") or "")
    if place and report:
        return f"In {place}, used by {report}"
    if place:
        return f"In {place}"
    return f"Used by {report}" if report else None


def _data_request_card(row: dict) -> dict:
    found = int(row.get("found") or 0)
    people = int(row.get("asked") or 0) if found else int(row.get("people") or 0)
    return {
        "title": _shorten(row.get("what")) or "Data request",
        "body": _join(
            "Data isn't in Agnes",
            f"{people} {'person' if people == 1 else 'people'}" if people else None,
            f"{found} found by session analysis" if found else None,
            _shorten(_hint_place(row), 100) or None,
        ),
        "url": "/admin/improvement/data-requests",
    }


_CORRECTION_FIELDS = {"manager": "Manager", "unit": "Unit", "title": "Title", "other": "Something else"}


def _directory_correction_card(row: dict) -> dict:
    from src.directory.names import name_for_email

    field = _CORRECTION_FIELDS.get(str(row.get("field") or ""), "Directory")
    return {
        "title": name_for_email(row.get("what")) or "Directory correction",
        "body": _join(
            f"{field} reported wrong",
            f"Confirmed by {_person(row.get('confirmed_by'))}" if row.get("confirmed_by") else None,
        ),
        "url": "/admin/directory?tab=review",
    }


def _orphaned_agent_card(row: dict) -> dict:
    return {
        "title": display_name(row.get("what")) or "Agent",
        "body": _join("Owner deactivated", _person(row.get("owner"))),
        "url": "/admin/directory?tab=review",
    }


_CARDS: dict[str, Callable[[dict], dict]] = {
    "store_submissions": _submission_card,
    "store_verification": _verification_card,
    "agent_share_requests": _share_card,
    "studio_suggestions": _studio_card,
    "issue_reports": _issue_card,
    "semantic_findings": _finding_card,
    "semantic_reports": _semantic_report_card,
    "certification_requests": _certification_card,
    "data_requests": _data_request_card,
    "directory_corrections": _directory_correction_card,
    "orphaned_agents": _orphaned_agent_card,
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
        "rejected": lambda actor: _by("Declined", actor),
        "withdrawn": lambda actor: _by("Withdrawn", actor),
        "covered": lambda actor: "Closed, everyone already has it",
        "pending": lambda actor: "Agent deleted",
    },
    "studio_suggestions": {
        "approved": lambda actor: _by("Approved", actor),
        "rejected": lambda actor: _by("Rejected", actor),
    },
    "issue_reports": {
        "resolved": lambda actor: _by("Resolved", actor),
        "linked": lambda actor: "Sent to the support tracker",
        "held": lambda actor: "Waiting for an automated answer",
    },
    "semantic_findings": {
        "applied": lambda actor: _by("Approved", actor),
        "rejected": lambda actor: _by("Rejected", actor),
    },
    "semantic_reports": {
        "resolved": lambda actor: _by("Resolved", actor),
    },
    "data_requests": {
        "applied": lambda actor: _by("Added", actor),
        "merged": lambda actor: _by("Marked duplicate", actor),
        "rejected": lambda actor: _by("Declined", actor),
    },
    "directory_corrections": {
        "applied": lambda actor: _by("Applied", actor),
        "declined": lambda actor: _by("Declined", actor),
    },
    "orphaned_agents": {
        "open": lambda actor: "Has an active owner again",
        "deleted": lambda actor: "Deleted",
        "not_built": lambda actor: "Not an agent anyone built",
    },
}

_FINDING_CLOSES = {
    "retargeted": "Moved to memory",
    "promoted": "Promoted",
    "auto": "Applied automatically",
}

_CERTIFICATION_RESOLUTIONS = {
    "approved_metric": "Approved",
    "certified_query": "Certified",
    "duplicate": "Marked duplicate",
    "declined": "Declined",
}


def _still_open(queue_key: str, state: dict) -> bool:
    from src.repositories.improvement_proposals_pg import OPEN_STATUSES

    if queue_key == "semantic_findings":
        return state.get("state") in OPEN_STATUSES
    return queue_key == "semantic_reports" and state.get("state") != "resolved"


def outcome_text(queue_key: str, state: dict | None) -> str:
    if state is None:
        return "Deleted"
    if queue_key == "store_submissions" and state.get("state") == "approved" and state.get("model"):
        return "Approved by the automatic review"
    if state.get("routed") and _still_open(queue_key, state):
        return "Sent to the metric owner"
    if queue_key == "semantic_findings" and state.get("policy") in _FINDING_CLOSES:
        return _by(_FINDING_CLOSES[str(state["policy"])], state.get("actor"))
    if queue_key == "certification_requests" and state.get("state") == "resolved":
        return _by(_CERTIFICATION_RESOLUTIONS.get(str(state.get("resolution")), "Resolved"), state.get("actor"))
    builder = _OUTCOMES.get(queue_key, {}).get(str(state.get("state")))
    return builder(state.get("actor")) if builder else "Handled"


COUNTED_IN_REVIEW_QUEUE_KEYS = ("semantic_findings",)


def _decision_queue_keys() -> list[str]:
    from app.web.admin_signals import ZONE_NEEDS_YOU, signals_for_zone

    return [
        *(
            spec.key
            for spec in signals_for_zone(ZONE_NEEDS_YOU)
            if spec.severity == "action" and spec.key not in ROLLED_UP_QUEUE_KEYS
        ),
        *COUNTED_IN_REVIEW_QUEUE_KEYS,
    ]


def _announce_queue_row(
    inbox: Any,
    recipient_ids: list[str],
    queue_key: str,
    title: str,
    url: str,
    *,
    rearm: bool,
    target_type: str = ADMIN_QUEUE_TARGET,
    body: str | None = None,
) -> None:
    from app.notifications import inbox_envelope, publish_notification

    payload = {
        "kind": ADMIN_QUEUE_KIND,
        "title": title,
        "body": body,
        "url": url,
        "event_key": queue_event_key(queue_key),
        "target_type": target_type,
        "target_id": queue_key,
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
    recheck: Callable[[], dict[str, Any]],
) -> int | str:
    waiting_ids = items.waiting_ids(queue_key)
    if resolved is None and waiting_ids:
        resolved = recheck().get(queue_key)
        if resolved is None:
            _reset_queue(inbox, state, queue_key)
            return 0
        if resolved.failed:
            return "unchecked"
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
        _announce_queue_row(
            inbox,
            recipient_ids,
            queue_key,
            backlog_title(queue_key, len(backlog)),
            resolved.signal.href,
            rearm=len(backlog) > last,
        )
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


def _run_rolled_up_queue(
    inbox: Any, state: Any, queue_key: str, queue: RolledUpQueue, recipient_ids: list[str], last: int
) -> int | str:
    event_key = queue_event_key(queue_key)
    count = queue.count()
    if not count:
        inbox.resolve(event_key, "Turned off" if count is None else "Queue cleared")
        if last:
            state.set_count(queue_key, 0)
        return "off" if count is None else 0
    title, body = queue.text(count)
    _announce_queue_row(
        inbox,
        recipient_ids,
        queue_key,
        title,
        queue.url,
        rearm=count > last,
        target_type=queue_key,
        body=body,
    )
    inbox.resolve_except(event_key, recipient_ids, "You are no longer an admin")
    if count != last:
        state.set_count(queue_key, count)
    return count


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
    from app.services.library_sharing import close_requests_covered_by_everyone

    close_requests_covered_by_everyone()
    inbox = notifications_inbox_repo()
    state = admin_queue_notification_state_repo()
    with state.exclusive_run() as acquired:
        if not acquired:
            return {"status": "skipped", "reason": "already_running"}
        owners = _run_owner_notifications()
        recipient_ids = [r["id"] for r in admin_recipients()]
        curators = _run_curator_notifications(set(recipient_ids))
        if not recipient_ids:
            logger.warning("admin-queue-notifications: no admin recipients found, leaving every row as it is")
            return {
                "status": "skipped",
                "reason": "no_admin_recipients",
                "metric_owners": owners,
                "curators": curators,
            }
        items = admin_queue_items_repo()
        previous = state.counts()
        rolled_out = set(state.cutoffs())

        def decisions() -> dict[str, Any]:
            return {r.key: r for r in resolve_waiting_decisions()}

        waiting = decisions()
        rechecked = functools.cache(decisions)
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
                    rechecked,
                )
            except Exception:
                logger.exception("admin-queue-notifications: queue %s could not be updated", queue_key)
                report[queue_key] = "failed"
        for queue_key, queue in ROLLED_UP_QUEUES.items():
            try:
                report[queue_key] = _run_rolled_up_queue(
                    inbox, state, queue_key, queue, recipient_ids, previous.get(queue_key, 0)
                )
            except Exception:
                logger.exception("admin-queue-notifications: queue %s could not be updated", queue_key)
                report[queue_key] = "failed"
        return {
            "status": "ok",
            "recipients": len(recipient_ids),
            "queues": report,
            "metric_owners": owners,
            "curators": curators,
        }


def _run_owner_notifications() -> dict[str, Any]:
    from app.services.metric_owner_notify import run_metric_owner_notifications

    try:
        return run_metric_owner_notifications()
    except Exception:
        logger.exception("admin-queue-notifications: metric owner items could not be updated")
        return {"status": "failed"}


def _run_curator_notifications(admin_ids: set[str]) -> dict[str, Any]:
    from app.services.curator_notify import run_curator_notifications

    try:
        return run_curator_notifications(admin_ids)
    except Exception:
        logger.exception("admin-queue-notifications: curator items could not be updated")
        return {"status": "failed"}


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


def refresh_waiting_counts() -> None:
    invalidate_counts()
    request_refresh()


def refreshes_admin_queue(func: _F) -> _F:
    if inspect.iscoroutinefunction(func):

        @functools.wraps(func)
        async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
            result = await func(*args, **kwargs)
            invalidate_counts()
            await run_in_threadpool(request_refresh)
            return result

        return async_wrapper  # type: ignore[return-value]

    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        result = func(*args, **kwargs)
        invalidate_counts()
        request_refresh()
        return result

    return wrapper  # type: ignore[return-value]
