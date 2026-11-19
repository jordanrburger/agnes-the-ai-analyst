from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass


SWITCH = "memory_question_routing"
OWNER_SWITCH = "memory_business_owner_routing"
METRIC_OWNER = "metric_owner"
TEACHER = "teacher"
CURATOR = "curator"
DECISION_OWNER = "decision_owner"
ADMIN = "admin"
REASONS = (METRIC_OWNER, TEACHER, CURATOR, ADMIN)
OWNER_REASONS = (METRIC_OWNER, CURATOR, TEACHER, DECISION_OWNER, ADMIN)
_NON_WORD = re.compile(r"[^a-z0-9]+")


def asks_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value("corporate_memory_v2")) and bool(switch_value(SWITCH))


def owners_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value("corporate_memory_v2")) and bool(switch_value(OWNER_SWITCH))


@dataclass(frozen=True)
class Candidate:
    user_id: str
    reason: str


@dataclass(frozen=True)
class MetricRef:
    metric_id: str
    owner_user_id: str
    names: tuple[str, ...]


def _phrase(text: str | None) -> str:
    return " ".join(_NON_WORD.sub(" ", str(text or "").lower()).split())


def metric_ref(metric_id: str, owner_user_id: str, labels: Iterable[str | None]) -> MetricRef:
    names = tuple(dict.fromkeys(name for name in (_phrase(label) for label in labels) if name))
    return MetricRef(metric_id=metric_id, owner_user_id=owner_user_id, names=names)


def metric_owners_for(texts: Iterable[str], metrics: Sequence[MetricRef]) -> list[str]:
    asked = [f" {phrase} " for phrase in (_phrase(text) for text in texts) if phrase]
    best: dict[str, int] = {}
    for metric in metrics:
        size = max((len(name) for name in metric.names if any(f" {name} " in text for text in asked)), default=0)
        if size and size > best.get(metric.owner_user_id, 0):
            best[metric.owner_user_id] = size
    return [user_id for user_id, _ in sorted(best.items(), key=lambda kv: (-kv[1], kv[0]))]


def teachers_for(topic_ids: Sequence[str], by_topic: Mapping[str, Sequence[str]]) -> list[str]:
    found: list[str] = []
    for topic_id in topic_ids:
        for user_id in by_topic.get(topic_id, ()):
            if user_id not in found:
                found.append(user_id)
    return found


def candidates(
    *,
    metric_owners: Sequence[str],
    teachers: Sequence[str],
    curators: Sequence[str],
    admins: Sequence[str],
    askers: Iterable[str] = (),
    decision_owners: Sequence[str] | None = None,
) -> list[Candidate]:
    skip = set(askers)
    ordered: list[Candidate] = []
    seen: set[str] = set()
    tiers = {METRIC_OWNER: metric_owners, TEACHER: teachers, CURATOR: curators, ADMIN: admins}
    if decision_owners is not None:
        tiers[DECISION_OWNER] = decision_owners
    for reason in OWNER_REASONS if decision_owners is not None else REASONS:
        people = tiers[reason]
        for user_id in people:
            if user_id in skip or user_id in seen:
                continue
            seen.add(user_id)
            ordered.append(Candidate(user_id=user_id, reason=reason))
    return ordered
