"""``next-action-mining`` — propose follow-ups from what readers actually
sent (spec 2026-09-16 §3).

Reads the window of ``chat.next_action.accept`` events, groups the UNEDITED
ones by the cited ref of the turn they were accepted under, and upserts one
PENDING knowledge item per ref that has a text three distinct readers took.
Deterministic, no LLM, idempotent: the item id is derived from the ref, a
re-run refreshes a still-pending proposal and never touches a decided one.
Registered unconditionally; a no-op on a DuckDB-backed instance.
"""

from __future__ import annotations

import hashlib
import logging
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from app.chat.sources import extract_block, parse_claims
from services.corporate_memory.confidence import compute_confidence
from src.next_actions import TEXT_MAX_CHARS, claims_to_refs, normalize_suggestion, parse_ref
from src.repositories import chat_message_repo, knowledge_follow_ups_repo, knowledge_repo, usage_repo, use_pg
from src.usage_events import iter_server_events

logger = logging.getLogger(__name__)

WINDOW_DAYS = 90
MIN_DISTINCT_USERS = 3
MAX_FOLLOW_UPS_PER_ITEM = 5
ACCEPT_EVENT = "chat.next_action.accept"
SOURCE_TYPE = "chat_follow_up"
CATEGORY = "workflow"
TAG = "next-actions"
#: Set on a proposal the job retracted (its evidence left the window) — the
#: only ``expired`` proposals the job may reopen when evidence returns.
RETRACTED_TAG = "retracted"


@dataclass
class Candidate:
    display: str
    users: set = field(default_factory=set)
    count: int = 0
    spellings: Counter = field(default_factory=Counter)
    last_seen: datetime | None = None


def proposal_item_id(ref: str) -> str:
    """``km_`` + 12 hex — the shape every knowledge item id has — derived
    from the ref so a re-run finds its own proposal."""
    return "km_" + hashlib.sha1(f"next-action:{ref}".encode()).hexdigest()[:12]


def aggregate(events: Iterable[dict], load_message: Callable[[str, str], Any]) -> dict[str, dict[str, Candidate]]:
    """``{typed ref: {normalised text: Candidate}}`` over unedited accepts.
    ``events`` may be a generator: the window is consumed once, in order,
    and only the aggregate is kept."""
    out: dict[str, dict[str, Candidate]] = {}
    refs_cache: dict[tuple[str, str], list[str]] = {}
    for ev in events:
        p = ev.get("props") or {}
        if p.get("edited"):
            continue
        text = str(p.get("text") or "").strip()[:TEXT_MAX_CHARS]
        session_id, turn_id = p.get("session_id"), p.get("turn_id")
        if not text or not session_id or not turn_id:
            continue
        key = (session_id, turn_id)
        if key not in refs_cache:
            message = load_message(session_id, turn_id)
            body = extract_block(getattr(message, "content", None) or "") if message is not None else None
            refs_cache[key] = claims_to_refs(parse_claims(body)) if body else []
        norm = normalize_suggestion(text)
        for ref in refs_cache[key]:
            c = out.setdefault(ref, {}).setdefault(norm, Candidate(display=text))
            c.users.add(ev.get("user_id") or ev.get("username") or "?")
            c.count += 1
            c.spellings[text] += 1
            c.display = c.spellings.most_common(1)[0][0]
            seen = ev.get("occurred_at")
            if seen is not None and (c.last_seen is None or seen > c.last_seen):
                c.last_seen = seen
    return out


def candidates_for(ref_counts: dict[str, Candidate], *, min_distinct_users: int) -> list[Candidate]:
    """Texts at least ``min_distinct_users`` readers took, most readers first,
    then most accepts, capped at :data:`MAX_FOLLOW_UPS_PER_ITEM`."""
    qualifying = [c for c in ref_counts.values() if len(c.users) >= min_distinct_users]
    qualifying.sort(key=lambda c: (-len(c.users), -c.count, c.display))
    return qualifying[:MAX_FOLLOW_UPS_PER_ITEM]


def _content_for(ref: str, cands: list[Candidate], *, window_days: int) -> str:
    kind, value = parse_ref(ref)
    lines = [f"Follow-ups readers took after answers over {kind} `{value}` in the last {window_days} days:", ""]
    for c in cands:
        lines.append(f"- {c.display} — {len(c.users)} readers, {c.count} times")
    lines += [
        "",
        (
            "Proposed by the next-action-mining job from accepted, unedited suggestion chips. Approve to offer "
            "these as memory follow-ups under answers that cite this source; edit the list first if some should "
            "not be offered."
        ),
    ]
    return "\n".join(lines)


def min_distinct_users_from(payload: dict | None) -> int:
    """The bar a manual enqueue may lower — never below one reader, never a
    value that is not a whole number (those fall back to the default rather
    than failing the job or qualifying every suggestion)."""
    raw = (payload or {}).get("min_distinct_users")
    if raw is None or isinstance(raw, bool):
        return MIN_DISTINCT_USERS
    if isinstance(raw, float) and not raw.is_integer():
        return MIN_DISTINCT_USERS
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return MIN_DISTINCT_USERS
    return max(1, value)


_PENDING_PAGE = 500


def _all_pending_proposals(knowledge: Any) -> list[dict]:
    """Every pending ``chat_follow_up`` item, collected BEFORE any mutation:
    ``list_items`` orders by ``updated_at`` and retracting an item moves it,
    so paging while writing would skip rows."""
    out: list[dict] = []
    offset = 0
    while True:
        page = knowledge.list_items(statuses=["pending"], source_type=SOURCE_TYPE, limit=_PENDING_PAGE, offset=offset)
        out.extend(page)
        if len(page) < _PENDING_PAGE:
            return out
        offset += len(page)


def run_next_action_mining(payload: dict) -> dict:
    """The job body. ``payload["min_distinct_users"]`` lowers the bar for a
    manual run on a small instance; the value is echoed in the result and in
    every row's evidence, so a proposal always says what bar it cleared."""
    if not use_pg():
        return {"skipped": "requires_postgres"}
    from app.instance_config import legacy_corporate_memory_enabled

    if not legacy_corporate_memory_enabled():
        return {"skipped": "corporate_memory_v2"}
    min_users = min_distinct_users_from(payload)
    window_days = WINDOW_DAYS
    since = datetime.now(UTC) - timedelta(days=window_days)
    # Keyset-paged and STREAMED: the whole window, newest included — one page
    # would drop exactly the recent accepts a newly popular follow-up needs —
    # but never materialised; only the per-ref aggregate lives in memory.
    scanned = [0]

    def _counted(events):
        for ev in events:
            scanned[0] += 1
            yield ev

    messages = chat_message_repo()
    agg = aggregate(
        _counted(iter_server_events(usage_repo(), ACCEPT_EVENT, since)), messages.assistant_message_for_turn
    )
    knowledge = knowledge_repo()
    follow_ups = knowledge_follow_ups_repo()
    created = updated = reopened = retracted = skipped = 0
    refs_with_candidates = 0
    written: set[str] = set()
    for ref, counts in sorted(agg.items()):
        cands = candidates_for(counts, min_distinct_users=min_users)
        if not cands:
            continue
        refs_with_candidates += 1
        item_id = proposal_item_id(ref)
        written.add(item_id)
        rows = [
            {
                "text": c.display,
                "applies_to": [ref],
                "evidence": {
                    "users": len(c.users),
                    "count": c.count,
                    "window_days": window_days,
                    "min_distinct_users": min_users,
                    "last_seen": c.last_seen.isoformat() if c.last_seen else None,
                },
            }
            for c in cands
        ]
        content = _content_for(ref, cands, window_days=window_days)
        existing = knowledge.get_by_id(item_id)
        if existing is None:
            kind, value = parse_ref(ref)
            # Always pending, never auto-published, no user on the item:
            # a habit is not a fact (spec §3.3).
            knowledge.create(
                id=item_id,
                title=f"Follow-ups readers take after {kind} {value}",
                content=content,
                category=CATEGORY,
                tags=[TAG],
                status="pending",
                confidence=compute_confidence(SOURCE_TYPE),
                entities=[ref],
                source_type=SOURCE_TYPE,
                source_ref=f"next-action-mining:{ref}",
            )
            follow_ups.replace_for_item(item_id, rows, created_by=None, source="mined")
            created += 1
        elif (existing.get("status") or "") == "pending":
            knowledge.update(item_id, content=content)
            follow_ups.replace_for_item(item_id, rows, created_by=None, source="mined")
            updated += 1
        elif (existing.get("status") or "") == "expired" and RETRACTED_TAG in (existing.get("tags") or []):
            # A proposal this job retracted earlier: the evidence is back,
            # so it goes back into the review queue with fresh evidence.
            knowledge.update(item_id, content=content, tags=[TAG])
            knowledge.update_status(item_id, "pending")
            follow_ups.replace_for_item(item_id, rows, created_by=None, source="mined")
            reopened += 1
        else:
            # Approved is the admin's now; rejected stays rejected. To
            # re-propose, delete the item.
            skipped += 1
    # Reconcile: a pending proposal whose evidence left the window (or fell
    # under the bar) must not sit in the review queue claiming readers it no
    # longer has. Retracted = status `expired` + the tag above; follow-ups
    # cleared so nothing stale can be served if an admin approves it anyway.
    try:
        pending = _all_pending_proposals(knowledge)
    except Exception:
        logger.exception("next-action-mining: could not list pending proposals; skipping retraction")
        pending = []
    for item in pending:
        if item.get("id") in written or not str(item.get("source_ref") or "").startswith("next-action-mining:"):
            continue
        knowledge.update(
            item["id"],
            content=(
                f"{item.get('content') or ''}\n\nRetracted by the next-action-mining job: no follow-up under this "
                f"source reached {min_users} distinct readers in the last {window_days} days."
            ),
            tags=[TAG, RETRACTED_TAG],
        )
        knowledge.update_status(item["id"], "expired")
        follow_ups.replace_for_item(item["id"], [], created_by=None, source="mined")
        retracted += 1
    result = {
        "scanned_events": scanned[0],
        "refs_with_candidates": refs_with_candidates,
        "created": created,
        "updated": updated,
        "reopened": reopened,
        "retracted": retracted,
        "skipped": skipped,
        "min_distinct_users": min_users,
        "window_days": window_days,
    }
    logger.info("next-action-mining: %s", result)
    return result
