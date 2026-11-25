from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from fractions import Fraction

from src.corporate_memory.scope import MemoryReader
from src.corporate_memory.usage import CHAT_SOURCE
from src.repositories import (
    improvement_proposals_repo,
    memory_item_usage_repo,
    memory_items_repo,
    session_taxonomy_repo,
    session_topic_findings_repo,
    session_topics_repo,
)
from src.repositories.session_taxonomy_pg import HEALTH_LEVELS, LIVE_STATUSES
from src.session_analysis.record import SOURCES

BASIS_SAME_TOPICS = "same_topics"
BASIS_ALL = "all_conversations"
LEVELS = ("topic", "category", "theme")
MIN_COMPARED = 10
WORSE_BY_POINTS = 15
WORSE_BY_DENOMINATOR = 100
ITEMS_PER_NODE = 5
LIVE_FINDINGS = ("open", "acted")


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


def _in_scope(rows: Sequence[dict], interactive_only: bool) -> list[dict]:
    return [r for r in rows if r["interactive"]] if interactive_only else list(rows)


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


def node_impact(*, since: datetime, until: datetime, interactive_only: bool = False) -> dict[str, dict]:
    rows = _in_scope(
        session_taxonomy_repo().conversation_outcomes(since=since, until=until, window_on="conversation_start"),
        interactive_only,
    )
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


def _key(row: dict) -> tuple[str, str]:
    return (row["source"], row["thread_id"])


def _worse(node: dict) -> bool:
    if node["attributed"] < MIN_COMPARED or node["unattributed"] < MIN_COMPARED:
        return False
    gap = node["unattributed_succeeded"] * node["attributed"] - node["attributed_succeeded"] * node["unattributed"]
    return gap * WORSE_BY_DENOMINATOR >= WORSE_BY_POINTS * node["attributed"] * node["unattributed"]


def _holds_within_topics(node_rows: Sequence[dict]) -> bool:
    weighted, weight = Fraction(0), 0
    for topic in _impact_by_node(node_rows, "topic").values():
        if topic["attributed"] and topic["unattributed"]:
            gap = Fraction(topic["unattributed_succeeded"], topic["unattributed"]) - Fraction(
                topic["attributed_succeeded"], topic["attributed"]
            )
            weighted += gap * topic["attributed"]
            weight += topic["attributed"]
    return bool(weight) and weighted / weight >= Fraction(WORSE_BY_POINTS, WORSE_BY_DENOMINATOR)


def _live_findings(findings_on: bool) -> dict[str, list[dict]]:
    if not findings_on:
        return {}
    by_node: dict[str, list[dict]] = {}
    for finding in session_topic_findings_repo().findings(statuses=LIVE_FINDINGS, include_agents=False, limit=1000):
        if finding.get("node_id"):
            by_node.setdefault(finding["node_id"], []).append(
                {
                    "id": finding["id"],
                    "node_id": finding["node_id"],
                    "kind": finding["kind"],
                    "metrics": dict(finding.get("metrics") or {}),
                }
            )
    return by_node


def _honest(body: dict, rows: Sequence[dict], *, findings_on: bool) -> dict:
    attributed = [r for r in rows if r["attributed"]]
    reached = memory_item_usage_repo().items_by_conversation(
        [_key(r) for r in attributed], reader=MemoryReader.organisation()
    )
    column_rows: dict[str, list[dict]] = {}
    for level in LEVELS:
        for row in rows:
            if row[HEALTH_LEVELS[level]] is not None:
                column_rows.setdefault(row[HEALTH_LEVELS[level]], []).append(row)
    findings = _live_findings(findings_on)
    flagged_items: dict[str, list[str]] = {}
    for key in ("topics", "categories", "themes"):
        for node in body[key]:
            node["comparable"] = node["attributed"] >= MIN_COMPARED and node["unattributed"] >= MIN_COMPARED
            node_rows = column_rows.get(node["node_id"], [])
            node["worse_with_items"] = _worse(node) and _holds_within_topics(node_rows)
            if node["worse_with_items"]:
                ids = {i for r in node_rows if r["attributed"] for i in reached.get(_key(r), set())}
                flagged_items[node["node_id"]] = sorted(ids)
    titles = memory_items_repo().current_titles(
        sorted({i for ids in flagged_items.values() for i in ids}), reader=MemoryReader.organisation()
    )
    for key in ("topics", "categories", "themes"):
        for node in body[key]:
            if not node["worse_with_items"]:
                continue
            visible = [i for i in flagged_items[node["node_id"]] if i in titles]
            node["findings"] = findings.get(node["node_id"], []) + findings.get(node["parent_id"] or "", [])
            node["items_total"] = len(visible)
            node["items"] = [{"id": i, "title": titles[i]} for i in visible[:ITEMS_PER_NODE]]
    body["honest_numbers"] = True
    body["items_reached"] = len(set().union(*reached.values())) if reached else 0
    return body


def compute_impact(
    days: int, now: datetime, *, honest: bool = False, findings_on: bool = False, interactive_only: bool = False
) -> dict:
    since = now - timedelta(days=days)
    counts = improvement_proposals_repo().impact_counts(since=since, until=now, reader=MemoryReader.organisation())
    has_topics = session_topics_repo().active_run() is not None
    taxonomy = session_taxonomy_repo()
    every = _in_scope(taxonomy.conversation_outcomes(since=since, until=now), interactive_only)
    corpora = _corpora(every)
    rows = _counted(every, corpora)
    attributed = [r for r in rows if r["attributed"]]
    nodes = {n["id"]: n for n in taxonomy.nodes(statuses=LIVE_STATUSES)}
    body = {
        "days": days,
        "interactive_only": interactive_only,
        "corpora": corpora,
        "proposals_created": counts["created"],
        "proposals_open": counts["open"],
        "proposals_decided": counts["decided"],
        "proposals_applied": counts["applied"],
        "proposals_applied_auto": counts["applied_auto"],
        "proposals_rejected_auto": counts["rejected_auto"],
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
    return _honest(body, rows, findings_on=findings_on) if honest else body
