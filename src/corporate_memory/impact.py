from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

from collections.abc import Sequence
from datetime import datetime, timedelta

from src.repositories import improvement_proposals_repo, memory_items_repo, session_topics_repo

CORPUS = "chat"
BASIS_SAME_TOPICS = "same_topics"
BASIS_ALL = "all_conversations"


def _rate(rows: Sequence[dict]) -> float | None:
    return sum(1 for r in rows if r["task_succeeded"]) / len(rows) if rows else None


def _share(part: int, whole: int) -> float | None:
    return part / whole if whole else None


def _comparison(rows: Sequence[dict], has_topics: bool) -> dict:
    attributed = [r for r in rows if r["attributed"]]
    if has_topics:
        topics = {r["topic_id"] for r in attributed if r["topic_id"] is not None}
        others = [r for r in rows if not r["attributed"] and r["topic_id"] in topics]
        basis = BASIS_SAME_TOPICS
    else:
        others = [r for r in rows if not r["attributed"]]
        basis = BASIS_ALL
    return {"basis": basis, "unattributed_conversations": len(others), "unattributed_success_rate": _rate(others)}


def _topics(rows: Sequence[dict], run_id: str | None) -> list[dict]:
    if run_id is None:
        return []
    names = {
        t["topic_id"]: t.get("provisional_name") or f"Topic {t['topic_id']}"
        for t in session_topics_repo().topics_for_display(run_id)
    }
    by_topic: dict[int, dict] = {}
    for row in rows:
        topic = row["topic_id"]
        if topic is None:
            continue
        entry = by_topic.setdefault(
            topic,
            {
                "topic_id": topic,
                "name": names.get(topic) or f"Topic {topic}",
                "attributed": 0,
                "attributed_succeeded": 0,
                "unattributed": 0,
                "unattributed_succeeded": 0,
            },
        )
        prefix = "attributed" if row["attributed"] else "unattributed"
        entry[prefix] += 1
        entry[f"{prefix}_succeeded"] += 1 if row["task_succeeded"] else 0
    ranked = [t for t in by_topic.values() if t["attributed"]]
    ranked.sort(key=lambda t: (-t["attributed"], t["topic_id"]))
    return ranked


def compute_impact(days: int, now: datetime) -> dict:
    since = now - timedelta(days=days)
    counts = improvement_proposals_repo().impact_counts(since=since, until=now, reader=MemoryReader.organisation())
    run = session_topics_repo().active_run()
    run_id = run["id"] if run else None
    rows = memory_items_repo().chat_conversations(since=since, until=now, run_id=run_id, reader=MemoryReader.organisation())
    attributed = [r for r in rows if r["attributed"]]
    return {
        "days": days,
        "corpus": CORPUS,
        "proposals_created": counts["created"],
        "proposals_open": counts["open"],
        "proposals_decided": counts["decided"],
        "proposals_applied": counts["applied"],
        "proposals_checked": counts["checked"],
        "proposals_verified": counts["verified"],
        "share_approved": _share(counts["applied"], counts["decided"]),
        "share_verified": _share(counts["verified"], counts["checked"]),
        "items_delivered": memory_items_repo().delivered_count(since=since, until=now, reader=MemoryReader.organisation()),
        "conversations_attributed": len(attributed),
        "attributed_success_rate": _rate(attributed),
        "comparison": _comparison(rows, run_id is not None),
        "topics": _topics(rows, run_id),
    }
