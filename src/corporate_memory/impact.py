from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta

from src.corporate_memory.scope import MemoryReader
from src.corporate_memory.usage import CHAT_SOURCE
from src.repositories import improvement_proposals_repo, memory_items_repo, session_taxonomy_repo, session_topics_repo
from src.repositories.session_taxonomy_pg import HEALTH_LEVELS, LIVE_STATUSES
from src.session_analysis.record import SOURCES

BASIS_SAME_TOPICS = "same_topics"
BASIS_ALL = "all_conversations"
LEVELS = ("topic", "category", "theme")


def _rate(rows: Sequence[dict]) -> float | None:
    return sum(1 for r in rows if r["task_succeeded"]) / len(rows) if rows else None


def _share(part: int, whole: int) -> float | None:
    return part / whole if whole else None


def _corpora(rows: Sequence[dict]) -> list[dict]:
    corpora = []
    for corpus in SOURCES:
        mine = [r for r in rows if r["source"] == corpus]
        attributed = [r for r in mine if r["attributed"]]
        attributable = corpus == CHAT_SOURCE or bool(attributed)
        corpora.append(
            {
                "corpus": corpus,
                "attributable": attributable,
                "conversations": len(mine),
                "conversations_attributed": len(attributed),
                "attributed_success_rate": _rate(attributed) if attributable else None,
            }
        )
    return corpora


def _counted(rows: Sequence[dict], corpora: Sequence[dict]) -> list[dict]:
    attributable = {c["corpus"] for c in corpora if c["attributable"]}
    return [r for r in rows if r["source"] in attributable]


def _topic_key(row: dict) -> str | None:
    if row["topic_id"] is not None:
        return str(row["topic_id"])
    if row["cluster_id"] is None or row["cluster_is_misc"]:
        return None
    return f"cluster:{row['cluster_id']}"


def _compared_topics(rows: Sequence[dict]) -> set[str]:
    return {key for r in rows if r["attributed"] and (key := _topic_key(r)) is not None}


def _comparison(rows: Sequence[dict], has_topics: bool) -> dict:
    if has_topics:
        topics = _compared_topics(rows)
        others = [r for r in rows if not r["attributed"] and _topic_key(r) in topics]
        basis = BASIS_SAME_TOPICS
    else:
        others = [r for r in rows if not r["attributed"]]
        basis = BASIS_ALL
    return {"basis": basis, "unattributed_conversations": len(others), "unattributed_success_rate": _rate(others)}


def empty_node_impact() -> dict:
    return {
        "attributed": 0,
        "attributed_succeeded": 0,
        "attributed_success_rate": None,
        "unattributed": 0,
        "unattributed_succeeded": 0,
        "unattributed_success_rate": None,
    }


def _impact_by_node(rows: Sequence[dict], level: str) -> dict[str, dict]:
    column = HEALTH_LEVELS[level]
    topics = _compared_topics(rows)
    by_node: dict[str, dict] = {}
    for row in rows:
        node_id = row[column]
        if node_id is None or (not row["attributed"] and _topic_key(row) not in topics):
            continue
        entry = by_node.setdefault(node_id, empty_node_impact())
        prefix = "attributed" if row["attributed"] else "unattributed"
        entry[prefix] += 1
        entry[f"{prefix}_succeeded"] += 1 if row["task_succeeded"] else 0
    for entry in by_node.values():
        entry["attributed_success_rate"] = _share(entry["attributed_succeeded"], entry["attributed"])
        entry["unattributed_success_rate"] = _share(entry["unattributed_succeeded"], entry["unattributed"])
    return by_node


def node_impact(*, since: datetime, until: datetime) -> dict[str, dict]:
    rows = session_taxonomy_repo().conversation_outcomes(since=since, until=until, window_on="conversation_start")
    counted = _counted(rows, _corpora(rows))
    return {node_id: entry for level in LEVELS for node_id, entry in _impact_by_node(counted, level).items()}


def _ranked(rows: Sequence[dict], level: str, nodes: dict[str, dict]) -> list[dict]:
    ranked = []
    for node_id, entry in _impact_by_node(rows, level).items():
        if not entry["attributed"]:
            continue
        node = nodes.get(node_id, {})
        ranked.append({"node_id": node_id, "name": node.get("name"), "parent_id": node.get("parent_id"), **entry})
    ranked.sort(key=lambda n: (-n["attributed"], n["name"] or "", n["node_id"]))
    return ranked


def compute_impact(days: int, now: datetime) -> dict:
    since = now - timedelta(days=days)
    counts = improvement_proposals_repo().impact_counts(since=since, until=now, reader=MemoryReader.organisation())
    has_topics = session_topics_repo().active_run() is not None
    taxonomy = session_taxonomy_repo()
    every = taxonomy.conversation_outcomes(since=since, until=now)
    corpora = _corpora(every)
    rows = _counted(every, corpora)
    attributed = [r for r in rows if r["attributed"]]
    nodes = {n["id"]: n for n in taxonomy.nodes(statuses=LIVE_STATUSES)}
    return {
        "days": days,
        "corpora": corpora,
        "proposals_created": counts["created"],
        "proposals_open": counts["open"],
        "proposals_decided": counts["decided"],
        "proposals_applied": counts["applied"],
        "proposals_checked": counts["checked"],
        "proposals_verified": counts["verified"],
        "share_approved": _share(counts["applied"], counts["decided"]),
        "share_verified": _share(counts["verified"], counts["checked"]),
        "items_delivered": memory_items_repo().delivered_count(
            since=since, until=now, reader=MemoryReader.organisation()
        ),
        "conversations_attributed": len(attributed),
        "attributed_success_rate": _rate(attributed),
        "comparison": _comparison(rows, has_topics),
        "topics": _ranked(rows, "topic", nodes),
        "categories": _ranked(rows, "category", nodes),
        "themes": _ranked(rows, "theme", nodes),
    }
