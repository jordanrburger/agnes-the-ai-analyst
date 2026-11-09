from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

LOW_SUCCESS = "low_success"
RECURRING_MISSING_KNOWLEDGE = "recurring_missing_knowledge"
REPEATED_TEACHING = "repeated_teaching"
FINDING_KINDS = (LOW_SUCCESS, RECURRING_MISSING_KNOWLEDGE, REPEATED_TEACHING)
FINDING_LEVELS = ("topic", "category")

STATUS_OPEN = "open"
STATUS_ACTED = "acted"
STATUS_DISMISSED = "dismissed"
STATUS_RESOLVED = "resolved"
LIVE_STATUSES = (STATUS_OPEN, STATUS_ACTED, STATUS_DISMISSED)

TEACHING_KINDS = ("user_taught", "user_corrected")
EVIDENCE_SAMPLE = 10

Reconcile = Literal["open", "hold", "resolve", "none"]


@dataclass(frozen=True)
class FindingThresholds:
    window_days: int = 30
    low_success_gap_points: float = 15.0
    low_success_min_conversations: int = 20
    low_success_min_users: int = 3
    low_success_min_behavioral_share: float = 0.6
    missing_knowledge_min_signals: int = 3
    missing_knowledge_min_users: int = 2
    teaching_rate_multiple: float = 2.0
    teaching_min_users: int = 3


@dataclass(frozen=True)
class Baseline:
    conversations: int
    succeeded: int
    teaching_signals: int

    @property
    def success_rate(self) -> float | None:
        return self.succeeded / self.conversations if self.conversations else None

    @property
    def teaching_rate(self) -> float | None:
        return self.teaching_signals / self.conversations if self.conversations else None


@dataclass(frozen=True)
class NodeStats:
    node_id: str
    level: str
    conversations: int
    users: int
    succeeded: int
    failures: int
    behavioral_failures: int
    missing_knowledge_signals: int = 0
    missing_knowledge_users: int = 0
    teaching_signals: int = 0
    teaching_users: int = 0


def _rate(part: int, whole: int) -> float | None:
    return part / whole if whole else None


def low_success(node: NodeStats, baseline: Baseline, t: FindingThresholds) -> dict[str, Any] | None:
    instance = baseline.success_rate
    rate = _rate(node.succeeded, node.conversations)
    behavioral = _rate(node.behavioral_failures, node.failures)
    if instance is None or rate is None or behavioral is None:
        return None
    if node.conversations < t.low_success_min_conversations or node.users < t.low_success_min_users:
        return None
    gap_points = (instance - rate) * 100
    if gap_points + 1e-9 < t.low_success_gap_points or behavioral + 1e-9 < t.low_success_min_behavioral_share:
        return None
    return {
        "conversations": node.conversations,
        "users": node.users,
        "success_rate": rate,
        "instance_success_rate": instance,
        "gap_points": round(gap_points, 1),
        "behavioral_share": behavioral,
    }


def recurring_missing_knowledge(node: NodeStats, t: FindingThresholds) -> dict[str, Any] | None:
    if node.missing_knowledge_signals < t.missing_knowledge_min_signals:
        return None
    if node.missing_knowledge_users < t.missing_knowledge_min_users:
        return None
    return {
        "conversations": node.conversations,
        "knowledge_missing": node.missing_knowledge_signals,
        "users": node.missing_knowledge_users,
    }


def repeated_teaching(node: NodeStats, baseline: Baseline, t: FindingThresholds) -> dict[str, Any] | None:
    instance = baseline.teaching_rate
    rate = _rate(node.teaching_signals, node.conversations)
    if not instance or rate is None or node.teaching_users < t.teaching_min_users:
        return None
    if rate + 1e-9 < t.teaching_rate_multiple * instance:
        return None
    return {
        "conversations": node.conversations,
        "teaching_signals": node.teaching_signals,
        "users": node.teaching_users,
        "teaching_per_conversation": rate,
        "instance_teaching_per_conversation": instance,
        "multiple": round(rate / instance, 2),
    }


def _counted(node: NodeStats, kind: str) -> int:
    if kind == LOW_SUCCESS:
        return node.failures
    if kind == RECURRING_MISSING_KNOWLEDGE:
        return node.missing_knowledge_signals
    return node.teaching_signals


def repeats_topic(category: NodeStats, topic: NodeStats, kind: str) -> bool:
    return _counted(category, kind) == _counted(topic, kind)


def evaluate(node: NodeStats, baseline: Baseline, t: FindingThresholds) -> dict[str, dict[str, Any]]:
    found = {
        LOW_SUCCESS: low_success(node, baseline, t),
        RECURRING_MISSING_KNOWLEDGE: recurring_missing_knowledge(node, t),
        REPEATED_TEACHING: repeated_teaching(node, baseline, t),
    }
    return {kind: metrics for kind, metrics in found.items() if metrics is not None}


def reconcile(
    current: dict[str, Any] | None,
    *,
    holds: bool,
    now: datetime,
    window_days: int,
    last_run: datetime | None = None,
) -> Reconcile:
    if current is None or current["status"] not in LIVE_STATUSES:
        return "open" if holds else "none"
    window = timedelta(days=window_days)
    if current["status"] == STATUS_DISMISSED:
        observed_clear = last_run is not None and last_run - current["window_end"] >= window
        return ("open" if observed_clear else "hold") if holds else "none"
    if holds:
        return "hold"
    return "resolve" if now - current["window_end"] >= window else "none"


def reconcile_repeat(current: dict[str, Any] | None) -> Reconcile:
    if current is None or current["status"] not in LIVE_STATUSES:
        return "none"
    if current["status"] == STATUS_DISMISSED or current.get("proposal_id"):
        return "hold"
    return "resolve"
