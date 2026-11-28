from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from src.artifacts.access_ends import end_widens

Disposition = Literal["apply", "skip", "unchanged"]
DataOutcome = Literal["will_see_data", "needs_data_approval", "blocked", "not_possible", "no_shared_data"]

NOT_COVERED = "not_covered"
ARTIFACT_BLOCKED = "artifact_blocked"
ACCOUNT_UNAVAILABLE = "account_unavailable"
ACCESS_ENDED = "access_ended"
OWNER = "owner"
UNKNOWN_USER = "unknown_user"
ACCOUNT_INACTIVE = "account_inactive"

_RANK = {"read": 1, "contribute": 2, "manage": 3}


@dataclass(frozen=True)
class HeldGrant:
    level: str
    ends_at: datetime | None = None
    ended: bool = False

    def end_row(self) -> dict[str, Any] | None:
        return None if self.ends_at is None else {"ends_at": self.ends_at, "ended": self.ended}


@dataclass(frozen=True)
class PersonPlan:
    user_id: str
    disposition: Disposition
    requested_level: str
    effective_level: str | None


@dataclass(frozen=True)
class PeoplePlan:
    people: list[PersonPlan] = field(default_factory=list)
    grants: dict[str, str] = field(default_factory=dict)
    ends: dict[str, datetime | None] = field(default_factory=dict)

    @property
    def skipped(self) -> list[PersonPlan]:
        return [p for p in self.people if p.disposition == "skip"]


def role_widens(held: HeldGrant | None, level: str) -> bool:
    return held is None or _RANK.get(level, 0) > _RANK.get(held.level, 0)


def person_widens(held: HeldGrant | None, level: str, ends: dict[str, datetime | None], user_id: str) -> bool:
    if role_widens(held, level):
        return True
    return held is not None and user_id in ends and end_widens(held.end_row(), ends[user_id])


def changed_people(
    held: dict[str, HeldGrant], requested: dict[str, str], ends: dict[str, datetime | None]
) -> list[str]:
    return [uid for uid, level in requested.items() if person_widens(held.get(uid), level, ends, uid)]


def _unchanged(held: HeldGrant | None, level: str, ends: dict[str, datetime | None], user_id: str) -> bool:
    if held is None or held.level != level:
        return False
    return user_id not in ends or ends[user_id] == held.ends_at


def plan_people(
    held: dict[str, HeldGrant],
    requested: dict[str, str],
    ends: dict[str, datetime | None],
    uncovered: Collection[str],
) -> PeoplePlan:
    plan = PeoplePlan(ends=dict(ends))
    for user_id, level in requested.items():
        before = held.get(user_id)
        disposition: Disposition = "apply"
        effective: str | None = level
        if user_id in uncovered and person_widens(before, level, ends, user_id):
            disposition = "skip"
            effective = before.level if before is not None else None
            plan.ends.pop(user_id, None)
        elif _unchanged(before, level, ends, user_id):
            disposition = "unchanged"
        if effective is not None:
            plan.grants[user_id] = effective
        plan.people.append(PersonPlan(user_id, disposition, level, effective))
    return plan


def data_outcome(
    artifact: dict,
    *,
    covered: bool,
    blockers: list[dict],
    ended: bool = False,
    active: bool = True,
) -> tuple[DataOutcome, str | None]:
    if not active:
        return "not_possible", ACCOUNT_INACTIVE
    if (artifact.get("data_mode") or "none") != "shared":
        return "no_shared_data", None
    if not covered:
        return "needs_data_approval", NOT_COVERED
    if any(b["kind"] == "account" for b in blockers):
        return "blocked", ACCOUNT_UNAVAILABLE
    if blockers:
        return "blocked", ARTIFACT_BLOCKED
    if ended:
        return "blocked", ACCESS_ENDED
    return "will_see_data", None


def prospective_reader_outcomes(artifact: dict, user_ids: list[str]) -> dict[str, dict[str, Any]]:
    from src.artifacts.audience import data_blockers, live_reach, people_without_data
    from src.artifacts.service import service
    from src.repositories import artifacts_repo

    if (artifact.get("data_mode") or "none") != "shared":
        return {uid: {"data": "no_shared_data", "reason": None, "approvable": True, "blockers": []} for uid in user_ids}
    artifact_id = str(artifact["id"])
    asking = set(user_ids)
    reach = live_reach(artifact, service().share_group_ids(artifact_id), artifacts_repo().share_user_ids(artifact_id))
    blockers = data_blockers(artifact, reach)
    uncovered = set(people_without_data(artifact, user_ids))
    out: dict[str, dict[str, Any]] = {}
    for uid in asking:
        others = [b for b in blockers if b["id"] != uid]
        data, reason = data_outcome(artifact, covered=uid not in uncovered, blockers=others)
        out[uid] = {"data": data, "reason": reason, "approvable": uid not in uncovered, "blockers": others}
    return out
