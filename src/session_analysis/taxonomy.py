from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from src.session_analysis.fit import cosine_matrix, max_weight_assignment

DEFAULT_MATCH_THRESHOLD = 0.95
DEFAULT_RETIRE_AFTER_COLD_REFITS = 2


@dataclass(frozen=True)
class MatchPolicy:
    match_threshold: float = DEFAULT_MATCH_THRESHOLD
    retire_after_cold_refits: int = DEFAULT_RETIRE_AFTER_COLD_REFITS


@dataclass(frozen=True)
class FitCluster:
    topic_id: int
    centroid: list[float]
    name: str | None = None
    carried_node_id: str | None = None


@dataclass(frozen=True)
class TopicNode:
    id: str
    status: str
    centroid: list[float] | None
    absent_cold_refits: int = 0


@dataclass(frozen=True)
class ClusterLink:
    node_id: str
    match_kind: str
    match_cosine: float | None


@dataclass(frozen=True)
class NewTopicNode:
    id: str
    topic_id: int
    name: str | None
    centroid: list[float]


@dataclass(frozen=True)
class NodeUpdate:
    status: str
    absent_cold_refits: int
    centroid: list[float] | None = None


@dataclass(frozen=True)
class TaxonomyEventDraft:
    kind: str
    node_id: str
    related_node_id: str | None = None
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None


@dataclass
class TaxonomyMatch:
    links: dict[int, ClusterLink] = field(default_factory=dict)
    new_nodes: list[NewTopicNode] = field(default_factory=list)
    updates: dict[str, NodeUpdate] = field(default_factory=dict)
    events: list[TaxonomyEventDraft] = field(default_factory=list)


def _new_node_id() -> str:
    return str(uuid.uuid4())


def match_fit(
    clusters: list[FitCluster],
    nodes: list[TopicNode],
    *,
    fit_mode: str,
    policy: MatchPolicy,
    new_node_id: Callable[[], str] = _new_node_id,
) -> TaxonomyMatch:
    cold = fit_mode == "cold"
    candidates = [n for n in nodes if n.status in ("active", "dormant") and n.centroid is not None]
    by_id = {n.id: n for n in candidates}
    result = TaxonomyMatch()
    matched_nodes: dict[str, FitCluster] = {}

    if not cold:
        for cluster in clusters:
            node = by_id.get(cluster.carried_node_id or "")
            if node is None or node.id in matched_nodes:
                continue
            cosine = cosine_matrix([cluster.centroid], [node.centroid])[0][0] if node.centroid else None
            result.links[cluster.topic_id] = ClusterLink(node.id, "warm", cosine)
            matched_nodes[node.id] = cluster

    open_clusters = [c for c in clusters if c.topic_id not in result.links]
    open_nodes = [n for n in candidates if n.id not in matched_nodes]
    similarity = cosine_matrix([c.centroid for c in open_clusters], [n.centroid or [] for n in open_nodes])
    threshold = policy.match_threshold
    weights = [[s if s >= threshold else 0.0 for s in row] for row in similarity]
    pairs = [(i, j) for i, j in max_weight_assignment(weights) if weights[i][j] > 0.0]

    node_for_cluster: dict[int, str] = {}
    for i, j in pairs:
        cluster, node = open_clusters[i], open_nodes[j]
        result.links[cluster.topic_id] = ClusterLink(node.id, "matched", similarity[i][j])
        matched_nodes[node.id] = cluster
        node_for_cluster[i] = node.id

    for node_id, cluster in matched_nodes.items():
        node = by_id[node_id]
        result.updates[node_id] = NodeUpdate(status="active", absent_cold_refits=0, centroid=cluster.centroid)
        if node.status == "dormant":
            result.events.append(
                TaxonomyEventDraft(
                    "reactivated",
                    node_id,
                    before={"status": "dormant"},
                    after={"status": "active", "topic_id": cluster.topic_id},
                )
            )

    for i, cluster in enumerate(open_clusters):
        if i in node_for_cluster:
            continue
        node_id = new_node_id()
        result.new_nodes.append(NewTopicNode(node_id, cluster.topic_id, cluster.name, cluster.centroid))
        result.links[cluster.topic_id] = ClusterLink(node_id, "new", None)
        result.events.append(
            TaxonomyEventDraft("created", node_id, after={"name": cluster.name, "topic_id": cluster.topic_id})
        )
        best = _best_index(similarity[i], threshold) if similarity else None
        if cold and best is not None:
            result.events.append(
                TaxonomyEventDraft(
                    "split",
                    node_id,
                    related_node_id=open_nodes[best].id,
                    after={"topic_id": cluster.topic_id, "cosine": similarity[i][best]},
                )
            )

    for j, node in enumerate(open_nodes):
        if node.id in matched_nodes:
            continue
        absent = node.absent_cold_refits + 1 if cold else node.absent_cold_refits
        column = [row[j] for row in similarity]
        best = _best_index(column, threshold)
        if cold and absent >= policy.retire_after_cold_refits:
            result.updates[node.id] = NodeUpdate(status="retired", absent_cold_refits=absent)
            result.events.append(
                TaxonomyEventDraft(
                    "retired",
                    node.id,
                    before={"status": node.status},
                    after={"status": "retired", "absent_cold_refits": absent},
                )
            )
            continue
        result.updates[node.id] = NodeUpdate(status="dormant", absent_cold_refits=absent)
        if node.status != "active":
            continue
        if best is not None and best in node_for_cluster:
            result.events.append(
                TaxonomyEventDraft(
                    "merged",
                    node.id,
                    related_node_id=node_for_cluster[best],
                    before={"status": "active"},
                    after={
                        "status": "dormant",
                        "topic_id": open_clusters[best].topic_id,
                        "cosine": similarity[best][j],
                    },
                )
            )
        else:
            result.events.append(
                TaxonomyEventDraft("dormant", node.id, before={"status": "active"}, after={"status": "dormant"})
            )
    return result


def _best_index(values: list[float], threshold: float) -> int | None:
    if not values:
        return None
    best = max(range(len(values)), key=lambda k: values[k])
    return best if values[best] >= threshold else None
