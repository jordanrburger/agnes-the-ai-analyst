from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from app.services import usage_stats

PERIOD_DAYS = 30
USAGE_SOURCE = "Usage"

Scope = Literal["personal", "instance"]


@dataclass(frozen=True)
class UsageNumber:
    key: str
    label: str
    description: str
    scope: Scope
    count: Callable[[str | None, datetime], int]
    compares: bool = True


def _questions(user_id: str | None, since: datetime) -> int:
    totals = usage_stats.usage_by_user([user_id] if user_id else None, since)
    return sum(int(t.get("prompts") or 0) for t in totals.values())


def _all_questions(_user_id: str | None, since: datetime) -> int:
    from app.api.admin_adoption import unattributed_prompts

    return _questions(None, since) + unattributed_prompts(since)


def _agent_runs(user_id: str | None, since: datetime) -> int:
    from src.repositories import agent_runs_repo

    return agent_runs_repo().count_succeeded_since(since, user_id)


def _active_people(_user_id: str | None, since: datetime) -> int:
    from app.api.admin_adoption import active_people

    return active_people(since)


NUMBERS: tuple[UsageNumber, ...] = (
    UsageNumber(
        key="my_questions",
        label="Your questions",
        description="Questions you asked in chat, Claude Code and the other surfaces",
        scope="personal",
        count=_questions,
    ),
    UsageNumber(
        key="my_agent_runs",
        label="Your finished agent runs",
        description="Runs of your agents that finished with an answer",
        scope="personal",
        count=_agent_runs,
    ),
    UsageNumber(
        key="instance_questions",
        label="All questions",
        description="Questions everyone on this instance asked",
        scope="instance",
        count=_all_questions,
    ),
    UsageNumber(
        key="instance_agent_runs",
        label="All finished agent runs",
        description="Runs of every agent on this instance that finished with an answer",
        scope="instance",
        count=_agent_runs,
    ),
    UsageNumber(
        key="instance_active_people",
        label="Active people",
        description="People who used this instance, as the admin Adoption page counts them",
        scope="instance",
        count=_active_people,
        compares=False,
    ),
)

_BY_KEY = {n.key: n for n in NUMBERS}

PERIOD_NOTE = f"Last {PERIOD_DAYS} days"


def enabled() -> bool:
    from app.instance_config import get_home_dashboard_enabled

    return get_home_dashboard_enabled()


def may_see(user: Any, number: UsageNumber) -> bool:
    if number.scope == "personal":
        return True
    from app.auth.access import is_admin_session

    return is_admin_session(user)


def offered(user: Any) -> list[UsageNumber]:
    if not enabled():
        return []
    return [n for n in NUMBERS if may_see(user, n)]


def find(key: str) -> UsageNumber | None:
    return _BY_KEY.get(key)


def value(number: UsageNumber, user_id: str) -> dict[str, Any]:
    scoped = user_id if number.scope == "personal" else None
    current = number.count(scoped, usage_stats.period_start(PERIOD_DAYS))
    columns = ["value", "note"]
    row: list[Any] = [current, PERIOD_NOTE]
    if number.compares:
        both = number.count(scoped, usage_stats.period_start(2 * PERIOD_DAYS))
        columns.append("previous")
        row.append(max(both - current, 0))
    return {
        "title": USAGE_SOURCE,
        "name": number.key,
        "mode": "usage",
        "description": number.label,
        "columns": columns,
        "rows": [row],
        "row_count": 1,
        "truncated": False,
        "refreshed_at": datetime.now(UTC).isoformat(),
    }
