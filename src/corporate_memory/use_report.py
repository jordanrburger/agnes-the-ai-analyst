from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from src.corporate_memory.usage import CHAT_SOURCE
from src.session_analysis.record import SOURCES

CANDIDATES_LABEL = "candidates, unconfirmed"
MIN_RATE_CONVERSATIONS = 10
MIN_TERM_LENGTH = 6
DELIVERED = "delivered"
RETRIEVED = "retrieved"
_WORD_RE = re.compile(r"[^\W_]+")

Key = tuple[str, str]


@dataclass(frozen=True)
class Conversation:
    source: str
    thread_id: str
    user_id: str | None
    task_succeeded: bool
    topic: str | None
    summary: str

    @property
    def key(self) -> Key:
        return (self.source, self.thread_id)


def item_terms(item: Mapping) -> frozenset[str]:
    entities = {str(e).strip().lower() for e in item.get("entities") or [] if str(e).strip()}
    title = {w.lower() for w in _WORD_RE.findall(str(item.get("title") or "")) if len(w) >= MIN_TERM_LENGTH}
    return frozenset(entities | title)


def mentions(summary: str, terms: Iterable[str]) -> bool:
    text = summary.lower()
    words = set(_WORD_RE.findall(text))
    return any(term in words if _WORD_RE.fullmatch(term) else term in text for term in terms)


def candidate_basis(conversation: Conversation, cited_topics: set[str], terms: frozenset[str]) -> tuple[bool, bool]:
    topical = conversation.topic is not None and conversation.topic in cited_topics
    named = bool(terms) and mentions(conversation.summary, terms)
    return topical, named


def _rate(conversations: Sequence[Conversation]) -> float | None:
    if len(conversations) < MIN_RATE_CONVERSATIONS:
        return None
    return sum(1 for c in conversations if c.task_succeeded) / len(conversations)


def _share(part: int, whole: int) -> float | None:
    return part / whole if whole else None


def build_report(
    *,
    items: Sequence[Mapping],
    conversations: Sequence[Conversation],
    kinds: Mapping[Key, Mapping[str, set[str]]],
    cited: Mapping[Key, set[str]],
    eligible: Callable[[Mapping, Conversation], bool],
    budget_tokens: int,
) -> dict[str, Any]:
    reports: list[dict[str, Any]] = []
    totals_keys: dict[str, set[Key]] = {
        name: set() for name in ("loaded", "retrieved", "searched", "cited", "retrieved_unsplit")
    }
    missed_pairs = 0
    loaded_chat_pairs = 0
    loaded_not_cited_pairs = 0
    context_tokens = 0
    for item in items:
        item_id = str(item["id"])
        tokens = int(item["token_estimate"])
        terms = item_terms(item)
        held = {c.key: kinds.get(c.key, {}).get(item_id, set()) for c in conversations}
        loaded = [c for c in conversations if DELIVERED in held[c.key]]
        cited_in = [c for c in conversations if c.source == CHAT_SOURCE and item_id in cited.get(c.key, ())]
        cited_keys = {c.key for c in cited_in}
        loaded_keys = {c.key for c in loaded}
        searched = [
            c for c in conversations if c.source == CHAT_SOURCE and RETRIEVED in held[c.key] and c.key not in cited_keys
        ]
        retrieved = [c for c in conversations if RETRIEVED in held[c.key]]
        unsplit = [c for c in retrieved if c.source != CHAT_SOURCE]
        loaded_chat = [c for c in loaded if c.source == CHAT_SOURCE]
        loaded_not_cited = [c for c in loaded_chat if c.key not in cited_keys]
        cited_topics = {c.topic for c in cited_in if c.topic}
        same_topic = entity_terms = either = 0
        for c in conversations:
            if c.key in loaded_keys or c.key in cited_keys or not eligible(item, c):
                continue
            topical, named = candidate_basis(c, cited_topics, terms)
            same_topic += topical
            entity_terms += named
            either += topical or named
        missed_pairs += either
        loaded_chat_pairs += len(loaded_chat)
        loaded_not_cited_pairs += len(loaded_not_cited)
        context_tokens += tokens * len(loaded)
        for name, rows in (
            ("loaded", loaded),
            ("retrieved", retrieved),
            ("searched", searched),
            ("cited", cited_in),
            ("retrieved_unsplit", unsplit),
        ):
            totals_keys[name].update(c.key for c in rows)
        reports.append(
            {
                "item_id": item_id,
                "title": str(item.get("title") or ""),
                "revision": int(item["revision"]),
                "token_estimate": tokens,
                "loaded": len(loaded),
                "retrieved": len(retrieved),
                "searched": len(searched),
                "cited": len(cited_in),
                "retrieved_unsplit": len(unsplit),
                "loaded_and_cited": len(loaded_keys & cited_keys),
                "loaded_not_cited": len(loaded_not_cited),
                "cited_without_load": len(cited_keys - loaded_keys),
                "context_tokens": tokens * len(loaded),
                "success_rate_when_loaded": _rate(loaded),
                "success_rate_when_cited": _rate(cited_in),
                "candidate_misses": {"same_topic": same_topic, "entity_terms": entity_terms, "either": either},
            }
        )
    reports.sort(key=lambda r: (-r["loaded"], -r["cited"], r["item_id"]))
    reached = {key for key, by_item in kinds.items() if by_item}
    corpora = [
        {
            "source": source,
            "conversations_with_facets": sum(1 for c in conversations if c.source == source),
            "conversations_reached": sum(1 for c in conversations if c.source == source and c.key in reached),
            "kind_separable": source == CHAT_SOURCE,
        }
        for source in SOURCES
    ]
    return {
        "corpora": corpora,
        "totals": {
            "items_active": len(items),
            "conversations_loaded": len(totals_keys["loaded"]),
            "conversations_retrieved": len(totals_keys["retrieved"]),
            "conversations_searched": len(totals_keys["searched"]),
            "conversations_cited": len(totals_keys["cited"]),
            "conversations_retrieved_unsplit": len(totals_keys["retrieved_unsplit"]),
            "loaded_never_cited_share": _share(loaded_not_cited_pairs, loaded_chat_pairs),
            "context_tokens_loaded": context_tokens,
            "budget_tokens": budget_tokens,
            "candidate_misses": missed_pairs,
            "candidate_misses_label": CANDIDATES_LABEL,
        },
        "items": reports,
    }


def _topic(row: Mapping) -> str | None:
    if row.get("topic_id") is not None:
        return str(row["topic_id"])
    if row.get("cluster_id") is None or row.get("cluster_is_misc"):
        return None
    return f"cluster:{row['cluster_id']}"


def _conversations(since: datetime, until: datetime) -> list[Conversation]:
    from src.repositories import session_facets_repo, session_taxonomy_repo

    outcomes = session_taxonomy_repo().conversation_outcomes(since=since, until=until, window_on="conversation_start")
    facets: dict[Key, dict] = {}
    for source in {row["source"] for row in outcomes}:
        threads = [row["thread_id"] for row in outcomes if row["source"] == source]
        for thread_id, row in session_facets_repo().rows_for_threads(source, threads).items():
            facets[(source, thread_id)] = row
    conversations = []
    for row in outcomes:
        facet = facets.get((row["source"], row["thread_id"]), {})
        conversations.append(
            Conversation(
                source=row["source"],
                thread_id=row["thread_id"],
                user_id=facet.get("user_id"),
                task_succeeded=bool(row["task_succeeded"]),
                topic=_topic(row),
                summary=str(facet.get("task_summary") or ""),
            )
        )
    return conversations


def _cited(kinds: Mapping[Key, Mapping[str, set[str]]], reader: Any) -> dict[Key, set[str]]:
    from src.repositories import memory_item_usage_repo

    threads = [thread_id for source, thread_id in kinds if source == CHAT_SOURCE]
    named = memory_item_usage_repo().cited_in_threads(threads, reader=reader)
    return {(CHAT_SOURCE, t): found & set(kinds.get((CHAT_SOURCE, t), {})) for t, found in named.items()}


def _eligibility() -> Callable[[Mapping, Conversation], bool]:
    from src.corporate_memory.delivery import audience_for, select_items

    visible: dict[str, frozenset[str]] = {}

    def eligible(item: Mapping, conversation: Conversation) -> bool:
        user_id = conversation.user_id
        if not user_id:
            return False
        if user_id not in visible:
            visible[user_id] = frozenset(i["id"] for i in select_items(audience_for({"id": user_id})))
        return item["id"] in visible[user_id]

    return eligible


TRANSCRIPT_DERIVED_ITEM = (
    "searched",
    "cited",
    "loaded_and_cited",
    "loaded_not_cited",
    "cited_without_load",
    "success_rate_when_cited",
    "candidate_misses",
)
TRANSCRIPT_DERIVED_TOTAL = (
    "conversations_searched",
    "conversations_cited",
    "loaded_never_cited_share",
    "candidate_misses",
)


def withhold_transcript_derived(report: dict[str, Any]) -> dict[str, Any]:
    totals = {**report["totals"], **dict.fromkeys(TRANSCRIPT_DERIVED_TOTAL)}
    items = [{**item, **dict.fromkeys(TRANSCRIPT_DERIVED_ITEM)} for item in report["items"]]
    return {**report, "totals": totals, "items": items, "transcript_derived": False}


@dataclass(frozen=True)
class Evidence:
    items: list[dict]
    conversations: list[Conversation]
    kinds: Mapping[Key, Mapping[str, set[str]]]
    cited: Mapping[Key, set[str]]
    eligible: Callable[[Mapping, Conversation], bool]


def gather(days: int, now: datetime, *, transcripts: bool) -> Evidence:
    from src.corporate_memory.delivery import token_estimate
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_item_usage_repo, memory_items_repo

    reader = MemoryReader.organisation()
    conversations = _conversations(now - timedelta(days=days), now)
    kinds = memory_item_usage_repo().kinds_by_conversation([c.key for c in conversations], reader=reader)
    items = [
        {**item, "token_estimate": token_estimate(item)}
        for item in memory_items_repo().list_active_for_delivery(reader=reader)
    ]
    return Evidence(
        items=items,
        conversations=conversations,
        kinds=kinds,
        cited=_cited(kinds, reader) if transcripts else {},
        eligible=_eligibility() if transcripts else (lambda item, conversation: False),
    )


def compute_use_report(days: int, now: datetime, *, transcripts: bool) -> dict[str, Any]:
    from app.instance_config import get_memory_rules_budget
    from src.corporate_memory.allocation import ORGANISATION, quota

    evidence = gather(days, now, transcripts=transcripts)
    report = build_report(
        items=evidence.items,
        conversations=evidence.conversations,
        kinds=evidence.kinds,
        cited=evidence.cited,
        eligible=evidence.eligible,
        budget_tokens=quota(get_memory_rules_budget(), ORGANISATION),
    )
    body = {"days": days, "generated_at": now.isoformat(), "transcript_derived": True, **report}
    return body if transcripts else withhold_transcript_derived(body)
