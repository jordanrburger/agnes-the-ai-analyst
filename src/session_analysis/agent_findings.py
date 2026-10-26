from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

AGENT_LOW_SUCCESS = "agent_low_success"
AGENT_LEVEL = "agent"
BEHAVIOURAL_FAILURE_TYPES = ("incomplete_response", "misunderstanding", "quality_issue")

PRIVACY_MIN_PEOPLE = 3
PRIVACY_MAX_PERSON_SHARE = 1 / 3
MIN_TOPICS = 2

InstructionSource = Literal["inline", "artifact", "git"]


@dataclass(frozen=True)
class AgentFindingThresholds:
    window_days: int = 30
    gap_points: float = 15.0
    min_conversations: int = 20
    min_users: int = 3
    min_behavioral_share: float = 0.6
    min_topics: int = MIN_TOPICS
    min_failures_per_topic: int = 2
    max_person_share: float = PRIVACY_MAX_PERSON_SHARE


@dataclass(frozen=True)
class Cell:
    agent_id: str | None
    topic_id: str
    user_id: str | None
    conversations: int
    succeeded: int
    failures: int
    behavioral_failures: int


@dataclass(frozen=True)
class EditableInstructions:
    source: InstructionSource | None
    reason: str | None = None


def _rate(part: float, whole: float) -> float | None:
    return part / whole if whole else None


def _topic_totals(cells: Iterable[Cell]) -> dict[str, tuple[int, int]]:
    totals: dict[str, tuple[int, int]] = {}
    for cell in cells:
        conversations, succeeded = totals.get(cell.topic_id, (0, 0))
        totals[cell.topic_id] = (conversations + cell.conversations, succeeded + cell.succeeded)
    return totals


def agent_metrics(agent_id: str, cells: Sequence[Cell], totals: dict[str, tuple[int, int]]) -> dict[str, Any] | None:
    by_topic: dict[str, list[Cell]] = {}
    for cell in cells:
        if cell.agent_id == agent_id:
            by_topic.setdefault(cell.topic_id, []).append(cell)
    conversations = succeeded = failures = behavioral = 0
    expected = 0.0
    users: set[str] = set()
    failing_people: dict[str, int] = {}
    failing_topics: dict[str, int] = {}
    for topic_id, topic_cells in by_topic.items():
        topic_conversations = sum(c.conversations for c in topic_cells)
        topic_succeeded = sum(c.succeeded for c in topic_cells)
        total_conversations, total_succeeded = totals.get(topic_id, (0, 0))
        others = total_conversations - topic_conversations
        if others <= 0:
            continue
        expected += topic_conversations * (total_succeeded - topic_succeeded) / others
        conversations += topic_conversations
        succeeded += topic_succeeded
        for cell in topic_cells:
            failures += cell.failures
            behavioral += cell.behavioral_failures
            if cell.user_id is not None:
                users.add(cell.user_id)
            if cell.behavioral_failures:
                failing_topics[topic_id] = failing_topics.get(topic_id, 0) + cell.behavioral_failures
                person = cell.user_id or ""
                failing_people[person] = failing_people.get(person, 0) + cell.behavioral_failures
    if not conversations:
        return None
    rate = succeeded / conversations
    instance = expected / conversations
    return {
        "conversations": conversations,
        "users": len(users),
        "success_rate": rate,
        "instance_success_rate": instance,
        "gap_points": round((instance - rate) * 100, 1),
        "behavioral_share": _rate(behavioral, failures),
        "behavioral_failures": behavioral,
        "_failing_topics": failing_topics,
        "_failing_people": failing_people,
    }


def low_success(metrics: dict[str, Any] | None, t: AgentFindingThresholds) -> bool:
    if metrics is None or metrics["behavioral_share"] is None:
        return False
    if metrics["conversations"] < t.min_conversations or metrics["users"] < t.min_users:
        return False
    gap = (metrics["instance_success_rate"] - metrics["success_rate"]) * 100
    return gap + 1e-9 >= t.gap_points and metrics["behavioral_share"] + 1e-9 >= t.min_behavioral_share


def spread(metrics: dict[str, Any], t: AgentFindingThresholds) -> dict[str, Any]:
    topics = metrics["_failing_topics"]
    people = metrics["_failing_people"]
    total = sum(people.values())
    named = {person: n for person, n in people.items() if person}
    return {
        "failure_topics": sum(1 for n in topics.values() if n >= t.min_failures_per_topic),
        "failure_people": len(named),
        "top_person_share": max(people.values()) / total if total else None,
    }


def evaluate(cells: Sequence[Cell], t: AgentFindingThresholds, *, subjects: set[str]) -> dict[str, dict[str, Any]]:
    totals = _topic_totals(cells)
    found: dict[str, dict[str, Any]] = {}
    for agent_id in sorted({cell.agent_id for cell in cells if cell.agent_id in subjects}):
        metrics = agent_metrics(agent_id, cells, totals)
        if metrics is None or not low_success(metrics, t):
            continue
        public = {key: value for key, value in metrics.items() if not key.startswith("_")}
        found[agent_id] = {
            **public,
            **spread(metrics, t),
            "_topic_ids": sorted(metrics["_failing_topics"]),
        }
    return found


def qualify(
    metrics: dict[str, Any],
    *,
    explained_by: Sequence[str],
    instructions: EditableInstructions,
    t: AgentFindingThresholds,
) -> dict[str, Any]:
    share = metrics.get("top_person_share")
    rules = {
        "across_topics": int(metrics.get("failure_topics") or 0) >= max(t.min_topics, MIN_TOPICS),
        "not_explained": not explained_by,
        "many_people": (
            int(metrics.get("failure_people") or 0) >= max(t.min_users, PRIVACY_MIN_PEOPLE)
            and share is not None
            and share <= min(t.max_person_share, PRIVACY_MAX_PERSON_SHARE) + 1e-9
        ),
        "editable": instructions.source is not None,
    }
    return {
        "qualifies": all(rules.values()),
        "rules": rules,
        "waiting_on": sorted(explained_by),
        "instructions": instructions.source,
        "not_editable_reason": instructions.reason,
    }
